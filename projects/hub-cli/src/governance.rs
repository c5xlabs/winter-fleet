mod grants;

use crate::api::models::{
    HubAdminView, InvitationCreateResponse, InvitationListResponse, InvitationView, MemberView,
    MemberWork, TenantDeletionResponse, TenantView, VerbView,
};
use crate::api::ports::Governance as Port;
use crate::listing::{list as listing, show};
use fleet_cli_core::{Failure, Input, output, segment};
use serde_json::json;
use std::io::{self, Write};

const TENANTS: &str = "/api/admin/tenants";
const MEMBERS: &str = "/api/members";
const ADMINS: &str = "/api/admin/hub-admins";
const INVITES: &str = "/api/invitations";

// Nonmember hub administrators can invite by ID without catalogue access.
// An ID-shaped name is also legal. Only a definitive target refusal permits
// a second write, and only if the catalogue resolves a different role ID.
fn with_invitation_role<T>(
    c: &Port,
    key: &str,
    submit: impl Fn(&str) -> Result<T, Failure>,
) -> Result<(T, String), Failure> {
    if key.starts_with("rol_") {
        match submit(key) {
            Ok(answer) => return Ok((answer, key.to_owned())),
            Err(Failure::Refusal(problem))
                if problem.status == 404 && problem.kind == "grant-refused" =>
            {
                let Ok(role) = grants::role(c, key) else {
                    return Err(Failure::Refusal(problem));
                };
                if role.value.role_id == key {
                    return Err(Failure::Refusal(problem));
                }
                return Ok((submit(&role.value.role_id)?, role.value.name));
            }
            Err(error) => return Err(error),
        }
    }
    let role = grants::role(c, key)?.value;
    Ok((submit(&role.role_id)?, role.name))
}

