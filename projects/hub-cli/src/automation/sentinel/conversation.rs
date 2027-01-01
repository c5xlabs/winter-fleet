//! A sentinel's conversations: their list, and one with its wakes and turns.
use super::*;
use crate::api::models::{
    ConversationReadView, ConversationTurnView, ConversationView, ConversationWakeView,
};
use crate::diagnostics::transcript::turn;
use crate::listing::{Cursor, render};
use fleet_cli_core::{
    clock::{Clock, Monotonic},
    transcript::{self, NOT_KEPT},
};
use std::time::Duration;

/// Rows of a full page; a shorter one is the last.
const PAGE: usize = 50;
const POLL: Duration = Duration::from_secs(2);

pub(super) fn listing(i: &Input, c: &Port, path: String) -> Response {
    let mut rows = Vec::new();
    let mut raw_rows = Vec::new();
    let mut cursor = Cursor::<String>::new();
    loop {
        let mut request = c.request("GET", &path);
        for (key, value) in [
            ("project", i.arg("project")),
            ("q", i.arg("search")),
            ("cursor", cursor.current().map(String::as_str)),
        ] {
            if let Some(value) = value {
                request = request.query(key, value);
            }
        }
        let mut page = request.decode::<Vec<ConversationView>>()?;
        let bad = || c.unreadable("GET", &path);
        raw_rows.append(page.raw.as_array_mut().ok_or_else(bad)?);
        let next = page
            .value
            .last()
            .filter(|_| page.value.len() >= PAGE)
            .map(|v| v.conversation_id.clone());
        rows.append(&mut page.value);
        if !cursor.advance(next, bad)? {
            break;
        }
    }
    let raw = Value::Array(raw_rows);
    let shown = render(i, &raw, &rows, "no conversations", summary);
    Ok(if i.has("json") {
        shown
    } else {
        visible(&shown)
    })
}

pub(super) fn read(i: &Input, c: &Port) -> Response {
    let path = format!(
        "{SENTINELS}/conversations/{}",
        segment(arg(i, "conversation"))?
    );
    let mut next = 0;
    if i.has("follow") {
        return follow(i, c, &path, next);
    }
    let Gathered { last, turns, raw } = gather(c, &path, &mut next, false)?;
    if i.has("json") {
        let mut whole = last.raw;
        whole["turns"] = Value::Array(raw);
        return Ok(output(&whole));
    }
    let conversation = &last.value.conversation;
    let told = if turns.is_empty() {
        "no turns".into()
    } else {
        told(&turns, &mut None)
    };
    Ok(visible(&format!("{}\n{told}", facts(conversation))))
}

fn follow(i: &Input, c: &Port, path: &str, mut next: i64) -> Response {
    let json = i.has("json");
    let mut wake = None;
    let mut opened = false;
    loop {
        let Gathered { last, turns, raw } = gather(c, path, &mut next, true)?;
        let conversation = &last.value.conversation;
        let ended = conversation.ended_at.is_some();
        let mut parts = Vec::new();
        if json {
            parts.extend(raw.iter().map(output));
        } else {
            if !opened {
                parts.push(facts(conversation));
            }
            if !turns.is_empty() {
                parts.push(told(&turns, &mut wake));
            }
            // What the facts printed first could not say yet.
            if ended && opened {
                parts.push(standing(conversation));
            }
        }
        opened = true;
        if !parts.is_empty() {
            let text = parts.join("\n");
            let text = if json { text } else { visible(&text) };
            let mut out = io::stdout().lock();
            writeln!(out, "{text}")
                .and_then(|_| out.flush())
                .map_err(|_| Failure::exit(1))?;
        }
        if ended {
            return Ok(String::new());
        }
        Monotonic.sleep(POLL);
    }
}

struct Gathered {
    /// The last page read, whose conversation is the newest answer.
    last: Answer<ConversationReadView>,
    turns: Vec<ConversationTurnView>,
    raw: Vec<Value>,
}

/// Every turn from place `next` on, which moves past them. With `wait`, a conversation still running gives only those
/// before the first place with no turn yet, since turns can arrive out of order.
fn gather(c: &Port, path: &str, next: &mut i64, wait: bool) -> Result<Gathered, Failure> {
    let (mut turns, mut raw) = (Vec::new(), Vec::new());
    loop {
        let from = *next;
        let mut page = c
            .request("GET", path)
            .query("from_seq", from)
            .decode::<ConversationReadView>()?;
        let bad = || c.unreadable("GET", path);
        let waits = wait && page.value.conversation.ended_at.is_none();
        let rows = page.raw["turns"].as_array_mut().ok_or_else(bad)?;
        let mut gap = false;
        for (view, row) in page.value.turns.drain(..).zip(rows.drain(..)) {
            if view.seq < *next {
                return Err(bad());
            }
            gap = waits && view.seq > *next;
            if gap {
                break;
            }
            *next = view.seq + 1;
            turns.push(view);
            raw.push(row);
        }
        match page.value.next_seq {
            Some(_) if gap => {}
            // The place after the last turn read: one skipped here is a gap to wait at.
            Some(_) if waits && *next > from => continue,
            Some(at) if !waits && at > from && at >= *next => {
                *next = at;
                continue;
            }
            Some(_) => return Err(bad()),
            None => {}
        }
        return Ok(Gathered {
            last: page,
            turns,
            raw,
        });
    }
}

