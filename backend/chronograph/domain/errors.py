"""Domain exceptions raised by the DAG compiler, sandbox, and node executors."""

from __future__ import annotations


class ChronoGraphError(Exception):
    """Base error for ChronoGraph domain failures."""


class DAGValidationError(ChronoGraphError):
    """Raised when a workflow specification is structurally invalid."""


class DAGCycleError(DAGValidationError):
    """Raised when Kahn's topological sort detects a directed cycle in a workflow DAG."""

    def __init__(self, message: str, cycle_nodes: list[str] | None = None) -> None:
        super().__init__(message)
        self.cycle_nodes: list[str] = cycle_nodes or []


class SandboxViolationError(ChronoGraphError):
    """Raised when an untrusted expression attempts disallowed AST operations."""


class NodeExecutionError(ChronoGraphError):
    """Raised when a workflow node fails during execution."""

    def __init__(
        self,
        message: str,
        *,
        node_id: str | None = None,
        retryable: bool = True,
    ) -> None:
        super().__init__(message)
        self.node_id = node_id
        self.retryable = retryable
