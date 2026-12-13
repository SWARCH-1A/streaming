use std::{collections::HashMap, env, net::SocketAddr};

use hmac::{Hmac, KeyInit, Mac};
use sha2::Sha256;

use crate::media_origins::{self, MediaOrigin};

pub(super) struct MediaConfig {
    pub database_url: String,
    pub db_max_connections: u32,
    pub run_migrations: bool,
    pub bind_addr: SocketAddr,
    pub hls_bind_addr: SocketAddr,
    pub streaming_url: String,
    pub streaming_public_url: String,
    pub streaming_token: String,
    pub control_url: String,
    pub control_user: String,
    pub control_password: String,
    pub hls_url: String,
    pub hls_secret: String,
    pub auth_header: String,
    pub origins: Vec<MediaOrigin>,
    pub origin_auth_headers: HashMap<String, String>,
    pub max_open_dead_letters: i64,
    pub recording_enabled: bool,
}

impl MediaConfig {
    pub fn from_env() -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let production = match required("STREAMING_ENV")?.as_str() {
            "production" => true,
            "development" => false,
            _ => return Err("invalid STREAMING_ENV".into()),
        };
        let database_url = required("MEDIA_DATABASE_URL")?;
        if production {
            crate::config::require_postgres_tls("MEDIA_DATABASE_URL", &database_url)?;
        }
        // Self-calls reach the same listeners as network clients. Their scheme
        // must match TLS even when certificates are enabled in development.
        let streaming_tls = production
            || env::var_os("STREAMING_TLS_CERT_FILE").is_some()
            || env::var_os("STREAMING_TLS_KEY_FILE").is_some();
        let streaming_url = http_url("MEDIA_STREAMING_URL", streaming_tls)?;
        let streaming_public_url = http_url("MEDIA_STREAMING_PUBLIC_URL", streaming_tls)?;
        let control_url = http_url("MEDIA_CONTROL_URL", production)?;
        let hls_url = http_url("MEDIA_HLS_URL", false)?;
        let streaming_token = secret("MEDIA_STREAMING_TOKEN")?;
        let control_user = required("MEDIA_CONTROL_USER")?;
        let control_password = secret("MEDIA_CONTROL_PASSWORD")?;
        let hls_secret = secret("MEDIA_HLS_SECRET")?;
        let auth_token = secret("MEDIA_AUTH_TOKEN")?;
        if !auth_token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        {
            return Err("MEDIA_AUTH_TOKEN must use URL-safe letters, digits, '-' or '_'".into());
        }
        let origins = media_origins::from_env()?;
        let auth_header = basic_header(&auth_token)?;
        let origin_auth_headers = origins
            .iter()
            .map(|origin| {
                let mut mac = Hmac::<Sha256>::new_from_slice(auth_token.as_bytes())?;
                mac.update(b"vault-tv/media-origin/v1:");
                mac.update(origin.id.as_bytes());
                let token: String = mac
                    .finalize()
                    .into_bytes()
                    .iter()
                    .map(|byte| format!("{byte:02x}"))
                    .collect();
                Ok((origin.id.clone(), basic_header(&token)?))
            })
            .collect::<Result<_, Box<dyn std::error::Error + Send + Sync>>>()?;
        let db_max_connections = value("MEDIA_DB_MAX_CONNECTIONS", "8").parse()?;
        let max_open_dead_letters = value("MEDIA_MAX_OPEN_DEAD_LETTERS", "10000").parse()?;
        if db_max_connections == 0 || max_open_dead_letters <= 0 {
            return Err("database pool and dead-letter capacity must be positive".into());
        }
        let run_migrations = value("MEDIA_RUN_MIGRATIONS", "false").parse()?;
        if production && run_migrations {
            return Err("production migrations must run as a one-shot command".into());
        }
        Ok(Self {
            database_url,
            db_max_connections,
            run_migrations,
            bind_addr: value("MEDIA_BIND_ADDR", "0.0.0.0:8090").parse()?,
            hls_bind_addr: value("MEDIA_HLS_BIND_ADDR", "0.0.0.0:8888").parse()?,
            streaming_url,
            streaming_public_url,
            streaming_token,
            control_url,
            control_user,
            control_password,
            hls_url,
            hls_secret,
            auth_header,
            origins,
            origin_auth_headers,
            max_open_dead_letters,
            recording_enabled: value("MEDIA_RECORDING_ENABLED", "false").parse()?,
        })
    }
}

fn basic_header(token: &str) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    let request = reqwest::Client::new()
        .get("http://localhost/")
        .basic_auth("mediamtx", Some(token))
        .build()?;
    Ok(request
        .headers()
        .get(reqwest::header::AUTHORIZATION)
        .ok_or("cannot configure authentication")?
        .to_str()?
        .to_owned())
}

fn value(name: &str, default: &str) -> String {
    env::var(name).unwrap_or_else(|_| default.to_owned())
}
fn required(name: &str) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    env::var(name)
        .ok()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| format!("missing {name}").into())
}
fn secret(name: &str) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    let value = required(name)?;
    if value.len() < 32 || value.chars().any(char::is_control) {
        return Err(format!("{name} must contain at least32 bytes and no controls").into());
    }
    Ok(value)
}
fn http_url(name: &str, https: bool) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    validate_http_url(name, &required(name)?, https)
}

fn validate_http_url(
    name: &str,
    value: &str,
    https: bool,
) -> Result<String, Box<dyn std::error::Error + Send + Sync>> {
    let url = reqwest::Url::parse(value)?;
    if !matches!(url.scheme(), "http" | "https")
        || (https && url.scheme() != "https")
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(format!("invalid {name}").into());
    }
    Ok(value.trim_end_matches('/').to_owned())
}

#[cfg(test)]
mod tests {
    use super::validate_http_url;

    #[test]
    fn tls_listeners_require_https_even_for_loopback_self_calls() {
        for url in [
            "http://127.0.0.1:8091",
            "http://[::1]:8091",
            "http://localhost:8091",
        ] {
            assert!(validate_http_url("test", url, true).is_err());
            assert!(validate_http_url("test", url, false).is_ok());
        }
        for url in [
            "http://streaming:8091",
            "http://127.0.0.1.example:8091",
            "http://localhost@remote:8091",
            "http://127.0.0.1:8091?token=x",
        ] {
            assert!(validate_http_url("test", url, true).is_err());
        }
        for url in [
            "https://live:8091",
            "https://live:8080",
            "https://localhost:8091",
            "https://127.0.0.1:8080",
            "https://[::1]:8091",
        ] {
            assert!(validate_http_url("test", url, true).is_ok());
        }
    }

    #[test]
    fn self_call_urls_reject_embedded_credentials_and_invalid_transports() {
        for url in [
            "ftp://live:8091",
            "https://user:password@live:8091",
            "https://live:8091?token=x",
            "https://live:8091#fragment",
        ] {
            for tls in [false, true] {
                assert!(validate_http_url("test", url, tls).is_err());
            }
        }
    }
}
