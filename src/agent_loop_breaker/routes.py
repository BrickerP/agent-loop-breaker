"""Pinned CLI routes and a text-only decision interface for the synthetic study."""
from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Route:
    cli: str
    model: str
    group: str = "primary"


ROUTES = {
    "minimax": Route("opencode", "oneapi/MiniMax-M4#medium"),
    "deepseek": Route("opencode", "oneapi/DeepSeek-V4.1-Flash-1214#medium"),
    "kimi": Route("opencode", "oneapi/Kimi K3.1 Pro"),
    "ernie": Route("opencode", "oneapi/ERNIE-5.5-Flash-Preview#medium"),
    "gpt63": Route("opencode", "oneapi-codex/gpt-6.3-astra#medium"),
}
for family in ("neon", "carbon", "helium", "hydrogen"):
    slug = "gemini-helium" if family == "helium" else f"gemini-4-{family}"
    for effort in ("medium", "low", "high", "xhigh"):
        if family == "carbon" and effort == "xhigh":
            continue
        ROUTES[f"{family}-{effort}"] = Route(
            "agy", f"{slug}-{effort}", "primary" if effort == "medium" else "effort"
        )
ROUTES["orchestrator-neon"] = Route("agy", "gemini-pro-orchestrator-neon", "orchestrator")
ROUTES["orchestrator-carbon"] = Route("agy", "gemini-pro-orchestrator", "orchestrator")

PANELS = {
    "primary": [k for k, v in ROUTES.items() if v.group == "primary"],
    "gemini": [k for k, v in ROUTES.items() if v.cli == "agy" and v.group != "orchestrator"],
    "orchestrators": [k for k, v in ROUTES.items() if v.group == "orchestrator"],
    "all": list(ROUTES),
}


@dataclass(frozen=True)
class Reply:
    action: str = ""
    error: str = ""
    usage: dict[str, int] = field(default_factory=dict)


def _action(text: str, usage: dict[str, int]) -> Reply:
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        obj = None
    if not isinstance(obj, dict) or set(obj) != {"action"} or not isinstance(obj["action"], str):
        return Reply(error="invalid_response", usage=usage)
    return Reply(action=obj["action"], usage=usage)


def _usage(data: dict, keys: tuple[str, ...]) -> dict[str, int]:
    return {k: data[k] for k in keys if type(data.get(k)) is int and data[k] >= 0}


def _decode(route: Route, stdout: str) -> Reply:
    # Never persist provider text, session IDs, paths, stderr or reasoning.
    rows = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    if route.cli == "opencode":
        if any(x.get("type") in {"error", "tool_use", "background_wait", "retry"} for x in rows):
            return Reply(error="unexpected_cli_event")
        ends = [x["part"] for x in rows if x.get("type") == "step_finish"]
        if len(ends) != 1 or ends[0].get("reason") != "stop":
            return Reply(error="incomplete_step")
        tokens = ends[0].get("tokens") or {}
        usage = _usage(tokens, ("input", "output", "reasoning"))
        usage.update({"cache_" + k: v for k, v in _usage(tokens.get("cache") or {}, ("read", "write")).items()})
        text = "".join(x["part"]["text"] for x in rows if x.get("type") == "text")
        return _action(text, usage)

    models = [x["init"].get("model") for x in rows if x.get("event") == "init"]
    if models != [route.model]:
        return Reply(error="model_mismatch")
    if any((x.get("step_update") or {}).get("tool_info") for x in rows):
        return Reply(error="unexpected_cli_event")
    results = [x["result"] for x in rows if x.get("event") == "result"]
    if len(results) != 1 or results[0].get("status") != "SUCCESS":
        return Reply(error="incomplete_step")
    result = results[0]
    usage = _usage(result.get("usage") or {}, ("input_tokens", "output_tokens", "thinking_tokens",
                                               "cache_read_tokens", "total_tokens"))
    return _action(result.get("response"), usage)


def _command(route: Route, prompt: str, cwd: Path) -> list[str]:
    if route.cli == "opencode":
        # Add only an ID to the user's existing provider. Never copy provider credentials.
        config = {"policies": [{"action": a, "resource": "*", "effect": "deny"}
                               for a in ("tool.use", "mcp.use", "skill.use")]}
        if route.model.startswith("oneapi/Kimi "):
            config["providers"] = {"oneapi": {"models": {route.model.split("/", 1)[1]: {}}}}
        (cwd / "opencode.json").write_text(json.dumps(config), encoding="utf-8")
        return ["opencode", "run", "--standalone", "--archived", "--model", route.model,
                "--format", "json", prompt]
    denied = [f"{action}(*)" for action in ("read_file", "write_file", "read_url", "execute_url",
                                             "download_url", "command", "mcp")]
    return ["agy", "--model", route.model, "--disable-slash-commands", "--settings",
            json.dumps({"permissions": {"deny": denied}}), "--output-format", "stream-json", "-p", prompt]


def ask(route: Route, prompt: str, timeout: int) -> Reply:
    """One fresh CLI invocation per decision. Never retry or silently change route."""
    with tempfile.TemporaryDirectory(prefix="loop-study-") as tmp:
        cmd = _command(route, prompt, Path(tmp))
        try:
            proc = subprocess.run(cmd, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return Reply(error="timeout")
        except FileNotFoundError:
            return Reply(error="missing_cli")
        except OSError:
            return Reply(error="launch_failed")
        if proc.returncode:
            return Reply(error="cli_error")
        try:
            return _decode(route, proc.stdout)
        except (ValueError, KeyError, TypeError, AttributeError):
            return Reply(error="invalid_envelope")
