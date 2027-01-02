"""Keep a record of what each hand-written reader RECORDED names returns on its forms, so that a change to a reader
fails validation until every output it moved is written again and explained.

Usage:
  python tools/reader_outputs.py           report each missing, stale, or extra record, each on a STALE <problem> line
  python tools/reader_outputs.py --write   write each record that differs again and remove the extra ones, printing a
                                           MOVED <summary> line for each record it changed, then report each record
                                           still not current on a STALE <problem> line

Exit status:
  0  every record is current, with or without --write
  1  a STALE line for a missing, stale, or extra record
  2  a usage error, or a FAILED <reason> line when a reader raises outside its contract, a forms file cannot be read
     or names no recorded reader, a record would pass RECORD_CAP, or a record cannot be read or written, which ends
     by naming each record --write had already changed

The malformed-input harness under tests/malformed_input/ holds each reader to its refusals on malformed input; nothing
there holds what a reader returns on good input, so a fix tested on its own case can move what the reader returns on
forms it was not about. A record holds the reader's output on each of its forms, one `== <form>` section each, at
tests/fixtures/reader-outputs/<module>.<function>.txt, and the stale check fails while a record differs from what the
reader returns now, naming the reader and the forms whose output moved, as the MOVED and STALE lines below say. A pull
request that moves a record says why each move is right, on a line `pull_request_body.py` requires for each record it
changes.

A reader's forms are its own, never read from the repository's other files, so an edit to a file no reader is about
moves no record: a bounded grid of the reader's constructs, which this module builds, and the reproductions of the
reader's past defects, kept in tests/fixtures/reader-outputs/forms/<module>.<function>.json as each form's name,
starting with its issue (`#<issue> <what it is>`), mapped to its lines, or to its text as one string where its line ends
or an unended last line decide what the reader returns. A fix to a reader appends its reproduction there. A record is
printable ASCII with each value as JSON writes it, and a refusal is recorded by its type, with the message only where
the message is the repository's own: a parser's own error text differs between Python versions. Each MOVED and STALE
line names the moved forms, a past defect's reproduction first, up to NAMED_MOVES of them, and how many lines the record
adds and removes.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import ast
import contextlib
import difflib
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))
sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import atomic_file
import audit_ai_config
import catalogue_tests
import file_presence
import frontmatter
import json_reader
import json_writer
import python_reader
import remote_url
import review_shared_paths
from text_lines import text_lines

from tools.checkout import checkout_root
from tools.stale_lines import already_changed, report

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "unlink": "removes a record no reader writes any more, after refuse_linked_folders refuses a link on the way to it",
}
RECORDS = Path("tests") / "fixtures" / "reader-outputs"
FORMS = RECORDS / "forms"
RECORD_SUFFIX = ".txt"
FORMS_SUFFIX = ".json"
WRITE_HINT = "run python tools/reader_outputs.py --write and say in the pull request why each move is right"
# The most bytes a record may hold: a reader whose forms pass it narrows its grid.
RECORD_CAP = 256 * 1024
HEADER = "# What {name} returns on each of its forms. Written by python tools/reader_outputs.py --write."
FORM_MARK = "== "
# The most moved forms a STALE line names before it says how many more moved.
NAMED_MOVES = 10
# A reproduction's name: the issue whose reproduction it is, then what it is.
REPRODUCTION_NAME = re.compile(r"#[1-9][0-9]* \S.*")
PRINTABLE = re.compile(r"[ -~]*")


class OutputError(RuntimeError):
    """A record that cannot be built, read, or written; never a stale record."""


@dataclass(frozen=True)
class Recorded:
    """One reader: its name as module.function, the grid of forms this module builds for it, and its output on one
    form's text as the record's lines. The output catches the refusals the reader's contract names and records them;
    anything else it raises is a FAILED line, never an output.

    `sources` are the repository files whose code decides what the reader returns, each from the top of the
    repository: first the file that defines it, then each module it imports whose names its reading reaches, declared
    here by hand. This repository's reviewer routes a change to any of them to a role held to reading each changed one,
    so a port into a new module adds that module here; a test holds the list to the reader's imports."""

    name: str
    grid: Callable[[], dict[str, str]]
    output: Callable[[str], list[str]]
    sources: tuple[str, ...] = ()


def as_json(value: object) -> str:
    return json_writer.dumps(value)


def refused(error: Exception, own: bool = True) -> str:
    """A refusal's line: its type, and its message when the message is the repository's own."""
    return f"REFUSED {type(error).__name__}: {as_json(str(error))}" if own else f"REFUSED {type(error).__name__}"


# python_reader.parse: each construct that nests one level per link or per level, at lengths around the reader's and
# the parser's limits.
PYTHON_LENGTHS = (50, 99, 150, 199, 250)
PYTHON_CONSTRUCTS: dict[str, Callable[[int], str]] = {
    "+ chain": lambda n: "x = " + " + ".join(["1"] * n) + "\n",
    "elif chain": lambda n: "if x:\n    pass\n" + "elif x:\n    pass\n" * (n - 1),
    "and chain": lambda n: "x = " + " and ".join(["a"] * n) + "\n",
    "comparison chain": lambda n: "x = " + " < ".join(["a"] * n) + "\n",
    "conditional chain": lambda n: "x = " + " if c else ".join(["1"] * n) + "\n",
    "attribute chain": lambda n: "x = a" + ".b" * n + "\n",
    "call chain": lambda n: "x = f" + "()" * n + "\n",
    "subscript chain": lambda n: "x = a" + "[0]" * n + "\n",
    "unary chain": lambda n: "x = " + "-" * n + "1\n",
    "nested lists": lambda n: "x = " + "[" * n + "]" * n + "\n",
    "nested calls": lambda n: "x = " + "f(" * n + ")" * n + "\n",
    "nested lambdas": lambda n: "x = " + "lambda: " * n + "1\n",
    "nested blocks": lambda n: "".join("    " * level + "if x:\n" for level in range(n)) + "    " * n + "pass\n",
}


