package streaming.core.taxonomy.application;

import java.time.Duration;
import java.util.Optional;
import streaming.core.taxonomy.application.CatalogQueries.CatalogSnapshot;

/** Cache of the public snapshot. A miss carries no statement about the current SQL version. */
public interface CatalogSnapshotCache {
    Optional<CatalogSnapshot> read();

    boolean fill(CatalogSnapshot snapshot, Duration age);

    final class Unavailable extends RuntimeException {
        public Unavailable(Throwable cause) {
            super(cause);
        }

        public Unavailable(String message) {
            super(message);
        }
    }
}
