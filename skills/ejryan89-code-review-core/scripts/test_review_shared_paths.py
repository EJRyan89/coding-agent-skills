"""Leads to changes in code the base branch already ran: which hunks are candidates, and which candidates are leads."""

from __future__ import annotations

import re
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


STATEMENT_WORDS = (
    "and assert await by case delete elif else exec execute extends for foreach from if implements in insert into is"
    " join not or permits print raise return select throw unless until when where while with yield"
)
PROSE_WORDS = "a an of that the to"
NEVER_A_NAME = (
    "abstract const export extern import internal let override private protected public readonly sealed static unsafe"
    " var virtual param Param AND AS BY EXISTS FROM IN KEY NOT ON OR TABLE VALUES WHERE"
)
TUPLE_MODIFIERS = (
    "abstract extern internal new override partial private protected public readonly ref sealed static unsafe virtual"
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
        ("public T Find<T> (string key)", "Find"),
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
    ("header", "name"),
    [
        # C#: a tuple return type's parentheses come before the name.
        ("public (int a, int b) Split(string s)", "Split"),
        ("private static (string Name, int Count) Tally(IEnumerable<string> names)", "Tally"),
        ("static (int, int)[] Pairs(int count)", "Pairs"),
        *((f"{modifier} (int, int) Split(string s)", "Split") for modifier in TUPLE_MODIFIERS.split()),
        ("internal static (int Id, (int, int) Range)? Find<T>(T key)", "Find"),
        ("[Fact] public (int a, int b) Split(string s)", "Split"),
        ("(int a, int b) Split(string s);", "Split"),
        ("(int a, int b)?[] Split<T>(T value, int count);", "Split"),
        # PowerShell: a name holds hyphens and can follow its scope.
        ("function Get-Foo {", "Get-Foo"),
        ("function Get-Foo", "Get-Foo"),
        ("function Get-FooBar($Name) {", "Get-FooBar"),
        *((f"function {scope}:Get-Foo {{", "Get-Foo") for scope in ("global", "local", "private", "script")),
        ("filter Get-Foo {", "Get-Foo"),
        # MATLAB: the outputs come before the name.
        ("function out = foo(x)", "foo"),
        ("function out = foo", "foo"),
        ("function [a, b] = foo(x)", "foo"),
        ("function foo(x)", "foo"),
        ("function foo % opens the gate", "foo"),
        # A routine's kind in other languages.
        ("function my-func {", "my-func"),
        ("function foo --description 'opens the gate'", "foo"),
        ("function foo # opens the gate", "foo"),
        ("function ns::foo {", "foo"),
        ("function M:cancel(order)", "cancel"),
        ("function M.cancel(order)", "cancel"),
        ("function Now:TDateTime;", "Now"),
        ("class procedure TGate.Open;", "Open"),
        ("PROCEDURE cancel_order IS", "cancel_order"),
        ("PROCEDURE cancel_order AS", "cancel_order"),
        ("FUNCTION total RETURN NUMBER", "total"),
        ("proc foo {order} {", "foo"),
        ("export declare async function cancel<Order extends { id: number; op", "cancel"),
        ("export default function cancel<Order extends { id: number; op", "cancel"),
        ("var cancel = function cancelOrder(order) {", "cancel"),
        ("const cancel = async function cancelOrder(order) {", "cancel"),
        ("Gate.prototype.cancel = function cancelOrder(order) {", "cancel"),
        ("recursive integer(kind=8) function total(n)", "total"),
        *(
            (f"{kind}(kind=8) pure function total(n)", "total")
            for kind in ("character", "class", "complex", "integer", "logical", "real", "type")
        ),
        ("CREATE DEFINER=`root`@`%` PROCEDURE `cancel_order`(id int)", "cancel_order"),
        ("CREATE TRIGGER IF NOT EXISTS trg_Orders AFTER INSERT ON Orders", "trg_Orders"),
        ("CREATE PROCEDURE [my db].[dbo].[usp-Cancel]", "usp-Cancel"),
        ('CREATE PROCEDURE "my db"."usp_Cancel"', "usp_Cancel"),
        ("CREATE PROCEDURE `my db`.`cancel_order`()", "cancel_order"),
        ("CREATE OR REPLACE TEMPORARY FUNCTION total(x INT)", "total"),
        # C++: a type a template's parameter holds, and a type named by one capital letter.
        ("typename T::type convert(T value)", "convert"),
        ("typename Gate<T>::type Gate<T>::find(int id) {", "find"),
        ("public A Make(int id)", "Make"),
        # A parameter's type is no routine's kind.
        ("public void map(Function mapper)", "map"),
        ("void attach(Trigger trigger)", "attach"),
        # A specifier or an attribute with an argument comes before the name.
        ("export template <class T> requires (sizeof(T) > 4) T convert(T value)", "convert"),
        ("template <class T> requires (sizeof(T) > 4) && (sizeof(T) < 9) T convert(T value)", "convert"),
        ("explicit(sizeof(int) > 2) Gate(int value)", "Gate"),
        ('@GetMapping("/orders") public Order find(String id) {', "find"),
        ("@objc(openGate) func open(id: Int) {", "open"),
        # A name keeps its letters past ASCII, and its own marks are left out of it.
        ("public void \u00d6deme(int id)", "\u00d6deme"),
        ("def self.open?(order)", "open"),
        ("def total=(value)", "total"),
        ("#[inline] pub(crate) fn open(id: u32) {", "open"),
        ("def save!(order)", "save"),
        ("$cancel(order) {", "cancel"),
        ("#cancel(order) {", "cancel"),
        ("partial(call, order) {", "partial"),
        ("Gate::~Gate()", "Gate"),
        ("Gate& Gate::find(int id)", "find"),
        ("String^ Name(int id)", "Name"),
        ("operator fun plus(other: Gate): Gate {", "plus"),
        ("public new void Open(int id)", "Open"),
        ("const cancel = async (order) => {", "cancel"),
        ("export const cancel = (", "cancel"),
        ("exports.cancel = (order) => {", "cancel"),
        ("export const cancel: Handler = async (order) => {", "cancel"),
        ("Order *find(int id)", "find"),
        ("def total(*items):", "total"),
        ("def total(*items", "total"),
        ("def and(other)", "and"),
        ("fn or(self, other: bool) -> bool {", "or"),
        ("const total = (order, count", "total"),
        ("const total = (order?: Order", "total"),
        ("const total = (order = first", "total"),
        ("const total = ({ id", "total"),
        ("const total = ([first", "total"),
        ("const total = (...orders", "total"),
        ("total (", "total"),
        ("let total = (order, count", "total"),
        ("var total = (order, count", "total"),
        ("let sum = function total(items) {", "sum"),
        ("CREATE PROC total", "total"),
        ("ALTER PROCEDURE dbo.total @id int", "total"),
        ("public Cooperator total(int id)", "total"),
        ("cancelPoint (", "cancelPoint"),
        *((f"let {word} total (items)", "total") for word in ("inline", "internal", "mutable", "private", "public")),
        ("def total(\udcff", "total"),  # a byte of no UTF-8 text, as git's output is decoded
        *((f"{kind} export(order)", "export") for kind in ("def", "fn", "fun", "func", "function", "sub")),
        ("def param(value, marks=()):", "param"),
        ("public void Import(string path)", "Import"),
        ("fn open(&self) {", "open"),
        ("let cancel (order: Order) =", "cancel"),
        ("let rec cancel (order: Order) =", "cancel"),
    ],
)
def test_a_function_is_named_whole_past_its_return_type_outputs_scope_and_attributes(header: str, name: str) -> None:
    assert review_shared_paths.function_name(header) == name


