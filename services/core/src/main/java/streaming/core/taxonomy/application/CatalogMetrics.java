package streaming.core.taxonomy.application;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.stereotype.Component;

@Component
public final class CatalogMetrics {
    public enum Outcome { HIT, MISS, BYPASS, FALLBACK }
    public enum Query { SNAPSHOT, VERSION }
    public enum Failure { READ, WRITE, SYNCHRONIZE }

    private final Map<Outcome,Counter> requests;
    private final Map<Query,Counter> sql;
    private final Map<Failure,Counter> errors;

    public CatalogMetrics(MeterRegistry registry) {
        requests = counters(registry, "taxonomy.catalog.requests", "outcome", Outcome.values());
        sql = counters(registry, "taxonomy.catalog.sql", "query", Query.values());
        errors = counters(registry, "taxonomy.catalog.cache.errors", "operation", Failure.values());
    }

    public void request(Outcome outcome) {
        requests.get(outcome).increment();
    }

    public void query(Query query) {
        sql.get(query).increment();
    }

    public void failure(Failure failure) {
        errors.get(failure).increment();
    }

    public Map<String,Map<String,Long>> snapshot() {
        return Map.of("requests", counts(requests), "sql", counts(sql), "errors", counts(errors));
    }

    private static <K extends Enum<K>> Map<K,Counter> counters(MeterRegistry registry, String name, String tag, K[] values) {
        Map<K,Counter> result = new LinkedHashMap<>();
        for (K value : values) {
            result.put(value, registry.counter(name, tag, tagValue(value)));
        }
        return Map.copyOf(result);
    }

    private static Map<String,Long> counts(Map<? extends Enum<?>,Counter> counters) {
        Map<String,Long> result = new LinkedHashMap<>();
        counters.forEach((key, counter) -> result.put(tagValue(key), (long) counter.count()));
        return result;
    }

    private static String tagValue(Enum<?> value) {
        return value.name().toLowerCase(Locale.ROOT);
    }
}
