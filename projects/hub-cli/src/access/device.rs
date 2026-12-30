use super::{
    Clock, Duration, Failure, Input, Port, SessionToken, SessionWriter, Write, io, login_io,
};
use crate::{
    api::models::{DeviceCode, DeviceToken},
    keys,
};
use serde::de::DeserializeOwned;
use url::form_urlencoded::Serializer;

const CODE: &str = "/api/auth/device/code";
const TOKEN: &str = "/api/auth/device/token";

fn post<T: DeserializeOwned>(c: &Port, path: &str, fields: &[(&str, &str)]) -> Result<T, Failure> {
    let body = Serializer::new(String::new())
        .append_pair("client_id", "winter-cli")
        .extend_pairs(fields.iter().copied())
        .finish();
    c.request("POST", path)
        .anonymous()
        .timeout(15)
        .header("Content-Type", "application/x-www-form-urlencoded")
        .body(body.into_bytes())
        .decode::<T>()
        .map(|answer| answer.value)
}

fn hostname() -> Result<String, Failure> {
    #[cfg(target_os = "linux")]
    let name = std::fs::read_to_string("/proc/sys/kernel/hostname").ok();
    #[cfg(not(target_os = "linux"))]
    let name = std::process::Command::new("/bin/hostname")
        .output()
        .ok()
        .filter(|o| o.status.success())
        .and_then(|o| String::from_utf8(o.stdout).ok());
    name.map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .ok_or_else(|| Failure::local("cannot read the hostname; supply --machine-name"))
}

// Only untyped device responses use OAuth error fields. A hub problem can
// carry similarly named extensions without changing its meaning.
fn device_error(error: &Failure) -> Option<(&str, Option<&str>)> {
    let Failure::Refusal(p) = error else {
        return None;
    };
    if !p.kind.is_empty() || p.raw.get("type").is_some() {
        return None;
    }
    Some((
        p.raw["error"].as_str()?,
        p.raw["error_description"].as_str(),
    ))
}

fn code_refused(error: Failure) -> Failure {
    match device_error(&error) {
        Some(("invalid_request", _)) => {
            Failure::local("--machine-name must be 1–64 printable characters")
        }
        Some(("slow_down", _)) => {
            Failure::local("too many login code requests; wait before trying again")
        }
        _ => super::exchange_refused(error),
    }
}

pub(super) fn run(
    i: &Input,
    c: &Port,
    session: &impl SessionWriter<Error = Failure>,
    clock: &dyn Clock,
) -> Result<String, Failure> {
    if i.has("paste") || i.has("no-browser") {
        return Err(Failure::usage("use --code without --paste or --no-browser"));
    }
    let name = i
        .arg("machine-name")
        .map_or_else(hostname, |s| Ok(s.to_owned()))?;
    let code: DeviceCode = post(c, CODE, &[("machine_name", &name)]).map_err(code_refused)?;
    if code.interval <= 0 || code.expires_in <= 0 {
        return Err(c.unreadable("POST", CODE));
    }
    eprintln!(
        "Open {} and enter {}",
        code.verification_uri, code.user_code
    );
    io::stderr().flush().map_err(login_io)?;
    let token = poll(clock, code.interval as u64, code.expires_in as u64, || {
        post(
            c,
            TOKEN,
            &[
                ("grant_type", "urn:ietf:params:oauth:grant-type:device_code"),
                ("device_code", &code.device_code),
            ],
        )
    })?;
    let base = c.base_url().trim_end_matches('/');
    let malformed = || c.unreadable("POST", TOKEN);
    match token {
        DeviceToken::Session(t) if t.kind == "session" => {
            session.update(Some(
                SessionToken::new(t.access_token).map_err(|_| malformed())?,
            ))?;
            Ok(format!("logged in to {base}"))
        }
        DeviceToken::Key(t)
            if t.kind == "key"
                && !t.tenant_id.is_empty()
                && t.access_token.starts_with("wfk_")
                && t.access_token.bytes().all(|b| b.is_ascii_graphic()) =>
        {
            keys::update(
                i,
                base,
                Some(keys::Installed {
                    tenant: t.tenant_id,
                    key_id: t.key.key_id,
                    name: t.key.name,
                    expires_at: t.key.expires_at,
                    value: t.access_token,
                }),
            )?;
            Ok(format!("installed access key for {base}"))
        }
        _ => Err(malformed()),
    }
}

fn poll(
    clock: &dyn Clock,
    mut interval: u64,
    lifetime: u64,
    mut request: impl FnMut() -> Result<DeviceToken, Failure>,
) -> Result<DeviceToken, Failure> {
    let start = clock.now();
    let lifetime = Duration::from_secs(lifetime);
    loop {
        clock
            .sleep(Duration::from_secs(interval).min(lifetime.saturating_sub(clock.now() - start)));
        if clock.now() - start >= lifetime {
            return Err(Failure::local("login code expired"));
        }
        let error = match request() {
            Ok(token) => return Ok(token),
            Err(error) => error,
        };
        match device_error(&error) {
            Some(("authorization_pending", _)) => (),
            Some(("slow_down", _)) => interval = interval.saturating_add(5),
            Some(("expired_token", _)) => return Err(Failure::local("login code expired")),
            Some(("invalid_grant", _)) => {
                return Err(Failure::local("login code already used or invalid"));
            }
            Some(("access_denied", description)) => {
                return Err(Failure::local(
                    description.unwrap_or("login denied").to_owned(),
                ));
            }
            _ => return Err(super::exchange_refused(error)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use fleet_cli_core::{Problem, clock::Frozen};
    use serde_json::json;
    #[test]
    fn slow_down_adds_five_seconds_to_each_subsequent_wait() {
        let clock = Frozen::new();
        let start = clock.now();
        let mut polls = vec![];
        let mut errors = [
            "slow_down",
            "authorization_pending",
            "slow_down",
            "expired_token",
        ]
        .into_iter();
        assert!(
            poll(&clock, 5, 600, || {
                polls.push(clock.elapsed_since(start).as_secs());
                Err(Failure::Refusal(Box::new(Problem {
                    status: 400,
                    raw: json!({"error":errors.next().unwrap()}),
                    detail: json!(null),
                    words: None,
                    operation: TOKEN.into(),
                    kind: String::new(),
                })))
            })
            .is_err()
        );
        assert_eq!(polls, [5, 15, 25, 40]);
    }
}
