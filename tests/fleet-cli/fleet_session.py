"""Run after cargo build -p winter-hub. Which credential a session the fleet launched sends, on a machine someone
signed in on."""

import ctypes
import json
import os
import sys
import unittest
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, cast

import admin_commands
from admin_commands import Reply
from refusals import arguments

TOKEN = "wfw_synthetic"
NO_ACCESS = "error: this step has no access to the hub\n"
SIGN_IN: Reply = (401, {"type": "urn:blizzard:problem:authentication-required", "detail": "sign in"})
PROJECTS: Reply = (200, {"projects": []})
IN_OPEN = 0x20


@contextmanager
def opens(*directories: Path) -> Generator[list[str]]:
    """Collects the name of every file opened in ``directories`` while the block runs."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK)
    assert fd >= 0, os.strerror(ctypes.get_errno())
    seen: list[str] = []
    try:
        for directory in directories:
            assert libc.inotify_add_watch(fd, os.fsencode(directory), IN_OPEN) >= 0, directory
        yield seen
        try:
            events = os.read(fd, 65536)
        except BlockingIOError:
            events = b""
        while events:
            length = int.from_bytes(events[12:16], sys.byteorder)
            seen.append(events[16 : 16 + length].rstrip(b"\0").decode())
            events = events[16 + length :]
    finally:
        os.close(fd)


class FleetSession(unittest.TestCase):
    def setUp(self):
        self.peer = admin_commands.AdminCommands()
        self.addCleanup(self.peer.doCleanups)
        self.peer.setUp()
        self.stores = (self.peer.sessions, self.peer.config_sessions, self.peer.legacy_sessions)
        for store in self.stores:
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text(json.dumps({self.peer.base: "previous"}))
        self.stored = [store.read_bytes() for store in self.stores]
        for name in ("BZ_HUB_URL", "BZ_HUB_TENANT"):
            del self.peer.env[name]
        self.peer.env.update(WR_FLEET="1", WH_URL=self.peer.base, WH_TENANT="mine")

    def sent(self) -> list[tuple[str | None, str | None]]:
        return [(headers["Authorization"], headers["X-Winter-Tenant"]) for *_, headers in self.peer.calls]

    def test_hub_command_links_step_to_request_and_posts_only_to_runner(self):
        trace, step = "a" * 32, "b" * 16
        self.peer.env.update(
            WH_TOKEN=TOKEN,
            WR_WORKER_URL=self.peer.base,
            WR_LEASE_TOKEN="lease-secret",
            WR_LEASE_ID="lease_1",
            WR_CHUNK_ID="ch_1",
            WR_TRACEPARENT=f"00-{trace}-{step}-01",
            WR_TRACE_SEND_CAP_MS="2000",
            OTEL_EXPORTER_OTLP_ENDPOINT=self.peer.base + "/backend",
            OTEL_EXPORTER_OTLP_HEADERS="Authorization=backend-secret",
        )
        self.peer.invoke("project list", PROJECTS, (200, {}))
        request, (method, path, body, headers) = self.peer.calls
        self.assertEqual((method, path), ("POST", "/v1/traces"))
        self.assertEqual(headers["X-Winter-Lease-Token"], "lease-secret")
        self.assertIsNone(headers["Authorization"])
        self.assertEqual(request[-1]["Authorization"], f"Bearer {TOKEN}")
        self.assertIsNone(request[-1]["X-Winter-Lease-Token"])
        assert isinstance(body, dict)
        [resource] = cast(list[dict[str, Any]], body["resourceSpans"])
        [scope] = resource["scopeSpans"]
        self.assertEqual(scope["scope"]["name"], "blizzard.cli")
        [span] = scope["spans"]
        self.assertEqual((span["traceId"], span["parentSpanId"], span["name"]), (trace, step, "hub project list"))
        self.assertEqual(request[-1]["traceparent"], f"00-{trace}-{span['spanId']}-01")
        self.assertEqual(
            {a["key"]: a["value"] for a in span["attributes"]},
            {
                "blizzard.cli.command": {"stringValue": "hub project list"},
                "blizzard.chunk.id": {"stringValue": "ch_1"},
                "blizzard.lease.id": {"stringValue": "lease_1"},
                "process.exit.code": {"intValue": "0"},
            },
        )

    def test_fleet_without_step_context_never_uses_operator_export(self):
        self.peer.env.update(WH_TOKEN=TOKEN, OTEL_EXPORTER_OTLP_ENDPOINT=self.peer.base)
        self.peer.invoke("project list", PROJECTS)
        self.assertIsNone(self.peer.calls[0][-1]["traceparent"])

    def test_sentinel_refuses_every_local_path_before_opening_it(self):
        self.peer.env.update(WH_SENTINEL="1", WH_CALL_ID="call_test", WH_TOKEN=TOKEN)
        catalog = json.loads((admin_commands.ROOT / "projects/hub-cli/commands.json").read_text())["commands"]
        folder = self.peer.home / "private"
        folder.mkdir()
        for name in ("input.yaml", "icon.png"):
            (folder / name).write_text("private")
        watch = opens(folder) if sys.platform == "linux" else nullcontext([])
        with watch as seen:
            for command, meta in catalog.items():
                for param in meta["params"]:
                    if param.get("kind") != "file":
                        continue
                    with self.subTest(command=command, key=param["key"]):
                        args = arguments("hub", command, meta)
                        if not param.get("required"):
                            args.extend(["--" + param["key"], "icon.png"])
                        index = 0 if param.get("argument") else args.index("--" + param["key"]) + 1
                        args[index] = "private/icon.png" if param["key"] == "icon" else "private/input.yaml"
                        result = self.peer.invoke(" ".join([command, *args]), code=1)
                        self.assertIn("a sentinel cannot use a local file", result.stderr)
            self.peer.invoke("item create --title t --body-file=private/input.yaml --body-file -", code=1)
        self.assertEqual(seen, [])

    def test_sentinel_alone_closes_the_store_and_pins_the_target(self):
        del self.peer.env["WR_FLEET"]
        self.peer.env.update(WH_SENTINEL="", WH_CALL_ID="call_test")
        folders = {store.parent for store in self.stores}
        with opens(*folders) if sys.platform == "linux" else nullcontext([]) as seen:
            for command in (
                "login",
                "logout",
                "whoami",
                "key list",
                "key install",
                "key uninstall",
                "project list --as-key k",
                "context topics",
                "project list --tenant=mine",
                f"project list --hub-url {self.peer.base}",
            ):
                self.assertIn("sentinel", self.peer.invoke(command, code=1).stderr)
            self.peer.invoke("connection", code=2)
            self.peer.invoke("project list", PROJECTS)
            self.assertEqual(self.sent(), [(None, "mine")])
        self.assertEqual(seen, [])

    def test_call_id_is_sentinel_only_and_stdin_is_the_body(self):
        self.peer.env.update(WH_CALL_ID="call_test", WH_TOKEN=TOKEN)
        self.peer.invoke("project list", PROJECTS)
        self.assertIsNone(self.peer.calls[0][-1]["X-Winter-Call"])
        self.peer.env["WH_SENTINEL"] = "1"
        for command, field in (
            ("item create --title t --body-file - --project alpha", "body"),
            ("graph mint -", "definition_yaml"),
        ):
            self.peer.invoke(command, SIGN_IN, stdin="from stdin\n", code=1)
            _, _, body, headers = self.peer.calls[0]
            assert isinstance(body, dict)
            self.assertEqual(body[field], "from stdin\n")
            self.assertEqual(headers["X-Winter-Call"], "call_test")
            self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")

    def test_sentinel_applies_yaml_from_stdin_without_opening_a_file_named_dash(self):
        self.peer.env.update(WH_SENTINEL="1", WH_CALL_ID="call_test", WH_TOKEN=TOKEN)
        (self.peer.home / "-").write_text("private")
        reply: Reply = (200, {"dry_run": True, "outcomes": [], "apply_id": None})
        for command, expected in (("config apply", b"a: 1\n"), ("admin settings apply", {"a": 1})):
            self.peer.invoke(f"{command} - --dry-run", reply, stdin="a: 1\n")
            self.assertEqual(self.peer.calls[0][2], expected)
            self.assertEqual(self.peer.calls[0][3]["X-Winter-Call"], "call_test")

    def test_a_sentinel_defines_another_only_from_stdin(self):
        self.peer.env.update(WH_SENTINEL="1", WH_CALL_ID="call_test", WH_TOKEN=TOKEN)
        reply: Reply = (200, {"outcome": "created", "sentinel": None})
        self.peer.invoke("sentinel apply - --dry-run", reply, stdin="name: gardener\ninstructions: Tend.\n")
        self.assertEqual(self.peer.calls[0][2], {"name": "gardener", "instructions": "Tend."})
        self.assertEqual(self.peer.calls[0][3]["X-Winter-Call"], "call_test")

    def test_a_sentinel_reads_conversations(self):
        self.peer.env.update(WH_SENTINEL="1", WH_CALL_ID="call_test", WH_TOKEN=TOKEN)
        replies: dict[str, Reply] = {
            "list gardener --project demo --search text": (200, []),
            "list": (200, []),
            "show cv_1 --follow": admin_commands.turns_read(admin_commands.ENDED, admin_commands.said(0, "Done.")),
        }
        for command, reply in replies.items():
            with self.subTest(command=command):
                self.peer.invoke(f"sentinel conversation {command}", reply)
                self.assertEqual(self.peer.calls[0][3]["X-Winter-Call"], "call_test")
                self.assertEqual(self.sent(), [(f"Bearer {TOKEN}", "mine")])
                if command == "list":
                    self.assertEqual(self.peer.calls[0][1], "/api/sentinels/~/conversations")

    @unittest.skipIf(sys.platform == "darwin", "inotify is Linux's")
    def test_no_file_outside_a_definitions_folder_is_opened(self):
        outside, folder = self.peer.home / "private", self.peer.home / "sentinels"
        for each in (outside, folder / "sub"):
            each.mkdir(parents=True)
        (outside / "secret.md").write_text("private")
        (folder / "link.md").symlink_to(outside / "secret.md")
        (folder / "up").symlink_to(outside)
        (folder / "beside.md").write_text("Tend.")
        definition = folder / "gardener.yaml"
        paths = (
            "../private/secret.md",
            f"{outside}/secret.md",
            "./sub/../../private/secret.md",
            "./link.md",
            "up/secret.md",
        )
        with opens(outside) as seen:
            for path in paths:
                with self.subTest(path=path):
                    definition.write_text(f"instructions: {path}\n")
                    self.peer.invoke("sentinel apply sentinels/gardener.yaml", code=1)
        self.assertEqual(seen, [])
        # The same watch does see the file that is read.
        definition.write_text("instructions: ./beside.md\n")
        with opens(folder) as seen:
            self.peer.invoke("sentinel apply sentinels/gardener.yaml", SIGN_IN, code=1)
        self.assertIn("beside.md", seen)

    def test_sentinel_diagnostic_request_keeps_the_call_id(self):
        self.peer.env.update(WH_SENTINEL="1", WH_TOKEN=TOKEN)
        self.assertIn("WH_CALL_ID", self.peer.invoke("project list", code=1).stderr)
        self.peer.env["WH_CALL_ID"] = "call_test"
        refusal = (403, {"type": "urn:blizzard:problem:tenant-required"})
        self.peer.invoke("project list", refusal, SIGN_IN, code=1)
        self.assertEqual([headers["X-Winter-Call"] for *_, headers in self.peer.calls], ["call_test"] * 2)

    @unittest.skipIf(sys.platform == "darwin", "inotify is Linux's")
    def test_only_an_ordinary_machine_opens_the_store(self):
        folders = {store.parent for store in self.stores}
        for token in (None, TOKEN):
            with self.subTest(token=token):
                if token:
                    self.peer.env["WH_TOKEN"] = token
                with opens(*folders) as seen:
                    self.peer.invoke("project list", PROJECTS)
                    self.peer.invoke("chunk requeue c", SIGN_IN, code=1)
                    self.peer.invoke("rotate-signing-key", (204, None))
                    self.peer.invoke("login --paste", code=1)
                    self.peer.invoke("logout", code=1)
                self.assertEqual(seen, [])
        del self.peer.env["WR_FLEET"]
        with opens(*folders) as seen:
            self.peer.invoke("project list", PROJECTS)
        self.assertIn("sessions.json", seen)
        self.assertEqual(self.sent(), [("Bearer previous", "mine")])

    def test_an_installed_key_is_neither_opened_nor_sent(self):
        catalog = json.loads((admin_commands.ROOT / "projects/hub-cli/commands.json").read_text())["commands"]
        key_commands = {name: meta for name, meta in catalog.items() if meta["area"] == "keys"}
        self.assertLessEqual(
            {"key create", "key list", "key revoke", "key install", "key uninstall"}, set(key_commands)
        )
        value = "wfk_" + "k" * 49
        installed = {"name": "build", "value": value, "key_id": "key_1", "expires_at": "2099-01-01T00:00:00Z"}
        keys = self.peer.sessions.with_name("keys.json")
        keys.write_text(json.dumps({self.peer.base: {"mine": installed}}))
        before = keys.read_bytes()
        # Outside a fleet session, a key's value in WH_KEY is refused.
        for named, token in (("build", None), (value, None), ("build", TOKEN), (value, TOKEN)):
            self.peer.env["WH_KEY"] = named
            if token:
                self.peer.env["WH_TOKEN"] = token
            with opens(keys.parent) if sys.platform == "linux" else nullcontext([]) as seen:
                self.peer.invoke("project list", PROJECTS)
                self.assertEqual(self.sent(), [(token and f"Bearer {token}", "mine")])
                for selector in ("--as-key build", "--as-key other"):
                    with self.subTest(token=token, selector=selector):
                        p = self.peer.invoke(f"project list {selector}", code=2)
                        self.assertIn("a fleet session can use only its own token, not --as-key", p.stderr)
                        self.assertEqual(self.peer.calls, [])
                for command, meta in key_commands.items():
                    with self.subTest(token=token, command=command):
                        p = self.peer.invoke(" ".join([command, *arguments("hub", command, meta)]), code=1)
                        self.assertEqual(p.stderr, "error: a fleet session cannot manage access keys\n")
                        self.assertEqual(self.peer.calls, [])
            self.assertEqual(seen, [])
        self.assertEqual(keys.read_bytes(), before)
        for name in ("WR_FLEET", "WH_TOKEN"):
            del self.peer.env[name]
        self.peer.invoke("project list", code=2)
        self.peer.env["WH_KEY"] = "build"
        self.peer.invoke("project list", PROJECTS)
        self.assertEqual(self.sent(), [(f"Bearer {value}", "mine")])

    def test_without_a_token_no_credential_is_sent(self):
        for token in (None, ""):
            with self.subTest(token=token):
                if token is not None:
                    self.peer.env["WH_TOKEN"] = token
                self.peer.invoke("project list", PROJECTS)
                self.assertEqual(self.sent(), [(None, "mine")])
        self.peer.env["WH_URL"] = "http://127.0.0.1:9"
        self.peer.invoke(f"project list --hub-url {self.peer.base} --tenant other", PROJECTS)
        self.assertEqual(self.sent(), [(None, "other")])

    def test_a_token_is_the_only_credential_sent(self):
        self.peer.env["WH_TOKEN"] = TOKEN
        self.peer.env["WH_KEY"] = "operator-key"
        for options in ("", " --tenant mine", f" --hub-url {self.peer.base}/ --tenant mine"):
            with self.subTest(options=options):
                self.peer.invoke("project list" + options, PROJECTS)
                self.assertEqual(self.sent(), [(f"Bearer {TOKEN}", "mine")])
        self.peer.invoke("tenant list", (200, []))
        self.assertEqual(self.sent(), [(f"Bearer {TOKEN}", None)])

    def test_an_empty_tenant_option_does_not_leave_the_tokens_tenant(self):
        self.peer.env["WH_TOKEN"] = TOKEN
        self.peer.invoke("project list --tenant=", PROJECTS)
        self.assertEqual(self.sent(), [(f"Bearer {TOKEN}", "mine")])

    def test_requeue_answers_by_whether_the_hub_wants_a_sign_in(self):
        for token in (None, TOKEN):
            with self.subTest(token=token):
                if token:
                    self.peer.env["WH_TOKEN"] = token
                for refusal in (SIGN_IN, (401, {"detail": "denied"})):
                    p = self.peer.invoke("chunk requeue c", refusal, code=1)
                    self.assertEqual((p.stdout, p.stderr), ("", NO_ACCESS))
                p = self.peer.invoke("chunk requeue c", (202, None))
                self.assertEqual(p.stdout, "requeued c at its current node\n")
        p = self.peer.invoke("chunk requeue c", (403, {"detail": "not yours"}), code=1)
        self.assertEqual(p.stderr, "error: not yours\n")
        del self.peer.env["WR_FLEET"]
        p = self.peer.invoke("chunk requeue c", SIGN_IN, code=1)
        self.assertEqual(p.stderr, "error: not authenticated\ntip: run `winter hub login`\n")

    def test_an_option_naming_another_hub_or_tenant_is_refused_before_any_call(self):
        self.peer.env["WH_TOKEN"] = TOKEN
        for option, variable in (("--hub-url http://127.0.0.1:9", "WH_URL"), ("--tenant other", "WH_TENANT")):
            for unset in (False, True):
                with self.subTest(option=option, unset=unset):
                    held = self.peer.env[variable]
                    if unset:
                        del self.peer.env[variable]
                    p = self.peer.invoke(f"project list {option}", code=2)
                    self.peer.env[variable] = held
                    self.assertIn(f"'{option.split()[0]}' names something other than {variable}", p.stderr)
                    self.assertNotIn(TOKEN, p.stderr)

    def test_an_unusable_token_or_one_for_no_hub_is_never_sent(self):
        self.peer.env["WH_TOKEN"] = "two words"
        p = self.peer.invoke("project list", code=1)
        self.assertEqual(p.stderr, "error: WH_TOKEN does not hold a usable token\n")
        self.peer.env["WH_TOKEN"] = TOKEN
        del self.peer.env["WH_URL"]
        p = self.peer.invoke("project list", code=1)
        self.assertEqual(p.stderr, "error: WH_TOKEN is set without WH_URL, the hub it is for\n")

    def test_login_and_logout_refuse_and_leave_the_store_alone(self):
        for token in (None, TOKEN):
            for command in ("login --paste", "login --no-browser", "logout", "logout --hub-url http://127.0.0.1:9"):
                with self.subTest(token=token, command=command):
                    if token:
                        self.peer.env["WH_TOKEN"] = token
                    p = self.peer.invoke(command, code=1)
                    self.assertEqual(
                        (p.stdout, p.stderr), ("", "error: a fleet session cannot sign in or out of a hub\n")
                    )
        self.assertEqual([store.read_bytes() for store in self.stores], self.stored)

    def test_a_token_outside_a_fleet_session_is_ignored(self):
        del self.peer.env["WR_FLEET"]
        self.peer.env["WH_TOKEN"] = TOKEN
        self.peer.invoke("project list --tenant other", PROJECTS)
        self.assertEqual(self.sent(), [("Bearer previous", "other")])


if __name__ == "__main__":
    unittest.main()
