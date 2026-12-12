"""How the deployer reads the files it keeps and the source's JSON: a file, nothing, or a named refusal.

A state file (the manifest, the configuration, a run's journal, the lock's metadata) is read by the deployer on every
later run, so a reader that lets an unexpected exception escape fails every run after it, and one that takes a
directory in the file's place for no file at all plans a deployment the commit then cannot make.
"""

from __future__ import annotations

from pathlib import Path

import atomic_file
import file_presence
import json_reader

from . import platform_support
from .errors import DeployError, SourceRefusal, os_error


def parse_json(text: str) -> object | None:
    """The JSON text's value, or None when it is not JSON the deployer can read.

    ValueError covers a decoding error, an integer past Python's digit limit, and the repeated key or undefined
    constant or the nesting past its limit that `json_reader` refuses.
    """
    value: object
    try:
        value = json_reader.loads(text)
    except ValueError:
        return None
    return value


def holds_lone_surrogate(text: str) -> bool:
    """Whether `text` is JSON that `parse_json` refuses only for a lone surrogate, a character no UTF-8 file holds.

    The deployer up to v0.11.1 wrote its state through `json.dumps`, which escapes one, so a file it left can hold one;
    its writers now refuse one, so a reader that names this case can tell the user the file is an earlier release's,
    not damaged, and the same remedy applies.
    """
    try:
        json_reader.loads(text)
    except ValueError:
        pass
    else:
        return False
    try:
        json_reader.loads(text, surrogates=True)
    except ValueError:
        return False
    return True


def is_present(path: Path, what: str, step: str, *more: str, of_source: bool = False, replaced: bool = False) -> bool:
    """Whether a file is at path: False when nothing is, and a refusal naming it when something else is. With
    `of_source`, the path is a file of the source tree, so the refusal is a SourceRefusal, which --at ends with a step
    naming the commit it exported. With `replaced`, the file is one another process may be replacing as this reads it,
    so nothing there is asked again after atomic_file's short waits where a replace may hide the name for a moment
    (`atomic_file.present_when_replaced`, on Windows alone), and is nothing only once the waits are spent.

    A directory or any other thing that is not a regular file is refused here, before anything is planned, so it is
    never read as absent; and so is a path whose stat fails with anything but "not found", such as one this user may
    not read, naming the stat's reason. A link to nothing reads as absent, as file_presence reads it, since nothing can
    be read through it: every write the deployer makes in a state file's place replaces the link or refuses it. The
    refusal ends with the step to take and the lines after it.
    """
    try:
        return atomic_file.present_when_replaced(path) if replaced else file_presence.is_present(path)
    except file_presence.NotAFile:
        problem = f"ERROR: {what} at {platform_support.normalize(path)} is not a file."
        if of_source:
            raise SourceRefusal(problem, step, *more) from None
        raise DeployError(problem, step, *more) from None
    except OSError as exc:
        raise os_error(exc, f"tell whether {what[:1].lower()}{what[1:]} is there") from exc
