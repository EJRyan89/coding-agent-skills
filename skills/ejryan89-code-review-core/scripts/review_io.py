"""Atomic JSON persistence, conservative resource locks, and bounded parallel calls."""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import secrets
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, override

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_lock
import file_presence
import json_reader
import json_writer
import private_folder
import refusing_rename
from atomic_file import (
    UnfinishedCopyError,
    present_when_replaced,
    read_refusals,
    replace_bytes,
    replaced_file,
    while_refused,
)
from executable_locator import RelativeEnvironmentPath
from flat_text import prints_as_is
from link_probe import is_link_or_junction
from process_identity import ProcessStatus, process_status, read_pid
from review_json import CONTENT_ERRORS as CONTENT_ERRORS
from review_json import content_reason as content_reason
from review_json import parse_json as parse_json
from review_process import same_process
from skill_roots import skills_directory_holding
from typed_fields import FieldError, FieldReader

# review_json holds the parse this module's readers use, its CONTENT_ERRORS, and content_reason, which this module
# exports for the modules of this skill that load it anyway; snapshot_manifest, which the reviewer guard loads on every
# tool call, imports them from review_json, so the guard loads none of this module's process and lock machinery.
CONTENT_ERRORS_ALLOWED = {
    "atomic_write_json": (
        "its one read reads back the text json_writer.dumps just wrote and read back itself, which cannot fail, and "
        "a value dumps refuses is the PersistenceError it promises"
    ),
}

# The most a JSON file is read at, and so the most one is written with, unless the reader and the writer name another.
JSON_MAXIMUM_BYTES = 4 * 1024 * 1024
# How many of a value's fields the refusal of one too large names.
LARGEST_FIELDS = 3

# Concurrent GitHub and git network calls; small enough to stay clear of GitHub's secondary rate limits.
NETWORK_WORKERS = 4


# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "ResourceLock._claim": "removes the lock folder it just made when writing its owner failed, before raising that"
    " failure, which an error of the removal must not replace",
    "ResourceLock._reclaim_stale": "removes a stale lock already moved aside under a name no lock takes; what a failed"
    " removal leaves is debris, never a lock",
    "ResourceLock._inspect": "None is its answer when a lock's owner cannot be told, apart from RELEASED, and the "
    "caller then takes no lock and reclaims none",
}


class PersistenceError(RuntimeError):
    """Raised when durable state cannot be read or committed safely."""


class FileUnreadable(PersistenceError):
    """A file that is there, or may be, which the file system would not let be read: a stat or a read it refused, or
    something other than a file in its place. Never a file that is not there, and never one whose content is
    invalid, so a reader that takes invalid content for no record still refuses this."""


class TooLargeToRead(PersistenceError):
    """A value whose JSON file would hold more than the step that reads it back reads, so it was not written."""


class InsideSkillsDirectory(PersistenceError):
    """A path a review file or lock would be written at that leads into a skills directory."""


class PersistenceFieldError(FieldError, PersistenceError):
    """A lock owner record field of the wrong kind."""


READ = FieldReader(PersistenceFieldError)


def refuse_inside_skills_directory(path: Path, place: str) -> None:
    """Refuse a `path` built below a folder or beside a file already judged, such as a lock's, when it leads into a
    skills directory all the same, as through a link in between: a file left there makes the deployer see that skill as
    modified and stop updating it. `place` names what the user keeps there. Asked before anything makes or probes a
    folder on the way."""
    try:
        root = skills_directory_holding(path)
    except RelativeEnvironmentPath as exc:
        raise PersistenceError(f"{path} cannot be checked against the skills directories: {exc}") from exc
    if root is not None:
        raise InsideSkillsDirectory(
            f"{path} is inside the skills directory {root}, where a file left makes the deployer see that skill as "
            f"modified; remove the link that leads there, or keep {place} outside every skills directory"
        )


