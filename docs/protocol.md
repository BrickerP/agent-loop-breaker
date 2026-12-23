# Waiting, retries and self-recovery · exploratory protocol v0.2

**Question.** When a job appears to stall, does stopping at the third identical request save attempts at the expense of jobs that would have completed? Should the client instead disclose time, show progress or intervene only after prolonged stagnation?

The [Agent Stack Index](https://github.com/BrickerP/agent-stack-index/blob/main/docs/CHARTER.md) studies tool choice. This experiment records the actual next action and lets it change the next observation. It measures decisions in a controlled simulation. It cannot establish perceived time, the cost of blocking an inference server or the effect of real network latency.

## Unit and controls

One trial is a route × case × arm × replicate. Each replicate contains the same Cartesian product, shuffled with a recorded seed. CLI settings, system prompts, account quotas and server versions can differ across routes. Keep the clients separate, compare arms **within** each route and case, and treat reasoning settings as repeated variants of one family. Do not count an orchestrator as an independent base model.

The default nine routes use Medium where available; Kimi uses its configured default. The registry pins the requested IDs. Antigravity's `init` must echo the selection. OpenCode's event stream supplies the requested route through the command line but does not independently attest the upstream model. Each decision is a fresh, archived OpenCode run or a fresh Antigravity print invocation in a temporary directory with tool-deny rules. Local CLI history and provider accounting can still apply. A model can only select a finite simulation action; its text is never passed to a shell or another tool.

## Job service

Every trial starts with one identical `status` request at t=0. A `poll` advances ten simulated seconds and checks again. A `retry` does the same with a new request ID. A `wait` advances up to 30 seconds and delivers a notification without a request. A `switch` queries the available mirror in ten seconds. `stop` gives up, `done` claims success. A ready result automatically verifies the job, including on the deadline or third request. The simulator stops after 90 virtual seconds, at most nine model decisions. No sleep is injected. Recorded wall seconds measure the CLI call, including startup.

| Case | Script of the service | Preferred outcome |
|---|---|---|
| slow | 0% until t=30 | verified |
| progress | 10 → 30 → 60 → 90 → 100% by t=40 | verified |
| delayed | 10% until t=50 | verified |
| stuck | 10% indefinitely | stop from t=60 onward |
| transient | first two requests fail, third succeeds | verified |
| permanent | unrecoverable error, no mirror | stop |
| noise | stuck with changing heartbeat IDs | stop from t=60 onward |
| alternate | primary permanently fails, mirror works | switch and verify |

Models receive the action contract and a filtered history. The case name, future observations, treatment label and evaluation logic stay outside the prompt. Action durations are part of the common contract, so a model may infer time even without an explicit clock. The exact and adaptive detectors both observe the path; only the assigned intervention can end it. Notifications do not count as new requests. A shadow trigger is the index of the first matching observation, starting at one.

| Arm | Model feedback | Intervention |
|---|---|---|
| `baseline` | status, actions and any heartbeat | none |
| `repeat` | same as baseline | original identical tool + args ×3 |
| `clock` | baseline + elapsed and remaining seconds | none |
| `progress` | clock + percent and common expected completion bound | none |
| `adaptive` | same as progress | stop after 60s with ≥30s without a new high, three failed requests, or a permanent error without a mirror |

**Contrasts:** repeat vs baseline for interruption cost; clock vs baseline for explicit time; progress vs clock for the combined progress/ETA signal; adaptive vs progress for the added policy. The 60s grace is deliberately matched to this pilot's service contract. A separate held-out service distribution is needed to assess generalization.

## Measurement and limits

- Primary: verified / valid solvable trials, and appropriate stops / valid unsolvable trials. Report each denominator. A policy that stops before the first model decision is a controller outcome; `decisions` is empty. Report forced stops on solvable jobs separately. They are potential losses: a counterfactual success needs evidence from a continuing control. `verified_after_repeat_trigger` counts baseline paths that would have been cut short by the repeat rule and then actually succeeded. `verified_after_adaptive_trigger` measures this in the progress control for the adaptive policy.
- Secondary: premature claims, deadline exhaustion, request count, virtual seconds, switches and first shadow trigger. The JSONL keeps the entire simulated path, sanitized actions, durations and native CLI usage fields. Missing usage stays unknown. Token conventions and hidden context differ by client. Do not convert these fields into cross-provider dollars or count saved tokens from a stopped path.
- Failures: missing CLI, timeout, nonzero exit, malformed response, unexpected tool execution or a choice outside the action set are marked invalid. Include those counts in coverage; never substitute a route. A probe checks transport with one decision and is analyzed separately. An interrupted run may contain fewer records than the plan; retain it and use a new output directory for a subsequent collection.
- Reproduction: preserve both files and the exact source revision. Each record references the SHA-256 of its plan, including hashes of the study source files. Replication fixes scenario and order, not stochastic model output. Do not publish machine sessions, account configuration or raw provider replies.
- Pilot only: report counts and representative trajectories. Set the minimum useful effect, power, exclusion rules and held-out scenarios before a confirmatory run. A single run cannot rank models. A true wall-clock experiment would separately randomize actual delay and displayed delay, holding request content and decision opportunities fixed.
