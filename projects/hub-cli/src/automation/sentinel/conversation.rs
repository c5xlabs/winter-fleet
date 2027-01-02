//! A sentinel's conversations: their list, and one with its wakes and turns.
use super::*;
use crate::api::models::{
    ConversationReadView, ConversationTurnView, ConversationView, ConversationWakeView,
};
use crate::diagnostics::transcript::turn;
use crate::listing::{Cursor, render};
use chrono::{DateTime, TimeDelta, Utc};
use fleet_cli_core::{
    clock::{Clock, Monotonic},
    transcript::{self, NOT_KEPT},
};
use std::{ops::Range, time::Duration};

/// Rows of a full page; a shorter one is the last.
const PAGE: usize = 50;
const POLL: Duration = Duration::from_secs(2);
/// How long after a conversation ends the hub still takes its turns, and how often they are then looked for.
const LATE: TimeDelta = TimeDelta::days(1);
const LATE_POLL: Duration = Duration::from_secs(15);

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
    if i.has("follow") {
        return follow(i, c, &path);
    }
    let Gathered { last, turns, raw } = gather(c, &path, &mut Places::default(), false)?;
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

/// Print turns as they arrive until the hub takes no more of them. An end whose time cannot be read ends it there.
fn follow(i: &Input, c: &Port, path: &str) -> Response {
    let json = i.has("json");
    let mut places = Places::default();
    let mut wake = None;
    let mut opened = false;
    let mut ending: Option<DateTime<Utc>> = None;
    loop {
        let asked = Utc::now();
        let known = places.next;
        let Gathered { last, turns, raw } = gather(c, path, &mut places, true)?;
        let conversation = &last.value.conversation;
        let ends = conversation.ended_at.is_some() && ending.is_none();
        if let (true, Some(at)) = (ends, &conversation.ended_at) {
            let at = DateTime::parse_from_rfc3339(at).map_or(asked - LATE, |at| at.to_utc());
            ending = Some(at + LATE);
        }
        let mut parts = Vec::new();
        if json {
            parts.extend(raw.iter().map(output));
        } else {
            if !opened {
                parts.push(facts(conversation));
            }
            let (late, newer): (Vec<_>, Vec<_>) = turns.into_iter().partition(|t| t.seq < known);
            for turn in late {
                parts.push(format!("late, at place {}", turn.seq));
                wake = None;
                parts.push(told(&[turn], &mut wake));
            }
            if !newer.is_empty() {
                parts.push(told(&newer, &mut wake));
            }
            // What the facts printed first could not say yet.
            if ends && opened {
                parts.push(standing(conversation));
            }
            if let Some(until) = ending.filter(|until| ends && asked < *until) {
                parts.push(format!(
                    "ended; its last turns may still arrive until {}",
                    until.format("%Y-%m-%dT%H:%M:%SZ")
                ));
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
        Monotonic.sleep(match ending {
            Some(until) if asked >= until => return Ok(String::new()),
            Some(until) => (until - Utc::now())
                .to_std()
                .unwrap_or_default()
                .min(LATE_POLL),
            None => POLL,
        });
    }
}

/// Which places have had their turn read.
#[derive(Default)]
struct Places {
    /// The place after the last turn read.
    next: i64,
    /// Those before `next` still without one, in order.
    gaps: Vec<Range<i64>>,
}

impl Places {
    fn first_missing(&self) -> i64 {
        self.gaps.first().map_or(self.next, |gap| gap.start)
    }

    /// Mark `seq` read; false when it was already.
    fn take(&mut self, seq: i64) -> bool {
        if seq >= self.next {
            if seq > self.next {
                self.gaps.push(self.next..seq);
            }
            self.next = seq + 1;
            return true;
        }
        let Some(at) = self.gaps.iter().position(|gap| gap.contains(&seq)) else {
            return false;
        };
        let gap = self.gaps[at].clone();
        let left = [gap.start..seq, seq + 1..gap.end];
        self.gaps
            .splice(at..=at, left.into_iter().filter(|gap| !gap.is_empty()));
        true
    }
}

struct Gathered {
    /// The last page read, whose conversation is the newest answer.
    last: Answer<ConversationReadView>,
    turns: Vec<ConversationTurnView>,
    raw: Vec<Value>,
}

/// Every turn not read before, which marks its place in `places`. With `wait`, a conversation still running gives only
/// those before the first place with no turn yet, since turns can arrive out of order.
fn gather(c: &Port, path: &str, places: &mut Places, wait: bool) -> Result<Gathered, Failure> {
    let (mut turns, mut raw) = (Vec::new(), Vec::new());
    let mut from = places.first_missing();
    loop {
        let mut page = c
            .request("GET", path)
            .query("from_seq", from)
            .decode::<ConversationReadView>()?;
        let bad = || c.unreadable("GET", path);
        let waits = wait && page.value.conversation.ended_at.is_none();
        let rows = page.raw["turns"].as_array_mut().ok_or_else(bad)?;
        let mut gap = false;
        let mut at = from;
        for (view, row) in page.value.turns.drain(..).zip(rows.drain(..)) {
            if view.seq < at {
                return Err(bad());
            }
            gap = waits && view.seq > places.next;
            if gap {
                break;
            }
            at = view.seq + 1;
            if places.take(view.seq) {
                turns.push(view);
                raw.push(row);
            }
        }
        match page.value.next_seq {
            Some(_) if gap => {}
            // The place after the last turn read: one skipped here is a gap to wait at.
            Some(_) if waits && at > from => {
                from = at;
                continue;
            }
            Some(next) if !waits && next > from && next >= at => {
                from = next;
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
    lines.extend(v.compacted_at.iter().map(|at| format!("compacted {at}")));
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
    fn a_place_is_read_once_and_a_gap_closes_as_its_places_are_read() {
        let mut places = Places::default();
        let fresh: Vec<_> = [0, 4, 4, 2, 2, 1, 3, 5].map(|seq| places.take(seq)).into();
        assert_eq!(fresh, [true, true, false, true, false, true, true, true]);
        assert_eq!((places.first_missing(), places.next), (6, 6));
        places.take(9);
        places.take(7);
        assert_eq!(places.gaps, [6..7, 8..9]);
    }

    #[test]
    fn control_characters_print_spelled_out_and_line_breaks_stay() {
        assert_eq!(visible("a\u{1b}[2J\tb\nc\u{9b}é"), "a\\x1b[2J\tb\nc\\x9bé");
    }
}
