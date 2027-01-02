"""Run with Python after cargo build -p winter-hub; --reference exercises the Python CLI."""

import base64
import hashlib
import json
import select
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from email.message import Message
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = "--reference" in sys.argv
if REFERENCE:
    sys.argv.remove("--reference")
CLI = [str(ROOT / "tests/fleet-cli/reference"), "hub"] if REFERENCE else [str(ROOT / "target/debug/winter-hub")]
# The native client leads an error with the shared lower-case form; the Python one capitalizes it.
ERROR = "Error: " if REFERENCE else "error: "
LIFETIME_QUERY = "" if REFERENCE else "&include_key_lifetime=true"
OTHER = {"https://other.invalid": "unrelated"}
READER = {
    "role_id": "r",
    "name": "Reader",
    "builtin": None,
    "verbs": ["fleet:view"],
    "revision": 7,
    "editable": ["fleet:view", "chunk:control"],
    "holders": None,
}
TENDER: dict[str, object] = {
    "sentinel_id": "sn_1",
    "name": "gardener",
    "lifetime_scope": "project",
    "acts_as": {"identity_id": "i", "name": "Bot"},
    "person": {"user_id": "u", "name": "Ada"},
    "wake": ["garden.proposal.raised", "every 60m"],
    "standing": {"paused": False, "cause": None, "by": None, "at": None},
    "editable": True,
    "seats": [
        {"project": {"project_id": project, "slug": slug, "name": slug}, "queue": [], "queued": queued}
        for project, slug, queued in (("p", "demo", 1), ("q", "other", 2))
    ],
    "removed_at": None,
}
CONVERSATION: dict[str, object] = {
    "conversation_id": "cv_1",
    "project": {"project_id": "p", "slug": "demo", "name": "Demo"},
    "definition_version": 3,
    "opened_at": "noon",
    "ended_at": None,
    "end_cause": None,
    "maybe_incomplete": False,
    "wakes": [
        {
            "wake_id": "wk_1",
            "kind": "garden.proposal.raised",
            "project": None,
            "subject": {"kind": "proposal", "id": "gp_1", "name": "Prune"},
            "step": None,
            "queued_at": "dawn",
            "started_at": "noon",
            "closed_at": None,
            "outcome": None,
            "acts": [
                {
                    "act_id": "ac_1",
                    "at": "later",
                    "kind": "proposal.accept",
                    "verb": None,
                    "subject": {"kind": "proposal", "id": "gp_1", "name": "Prune"},
                    "person": None,
                    "identity": None,
                    "via": "sentinel",
                    "via_name": "gardener",
                    "key_id": None,
                    "wake_id": "wk_1",
                }
            ],
        }
    ],
    "turns": 1,
    "context_tokens": None,
    "runner": {"runner_id": "rn_1", "name": "box"},
}
ENDED = {**CONVERSATION, "ended_at": "dusk", "end_cause": "queue-empty"}
PROJECT = {
    "project_id": "p",
    "slug": "demo",
    "name": "Café",
    "description": "",
    "color": "#123456",
    "revision": 2,
    "created_at": "now",
}
LINK: dict[str, object] = {
    "project_id": "p",
    "repository_id": "r",
    "slug": "web",
    "name": "Web",
    "linked": True,
    "revision": 4,
    "position": 0.000012345678,
    "base_branch": None,
    "effective_base_branch": "main",
    "check_slugs": [],
}


type Reply = tuple[int, object]
type Body = dict[str, object] | bytes | None


def said(seq: int, text: str | None, wake: str = "wk_1") -> dict[str, object]:
    """The turn at place ``seq``; one with no text was too large to keep."""
    turn: dict[str, object] = {
        "index": seq,
        "kind": "asst",
        "timestamp": None,
        "text": text,
        "tool": None,
        "thinking_redacted": False,
        "sidechain": None,
        "truncated": False,
    }
    return {"seq": seq, "wake_id": wake, "call_ids": [], "turn": None if text is None else turn}


def turns_read(conversation: dict[str, object], *turns: dict[str, object], next_seq: int | None = None) -> Reply:
    return 200, {"conversation": conversation, "turns": list(turns), "next_seq": next_seq}


ACCESS_ON: Reply = (200, {"flags": {"project-access": True}, "overridden": []})