def python_grid() -> dict[str, str]:
    return {f"{name} of {n}": build(n) for name, build in PYTHON_CONSTRUCTS.items() for n in PYTHON_LENGTHS}


def python_refused(error: python_reader.PythonRefused) -> str:
    """A refusal with its message where python_reader words it, a source it reads past the parser's limits or its
    own; one that names a line is the parser's own error, whose text differs between Python versions, so it is
    recorded by its type alone."""
    return refused(error, own=error.line is None)


def python_output(text: str) -> list[str]:
    """The kinds of the module's top-level statements, or its refusal."""
    try:
        tree = python_reader.parse(text)
    except python_reader.PythonRefused as error:
        return [python_refused(error)]
    return ["parsed: " + " ".join(type(node).__name__ for node in tree.body)]


# catalogue_tests.refusal: a class pytest may collect, by its name, base, __test__ binding, and constructor, beside the
# suite's own plain and TestCase bases.
CATALOGUE_PREAMBLE = (
    "import unittest\n\n\nclass PlainBase:\n    pass\n\n\nclass CaseBase(unittest.TestCase):\n    pass\n\n\n"
)
CATALOGUE_NAMES = ("TestThing", "Helper")
CATALOGUE_BASES = {
    "no base": "",
    "unittest.TestCase": "(unittest.TestCase)",
    "a plain base": "(PlainBase)",
    "a TestCase base": "(CaseBase)",
}
CATALOGUE_FLAGS = {
    "no __test__": "",
    "__test__ = True": "    __test__ = True\n",
    "__test__ = False": "    __test__ = False\n",
    "__test__: bool = True": "    __test__: bool = True\n",
    "__test__ = 1": "    __test__ = 1\n",
}
CATALOGUE_CONSTRUCTORS = {"no constructor": "", "__init__": "    def __init__(self):\n        pass\n"}


# A class of one name defined twice, each with a method the other lacks: Python binds the name to the later one.
CATALOGUE_REDEFINED = (
    "import unittest\n\n\nclass Twice(unittest.TestCase):\n    def test_earlier(self):\n        pass\n\n\n"
    "class Twice:\n    def test_later(self):\n        pass\n"
)


def catalogue_grid() -> dict[str, str]:
    return {
        "a class defined twice": CATALOGUE_REDEFINED,
        **{
            f"{name}, {base}, {flag}, {constructor}": (
                f"{CATALOGUE_PREAMBLE}class {name}{base_text}:\n{flag_text}{constructor_text}"
                "    def test_one(self):\n        pass\n\n\ndef test_top():\n    pass\n"
            )
            for name in CATALOGUE_NAMES
            for base, base_text in CATALOGUE_BASES.items()
            for flag, flag_text in CATALOGUE_FLAGS.items()
            for constructor, constructor_text in CATALOGUE_CONSTRUCTORS.items()
        },
    }


def catalogue_queries(tree: ast.Module) -> list[str]:
    """Each top-level function's name, and each method's of a top-level class as `Class.method`, with a test name the
    module defines nowhere."""
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef):
            names.extend(
                f"{node.name}.{child.name}"
                for child in node.body
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
            )
    return [*names, "test_missing"]


def catalogue_output(text: str) -> list[str]:
    """Each name the module defines, with whether a reference to it names a test pytest collects."""
    try:
        tree = python_reader.parse(text)
    except python_reader.PythonRefused as error:
        return [python_refused(error)]
    lines = []
    for name in catalogue_queries(tree):
        reason = catalogue_tests.refusal(tree, name)
        shown = "collected" if reason is None else as_json(reason)
        lines.append(f"{name}: {shown}")
    return lines


# frontmatter.parse: each blank YAML or str.strip reads, at each place a line's blanks decide how it is read, and each
# form of value.
FRONTMATTER_BLANKS = {
    "space": " ",
    "tab": "\t",
    "U+00A0": "\u00a0",
    "U+3000": "\u3000",
    "U+2028": "\u2028",
    "U+0085": "\u0085",
    "CR": "\r",
    "form feed": "\f",
}
FRONTMATTER_PLACES = {
    "before a key": "{b}name: x",
    "after a key's colon": "name:{b}x",
    "before a comment": "name: x{b}# note",
    "before a value's dash": "name: {b}- x",
    "leading a continued line": "description: a\n{b}b",
    "after a continued line's indentation": "description: a\n  {b}b",
    "leading a sequence item": "tags:\n{b}- a",
    "after a sequence item's indentation": "tags:\n  {b}- a",
    "indenting a block scalar's line": "description: |\n{b}line",
    "alone on a line inside a value": "description: a\n{b}\n  b",
}
FRONTMATTER_VALUES = {
    "plain": "name: plain value",
    "double-quoted with an escape": 'name: "a \\"b\\""',
    "single-quoted with a quote": "name: 'it''s'",
    "plain over two lines": "name: a\n  b",
    "flow sequence": "tags: [a, \"b c\", 'd']",
    "block sequence": "tags:\n  - a\n  - b",
    "literal block": "text: |\n  a\n  b\n",
    "folded block, stripped": "text: >-\n  a\n  b\n",
    "literal block, kept": "text: |+\n  a\n\n",
    "nested mapping": "hooks:\n  pre: x",
    "flow mapping": "name: {a: b}",
    "anchor": "name: &a x",
    "alias": "name: *a",
    "tag": "name: !tag x",
    "a colon and a space": "name: a: b",
    "an indicator first": "name: - a",
    "user only": "disable-model-invocation: TRUE",
    "a repeated key": "name: a\nname: b",
}


