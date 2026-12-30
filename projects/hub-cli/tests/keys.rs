//! Exercise the native-only key commands against a disposable scripted hub.
use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Read, Write},
    net::TcpListener,
    path::PathBuf,
    process::{Command, Stdio},
    sync::mpsc::{self, Receiver},
    thread,
};

struct Hub {
    base: String,
    home: PathBuf,
    requests: Receiver<String>,
}

impl Drop for Hub {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.home);
    }
}

impl Hub {
    fn new(answers: Vec<(u16, Value)>) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let (tx, requests) = mpsc::channel();
        thread::spawn(move || {
            for (status, value) in answers {
                let (mut stream, _) = listener.accept().unwrap();
                let mut reader = BufReader::new(&stream);
                let mut request = String::new();
                while reader.read_line(&mut request).unwrap() != 0 && !request.ends_with("\r\n\r\n")
                {
                }
                let length = request
                    .lines()
                    .find_map(|line| {
                        line.to_ascii_lowercase()
                            .strip_prefix("content-length:")?
                            .trim()
                            .parse()
                            .ok()
                    })
                    .unwrap_or(0);
                let mut body = vec![0; length];
                reader.read_exact(&mut body).unwrap();
                request.push_str(std::str::from_utf8(&body).unwrap());
                tx.send(request).unwrap();
                let body = if status == 204 {
                    String::new()
                } else {
                    value.to_string()
                };
                let media = if status >= 400 && value.get("error").is_none() {
                    "application/problem+json"
                } else {
                    "application/json"
                };
                write!(stream,"HTTP/1.1 {status} Reply\r\nContent-Type: {media}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).unwrap();
            }
        });
        let home = std::env::temp_dir().join(format!("hub-keys-{:x}", rand::random::<u128>()));
        Self {
            base,
            home,
            requests,
        }
    }

    fn dir(&self) -> PathBuf {
        self.home
            .join(if cfg!(target_os = "macos") {
                "Library/Application Support"
            } else {
                ".local/state"
            })
            .join("winter/fleet")
    }

    fn run(&self, args: &[&str], input: &str, code: i32) -> (String, String) {
        self.command("key", args, input, code)
    }

    fn command(&self, command: &str, args: &[&str], input: &str, code: i32) -> (String, String) {
        let mut child = Command::new(env!("CARGO_BIN_EXE_winter-hub"))
            .arg(command)
            .args(args)
            .env_clear()
            .env("WH_URL", &self.base)
            .env("HOME", &self.home)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(input.as_bytes())
            .unwrap();
        let out = child.wait_with_output().unwrap();
        let stdout = String::from_utf8(out.stdout).unwrap();
        let stderr = String::from_utf8(out.stderr).unwrap();
        assert_eq!(out.status.code(), Some(code), "{stdout} {stderr}");
        assert!(!format!("{stdout}{stderr}").contains("wfk_pasted"));
        (stdout, stderr)
    }

    fn request(&self, expected: &str) -> String {
        let request = self.requests.try_recv().unwrap();
        assert!(request.starts_with(expected), "{request}");
        request
    }
}

fn key() -> Value {
    json!({"key_id":"key_sample","name":"build","hint":"abcd","person":{"user_id":"u","name":"Alex"},
        "acts_as":{"kind":"person","role":{"role_id":"rol_a","name":"Builder"},"area":{"kind":"project","slug":"demo","project_id":"p"}},
        "created_at":"2026-01-01T00:00:00Z","expires_at":"2027-01-01T00:00:00Z","last_used_at":null,"state":"expiring-soon"})
}

#[test]
fn revoke_resolves_names_even_when_they_look_like_ids() {
    let name = "key_01ARZ3NDEKTSV4RRFFQ69G5FAV";
    let mut entry = key();
    entry["name"] = json!(name);
    let hub = Hub::new(vec![
        (200, json!([entry])),
        (404, json!({"type":"urn:blizzard:problem:grant-refused"})),
        (204, Value::Null),
    ]);
    hub.run(&["revoke", name], "", 0);
    hub.request("GET /api/keys ");
    hub.request(&format!("DELETE /api/keys/{name} "));
    hub.request(&format!("DELETE /api/keys/{name}?named_key_id=key_sample "));
}

