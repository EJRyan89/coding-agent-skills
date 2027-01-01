"""Say when an outside review is due, write its prompt, record its result, and build the command lines it runs on: the
read-only passes Codex and Copilot CLI make over a throwaway clone, as "Outside review" in docs/releasing.md describes.

    due       count the unread code of each area at HEAD and name each run that is due; with --end, name instead the
              runs that end a release: what is still unread, small areas joined, and one risky part to read whole
    prompt    write one run's prompt, and its diff, in the .outside-review folder of the clone --clone names: for one
              area or several small ones, for the next risky part whole or what its last reading did not reach
              (--whole), or for the repeat due (--repeat). --part risky, then a second run, splits an area an agent
              refused
    record    append the run a clone's prompt was given to the record, docs/outside-reviews.json, judging from the
              report whether it was a reading; refused in the main checkout, so it lands through a pull request, and
              while another run writes a record of the same worktree. A command that prints FAILED has recorded
              nothing, and one given a run the record already holds adds nothing and prints its lines again

It starts no agent and no model: the maintainer, or the session governing the work, starts each line with the prompt on
its standard input. tools/outside_review_runs.py holds what the three commands do and the numbers they judge by.

It prints one fact per line:

    RECORD "<file>"                         due: the record read
    HEAD <commit>                           due, prompt: the commit counted or read to
    RUNS <used> <allowance>                 due, record: the Codex runs recorded since the last release, whatever came
                                            of them and whichever commit they read
    AREA <area> <lines> <threshold> <from>  due: the code lines the area holds unread since the commit it counts from
    UNREAD <area> "<path>"                  due, record: a file an earlier run, or this one, did not read
    NOT_READ <area> <outcome> <agent> <n>   due: how many runs since the area was last read were no reading
    ALLOWANCE_SPENT <allowance>             due: ask the maintainer before any run named below it
    REPEAT <area>... <commit>               due: a run whose files to read again, with the clone at that commit; two
                                            alike are two runs, whose readings started at different commits
    DUE <area> <lines>                      due: an area at its threshold
    HOLD <area> <lines>                     due: one already read in this release, held since what the runs named
                                            beside it leave of the allowance is kept for the end of the release
    END <lines> <area>...                   due --end: areas to read in one run, with the code lines added to them,
                                            0 when code was only removed
    WHOLE <part>                            due --end, prompt: the risky part to read whole
    NOTHING_DUE                             due: alone in place of the lines above
    RANGE <area> <from>                     prompt: the commit the area is read from
    FILES <count>                           prompt: the files the prompt lists
    PROMPT "<file>"                         prompt: the whole prompt for the agent
    DIFF "<file>"                           prompt: the diff the prompt names
    RECORDED <outcome> <area>... <agent>    record: the run the record holds, as read, short, refused, or failed

The procedure shows the command lines codex_command and copilot_command build, and tests/tools/test_outside_review.py
holds the two to each other, so the documented lines are never hand copies. tools/runtime_command_lines.py builds them
here too and starts them signed out on the latest release of each runtime, so a release that drops or renames one of
their flags shows on its weekly run. The flags the review host and the runtime canary share with them come from those
builders: Copilot CLI's local-session flags from `copilot_local_session` in ejryan89-code-review-core, which follows the
version the runtime prints, and Codex's approval policy and Windows sandbox mode from tools/runtime_canary.py.

Exit status:
  0  the runs due were named, or none; the prompt was written; or the run was recorded
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
from collections.abc import Callable, Sequence
from datetime import date
from functools import partial

import json_writer
import whole_number
from flat_text import flat_text, single_line
from git_client import GitClient
from skill_roots import sibling_scripts

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_hosts import copilot_local_session

from tools import outside_review_runs as runs
from tools import runtime_canary
from tools.checkout import ROOT_HELP, checkout_root

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

# The reasoning effort of the Codex pass, set on the command line since the user's configuration is ignored.
EFFORT = "high"
# The only tools the Copilot CLI pass's model sees, as --available-tools takes them: the built-in tools that read.
# No shell: any shell grant reaches past the clone, since Python runs anything, git can commit with hooks, push, or
# write a log with --output, and rg runs a --pre program, each with the user's own files and network.
COPILOT_AVAILABLE_TOOLS = ("view", "grep", "glob")
# What it may never use, denied as well in case a tool outside COPILOT_AVAILABLE_TOOLS reaches it: the shell, its
# write tool, fetches, and memory.
COPILOT_DENIED_TOOLS = ("shell", "write", "url", "memory")


def codex_command(executable: str, clone: Path, report: Path) -> list[str]:
    """The Codex pass over `clone`: read-only, with no approvals, the user's configuration and rules ignored, nothing
    kept after the session, its last message written to `report`, and the prompt read from stdin. On Windows it also
    passes the Windows sandbox mode the runtime canary passes, which a read-only sandbox needs there."""
    windows = [
        item
        for setting in runtime_canary.supplied("codex", runtime_canary.DEFAULT_CODEX_SANDBOX)
        for item in ("-c", setting)
    ]
    return [
        executable,
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--sandbox",
        "read-only",
        "-c",
        runtime_canary.CODEX_APPROVAL_POLICY,
        *windows,
        # The effort has no flag of its own, so it stays a -c override; runtime-command-lines.yml starts this command
        # line on Codex's latest release, so a release that refuses the key fails there.
        "-c",
        f"model_reasoning_effort={EFFORT}",
        "-C",
        str(clone),
        "-o",
        str(report),
        "-",
    ]


def copilot_command(executable: str, clone: Path, version: tuple[int, ...]) -> list[str]:
    """The Copilot CLI pass over `clone` on the Copilot CLI `version` names: asking nothing, kept local as the review
    host keeps its session on that version, with its built-in MCP servers and the bundled computer-use server off, as
    the review host turns them off, the temporary directory beside the clone out of reach, only COPILOT_AVAILABLE_TOOLS
    given to the model, COPILOT_DENIED_TOOLS denied, and nothing approved ahead of time, so it reads only inside
    `clone` and runs, writes, and fetches nothing. The prompt is read from stdin and the report is its stdout."""
    return [
        executable,
        "-C",
        str(clone),
        "--no-ask-user",
        *copilot_local_session(version),
        "--disable-builtin-mcps",
        "--disable-mcp-server=computer-use",
        "--disallow-temp-dir",
        "--stream=off",
        "--available-tools",
        *COPILOT_AVAILABLE_TOOLS,
        *(f"--deny-tool={tool}" for tool in COPILOT_DENIED_TOOLS),
    ]


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, help=ROOT_HELP)
    parser = argparse.ArgumentParser(description="Count, prompt, and record the outside reviews; starts no agent.")
    commands = parser.add_subparsers(dest="command", required=True)
    due = commands.add_parser("due", parents=[common], help="name each run that is due")
    due.add_argument("--end", action="store_true", help="name the runs that end a release instead")
    prompt = commands.add_parser("prompt", parents=[common], help="write one run's prompt in a throwaway clone")
    prompt.add_argument("areas", nargs="*", choices=runs.AREA_NAMES, metavar="area", help=", ".join(runs.AREA_NAMES))
    prompt.add_argument("--clone", type=Path, required=True, help="the clone, at the commit to read to")
    prompt.add_argument("--part", choices=("risky", "rest"), help="list only the areas' risky files, or only the rest")
    prompt.add_argument("--whole", action="store_true", help="read the next risky part whole")
    prompt.add_argument("--repeat", action="store_true", help="read again what a REPEAT line names")
    record = commands.add_parser("record", parents=[common], help="append a run to the record")
    record.add_argument("--clone", type=Path, required=True, help="the clone the run read")
    record.add_argument("--agent", choices=runs.AGENTS, required=True)
    record.add_argument(
        "--minutes", type=whole_number.argument(), required=True, help="how long the run took, in whole minutes"
    )
    record.add_argument("--report", type=Path, help="the agent's report")
    record.add_argument("--reported", type=whole_number.argument(), help="the findings it reported")
    record.add_argument("--confirmed", type=whole_number.argument(), help="how many of them were confirmed")
    record.add_argument(
        "--missed", type=whole_number.argument(), help="how many of those an earlier reading of the same lines missed"
    )
    record.add_argument("--outcome", choices=(runs.REFUSED, runs.FAILED), help="for a run that ended with no report")
    return parser


def chosen_scope(parser: argparse.ArgumentParser, options: argparse.Namespace) -> runs.Choose:
    """What the prompt command's arguments ask for, or a usage error when they ask for two things or none."""
    if bool(options.areas) + options.whole + options.repeat != 1:
        parser.error("prompt takes areas, --whole, or --repeat, and only one of them")
    if options.part and not options.areas:
        parser.error("--part goes with areas")
    if runs.RISKY_AREA in options.areas and (len(options.areas) > 1 or options.part):
        parser.error("risky is read alone and whole")
    if options.whole:
        return runs.whole_scope
    if options.repeat:
        return runs.repeat_scope
    return partial(runs.area_scope, areas=list(dict.fromkeys(options.areas)), part=options.part)


def main(
    arguments: Sequence[str] | None = None, *, git: GitClient | None = None, today: Callable[[], date] = date.today
) -> int:
    parser = build_parser()
    options = parser.parse_args(arguments)
    client = git or GitClient()
    try:
        if options.command == "due":
            lines = runs.due(client, options.root, end=options.end)
        elif options.command == "prompt":
            lines = runs.prompt(client, options.root, options.clone, chosen_scope(parser, options))
        else:
            counts = (options.reported, options.confirmed, options.missed)
            result = runs.Result(options.agent, options.minutes, options.outcome, options.report, counts)
            lines = runs.record_run(client, options.root, options.clone, result, today)
    # JsonWriteRefused for a file name that is not text, which no line or prompt can hold.
    except (runs.ReviewError, runs.audit.AuditError, json_writer.JsonWriteRefused) as exc:
        print(f"FAILED {flat_text(str(exc))}")
        return 1
    print("\n".join(single_line(line) for line in lines))
    return 0


if __name__ == "__main__":
    run_main(main, errors="replace", newline="\n")
