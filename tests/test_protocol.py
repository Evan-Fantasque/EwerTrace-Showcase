from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

from ewertrace import catalog, protocol
from ewertrace.replay import Recorder
from ewertrace.server import Toolbox


def message(method, params=None, request_id=1):
    data = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        data["id"] = request_id
    return data


INIT = message("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}})
READY = message("notifications/initialized", request_id=None)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.recorder = Recorder(self.root, "normal")
        self.tools = Toolbox(self.recorder)

    def send(self, *frames):
        source = BytesIO(b"".join(
            f if isinstance(f, bytes) else json.dumps(f).encode() + b"\n" for f in frames))
        output = BytesIO()
        protocol.serve(source, output, self.tools)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_handshake_and_tool_discovery(self):
        replies = self.send(message("tools/list"), INIT, message("tools/list"), READY,
                            message("tools/list", request_id="list"), INIT)
        self.assertEqual(len(replies), 5)
        self.assertEqual(replies[0]["error"]["code"], -32002)
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(replies[2]["error"]["code"], -32002)
        self.assertEqual(replies[3]["id"], "list")
        self.assertEqual(len(replies[3]["result"]["tools"]), 6)
        self.assertEqual(replies[4]["error"]["code"], -32600)

    def test_strict_frames_can_recover(self):
        replies = self.send(b'{"x":1e999}\n', b'{"x":0,"x":1}\n', b'{"x":NaN}\n', b'\xff\n',
                            b"x" * (protocol.MAX_MESSAGE_BYTES + 1) + b"\n",
                            message("ping"), b"{}")
        self.assertEqual([r.get("error", {}).get("code") for r in replies],
                         [-32700] * 5 + [None, -32700])

    def test_unknown_tools_and_wrong_types(self):
        replies = self.send(INIT, READY, message("tools/call", {"name": "execute"}),
                            message("tools/call", {"name": "get_status", "arguments": []}),
                            message("ping", request_id=True))
        self.assertEqual([r["error"]["code"] for r in replies[1:]], [-32602, -32602, -32600])

    def test_tool_errors_do_not_reach_recorder(self):
        for name, args in [("get_status", {"extra": "unexpected"}), ("list_capture_jobs", {"limit": True}),
                           ("list_capture_jobs", {"offset": -1}), ("list_capture_jobs", {"limit": 21}),
                           ("get_result", {"capture_id": "../data"}), ("stop_capture_job", {}),
                           ("arm_capture_job", {"job_id": "probe"})]:
            r = self.send(INIT, READY, message("tools/call", {"name": name, "arguments": args}))[-1]["result"]
            self.assertTrue(r["isError"])
            self.assertEqual(json.loads(r["content"][0]["text"]), r["structuredContent"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_catalog_is_sorted_paged_and_fingerprinted(self):
        first = self.tools.call("list_capture_jobs", {"limit": 2})
        second = self.tools.call("list_capture_jobs", {"offset": first["next_offset"]})
        self.assertEqual([j["job_id"] for j in first["jobs"] + second["jobs"]],
                         ["probe", "context", "extended"])
        self.assertEqual(first["catalog"], second["catalog"])
        self.assertIsNone(second["next_offset"])

    def test_duplicate_jobs_and_budget_are_rejected(self):
        temp = self.root / "catalog.json"
        for duplicate in (True, False):
            value = json.loads(catalog.DEFAULT_PATH.read_bytes())
            if duplicate:
                value["jobs"].append(value["jobs"][0])
            else:
                value["jobs"][0]["framesIncludingTrigger"] = 99
            temp.write_text(json.dumps(value), encoding="utf-8")
            self.assertEqual(catalog.list_jobs(temp, {})["error"], "invalid_catalog")

    def test_stale_catalog_cannot_start(self):
        reply = self.tools.call("arm_capture_job", {"job_id": "probe", "request_id": "1" * 32,
                                                   "catalog_sha256": "0" * 64})
        self.assertEqual(reply["error"], "catalog_changed")
        self.assertEqual(self.recorder.captures, 0)
