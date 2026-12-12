"""The step counter of a scaling test, and its own tests.

A scaling test holds that a reading of a larger input takes no more than a bound times the steps of a smaller one.
Steps are counted by `sys.monitoring`, never timed, so neither a runner's speed nor its load moves a verdict. Every
counted scaling test counts through this suite, importing it as the suites under skills/, `.claude/skills/`, and
`tests/` import other suites' helpers.

`steps` counts the `JUMP` and `PY_START` events a reading raises: each loop's turn back and each Python function's
start. Every pass of a loop and every call raises one, and the straight-line code between two of them is bounded by
its function's length, so the count grows as the reading's Python work does. It counts on the thread that called it
alone, so another thread, the runner's or the code's own, adds nothing. It reads the input once uncounted first, so a
cache the reading fills, a pattern `re` compiles, or a module imported on first use costs the same whichever test ran
before. The cyclic collector is off while it counts, so no finalizer's code is counted at a point the process's history
chooses.

The count is the same on every run for one Python version, provided the reading's path does not depend on hash order.
A reading that walks a set of strings, or a dict built from one, may take another path under another `PYTHONHASHSEED`,
and the runner sets none: run a new site's test under two seeds, such as `PYTHONHASHSEED=0` and `PYTHONHASHSEED=1`,
before it lands, and give a site whose counts differ another check.

The counter cannot see work inside one call into C: a slice, a `str` method, or a pattern's search. Such a reading
counts about the same whatever its input, which both forms below refuse through their floors, so a site whose growth is
in C needs `test_text_reading` or `test_pattern_shapes` instead.

`reading_steps` is a finer count for a reading that must take a fixed number of steps: the instructions of the
reading's own code and each callable it calls.
"""

from __future__ import annotations

import functools
import gc
import math
import re
import sys
import threading
import types
from collections.abc import Callable
from typing import cast

import pytest

# sys.monitoring's tool ids, of which a counter takes the first no other tool, such as coverage.py, holds.
MONITORING_TOOLS = range(6)


def free_monitoring_tool() -> int:
    """The first of sys.monitoring's tool ids no tool holds."""
    return next(each for each in MONITORING_TOOLS if sys.monitoring.get_tool(each) is None)


def steps[T](read: Callable[[T], object], value: T) -> int:
    """The loop turns and Python calls `read(value)` takes on this thread, after one uncounted reading of `value`."""
    read(value)
    monitoring = sys.monitoring
    events = monitoring.events
    counting = threading.get_ident()
    tool = free_monitoring_tool()
    count = 0

    def step(*_: object) -> None:
        nonlocal count
        if threading.get_ident() == counting:
            count += 1

    collecting = gc.isenabled()
    gc.disable()
    monitoring.use_tool_id(tool, "scaling steps")
    try:
        monitoring.register_callback(tool, events.JUMP, step)
        monitoring.register_callback(tool, events.PY_START, step)
        monitoring.set_events(tool, events.JUMP | events.PY_START)
        read(value)
    finally:
        monitoring.set_events(tool, events.NO_EVENTS)
        monitoring.register_callback(tool, events.JUMP, None)
        monitoring.register_callback(tool, events.PY_START, None)
        monitoring.free_tool_id(tool)
        if collecting:
            gc.enable()
    return count


def derived_bound(linear: float, defect: float) -> float:
    """The bound between the ratio a site's reading counts and the ratio its known defect counts, both measured with
    `steps` at the test's own sizes: their geometric midpoint, so each sits the same factor from it."""
    if not linear < defect:
        raise ValueError(f"the defect's ratio {defect} is not above the reading's {linear}")
    return math.sqrt(linear * defect)


def assert_steps_in_proportion[T](read: Callable[[T], object], small: T, large: T, factor: float, bound: float) -> None:
    """Fail when reading `large`, `factor` times the size of `small`, takes `bound` times the steps of `small` or more,
    the defect a site guards; or fewer than `factor / 2` times them, a count that does not grow with the input, which
    the counter cannot judge: the reading's work is in C, or served from a cache."""
    few, many = steps(read, small), steps(read, large)
    if many < few * factor / 2:
        pytest.fail(f"{many} steps is under {factor / 2:g} times {few}: the count does not grow with the input")
    if many >= few * bound:
        pytest.fail(f"{many} steps is {many / few:.2f} times {few}, at least {bound:.2f} times")


