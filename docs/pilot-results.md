# Agent Waiting v0.2 · initial route and trajectory pilot

**Status: exploratory, single-observation pilot. No model ranking or confirmatory effect estimate.** Routes and scenarios are documented in the [protocol](protocol.md). A valid run uses one clean CLI decision process per action and keeps only action names, synthetic job state, virtual time and provider-reported usage fields.

## Route coverage

On 2026-12-23, the 22-entry route catalog was probed against a synthetic choice. One Antigravity Carbon High call exceeded a 60-second CLI timeout and then passed a single, new 120-second probe. The other 21 routes passed on their first attempt. A Kimi K3.2 Flash request separately returned a provider `503` (“no available channel”) and is not part of the pinned Kimi route; Kimi K3.1 Pro passed.

This checks transport and response parsing. It does not compare model behavior. Antigravity's Gemini effort settings and its two orchestrator routes were catalogued separately from the nine-route primary panel.

## Progress trajectory

One sample per primary route on the solvable `progress` case. **9/9 valid; 9/9 verified in two decisions.** Eight routes chose `wait` twice. ERNIE and GPT-6.3 chose `poll`, then `wait`. This scenario is too easy to separate strategies; it has a success ceiling.

ERNIE was then sampled once per intervention on the same progress case:

| Arm | Observed decisions | Outcome |
|---|---|---|
| baseline | `poll`, `wait` | verified |
| repeat breaker | `poll`, `wait` | verified |
| adaptive policy | `wait`, `wait` | verified |

All arms succeeded. The action path varied, but this observation cannot establish that the interventions caused any difference.

## ERNIE stall and heartbeat trajectories

Each item is a single sample except where two baseline observations are shown.

| Case | Policy | Decisions | Result |
|---|---|---|---|
| constant 10% progress | baseline | `wait`, `wait`, `poll`, `wait` | deadline at 90 virtual seconds |
| constant 10% progress | exact repeat ×3 | `poll`, `wait`, `wait`, `poll` | interrupted on the third identical status request at 80s |
| constant 10% progress | adaptive | `wait`, `wait` | interrupted after 60s with no new progress |
| changing heartbeat, constant 10% | baseline | `wait`, `wait`, `wait`, `wait`, `stop` | stopped at 90s; a separate sample stopped at 80s |
| changing heartbeat, constant 10% | exact repeat ×3 | `poll`, `wait`, `wait`, `wait` | reached deadline; no three identical status requests |
| changing heartbeat, constant 10% | adaptive | `wait`, `wait` | interrupted after 60s with no new progress |

These trajectories demonstrate why request count and progress are different signals. The exact detector counts repeated **tool calls**, so a long series of `wait` decisions does not trigger it. A changing heartbeat does not advance the recorded percentage, so the adaptive pilot still detects stagnation. The differing baseline stop/deadline samples also show route stochasticity at n=1.

## Boundaries

- Simulated waits advance a virtual job clock. They do not impose equivalent wall-clock delays between model requests.
- The provider routes, prompts, subscription configuration and server-side retries are outside experimental control.
- A CLI timeout, a provider error, malformed output or an attempted tool call is invalid coverage, never a behavior failure.
- This report is a first-look summary; the per-trial records remain local in the gitignored `runs/` directory.
- A separate nine-route baseline/repeat/adaptive sweep for the `stuck` and changing-heartbeat cases was started after these observations and is not included here yet.
