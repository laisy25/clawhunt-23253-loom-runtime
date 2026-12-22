"""Canonical event trace for the LOOM runtime."""

from __future__ import annotations

import hashlib


class TraceLog:
    """Ordered, deterministic event log belonging to one runtime.

    Each recorded line has the form ``<time_us:09d> <seq:06d> <kind> <detail>``
    where ``time_us`` is the virtual clock in microseconds, ``seq`` starts at 1
    and increases for every recorded event, and ``detail`` is defined per event
    kind in ``docs/SPEC.md``.
    """

    def __init__(self, enabled: bool = True) -> None:
        """Create a trace log; when ``enabled`` is false nothing is recorded."""
        self._enabled = enabled
        self._lines: list[str] = []
        self._seq = 0

    @property
    def enabled(self) -> bool:
        """Whether events are being recorded."""
        return self._enabled

    def record(self, now_us: int, kind: str, detail: str) -> None:
        """Append one canonical event line at virtual time ``now_us``."""
        if not self._enabled:
            return
        self._seq += 1
        self._lines.append(f"{now_us:09d} {self._seq:06d} {kind} {detail}")

    def lines(self) -> tuple[str, ...]:
        """Return an immutable snapshot of the recorded trace lines."""
        return tuple(self._lines)

    def digest(self) -> str:
        """Return the SHA-256 hex digest of the newline-joined trace lines."""
        payload = "\n".join(self._lines).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()
