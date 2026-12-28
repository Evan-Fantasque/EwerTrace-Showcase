"""A deterministic stand-in for the private recorder. No client or GPU required."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from . import catalog
from .evidence import get_result

MAX_CAPTURES = 8


def fixture(job, catalog_id, capture_id, scenario):
    """Create a pair of independent streams with a shared integer clock."""
    source = job["source_path"]
    identity = {"jobId": job["job_id"], "catalogId": catalog_id, "nativeRequestId": capture_id}
    profile = {"jobId": job["job_id"], "effect": source, "actionId": job["action_id"],
               "sourceSha256": sha256(source.encode()).hexdigest()}
    header = {**identity, "gpuProfile": profile, "actionId": job["action_id"], "source": source,
              "captureMode": "synthetic", "gpu": {"enabled": True, "requestId": capture_id}}
    clock = {"requestId": capture_id, "path": source, "instanceSequence": 1, "qpcFrequency": 10000}
    mark = {**clock, "markResult": 1, "markEnteredQpc": 1023, "markReturnedQpc": 1027}
    rows = [{"kind": "session_header", "data": header}, {"kind": "gpu_window_source_marked", "data": mark}]
    draws = []
    for frame in (100, 101):
        start = 1000 + (frame - 100) * 100
        pose = {**clock, "observedActorId": 1, "subjectMatch": scenario != "foreign",
                "beginQpc": start + 30, "endQpc": start + 40,
                "frameworkClock": {"frame": frame, "deltaSeconds": 0.01}}
        rows.append({"kind": "trajectory_framework_pose", "data": pose})
        draws.append({"presentSerial": frame, "qpc": start + 70,
                      "indexedCommand": {"stableRead": True, "captureQpc": start + 60}})
    terminal = {**identity, "reason": "gpu_capture_finished", "nativeStatus": "complete",
                "droppedBeforeEnd": 0, "nativeDrawsCaptured": len(draws), "nativeLastError": "",
                "captureResult": {"requestAccepted": True, "captureObserved": True}}
    rows.append({"kind": "session_end", "data": terminal})
    lead = job["prior_presents"]
    if scenario == "shortfall":
        lead = max(0, lead - 1)
    manifest = {
        "requestId": capture_id, "state": "complete", "profile": profile,
        "target": {"effect": source, "actionId": job["action_id"]},
        "clock": {"qpcFrequency": 10000, "sourceMarkQpc": 1025},
        "presentTimeline": {"schemaVersion": 1, "omitted": 0, "firstSerial": 100 - lead,
                            "qpc": list(range(1000 - 100 * lead, 1201, 100))},
        "draws": draws[:-1] if scenario == "corrupt" else draws,
    }
    return rows, manifest


@dataclass
class Pending:
    capture_id: str
    trace: Path
    tail: list
    manifest: dict
    polls: int = 0


class Recorder:
    """A single writer. Polls advance virtual time for deterministic tests."""

    def __init__(self, root: Path, scenario: str):
        self.root = root
        self.scenario = scenario
        self.active: Pending | None = None
        self.receipts = {}
        self.captures = 0

    def status(self):
        return {"ok": True, "backend": "synthetic", "busy": self.active is not None or self.scenario == "busy",
                "started": self.captures, "remaining": MAX_CAPTURES - self.captures}

    def mutate(self, operation, args):
        key = args["request_id"]
        if key in self.receipts:
            previous, params, response = self.receipts[key]
            if previous != operation or params != args:
                return {"ok": False, "error": "request_id_conflict"}
            return {**response, "replayed": True}

        if operation == "arm_capture_job":
            result = self.arm(**args)
        else:
            result = self.stop(**args)
        if not result["ok"]:
            return result
        self.receipts[key] = operation, dict(args), result
        if self.scenario == "recover" and operation == "arm_capture_job" and self.captures == 1:
            # Simulate an application-level timeout *after* a successful side effect.
            return {"ok": False, "error": "delivery_uncertain", "request_id": key}
        return result

    def arm(self, job_id, request_id, catalog_sha256):
        if self.status()["busy"]:
            return {"ok": False, "error": "busy"}
        if self.captures >= MAX_CAPTURES:
            return {"ok": False, "error": "session_limit"}
        page = catalog.list_jobs(catalog.DEFAULT_PATH, {"job_id": job_id})
        if not page["ok"]:
            return page
        if page["catalog"]["sha256"] != catalog_sha256:
            return {"ok": False, "error": "catalog_changed"}
        if not page["jobs"]:
            return {"ok": False, "error": "unknown_job"}
        capture_id = uuid4().hex
        catalog_id = page["catalog"]["catalog_id"]
        rows, manifest = fixture(page["jobs"][0], catalog_id, capture_id, self.scenario)
        trace = self.root / f"vfx-{self.captures + 1:02d}.jsonl"
        with trace.open("x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rows[0]) + "\n")
        self.active = Pending(capture_id, trace, rows[1:], manifest)
        self.captures += 1
        return {"ok": True, "armed": True, "request_id": request_id, "capture_id": capture_id,
                "job_id": job_id, "catalog_id": catalog_id, "catalog_sha256": catalog_sha256}

    def result(self, capture_id):
        task = self.active
        if task and task.capture_id == capture_id:
            task.polls += 1
            if task.polls >= 2 and self.scenario != "stalled":
                path = self.root / "NativeGpu" / capture_id
                path.mkdir(parents=True)
                with (path / "manifest.json").open("x", encoding="utf-8") as f:
                    json.dump(task.manifest, f)
                with task.trace.open("a", encoding="utf-8", newline="\n") as f:
                    for row in task.tail:
                        f.write(json.dumps(row) + "\n")
                self.active = None
        return get_result(self.root, capture_id)

    def stop(self, capture_id, request_id):
        task = self.active
        if task is None or task.capture_id != capture_id:
            return {"ok": False, "error": "not_active"}
        end = task.tail[-1]
        end["data"].update(reason="cancelled", nativeStatus="cancelled", nativeDrawsCaptured=0)
        with task.trace.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(end) + "\n")
        self.active = None
        return {"ok": True, "request_id": request_id, "capture_id": capture_id, "state": "stopped"}
