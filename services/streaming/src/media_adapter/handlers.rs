use std::sync::Arc;

use axum::{
    Json, Router,
    body::Body,
    extract::{DefaultBodyLimit, OriginalUri, Path, State},
    http::{HeaderMap, StatusCode, header},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use futures_util::stream;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use uuid::Uuid;

use super::MediaState;
use crate::{
    application::ports::ingest_authorization::IngestAuthorization, domain::ids::SessionId,
};

pub(super) fn router(state: Arc<MediaState>) -> Router {
    Router::new()
        .route("/health/live", get(|| async { StatusCode::OK }))
        .route("/health/ready", get(ready))
        .route("/internal/media/auth", post(authorize_legacy))
        .route("/internal/media/auth/{origin}", post(authorize_origin))
        .layer(DefaultBodyLimit::max(8192))
        .with_state(state)
}

pub(super) fn hls_router(state: Arc<MediaState>) -> Router {
    Router::new()
        .route("/hls/{session}/preview.jpg", get(preview))
        .route("/hls/{session}/{*file}", get(hls))
        .with_state(state)
}

async fn preview(State(state): State<Arc<MediaState>>, Path(session): Path<String>) -> Response {
    if SessionId::parse(session.clone()).is_none() {
        return error(StatusCode::NOT_FOUND, "PREVIEW_NOT_FOUND");
    }
    match state.session_state(&session).await {
        Ok(value) if value.status == "LIVE" && value.availability == "PLAYABLE" => {}
        Ok(value) if value.status == "ENDED" => return error(StatusCode::GONE, "SESSION_ENDED"),
        _ => return error(StatusCode::SERVICE_UNAVAILABLE, "PREVIEW_UNAVAILABLE"),
    }
    let source = match state.repository.binding(&session).await {
        Ok(Some(source)) if source.retired_at.is_none() && source.lost_at.is_none() => source,
        _ => return error(StatusCode::SERVICE_UNAVAILABLE, "PREVIEW_UNAVAILABLE"),
    };
    let bytes = state.previews.read().ok().and_then(|cache| {
        cache
            .get(&session)
            .filter(|preview| {
                preview.publisher == source.publisher_id
                    && preview.captured.elapsed() < std::time::Duration::from_secs(3)
            })
            .map(|preview| Arc::clone(&preview.bytes))
    });
    match bytes {
        Some(bytes) => (
            [
                (header::CONTENT_TYPE, "image/jpeg"),
                (header::CACHE_CONTROL, "no-store"),
            ],
            bytes.to_vec(),
        )
            .into_response(),
        None => error(StatusCode::SERVICE_UNAVAILABLE, "PREVIEW_UNAVAILABLE"),
    }
}
fn credential_matches(headers: &HeaderMap, expected: &str) -> bool {
    if headers.get_all(header::AUTHORIZATION).iter().count() != 1 {
        return false;
    }
    let Some(value) = headers.get(header::AUTHORIZATION) else {
        return false;
    };
    let a: [u8; 32] = Sha256::digest(value.as_bytes()).into();
    let b: [u8; 32] = Sha256::digest(expected.as_bytes()).into();
    bool::from(a.ct_eq(&b))
}
async fn ready(State(state): State<Arc<MediaState>>) -> StatusCode {
    if sqlx::query_scalar::<_, i32>("SELECT 1")
        .fetch_one(&state.repository.pool)
        .await
        .is_err()
        || state
            .repository
            .open_dead_letters()
            .await
            .map_or(true, |n| n >= state.config.max_open_dead_letters)
    {
        return StatusCode::SERVICE_UNAVAILABLE;
    }
    use futures_util::stream::{FuturesUnordered, StreamExt};
    let urls: Vec<&str> = if state.config.origins.is_empty() {
        vec![&state.config.control_url]
    } else {
        state
            .config
            .origins
            .iter()
            .map(|origin| origin.control_url.as_str())
            .collect()
    };
    let mut checks = FuturesUnordered::new();
    for url in urls {
        checks.push(crate::media_origins::control_reachable(
            &state.client,
            url,
            &state.config.control_user,
            &state.config.control_password,
        ));
    }
    while let Some(ready) = checks.next().await {
        if ready {
            return StatusCode::OK;
        }
    }
    StatusCode::SERVICE_UNAVAILABLE
}
#[derive(Deserialize)]
struct AuthRequest {
    action: String,
    protocol: Option<String>,
    id: Option<Uuid>,
    #[serde(default)]
    path: String,
    #[serde(default)]
    user: String,
    #[serde(default)]
    password: String,
}
async fn authorize_legacy(
    State(state): State<Arc<MediaState>>,
    headers: HeaderMap,
    Json(request): Json<AuthRequest>,
) -> Response {
    if !state.config.origins.is_empty() {
        return error(StatusCode::UNAUTHORIZED, "MEDIA_AUTH_REQUIRED");
    }
    authorize(&state, None, &state.config.auth_header, headers, request).await
}

async fn authorize_origin(
    State(state): State<Arc<MediaState>>,
    Path(origin): Path<String>,
    headers: HeaderMap,
    Json(request): Json<AuthRequest>,
) -> Response {
    let Some(expected) = state.config.origin_auth_headers.get(&origin) else {
        return error(StatusCode::UNAUTHORIZED, "MEDIA_AUTH_REQUIRED");
    };
    authorize(&state, Some(&origin), expected, headers, request).await
}

async fn authorize(
    state: &MediaState,
    origin: Option<&str>,
    expected: &str,
    headers: HeaderMap,
    request: AuthRequest,
) -> Response {
    if !credential_matches(&headers, expected) {
        return error(StatusCode::UNAUTHORIZED, "MEDIA_AUTH_REQUIRED");
    }
    if request.action == "api" {
        let presented =
            Sha256::digest(format!("{}\0{}", request.user, request.password).as_bytes());
        let expected = Sha256::digest(
            format!(
                "{}\0{}",
                state.config.control_user, state.config.control_password
            )
            .as_bytes(),
        );
        return if bool::from(presented.ct_eq(&expected)) {
            StatusCode::NO_CONTENT.into_response()
        } else {
            error(StatusCode::UNAUTHORIZED, "CONTROL_AUTH_REQUIRED")
        };
    }
    let Some(stream_key) = super::ingest_key(&request.path) else {
        return error(StatusCode::FORBIDDEN, "INVALID_INGEST_PATH");
    };
    let Some(id) = request.id else {
        return error(StatusCode::FORBIDDEN, "INVALID_PUBLISHER");
    };
    if request.action != "publish"
        || request.protocol.as_deref() != Some("rtmp")
        || !request.password.is_empty()
        || !request.user.is_empty()
    {
        return error(StatusCode::FORBIDDEN, "PUBLISH_NOT_ALLOWED");
    }
    if state
        .repository
        .open_dead_letters()
        .await
        .map_or(true, |n| n >= state.config.max_open_dead_letters)
    {
        return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_QUEUE_CAPACITY");
    }
    let hash = Sha256::digest(stream_key.as_bytes());
    match state.repository.source(id).await {
        Ok(Some(existing)) => {
            if existing
                .request_hash
                .as_slice()
                .ct_eq(hash.as_slice())
                .unwrap_u8()
                != 1
                || existing.media_node_id.as_deref() != origin
                || existing.retired_at.is_some()
                || existing.lost_at.is_some()
            {
                return error(StatusCode::FORBIDDEN, "PUBLISHER_REUSED");
            }
            // A lost response must not revive an authorization ended by Streaming.
            return match state.session_status(&existing.session_id).await {
                Ok(status) if status != "ENDED" => {
                    publish_authorized(&existing, state.config.recording_enabled)
                }
                _ => error(StatusCode::FORBIDDEN, "SESSION_NOT_ACTIVE"),
            };
        }
        Ok(None) => {}
        Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_STORAGE_UNAVAILABLE"),
    }
    let mut body = json!({"ingestAttemptId":id,"streamKey":stream_key});
    if let Some(origin) = origin {
        body["mediaNodeId"] = json!(origin);
    }
    let response = match state
        .client
        .post(format!(
            "{}/internal/streaming/ingest/authorize",
            state.config.streaming_url
        ))
        .bearer_auth(&state.config.streaming_token)
        .json(&body)
        .send()
        .await
    {
        Ok(response) => response,
        Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "STREAMING_UNAVAILABLE"),
    };
    if !response.status().is_success() {
        return error(response.status(), "INGEST_DENIED");
    }
    let authorization = match crate::adapters::outbound::http_body::limited(response, 65536)
        .await
        .and_then(|bytes| serde_json::from_slice::<IngestAuthorization>(&bytes).map_err(|_| ()))
    {
        Ok(value) if value.stream_generation > 0 && value.source_generation > 0 => value,
        _ => return error(StatusCode::BAD_GATEWAY, "INVALID_AUTHORIZATION"),
    };
    if !state
        .session_status(authorization.session_id.as_str())
        .await
        .is_ok_and(|status| status != "ENDED")
    {
        return error(StatusCode::FORBIDDEN, "SESSION_NOT_ACTIVE");
    }
    if state
        .repository
        // Persist the public identifier and hash, never the secret MediaMTX path.
        .save_source(id, hash.as_slice(), &authorization, origin)
        .await
        .is_err()
    {
        return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_STORAGE_UNAVAILABLE");
    }
    // Re-read after an ON CONFLICT: another request with the same publisher ID
    // cannot overwrite its stream, generations, or credential fingerprint.
    match state.repository.source(id).await {
        Ok(Some(source))
            if source.session_id == authorization.session_id.as_str()
                && source.media_node_id.as_deref() == origin
                && source
                    .request_hash
                    .as_slice()
                    .ct_eq(hash.as_slice())
                    .unwrap_u8()
                    == 1
                && source.retired_at.is_none() =>
        {
            publish_authorized(&source, state.config.recording_enabled)
        }
        _ => error(StatusCode::CONFLICT, "PUBLISHER_REUSED"),
    }
}

