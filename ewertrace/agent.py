"""Goal-driven policy for obtaining a verified capture with enough pre-trigger context."""

import argparse
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from .client import Client, TransportError
from . import SCENARIOS

REQUIRED = {"get_status", "list_capture_jobs", "arm_capture_job", "get_result",
            "audit_alignment", "stop_capture_job"}
MAX_POLLS = 3
MAX_PAGES = 4


class Blocked(Exception):
    """No defensible next action under the current evidence and budget."""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


class Agent:
    def __init__(self, client, prior=2, budget=3):
        if type(prior) is not int or prior not in range(5) or type(budget) is not int or budget not in range(1, 4):
            raise ValueError("Goal or budget is out of bounds")
        self.client = client
        self.prior = prior
        self.budget = budget
        self.events = []
        self.captures = []

    def record(self, action, observation, **facts):
        self.events.append({"step": action, "result": observation, **facts})

    def plans(self):
        available = self.client.discover()
        require(REQUIRED <= available, "missing_tools")
        self.record("discover", "ready", tools=len(available))
        status = self.client.call("get_status")
        require(status.get("ok") and status.get("backend") == "synthetic", "unrecognized_backend")
        require(status.get("busy") is False, "recorder_busy")
        require(status.get("remaining", 0) > 0, "session_limit")
        jobs, offset, identity = [], 0, None
        for _ in range(MAX_PAGES):
            page = self.client.call("list_capture_jobs", action_id=1, limit=2, offset=offset)
            require(page.get("ok"), "catalog_unavailable")
            identity = identity or page["catalog"]
            require(page["catalog"] == identity, "catalog_changed")
            jobs.extend(page["jobs"])
            offset = page["next_offset"]
            if offset is None:
                break
        else:
            raise Blocked("catalog_budget")
        require(jobs and len({j["source_path"] for j in jobs}) == 1, "ambiguous_source")
        require(all(j["action_id"] == 1 for j in jobs), "wrong_action")
        self.record("catalog", "pinned", profiles=len(jobs), digest=identity["sha256"][:12])
        return identity, sorted(jobs, key=lambda j: (j["source_window"]["max_frames"], j["job_id"]))

    def mutation(self, name, **kwargs):
        request_id = uuid4().hex
        for attempt in range(2):
            response = self.client.call(name, request_id=request_id, **kwargs)
            require(response.get("request_id") == request_id or response.get("ok") is False, "wrong_receipt")
            if response.get("error") != "delivery_uncertain":
                require(response.get("ok") is True, response.get("error", "mutation_failed"))
                return response
            require(response.get("request_id") == request_id, "wrong_receipt")
            if not attempt:
                self.record(name, "delivery_uncertain", decision="retry with the same request ID")
        raise Blocked("delivery_uncertain")

    def sample(self, job, identity):
        receipt = self.mutation("arm_capture_job", job_id=job["job_id"], catalog_sha256=identity["sha256"])
        capture_id = receipt.get("capture_id")
        require(receipt.get("armed") is True and receipt.get("job_id") == job["job_id"]
                and receipt.get("catalog_id") == identity["catalog_id"]
                and receipt.get("catalog_sha256") == identity["sha256"]
                and isinstance(capture_id, str) and re.fullmatch("[0-9a-f]{32}", capture_id)
                and capture_id not in self.captures, "wrong_receipt")
        self.captures.append(capture_id)
        self.record("arm", "accepted", profile=job["job_id"], replayed=receipt.get("replayed", False))
        for poll in range(1, MAX_POLLS + 1):
            result = self.client.call("get_result", capture_id=capture_id)
            require(result.get("capture_id") == capture_id, "wrong_result")
            if result.get("status") != "in_progress":
                break
        else:
            stop = self.mutation("stop_capture_job", capture_id=capture_id)
            require(stop.get("state") == "stopped" and stop.get("capture_id") == capture_id,
                    "unconfirmed_stop")
            self.record("cancel", "stopped", polls=MAX_POLLS)
            raise Blocked("poll_budget")
        self.record("verify", result["status"], polls=poll, manifest=result.get("gpu", {}).get("manifestStatus"))
        require(result["status"] == "complete" and result["gpu"].get("manifestStatus") == "verified",
                "inconsistent_evidence")
        capture = result["capture"]
        require(capture["jobId"] == job["job_id"] and capture["catalogId"] == identity["catalog_id"]
                and capture["actionId"] == job["action_id"], "wrong_job")
        audit = self.client.call("audit_alignment", capture_id=capture_id)
        require(audit.get("capture_id") == capture_id and audit.get("status") == "complete"
                and result.get("trace_sha256") and result["trace_sha256"] == audit.get("trace_sha256")
                and result["manifest_sha256"] == audit.get("manifest_sha256"), "audit_mismatch")
        alignment = audit["alignment"]
        self.record("audit", alignment["coverage"], prior=alignment["prior_presents"],
                    aligned=alignment["preceding_poses"], draws=alignment["draws"])
        require(alignment["draws"] > 0 and alignment["draws"] == result["counts"]["gpuDraws"]
                and alignment["preceding_poses"] == alignment["draws"], "pose_coverage")
        return alignment["prior_presents"]

    def run(self):
        outcome = "blocked"
        try:
            identity, jobs = self.plans()
            minimum = 0
            while len(self.captures) < self.budget:
                candidates = [j for j in jobs if j["prior_presents"] >= minimum]
                require(candidates, "no_suitable_window")
                job = candidates[0]
                observed = self.sample(job, identity)
                if observed >= self.prior:
                    outcome, reason = "verified", "goal_met"
                    break
                # Replace the window only if we can compensate for the observed shortfall.
                minimum = job["prior_presents"] + self.prior - observed
                self.record("plan", "insufficient_history", need=self.prior, next_minimum=minimum)
            else:
                raise Blocked("capture_budget")
        except Blocked as exc:
            reason = str(exc)
        except (OSError, ValueError, KeyError, TypeError, TransportError):
            reason = "transport_or_contract_failure"
        return {"outcome": outcome, "reason": reason, "goal_prior_presents": self.prior,
                "captures": self.captures, "steps": self.events}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, default="recover")
    parser.add_argument("--prior", type=int, choices=range(5), default=2)
    parser.add_argument("--budget", type=int, choices=range(1, 4), default=3)
    parser.add_argument("--save", type=Path, help="New directory for the replay files and run.json.")
    parser.add_argument("--json", action="store_true", help="Print a machine-readable decision record.")
    args = parser.parse_args()
    try:
        with Client(args.scenario, args.save) as client:
            report = Agent(client, args.prior, args.budget).run()
        if args.save:
            with (args.save / "run.json").open("x", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
                f.write("\n")
    except (OSError, ValueError, TransportError):
        print("Could not start or save this run. Check the output directory and server.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"EwerTrace | {args.scenario} | goal: {args.prior} prior presents")
        for event in report["steps"]:
            facts = "  ".join(f"{k}={v}" for k, v in event.items() if k not in ("step", "result"))
            print(f"  {event['step']:18} {event['result']:28} {facts}".rstrip())
        print(f"{report['outcome'].upper()}  {report['reason']}  captures={len(report['captures'])}")
        if args.save and report["captures"]:
            print("Last capture:", report["captures"][-1])
    return 0 if report["outcome"] == "verified" else 2


if __name__ == "__main__":
    raise SystemExit(main())
