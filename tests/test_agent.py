from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from ewertrace.agent import Agent
from ewertrace.client import Client
from ewertrace.evidence import get_result


class AgentTests(unittest.TestCase):
    def run_case(self, scenario, *, prior=2, budget=3):
        with Client(scenario) as client:
            report = Agent(client, prior, budget).run()
            status = client.call("get_status")
            self.assertEqual(status["started"], len(report["captures"]))
            self.assertEqual(status["busy"], scenario == "busy")
            return report

    def test_lost_receipt_retries_without_a_second_side_effect(self):
        result = self.run_case("recover")
        self.assertEqual(result["outcome"], "verified")
        starts = [s for s in result["steps"] if s["step"] == "arm"]
        self.assertEqual([s["profile"] for s in starts], ["probe", "context"])
        self.assertEqual([s["replayed"] for s in starts], [True, False])

    def test_smaller_goal_finishes_after_probe(self):
        result = self.run_case("normal", prior=0)
        self.assertEqual(result["reason"], "goal_met")
        self.assertEqual(len(result["captures"]), 1)

    def test_larger_goal_skips_short_window(self):
        result = self.run_case("normal", prior=4)
        self.assertEqual(result["reason"], "goal_met")
        self.assertEqual([s["profile"] for s in result["steps"] if s["step"] == "arm"],
                         ["probe", "extended"])

    def test_observed_history_controls_next_window(self):
        result = self.run_case("shortfall")
        self.assertEqual(result["reason"], "goal_met")
        self.assertEqual([s["prior"] for s in result["steps"] if s["step"] == "audit"], [0, 1, 3])

    def test_bounded_failures(self):
        for scenario, budget, reason, starts in [
            ("normal", 1, "capture_budget", 1), ("shortfall", 2, "capture_budget", 2),
            ("busy", 3, "recorder_busy", 0), ("corrupt", 3, "inconsistent_evidence", 1),
            ("foreign", 3, "pose_coverage", 1), ("stalled", 3, "poll_budget", 1),
        ]:
            with self.subTest(scenario=scenario):
                report = self.run_case(scenario, budget=budget)
                self.assertEqual(report["outcome"], "blocked")
                self.assertEqual(report["reason"], reason)
                self.assertEqual(len(report["captures"]), starts)

    def test_mutations_are_bound_to_request_and_capture(self):
        with Client("normal") as c:
            digest = c.call("list_capture_jobs")["catalog"]["sha256"]
            params = {"catalog_sha256": digest, "request_id": "1" * 32, "job_id": "probe"}
            first = c.call("arm_capture_job", **params)
            self.assertEqual(first["capture_id"], c.call("arm_capture_job", **params)["capture_id"])
            params["job_id"] = "extended"
            self.assertEqual(c.call("arm_capture_job", **params)["error"], "request_id_conflict")
            params["request_id"] = "2" * 32
            self.assertEqual(c.call("arm_capture_job", **params)["error"], "busy")
            error = c.call("stop_capture_job", capture_id="0" * 32, request_id="3" * 32)
            self.assertEqual(error["error"], "not_active")
            self.assertTrue(c.call("get_status")["busy"])
            stop = {"capture_id": first["capture_id"], "request_id": "4" * 32}
            self.assertEqual(c.call("stop_capture_job", **stop)["state"], "stopped")
            self.assertTrue(c.call("stop_capture_job", **stop)["replayed"])
            self.assertEqual(c.call("get_result", capture_id=first["capture_id"])["status"], "partial")

    def test_missing_tool_blocks_before_side_effects(self):
        with Client("normal") as c:
            with patch.object(c, "discover", return_value={"arm_capture_job"}):
                self.assertEqual(Agent(c).run()["reason"], "missing_tools")
            self.assertEqual(c.call("get_status")["started"], 0)

    def test_offline_audit_after_server_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "capture"
            with Client("recover", root) as c:
                result = Agent(c).run()
            record = get_result(root, result["captures"][-1], alignment=True)
            self.assertEqual(record["alignment"]["prior_presents"], 2)
            self.assertEqual(record["alignment"]["atomic_snapshot"], "not_recorded_by_these_streams")
            self.assertNotIn(str(root), json.dumps(record))