def working_path(explicit: Path | None, prefix: str, name: str) -> Path:
    """Where a command writes a working file: `explicit`, or `name` in a new temporary directory.

    A file left inside a skill directory makes the deployer see that skill as modified and stop updating it, so an
    explicit path inside any skills directory is refused before anything is read or written. The command prints the
    path, and an agent passes it back to a later step, so an explicit path `prints_as_is` refuses is refused too, as
    `private_folder.temporary_directory` refuses a temporary directory.
    """
    if explicit is None:
        return Path(tempfile.mkdtemp(prefix=prefix, dir=private_folder.temporary_directory())) / name
    if not prints_as_is(str(explicit)):
        raise PersistenceError(
            f"{str(explicit)!r} holds a character a line shows only as a space or an escape, or ends in whitespace a "
            "line drops, so the path printed would name another file; name a path that prints as it is"
        )
    root = skills_directory_holding(explicit)
    if root is not None:
        raise PersistenceError(
            f"{explicit} is inside the skills directory {root}; omit the option to write "
            "under a new temporary directory"
        )
    return explicit


def map_in_order[Item, Value](
    function: Callable[[Item], Value],
    items: Iterable[Item],
    *,
    catch: tuple[type[BaseException], ...] = (),
    fatal: Callable[[BaseException], bool] = lambda error: False,
    workers: int = NETWORK_WORKERS,
) -> list[tuple[Value | None, BaseException | None]]:
    """Call function on each item, up to `workers` at a time, as (value, error) pairs in item order.

    An exception in `catch` becomes that item's error and the others carry on. Any other exception, or one that
    `fatal` accepts, is raised at its item's place in the order, as a sequential loop would: calls not yet
    started are cancelled, and calls already running finish but are discarded.
    """
    items = list(items)

    def outcome(call: Callable[[], Value]) -> tuple[Value | None, BaseException | None]:
        try:
            return call(), None
        except catch as error:
            if fatal(error):
                raise
            return None, error

    if workers <= 1 or len(items) <= 1:
        return [outcome(functools.partial(function, item)) for item in items]
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as executor:
        futures = [executor.submit(function, item) for item in items]
        try:
            return [outcome(future.result) for future in futures]
        except BaseException:
            for future in futures:
                future.cancel()
            raise


def require_folder_above(path: Path) -> None:
    """Refuse, naming it, something other than a folder at the nearest place above `path` where anything is: a link to
    nothing as its LinkToNothing, and anything else as its NotADirectory. The system reports a path below
    either as nothing there, and no store can be made below one, so a reader that takes nothing at `path` for an empty
    store asks this before it answers so."""
    for folder in path.parents:
        if file_presence.is_directory(folder):
            return
        # A link alone is left to refuse: a folder another process makes after the check above is a sound one.
        try:
            linked = is_link_or_junction(folder)
        except file_presence.ABSENT:
            continue
        if linked:
            raise file_presence.LinkToNothing(folder, directory=True)


def record_present(path: Path, *, replaced: bool = False) -> bool:
    """Whether a file is at `path`, for a reader that takes nothing there for no record: False only when nothing is,
    and a FileUnreadable naming the path and the reason, in read_json's words, when something else is there,
    require_folder_above refuses what is above it, or the stat fails, so a record it cannot stat is never read as one
    not written. A file the caller says another process `replaced` is checked by `atomic_file.present_when_replaced`, so
    the name a replace hides for a moment on Windows is never taken for no record, and a file missing throughout reads
    as none once its waits are spent."""
    try:
        present = present_when_replaced(path) if replaced else file_presence.is_present(path)
        if not present:
            require_folder_above(path)
        return present
    except OSError as exc:
        raise FileUnreadable(f"Cannot read valid JSON from {path}: {exc}") from exc


