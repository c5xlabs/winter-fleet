use super::*;
use crate::api::models::{SentinelDefineResponse, SentinelView, WakeView};
use std::{
    io::{self, Write},
    path::Path,
};

mod conversation;
mod definition;

const SENTINELS: &str = "/api/sentinels";
/// What a sentinel names itself to the hub.
const ITSELF: &str = "~";

pub(super) fn request(i: &Input, c: &Port, verb: &str) -> Response {
    let name = arg(i, "sentinel");
    let path = || segment(name).map(|s| format!("{SENTINELS}/{s}"));
    match verb {
        "list" => Ok(show(
            i,
            c.request("GET", SENTINELS).decode::<Vec<SentinelView>>()?,
            |rows| list(rows, "no sentinels", summary),
        )),
        "show" => {
            let mut answer = c.request("GET", path()?).decode::<SentinelView>()?;
            if let Some(project) = i.arg("project") {
                narrow(&mut answer, project);
            }
            Ok(show(i, answer, |v| detail(v, i.arg("project"))))
        }
        "get" => {
            let yaml = c
                .request("GET", format!("{}/definition", path()?))
                .bytes()?;
            // The document as served, with no newline of this client's own.
            let mut out = io::stdout().lock();
            out.write_all(&yaml)
                .and_then(|_| out.flush())
                .map_err(|_| Failure::exit(1))?;
            Ok(String::new())
        }
        "apply" => apply(i, c),
        "pause" | "resume" => {
            let answer = c
                .request("POST", format!("{}/{verb}", path()?))
                .header(DOOR, "cli")
                .decode::<SentinelView>()?;
            Ok(show(i, answer, |v| {
                format!("sentinel {} is now {}", v.name, standing(v))
            }))
        }
        "delete" => {
            c.request("DELETE", path()?).header(DOOR, "cli").send()?;
            Ok(if i.has("json") {
                output(&json!({"sentinel":name,"deleted":true}))
            } else {
                format!("deleted sentinel {name}")
            })
        }
        "wake" => {
            let answer = c
                .request("POST", format!("{}/wakes", path()?))
                .header(DOOR, "cli")
                .json(fields(i, &["project", "again"]))
                .decode::<WakeView>()?;
            Ok(show(i, answer, |v| {
                let place = v
                    .project
                    .as_ref()
                    .map(|p| format!(" in project {}", p.slug))
                    .unwrap_or_default();
                format!("queued wake {} for sentinel {name}{place}", v.wake_id)
            }))
        }
        "conversation list" => {
            let own = i.sentinel().then_some(ITSELF);
            let name = i
                .arg("sentinel")
                .or(own)
                .ok_or_else(|| Failure::usage("missing argument '[SENTINEL]'"))?;
            conversation::listing(
                i,
                c,
                format!("{SENTINELS}/{}/conversations", segment(name)?),
            )
        }
        "conversation show" => conversation::read(i, c),
        _ => Err(Failure::usage("unknown sentinel command")),
    }
}

fn apply(i: &Input, c: &Port) -> Response {
    let file = i
        .native("path")
        .map(Path::new)
        .ok_or_else(|| Failure::usage("missing FILE"))?;
    let doc = if file == Path::new("-") {
        let text = io::read_to_string(io::stdin())
            .map_err(|e| Failure::local(format!("failed to read stdin: {e}")))?;
        definition::from_stdin(&text)?
    } else {
        definition::from_file(file)?
    };
    let name = doc["name"].as_str().unwrap_or_default().to_owned();
    let dry_run = i.has("dry-run");
    let mut request = c.request("PUT", SENTINELS).header(DOOR, "cli").json(doc);
    if dry_run {
        request = request.query("dry_run", "true");
    }
    let answer = request.decode::<SentinelDefineResponse>().map_err(faults)?;
    Ok(show(i, answer, |v| match v.outcome.as_str() {
        outcome if dry_run && outcome != "unchanged" => {
            format!("sentinel {name} would be {outcome}")
        }
        outcome => format!("sentinel {name} {outcome}"),
    }))
}