#[test]
fn an_unlisted_ended_id_wins_over_a_live_namesake() {
    let id = "key_01ARZ3NDEKTSV4RRFFQ69G5FAV";
    let mut entry = key();
    entry["name"] = json!(id);
    let hub = Hub::new(vec![(200, json!([entry])), (204, Value::Null)]);
    hub.run(&["revoke", id], "", 0);
    hub.request("GET /api/keys ");
    hub.request(&format!("DELETE /api/keys/{id} "));
}

#[test]
fn missing_project_does_not_retry_a_namesake_role() {
    let id = "rol_01ARZ3NDEKTSV4RRFFQ69G5FAV";
    let choices = json!({"roles":[{"role":{"role_id":"rol_other","name":id},"areas":[]}],"identities":[],"default_days":30,"longest_days":90});
    let hub = Hub::new(vec![
        (200, choices),
        (
            404,
            json!({"type":"urn:blizzard:problem:grant-refused","detail":"Missing project"}),
        ),
    ]);
    let (_, err) = hub.run(
        &[
            "create",
            "build",
            "--role",
            id,
            "--project",
            "proj_unlisted",
        ],
        "",
        1,
    );
    assert!(err.contains("Missing project"), "{err}");
    hub.request("GET /api/keys/choices ");
    let post = hub.request("POST /api/keys ");
    let body: Value = serde_json::from_str(post.split_once("\r\n\r\n").unwrap().1).unwrap();
    assert_eq!(
        body["acts_as"],
        json!({"kind":"person","role_id":id,"area":{"kind":"project","project_id":"proj_unlisted"}})
    );
}

#[test]
fn failed_install_preserves_the_only_issuance_result() {
    for json_mode in [false, true] {
        let choices = json!({"roles":[{"role":key()["acts_as"]["role"],"areas":[key()["acts_as"]["area"]]}],"identities":[],"default_days":30,"longest_days":90});
        let hub = Hub::new(vec![
            (200, choices),
            (201, json!({"key":key(),"value":"wfk_once"})),
            (200, json!({"key":key(),"tenant":"t"})),
        ]);
        fs::create_dir_all(hub.dir().join("keys.json")).unwrap();
        fs::write(
            hub.dir().join("sessions.json"),
            json!({(&hub.base):"session"}).to_string(),
        )
        .unwrap();
        let mut args = vec!["create", "build", "--role", "Builder", "--install"];
        if json_mode {
            args.push("--json");
        }
        let (out, err) = hub.run(&args, "", 1);
        assert_eq!(out.matches("wfk_once").count(), 1);
        assert!(
            err.contains("key_sample")
                && err.contains("could not install")
                && !err.contains("wfk_once"),
            "{err}"
        );
        if json_mode {
            assert_eq!(serde_json::from_str::<Value>(&out).unwrap()["key"], key());
        }
    }
}

#[test]
fn explicit_grants_missing_from_choices_are_judged_by_the_hub() {
    for (option, id, kind, field) in [
        ("--role", "rol_admin", "permission-required", "role_id"),
        ("--identity", "aid_private", "may-not-act-as", "identity_id"),
    ] {
        let hub = Hub::new(vec![
            (
                200,
                json!({"roles":[],"identities":[{"kind":"identity","identity_id":"aid_allowed","name":id,"role":null,"area":null}],"default_days":30,"longest_days":90}),
            ),
            (
                403,
                json!({"type":format!("urn:blizzard:problem:{kind}"),"verb":"runner:add","area":"tenant","detail":"denied"}),
            ),
        ]);
        let (_, err) = hub.run(&["create", "build", option, id], "", 1);
        assert!(err.contains("runner:add in tenant"), "{err}");
        hub.request("GET /api/keys/choices ");
        let post = hub.request("POST /api/keys ");
        let body: Value = serde_json::from_str(post.split_once("\r\n\r\n").unwrap().1).unwrap();
        assert_eq!(body["acts_as"][field], id);
    }
}

