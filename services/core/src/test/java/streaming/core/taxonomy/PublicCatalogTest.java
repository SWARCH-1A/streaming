package streaming.core.taxonomy;

import static org.assertj.core.api.Assertions.assertThat;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Optional;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import streaming.core.taxonomy.application.CatalogMetrics;
import streaming.core.taxonomy.application.CatalogQueries;
import streaming.core.taxonomy.application.CatalogQueries.CatalogSnapshot;
import streaming.core.taxonomy.application.CatalogSnapshotCache;
import streaming.core.taxonomy.application.PublicCatalog;

class PublicCatalogTest {
    private final CatalogSnapshot first = new CatalogSnapshot(1, List.of(), List.of());
    private final CatalogSnapshot updated = new CatalogSnapshot(2, List.of(), List.of());
    private final ArrayDeque<CatalogSnapshot> snapshots = new ArrayDeque<>();
    private final CatalogQueries database = snapshots::removeFirst;
    private final TestCache cache = new TestCache();
    private final CatalogMetrics metrics = new CatalogMetrics(new SimpleMeterRegistry());
    private final PublicCatalog catalog = new PublicCatalog(database, Optional.of(cache), metrics);

    @Test void hitPreservesTheSnapshotWithoutReadingSql() {
        cache.value = Optional.of(first);

        assertThat(catalog.activeCatalog()).isEqualTo(first);
        assertThat(metrics.snapshot().get("sql")).containsEntry("snapshot", 0L);
        assertThat(metrics.snapshot().get("requests")).containsEntry("hit", 1L);
    }

    @Test void disabledAndUnavailableCacheBothUseTheSameSqlSnapshot() {
        snapshots.addAll(List.of(first, first));
        cache.failRead = true;

        assertThat(new PublicCatalog(database, Optional.empty(), metrics).activeCatalog()).isEqualTo(first);
        assertThat(catalog.activeCatalog()).isEqualTo(first);
        assertThat(cache.fills).isZero();
        assertThat(metrics.snapshot().get("requests")).containsEntry("bypass", 1L).containsEntry("fallback", 1L);
        assertThat(metrics.snapshot().get("sql")).containsEntry("snapshot", 2L);
    }

    @Test void oldFillThatLosesTheVersionRaceIsReadAgain() {
        snapshots.addAll(List.of(first, updated));
        cache.current = false;

        assertThat(catalog.activeCatalog()).isEqualTo(updated);
        assertThat(metrics.snapshot().get("requests")).containsEntry("miss", 1L);
        assertThat(metrics.snapshot().get("sql")).containsEntry("snapshot", 2L);
    }

    @Test void failedWriteDoesNotDiscardTheSqlResponse() {
        snapshots.add(first);
        cache.failWrite = true;

        assertThat(catalog.activeCatalog()).isEqualTo(first);
        assertThat(metrics.snapshot().get("errors")).containsEntry("write", 1L);
        assertThat(metrics.snapshot().get("sql")).containsEntry("snapshot", 1L);
    }

    private static final class TestCache implements CatalogSnapshotCache {
        private Optional<CatalogSnapshot> value = Optional.empty();
        private boolean current = true;
        private boolean failRead;
        private boolean failWrite;
        private int fills;

        @Override
        public Optional<CatalogSnapshot> read() {
            if (failRead) {
                throw new Unavailable("Redis unavailable");
            }
            return value;
        }

        @Override
        public boolean fill(CatalogSnapshot snapshot, Duration age) {
            fills++;
            if (failWrite) {
                throw new Unavailable("Redis unavailable");
            }
            return current;
        }
    }
}
