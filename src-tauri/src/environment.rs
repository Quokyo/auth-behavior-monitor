//! Only the built-in picker chooses a deployment. External pages never receive a handle
//! to it or to the engine. A redirect is a different server, even on the first request.
use std::time::Duration;

use serde::{de::DeserializeOwned, Deserialize};
use url::Url;

pub type Result<T> = std::result::Result<T, &'static str>;
pub const ROLES: [&str; 3] = ["console", "shop", "office"];
pub const OFFLINE: &str =
    "Сервер не ответил. Проверьте сеть, адрес и сертификат. Среда не переключалась.";
const BAD_ADDRESS: &str = "Введите адрес HTTPS с доменным именем, без пути, параметров и пароля.";
const BAD_SERVER: &str =
    "Адрес не совпадает с конфигурацией служб «Контура входа». Уточните адрес у администратора.";

#[derive(Clone, Debug, PartialEq)]
pub struct Environment {
    pub remote: bool,
    pub origins: [Url; 3],
}

#[derive(Deserialize)]
struct Identity {
    service: String,
    remote: bool,
    origins: Origins,
}

#[derive(Deserialize)]
struct Origins {
    console: String,
    shop: String,
    office: String,
}

pub fn client(seconds: u64) -> ureq::Agent {
    ureq::Agent::config_builder()
        .max_redirects(0)
        .proxy(None)
        .timeout_global(Some(Duration::from_secs(seconds)))
        .build()
        .new_agent()
}

pub fn fetch<T: DeserializeOwned>(client: &ureq::Agent, origin: &Url, path: &str) -> Option<T> {
    let url = origin.join(path).ok()?;
    let mut response = client
        .get(url.as_str())
        .header("Accept", "application/json")
        .call()
        .ok()?;
    if response.status() != 200 {
        return None;
    }
    let bytes = response
        .body_mut()
        .with_config()
        .limit(65_536)
        .read_to_vec()
        .ok()?;
    serde_json::from_slice(&bytes).ok()
}

