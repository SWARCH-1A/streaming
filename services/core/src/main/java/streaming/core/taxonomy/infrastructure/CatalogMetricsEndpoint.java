package streaming.core.taxonomy.infrastructure;

import java.io.IOException;
import java.net.InetSocketAddress;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import streaming.core.taxonomy.application.CatalogMetrics;
import tools.jackson.databind.ObjectMapper;

/** Opt-in local collector for performance runs. The existing HTTP and Actuator listeners are unchanged. */
@Component
@ConditionalOnProperty(prefix = "core.catalog-cache", name = "metrics-enabled", havingValue = "true")
final class CatalogMetricsEndpoint {
    private static final String PATH = "/taxonomy-metrics";
    private final CatalogMetrics metrics;
    private final ObjectMapper json;
    private final int port;
    private HttpServer server;

    CatalogMetricsEndpoint(CatalogMetrics metrics, ObjectMapper json,
            @Value("${core.catalog-cache.metrics-port}") int port) {
        this.metrics = metrics;
        this.json = json;
        this.port = port;
    }

    @PostConstruct
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 8);
        server.createContext(PATH, this::getMetrics);
        server.start();
    }

    private void getMetrics(HttpExchange exchange) throws IOException {
        try (exchange) {
            if (!PATH.equals(exchange.getRequestURI().getPath())) {
                exchange.sendResponseHeaders(404, -1);
                return;
            }
            if (!"GET".equals(exchange.getRequestMethod())) {
                exchange.getResponseHeaders().set("Allow", "GET");
                exchange.sendResponseHeaders(405, -1);
                return;
            }
            byte[] body = json.writeValueAsBytes(metrics.snapshot());
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.getResponseHeaders().set("Cache-Control", "no-store");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
        }
    }

    @PreDestroy
    void stop() {
        if (server != null) {
            server.stop(0);
        }
    }
}
