package main

import (
	"crypto/tls"
	"fmt"
	"io"
	"log"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"path"
	"regexp"
	"strings"
	"time"
)

// Match the published P3 routes in precedence order. Each destination is configured
// at startup; neither the request target nor a client header can select a host.
var (
	channelStreams = regexp.MustCompile(`^/api/channels/[A-Za-z0-9_-]+/streams$`)
	chatHistory    = regexp.MustCompile(`^/api/chat/(sessions|vods)/[A-Za-z0-9_-]+/messages$`)
	chatModeration = regexp.MustCompile(`^/api/chat/(vods/[A-Za-z0-9_-]+/messages|sessions/[A-Za-z0-9_-]+/messages/[A-Za-z0-9_-]+|channels/[A-Za-z0-9_-]+/(blocks/[A-Za-z0-9_-]+|message-removals|moderation-operations/[A-Za-z0-9_-]+))$`)
	chatSocket     = regexp.MustCompile(`^/realtime/chat/sessions/[A-Za-z0-9_-]+$`)
	liveMedia      = regexp.MustCompile(`^/hls/[A-Za-z0-9_-]+/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$`)
)

func under(p, base string) bool { return p == base || strings.HasPrefix(p, base+"/") }

func publicRoute(r *http.Request) string {
	p, m := r.URL.Path, r.Method
	if r.URL.IsAbs() || strings.ContainsAny(p, "\\\x00") || strings.Contains(strings.ToLower(r.URL.EscapedPath()), "%2f") ||
		(p != "/" && path.Clean(p) != strings.TrimSuffix(p, "/")) {
		return "unknown"
	}
	switch {
	case p == "/healthz":
		return "health"
	case under(p, "/internal") || under(p, "/actuator") || under(p, "/health") || p == "/readyz" || p == "/livez" || p == "/metrics":
		return "unknown"
	case p == "/api/screens/explore":
		return "explore"
	case strings.HasPrefix(p, "/api/screens/") || p == "/api/admin/content-removals":
		return "gateway"
	case (m == "GET" || m == "POST") && channelStreams.MatchString(p), strings.HasPrefix(p, "/api/streams/"):
		return "streaming"
	case (m == "GET" && (chatHistory.MatchString(p) || chatSocket.MatchString(p))) ||
		((m == "GET" || m == "PUT" || m == "POST" || m == "DELETE") && chatModeration.MatchString(p)):
		return "chat"
	case (m == "GET" || m == "HEAD") && liveMedia.MatchString(p):
		return "hls"
	case under(p, "/api/notifications"):
		return "notifications"
	case under(p, "/api/vods") || under(p, "/api/me/vods") || strings.HasPrefix(p, "/vod-media/"):
		return "vod"
	case p == "/api/taxonomy" || p == "/api/discovery/graphql" || under(p, "/api/watch-parties"):
		return "core"
	case strings.HasPrefix(p, "/api/admin/") || strings.HasPrefix(p, "/api/identity/") ||
		strings.HasPrefix(p, "/api/profile/") || strings.HasPrefix(p, "/api/channels/") || strings.HasPrefix(p, "/api/me/"):
		return "core"
	case under(p, "/api") || under(p, "/realtime") || under(p, "/hls"):
		return "unknown"
	case m == "GET" || m == "HEAD" || m == "POST":
		return "web"
	default:
		return "method"
	}
}

// A caller-supplied idempotency key can enable Go's implicit transport retry.
// Give commands a fresh HTTP/1 connection so an ambiguous write is never replayed.
type proxyTransport struct {
	reads, commands *http.Transport
}

func (t proxyTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	if (r.Method == "GET" || r.Method == "HEAD") && r.Header.Get("Upgrade") == "" {
		return t.reads.RoundTrip(r)
	}
	return t.commands.RoundTrip(r)
}

func newProxyTransport() proxyTransport {
	reads := http.DefaultTransport.(*http.Transport).Clone()
	reads.Proxy = nil
	reads.Protocols = new(http.Protocols)
	reads.Protocols.SetHTTP1(true) // WebSocket uses HTTP/1.1 Upgrade on the internal connection.
	if reads.TLSClientConfig == nil {
		reads.TLSClientConfig = &tls.Config{}
	}
	// The default transport can already have advertised HTTP/2 in its cloned TLS configuration.
	reads.TLSClientConfig.NextProtos = []string{"http/1.1"}
	reads.ResponseHeaderTimeout = 10 * time.Second
	commands := reads.Clone()
	commands.DisableKeepAlives = true
	return proxyTransport{reads: reads, commands: commands}
}

