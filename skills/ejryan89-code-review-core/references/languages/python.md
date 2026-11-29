# Python

These add to your protocol for the Python files in your scope; they change nothing else it says. Each is a place a defect hides in Python, with the evidence a finding needs. Report one only with that evidence.

- **Exceptions.** A bare `except:` or `except Exception:` that swallows, logs, or turns an error into a default value reads a failure as success. Name the error that reaches it and what the caller then does with the wrong result. An exception raised inside `finally`, or a `return` there, hides the one in flight.
- **Mutable defaults and shared state.** A list, dict, or set as a default argument, or a class attribute used as per-instance state, is shared across calls or instances. Name the second call or instance that sees the first one's change.
- **Resources.** A file, socket, process, lock, or temporary directory opened outside a `with` block, or whose close a raised exception skips, leaks on that path. Name the exception and where it comes from.
- **Processes.** A command built as one string with `shell=True`, or from untrusted text, runs what that text says. A `subprocess` call with no timeout can wait forever, and one whose exit status is never checked reads a failure as success. Name the input or the status.
- **Paths and encodings.** A path joined from untrusted text can leave its folder (`..`, an absolute path, a link). Text read or written with no `encoding` takes the platform's default, which differs between operating systems. Name the input or the platform where the result differs.
- **Comparisons.** `is` used for value equality, a truthiness test on a value that may be `0` or empty, and float equality give wrong answers for those values. Name the value.
- **Typing claims.** A type hint is not checked at run time. A finding that a value has the wrong type names where that value comes from, not only the hint.