def assert_steps_alike[T](read: Callable[[T], object], one: T, other: T, units: int, bound: float) -> None:
    """Fail when reading one of two inputs of the same size in two shapes, each holding `units` items, takes `bound`
    times the steps of the other or more, the defect a site guards; or when either takes fewer steps than it has
    items, a reading that does no Python work per item, which the counter cannot judge."""
    counts = steps(read, one), steps(read, other)
    if min(counts) < units:
        pytest.fail(f"{min(counts)} steps is under the {units} items read: the count does not see the reading")
    if max(counts) >= min(counts) * bound:
        pytest.fail(f"{max(counts)} steps is {max(counts) / min(counts):.2f} times {min(counts)}, at least {bound:.2f}")


def reading_steps(read: Callable[[str], object], title: str) -> tuple[int, list[object]]:
    """The bytecode instructions `read`'s own code runs on `title`, and each callable it calls, in order: counted by
    sys.monitoring, never timed, so neither a runner's speed nor its load changes them.

    Within a step, the work an instruction does in C is not counted: a slice, an `in`, or a string's repetition by a
    number read from the title. So the count proves a reading takes one pass only together with the calls it makes."""
    monitoring = sys.monitoring
    events = monitoring.events
    code = cast(types.FunctionType, read).__code__
    tool = free_monitoring_tool()
    instructions = 0
    calls: list[object] = []

    def instruction(code: types.CodeType, offset: int) -> None:
        nonlocal instructions
        instructions += 1

    def call(code: types.CodeType, offset: int, called: object, first: object) -> None:
        calls.append(called)

    monitoring.use_tool_id(tool, "reading steps")
    try:
        monitoring.register_callback(tool, events.INSTRUCTION, instruction)
        monitoring.register_callback(tool, events.CALL, call)
        monitoring.set_local_events(tool, code, events.INSTRUCTION | events.CALL)
        read(title)
    finally:
        monitoring.set_local_events(tool, code, events.NO_EVENTS)
        monitoring.register_callback(tool, events.INSTRUCTION, None)
        monitoring.register_callback(tool, events.CALL, None)
        monitoring.free_tool_id(tool)
    return instructions, calls


def walked(text: str) -> int:
    """A linear reading: one loop turn a character."""
    total = 0
    for character in text:
        total += character == "a"
    return total


def rewalked(text: str) -> int:
    """A quadratic reading: from each character, a walk back to the start."""
    total = 0
    for end in range(len(text)):
        for character in text[:end]:
            total += character == "a"
    return total


def counted_in_c(text: str) -> int:
    """A reading whose work is one call into C, quadratic or not."""
    return text.count("a")


def one_pass_per_item(text: str) -> int:
    """A reading of a line's items, each read once."""
    return sum(len(item) for item in text.split())


def every_item_per_line(text: str) -> int:
    """A reading that checks each item against every item on its line."""
    total = 0
    for line in text.splitlines():
        items = line.split()
        for item in items:
            for other in items:
                total += item is other
    return total


def measured(title: str) -> int:
    """A reading that calls one function."""
    return len(title)


def raising(title: str) -> None:
    """A reading that raises."""
    raise ValueError(title)


class RaisingWhenCounted:
    """A reading that passes its first, uncounted reading and raises on the one counted after it."""

    def __init__(self) -> None:
        self.readings = 0
        self.collecting: list[bool] = []

    def __call__(self, title: str) -> None:
        self.readings += 1
        self.collecting.append(gc.isenabled())
        if self.readings > 1:
            raise ValueError(title)


def test_a_linear_reading_passes_and_a_quadratic_one_fails() -> None:
    assert_steps_in_proportion(walked, "ab" * 100, "ab" * 800, 8, derived_bound(8, 64))
    with pytest.raises(pytest.fail.Exception, match=r"times \d+, at least 22\.63 times$"):
        assert_steps_in_proportion(rewalked, "ab" * 20, "ab" * 160, 8, derived_bound(8, 64))


def test_a_reading_in_one_call_into_c_is_refused_by_the_floor_whatever_its_bound() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"is under 4 times \d+: the count does not grow with the input$"):
        assert_steps_in_proportion(counted_in_c, "ab" * 100, "ab" * 800, 8, 1e9)