def frontmatter_grid() -> dict[str, str]:
    forms = {
        f"{blank} {place}": f"---\n{line.replace('{b}', character)}\n---\nbody\n"
        for blank, character in FRONTMATTER_BLANKS.items()
        for place, line in FRONTMATTER_PLACES.items()
    }
    forms.update(
        {
            f"{blank} ending the opening delimiter": f"---{character}\nname: x\n---\n"
            for blank, character in FRONTMATTER_BLANKS.items()
        }
    )
    forms.update({f"value: {name}": f"---\n{line}\n---\nbody\n" for name, line in FRONTMATTER_VALUES.items()})
    # A lone CR ending a delimiter, which Codex reads as no break, so it finds no frontmatter; the CR forms above each
    # come before an LF, a CRLF.
    forms.update(
        {
            "a lone CR ending the opening delimiter": "---\rname: x\n---\nbody\n",
            "a lone CR ending the closing delimiter": "---\nname: x\n---\rbody\n",
        }
    )
    return forms


def frontmatter_output(text: str) -> list[str]:
    """Each key with the value it reads as, or the refusal of the frontmatter or of the key's value."""
    try:
        found = frontmatter.parse(text)
    except frontmatter.FrontmatterError as error:
        return [refused(error)]
    lines = []
    # Frontmatter lists its keys but is no mapping to iterate.
    keys = found.keys()
    for key in keys:
        try:
            lines.append(f"{as_json(key)}: {as_json(found.value(key))}")
        except frontmatter.FrontmatterError as error:
            lines.append(f"{as_json(key)}: {refused(error)}")
    return lines or ["no keys"]


# audit_ai_config.read_claude_imports: a lone tag after each kind of heading or break, a raw-text name or another, and
# the line after it, where Claude Code's lexer starts an HTML block only for some.
CLAUDE_IMPORT_HEADINGS = {
    "an ATX heading": "# Title",
    "a --- line": "---",
    "a *** break": "***",
    "a ___ break": "___",
    "a setext heading underlined with =": "Title\n===",
    "a setext heading underlined with -": "Title\n---",
    "a level-2 ATX heading": "## T",
}
CLAUDE_IMPORT_TAGS = ("</pre>", "</script>", "</style>", "</textarea>", "<pre>", "</PRE>", "</prefix>", "</span>")
CLAUDE_IMPORT_BODIES = (">@x.md", "@x.md", "> see @x.md", "- @x.md")


def claude_imports_grid() -> dict[str, str]:
    return {
        f"after {heading}, {tag} then {body}": f"{line}\n{tag}\n{body}\n"
        for heading, line in CLAUDE_IMPORT_HEADINGS.items()
        for tag in CLAUDE_IMPORT_TAGS
        for body in CLAUDE_IMPORT_BODIES
    }


def claude_imports_lines(imports: audit_ai_config.ClaudeImports) -> list[str]:
    """Each list of a reading that names a path, as `<list>: <paths>`."""
    lists = asdict(imports)
    return [f"{name}: {as_json(paths)}" for name, paths in lists.items() if paths]


def claude_imports_output(text: str) -> list[str]:
    """Each list of the paths read_claude_imports names."""
    return claude_imports_lines(audit_ai_config.read_claude_imports(text)) or ["no imports"]


# remote_url.redacted: each scheme a remote is reached by, and the scp-like form, with each userinfo, raw characters
# inside a password included, before each kind of host and tail; then the paths and authority-less URLs it leaves as
# they are, or loses text of.
URL_SCHEMES = (
    "https://",
    "https:///",
    "http://",
    "ssh://",
    "git+ssh://",
    "ftps://",
    "file://",
    "persistent-https::https://",
)
URL_USERINFO = {
    "no userinfo": "",
    "a user": "user@",
    "a token alone": "TOKEN@",
    "a user and a token": "user:TOKEN@",
    "a raw @ in the token": "user:TO@KEN@",
    "a raw / in the token": "user:TO/KEN@",
    "a raw ? in the token": "user:TO?KEN@",
    "a raw # in the token": "user:TO#KEN@",
    "a line break in the token": "user:TO\nKEN@",
}
URL_TAILS = (
    "host/o/r",
    "host:22/o/r.git",
    "host",
    "host/o/r?t=TOKEN",
    "host/o/r#TOKEN",
    "host/o/r?a=TOKEN#TOKEN",
    "host/o/r?a=x@y&t=TOKEN",
)
URL_PATHS = (
    "/srv/a@b/repo",
    "/srv/repo?x#y",
    "file:///srv/repo",
    "file:///srv/a@b/repo",
    "C:\\a@b\\repo",
    "./a@b/repo",
    "../repo",
)


def remote_url_grid() -> dict[str, str]:
    forms = {
        f"{scheme} with {name} before {tail}": f"{scheme}{userinfo}{tail}"
        for scheme in URL_SCHEMES
        for name, userinfo in URL_USERINFO.items()
        for tail in URL_TAILS
    }
    forms.update(
        {
            f"scp-like with {name} before {tail}": f"{userinfo}{tail}"
            for name, userinfo in URL_USERINFO.items()
            for tail in ("host:o/r.git", "host:o/r?TOKEN")
        }
    )
    forms.update({f"the path {as_json(path)}": path for path in URL_PATHS})
    return forms


