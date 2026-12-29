use super::Port;
use crate::api::models::{FlagsResponse, IdentityProjectView, IdentityView, RoleView};
use crate::listing::{list, show};
use fleet_cli_core::{Answer, DOOR_HEADER, Failure, Input, output, segment};
use serde_json::{Value, json};

const ROLES: &str = "/api/roles";
const IDENTITIES: &str = "/api/identities";

fn select<T>(
    mut rows: Answer<Vec<T>>,
    matches: impl Fn(&T) -> bool,
    label: &str,
) -> Result<Answer<T>, Failure> {
    let (index, value) = rows
        .value
        .into_iter()
        .enumerate()
        .find(|(_, row)| matches(row))
        .ok_or_else(|| Failure::local(format!("{label} not found")))?;
    let raw = rows.raw[index].take();
    Ok(Answer {
        value,
        text: raw.to_string(),
        raw,
    })
}

fn find_role<'a>(roles: &'a [RoleView], key: &str) -> Result<&'a RoleView, Failure> {
    roles
        .iter()
        .find(|r| r.role_id == key)
        .or_else(|| {
            roles
                .iter()
                .find(|r| r.name == key || r.builtin.as_deref() == Some(key))
        })
        .ok_or_else(|| Failure::local(format!("role '{key}' not found")))
}

pub(super) fn role(c: &Port, key: &str) -> Result<Answer<RoleView>, Failure> {
    let rows = c.request("GET", ROLES).decode::<Vec<RoleView>>()?;
    let id = find_role(&rows.value, key)?.role_id.clone();
    select(rows, |r| r.role_id == id, &format!("role '{key}'"))
}

fn identity(c: &Port, name: &str) -> Result<Answer<IdentityView>, Failure> {
    let rows = c.request("GET", IDENTITIES).decode::<Vec<IdentityView>>()?;
    select(rows, |r| r.name == name, &format!("identity '{name}'"))
}

fn role_line(r: &RoleView) -> String {
    format!(
        "{}  {}  revision={}  verbs: {}",
        r.name,
        r.role_id,
        r.revision,
        r.verbs.join(", ")
    )
}

fn identity_line(r: &IdentityView) -> String {
    let area = &r.grant.area;
    let scope = if area.kind == "project" {
        format!(
            "project {}",
            area.slug
                .as_deref()
                .or(area.project_id.as_deref())
                .unwrap_or("-")
        )
    } else {
        area.kind.clone()
    };
    format!(
        "{}  {}  role={}  {}  usable={}",
        r.name, r.identity_id, r.grant.role.name, scope, r.usable
    )
}

pub(super) fn project_id(c: &Port, project: &str) -> Result<String, Failure> {
    let project = c
        .request(
            "GET",
            format!("/api/identity-projects/{}", segment(project)?),
        )
        .decode::<IdentityProjectView>()?;
    Ok(project.value.project_id)
}

fn grant(i: &Input, c: &Port, body: &mut Value) -> Result<(), Failure> {
    if let Some(project) = i.arg("project") {
        body["area"] = json!({"kind":"project", "project_id":project_id(c, project)?});
    } else if i.command() == "identity create" || i.has("tenant-wide") {
        body["area"] = json!({"kind":"tenant"});
    }
    if let Some(key) = i.arg("role") {
        body["role_id"] = json!(role(c, key)?.value.role_id);
    }
    Ok(())
}

fn preflight(i: &Input, c: &Port) -> Result<(), Failure> {
    let changed = |keys: &[&str]| keys.iter().any(|key| i.given(key));
    if i.command() == "role edit" && !changed(&["name", "add", "remove"]) {
        return Err(Failure::usage("choose --name, --add or --remove"));
    }
    if i.has("tenant-wide") && i.arg("project").is_some() {
        return Err(Failure::usage("choose either --project or --tenant-wide"));
    }
    if i.command() == "identity edit" && !changed(&["name", "role", "project", "tenant-wide"]) {
        return Err(Failure::usage(
            "choose --name, --role, --project or --tenant-wide",
        ));
    }
    // Discovery can fail locally before the guarded route gets to answer.
    if !matches!(i.command(), "role list" | "role show") {
        require_access(c)?;
    }
    Ok(())
}

