//! Exercise the executable with disposable state and a loopback hub. Capture only synthetic credentials.
use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    net::TcpListener,
    path::PathBuf,
    process::{Command, Output},
    sync::{Arc, Mutex},
    thread,
};

struct Hub {
    base: String,
    home: PathBuf,
    seen: Arc<Mutex<Vec<String>>>,
}
impl Drop for Hub {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.home).unwrap();
    }
}
impl Hub {
    fn new(replies: Vec<(u16, Value)>) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let home = std::env::temp_dir().join(format!("winter-order-{:x}", rand::random::<u128>()));
        let seen = Arc::new(Mutex::new(Vec::new()));
        let log = seen.clone();
        thread::spawn(move || {
            for ((status, body), stream) in replies.into_iter().zip(listener.incoming()) {
                let mut stream = stream.unwrap();
                let headers = BufReader::new(&stream)
                    .lines()
                    .map(Result::unwrap)
                    .take_while(|l| !l.is_empty())
                    .collect::<Vec<_>>();
                let auth = headers
                    .iter()
                    .find_map(|line| {
                        line.to_ascii_lowercase()
                            .strip_prefix("authorization: bearer ")
                            .map(str::to_owned)
                    })
                    .unwrap_or_default();
                log.lock().unwrap().push(auth);
                let body = body.to_string();
                write!(stream,"HTTP/1.1 {status} reply\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len()).unwrap();
            }
        });
        Self { base, home, seen }
    }
    fn store(&self, session: bool, tenants: &[&str]) {
        let path = self.home.join(if cfg!(target_os = "macos") {
            "Library/Application Support/winter/fleet"
        } else {
            "winter/fleet"
        });
        fs::create_dir_all(&path).unwrap();
        if session {
            fs::write(
                path.join("sessions.json"),
                json!({&self.base:"session"}).to_string(),
            )
            .unwrap();
        }
        let mut keys = json!({});
        for tenant in tenants {
            keys[*tenant] = json!({"name":"wfk_build-box","value":format!("wfk_{tenant}"),"key_id":"key_1","expires_at":"2027-01-01T00:00:00Z"});
        }
        fs::write(path.join("keys.json"), json!({&self.base:keys}).to_string()).unwrap();
    }
    fn run(&self, args: &[&str], env: &[(&str, &str)]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_winter-hub"))
            .args(args)
            .env_clear()
            .env("WH_URL", &self.base)
            .env("XDG_STATE_HOME", &self.home)
            .env("HOME", &self.home)
            .envs(env.iter().copied())
            .output()
            .unwrap()
    }
}
fn problem(kind: &str) -> (u16, Value) {
    (
        401,
        json!({"type":format!("urn:blizzard:problem:{kind}"),"at":"2026-12-01T00:00:00Z"}),
    )
}
fn presented(tenant: &str) -> (u16, Value) {
    (
        200,
        json!({"tenant":tenant,"key":{
            "key_id":"key_1","name":"wfk_build-box","hint":"test","person":{"user_id":"u1","name":"alice"},
            "acts_as":{"kind":"person","role":{"role_id":"rol_guest","name":"guest"},"area":{"kind":"tenant","project_id":null,"slug":null,"name":null}},
            "created_at":"2026-01-01T00:00:00Z","expires_at":"2027-01-01T00:00:00Z","last_used_at":null,"state":"live"
        }}),
    )
}
fn me() -> (u16, Value) {
    (
        200,
        json!({"username":"alice","user_id":"u1","display_name":"Alice","role":"guest","permissions":[],"assignable_roles":[],"hub_admin":false,"public_url":null,"grants":[],"reach":{"tenant":[],"projects":{}},"sign_in":true,"tenants":[{"name":"A","tenant_id":"a","role":"guest","permissions":[]}]}),
    )
}
fn success(out: Output) -> String {
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}
#[test]
fn sign_in_named_keys_and_logout() {
    let h = Hub::new(vec![
        me(),
        presented("a"),
        presented("a"),
        (200, json!({})),
        presented("a"),
    ]);
    h.store(true, &["a"]);
    for (args, env, reason) in [
        (&["whoami"][..], &[][..], "stored sign-in"),
        (&["whoami", "--as-key", "wfk_build-box"], &[], "--as-key"),
        (&["whoami"], &[("WH_KEY", "wfk_build-box")], "WH_KEY"),
    ] {
        let s = success(h.run(args, env));
        assert!(
            s.contains(reason) && s.contains("alice") && s.contains("tenant: a"),
            "{s}"
        );
    }
    success(h.run(&["logout"], &[]));
    assert!(success(h.run(&["whoami"], &[])).contains("installed key"));
    assert_eq!(
        *h.seen.lock().unwrap(),
        ["session", "wfk_a", "wfk_a", "session", "wfk_a"]
    );
}
#[test]
fn scopes_and_usage_errors() {
    let h = Hub::new(vec![presented("a"), presented("b")]);
    h.store(false, &["a", "b"]);
    for args in [
        &["whoami"][..],
        &["whoami", "--as-key", "wfk_build-box"],
        &["whoami", "--as-key", "missing"],
    ] {
        let out = h.run(args, &[]);
        assert_eq!(out.status.code(), Some(2));
        let s = String::from_utf8(out.stderr).unwrap();
        assert!(s.contains("a  wfk_build-box") && s.contains("b  wfk_build-box"));
    }
    let token = format!("wfk_{}", "A".repeat(49));
    let option = format!("--as-key={token}");
    for (args, env) in [
        (&["whoami", &option][..], &[][..]),
        (&["whoami"], &[("WH_KEY", token.as_str())]),
    ] {
        let out = h.run(args, env);
        assert_eq!(out.status.code(), Some(2));
        assert!(!String::from_utf8_lossy(&out.stderr).contains(&token) && out.stdout.is_empty());
        assert!(String::from_utf8_lossy(&out.stderr).contains("not a key value"));
    }
    assert!(h.seen.lock().unwrap().is_empty());
    success(h.run(&["whoami", "--tenant", "a"], &[]));
    success(h.run(&["whoami"], &[("WH_TENANT", "b")]));
    assert_eq!(*h.seen.lock().unwrap(), ["wfk_a", "wfk_b"]);
}
#[test]
fn unresolved_session_tenant_is_not_reported_as_active() {
    let mut unresolved = me();
    unresolved.1["role"] = Value::Null;
    let h = Hub::new(vec![unresolved.clone(), unresolved]);
    h.store(true, &[]);
    for args in [
        &["whoami", "--tenant", "other"][..],
        &["whoami", "--tenant", "other", "--json"],
    ] {
        let out = h.run(args, &[]);
        assert_eq!(out.status.code(), Some(1));
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8_lossy(&out.stderr).contains("no tenant other"));
    }
}