def remote_url_output(text: str) -> list[str]:
    """The URL as redacted prints it, and whether any part of the planted token survives."""
    shown = remote_url.redacted(text)
    return [as_json(shown)] + (["the token stays"] if "TOKEN" in shown or "KEN" in shown else [])


# review_shared_paths.function_name: the plain declarations of each language, whose names must stay, then types,
# statements, and prose, one header to a line under the kind its `==` line names. Those last declare no function and
# name none, apart from two whose text a declaration could also have: `const total = (`, which may open an arrow
# function's parameters, and the prose that gives `true`.
SHARED_PATH_HEADERS = r"""
== C
static int cancel_order(int id)
cancel_order(int id)
unsigned long long cancel_order (int id)
const char *cancel_order(void)
struct order *cancel_order(int id)
struct order cancel_order(int id)
enum state cancel_order(int id)
static inline __attribute__((always_inline)) int cancel_order(int id)
extern ORDER_API int cancel_order(int id)
void cancel_order(void (*done)(int))
== C++
void Gate::CancelOrder(int id) const {
CancelOrder::CancelOrder(int id) : id_(id) {
CancelOrder::~CancelOrder() {
void Gate<T>::CancelOrder(int id) {
template <typename T> void CancelOrder(T id)
auto CancelOrder(int id) -> int {
constexpr int CancelOrder(int id) noexcept {
[[nodiscard]] int CancelOrder(int id) {
std::vector<int> CancelOrder(const Gate& gate) {
typename T::type CancelOrder(T id)
typename Gate<T>::type Gate<T>::CancelOrder(int id) {
extern "C" int CancelOrder(int id) {
virtual void CancelOrder(int id) = 0;
Gate&& CancelOrder(Gate&& gate) {
A CancelOrder(int id) {
== C#
public bool CancelOrder(Order order)
protected internal virtual async Task<Order?> CancelOrder(int id)
public CancelOrder(IClock clock) : base(clock)
~CancelOrder()
void IGate.CancelOrder(int id)
public static T[] CancelOrder<T>(this T[] orders)
public int? CancelOrder(int id) => 1;
[HttpGet("{id}")] public IActionResult CancelOrder(int id)
public partial void CancelOrder(int id);
public static extern int CancelOrder(int id);
unsafe int* CancelOrder(int id)
public ref readonly int CancelOrder(int id)
public Type CancelOrder(string name)
public A CancelOrder(int id)
global::Shop.Order CancelOrder(int id)
(int Id, string Name) CancelOrder(int id);
public (int Id, string Name) CancelOrder(int id)
public override string CancelOrder() => "x";
== Java
public static void CancelOrder(String[] args) {
public <T extends Comparable<T>> T CancelOrder(List<? extends T> all) {
@Override public String CancelOrder() {
protected abstract void CancelOrder();
public CancelOrder(Clock clock) {
public List<Order> CancelOrder(int id) throws IOException {
default void CancelOrder(int id) {
public synchronized Function CancelOrder(int id) {
public static Function<A, B> CancelOrder(int id) {
== Go
func CancelOrder(id int) error {
func (s *Server) CancelOrder(id int) error {
func (Server) CancelOrder(id int) error {
func CancelOrder[K comparable, V any](m map[K]V) {
func (s *Store[K, V]) CancelOrder(id K) (V, error) {
func CancelOrder() func(int) int {
== Rust
fn cancel_order(id: u32) {
pub async fn cancel_order<'a>(id: &'a str) -> u32 {
pub const unsafe extern "C" fn cancel_order(id: u32) {
fn cancel_order<const N: usize>(ids: [u32; N]) {
pub(in crate::gate) fn cancel_order(id: u32) {
#[test] fn cancel_order() {
fn cancel_order<F: Fn(u32) -> u32>(call: F) {
== JavaScript
function cancelOrder(order) {
async function* cancelOrder(order) {
export default async function cancelOrder(order) {
cancelOrder(order) {
async cancelOrder(order) {
static async *cancelOrder(order) {
get cancelOrder() {
set cancelOrder(order) {
#cancelOrder(order) {
const cancelOrder = (order) => {
export const cancelOrder = async ({ id }) => {
const cancelOrder = order => {
const cancelOrder = async order => {
const cancelOrder = function (order) {
const cancelOrder = async function (order) {
const cancelOrder = function* (order) {
const cancelOrder = function cancel(order) {
exports.cancelOrder = async (order) => {
exports.cancelOrder = function (order) {
module.exports = function cancelOrder(order) {
Gate.prototype.cancelOrder = function (order) {
cancelOrder = (order) => {
static cancelOrder = async order => {
#cancelOrder = (order) => {
cancelOrder: function (order) {
cancelOrder: async (order) => {
== TypeScript
export async function cancelOrder<T>(order: T): Promise<T> {
private async cancelOrder<T>(order: T): Promise<T> {
abstract cancelOrder(order: Order): void;
public get cancelOrder(): string {
cancelOrder?(order: Order): void;
const cancelOrder = <T,>(order: T): T => order;
export const cancelOrder: Handler = async (order) => {
const cancelOrder = (order: Order): order is Open => true;
const cancelOrder: (order: Order) => void = (order) => {
private readonly cancelOrder: Handler<Order, void> = async (order) => {
const cancelOrder = function <T>(order: T) {
== Python
def cancel_order(order: Order) -> bool:
async def cancel_order(*orders, **options):
def cancel_order[T: (int, str)](order: T) -> T:
def cancel_order(
== PowerShell
function Cancel-Order {
function Cancel-Order([int] $Id) {
Function Cancel-Order
function script:Cancel-Order {
[void] CancelOrder([int] $Id) {
hidden static [string] CancelOrder([int] $Id) {
== SQL
CREATE PROCEDURE [dbo].[CancelOrder]
CREATE OR ALTER PROCEDURE dbo.CancelOrder @id int,
ALTER FUNCTION dbo.CancelOrder(@id int)
create or replace function shop.CancelOrder(id int) returns int as $$
CREATE TRIGGER dbo.CancelOrder ON dbo.Orders
CREATE PROC CancelOrder -- cancels an order
== Swift
func cancelOrder(_ id: Int) -> Bool {
public static func cancelOrder<T: Order>(_ order: T) async throws {
@objc func cancelOrder(id: Int) {
@available(iOS 17, *) private func cancelOrder(id: Int) {
mutating func cancelOrder(id: Int) {
override class func cancelOrder(id: Int) {
== Kotlin
fun cancelOrder(id: Int): Boolean {
private suspend fun cancelOrder(id: Int) {
inline fun <reified T> cancelOrder(order: T) {
fun Order.cancelOrder(id: Int) {
fun <T> List<T>.cancelOrder(id: Int) {
@Composable fun cancelOrder(id: Int) {
@Throws(IOException::class) fun cancelOrder(id: Int) {
== Visual Basic
Public Function CancelOrder(id As Integer) As Boolean
Public Overrides Async Function CancelOrder(Of T)(order As T) As Task
Private Shared Sub CancelOrder(id As Integer)
== Ruby
def cancel_order(order)
def self.cancel_order(order)
== Scala
def cancelOrder[A <: Order](order: A): Boolean = {
override protected def cancelOrder(id: Int): Unit = {
== PHP
public static function cancelOrder(int $id): bool {
function &cancelOrder($id) {
== shell
cancel_order() {
function cancel_order {
function cancel-order() {
== MATLAB
function done = cancelOrder(id)
function [done, left] = cancelOrder(id)
function cancelOrder(id)
== a type
class Gate(Base):
public class Gate(IClock clock) : Base(clock)
public sealed record Gate(string Name)
public readonly record struct Gate(int X);
pub struct Gate(u32);
struct Gate { int (*run)(int); };
enum class Gate(val id: Int) {
data class Gate(val id: Int)
case class Gate(id: Int) extends Base(id)
object Gate : Base() {
type Gate struct {
type Gate interface{ Open() bool }
export class Gate extends mixin(Base) {
export type Gate = (id: number) => void;
interface Gate { open(id: number): void }
extension Gate where Item == (Int, Int) {
using Gate = void (*)(int);
typedef void (*gate_t)(int);
export template <class T> requires (sizeof(T) > 4) and (sizeof(T) < 9) struct Gate {
export template <class T> requires not (sizeof(T) > 4) struct Gate {
Public Class Gate(Of T)
@interface Gate (Private)
public delegate void Gate(object sender);
== a statement
if (order.IsOpen)
for index in range(10):
with open(path) as source:
return total(items)
console.log(total)
const total = sum(items);
const total = (a + b) / 2;
const total = (a || b).filter((item) => item);
const total = (() => {
const total = items.map(item => {
module.exports = (order) => {
module.exports = function $(selector) {
module.exports = function cancel$order(order) {
export default async (order) => {
handlers[key] = (event) => {
TOTALS = (
from orders import (
import (
static int (*handler)(void);
public static Gate operator +(Gate a, Gate b)
== a SQL statement
CREATE TABLE dbo.Orders (
CREATE INDEX ix_orders ON dbo.Orders (Id)
CREATE TYPE dbo.Ids AS TABLE (Id int)
INSERT INTO dbo.Orders (Id, Name)
SELECT COUNT(*) FROM dbo.Orders
WHERE Region IN (1, 2)
== prose
Run the tests (see below) before a push
This function returns true (see below)
A gate (see below) opens
"""


