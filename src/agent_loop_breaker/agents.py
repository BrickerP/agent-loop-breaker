"""Scripted baselines. All demo counters are derived from emitted events."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from itertools import chain, cycle, islice
from typing import Iterable
from zoneinfo import ZoneInfo

from .breaker import BreakConfig, LoopBreaker, args_fingerprint
from .log import Event, EventLog

SH = ZoneInfo("Asia/Shanghai")

OPENERS = (
    ("interviewer", "Thanks for walking through your agent eval harness experience."),
    ("candidate", "Happy to dig into the MCP guardrails work we shipped last quarter."),
)
FAREWELLS = (
    ("Thanks for your time today — it was a pleasure speaking with you.", "Thank you so much for the interview. Goodbye!"),
    ("Great conversation. Goodbye for now, and best of luck!", "Appreciate the opportunity. Bye, take care!"),
    ("Appreciate your answers. Take care, see you soon!", "It was a pleasure. See you soon — thanks!"),
    ("Thanks again. Bye — looking forward to next steps.", "Thanks again. Have a great day, goodbye!"),
    ("It was nice talking. Have a great day, goodbye!", "Bye! Looking forward to hearing from you."),
    ("All the best. See you later — bye!", "Thank you. Farewell for now."),
    ("Thank you so much. Farewell for now.", "All the best — see you later. Bye!"),
    ("Cheers, take care. Talk soon!", "Cheers. Talk soon, and thanks!"),
    ("Bye bye — thanks again for joining.", "Goodbye — really appreciated the chat."),
    ("So long, and thanks. Catch you later!", "Take care. Bye bye!"),
    ("Goodbye! Looking forward to staying in touch.", "Thanks a lot. Catch you later!"),
    ("See you around. Thanks, bye!", "See you around. Goodbye!"),
    ("Have a nice evening. Goodbye!", "Have a nice day. Bye!"),
    ("Best regards — bye for now.", "Best regards. Thank you, goodbye."),
    ("Thanks a lot. See you tomorrow!", "So long — thanks again!"),
    ("Pleasure meeting you. Take care, goodbye.", "Talk later. Bye!"),
    ("Bye — appreciate it. Talk later.", "Appreciate it. See you soon!"),
    ("Farewell. Have a good one!", "Farewell. Thanks so much!"),
    ("Thanks again. Bye bye!", "Bye bye — have a good one!"),
    ("See you soon. Goodbye!", "Goodbye! Talk soon."),
)
TOOL_RETRY_CALLS = (
    ("search_jobs", {"query": "AI agent engineer remote", "limit": 10}),
    ("send_email", {"to": "recruiter@example.com", "subject": "Follow-up", "body": "Hi again"}),
)


@dataclass
class ScenarioResult:
    name: str
    breaker_on: bool
    events: list[Event]

    @property
    def turns_run(self) -> int:
        return sum(e.kind == "turn" for e in self.events)

    @property
    def tool_calls_run(self) -> int:
        return sum(e.kind == "tool_call" for e in self.events)

    @property
    def _break(self) -> Event | None:
        return next((e for e in self.events if e.kind == "break"), None)

    @property
    def broken(self) -> bool:
        return self._break is not None

    @property
    def break_rule(self) -> str:
        return self._break.extra["rule"] if self._break else ""

    @property
    def break_reason(self) -> str:
        return self._break.reason if self._break else ""

    @property
    def escaped(self) -> int:
        marker = self._break
        return sum(e.kind != "break" and e.seq > marker.seq for e in self.events) if marker else 0

    @property
    def chars_emitted(self) -> int:
        return sum(len(e.text) if e.kind == "turn" else len(e.tool) + len(json.dumps(e.args))
                   for e in self.events if e.kind != "break")


def _play(name: str, script: Iterable[tuple[str, str | dict]], cap: int, enabled: bool,
          cfg: BreakConfig, log: EventLog | None) -> ScenarioResult:
    if cap < 1:
        raise ValueError("demo budget must be positive")
    log = log or EventLog()
    start = len(log.events)
    breaker = LoopBreaker(cfg, enabled=enabled)
    for actor, payload in islice(script, cap):
        common = dict(ts=datetime.now(SH).strftime("%Y-%m-%dT%H:%M:%S%z"),
                      scenario=name, breaker_on=enabled)
        if isinstance(payload, str):
            log.append(**common, kind="turn", agent=actor, text=payload)
            decision = breaker.observe_turn(payload, agent=actor)
        else:
            log.append(**common, kind="tool_call", agent="job_agent", tool=actor,
                       args=payload, args_fp=args_fingerprint(actor, payload))
            decision = breaker.observe_tool(actor, payload)
        if decision.broken:
            log.append(**common, kind="break", agent="breaker", reason=decision.reason,
                       extra={"rule": decision.rule, **decision.detail})
            break
    return ScenarioResult(name, enabled, log.events[start:])


def run_goodbye_loop(*, breaker_on=True, config=None, log=None, max_turns=None) -> ScenarioResult:
    cfg = config or BreakConfig()
    turns = ((who, text) for pair in cycle(FAREWELLS) for who, text in zip(("interviewer", "candidate"), pair))
    return _play("goodbye_loop", chain(OPENERS, turns), cfg.max_turns if max_turns is None else max_turns,
                 breaker_on, cfg, log)


def run_tool_retry_loop(*, breaker_on=True, config=None, log=None, max_calls=None) -> ScenarioResult:
    cfg = config or BreakConfig()
    calls = (call for call in cycle(TOOL_RETRY_CALLS) for _ in range(5))
    return _play("tool_retry", calls, cfg.max_turns if max_calls is None else max_calls, breaker_on, cfg, log)


@dataclass
class DemoSummary:
    goodbye_control: ScenarioResult
    goodbye_break: ScenarioResult
    tool_control: ScenarioResult
    tool_break: ScenarioResult

    def compute(self) -> None:
        pairs = [(self.goodbye_control, self.goodbye_break), (self.tool_control, self.tool_break)]
        self.loops_detected = sum(b.broken for _, b in pairs)
        self.turns_run = sum(b.turns_run + b.tool_calls_run for _, b in pairs)
        self.turns_saved = sum(c.turns_run + c.tool_calls_run for c, _ in pairs) - self.turns_run
        self.tokens_saved_est = sum(max(0, c.chars_emitted - b.chars_emitted) for c, b in pairs) // 4
        self.escaped = sum(b.escaped for _, b in pairs)
        self.passed = self.loops_detected == len(pairs) and self.escaped == 0
