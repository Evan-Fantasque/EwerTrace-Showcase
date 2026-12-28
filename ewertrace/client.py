"""Small synchronous MCP host for the local policy agent."""

import json
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from threading import Thread


class TransportError(RuntimeError):
    pass


class Client:
    """One outstanding JSON-RPC request, bounded responses and a per-call deadline."""

    def __init__(self, scenario, save: Path | None = None):
        self.command = [sys.executable, "-B", "-m", "ewertrace.server", "--scenario", scenario]
        if save:
            self.command += ["--save", str(save)]
        self.mailbox = Queue()
        self.sequence = 0

    def _receive(self):
        while True:
            line = self.child.stdout.readline(65537)
            self.mailbox.put(line)
            if not line or len(line) > 65536:
                return

    def __enter__(self):
        self.child = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.reader = Thread(target=self._receive, daemon=True)
        self.reader.start()
        try:
            init = self.rpc("initialize", {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "ewertrace-policy", "version": "1.0.0"},
            })
            if init.get("protocolVersion") != "2025-11-25" or "tools" not in init.get("capabilities", {}):
                raise TransportError("unsupported_session")
            self.rpc("notifications/initialized", {}, notify=True)
            return self
        except BaseException:
            self.close()
            raise

    def rpc(self, method, params, *, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self.sequence += 1
            msg["id"] = self.sequence
        self.child.stdin.write((json.dumps(msg, allow_nan=False) + "\n").encode())
        self.child.stdin.flush()
        if notify:
            return None
        try:
            raw = self.mailbox.get(timeout=5)
        except Empty as exc:
            raise TransportError("transport_timeout") from exc
        if not raw or len(raw) > 65536 or not raw.endswith(b"\n"):
            raise TransportError("invalid_response_frame")
        reply = json.loads(raw)
        if (reply.get("jsonrpc") != "2.0" or reply.get("id") != self.sequence
                or "error" in reply or not isinstance(reply.get("result"), dict)):
            raise TransportError("rpc_failed")
        return reply["result"]

    def discover(self):
        return {item["name"] for item in self.rpc("tools/list", {})["tools"]}

    def call(self, name, **arguments):
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        data = reply.get("structuredContent")
        if not isinstance(data, dict) or (reply.get("isError") and not data.get("error")):
            raise TransportError("invalid_tool_result")
        return data

    def close(self):
        try:
            self.child.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.reader.join(timeout=1)
        self.child.stdout.close()

    def __exit__(self, *exc):
        self.close()