#[test]
fn install_rejects_argv_without_echoing_the_value() {
    Hub::new(vec![]).run(&["install", "wfk_pasted"], "", 2);
}

#[test]
fn identity_creation_and_key_refusals() {
    let choices = json!({"roles":[],"identities":[{"kind":"identity","name":"robot","identity_id":"id_bot","role":null,"area":null}],"default_days":30,"longest_days":90});
    let hub = Hub::new(vec![
        (200, choices),
        (
            422,
            json!({"type":"urn:blizzard:problem:key-lifetime","title":"Key lifetime too long","status":422,"detail":"Choose at most 90 days.","longest_days":90,"instance":"/api/keys"}),
        ),
    ]);
    let (_, stderr) = hub.run(
        &[
            "create",
            "build",
            "--identity",
            "robot",
            "--expires-days",
            "91",
        ],
        "",
        1,
    );
    assert!(stderr.contains("90"), "{stderr}");
    hub.request("GET /api/keys/choices ");
    let post = hub.request("POST /api/keys ");
    let body: Value = serde_json::from_str(post.split_once("\r\n\r\n").unwrap().1).unwrap();
    assert_eq!(
        body["acts_as"],
        json!({"kind":"identity","identity_id":"id_bot"})
    );
    for args in [
        &["list"][..],
        &["create", "build", "--role", "Builder"],
        &["revoke", "build"],
    ] {
        for (status, kind, detail, expected) in [
            (
                404,
                "flag-off",
                "not available yet: it is behind the flag access-keys, which is off",
                "access-keys",
            ),
            (
                409,
                "sign-in-disabled",
                "Access keys require sign-in.",
                "sign-in",
            ),
        ] {
            let hub = Hub::new(vec![(
                status,
                json!({"type":format!("urn:blizzard:problem:{kind}"),"title":"Unavailable","status":status,"detail":detail,"instance":"/api/keys","flag":"access-keys"}),
            )]);
            let (_, stderr) = hub.run(args, "", 1);
            assert!(stderr.contains(expected), "{stderr}");
        }
    }
}

#[test]
fn install_verifies_before_swapping_one_tenant_and_uninstall_is_local() {
    let presented = json!({"tenant":"t","key":key()});
    let hub = Hub::new(vec![
        (200, presented.clone()),
        (
            401,
            json!({"type":"urn:blizzard:problem:authentication-unresolved","title":"Unknown","status":401,"detail":"Unknown credential","instance":"/api/keys/self"}),
        ),
        (200, presented),
    ]);
    let other =
        json!({"key_id":"key_other","name":"second","value":"wfk_other","expires_at":"later"});
    fs::create_dir_all(hub.dir()).unwrap();
    let path = hub.dir().join("keys.json");
    fs::write(
        &path,
        json!({(&hub.base):{"another":other},"https://other.example":{"t":other}}).to_string(),
    )
    .unwrap();
    let (_, stderr) = hub.run(&["install", "--json"], "wfk_pasted\n", 0);
    assert!(!stderr.contains("sign-in"));
    let before = fs::read(&path).unwrap();
    let installed: Value = serde_json::from_slice(&before).unwrap();
    assert_eq!(
        installed[&hub.base]["t"],
        json!({"key_id":"key_sample","name":"build","expires_at":key()["expires_at"],"value":"wfk_pasted"})
    );
    hub.run(&["install"], "wfk_pasted_bad", 1);
    assert_eq!(before, fs::read(&path).unwrap());
    fs::write(
        hub.dir().join("sessions.json"),
        json!({(&hub.base):"stored-session"}).to_string(),
    )
    .unwrap();
    let (_, stderr) = hub.run(&["install"], "wfk_pasted_new", 0);
    assert!(stderr.contains("--as-key build"));
    for token in ["wfk_pasted", "wfk_pasted_bad", "wfk_pasted_new"] {
        let req = hub.request("GET /api/keys/self ").to_ascii_lowercase();
        assert!(req.contains(&format!("authorization: bearer {token}\r\n")));
        assert!(!req.contains("stored-session"));
    }
    assert!(
        fs::read_to_string(&path)
            .unwrap()
            .contains("wfk_pasted_new")
    );
    hub.run(&["uninstall", "build", "--tenant", "t"], "", 0);
    let after: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
    assert_eq!(
        after,
        json!({(&hub.base):{"another":other},"https://other.example":{"t":other}})
    );
}

