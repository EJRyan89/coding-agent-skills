#!/usr/bin/env python3
"""Regression tests for the opt-in MCP stdio handshake."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import console

import audit_ai_config
import bounded_process
import json_reader
import mcp_handshake
import nesting_depth
from test_audit_ai_config import _outside_folder, looked_at

# The launcher test's --timeout.
LAUNCHER_TIMEOUT_SECONDS = 2.0
# How long the program the launcher leaves gets to end once released, on a loaded machine.
RELEASED_SECONDS = 60.0
# Characters a line reader may take as the end of a line, each of which a configured value can hold.
LINE_SEPARATORS = ("\n", "\r", "\u0085", "\u2028", "\u2029")


def link_directory(target: Path, link: Path) -> None:
    """A link to a directory: a junction on Windows, which needs no privilege, else a symbolic link, its target spelled
    resolved, as the handshake's root is, since a link's text naming the root through another spelling leads out."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target.resolve()), str(link))
    else:
        link.symlink_to(target.resolve(), target_is_directory=True)


FAKE_SERVER = """\
import json, sys, time
mode = sys.argv[1]
if mode == "launcher":
    # Read the first request, start a program that inherits stdout and waits until the file named by the next
    # argument exists, and exit, so the program holds stdout open after the server is gone. A program never released
    # writes that file's name with ".unreleased" added as it ends, so a run that waited for it to end is seen.
    import subprocess, tempfile
    sys.stdin.buffer.readline()
    waiter = "import os, sys, time\\nfor _ in range(1200):\\n    if os.path.exists(sys.argv[1]): break\\n"
    waiter += "    time.sleep(0.1)\\nelse:\\n    open(sys.argv[1] + '.unreleased', 'w').close()\\n"
    subprocess.Popen([sys.executable, "-c", waiter, sys.argv[2]], cwd=tempfile.gettempdir())
    sys.exit(0)
if mode == "flood":
    # A line that never ends, until the client stops reading.
    while True:
        sys.stdout.write("x" * 65536)
        sys.stdout.flush()
if mode == "stderrflood":
    sys.stderr.write("noise\\n" * 50000 + "boom: \u20ac" + "y" * 1000 + "\\n")
    sys.exit(3)
if mode == "exit":
    print("boom: missing dependency", file=sys.stderr)
    sys.exit(3)
if mode == "lateexit":
    __import__("os").close(1)
    time.sleep(0.5)
    print("boom: stderr after stdout closed", file=sys.stderr)
    sys.exit(3)
SCHEMA = {"type": "object"}
INFO = {"name": "fake", "version": "1"}
INITIALIZE = {
    "empty": {},
    "noversion": {"capabilities": {}, "serverInfo": INFO},
    "oldversion": {"protocolVersion": "2023-01-01", "capabilities": {}, "serverInfo": INFO},
    "nocapabilities": {"protocolVersion": "2025-06-18", "serverInfo": INFO},
    "badtoolscapability": {"protocolVersion": "2025-06-18", "capabilities": {"tools": True}, "serverInfo": INFO},
    "noinfo": {"protocolVersion": "2025-06-18", "capabilities": {}},
    "older": {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": INFO},
}
TOOLS = {
    "badtools": {"tools": {"search": {}}},
    "notoolsfield": {},
    "badtool": {"tools": [{"name": "search"}]},
    "nonobject": {"tools": ["search"]},
    "loop": {"tools": [{"name": "search", "inputSchema": SCHEMA}], "nextCursor": "again"},
}
for line in sys.stdin.buffer:
    if mode == "record":
        open("received.bin", "ab").write(line)
    message = json.loads(line)
    if mode == "silent":
        time.sleep(30)
    if message.get("method") == "initialize":
        if mode == "error":
            reply = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "nope"}}
        elif mode == "longerror":
            reply = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "n" * 1000}}
        elif mode == "longkey":
            repeated = '"' + "k" * 1000 + '": 1'
            print('{"jsonrpc": "2.0", "id": 1, "result": {}, ' + repeated + ", " + repeated + "}", flush=True)
            continue
        elif mode == "longversion":
            reply = {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "v" * 1000}}
        else:
            capabilities = {} if mode == "notools" else {"tools": {}}
            if mode == "unparseable":
                print('{"id": ' + "1" * 5000 + "}", flush=True)
                print("[" * 100000 + "]" * 100000, flush=True)
            if mode == "refusedother":
                # Messages json_reader refuses that answer no pending request: a notification and another id.
                print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"n": float("nan")}}),
                      flush=True)
                print('{"jsonrpc": "2.0", "id": 9, "id": 9, "result": {}}', flush=True)
                print('{"jsonrpc": "2.0", "id": "1", "result": {"n": NaN}}', flush=True)
            print("not json", flush=True)
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message"}), flush=True)
            result = INITIALIZE.get(mode, {"protocolVersion": "2025-06-18", "capabilities": capabilities,
                                           "serverInfo": INFO})
            if mode == "nan":
                result = {**result, "instructions": float("nan")}
            reply = {"jsonrpc": "2.0", "id": 1, "result": result}
        if mode == "notutf8":
            # A server name holding a byte that is not UTF-8, which the client reads as a replacement character.
            sys.stdout.buffer.write(json.dumps(reply).encode().replace(b'"fake"', b'"fake\\xff"') + b"\\n")
            sys.stdout.buffer.flush()
            continue
        print(json.dumps(reply), flush=True)
    elif message.get("method") == "notifications/initialized":
        open("initialized.txt", "w").write("initialized")
    elif message.get("method") == "tools/list":
        if mode == "env" and __import__("os").environ.get("FIXTURE_TOKEN") != "a b":
            sys.exit(4)
        if mode == "norepository":
            # The configured value and a variable that configures git arrive; no repository-selecting one does.
            seen = {name.upper() for name in __import__("os").environ}
            if not {"FIXTURE_TOKEN", "GIT_CONFIG_COUNT"} <= seen or seen & set(sys.argv[2].split(",")):
                sys.exit(4)
        if mode == "hugecursor":
            # A cursor far past what a pipe buffers, after which the server stops reading.
            result = {"tools": [{"name": "search", "inputSchema": SCHEMA}], "nextCursor": "c" * (1024 * 1024)}
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
            time.sleep(30)
        if mode == "surrogate":
            # A cursor holding a lone surrogate, which json.dumps escapes as \\ud800 and UTF-8 cannot encode.
            result = {"tools": [], "nextCursor": chr(0xD800)}
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
            time.sleep(30)
        if mode == "repeatedid":
            print('{"jsonrpc": "2.0", "id": %d, "id": 5, "result": {"tools": []}}' % message["id"], flush=True)
            time.sleep(30)
        if mode == "deep":
            # Nested past the client's recursion limit, with the id after the nesting.
            deep = "[" * (sys.getrecursionlimit() * 20) + "]" * (sys.getrecursionlimit() * 20)
            print('{"jsonrpc": "2.0", "result": {"tools": [], "x": %s}, "id": %d}' % (deep, message["id"]), flush=True)
            time.sleep(30)
        if mode in ("floatid", "exponentid"):
            spelled = "%d.0" % message["id"] if mode == "floatid" else "%de0" % message["id"]
            print('{"jsonrpc": "2.0", "id": %s, "result": {"tools": [], "n": NaN}}' % spelled, flush=True)
            time.sleep(30)
        if mode == "floatok":
            # A response json_reader takes, its id spelled as a float, answers as an integer-spelled one does.
            print('{"jsonrpc": "2.0", "id": %de0, "result": {"tools": []}}' % message["id"], flush=True)
            continue
        cursor = message.get("params", {}).get("cursor")
        if mode == "paged" and cursor is None:
            result = {"tools": [{"name": "search", "inputSchema": SCHEMA}], "nextCursor": "page 2"}
        elif mode == "paged" and cursor == "page 2":
            result = {"tools": [{"name": "list", "inputSchema": SCHEMA}, {"name": "get", "inputSchema": SCHEMA}]}
        else:
            result = TOOLS.get(mode, {"tools": [{"name": "search", "inputSchema": SCHEMA},
                                                {"name": "list", "inputSchema": SCHEMA}]})
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    elif message.get("method") == "tools/call":
        open("called.txt", "w").write("called")
"""


class _Running:
    """A started server's stdin, as Session writes to it."""

    def __init__(self) -> None:
        self.stdin = io.BytesIO()

    def write(self, data: bytes) -> None:
        self.stdin.write(data)


