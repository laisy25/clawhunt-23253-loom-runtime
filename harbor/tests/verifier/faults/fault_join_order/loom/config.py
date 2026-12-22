"""Runtime configuration for LOOM."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeConfig:
    """Immutable configuration passed to :class:`loom.Runtime`.

    ``trace`` enables the canonical event trace (used by tests and grading).
    Disabling it suppresses trace recording only; scheduling semantics and
    :class:`loom.RuntimeStats` are unchanged.
    """

    trace: bool = True