#[test]
fn create_replace_list_and_revoke() {
    let mut replacement = key();
    replacement["key_id"] = json!("key_01J9Z3M0P8QK7V2S4W6X8Y0A1B");
    let choices = json!({"roles":[{"role":key()["acts_as"]["role"],"areas":[]},{"role":{"role_id":"rol_other","name":"Other"},"areas":[key()["acts_as"]["area"]]}],"identities":[],"default_days":30,"longest_days":90});
    let hub = Hub::new(vec![
        (200, choices),
        (200, json!([key()])),
        (201, json!({"key":key(),"value":"wfk_new"})),
        (200, json!({"key":key(),"tenant":"t"})),
        (200, json!([key()])),
        (200, json!([key(), replacement])),
        (200, json!([key(), replacement])),
        (204, Value::Null),
        (200, json!([])),
        (204, Value::Null),
        (204, Value::Null),
        (
            401,
            json!({"type":"urn:blizzard:problem:authentication-required"}),
        ),
        (403, json!({"type":"urn:blizzard:problem:people-only"})),
        (204, Value::Null),
    ]);
    let (stdout, stderr) = hub.run(
        &[
            "create",
            "build",
            "--role",
            "Builder",
            "--project",
            "demo",
            "--expires-days",
            "10",
            "--replace",
            "--install",
            "--json",
        ],
        "",
        0,
    );
    assert_eq!(stdout.matches("wfk_new").count(), 1);
    assert!(!stderr.contains("wfk_new"));
    hub.request("GET /api/keys/choices ");
    hub.request("GET /api/keys ");
    let post = hub.request("POST /api/keys ");
    let body: Value = serde_json::from_str(post.split_once("\r\n\r\n").unwrap().1).unwrap();
    assert_eq!(
        body,
        json!({"name":"build","acts_as":{"kind":"person","role_id":"rol_a","area":{"kind":"project","project_id":"p"}},"expires_in_days":10,"replaces":"key_sample"})
    );
    assert!(
        hub.request("GET /api/keys/self ")
            .contains("Bearer wfk_new")
    );
    let (list, _) = hub.run(&["list", "--all"], "", 0);
    for text in [
        "expiring soon",
        "Alex",
        "Builder",
        "demo",
        "2027-01-01",
        "last used never",
    ] {
        assert!(list.contains(text), "{list}");
    }
    hub.request("GET /api/tenant/keys ");
    fs::write(
        hub.dir().join("sessions.json"),
        json!({(&hub.base):"stored-session"}).to_string(),
    )
    .unwrap();
    assert!(hub.run(&["revoke", "build"], "", 1).1.contains("key id"));
    hub.request("GET /api/keys ");
    hub.run(&["revoke", "key_01J9Z3M0P8QK7V2S4W6X8Y0A1B"], "", 0);
    hub.request("GET /api/keys ");
    hub.request("DELETE /api/keys/key_01J9Z3M0P8QK7V2S4W6X8Y0A1B ");
    hub.run(&["revoke", "key_01ARZ3NDEKTSV4RRFFQ69G5FAV"], "", 0);
    hub.request("GET /api/keys ");
    hub.request("DELETE /api/keys/key_01ARZ3NDEKTSV4RRFFQ69G5FAV ");
    hub.run(&["revoke", "key_other", "--as-key", "build"], "", 0);
    assert!(
        hub.request("DELETE /api/keys/key_other ")
            .contains("Bearer wfk_new")
    );
    hub.run(&["revoke", "key_next"], "", 0);
    assert!(
        hub.request("GET /api/keys ")
            .contains("Bearer stored-session")
    );
    assert!(hub.request("GET /api/keys ").contains("Bearer wfk_new"));
    assert!(
        hub.request("DELETE /api/keys/key_next ")
            .contains("Bearer wfk_new")
    );
}