def shared_path_grid() -> dict[str, str]:
    """Each header whole, and cut just inside its first parenthesis where something follows that."""
    forms: dict[str, str] = {}
    kind = ""
    for line in SHARED_PATH_HEADERS.strip().split("\n"):
        if line.startswith(FORM_MARK):
            kind = line.removeprefix(FORM_MARK)
            continue
        forms[f"{kind}: {line}"] = line
        opened = line.find("(") + 1
        if 0 < opened < len(line):
            forms[f"{kind}, cut: {line[:opened]}"] = line[:opened]
    return forms


def shared_path_output(text: str) -> list[str]:
    """The function the header names, or that it names none."""
    name = review_shared_paths.function_name(text)
    return [as_json(name) if name is not None else "no name"]


# review_shared_paths.hunks: what stands between a hunk's header and the lines it adds, each form under its `==` line:
# the file's path, then its hunks. The functions are told apart by name, so a line credited to another moves the record.
SHARED_PATH_HUNKS = r"""
== a guard deep in a function
orders.py
@@ -10,2 +10,4 @@ def first(order):
     step(order)
+    if late:
+        return
     last(order)
== a guard after an indented call
orders.py
@@ -10,2 +10,4 @@ def first(order):
     cancel(order)
+    if late:
+        return
     last(order)
== the end of one function and the top of the next
orders.py
@@ -10,3 +10,7 @@ def first(order):
     last(order)
+    if late:
+        return
 def second(order):
+    if late:
+        return
     step(order)
== a function between two others
orders.py
@@ -10,3 +10,6 @@ def first(order):
     last(order)
+def third(order):
+    if late:
+        return
 def second(order):
     step(order)
== a class after a function
orders.py
@@ -10,1 +10,4 @@ def first(order):
     last(order)
+class Gate:
+    def open(self, order):
+        return late
== a constant after a function
orders.py
@@ -10,1 +10,2 @@ def first(order):
     last(order)
+LIMIT = 3 if late else 9
== a declaration rewritten
orders.py
@@ -10,3 +10,5 @@ def first(order):
     last(order)
-def second(order):
+def second(order, late=False):
+    if late:
+        return
     step(order)
== a function moved
orders.py
@@ -1,2 +1,5 @@
+def second(order):
+    if late:
+        return
 def first(order):
     step(order)
@@ -20,3 +23,1 @@ def first(order):
     last(order)
-def second(order):
-    step(order)
== a function renamed, with a later hunk git names by its old name
orders.py
@@ -10,3 +10,3 @@ def first(order):
     last(order)
-def second(order):
+def second_order(order):
     step(order)
@@ -30,2 +30,4 @@ def second(order):
     step(order)
+    if late:
+        return
     last(order)
== a comment and a decorator above the next function
orders.py
@@ -10,3 +10,5 @@ def first(order):
     last(order)
+# Where it is late, or not.
+@given(late or not late)
 def second(order):
     step(order)
== a comment at the margin in a function, with a later hunk
orders.py
@@ -10,2 +10,5 @@ def first(order):
     step(order)
+# Only where it is late, or not.
+    if late:
+        return
     last(order)
@@ -30,2 +33,4 @@ def first(order):
     step(order)
+    if late:
+        return
     last(order)
== a block comment above the next function
orders.ts
@@ -10,3 +10,6 @@ function first(order) {
 }
+/**
+ * Whether it is late, or not.
+ */
 function second(order) {
     step(order);
== an attribute above the next function
orders.cs
@@ -10,3 +10,5 @@ void First(Order order)
 }
+[Obsolete(
+    "use it if late")]
 void Second(Order order)
 {
== a heredoc's text at the margin
deploy.sh
@@ -10,4 +10,5 @@ deploy() {
   cat <<EOF
 name: orders
 EOF
+  if late; then return; fi
   last
== a hunk inside a decorator the hunk before opens
orders.py
@@ -10,3 +10,4 @@ def first(order):
     last(order)
 @given(
     early,
+    due,
@@ -30,2 +31,3 @@ def first(order):
     late,
+    late or not late,
 )
== a preprocessor line in a function
orders.c
@@ -10,2 +10,6 @@ int first(int id)
     step(id);
+#if LATE
+    if (late)
+        return 1;
+#endif
     last(id);
== a macro defined in a function
orders.c
@@ -10,2 +10,5 @@ int first(int id)
     step(id);
+#  define LATE(x) \
+    ((x) ? 1 : 0)
+    if (LATE(id)) return 1;
     last(id);
== a SQL body at the margin
orders.sql
@@ -10,4 +10,7 @@ GO
 CREATE PROCEDURE dbo.CancelOrder @Region varchar(2)
 AS
 BEGIN
+-- The region is closed.
+IF @Region = 'EU'
+RETURN;
 SELECT 1;
== a SQL statement after a procedure's batch
orders.sql
@@ -10,3 +10,4 @@ CREATE PROCEDURE dbo.CancelOrder @Region varchar(2)
 SELECT 1;
 GO
+RETURN;
 SELECT 2;
== a SQL statement that alters a table after a procedure
orders.sql
@@ -10,3 +10,4 @@ CREATE PROCEDURE dbo.CancelOrder @Region varchar(2)
 SELECT 1;
 ALTER TABLE dbo.Orders ADD Late int;
+RETURN;
 SELECT 2;
== a SQL body between two marks, and a statement after it
orders.sql
@@ -10,6 +10,8 @@ SELECT 1;
 CREATE FUNCTION is_open(id int) RETURNS int AS
 $$
 BEGIN
+  IF id = 0 THEN RETURN 0; END IF;
   EXECUTE $q$ SELECT 1 $q$;
+  RETURN 1;
 END;
 $$ LANGUAGE plpgsql;
+DELETE FROM orders;
== temporary tables in a SQL procedure
orders.sql
@@ -10,5 +10,7 @@ GO
 CREATE PROCEDURE dbo.CancelOrder @Region varchar(2)
 AS
 CREATE TABLE #late (Id int);
+IF @Region = 'EU'
 DROP TABLE #late;
+RETURN;
 SELECT 1;
== two routines of an Oracle package
orders.pkb
@@ -10,5 +10,7 @@ PROCEDURE cancel (id NUMBER) IS
 BEGIN
+  IF id = 0 THEN RETURN; END IF;
 END cancel;
 PROCEDURE late (id NUMBER) IS
 BEGIN
+  IF id = 0 THEN RETURN; END IF;
 END late;
== a last line with no line end
orders.py
@@ -10,2 +10,4 @@ def first(order):
     step(order)
-    last(order)
\ No newline at end of file
+    if late:
+        return
+    last(order)
\ No newline at end of file
"""


