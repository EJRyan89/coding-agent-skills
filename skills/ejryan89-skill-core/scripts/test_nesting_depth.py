"""Regression tests for the one bound on how deep a reader descends."""

from __future__ import annotations

import contextlib
import gc
import sys
import unittest
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nesting_depth


class Refused(ValueError):
    """The caller's own error, which the check raises as given."""


def chain(levels: int) -> object:
    """A list nested `levels` deep, built without recursing."""
    value: list[object] = []
    for _ in range(levels - 1):
        value = [value]
    return value


def items(node: object) -> list[object]:
    return node if isinstance(node, list) else []


class DeeperTests(unittest.TestCase):
    def test_the_limit_is_a_hundred_levels(self) -> None:
        # A pinned contract value: json_reader, xml_reader, and every recursive parser of text share it.
        self.assertEqual(100, nesting_depth.DEPTH_LIMIT)

    def test_each_level_up_to_the_limit_is_entered(self) -> None:
        for depth, entered in ((0, 1), (1, 2), (98, 99), (99, 100)):
            with self.subTest(depth=depth):
                self.assertEqual(entered, nesting_depth.deeper(depth, Refused("unused")))

    def test_a_level_past_the_limit_raises_the_callers_own_error(self) -> None:
        for depth in (100, 101, 5000):
            with self.subTest(depth=depth):
                error = Refused(f"nested past {depth}")
                with self.assertRaises(Refused) as raised:
                    nesting_depth.deeper(depth, error)
                self.assertIs(error, raised.exception)

    def test_the_error_it_raises_is_freed_once_its_caller_lets_go_of_it_without_the_cyclic_collector(self) -> None:
        # The check's frame held the error it raised, and the error's traceback held that frame, so each refusal kept
        # every frame it passed through until the cyclic collector ran: a reader that refuses thousands of times
        # while that collector is off, as a scaling test times it, held gigabytes.
        collecting = gc.isenabled()
        gc.disable()
        try:
            error = Refused("nested past the limit")
            held = weakref.ref(error)
            with contextlib.suppress(Refused):
                nesting_depth.deeper(nesting_depth.DEPTH_LIMIT, error)
            del error
            self.assertIsNone(held())
        finally:
            if collecting:
                gc.enable()


class NestsPastTests(unittest.TestCase):
    def test_a_value_at_the_limit_does_not_nest_past_it_and_one_level_more_does(self) -> None:
        self.assertFalse(nesting_depth.nests_past(chain(100), items))
        self.assertTrue(nesting_depth.nests_past(chain(101), items))

    def test_a_python_tree_is_measured_against_its_own_limit_of_two_hundred_levels(self) -> None:
        # A pinned contract value: python_reader passes it, since a tree nests one level for each link of a chain.
        self.assertEqual(200, nesting_depth.TREE_DEPTH_LIMIT)
        self.assertFalse(nesting_depth.nests_past(chain(200), items, nesting_depth.TREE_DEPTH_LIMIT))
        self.assertTrue(nesting_depth.nests_past(chain(201), items, nesting_depth.TREE_DEPTH_LIMIT))
        self.assertTrue(nesting_depth.nests_past(chain(101), items))

    def test_a_leaf_is_level_one(self) -> None:
        self.assertFalse(nesting_depth.nests_past("leaf", items))

    def test_the_deepest_branch_counts_wherever_it_sits(self) -> None:
        self.assertTrue(nesting_depth.nests_past(["a", chain(100), "b"], items))
        self.assertFalse(nesting_depth.nests_past(["a", chain(99), chain(99)], items))

    def test_a_value_nested_past_the_recursion_limit_is_measured(self) -> None:
        self.assertTrue(nesting_depth.nests_past(chain(sys.getrecursionlimit() * 10), items))

    def test_a_value_that_holds_itself_is_measured_down_to_the_repeat(self) -> None:
        # A writer names the cycle itself; the walk neither loops nor reads the repeat as a level past the limit.
        loop: list[object] = []
        loop.append(loop)
        self.assertFalse(nesting_depth.nests_past(loop, items))
        deep_loop = chain(100)
        innermost = deep_loop
        while items(innermost):
            innermost = items(innermost)[0]
        assert isinstance(innermost, list)
        innermost.append(deep_loop)
        self.assertFalse(nesting_depth.nests_past(deep_loop, items))
        self.assertTrue(nesting_depth.nests_past([deep_loop], items))

    def test_a_node_reached_twice_without_a_cycle_is_measured_at_each_place(self) -> None:
        shared = chain(99)
        self.assertFalse(nesting_depth.nests_past([shared, shared], items))
        self.assertTrue(nesting_depth.nests_past([shared, [shared]], items))