def read_text_at_most(path: Path, maximum_bytes: int, *, encoding: str = "utf-8") -> str | None:
    """The text of the file at `path` as `Path.read_text` reads it in `encoding`, its line ends read as newlines, from
    at most `maximum_bytes` of it and one more, or None when it holds more than `maximum_bytes`. A size checked by the
    file's status beforehand does not bound the read, since the file can grow before it is opened. It raises OSError as
    the open and the read do, and UnicodeDecodeError for bytes `encoding` cannot decode."""
    with path.open("rb") as stream:
        data = stream.read(maximum_bytes + 1)
    if len(data) > maximum_bytes:
        return None
    return data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")


def read_json(
    path: Path, *, maximum_bytes: int = JSON_MAXIMUM_BYTES, replaced: bool = False, reviewer_written: bool = False
) -> Any:
    """The value the JSON file at `path` holds, as parse_json reads it, or a PersistenceError naming why it is too large
    or not valid JSON, and a FileUnreadable when it cannot be read or something other than a regular file is there, such
    as a folder or a FIFO, whose open would wait for a writer, which the size check's stat finds before anything opens
    it. The size check's stat and the read are tried again together, after `atomic_file.while_refused`'s short waits,
    while either is refused with one of `atomic_file.read_refusals`, as `json_reader.read_file` tries a read: on Windows
    a read that meets another process's replace of the file through `atomic_file`, such as a concurrent run's write of
    the batch state or the dashboard's tracker record, may be refused while the replace runs, or, for a file the caller
    says another process `replaced`, find its name absent for a moment. A file not marked `replaced` that is absent is
    unreadable at once. Every try reads at most `maximum_bytes` and one byte more, and refuses a file that has grown
    past the bound since its stat as too large.

    The refusal of content not valid JSON gives the parser's own words, a repeated key's name included, which the
    maintainer needs to find it in a file of their own. For a file the caller says a reviewer wrote, `reviewer_written`,
    or one a reviewer outside the guard can rewrite, such as a run's request or materialization record, whose
    text the pull request under review can steer, it gives `content_reason`, which quotes none of the file."""

    def read() -> str:
        status = path.stat()
        if not stat.S_ISREG(status.st_mode):  # judged before anything opens it, as a FIFO's open waits for a writer
            raise file_presence.NotAFile(path, directory=stat.S_ISDIR(status.st_mode))
        too_large = PersistenceError(f"JSON file exceeds {maximum_bytes} bytes: {path}")
        if status.st_size > maximum_bytes:
            raise too_large
        text = read_text_at_most(path, maximum_bytes, encoding="utf-8-sig")
        if text is None:  # it grew past the bound after the size check
            raise too_large
        return text

    try:
        return parse_json(while_refused(read, read_refusals(replaced=replaced)))
    except PersistenceError:
        raise
    except OSError as exc:
        raise FileUnreadable(f"Cannot read valid JSON from {path}: {exc}") from exc
    except CONTENT_ERRORS as exc:
        reason = content_reason(exc) if reviewer_written else str(exc)
        raise PersistenceError(f"Cannot read valid JSON from {path}: {reason}") from exc


def read_diff(path: Path) -> str:
    """A run's diff.patch, the one way every step reads it.

    prepare writes it as valid UTF-8, its undecodable bytes already U+FFFD; a byte that is not UTF-8 all the same,
    as in a run prepared before that, becomes U+FFFD here too rather than failing one step and not another. Anything
    but a regular file in its place, such as a FIFO, whose open would wait for a writer, or a folder, is
    `file_presence.NotAFile`, raised before anything opens it: an OSError, which reaches each step as a folder's open
    error did.
    """
    file_presence.is_present(path)  # NotAFile for a FIFO, socket, device, or folder, before anything opens it
    return path.read_bytes().decode("utf-8", errors="replace")