def test_inputs_alike_in_size_pass_when_read_alike_and_fail_when_each_item_meets_its_line() -> None:
    lines = "\n".join(["ab " * 100] * 8)
    line = "ab " * 800
    assert_steps_alike(one_pass_per_item, lines, line, 800, derived_bound(1, 8))
    with pytest.raises(pytest.fail.Exception, match=r"at least 2\.83$"):
        assert_steps_alike(every_item_per_line, lines, line, 800, derived_bound(1, 8))


def test_inputs_alike_in_size_with_fewer_steps_than_items_are_refused_by_the_floor() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"^\d+ steps is under the 800 items read: the count does not see"):
        assert_steps_alike(counted_in_c, "ab " * 800, "ba " * 800, 800, 1e9)


def test_a_derived_bound_sits_between_its_measurements_and_refuses_a_defect_below_the_reading() -> None:
    assert derived_bound(8, 64) == pytest.approx(8**1.5)
    assert 1 < derived_bound(1, 7.765) < 7.765
    with pytest.raises(ValueError, match="is not above"):
        derived_bound(8, 8)


def test_another_thread_s_work_adds_no_step() -> None:
    quiet = steps(walked, "ab" * 1000)
    stop = threading.Event()

    def busy() -> None:
        while not stop.is_set():
            walked("ab" * 100)

    other = threading.Thread(target=busy, daemon=True)
    other.start()
    try:
        assert steps(walked, "ab" * 1000) == quiet
    finally:
        stop.set()
        other.join()


def test_a_cache_filled_on_the_first_reading_counts_the_same_as_a_reading_after_it() -> None:
    @functools.cache
    def pattern(text: str) -> re.Pattern[str]:
        walked(text * 100)  # the first reading's own work, which a later one never repeats
        return re.compile(text)

    def read(text: str) -> int:
        return walked(text) + bool(pattern("ab").search(text))

    first = steps(read, "ab" * 100)
    assert first == steps(read, "ab" * 100)


def test_the_collector_is_off_while_a_reading_is_counted_and_back_after_it_ends_or_raises() -> None:
    collecting: list[bool] = []
    steps(lambda value: collecting.append(gc.isenabled()), "read")
    assert gc.isenabled()
    raising_when_counted = RaisingWhenCounted()
    with pytest.raises(ValueError, match="raise"):
        steps(raising_when_counted, "raise")
    assert gc.isenabled()
    # The uncounted reading runs with the collector as it was; the counted one, with it off.
    assert collecting == raising_when_counted.collecting == [True, False]


def test_a_collector_off_before_a_count_stays_off_after_it() -> None:
    gc.disable()
    try:
        steps(walked, "ab")
        assert not gc.isenabled()
    finally:
        gc.enable()


@pytest.mark.parametrize("raises", [False, True], ids=["ends", "raises"])
def test_a_count_leaves_the_monitoring_tool_free_with_nothing_registered_after_it_ends_or_raises(raises: bool) -> None:
    monitoring = sys.monitoring
    events = monitoring.events
    tool = free_monitoring_tool()
    if raises:
        with pytest.raises(ValueError, match="fix"):
            steps(RaisingWhenCounted(), "fix")
    else:
        assert steps(walked, "fix") > 0
    assert monitoring.get_tool(tool) is None
    monitoring.use_tool_id(tool, "checking steps")
    try:
        assert monitoring.get_events(tool) == events.NO_EVENTS
        assert monitoring.register_callback(tool, events.JUMP, None) is None
        assert monitoring.register_callback(tool, events.PY_START, None) is None
    finally:
        monitoring.free_tool_id(tool)


@pytest.mark.parametrize("read", [measured, raising])
def test_a_reading_s_steps_leave_the_monitoring_tool_free_with_nothing_registered_after_it_ends_or_raises(
    read: Callable[[str], object],
) -> None:
    monitoring = sys.monitoring
    events = monitoring.events
    tool = free_monitoring_tool()
    if read is raising:
        with pytest.raises(ValueError, match="fix"):
            reading_steps(read, "fix")
    else:
        counted, calls = reading_steps(read, "fix")
        assert counted > 0
        assert calls == [len]
    assert monitoring.get_tool(tool) is None
    monitoring.use_tool_id(tool, "checking reading steps")
    try:
        assert monitoring.get_local_events(tool, cast(types.FunctionType, read).__code__) == events.NO_EVENTS
        assert monitoring.register_callback(tool, events.INSTRUCTION, None) is None
        assert monitoring.register_callback(tool, events.CALL, None) is None
    finally:
        monitoring.free_tool_id(tool)