func (g gateway) ingress(screens http.Handler, targets map[string]string, origin, instance string, logs io.Writer) (http.Handler, error) {
	public, err := url.Parse(origin)
	if err != nil || !validOrigin(public) {
		return nil, fmt.Errorf("invalid GATEWAY_PUBLIC_ORIGIN")
	}
	spare := targets["web-spare"]
	if (g.webActiveFile == "") != (spare == "") ||
		(spare != "" && (public.Scheme != "https" || targets["web"] == "" || targets["web"] == spare)) {
		return nil, fmt.Errorf("SSR reserve requires two different HTTPS origins and a selector file")
	}
	transport := newProxyTransport()
	backends := make(map[string]http.Handler, len(targets))
	for name, address := range targets {
		target, err := url.Parse(address)
		if err != nil || !validOrigin(target) || target.Scheme != public.Scheme {
			return nil, fmt.Errorf("invalid %s upstream origin", name)
		}
		backends[name] = &httputil.ReverseProxy{
			Transport: transport,
			Rewrite: func(pr *httputil.ProxyRequest) {
				pr.SetURL(target)
				pr.Out.Host = public.Host
				pr.Out.Trailer = nil
				for key := range pr.Out.Header {
					if strings.HasPrefix(key, "X-Service-") || strings.HasPrefix(key, "X-Forwarded-") {
						pr.Out.Header.Del(key)
					}
				}
				pr.Out.Header.Del("X-Session-Credential")
				pr.Out.Header.Del("X-Real-IP")
				pr.Out.Header.Del("Forwarded")
				g.forwarding(pr.In, pr.Out)
				pr.Out.Header.Set("X-Real-IP", pr.Out.Header.Get("X-Forwarded-For"))
				pr.Out.Header.Set("X-Forwarded-Host", public.Host)
				pr.Out.Header.Set("X-Forwarded-Proto", public.Scheme)
			},
			ModifyResponse: func(res *http.Response) error {
				res.Header.Set("X-Request-ID", correlation(res.Request))
				return nil
			},
			ErrorHandler: func(w http.ResponseWriter, r *http.Request, _ error) {
				w.Header().Set("X-Request-ID", correlation(r))
				gatewayError(w, r, http.StatusServiceUnavailable, "UPSTREAM_UNAVAILABLE")
			},
			// Internal errors can contain a URL including its query; only log route metadata below.
			ErrorLog: log.New(io.Discard, "", 0),
		}
	}
	logger := slog.New(slog.NewJSONHandler(logs, nil))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		route := publicRoute(r)
		if route == "health" {
			screens.ServeHTTP(w, r)
			return
		}
		r = withRequestID(r)
		source := "internal"
		if peer, ok := peerAddress(r); ok && g.proxies.contains(peer) {
			source = "edge"
		}
		fields := []any{"event", "gateway_request", "instance", instance, "origin", source,
			"route", route, "method", r.Method, "requestId", correlation(r)}
		backendKey := route
		if route == "web" && spare != "" {
			selected := readSSRTarget(g.webActiveFile)
			fields = append(fields, "ssrTarget", selected)
			switch selected {
			case "spare":
				backendKey = "web-spare"
			case "unavailable":
				logger.Info("request", fields...)
				w.Header().Set("X-Request-ID", correlation(r))
				gatewayError(w, r, http.StatusServiceUnavailable, "UPSTREAM_UNAVAILABLE")
				return
			}
		}
		logger.Info("request", fields...)
		if backend := backends[backendKey]; backend != nil {
			if route == "hls" || strings.HasPrefix(r.URL.Path, "/vod-media/") || chatSocket.MatchString(r.URL.Path) {
				// A media transfer or chat session can outlive the ordinary HTTP write budget.
				controller := http.NewResponseController(w)
				_ = controller.SetWriteDeadline(time.Time{})
				_ = controller.SetReadDeadline(time.Time{})
			}
			backend.ServeHTTP(w, r)
			return
		}
		w.Header().Set("X-Request-ID", correlation(r))
		switch route {
		case "explore", "gateway":
			screens.ServeHTTP(w, r)
		case "method":
			gatewayError(w, r, http.StatusMethodNotAllowed, "METHOD_NOT_ALLOWED")
		default:
			gatewayError(w, r, http.StatusNotFound, "NOT_FOUND")
		}
	}), nil
}

// The local operator replaces this file atomically. Only the two configured roles are valid.
func readSSRTarget(path string) string {
	file, err := os.Open(path)
	if err != nil {
		return "unavailable"
	}
	defer file.Close()
	value, err := io.ReadAll(io.LimitReader(file, 9))
	if err == nil {
		switch string(value) {
		case "primary", "primary\n":
			return "primary"
		case "spare", "spare\n":
			return "spare"
		}
	}
	return "unavailable"
}

func validOrigin(u *url.URL) bool {
	return (u.Scheme == "https" || u.Scheme == "http") && u.Hostname() != "" && u.User == nil &&
		(u.Path == "" || u.Path == "/") && !u.ForceQuery && u.RawQuery == "" && u.Fragment == ""
}
