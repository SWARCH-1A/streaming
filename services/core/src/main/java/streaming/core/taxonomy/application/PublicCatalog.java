package streaming.core.taxonomy.application;

import java.time.Duration;
import java.util.Optional;
import org.springframework.stereotype.Service;
import streaming.core.taxonomy.application.CatalogMetrics.Failure;
import streaming.core.taxonomy.application.CatalogMetrics.Outcome;
import streaming.core.taxonomy.application.CatalogMetrics.Query;
import streaming.core.taxonomy.application.CatalogQueries.CatalogSnapshot;

@Service
public final class PublicCatalog {
    private final CatalogQueries database;
    private final Optional<CatalogSnapshotCache> cache;
    private final CatalogMetrics metrics;

    public PublicCatalog(CatalogQueries database, Optional<CatalogSnapshotCache> cache, CatalogMetrics metrics) {
        this.database = database;
        this.cache = cache;
        this.metrics = metrics;
    }

    public CatalogSnapshot activeCatalog() {
        if (cache.isEmpty()) {
            metrics.request(Outcome.BYPASS);
            return load();
        }
        return readThrough(cache.orElseThrow());
    }

    private CatalogSnapshot readThrough(CatalogSnapshotCache cache) {
        try {
            Optional<CatalogSnapshot> cached = cache.read();
            if (cached.isPresent()) {
                metrics.request(Outcome.HIT);
                return cached.get();
            }
        } catch (CatalogSnapshotCache.Unavailable error) {
            metrics.failure(Failure.READ);
            metrics.request(Outcome.FALLBACK);
            return load();
        }

        long start = System.nanoTime();
        CatalogSnapshot snapshot = load();
        try {
            boolean current = cache.fill(snapshot, Duration.ofNanos(System.nanoTime() - start));
            metrics.request(Outcome.MISS);
            // A committed change reached the invalidator while the SQL read was in flight.
            return current ? snapshot : load();
        } catch (CatalogSnapshotCache.Unavailable error) {
            metrics.failure(Failure.WRITE);
            metrics.request(Outcome.FALLBACK);
            return snapshot;
        }
    }

    private CatalogSnapshot load() {
        CatalogSnapshot snapshot = database.activeCatalog();
        metrics.query(Query.SNAPSHOT);
        return snapshot;
    }
}
