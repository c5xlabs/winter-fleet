//! The hub owns which identities the caller may select.
use crate::api::models::{ChunkDetail, FlagsResponse, RunAsView};
use crate::project_option::{project_id, tenant_projects};
use fleet_cli_core::{Concept, Failure, Input, Port, segment};
use serde_json::{Value, json};

pub(crate) fn gate<C: Concept>(i: &Input, c: &Port<C>) -> Result<(), Failure> {
    if i.given("run-as") {
        let flags = c.request("GET", "/api/flags").decode::<FlagsResponse>()?;
        if flags.value.flags.get("agent-access") != Some(&true) {
            return Err(Failure::local(
                "--run-as is not available yet: agent-access is off",
            ));
        }
    }
    Ok(())
}

fn label(choice: &RunAsView) -> &str {
    match &choice.identity {
        Some(id) if matches!(id.name.as_str(), "builder" | "person") => &id.identity_id,
        Some(id) => &id.name,
        None => &choice.kind,
    }
}

pub(crate) fn detail(lines: &mut Vec<String>, choice: Option<&RunAsView>) {
    if let Some(choice) = choice {
        lines.push(format!("  run as: {}", label(choice)));
    }
}

pub(crate) fn apply<C: Concept>(i: &Input, c: &Port<C>, body: &mut Value) -> Result<(), Failure> {
    let Some(name) = i.arg("run-as") else {
        return Ok(());
    };
    if matches!(name, "builder" | "person") {
        body["run_as"] = json!({"kind":name});
        return Ok(());
    }
    let choices = match read_choices(i, c) {
        Ok(choices) => choices,
        // A cadence editor need not have fleet:view. Only fall back to the literal ID
        // when the lookup is forbidden: a permitted name can itself look like an ID.
        Err(Failure::Refusal(problem)) if problem.status == 403 && identity_id(name) => {
            body["run_as"] = json!({"kind":"identity", "identity_id":name});
            return Ok(());
        }
        Err(error) => return Err(error),
    };
    let mut identities = choices.iter().filter_map(|choice| choice.identity.as_ref());
    let identity = identities
        .clone()
        .find(|id| id.identity_id == name)
        .or_else(|| identities.find(|id| id.name == name))
        .ok_or_else(|| {
            let allowed = choices.iter().map(label).collect::<Vec<_>>().join(", ");
            Failure::local(format!("unknown --run-as '{name}'; choose from: {allowed}"))
        })?;
    body["run_as"] = json!({"kind":"identity", "identity_id":identity.identity_id});
    Ok(())
}

fn identity_id(name: &str) -> bool {
    name.strip_prefix("aid_").is_some_and(|ulid| {
        ulid.len() == 26
            && ulid.as_bytes()[0] <= b'7'
            && ulid
                .bytes()
                .all(|b| b"0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains(&b))
    })
}

fn read_choices<C: Concept>(i: &Input, c: &Port<C>) -> Result<Vec<RunAsView>, Failure> {
    let project = if let Some(chunk) = i.arg("chunk_id") {
        c.request("GET", format!("/api/chunks/{}", segment(chunk)?))
            .decode::<ChunkDetail>()?
            .value
            .project_id
            .ok_or_else(|| Failure::local("missing chunk project"))?
    } else if i.command() == "chunk ingest" && i.arg("project").is_none() {
        // The project gates the read, but the options depend on the caller's tenant grants.
        // Leave the write unscoped: only the hub can resolve the tokens to their project.
        tenant_projects(c)?
            .into_iter()
            .map(|project| project.project_id)
            .find(|id| !id.is_empty())
            .ok_or_else(|| Failure::local("no visible project for run-as choices"))?
    } else {
        project_id(i, c)?
    };
    let choices = c
        .request("GET", "/api/run-as-choices")
        .query("project", &project)
        .decode::<Vec<RunAsView>>()?
        .value;
    Ok(choices)
}
