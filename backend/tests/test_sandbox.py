"""Security & functional unit tests for SafeExpressionEvaluator AST sandbox."""

from __future__ import annotations

import pytest

from chronograph.domain.errors import SandboxViolationError
from chronograph.engine.sandbox import SafeExpressionEvaluator, render_template


def test_sandbox_evaluates_whitelisted_comparisons_and_math() -> None:
    ev = SafeExpressionEvaluator()
    state = {"risk": 72, "threshold": 50, "files": ["a.py", "b.py", "c.py"], "env": "Prod"}
    expr = "state['risk'] >= state['threshold'] and len(state['files']) == 3"
    assert ev.evaluate(expr, state) is True
    assert ev.evaluate("round((state['risk'] + 8) / 2, 1)", state) == 40.0
    assert ev.evaluate("lower(state['env']) == 'prod'", state) is True
    assert ev.evaluate("upper(state['env']) == 'PROD'", state) is True
    assert ev.evaluate("contains(state['files'], 'b.py')", state) is True
    assert ev.evaluate("min([10, state['risk'], 5]) + max([1, 4])", state) == 9
    assert ev.evaluate("sum([1, 2, 3])", state) == 6


def test_sandbox_blocks_dunder_attribute_escape() -> None:
    ev = SafeExpressionEvaluator()
    payloads = [
        "state.__class__.__base__.__subclasses__()",
        "''.__class__.__mro__",
        "state.__dict__",
    ]
    for expr in payloads:
        with pytest.raises(SandboxViolationError):
            ev.evaluate(expr, {"a": 1})


def test_sandbox_blocks_dangerous_calls() -> None:
    ev = SafeExpressionEvaluator()
    payloads = [
        "__import__('os').system('echo pwned')",
        "eval('1 + 1')",
        "exec('x = 1')",
        "open('/etc/passwd')",
        "getattr(state, '__class__')",
    ]
    for expr in payloads:
        with pytest.raises(SandboxViolationError):
            ev.evaluate(expr, {"a": 1})


def test_sandbox_blocks_lambda_and_comprehensions() -> None:
    ev = SafeExpressionEvaluator()
    with pytest.raises(SandboxViolationError):
        ev.evaluate("(lambda x: x + 1)(5)", {})
    with pytest.raises(SandboxViolationError):
        ev.evaluate("[x for x in state['items']]", {"items": [1, 2]})


def test_sandbox_blocks_import_statements() -> None:
    ev = SafeExpressionEvaluator()
    with pytest.raises(SandboxViolationError):
        ev.evaluate("import os", {})
    with pytest.raises(SandboxViolationError):
        ev.evaluate("from os import system", {})


def test_sandbox_blocks_unknown_identifiers() -> None:
    ev = SafeExpressionEvaluator()
    with pytest.raises(SandboxViolationError):
        ev.evaluate("secret_var + 1", {"secret_var": 5})


def test_render_template_safely_interpolates_nested_state() -> None:
    rendered = render_template(
        "PR #{pr_number} by {meta.author} ({missing_key})",
        {"pr_number": 42, "meta": {"author": "alex"}},
    )
    assert rendered == "PR #42 by alex ({missing_key})"


def test_sandbox_in_and_not_in_handle_none_container() -> None:
    ev = SafeExpressionEvaluator()
    assert ev.evaluate("'x' in state['missing']", {}) is False
    assert ev.evaluate("'x' not in state['missing']", {}) is True
    assert ev.evaluate("'ok' in state['tags']", {"tags": ["ok", "done"]}) is True
    assert ev.evaluate("1 in 42", {}) is False
    assert ev.evaluate("1 not in 42", {}) is True
    assert ev.evaluate("42 in '420'", {}) is True
