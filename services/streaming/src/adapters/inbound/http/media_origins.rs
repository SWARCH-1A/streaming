use std::sync::Arc;

use axum::{
    Extension, Json, Router,
    extract::{DefaultBodyLimit, Path, State, rejection::JsonRejection},
    http::{HeaderMap, StatusCode, header},
    middleware,
    response::{IntoResponse, Response},
    routing::{get, put},
};
use futures_util::stream::{FuturesUnordered, StreamExt};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sqlx::PgPool;

use crate::{
    adapters::outbound::postgres::media_origins::{self as store, OriginLoad},
    media_origins::{MediaOrigin, control_reachable},
};

use super::{
    internal_auth,
    request_id::{self, RequestId},
};

pub(crate) struct OriginPool {
    pub db: PgPool,
    pub client: reqwest::Client,
    pub origins: Vec<MediaOrigin>,
    pub control_user: String,
    pub control_password: String,
    pub max_sessions: i64,
    pub operator_token_hash: Option<[u8; 32]>,
}

impl OriginPool {
    async fn reachable(&self) -> Vec<String> {
        let checks = FuturesUnordered::new();
        for origin in &self.origins {
            checks.push(async move {
                control_reachable(
                    &self.client,
                    &origin.control_url,
                    &self.control_user,
                    &self.control_password,
                )
                .await
                .then(|| origin.id.clone())
            });
        }
        checks.filter_map(std::future::ready).collect().await
    }
}

pub(crate) fn operator_router(pool: Arc<OriginPool>) -> Router {
    Router::new()
        .route("/internal/streaming/media-origins", get(origin_load))
        .route(
            "/internal/streaming/media-origins/{origin}",
            put(set_origin),
        )
        .layer(DefaultBodyLimit::max(1024))
        .layer(middleware::from_fn(request_id::attach_request_id))
        .with_state(pool)
}

#[derive(Serialize)]
struct OriginStatus {
    #[serde(flatten)]
    load: OriginLoad,
    ready: bool,
}

async fn origin_load(
    State(pool): State<Arc<OriginPool>>,
    Extension(request_id): Extension<RequestId>,
    headers: HeaderMap,
) -> Response {
    let error = |status, code| api_error(status, code, &request_id.0);
    if !internal_auth::valid_service_authorization(&headers, pool.operator_token_hash.as_ref()) {
        return error(StatusCode::UNAUTHORIZED, "SERVICE_AUTHENTICATION_REQUIRED");
    }
    let ids: Vec<String> = pool
        .origins
        .iter()
        .map(|origin| origin.id.clone())
        .collect();
    let (loads, reachable) = tokio::join!(store::load(&pool.db, &ids), pool.reachable());
    let Ok(loads) = loads else {
        return error(StatusCode::SERVICE_UNAVAILABLE, "STREAMING_UNAVAILABLE");
    };
    let origins: Vec<_> = loads
        .into_iter()
        .map(|load| OriginStatus {
            ready: reachable.contains(&load.id),
            load,
        })
        .collect();
    (
        [(header::CACHE_CONTROL, "no-store")],
        Json(json!({
            "maxSessions": pool.max_sessions, "origins": origins,
        })),
    )
        .into_response()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SetOrigin {
    accepting: bool,
}

async fn set_origin(
    State(pool): State<Arc<OriginPool>>,
    Path(id): Path<String>,
    Extension(request_id): Extension<RequestId>,
    headers: HeaderMap,
    body: Result<Json<SetOrigin>, JsonRejection>,
) -> Response {
    let error = |status, code| api_error(status, code, &request_id.0);
    if !internal_auth::valid_service_authorization(&headers, pool.operator_token_hash.as_ref()) {
        return error(StatusCode::UNAUTHORIZED, "SERVICE_AUTHENTICATION_REQUIRED");
    }
    if !pool.origins.iter().any(|origin| origin.id == id) {
        return error(StatusCode::NOT_FOUND, "MEDIA_ORIGIN_NOT_FOUND");
    }
    let Ok(Json(body)) = body else {
        return error(StatusCode::BAD_REQUEST, "INVALID_MEDIA_ORIGIN_COMMAND");
    };
    match store::set_accepting(&pool.db, &id, body.accepting).await {
        Ok(()) => StatusCode::NO_CONTENT.into_response(),
        Err(_) => error(StatusCode::SERVICE_UNAVAILABLE, "STREAMING_UNAVAILABLE"),
    }
}

fn api_error(status: StatusCode, code: &'static str, request_id: &str) -> Response {
    (
        status,
        [(header::CACHE_CONTROL, "no-store")],
        Json(json!({
            "code": code,
            "message": "No se pudo completar la operación del origen.",
            "requestId": request_id,
        })),
    )
        .into_response()
}
