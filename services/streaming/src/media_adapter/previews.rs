use super::{MediaState, repository::Source};
use crate::adapters::outbound::{
    http_body, media_frame_probe,
    mediamtx::{
        find_segment_uri, find_variant_uri, resolve_reference, resolve_segment_url, uri_attribute,
    },
};
use futures_util::{StreamExt, stream::FuturesUnordered};
use reqwest::Url;
use std::{
    collections::{HashMap, HashSet},
    future::Future,
    pin::Pin,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::watch;

const PREVIEW_POLL_INTERVAL: Duration = Duration::from_millis(500);
const PREVIEW_REFRESH_AFTER: Duration = Duration::from_millis(1500);
const PREVIEW_CAPTURE_CONCURRENCY: usize = 5;
const PREVIEW_CAPTURE_TIMEOUT: Duration = Duration::from_secs(2);
const PREVIEW_CACHE_MARGIN: Duration = Duration::from_secs(3);
const PREVIEW_MIN_CACHE_TTL: Duration = Duration::from_secs(3);
type CaptureResult = Result<Result<Preview, ()>, tokio::time::error::Elapsed>;
type CaptureTask = Pin<Box<dyn Future<Output = (String, CaptureResult)> + Send>>;

pub(super) struct Preview {
    pub bytes: Arc<[u8]>,
    pub captured: Instant,
    pub publisher: uuid::Uuid,
    pub ttl: Duration,
}

impl Preview {
    pub(super) fn is_fresh(&self) -> bool {
        self.captured.elapsed() < self.ttl
    }
}

pub(super) fn cache_ttl(active_sources: usize) -> Duration {
    let waves = active_sources.saturating_add(PREVIEW_CAPTURE_CONCURRENCY - 1)
        / PREVIEW_CAPTURE_CONCURRENCY;
    if waves <= 1 {
        return PREVIEW_MIN_CACHE_TTL;
    }
    let wave_budget_ms = PREVIEW_CAPTURE_TIMEOUT.as_millis() + PREVIEW_POLL_INTERVAL.as_millis();
    let sweep = Duration::from_millis((waves as u64).saturating_mul(wave_budget_ms as u64));
    sweep
        .saturating_add(PREVIEW_CACHE_MARGIN)
        .max(PREVIEW_MIN_CACHE_TTL)
}

// HTTP reads never start an encoder or create viewer leases.
pub(super) async fn run(state: Arc<MediaState>, mut shutdown: watch::Receiver<bool>) {
    let mut interval = tokio::time::interval(PREVIEW_POLL_INTERVAL);
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    let mut captures: FuturesUnordered<CaptureTask> = FuturesUnordered::new();
    let mut in_flight = HashSet::new();
    let mut last_attempts: HashMap<String, (uuid::Uuid, Instant)> = HashMap::new();
    let mut current_ttl = PREVIEW_MIN_CACHE_TTL;
    loop {
        tokio::select! {
            _ = shutdown.changed() => break,
            completed = captures.next(), if !captures.is_empty() => {
                let Some((session_id, result)) = completed else { continue };
                in_flight.remove(&session_id);
                if *shutdown.borrow() {
                    break;
                }
                let Ok(Ok(mut preview)) = result else { continue };
                last_attempts.remove(&session_id);
                preview.ttl = current_ttl;
                if let Ok(mut cache) = state.previews.write() {
                    cache.insert(session_id, preview);
                }
            }
            _ = interval.tick() => {
                let Ok(sources) = state.repository.active_sources().await else {
                    continue;
                };
                let active: Vec<Source> = sources
                    .into_iter()
                    .filter(|source| source.playback_at.is_some() && source.lost_at.is_none())
                    .collect();
                current_ttl = cache_ttl(active.len());
                last_attempts.retain(|session, (publisher, _)| {
                    active.iter().any(|source| {
                        &source.session_id == session && &source.publisher_id == publisher
                    })
                });
                if let Ok(mut cache) = state.previews.write() {
                    for preview in cache.values_mut() {
                        preview.ttl = current_ttl;
                    }
                    cache.retain(|session, preview| {
                        preview.is_fresh()
                            && active.iter().any(|source| {
                                &source.session_id == session
                                    && source.publisher_id == preview.publisher
                            })
                    });
                }

                let mut eligible: Vec<(Duration, Source)> = if let Ok(cache) = state.previews.read() {
                    active.iter()
                        .filter(|source| !in_flight.contains(&source.session_id))
                        .filter_map(|source| {
                            let cache_age = cache.get(&source.session_id)
                                .filter(|preview| preview.publisher == source.publisher_id)
                                .map(|preview| preview.captured.elapsed());
                            let attempt_age = last_attempts.get(&source.session_id)
                                .filter(|(publisher, _)| *publisher == source.publisher_id)
                                .map(|(_, attempted)| attempted.elapsed());
                            if attempt_age.is_some_and(|age| age < PREVIEW_REFRESH_AFTER) {
                                return None;
                            }
                            match cache_age {
                                Some(age) if age < PREVIEW_REFRESH_AFTER => None,
                                Some(age) => Some((age, source.clone())),
                                None => Some((attempt_age.unwrap_or(Duration::MAX), source.clone())),
                            }
                        })
                        .collect()
                } else {
                    Vec::new()
                };
                // Refresh the stalest entries first so newly completed captures cannot
                // jump ahead of sources that have waited through several scheduler ticks.
                eligible.sort_by(|left, right| right.0.cmp(&left.0));
                let available = PREVIEW_CAPTURE_CONCURRENCY.saturating_sub(captures.len());
                for (_, source) in eligible.into_iter().take(available) {
                    let session_id = source.session_id.clone();
                    in_flight.insert(session_id.clone());
                    last_attempts.insert(
                        session_id.clone(),
                        (source.publisher_id, Instant::now()),
                    );
                    let capture_state = Arc::clone(&state);
                    captures.push(Box::pin(async move {
                        let result = tokio::time::timeout(
                            PREVIEW_CAPTURE_TIMEOUT,
                            capture(&capture_state, &source),
                        ).await;
                        (session_id, result)
                    }));
                }
            }
        }
    }
}

async fn capture(state: &MediaState, source: &Source) -> Result<Preview, ()> {
    let status = state.session_state(&source.session_id).await?;
    if status.status != "LIVE" || status.availability != "PLAYABLE" {
        return Err(());
    }
    let path = state.source_path(source).await?.ok_or(())?;
    let mut url =
        Url::parse(&format!("{}/{}/index.m3u8", state.hls_url(source)?, path)).map_err(|_| ())?;
    let mut playlist = manifest(state, url.clone()).await?;
    if let Some(variant) = find_variant_uri(&playlist) {
        url = resolve_reference(&url, variant, ".m3u8").ok_or(())?;
        playlist = manifest(state, url.clone()).await?;
    }
    let segment_url = playlist
        .lines()
        .rev()
        .find_map(|line| resolve_segment_url(&url, line.trim()))
        .or_else(|| find_segment_uri(&playlist).and_then(|uri| resolve_segment_url(&url, uri)))
        .ok_or(())?;
    let initialization = if segment_url.path().ends_with(".ts") {
        Vec::new()
    } else {
        let uri = playlist
            .lines()
            .filter_map(|line| line.trim().strip_prefix("#EXT-X-MAP:"))
            .find_map(uri_attribute)
            .ok_or(())?;
        fetch(
            state,
            resolve_reference(&url, uri, ".mp4").ok_or(())?,
            8 * 1024 * 1024,
        )
        .await?
    };
    let segment = fetch(state, segment_url, 8 * 1024 * 1024).await?;
    let bytes = media_frame_probe::preview_frame(initialization, segment)
        .await
        .ok_or(())?;
    if !state.matches_source(source).await? {
        return Err(());
    }
    Ok(Preview {
        bytes: bytes.into(),
        captured: Instant::now(),
        publisher: source.publisher_id,
        ttl: PREVIEW_MIN_CACHE_TTL,
    })
}
async fn manifest(state: &MediaState, url: Url) -> Result<String, ()> {
    let text = String::from_utf8(fetch(state, url, 128 * 1024).await?).map_err(|_| ())?;
    if text.lines().next().map(str::trim) != Some("#EXTM3U") {
        return Err(());
    }
    Ok(text)
}
async fn fetch(state: &MediaState, url: Url, limit: usize) -> Result<Vec<u8>, ()> {
    let response = state
        .client
        .get(url)
        .bearer_auth(&state.config.hls_secret)
        .send()
        .await
        .map_err(|_| ())?;
    if !response.status().is_success() {
        return Err(());
    }
    http_body::limited(response, limit).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cache_ttl_covers_a_full_refresh_queue() {
        let sessions: usize = 20;
        let waves = sessions.div_ceil(PREVIEW_CAPTURE_CONCURRENCY);
        let worst_sweep = (PREVIEW_CAPTURE_TIMEOUT + PREVIEW_POLL_INTERVAL) * waves as u32;
        let ttl = cache_ttl(sessions);
        assert!(ttl >= worst_sweep + PREVIEW_CACHE_MARGIN);

        let preview = Preview {
            bytes: Vec::<u8>::new().into(),
            captured: Instant::now() - Duration::from_secs(4),
            publisher: uuid::Uuid::nil(),
            ttl,
        };
        assert!(
            preview.is_fresh(),
            "a later capture wave stays available while refreshing"
        );
    }
}
