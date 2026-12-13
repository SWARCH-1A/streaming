use reqwest::{Client, StatusCode, Url};
use serde::Deserialize;

pub(crate) const ORIGINS_ENV: &str = "STREAMING_MEDIA_ORIGINS";

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct MediaOrigin {
    pub id: String,
    pub control_url: String,
    pub hls_url: String,
    pub capacity: i64,
}

pub(crate) fn from_env() -> Result<Vec<MediaOrigin>, &'static str> {
    match std::env::var(ORIGINS_ENV) {
        Ok(value) if !value.trim().is_empty() => parse(&value),
        Ok(_) | Err(std::env::VarError::NotPresent) => Ok(Vec::new()),
        Err(_) => Err("invalid STREAMING_MEDIA_ORIGINS"),
    }
}

fn parse(value: &str) -> Result<Vec<MediaOrigin>, &'static str> {
    let origins: Vec<MediaOrigin> =
        serde_json::from_str(value).map_err(|_| "invalid origin list")?;
    if !(1..=32).contains(&origins.len()) {
        return Err("configure between 1 and 32 media origins");
    }
    for (index, origin) in origins.iter().enumerate() {
        if !crate::config::valid_media_node_id(&origin.id)
            || !(1..=100).contains(&origin.capacity)
            || !valid_url(&origin.control_url, "https", "/")
            || !valid_url(&origin.hls_url, "https", "/")
            || origins[..index].iter().any(|other| {
                other.id == origin.id
                    || other.control_url.trim_end_matches('/')
                        == origin.control_url.trim_end_matches('/')
                    || other.hls_url.trim_end_matches('/') == origin.hls_url.trim_end_matches('/')
            })
        {
            return Err(
                "each media origin needs a unique ID and endpoints, TLS and a positive capacity",
            );
        }
    }
    Ok(origins)
}

fn valid_url(value: &str, scheme: &str, path: &str) -> bool {
    Url::parse(value).is_ok_and(|url| {
        url.scheme() == scheme
            && url.host_str().is_some()
            && url.username().is_empty()
            && url.password().is_none()
            && url.path() == path
            && url.query().is_none()
            && url.fragment().is_none()
    })
}

pub(crate) async fn control_reachable(
    client: &Client,
    control_url: &str,
    user: &str,
    password: &str,
) -> bool {
    client
        .get(format!("{}/v3/info", control_url.trim_end_matches('/')))
        .basic_auth(user, Some(password))
        .send()
        .await
        .is_ok_and(|response| response.status() == StatusCode::OK)
}