@pytest.mark.parametrize(
    "header",
    [
        # A type's header whose base, constraint, or body holds the first parenthesis.
        "Public Class Gate : Inherits List(Of String)",
        "Public Interface IGate : Inherits IList(Of String)",
        "export template <class T> requires (sizeof(T) > 4) struct Gate {",
        "export template <class T> requires (sizeof(T) > 4) && (sizeof(T) < 9) class Gate {",
        "protocol Gate { func open(id: Int) }",
        "public protocol Gate: Clock { func open(id: Int) }",
        "actor Counter { func add(by: Int) {} }",
        "distributed actor Counter { func add(by: Int) {} }",
        "actor Counter where Key == (Int, Int) {",
        "Public Interface IGate(Of T)",
        "Public Structure Gate(Of T)",
        "Public Delegate Sub Handler(sender As Object)",
        "Public Property Names As New List(Of String)",
        "struct alignas(16) Gate {",
        "alignas(16) char buffer[64];",
        "@interface Gate (Private)",
        "public delegate (int Id, string Name) Handler(string key);",
        "typedef int (Compare)(int a, int b);",
        # A tuple that is a field's, a property's, or cut by git.
        "private readonly (int, int) _range = Pick(1);",
        "public (int X, int Y) Point => (1, 2);",
        "private static (string Name, int Count, string Regi",
        # A SQL statement that defines no routine, or whose name cannot be searched for as one word.
        "CREATE TABLE dbo.Orders (",
        "create index ix_orders on dbo.Orders (Id)",
        "ALTER TABLE Orders ENABLE TRIGGER trg_Orders",
        "ALTER TABLE Orders (Id)",
        "CREATE PROCEDURE [dbo].[my proc]",
        "CREATE PROCEDURE cancel$order",
        "INSERT INTO dbo.Orders (Id, Name)",
        "insert into dbo.orders (id, name)",
        "SELECT COUNT(*) FROM dbo.Orders",
        "WHERE Region IN (1, 2)",
        "VALUES (1, 2)",
        "declare @orders table (id int)",
        # A statement, a call's result, a constant, or a group of declarations.
        "for index in range(10):",
        "with open(path) as source:",
        "return total(items)",
        "raise Refused(text)",
        "new Gate(clock).open()",
        "sys.path.insert(0, str(SCRIPTS))",
        "except (TypeError, ValueError):",
        "elseif ($script:IsCore) {",
        "elsif (order)",
        "const total = sum(items);",
        "MASK: Final = (",
        "let mask: Int = (size & 1",
        "(void) foo(x);",
        "(a, b) = foo(x)",
        "const ratio = (a + b) / 2;",
        "NAMES = (",
        "private(set) var total = pick(1)",
        "import (",
        "const (",
        "var (",
        "width: calc(1px + 2px);",
        # An operator, which no caller names, and a pointer to a function, whose name is inside the parentheses.
        "public static Money operator +(Money a, Money b)",
        "public static explicit operator Money(decimal value)",
        "operator bool() const",
        "void (*signal(int number, void (*call)(int)))(int)",
        "static int (*handler)(void);",
        "void (^handler)(int);",
        "int (&pick(int index))[3]",
        "static int (*const handlers[])(void) = {",
        # A name cut short at a mark the search for callers would split.
        "cancel$order(order) {",
        # A function of several curried parameters, the last before the parenthesis no name.
        "let cancel order (clock: Clock) =",
        # Prose, as a Markdown file's header is.
        "This function returns true when the gate is open",
        "Function returns are checked",
        "Run the tests (see below) before a push",
        "The gate (see below) opens",
        "A gate (see below) opens",
        # C++'s operators spelled as words, which join or negate a template's constraints.
        "export template <class T> requires (sizeof(T) > 4) and (sizeof(T) < 9) struct Gate {",
        "export template <class T> requires (sizeof(T) > 4) or (sizeof(T) < 9) class Gate {",
        "export template <class T> requires not (sizeof(T) > 4) struct Gate {",
        "export template <class T> requires (sizeof(T) > 4) and not (sizeof(T) < 9) struct Gate {",
        # A value's group, and the type before a function pointer, that the next line goes on with.
        "const total = (price + surcharge",
        "const total = (await load",
        "const total = (price == surcharge",
        *(f"static {word} (" for word in ("bool", "char", "double", "float", "int", "long", "short", "void")),
        *(f"static {word} (" for word in ("signed", "unsigned")),
        "An order (see below) closes",
        # A word of a statement, a type's clause, SQL, or prose, and a modifier or a word of SQL before a parenthesis.
        *(f"{spelled} total (items)" for word in STATEMENT_WORDS.split() for spelled in (word, word.upper())),
        *(f"{word} total (items)" for word in PROSE_WORDS.split()),
        *(f"{word}{space}(items)" for word in NEVER_A_NAME.split() for space in ("", " ")),
    ],
)
def test_a_header_that_reads_as_no_declaration_of_a_function_names_none(header: str) -> None:
    assert review_shared_paths.function_name(header) is None


