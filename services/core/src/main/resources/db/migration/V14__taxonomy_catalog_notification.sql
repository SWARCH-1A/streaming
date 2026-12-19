CREATE FUNCTION taxonomy.notify_catalog_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('taxonomy_catalog_version', NEW.catalog_version::text);
    RETURN NEW;
END;
$$;

CREATE TRIGGER catalog_version_notification
    AFTER UPDATE OF catalog_version ON taxonomy.catalog_state
    FOR EACH ROW WHEN (OLD.catalog_version IS DISTINCT FROM NEW.catalog_version)
    EXECUTE FUNCTION taxonomy.notify_catalog_version();
