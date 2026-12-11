package main

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestReadSSRTarget(t *testing.T) {
	name := filepath.Join(t.TempDir(), "active")
	for _, test := range []struct{ input, want string }{
		{"primary", "primary"}, {"primary\n", "primary"},
		{"spare", "spare"}, {"spare\n", "spare"},
		{"spare\n\n", "unavailable"}, {"primary\nextra", "unavailable"},
		{"https://web-spare:3443", "unavailable"}, {"", "unavailable"},
	} {
		if err := os.WriteFile(name, []byte(test.input), 0600); err != nil {
			t.Fatal(err)
		}
		if got := readSSRTarget(name); got != test.want {
			t.Errorf("readSSRTarget for %q = %q, want %q", test.input, got, test.want)
		}
	}
	if got := readSSRTarget(name + "-missing"); got != "unavailable" {
		t.Fatalf("missing selector = %q", got)
	}
}

func TestMissingSSRSelectorDoesNotAffectScreenRoutes(t *testing.T) {
	var logs bytes.Buffer
	g := gateway{webActiveFile: filepath.Join(t.TempDir(), "active")}
	screens := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusAccepted)
	})
	targets := map[string]string{"web": "https://web:3443", "web-spare": "https://web-spare:3443"}
	handler, err := g.ingress(screens, targets, "https://test.invalid", "gw", &logs)
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		path string
		want int
	}{{"/profile", 503}, {"/api/screens/explore", 202}, {"/readyz", 404}} {
		reply := httptest.NewRecorder()
		handler.ServeHTTP(reply, httptest.NewRequest(http.MethodGet, test.path, nil))
		if reply.Code != test.want {
			t.Errorf("status for %s = %d, want %d", test.path, reply.Code, test.want)
		}
	}
	if !bytes.Contains(logs.Bytes(), []byte("\"ssrTarget\":\"unavailable\"")) {
		t.Fatal("SSR selection failure was not attributed")
	}
}
