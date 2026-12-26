"""deploy.py's one command-line parser: the deploy options, and the configure, check, and verify subcommands."""

from __future__ import annotations

import argparse
import functools
import sys
from typing import Any, NoReturn, override

from .errors import DEBUG_VARIABLE, DeployError, print_error
from .platform_support import PYTHON

INDIRECTION_ALLOWED = {
    "_parse": "argparse keeps each option under its dest, so a deploy option given beside a command is read by the "
    "dest its action names",
    "_check_deploy_options": "argparse keeps each option under its dest, so each deploy option given is read by the "
    "dest its action names",
}
# deploy.py run by the command that runs Python here, so every command line the deployer prints is one the platform
# runs: python on Windows, and python3 on every other platform, where a system may install no python command.
PROG = f"{PYTHON} deploy.py"
CONFIGURE_COMMAND = "configure"
CONFIGURE_COMMAND_LINE = f"{PROG} {CONFIGURE_COMMAND}"
CHECK_COMMAND = "check"
CHECK_COMMAND_LINE = f"{PROG} {CHECK_COMMAND}"
VERIFY_COMMAND = "verify"
VERIFY_COMMAND_LINE = f"{PROG} {VERIFY_COMMAND}"
HELP_WIDTH = 80
# A usage error, before any work, as the repository's scripts report one.
USAGE_ERROR = 2
# A fixed width keeps help identical in every terminal at least this wide, instead of re-wrapping to each one.
HelpFormatter = functools.partial(argparse.RawDescriptionHelpFormatter, width=HELP_WIDTH, max_help_position=24)


def usage_error(message: str, *details: str, prog: str = PROG) -> DeployError:
    """A command line deploy.py refuses: what is wrong, any details, and the --help to read, exiting 2."""
    return DeployError(f"ERROR: {message}", *details, f"Run '{prog} --help' for usage.", exit_code=USAGE_ERROR)


def command_given(command: str) -> DeployError:
    """A subcommand handed to a deployment, which deploy.py itself routes, with how to run it."""
    return DeployError(
        f"ERROR: '{command}' is a command, not a deployment.", f"Run it as '{PROG} {command}'.", exit_code=USAGE_ERROR
    )