fn device(answer: Value, status: u16, exit: i32) -> (Hub, String) {
    let hub = Hub::new(vec![
        (
            200,
            json!({"device_code":"private-device","user_code":"ABCD-2345","verification_uri":"https://hub.test/activate","interval":1,"expires_in":60}),
        ),
        (status, answer),
    ]);
    let (out, err) = hub.command(
        "login",
        &["--code", "--machine-name", "build & test"],
        "",
        exit,
    );
    assert!(err.contains("ABCD-2345") && err.contains("https://hub.test/activate"));
    assert!(!out.contains("ABCD-2345") && !out.contains("https://hub.test/activate"));
    if exit != 0 {
        assert!(out.is_empty());
    }
    for secret in ["private-device", "private-token"] {
        assert!(!format!("{out}{err}").contains(secret));
    }
    let start = hub.request("POST /api/auth/device/code");
    assert!(
        start.contains("application/x-www-form-urlencoded")
            && start.contains("machine_name=build+%26+test")
    );
    let poll = hub.request("POST /api/auth/device/token");
    assert!(poll.contains("device_code=private-device") && poll.contains("client_id=winter-cli"));
    (hub, err)
}

#[test]
fn device_login_stores_only_the_granted_credential() {
    for kind in ["session", "key"] {
        let mut token = json!({"kind":kind,"token_type":"Bearer","access_token":"private-token"});
        if kind == "key" {
            token["key"] = key();
            token["tenant_id"] = json!("tenant");
            token["access_token"] = json!("wfk_private-token");
        }
        let (hub, _) = device(token, 200, 0);
        let read = |name| fs::read_to_string(hub.dir().join(name)).unwrap_or_default();
        assert_eq!(
            read("sessions.json").contains("private-token"),
            kind == "session"
        );
        assert_eq!(
            read("keys.json").contains("wfk_private-token"),
            kind == "key"
        );
    }
}

#[test]
fn device_login_explains_terminal_errors_without_writing() {
    for (error, message) in [
        (json!({"error":"access_denied"}), "denied"),
        (json!({"error":"expired_token"}), "expired"),
        (json!({"error":"invalid_grant"}), "used"),
        (
            json!({"error":"access_denied","error_description":"role no longer granted"}),
            "role no longer granted",
        ),
    ] {
        let (hub, err) = device(error, 400, 1);
        assert!(err.contains(message), "{err}");
        for name in ["sessions.json", "keys.json"] {
            assert!(!hub.dir().join(name).exists());
        }
    }
}

#[test]
fn device_login_defaults_to_the_hostname_and_reports_an_off_flag() {
    let hub = Hub::new(vec![(
        404,
        json!({"type":"urn:blizzard:problem:flag-off","detail":"access-keys is off","error":"invalid_request"}),
    )]);
    let (_, err) = hub.command("login", &["--code"], "", 1);
    assert!(err.contains("access-keys is off"));
    let request = hub.request("POST /api/auth/device/code");
    let body = request.split_once("\r\n\r\n").unwrap().1;
    let host = Command::new("uname").arg("-n").output().unwrap();
    let expected = String::from_utf8(host.stdout).unwrap();
    assert!(
        url::form_urlencoded::parse(body.as_bytes())
            .any(|(k, v)| k == "machine_name" && v == expected.trim())
    );
}

#[test]
fn device_login_explains_initial_refusals_without_polling() {
    for (status, error, words) in [
        (400, "invalid_request", "1–64 printable characters"),
        (429, "slow_down", "wait before trying again"),
    ] {
        let hub = Hub::new(vec![(status, json!({"error":error}))]);
        let (out, err) = hub.command("login", &["--code", "--machine-name", "build"], "", 1);
        assert!(out.is_empty());
        assert!(err.contains(words), "{err}");
        hub.request("POST /api/auth/device/code");
        assert!(hub.requests.try_recv().is_err());
    }
}
