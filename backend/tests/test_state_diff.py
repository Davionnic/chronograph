"""Unit tests for strict JSON state diffing and deep merging."""

from __future__ import annotations

from chronograph.engine.state_diff import compute_state_diff, deep_merge


def test_compute_state_diff_distinguishes_bool_from_int() -> None:
    diff = compute_state_diff(
        {"flag": False, "count": 1, "nested": {"ok": True}, "same": 42},
        {"flag": 0, "count": True, "nested": {"ok": 1}, "same": 42},
    )
    assert diff.added == {}
    assert diff.removed == {}
    assert set(diff.changed.keys()) == {"flag", "count", "nested"}
    assert diff.changed["flag"].before is False
    assert diff.changed["flag"].after == 0
    assert diff.changed["count"].before == 1
    assert diff.changed["count"].after is True


def test_deep_merge_preserves_inputs() -> None:
    base = {"a": {"x": 1, "y": 2}, "b": [1, 2]}
    patch = {"a": {"y": 9, "z": 3}, "c": True}
    merged = deep_merge(base, patch)
    assert merged == {"a": {"x": 1, "y": 9, "z": 3}, "b": [1, 2], "c": True}
    assert base["a"]["y"] == 2
