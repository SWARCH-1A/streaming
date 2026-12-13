package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type testClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *testClock) read() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *testClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

// lockedBuffer collects breaker events written by concurrent screen reads.
type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (l *lockedBuffer) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.buf.Write(p)
}

func (l *lockedBuffer) events(t *testing.T) []map[string]any {
	t.Helper()
	l.mu.Lock()
	defer l.mu.Unlock()
	var out []map[string]any
	scanner := bufio.NewScanner(bytes.NewReader(l.buf.Bytes()))
	for scanner.Scan() {
		var event map[string]any
		if e := json.Unmarshal(scanner.Bytes(), &event); e != nil {
			t.Fatal(e, scanner.Text())
		}
		out = append(out, event)
	}
	return out
}

// transitions lists "FROM>TO" for every state change, in order.
func transitions(events []map[string]any) []string {
	var out []string
	for _, e := range events {
		if e["event"] == "circuit_state" {
			out = append(out, e["from"].(string)+">"+e["to"].(string))
		}
	}
	return out
}

func count(events []map[string]any, name string) int {
	n := 0
	for _, e := range events {
		if e["event"] == name {
			n++
		}
	}
	return n
}

func testBreaker(threshold int, openFor time.Duration) (*breaker, *testClock, *lockedBuffer) {
	logs := &lockedBuffer{}
	clock := &testClock{now: time.Date(2026, 12, 13, 12, 0, 0, 0, time.UTC)}
	b := newBreaker("vod-explore", "gateway-test", threshold, openFor, logs)
	b.now = clock.read
	return b, clock, logs
}

func fail(t *testing.T, b *breaker, times int) {
	t.Helper()
	for i := 0; i < times; i++ {
		allowed, admitted := b.admit("req_fail")
		if !allowed || admitted.probe {
			t.Fatalf("closed circuit must admit ordinary calls (call %d)", i+1)
		}
		b.record("req_fail", admitted, outcomeFailed, 503)
	}
}

func TestBreakerOpensAfterThresholdAndAdmitsOneProbe(t *testing.T) {
	b, clock, logs := testBreaker(5, 15*time.Second)
	fail(t, b, 4)
	_, ok := b.admit("req_ok")
	b.record("req_ok", ok, outcomeHealthy, 200) // a success resets the consecutive count
	fail(t, b, 4)
	if b.state != breakerClosed {
		t.Fatal("four consecutive failures must not open the circuit")
	}
	fail(t, b, 1)
	if b.state != breakerOpen {
		t.Fatal("the fifth consecutive failure opens the circuit")
	}
	clock.advance(15*time.Second - time.Millisecond)
	if allowed, _ := b.admit("req_early"); allowed {
		t.Fatal("no call reaches VOD before the open interval ends")
	}
	clock.advance(time.Millisecond)
	allowed, probe := b.admit("req_probe")
	if !allowed || !probe.probe {
		t.Fatal("after the open interval exactly one probe is admitted")
	}
	if allowed, _ := b.admit("req_second"); allowed {
		t.Fatal("a second call must not reach VOD while the probe is in flight")
	}
	b.record("req_probe", probe, outcomeFailed, 504)
	if allowed, _ := b.admit("req_after_failed_probe"); allowed {
		t.Fatal("a failed probe opens the circuit for a new interval")
	}
	clock.advance(15 * time.Second)
	allowed, probe = b.admit("req_probe_2")
	if !allowed || !probe.probe {
		t.Fatal("second probe")
	}
	b.record("req_probe_2", probe, outcomeHealthy, 200)
	if allowed, closed := b.admit("req_closed"); !allowed || closed.probe {
		t.Fatal("a healthy probe closes the circuit")
	}
	want := []string{"CLOSED>OPEN", "OPEN>HALF_OPEN", "HALF_OPEN>OPEN", "OPEN>HALF_OPEN", "HALF_OPEN>CLOSED"}
	events := logs.events(t)
	if got := transitions(events); len(got) != len(want) {
		t.Fatalf("transitions %v, want %v", got, want)
	} else {
		for i := range want {
			if got[i] != want[i] {
				t.Fatalf("transitions %v, want %v", got, want)
			}
		}
	}
	if count(events, "circuit_probe") != 2 || count(events, "circuit_short_circuit") != 3 || count(events, "circuit_failure") != 9 {
		t.Fatalf("probes %d, short circuits %d, failures %d", count(events, "circuit_probe"),
			count(events, "circuit_short_circuit"), count(events, "circuit_failure"))
	}
	for _, e := range events {
		if e["instance"] != "gateway-test" || e["circuit"] != "vod-explore" || e["requestId"] == "" {
			t.Fatalf("every event names the replica, the circuit and the request: %v", e)
		}
	}
}

