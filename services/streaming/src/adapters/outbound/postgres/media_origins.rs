use serde::Serialize;
use sqlx::{FromRow, PgPool, Postgres, Transaction};

use crate::media_origins::MediaOrigin;

#[derive(FromRow, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct OriginLoad {
    pub id: String,
    pub capacity: i64,
    pub accepting: bool,
    pub active: i64,
}

const LOAD: &str = "SELECT n.media_node_id AS id, n.session_capacity AS capacity,
    n.enabled AS accepting,
    (SELECT count(*) FROM stream_sessions s WHERE s.media_node_id=n.media_node_id
        AND s.status <> 'ENDED') AS active
    FROM media_nodes n WHERE n.media_node_id=ANY($1) AND n.session_capacity IS NOT NULL";

pub(crate) async fn register(pool: &PgPool, origin: &MediaOrigin) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO media_nodes (media_node_id, display_name, control_api_url, session_capacity)
         VALUES ($1, $1, $2, $3) ON CONFLICT (media_node_id) DO UPDATE
         SET control_api_url=EXCLUDED.control_api_url, session_capacity=EXCLUDED.session_capacity,
             updated_at=clock_timestamp()",
    )
    .bind(&origin.id)
    .bind(&origin.control_url)
    .bind(origin.capacity)
    .execute(pool)
    .await?;
    Ok(())
}

pub(crate) async fn load(pool: &PgPool, ids: &[String]) -> Result<Vec<OriginLoad>, sqlx::Error> {
    sqlx::query_as(LOAD).bind(ids).fetch_all(pool).await
}

pub(crate) async fn set_accepting(
    pool: &PgPool,
    id: &str,
    accepting: bool,
) -> Result<(), sqlx::Error> {
    let mut tx = pool.begin().await?;
    lock_capacity(&mut tx).await?;
    sqlx::query(
        "UPDATE media_nodes SET enabled=$2, updated_at=clock_timestamp() WHERE media_node_id=$1",
    )
    .bind(id)
    .bind(accepting)
    .execute(&mut *tx)
    .await?;
    tx.commit().await
}

async fn lock_capacity(tx: &mut Transaction<'_, Postgres>) -> Result<(), sqlx::Error> {
    sqlx::query("SELECT singleton FROM streaming_capacity_lock WHERE singleton FOR UPDATE")
        .fetch_one(&mut **tx)
        .await?;
    Ok(())
}

