import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ewertrace import catalog
from ewertrace.evidence import get_result
from ewertrace.replay import fixture
from ewertrace.timing import compare_recordings


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cid = "a" * 32
        job = catalog.list_jobs(catalog.DEFAULT_PATH, {"job_id": "context"})["jobs"][0]
        self.rows, self.manifest = fixture(job, "test", self.cid, "normal")
        self.trace = self.root / "vfx-not-the-id.jsonl"
        self.gpu = self.root / "NativeGpu" / self.cid / "manifest.json"
        self.gpu.parent.mkdir(parents=True)

    def save(self):
        self.trace.write_text("".join(json.dumps(row) + "\n" for row in self.rows), encoding="utf-8")
        self.gpu.write_text(json.dumps(self.manifest), encoding="utf-8")
        return get_result(self.root, self.cid, alignment=True)

    def test_looks_up_header_id_not_filename(self):
        self.assertEqual(self.save()["status"], "complete")
        self.assertEqual(get_result(self.root, "b" * 32)["status"], "not_found")
        self.assertEqual(get_result(self.root, "../data")["status"], "invalid_capture_id")

    def test_duplicate_ids_never_choose_a_file(self):
        self.save()
        (self.root / "vfx-second.jsonl").write_bytes(self.trace.read_bytes())
        self.assertEqual(get_result(self.root, self.cid)["status"], "duplicate_capture_id")

    def test_manifest_path_in_trace_is_never_opened(self):
        self.rows[-1]["data"]["nativeManifestPath"] = "elsewhere.json"
        self.save()
        self.gpu.rename(self.root / "elsewhere.json")
        self.assertEqual(get_result(self.root, self.cid)["gpu"]["manifestStatus"], "missing")

    def test_incomplete_trace_is_not_a_verified_pair(self):
        self.save()
        self.trace.write_bytes(self.trace.read_bytes()[:-1])
        self.assertEqual(get_result(self.root, self.cid)["status"], "partial")
        self.rows.pop()
        self.assertEqual(self.save()["status"], "in_progress")

    def test_terminal_and_writer_failures(self):
        for key, value in [("jobId", "other"), ("catalogId", None), ("reason", "cancelled"),
                           ("nativeDrawsCaptured", 1), ("droppedBeforeEnd", 1), ("nativeLastError", "error")]:
            with self.subTest(key=key):
                original = self.rows[-1]["data"][key]
                self.rows[-1]["data"][key] = value
                self.assertEqual(self.save()["status"], "partial")
                self.rows[-1]["data"][key] = original

    def test_mismatched_manifest_is_not_verified(self):
        self.manifest["requestId"] = "f" * 32
        self.assertEqual(self.save()["gpu"]["manifestStatus"], "request_id_mismatch")

    def test_untrusted_symlink_is_rejected(self):
        self.save()
        outside = self.root / "elsewhere.json"
        if os.name == "nt":
            # Directory junctions work without the Windows symlink privilege.
            import _winapi
            redirected = self.root / "redirected"
            self.gpu.parent.rename(redirected)
            try:
                _winapi.CreateJunction(str(redirected), str(self.gpu.parent))
            except PermissionError:
                self.skipTest("This runtime disallows junction creation")
        else:
            self.gpu.rename(outside)
            self.gpu.symlink_to(outside)
        self.assertEqual(get_result(self.root, self.cid)["gpu"]["manifestStatus"], "unsafe_path")

    def test_different_clocks_and_sources(self):
        self.manifest["clock"]["sourceMarkQpc"] = 500
        self.assertEqual(self.save()["status"], "partial")
        self.manifest["clock"]["sourceMarkQpc"] = 1024
        self.manifest["profile"] = {**self.manifest["profile"], "sourceSha256": "0" * 64}
        self.assertEqual(self.save()["status"], "partial")

    def test_non_monotonic_present_is_rejected(self):
        self.manifest["presentTimeline"]["qpc"][2] = 1
        self.assertEqual(self.save()["status"], "partial")

    def test_missing_present_timeline_cannot_establish_causality(self):
        self.manifest.pop("presentTimeline")
        result = self.save()
        self.assertEqual(result["alignment"]["coverage"], "within_saved_draws_only")
        self.assertEqual(result["alignment"]["preceding_poses"], 0)

    def test_foreign_pose_is_excluded(self):
        self.rows[2]["data"]["instanceSequence"] += 1
        self.assertEqual(self.save()["alignment"]["preceding_poses"], 1)

    def test_preceding_pose_must_belong_to_same_present(self):
        self.rows[2]["data"].update(beginQpc=930, endQpc=940)
        self.assertEqual(self.save()["alignment"]["preceding_poses"], 1)

    def test_indexed_clock_preferred_and_fallback_explicit(self):
        self.manifest["draws"][1]["indexedCommand"]["stableRead"] = False
        report = compare_recordings(self.rows, self.manifest)
        self.assertEqual([draw["clock"] for draw in report["draws"]],
                         ["indexed_call_qpc", "draw_recorded_qpc"])
        self.assertEqual([draw["previous_age_ms"] for draw in report["draws"]], [2, 3])
