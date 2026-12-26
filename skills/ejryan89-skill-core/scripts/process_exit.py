"""The one reader of how a process ended, for every message that gives its exit code.

Python reports a process a signal ended as the negated signal number, on every platform but Windows. Windows reports a
process an exception or another process ended by an NTSTATUS, whose severity bits put it at 0x80000000 or above, read
unsigned as Python reads every exit code there. Neither form is one the other platform gives, so both are read from
the code alone, on every platform.

A message says "status", never "ended by": a Windows program may choose a code in that range itself, as the .NET host
exits with 0x80008081 for an argument it does not know. Its documentation lists that code in hexadecimal too.

A shell or a tool that reports its child's signal as an exit of its own, as Bash's 137 does, gives a number like any
other, as does a Windows process ended with a small code, so each is stated as the number alone.
"""

from __future__ import annotations

import signal

TERMINATION_STATUS_FLOOR = 0x80000000


def termination_status(returncode: int) -> str | None:
    """The status beside an exit code that a signal or a Windows status gives: the signal's name, or its number when
    Python has no name for it, or the status in hexadecimal; None for a program's own exit code."""
    if returncode < 0:
        try:
            return signal.Signals(-returncode).name
        except ValueError:
            return f"signal {-returncode}"
    return f"0x{returncode:08X}" if returncode >= TERMINATION_STATUS_FLOOR else None


def stated_exit(returncode: int) -> str:
    """An exit code as a message gives it: the number, with its termination status in parentheses when it has one, as
    `-15 (status SIGTERM)`."""
    status = termination_status(returncode)
    return f"{returncode} (status {status})" if status else f"{returncode}"
