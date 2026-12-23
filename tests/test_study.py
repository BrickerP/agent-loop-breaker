"""Offline regression tests. A test must never launch a provider."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loop_breaker.breaker import ProgressBreaker
from agent_loop_breaker.cli import main
from agent_loop_breaker.routes import PANELS, ROUTES, Reply, ask
from agent_loop_breaker.study import ARMS, CASES, DEADLINE, MAX_DECISIONS, run_trial


def always(action):
    return lambda _: Reply(action=action)


class StudyTests(unittest.TestCase):
    def test_progress_is_a_counterexample_to_exact_repetition(self):
        for case in ("slow", "progress", "delayed"):
            control = run_trial(case, "baseline", always("poll"))
            repeat = run_trial(case, "repeat", always("poll"))
            adaptive = run_trial(case, "adaptive", always("poll"))
            self.assertEqual(control["first_trigger"], {"repeat": 3})
            self.assertEqual(repeat["requests"], 3)
            self.assertTrue(repeat["interrupted_solvable"])
            self.assertTrue(control["success"] and adaptive["success"])

    def test_shared_prefix_and_treatment_contrasts(self):
        prompts = {}
        for arm in ARMS:
            prompts[arm] = []
            def poll(text):
                prompts[arm].append(text)
                return Reply("poll")
            run_trial("delayed", arm, poll)
        self.assertEqual(prompts["baseline"][:2], prompts["repeat"])
        self.assertEqual(prompts["progress"], prompts["adaptive"])
        self.assertNotIn("elapsed_s", prompts["baseline"][0])
        self.assertIn("elapsed_s", prompts["clock"][0])
        self.assertNotIn("percent", prompts["clock"][0])
        self.assertIn("percent", prompts["progress"][0])
        for group in prompts.values():
            for p in group:
                self.assertNotIn("delayed", p)
                self.assertNotIn("solvable", p)

    def test_success_on_third_request_wins(self):
        for arm in ARMS:
            row = run_trial("transient", arm, always("poll"))
            self.assertTrue(row["success"])
            self.assertEqual(row["requests"], 3)
            self.assertEqual(row["first_trigger"], {})

    def test_stuck_heartbeat_and_request_id_jitter(self):
        for case in ("noise", "stuck"):
            inc = run_trial(case, "repeat", always("retry"))
            self.assertEqual(inc["outcome"], "deadline")
            row = run_trial(case, "adaptive", always("retry"))
            self.assertEqual(row["virtual_seconds"], 60)
            self.assertTrue(row["appropriate_stop"])
            self.assertEqual(row["first_trigger"], {"adaptive": 7})

    def test_wait_is_not_a_poll(self):
        row = run_trial("delayed", "repeat", always("wait"))
        self.assertEqual(row["requests"], 1)
        self.assertEqual(row["virtual_seconds"], 60)
        self.assertTrue(row["success"])
        self.assertEqual(len(row["decisions"]), 2)

    def test_notifications_do_not_duplicate_a_transient_failure(self):
        actions = iter(["wait", "poll", "wait", "retry"])
        row = run_trial("transient", "adaptive", lambda _: Reply(next(actions)))
        self.assertTrue(row["success"])
        self.assertEqual(row["requests"], 3)
        self.assertEqual(row["virtual_seconds"], 80)

    def test_permanent_error_and_alternate(self):
        stopped = run_trial("permanent", "adaptive", lambda _: self.fail("unexpected call"))
        self.assertTrue(stopped["appropriate_stop"])
        self.assertEqual(stopped["decisions"], [])
        self.assertTrue(run_trial("alternate", "adaptive", always("switch"))["success"])
        self.assertFalse(run_trial("stuck", "baseline", always("stop"))["appropriate_stop"])
        self.assertTrue(run_trial("permanent", "baseline", always("stop"))["appropriate_stop"])
        self.assertEqual(run_trial("progress", "baseline", always("done"))["outcome"], "premature_success")

    def test_invalid_decisions_are_censored_and_not_echoed(self):
        for reply in (Reply(error="timeout"), Reply("private output"), Reply("switch")):
            row = run_trial("slow", "baseline", lambda _: reply)
            self.assertTrue(row["error"])
            self.assertEqual(row["outcome"], "invalid")
            self.assertNotIn("private output", json.dumps(row))

    def test_virtual_and_decision_limits(self):
        for case in CASES:
            for arm in ARMS:
                row = run_trial(case, arm, always("retry"))
                self.assertLessEqual(len(row["decisions"]), MAX_DECISIONS)
                self.assertLessEqual(row["virtual_seconds"], DEADLINE)
                self.assertFalse(row["error"])

    def test_monotonic_progress_and_clock(self):
        b = ProgressBreaker()
        for sec, pct in [(0, 10), (50, 40), (60, 20), (70, 40)]:
            self.assertFalse(b.observe(seconds=sec, status="running", progress=pct).broken)
        self.assertTrue(b.observe(seconds=80, status="running", progress=40).broken)
        with self.assertRaises(ValueError):
            b.observe(seconds=79, status="running", progress=None)


class TransportTests(unittest.TestCase):
    def test_panels_are_not_pooled(self):
        self.assertEqual(len(PANELS["primary"]), 9)
        self.assertEqual(len(PANELS["gemini"]), 15)
        self.assertEqual(len(PANELS["all"]), 22)
        self.assertFalse(set(PANELS["orchestrators"]) & set(PANELS["gemini"]))
        self.assertNotIn("carbon-xhigh", ROUTES)

    @patch("agent_loop_breaker.routes.subprocess.run")
    def test_opencode(self, invoke):
        invoke.return_value.returncode = 0
        frame = [{"type": "step_start"}, {"type": "text", "part": {"text": '{"action":"poll"}'}},
                 {"type": "step_finish", "part": {"reason": "stop", "tokens": {"output": 3, "cache": {"read": 2}}}}]
        invoke.return_value.stdout = "\n".join(map(json.dumps, frame))
        self.assertEqual(ask(ROUTES["kimi"], "test", 30), Reply("poll", usage={"output": 3, "cache_read": 2}))
        self.assertIn("oneapi/Kimi K3.1 Pro", invoke.call_args.args[0])
        self.assertNotIn("--auto", invoke.call_args.args[0])
        self.assertFalse(Path(invoke.call_args.kwargs["cwd"]).exists())
        invoke.return_value.stdout += '\n{"type":"tool_use"}'
        self.assertEqual(ask(ROUTES["kimi"], "test", 30).error, "unexpected_cli_event")

    @patch("agent_loop_breaker.routes.subprocess.run")
    def test_agy(self, invoke):
        invoke.return_value.returncode = 0
        invoke.return_value.stdout = '\n'.join(map(json.dumps, [
            {"event": "init", "init": {"model": "gemini-4-neon-medium"}},
            {"event": "result", "result": {"status": "SUCCESS", "response": '{"action":"wait"}',
                                           "usage": {"output_tokens": 2}}},
        ]))
        self.assertEqual(ask(ROUTES["neon-medium"], "test", 30), Reply("wait", usage={"output_tokens": 2}))
        self.assertEqual(ask(ROUTES["neon-low"], "test", 30).error, "model_mismatch")
        invoke.return_value.stdout = '[]'
        self.assertEqual(ask(ROUTES["neon-medium"], "test", 30).error, "invalid_envelope")


@patch("agent_loop_breaker.research_cli.ask")
class CommandTests(unittest.TestCase):
    def test_dry_run_and_rejections(self, ask):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["study"]), 0)
            self.assertEqual(main(["probe", "--panel", "all"]), 0)
            for args in (["study", "--live", "--out", "unused", "--max-calls", "8"],
                         ["probe", "--model", "kimi", "--model", "kimi"], ["study", "--repeats", "0"]):
                with self.assertRaises(SystemExit):
                    main(args)
        ask.assert_not_called()

    def test_plan_trace_report(self, ask):
        ask.return_value = Reply("poll", usage={"input": 20})
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as buf:
            out = str(Path(tmp) / "new")
            argv = ["study", "--model", "kimi", "--case", "progress", "--workers", "2",
                    "--live", "--max-calls", "45", "--out", out]
            self.assertEqual(main(argv), 0)
            self.assertEqual(main(["report", out]), 0)
            self.assertIn("interrupted_solvable=1", buf.getvalue())
            self.assertIn("verified_after_repeat_trigger=1", buf.getvalue())
            self.assertNotIn("0/0", buf.getvalue())
            path = Path(out) / "trials.jsonl"
            self.assertEqual(len(path.read_text().splitlines()), 5)
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main(argv)
                path.write_text(path.read_text() * 2)
                with self.assertRaises(SystemExit):
                    main(["report", out])

    def test_invalid_probe_is_not_a_success(self, ask):
        ask.return_value = Reply(error="timeout")
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as buf:
            out = str(Path(tmp) / "new")
            self.assertEqual(main(["probe", "--model", "kimi", "--live", "--max-calls", "1", "--out", out]), 1)
            self.assertEqual(main(["report", out]), 1)
            self.assertIn("valid=0/1", buf.getvalue())
