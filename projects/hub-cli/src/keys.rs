mod store;

use crate::{
    api::{
        models::{IssuedKey, KeyActor, KeyChoices, KeyView, PresentedKey},
        ports::Keys,
    },
    listing::{list, show},
    sessions::Sessions,
};
use fleet_cli_core::{Client, Failure, Input, output, segment};
use serde_json::{Value, json};
use std::io::{self, IsTerminal};
pub(crate) use store::{Installed, installed};

const KEYS: &str = "/api/keys";

pub(crate) fn run(
    i: &Input,
    client: &Client,
    sessions: &Sessions,
    base: &str,
    using_key: bool,
) -> Result<String, Failure> {
    let c: Keys = client.port()?;
    match i.command() {
        "key create" => {
            let body = new_key(i, &c)?;
            let answer = c.request("POST", KEYS).json(body).decode::<IssuedKey>()?;
            if i.has("install") {
                let name = install(i, &c, sessions, base, answer.value.value.clone())?;
                eprintln!("installed key {name}");
            }
            Ok(show(i, answer, |issued| issued.value.clone()))
        }
        "key list" => {
            let path = if i.has("all") {
                "/api/tenant/keys"
            } else {
                KEYS
            };
            let answer = c.request("GET", path).decode::<Vec<KeyView>>()?;
            Ok(show(i, answer, |keys| list(keys, "No keys.", line)))
        }
        "key revoke" => {
            let key = i.arg("key").ok_or_else(|| Failure::usage("missing key"))?;
            // Only a person has a personal listing. A key can revoke by ID under
            // the hub's separate tenant-wide grant, including after a session lapses.
            let keys = if using_key && key.starts_with("key_") {
                Vec::new()
            } else {
                match c.request("GET", KEYS).decode::<Vec<KeyView>>() {
                    Ok(answer) => answer.value,
                    Err(Failure::Refusal(p))
                        if client.fallback_name().is_some()
                            && p.kind == "people-only"
                            && key.starts_with("key_") =>
                    {
                        Vec::new()
                    }
                    Err(error) => return Err(error),
                }
            };
            let id = revoke_id(&keys, key)?;
            c.request("DELETE", format!("{KEYS}/{}", segment(id)?))
                .send()?;
            Ok(result(i, "revoked", id))
        }
        "key install" => {
            let name = install(i, &c, sessions, base, read_value()?)?;
            Ok(result(i, "installed", &name))
        }
        "key uninstall" => Ok(result(i, "uninstalled", &store::update(i, base, None)?)),
        _ => Err(Failure::usage("unknown key command")),
    }
}

fn result(i: &Input, action: &str, key: &str) -> String {
    if i.has("json") {
        output(&json!({(action): key}))
    } else {
        format!("{action} key {key}")
    }
}

fn line(key: &KeyView) -> String {
    let actor = match &key.acts_as {
        KeyActor::Person(p) => format!(
            "{} in {}",
            p.role.name,
            p.area
                .slug
                .as_ref()
                .or(p.area.project_id.as_ref())
                .unwrap_or(&p.area.kind)
        ),
        KeyActor::Identity(id) => format!("identity {}", id.name),
    };
    let state = if key.state == "expiring-soon" {
        "expiring soon"
    } else {
        &key.state
    };
    format!(
        "{} ({}) · {state} · {} as {actor} · expires {} · last used {}",
        key.name,
        key.key_id,
        key.person.name,
        key.expires_at,
        key.last_used_at.as_deref().unwrap_or("never")
    )
}

fn revoke_id<'a>(keys: &'a [KeyView], selector: &'a str) -> Result<&'a str, Failure> {
    // An issued ID disambiguates duplicate names. A name can itself look exactly like an ID.
    if keys.iter().any(|key| key.key_id == selector) {
        return Ok(selector);
    }
    if let Some(id) = live_id(keys, selector)? {
        return Ok(id);
    }
    // Managers may revoke another member's key by ID, outside their own listing.
    if selector.starts_with("key_") {
        return Ok(selector);
    }
    Err(Failure::local("no live key of that name"))
}

