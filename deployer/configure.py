"""Interactive, atomic creation of the deployer configuration."""

from __future__ import annotations

import argparse
import sys
from functools import partial
from pathlib import Path
from typing import TextIO

from atomic_file import read_refusals, replaced_file, while_refused

from . import config, fsops, platform_support, source
from .arguments import CONFIGURE_COMMAND, PROG, parse_command
from .errors import Cancelled, DeployError, debug_requested, fail, input_ended, print_error
from .paths import Paths, validate_managed_roots

# Ctrl+C or the end of input at a prompt. The configuration is written atomically, so it is unchanged.
CANCELLED = "Configuration cancelled; existing config was not changed."
# An answer the configuration refuses. Nothing is written before every answer passes.
ANSWER_AGAIN = f"Run '{PROG} {CONFIGURE_COMMAND}' again and give that value another answer; nothing was saved."


def _prompt(key: str, description: str, current: str, stdin: TextIO) -> str | None:
    """Ask for one value on stderr, which carries every prompt, so stdout holds only results; None at the end of
    input.

    An optional value, whose empty answer means none, is cleared with a lone `-`, since Enter keeps the current one.
    """
    sys.stdout.flush()
    print("", file=sys.stderr)
    print(f"{key}: {description}", file=sys.stderr)
    if current:
        print(f"  Current: {current}", file=sys.stderr)
    optional = key in config.OPTIONAL_VARIABLES
    if current:
        clears = ", - clears it" if optional else ""
        label = f"New value (Enter keeps the current value{clears}, Ctrl+C cancels)"
    else:
        label = "Value (Enter for none, Ctrl+C cancels)" if optional else "Value (Ctrl+C cancels)"
    print(f"  {label}: ", end="", file=sys.stderr, flush=True)
    # Ctrl+C reaches execute as KeyboardInterrupt; only the end of input returns None.
    line = stdin.readline()
    if not line:
        return None
    value = line.rstrip("\r\n")
    if optional and value.strip() == "-":
        return ""
    return value if value else current


def _saved(path: Path) -> bytes | str | None:
    """What the configuration at `path` holds, the reason it cannot be read, which --reset writes over, or None where
    none is saved."""
    if not config.is_saved(path):
        return None
    try:
        return while_refused(path.read_bytes, read_refusals(replaced=True))
    except OSError as exc:
        return str(exc)


def _refuse_changed(path: Path, saved: bytes | str | None) -> None:
    """Refuse to save over a configuration that no longer holds `saved`, as `_saved` read it before the first
    question."""
    if _saved(path) != saved:
        raise DeployError(
            f"ERROR: The configuration changed while you were answering: {platform_support.normalize(path)}",
            f"Nothing was saved. Run '{PROG} {CONFIGURE_COMMAND}' again to answer from what it holds now.",
        )


def run(arguments: list[str], paths: Paths, stdin: TextIO | None = None) -> int:
    """`python deploy.py configure` with these arguments."""
    namespace = parse_command([CONFIGURE_COMMAND, *arguments])
    return namespace if isinstance(namespace, int) else execute(namespace, paths, stdin)


def execute(namespace: argparse.Namespace, paths: Paths, stdin: TextIO | None = None) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    reset, debug = namespace.reset, debug_requested(namespace.debug)
    try:
        platform_support.ensure_supported()
        validate_managed_roots(paths)
        source_id = source.load_source_id(paths)
        config_file = paths.config_file(source_id)
        existing: dict[str, str] = {}
        dropped: list[str] = []
        # Read with --reset too, which would otherwise ask every question and then fail to write over it.
        saved = _saved(config_file)
        if saved is not None and not reset:
            existing = config.read(config_file, source_id, dropped)
        config.refuse_link_to_nothing(config_file, "write the configuration")
        print("")
        print(f"Source: {source.label(source_id, source.load_source_name(paths))}")
        print(f"Config: {platform_support.normalize(config_file)}")
        if dropped:
            sys.stdout.flush()
            for key in dropped:
                print(f"NOTE: Dropping {key}, which this deployer no longer reads.", file=sys.stderr)
        values = {key: existing[key] for key in config.CONFIGURED_VARIABLES if key in existing}
        for key, description in config.PROMPTS.items():
            # A key the saved configuration lacks offers its default, the value a deployment already takes for it.
            answer = _prompt(key, description, existing.get(key, config.DEFAULTS.get(key, "")), stdin)
            if answer is None:
                raise Cancelled(input_ended(f"a value for {key}"), CANCELLED)
            if key in config.DIRECTORY_VARIABLES:
                answer = platform_support.normalize_path_input(answer)
            elif key in config.CHOICE_VARIABLES:
                answer = answer.strip()
            values[key] = answer
        lines = [f"{config.SOURCE_KEY}={source_id}"]
        lines += [f"{key}={values[key]}" for key in config.CONFIGURED_VARIABLES if values.get(key)]
        content = "\n".join(lines) + "\n"
        try:
            config.validate_directories(config.parse(content, source_id))
        except DeployError as exc:
            raise DeployError(*exc.lines, ANSWER_AGAIN) from exc
        # The directory is made only for the write, so a run that stops before it leaves a fresh home as it was.
        fsops.make_directories(config_file.parent)
        # A saved configuration that is a link, such as one into a dotfiles folder, stays one.
        target, mode = replaced_file(config_file)
        # Another run, or an editor, may have saved one while this one waited for its answers, or saves it now.
        fsops.write_atomic(
            target, content.encode("utf-8"), mode=mode, check=partial(_refuse_changed, config_file, saved)
        )
    except KeyboardInterrupt:
        print_error(Cancelled(CANCELLED), debug)
        return 130
    except (DeployError, OSError) as exc:
        return fail(exc, debug, "write the configuration")
    print("")
    print("Saved.")
    print("")
    print("Next, preview the deployment:")
    print(f"  {PROG} --all --dry-run")
    print("")
    return 0