# How long a process the tests start to show a write cannot hang may take before the test ends it as hung. It only
# stops a hang, so the suite never waits on one; no verdict reads it.
HANG_LIMIT_SECONDS = 60.0
# Run as its own process, with ejryan89-skill-core's and this skill's scripts folders as its arguments, so a write with
# no limit hangs that process, which the test's outer limit ends, never the suite. Starts a server that never reads,
# sends it a request of a mebibyte, more than any pipe buffers, within a one-second session, and prints, as JSON, the
# failure the send raised and the server's exit status once the session has ended.
DEAF_SERVER_PROGRAM = """
import json, sys
sys.path[:0] = sys.argv[1:3]
import bounded_process, mcp_handshake
never_reads = [sys.executable, "-c", "import time; time.sleep(30)"]
raised = None
with bounded_process.streaming(never_reads, idle_timeout=1.0, timeout=1.0, exit_wait=1.0) as running:
    session = mcp_handshake.Session(running)
    try:
        session.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"cursor": "c" * (1024 * 1024)}})
    except RuntimeError as error:
        raised = str(error)
    finally:
        session.end_requests()
print(json.dumps({"raised": raised, "status": running._process.poll()}))
"""


def test_a_request_the_server_never_reads_fails_within_the_timeout_and_the_server_is_stopped() -> None:
    # The write ran blocking in the main thread, bounded by nothing, so a server that stopped reading held the audit.
    folders = [str(Path(bounded_process.__file__).resolve().parent), str(Path(mcp_handshake.__file__).resolve().parent)]
    try:
        finished = subprocess.run(
            [sys.executable, "-c", DEAF_SERVER_PROGRAM, *folders],
            capture_output=True,
            timeout=HANG_LIMIT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"the send was still blocked after {HANG_LIMIT_SECONDS:g} seconds")
    assert finished.returncode == 0, finished.stderr.decode("utf-8", "replace")
    report = json.loads(finished.stdout)
    # The send's own limit ended it, which a write bounded by nothing never reports, and the stop ended the server,
    # which sleeps far past the session.
    assert report["raised"] == "timed out sending a request"
    assert report["status"] is not None, "the server was stopped, not left running"


def test_the_cursor_limit_is_the_one_the_usage_and_the_skill_s_limitations_name() -> None:
    assert mcp_handshake.MAX_CURSOR_CHARACTERS == 4096
    assert "a nextCursor over 4096 characters" in " ".join((mcp_handshake.__doc__ or "").split())
    limitations = Path(mcp_handshake.__file__).resolve().parents[1] / "references" / "known-limitations.md"
    assert "`tools/list returned a nextCursor over 4096 characters`" in limitations.read_text(encoding="utf-8")


def test_the_line_limit_is_the_one_the_usage_and_the_skill_s_limitations_name() -> None:
    assert mcp_handshake.MAX_LINE_MIB == 16
    assert "a line over 16 MiB" in " ".join((mcp_handshake.__doc__ or "").split())
    limitations = Path(mcp_handshake.__file__).resolve().parents[1] / "references" / "known-limitations.md"
    assert "`the server wrote a line over 16 MiB`" in limitations.read_text(encoding="utf-8")