fn https_origin(value: &str) -> Result<Url> {
    let raw = value.strip_prefix("https://").ok_or(BAD_ADDRESS)?;
    let authority = raw.strip_suffix('/').unwrap_or(raw);
    if value.len() > 255
        || authority.is_empty()
        || authority.contains(['/', '\\', '@', '#', '?', '%'])
        || authority.ends_with(':')
        || authority
            .chars()
            .any(|c| c.is_control() || c.is_whitespace())
    {
        return Err(BAD_ADDRESS);
    }
    let parsed = Url::parse(value).map_err(|_| BAD_ADDRESS)?;
    let name = parsed.domain().ok_or(BAD_ADDRESS)?;
    if !name.contains('.')
        || parsed.port() == Some(0)
        || [
            "localhost",
            "local",
            "internal",
            "localdomain",
            "lan",
            "home",
            "invalid",
        ]
        .contains(&name.rsplit('.').next().unwrap_or(""))
        || name.split('.').any(|label| {
            label.is_empty()
                || label.len() > 63
                || label.starts_with('-')
                || label.ends_with('-')
                || !label
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
    {
        return Err(BAD_ADDRESS);
    }
    Ok(parsed)
}

impl Environment {
    pub fn local(port: u16) -> Self {
        Self {
            remote: false,
            origins: std::array::from_fn(|i| {
                Url::parse(&format!("http://127.0.0.1:{}/", port + i as u16)).unwrap()
            }),
        }
    }

    pub fn remote(value: &str) -> Result<Self> {
        let console = https_origin(value)?;
        let identity = fetch(&client(10), &console, "/api/state").ok_or(OFFLINE)?;
        Self::from_identity(&console, 0, identity)
    }

    fn from_identity(address: &Url, role: usize, identity: Identity) -> Result<Self> {
        let Origins {
            console,
            shop,
            office,
        } = identity.origins;
        let origins = [
            https_origin(&console)?,
            https_origin(&shop)?,
            https_origin(&office)?,
        ];
        if !identity.remote
            || identity.service != ROLES[role]
            || *address != origins[role]
            || origins[0] == origins[1]
            || origins[0] == origins[2]
            || origins[1] == origins[2]
        {
            return Err(BAD_SERVER);
        }
        Ok(Self {
            remote: true,
            origins,
        })
    }

    pub fn verify(&self, role: usize) -> Result<()> {
        if self.remote {
            let address = &self.origins[role];
            let identity = fetch(&client(10), address, "/api/state").ok_or(OFFLINE)?;
            if Self::from_identity(address, role, identity)? != *self {
                return Err(BAD_SERVER);
            }
        }
        Ok(())
    }

    pub fn label(&self, role: usize) -> String {
        self.origins[role].origin().ascii_serialization()
    }

    pub fn popup(&self, url: &Url) -> Option<usize> {
        self.origins.iter().position(|origin| origin == url)
    }

    pub fn navigation(&self, role: usize, url: &Url) -> bool {
        let origin = &self.origins[role];
        url.origin() == origin.origin()
            && matches!(url.scheme(), "http" | "https")
            && url.username().is_empty()
            && url.password().is_none()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const CONSOLE: &str = "https://console.example.org";

    fn identity() -> Identity {
        Identity {
            service: "console".to_owned(),
            remote: true,
            origins: Origins {
                console: CONSOLE.to_owned(),
                shop: "https://shop.example.org".to_owned(),
                office: "https://office.example.org".to_owned(),
            },
        }
    }

    #[test]
    fn only_a_bare_https_domain_is_a_remote_console() {
        let url = https_origin("https://example.org:8443/").unwrap();
        assert_eq!(url.port(), Some(8443));
        for value in [
            "http://example.org",
            "https://localhost",
            "https://tauri.localhost",
            "https://local.lan",
            "https://127.0.0.1",
            "https://[::1]",
            "https://2130706433",
            "https://example.org:0",
            "https://example.org?token",
            "https://example.org/#x",
            "https://a:b@example.org",
            "https://@example.org",
            "https://example.org/../",
            "https://example.org\\other",
            "https://example.org//",
            "https://x.\norg",
            "file:///example.org",
            "tauri://localhost",
        ] {
            assert!(https_origin(value).is_err(), "{value}");
        }
    }

    #[test]
    fn service_must_recognize_its_own_address_and_deployment() {
        let address = https_origin(CONSOLE).unwrap();
        let same = Environment::from_identity(&address, 0, identity()).unwrap();
        assert_eq!(same.label(0), CONSOLE);
        assert!(Environment::from_identity(&address, 1, identity()).is_err());
        let mut info = identity();
        info.remote = false;
        assert!(Environment::from_identity(&address, 0, info).is_err());
        let mut info = identity();
        info.origins.console = "https://other.example.org".into();
        assert!(Environment::from_identity(&address, 0, info).is_err());
        let mut info = identity();
        info.origins.office = info.origins.shop.clone();
        assert!(Environment::from_identity(&address, 0, info).is_err());
        let mut info = identity();
        info.origins.shop = "http://127.0.0.1:8741".into();
        assert!(Environment::from_identity(&address, 0, info).is_err());
    }

    #[test]
    fn external_pages_do_not_navigate_across_workspaces() {
        let env = Environment::local(8740);
        let url = |value| Url::parse(value).unwrap();
        assert!(env.navigation(0, &url("http://127.0.0.1:8740/#events")));
        assert!(!env.navigation(0, &url("http://127.0.0.1:8741/")));
        assert!(!env.navigation(0, &url("http://a@127.0.0.1:8740/")));
        assert!(!env.navigation(0, &url("tauri://localhost/")));
        assert!(!env.navigation(0, &url("https://example.org/")));
        assert_eq!(env.popup(&url("http://127.0.0.1:8742/")), Some(2));
        assert_eq!(env.popup(&url("http://127.0.0.1:8742/?invitation=1")), None);
        assert_eq!(env.popup(&url("file:///sample")), None);
    }
}
