package streaming.core.taxonomy.infrastructure;

import java.io.File;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.Duration;
import java.util.List;
import java.util.Optional;
import java.util.Properties;
import io.lettuce.core.ClientOptions;
import io.lettuce.core.KeyValue;
import io.lettuce.core.RedisClient;
import io.lettuce.core.RedisException;
import io.lettuce.core.RedisURI;
import io.lettuce.core.ScriptOutputType;
import io.lettuce.core.SocketOptions;
import io.lettuce.core.SslOptions;
import io.lettuce.core.api.StatefulRedisConnection;
import io.lettuce.core.protocol.ProtocolVersion;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.postgresql.PGConnection;
import org.postgresql.PGProperty;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.DependsOn;
import org.springframework.stereotype.Component;
import streaming.core.taxonomy.application.CatalogMetrics;
import streaming.core.taxonomy.application.CatalogQueries.CatalogSnapshot;
import streaming.core.taxonomy.application.CatalogSnapshotCache;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.ObjectMapper;

@Component
@DependsOn("flywayInitializer")
@ConditionalOnProperty(prefix = "core.catalog-cache", name = "enabled", havingValue = "true")
final class RedisCatalogCache implements CatalogSnapshotCache {
    private static final String CHANNEL = "taxonomy_catalog_version";
    private static final String VERSION = "catalog:taxonomy:version";
    private static final String SNAPSHOT = "catalog:taxonomy:snapshot";
    // Compare decimal BIGINTs exactly, including values beyond Lua's precise Number range.
    private static final String VERSION_CHECK = """
            local function newer(left, right)
                return #left > #right or (#left == #right and left > right)
            end
            local current = redis.call('GET', KEYS[1])
            local incoming = ARGV[1]
            if current and newer(current, incoming) then return 0 end
            """;
    private static final String ADVANCE = VERSION_CHECK + """
            if current ~= incoming then
                redis.call('SET', KEYS[1], incoming)
                redis.call('DEL', KEYS[2])
            end
            return 1
            """;
    private static final String FILL = VERSION_CHECK + """
            if not current then return -1 end
            redis.call('SET', KEYS[1], incoming)
            redis.call('SET', KEYS[2], ARGV[2], 'PX', ARGV[3])
            return 1
            """;

    private final RedisClient redis;
    private final ObjectMapper json;
    private final CatalogMetrics metrics;
    private final Duration ttl;
    private final String databaseUrl;
    private final Properties databaseProperties = new Properties();
    private volatile StatefulRedisConnection<String,String> ready;
    private volatile boolean stopping;
    private Thread listener;

    RedisCatalogCache(ObjectMapper json, CatalogMetrics metrics,
            @Value("${core.catalog-cache.host}") String host,
            @Value("${core.catalog-cache.port}") int port,
            @Value("${core.catalog-cache.username}") String user,
            @Value("${core.catalog-cache.password}") String password,
            @Value("${core.catalog-cache.ca-file}") File authority,
            @Value("${core.catalog-cache.timeout}") Duration timeout,
            @Value("${core.catalog-cache.ttl}") Duration ttl,
            @Value("${spring.datasource.url}") String databaseUrl,
            @Value("${spring.datasource.username}") String databaseUser,
            @Value("${spring.datasource.password}") String databasePassword) {
        if (password.isBlank() || ttl.toMillis() < 1 || timeout.toMillis() < 1) {
            throw new IllegalArgumentException("Catalog cache needs a password and positive TTL and timeout");
        }
        this.json = json;
        this.metrics = metrics;
        this.ttl = ttl;
        this.databaseUrl = databaseUrl;
        PGProperty.USER.set(databaseProperties, databaseUser);
        PGProperty.PASSWORD.set(databaseProperties, databasePassword);
        PGProperty.CONNECT_TIMEOUT.set(databaseProperties, 2);
        PGProperty.SOCKET_TIMEOUT.set(databaseProperties, 2);
        RedisURI uri = RedisURI.builder().withHost(host).withPort(port)
                .withAuthentication(user, password).withSsl(true).withTimeout(timeout).build();
        redis = RedisClient.create(uri);
        redis.setOptions(ClientOptions.builder().protocolVersion(ProtocolVersion.RESP2)
                .autoReconnect(false).disconnectedBehavior(ClientOptions.DisconnectedBehavior.REJECT_COMMANDS)
                .socketOptions(SocketOptions.builder().connectTimeout(timeout).build())
                .sslOptions(SslOptions.builder().trustManager(authority).build()).build());
    }