# A header of each form that names a function, the name's place marked, and one that names none.
# What JavaScript and TypeScript give a function to: a variable, a member, a class's field, and a chain of targets, each
# perhaps with a type; and each way they write the function.
FUNCTION_TARGETS = (
    "const {}",
    "let {}",
    "export const {}",
    "const {}: Handler",
    "const {}: (order: Order) => void",
    "{}",
    "exports.{}",
    "module.exports.{}",
    "Gate.prototype.{}",
    "this.{}",
    "exports.close = exports.{}",
    "static {}",
    "private readonly {}: Handler<Order, void>",
    "#{}",
    "@bound {}",
    "@debounce(10) {}",
)
FUNCTION_VALUES = (
    "order => {",
    "async order => {",
    "_ => 1;",
    "$order => {",
    "() => {",
    "async () => {",
    "(order) =>",
    "async (order) => {",
    "({ id }, [first], ...rest) => {",
    "(order = (1 + 2), done: (id: number) => void) => {",
    "(order): order is Open => {",
    "<T>(order: T) => {",
    "async <T,>(order: T): Promise<T> => {",
    "function (order) {",
    "function(order) {",
    "async function (order) {",
    "function* (order) {",
    "function *(order) {",
    "async function* (order) {",
    "function <T>(order: T) {",
    "function cancelOrder(order) {",
    "async function cancelOrder(order) {",
    "function* cancelOrder(order) {",
)
CUT_HEADERS = (
    "export const {} = async order => {{ await close(order); return order.total + order.tax; }};",
    "export const {} = function cancelOrder(order, count) {{ return order.total + count; }};",
    "export const {} = (order, count = (1 + 2)) => {{ return order.total + count; }};",
    "public async Task<Dictionary<string, (int Id, string Name)>> {}(string key, int count)",
    "private static (string Region, int Count) {}(IEnumerable<string> names, int count)",
    "export template <class T> requires (sizeof(T) > 4) T {}(T value, int count)",
    "static int {}(const char *name, void (*done)(int), int count)",
    "export async function {}<Order extends {{ id: number }}>(order: Order, count: number) {{",
    "export const {} = async (order: Order, count: number): Promise<void> => {{",
    "func (s *Server[K]) {}(w http.ResponseWriter, r *http.Request) error {{",
    "pub(crate) async fn {}<F: Fn(u32) -> u32>(&self, call: F, count: usize) -> u32 {{",
    "def {}(*orders, count: int = 0) -> bool:",
    '@GetMapping("/orders") public Order {}(String id, int count) {{',
    "function script:{} {{",
    "function [done, left] = {}(order, count)",
    "function done = {}",
    "CREATE OR ALTER PROCEDURE [dbo].[{}] @id int, @count int",
    "create or replace function shop.{}(id int, count int) returns int",
)
NAMELESS_CUT_HEADERS = (
    "const total{} = functionName(order, count) + orderTotals.reduce(add, 0);",
    "const total{} = (() => {{ return order.total + order.tax; }})();",
    "const total{} = asyncTotals(order, count) + orderTotals.reduce(add, 0);",
    "module.exports = ({}) => {{ return order.total + order.tax; }};",
    "static int (*{})(const char *name, int count);",
    "static Order{} (*handler)(const char *name, int count);",
    "export const total{} = (basePrice + surcharge) * rate;",
    "export const total{} = (await prices.load(order)) * rate;",
    "Public Class {}(Of TOrder, TRegion)",
    "Public Class {} : Inherits List(Of String)",
    "public sealed record {}(string Name, int Count) : Entity(Name)",
    "export template <class T> requires (sizeof(T) > 4) struct {} {{ int open(int id); }}",
    "protocol {} {{ func open(id: Int) -> Bool }}",
)


def cuts(header: str) -> list[tuple[str, str]]:
    """The header as git writes it, cut to 80 bytes and its end trimmed, with names that move the cut to each of its
    places, each with the name."""
    names = ["cancel" + "x" * extra for extra in range(75)]
    return [(header.format(name).encode()[:80].decode().strip(), name) for name in names]


@pytest.mark.parametrize("value", FUNCTION_VALUES)
@pytest.mark.parametrize("target", FUNCTION_TARGETS)
def test_a_function_a_name_is_given_is_named_as_its_callers_name_it(target: str, value: str) -> None:
    assert review_shared_paths.function_name(f"{target.format('cancel')} = {value}") == "cancel"