def shared_path_hunk_grid() -> dict[str, str]:
    forms: dict[str, str] = {}
    for form in SHARED_PATH_HUNKS.removeprefix("\n").split(f"\n{FORM_MARK}"):
        name, _, text = form.removeprefix(FORM_MARK).partition("\n")
        forms[name] = f"{text.rstrip()}\n"
    return forms


def shared_path_hunk_output(text: str) -> list[str]:
    """Each candidate's function, header, and added lines in the file the form's first line names, or that there is
    none."""
    path, _, block = text.partition("\n")
    found = review_shared_paths.hunks(path, block)
    return [as_json([hunk.function, hunk.header, *hunk.added]) for hunk in found] or ["no candidate"]


AUDIT_AI_CONFIG_SCRIPTS = "skills/audit-ai-config/scripts/"
CODE_REVIEW_CORE_SCRIPTS = "skills/ejryan89-code-review-core/scripts/"
SKILL_CORE_SCRIPTS = "skills/ejryan89-skill-core/scripts/"
RECORDED: tuple[Recorded, ...] = (
    Recorded(
        "audit_ai_config.read_claude_imports",
        claude_imports_grid,
        claude_imports_output,
        (
            f"{AUDIT_AI_CONFIG_SCRIPTS}audit_ai_config.py",
            f"{SKILL_CORE_SCRIPTS}hidden_comments.py",
            f"{SKILL_CORE_SCRIPTS}markdown_sections.py",
        ),
    ),
    Recorded(
        "catalogue_tests.refusal",
        catalogue_grid,
        catalogue_output,
        (f"{SKILL_CORE_SCRIPTS}catalogue_tests.py", f"{SKILL_CORE_SCRIPTS}python_names.py"),
    ),
    Recorded(
        "frontmatter.parse",
        frontmatter_grid,
        frontmatter_output,
        (
            f"{SKILL_CORE_SCRIPTS}frontmatter.py",
            f"{SKILL_CORE_SCRIPTS}json_reader.py",
            f"{SKILL_CORE_SCRIPTS}text_lines.py",
        ),
    ),
    Recorded(
        "python_reader.parse",
        python_grid,
        python_output,
        (f"{SKILL_CORE_SCRIPTS}python_reader.py", f"{SKILL_CORE_SCRIPTS}nesting_depth.py"),
    ),
    Recorded("remote_url.redacted", remote_url_grid, remote_url_output, (f"{SKILL_CORE_SCRIPTS}remote_url.py",)),
    Recorded(
        "review_shared_paths.function_name",
        shared_path_grid,
        shared_path_output,
        (f"{CODE_REVIEW_CORE_SCRIPTS}review_shared_paths.py",),
    ),
    Recorded(
        "review_shared_paths.hunks",
        shared_path_hunk_grid,
        shared_path_hunk_output,
        (
            f"{CODE_REVIEW_CORE_SCRIPTS}review_shared_paths.py",
            f"{SKILL_CORE_SCRIPTS}diff_paths.py",
            f"{SKILL_CORE_SCRIPTS}whole_number.py",
        ),
    ),
)


