ALTER TABLE media_nodes ADD COLUMN session_capacity BIGINT
    CHECK (session_capacity BETWEEN 1 AND 100);
