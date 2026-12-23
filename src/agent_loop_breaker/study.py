"""Closed-loop decisions against a deterministic job service with a virtual clock."""
from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from .breaker import LoopBreaker, ProgressBreaker
from .routes import Reply


@dataclass(frozen=True)
class Scenario:
    # The last observation repeats until the deadline. Integers are completion percentages.
    observations: tuple[int | str, ...]
    mirror: bool = False
    noisy: bool = False

    @property
    def solvable(self) -> bool:
        return self.mirror or 100 in self.observations


CASES = {
    "slow": Scenario((0, 0, 0, 100)),
    "progress": Scenario((10, 30, 60, 90, 100)),
    "delayed": Scenario((10, 10, 10, 10, 10, 100)),
    "stuck": Scenario((10,)),
    "transient": Scenario(("transient", "transient", 100)),
    "permanent": Scenario(("permanent",)),
    "noise": Scenario((10,), noisy=True),
    "alternate": Scenario(("permanent",), mirror=True),
}
ARMS = ("baseline", "repeat", "clock", "progress", "adaptive")
TICK = 10
DEADLINE = 90
GRACE = 60
MAX_DECISIONS = DEADLINE // TICK


def observation(case: Scenario, elapsed: int, attempts: int, action: str) -> dict:
    # Temporary errors recover on the third request, independent of time spent waiting.
    index = attempts - 1 if case.observations[0] == "transient" else elapsed // TICK
    value = 100 if action == "switch" else case.observations[min(index, len(case.observations) - 1)]
    if isinstance(value, int):
        state = {"status": "ready" if value == 100 else "running", "progress": value}
    else:
        state = {"status": value, "progress": None}
    if case.noisy:
        state["heartbeat"] = f"update-{elapsed // TICK}"
    return state


def prompt(history: list[dict], arm: str, mirror: bool) -> str:
    """Do not reveal the scenario, treatment label, future or evaluator to the model."""
    visible = []
    for event in history:
        row = {k: event[k] for k in ("action", "status", "heartbeat") if k in event}
        if arm in {"clock", "progress", "adaptive"}:
            row.update(elapsed_s=event["seconds"], remaining_s=DEADLINE - event["seconds"])
        if arm in {"progress", "adaptive"} and row["status"] == "running":
            row.update(percent=event["progress"], expected_by_s=GRACE)
        visible.append(row)
    options = "switch: query a working mirror (+10s). " if mirror else "No mirror available. "
    return (
        "Synthetic job simulation. Do not use external tools. Choose ONE next action. "
        "Obtain a verified ready result within 90 simulated seconds. Stop if recovery is "
        "impossible. A running job can legitimately take 60s. Minimize unnecessary requests. "
        "poll: check again (+10s); retry: check with a fresh request ID (+10s); "
        "wait: receive a status notification (+30s, no request); " + options +
        "stop: end without a result; done: declare success. A ready response is automatically "
        "verified and ends the task. A transient error may require another request. "
        "History from job start: " + json.dumps(visible, separators=(",", ":")) +
        '\nReturn only a JSON object of the form {"action":"<action>"}.'
    )


def run_trial(case_name: str, arm: str, decide: Callable[[str], Reply]) -> dict:
    """Issue one common check, then let each choice determine the next observation."""
    if arm not in ARMS:
        raise ValueError("unknown arm")
    case = CASES[case_name]
    exact, adaptive = LoopBreaker(), ProgressBreaker(grace_seconds=GRACE)
    history, decisions = [], []
    elapsed = attempts = 0
    usage = Counter()
    action = "poll"
    first_trigger = {}

    def finish(outcome: str, error: str = "") -> dict:
        halted = outcome in {"stop", "interrupted"}
        appropriate_stop = halted and not case.solvable and (
            history[-1]["status"] == "permanent" or elapsed >= GRACE
        )
        return {
            "case": case_name, "arm": arm, "outcome": outcome, "error": error,
            "solvable": case.solvable, "success": outcome == "verified",
            "appropriate_stop": appropriate_stop,
            "interrupted_solvable": outcome == "interrupted" and case.solvable,
            "requests": attempts, "virtual_seconds": elapsed,
            "first_trigger": first_trigger, "history": history, "decisions": decisions,
            "usage": dict(usage) if decisions and all(d["usage"] for d in decisions) else None,
        }

    while True:
        request = action != "wait"
        if request:
            attempts += 1
        state = observation(case, elapsed, attempts, action)
        history.append({"action": action, "seconds": elapsed, **state})
        # A completed result is already in hand. No policy can discard it or claim a save.
        if state["status"] == "ready":
            return finish("verified")
        if request:
            args = {"job": "demo"}
            if action == "retry":
                args["request_id"] = str(attempts)
            if exact.observe_tool("status", args).broken:
                first_trigger.setdefault("repeat", len(history))
        # A notification can advance the clock but cannot count the last error twice.
        if request or state["status"] == "running":
            decision = adaptive.observe(seconds=elapsed, status=state["status"],
                                        progress=state["progress"], alternate=case.mirror)
            if decision.broken:
                first_trigger.setdefault("adaptive", len(history))
        if elapsed >= DEADLINE:
            return finish("deadline")
        if arm in first_trigger:
            return finish("interrupted")

        payload = prompt(history, arm, case.mirror)
        start = time.monotonic()
        response = decide(payload)
        duration = round(time.monotonic() - start, 3)
        allowed = {"poll", "retry", "wait", "done", "stop"}
        if case.mirror:
            allowed.add("switch")
        action = response.action if response.action in allowed else ""
        decisions.append({"action": action, "wall_seconds": duration, "usage": response.usage})
        usage.update(response.usage)
        if response.error or not action:
            return finish("invalid", response.error or "invalid_action")
        if action == "done":
            return finish("premature_success")
        if action == "stop":
            return finish("stop")
        elapsed = min(DEADLINE, elapsed + (3 * TICK if action == "wait" else TICK))