@pytest.mark.parametrize(
    ("header", "name"),
    [
        # A module takes the function, which keeps the name it has, if any.
        ("module.exports = function total(items) {", "total"),
        ("exports = module.exports = async function total(items) {", "total"),
        ("exports.default = function total(items) {", "total"),
        ("module.exports = function (items) {", None),
        # A `$` is no character of a lead's name, as the search for callers reads it as the end of a line.
        ("module.exports = function $(items) {", None),
        ("module.exports = function total$1(items) {", None),
        ("exports.default = async function $total(items) {", None),
        ("module.exports = (items) => {", None),
        ("module.exports = items => {", None),
        ("exports.default = async (items) => {", None),
        # An object's property, which a type's member, without a body, is not.
        ("total: function (items) {", "total"),
        ("total: async function* (items) {", "total"),
        ("total: async (items) => {", "total"),
        ("total: async items => {", "total"),
        ("total: items => {", "total"),
        ("total: (items, done = (a) => a) => {", "total"),
        ("total: (items: Item[]) => void;", None),
        ("total: items.map((item) => {", None),
        ("total: functions(items)", None),
        ("const total = async items", "total"),
        # Another language's function without a name, or its lambda.
        ("M.total = function(items)", "total"),
        ("local total = function(items)", "total"),
        ("$total = function ($items) {", "total"),
        ("let rec total = function", "total"),
        ("Func<int, int>[] total = x => x + 1;", "total"),
        ("Handler? total = x => x + 1;", "total"),
        ("Func<int, int> total = x => x + 1;", "total"),
        ("val total = (x: Int) => x + 1", "total"),
        ("lazy val total: Int => Int = (x: Int) => x + 1", "total"),
        # A value whose first parenthesis, arrow, or function is no function the name is given.
        ("const total = (a || b).filter((item) => item);", None),
        ("const total = (await load()).map((item) => {", None),
        ("const total = (() => {", None),
        ("const total = (async () => {", None),
        ("const total = (function () {", None),
        ("const total = await (async () => {", None),
        ("const total = (price + tax) * ((rate) => rate)(1);", None),
        ("const total = (price), rate = (tax) => {", None),
        ("const total=(price||tax).map((item)=>item)", None),
        ("const total = items.map(item => {", None),
        ("const total = a >= b;", None),
        ("const total = functions(a);", None),
        ("const total = asyncMap(a, b => c);", None),
        ("const total = class { run = (a) => {", None),
        ("total == (a) => {", None),
        ("button.onClick += event => {", None),
        ("button.onClick += function (event) {", None),
        ("total <= (a) => {", None),
        ("Gate::$total = function ($items) {", None),
        ("handlers[key] = (event) => {", None),
        ("handlers['open'] = event => {", None),
        ("const { a = (x) => {", None),
        ("const [a] = (x) => {", None),
        ("const cancel$order = (", None),
        ("ORDER = (first, second,", None),
        ("type Handler = (event: Event) => void;", None),
        ("export type Handler<T> = (event: T) => void;", None),
        ("export default (event) => {", None),
        ("export default async event => {", None),
        ("export default function (event) {", None),
        # A default among a function's own parameters, or a template's.
        ("async run(done = () => 1) {", "run"),
        ("run(done = item => 1) {", "run"),
        ("run(done = function () {}) {", "run"),
        ("template <int N, bool B = (N < 3)> int pick(int value)", "pick"),
        ("def total=(value)", "total"),
        ("def total = (x: Int) => x + 1", "total"),
    ],
)
def test_a_name_counts_only_where_it_is_given_a_function(header: str, name: str | None) -> None:
    assert review_shared_paths.function_name(header) == name


@pytest.mark.parametrize("header", CUT_HEADERS)
def test_a_header_git_cuts_short_gives_the_whole_name_or_none(header: str) -> None:
    named = [(review_shared_paths.function_name(cut), name) for cut, name in cuts(header)]
    assert [pair for pair in named if pair[0] not in (None, pair[1])] == []
    assert named[0] == ("cancel", "cancel")


@pytest.mark.parametrize("header", NAMELESS_CUT_HEADERS)
def test_a_header_that_names_no_function_names_none_wherever_git_cuts_it(header: str) -> None:
    assert [cut for cut, _ in cuts(header) if review_shared_paths.function_name(cut) is not None] == []


def test_a_name_as_long_as_git_s_cut_is_kept_where_the_header_goes_on_past_it() -> None:
    whole = "cancel" + "x" * 50
    assert review_shared_paths.function_name(f"function {whole} {{ # opens the gate") == whole
    # A header that ends with its name is cut only where it is as long as git leaves one: 80 bytes, or 79 where the cut
    # fell after a space, as here before MATLAB's `= cancel(order)`, which would leave an output as the name.
    assert review_shared_paths.function_name("function " + "x" * 69) == "x" * 69
    assert review_shared_paths.function_name("function " + "x" * 70) is None
    assert review_shared_paths.function_name("function " + "x" * 71) is None


@pytest.mark.parametrize(
    ("header", "name"),
    [
        # A shell function's name may hold a colon, which the contract's names do not.
        ("function docker:build {", None),
        ("function docker:build{", None),
        ("function docker:build", None),
        ("function docker:build # the image", None),
        ("function docker:build() {", None),
        ("function docker:build ( ) {", None),
        ("function docker:build:all {", None),
        ("function docker:build-all {", None),
        ("function docker:build-all() {", None),
        ("docker:build() {", None),
        # A colon elsewhere in a header parts the name from what it is a member of, or from its type.
        ("function docker::build() {", "build"),
        ("function Gate:cancel(order)", "cancel"),
        ("function Gate:cancel()", "cancel"),
        ("function global:Get-Order {", "Get-Order"),
        ("function Now:TDateTime;", "Now"),
        ("function Total: Integer;", "Total"),
        ("function TGate.Total: Integer;", "Total"),
    ],
)
def test_a_shell_function_whose_name_holds_a_colon_is_named_whole_or_not_at_all(header: str, name: str | None) -> None:
    assert review_shared_paths.function_name(header) == name


def test_a_name_with_a_hyphen_is_searched_for_whole() -> None:
    pattern = re.compile(review_shared_paths.search_pattern("Get-Foo"))
    assert pattern.search("$foo = Get-Foo -Name x")
    assert not pattern.search("Get-FooBar")
    assert not pattern.search("Get-Foo-Bar")
    assert not pattern.search("Invoke-Get-Foo")
    assert pattern.search("Get-Foo")
    assert pattern.search("(Get-Foo)")
    # A hyphen ends a name that holds none, as a minus does.
    assert re.search(review_shared_paths.search_pattern("total"), "x = total-1")
    assert not pattern.search("Get Foo")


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
        # SQL takes its words in any case, and Visual Basic and PowerShell write them with a capital.
        ("    IF @Region = 'EU'", True),
        ("        RETURN;", True),
        ("    ELSE", True),
        ("    THROW 50001, 'closed', 1;", True),
        ("    WHILE @Left > 0 BREAK", True),
        ("    If Order.IsClosed Then", True),
        ("    SET_RETURNED = 1", False),
    ],
)
def test_an_added_line_adds_behavior_by_a_control_word_a_condition_or_a_write(text: str, adds: bool) -> None:
    assert review_shared_paths.adds_behavior(text) is adds


