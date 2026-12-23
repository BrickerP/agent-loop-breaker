# agent-loop-breaker

[![CI](https://github.com/BrickerP/agent-loop-breaker/actions/workflows/ci.yml/badge.svg)](https://github.com/BrickerP/agent-loop-breaker/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**When should a coding agent stop retrying?** A job at 10%, 30% and 60% can produce exactly the same three requests as a stalled job. The original detector stops both. This project lets you measure what that intervention costs and whether agents recover on their own.

Python 3.10+, standard library only. The offline demo and tests use scripted agents. The [exploratory study](docs/protocol.md) uses real model decisions against a synthetic job service, via locally configured OpenCode and Antigravity CLIs. Each decision starts a fresh CLI session with the visible history; time inside the job service is simulated.

## Research CLI

From a checkout, inspect the registered routes and request budget offline:

```sh
export PYTHONPATH=src
python3 -m agent_loop_breaker models
python3 -m agent_loop_breaker probe --panel primary
python3 -m agent_loop_breaker study --model kimi --case progress --arm baseline --arm repeat
```

| Panel | Routes |
|---|---|
| `primary` | OpenCode: MiniMax M4, DeepSeek V4.1 Flash 1214, Kimi K3.1 Pro, ERNIE 5.5 Flash Preview, GPT‑6.3 Astra; Antigravity: Gemini Neon, Carbon, Helium and Hydrogen at Medium |
| `gemini` | All 15 Gemini effort variants in the pinned catalog (Carbon has three; the others have four) |
| `orchestrators` | Antigravity Orchestrator Neon and Carbon, reported separately |
| `all` | 22 distinct CLI routes; the four Medium variants appear once |

`models` shows the pinned study catalog. Check actual availability with `opencode models`, `agy models` and a probe. OpenCode needs the configured `oneapi` and `oneapi-codex` provider IDs. Kimi's ID is registered in the trial's temporary project only. Adjust [routes.py](src/agent_loop_breaker/routes.py) for other providers before making a plan. Keep authentication in the CLIs.

**Live examples consume subscription quota.** `--live`, an explicit invocation cap and a new output directory are all required. Start with one route. A successful probe establishes that the route returned a valid decision; it provides no evidence about recovery.

```sh
python3 -m agent_loop_breaker probe --model neon-medium --live --max-calls 1 --out runs/check
python3 -m agent_loop_breaker study --model neon-medium --case progress --arm baseline --arm repeat \
  --live --max-calls 18 --out runs/progress
python3 -m agent_loop_breaker report runs/progress
```

Each run writes `plan.json` before collection and one sanitized record per trial in `trials.jsonl`. The offline report checks plan identity, trial coordinates and duplicates. Missing or invalid trials produce a nonzero exit. A valid behavioral failure (e.g. giving up early) remains a measured outcome. Options: `--case`, `--arm` and `--model` are repeatable; `--seed` shuffles order, `--repeats` adds replicate blocks, `--workers` defaults to one, and `--timeout` bounds each CLI process in seconds. The cap counts CLI invocations; a provider may perform its own retries or bill additional requests.

## Original offline demo

Two scripted interview agents (no LLM, no network):

| Scenario | Control (breaker OFF) | With breaker | Rule that fired |
|---|---|---|---|
| A · interviewer ↔ candidate goodbye ping-pong | 40 turns | **8 turns** then break | `text_repetition` (FAREWELL ratio ≥ 0.75 over window 6) |
| B · `search_jobs` / `send_email` identical args retry | 40 calls | **3 calls** then break | `tool_args_repeat` (K=3) |

Compared with the 40-step controls: **turns_saved=69 · tokens_saved_est=935 · escaped=0**. The demo's token figure uses a character-count heuristic. Study records use provider-reported usage when available.

### Try it (under 2 minutes)

Stdlib Python 3.10+. No install, no API keys, no network.

```bash
git clone https://github.com/BrickerP/agent-loop-breaker.git
cd agent-loop-breaker
PYTHONPATH=src python3 -m agent_loop_breaker demo-goodbye-loop
```

(`demo` is an alias of `demo-goodbye-loop`.)

```
RESULT: PASS
  loops_detected=2  turns_run=11  turns_saved=69  tokens_saved_est=935  escaped=0
  goodbye: control_turns=40  break_turns=8  rule=text_repetition
  tool_retry: control_calls=40  break_calls=3  rule=tool_args_repeat
  event log → docs/demo-events.jsonl
  HTML report → docs/demo-report.html
```

Open `docs/demo-report.html`. Exit code is 0 on PASS and 1 on FAIL, so CI can gate on it.

## Break rules (configurable)

| Rule | Default | Trip when |
|---|---|---|
| `farewell_streak` | 4 | consecutive turns are farewell-like (goodbye/bye/see you/thanks/…) |
| `text_repetition` | window_n=6, threshold=0.75 | dominant normalized fingerprint share ≥ threshold over last N turns |
| `tool_args_repeat` | K=3 | same tool name + args fingerprint consecutive K times |

CLI knobs: `--window-n`, `--repetition-threshold`, `--farewell-streak`, `--tool-repeat-k`, `--max-turns`.

## Event log

Append-only JSONL (`docs/demo-events.jsonl` in the demo): every turn / tool_call / break with seq, agent, scenario, and reason. Suitable as a feed into an audit bus later.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT · Yupeng Lu
