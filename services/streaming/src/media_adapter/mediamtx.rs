use reqwest::StatusCode;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use uuid::Uuid;

use super::{MediaState, repository::Source};

#[derive(Deserialize)]
pub(super) struct PathInfo {
    #[serde(default)]
    pub online: bool,
    #[serde(default)]
    pub ready: bool,
    pub source: Option<PathSource>,
}
#[derive(Deserialize)]
pub(super) struct PathSource {
    pub id: Uuid,
    #[serde(rename = "type")]
    pub kind: String,
}

#[derive(Deserialize)]
struct PublisherInfo {
    id: Uuid,
    state: String,
    path: String,
}

#[derive(Deserialize)]
pub(super) struct SessionStatus {
    pub status: String,
    pub availability: String,
}

impl MediaState {
    fn origin(&self, id: &str) -> Result<&crate::media_origins::MediaOrigin, ()> {
        self.config
            .origins
            .iter()
            .find(|origin| origin.id == id)
            .ok_or(())
    }

    fn control_url(&self, id: Option<&str>) -> Result<&str, ()> {
        Ok(match id {
            Some(id) => self.origin(id)?.control_url.trim_end_matches('/'),
            None => &self.config.control_url,
        })
    }

    pub(super) fn hls_url(&self, source: &Source) -> Result<&str, ()> {
        Ok(match source.media_node_id.as_deref() {
            Some(id) => self.origin(id)?.hls_url.trim_end_matches('/'),
            None => &self.config.hls_url,
        })
    }

    async fn media_path(&self, path: &str, control_url: &str) -> Result<Option<PathInfo>, ()> {
        let response = self
            .client
            .get(format!("{control_url}/v3/paths/get/{path}"))
            .basic_auth(
                &self.config.control_user,
                Some(&self.config.control_password),
            )
            .send()
            .await
            .map_err(|_| ())?;
        if response.status() == StatusCode::NOT_FOUND {
            return Ok(None);
        }
        if response.status() != StatusCode::OK
            || response.content_length().is_some_and(|n| n > 65536)
        {
            return Err(());
        }
        serde_json::from_slice(
            &crate::adapters::outbound::http_body::limited(response, 65536).await?,
        )
        .map(Some)
        .map_err(|_| ())
    }
    pub(super) async fn source_path(&self, source: &Source) -> Result<Option<String>, ()> {
        // The secret path lives only in MediaMTX and transient request memory.
        // Recover it through the private Control API, bound to the authorized publisher/hash.
        let control_url = self.control_url(source.media_node_id.as_deref())?;
        for protocol in ["rtmp", "rtmps"] {
            let response = self
                .client
                .get(format!(
                    "{}/v3/{protocol}/conns/get/{}",
                    control_url, source.publisher_id
                ))
                .basic_auth(
                    &self.config.control_user,
                    Some(&self.config.control_password),
                )
                .send()
                .await
                .map_err(|_| ())?;
            if response.status() == StatusCode::NOT_FOUND {
                continue;
            }
            if response.status() != StatusCode::OK {
                return Err(());
            }
            let publisher: PublisherInfo = serde_json::from_slice(
                &crate::adapters::outbound::http_body::limited(response, 65536).await?,
            )
            .map_err(|_| ())?;
            if publisher.id != source.publisher_id || publisher.state != "publish" {
                return Ok(None);
            }
            let Some(key) = super::ingest_key(&publisher.path) else {
                return Ok(None);
            };
            let hash = Sha256::digest(key.as_bytes());
            if source
                .request_hash
                .as_slice()
                .ct_eq(hash.as_slice())
                .unwrap_u8()
                != 1
            {
                return Ok(None);
            }
            return Ok(self
                .media_path(&publisher.path, control_url)
                .await?
                .filter(|path| {
                    (path.online || path.ready)
                        && path.source.as_ref().is_some_and(|publisher| {
                            publisher.id == source.publisher_id
                                && matches!(publisher.kind.as_str(), "rtmpConn" | "rtmpsConn")
                        })
                })
                .map(|_| publisher.path));
        }
        Ok(None)
    }
    pub(super) async fn matches_source(&self, source: &Source) -> Result<bool, ()> {
        self.source_path(source).await.map(|path| path.is_some())
    }
    pub(super) async fn publisher_exists(
        &self,
        id: Uuid,
        origin: Option<&str>,
    ) -> Result<bool, ()> {
        // MediaMTX keeps RTMP and RTMPS connections in separate API collections.
        for protocol in ["rtmp", "rtmps"] {
            let response = self
                .client
                .get(format!(
                    "{}/v3/{protocol}/conns/get/{id}",
                    self.control_url(origin)?
                ))
                .basic_auth(
                    &self.config.control_user,
                    Some(&self.config.control_password),
                )
                .send()
                .await
                .map_err(|_| ())?;
            match response.status() {
                StatusCode::OK => return Ok(true),
                StatusCode::NOT_FOUND => {}
                _ => return Err(()),
            }
        }
        Ok(false)
    }
    pub(super) async fn kick(&self, id: Uuid, origin: Option<&str>) -> Result<(), ()> {
        for protocol in ["rtmp", "rtmps"] {
            let response = self
                .client
                .post(format!(
                    "{}/v3/{protocol}/conns/kick/{id}",
                    self.control_url(origin)?
                ))
                .basic_auth(
                    &self.config.control_user,
                    Some(&self.config.control_password),
                )
                .send()
                .await
                .map_err(|_| ())?;
            if response.status().is_success() {
                return Ok(());
            }
            if response.status() != StatusCode::NOT_FOUND {
                return Err(());
            }
        }
        // Only absence in both collections means the publisher is already gone.
        Ok(())
    }
    pub(super) async fn session_status(&self, session: &str) -> Result<String, ()> {
        self.session_state(session).await.map(|value| value.status)
    }
    pub(super) async fn session_state(&self, session: &str) -> Result<SessionStatus, ()> {
        let response = self
            .client
            .get(format!(
                "{}/api/streams/sessions/{session}",
                self.config.streaming_public_url
            ))
            .send()
            .await
            .map_err(|_| ())?;
        if response.status() == StatusCode::NOT_FOUND {
            return Ok(SessionStatus {
                status: "ENDED".to_owned(),
                availability: "OFFLINE".to_owned(),
            });
        }
        if response.status() != StatusCode::OK {
            return Err(());
        }
        let value: SessionStatus = serde_json::from_slice(
            &crate::adapters::outbound::http_body::limited(response, 65536).await?,
        )
        .map_err(|_| ())?;
        if !matches!(value.status.as_str(), "PREPARING" | "LIVE" | "ENDED") {
            return Err(());
        }
        Ok(value)
    }
}
