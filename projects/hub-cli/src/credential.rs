use crate::{api, caller::Caller, keys::Installed};
use fleet_cli_core::{Client, Failure, Input, output};
use serde_json::json;

pub(crate) fn select(
    keys: Vec<Installed>,
    tenant: Option<&str>,
    named: Option<&str>,
) -> Result<Option<(String, String)>, Failure> {
    let mut candidates = keys.iter().filter(|key| {
        tenant.is_none_or(|t| key.tenant == t) && named.is_none_or(|n| key.name == n)
    });
    match (candidates.next(), candidates.next()) {
        (Some(key), None) => Ok(Some((key.name.clone(), key.value.clone()))),
        (None, _) if named.is_none() => Ok(None),
        (first, _) => {
            let reason = if first.is_some() {
                "several installed keys match; specify --tenant"
            } else {
                "no matching installed key"
            };
            let choices = keys
                .iter()
                .map(|key| format!("  {}  {}", key.tenant, key.name))
                .collect::<Vec<_>>()
                .join("\n");
            Err(Failure::usage(if choices.is_empty() {
                format!("{reason}; no keys installed for this hub")
            } else {
                format!("{reason}\ninstalled keys:\n{choices}")
            }))
        }
    }
}

pub(crate) fn whoami(
    i: &Input,
    client: &Client,
    caller: &Caller,
    selected: Option<&str>,
    session: bool,
) -> Result<String, Failure> {
    let port: api::ports::Access = client.port()?;
    // A session may switch to a key during the me request. Only the key's own
    // view identifies the automation identity separately from its owner.
    let me = selected.is_none().then(|| api::me(&port)).transpose()?;
    let reason = if let Some(name) = client.fallback_name() {
        format!("key {name} (sign-in lapsed)")
    } else if let Some(name) = selected {
        let source = if i.given("as-key") {
            "--as-key"
        } else if i.arg("as-key").is_some() {
            "WH_KEY"
        } else {
            "installed key"
        };
        format!("key {name} ({source})")
    } else if matches!(caller, Caller::Fleet(_)) {
        "fleet session".into()
    } else if session {
        "stored sign-in".into()
    } else {
        "no credential".into()
    };
    let Some(me) = me.filter(|_| client.fallback_name().is_none()) else {
        let presented = port
            .request("GET", "/api/keys/self")
            .decode::<api::models::PresentedKey>()?
            .value;
        let owner = presented.key.person;
        let tenant = presented.tenant;
        let actor = presented.key.acts_as;
        if i.has("json") {
            return Ok(output(&json!({
                "username": owner.name, "user_id": owner.user_id, "tenant": tenant,
                "credential": reason, "acts_as": actor
            })));
        }
        let person = format!("{} ({})", owner.name, owner.user_id);
        let acting = match actor {
            api::models::KeyActor::Identity(id) => {
                format!("identity {} ({}) for {person}", id.name, id.identity_id)
            }
            api::models::KeyActor::Person(_) => person,
        };
        return Ok(format!("{acting} via {reason}\ntenant: {tenant}"));
    };
    let me = me.value;
    let tenant = match client.tenant() {
        Some(id) if me.role.is_some() && me.tenants.iter().any(|t| t.tenant_id == id) => Some(id),
        Some(id) => return Err(Failure::local(format!("no tenant {id} you can enter"))),
        None => match me.tenants.as_slice() {
            [one] if me.role.is_some() => Some(one.tenant_id.as_str()),
            _ => None,
        },
    };
    if i.has("json") {
        return Ok(output(
            &json!({"username":me.username,"user_id":me.user_id,"tenant":tenant,"credential":reason}),
        ));
    }
    let target = tenant.unwrap_or(if me.tenants.len() > 1 {
        "choose with --tenant"
    } else {
        "none"
    });
    Ok(format!(
        "{} ({}) via {reason}\ntenant: {target}",
        me.username, me.user_id
    ))
}