#[test]
fn lapsed_session_switches_once_and_named_key_never_switches_back() {
    let h = Hub::new(vec![
        problem("authentication-required"),
        me(),
        presented("a"),
        problem("authentication-required"),
        problem("authentication-required"),
        (403, json!({"detail":"denied"})),
        me(),
    ]);
    h.store(true, &["a"]);
    let out = h.run(&["whoami"], &[]);
    assert_eq!(
        String::from_utf8_lossy(&out.stderr),
        "sign-in lapsed; using key wfk_build-box\n"
    );
    assert!(success(out).contains("sign-in lapsed"));
    let out = h.run(&["whoami"], &[]);
    assert_eq!(out.status.code(), Some(1));
    assert_eq!(
        String::from_utf8_lossy(&out.stderr)
            .matches("sign-in lapsed")
            .count(),
        1
    );
    let out = h.run(&["rotate-signing-key", "--as-key", "wfk_build-box"], &[]);
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("denied"));
    assert_eq!(
        *h.seen.lock().unwrap(),
        ["session", "wfk_a", "wfk_a", "session", "wfk_a", "wfk_a"]
    );
}
#[test]
fn an_unresolved_session_does_not_switch_to_a_key() {
    let h = Hub::new(vec![problem("authentication-unresolved"), me()]);
    h.store(true, &["a"]);
    let out = h.run(&["whoami"], &[]);
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("winter hub login"));
    assert_eq!(*h.seen.lock().unwrap(), ["session"]);
}
#[test]
fn specific_key_refusals() {
    let h = Hub::new(vec![
        problem("key-expired"),
        problem("key-revoked"),
        problem("authentication-unresolved"),
    ]);
    h.store(false, &["a"]);
    for line in [
        "key wfk_build-box expired on 2026-12-01",
        "key wfk_build-box was revoked on 2026-12-01",
        "the hub does not know key wfk_build-box",
    ] {
        let out = h.run(&["whoami"], &[]);
        assert_eq!(out.status.code(), Some(1));
        assert_eq!(
            String::from_utf8_lossy(&out.stderr).trim(),
            format!("Error: {line}")
        );
    }
}

#[test]
fn fleet_authority_precedes_even_named_keys() {
    let h = Hub::new(vec![me(), me()]);
    h.store(true, &["a"]);
    let fleet = [
        ("WR_FLEET", "1"),
        ("WH_KEY", "wfk_build-box"),
        ("WH_TOKEN", "agent"),
    ];
    assert_eq!(h.run(&["key", "list"], &fleet).status.code(), Some(1));
    for session in [&fleet[..], &fleet[..2]] {
        let out = h.run(&["whoami", "--as-key", "wfk_build-box"], session);
        assert_eq!(out.status.code(), Some(2));
    }
    success(h.run(&["whoami"], &fleet));
    success(h.run(&["whoami"], &fleet[..2]));
    assert_eq!(*h.seen.lock().unwrap(), ["agent", ""]);
}
