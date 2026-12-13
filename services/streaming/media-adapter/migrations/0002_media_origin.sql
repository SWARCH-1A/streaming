ALTER TABLE media_sources ADD COLUMN media_node_id TEXT;

CREATE INDEX media_sources_pending_observation
    ON media_sources (created_at) WHERE retired_at IS NULL;