def test_the_skill_names_each_line_the_handshake_prints_as_it_prints_it() -> None:
    # Each server's line opens with its name and the files that declare it, so the skill names the line as printed.
    skill = (Path(mcp_handshake.__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    usage = mcp_handshake.__doc__ or ""
    for line in (
        "HANDSHAKE_OK <name> source=<files> protocol=<version> tools=<count|none>",
        "HANDSHAKE_FAILED <name> source=<files> <reason>",
        "SKIPPED <name> source=<files> transport=<transport>",
    ):
        assert line in usage
        assert f"`{line}`" in skill


def test_the_handshake_step_names_each_last_line_failed_as_it_prints_it(tmp_path: Path) -> None:
    # The step named one FAILED line and read every other as a root that is not a Git repository, though run_main ends a
    # run Ctrl+C or an unexpected error stops, after server lines, with its own FAILED line. Each line is taken from a
    # run, with the root and the variable text put back as their placeholders, so the step names each as printed.
    skill = (Path(mcp_handshake.__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    step = skill[skill.index("scripts/mcp_handshake.py") : skill.index("Report the results as additional findings.")]
    printed = [*_refusals_of_the_root(tmp_path), _server_miss(tmp_path), *_run_main_failures()]
    assert all(line.startswith("FAILED ") for line in printed), printed
    assert [line for line in printed if f"`{line}`" not in step] == []
    assert "`FAILED <reason>` means" not in step


def _last_line(arguments: list[str]) -> str:
    """The last line a handshake run with these arguments prints, which exits 1."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = mcp_handshake.main(arguments)
    assert status == 1
    return output.getvalue().splitlines()[-1]


def _refusals_of_the_root(tmp_path: Path) -> list[str]:
    """Each line the handshake refuses a root with, before any server starts, its root and error as placeholders."""
    plain = tmp_path / "plain"
    plain.mkdir()
    linked = tmp_path / "linked"
    linked.mkdir()
    (tmp_path / "outside").mkdir()
    link_directory(tmp_path / "outside", linked / ".git")
    guarded = tmp_path / "guarded"
    (guarded / ".git").mkdir(parents=True)
    real_stat = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == guarded / ".git":
            raise OSError("<error>")
        return real_stat(path, follow_symlinks=follow_symlinks)

    lines = [_last_line(["--root", str(root)]).replace(str(root), "<root>") for root in (plain, linked)]
    with mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
        lines.append(_last_line(["--root", str(guarded)]).replace(str(guarded), "<root>"))
    return lines


def _server_miss(tmp_path: Path) -> str:
    """The line --server ends with when no server has the name it gives."""
    root = tmp_path / "checkout"
    (root / ".git").mkdir(parents=True)
    return _last_line(["--root", str(root), "--server", "<name>"])


def _run_main_failures() -> list[str]:
    """The lines run_main, called as the handshake's __main__ block calls it, ends a run with: for Ctrl+C, and for an
    exception the script does not expect, named <type>, with the message <message> and with none."""
    with mock.patch.object(console, "run_main") as recorded, mock.patch.object(sys, "path", list(sys.path)):
        runpy.run_path(mcp_handshake.__file__, run_name="__main__")
    (_main,), options = recorded.call_args

    def interrupted() -> int:
        raise KeyboardInterrupt

    def unexpected() -> int:
        raise type("<type>", (Exception,), {})("<message>")

    def unexpected_without_a_message() -> int:
        raise type("<type>", (Exception,), {})()

    lines = []
    for stop in (interrupted, unexpected, unexpected_without_a_message):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), pytest.raises(SystemExit):
            console.run_main(stop, **options)
        lines.append(output.getvalue().splitlines()[-1])
    return lines


def test_a_message_json_cannot_carry_fails_the_server_never_the_audit() -> None:
    # A request is built from the server's own values, such as a tools/list cursor; json_writer refuses what JSON
    # cannot carry, and the refusal is the server's failure, a RuntimeError its caller reports, with nothing written.
    running = _Running()
    session = mcp_handshake.Session(running)  # type: ignore[arg-type]  # a stdin is all send reads
    with pytest.raises(RuntimeError, match=r"cannot send the server's value back: .*lone surrogate"):
        session.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"cursor": "\ud800"}})
    assert running.stdin.getvalue() == b""
    message = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    session.send(message)
    written = running.stdin.getvalue()
    assert written.endswith(b"\n")
    assert written.count(b"\n") == 1
    assert json.loads(written) == message


class HandshakeTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo with spaces"
        (self.root / ".git").mkdir(parents=True)
        self.server = self.root / "tools" / "fake server.py"
        self.server.parent.mkdir()
        self.server.write_text(FAKE_SERVER, encoding="utf-8")

    @override
    def tearDown(self) -> None:
        # Windows refuses to delete a folder a process stands in, so a test that changes into the fixture must be
        # back out before tearDown, which runs before addCleanup's callbacks; POSIX deletes it and would hide this.
        self.assertFalse(
            Path.cwd().resolve().is_relative_to(Path(self.temp.name).resolve()),
            "the test is still in its fixture folder at tearDown",
        )
        self.temp.cleanup()

    def _stdio(self, mode: str, **extra: object) -> dict[str, object]:
        return {"command": sys.executable, "args": [str(self.server), mode], **extra}

    def _write(self, rel: str, wrapper: str, servers: dict[str, object]) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({wrapper: servers}), encoding="utf-8")

    def _run(self, *arguments: str) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = mcp_handshake.main(["--root", str(self.root), "--timeout", "5", *arguments])
        return code, output.getvalue().splitlines()

    def test_without_root_the_handshake_reads_the_repository_above_the_folder_it_starts_in(self) -> None:
        # The engine's search, shared: a run started in a subfolder reads the repository's servers.
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok", cwd="tools")})
        deeper = self.root / "src" / "deep"
        deeper.mkdir(parents=True)
        output = io.StringIO()
        with contextlib.chdir(deeper), contextlib.redirect_stdout(output):
            code = mcp_handshake.main(["--timeout", "5"])
        self.assertEqual(
            (0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]),
            (code, output.getvalue().splitlines()),
        )

    def test_successful_handshake_lists_tools_without_calling_one(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok", cwd="tools")})
        code, lines = self._run()
        self.assertEqual(0, code, lines)
        self.assertEqual(["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"], lines)
        self.assertFalse((self.root / "tools" / "called.txt").exists())
        self.assertTrue((self.root / "tools" / "initialized.txt").exists())

    def test_a_line_too_deep_or_holding_an_over_long_integer_is_skipped_as_one_that_is_not_json(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("unparseable")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), self._run())

    def test_a_response_json_reader_refuses_fails_naming_the_refusal_at_once_never_as_a_timeout(self) -> None:
        # The response was passed over as a line that is not JSON, so the handshake waited out --timeout and reported
        # that the server never answered.
        refused = "the server's response to {} was refused: the JSON {}"
        for mode, reason in (
            ("surrogate", refused.format("tools/list", "holds a lone surrogate U+D800, which UTF-8 cannot encode")),
            ("nan", refused.format("initialize", "holds NaN, which JSON does not define")),
            ("repeatedid", refused.format("tools/list", "repeats the key 'id' in one object")),
            # Nested past the recursion limit, and an id spelled as a float, the response was still waited out.
            ("deep", refused.format("tools/list", "nests deeper than the parser can read")),
            ("floatid", refused.format("tools/list", "holds NaN, which JSON does not define")),
            ("exponentid", refused.format("tools/list", "holds NaN, which JSON does not define")),
        ):
            with self.subTest(mode=mode):
                self._write(".mcp.json", "mcpServers", {"bad": self._stdio(mode)})
                output = io.StringIO()
                with contextlib.redirect_stdout(output), self._recording_waits() as calls:
                    code = mcp_handshake.main(["--root", str(self.root), "--timeout", "30"])
                # A response waited out ends at the read's limit, which names the wait for a response, never the
                # refusal, so the line printed is the condition.
                self.assertEqual(
                    (1, [f"HANDSHAKE_FAILED bad source=.mcp.json {reason}"]), (code, output.getvalue().splitlines())
                )
                # The refused response is what the last call that waits on the server returned, so the refusal is
                # reported at once: a handshake that read on after it, or waited for the server to exit to name its
                # stderr beside it, waited again past it.
                call, line = calls[-1] if calls else ("", None)
                self.assertEqual("readline", call, calls)
                self.assertIsNotNone(line, calls)
                with self.assertRaises(json_reader.JsonRefused):
                    json_reader.loads((line or b"").decode("utf-8", "replace"))

    @contextlib.contextmanager
    def _recording_waits(self) -> Iterator[list[tuple[str, bytes | None]]]:
        """Each call the handshake makes that waits on its server, in order: ("readline", the line read, or None for a
        read that ended without returning one), or ("wait", None) for a wait for the server to exit."""
        calls: list[tuple[str, bytes | None]] = []
        readline, wait = bounded_process.Streaming.readline, bounded_process.Streaming.wait

        def reading(running: bounded_process.Streaming, limit: int | None = None) -> bytes:
            calls.append(("readline", None))
            line = readline(running, limit)
            calls[-1] = ("readline", line)
            return line

        def waiting(running: bounded_process.Streaming) -> int:
            calls.append(("wait", None))
            return wait(running)

        with (
            mock.patch.object(bounded_process.Streaming, "readline", reading),
            mock.patch.object(bounded_process.Streaming, "wait", waiting),
        ):
            yield calls

    def test_a_response_whose_id_is_spelled_as_a_float_is_taken_as_an_integer_spelled_one_is(self) -> None:
        # One rule matches the id of a taken response and of a refused one: a number equal to the request's.
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("floatok")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=0"]), self._run())

    def test_a_refused_message_that_answers_no_pending_request_is_passed_over(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("refusedother")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), self._run())

    def test_server_without_tools_capability_is_not_asked_for_tools(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("notools")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=none"]), self._run())

    def test_supported_older_protocol_and_paged_tools_pass(self) -> None:
        self._write(".mcp.json", "mcpServers", {"older": self._stdio("older"), "paged": self._stdio("paged")})
        self.assertEqual(
            (
                0,
                [
                    "HANDSHAKE_OK older source=.mcp.json protocol=2025-03-26 tools=none",
                    "HANDSHAKE_OK paged source=.mcp.json protocol=2025-06-18 tools=3",
                ],
            ),
            self._run(),
        )

    def test_supported_protocol_versions_are_the_published_revisions(self) -> None:
        self.assertEqual({"2024-11-05", "2025-03-26", "2025-06-18"}, mcp_handshake.SUPPORTED_PROTOCOL_VERSIONS)
        self.assertEqual("2025-06-18", mcp_handshake.PROTOCOL_VERSION)

    def test_malformed_initialize_results_fail_without_acknowledging(self) -> None:
        for mode, reason in (
            ("empty", "initialize result has no protocolVersion"),
            ("noversion", "initialize result has no protocolVersion"),
            ("oldversion", 'server chose unsupported protocol version "2023-01-01"'),
            ("nocapabilities", "initialize result has no capabilities object"),
            ("badtoolscapability", "initialize result capabilities.tools is not an object"),
            ("noinfo", "initialize result has no serverInfo name and version"),
        ):
            with self.subTest(mode=mode):
                self._write(".mcp.json", "mcpServers", {"bad": self._stdio(mode, cwd="tools")})
                self.assertEqual((1, [f"HANDSHAKE_FAILED bad source=.mcp.json {reason}"]), self._run())
                self.assertFalse((self.root / "tools" / "initialized.txt").exists())

    def test_malformed_tool_lists_fail(self) -> None:
        for mode, reason in (
            ("badtools", "tools/list result has no tools array"),
            ("notoolsfield", "tools/list result has no tools array"),
            ("badtool", "tools/list returned a tool without a name and object inputSchema"),
            ("nonobject", "tools/list returned a tool without a name and object inputSchema"),
            ("loop", "tools/list returned an invalid or repeated nextCursor"),
        ):
            with self.subTest(mode=mode):
                self._write(".mcp.json", "mcpServers", {"bad": self._stdio(mode)})
                self.assertEqual((1, [f"HANDSHAKE_FAILED bad source=.mcp.json {reason}"]), self._run())

    def test_configured_environment_reaches_the_server(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("env", env={"FIXTURE_TOKEN": "a b"})})
        code, lines = self._run()
        self.assertEqual(0, code, lines)

    def test_a_server_sees_no_repository_selecting_variable_the_shell_exported(self) -> None:
        selecting = (
            "GIT_ALTERNATE_OBJECT_DIRECTORIES,GIT_COMMON_DIR,GIT_CONFIG,GIT_DIR,GIT_GRAFT_FILE,GIT_IMPLICIT_WORK_TREE,"
            "GIT_INDEX_FILE,GIT_NAMESPACE,GIT_NO_REPLACE_OBJECTS,GIT_OBJECT_DIRECTORY,GIT_PREFIX,GIT_REPLACE_REF_BASE,"
            "GIT_SHALLOW_FILE,GIT_WORK_TREE"
        )
        server = {"command": sys.executable, "args": [str(self.server), "norepository", selecting]}
        self._write(".mcp.json", "mcpServers", {"docs": {**server, "env": {"FIXTURE_TOKEN": "a b"}}})
        exported = {name: str(self.root / ".git") for name in selecting.split(",")}
        with mock.patch.dict(os.environ, {**exported, "GIT_CONFIG_COUNT": "0"}):
            code, lines = self._run()
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), (code, lines))

    def test_a_server_sees_no_repository_selecting_variable_its_configured_environment_names(self) -> None:
        server = {"command": sys.executable, "args": [str(self.server), "norepository", "GIT_DIR,GIT_WORK_TREE"]}
        configured = {
            "FIXTURE_TOKEN": "a b",
            "GIT_CONFIG_COUNT": "0",
            "GIT_DIR": str(self.root / ".git"),
            "GIT_WORK_TREE": str(self.root),
        }
        self._write(".mcp.json", "mcpServers", {"docs": {**server, "env": configured}})
        # Only the configured environment names the variables, so the server's never seeing them is the strip.
        with mock.patch.dict(os.environ):
            os.environ.pop("GIT_DIR", None)
            os.environ.pop("GIT_WORK_TREE", None)
            code, lines = self._run()
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), (code, lines))

    def test_identical_definitions_are_started_once(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok")})
        self._write(".vscode/mcp.json", "servers", {"docs": self._stdio("ok")})
        code, lines = self._run()
        self.assertEqual(0, code, lines)
        self.assertEqual(["HANDSHAKE_OK docs source=.mcp.json,.vscode/mcp.json protocol=2025-06-18 tools=2"], lines)

    def test_identical_definitions_written_in_another_key_order_are_started_once(self) -> None:
        # A definition's fields are compared in one order whatever the file says; an env's names are not.
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok", env={"ALPHA": "1", "BETA": "2"})})
        self._write(".vscode/mcp.json", "servers", {"docs": self._stdio("ok", env={"BETA": "2", "ALPHA": "1"})})
        code, lines = self._run()
        self.assertEqual(0, code, lines)
        self.assertEqual(["HANDSHAKE_OK docs source=.mcp.json,.vscode/mcp.json protocol=2025-06-18 tools=2"], lines)

    def test_a_response_line_that_is_not_utf8_is_read_with_replacement_characters(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("notutf8")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), self._run())

    def test_failures_are_reported_per_server(self) -> None:
        self._write(
            ".mcp.json",
            "mcpServers",
            {
                "crash": self._stdio("exit"),
                "refuse": self._stdio("error"),
                "missing": {"command": "no-such-mcp-command-for-tests"},
            },
        )
        code, lines = self._run()
        self.assertEqual(1, code)
        self.assertEqual(3, len(lines), lines)
        self.assertTrue(lines[0].startswith("HANDSHAKE_FAILED crash source=.mcp.json server exited before responding"))
        self.assertIn("boom: missing dependency", lines[0])
        self.assertEqual(
            'HANDSHAKE_FAILED refuse source=.mcp.json server returned an error: {"code": -32600, "message": "nope"}',
            lines[1],
        )
        self.assertEqual(
            "HANDSHAKE_FAILED missing source=.mcp.json command not found: no-such-mcp-command-for-tests", lines[2]
        )

    def test_a_line_over_the_limit_fails_that_server_and_the_next_still_runs(self) -> None:
        servers: dict[str, object] = {"flood": self._stdio("flood"), "ok": self._stdio("ok")}
        self._write(".mcp.json", "mcpServers", servers)
        with mock.patch.object(mcp_handshake, "MAX_LINE_MIB", 1):
            code, lines = self._run()
        self.assertEqual(1, code)
        self.assertEqual("HANDSHAKE_FAILED flood source=.mcp.json the server wrote a line over 1 MiB", lines[0])
        self.assertEqual(["HANDSHAKE_OK ok source=.mcp.json protocol=2025-06-18 tools=2"], lines[1:])

    def test_a_line_is_over_the_limit_one_byte_past_it(self) -> None:
        limit = mcp_handshake.MAX_LINE_MIB * 1024 * 1024
        reply = b'{"jsonrpc": "2.0", "id": 1, "result": {}}'
        for length, refused in ((limit, False), (limit + 1, True)):
            with self.subTest(length=length):
                line = reply + b" " * (length - len(reply) - 1) + b"\n"
                running = mock.Mock(spec=bounded_process.Streaming)
                running.readline.side_effect = io.BytesIO(line).readline
                session = mcp_handshake.Session(running)
                if refused:
                    with self.assertRaisesRegex(RuntimeError, r"^the server wrote a line over 16 MiB$"):
                        session.response(1, "initialize")
                else:
                    self.assertEqual({}, session.response(1, "initialize"))

    def test_a_server_that_floods_stderr_is_quoted_by_the_start_of_its_last_line_and_says_it_is_cut(self) -> None:
        self._write(".mcp.json", "mcpServers", {"crash": self._stdio("stderrflood")})
        with mock.patch.dict(os.environ, {"PYTHONIOENCODING": "utf-8"}):
            code, lines = self._run()
        self.assertEqual(1, code)
        said = "boom: \u20ac" + "y" * 1000
        self.assertEqual(
            [f"HANDSHAKE_FAILED crash source=.mcp.json server exited before responding: {said[:500]}..."], lines
        )

    def test_a_long_value_a_server_answers_with_is_cut_and_says_so(self) -> None:
        for mode, opening in (
            ("longerror", 'server returned an error: {"code": -32600, "message": "nnn'),
            ("longversion", 'server chose unsupported protocol version "vvv'),
            ("longkey", "the server's response to initialize was refused: the JSON repeats the key 'kkk"),
        ):
            with self.subTest(mode):
                self._write(".mcp.json", "mcpServers", {"long": self._stdio(mode)})
                code, lines = self._run()
                self.assertEqual((1, 1), (code, len(lines)))
                self.assertTrue(lines[0].startswith(f"HANDSHAKE_FAILED long source=.mcp.json {opening}"), lines[0])
                self.assertTrue(lines[0].endswith("..."), lines[0][-40:])
                self.assertLess(len(lines[0]), 700)

    def test_a_server_gone_before_the_first_write_reports_its_exit(self) -> None:
        # Force the race CI hit: the server exits before initialize is written, so the write itself fails.
        original = mcp_handshake.Session.send

        def send_after_exit(session: mcp_handshake.Session, message: dict[str, Any]) -> None:
            session.running.wait()
            original(session, message)

        self._write(".mcp.json", "mcpServers", {"crash": self._stdio("exit")})
        with mock.patch.object(mcp_handshake.Session, "send", send_after_exit):
            code, lines = self._run()
        self.assertEqual(1, code)
        self.assertEqual(
            ["HANDSHAKE_FAILED crash source=.mcp.json server exited before responding: boom: missing dependency"], lines
        )

    def test_stderr_written_after_stdout_closes_is_still_reported(self) -> None:
        self._write(".mcp.json", "mcpServers", {"crash": self._stdio("lateexit")})
        self.assertEqual(
            (
                1,
                [
                    "HANDSHAKE_FAILED crash source=.mcp.json server exited "
                    "before responding: boom: stderr after stdout closed"
                ],
            ),
            self._run(),
        )

    def test_a_server_started_without_its_pipes_is_stopped_and_fails(self) -> None:
        process = mock.MagicMock(spec=subprocess.Popen)
        process.stdin, process.stdout = mock.MagicMock(), None
        with (
            mock.patch.object(subprocess, "Popen", return_value=process),
            self.assertRaisesRegex(RuntimeError, r"^could not start: the command started without its pipes$"),
        ):
            mcp_handshake.handshake(self.root, self._stdio("ok"), 5)
        process.kill.assert_called_once_with()

    def test_messages_reach_the_server_as_lines_ended_by_a_line_feed_alone(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("record", cwd="tools")})
        self.assertEqual((0, ["HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2"]), self._run())
        received = (self.root / "tools" / "received.bin").read_bytes()
        self.assertNotIn(b"\r", received)
        self.assertTrue(received.endswith(b"\n"), received)
        methods = [json.loads(line)["method"] for line in received.split(b"\n")[:-1]]
        self.assertEqual(["initialize", "notifications/initialized", "tools/list"], methods)

    def test_a_program_a_launcher_leaves_holding_its_output_does_not_hold_the_run_past_the_timeout(self) -> None:
        # Before the handshake ran on the bounded process layer, the stop waited on the reader behind the program
        # for as long as it ran, here until the test releases it.
        release = Path(self.temp.name) / "release"
        launched = {"command": sys.executable, "args": [str(self.server), "launcher", str(release)]}
        self._write(".mcp.json", "mcpServers", {"launched": launched})
        output = io.StringIO()
        joins: list[float | None] = []
        readers: list[threading.Thread] = []
        close = bounded_process.Streaming.close

        def closing(running: bounded_process.Streaming) -> None:
            readers.append(running._reader)
            with mock.patch.object(running._reader, "join", wraps=running._reader.join) as join:
                close(running)
            joins.extend(call.args[0] if call.args else call.kwargs.get("timeout") for call in join.call_args_list)

        try:
            with contextlib.redirect_stdout(output), mock.patch.object(bounded_process.Streaming, "close", closing):
                code = mcp_handshake.main(["--root", str(self.root), "--timeout", str(LAUNCHER_TIMEOUT_SECONDS)])
            # The program is released only after the run, so a run that waited for it to end saw it end unreleased.
            # That marker is only a watchdog that the run did not wait for the program: the program ends unreleased
            # after a long wait of its own, so a wait that is bounded but long passes it, and the timeout the stop
            # gives the reader is what holds the bound.
            ended_unreleased = release.with_name(release.name + ".unreleased").exists()
        finally:
            release.touch()
        # The program's stdout ends when the program does. A folder removed before the program saw its release file
        # would leave it running to its cap.
        for reader in readers:
            reader.join(RELEASED_SECONDS)
            self.assertFalse(reader.is_alive(), "the program the launcher left still ran after its release")
        self.assertEqual(
            (1, ["HANDSHAKE_FAILED launched source=.mcp.json timed out waiting for a response"]),
            (code, output.getvalue().splitlines()),
        )
        self.assertFalse(ended_unreleased, "the run waited for the program the launcher left to end")
        self.assertEqual(1, len(joins), joins)
        self.assertIsNotNone(joins[0], "the stop waited on the reader with no limit")
        self.assertLessEqual(joins[0] or 0.0, bounded_process.READER_WAIT_SECONDS, joins)

    def test_the_usage_states_the_stop_allowance_the_process_layer_gives(self) -> None:
        self.assertEqual(10.0, bounded_process.KILL_WAIT_SECONDS)
        self.assertIn("up to ten seconds more are allowed", " ".join((mcp_handshake.__doc__ or "").split()))

    def test_unresponsive_server_times_out(self) -> None:
        self._write(".mcp.json", "mcpServers", {"slow": self._stdio("silent")})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = mcp_handshake.main(["--root", str(self.root), "--timeout", "1"])
        self.assertEqual(1, code)
        self.assertEqual(
            "HANDSHAKE_FAILED slow source=.mcp.json timed out waiting for a response", output.getvalue().strip()
        )

    def test_a_cursor_too_long_to_send_back_fails_the_server_within_the_timeout(self) -> None:
        # The server sends a mebibyte cursor and stops reading; sending it back blocked with no limit. The handshake
        # runs as its own process so that a hang ends at the test's outer limit, never the suite's.
        self._write(".mcp.json", "mcpServers", {"huge": self._stdio("hugecursor")})
        command = [sys.executable, "-B", mcp_handshake.__file__, "--root", str(self.root), "--timeout", "2"]
        try:
            finished = subprocess.run(command, capture_output=True, timeout=HANG_LIMIT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            self.fail(f"the handshake was still running after {HANG_LIMIT_SECONDS:g} seconds")
        # The cursor is refused before it is sent back, which a send left to block never reports.
        self.assertEqual(
            (1, ["HANDSHAKE_FAILED huge source=.mcp.json tools/list returned a nextCursor over 4096 characters"]),
            (finished.returncode, finished.stdout.decode("utf-8").splitlines()),
        )

    def test_remote_servers_are_skipped_and_filter_selects_one(self) -> None:
        self._write(
            ".github/mcp.json", "mcpServers", {"remote": {"type": "http", "url": "https://example.invalid/mcp"}}
        )
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text(
            '[mcp_servers.events]\nurl = "https://example.invalid/sse"\ntype = "sse"\n', encoding="utf-8"
        )
        self.assertEqual(
            (
                0,
                [
                    "SKIPPED remote source=.github/mcp.json transport=http",
                    "SKIPPED events source=.codex/config.toml transport=sse",
                ],
            ),
            self._run(),
        )
        self.assertEqual(
            (0, ["SKIPPED events source=.codex/config.toml transport=sse"]), self._run("--server", "events")
        )

    def test_a_server_only_claude_code_skips_is_a_config_error_and_still_started(self) -> None:
        # Copilot CLI reads .mcp.json too and takes a local server, so the server's answer still counts.
        self._write(".mcp.json", "mcpServers", {"demo": {**self._stdio("ok"), "type": "local"}})
        code, lines = self._run()
        self.assertEqual(1, code, lines)
        self.assertEqual(2, len(lines), lines)
        self.assertTrue(
            lines[0].startswith("CONFIG_ERROR .mcp.json Server 'demo': Claude Code does not know the type 'local'"),
            lines,
        )
        self.assertEqual("HANDSHAKE_OK demo source=.mcp.json protocol=2025-06-18 tools=2", lines[1])
        # In the file Claude Code does not read, the same server has no problem.
        (self.root / ".mcp.json").unlink()
        self._write(".github/mcp.json", "mcpServers", {"demo": {**self._stdio("ok"), "type": "local"}})
        self.assertEqual((0, ["HANDSHAKE_OK demo source=.github/mcp.json protocol=2025-06-18 tools=2"]), self._run())

    def test_a_config_with_comments_is_read_where_its_runtime_takes_them(self) -> None:
        entry = '{\n  // ours\n  "KEY": {"docs": {"type": "http", "url": "https://example.invalid/mcp"},},\n}\n'
        for rel, key in ((".github/mcp.json", "mcpServers"), (".vscode/mcp.json", "servers")):
            with self.subTest(rel=rel):
                self._write(rel, key, {})
                (self.root / rel).write_text(entry.replace("KEY", key), encoding="utf-8")
                self.assertEqual((0, [f"SKIPPED docs source={rel} transport=http"]), self._run())
                (self.root / rel).unlink()

    def test_a_url_without_a_type_names_a_transport_only_in_codex(self) -> None:
        self._write(".mcp.json", "mcpServers", {"remote": {"url": "https://example.invalid/mcp"}})
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text(
            '[mcp_servers.streamed]\nurl = "https://example.invalid/mcp/codex"\n', encoding="utf-8"
        )
        self.assertEqual(
            (
                1,
                [
                    "CONFIG_ERROR .mcp.json Server 'remote': has a 'url' but no 'type', which Claude Code reads as "
                    'stdio and skips; add "type": "http" (or "sse" / "ws") to this entry',
                    "SKIPPED remote source=.mcp.json transport=unknown",
                    "SKIPPED streamed source=.codex/config.toml transport=http",
                ],
            ),
            self._run(),
        )

    def test_unreadable_configs_fail_instead_of_reporting_no_servers(self) -> None:
        (self.root / ".mcp.json").write_text('{"mcpServers": {', encoding="utf-8")
        code, lines = self._run()
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("CONFIG_ERROR .mcp.json Could not read or parse: "), lines)

        (self.root / ".mcp.json").unlink()
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text("[mcp_servers.docs\n", encoding="utf-8")
        code, lines = self._run()
        self.assertEqual(1, code, lines)
        self.assertTrue(lines[0].startswith("CONFIG_ERROR .codex/config.toml Invalid TOML: "), lines)

    def test_one_malformed_server_is_a_config_problem_while_the_others_run(self) -> None:
        self._write(".mcp.json", "mcpServers", {"bad": {}, "note": "text", "docs": self._stdio("ok")})
        self.assertEqual(
            (
                1,
                [
                    "CONFIG_ERROR .mcp.json Server 'bad': must have 'command' (STDIO/local) or 'url' (HTTP/SSE)",
                    "CONFIG_WARNING .mcp.json Server 'note': entry must be an object, got str",
                    "SKIPPED bad source=.mcp.json transport=unknown",
                    "HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2",
                ],
            ),
            self._run(),
        )

    def test_a_definition_nested_too_deep_to_compare_is_a_config_problem_while_the_others_run(self) -> None:
        # json.dumps stops this with a RecursionError on one Python version and writes it on another, so the depth is
        # judged before the key is written, the same on every version.
        deep: list[object] = []
        for _ in range(100_000):
            deep = [deep]
        docs = self._stdio("ok")
        declared = [("deep", ".mcp.json", {"command": sys.executable, "args": deep}), ("docs", ".mcp.json", docs)]
        with mock.patch.object(mcp_handshake, "declared_servers", return_value=(declared, [], set(), False)):
            groups, problems, *_ = mcp_handshake.group_servers(self.root, None)
        self.assertEqual([("docs", [".mcp.json"], docs)], groups)
        self.assertEqual([("ERROR", ".mcp.json", f"Server 'deep': {mcp_handshake.TOO_DEEP}")], problems)
        # The reason is the one the usage documents for such a server.
        usage = " ".join((mcp_handshake.__doc__ or "").split())
        self.assertIn(f"(Server '<name>': {mcp_handshake.TOO_DEEP})", usage)

    def test_a_definition_is_too_deep_one_level_past_the_shared_limit_and_grouped_at_it(self) -> None:
        # The connection is level one and its args level two, so args nested limit - 1 deep reach the limit.
        def args(levels: int) -> list[object]:
            value: list[object] = []
            for _ in range(levels - 1):
                value = [value]
            return value

        limit = nesting_depth.DEPTH_LIMIT
        at_limit = {"command": sys.executable, "args": args(limit - 1)}
        past = {"command": sys.executable, "args": args(limit)}
        declared = [("at", ".mcp.json", at_limit), ("past", ".codex/config.toml", past)]
        with mock.patch.object(mcp_handshake, "declared_servers", return_value=(declared, [], set(), False)):
            groups, problems, *_ = mcp_handshake.group_servers(self.root, None)
        self.assertEqual([("at", [".mcp.json"], at_limit)], groups)
        self.assertEqual([("ERROR", ".codex/config.toml", f"Server 'past': {mcp_handshake.TOO_DEEP}")], problems)

    def test_codex_servers_are_read_as_the_audit_reads_them(self) -> None:
        (self.root / ".codex").mkdir()
        config = self.root / ".codex/config.toml"
        config.write_text('mcp_servers = "docs"\n', encoding="utf-8")
        self.assertEqual((1, ["CONFIG_ERROR .codex/config.toml 'mcp_servers' must be a table"]), self._run())
        config.write_text("[mcp_servers]\ndocs = 1\n", encoding="utf-8")
        self.assertEqual(
            (0, ["CONFIG_WARNING .codex/config.toml Server 'docs': entry must be a table, got int", "NO_SERVERS"]),
            self._run(),
        )

    def _launcher(self, folder: Path, stem: str) -> str:
        """A launcher of the fake server in `folder` as each platform runs one: a batch file on Windows, and an
        executable shell script elsewhere. Returns its file name."""
        if sys.platform == "win32":
            name = f"{stem}.cmd"
            (folder / name).write_text(f'@"{sys.executable}" "{self.server}" %*\n', encoding="utf-8")
        else:
            name = stem
            (folder / name).write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.server}" "$@"\n', encoding="utf-8")
            (folder / name).chmod(0o755)
        return name

    def test_a_relative_command_resolves_against_the_configured_directory_not_the_callers(self) -> None:
        name = self._launcher(self.root / "tools", "fake server")
        self._write(
            ".mcp.json",
            "mcpServers",
            {
                "rooted": {"command": f"tools/{name}", "args": ["ok"]},
                "local": {"command": f"./{name}", "args": ["ok"], "cwd": "tools"},
            },
        )
        elsewhere = Path(self.temp.name) / "elsewhere"
        elsewhere.mkdir()
        with contextlib.chdir(elsewhere):
            code, lines = self._run()
        self.assertEqual(
            (
                0,
                [
                    "HANDSHAKE_OK rooted source=.mcp.json protocol=2025-06-18 tools=2",
                    "HANDSHAKE_OK local source=.mcp.json protocol=2025-06-18 tools=2",
                ],
            ),
            (code, lines),
        )

    def test_a_bare_command_is_found_on_path_and_never_in_the_folder_the_script_runs_from(self) -> None:
        # shutil.which searches the working directory first on Windows.
        elsewhere, on_path = Path(self.temp.name) / "elsewhere", Path(self.temp.name) / "on path"
        for folder in (elsewhere, on_path):
            folder.mkdir()
            self._launcher(folder, "fake-mcp-server")
        self._write(".mcp.json", "mcpServers", {"bare": {"command": "fake-mcp-server", "args": ["ok"]}})
        missing = (1, ["HANDSHAKE_FAILED bare source=.mcp.json command not found: fake-mcp-server"])
        found = (0, ["HANDSHAKE_OK bare source=.mcp.json protocol=2025-06-18 tools=2"])
        # Without the variable that stops it, Windows' own search would find the launcher in the working directory.
        stop = "NoDefaultCurrentDirectoryInExePath".casefold()
        environment = {key: value for key, value in os.environ.items() if key.casefold() != stop}
        environment["LOCALAPPDATA"] = str(elsewhere)
        for path, expected in ((str(Path(self.temp.name) / "empty"), missing), (str(on_path), found)):
            with (
                self.subTest(found=expected is found),
                contextlib.chdir(elsewhere),
                mock.patch.dict(os.environ, {**environment, "PATH": path}, clear=True),
            ):
                self.assertEqual(expected, self._run())

    def test_a_relative_command_that_is_not_there_fails_naming_it(self) -> None:
        self._write(".mcp.json", "mcpServers", {"gone": {"command": "./missing.cmd", "cwd": "tools"}})
        self.assertEqual((1, ["HANDSHAKE_FAILED gone source=.mcp.json command not found: ./missing.cmd"]), self._run())

    def test_a_toml_date_in_a_server_definition_fails_that_server_without_a_traceback(self) -> None:
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_text(
            f"[mcp_servers.dated]\ncommand = {json.dumps(sys.executable)}\nargs = [{json.dumps(str(self.server))}]\n"
            "env = { WHEN = 1979-05-27 }\n",
            encoding="utf-8",
        )
        self.assertEqual(
            (1, ["HANDSHAKE_FAILED dated source=.codex/config.toml env must map names to strings"]), self._run()
        )

    def test_a_definition_the_system_refuses_fails_that_server_and_the_next_still_runs(self) -> None:
        for extra, reason in (
            ({"args": [str(self.server), "ok", "a\0b"]}, "args holds a NUL character"),
            ({"cwd": "tools\0"}, "cwd holds a NUL character"),
            ({"env": {"A=B": "x"}}, "env name 'A=B' is empty or holds '='"),
            ({"env": {"": "x"}}, "env name '' is empty or holds '='"),
            ({"env": {"A": "x\0y"}}, "env holds a NUL character"),
            ({"env": {"A\0B": "x"}}, "env holds a NUL character"),
            ({"command": sys.executable + "\0"}, "command holds a NUL character"),
        ):
            with self.subTest(reason=reason):
                self._write(".mcp.json", "mcpServers", {"bad": self._stdio("ok", **extra), "good": self._stdio("ok")})
                self.assertEqual(
                    (
                        1,
                        [
                            f"HANDSHAKE_FAILED bad source=.mcp.json {reason}",
                            "HANDSHAKE_OK good source=.mcp.json protocol=2025-06-18 tools=2",
                        ],
                    ),
                    self._run(),
                )

    def test_a_working_directory_that_is_not_a_string_fails_that_server(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok", cwd=5)})
        self.assertEqual((1, ["HANDSHAKE_FAILED docs source=.mcp.json cwd must be a string"]), self._run())

    def test_every_line_holds_one_fact_whatever_the_configuration_names(self) -> None:
        for separator in LINE_SEPARATORS:
            with self.subTest(separator=hex(ord(separator))):
                self._write(
                    ".mcp.json",
                    "mcpServers",
                    {
                        f"a{separator}HANDSHAKE_OK fake": {},
                        f"n{separator}NO_SERVERS": "text",
                        "b": {"command": f"nope{separator}NO_SERVERS"},
                        "c": {"command": sys.executable, "type": f"x{separator}HANDSHAKE_OK typed"},
                        f"ok{separator}NO_SERVERS": self._stdio("ok"),
                    },
                )
                self.assertEqual(
                    (
                        1,
                        [
                            "CONFIG_ERROR .mcp.json Server 'a HANDSHAKE_OK fake': must have 'command' (STDIO/local) or "
                            "'url' (HTTP/SSE)",
                            "CONFIG_WARNING .mcp.json Server 'n NO_SERVERS': entry must be an object, got str",
                            "CONFIG_ERROR .mcp.json Server 'c': Claude Code does not know the type 'x HANDSHAKE_OK "
                            'typed\' and skips the server; its types are "stdio" for a \'command\' and "http", '
                            '"sse", and "ws" for a \'url\', matched as written',
                            "SKIPPED a HANDSHAKE_OK fake source=.mcp.json transport=unknown",
                            "HANDSHAKE_FAILED b source=.mcp.json command not found: nope NO_SERVERS",
                            "SKIPPED c source=.mcp.json transport=x handshake_ok typed",
                            "HANDSHAKE_OK ok NO_SERVERS source=.mcp.json protocol=2025-06-18 tools=2",
                        ],
                    ),
                    self._run(),
                )

    def test_a_refusal_line_holds_one_fact_whatever_the_cwd_names(self) -> None:
        for separator in LINE_SEPARATORS:
            with self.subTest(separator=hex(ord(separator))):
                self._write(".mcp.json", "mcpServers", {"up": self._stdio("ok", cwd=f"../{separator}NO_SERVERS")})
                code, lines = self._run()
                self.assertEqual(1, code, lines)
                self.assertEqual(
                    [
                        "CONFIG_ERROR .mcp.json Server 'up': cwd '../ NO_SERVERS' is outside the repository",
                        "SKIPPED up source=.mcp.json transport=stdio",
                    ],
                    lines,
                )

    def test_a_root_holding_dot_dot_is_handshaken_as_the_folder_the_system_opens(self) -> None:
        # `links` leads elsewhere, beside a repository of the root's name. Linux and macOS follow it before the `..`,
        # so they open that one; Windows takes the `..` by name, so it opens the one beside `links`. Only the server of
        # the repository opened is started.
        elsewhere = self.root.parent / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        (elsewhere / self.root.name / ".git").mkdir(parents=True)
        link_directory(elsewhere / "deep", self.root.parent / "links")
        for repository, name in ((self.root, "beside"), (elsewhere / self.root.name, "elsewhere")):
            servers = {"mcpServers": {name: self._stdio("ok")}}
            (repository / ".mcp.json").write_text(json.dumps(servers), encoding="utf-8")
        opened = "beside" if sys.platform == "win32" else "elsewhere"
        spelled = f"{(self.root.parent / 'links').as_posix()}/../{self.root.name}"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = mcp_handshake.main(["--root", spelled, "--timeout", "5"])
        lines = output.getvalue().splitlines()
        self.assertEqual((0, [f"HANDSHAKE_OK {opened} source=.mcp.json protocol=2025-06-18 tools=2"]), (code, lines))

    def test_a_cwd_through_a_link_out_is_refused_with_nothing_outside_looked_at(self) -> None:
        # A junction on Windows, a symbolic link elsewhere: the reader judges the link by its text, where resolving the
        # cwd once followed it outside the repository to learn where it leads. The outside folder is no sibling of the
        # repository, whose parent the reader asks how it compares names.
        outside = _outside_folder(self)
        (outside / "deeper").mkdir()
        link_directory(outside, self.root / "linked")
        self._write(".mcp.json", "mcpServers", {"linked": self._stdio("record", cwd="linked/deeper")})
        with looked_at(outside) as looked:
            code, lines = self._run()
        self.assertEqual([], looked)
        self.assertEqual(
            (
                1,
                [
                    "CONFIG_ERROR .mcp.json Server 'linked': cwd 'linked/deeper' is outside the repository",
                    "SKIPPED linked source=.mcp.json transport=stdio",
                ],
            ),
            (code, lines),
        )

    def test_a_cwd_outside_the_repository_is_refused_and_never_started(self) -> None:
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        link_directory(outside, self.root / "linked")
        self._write(
            ".mcp.json",
            "mcpServers",
            {
                "parent": self._stdio("record", cwd=".."),
                "absolute": self._stdio("record", cwd=str(outside)),
                "linked": self._stdio("record", cwd="linked"),
                # The audit resolves its root and judges a cwd by its text, so an absolute cwd is spelled resolved.
                "inside": self._stdio("ok", cwd=str(self.root.resolve() / "tools")),
            },
        )
        self.assertEqual(
            (
                1,
                [
                    "CONFIG_ERROR .mcp.json Server 'parent': cwd '..' is outside the repository",
                    f"CONFIG_ERROR .mcp.json Server 'absolute': cwd '{outside}' is outside the repository",
                    "CONFIG_ERROR .mcp.json Server 'linked': cwd 'linked' is outside the repository",
                    "SKIPPED parent source=.mcp.json transport=stdio",
                    "SKIPPED absolute source=.mcp.json transport=stdio",
                    "SKIPPED linked source=.mcp.json transport=stdio",
                    "HANDSHAKE_OK inside source=.mcp.json protocol=2025-06-18 tools=2",
                ],
            ),
            self._run(),
        )
        self.assertEqual([], list(Path(self.temp.name).rglob("received.bin")))

    def test_a_relative_command_outside_the_repository_is_refused_in_every_file_that_declares_it(self) -> None:
        name = self._launcher(Path(self.temp.name), "outside server")
        self._launcher(self.root, "outside server")  # what the nested server's ../ reaches, inside the root
        server = {"command": f"../{name}", "args": ["ok"]}
        self._write(".mcp.json", "mcpServers", {"escape": server, "nested": {**server, "cwd": "tools"}})
        self._write(".github/mcp.json", "mcpServers", {"escape": server})
        self.assertEqual(
            (
                1,
                [
                    f"CONFIG_ERROR .mcp.json Server 'escape': command '../{name}' is outside the repository",
                    f"CONFIG_ERROR .github/mcp.json Server 'escape': command '../{name}' is outside the repository",
                    "SKIPPED escape source=.mcp.json,.github/mcp.json transport=stdio",
                    "HANDSHAKE_OK nested source=.mcp.json protocol=2025-06-18 tools=2",
                ],
            ),
            self._run(),
        )

    def test_the_handshake_itself_never_starts_a_server_outside_the_repository(self) -> None:
        for entry in (self._stdio("ok", cwd=".."), {"command": "../server.cmd", "cwd": "tools/.."}):
            with self.subTest(entry=entry), self.assertRaisesRegex(RuntimeError, "is outside the repository"):
                mcp_handshake.handshake(self.root, entry, 5)

    def test_a_readable_server_is_still_checked_beside_an_unreadable_config(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok")})
        (self.root / ".vscode").mkdir()
        (self.root / ".vscode/mcp.json").write_text("not json", encoding="utf-8")
        code, lines = self._run()
        self.assertEqual(1, code, lines)
        self.assertTrue(lines[0].startswith("CONFIG_ERROR .vscode/mcp.json "), lines)
        self.assertEqual("HANDSHAKE_OK docs source=.mcp.json protocol=2025-06-18 tools=2", lines[1])

    def test_a_file_in_a_config_folders_place_is_a_config_error_never_no_servers(self) -> None:
        for rel, reason in (
            (".github/mcp.json", "Could not read or parse"),
            (".vscode/mcp.json", "Could not read or parse"),
            (".codex/config.toml", "Error reading config"),
        ):
            with self.subTest(rel=rel):
                folder = (self.root / rel).parent
                folder.write_text("x", encoding="utf-8")
                code, lines = self._run()
                folder.unlink()
                self.assertEqual((1, 1), (code, len(lines)), lines)
                self.assertTrue(lines[0].startswith(f"CONFIG_ERROR {rel} {reason}: "), lines)
                self.assertIn("not a directory", lines[0])

    def test_a_config_behind_a_link_out_of_the_repository_is_not_read_and_its_servers_never_start(self) -> None:
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        servers = {"servers": {"elsewhere": self._stdio("ok", cwd="tools")}}
        (outside / "mcp.json").write_text(json.dumps(servers), encoding="utf-8")
        codex = f"[mcp_servers.elsewhere]\ncommand = {json.dumps(sys.executable)}\n"
        (outside / "config.toml").write_text(codex, encoding="utf-8")
        link_directory(outside, self.root / ".vscode")
        link_directory(outside, self.root / ".codex")
        not_followed = "it lies behind {}, a link that leads out of the repository, which the audit does not follow"
        self.assertEqual(
            (
                1,
                [
                    f"CONFIG_ERROR .vscode/mcp.json Could not read or parse: {not_followed.format('.vscode')}",
                    f"CONFIG_ERROR .codex/config.toml Error reading config: {not_followed.format('.codex')}",
                ],
            ),
            self._run(),
        )
        self.assertFalse((self.root / "tools" / "initialized.txt").exists())

    def test_no_servers_is_a_result(self) -> None:
        self.assertEqual((0, ["NO_SERVERS"]), self._run())

    def test_a_non_repository_fails_on_stdout_with_exit_1(self) -> None:
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = mcp_handshake.main(["--root", str(self.root / "tools")])
        self.assertEqual(1, code)
        self.assertEqual(
            [f"FAILED {self.root / 'tools'} is not a Git repository (no .git found)"], output.getvalue().splitlines()
        )
        self.assertEqual("", errors.getvalue())

    def test_a_git_marker_it_cannot_examine_fails_with_the_error_never_as_no_repository(self) -> None:
        # Path.exists answers False for a stat that fails, which called a .git the account could not examine "not a
        # Git repository".
        marker = self.root / ".git"
        real_stat = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == marker:
                raise PermissionError(13, "Permission denied", str(marker))
            return real_stat(path, follow_symlinks=follow_symlinks)

        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
            code = mcp_handshake.main(["--root", str(self.root)])
        self.assertEqual(1, code)
        reason = f"[Errno 13] Permission denied: {str(marker)!r}"
        self.assertEqual(
            [f"FAILED {self.root} could not be examined for a .git: {reason}"], output.getvalue().splitlines()
        )

    def test_a_server_name_that_matches_nothing_fails(self) -> None:
        self._write(".mcp.json", "mcpServers", {"docs": self._stdio("ok")})
        self.assertEqual((1, ["FAILED no MCP server named absent"]), self._run("--server", "absent"))
        (self.root / ".mcp.json").unlink()
        self.assertEqual((1, ["FAILED no MCP server named absent"]), self._run("--server", "absent"))

    def test_a_server_name_refused_for_its_depth_is_named_by_its_depth_never_as_absent(self) -> None:
        # The run with --server reports what the run without it does: the definition's depth, never a missing name.
        deep: list[object] = []
        for _ in range(100_000):
            deep = [deep]
        declared = [
            ("deep", ".mcp.json", {"command": sys.executable, "args": deep}),
            ("docs", ".mcp.json", self._stdio("ok")),
        ]
        # Each run gets its own problem list, which group_servers adds to.
        with mock.patch.object(
            mcp_handshake, "declared_servers", side_effect=lambda _root: (declared, [], set(), False)
        ):
            self.assertEqual(
                (1, [f"CONFIG_ERROR .mcp.json Server 'deep': {mcp_handshake.TOO_DEEP}"]), self._run("--server", "deep")
            )
            self.assertEqual((1, ["FAILED no MCP server named absent"]), self._run("--server", "absent"))

    def test_a_server_name_in_a_config_that_cannot_be_read_is_never_called_absent(self) -> None:
        # Before, the run added "FAILED no MCP server named docs", which the skill reads as no server having the name,
        # though the file the name may be in was never read. It reports what the run without --server does.
        for source, text, reason in (
            (".mcp.json", '{"mcpServers": {', "CONFIG_ERROR .mcp.json Could not read or parse: "),
            (".codex/config.toml", "[mcp_servers.docs\n", "CONFIG_ERROR .codex/config.toml Invalid TOML: "),
        ):
            with self.subTest(source=source):
                path = self.root / source
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                self.addCleanup(path.unlink, missing_ok=True)
                code, lines = self._run("--server", "docs")
                self.assertEqual(1, code, lines)
                self.assertEqual(1, len(lines), lines)
                self.assertTrue(lines[0].startswith(reason), lines)
                # A file that was read whole still answers for the names it lacks.
                self._write(".github/mcp.json", "mcpServers", {"other": self._stdio("ok")})
                self.addCleanup((self.root / ".github/mcp.json").unlink, missing_ok=True)
                code, lines = self._run("--server", "docs")
                self.assertEqual((1, 1), (code, len(lines)), lines)
                path.unlink()
                (self.root / ".github/mcp.json").unlink()

    def test_a_missing_wrapper_leaves_a_name_unknown_only_where_it_is_an_error(self) -> None:
        # VS Code reads no key but `servers`, and `mcpServers` there is the usual mistake, so a name may be under it;
        # Claude Code reads a .mcp.json without `mcpServers` as declaring no server, so the name is absent.
        docs: dict[str, object] = {"docs": self._stdio("ok")}
        self._write(".vscode/mcp.json", "mcpServers", docs)
        self.assertEqual(
            (1, ["CONFIG_ERROR .vscode/mcp.json VS Code MCP must use 'servers' wrapper (not 'mcpServers')"]),
            self._run("--server", "docs"),
        )
        (self.root / ".vscode/mcp.json").unlink()
        self._write(".mcp.json", "servers", docs)
        self.assertEqual(
            (1, ["CONFIG_WARNING .mcp.json 'mcpServers' key not found", "FAILED no MCP server named docs"]),
            self._run("--server", "docs"),
        )

    def test_an_entry_that_is_not_a_server_is_named_by_its_warning_never_as_absent(self) -> None:
        # Before, the warning named the entry 'docs' and the next line said no server had that name.
        for source, text, warning in (
            (
                ".mcp.json",
                '{"mcpServers": {"docs": "x"}}',
                "CONFIG_WARNING .mcp.json Server 'docs': entry must be an object, got str",
            ),
            (
                ".codex/config.toml",
                'mcp_servers = { docs = "x" }\n',
                "CONFIG_WARNING .codex/config.toml Server 'docs': entry must be a table, got str",
            ),
        ):
            with self.subTest(source=source):
                path = self.root / source
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                self.addCleanup(path.unlink, missing_ok=True)
                self.assertEqual((0, [warning, "NO_SERVERS"]), self._run())
                self.assertEqual((0, [warning, "NO_SERVERS"]), self._run("--server", "docs"))
                self.assertEqual((1, [warning, "FAILED no MCP server named absent"]), self._run("--server", "absent"))
                path.unlink()

    def test_naming_an_entry_that_is_not_a_server_never_says_none_is_declared_beside_one_that_is(self) -> None:
        # Before, the run ended with NO_SERVERS, "none declares a server", while `other` was declared.
        servers: dict[str, object] = {"other": self._stdio("ok"), "docs": "text"}
        warning = "CONFIG_WARNING .mcp.json Server 'docs': entry must be an object, got str"
        self._write(".mcp.json", "mcpServers", servers)
        self.assertEqual((0, [warning]), self._run("--server", "docs"))
        # The one declared may sit in another file.
        self._write(".mcp.json", "mcpServers", {"docs": "text"})
        self._write(".vscode/mcp.json", "servers", {"other": self._stdio("ok")})
        self.assertEqual((0, [warning]), self._run("--server", "docs"))

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # A Windows pipe defaults to a legacy code page, and a server is reported by the name its config gives it.
        self._write(".mcp.json", "mcpServers", {"docs → ✓": self._stdio("ok", cwd="tools")})
        result = subprocess.run(
            [sys.executable, "-B", str(Path(mcp_handshake.__file__).resolve()), "--root", str(self.root)],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(
            ["HANDSHAKE_OK docs → ✓ source=.mcp.json protocol=2025-06-18 tools=2"],
            result.stdout.decode("utf-8").splitlines(),
        )

    def test_a_usage_error_exits_2(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
            mcp_handshake.main(["--root", str(self.root), "--timeout", "soon"])
        self.assertEqual(2, raised.exception.code)
        self.assertIn("--timeout", errors.getvalue())


# Shapes of a JSON MCP configuration that declare no server the handshake would start.
CONFIG_SHAPES = [
    pytest.param('{"servers": {"note": "text", "bad": {}}}', id="servers-a-note-and-an-empty-server"),
    pytest.param('{"mcpServers": {"note": "text", "bad": {}}}', id="mcpServers-a-note-and-an-empty-server"),
    pytest.param('{"mcpServers": {}}', id="mcpServers-empty"),
    pytest.param('{"servers": {}}', id="servers-empty"),
    pytest.param("{}", id="an-empty-object"),
    pytest.param("[]", id="a-list"),
    pytest.param('{"servers": []}', id="servers-a-list"),
    pytest.param('{"mcpServers": []}', id="mcpServers-a-list"),
    pytest.param("{bad", id="not-json"),
    pytest.param('{"mcpServers": {"remote": {"url": "https://example.invalid/mcp"}}}', id="mcpServers-a-bare-url"),
]


class OneReaderTests(unittest.TestCase):
    """The audit and the handshake report the same problems, at the same severity, for every shape of each file."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        (self.root / ".git").mkdir(parents=True)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_the_json_files_the_audit_and_the_handshake_read(self) -> None:
        self.assertEqual(
            {".mcp.json": "mcpServers", ".github/mcp.json": "mcpServers", ".vscode/mcp.json": "servers"},
            audit_ai_config.MCP_JSON_FILES,
        )

    def test_a_vscode_file_without_its_wrapper_fails_both(self) -> None:
        (self.root / ".vscode").mkdir()
        (self.root / ".vscode/mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = mcp_handshake.main(["--root", str(self.root)])
        self.assertEqual(
            (1, ["CONFIG_ERROR .vscode/mcp.json VS Code MCP must use 'servers' wrapper (not 'mcpServers')"]),
            (code, output.getvalue().splitlines()),
        )


@pytest.mark.parametrize("rel", list(audit_ai_config.MCP_JSON_FILES))
@pytest.mark.parametrize("shape", CONFIG_SHAPES)
def test_each_file_shape_reads_the_same_to_the_audit_and_the_handshake(tmp_path: Path, rel: str, shape: str) -> None:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(shape, encoding="utf-8")
    audited = [(f"CONFIG_{f.severity}", f.message) for f in audit_ai_config.check_mcp(root, {}) if f.path == rel]
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = mcp_handshake.main(["--root", str(root), "--timeout", "5"])
    lines = output.getvalue().splitlines()
    config = [tuple(line.split(f" {rel} ", 1)) for line in lines if line.startswith("CONFIG_")]
    assert audited == config
    failed = any(severity == "CONFIG_ERROR" for severity, _ in audited)
    assert (1 if failed else 0) == code, lines


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_a_timeout_that_is_no_limit_is_a_usage_error(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        mcp_handshake.main(["--timeout", value])
    assert exited.value.code == 2
    refusal = capsys.readouterr().err.splitlines()[-1]
    assert "argument --timeout: " in refusal
    assert refusal.endswith(f" seconds, not {value}")


class Parsed(Exception):
    """Raised in place of returning from parse_args, carrying the namespace it parsed, so main runs nothing after."""


def test_the_timeout_defaults_to_30_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    parse = argparse.ArgumentParser.parse_args

    def parsed(parser: argparse.ArgumentParser, *arguments: Any, **options: Any) -> None:
        raise Parsed(parse(parser, *arguments, **options))

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    with pytest.raises(Parsed) as stopped:
        mcp_handshake.main([])
    assert stopped.value.args[0].timeout == 30.0


def test_the_help_names_the_timeout_in_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        mcp_handshake.main(["--help"])
    assert exited.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--timeout TIMEOUT seconds per server, from its start to its stop (default 30)" in help_text
