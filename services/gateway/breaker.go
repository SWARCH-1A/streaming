package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"sync"
	"time"
)

// Circuit breaker of one dependency read inside one Gateway replica (ADR-038).
//
// CLOSED: every call reaches the dependency; consecutive eligible failures are counted.
// OPEN: no call reaches the dependency until openFor elapses; the screen answers its partial view.
// HALF_OPEN: exactly one probe is admitted; success closes the circuit, failure opens it again.
//
// The state lives in the process: each replica decides from what it observed itself.

const (
	breakerClosed   = "CLOSED"
	breakerOpen     = "OPEN"
	breakerHalfOpen = "HALF_OPEN"

	defaultBreakerFailures = 5
	defaultBreakerOpen     = 15 * time.Second
)

type outcome int

const (
	outcomeIgnored outcome = iota // the caller left: says nothing about the dependency
	outcomeHealthy                // the dependency answered (2xx or a caller error)
	outcomeFailed                 // eligible failure: 5xx, invalid body, timeout or refused connection
)

type breaker struct {
	name, instance string
	threshold      int
	openFor        time.Duration
	now            func() time.Time
	logger         *slog.Logger

	mu         sync.Mutex
	state      string
	generation uint64 // advances on every state change
	failures   int
	openedAt   time.Time
	probing    bool
}

// ticket ties an admitted call to the generation that admitted it: a result that arrives after the
// circuit changed state (for example a slow call admitted before an OPEN > HALF_OPEN > CLOSED cycle)
// belongs to an earlier generation and is ignored.
type ticket struct {
	probe      bool
	generation uint64
}

func newBreaker(name, instance string, threshold int, openFor time.Duration, logs io.Writer) *breaker {
	return &breaker{name: name, instance: instance, threshold: threshold, openFor: openFor, now: time.Now,
		logger: slog.New(slog.NewJSONHandler(logs, nil)), state: breakerClosed}
}

// breakerSettings reads the failure threshold and the open interval; empty values keep the defaults.
func breakerSettings(failures, open string) (int, time.Duration, error) {
	threshold, openFor := defaultBreakerFailures, defaultBreakerOpen
	if failures != "" {
		value, e := strconv.Atoi(failures)
		if e != nil || value < 1 || value > 100 {
			return 0, 0, fmt.Errorf("invalid breaker failures %q", failures)
		}
		threshold = value
	}
	if open != "" {
		value, e := time.ParseDuration(open)
		if e != nil || value < time.Second || value > 10*time.Minute {
			return 0, 0, fmt.Errorf("invalid breaker open interval %q", open)
		}
		openFor = value
	}
	return threshold, openFor, nil
}

// classify maps the result of one internal read to the breaker. Caller errors (4xx) prove that the
// dependency answered, so they never open the circuit; a client that disconnects is not counted.
func classify(r *http.Request, code int) outcome {
	if e := r.Context().Err(); e != nil && !errors.Is(e, context.DeadlineExceeded) {
		return outcomeIgnored
	}
	if code >= 500 {
		return outcomeFailed
	}
	return outcomeHealthy
}

// admit says whether this call may reach the dependency; the ticket marks the single HALF_OPEN
// trial and the generation of the admission. A nil breaker admits everything.
func (b *breaker) admit(requestID string) (bool, ticket) {
	if b == nil {
		return true, ticket{}
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	switch b.state {
	case breakerClosed:
		return true, ticket{generation: b.generation}
	case breakerOpen:
		if b.now().Sub(b.openedAt) < b.openFor {
			b.event("circuit_short_circuit", requestID)
			return false, ticket{}
		}
		b.move(breakerHalfOpen, requestID)
	}
	if b.probing {
		b.event("circuit_short_circuit", requestID)
		return false, ticket{}
	}
	b.probing = true
	b.event("circuit_probe", requestID)
	return true, ticket{probe: true, generation: b.generation}
}

// record applies the outcome of an admitted call. Only results of the current generation count:
// a slow call admitted before the circuit changed state can neither close nor reopen it.
func (b *breaker) record(requestID string, admitted ticket, result outcome, status int) {
	if b == nil {
		return
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	if admitted.generation != b.generation {
		return
	}
	if admitted.probe {
		b.probing = false
		switch result {
		case outcomeHealthy:
			b.failures = 0
			b.move(breakerClosed, requestID)
		case outcomeFailed:
			b.openedAt = b.now()
			b.move(breakerOpen, requestID, "status", status)
		}
		return
	}
	if b.state != breakerClosed {
		return
	}
	switch result {
	case outcomeHealthy:
		b.failures = 0
	case outcomeFailed:
		b.failures++
		b.event("circuit_failure", requestID, "status", status, "consecutiveFailures", b.failures)
		if b.failures >= b.threshold {
			b.openedAt = b.now()
			b.move(breakerOpen, requestID)
		}
	}
}

func (b *breaker) move(to, requestID string, extra ...any) {
	from := b.state
	b.state = to
	b.generation++
	if to == breakerClosed {
		b.failures = 0
	}
	b.event("circuit_state", requestID, append([]any{"from", from, "to", to, "consecutiveFailures", b.failures}, extra...)...)
}

func (b *breaker) event(name, requestID string, extra ...any) {
	fields := append([]any{"event", name, "circuit", b.name, "instance", b.instance, "state", b.state,
		"requestId", requestID, "threshold", b.threshold, "openForMs", b.openFor.Milliseconds()}, extra...)
	b.logger.Info("breaker", fields...)
}