def record_path(name: str) -> Path:
    return RECORDS / f"{name}{RECORD_SUFFIX}"


def forms_path(name: str) -> Path:
    return FORMS / f"{name}{FORMS_SUFFIX}"


def reproductions(root: Path, name: str) -> dict[str, str]:
    """The reader's reproductions from its forms file: each name and the form's lines, joined and ended by LF, or the
    form's text as written."""
    relative = forms_path(name).as_posix()
    try:
        value = json_reader.loads(file_presence.read_regular(root / forms_path(name)))
    except OSError as error:
        raise OutputError(f"cannot read {relative}: {error}") from error
    except (json_reader.JsonRefused, ValueError) as error:
        raise OutputError(f"{relative} is no JSON object: {error}") from error
    if not isinstance(value, dict):
        raise OutputError(f"{relative} is no JSON object of reproductions")
    forms: dict[str, str] = {}
    for form, lines in value.items():
        if not (REPRODUCTION_NAME.fullmatch(form) and PRINTABLE.fullmatch(form)):
            raise OutputError(
                f"{relative} names a form {as_json(form)}, not `#<issue> <what it is>` in printable ASCII"
            )
        if isinstance(lines, str):
            forms[form] = lines
        elif isinstance(lines, list) and all(isinstance(line, str) for line in lines):
            forms[form] = "".join(f"{line}\n" for line in lines)
        else:
            raise OutputError(f"{relative}'s form {as_json(form)} is neither a list of lines nor a text")
    return forms


def record_text(recorded: Recorded, forms: Mapping[str, str]) -> str:
    """The record of the reader's output on each form, in order."""
    lines = [HEADER.format(name=recorded.name)]
    for form, text in forms.items():
        lines.append(f"{FORM_MARK}{form}")
        # A reader's output names the refusals its contract names; anything else it raises is a failure of the
        # reader or the projection, never an output to pin.
        try:
            output = recorded.output(text)
        except Exception as error:
            raise OutputError(f"{recorded.name} raised {type(error).__name__} on {form}: {error}") from error
        bad = next((line for line in output if line.startswith(FORM_MARK) or not PRINTABLE.fullmatch(line)), None)
        if bad is not None:
            raise OutputError(f"{recorded.name}'s output on {form} holds {as_json(bad)}, not one printable ASCII line")
        lines.extend(output)
    text = "".join(f"{line}\n" for line in lines)
    if len(text) > RECORD_CAP:
        raise OutputError(f"{recorded.name}'s record passes {RECORD_CAP} bytes; narrow its grid")
    return text


