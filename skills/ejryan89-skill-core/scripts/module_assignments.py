"""Which module-level statements assign one name and nothing else, for the readers that take a table from a
module's syntax tree without running it and refuse every other place the module may change it: validation's PENDING
table (tests/validation/known_failures.py), audit-repository's runtime catalogue, audit-ai-config's generator
scope, audit-skill's RUNS_REPOSITORY_CODE, and runtime_support's WRITES_OUTSIDE_WORKSPACE. validation_support's
module_allowance, which reads the `*_ALLOWED` sanctions, keeps a reader of its own; this module only says which
statements assign one name, which names any assignment or type statement binds, so a reader can refuse a name bound
twice or in any other form, and the reason a module states under one name.
"""

from __future__ import annotations

import ast


def sole_assignment(node: ast.stmt) -> tuple[ast.Name, ast.expr] | None:
    """The one name a module-level statement assigns, with its value, when it assigns one name and nothing else: a
    plain assignment with one target, or an annotated assignment with a value; None for any other statement, a chained
    or unpacking assignment among them."""
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0], node.value
    if isinstance(node, ast.AnnAssign) and node.value is not None and isinstance(node.target, ast.Name):
        return node.target, node.value
    return None


def assigned_names(node: ast.stmt) -> list[str]:
    """Each name an assignment statement binds, in any form: every target of a chained assignment, each name an
    unpacking binds, through a tuple, a list, or a starred item, an augmented assignment's, an annotation's with or
    without a value, and a type statement's, which binds its name as an assignment does; [] for any other statement,
    and for an attribute or a subscript target."""
    if isinstance(node, ast.TypeAlias):
        return [node.name.id]
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign | ast.AugAssign):
        targets = [node.target]
    else:
        return []
    return [
        stored.id
        for target in targets
        for stored in ast.walk(target)
        if isinstance(stored, ast.Name) and isinstance(stored.ctx, ast.Store)
    ]


def stated_reason(tree: ast.Module, name: str) -> str | None:
    """The reason a module states under `name`: the text one top-level statement assigns to it alone; None where the
    module's top level never binds the name, binds it twice or in any other form, or gives it anything but one
    non-blank string literal."""
    binding = [node for node in tree.body if name in assigned_names(node)]
    if len(binding) != 1 or (assignment := sole_assignment(binding[0])) is None:
        return None
    value = assignment[1]
    stated = value.value if isinstance(value, ast.Constant) else None
    return stated if isinstance(stated, str) and stated.strip() else None
