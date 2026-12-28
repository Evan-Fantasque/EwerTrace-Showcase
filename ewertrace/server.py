"""Start a local MCP server with an isolated, synthetic workspace per session."""

import argparse
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from . import SCENARIOS, catalog, evidence, protocol
from .replay import Recorder


HEX_ID = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
JOB = {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,128}$"}


def tool(name, description, fields, required=()):
    schema = {"type": "object", "properties": fields, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema}


TOOLS = [
    tool("get_status", "Check if the synthetic recorder has a free slot and remaining capacity.", {}),
    tool("list_capture_jobs", "Browse available capture windows. Pin the returned catalog digest when arming.",
         {"job_id": JOB, "action_id": {"type": "integer", "minimum": 1, "maximum": 4294967295},
          "offset": {"type": "integer", "minimum": 0, "maximum": catalog.MAX_JOBS},
          "limit": {"type": "integer", "minimum": 1, "maximum": catalog.MAX_PAGE_SIZE}}),
    tool("arm_capture_job", "Start one synthetic capture. Retry delivery_uncertain with identical arguments.",
         {"job_id": JOB, "request_id": HEX_ID, "catalog_sha256": DIGEST},
         ("job_id", "request_id", "catalog_sha256")),
    tool("get_result", "Advance a pending replay one tick and check trace and GPU manifest consistency.",
         {"capture_id": HEX_ID}, ("capture_id",)),
    tool("audit_alignment", "Recheck a completed pair and measure prior frames and pose coverage.",
         {"capture_id": HEX_ID}, ("capture_id",)),
    tool("stop_capture_job", "Cancel only the specified active capture. Use a fresh request ID.",
         {"capture_id": HEX_ID, "request_id": HEX_ID}, ("capture_id", "request_id")),
]


def valid(schema, arguments):
    """Validate the two scalar types in this tool surface against the advertised schema."""
    fields = schema["properties"]
    if arguments.keys() - fields.keys() or set(schema.get("required", ())) - arguments.keys():
        return False
    for name, value in arguments.items():
        rule = fields[name]
        if rule["type"] == "integer":
            if type(value) is not int or not rule["minimum"] <= value <= rule["maximum"]:
                return False
        elif rule["type"] == "string":
            if not isinstance(value, str) or not re.fullmatch(rule["pattern"], value):
                return False
        else:
            return False
    return True


class Toolbox:
    schemas = {spec["name"]: spec for spec in TOOLS}

    def __init__(self, recorder):
        self.recorder = recorder

    def call(self, name, arguments):
        if not valid(self.schemas[name]["inputSchema"], arguments):
            return {"ok": False, "error": "invalid_arguments"}
        if name == "get_status":
            return self.recorder.status()
        if name == "list_capture_jobs":
            return catalog.list_jobs(catalog.DEFAULT_PATH, arguments)
        if name == "get_result":
            return self.recorder.result(**arguments)
        if name == "audit_alignment":
            return evidence.get_result(self.recorder.root, arguments["capture_id"], alignment=True)
        if name in ("arm_capture_job", "stop_capture_job"):
            return self.recorder.mutate(name, arguments)
        raise ValueError("Unhandled tool")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    parser.add_argument("--save", type=Path, help="Keep generated evidence in a new directory.")
    args = parser.parse_args()

    def run(root):
        protocol.serve(sys.stdin.buffer, sys.stdout.buffer, Toolbox(Recorder(root, args.scenario)))

    if args.save:
        try:
            args.save.mkdir(parents=True, exist_ok=False)
        except OSError:
            parser.error("--save requires a new, writable directory")
        run(args.save)
    else:
        with TemporaryDirectory(prefix="ewertrace-") as directory:
            run(Path(directory))


if __name__ == "__main__":
    main()