class ParserExit(Exception):
    """Raised instead of exiting the process when a parser finishes, as it does after --help."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class _Parser(argparse.ArgumentParser):
    def __init__(self, **keywords: Any) -> None:
        keywords.setdefault("formatter_class", HelpFormatter)
        keywords.setdefault("allow_abbrev", False)
        super().__init__(**keywords)
        # Filled in on the top-level parser only: the deploy options, and each subcommand's parser by name.
        self.deploy_options: list[argparse.Action] = []
        self.commands: dict[str, argparse.ArgumentParser] = {}

    @override
    def format_help(self) -> str:
        """Surround help with blank lines, like every other deploy.py output."""
        return f"\n{super().format_help()}\n"

    @override
    def error(self, message: str) -> NoReturn:
        raise usage_error(message, prog=self.prog)

    @override
    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            sys.stderr.write(message)
        raise ParserExit(status)


def _add_debug(parser: argparse.ArgumentParser, default: Any = False) -> None:
    parser.add_argument(
        "--debug",
        action="store_true",
        default=default,
        help=f"print the traceback when it fails; or set {DEBUG_VARIABLE}=1",
    )


def _add_command(top: _Parser, commands: Any, name: str, summary: str, description: str) -> argparse.ArgumentParser:
    command: argparse.ArgumentParser = commands.add_parser(
        name, prog=f"{PROG} {name}", help=summary, description=description
    )
    top.commands[name] = command
    return command


def parser() -> _Parser:
    """The whole command line: deploying is the default, and configure, check, and verify are subcommands."""
    top = _Parser(prog=PROG, description="Render, validate, and deploy this repository's skills.")
    top.deploy_options = [
        top.add_argument(
            "--all",
            dest="select_all",
            action="store_true",
            help="deploy everything except opt-in items not already chosen",
        ),
        top.add_argument(
            "--include",
            action="append",
            default=[],
            metavar="NAME",
            help="with --all, also deploy this opt-in item; repeatable",
        ),
        top.add_argument("--uninstall", action="store_true", help="select nothing, removing what this source deployed"),
        top.add_argument("--dry-run", action="store_true", help="show what would change; change nothing"),
        top.add_argument("--force", action="store_true", help="replace modified or unmanaged items (backed up)"),
        top.add_argument(
            "--force-item",
            dest="force_items",
            action="append",
            default=[],
            metavar="NAME",
            help="replace one item (backed up); repeatable",
        ),
        top.add_argument("--migrate-from", default=None, metavar="ID", help="take over items from another source ID"),
        top.add_argument(
            "--take-over-source",
            action="store_true",
            help="deploy from this checkout in place of the recorded one",
        ),
        top.add_argument(
            "--canary-home", default=None, metavar="DIR", help="deploy into a throwaway home under the temp directory"
        ),
        top.add_argument(
            "--at", default=None, metavar="REF", help="deploy this commit, tag, or branch instead of the checkout"
        ),
        top.add_argument("--unpin", action="store_true", help="let a deployment replace one you pinned with --at"),
        top.add_argument(
            "--unpin-release",
            action="store_true",
            help="replace the update skill's release pin, never yours",
        ),
    ]
    _add_debug(top)
    commands = top.add_subparsers(
        dest="command",
        metavar="COMMAND",
        title="commands",
        help="run one of these instead of deploying",
        parser_class=_Parser,
    )
    configure = _add_command(
        top,
        commands,
        CONFIGURE_COMMAND,
        "set the values skills need; see its --help",
        "Set or change the configuration values skills need.\n"
        "At each prompt, Enter keeps the current value, a lone - clears an optional\n"
        "one, and Ctrl+C cancels.",
    )
    configure.add_argument("--reset", action="store_true", help="start from an empty configuration")
    _add_command(
        top,
        commands,
        CHECK_COMMAND,
        "list the tools and any missing, outdated, or unusable",
        "List the tools the deployer and the skills need, with their versions,\n"
        "and which are missing, outdated, or unusable. Nothing is changed.",
    )
    _add_command(
        top,
        commands,
        VERIFY_COMMAND,
        "check that Codex and Copilot CLI find the adapters",
        "Check that Codex CLI and Copilot CLI, whichever are installed, find every\n"
        "deployed runtime adapter under ~/.agents/skills, enabled and not shadowed\n"
        "by another skill of the same name. No model is started; nothing is changed.",
    )
    for command in top.commands.values():
        # Suppressed, so a --debug given before the command is not reset by the command's own default.
        _add_debug(command, default=argparse.SUPPRESS)
    return top


def _parse(arguments: list[str]) -> argparse.Namespace:
    top = parser()
    namespace, extras = top.parse_known_args(arguments)
    # Report leftovers through the command they were given to, so the error points at that command's help.
    owner = top if namespace.command is None else top.commands[namespace.command]
    if extras:
        owner.error(f"unrecognized arguments: {' '.join(extras)}")
    if namespace.command is not None:
        for action in top.deploy_options:
            if getattr(namespace, action.dest) != action.default:
                top.error(f"{action.option_strings[0]} cannot be combined with the {namespace.command} command")
    else:
        _check_deploy_options(top, namespace)
    return namespace


# The deploy options each one refuses beside it, in the order they are checked. --migrate-from only moves ownership
# and returns, so an option that selects, previews, or replaces items would otherwise be silently ignored with it, and
# --uninstall selects nothing, so it has nothing to select more of or to replace. --unpin-release is for a run without
# --at, since --at already moves the update's own release pin and no other, and --unpin replaces every pin.
_EXCLUSIVE = (
    ("--migrate-from", ("--dry-run", "--all", "--include", "--force", "--force-item")),
    ("--uninstall", ("--all", "--include", "--force", "--force-item", "--migrate-from")),
    ("--canary-home", ("--dry-run", "--migrate-from", "--take-over-source")),
    ("--at", ("--migrate-from",)),
    ("--unpin", ("--migrate-from",)),
    ("--unpin-release", ("--at", "--unpin", "--migrate-from")),
)


def _check_deploy_options(top: _Parser, namespace: argparse.Namespace) -> None:
    """Refuse deploy options that cannot run together, before anything is read.

    An option is given when its value differs from its default, here and in _parse, so an option that takes a value
    defaults to None or an empty list, never to a value it can be given: an empty --canary-home, which a caller whose
    variable is unset passes, is the option given and refused, never the option left out.
    """
    given = {
        action.option_strings[0] for action in top.deploy_options if getattr(namespace, action.dest) != action.default
    }
    if "--include" in given and "--all" not in given:
        top.error("--include can only be used with --all")
    for option, refused in _EXCLUSIVE:
        if option in given:
            for other in refused:
                if other in given:
                    top.error(f"{option} cannot be combined with {other}")


def debug_given(arguments: list[str]) -> bool:
    """Whether this command line gives --debug, read again, printing nothing, for a failure no command handled.

    A command line the parser refuses gives none: deploy.py ran no command for it.
    """
    try:
        return bool(_parse(arguments).debug)
    except (ParserExit, DeployError):
        return False


def parse_command(arguments: list[str]) -> argparse.Namespace | int:
    """deploy.py's parsed command line, or its exit code once help or a usage error has been printed."""
    try:
        return _parse(arguments)
    except ParserExit as exc:
        return exc.code
    except DeployError as exc:
        print_error(exc)
        return exc.exit_code
