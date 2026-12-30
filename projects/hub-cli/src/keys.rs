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
use std::io::{self, IsTerminal, Write};
pub(crate) use store::{Installed, installed, update};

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
            let (mut body, namesake) = new_key(i, &c)?;
            let issue = |body| c.request("POST", KEYS).json(body).decode::<IssuedKey>();
            // A forbidden ID must never fall through to an allowed role of the same name.
            let answer = match namesake {
                Some(id) => match issue(body.clone()) {
                    Err(Failure::Refusal(p))
                        if p.status == 404
                            && p.kind == "grant-refused"
                            && p.raw["missing_actor"] == true =>
                    {
                        let field = if i.arg("identity").is_some() {
                            "identity_id"
                        } else {
                            "role_id"
                        };
                        body["acts_as"][field] = json!(id);
                        issue(body)
                    }
                    result => result,
                },
                None => issue(body),
            }
            .map_err(grant_refusal)?;
            if i.has("install") {
                match install(i, &c, sessions, base, answer.value.value.clone()) {
                    Ok(name) => eprintln!("installed key {name}"),
                    Err(error) => {
                        // Issuance already committed. This is the only copy of the value.
                        let id = answer.value.key.key_id.clone();
                        let issued = show(i, answer, |issued| issued.value.clone());
                        writeln!(io::stdout().lock(), "{issued}").map_err(|_| {
                            Failure::local(format!(
                                "created key {id} but could not print or install it"
                            ))
                        })?;
                        return Err(Failure::local(format!(
                            "created key {id} but could not install it: {}",
                            error.message()
                        )));
                    }
                }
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
            let id = revoke(&c, &keys, key)?;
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

fn grant_refusal(error: Failure) -> Failure {
    if let Failure::Refusal(p) = &error
        && matches!(p.kind.as_str(), "permission-required" | "may-not-act-as")
        && let (Some(verb), Some(area)) = (p.raw["verb"].as_str(), p.raw["area"].as_str())
    {
        let reason = if p.kind == "may-not-act-as" {
            "cannot act as this identity"
        } else {
            "permission required"
        };
        return Failure::local(format!("{reason}: needs {verb} in {area}"));
    }
    error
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

fn revoke<'a>(c: &Keys, keys: &'a [KeyView], selector: &'a str) -> Result<&'a str, Failure> {
    let delete = |id: &str| {
        c.request("DELETE", format!("{KEYS}/{}", segment(id)?))
            .send()
    };
    let possible_id = selector.strip_prefix("key_").is_some_and(|suffix| {
        suffix.len() == 26
            && matches!(suffix.as_bytes()[0], b'0'..=b'7')
            && suffix
                .bytes()
                .all(|b| b"0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains(&b))
    });
    let named = keys.iter().any(|k| k.name == selector);
    // Listings omit old ended keys. DELETE remains authoritative even for those IDs.
    if possible_id || (selector.starts_with("key_") && !named) {
        match delete(selector) {
            Ok(_) => return Ok(selector),
            Err(Failure::Refusal(p))
                if named
                    && p.status == 404
                    && p.kind == "grant-refused"
                    && !keys.iter().any(|k| k.key_id == selector) =>
            {
                // The same 404 hides unauthorized IDs. Ask the hub to check absence
                // and the personal name match atomically, never DELETE the namesake directly.
                let Some(id) = live_id(keys, selector)? else {
                    return Err(Failure::Refusal(p));
                };
                c.request("DELETE", format!("{KEYS}/{}", segment(selector)?))
                    .query("named_key_id", id)
                    .send()?;
                return Ok(id);
            }
            Err(error) => return Err(error),
        }
    }
    let id = live_id(keys, selector)?.ok_or_else(|| Failure::local("no live key of that name"))?;
    delete(id)?;
    Ok(id)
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

fn new_key(i: &Input, c: &Keys) -> Result<(Value, Option<String>), Failure> {
    let mut namesake = None;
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
            // Choices are filtered by reach. Only the POST can judge an explicit grant.
            let choices = choices()?;
            let named = choices
                .roles
                .iter()
                .find(|r| r.role.name == role)
                .map(|r| r.role.role_id.as_str());
            let role_id = if choices.roles.iter().any(|r| r.role.role_id == role) {
                role
            } else if role.starts_with("rol_") {
                namesake = named.map(str::to_owned);
                role
            } else {
                named.ok_or_else(|| Failure::local("role not available for this key"))?
            };
            let area = if let Some(project) = project {
                let id = choices
                    .roles
                    .iter()
                    .flat_map(|r| &r.areas)
                    .find(|a| {
                        a.project_id.as_deref() == Some(project)
                            || a.slug.as_deref() == Some(project)
                    })
                    .and_then(|a| a.project_id.as_deref())
                    .or_else(|| project.starts_with("proj_").then_some(project))
                    .ok_or_else(|| Failure::local("project not available for this role"))?;
                json!({"kind":"project","project_id":id})
            } else {
                json!({"kind":"tenant"})
            };
            json!({"kind":"person","role_id":role_id,"area":area})
        }
        (None, Some(identity), None) => {
            let choices = choices()?;
            let named = choices
                .identities
                .iter()
                .find(|id| id.name == identity)
                .map(|id| id.identity_id.as_str());
            let id = if choices
                .identities
                .iter()
                .any(|id| id.identity_id == identity)
            {
                identity
            } else if identity.starts_with("aid_") {
                namesake = named.map(str::to_owned);
                identity
            } else {
                named.ok_or_else(|| Failure::local("identity not available for this key"))?
            };
            json!({"kind":"identity","identity_id":id})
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
    Ok((body, namesake))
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