// Callers hold the same capacity lock as set_accepting and session admission.
pub(crate) async fn can_admit(
    tx: &mut Transaction<'_, Postgres>,
    id: &str,
) -> Result<bool, sqlx::Error> {
    let accepts = sqlx::query_scalar(
        "SELECT n.enabled AND n.session_capacity >
         (SELECT count(*) FROM stream_sessions s WHERE s.media_node_id=n.media_node_id
          AND s.status <> 'ENDED')
         FROM media_nodes n WHERE n.media_node_id=$1 AND n.session_capacity IS NOT NULL",
    )
    .bind(id)
    .fetch_optional(&mut **tx)
    .await?;
    Ok(accepts.unwrap_or(false))
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use sqlx::postgres::PgPoolOptions;
    use uuid::Uuid;

    use super::*;
    use crate::{
        adapters::outbound::{
            media_node_assignment::ConfiguredMediaNodeAssignment,
            monotonic_clock::MonotonicSessionClock,
            postgres::PostgresIngestAuthorizationRepository,
        },
        application::ports::{
            ingest_authorization::{
                AuthorizeIngestCommand, IngestAuthorizationError, IngestAuthorizationRepository,
            },
            session_clock::SessionMonotonicClock,
        },
        domain::ids::SessionId,
    };

    fn fixture_id(n: u8) -> String {
        format!("str_{}", Uuid::from_u128(n.into()))
    }

    #[tokio::test]
    #[ignore = "requiere STREAMING_TEST_DATABASE_URL PostgreSQL desechable"]
    async fn bounds_admission_and_fences_a_reconnect_to_a_different_origin()
    -> Result<(), Box<dyn std::error::Error>> {
        let url = std::env::var("STREAMING_TEST_DATABASE_URL")?;
        let admin = PgPool::connect(&url).await?;
        let schema = format!("origin_test_{}", Uuid::new_v4().simple());
        sqlx::query(sqlx::AssertSqlSafe(format!("CREATE SCHEMA {schema}")))
            .execute(&admin)
            .await?;
        let db = PgPoolOptions::new()
            .max_connections(8)
            .after_connect(move |connection, _| {
                let schema = schema.clone();
                Box::pin(async move {
                    sqlx::query("SELECT set_config('search_path',$1,false)")
                        .bind(format!("{schema},pg_catalog"))
                        .execute(connection)
                        .await?;
                    Ok(())
                })
            })
            .connect(&url)
            .await?;
        sqlx::migrate!("./migrations").run(&db).await?;
        for id in ["media-0", "media-1"] {
            register(
                &db,
                &MediaOrigin {
                    id: id.into(),
                    control_url: format!("https://{id}:9997"),
                    hls_url: format!("https://{id}:8888"),
                    capacity: 5,
                },
            )
            .await?;
        }
        for n in 1..=8_u8 {
            sqlx::query(
                "INSERT INTO stream_configs
                 (stream_id, channel_id, owner_user_id, title, category_id, catalog_labels, ingest_key_hash)
                 VALUES ($1, $2, 'usr_fixture', 'Emisión', 'cat_fixture', jsonb_build_array(jsonb_build_object('id','cat_fixture','name','Category','active',true)), $3)",
            )
            .bind(fixture_id(n))
            .bind(format!("chn_{n}"))
            .bind(vec![n; 32])
            .execute(&db)
            .await?;
        }
        let authorizer = PostgresIngestAuthorizationRepository::new(
            db.clone(),
            Arc::new(ConfiguredMediaNodeAssignment::new(None)),
        )
        .with_live_session_limit(7)
        .with_origin_pool(true);
        let clock = MonotonicSessionClock::default();
        let attempt = |seed, id: &str| AuthorizeIngestCommand {
            ingest_attempt_id: Uuid::new_v4(),
            expected_stream_id: None,
            media_node_id: Some(id.into()),
            stream_key_hash: [seed; 32],
            request_fingerprint: [seed; 32],
            candidate_session_id: SessionId::new(),
            owner_instance_id: "control-fixture".into(),
        };
        let first = futures_util::future::join_all(
            (1..=5).map(|n| authorizer.authorize(attempt(n, "media-0"), &clock)),
        )
        .await
        .into_iter()
        .collect::<Result<Vec<_>, _>>()?;
        assert!(matches!(
            authorizer.authorize(attempt(6, "media-0"), &clock).await,
            Err(IngestAuthorizationError::MediaNodeUnavailable)
        ));
        authorizer.authorize(attempt(6, "media-1"), &clock).await?;

        set_accepting(&db, "media-1", false).await?;
        assert!(matches!(
            authorizer.authorize(attempt(7, "media-1"), &clock).await,
            Err(IngestAuthorizationError::MediaNodeUnavailable)
        ));
        let previous = &first[0].authorization;
        assert!(matches!(
            authorizer.authorize(attempt(1, "media-1"), &clock).await,
            Err(IngestAuthorizationError::ChannelAlreadyActive)
        ));
        sqlx::query(
            "UPDATE stream_sessions SET status='RECONNECT_GRACE', availability='RECONNECTING',
             source_claimed=FALSE WHERE session_id=$1",
        )
        .bind(previous.session_id.as_str())
        .execute(&db)
        .await?;
        assert!(clock.start_reconnect_grace(
            &previous.session_id,
            previous.source_generation,
            std::time::Duration::ZERO,
        ));
        assert!(matches!(
            authorizer.authorize(attempt(1, "media-1"), &clock).await,
            Err(IngestAuthorizationError::MediaNodeUnavailable)
        ));
        set_accepting(&db, "media-1", true).await?;
        let reconnect = authorizer.authorize(attempt(1, "media-1"), &clock).await?;
        assert_eq!(reconnect.authorization.session_id, previous.session_id);
        assert_eq!(
            reconnect.authorization.stream_generation,
            previous.stream_generation
        );
        assert_eq!(
            reconnect.authorization.source_generation,
            previous.source_generation + 1
        );
        assert!(reconnect.sessions_ended.is_empty());
        let expanded = vec!["media-0".into(), "media-1".into()];
        let loads = load(&db, &expanded).await?;
        assert_eq!(
            loads
                .iter()
                .find(|node| node.id == "media-0")
                .unwrap()
                .active,
            4
        );
        assert_eq!(
            loads
                .iter()
                .find(|node| node.id == "media-1")
                .unwrap()
                .active,
            2
        );
        authorizer.authorize(attempt(7, "media-1"), &clock).await?;
        assert!(matches!(
            authorizer.authorize(attempt(8, "media-0"), &clock).await,
            Err(IngestAuthorizationError::LiveSessionLimit)
        ));
        Ok(())
    }
}