func TestBreakerOnlyTheProbeChangesAnOpenCircuit(t *testing.T) {
	b, clock, _ := testBreaker(2, 15*time.Second)
	_, slow := b.admit("req_slow")
	_, slow2 := b.admit("req_slow_2")
	fail(t, b, 2)
	// A slow call admitted while closed finishes after the opening: it decides nothing.
	b.record("req_slow", slow, outcomeHealthy, 200)
	if b.state != breakerOpen {
		t.Fatal("a late ordinary result must not close the circuit")
	}
	clock.advance(15 * time.Second)
	allowed, probe := b.admit("req_probe")
	if !allowed || !probe.probe {
		t.Fatal("probe")
	}
	b.record("req_slow_2", slow2, outcomeFailed, 503)
	if b.state != breakerHalfOpen || !b.probing {
		t.Fatal("a late ordinary failure must not reopen the circuit while the probe runs")
	}
	// The probe's client disconnected: nothing was learned, so the next call may probe again.
	b.record("req_probe", probe, outcomeIgnored, 503)
	if allowed, again := b.admit("req_probe_2"); !allowed || !again.probe {
		t.Fatal("an ignored probe must free the trial slot")
	}
}

// Review of PR #60: a call admitted while CLOSED stays slow through OPEN > HALF_OPEN > CLOSED (healthy
// probe) and then ends in 504. It belongs to the earlier generation: it must neither count as a
// failure of the new CLOSED period nor reopen the circuit, even with a threshold of one.
func TestBreakerIgnoresLateResultsAfterAFullCycle(t *testing.T) {
	for _, threshold := range []int{1, 2} {
		b, clock, logs := testBreaker(threshold, 15*time.Second)
		_, slow := b.admit("req_slow")
		fail(t, b, threshold)
		clock.advance(15 * time.Second)
		allowed, probe := b.admit("req_probe")
		if !allowed || !probe.probe {
			t.Fatal("probe")
		}
		b.record("req_probe", probe, outcomeHealthy, 200)
		if b.state != breakerClosed {
			t.Fatal("a healthy probe closes the circuit")
		}
		b.record("req_slow", slow, outcomeFailed, 504)
		if b.state != breakerClosed || b.failures != 0 {
			t.Fatalf("threshold %d: a late 504 from an earlier generation changed the circuit: %s, %d failures",
				threshold, b.state, b.failures)
		}
		// The new CLOSED period still counts its own failures from zero.
		fail(t, b, threshold)
		if b.state != breakerOpen {
			t.Fatal("failures of the current generation still open the circuit")
		}
		want := []string{"CLOSED>OPEN", "OPEN>HALF_OPEN", "HALF_OPEN>CLOSED", "CLOSED>OPEN"}
		if got := transitions(logs.events(t)); len(got) != len(want) || got[2] != want[2] || got[3] != want[3] {
			t.Fatalf("threshold %d: transitions %v, want %v", threshold, got, want)
		}
	}
}

func TestBreakerClassifiesCallerErrorsAsAnswers(t *testing.T) {
	request := httptest.NewRequest(http.MethodGet, "/api/screens/explore", nil)
	for _, code := range []int{200, 400, 401, 403, 404, 410, 422, 429} {
		if classify(request, code) != outcomeHealthy {
			t.Errorf("%d proves that VOD answered and is not an eligible failure", code)
		}
	}
	for _, code := range []int{500, 502, 503, 504} {
		if classify(request, code) != outcomeFailed {
			t.Errorf("%d is an eligible failure", code)
		}
	}
	gone, cancel := context.WithCancel(context.Background())
	cancel()
	if classify(request.WithContext(gone), 503) != outcomeIgnored {
		t.Error("a client that disconnected says nothing about VOD")
	}
}

func TestBreakerSettings(t *testing.T) {
	if n, d, e := breakerSettings("", ""); e != nil || n != 5 || d != 15*time.Second {
		t.Fatal("defaults are 5 failures and 15 s", n, d, e)
	}
	if n, d, e := breakerSettings("3", "20s"); e != nil || n != 3 || d != 20*time.Second {
		t.Fatal(n, d, e)
	}
	for _, bad := range [][2]string{{"0", ""}, {"x", ""}, {"101", ""}, {"", "500ms"}, {"", "soon"}, {"", "11m"}} {
		if _, _, e := breakerSettings(bad[0], bad[1]); e == nil {
			t.Errorf("%q must be rejected", bad)
		}
	}
}