    @PostConstruct
    void start() {
        listener = Thread.ofPlatform().daemon().name("catalog-version-listener").start(this::synchronize);
    }

    private void synchronize() {
        while (!stopping) {
            try (Connection database = DriverManager.getConnection(databaseUrl, databaseProperties);
                 StatefulRedisConnection<String,String> connection = redis.connect()) {
                subscribe(database, connection);
                ready = connection;
                try {
                    receive(database.unwrap(PGConnection.class), connection);
                } finally {
                    ready = null;
                }
            } catch (SQLException | RedisException error) {
                if (!stopping) {
                    metrics.failure(CatalogMetrics.Failure.SYNCHRONIZE);
                }
            }
            if (!stopping) {
                try {
                    Thread.sleep(Duration.ofSeconds(1));
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }
    }

    private void subscribe(Connection database, StatefulRedisConnection<String,String> connection)
            throws SQLException {
        // Establish LISTEN before sampling the version so commits during synchronization are queued.
        try (var statement = database.createStatement()) {
            statement.execute("LISTEN " + CHANNEL);
            try (var result = statement.executeQuery(
                    "SELECT catalog_version FROM taxonomy.catalog_state WHERE singleton = TRUE")) {
                metrics.query(CatalogMetrics.Query.VERSION);
                if (!result.next()) {
                    throw new SQLException("Catalog version is missing");
                }
                advance(connection, result.getString(1));
            }
        }
    }

    private void receive(PGConnection database, StatefulRedisConnection<String,String> connection)
            throws SQLException {
        while (!stopping && connection.isOpen()) {
            var notifications = database.getNotifications(500);
            if (notifications != null) {
                for (var notification : notifications) {
                    advance(connection, notification.getParameter());
                }
            }
        }
    }

    private static void advance(StatefulRedisConnection<String,String> connection, String version) {
        connection.sync().eval(ADVANCE, ScriptOutputType.INTEGER, new String[]{VERSION, SNAPSHOT}, version);
    }

    @Override
    public Optional<CatalogSnapshot> read() {
        StatefulRedisConnection<String,String> connection = readyConnection();
        try {
            List<KeyValue<String,String>> values = connection.sync().mget(VERSION, SNAPSHOT);
            if (connection != ready || !values.getFirst().hasValue()) {
                throw new Unavailable("Catalog cache requires version synchronization");
            }
            if (!values.getLast().hasValue()) {
                return Optional.empty();
            }
            CatalogSnapshot snapshot = json.readValue(values.getLast().getValue(), CatalogSnapshot.class);
            return snapshot != null && Long.toString(snapshot.catalogVersion()).equals(values.getFirst().getValue())
                    ? Optional.of(snapshot) : Optional.empty();
        } catch (RedisException error) {
            throw new Unavailable(error);
        } catch (JacksonException error) {
            metrics.failure(CatalogMetrics.Failure.READ);
            return Optional.empty();
        }
    }

    @Override
    public boolean fill(CatalogSnapshot snapshot, Duration age) {
        long remaining = ttl.minus(age).toMillis();
        if (remaining < 1) {
            return true;
        }
        StatefulRedisConnection<String,String> connection = readyConnection();
        try {
            long result = connection.sync().eval(FILL, ScriptOutputType.INTEGER, new String[]{VERSION, SNAPSHOT},
                    Long.toString(snapshot.catalogVersion()), json.writeValueAsString(snapshot),
                    Long.toString(remaining));
            if (result < 0 || connection != ready) {
                throw new Unavailable("Catalog cache requires version synchronization");
            }
            return result == 1;
        } catch (RedisException | JacksonException error) {
            throw new Unavailable(error);
        }
    }

    private StatefulRedisConnection<String,String> readyConnection() {
        StatefulRedisConnection<String,String> connection = ready;
        if (connection == null || !connection.isOpen()) {
            throw new Unavailable("Catalog cache is not synchronized");
        }
        return connection;
    }

    @PreDestroy
    void stop() {
        stopping = true;
        ready = null;
        listener.interrupt();
        redis.shutdown();
    }
}