pub(super) fn require_access(c: &Port) -> Result<(), Failure> {
    let flags = c.request("GET", "/api/flags").decode::<FlagsResponse>()?;
    if flags.value.flags.get("project-access") == Some(&false) {
        return Err(Failure::local(
            "not available yet: it is behind the flag project-access, which is off",
        ));
    }
    Ok(())
}

pub(super) fn run(i: &Input, c: &Port) -> Result<String, Failure> {
    let arg = |key: &str| {
        i.arg(key)
            .ok_or_else(|| Failure::usage(format!("missing {key}")))
    };
    let mut body = json!({});
    if let Some(name) = i.arg("name") {
        body["name"] = json!(name);
    }
    preflight(i, c)?;
    match i.command() {
        "role list" => Ok(show(
            i,
            c.request("GET", ROLES).decode::<Vec<RoleView>>()?,
            |rows| list(rows, "no roles", role_line),
        )),
        "role show" => Ok(show(i, role(c, arg("role")?)?, role_line)),
        "role create" | "role edit" => {
            let request = if i.command() == "role create" {
                body["verbs"] = json!(i.many("verb"));
                c.request("POST", ROLES)
            } else {
                for key in ["add", "remove"] {
                    if i.given(key) {
                        body[key] = json!(i.many(key));
                    }
                }
                let current = role(c, arg("role")?)?.value;
                c.request("PATCH", format!("{ROLES}/{}", segment(&current.role_id)?))
                    .header("If-Match", current.revision)
            };
            Ok(show(
                i,
                request
                    .header(DOOR_HEADER, "cli")
                    .json(body)
                    .decode::<RoleView>()?,
                role_line,
            ))
        }
        "role move" => {
            let roles = c.request("GET", ROLES).decode::<Vec<RoleView>>()?;
            let from = find_role(&roles.value, arg("from_role")?)?;
            let to = find_role(&roles.value, arg("to_role")?)?;
            let result = c
                .request("POST", format!("{ROLES}/{}/moves", segment(&from.role_id)?))
                .header(DOOR_HEADER, "cli")
                .json(json!({"to_role_id":to.role_id}))
                .send()?;
            Ok(if i.has("json") {
                output(&result)
            } else {
                format!("moved holders of {} to {}", from.name, to.name)
            })
        }
        "role delete" => {
            let current = role(c, arg("role")?)?.value;
            c.request("DELETE", format!("{ROLES}/{}", segment(&current.role_id)?))
                .header(DOOR_HEADER, "cli")
                .send()?;
            Ok(if i.has("json") {
                output(&json!({"role_id":current.role_id,"deleted":true}))
            } else {
                format!("deleted role {}", current.name)
            })
        }
        "identity list" => Ok(show(
            i,
            c.request("GET", IDENTITIES).decode::<Vec<IdentityView>>()?,
            |rows| list(rows, "no identities", identity_line),
        )),
        "identity show" => Ok(show(i, identity(c, arg("identity")?)?, |r| {
            let uses = list(&r.used_by, "none", |u| {
                format!("{}  {}  {}", u.kind, u.name, u.id)
            });
            format!("{}\nused by: {uses}", identity_line(r))
        })),
        "identity create" | "identity edit" => {
            grant(i, c, &mut body)?;
            let request = if i.command() == "identity create" {
                c.request("POST", IDENTITIES)
            } else {
                let id = identity(c, arg("identity")?)?.value.identity_id;
                c.request("PATCH", format!("{IDENTITIES}/{}", segment(&id)?))
            };
            Ok(show(
                i,
                request
                    .header(DOOR_HEADER, "cli")
                    .json(body)
                    .decode::<IdentityView>()?,
                identity_line,
            ))
        }
        "identity delete" => {
            let name = arg("identity")?;
            let id = identity(c, name)?.value.identity_id;
            c.request("DELETE", format!("{IDENTITIES}/{}", segment(&id)?))
                .header(DOOR_HEADER, "cli")
                .send()?;
            Ok(if i.has("json") {
                output(&json!({"identity_id":id,"deleted":true}))
            } else {
                format!("deleted identity {name}")
            })
        }
        _ => Err(Failure::usage("unknown grant command")),
    }
}