def atomic_write_text(
    path: Path, content: str, *, mode: int = 0o600, check: Callable[[], object] | None = None
) -> None:
    """Replace `path` with `content` encoded as UTF-8, as atomic_write_bytes does, `check` included; content that is
    not text UTF-8 can encode leaves `path` untouched and is a PersistenceError."""
    try:
        data = content.encode("utf-8")
    except UnicodeError as exc:
        raise PersistenceError(f"Cannot atomically replace {path}: {exc}") from exc
    atomic_write_bytes(path, data, mode=mode, check=check)


def atomic_write_bytes(
    path: Path, data: bytes, *, mode: int = 0o600, check: Callable[[], object] | None = None
) -> None:
    """Replace `path` with `data` as ejryan89-skill-core's replace_bytes does, `check` included. An OSError, which
    leaves `path` untouched, is a PersistenceError, which names the copy when it cannot be removed."""
    try:
        replace_bytes(path, data, mode=mode, check=check)
    except UnfinishedCopyError as exc:
        raise PersistenceError(str(exc)) from exc
    except OSError as exc:
        raise PersistenceError(f"Cannot atomically replace {path}: {exc}") from exc


def _json_text(value: Any) -> str:
    return json_writer.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _largest_fields(value: Any) -> str:
    """The clause naming an object's largest fields, each with the bytes its lines take in the file, its line ends and
    a comma left out; empty for a value with no field."""
    if not isinstance(value, dict) or not value:
        return ""
    around = len("{\n" + "\n}\n")
    sizes = {field: len(_json_text({field: held}).encode("utf-8")) - around for field, held in value.items()}
    largest = sorted(sizes, key=lambda field: (-sizes[field], field))[:LARGEST_FIELDS]
    named = [f"{field} ({sizes[field]} bytes)" for field in largest]
    if len(named) == 1:
        return f"; its largest field is {named[0]}"
    listed = f"{', '.join(named[:-1])}, and {named[-1]}" if len(named) > 2 else " and ".join(named)
    return f"; its largest fields are {listed}"


def atomic_write_json(
    path: Path,
    value: Any,
    *,
    validator: Callable[[Any], object] | None = None,
    mode: int = 0o600,
    maximum_bytes: int | None = JSON_MAXIMUM_BYTES,
    check: Callable[[], object] | None = None,
) -> None:
    """Replace `path` with `value` as ejryan89-skill-core's json_writer writes it, indented with sorted keys, as
    atomic_write_bytes does, `check` included. A value the writer refuses, such as one holding NaN or a lone surrogate,
    leaves `path` untouched and is a PersistenceError naming it; `validator` judges the value and the text read back. A
    value whose file would hold more than `maximum_bytes`, the most the step that reads it back reads, leaves `path`
    untouched too and is a TooLargeToRead naming the size, the bound, and the largest fields, and none of their values.
    A caller passes None only for a file no step reads within a bound."""
    if validator is not None:
        validator(value)
    try:
        content = _json_text(value)
    except json_writer.JsonWriteRefused as exc:
        raise PersistenceError(f"Cannot write {path}: {exc}") from exc
    data = content.encode("utf-8")  # which the writer has judged UTF-8 can hold
    if maximum_bytes is not None and len(data) > maximum_bytes:
        raise TooLargeToRead(
            f"Cannot write {path}: it would hold {len(data)} bytes, more than the {maximum_bytes} a later step reads"
            f"{_largest_fields(value)}"
        )
    if validator is not None:
        validator(json_reader.loads(content))
    atomic_write_bytes(path, data, mode=mode, check=check)


# How long a lock directory may stay without a valid owner file before it is taken for one its creator never
# finished: a holder writes the file at once and atomically, so only a process stopped between the two steps, or
# killed, or a file torn outside the lock's protocol, leaves one that long.
OWNER_GRACE_SECONDS = 60.0
OWNER_MAXIMUM_BYTES = 64 * 1024
# What the step after the file system refuses a review lock names: the lock that needs a file system with file locks.
# What to keep on a local disk is each lock's own `place`, the folder its caller locks; file_lock.refusal_step holds
# the step itself, which the deployment lock shares.
LOCK_SUBJECT = "a review lock"