/// Text from the hub with its control characters spelled out, so none of them drives the terminal.
fn visible(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        if ch.is_control() && !matches!(ch, '\n' | '\t') {
            out.push_str(&format!("\\x{:02x}", ch as u32));
        } else {
            out.push(ch);
        }
    }
    out
}

fn count(n: impl Into<i64>, noun: &str) -> String {
    let n = n.into();
    format!("{n} {noun}{}", if n == 1 { "" } else { "s" })
}

fn state(v: &ConversationView) -> String {
    match &v.ended_at {
        None => "running".into(),
        Some(at) => format!("ended {at} ({})", v.end_cause.as_deref().unwrap_or("-")),
    }
}

fn summary(v: &ConversationView) -> String {
    let mut parts = vec![v.conversation_id.clone()];
    parts.extend(v.project.as_ref().map(|p| format!("project {}", p.slug)));
    parts.extend([
        format!("opened {}", v.opened_at),
        state(v),
        count(v.wakes.len() as i64, "wake"),
        count(v.turns, "turn"),
    ]);
    if v.maybe_incomplete {
        parts.push("may be incomplete".into());
    }
    parts.join("  ")
}

fn facts(v: &ConversationView) -> String {
    let place = v
        .project
        .as_ref()
        .map_or_else(|| "tenant".into(), |p| format!("project {}", p.slug));
    let mut lines = vec![
        format!("{}  {place}", v.conversation_id),
        format!("definition version {}", v.definition_version),
    ];
    lines.extend(v.runner.as_ref().map(|runner| match &runner.name {
        Some(name) => format!("runner {name} ({})", runner.runner_id),
        None => format!("runner {}", runner.runner_id),
    }));
    lines.push(format!("opened {}", v.opened_at));
    lines.push(standing(v));
    lines.join("\n")
}

/// What changes while a conversation runs.
fn standing(v: &ConversationView) -> String {
    let mut lines = vec![state(v)];
    if v.maybe_incomplete {
        lines.push("may be incomplete: its runner was lost".into());
    }
    lines.extend(v.context_tokens.map(|n| format!("context {n} tokens")));
    lines.push(format!(
        "{}, {}",
        count(v.wakes.len() as i64, "wake"),
        count(v.turns, "turn")
    ));
    for wake in &v.wakes {
        lines.push(wake_line(wake));
        lines.extend(wake.acts.iter().map(|act| {
            format!(
                "    {}  {}  {} {}",
                act.at, act.kind, act.subject.kind, act.subject.name
            )
        }));
    }
    lines.join("\n")
}

fn wake_line(v: &ConversationWakeView) -> String {
    let mut line = format!("  {}  {}", v.wake_id, v.kind);
    if let Some(subject) = &v.subject {
        line.push_str(&format!("  {} {}", subject.kind, subject.id));
    }
    line.push_str(&format!("  queued_at={}", v.queued_at));
    for (key, at) in [("started_at", &v.started_at), ("closed_at", &v.closed_at)] {
        if let Some(at) = at {
            line.push_str(&format!("  {key}={at}"));
        }
    }
    let open = if v.started_at.is_some() {
        "running"
    } else {
        "not started"
    };
    line.push_str(&format!("  {}", v.outcome.as_deref().unwrap_or(open)));
    line
}

/// The turns under the wake they belong to, named again only where it is not `wake`, the last one named.
fn told(turns: &[ConversationTurnView], wake: &mut Option<String>) -> String {
    let mut parts = Vec::new();
    for group in turns.chunk_by(|a, b| a.wake_id == b.wake_id) {
        let id = &group[0].wake_id;
        if wake.as_ref() != Some(id) {
            parts.push(format!("wake {id}"));
            *wake = Some(id.clone());
        }
        let turns = group
            .iter()
            .map(|t| match &t.turn {
                Some(kept) => turn(kept),
                None => transcript::Turn {
                    timestamp: None,
                    kind: NOT_KEPT,
                    text: "",
                    thinking_redacted: false,
                    truncated: false,
                    tool: None,
                    sidechain: None,
                },
            })
            .collect();
        parts.push(transcript::turns(turns, "  "));
    }
    parts.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn control_characters_print_spelled_out_and_line_breaks_stay() {
        assert_eq!(visible("a\u{1b}[2J\tb\nc\u{9b}é"), "a\\x1b[2J\tb\nc\\x9bé");
    }
}
