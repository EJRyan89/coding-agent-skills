"""Leads to changes in code the base branch already ran: which hunks are candidates, and which candidates are leads."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import review_shared_paths
from review_shared_paths import SearchError, SharedPathLeads

GATE = (
    "diff --git a/src/Orders/OrderGate.cs b/src/Orders/OrderGate.cs\n"
    "index 1111111..2222222 100644\n"
    "--- a/src/Orders/OrderGate.cs\n"
    "+++ b/src/Orders/OrderGate.cs\n"
    "@@ -40,3 +40,5 @@ public bool CanCancel(Order order)\n"
    "     var open = order.IsOpen;\n"
    "+    if (order.Region == Region.Eu)\n"
    "+        return false;\n"
    "     return open;\n"
)


def found(*matches: tuple[str, str, str], more: bool = False) -> review_shared_paths.Search:
    def search(_pattern: str) -> tuple[Sequence[tuple[str, str, str]], bool]:
        return list(matches), more

    return search


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("public bool CanCancel(Order order)", "CanCancel"),
        ("def total(items):", "total"),
        ("func (s *Server) Handle(w http.ResponseWriter) {", "Handle"),
        ("func Handle(w http.ResponseWriter) {", "Handle"),
        ("func (s *Server) {", None),
        ("export function cancelOrder(order) {", "cancelOrder"),
        ("const cancel = (order) => {", "cancel"),
        ("CREATE OR ALTER PROCEDURE [dbo].[usp_CancelOrder]", "usp_CancelOrder"),
        ("create function dbo.fn_IsOpen (@id int)", "fn_IsOpen"),
        ("CREATE TRIGGER trg_Orders ON dbo.Orders", "trg_Orders"),
        # Turkish names: a dotted capital I and a dotless i fold to ASCII letters, and \u015e and \u00d6 do not.
        ("CREATE PROCEDURE dbo.\u0130PTAL_ET (@id int)", "\u0130PTAL_ET"),
        ("CREATE PROCEDURE [dbo].[S\u0130PAR\u0130\u015e_\u0130PTAL]", "S\u0130PAR\u0130\u015e_\u0130PTAL"),
        ("create function \u00f6deme_al\u0131nd\u0131(@id int)", "\u00f6deme_al\u0131nd\u0131"),
        ("public class OrderGate", None),
        ("if (order.IsOpen)", None),
        ("", None),
        ("x" * 101 + "()", None),
    ],
)
def test_a_header_names_the_function_before_its_first_parenthesis_or_after_a_sql_routine_s_kind(
    header: str, name: str | None
) -> None:
    assert review_shared_paths.function_name(header) == name


@pytest.mark.parametrize(
    "header",
    [
        "class Foo:",
        "class Foo(Base):",
        "class Foo[T](Base[T]):",
        "class Foo(metaclass=Meta):",
        "record Person(string Name)",
        "public sealed record Person(string Name) : Entity(Name)",
        "public readonly record struct Point(int X, int Y);",
        "public record Pair<TLeft, TRight>(TLeft Left, TRight Right);",
        "public class OrderGate(IClock clock) : Gate(clock)",
        "public class OrderGate : Gate<(int, int)>",
        "class Repository<T : Entity<T>>(private val source: Source<T>)",
        "class OrderGate @Inject constructor(private val clock: Clock)",
        "class OrderGate private constructor(clock: Clock)",
        "enum class Color(val rgb: Int) {",
        "object Registry : Base() {",
        "object Main extends App(1) {",
        "final case class Order(id: Int) extends Entity(id)",
        "export class Gate extends mixin(Base) {",
        "export default class extends mixin(Base) {",
        "export type Handler = (order: Order) => void;",
        "interface Gate extends Base<(order: Order) => void> {",
        "class Order < DelegateClass(Base)",
        "class Foo::Order < Struct(:id)",
        "type Order(id: int) =",
        "pub struct Meters(u32);",
        "pub(crate) struct Order {",
        "pub(crate) struct Meters(u32);",
        "struct foo final : bar<int()> {",
        "public delegate void Handler(object sender);",
        "Public Class Gate(Of T)",
        "Public Delegate Function Handler(sender As Object) As Boolean",
        "enum Suit(val symbol: Char) {",
        "sealed trait Gate(clock: Clock)",
        "public union Pet(Cat, Dog);",
        "public final class Gate implements Handler<int[], (order)> {",
        "public sealed interface Gate permits Open, Closed (",
        "class Gate internal constructor(clock: Clock)",
        "class Gate protected constructor(clock: Clock)",
        "class Gate public constructor(clock: Clock)",
        "class Gate constructor(clock: Clock)",
        "class Gate with Clock (",
        "return new class(1) extends Base {",
        # A type parameter's bound can hold a parenthesis, or an operator written with an angle bracket.
        "class Foo[T: (int, str)](Base):",
        "class Box[A <: Animal](a: A)",
        "class Box[A >: Cat <: Animal](a: A)",
        "class Gate<T extends (order: Order) => void>(clock: Clock)",
        # What each language lets stand between a type's keyword, its name, and its body, or before its keyword.
        # C.
        "struct node { int (*run)(int); };",
        "typedef void (*handler_t)(int);",
        "typedef struct node *(*maker_t)(int);",
        # C++.
        "__declspec(dllexport) class Gate {",
        "template <class T> requires (sizeof(T) > 4) struct Gate {",
        "template <class T> requires (sizeof(T) > 4) class Gate {",
        "using Handler = void (*)(int);",
        "template <class T> requires (sizeof(T) > 4) && (sizeof(T) < 9) struct Gate {",
        # Objective-C.
        "@implementation Gate (Private)",
        # C#.
        "using Point = (int X, int Y);",
        "extension<T>(IEnumerable<T> source)",
        # F#.
        "type internal Widget(name: string) =",
        "type private Widget(name: string) =",
        "type public Widget(name: string) =",
        # Java.
        "public class Trigger extends Base {",
        "public interface Function extends Base {",
        "public @interface Gate { int value() default 1; }",
        # Kotlin.
        "class Gate<T> where T : Clock, T : (Int) -> Unit {",
        "companion object : Base() {",
        "fun interface Gate { fun open(id: Int): Boolean }",
        "typealias Handler = (Order) -> Unit",
        # Scala.
        "enum Color derives Eq { case Red(x: Int) }",
        "object Main { def main(args: Array[String]): Unit = {} }",
        "extension (order: Order) def total(tax: Int): Int =",
        # Swift.
        "struct Gate<T> where T: Clock { init(id: Int) {} }",
        "enum Gate<T> where T: Clock { case open(Int) }",
        "extension Array where Element == (Int, Int) {",
        "public typealias Handler = (Order) -> Void",
        "indirect enum Tree { case node(Tree) }",
        # Go.
        "type Stringer interface{ String() string }",
        "type (",
        # PHP.
        "final class Gate extends Base implements Clock { public function open($id) {} }",
        "enum Suit: string { public static function pick($id) {} }",
        # TypeScript.
        "export interface Gate { open(id: number): void }",
        "export declare enum Color { Red = pick(1) }",
        # Dart.
        "typedef int Compare(int a, int b);",
        "extension GateX on Gate { int pick(int id) => id; }",
        # SQL.
        "CREATE TYPE dbo.OrderIds AS TABLE (Id int)",
        "CREATE TYPE mood AS ENUM ('open')",
        "CREATE OR REPLACE TYPE point AS OBJECT (x NUMBER)",
        # Pascal.
        "IGate = interface(IBase)",
        # Ada.
        "type Color is (Red, Green);",
        # Fortran.
        "type, extends(base) :: child",
        # MATLAB.
        "classdef (Sealed) Gate < handle",
        # Solidity.
        'contract Token is ERC20("Token", "TKN") {',
        "abstract contract Token is Base(1) {",
        # Haskell.
        "data Gate = Open (Maybe Int)",
        "newtype Gate a = Gate (Maybe a)",
        "instance Show (Gate a) where",
        "instance (Show a) => Show (Gate a) where",
        # OCaml.
        "type ('a, 'b) gate = Open of ('a * 'b)",
        # Zig.
        "pub const Color = enum(u8) {",
        "const Flags = packed struct(u32) {",
        # Crystal.
        "record Point, x : Int32, y : Box(Int32)",
        # GraphQL.
        "type Query { order(id: ID!): Order }",
        # Rust.
        "pub struct Cache<F> where F: FnMut(u32) -> u32 {",
        "pub trait Gate<F> where F: FnOnce(u32) -> u32 {",
        "pub enum Gate<F> where F: FnMut(u32) {",
        "impl<F> Gate for Cache<F> where F: FnMut(u32) -> u32 {",
        "unsafe impl<F> Send for Cache<F> where F: FnMut(u32) {",
    ],
)
def test_a_type_s_header_names_no_function_whatever_its_bases_or_constructor(header: str) -> None:
    assert review_shared_paths.function_name(header) is None


@pytest.mark.parametrize(
    ("header", "name"),
    [
        # A type's keyword before the type a function returns, takes, or is generic over declares no type.
        ("struct node *new_node(int value)", "new_node"),
        ("static struct node new_node(int value)", "new_node"),
        ("struct ns::node<int> new_node(int value)", "new_node"),
        ("enum color Palette::pick(int index)", "pick"),
        ("template <class T, class U> T convert(U value)", "convert"),
        ("template <typename T, template <class> class C> T first(C<T> all)", "first"),
        ("struct nodewith *make(int value)", "make"),
        ("public static object Create(string name)", "Create"),
        ("def record(entry):", "record"),
        ("def type(value):", "type"),
        ("def delegate(call):", "delegate"),
        # A generic function is named before its type parameters.
        ("public async Task<T> GetAsync<T>(string key)", "GetAsync"),
        ("func Map[K comparable, V any](values map[K]V) {", "Map"),
        ("func (s *Store[T]) Get(key string) T {", "Get"),
        ("def first[T](items: list[T]) -> T:", "first"),
        ("Public Function Map(Of T)(value As T) As T", "Map"),
        ("CREATE PROCEDURE dbo.usp_Find @type int = COALESCE(1, 2)", "usp_Find"),
        ("pub(crate) fn cancel(order: &Order) -> bool {", "cancel"),
        # A type parameter's bound, or a type argument, can hold a parenthesis or an operator's angle bracket.
        ("def first[T: (int, str)](items: list[T]) -> T:", "first"),
        ("def pick[A <: Animal](a: A): A", "pick"),
        ("def pick[F[_] <: Seq[_], A](all: F[A]): A", "pick"),
        ("func Map[K interface{ ~int | F() }, V any](m map[K]V) {", "Map"),
        ("fn apply<F: Fn(i32) -> i32>(call: F) -> i32 {", "apply"),
        ("public pipe<T extends (order: Order) => void>(call: T) {", "pipe"),
        ("template <int N, bool B = (N < 3)> int pick(int value)", "pick"),
        ("template <int N, bool B = (N > 3)> int pick(int value)", "pick"),
        ("public async Task<(int Id, string Name)> GetAsync(string key)", "GetAsync"),
        # A specifier's parentheses, a constraint, or a type's keyword that declares no type.
        # C.
        ("struct __attribute__((packed)) node *new_node(int value)", "new_node"),
        ("static void __attribute__((constructor)) start(void)", "start"),
        # C++.
        ("template <class T> requires (sizeof(T) > 4) T convert(T value)", "convert"),
        ("__declspec(dllexport) int start(int value)", "start"),
        ("decltype(auto) pick(int value)", "pick"),
        ("template <> int pick<int>(int value)", "pick"),
        ("class Gate *make(int value)", "make"),
        # C#.
        ("public T Get<T>(string key) where T : Base, new()", "Get"),
        # Kotlin.
        ("fun <T> List<T>.pick(id: Int): T where T : Gate {", "pick"),
        # Swift.
        ("override class func make(id: Int) -> Gate {", "make"),
        ("func pick<T>(_ all: [T]) -> T where T: Clock {", "pick"),
        # Rust.
        ("fn apply<F>(call: F) where F: Fn(u32) {", "apply"),
        ('pub(crate) unsafe extern "C" fn apply(id: u32) {', "apply"),
        ("fn apply<F>(call: F) where F: FnMut(u32) {", "apply"),
        # SQL.
        ("CREATE TRIGGER trg_Type ON type AFTER INSERT", "trg_Type"),
        # Pascal.
        ("class function TGate.Make(Id: Integer): TGate;", "Make"),
        ("class procedure TGate.Open(Id: Integer);", "Open"),
        # Fortran.
        ("type(node) function make(id)", "make"),
        ("type (node) function make(id)", "make"),
    ],
)
def test_a_function_is_named_past_a_type_s_keyword_and_type_parameters(header: str, name: str) -> None:
    assert review_shared_paths.function_name(header) == name


@pytest.mark.parametrize(
    "header",
    [
        "class Foo[T: (int, str), U: (bytes, by",
        "def first[T: (int, str), U: (bytes, by",
        "func Map[K interface{ ~int | F() }, V a",
        "public async Task<Dictionary<string, (int Id, stri",
        "def first[T: (int, str",
        # An angle bracket nothing closes may be an operator, which reads the same as a list git cut short.
        "bool operator<(const Order& other) const",
    ],
)
def test_a_header_cut_inside_a_type_parameter_list_names_no_function(header: str) -> None:
    assert review_shared_paths.function_name(header) is None


@pytest.mark.parametrize(
    ("text", "adds"),
    [
        ("    if (order.Region == Region.Eu)", True),
        ("        return false;", True),
        ("    raise Refused()", True),
        ("    ok = a && b", True),
        ("    ok = !closed", True),
        ("    var name = order?.Name;", True),
        ("UPDATE dbo.Orders", True),
        ("   where Status = 1", True),
        ("    ok = ready and open", True),
        ("    total = sum(items)", False),
        ("    // a comment", False),
        ("    If = 1", False),
    ],
)
def test_an_added_line_adds_behavior_by_a_control_word_a_condition_or_a_write(text: str, adds: bool) -> None:
    assert review_shared_paths.adds_behavior(text) is adds


def test_a_hunk_that_keeps_base_lines_names_a_function_and_adds_behavior_is_a_candidate() -> None:
    assert review_shared_paths.hunks("src/Orders/OrderGate.cs", GATE) == [
        review_shared_paths.Hunk("src/Orders/OrderGate.cs", "CanCancel", "public bool CanCancel(Order order)", (41, 42))
    ]


@pytest.mark.parametrize(
    "block",
    [
        # Only added lines: the hunk keeps nothing the base ran.
        "diff --git a/a.cs b/a.cs\n--- a/a.cs\n+++ b/a.cs\n@@ -0,0 +1,2 @@ bool Open()\n+if (x)\n+  return y;\n",
        # No function in its header.
        GATE.replace(" public bool CanCancel(Order order)", ""),
        # No line that adds behavior.
        GATE.replace(
            "+    if (order.Region == Region.Eu)\n+        return false;\n", "+    var x = 1;\n+    Log(x);\n"
        ),
        # Only removed lines.
        GATE.replace(
            "+    if (order.Region == Region.Eu)\n+        return false;\n", "-    if (closed) return true;\n"
        ),
    ],
)
def test_a_hunk_missing_any_condition_is_no_candidate(block: str) -> None:
    assert review_shared_paths.hunks("a.cs", block) == []


def test_a_hunk_whose_header_numbers_its_lines_in_other_than_ascii_digits_is_no_candidate() -> None:
    # A regular expression's digit class matches Arabic-Indic digits, which int() reads, but git writes only ASCII
    # digits: such a hunk names no line a reviewer can be sent to.
    assert review_shared_paths.hunks("a.cs", GATE.replace("+40,5", "+\u0664\u0660,5")) == []
    assert review_shared_paths.hunks("a.cs", GATE)[0].added == (41, 42)


def test_hunks_of_one_function_are_joined_and_the_header_is_cut() -> None:
    second = "@@ -60,2 +62,3 @@ public bool CanCancel(Order order)\n     x();\n+    if (y) return;\n     z();\n"
    assert review_shared_paths.hunks("a.cs", GATE + second)[0].added == (41, 42, 63)
    long = GATE.replace("public bool CanCancel(Order order)", "bool Cancel(" + "a" * 300 + ")")
    assert len(review_shared_paths.hunks("a.cs", long)[0].header) == review_shared_paths.MAX_HEADER_CHARACTERS


def test_a_candidate_whose_function_a_file_outside_the_change_names_is_a_lead() -> None:
    patterns: list[str] = []

    def search(pattern: str) -> tuple[Sequence[tuple[str, str, str]], bool]:
        patterns.append(pattern)
        return [
            ("src/Orders/OrderGate.cs", "40", "public bool CanCancel(Order order)"),
            ("src/Orders/NewThing.cs", "3", "gate.CanCancel(o)"),
            ("src/Api/OrdersController.cs", "88", "if (!gate.CanCancel(order))"),
            ("src/Jobs/Expiry.cs", "31", "gate.CanCancel(o)"),
            ("src/Jobs/Other.cs", "5", "gate.CanCancel(o)"),
            ("src/Jobs/Last.cs", "9", "gate.CanCancel(o)"),
        ], True

    leads = review_shared_paths.gather(
        {"src/Orders/OrderGate.cs": GATE}, new_files={"src/Orders/NewThing.cs"}, reviewed=None, search=search
    )
    assert patterns == ["(^|[^A-Za-z0-9_])CanCancel([^A-Za-z0-9_]|$)"]
    expected: SharedPathLeads = {
        "leads": [
            {
                "path": "src/Orders/OrderGate.cs",
                "function": "CanCancel",
                "header": "public bool CanCancel(Order order)",
                "added_lines": [41, 42],
                "callers": 4,
                "callers_complete": False,
                "caller_locations": [
                    {"path": "src/Api/OrdersController.cs", "line": 88},
                    {"path": "src/Jobs/Expiry.cs", "line": 31},
                    {"path": "src/Jobs/Other.cs", "line": 5},
                ],
            }
        ],
        "unchecked": [],
    }
    assert leads == expected


def test_a_function_only_its_own_file_or_the_change_s_new_files_name_is_no_lead() -> None:
    search = found(("src/Orders/OrderGate.cs", "40", "CanCancel("), ("src/New.cs", "2", "CanCancel("))
    blocks = {"src/Orders/OrderGate.cs": GATE}
    assert review_shared_paths.gather(blocks, new_files={"src/New.cs"}, reviewed=None, search=search)["leads"] == []


def test_the_change_s_own_files_are_no_callers_where_a_whole_snapshot_holds_an_agent_folder_s_code() -> None:
    changed, new, other = ".claude/hooks/gate.cs", ".claude/hooks/new.cs", ".claude/hooks/other.cs"
    held = {path: f"source-snapshot-text/dot-{path[1:]}" for path in (changed, new, other)}
    blocks = {changed: GATE.replace("src/Orders/OrderGate.cs", changed)}
    own = [(held[changed], "40", "CanCancel("), (held[new], "2", "CanCancel(")]
    only_own = review_shared_paths.gather(blocks, new_files={new}, reviewed=None, search=found(*own), held=held)
    assert only_own["leads"] == []
    search = found(*own, (held[other], "7", "CanCancel("))
    [lead] = review_shared_paths.gather(blocks, new_files={new}, reviewed=None, search=search, held=held)["leads"]
    # The caller is named where the reviewer reads it.
    assert (lead["callers"], lead["caller_locations"]) == (1, [{"path": held[other], "line": 7}])


def test_a_file_the_change_adds_or_an_incremental_review_does_not_cover_gives_no_lead() -> None:
    search = found(("src/Api/OrdersController.cs", "88", "CanCancel("))
    blocks = {"src/Orders/OrderGate.cs": GATE}
    added = review_shared_paths.gather(blocks, new_files={"src/Orders/OrderGate.cs"}, reviewed=None, search=search)
    assert added == {"leads": [], "unchecked": []}
    unchanged = review_shared_paths.gather(blocks, new_files=(), reviewed={"src/Other.cs"}, search=search)
    assert unchanged == {"leads": [], "unchecked": []}
    reviewed = review_shared_paths.gather(blocks, new_files=(), reviewed={"src/Orders/OrderGate.cs"}, search=search)
    assert len(reviewed["leads"]) == 1


def test_a_run_searches_at_most_its_limit_and_lists_the_rest_and_a_failed_search_as_unchecked() -> None:
    blocks = {f"src/F{index}.cs": GATE.replace("src/Orders/OrderGate.cs", f"src/F{index}.cs") for index in range(45)}
    searched: list[str] = []

    def search(pattern: str) -> tuple[Sequence[tuple[str, str, str]], bool]:
        searched.append(pattern)
        if len(searched) == 2:
            raise SearchError("timed out")
        return [("src/Caller.cs", "1", "CanCancel(")], False

    leads = review_shared_paths.gather(blocks, new_files=(), reviewed=None, search=search)
    assert len(searched) == review_shared_paths.MAX_CHECKED_PER_RUN
    assert len(leads["leads"]) == review_shared_paths.MAX_CHECKED_PER_RUN - 1
    assert leads["unchecked"] == ["src/F1.cs", *(f"src/F{index}.cs" for index in range(40, 45))]


def test_a_role_is_given_its_own_leads_to_its_limit_and_counts_the_rest() -> None:
    lead = review_shared_paths.gather(
        {"a.cs": GATE}, new_files=(), reviewed=None, search=found(("b.cs", "1", "CanCancel("))
    )["leads"][0]
    leads: review_shared_paths.SharedPathLeads = {
        "leads": [lead] * 17 + [{**lead, "path": "other.cs"}],
        "unchecked": ["a.cs", "other.cs"],
    }
    given, left_out = review_shared_paths.role_leads(leads, ["a.cs"])
    assert (len(given), left_out) == (review_shared_paths.MAX_LEADS_PER_ROLE, 3)
    assert review_shared_paths.role_leads(leads, ["c.cs"]) == ([], 0)
    assert review_shared_paths.role_leads(None, ["a.cs"]) == ([], 0)
