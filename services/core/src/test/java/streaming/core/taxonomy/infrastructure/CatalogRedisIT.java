package streaming.core.taxonomy.infrastructure;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;
import org.testcontainers.utility.MountableFile;
import streaming.core.taxonomy.application.CatalogMetrics;
import streaming.core.taxonomy.application.CatalogQueries.CatalogSnapshot;
import streaming.core.taxonomy.application.CatalogSnapshotCache;
import tools.jackson.databind.ObjectMapper;

class CatalogRedisIT {
    @Test void committedVersionPreventsAnInFlightOlderSnapshotFromRepopulatingRedis(@TempDir Path tls)
            throws Exception {
        try (var database = new PostgreSQLContainer("postgres:18-alpine");
             var redis = new GenericContainer<>(DockerImageName.parse("redis:8-alpine")).withExposedPorts(6379)) {
            Path cert = certificate(tls, redis.getHost());
            String password = "catalog-integration-test-credential";
            redis.withCopyFileToContainer(MountableFile.forHostPath(cert, 0644), "/tmp/redis.crt")
                    .withCopyFileToContainer(MountableFile.forHostPath(tls.resolve("redis.key"), 0644), "/tmp/redis.key")
                    .withCommand("redis-server", "--port", "0", "--tls-port", "6379", "--tls-cert-file",
                            "/tmp/redis.crt", "--tls-key-file", "/tmp/redis.key", "--tls-ca-cert-file",
                            "/tmp/redis.crt", "--tls-auth-clients", "no", "--requirepass", password,
                            "--save", "", "--appendonly", "no");
            database.start();
            redis.start();
            initializeDatabase(database);
            var cache = new RedisCatalogCache(new ObjectMapper(), new CatalogMetrics(new SimpleMeterRegistry()),
                    redis.getHost(), redis.getMappedPort(6379), "default", password, cert.toFile(),
                    Duration.ofMillis(500), Duration.ofSeconds(5), database.getJdbcUrl(), database.getUsername(),
                    database.getPassword());
            cache.start();
            try {
                var old = new CatalogSnapshot(1, List.of(), List.of());
                var current = new CatalogSnapshot(2, List.of(), List.of());
                await(() -> cache.fill(old, Duration.ZERO));
                assertThat(cache.read()).contains(old);
                try (var writer = DriverManager.getConnection(database.getJdbcUrl(),
                        database.getUsername(), database.getPassword());
                     var statement = writer.createStatement()) {
                    writer.setAutoCommit(false);
                    statement.executeUpdate("UPDATE taxonomy.catalog_state SET catalog_version = 2");
                    assertThat(cache.read()).contains(old);
                    writer.commit();
                }
                await(() -> cache.read().isEmpty());
                assertThat(cache.fill(old, Duration.ZERO)).isFalse();
                assertThat(cache.read()).isEmpty();
                assertThat(cache.fill(current, Duration.ofMillis(4500))).isTrue();
                assertThat(cache.read()).contains(current);
                await(() -> cache.read().isEmpty());
            } finally {
                cache.stop();
            }
        }
    }

    private static Path certificate(Path dir, String host) throws IOException, InterruptedException {
        Path cert = dir.resolve("redis.crt");
        String san = host.contains(":") || host.matches("[0-9.]+") ? "IP:" + host : "DNS:" + host;
        var openssl = new ProcessBuilder("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", dir.resolve("redis.key").toString(), "-out", cert.toString(), "-days", "1",
                "-subj", "/CN=catalog-test", "-addext", "subjectAltName=" + san)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start();
        assertThat(openssl.waitFor(10, TimeUnit.SECONDS)).isTrue();
        assertThat(openssl.exitValue()).isZero();
        return cert;
    }

    private static void initializeDatabase(PostgreSQLContainer database) throws Exception {
        try (var writer = DriverManager.getConnection(database.getJdbcUrl(), database.getUsername(), database.getPassword());
             var statement = writer.createStatement();
             var migration = CatalogRedisIT.class.getResourceAsStream("/db/migration/V14__taxonomy_catalog_notification.sql")) {
            statement.execute("CREATE SCHEMA taxonomy");
            statement.execute("CREATE TABLE taxonomy.catalog_state (singleton boolean PRIMARY KEY, catalog_version bigint)");
            statement.execute("INSERT INTO taxonomy.catalog_state VALUES (TRUE, 1)");
            statement.execute(new String(migration.readAllBytes(), StandardCharsets.UTF_8));
        }
    }

    private static void await(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(8).toNanos();
        while (System.nanoTime() < deadline) {
            try {
                if (condition.getAsBoolean()) {
                    return;
                }
            } catch (CatalogSnapshotCache.Unavailable waitingForListener) {
                // The subscriber initializes and reconnects on its own thread.
            }
            Thread.sleep(40);
        }
        throw new AssertionError("Catalog cache did not reach the expected state");
    }
}