@dataclass(frozen=True)
class LockIdentity:
    """Who a lock directory belongs to: its holder's token, or for a directory without a valid owner file, the
    directory itself, or the torn owner file, as its device, file index, and modification time."""

    token: str | None = None
    unowned: tuple[int, int, int] | None = None
    torn: bool = False


# What inspecting a lock finds when the lock was released while it looked: the directory or its owner file is gone.
RELEASED = LockIdentity()


def _make_folder(folder: Path, made: list[Path]) -> None:
    """Make `folder` and each missing folder above it, appending to `made`, highest first, each folder this call made.

    A folder that is there already, or that cannot be made, is not recorded and is left to the caller's own make, whose
    refusal names it, so `made` holds only folders no other process or earlier run made."""
    try:
        folder.mkdir()
    except FileNotFoundError:
        if folder.parent == folder:
            return
        _make_folder(folder.parent, made)
        try:
            folder.mkdir()
        except OSError:
            return
    except OSError:
        return
    made.append(folder)


def _remove_made(made: list[Path]) -> None:
    """Remove the folders `_make_folder` made, deepest first, by `rmdir` alone, so a folder another process put
    something in meanwhile stays, and stop at the first that will not go, since every folder above it holds it.

    On Windows nothing is removed, as a release there deletes no lock file (`file_lock.DELETES_AT_RELEASE`): a removed
    folder's name stays pending while another handle holds it, as a waiter about to make its lock file there may, and
    that waiter's open would be refused meanwhile. The empty folder stays for the next take."""
    if not file_lock.DELETES_AT_RELEASE:
        return
    for folder in reversed(made):
        try:
            folder.rmdir()
        except OSError:
            return


# The errnos a write, or the probe of its folder, is refused with because something else stands where its file or a
# folder on the way to it goes: a folder, a file, or a link, one to nothing or to itself included.
IN_THE_WAY_ERRNOS = frozenset({errno.EISDIR, errno.ENOTDIR, errno.ENOENT, errno.EEXIST, errno.ELOOP})


def in_the_way(refusal: OSError) -> bool:
    """Whether what `atomic_file.refuse_unwritable` or a check of a file's place raised means that something else
    stands there, which the user moves away, rather than that a permission or the disk refuses the write."""
    return isinstance(refusal, file_presence.NotAFile) or refusal.errno in IN_THE_WAY_ERRNOS


def locks_folder(path: Path) -> Path:
    """The folder for the lock of a file the user keeps, such as a flag store: beside the file a change of `path` writes
    (`atomic_file.replaced_file`), so a link to the file and the file's own path take one lock. A link that function
    refuses, such as one to nothing, raises its error, before a lock makes this folder."""
    return replaced_file(path)[0].parent / ".locks"