def expected_records(root: Path, recorded: tuple[Recorded, ...]) -> dict[Path, str]:
    """Every record's text, by its path relative to the repository root; OutputError for a forms file that names no
    recorded reader."""
    names = {entry.name for entry in recorded}
    for path in _listed(root / FORMS, FORMS_SUFFIX):
        if path.name.removesuffix(FORMS_SUFFIX) not in names:
            raise OutputError(f"{(FORMS / path.name).as_posix()} holds the forms of no recorded reader")
    return {
        record_path(entry.name): record_text(entry, {**entry.grid(), **reproductions(root, entry.name)})
        for entry in recorded
    }


def _listed(folder: Path, suffix: str) -> list[Path]:
    """The files directly in a folder with the suffix, or none when there is no folder."""
    try:
        if not file_presence.is_directory(folder):
            return []
        return [
            path
            for path in file_presence.listed(folder)
            if path.name.endswith(suffix) and file_presence.is_present(path, other_is_absent=True)
        ]
    except OSError as error:
        raise OutputError(f"cannot read {folder}: {error}") from error


def sections(text: str) -> dict[str, list[str]]:
    """Each form's output lines in a record."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text_lines(text):
        if line.startswith(FORM_MARK):
            current = found.setdefault(line.removeprefix(FORM_MARK), [])
        elif current is not None:
            current.append(line)
    return found


def _recorded_text(root: Path, relative: Path) -> str | None:
    """A record's text, None when it is missing, and "" when it is not UTF-8, which every form then moves from."""
    try:
        if not file_presence.is_present(root / relative):
            return None
        return (root / relative).read_bytes().decode("utf-8")
    except UnicodeError:
        return ""
    except OSError as error:
        raise OutputError(f"cannot read {relative.as_posix()}: {error}") from error


def moves(name: str, old: str, new: str) -> str:
    """Which forms a record's change moves, and how many lines it adds and removes."""
    before, after = sections(old), sections(new)
    moved = [
        form
        for form in [*after, *(form for form in before if form not in after)]
        if before.get(form) != after.get(form)
    ]
    added = removed = 0
    for tag, first, last, start, end in difflib.SequenceMatcher(
        a=text_lines(old), b=text_lines(new), autojunk=False
    ).get_opcodes():
        if tag != "equal":
            removed += last - first
            added += end - start
    # A past defect's reproduction first, since a move there undoes a fix.
    moved.sort(key=lambda form: not REPRODUCTION_NAME.fullmatch(form))
    more = len(moved) - NAMED_MOVES
    shown = " | ".join(moved[:NAMED_MOVES]) + (f" | and {more} more" if more > 0 else "")
    return f"{name} moved on {len(moved)} forms, {added} lines added and {removed} removed: {shown}"


def problems(root: Path, recorded: tuple[Recorded, ...] | None = None) -> list[str]:
    """Every record that is missing, differs from what its reader returns now, or records no reader; empty when
    current."""
    recorded = RECORDED if recorded is None else recorded
    expected = expected_records(root, recorded)
    found: list[str] = []
    for entry in recorded:
        relative = record_path(entry.name)
        old = _recorded_text(root, relative)
        if old is None:
            found.append(f"{relative.as_posix()} does not exist; {WRITE_HINT}")
        elif old != expected[relative]:
            found.append(f"{relative.as_posix()} is stale: {moves(entry.name, old, expected[relative])}; {WRITE_HINT}")
    found.extend(
        f"{(RECORDS / path.name).as_posix()} is no recorded reader's output; run python tools/reader_outputs.py --write"
        for path in _listed(root / RECORDS, RECORD_SUFFIX)
        if RECORDS / path.name not in expected
    )
    return found


@contextlib.contextmanager
def _changing(change: str, relative: Path, changed: Sequence[str]) -> Iterator[None]:
    """An OSError met while a record is written or removed, or asked whether it can be, as the OutputError naming it
    and each record already `changed`."""
    try:
        yield
    except OSError as error:
        raise OutputError(f"cannot {change} {relative.as_posix()}: {error}{already_changed(changed)}") from error


def write(root: Path, recorded: tuple[Recorded, ...] | None = None) -> list[str]:
    """Write each record that differs from its reader's output again and remove the extra ones; each written record's
    moves. A record that cannot be written or removed, one with a link at a folder on the way included, raises
    OutputError naming it before any is, as atomic_file.refuse_unreplaceable reads it, and a write or a removal that
    fails itself raises one that names each record changed before it."""
    recorded = RECORDED if recorded is None else recorded
    expected = expected_records(root, recorded)
    stale: dict[Path, str] = {}
    for entry in recorded:
        relative = record_path(entry.name)
        old = _recorded_text(root, relative)
        if old != expected[relative]:
            stale[relative] = moves(entry.name, old or "", expected[relative])
    extras = [
        RECORDS / path.name for path in _listed(root / RECORDS, RECORD_SUFFIX) if RECORDS / path.name not in expected
    ]
    changed: list[str] = []
    for relative in [*stale, *extras]:
        with _changing("write" if relative in stale else "remove", relative, changed):
            atomic_file.refuse_unreplaceable(root, relative)
    for relative in stale:
        with _changing("write", relative, changed):
            atomic_file.replace_tracked(root, relative, expected[relative])
        changed.append(relative.as_posix())
    for relative in extras:
        with _changing("remove", relative, changed):
            (root / relative).unlink()
        changed.append(relative.as_posix())
    return list(stale.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--write", action="store_true", help="write each record that differs again and remove the extra ones"
    )
    parser.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    try:
        if arguments.write:
            for moved in write(arguments.root):
                print(f"MOVED {moved}")
        found = problems(arguments.root)
    except OutputError as error:
        print(f"FAILED {error}", file=sys.stderr)
        return 2
    return report(found)


if __name__ == "__main__":
    run_main(main)
