"""Safe AST expression evaluator and template renderer without Python eval()."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from typing import Any

from chronograph.domain.errors import SandboxViolationError


def _safe_lower(value: Any) -> str:
    return str(value).lower()


def _safe_upper(value: Any) -> str:
    return str(value).upper()


def _safe_contains(container: Any, item: Any) -> bool:
    if container is None:
        return False
    if isinstance(container, str):
        return str(item) in container
    try:
        return item in container
    except TypeError:
        return False


def _safe_startswith(value: Any, prefix: Any) -> bool:
    return str(value).startswith(str(prefix))


def _safe_endswith(value: Any, suffix: Any) -> bool:
    return str(value).endswith(str(suffix))


def _safe_get(mapping: Any, key: Any, default: Any = None) -> Any:
    if isinstance(mapping, dict):
        return mapping.get(key, default)
    return default


SAFE_HELPERS: dict[str, Callable[..., Any]] = {
    "len": len,
    "min": min,
    "max": max,
    "sum": sum,
    "round": round,
    "abs": abs,
    "bool": bool,
    "int": int,
    "float": float,
    "str": str,
    "lower": _safe_lower,
    "upper": _safe_upper,
    "contains": _safe_contains,
    "startswith": _safe_startswith,
    "endswith": _safe_endswith,
    "any": any,
    "all": all,
    "get": _safe_get,
}

_BIN_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

def _safe_in(left: Any, right: Any) -> bool:
    if right is None:
        return False
    if isinstance(right, str):
        return str(left) in right
    try:
        return bool(left in right)
    except TypeError:
        return False


_CMP_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: _safe_in,
    ast.NotIn: lambda left, right: not _safe_in(left, right),
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}

_TEMPLATE_PATTERN = re.compile(r"\{([a-zA-Z0-9_.\-]+)\}")


class SafeExpressionEvaluator:
    """Evaluates whitelisted Python AST expressions strictly over workflow state."""

    def __init__(self, extra_helpers: dict[str, Callable[..., Any]] | None = None) -> None:
        self._helpers: dict[str, Callable[..., Any]] = dict(SAFE_HELPERS)
        if extra_helpers:
            self._helpers.update(extra_helpers)

    def validate(self, expression: str) -> ast.Expression:
        """Parse and statically validate an expression against the strict AST allowlist."""
        if not expression or not expression.strip():
            raise SandboxViolationError("Expression cannot be empty.")
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            # Detect disallowed statements like `import os` even when eval-mode fails to parse.
            try:
                stmt_tree = ast.parse(expression, mode="exec")
                for node in ast.walk(stmt_tree):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        raise SandboxViolationError(
                            "Import statements are strictly prohibited in sandbox expressions."
                        ) from exc
            except SyntaxError:
                pass
            raise SandboxViolationError(f"Invalid sandbox expression syntax: {exc}") from exc

        self._check_node(tree.body)
        return tree

    def evaluate(self, expression: str, state: dict[str, Any]) -> Any:
        """Validate and evaluate an expression against the given state dictionary."""
        tree = self.validate(expression)
        return self._eval_node(tree.body, state)

    def evaluate_bool(self, expression: str, state: dict[str, Any]) -> bool:
        """Evaluate an expression and coerce the result to a boolean."""
        return bool(self.evaluate(expression, state))

    def _check_node(self, node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            return
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                raise SandboxViolationError(
                    f"Access to dunder/private identifier '{node.id}' is forbidden."
                )
            if node.id not in ("state", "True", "False", "None") and node.id not in self._helpers:
                raise SandboxViolationError(
                    f"Disallowed identifier '{node.id}'. Only 'state' and safe helpers are allowed."
                )
            return
        if isinstance(node, ast.Attribute):
            raise SandboxViolationError(
                f"Attribute access '.{node.attr}' is forbidden in sandbox; use subscripting."
            )
        if isinstance(node, (ast.Lambda, ast.Import, ast.ImportFrom)):
            raise SandboxViolationError(
                f"AST node '{type(node).__name__}' is strictly prohibited in sandbox."
            )
        if isinstance(node, ast.BoolOp):
            if not isinstance(node.op, (ast.And, ast.Or)):
                raise SandboxViolationError(f"Unsupported boolean op '{type(node.op).__name__}'.")
            for value in node.values:
                self._check_node(value)
            return
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _BIN_OPS:
                raise SandboxViolationError(
                    f"Unsupported binary operator '{type(node.op).__name__}'."
                )
            self._check_node(node.left)
            self._check_node(node.right)
            return
        if isinstance(node, ast.UnaryOp):
            if type(node.op) not in _UNARY_OPS:
                raise SandboxViolationError(
                    f"Unsupported unary operator '{type(node.op).__name__}'."
                )
            self._check_node(node.operand)
            return
        if isinstance(node, ast.Compare):
            self._check_node(node.left)
            for op in node.ops:
                if type(op) not in _CMP_OPS:
                    raise SandboxViolationError(
                        f"Unsupported comparison operator '{type(op).__name__}'."
                    )
            for comparator in node.comparators:
                self._check_node(comparator)
            return
        if isinstance(node, ast.Subscript):
            self._check_node(node.value)
            self._check_node(node.slice)
            return
        if isinstance(node, ast.Slice):
            if node.lower is not None:
                self._check_node(node.lower)
            if node.upper is not None:
                self._check_node(node.upper)
            if node.step is not None:
                self._check_node(node.step)
            return
        if isinstance(node, (ast.List, ast.Tuple)):
            for elt in node.elts:
                self._check_node(elt)
            return
        if isinstance(node, ast.Dict):
            for key in node.keys:
                if key is None:
                    raise SandboxViolationError("Dict unpacking is not allowed in sandbox.")
                self._check_node(key)
            for value in node.values:
                self._check_node(value)
            return
        if isinstance(node, ast.IfExp):
            self._check_node(node.test)
            self._check_node(node.body)
            self._check_node(node.orelse)
            return
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise SandboxViolationError("Only direct calls to whitelisted helpers are allowed.")
            func_name = node.func.id
            if func_name not in self._helpers:
                raise SandboxViolationError(
                    f"Disallowed function call '{func_name}()' in sandbox expression."
                )
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    raise SandboxViolationError("Starred arguments are not allowed in sandbox.")
                self._check_node(arg)
            for kw in node.keywords:
                if kw.arg is None:
                    raise SandboxViolationError("Keyword unpacking is not allowed in sandbox.")
                self._check_node(kw.value)
            return

        raise SandboxViolationError(
            f"Unsupported AST syntax '{type(node).__name__}' in sandbox expression."
        )

    def _eval_node(self, node: ast.AST, state: dict[str, Any]) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id == "state":
                return state
            if node.id == "True":
                return True
            if node.id == "False":
                return False
            if node.id == "None":
                return None
            return self._helpers[node.id]
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                result: Any = True
                for value in node.values:
                    result = self._eval_node(value, state)
                    if not result:
                        return result
                return result
            result = False
            for value in node.values:
                result = self._eval_node(value, state)
                if result:
                    return result
            return result
        if isinstance(node, ast.BinOp):
            left = self._eval_node(node.left, state)
            right = self._eval_node(node.right, state)
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp):
            operand = self._eval_node(node.operand, state)
            return _UNARY_OPS[type(node.op)](operand)
        if isinstance(node, ast.Compare):
            left = self._eval_node(node.left, state)
            for op, comparator in zip(node.ops, node.comparators, strict=True):
                right = self._eval_node(comparator, state)
                if not _CMP_OPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Subscript):
            target = self._eval_node(node.value, state)
            if isinstance(node.slice, ast.Slice):
                lower = self._eval_node(node.slice.lower, state) if node.slice.lower else None
                upper = self._eval_node(node.slice.upper, state) if node.slice.upper else None
                step = self._eval_node(node.slice.step, state) if node.slice.step else None
                return target[slice(lower, upper, step)]
            key = self._eval_node(node.slice, state)
            if isinstance(target, dict):
                return target.get(key)
            return target[key]
        if isinstance(node, ast.List):
            return [self._eval_node(elt, state) for elt in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(self._eval_node(elt, state) for elt in node.elts)
        if isinstance(node, ast.Dict):
            return {
                self._eval_node(k, state): self._eval_node(v, state)
                for k, v in zip(node.keys, node.values, strict=True)
                if k is not None
            }
        if isinstance(node, ast.IfExp):
            cond = self._eval_node(node.test, state)
            return self._eval_node(node.body if cond else node.orelse, state)
        if isinstance(node, ast.Call):
            assert isinstance(node.func, ast.Name)
            fn = self._helpers[node.func.id]
            args = [self._eval_node(arg, state) for arg in node.args]
            kwargs = {
                kw.arg: self._eval_node(kw.value, state)
                for kw in node.keywords
                if kw.arg is not None
            }
            return fn(*args, **kwargs)
        raise SandboxViolationError(
            f"Cannot evaluate unsupported AST node '{type(node).__name__}'."
        )


def render_template(template: str, state: dict[str, Any]) -> str:
    """Safely interpolate `{path.to.key}` placeholders from state without str.format() risks."""

    def _replace(match: re.Match[str]) -> str:
        path = match.group(1)
        current: Any = state
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return match.group(0)
        return str(current)

    return _TEMPLATE_PATTERN.sub(_replace, template)