pub(crate) fn run(i: &Input, c: &Port) -> Result<String, Failure> {
    let arg = |key: &str| {
        i.arg(key)
            .ok_or_else(|| Failure::usage(format!("missing {key}")))
    };
    let cmd = i.command();
    if cmd.starts_with("role ") || cmd.starts_with("identity ") {
        return grants::run(i, c);
    }
    if cmd == "member revoke"
        && ["hand-to", "project", "tenant-role"]
            .iter()
            .filter(|key| i.given(key))
            .count()
            > 1
    {
        return Err(Failure::usage(
            "choose only one of --project, --tenant-role or --hand-to",
        ));
    }
    // Keep legacy tenant-wide requests usable against hubs without access discovery.
    let custom_role = matches!(cmd, "member grant" | "invite create")
        && !matches!(arg("role")?, "guest" | "contributor" | "admin");
    if custom_role || cmd == "invite edit" || i.given("project") || i.has("tenant-role") {
        grants::require_access(c)?;
    }
    let project = i
        .arg("project")
        .map(|key| {
            if cmd == "invite create" && key.strip_prefix("proj_").is_some_and(|id| id.len() == 26)
            {
                Ok(key.to_owned())
            } else {
                grants::project_id(c, key)
            }
        })
        .transpose()?;
    Ok(match cmd {
        "tenant list" => show(
            i,
            c.request("GET", TENANTS).decode::<Vec<TenantView>>()?,
            |rows| {
                listing(rows, "no tenants", |r| {
                    let id = text(&r.tenant_id);
                    let name = text(&r.name);
                    if r.state == "deleting" {
                        format!(
                            "{id}  {name}  deleting since {}",
                            text(r.closed_at.as_deref().unwrap_or_default())
                        )
                    } else {
                        format!(
                            "{id}  {name}  open  created_at={}  by {}",
                            text(&r.created_at),
                            text(&r.created_by)
                        )
                    }
                })
            },
        ),
        "tenant create" => {
            let answer = c
                .request("POST", TENANTS)
                .header(fleet_cli_core::DOOR_HEADER, "cli")
                .json(json!({"name":arg("name")?,"admin_user_id":i.arg("admin")}))
                .decode::<TenantView>()?;
            show(i, answer, |r| {
                let admin = i
                    .arg("admin")
                    .map(|a| format!(" — {a} is its admin"))
                    .unwrap_or_default();
                format!(
                    "created tenant {}  {}{admin}",
                    text(&r.tenant_id),
                    text(&r.name)
                )
            })
        }
        "tenant rename" => {
            let answer = c
                .request(
                    "PATCH",
                    format!("{TENANTS}/{}", segment(arg("tenant_id")?)?),
                )
                .json(json!({"name":arg("name")?}))
                .decode::<TenantView>()?;
            show(i, answer, |r| {
                format!(
                    "tenant {} is now named {}",
                    text(&r.tenant_id),
                    text(&r.name)
                )
            })
        }
        "tenant delete" => {
            let id = arg("tenant_id")?;
            let path = format!("{TENANTS}/{}", segment(id)?);
            if !i.has("yes") {
                confirm(id)?;
            }
            match c.request("DELETE", path).decode::<TenantDeletionResponse>() {
                Err(Failure::Refusal(p)) if p.kind == "tenant-deleted" => {
                    if i.has("json") {
                        output(&json!({"tenant_id":id,"state":"deleted","rows_removed":null}))
                    } else {
                        format!("tenant {id} was already deleted")
                    }
                }
                other => show(i, other?, |r| {
                    if r.state == "deleting" {
                        format!(
                            "tenant {id} is closed and its deletion is underway; the hub finishes it in the background — 'winter hub tenant list' shows it until it is gone"
                        )
                    } else {
                        let removed = r
                            .rows_removed
                            .map(|n| n.to_string())
                            .unwrap_or_else(|| "null".into());
                        format!("deleted tenant {id} — {removed} rows removed")
                    }
                }),
            }
        }
        "verb list" => show(
            i,
            c.request("GET", "/api/verbs").decode::<Vec<VerbView>>()?,
            |verbs| {
                listing(verbs, "no verbs", |v| {
                    format!("{}  {}  {}", v.verb, v.held_in, v.help)
                })
            },
        ),
        "member work" | "handover" => {
            let request = if cmd == "member work" {
                c.request(
                    "GET",
                    format!("{MEMBERS}/{}/work", segment(arg("user_id")?)?),
                )
            } else {
                c.request("POST", "/api/handovers")
                    .header(fleet_cli_core::DOOR_HEADER, "cli")
                    .json(json!({"from_user_id":arg("from_user")?,"to_user_id":arg("to_user")?}))
            };
            show(i, request.decode::<MemberWork>()?, |w| {
                let mut line = format!("chunks: {}  cadences: {}", w.chunks, w.cadences);
                if w.sentinels > 0 {
                    line.push_str(&format!("  sentinels: {}", w.sentinels));
                }
                line
            })
        }
        "admin carry-over" => {
            let tenant = arg("tenant")?;
            let user = arg("user_id")?;
            c.request("POST", format!("{TENANTS}/{}/carry-over", segment(tenant)?))
                .header(fleet_cli_core::DOOR_HEADER, "cli")
                .json(json!({"user_id":user}))
                .send()?;
            if i.has("json") {
                output(&json!({"tenant_id":tenant,"user_id":user,"carried_over":true}))
            } else {
                format!("assigned carried-over work in {tenant} to {user}")
            }
        }
        "member list" => show(
            i,
            {
                let mut request = c.request("GET", MEMBERS);
                if let Some(id) = &project {
                    request = request.query("project", id);
                }
                request.decode::<Vec<MemberView>>()?
            },
            |rows| {
                listing(rows, "no members", |r| {
                    let role = project
                        .as_ref()
                        .and_then(|id| {
                            r.grants
                                .as_ref()?
                                .iter()
                                .find(|g| g.area.project_id.as_ref() == Some(id))
                                .map(|g| g.role.name.as_str())
                        })
                        .unwrap_or(&r.role);
                    let admin = if r.hub_admin { "  [hub admin]" } else { "" };
                    format!(
                        "{}  {}  {}  email={}{admin}",
                        text(&r.user_id),
                        text(&r.username),
                        text(role),
                        text(r.email.as_deref().unwrap_or_default())
                    )
                })
            },
        ),
        "admin list" => show(
            i,
            c.request("GET", ADMINS).decode::<Vec<HubAdminView>>()?,
            |rows| {
                listing(rows, "no hub administrators", |r| {
                    format!(
                        "{}  {}  email={}",
                        text(&r.user_id),
                        text(&r.username),
                        text(r.email.as_deref().unwrap_or_default())
                    )
                })
            },
        ),
        "member grant" => {
            let path = format!("{MEMBERS}/{}", segment(arg("user_id")?)?);
            let key = arg("role")?;
            let request = if let Some(id) = &project {
                let role = grants::role(c, key)?.value;
                c.request("PUT", format!("{path}/grants/{}", segment(id)?))
                    .json(json!({"role_id":role.role_id}))
            } else {
                let role = if custom_role {
                    grants::role(c, key)?.value.role_id
                } else {
                    key.to_owned()
                };
                c.request("PUT", path).json(json!({"role":role}))
            };
            show(i, request.decode::<MemberView>()?, |r| {
                let area = i
                    .arg("project")
                    .map(|p| format!(" in project {p}"))
                    .unwrap_or_default();
                format!(
                    "{} ({}) is now {}{area}",
                    text(&r.user_id),
                    text(&r.username),
                    text(if custom_role || project.is_some() {
                        key
                    } else {
                        &r.role
                    })
                )
            })
        }
        "admin grant" => {
            let answer = c
                .request("PUT", format!("{ADMINS}/{}", segment(arg("user_id")?)?))
                .decode::<HubAdminView>()?;
            show(i, answer, |r| {
                format!(
                    "{} ({}) is a hub administrator",
                    text(&r.user_id),
                    text(&r.username)
                )
            })
        }
        "member revoke" if project.is_some() || i.has("tenant-role") => {
            let id = arg("user_id")?;
            let area = project.as_deref().unwrap_or("tenant");
            c.request(
                "DELETE",
                format!("{MEMBERS}/{}/grants/{}", segment(id)?, segment(area)?),
            )
            .send()?;
            if i.has("json") {
                output(&json!({"user_id":id,"area":area,"revoked":true}))
            } else {
                format!("revoked {}'s grant in {}", text(id), area)
            }
        }
        "member revoke" | "admin revoke" => {
            let id = arg("user_id")?;
            let path = if cmd == "member revoke" {
                MEMBERS
            } else {
                ADMINS
            };
            let mut request = c.request("DELETE", format!("{path}/{}", segment(id)?));
            if let Some(user) = i.arg("hand-to") {
                request = request.query("hand_to", user);
            }
            request.send()?;
            if i.has("json") {
                output(&json!({"user_id":id,"revoked":true}))
            } else if cmd == "member revoke" {
                format!("revoked {}'s membership", text(id))
            } else {
                format!("{} is not a hub administrator", text(id))
            }
        }
        "invite list" => show(
            i,
            c.request("GET", INVITES)
                .decode::<InvitationListResponse>()?,
            |page| {
                listing(&page.invitations, "no invitations", |r| {
                    let by = r
                        .accepted_by
                        .as_deref()
                        .filter(|s| !s.is_empty())
                        .map(|s| format!(" by {s}"))
                        .unwrap_or_default();
                    format!(
                        "{}  {}  {}  {}{by}  issued by {}  expires_at={}",
                        text(&r.invitation_id),
                        text(&r.email),
                        text(&r.role),
                        text(&r.state),
                        text(&r.created_by),
                        text(&r.expires_at)
                    )
                })
            },
        ),
        "invite create" => {
            let days = i
                .arg("expires")
                .unwrap_or("7")
                .parse::<u8>()
                .ok()
                .filter(|n| (1..=30).contains(n))
                .ok_or_else(|| Failure::usage("--expires must be between 1 and 30 days"))?;
            let key = arg("role")?;
            let create = |field: &str, role: &str| {
                let mut body = json!({"email":arg("email")?,"expires_in":days, (field):role});
                if let Some(id) = &project {
                    body["project_id"] = json!(id);
                }
                c.request("POST", INVITES)
                    .json(body)
                    .decode::<InvitationCreateResponse>()
            };
            let (answer, offered) = if custom_role {
                with_invitation_role(c, key, |id| create("role_id", id))?
            } else {
                (create("role", key)?, key.to_owned())
            };
            show(i, answer, |created| {
                let r = &created.invitation;
                format!(
                    "invited {} as {} — {}, live until {}\n{}/invite/{}\nthis link is shown once and cannot be printed again: hand it to the person it invites",
                    text(&r.email),
                    text(if custom_role || project.is_some() {
                        &offered
                    } else {
                        &r.role
                    }),
                    text(&r.invitation_id),
                    text(&r.expires_at),
                    c.base_url().trim_end_matches('/'),
                    text(&created.token)
                )
            })
        }
        "invite edit" => {
            let path = format!("{INVITES}/{}", segment(arg("invitation_id")?)?);
            let (answer, name) = with_invitation_role(c, arg("role")?, |id| {
                c.request("PATCH", &path)
                    .json(json!({"role_id":id}))
                    .decode::<InvitationView>()
            })?;
            show(i, answer, |r| {
                format!(
                    "invitation {} now grants {}",
                    text(&r.invitation_id),
                    text(&name)
                )
            })
        }
        "invite revoke" => {
            let answer = c
                .request(
                    "POST",
                    format!("{INVITES}/{}/revocations", segment(arg("invitation_id")?)?),
                )
                .json(json!({}))
                .decode::<InvitationView>()?;
            show(i, answer, |r| {
                format!(
                    "revoked invitation {} for {}",
                    text(&r.invitation_id),
                    text(&r.email)
                )
            })
        }
        _ => return Err(Failure::usage("unknown governance command")),
    })
}

fn confirm(id: &str) -> Result<(), Failure> {
    loop {
        print!("delete tenant {id} and every row it holds? this cannot be undone [y/N]: ");
        io::stdout()
            .flush()
            .map_err(|e| Failure::local(e.to_string()))?;
        let mut line = String::new();
        io::stdin()
            .read_line(&mut line)
            .map_err(|e| Failure::local(e.to_string()))?;
        match line.trim().to_ascii_lowercase().as_str() {
            "y" | "yes" => return Ok(()),
            "" | "n" | "no" => {
                eprintln!("Aborted!");
                return Err(Failure::exit(1));
            }
            _ => println!("Error: invalid input"),
        }
    }
}

fn text(value: &str) -> &str {
    if value.is_empty() { "-" } else { value }
}