fn live_id<'a>(keys: &'a [KeyView], name: &str) -> Result<Option<&'a str>, Failure> {
    let mut live = keys
        .iter()
        .filter(|k| k.name == name && matches!(k.state.as_str(), "live" | "expiring-soon"));
    let key = live.next();
    if live.next().is_some() {
        return Err(Failure::local(
            "more than one live key has that name; revoke by key id",
        ));
    }
    Ok(key.map(|k| k.key_id.as_str()))
}

fn new_key(i: &Input, c: &Keys) -> Result<Value, Failure> {
    let name = i
        .arg("name")
        .ok_or_else(|| Failure::usage("missing name"))?
        .trim();
    let choices = || {
        c.request("GET", "/api/keys/choices")
            .decode::<KeyChoices>()
            .map(|a| a.value)
    };
    let actor = match (i.arg("role"), i.arg("identity"), i.arg("project")) {
        (Some(role), None, project) => {
            let choice = choices()?
                .roles
                .into_iter()
                .find(|r| r.role.role_id == role || r.role.name == role)
                .ok_or_else(|| Failure::local("role not available for this key"))?;
            let area = if let Some(project) = project {
                let id = choice
                    .areas
                    .iter()
                    .find(|a| {
                        a.project_id.as_deref() == Some(project)
                            || a.slug.as_deref() == Some(project)
                    })
                    .and_then(|a| a.project_id.as_ref())
                    .ok_or_else(|| Failure::local("project not available for this role"))?;
                json!({"kind":"project","project_id":id})
            } else {
                json!({"kind":"tenant"})
            };
            json!({"kind":"person","role_id":choice.role.role_id,"area":area})
        }
        (None, Some(identity), None) => {
            let choice = choices()?
                .identities
                .into_iter()
                .find(|id| id.identity_id == identity || id.name == identity)
                .ok_or_else(|| Failure::local("identity not available for this key"))?;
            json!({"kind":"identity","identity_id":choice.identity_id})
        }
        _ => return Err(Failure::usage("choose --role [--project] or --identity")),
    };
    let mut body = json!({"name":name,"acts_as":actor});
    if let Some(days) = i.arg("expires-days") {
        body["expires_in_days"] = json!(
            days.parse::<i64>()
                .map_err(|_| Failure::usage("invalid --expires-days"))?
        );
    }
    if i.has("replace") {
        let keys = c.request("GET", KEYS).decode::<Vec<KeyView>>()?.value;
        let id = live_id(&keys, name)?.ok_or_else(|| Failure::local("no live key of that name"))?;
        body["replaces"] = json!(id);
    }
    Ok(body)
}

fn read_value() -> Result<String, Failure> {
    let stdin = io::stdin();
    let value = if stdin.is_terminal() {
        rpassword::prompt_password("Access key: ")
    } else {
        let mut line = String::new();
        stdin.read_line(&mut line).map(|_| line)
    }
    .map_err(|_| Failure::local("could not read access key"))?;
    let value = value.trim();
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_graphic()) {
        return Err(Failure::local("invalid access key"));
    }
    Ok(value.to_owned())
}

fn install(
    i: &Input,
    c: &Keys,
    sessions: &Sessions,
    base: &str,
    value: String,
) -> Result<String, Failure> {
    let PresentedKey { key, tenant } = c
        .request("GET", "/api/keys/self")
        .anonymous()
        .header("Authorization", format!("Bearer {value}"))
        .decode::<PresentedKey>()?
        .value;
    let name = store::update(
        i,
        base,
        Some(Installed {
            tenant,
            key_id: key.key_id,
            name: key.name,
            expires_at: key.expires_at,
            value,
        }),
    )?;
    if sessions.bearer().is_some() {
        eprintln!("Commands still use your sign-in unless you name the key with --as-key {name}.");
    }
    Ok(name)
}