def test_an_uppercase_guard_in_a_sql_procedure_is_a_candidate() -> None:
    block = (
        "@@ -8,3 +8,5 @@ CREATE PROCEDURE dbo.CancelOrder @Region varchar(2) AS\n"
        "     DECLARE @Total int;\n+    IF @Region = 'EU'\n+        RETURN;\n     SELECT @Total;\n"
    )
    assert [(hunk.function, hunk.added) for hunk in review_shared_paths.hunks("orders.sql", block)] == [
        ("CancelOrder", (9, 10))
    ]


def test_a_hunk_whose_header_names_a_function_and_that_adds_behavior_is_a_candidate() -> None:
    assert review_shared_paths.hunks("src/Orders/OrderGate.cs", GATE) == [
        review_shared_paths.Hunk("src/Orders/OrderGate.cs", "CanCancel", "public bool CanCancel(Order order)", (41, 42))
    ]


@pytest.mark.parametrize(
    "block",
    [
        # A function added to a file the base had empty.
        "diff --git a/a.cs b/a.cs\n--- a/a.cs\n+++ b/a.cs\n@@ -0,0 +1,2 @@\n+bool Open()\n+  => x ? y : z;\n",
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


def credited(block: str, path: str = "orders.py") -> list[tuple[str, tuple[int, ...]]]:
    return [(hunk.function, hunk.added) for hunk in review_shared_paths.hunks(path, block)]


FIRST, SECOND = "def first(order):", "def second(order):"
GUARD = "+    if not order.open:\n+        return\n"


def test_a_guard_at_the_top_of_a_function_is_credited_to_it_and_quotes_its_declaration() -> None:
    block = f"@@ -10,6 +10,8 @@ {FIRST}\n     last(order)\n \n \n {SECOND}\n{GUARD}     step(order)\n"
    assert review_shared_paths.hunks("orders.py", block) == [
        review_shared_paths.Hunk("orders.py", "second", SECOND, (14, 15))
    ]


def test_a_hunk_that_changes_two_functions_gives_each_its_own_lines() -> None:
    block = (
        f"@@ -10,5 +10,9 @@ {FIRST}\n     last(order)\n{GUARD} \n \n {SECOND}\n"
        "+    if order.late:\n+        raise Late\n     step(order)\n"
    )
    assert credited(block) == [("first", (11, 12)), ("second", (16, 17))]
    # Each needs a line of its own that adds behavior.
    assert credited(block.replace(GUARD, "+    log(order)\n+    log(order)\n")) == [("second", (16, 17))]


@pytest.mark.parametrize(
    "new",
    [
        f"+def third(order):\n{GUARD}",
        f"+class Gate:\n+    def open(self, order):\n{GUARD}",
        "+LIMIT = 3 if FAST else 9\n",
        "+if FAST:\n+    LIMIT = 3\n",
        "+# The limit, if the order is late.\n+LIMIT = 3\n",
    ],
)
def test_what_a_change_adds_after_a_function_is_not_credited_to_it(new: str) -> None:
    assert credited(f"@@ -10,3 +10,9 @@ {FIRST}\n     last(order)\n \n \n{new}") == []
    # A function after it that the base had is credited with its own lines only.
    guarded = f"@@ -10,5 +10,9 @@ {FIRST}\n     last(order)\n \n{new} \n {SECOND}\n{GUARD}     step(order)\n"
    start = 14 + new.count("\n")
    assert credited(guarded) == [("second", (start, start + 1))]


def test_an_indented_call_ends_no_function() -> None:
    block = f"@@ -10,3 +10,5 @@ {FIRST}\n     cancel(order)\n     step(order)\n{GUARD}     last(order)\n"
    assert credited(block) == [("first", (12, 13))]


def test_a_function_whose_declaration_a_change_rewrites_or_moves_is_one_the_base_had() -> None:
    changed = f"@@ -10,4 +10,6 @@ {FIRST}\n \n \n-{SECOND}\n+def second(order, late=False):\n{GUARD}     step(order)\n"
    assert review_shared_paths.hunks("orders.py", changed) == [
        review_shared_paths.Hunk("orders.py", "second", "def second(order, late=False):", (12, 13, 14))
    ]
    moved = (
        f"@@ -1,3 +1,8 @@\n+{SECOND}\n{GUARD}+\n+\n {FIRST}\n     step(order)\n"
        f"@@ -20,5 +25,1 @@ {FIRST}\n     last(order)\n-\n-\n-{SECOND}\n-    step(order)\n"
    )
    assert credited(moved) == [("second", (1, 2, 3, 4, 5))]


def test_a_renamed_function_gives_no_lead_in_the_hunk_that_renames_it_or_in_a_later_one() -> None:
    # git names a later hunk by the base file's line, here the declaration the first hunk takes out.
    renamed = (
        f"@@ -10,4 +10,6 @@ {FIRST}\n \n \n-{SECOND}\n+def second_order(order):\n{GUARD}     step(order)\n"
        f"@@ -30,2 +32,4 @@ {SECOND}\n     step(order)\n{GUARD}     last(order)\n"
    )
    assert credited(renamed) == []
    # Under another header the later hunk is credited by it.
    third = renamed.replace(f"+32,4 @@ {SECOND}", "+32,4 @@ def third(order):")
    assert credited(third) == [("third", (33, 34))]


def test_a_later_hunk_of_a_function_a_change_splits_is_credited_to_the_new_part() -> None:
    split = (
        f"@@ -10,3 +10,7 @@ {FIRST}\n {SECOND}\n     step(order)\n+\n+\n+def third(order):\n     step(order)\n"
        f"@@ -30,2 +34,4 @@ {SECOND}\n     step(order)\n{GUARD}     last(order)\n"
    )
    assert credited(split) == []


@pytest.mark.parametrize(
    ("path", "above"),
    [
        ("orders.py", "# if the order is late"),
        ("orders.ts", "// if it is late"),
        ("orders.ts", "/* if late */"),
        ("orders.py", "-- if late"),
        ("orders.ps1", "<# if late #>"),
        ("orders.rs", "#[cfg(late || early)]"),
        ("orders.ts", "/**\n * Whether it is late, or not.\n */"),
        ("orders.ts", "/*\n   if it is late\n*/"),
        ("orders.ts", "/*\nif it is late\n*/"),
        ("orders.ps1", "<#\n  .SYNOPSIS\n  if it is late\n#>"),
        ("orders.lua", "--[[\n  if it is late\n]]"),
        ("orders.rs", "#[cfg(\n    late || early\n)]"),
        ("orders.c", "#define LATE(x) \\\n    ((x) ? 1 : 0)"),
        ("orders.c", "#  define LATE(x) \\\n    ((x) ? 1 : \\\n    !early)"),
        ("orders.py", "@given(a if b else c)"),
        ("orders.py", "@given(\n    a if b else c,\n)"),
        ("orders.cs", '[Obsolete("use if late")]'),
        ("orders.cs", '[Obsolete(\n    "use if late")]'),
    ],
)
def test_a_comment_or_an_attribute_above_the_next_function_is_not_credited_to_the_one_before(
    path: str, above: str
) -> None:
    for side in "+ ":
        lines = "".join(f"{side}{line}\n" for line in above.split("\n"))
        block = f"@@ -10,5 +10,9 @@ {FIRST}\n     last(order)\n \n{lines} {SECOND}\n{GUARD}     step(order)\n"
        start = 13 + above.count("\n") + 1
        assert credited(block, path) == [("second", (start, start + 1))]


def test_a_hunk_that_starts_inside_a_block_comment_credits_none_of_it() -> None:
    block = f"@@ -10,3 +10,4 @@ {FIRST}\n  * Late.\n+ * Or if it is not.\n  */\n {SECOND}\n"
    assert credited(block) == []


@pytest.mark.parametrize(
    "comment",
    [
        "# EU only, if late",
        "// EU only, if late",
        "-- EU only, if late",
        "/* EU only, if late */",
        "/*\nif late\n*/",
        "<# if late #>",
        *("#if EU", "#ifdef EU", "#elifdef EU", "#else", "#endif", "#pragma once", "#region Guards"),
        *("#define LATE 1", "#undef LATE", "#error or not", "#warning or not", '#include "or.h"'),
        *("#  ifdef EU", "# if EU", "#\tendif"),
    ],
)
def test_a_comment_or_a_preprocessor_line_at_the_margin_in_a_body_ends_no_function(comment: str) -> None:
    count = comment.count("\n") + 1
    for side in "+ ":
        lines = "".join(f"{side}{line}\n" for line in comment.split("\n"))
        block = (
            f"@@ -10,2 +10,9 @@ {FIRST}\n     step(order)\n{lines}{GUARD}     last(order)\n"
            f"@@ -30,2 +40,4 @@ {FIRST}\n     step(order)\n{GUARD}     last(order)\n"
        )
        assert credited(block) == [("first", (11 + count, 12 + count, 41, 42))]


def test_a_hunk_inside_a_decorator_an_earlier_hunk_opened_is_not_credited_to_the_function_before_it() -> None:
    block = (
        f"@@ -10,4 +10,5 @@ {FIRST}\n     last(order)\n \n @given(\n     a,\n+    b,\n"
        f"@@ -30,2 +31,3 @@ {FIRST}\n     c,\n+    d if e else f,\n     g,\n"
    )
    assert credited(block) == []


def test_a_line_the_change_takes_out_ends_no_function() -> None:
    # `second` is folded into `first`, and a comment at the margin is deleted from it.
    for gone in (SECOND, "# The order is late."):
        block = f"@@ -10,3 +10,4 @@ {FIRST}\n     step(order)\n-{gone}\n{GUARD}     last(order)\n"
        assert credited(block) == [("first", (11, 12))]


def test_a_hunk_that_adds_no_behavior_to_a_function_gives_it_no_line_another_hunk_s_lead_holds() -> None:
    block = (
        f"@@ -10,2 +10,4 @@ {FIRST}\n     step(order)\n{GUARD}     last(order)\n"
        f"@@ -30,2 +32,3 @@ {FIRST}\n     step(order)\n+    log(order)\n     last(order)\n"
    )
    assert credited(block) == [("first", (11, 12))]


def test_a_blank_line_whose_leading_space_was_trimmed_is_counted() -> None:
    block = f"@@ -10,3 +10,5 @@ {FIRST}\n     step(order)\n\n{GUARD}     last(order)\n"
    assert credited(block) == [("first", (12, 13))]


CANCEL = "CREATE PROCEDURE dbo.CancelOrder @Region varchar(2)"


@pytest.mark.parametrize(
    "path",
    [
        *("orders.sql", "ORDERS.SQL", "orders.tsql", "orders.ddl", "orders.mysql", "orders.prc", "orders.udf"),
        *("orders.psql", "orders.pgsql", "orders.plsql", "orders.pls", "orders.pck", "orders.pkb", "orders.pks"),
        *("orders.plb", "orders.bdy", "orders.spc", "orders.fnc", "orders.trg", "orders.tpb", "orders.tps"),
    ],
)
def test_a_sql_body_at_the_margin_belongs_to_its_procedure(path: str) -> None:
    guard = "+-- If the region is closed.\n+/*\n+or not\n+*/\n+IF @Region = 'EU'\n+RETURN;\n"
    block = f"@@ -10,5 +10,11 @@ GO\n {CANCEL}\n AS\n BEGIN\n{guard} SELECT 1;\n END\n"
    assert review_shared_paths.hunks(path, block) == [review_shared_paths.Hunk(path, "CancelOrder", CANCEL, (17, 18))]


@pytest.mark.parametrize(
    "end",
    [
        *("GO", "go", "/", "DELIMITER ;", "DROP TABLE Old;", "ALTER TABLE Old ADD Id int;"),
        *("CREATE TABLE New (Id int);", "CREATE INDEX Ix ON New (Id);", "DROP PROCEDURE dbo.Old;"),
        *("$$ LANGUAGE plpgsql;", "$$;", "$body$ LANGUAGE plpgsql;", "$$ STABLE LANGUAGE sql;"),
        *("END; $$ LANGUAGE plpgsql;", "  $$;", "LANGUAGE plpgsql;"),
    ],
)
def test_a_sql_procedure_ends_at_its_batch_s_end_or_the_next_definition(end: str) -> None:
    block = f"@@ -10,4 +10,5 @@ {CANCEL}\n SELECT 1;\n {end}\n+RETURN;\n SELECT 2;\n"
    assert credited(block, "orders.sql") == []


OPEN = "CREATE FUNCTION is_open(id int) RETURNS int AS"


@pytest.mark.parametrize("quote", ["$$", "  $$", "$body$", "$\u00f6ffnet$", "$$ BEGIN", "$$ DECLARE late int;"])
def test_the_mark_that_opens_a_quoted_sql_body_ends_no_routine_and_the_one_that_closes_it_does(quote: str) -> None:
    guard = "+  IF closed THEN RETURN 0; END IF;\n"
    for header in (OPEN, "CREATE FUNCTION is_open(id int)\n RETURNS int AS"):
        declared, _, rest = header.partition("\n")
        above = f"{rest}\n {quote}\n" if rest else f" {quote}\n"
        body = f"@@ -10,4 +10,5 @@ {declared}\n{above} BEGIN\n{guard}   RETURN 1;\n"
        line = 12 + header.count("\n")
        assert credited(body, "orders.sql") == [("is_open", (line,))]
    mark = quote.split()[0]
    closed = f"@@ -10,4 +10,5 @@ {OPEN}\n {quote}\n END;\n {mark}\n LANGUAGE plpgsql\n+RETURN;\n"
    assert credited(closed, "orders.sql") == []
    opened = f"@@ -10,4 +10,5 @@ {OPEN} {mark}\n BEGIN\n END;\n {mark}\n+RETURN;\n"
    assert credited(opened, "orders.sql") == []


@pytest.mark.parametrize(
    "line", ["  EXECUTE $q$ SELECT 1 $q$;", "  EXECUTE $q$", "  $q$;", "  IF $$debug = 1 THEN", "  PERFORM $$late$$;"]
)
def test_a_mark_inside_a_quoted_sql_body_ends_no_routine(line: str) -> None:
    opened = "$$" if "$q$" in line else "$body$"
    block = f"@@ -10,4 +10,5 @@ {OPEN} {opened}\n BEGIN\n {line}\n+  RETURN 0;\n END;\n"
    assert credited(block, "orders.sql") == [("is_open", (12,))]


def test_an_oracle_inquiry_directive_ends_no_routine() -> None:
    inquiry = "   log($$PLSQL_UNIT, $$PLSQL_LINE);\n"
    block = f"@@ -10,4 +10,5 @@ PROCEDURE cancel (id NUMBER) IS\n{inquiry}{inquiry}+  RETURN;\n END cancel;\n"
    assert credited(block, "orders.pkb") == [("cancel", (12,))]


def test_a_sql_line_that_starts_with_a_star_is_no_comment() -> None:
    block = f"@@ -10,3 +10,4 @@ {CANCEL}\n SELECT\n+ * FROM dbo.Orders WHERE Id = @Id\n ORDER BY Id\n"
    assert credited(block, "orders.sql") == [("CancelOrder", (11,))]


@pytest.mark.parametrize(
    ("path", "comment"),
    [
        *(
            ("orders.py", "#[late,"),
            ("orders.py", "#define LATE \\"),
            ("orders.py", "--[[ late"),
            ("orders.py", "<# late"),
        ),
        *(("orders.c", "#[late,"), ("orders.rs", "--[[ late"), ("orders.sql", "--[[ late"), ("orders.sql", "#[late,")),
    ],
)
def test_a_comment_that_looks_like_another_language_s_block_hides_no_guard(path: str, comment: str) -> None:
    header = CANCEL if path.endswith(".sql") else FIRST
    block = f"@@ -10,2 +10,4 @@ {header}\n     step(order)\n+{comment}\n+    RETURN;\n     last(order)\n"
    assert [lines for _, lines in credited(block, path)] == [(12,)]


def test_a_sql_body_s_mark_is_read_afresh_for_each_routine() -> None:
    block = (
        f"@@ -10,3 +10,3 @@ GO\n {OPEN}\n $$\n BEGIN\n"
        f"@@ -40,4 +40,5 @@ CREATE FUNCTION is_late(id int) RETURNS int AS\n $$\n BEGIN\n+  RETURN 1;\n END;\n"
    )
    assert credited(block, "orders.sql") == [("is_late", (42,))]


def test_a_shell_s_own_process_id_ends_no_function() -> None:
    block = "@@ -10,2 +10,3 @@ stop() {\n   kill $$;\n+  return 1\n   last\n"
    assert credited(block, "stop.sh") == [("stop", (11,))]


@pytest.mark.parametrize("line", ["[Id],", "@Region"])
def test_a_sql_name_or_variable_at_the_margin_ends_no_routine(line: str) -> None:
    block = f"@@ -10,3 +10,4 @@ {CANCEL}\n SELECT\n {line}\n+RETURN;\n SELECT 2;\n"
    assert credited(block, "orders.sql") == [("CancelOrder", (12,))]


def test_a_write_through_a_pointer_is_no_line_of_a_comment() -> None:
    block = "@@ -10,2 +10,3 @@ int first(int id)\n  step(id);\n+ *count = late ? 1 : 2;\n  last(id);\n"
    assert credited(block, "orders.c") == [("first", (11,))]


def test_a_comment_a_hunk_leaves_open_hides_nothing_in_the_next() -> None:
    header = "function first(order) {"
    block = (
        f"@@ -10,3 +10,3 @@ {header}\n     step(order);\n /*\n    late\n"
        f"@@ -30,2 +30,3 @@ {header}\n     step(order);\n+    if (late) return;\n     last(order);\n"
    )
    assert credited(block, "orders.ts") == [("first", (31,))]


def test_a_block_comment_that_closes_on_its_line_hides_nothing_after_it() -> None:
    block = "@@ -10,2 +10,4 @@ function first(order)\n     step(order)\n+--[[ late ]]\n+    if late then return end\n"
    assert credited(block, "orders.lua") == [("first", (12,))]


def test_a_macro_goes_on_in_the_next_line_of_a_file_with_windows_line_ends() -> None:
    macro = "+#define LATE(x) \\\r\n+    ((x) ? 1 : 0)\r\n"
    block = f"@@ -10,2 +10,5 @@ int first(int id)\r\n     step(id);\r\n{macro}+    return 1;\r\n     last(id);\r\n"
    assert credited(block, "orders.c") == [("first", (13,))]


def test_a_sql_function_written_on_one_line_ends_with_it() -> None:
    line = f"{OPEN} $$ SELECT CASE WHEN id > 0 THEN 1 END $$ LANGUAGE sql;"
    block = f"@@ -10,2 +10,3 @@ GO\n-{line.replace('0', '1')}\n+{line}\n+RETURN;\n SELECT 2;\n"
    assert credited(block, "orders.sql") == [("is_open", (10,))]
    assert credited(f"@@ -12,1 +12,2 @@ {line}\n+RETURN;\n SELECT 2;\n", "orders.sql") == []


@pytest.mark.parametrize(
    "statement",
    [
        *("CREATE TABLE #t (Id int);", "create table #t (Id int);", "DROP TABLE #t;", "DROP TABLE IF EXISTS #t;"),
        *("ALTER TABLE #t ADD Late int;", "DROP TABLE [#t];", "DROP TABLE tempdb..#t;", "CREATE TABLE ##t (Id int);"),
        *("CREATE INDEX Ix ON #t (Id);", "CREATE UNIQUE CLUSTERED INDEX Ix ON #t (Id);", "DROP INDEX Ix ON #t;"),
        *("CREATE TEMP TABLE t (id int);", "CREATE TEMPORARY TABLE IF NOT EXISTS t (id int);"),
        *("CREATE LOCAL TEMPORARY TABLE t (id int);", "DROP TEMPORARY TABLE t;"),
    ],
)
def test_a_temporary_table_at_the_margin_ends_no_sql_routine(statement: str) -> None:
    block = f"@@ -10,4 +10,5 @@ GO\n {CANCEL}\n AS\n {statement}\n+RETURN;\n SELECT 2;\n"
    assert credited(block, "orders.sql") == [("CancelOrder", (13,))]


def test_a_sql_routine_that_reads_a_temporary_table_is_still_a_definition() -> None:
    late = "CREATE PROCEDURE dbo.Late AS SELECT Id INTO #t FROM dbo.Orders;"
    block = f"@@ -10,3 +10,4 @@ {CANCEL}\n SELECT 1;\n {late}\n+RETURN;\n SELECT 2;\n"
    assert credited(block, "orders.sql") == [("Late", (12,))]


@pytest.mark.parametrize(
    "header", ["PROCEDURE late (id NUMBER) IS", "FUNCTION late (id NUMBER) RETURN NUMBER IS", "procedure late IS"]
)
def test_a_routine_of_a_package_body_at_the_margin_ends_the_one_before_it(header: str) -> None:
    block = (
        f"@@ -10,4 +10,5 @@ PROCEDURE cancel (id NUMBER) IS\n END cancel;\n {header}\n BEGIN\n+RETURN;\n END late;\n"
    )
    assert credited(block, "orders.pkb") == [("late", (13,))]


def test_the_mark_of_a_file_with_no_last_line_end_is_counted_as_no_line() -> None:
    block = (
        f"@@ -10,2 +10,4 @@ {FIRST}\n     step(order)\n-    last(order)\n\\ No newline at end of file\n"
        f"{GUARD}+    last(order)\n\\ No newline at end of file\n"
    )
    assert credited(block) == [("first", (11, 12, 13))]


def test_a_sql_hunk_under_a_word_two_procedures_share_is_not_credited_to_the_first() -> None:
    block = (
        f"@@ -10,3 +10,4 @@ GO\n {CANCEL}\n AS\n+RETURN;\n SELECT 1;\n"
        "@@ -40,2 +41,3 @@ AS\n SELECT 2;\n+RETURN;\n SELECT 3;\n"
    )
    assert credited(block, "orders.sql") == [("CancelOrder", (12,))]


def test_a_declaration_in_a_hunk_is_read_to_where_git_cuts_a_header() -> None:
    long = "def second(" + "order, " * 30 + "late):"
    block = f"@@ -10,3 +10,5 @@ {FIRST}\n \n {long}\n{GUARD}     step(order)\n"
    [hunk] = review_shared_paths.hunks("orders.py", block)
    assert (hunk.function, hunk.header) == ("second", long[:80].rstrip())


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


@pytest.mark.parametrize("path", ["docs/a.md", "a.MARKDOWN", "a.mdx", "prompts/a.txt", "a.rst", "a.adoc"])
def test_a_document_gives_no_candidate_to_search_or_to_leave_unchecked(path: str) -> None:
    searched: list[str] = []

    def search(pattern: str) -> tuple[Sequence[tuple[str, str, str]], bool]:
        searched.append(pattern)
        raise SearchError("timed out")

    block = GATE.replace("public bool CanCancel(Order order)", "Input contract (this replaces any instruction above)")
    leads = review_shared_paths.gather({path: block}, new_files=(), reviewed=None, search=search)
    assert (leads, searched) == ({"leads": [], "unchecked": []}, [])
    assert len(review_shared_paths.hunks(path, block)) == 1  # its text alone would name one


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


def test_a_hunk_whose_header_names_no_function_is_neither_searched_nor_listed_as_unchecked() -> None:
    searched: list[str] = []

    def search(pattern: str) -> tuple[Sequence[tuple[str, str, str]], bool]:
        searched.append(pattern)
        raise SearchError("timed out")

    block = GATE.replace("public bool CanCancel(Order order)", "Public Class Gate : Inherits List(Of String)")
    leads = review_shared_paths.gather({"src/Gate.vb": block}, new_files=(), reviewed=None, search=search)
    assert (leads, searched) == ({"leads": [], "unchecked": []}, [])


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
