"""Structural JSON state diffing and deep-merge utilities for time-travel checkpoints."""

from __future__ import annotations

import copy
from typing import Any

from chronograph.schemas.run import StateChangeRead, StateDiffRead


def _json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values strictly so bools do not equal ints (e.g. True != 1)."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[k], right[k]) for k in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return bool(left == right)


def compute_state_diff(before: dict[str, Any], after: dict[str, Any]) -> StateDiffRead:
    """Compute top-level added, removed, and mutated keys between two checkpoint states."""
    added: dict[str, Any] = {}
    removed: dict[str, Any] = {}
    changed: dict[str, StateChangeRead] = {}

    all_keys = sorted(set(before.keys()) | set(after.keys()))
    for key in all_keys:
        in_before = key in before
        in_after = key in after
        if not in_before and in_after:
            added[key] = copy.deepcopy(after[key])
        elif in_before and not in_after:
            removed[key] = copy.deepcopy(before[key])
        elif not _json_equal(before[key], after[key]):
            changed[key] = StateChangeRead(
                before=copy.deepcopy(before[key]),
                after=copy.deepcopy(after[key]),
            )

    return StateDiffRead(added=added, removed=removed, changed=changed)


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-merged copy of base updated recursively with patch values."""
    result = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result