class ResourceLock(AbstractContextManager["ResourceLock"]):
    """Short-lived lock: an operating-system file lock beside a lock directory, with token-checked release.

    The holder takes ejryan89-skill-core's file lock on `<directory>.held`, which the operating system releases when
    the holder ends, then makes the directory and its owner file. Only the holder of the file lock reads, reclaims, or
    makes the directory, so two waiters never reclaim at once; the directory keeps out a holder from before the file
    lock, which takes only the directory. A file system that refuses the file lock is refused, never served by the
    directory alone. A stated limit: a refusal that is not `unsupported`, such as ENOLCK or EIO, keeps the `.held`
    file and the folder it sits in, even one this lock made, since that file may be another taker's file lock;
    removing it could let a later waiter lock a new one beside that taker, and two reclaimers could then race.

    The owner file records the holder's PID and start time. A directory is reclaimed, with a warning on stderr, when
    its holder is provably gone (not running, or its PID now names a process with a different start time), or when it
    has had no valid owner file (none, or one torn) for `owner_grace_seconds`. A live PID whose identity cannot be
    checked, and an owner file that cannot be opened, keep it, as the deployer's lock does. A reclaimer reads the owner
    file through open_shared, so it never stops a holder from before the file lock releasing its directory; a release
    that cannot remove the directory all the same warns and returns, since the holder's work is done and the directory
    is stale once it exits.

    `place` names what the caller's user keeps on a local disk when the file system refuses the lock: the folder the
    lock directory sits in, by the name the user knows it by, so the refusal's step points at the folder refused.

    `work` names what the caller holds the lock for, as it reads after "another", such as "change to the flag store",
    so a time-out tells the user what to look for. A caller that names none gets a message that names no work.

    A lock that leads into a skills directory, as through a linked `.locks` folder, is refused as it is made rather
    than as it is taken (`refuse_inside_skills_directory`), since a caller may probe its folder before it takes it.
    """

    def __init__(
        self,
        directory: Path,
        *,
        place: str,
        work: str | None = None,
        timeout_seconds: float = 10.0,
        owner_grace_seconds: float = OWNER_GRACE_SECONDS,
        probe: Callable[[int], ProcessStatus] | None = None,
    ) -> None:
        refuse_inside_skills_directory(directory, place)
        self.directory = directory
        self.place = place
        self.work = work
        self.probe = probe or process_status
        self.timeout_seconds = timeout_seconds
        self.owner_grace_seconds = owner_grace_seconds
        self.token = secrets.token_hex(16)
        self._held = False
        self._handle: int | None = None

    @property
    def _unused(self) -> str:
        """What is true once no holder is left, as a message's step to delete a lock says it."""
        return f"no {self.work} is running" if self.work else "nothing is using it"

    @property
    def owner_path(self) -> Path:
        return self.directory / "owner.json"

    @property
    def file_lock_path(self) -> Path:
        """The file whose operating-system lock a holder takes before it reads, removes, or makes the lock directory."""
        return self.directory.with_name(f"{self.directory.name}.held")

    @override
    def __enter__(self) -> ResourceLock:
        """Take the lock; when anything raises before it is taken, remove each folder above the lock directory that
        this call made, deepest first, on Linux and macOS (`_remove_made`), and raise that error unchanged."""
        try:
            require_folder_above(self.directory)
        except OSError as exc:
            raise PersistenceError(f"Cannot prepare lock parent {self.directory.parent}: {exc}") from exc
        made: list[Path] = []
        _make_folder(self.directory.parent, made)
        try:
            return self._take(time.monotonic() + self.timeout_seconds)
        except BaseException:
            _remove_made(made)
            raise

    def _take(self, deadline: float) -> ResourceLock:
        try:
            self.directory.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PersistenceError(f"Cannot prepare lock parent {self.directory.parent}: {exc}") from exc
        start_time = self.probe(os.getpid()).start_time
        while True:
            handle = self._take_file_lock()
            if handle is not None:
                try:
                    claimed = self._claim(start_time)
                except BaseException:
                    file_lock.release(handle, self.file_lock_path)
                    raise
                if claimed:
                    self._handle = handle
                    self._held = True
                    return self
                file_lock.release(handle, self.file_lock_path)
            if time.monotonic() >= deadline:
                if handle is None:
                    holder = f"another {self.work or 'process'}"
                    raise PersistenceError(f"Timed out waiting for lock {self.directory}: {holder} holds it")
                raise PersistenceError(f"Timed out waiting for lock {self.directory}; delete it if {self._unused}")
            time.sleep(0.05)

    def _take_file_lock(self) -> int | None:
        """The descriptor holding the file lock, or None while another process holds it, or while the folder the lock
        file goes in is gone. On Linux and macOS another taker that made that folder removes it when its own take
        fails, as `__enter__` does, once no lock file is left in it, which may come between this take's make and an
        open: the folder is made again and None returned, so `_take` looks once more within its one deadline, and a
        removal that races every look ends as the timeout. A refusal that is not `unsupported`, such as ENOLCK or EIO,
        keeps the `.held` file, and so the folder it sits in (see the class)."""
        try:
            return file_lock.take(self.file_lock_path)
        except FileNotFoundError as exc:
            try:
                self.directory.parent.mkdir(parents=True, exist_ok=True)
            except OSError as made:
                raise PersistenceError(f"Cannot prepare lock parent {self.directory.parent}: {made}") from exc
            return None
        except file_lock.FileLockError as exc:
            if exc.unsupported:
                # A file system with no lock at all lets no process hold this one, so the file is no one's. Any other
                # refusal may come while a holder runs, whose file this one must not delete.
                with contextlib.suppress(OSError):
                    self.file_lock_path.unlink()
            step = file_lock.refusal_step(exc, LOCK_SUBJECT, self.place)
            raise PersistenceError(f"Cannot lock {self.file_lock_path}: {exc.strerror or exc}; {step}") from exc
        except OSError as exc:
            raise PersistenceError(f"Cannot open lock {self.file_lock_path}: {exc}") from exc

    def _claim(self, start_time: int | None) -> bool:
        """Make the lock directory and its owner file, holding the file lock, after reclaiming a stale directory;
        False while the directory may belong to a holder from before the file lock, which takes only the directory."""
        try:
            self.directory.mkdir()
        except FileExistsError:
            try:
                file_presence.is_directory(self.directory)
            except file_presence.NotADirectory as exc:
                # No holder made it, so it is never waited on, and never reclaimed as a lock with no owner.
                raise PersistenceError(f"Cannot acquire lock {self.directory}: {exc}") from exc
            except OSError:
                pass  # what cannot be told may be a holder's, which the reclaim judges
            if not self._reclaim_stale():
                return False
            try:
                self.directory.mkdir()
            except FileExistsError:
                return False
            except OSError as exc:
                raise PersistenceError(f"Cannot acquire lock {self.directory}: {exc}") from exc
        except OSError as exc:
            raise PersistenceError(f"Cannot acquire lock {self.directory}: {exc}") from exc
        try:
            atomic_write_json(
                self.owner_path,
                {
                    "pid": os.getpid(),
                    "token": self.token,
                    "created_unix": time.time(),
                    "start_time": start_time,
                },
            )
        except PersistenceError:
            shutil.rmtree(self.directory, ignore_errors=True)
            raise
        return True

    @staticmethod
    def _inspect(directory: Path) -> tuple[LockIdentity, dict[str, Any]] | None:
        """Who a lock directory belongs to, with its owner file's content (empty without a valid one): RELEASED when
        the directory or its owner file vanished while it looked, and None when that cannot be told, as when anything
        but a regular file is in the owner file's place, which is never opened."""
        owner_path = directory / "owner.json"
        try:
            status = owner_path.stat()
        except FileNotFoundError:
            try:
                status = directory.stat()
            except FileNotFoundError:
                return RELEASED, {}
            except OSError:
                return None
            return LockIdentity(unowned=(status.st_dev, status.st_ino, status.st_mtime_ns)), {}
        except OSError:
            return None
        if not stat.S_ISREG(status.st_mode):  # judged before anything opens it, as a FIFO's open waits for a writer
            return None
        try:
            with file_lock.open_shared(owner_path) as stream:
                content = stream.read(OWNER_MAXIMUM_BYTES + 1)
        except FileNotFoundError:
            return RELEASED, {}
        except OSError:
            return None
        try:
            owner = READ.json_object(
                json_reader.loads(content.decode("utf-8-sig")) if len(content) <= OWNER_MAXIMUM_BYTES else None,
                "lock owner",
            )
            token = READ.string(owner.get("token"), "lock owner.token", empty=True)
        except CONTENT_ERRORS:  # undecodable, not JSON, too large or deep, or not an owner record
            token, owner = "", {}
        if token:
            return LockIdentity(token=token), owner
        return LockIdentity(unowned=(status.st_dev, status.st_ino, status.st_mtime_ns), torn=True), {}

    def _stale(self, identity: LockIdentity, owner: dict[str, Any]) -> str | None:
        """Why the inspected lock is stale, or None while it may still be held."""
        if identity.unowned is not None:
            age = time.time() - identity.unowned[2] / 1e9
            if age <= self.owner_grace_seconds:
                return None
            if identity.torn:
                return f"its owner file has not been a valid owner record for {int(age)} seconds"
            return f"it has had no owner file for {int(age)} seconds"
        try:
            pid = read_pid(owner.get("pid"), "lock owner.pid", READ)
        except FieldError:
            return None
        try:
            recorded_start = READ.optional(READ.integer, owner.get("start_time"), "lock owner.start_time")
        except FieldError:
            recorded_start = None
        status = self.probe(pid)
        if same_process(status, recorded_start) is not False:
            return None
        return f"PID {pid} is not running" if not status.alive else f"PID {pid} now names another process"

    def _reclaim_stale(self) -> bool:
        """Whether the lock may be free now: released while it was inspected, or stale and moved aside and deleted
        with a warning. False while the lock may still be held.

        Only the holder of the file lock reclaims, so no other reclaim of this version races it. A holder from before
        the file lock takes the directory without it, so the check that what was moved aside is the lock judged stale
        still comes after the move, and a lock such a holder took in between is moved back, only by a rename that
        refuses an existing folder (`refusing_rename.rename_or_refuse`): such a holder may make the directory again
        after the move aside, which a rename replacing its empty folder would let two writers hold. When the directory
        is there again, or macOS or Linux cannot make that rename here, nothing is moved back, and the PersistenceError
        names the lock left aside and when to delete it.
        """
        inspected = self._inspect(self.directory)
        if inspected is None:
            return False
        identity, owner = inspected
        if identity == RELEASED:
            return True
        reason = self._stale(identity, owner)
        if reason is None:
            return False
        stale = self.directory.with_name(f"{self.directory.name}.stale.{secrets.token_hex(8)}")
        try:
            self.directory.rename(stale)
        except OSError:
            return False  # removed or reclaimed meanwhile; the next attempt looks again
        moved = self._inspect(stale)
        if moved is None or moved[0] != identity:
            try:
                refusing_rename.rename_or_refuse(stale, self.directory)
            except OSError as exc:
                raise PersistenceError(
                    f"A lock taken during a stale-lock reclaim was moved to {stale} and could not be moved back to "
                    f"{self.directory}: {exc}; delete it once {self._unused}"
                ) from exc
            return False
        print(f"WARNING: Reclaimed the stale lock {self.directory}: {reason}.", file=sys.stderr)
        shutil.rmtree(stale, ignore_errors=True)
        return True

    @override
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if not self._held:
            return
        self._held = False
        handle, self._handle = self._handle, None
        try:
            self._remove_directory()
        finally:
            if handle is not None:
                file_lock.release(handle, self.file_lock_path)

    def _remove_directory(self) -> None:
        try:
            owner = READ.json_object(read_json(self.owner_path, maximum_bytes=OWNER_MAXIMUM_BYTES), "lock owner")
        except FieldError as exc:
            raise PersistenceError(f"Lock ownership changed before release: {self.directory}") from exc
        if owner.get("token") != self.token or owner.get("pid") != os.getpid():
            raise PersistenceError(f"Lock ownership changed before release: {self.directory}")
        try:
            self.owner_path.unlink()
            self.directory.rmdir()
        except OSError as exc:
            # The holder's work is committed, so the lock is stale once this process exits, or once the grace period
            # passes when only its owner file went.
            print(
                f"WARNING: Could not remove the lock {self.directory}: {exc.strerror or exc}. A later review "
                "reclaims it once this process has exited.",
                file=sys.stderr,
            )