/// Each fault of a refused definition on a line of its own, after the path of its key.
fn faults(e: Failure) -> Failure {
    let Failure::Refusal(p) = &e else { return e };
    let Some(faults) = p.raw["faults"]
        .as_array()
        .filter(|f| p.kind == "definition-faults" && !f.is_empty())
    else {
        return e;
    };
    let lines = faults.iter().map(|fault| {
        let message = fault["message"].as_str().unwrap_or("refused");
        match fault["path"].as_str().unwrap_or_default() {
            "" => message.to_owned(),
            path => format!("{path}: {message}"),
        }
    });
    let lines: Vec<_> = ["the definition was refused".to_owned()]
        .into_iter()
        .chain(lines)
        .collect();
    Failure::local(lines.join("\n"))
}

/// Keep only the seats of `project`, an id or slug, in both the value shown and the JSON printed. A tenant sentinel's
/// one seat stays whole: the wakes of every project wait there.
fn narrow(answer: &mut Answer<SentinelView>, project: &str) {
    let kept: Vec<bool> = answer
        .value
        .seats
        .iter()
        .map(|seat| {
            seat.project
                .as_ref()
                .is_none_or(|p| p.project_id == project || p.slug == project)
        })
        .collect();
    let mut keep = kept.iter();
    answer.value.seats.retain(|_| *keep.next().unwrap());
    let mut keep = kept.iter();
    if let Some(seats) = answer.raw["seats"].as_array_mut() {
        seats.retain(|_| *keep.next().unwrap());
    }
}

fn standing(v: &SentinelView) -> &'static str {
    if v.standing.paused {
        "paused"
    } else {
        "running"
    }
}

fn summary(v: &SentinelView) -> String {
    format!(
        "{}  {}  {}  {}  acts as {}  {} queued",
        v.name,
        v.sentinel_id,
        v.lifetime_scope,
        standing(v),
        v.acts_as.name,
        v.seats.iter().map(|s| s.queued).sum::<i64>()
    )
}

fn detail(v: &SentinelView, project: Option<&str>) -> String {
    let mut state = standing(v).to_owned();
    if let Some(by) = &v.standing.by {
        state.push_str(&format!(" by {}", by.name));
    }
    if let Some(at) = nonempty(&v.standing.at) {
        state.push_str(&format!(" since {at}"));
    }
    if let Some(cause) = nonempty(&v.standing.cause) {
        let spent = v.standing.spent_usd;
        let amount = spent.map_or_else(String::new, |usd| format!(", ${usd:.2} spent"));
        state.push_str(&format!(" ({cause}{amount})"));
    }
    let mut lines = vec![
        format!("{}  {}", v.name, v.sentinel_id),
        format!("lifetime {}", v.lifetime_scope),
        format!("acts as {}, answers to {}", v.acts_as.name, v.person.name),
        format!("wakes on {}", v.wake.join(", ")),
        state,
        spending(v),
    ];
    lines.extend(v.removed_at.as_ref().map(|at| format!("removed {at}")));
    for seat in &v.seats {
        let place = seat.project.as_ref().map_or_else(
            || match project {
                Some(_) => "tenant, for every project".into(),
                None => "tenant".into(),
            },
            |p| format!("project {}", p.slug),
        );
        lines.push(format!("{place}: {} queued", seat.queued));
        lines.extend(seat.queue.iter().map(wake));
    }
    if v.seats.is_empty() {
        lines.push(match project {
            Some(project) => format!("nothing in project {project}"),
            None => "nothing queued".into(),
        });
    }
    lines.join("\n")
}

fn spending(v: &SentinelView) -> String {
    let limit = v
        .spend_limit_usd
        .map_or_else(|| "no limit".into(), |usd| format!("limit ${usd:.2}"));
    format!(
        "spent ${:.2} over the last day, {limit}",
        v.spent_last_day_usd
    )
}

fn wake(v: &WakeView) -> String {
    let mut line = format!("  {}  {}", v.wake_id, v.kind);
    if let Some(subject) = &v.subject {
        line.push_str(&format!("  {} {}", subject.kind, subject.id));
    }
    line.push_str(&format!("  queued_at={}", v.queued_at));
    line
}
