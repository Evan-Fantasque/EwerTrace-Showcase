"""Validate a saved EwerTrace timing pair offline, without an MCP session."""

import argparse
import json
from pathlib import Path

from .evidence import get_result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("capture_id")
    args = parser.parse_args()
    result = get_result(args.folder, args.capture_id, alignment=True)
    # Even an untrusted job name should never reach the console.
    result.pop("capture", None)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
