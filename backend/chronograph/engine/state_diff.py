"""Structural JSON state diffing and deep-merge utilities for time-travel checkpoints."""

from __future__ import annotations

import copy
from typing import Any

from chronograph.schemas.run import StateChangeRead, StateDiffRead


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
        elif before[key] != after[key]:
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
