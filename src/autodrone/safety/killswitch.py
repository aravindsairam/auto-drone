"""Kill-switch abstraction -- the immediate, mission-overriding safety stop.

v1 ships a software kill-switch (operator hits a button / API). The interface is
deliberately transport-agnostic so a *hardware* trip (RC channel, GPIO, dead-man
switch) can drive the same path by calling ``trip()`` from any thread.

When tripped, the executor stops streaming setpoints and commands the configured
``killswitch_action`` (land or hold). On real hardware this is a software layer
*above* the autopilot's own RC kill -- it does not replace it.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod


class KillSwitch(ABC):
    @property
    @abstractmethod
    def armed(self) -> bool:
        """True once enabled for flight (preflight requires this)."""

    @abstractmethod
    def arm(self) -> None: ...

    @abstractmethod
    def is_tripped(self) -> bool: ...

    @property
    @abstractmethod
    def reason(self) -> str | None: ...

    @abstractmethod
    def trip(self, reason: str) -> None:
        """Trip the switch. Safe to call from any thread; idempotent."""


class SoftwareKillSwitch(KillSwitch):
    """Thread-safe software kill-switch backed by an event flag."""

    def __init__(self) -> None:
        self._armed = False
        self._tripped = threading.Event()
        self._reason: str | None = None
        self._lock = threading.Lock()

    @property
    def armed(self) -> bool:
        return self._armed and not self._tripped.is_set()

    def arm(self) -> None:
        with self._lock:
            if self._tripped.is_set():
                raise RuntimeError("cannot arm a tripped kill-switch; reset first")
            self._armed = True

    def is_tripped(self) -> bool:
        return self._tripped.is_set()

    @property
    def reason(self) -> str | None:
        return self._reason

    def trip(self, reason: str) -> None:
        with self._lock:
            if not self._tripped.is_set():
                self._reason = reason
            self._tripped.set()

    def reset(self) -> None:
        """Clear a trip (ground-only; operator action). Does NOT re-arm."""
        with self._lock:
            self._tripped.clear()
            self._reason = None
            self._armed = False