class AdminCommands(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.calls: list[tuple[str, str, Body, Message]] = []
        self.script: list[Reply] = []
        calls, script = self.calls, self.script

        class Peer(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def respond(self) -> None:
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                body = json.loads(raw) if raw and self.headers.get_content_type() == "application/json" else raw or None
                calls.append((self.command, self.path, body, self.headers))
                status, reply = script.pop(0) if script else (500, None)
                self.send_response(status)
                self.send_header("Content-Type", "application/yaml" if isinstance(reply, bytes) else "application/json")
                self.end_headers()
                self.wfile.write(reply if isinstance(reply, bytes) else json.dumps(reply).encode())

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = respond

        server = HTTPServer(("127.0.0.1", 0), Peer)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.env = {
            "HOME": tmp.name,
            "XDG_CONFIG_HOME": tmp.name,
            "LANG": "C.UTF-8",
            "PATH": "/usr/bin:/bin",
            "BZ_HUB_URL": self.base,
            "BZ_HUB_TENANT": "ambient",
        }
        darwin = sys.platform == "darwin"
        config = self.home / "Library/Application Support" if darwin else self.home
        self.state = config if darwin else self.home / ".local/state"
        self.sessions = self.state / "winter/fleet/sessions.json"
        self.config_sessions = config / "winter/fleet/sessions.json"
        self.legacy_sessions = config / "blizzard/sessions.json"
        self.sessions.parent.mkdir(parents=True)
        self.sessions.write_text(json.dumps({**OTHER, self.base + "/": "previous"}))

    def invoke(self, args: str, *replies: Reply, stdin: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
        self.calls.clear()
        self.script.extend(replies)
        p = subprocess.run(
            [*CLI, *args.split()], cwd=self.home, env=self.env, input=stdin, capture_output=True, text=True, timeout=20
        )
        self.assertEqual(p.returncode, code, (args, p.stdout, p.stderr))
        if not code:
            self.assertEqual(p.stderr, "")
        self.assertEqual(len(self.calls), len(replies), (args, self.calls))
        for _, path, _, headers in self.calls:
            if path == "/api/auth/cli/token":
                self.assertIsNone(headers.get("Authorization"))
            if path.startswith("/api/admin/") or path.startswith("/api/auth/"):
                self.assertIsNone(headers.get("X-Winter-Tenant"))
        return p

    def guarded(self, args: str, *replies: Reply, code: int = 0) -> subprocess.CompletedProcess[str]:
        result = self.invoke(args, ACCESS_ON, *replies, code=code)
        self.assertEqual(self.calls[0][:3], ("GET", "/api/flags", None))
        return result

    def write(self, method: str, path: str, body: Body, revision: str | None = None) -> None:
        call = self.calls[-1]
        self.assertEqual(call[:3], (method, path, body))
        self.assertEqual(call[3]["X-Winter-Door"], "cli")
        self.assertEqual(call[3]["If-Match"], revision)

    def test_member_list_without_grants_or_removable(self) -> None:
        member: dict[str, object] = {
            "user_id": "u",
            "username": "alice",
            "display_name": "Alice",
            "email": "alice@example.org",
            "role": "guest",
            "hub_admin": False,
            "created_at": "now",
            "identities": [],
            "assignable_roles": [],
            "revocable": False,
        }
        listed = self.invoke("member list", (200, [member]))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/members", None))
        self.assertEqual(listed.stdout, "u  alice  guest  email=alice@example.org\n")

    def test_invite_list_without_role_id_or_project_id(self) -> None:
        invitation = {
            "invitation_id": "i",
            "email": "alice@example.org",
            "role": "guest",
            "created_by": "admin",
            "created_at": "now",
            "expires_at": "later",
            "state": "live",
            "accepted_by": None,
        }
        listed = self.invoke("invite list", (200, {"invitations": [invitation]}))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/invitations", None))
        self.assertEqual(listed.stdout, "i  alice@example.org  guest  live  issued by admin  expires_at=later\n")

    @unittest.skipIf(REFERENCE, "native work commands and options")
    def test_people_work(self):
        verbs = [
            {"verb": "fleet:view", "held_in": "project", "help": "Read the fleet"},
            {"verb": "user:manage", "held_in": "tenant", "help": "Manage members"},
        ]
        work = {"chunks": 7, "cadences": 3, "sentinels": 0}
        with_sentinels = {**work, "sentinels": 2}
        act = {
            "act_id": "a",
            "at": "now",
            "kind": "chunk.promote",
            "verb": "chunk:control",
            "person": {"user_id": "u", "name": "Ann"},
            "identity": None,
            "via": "session",
            "via_name": None,
            "subject": {"kind": "chunk", "id": "c", "name": "c"},
        }
        acts = {"entries": [act], "next_cursor": None}
        chunks: dict[str, object] = {"chunks": [], "next_cursor": None, "board_done_policy": None}
        cases: list[tuple[str, str, str, Body, object, object, str]] = [
            (
                "verb list",
                "GET",
                "/api/verbs",
                None,
                verbs,
                verbs,
                "fleet:view  project  Read the fleet\nuser:manage  tenant  Manage members",
            ),
            ("member work u", "GET", "/api/members/u/work", None, work, work, "chunks: 7  cadences: 3"),
            (
                "member work u",
                "GET",
                "/api/members/u/work",
                None,
                with_sentinels,
                with_sentinels,
                "chunks: 7  cadences: 3  sentinels: 2",
            ),
            (
                "handover u v",
                "POST",
                "/api/handovers",
                {"from_user_id": "u", "to_user_id": "v"},
                work,
                work,
                "chunks: 7  cadences: 3",
            ),
            (
                "admin carry-over --tenant t v",
                "POST",
                "/api/admin/tenants/t/carry-over",
                {"user_id": "v"},
                None,
                {"tenant_id": "t", "user_id": "v", "carried_over": True},
                "assigned carried-over work in t to v",
            ),
            (
                "member revoke u --hand-to a+b",
                "DELETE",
                "/api/members/u?hand_to=a%2Bb",
                None,
                None,
                {"user_id": "u", "revoked": True},
                "revoked u's membership",
            ),
            ("chunk acts c", "GET", "/api/chunks/c/acts?limit=1000", None, acts, {"entries": [act]}, "Ann (u)"),
            (
                "chunk list --awaiting-person",
                "GET",
                "/api/chunks?board_window=true&awaiting_person=true&limit=100",
                None,
                chunks,
                [],
                "no chunks",
            ),
        ]
        for args, method, path, body, answer, expected, text in cases:
            with self.subTest(args=args):
                reply = (204 if answer is None else 200, answer)
                self.assertIn(text, self.invoke(args, reply).stdout)
                result = self.invoke(args + " --json", reply)
                self.assertEqual(json.loads(result.stdout), expected)
                self.assertEqual(self.calls[0][:3], (method, path, body))
                if not path.startswith("/api/admin/"):
                    self.assertEqual(self.calls[0][3]["X-Winter-Tenant"], "ambient")
                self.check_work_refusals(args, method, path, body)
        self.invoke("admin carry-over v", code=2)
        keyed = {
            **act,
            "act_id": "keyed",
            "identity": {"identity_id": "i", "name": "grok-bot"},
            "via": "key",
            "key_id": "key_1",
            "via_name": "nightly",
        }
        history = self.invoke("chunk acts c", (200, {**acts, "entries": [keyed, act]})).stdout.splitlines()
        self.assertIn("person=Ann (u)  identity=grok-bot  via=key nightly", history[0])
        self.assertIn("person=Ann (u)  identity=-  via=session", history[1])
        second = {**act, "act_id": "b", "person": None, "via": "runner"}
        result = self.invoke(
            "chunk acts c --json", (200, {**acts, "next_cursor": "next"}), (200, {**acts, "entries": [second]})
        )
        self.assertEqual(json.loads(result.stdout), {"entries": [act, second]})
        self.assertEqual(self.calls[1][1], "/api/chunks/c/acts?limit=1000&cursor=next")
        self.invoke(
            "chunk list --project p --all --awaiting-person --json",
            (200, {**chunks, "next_cursor": "more"}),
            (200, chunks),
        )
        self.assertEqual(self.calls[1][1], "/api/chunks?project=p&awaiting_person=true&limit=100&cursor=more")

    @unittest.skipIf(REFERENCE, "native actor filter")
    def test_events_by_actor(self):
        act = {
            "act_id": "a",
            "at": "now",
            "kind": "chunk.promote",
            "verb": "chunk:control",
            "person": {"user_id": "u", "name": "Ann"},
            "identity": {"identity_id": "aid_1", "name": "Builder"},
            "via": "agent",
            "via_name": "planner",
            "subject": {"kind": "chunk", "id": "c", "name": "Fix login"},
        }
        row = {
            "id": 1,
            "recorded_at": "now",
            "severity": "info",
            "kind": "act",
            "message": "chunk.promote",
            "runner_id": None,
            "runner_name": None,
            "chunk_id": "c",
            "lease_id": None,
            "node_name": None,
            "detail": None,
            "act": act,
        }
        page = {"events": [row], "next_cursor": "older"}
        result = self.invoke("events --actor agents", (200, page))
        self.assertEqual(self.calls[0][1], "/api/events?actor=agents")
        self.assertIn(
            "chunk.promote  Fix login (c)  via=agent planner  identity=Builder (aid_1)  person=Ann (u)", result.stdout
        )
        self.assertIn("next cursor: older", result.stdout)
        keyed = {**act, "via": "key", "via_name": "nightly", "key_id": "key_1", "identity": None}
        result = self.invoke(
            "events --actor key:key_1", (200, {"events": [{**row, "act": keyed}], "next_cursor": None})
        )
        self.assertEqual(parse_qs(urlsplit(self.calls[0][1]).query), {"actor": ["key:key_1"]})
        self.assertIn("via=key nightly (key_1)  identity=-", result.stdout)
        older = {**row, "id": 2, "act": {**act, "act_id": "b", "person": None}}
        result = self.invoke(
            "events --actor identity:aid_1 --chunk c --all --json",
            (200, page),
            (200, {"events": [older], "next_cursor": None}),
        )
        self.assertEqual(json.loads(result.stdout), [row, older])
        filters = {"chunk_id": ["c"], "actor": ["identity:aid_1"], "limit": ["1000"]}
        queries = [parse_qs(urlsplit(call[1]).query) for call in self.calls]
        self.assertEqual(queries, [filters, {**filters, "cursor": ["older"]}])

    def check_work_refusals(self, args: str, method: str, path: str, body: Body) -> None:
        admin = path.startswith("/api/admin/")
        permission = "tenant:admin in hub" if admin else "user:manage in tenant"
        if path.startswith("/api/chunks") or path == "/api/verbs":
            permission = "fleet:view in demo"
        problems = [
            (401, "authentication-required", "sign in"),
            (403, "permission-required", f"needs {permission}"),
            (404, "tenant-not-found", "no such tenant"),
            (503, "hub-store-unavailable", "store unavailable"),
        ]
        if not admin:
            problems.extend(
                [(400, "tenant-credential-mismatch", "wrong tenant"), (409, "tenant-required", "choose tenant")]
            )
        if admin or method == "DELETE":
            problems.append((404, "member-not-found", "no such member"))
        if method == "DELETE" or path == "/api/handovers":
            problems.append((403, "membership-change-refused", "cannot hand work to that member"))
        if method == "DELETE":
            problems.append((409, "last-admin-kept", "last administrator"))
        if args.startswith("chunk acts"):
            problems.append((404, "chunk-not-found", "no such chunk"))
        if path.startswith("/api/chunks"):
            problems.append((422, "malformed-cursor", "malformed cursor"))
        for status, kind, detail in problems:
            problem = {"type": f"urn:blizzard:problem:{kind}", "status": status, "detail": detail}
            replies: list[Reply] = [(status, problem)]
            expected = detail
            if kind == "authentication-required":
                expected = "not authenticated"
            if not admin and kind in ("tenant-required", "tenant-not-found"):
                expected = "you belong to several tenants" if status == 409 else "no tenant ambient you can enter"
                replies.append((503, {"detail": "unavailable"}))
            if kind == "malformed-cursor":
                page: dict[str, object] = (
                    {"entries": []} if args.startswith("chunk acts") else {"chunks": [], "board_done_policy": None}
                )
                replies.insert(0, (200, {**page, "next_cursor": "bad"}))
            for mode in ("", " --json"):
                with self.subTest(kind=kind, mode=mode):
                    error = self.invoke(args + mode, *replies, code=1)
                    self.assertIn(expected, error.stderr)
                    self.assertEqual(error.stdout, "")
                    self.assertEqual(self.calls[0][:3], (method, path, body))
                    if kind == "malformed-cursor":
                        self.assertEqual(self.calls[1][:3], ("GET", path + "&cursor=bad", None))
                    elif len(replies) > 1:
                        self.assertEqual(self.calls[1][:3], ("GET", "/api/me", None))

    @unittest.skipIf(REFERENCE, "native role commands")
    def test_roles(self):
        created = self.guarded("role create Reader --verb fleet:view --json", (201, READER))
        self.write("POST", "/api/roles", {"name": "Reader", "verbs": ["fleet:view"]})
        self.assertEqual(json.loads(created.stdout), READER)
        listed = self.invoke("role list", (200, [READER]))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/roles", None))
        self.assertIn("Reader", listed.stdout)
        shown = self.invoke("role show r", (200, [READER]))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/roles", None))
        self.assertIn("fleet:view", shown.stdout)
        edit = "role edit Reader --add chunk:control --remove fleet:view"
        self.guarded(edit, (200, [READER]), (200, {**READER, "verbs": ["chunk:control"], "revision": 8}))
        self.write("PATCH", "/api/roles/r", {"add": ["chunk:control"], "remove": ["fleet:view"]}, "7")
        stale = self.guarded(edit, (200, [READER]), (409, {"detail": "Role has changed"}), code=1)
        self.assertIn("Role has changed", stale.stderr)
        self.assertEqual(self.calls[-1][3]["If-Match"], "7")
        self.invoke("role edit Reader", code=2)

    @unittest.skipIf(REFERENCE, "native identity commands")
    def test_identities(self):
        area = {"kind": "project", "project_id": "p"}
        grant = {
            "area": {**area, "slug": "demo", "name": "Café"},
            "role": {"role_id": "r", "name": "Reader"},
            "assignable_role_ids": ["r"],
            "revocable": True,
        }
        bot: dict[str, object] = {"identity_id": "i", "name": "Bot", "grant": grant, "used_by": [], "usable": True}
        tenant = {"kind": "tenant"}
        wide = {**bot, "grant": {**grant, "area": {**tenant, "project_id": None, "slug": None, "name": None}}}
        create = "identity create Bot --role Reader"
        self.guarded(create, (200, [READER]), (201, wide))
        self.write("POST", "/api/identities", {"name": "Bot", "role_id": "r", "area": tenant})
        self.guarded(create + " --project demo", (200, {"project_id": "p"}), (200, [READER]), (201, bot))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identity-projects/demo", None))
        self.write("POST", "/api/identities", {"name": "Bot", "role_id": "r", "area": area})
        self.guarded(create + " --project tenant", (200, {"project_id": "p"}), (200, [READER]), (201, bot))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identity-projects/tenant", None))
        self.write("POST", "/api/identities", {"name": "Bot", "role_id": "r", "area": area})
        listed = self.guarded("identity list", (200, [bot]))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identities", None))
        self.assertIn("project demo", listed.stdout)
        used = {**bot, "used_by": [{"kind": "routine", "id": "x", "name": "Nightly"}]}
        shown = self.guarded("identity show Bot", (200, [used]))
        self.assertIn("Nightly", shown.stdout)
        self.guarded("identity edit Bot --project demo", (200, {"project_id": "p"}), (200, [wide]), (200, bot))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identity-projects/demo", None))
        self.write("PATCH", "/api/identities/i", {"area": area})
        self.guarded("identity edit Bot --tenant-wide", (200, [bot]), (200, wide))
        self.write("PATCH", "/api/identities/i", {"area": tenant})
        self.invoke("identity edit Bot --tenant-wide --project demo", code=2)
        self.invoke("identity edit Bot", code=2)
        self.guarded("identity delete missing", (200, [bot]), code=1)
        self.guarded("identity delete Bot", (200, [wide]), (204, None))
        self.write("DELETE", "/api/identities/i", None)

    @unittest.skipIf(REFERENCE, "native role commands")
    def test_role_move_and_delete(self) -> None:
        roles: Reply = (200, [READER, {**READER, "role_id": "w", "name": "Writer"}])
        moved = {"moved": {"members": 1, "identities": 2, "invitations": 3, "keys": 0}}
        result = self.guarded("role move Reader w --json", roles, (200, moved))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/roles", None))
        self.write("POST", "/api/roles/r/moves", {"to_role_id": "w"})
        self.assertEqual(json.loads(result.stdout)["moved"]["identities"], 2)
        self.guarded("role delete Reader --json", roles, (204, None))
        self.write("DELETE", "/api/roles/r", None)

    @unittest.skipIf(REFERENCE, "native member grants")
    def test_member_grants(self) -> None:
        project: Reply = (200, {"project_id": "p"})
        roles: Reply = (200, [READER])
        member: dict[str, object] = {
            "user_id": "u",
            "username": "alice",
            "display_name": "Alice",
            "email": None,
            "role": "pending",
            "hub_admin": False,
            "created_at": "now",
            "identities": [],
            "assignable_roles": [],
            "revocable": False,
        }
        self.guarded("member grant alice Reader --project tenant --json", project, roles, (200, member))
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identity-projects/tenant", None))
        self.assertEqual(self.calls[-1][:3], ("PUT", "/api/members/alice/grants/p", {"role_id": "r"}))
        listed = self.guarded("member list --project tenant --json", project, (200, [member]))
        self.assertEqual(self.calls[-1][:3], ("GET", "/api/members?project=p", None))
        self.assertEqual(json.loads(listed.stdout)[0]["user_id"], "u")
        self.guarded("member revoke alice --project tenant --json", project, (204, None))
        self.assertEqual(self.calls[-1][:3], ("DELETE", "/api/members/alice/grants/p", None))
        self.guarded("member grant alice Reader --json", roles, (200, member))
        self.assertEqual(self.calls[-1][:3], ("PUT", "/api/members/alice", {"role": "r"}))
        self.guarded("member revoke alice --tenant-role --json", (204, None))
        self.assertEqual(self.calls[-1][:3], ("DELETE", "/api/members/alice/grants/tenant", None))

    @unittest.skipIf(REFERENCE, "native invitation grants")
    def test_invitation_grants(self) -> None:
        invitation = {
            "invitation_id": "i",
            "email": "alice@example.org",
            "role": "pending",
            "role_id": "r",
            "project_id": "p",
            "created_by": "admin",
            "created_at": "now",
            "expires_at": "later",
            "state": "live",
            "accepted_by": None,
        }
        self.guarded(
            "invite create --email alice@example.org --role Reader --project tenant --json",
            (200, {"project_id": "p"}),
            (200, [READER]),
            (201, {"invitation": invitation, "token": "once"}),
        )
        self.assertEqual(self.calls[1][:3], ("GET", "/api/identity-projects/tenant", None))
        body = {"email": "alice@example.org", "expires_in": 7, "role_id": "r", "project_id": "p"}
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/invitations", body))
        self.guarded("invite edit i --role r --json", (200, [READER]), (200, invitation))
        self.assertEqual(self.calls[-1][:3], ("PATCH", "/api/invitations/i", {"role_id": "r"}))

        # A role name may resemble a migrated built-in ID or even a minted ID.
        missing: Reply = (404, {"type": "urn:blizzard:problem:grant-refused", "detail": "Unknown role."})
        for name in ("rol_guest_gardeners", "rol_01JX4K2M7P1Q3R5S7T9V0W2X4Z"):
            catalogue: Reply = (200, [{**READER, "name": name}])
            self.guarded(
                f"invite create --email alice@example.org --role {name} --project tenant --json",
                (200, {"project_id": "p"}),
                missing,
                catalogue,
                (201, {"invitation": invitation, "token": "once"}),
            )
            self.assertEqual(self.calls[-1][:3], ("POST", "/api/invitations", body))
            self.guarded(f"invite edit i --role {name} --json", missing, catalogue, (200, invitation))
            self.assertEqual(self.calls[-1][:3], ("PATCH", "/api/invitations/i", {"role_id": "r"}))

        # A failed write without a definitive missing target must never be repeated.
        self.guarded("invite edit i --role rol_guest_gardeners", (500, {"detail": "unavailable"}), code=1)

        # A non-member hub administrator can issue and edit but cannot list roles or projects.
        project = "proj_01JX4K2M7P1Q3R5S7T9V0W2X4Y"
        role = "rol_01JX4K2M7P1Q3R5S7T9V0W2X4Y"
        created = {"invitation": {**invitation, "project_id": project, "role_id": role}, "token": "once"}
        command = f"invite create --email alice@example.org --project {project} --role"
        self.guarded(f"{command} {role}", (201, created))
        self.assertEqual(
            self.calls[1][:3], ("POST", "/api/invitations", {**body, "project_id": project, "role_id": role})
        )
        self.guarded(f"invite edit i --role {role}", (200, created["invitation"]))
        self.assertEqual(self.calls[1][:3], ("PATCH", "/api/invitations/i", {"role_id": role}))
        result = self.guarded(f"{command} contributor", (201, created))
        self.assertIn("invited alice@example.org as contributor", result.stdout)
        self.assertNotIn("pending", result.stdout)

    @unittest.skipIf(REFERENCE, "native access commands")
    def test_project_access_off(self) -> None:
        off: Reply = (200, {"flags": {"project-access": False}, "overridden": []})
        for command in (
            "role create Reader --verb fleet:view",
            "role edit missing --name Other",
            "role move missing Reader",
            "role delete missing",
            "member list --project missing",
            "member grant u guest --project missing",
            "member grant u Reader",
            "member revoke u --project missing",
            "member revoke u --tenant-role",
            "invite create --email alice@example.org --role guest --project missing",
            "invite create --email alice@example.org --role Reader",
            "invite edit i --role Reader",
            "identity list",
            "identity show missing",
            "identity create Bot --role missing",
            "identity create Bot --role Reader --project missing",
            "identity edit missing --project missing",
            "identity edit missing --role missing",
            "identity delete missing",
        ):
            with self.subTest(command=command):
                result = self.invoke(command, off, code=1)
                self.assertEqual(self.calls[0][:3], ("GET", "/api/flags", None))
                self.assertIn("not available yet: it is behind the flag project-access, which is off", result.stderr)

    @unittest.skipIf(REFERENCE, "native access commands")
    def test_project_access_disabled_after_discovery(self) -> None:
        off: Reply = (
            404,
            {
                "type": "urn:blizzard:problem:flag-off",
                "detail": "not available yet: it is behind the flag project-access, which is off",
                "flag": "project-access",
            },
        )
        result = self.guarded("role edit Reader --name Other", (200, [READER]), off, code=1)
        self.assertIn("project-access", result.stderr)

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_sentinels(self) -> None:
        listed = self.invoke("sentinel list", (200, [TENDER]))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/sentinels", None))
        self.assertEqual(listed.stdout, "gardener  sn_1  project  running  acts as Bot  3 queued\n")
        self.assertEqual(self.invoke("sentinel list", (200, [])).stdout, "no sentinels\n")

        shown = self.invoke("sentinel show gardener", (200, TENDER))
        self.assertEqual(self.calls[0][:3], ("GET", "/api/sentinels/gardener", None))
        self.assertIn("project demo: 1 queued\nproject other: 2 queued", shown.stdout)
        for project in ("demo", "p"):
            narrowed = self.invoke(f"sentinel show gardener --project {project}", (200, TENDER))
            self.assertIn("project demo", narrowed.stdout)
            self.assertNotIn("other", narrowed.stdout)
        narrowed = self.invoke("sentinel show gardener --project other --json", (200, TENDER))
        self.assertEqual([seat["project"]["slug"] for seat in json.loads(narrowed.stdout)["seats"]], ["other"])
        absent = self.invoke("sentinel show gardener --project absent", (200, TENDER))
        self.assertIn("nothing in project absent", absent.stdout)
        seat: dict[str, object] = {"project": None, "queue": [], "queued": 3}
        whole: dict[str, object] = {**TENDER, "lifetime_scope": "tenant", "seats": [seat]}
        kept = self.invoke("sentinel show gardener --project demo", (200, whole))
        self.assertIn("tenant, for every project: 3 queued", kept.stdout)
        kept = self.invoke("sentinel show gardener --project demo --json", (200, whole))
        self.assertEqual(json.loads(kept.stdout)["seats"], [seat])

        paused = {**TENDER, "standing": {"paused": True, "cause": "by hand", "by": TENDER["person"], "at": "now"}}
        self.assertIn("now paused", self.invoke("sentinel pause gardener", (200, paused)).stdout)
        self.write("POST", "/api/sentinels/gardener/pause", None)
        self.assertIn("paused by Ada since now (by hand)", self.invoke("sentinel show gardener", (200, paused)).stdout)
        self.assertIn("now running", self.invoke("sentinel resume gardener", (200, TENDER)).stdout)
        self.write("POST", "/api/sentinels/gardener/resume", None)
        self.assertIn("spent $0.00 over the last day, no limit", shown.stdout)
        standing = {"paused": True, "cause": "spend-limit", "by": None, "at": "now", "spent_usd": 10.5}
        over = {**TENDER, "standing": standing, "spent_last_day_usd": 11, "spend_limit_usd": 10}
        limited = self.invoke("sentinel show gardener", (200, over)).stdout
        self.assertIn("paused since now (spend-limit, $10.50 spent)\n", limited)
        self.assertIn("spent $11.00 over the last day, limit $10.00\n", limited)

        wake = {
            "wake_id": "wk_2",
            "kind": "by-hand",
            "project": None,
            "subject": None,
            "step": None,
            "queued_at": "now",
        }
        self.assertIn("wk_2", self.invoke("sentinel wake gardener --project demo", (200, wake)).stdout)
        self.write("POST", "/api/sentinels/gardener/wakes", {"project": "demo"})
        self.invoke("sentinel wake gardener --again wk_1", (200, wake))
        self.write("POST", "/api/sentinels/gardener/wakes", {"again": "wk_1"})

        deleted = self.invoke("sentinel delete gardener --json", (204, None))
        self.write("DELETE", "/api/sentinels/gardener", None)
        self.assertEqual(json.loads(deleted.stdout), {"sentinel": "gardener", "deleted": True})

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_a_sentinels_definition_prints_as_served(self) -> None:
        for served in (b"name: gardener\ninstructions: |\n  Caf\xc3\xa9\n", b"name: gardener", b"a: 1\n\n"):
            with self.subTest(served=served):
                printed = self.invoke("sentinel get gardener --yaml", (200, served))
                self.assertEqual(printed.stdout.encode(), served)
        self.assertEqual(self.calls[0][:3], ("GET", "/api/sentinels/gardener/definition", None))
        self.invoke("sentinel get gardener", code=2)

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_a_definition_is_sent_with_its_instructions_as_text(self) -> None:
        folder = self.home / "sentinels"
        folder.mkdir()
        (folder / "gardener.md").write_text("Tend.\nRest.\n")
        text: Body = {"name": "gardener", "instructions": "Tend.\nRest.\n"}
        (folder / "gardener.yaml").write_text("name: gardener\ninstructions: ./gardener.md\n")
        (folder / "gardener.json").write_text('{"name": "gardener", "instructions": "gardener.md"}')
        for file in ("gardener.yaml", "gardener.json"):
            applied = self.invoke(f"sentinel apply sentinels/{file}", (200, {"outcome": "created", "sentinel": TENDER}))
            self.write("PUT", "/api/sentinels", text)
            self.assertEqual(applied.stdout, "sentinel gardener created\n")
        dry = self.invoke(
            "sentinel apply sentinels/gardener.yaml --dry-run", (200, {"outcome": "created", "sentinel": None})
        )
        self.write("PUT", "/api/sentinels?dry_run=true", text)
        self.assertEqual(dry.stdout, "sentinel gardener would be created\n")
        block = "name: gardener\ninstructions: |\n  Tend.\n  Rest.\n"
        same = self.invoke("sentinel apply -", (200, {"outcome": "unchanged", "sentinel": TENDER}), stdin=block)
        self.write("PUT", "/api/sentinels", text)
        self.assertEqual(same.stdout, "sentinel gardener unchanged\n")

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_a_refused_definition_prints_each_fault_on_a_line(self) -> None:
        faults = [
            {"path": "wake[0]", "message": "duplicate wake"},
            {"path": "acts_as", "message": "expected nonempty text"},
            {"path": "", "message": "not a mapping"},
        ]
        problem: Reply = (
            422,
            {"type": "urn:blizzard:problem:definition-faults", "detail": "joined; faults", "faults": faults},
        )
        refused = self.invoke("sentinel apply -", problem, stdin="name: gardener\n", code=1)
        self.assertEqual(
            refused.stderr,
            "error: the definition was refused\nwake[0]: duplicate wake\nacts_as: expected nonempty text\nnot a mapping\n",
        )
        self.assertEqual(refused.stdout, "")

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_instructions_outside_the_definitions_folder_reach_no_request(self) -> None:
        folder = self.home / "sentinels"
        (folder / "sub").mkdir(parents=True)
        secret = self.home / "secret.md"
        secret.write_text("private")
        (folder / "link.md").symlink_to(secret)
        (folder / "up").symlink_to(self.home)
        definition = folder / "gardener.yaml"
        # No reply is scripted, so any request fails the call count.
        for path in (
            "../secret.md",
            str(secret),
            "./sub/../../secret.md",
            "./link.md",
            "up/secret.md",
            "../missing.md",
        ):
            with self.subTest(path=path):
                definition.write_text(f"name: gardener\ninstructions: {path}\n")
                refused = self.invoke("sentinel apply sentinels/gardener.yaml", code=1)
                self.assertIn("the definition's folder, so it was not read", refused.stderr)
                self.assertNotIn("private", refused.stderr)
        for path in ("./gardener.md", "gardener.md", str(secret)):
            with self.subTest(stdin=path):
                refused = self.invoke("sentinel apply -", stdin=f"name: gardener\ninstructions: {path}\n", code=1)
                self.assertIn("is a path", refused.stderr)

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_a_sentinels_conversations_list_every_page(self) -> None:
        path = "/api/sentinels/gardener/conversations"
        first = [{**CONVERSATION, "conversation_id": f"cv_{n}"} for n in range(50)]
        lost: dict[str, object] = {
            **CONVERSATION,
            "conversation_id": "cv_last",
            "project": None,
            "ended_at": "dusk",
            "end_cause": "runner-lost",
            "maybe_incomplete": True,
            "wakes": [],
            "turns": 2,
        }
        listed = self.invoke("sentinel conversation list gardener", (200, first), (200, [lost]))
        self.assertEqual(
            [call[:3] for call in self.calls], [("GET", path, None), ("GET", f"{path}?cursor=cv_49", None)]
        )
        lines = listed.stdout.splitlines()
        self.assertEqual(len(lines), 51)
        self.assertEqual(lines[0], "cv_0  project demo  opened noon  running  1 wake  1 turn")
        self.assertEqual(
            lines[-1], "cv_last  opened noon  ended dusk (runner-lost)  0 wakes  2 turns  may be incomplete"
        )
        both = self.invoke("sentinel conversation list gardener --json", (200, first), (200, [lost]))
        self.assertEqual(json.loads(both.stdout), [*first, lost])
        full = self.invoke("sentinel conversation list gardener", (200, first), (200, []))
        self.assertEqual(len(full.stdout.splitlines()), 50)

        none = self.invoke("sentinel conversation list gardener --project demo --search a&b", (200, []))
        self.assertEqual(none.stdout, "no conversations\n")
        query = parse_qs(urlsplit(self.calls[0][1]).query)
        self.assertEqual(query, {"project": ["demo"], "q": ["a&b"]})
        self.invoke("sentinel conversation list gardener --project demo --search ab", (200, first), (200, []))
        query = parse_qs(urlsplit(self.calls[1][1]).query)
        self.assertEqual(query, {"project": ["demo"], "q": ["ab"], "cursor": ["cv_49"]})
        self.assertIn(
            "unreadable", self.invoke("sentinel conversation list gardener", *[(200, first)] * 2, code=1).stderr
        )
        self.assertIn("missing argument", self.invoke("sentinel conversation list", code=2).stderr)

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_a_conversation_shows_its_wakes_acts_and_turns(self) -> None:
        path = "/api/sentinels/conversations/cv_1"
        lost = {**CONVERSATION, "ended_at": "dusk", "end_cause": "runner-lost", "maybe_incomplete": True}
        pages = (
            turns_read(lost, said(0, "Look.\x1b[2J"), said(1, None), next_seq=4),
            turns_read(lost, said(4, "Done.", "wk_2")),
        )
        shown = self.invoke("sentinel conversation show cv_1", *pages)
        self.assertEqual([call[1] for call in self.calls], [f"{path}?from_seq=0", f"{path}?from_seq=4"])
        self.assertEqual(
            shown.stdout,
            """cv_1  project demo
definition version 3
runner box (rn_1)
opened noon
ended dusk (runner-lost)
may be incomplete: its runner was lost
1 wake, 1 turn
  wk_1  garden.proposal.raised  proposal gp_1  queued_at=dawn  started_at=noon  running
    later  proposal.accept  proposal Prune
wake wk_1
  —  assistant
    Look.\\x1b[2J
  —  not kept: too large
wake wk_2
  —  assistant
    Done.
""",
        )
        whole = self.invoke("sentinel conversation show cv_1 --json", *pages)
        turns = [said(0, "Look.\x1b[2J"), said(1, None), said(4, "Done.", "wk_2")]
        self.assertEqual(json.loads(whole.stdout), {"conversation": lost, "turns": turns, "next_seq": None})
        bare = self.invoke("sentinel conversation show cv_1", turns_read(CONVERSATION))
        self.assertTrue(bare.stdout.endswith("\nno turns\n"))
        stuck = self.invoke("sentinel conversation show cv_1", turns_read(CONVERSATION, next_seq=0), code=1)
        self.assertIn("unreadable", stuck.stderr)

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_following_a_conversation_waits_at_a_gap_and_stops_at_its_end(self) -> None:
        path = "/api/sentinels/conversations/cv_1"
        replies = (
            turns_read(CONVERSATION, said(0, "zero"), said(2, "two")),
            turns_read(CONVERSATION, said(1, "one"), said(2, "two"), next_seq=5),
            turns_read(CONVERSATION, said(5, "five")),
            turns_read(ENDED, said(5, "five"), next_seq=7),
            turns_read(ENDED, said(7, "seven")),
        )
        places = [f"{path}?from_seq={n}" for n in (0, 1, 3, 3, 7)]
        followed = self.invoke("sentinel conversation show cv_1 --follow", *replies)
        self.assertEqual([call[1] for call in self.calls], places)
        words = ("zero", "one", "two", "five", "seven")
        printed = [line.strip() for line in followed.stdout.splitlines()]
        self.assertEqual([line for line in printed if line in words], list(words))
        self.assertEqual(printed.count("wake wk_1"), 1)
        self.assertLess(printed.index("seven"), printed.index("ended dusk (queue-empty)"))

        followed = self.invoke("sentinel conversation show cv_1 --follow --json", *replies)
        self.assertEqual([call[1] for call in self.calls], places)
        self.assertEqual(
            [json.loads(line) for line in followed.stdout.splitlines()],
            [said(seq, text) for seq, text in zip((0, 1, 2, 5, 7), words, strict=True)],
        )

        done = self.invoke("sentinel conversation show cv_1 --follow", turns_read(ENDED, said(3, "late")))
        self.assertEqual(done.stdout.count("ended dusk"), 1)
        self.assertIn("late", done.stdout)
        # The hub stops taking turns a few seconds from now.
        ended_at = (datetime.now(UTC) - timedelta(days=1) + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ended = {**ENDED, "ended_at": ended_at}
        late = (
            turns_read(ended, said(0, "zero"), said(2, "two")),
            turns_read(ended, said(1, "one"), said(2, "two"), said(3, "three")),
        )
        filled = self.invoke("sentinel conversation show cv_1 --follow --json", *late)
        self.assertEqual([call[1] for call in self.calls], [f"{path}?from_seq={n}" for n in (0, 1)])
        self.assertEqual([json.loads(line)["seq"] for line in filled.stdout.splitlines()], [0, 2, 1, 3])

        refused: Reply = (404, {"type": "urn:blizzard:problem:sentinel-conversation-not-found", "detail": "gone"})
        cut = self.invoke("sentinel conversation show cv_1 --follow", turns_read(CONVERSATION), refused, code=1)
        self.assertEqual(cut.stderr, "error: gone\n")

    @unittest.skipIf(REFERENCE, "native sentinel commands")
    def test_sentinels_off(self) -> None:
        message = "not available yet: it is behind the flag sentinels, which is off"
        off: Reply = (404, {"type": "urn:blizzard:problem:flag-off", "detail": message, "flag": "sentinels"})
        for command in (
            "sentinel list",
            "sentinel show gardener",
            "sentinel get gardener --yaml",
            "sentinel apply -",
            "sentinel apply - --dry-run",
            "sentinel pause gardener",
            "sentinel resume gardener",
            "sentinel wake gardener",
            "sentinel delete gardener",
            "sentinel conversation list gardener",
            "sentinel conversation show cv_1",
            "sentinel conversation show cv_1 --follow --json",
        ):
            with self.subTest(command=command):
                result = self.invoke(command, off, stdin="name: gardener\n", code=1)
                self.assertEqual((result.stdout, result.stderr), ("", f"error: {message}\n"))

    @unittest.skipIf(REFERENCE, "native key selection")
    def test_key_selection_cannot_change_a_sign_in(self):
        key = {"key_id": "key_1", "name": "box", "value": "wfk_test", "expires_at": "2027-01-01T00:00:00Z"}
        self.sessions.with_name("keys.json").write_text(json.dumps({self.base: {"ambient": key}}))
        original = self.sessions.read_bytes()
        for command in ("login --paste", "logout"):
            for explicit in (True, False):
                with self.subTest(command=command, explicit=explicit):
                    self.sessions.write_bytes(original)
                    if explicit:
                        self.env.pop("WH_KEY", None)
                    else:
                        self.env["WH_KEY"] = "box"
                    args = command + (" --as-key box" if explicit else "")
                    result = self.invoke(args, stdin="opaque\n", code=2)
                    self.assertIn("sign-in", result.stderr)
                    self.assertEqual(self.sessions.read_bytes(), original)

    def test_login_logout(self):
        for variable in ("WH_URL", "BZ_HUB_URL"):
            with self.subTest(variable=variable):
                self.login_logout(variable)

    def login_logout(self, variable: str) -> None:
        self.env.pop("WH_URL", None)
        self.env.pop("BZ_HUB_URL", None)
        self.env[variable] = self.base.replace("http:", "HTTP:") + "/"
        key = self.env[variable].rstrip("/")
        self.sessions.write_text(json.dumps({**OTHER, key + "/": "previous"}))
        p = self.invoke("login --paste", (200, {"token": "replacement"}), stdin="opaque\n")
        self.assertNotIn("replacement", p.stdout)
        url = p.stdout.splitlines()[0].split()[-1]
        self.assertTrue(url.lower().startswith(self.base + "/api/auth/authorize?"))
        query = parse_qs(urlsplit(url).query)
        method, path, body, _ = self.calls[0]
        self.assertEqual((method, path), ("POST", "/api/auth/cli/token"))
        assert isinstance(body, dict)
        verifier = body.pop("code_verifier")
        assert isinstance(verifier, str)
        self.assertEqual(body, {"code": "opaque", "redirect_uri": "urn:ietf:wg:oauth:2.0:oob"})
        self.assertEqual(query["redirect_uri"], [body["redirect_uri"]])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(query["code_challenge"], [challenge])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(json.loads(self.sessions.read_text()), {**OTHER, key: "replacement"})
        self.assertEqual(stat.S_IMODE(self.sessions.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.sessions.parent.stat().st_mode), 0o700)
        if sys.platform != "darwin":
            self.assertFalse((self.home / "winter").exists())
            self.assertFalse((self.home / "blizzard").exists())
        self.invoke("logout", (503, {}))
        self.assertEqual(self.calls[0][:3], ("POST", "/api/auth/logout", None))
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer replacement")
        self.assertEqual(json.loads(self.sessions.read_text()), OTHER)

    def test_an_old_session_file_is_read_until_the_state_one_is_written(self):
        olds = [self.legacy_sessions] if sys.platform == "darwin" else [self.config_sessions, self.legacy_sessions]
        for old in olds:
            with self.subTest(old=str(old.relative_to(self.home))):
                self.old_session_file_is_read_until_the_state_one_is_written(old)

    def old_session_file_is_read_until_the_state_one_is_written(self, old: Path) -> None:
        self.sessions.unlink(missing_ok=True)
        for f in (self.config_sessions, self.legacy_sessions):
            f.unlink(missing_ok=True)
        old.parent.mkdir(parents=True, exist_ok=True)
        legacy = json.dumps({**OTHER, self.base + "/": "previous"})
        old.write_text(legacy)
        for variable in ("WH_URL", "BZ_HUB_URL"):
            with self.subTest(variable=variable):
                self.env.pop("WH_URL", None)
                self.env.pop("BZ_HUB_URL", None)
                self.env[variable] = self.base
                self.invoke("project list", (200, {"projects": []}))
                self.assertEqual(self.calls[0][3]["Authorization"], "Bearer previous")
        self.invoke("login --paste", (200, {"token": "replacement"}), stdin="opaque\n")
        self.assertEqual(json.loads(self.sessions.read_text()), {**OTHER, self.base: "replacement"})
        self.assertEqual(stat.S_IMODE(self.sessions.stat().st_mode), 0o600)
        self.assertEqual(old.read_text(), legacy)
        self.invoke("project list", (200, {"projects": []}))
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer replacement")
        self.invoke("logout", (200, {}))
        self.invoke("project list", (200, {"projects": []}))
        self.assertIsNone(self.calls[0][3].get("Authorization"))
        self.assertEqual(old.read_text(), legacy)

    @unittest.skipIf(sys.platform == "darwin", "XDG state home is Linux behavior")
    def test_an_absolute_state_home_is_honored_and_a_relative_one_falls_back(self):
        for value, state in (("relative/state", self.state), (str(self.home / "xdg-state"), self.home / "xdg-state")):
            with self.subTest(XDG_STATE_HOME=value):
                self.env["XDG_STATE_HOME"] = value
                self.invoke("login --paste", (200, {"token": value}), stdin="opaque\n")
                written = json.loads((state / "winter/fleet/sessions.json").read_text())
                self.assertEqual(written[self.base], value)
        self.assertFalse((self.home / "relative").exists())

    def test_conflicting_hub_urls_refuse_before_any_request(self):
        before = self.sessions.read_bytes()
        self.env["WH_URL"] = "http://127.0.0.1:9"
        p = self.invoke(f"login --paste --hub-url {self.base}", stdin="opaque\n", code=1)
        joint = "; " if REFERENCE else "\ntip: "
        self.assertEqual(p.stderr, f"{ERROR}WH_URL and BZ_HUB_URL are both set and disagree{joint}set only WH_URL\n")
        self.assertEqual(before, self.sessions.read_bytes())

    def test_callback_state_mismatch(self):
        before = self.sessions.read_bytes()
        with subprocess.Popen(
            [*CLI, "login", "--no-browser"],
            cwd=self.home,
            env={**self.env, "PYTHONUNBUFFERED": "1"},
            stdout=subprocess.PIPE,  # drained-pipe: this spawn reads its own stdout
            stderr=subprocess.PIPE,
            text=True,
        ) as p:
            try:
                assert p.stdout is not None
                self.assertTrue(select.select([p.stdout], [], [], 10)[0])
                line: str = p.stdout.readline()
                query = parse_qs(urlsplit(line.split()[-1]).query)
                callback = urlsplit(query["redirect_uri"][0])
                self.assertEqual(callback.hostname, "127.0.0.1")
                conn = HTTPConnection("127.0.0.1", callback.port, timeout=5)
                self.addCleanup(conn.close)
                conn.request("GET", callback.path + "?state=wrong&code=opaque")
                with conn.getresponse() as response:
                    self.assertEqual(response.status, 200)
                _, err = p.communicate(timeout=5)
                self.assertEqual(p.returncode, 1)
                self.assertEqual(err, f"{ERROR}login failed: state mismatch\n")
            finally:
                if p.poll() is None:
                    p.kill()
        self.assertEqual(self.calls, [])
        self.assertEqual(before, self.sessions.read_bytes())

    @unittest.skipIf(REFERENCE, "Rust strips URL fragments for HTTP requests")
    def test_original_session_key(self):
        key = self.base + "#profile"
        option = f"--hub-url {key}/"
        self.invoke(f"login --paste {option}", (200, {"token": "new"}), stdin="opaque\n")
        self.assertEqual(json.loads(self.sessions.read_text()), {**OTHER, self.base: "previous", key: "new"})
        self.invoke(f"project list {option}", (200, {"projects": []}))
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer new")
        self.invoke(f"logout {option}", (503, {}))
        self.assertEqual(self.calls[0][3]["Authorization"], "Bearer new")
        self.assertEqual(json.loads(self.sessions.read_text()), {**OTHER, self.base: "previous"})

    def test_failed_login_preserves_sessions(self):
        before = self.sessions.read_bytes()
        for status, reply, message in [
            (401, {"detail": "grant refused"}, f"{ERROR}login failed: grant refused\n"),
            (400, {"type": None, "detail": "grant refused"}, f"{ERROR}login failed: grant refused\n"),
            (400, {}, f"{ERROR}login failed: POST /auth/cli/token: HTTP 400\n"),
            (
                400,
                {"type": "urn:blizzard:problem:cli-token-refused", "detail": "private"},
                "rejected the login exchange",
            ),
            (
                404,
                {"type": "urn:blizzard:problem:idp-disabled", "title": "IdP disabled", "detail": "IdP is off"},
                f"{ERROR}login failed: IdP is off\n",
            ),
            (502, {}, f"{ERROR}login failed: POST /auth/cli/token: HTTP 502\n"),
            (200, {"token": ["private"]}, "1 validation error"),
            (200, {"token": ""}, "carried no token"),
        ]:
            p = self.invoke("login --paste", (status, reply), stdin="opaque\n", code=1)
            self.assertIn(message, p.stderr)
            self.assertNotIn("private", p.stdout + p.stderr)
            self.assertEqual(before, self.sessions.read_bytes())
        self.assertEqual(self.invoke("login --paste", code=1).stderr, "Aborted!\n")

    def test_project_links(self):
        sources = [{"project_id": "p", "name": "hub", "linked": True, "built_in": True, "slug": None, "revision": None}]
        replies = [(200, PROJECT), (200, {"source_links": sources}), (200, {"repository_links": [LINK]})]
        p = self.invoke("project get demo --json --tenant selected", *replies)
        self.assertEqual(p.stdout, json.dumps(dict(PROJECT, source_links=sources, repository_links=[LINK])) + "\n")
        self.assertEqual(
            [c[1] for c in self.calls], ["/api/projects/demo" + s for s in ("", "/source-links", "/repository-links")]
        )
        for _, _, _, headers in self.calls:
            self.assertEqual(headers["X-Winter-Tenant"], "selected")
            self.assertEqual(headers["Authorization"], "Bearer previous")
        p = self.invoke("project get demo", *replies)
        self.assertIn(
            "sources hub (built in)\nrepositories, in landing order:\n  web  1.23457e-05  branch main (inherited)\n",
            p.stdout,
        )
        self.invoke("project base demo web --inherit --if-match 3", (200, LINK))
        self.write("PATCH", "/api/projects/demo/repository-links/web", {"base_branch": None}, "3")

    def test_project_create(self):
        p = self.invoke("project create demo", (201, PROJECT))
        self.write("POST", "/api/projects", {"slug": "demo", "description": ""})
        self.assertEqual(p.stdout, "project demo created at revision 1 — id p\n")

    def test_tenant(self):
        tenant = {
            "tenant_id": "t",
            "name": "Team",
            "created_at": "now",
            "created_by": "u",
            "state": "open",
            "closed_at": None,
        }
        p = self.invoke("tenant create Team --admin u", (201, tenant))
        self.write("POST", "/api/admin/tenants", {"name": "Team", "admin_user_id": "u"})
        self.assertEqual(p.stdout, "created tenant t  Team — u is its admin\n")
        p = self.invoke("tenant delete t", stdin="no\n", code=1)
        self.assertEqual(p.stdout, "delete tenant t and every row it holds? this cannot be undone [y/N]: ")
        self.assertEqual(p.stderr, "Aborted!\n")
        p = self.invoke("tenant delete t --yes", (202, {"tenant_id": "t", "state": "deleting", "rows_removed": None}))
        self.assertIn("tenant t is closed and its deletion is underway", p.stdout)
        p = self.invoke("tenant delete t --yes --json", (410, {"type": "urn:blizzard:problem:tenant-deleted"}))
        self.assertEqual(self.calls[0][:3], ("DELETE", "/api/admin/tenants/t", None))
        self.assertEqual(p.stdout, json.dumps({"tenant_id": "t", "state": "deleted", "rows_removed": None}) + "\n")
        if not REFERENCE:
            p = self.invoke("tenant delete t --yes --json", (410, {"detail": "unknown refusal"}), code=1)
            self.assertEqual(p.stderr, f"{ERROR}unknown refusal\n")

    def test_settings(self):
        current = {
            "default_urgency": {"urgency_id": "u", "slug": "low"},
            "revision": 6,
            "updated_at": "now",
            "updated_by": "u",
        }
        updated = dict(current, default_urgency={"urgency_id": "v", "slug": "high"}, revision=7)
        p = self.invoke("settings set default_urgency high --json", (200, current), (200, updated))
        self.write("PATCH", "/api/settings", {"default_urgency": "high"}, "6")
        self.assertEqual(p.stdout, '{"key": "default_urgency", "value": "high"}\n')
        row = {
            "key": "a.b",
            "value": ["é", "x"],
            "source": "entry",
            "lifetime": "pass",
            "default": None,
            "revision": 9,
            "written_at": "now",
            "written_by": "u",
        }
        view = {"revision": 9, "settings": [row]}
        p = self.invoke('admin settings set a.b ["é","x"]', (200, view), (200, view))
        self.write("PATCH", "/api/admin/settings", {"set": {"a.b": row["value"]}, "unset": []}, "9")
        self.assertEqual(p.stdout, 'a.b = ["\\u00e9", "x"]  (entry, pass)\n')
        p = self.invoke("admin settings get a.b --json", (200, view))
        self.assertEqual(p.stdout, json.dumps(row) + "\n")
        p = self.invoke("admin settings set a.b 2026-01-01", code=1)
        self.assertIn("contains a TOML date", p.stderr)

    def test_max_key_lifetime_days(self):
        # Only the native client accepts this key on the shared settings commands.
        if REFERENCE:
            for action in ("get max_key_lifetime_days", "set max_key_lifetime_days 30", "unset max_key_lifetime_days"):
                self.invoke(f"settings {action}", code=2)
            return
        current = {
            "default_urgency": {"urgency_id": "u", "slug": "low"},
            "revision": 6,
            "updated_at": "now",
            "updated_by": "u",
            "max_key_lifetime_days": None,
        }
        limited = dict(current, max_key_lifetime_days=30, revision=7)
        p = self.invoke("settings set max_key_lifetime_days 30", (200, current), (200, limited))
        self.write("PATCH", "/api/settings", {"max_key_lifetime_days": 30}, "6")
        self.assertEqual(p.stdout, "max_key_lifetime_days 30\n")
        p = self.invoke("settings get max_key_lifetime_days --json", (200, limited))
        self.assertEqual(json.loads(p.stdout), {"key": "max_key_lifetime_days", "value": 30})
        self.assertIn("max_key_lifetime_days 30\n", self.invoke("settings get", (200, limited)).stdout)
        p = self.invoke("settings unset max_key_lifetime_days", (200, limited), (200, dict(current, revision=8)))
        self.write("PATCH", "/api/settings", {"max_key_lifetime_days": None}, "7")
        self.assertEqual(p.stdout, "max_key_lifetime_days -\n")
        for invalid in ("0", "366", "null"):
            self.invoke(f"settings set max_key_lifetime_days {invalid}", code=2)

    def test_unset_default_urgency_refused(self):
        p = self.invoke("settings unset default_urgency", code=2)
        self.assertIn("default_urgency has no default", p.stderr)

    def test_default_graph_setting(self):
        current = {
            "default_urgency": {"urgency_id": "u", "slug": "low"},
            "revision": 6,
            "updated_at": "now",
            "updated_by": "u",
            "default_graph": "default",
        }
        named = dict(current, default_graph="front-door", revision=7)
        p = self.invoke("settings set default_graph front-door", (200, current), (200, named), (200, []))
        self.assertEqual(self.calls.pop()[:2], ("GET", "/api/graphs"))
        self.write("PATCH", "/api/settings", {"default_graph": "front-door"}, "6")
        self.assertTrue(p.stdout.startswith("default_graph front-door\nno graph is named front-door yet"), p.stdout)
        p = self.invoke("settings unset default_graph", (200, named), (200, dict(current, revision=8)), (200, []))
        self.assertEqual(self.calls.pop()[:2], ("GET", "/api/graphs"))
        self.write("PATCH", "/api/settings", {"default_graph": None}, "7")
        self.assertTrue(p.stdout.startswith("default_graph default\n"), p.stdout)
        p = self.invoke("settings unset default_graph --json", (200, named), (200, dict(current, revision=8)))
        self.assertEqual(p.stdout, '{"key": "default_graph", "value": "default"}\n')

    def test_settings_from_a_hub_without_default_graph(self):
        older = {
            "default_urgency": {"urgency_id": "u", "slug": "low"},
            "revision": 6,
            "updated_at": "now",
            "updated_by": "u",
        }
        p = self.invoke("settings get", (200, older))
        self.assertIn("default_urgency low\ndefault_graph -\n", p.stdout)
        p = self.invoke("settings get default_graph", (200, older))
        self.assertEqual(p.stdout, "default_graph -\n")

    def test_apply(self):
        doc = b"[a]\nb = [1, 2]\n"
        (self.home / "input.toml").write_bytes(doc)
        reply: Reply = (200, {"dry_run": True, "outcomes": [], "apply_id": None})
        self.invoke("admin settings apply input.toml --dry-run", reply)
        self.assertEqual(self.calls[0][:3], ("POST", "/api/admin/settings/apply?dry_run=true", {"a": {"b": [1, 2]}}))
        self.invoke("config apply input.toml --dry-run", reply)
        self.assertEqual(self.calls[0][:3], ("POST", "/api/config/apply?dry_run=true", doc))
        self.assertEqual(self.calls[0][3]["Content-Type"], "application/toml")
        problem = {
            "type": "urn:blizzard:problem:config-document-invalid",
            "detail": [{"loc": ["body", "repositories", 1, "slug"], "msg": "missing", "line": 5, "column": 3}],
        }
        p = self.invoke("config apply input.toml", (422, problem), code=1)
        self.assertEqual(p.stderr, f"{ERROR}repositories.1.slug: missing (line 5, column 3)\n")

    def test_config_export_version(self):
        p = self.invoke("config export --format json", (200, {"version": 3}))
        self.assertEqual(self.calls[0][:3], ("GET", f"/api/config/export/complete?version=3{LIFETIME_QUERY}", None))
        self.assertEqual(json.loads(p.stdout), {"version": 3})
        p = self.invoke("config export --version 2", (400, {"detail": "unsupported version"}), code=1)
        self.assertEqual(self.calls[0][:3], ("GET", f"/api/config/export/complete?version=2{LIFETIME_QUERY}", None))
        self.assertIn("unsupported version", p.stderr)

    def test_config_export_prints_a_partial_document(self):
        partial = {"version": 3, "settings": None, "omitted": ["forges", "credentials", "secrets", "settings"]}
        p = self.invoke("config export --format json", (200, partial))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(json.loads(p.stdout), partial)

    def test_config_export_falls_back_only_for_missing_route(self):
        missing: Reply = (404, {"detail": "Not Found"})
        paths = [f"/api/config/export{route}?version=3" for route in ("/complete", "/full", "")]
        paths[0] += LIFETIME_QUERY
        for older in (1, 2):
            self.invoke("config export", *[missing] * older, (200, {"version": 3}))
            self.assertEqual([c[1] for c in self.calls], paths[: older + 1])
        for problem in ({"type": "urn:blizzard:problem:unknown"}, {"detail": {"code": "unknown"}}):
            self.invoke("config export", (404, problem), code=1)
            self.assertEqual(len(self.calls), 1)

    def test_admin_json_duplicate_keys(self):
        path = self.home / "input.json"
        for document in ['{"key":1,"key":2}', r'{"group":{"items":[{"key":null,"k\u0065y":true}]}}']:
            path.write_text(document)
            p = self.invoke("admin settings apply input.json", code=1)
            self.assertIn("input.json: duplicate key 'key'", p.stderr)
        valid = {"items": [{"key": [True, -1, 2, 0.5, None]}, {"key": "é"}]}
        path.write_text(json.dumps(valid))
        self.invoke("admin settings apply input.json", (200, {"dry_run": False, "outcomes": [], "apply_id": "id"}))
        self.assertEqual(self.calls[0][:3], ("POST", "/api/admin/settings/apply", valid))

    def test_credential_report(self):
        op = {"operation": "access", "outcome": "refused", "detail": "denied", "diagnostic": None}
        use = {"kind": "repository", "id": "r", "slug": "web", "operations": [op], "reached": True}
        report = {
            "credential": "demo",
            "binding": "github.token",
            "variant": None,
            "variant_contradicted": False,
            "mint": None,
            "granted_permissions": None,
            "uses": [use],
            "unreached_reason": None,
            "not_evaluated": "no writes",
        }
        p = self.invoke("credential check demo --repo web --repo api --source bugs", (200, report), code=1)
        self.assertEqual(
            self.calls[0][:3],
            ("POST", "/api/credentials/demo/checks", {"repositories": ["web", "api"], "work_sources": ["bugs"]}),
        )
        self.assertEqual(
            p.stdout, "credential demo  github.token\nrepository web  r\n  access  refused  denied\nno writes\n"
        )
        self.assertEqual(p.stderr, "")

    def test_secret(self):
        metadata: dict[str, object] = {
            "name": "test",
            "revision": 2,
            "created_at": "then",
            "replaced_at": "now",
            "replaced_by": "u",
            "replaced_by_name": None,
            "retired": False,
            "retirable": True,
            "references": [],
        }
        reply = metadata if REFERENCE else dict(metadata, value="sensitive")
        p = self.invoke("secret set test --json", (200, reply), stdin="sensitive\r\n")
        self.write("PUT", "/api/secrets/test/value", {"value": "sensitive"})
        self.assertEqual(p.stdout, json.dumps(metadata) + "\n")
        p = self.invoke("secret set test", stdin="\n", code=1)
        self.assertIn("refusing an empty secret value", p.stderr)


if __name__ == "__main__":
    unittest.main()