pub(super) fn publish_authorized(source: &super::repository::Source, recording: bool) -> Response {
    let mut response = StatusCode::NO_CONTENT.into_response();
    if recording
        && let (Ok(session), Ok(generation)) = (
            source.session_id.parse(),
            source.source_generation.to_string().parse(),
        )
    {
        response
            .headers_mut()
            .insert("X-Media-Recording-Session", session);
        response
            .headers_mut()
            .insert("X-Media-Recording-Source-Generation", generation);
    }
    response
}

async fn hls(
    State(state): State<Arc<MediaState>>,
    Path((session, file)): Path<(String, String)>,
    OriginalUri(uri): OriginalUri,
    headers: HeaderMap,
) -> Response {
    if SessionId::parse(session.clone()).is_none() || !valid_file(&file) || uri.path().contains('%')
    {
        return error(StatusCode::NOT_FOUND, "HLS_NOT_FOUND");
    }
    let source = match state.repository.binding(&session).await {
        Ok(Some(source)) => source,
        Ok(None) => return error(StatusCode::NOT_FOUND, "HLS_NOT_FOUND"),
        Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_STORAGE_UNAVAILABLE"),
    };
    if source.retired_at.is_some() || source.lost_at.is_some() {
        return match state.session_status(&session).await {
            Ok(status) if status == "ENDED" => error(StatusCode::GONE, "SESSION_ENDED"),
            Ok(_) => error(StatusCode::SERVICE_UNAVAILABLE, "SOURCE_UNAVAILABLE"),
            Err(_) => error(StatusCode::SERVICE_UNAVAILABLE, "STREAMING_UNAVAILABLE"),
        };
    }
    let internal = credential_matches(
        &headers,
        &format!("Bearer {}", state.config.streaming_token),
    );
    if internal
        && headers.get("X-Source-Generation").is_some_and(|value| {
            value.to_str().ok().and_then(|s| s.parse::<i64>().ok())
                != Some(source.source_generation)
        })
    {
        return error(StatusCode::CONFLICT, "SOURCE_CHANGED");
    }
    if !internal {
        match state.session_state(&session).await {
            Ok(value) if value.status == "LIVE" && value.availability == "PLAYABLE" => {}
            Ok(value) if value.status == "ENDED" => {
                return error(StatusCode::GONE, "SESSION_ENDED");
            }
            Ok(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "PLAYBACK_NOT_READY"),
            Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "STREAMING_UNAVAILABLE"),
        }
    }
    let Some(ingest_path) = state.source_path(&source).await.ok().flatten() else {
        return error(StatusCode::SERVICE_UNAVAILABLE, "SOURCE_UNAVAILABLE");
    };
    let Ok(hls_url) = state.hls_url(&source) else {
        return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_CONFIGURATION_ERROR");
    };
    let mut url = match reqwest::Url::parse(&format!("{hls_url}/{ingest_path}/{file}")) {
        Ok(url) => url,
        Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_CONFIGURATION_ERROR"),
    };
    if let Some(query) = uri.query() {
        if query.len() > 256 {
            return error(StatusCode::BAD_REQUEST, "INVALID_HLS_QUERY");
        }
        for (key, value) in reqwest::Url::parse(&format!("http://localhost/?{query}"))
            .ok()
            .into_iter()
            .flat_map(|u| {
                u.query_pairs()
                    .map(|(k, v)| (k.into_owned(), v.into_owned()))
                    .collect::<Vec<_>>()
            })
        {
            let valid = match key.as_str() {
                "_HLS_msn" | "_HLS_part" => {
                    !value.is_empty()
                        && value.len() <= 20
                        && value.bytes().all(|b| b.is_ascii_digit())
                }
                "_HLS_skip" => matches!(value.as_str(), "YES" | "v2"),
                _ => false,
            };
            if !valid {
                return error(StatusCode::BAD_REQUEST, "INVALID_HLS_QUERY");
            }
            url.query_pairs_mut().append_pair(&key, &value);
        }
    }
    let mut request = state.client.get(url).bearer_auth(&state.config.hls_secret);
    for key in [
        header::RANGE,
        header::IF_NONE_MATCH,
        header::IF_MODIFIED_SINCE,
    ] {
        if let Some(value) = headers.get(&key) {
            request = request.header(key, value);
        }
    }
    let response = match request.send().await {
        Ok(response) => response,
        Err(_) => return error(StatusCode::SERVICE_UNAVAILABLE, "MEDIA_UNAVAILABLE"),
    };
    if response.status().is_redirection() || !state.matches_source(&source).await.unwrap_or(false) {
        return error(StatusCode::SERVICE_UNAVAILABLE, "SOURCE_CHANGED");
    }
    let status = response.status();
    if !status.is_success() && status != StatusCode::NOT_MODIFIED {
        return error(status, "HLS_UNAVAILABLE");
    }
    let mut public_headers = HeaderMap::new();
    for key in [
        header::CONTENT_TYPE,
        header::CONTENT_LENGTH,
        header::CONTENT_RANGE,
        header::ACCEPT_RANGES,
        header::ETAG,
        header::LAST_MODIFIED,
    ] {
        if let Some(value) = response.headers().get(&key) {
            public_headers.insert(key, value.clone());
        }
    }
    public_headers.insert(
        header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    let body = stream::try_unfold((response, 0usize), |(mut response, total)| async move {
        let chunk = response
            .chunk()
            .await
            .map_err(|_| std::io::Error::other("HLS transfer failed"))?;
        match chunk {
            Some(chunk) if total.saturating_add(chunk.len()) <= 16 * 1024 * 1024 => {
                let next = total + chunk.len();
                Ok(Some((chunk, (response, next))))
            }
            Some(_) => Err(std::io::Error::other("HLS object exceeds transport limit")),
            None => Ok(None),
        }
    });
    (status, public_headers, Body::from_stream(body)).into_response()
}
fn valid_file(file: &str) -> bool {
    !file.is_empty()
        && file.len() <= 256
        && [".m3u8", ".mp4", ".m4s", ".ts"]
            .iter()
            .any(|suffix| file.ends_with(suffix))
        && file.split('/').all(|part| {
            !part.is_empty()
                && part != "."
                && part != ".."
                && part
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
        })
}
fn error(status: StatusCode, code: &'static str) -> Response {
    (
        status,
        Json(json!({"code":code,"message":"Media request could not be completed."})),
    )
        .into_response()
}
