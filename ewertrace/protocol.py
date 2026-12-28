"""Newline-delimited MCP over stdio. One initialized session per transport."""

import json
import math
import sys
from typing import BinaryIO

from . import __version__

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18")
MAX_MESSAGE_BYTES = 64 * 1024


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def _parse_message(line: bytes):
    def reject_constant(value: str):
        raise ValueError(f"Invalid JSON constant {value}")

    def finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("Non-finite JSON number")
        return parsed

    def unique_fields(pairs: list[tuple[str, object]]) -> dict:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate JSON object field")
        return fields

    return json.loads(line.decode("utf-8"), parse_constant=reject_constant,
                      parse_float=finite_float, object_pairs_hook=unique_fields)


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class McpSession:
    def __init__(self, tools):
        self.tools = tools
        self.version = None
        self.initialized = False

    def response(self, message) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _error(None, -32600, "Invalid Request")
        method = message["method"]
        if "id" not in message:
            if method == "notifications/initialized" and self.version:
                self.initialized = True
            return None
        request_id = message["id"]
        if type(request_id) not in (int, str):
            return _error(None, -32600, "Invalid request ID")
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _error(request_id, -32602, "params must be an object")

        try:
            result = self.dispatch(method, params)
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}
            return response
        except RpcError as exc:
            return _error(request_id, exc.code, str(exc))
        except Exception:
            print("Tool dispatch failed", file=sys.stderr)
            return _error(request_id, -32603, "Internal server error")

    def dispatch(self, method: str, params: dict) -> dict:
        if method == "ping":
            return {}
        if method == "initialize":
            if self.version is not None:
                raise RpcError(-32600, "Session already initialized")
            version = params.get("protocolVersion")
            client_info = params.get("clientInfo")
            if (
                not isinstance(version, str) or not isinstance(params.get("capabilities"), dict)
                or not isinstance(client_info, dict) or not isinstance(client_info.get("name"), str)
                or not isinstance(client_info.get("version"), str)
            ):
                raise RpcError(-32602, "initialize requires protocolVersion, capabilities, and clientInfo")
            self.version = version if version in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return {
                "protocolVersion": self.version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "EwerTrace", "version": __version__},
            }
        if not self.initialized:
            raise RpcError(-32002, "Session is not initialized")
        if method == "tools/list":
            if "cursor" in params:
                raise RpcError(-32602, "This server did not issue a pagination cursor")
            return {"tools": list(self.tools.schemas.values())}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise RpcError(-32602, "tools/call requires a tool name and an arguments object")
            if name not in self.tools.schemas:
                raise RpcError(-32602, "Unknown tool")
            payload = self.tools.call(name, arguments)
            return {
                "content": [{"type": "text", "text": _json(payload)}],
                "structuredContent": payload,
                "isError": payload.get("ok") is False or payload.get("status") in {"error", "invalid_capture_id"},
            }
        raise RpcError(-32601, "Method not found")


def serve(source: BinaryIO, sink: BinaryIO, tools) -> None:
    session = McpSession(tools)
    while line := source.readline(MAX_MESSAGE_BYTES + 1):
        if len(line) > MAX_MESSAGE_BYTES:
            while line and not line.endswith(b"\n"):
                line = source.readline(MAX_MESSAGE_BYTES + 1)
            response = _error(None, -32700, "MCP message exceeds the size limit")
        elif not line.strip():
            continue
        elif not line.endswith(b"\n"):
            response = _error(None, -32700, "Missing MCP message delimiter")
        else:
            try:
                message = _parse_message(line)
            except (ValueError, RecursionError):
                response = _error(None, -32700, "Parse error")
            else:
                response = session.response(message)
        if response is not None:
            sink.write(_json(response).encode("utf-8") + b"\n")
            sink.flush()
