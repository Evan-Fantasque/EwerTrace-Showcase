"""Bounded browsing of the public replay catalog."""

import hashlib
import json
import math
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("jobs.json")
MAX_CATALOG_BYTES = 16 * 1024 * 1024
MAX_JOBS = 4096
MAX_NAME_LENGTH = 256
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 20
MAX_PAGE_ROWS_BYTES = 24 * 1024


def _text(value, maximum: int) -> str:
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError("Invalid catalog text field.")
    return value


def _seconds(value) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 120 or not math.isfinite(value):
        raise ValueError("Invalid catalog time field.")
    return value


def _positive_int(value, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("Invalid catalog integer field.")
    return value


def _bool(value) -> bool:
    if type(value) is not bool:
        raise ValueError("Invalid catalog boolean field.")
    return value


def _path(value) -> str:
    return _text(value, 1024).replace("\\", "/").strip().lower()


def _window(job: dict) -> dict | None:
    for key, kind in (("sourceWindow", "geometry"), ("textureWindow", "texture"),
                      ("geometryWindow", "geometry_multicandidate")):
        if key not in job:
            continue
        window = job[key]
        wait = _bool(window.get("waitForTrigger", False))
        return {
            "kind": kind,
            "start": "cast_phase_trigger_after_source_create" if wait else "source_create_plus_delay",
            "wait_for_trigger": wait,
            "source_delay_seconds": _seconds(window.get("sourceDelaySeconds", 0)),
            "max_seconds": _seconds(window["maxSeconds"]),
            "max_frames": _positive_int(window["maxFrames"], 240),
        }
    return None


def _project(job: dict) -> dict:
    window = _window(job)
    if not window:
        raise ValueError("A bounded window is required.")
    frames = _positive_int(job["framesIncludingTrigger"], 240)
    if frames > window["max_frames"]:
        raise ValueError("Pre-trigger frames exceed the capture budget.")
    return {
        "job_id": _text(job["id"], 128),
        "action_id": _positive_int(job["actionId"], (1 << 32) - 1),
        "name": _text(job["name"], MAX_NAME_LENGTH),
        "source_path": _path(job["source"]),
        "source_window": window,
        "prior_presents": frames - 1,
    }


def list_jobs(path: Path, filters: dict) -> dict:
    if type(filters.get("limit", 1)) is not int or not 1 <= filters.get("limit", 1) <= MAX_PAGE_SIZE:
        return {"ok": False, "error": "invalid_limit"}
    if type(filters.get("offset", 0)) is not int or not 0 <= filters.get("offset", 0) <= MAX_JOBS:
        return {"ok": False, "error": "invalid_offset"}
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_CATALOG_BYTES + 1)
        if len(raw) > MAX_CATALOG_BYTES:
            raise ValueError("Catalog exceeds the local read limit.")
        catalog = json.loads(raw.decode("utf-8-sig"))
        schema_version = catalog["schemaVersion"]
        if type(schema_version) is not int or schema_version != 1:
            return {"ok": False, "error": "unsupported_catalog_version", "message": "This MCP client reads catalog schema version 1."}
        catalog_id = _text(catalog["catalogId"], 128)
        jobs = catalog["jobs"]
        if not catalog_id or not isinstance(jobs, list) or len(jobs) > MAX_JOBS:
            raise ValueError("Catalog IDs or job count are invalid.")
        if len({job["id"] for job in jobs}) != len(jobs):
            raise ValueError("Catalog contains duplicate job IDs.")
        name_query = filters.get("name", "").casefold()
        matches = [job for job in jobs if (
            ("job_id" not in filters or job["id"] == filters["job_id"])
            and ("action_id" not in filters or job["actionId"] == filters["action_id"])
            and (not name_query or name_query in job["name"].casefold())
        )]
        matches.sort(key=lambda job: (job.get("priority", 0), job["id"]))
        offset = filters.get("offset", 0)
        limit = filters.get("limit", DEFAULT_PAGE_SIZE)
        page = []
        page_bytes = 0
        for job in matches[offset:offset + limit]:
            row = _project(job)
            row_bytes = len(json.dumps(row, separators=(",", ":"))) + 1
            if row_bytes > MAX_PAGE_ROWS_BYTES:
                raise ValueError("Catalog row exceeds the response limit.")
            if page_bytes + row_bytes > MAX_PAGE_ROWS_BYTES:
                break
            page.append(row)
            page_bytes += row_bytes
    except OSError:
        return {"ok": False, "error": "catalog_unavailable", "message": "The replay capture catalog could not be read."}
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return {"ok": False, "error": "invalid_catalog", "message": "The replay capture catalog could not be interpreted."}

    return {
        "ok": True,
        "catalog": {"catalog_id": catalog_id, "schema_version": schema_version,
                    "sha256": hashlib.sha256(raw).hexdigest()},
        "progress_status": "not_read",
        "offset": offset,
        "limit": limit,
        "total_jobs": len(jobs),
        "matched_jobs": len(matches),
        "next_offset": offset + len(page) if offset + len(page) < len(matches) else None,
        "jobs": page,
    }
