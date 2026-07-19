"""MissionPlanner -- orchestrates text -> validated MissionPlan.

Loop: build prompt from live state -> LLM -> parse JSON -> validate params +
safety gates. On failure, feed the errors back for a corrected retry (bounded).
A returned plan is DRAFT (awaiting operator approval); it is never auto-executed.
"""

from __future__ import annotations

from dataclasses import dataclass

from autodrone.models import DroneState, MissionPlan, PlanStatus
from autodrone.planner import prompts
from autodrone.planner.llm import LLMClient
from autodrone.planner.validator import parse_plan, validate_plan
from autodrone.safety.kernel import SafetyKernel


@dataclass
class PlanResult:
    plan: MissionPlan | None
    errors: list[str]
    attempts: int

    @property
    def ok(self) -> bool:
        return self.plan is not None and self.plan.status != PlanStatus.REJECTED


class MissionPlanner:
    def __init__(self, llm: LLMClient, kernel: SafetyKernel, max_retries: int = 2) -> None:
        self.llm = llm
        self.kernel = kernel
        self.max_retries = max_retries
        self._history: list[dict] = []  # running conversation across REPL turns

    @property
    def history_length(self) -> int:
        return len(self._history)

    def clear_history(self) -> None:
        self._history.clear()

    def plan(self, prompt: str, state: DroneState) -> PlanResult:
        correction: str | None = None
        last_errors: list[str] = []
        for attempt in range(1, self.max_retries + 2):
            messages = prompts.build_messages(state, prompt, correction, self._history)
            text = self.llm.chat(messages)
            plan, parse_errors = parse_plan(prompt, text)
            if plan is None:
                last_errors = parse_errors
                correction = "; ".join(parse_errors)
                continue
            errors = validate_plan(plan, state, self.kernel)
            if not errors:
                plan.status = PlanStatus.DRAFT
                # Persist this turn so follow-up commands have context.
                self._history.append({"role": "user", "content": prompt})
                self._history.append({"role": "assistant", "content": text})
                return PlanResult(plan, [], attempt)
            last_errors = errors
            correction = "; ".join(errors)
        return PlanResult(None, last_errors, self.max_retries + 1)

    def add_execution_feedback(self, plan: MissionPlan) -> None:
        """Inject what actually happened as a user observation, so the LLM plans
        the next command from the drone's real end state (RAI pattern)."""
        lines = [f"[execution result] status={plan.status.value}"]
        last_snap = None
        for s in plan.steps:
            lines.append(f"  {s.action}: {s.status.value}")
            if s.telemetry_snapshot:
                last_snap = s.telemetry_snapshot
        if last_snap:
            lines.append(
                f"final position: lat={last_snap.lat:.6f}, lon={last_snap.lon:.6f}, "
                f"alt={last_snap.alt_m:.1f} m, heading={last_snap.heading_deg:.0f} deg")
        self._history.append({"role": "user", "content": "\n".join(lines)})