// Scenario B (STREAMING-41): with VOD failing, five eligible failures open the circuit; while it is
// open Explore answers 200 with meta.partial=true and Discovery, without one ordinary call to VOD; a
// single probe after 15 s brings back the complete screen.
func TestExploreCircuitBreakerSkipsVodWhileOpen(t *testing.T) {
	b, clock, logs := testBreaker(5, 15*time.Second)
	f := newFixture()
	f.vodBreaker = b
	var hits atomic.Int32
	var healthy atomic.Bool
	f.vod["GET /api/vods"] = func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if healthy.Load() {
			reply(200, vodPageEmpty)(w, r)
			return
		}
		reply(503, `{}`)(w, r)
	}
	server := f.server(t)
	partial := func(stage string) {
		t.Helper()
		response, result, body := get(t, server, "/api/screens/explore", nil)
		if response.StatusCode != 200 || !result.Meta.Partial || result.Vods.Status != "UNAVAILABLE" ||
			sectionCode(result.Vods) != "VOD_UNAVAILABLE" || result.Discovery.Status != "AVAILABLE" {
			t.Fatal(stage, response.StatusCode, string(body))
		}
	}
	for i := 0; i < 5; i++ {
		partial("eligible failure")
	}
	if hits.Load() != 5 || b.state != breakerOpen {
		t.Fatal("five failures reach VOD and open the circuit", hits.Load(), b.state)
	}
	for i := 0; i < 10; i++ {
		partial("open")
	}
	if hits.Load() != 5 {
		t.Fatal("while open, zero ordinary calls reach VOD", hits.Load())
	}
	healthy.Store(true)
	clock.advance(15 * time.Second)
	response, result, body := get(t, server, "/api/screens/explore", nil)
	if response.StatusCode != 200 || result.Meta.Partial || result.Vods.Status != "EMPTY" || hits.Load() != 6 {
		t.Fatal("the probe returns the complete screen", hits.Load(), string(body))
	}
	get(t, server, "/api/screens/explore", nil)
	if hits.Load() != 7 || b.state != breakerClosed {
		t.Fatal("closed again", hits.Load(), b.state)
	}
	events := logs.events(t)
	if count(events, "circuit_short_circuit") != 10 || count(events, "circuit_probe") != 1 {
		t.Fatal("short circuits", count(events, "circuit_short_circuit"), "probes", count(events, "circuit_probe"))
	}
}

func TestExploreCircuitBreakerCountsTimeouts(t *testing.T) {
	b, _, _ := testBreaker(2, 15*time.Second)
	f := newFixture()
	f.vodBreaker = b
	f.budget = 150 * time.Millisecond
	var hits atomic.Int32
	f.vod["GET /api/vods"] = func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		select {
		case <-r.Context().Done():
		case <-time.After(2 * time.Second):
		}
	}
	f.core["POST /api/discovery/graphql"] = reply(200, `{"data":{"streams":{"items":[],"nextCursor":null}}}`)
	server := f.server(t)
	for i := 0; i < 2; i++ {
		get(t, server, "/api/screens/explore", nil)
	}
	if b.state != breakerOpen {
		t.Fatal("budget timeouts are eligible failures")
	}
	start := time.Now()
	_, result, body := get(t, server, "/api/screens/explore", nil)
	if hits.Load() != 2 || !result.Meta.Partial || result.Discovery.Status != "AVAILABLE" {
		t.Fatal(hits.Load(), string(body))
	}
	if elapsed := time.Since(start); elapsed >= f.budget {
		t.Fatal("an open circuit answers without waiting for the VOD budget", elapsed)
	}
}

func TestExploreCallerErrorsDoNotOpenTheCircuit(t *testing.T) {
	b, _, logs := testBreaker(2, 15*time.Second)
	f := newFixture()
	f.vodBreaker = b
	var hits atomic.Int32
	f.vod["GET /api/vods"] = func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		reply(400, `{}`)(w, r)
	}
	server := f.server(t)
	for i := 0; i < 5; i++ {
		_, result, body := get(t, server, "/api/screens/explore?title=x", nil)
		if sectionCode(result.Vods) != "VOD_QUERY_INVALID" {
			t.Fatal(string(body))
		}
	}
	if hits.Load() != 5 || b.state != breakerClosed || len(logs.events(t)) != 0 {
		t.Fatal("4xx are the caller's errors and never count", hits.Load(), b.state)
	}
}

// Many requests arriving when the interval ends: one probe reaches VOD, the rest stay partial.
func TestExploreCircuitBreakerSendsOneProbeUnderConcurrency(t *testing.T) {
	b, clock, _ := testBreaker(1, 15*time.Second)
	f := newFixture()
	f.vodBreaker = b
	var hits atomic.Int32
	release := make(chan struct{})
	var failing atomic.Bool
	failing.Store(true)
	f.vod["GET /api/vods"] = func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if failing.Load() {
			reply(503, `{}`)(w, r)
			return
		}
		<-release
		reply(200, vodPageEmpty)(w, r)
	}
	server := f.server(t)
	get(t, server, "/api/screens/explore", nil)
	failing.Store(false)
	clock.advance(15 * time.Second)
	const callers = 20
	var done atomic.Int32
	var complete atomic.Int32
	var wg sync.WaitGroup
	for i := 0; i < callers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			defer done.Add(1)
			request, _ := http.NewRequest("GET", server.URL+"/api/screens/explore", nil)
			response, e := server.Client().Do(request)
			if e != nil {
				t.Error(e)
				return
			}
			defer response.Body.Close()
			var result screenResult
			_ = json.NewDecoder(response.Body).Decode(&result)
			if !result.Meta.Partial {
				complete.Add(1)
			}
		}()
	}
	deadline := time.Now().Add(2 * time.Second)
	for done.Load() < callers-1 && time.Now().Before(deadline) {
		time.Sleep(5 * time.Millisecond)
	}
	close(release)
	wg.Wait()
	if hits.Load() != 2 || complete.Load() != 1 {
		t.Fatal("exactly one probe reaches VOD", hits.Load(), complete.Load())
	}
}
