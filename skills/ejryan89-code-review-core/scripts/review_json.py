"""The pipeline's one parse of JSON text, and the family of errors it raises on content.

It imports nothing beyond json_reader and json_writer, so a module the reviewer guard loads on every tool call, such as
snapshot_manifest, parses a file without loading review_io's process and lock machinery; review_io's readers parse
with it too.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import json_reader
import json_writer

# What json_reader raises on content it refuses: ValueError covers its decode error, a decoding fault, an integer past
# its digit limit, and nesting past its depth limit, which it refuses rather than letting the parser's RecursionError
# escape. A reader of a file it did not just write catches all of them around the parse alone, since most of this
# package's own errors are ValueErrors too; a parser that recurses per level, such as tomllib, adds RecursionError.
CONTENT_ERRORS = (ValueError,)
# A JSON escape of a UTF-16 surrogate, paired or not.
SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")


def parse_json(text: str) -> Any:
    """The value JSON text holds, once it can be written back as UTF-8. json accepts an escaped lone surrogate, which
    no UTF-8 file can hold, so a value holding one would otherwise fail only when a later step writes it. Raises one
    of CONTENT_ERRORS."""
    value = json_reader.loads(text)
    if SURROGATE_ESCAPE.search(text):  # only an escape spells a surrogate, so text without one needs no second pass
        json_writer.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def content_reason(error: BaseException) -> str:
    """Why one of CONTENT_ERRORS refused a file's content, in words that quote none of it. json_reader's refusal of a
    repeated key quotes the key, and a reviewer or a model writes the results the pipeline reads, steered by the pull
    request under review, so the key is left out; each other refusal names a position, a byte, or a constant, never
    the content's text, and is given as it is."""
    if isinstance(error, json_reader.JsonRefused) and error.repeated_key is not None:
        return "the JSON repeats a key in one object"
    return str(error)
