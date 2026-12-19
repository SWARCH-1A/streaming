package main

import (
	"bufio"
	"bytes"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestPublicIngressRoutes(t *testing.T) {
	for _, c := range []struct{ method, path, want string }{
		{"GET", "/", "web"}, {"POST", "/login", "web"}, {"GET", "/api/taxonomy", "core"},
		{"GET", "/api/channels/demo/streams", "streaming"}, {"GET", "/api/channels/demo", "core"},
		{"GET", "/api/screens/explore", "explore"}, {"POST", "/api/admin/content-removals", "gateway"},
		{"GET", "/api/admin/audit-events", "core"}, {"GET", "/api/notifications", "notifications"},
		{"GET", "/realtime/chat/sessions/demo", "chat"}, {"GET", "/api/chat/vods/demo/messages", "chat"},
		{"HEAD", "/hls/demo/index.m3u8", "hls"}, {"GET", "/vod-media/demo/file", "vod"},
		{"GET", "/hls/demo/720p/part-1.m4s", "hls"},
		{"GET", "/hls/demo/720p/../index.m3u8", "unknown"},
		{"GET", "/hls/demo/720p%2fpart-1.m4s", "unknown"},
		{"GET", "/api/private-fixture", "unknown"}, {"GET", "/internal/status", "unknown"},
		{"GET", "/healthz", "health"}, {"DELETE", "/home", "method"},
	} {
		if got := publicRoute(httptest.NewRequest(c.method, c.path, nil)); got != c.want {
			t.Errorf("%s %s: got %s, want %s", c.method, c.path, got, c.want)
		}
	}
}

func TestIngressForwardsRangeAndPublicCredentials(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		for header, want := range map[string]string{
			"Range": "bytes=1-2", "Cookie": "stream_session=test", "Origin": "http://vault.test",
			"X-XSRF-TOKEN": "fixture", "X-Request-ID": "a1-fixture", "X-Forwarded-For": "192.0.2.40",
			"X-Service-Name": "", "X-Session-Credential": "", "Forwarded": "",
		} {
			if got := r.Header.Get(header); got != want {
				t.Errorf("%s: got %q, want %q", header, got, want)
			}
		}
		if r.Host != "vault.test" || r.URL.RawQuery != "part=2" {
			t.Error("public origin or query changed")
		}
		w.Header().Set("Set-Cookie", "example=fixture; HttpOnly")
		w.Header().Set("Content-Range", "bytes 1-2/4")
		w.WriteHeader(206)
		fmt.Fprint(w, "bc")
	}))
	defer upstream.Close()
	proxies, err := parseTrustedProxies("127.0.0.1")
	if err != nil {
		t.Fatal(err)
	}
	g := gateway{proxies: proxies}
	var logs bytes.Buffer
	handler, err := g.ingress(g.routes(), map[string]string{"vod": upstream.URL}, "http://vault.test", "gateway-2", &logs)
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequest("GET", "/vod-media/v/sample?part=2", nil)
	r.RemoteAddr = "127.0.0.1:1000"
	for k, v := range map[string]string{"Range": "bytes=1-2", "Cookie": "stream_session=test", "Origin": "http://vault.test", "X-XSRF-TOKEN": "fixture", "X-Request-ID": "a1-fixture", "X-Forwarded-For": "192.0.2.40", "X-Service-Name": "external-fixture", "X-Session-Credential": "private-fixture"} {
		r.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, r)
	if w.Code != 206 || w.Body.String() != "bc" || w.Header().Get("Content-Range") != "bytes 1-2/4" || w.Header().Get("Set-Cookie") == "" {
		t.Fatalf("invalid partial response: %d %q", w.Code, w.Body.String())
	}
	if !strings.Contains(logs.String(), `"origin":"edge"`) || !strings.Contains(logs.String(), `"instance":"gateway-2"`) || strings.Contains(logs.String(), "stream_session") {
		t.Fatal("invalid attribution or sensitive log")
	}
}

func TestIngressTLSNegotiatesHTTP1WithHTTP2Upstream(t *testing.T) {
	upstream := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.ProtoMajor != 1 || r.TLS.NegotiatedProtocol != "http/1.1" {
			t.Errorf("unexpected protocol: %s over %q", r.Proto, r.TLS.NegotiatedProtocol)
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	upstream.EnableHTTP2 = true
	upstream.TLS = &tls.Config{NextProtos: []string{"h2", "http/1.1"}}
	upstream.StartTLS()
	defer upstream.Close()

	transport := newProxyTransport()
	roots := x509.NewCertPool()
	roots.AddCert(upstream.Certificate())
	transport.reads.TLSClientConfig.RootCAs = roots
	transport.commands.TLSClientConfig.RootCAs = roots
	client := &http.Client{Transport: transport, Timeout: 5 * time.Second}
	for _, method := range []string{http.MethodGet, http.MethodPost} {
		req, err := http.NewRequest(method, upstream.URL+"/api/vods", nil)
		if err != nil {
			t.Fatal(err)
		}
		res, err := client.Do(req)
		if err != nil {
			t.Fatalf("%s: %v", method, err)
		}
		res.Body.Close()
		if res.StatusCode != http.StatusNoContent {
			t.Errorf("%s got status %d, want 204", method, res.StatusCode)
		}
	}
}

func TestIngressWebSocketUpgrade(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, rw, err := w.(http.Hijacker).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		defer c.Close()
		fmt.Fprint(rw, "HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
		rw.Flush()
		io.CopyN(c, c, 4)
	}))
	defer upstream.Close()
	g := gateway{}
	h, err := g.ingress(g.routes(), map[string]string{"chat": upstream.URL}, "http://vault.test", "gateway", io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	entry := httptest.NewServer(h)
	defer entry.Close()
	c, err := net.Dial("tcp", strings.TrimPrefix(entry.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(5 * time.Second))
	fmt.Fprint(c, "GET /realtime/chat/sessions/demo HTTP/1.1\r\nHost: vault.test\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
	reader := bufio.NewReader(c)
	response, err := http.ReadResponse(reader, nil)
	if err != nil || response.StatusCode != 101 {
		t.Fatalf("upgrade: %v %v", response, err)
	}
	fmt.Fprint(c, "ping")
	echo := make([]byte, 4)
	if _, err = io.ReadFull(reader, echo); err != nil || string(echo) != "ping" {
		t.Fatalf("tunnel: %q %v", echo, err)
	}
}
