"""Bounded, read-only verification of trace/manifest pairs."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
from typing import Any

from .protocol import _parse_message
from .timing import compare_recordings

CAPTURE_ID = re.compile(r"[a-f0-9]{32}")
_MAX_ROOT_FILES = 256
_MAX_HEADER_BYTES = 64 * 1024
_MAX_TRACE_BYTES = 8 * 1024 * 1024
_MAX_MANIFEST_BYTES = 8 * 1024 * 1024
_MAX_GAPS = 8


def _append_gap(result: dict[str, Any], gap: str) -> None:
    gaps = result.setdefault("gaps", [])
    if gap not in gaps and len(gaps) < _MAX_GAPS:
        gaps.append(gap)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _has_symlink_component(root: Path, path: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        try:
            if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
                return True
        except OSError:
            return True
    return False


def _file_signature(path: Path) -> tuple[int, int, int]:
    info = path.stat()
    return (int(info.st_size), int(info.st_mtime_ns), int(info.st_ctime_ns))


def _candidate_names(root: Path) -> list[Path]:
    entries: list[Path] = []
    with os.scandir(root) as iterator:
        for item in iterator:
            if not item.name.startswith("vfx-") or not item.name.endswith(".jsonl"):
                continue
            if len(entries) >= _MAX_ROOT_FILES:
                raise ValueError("too many trace files in output root")
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                entries.append(root / item.name)
    return entries


def _catalog_payload(row: dict) -> dict:
    data = row.get("data")
    return data if isinstance(data, dict) else {}


def _catalog_capture_id(data: dict) -> str | None:
    if not data.get("jobId"):
        return None
    if "nativeRequestId" in data:
        return data["nativeRequestId"]
    gpu = data.get("gpu")
    return gpu.get("requestId") if isinstance(gpu, dict) else None


def _header_id(path: Path) -> str | None:
    with path.open("rb") as stream:
        line = stream.readline(_MAX_HEADER_BYTES + 1)
    if len(line) > _MAX_HEADER_BYTES:
        raise ValueError("Oversized header")
    row = _parse_message(line)
    if isinstance(row, dict) and row.get("kind") == "session_header":
        return _catalog_capture_id(_catalog_payload(row))
    return None


def _read(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Input exceeds scan budget")
    return raw


def _verify_catalog_manifest(root: Path, capture_id: str, header_gpu: dict,
                             end: dict, result: dict) -> str:
    if header_gpu.get("requestId") != capture_id:
        _append_gap(result, "catalog GPU request id does not match the capture id")
        return "request_id_mismatch"
    reported = end.get("captureResult")
    if (not isinstance(reported, dict) or reported.get("requestAccepted") is not True
            or reported.get("captureObserved") is not True or end.get("nativeStatus") != "complete"
            or end.get("nativeLastError") != ""):
        _append_gap(result, "catalog terminal does not confirm a completed native capture")
        return "unconfirmed"
    status, manifest = _read_manifest(root, capture_id, result)
    if manifest is None:
        return status
    draws = manifest.get("draws")
    if manifest.get("state") != "complete" or not isinstance(draws, list):
        _append_gap(result, "GPU manifest is not complete or has no draw list")
        return "incomplete"
    if type(end.get("nativeDrawsCaptured")) is not int or end["nativeDrawsCaptured"] != len(draws):
        _append_gap(result, "GPU terminal and manifest draw counts disagree")
        return "count_mismatch"
    result["counts"]["candidateDraws"] = len(draws)
    result["counts"]["gpuDraws"] = len(draws)
    result["gpu"]["verification"] = "request_id_state_and_draw_count"
    result["_manifest"] = manifest
    return "verified"


def _read_manifest(root: Path, capture_id: str, result: dict) -> tuple[str, dict | None]:
    # Derive the only accepted location from the validated ID. Trace paths are evidence only.
    native_dir = root / "NativeGpu" / capture_id
    manifest_path = native_dir / "manifest.json"
    try:
        if _has_symlink_component(root, manifest_path):
            _append_gap(result, "GPU manifest path contains a symbolic link")
            return "unsafe_path", None
        resolved_dir = native_dir.resolve(strict=True)
        resolved_manifest = manifest_path.resolve(strict=True)
        if not _is_within(resolved_dir, root) or not _is_within(resolved_manifest, root):
            _append_gap(result, "GPU manifest path resolves outside the output root")
            return "unsafe_path", None
        if resolved_manifest.parent != resolved_dir or not resolved_manifest.is_file():
            _append_gap(result, "GPU manifest is missing from the request directory")
            return "missing", None
        if resolved_manifest.stat().st_size > _MAX_MANIFEST_BYTES:
            _append_gap(result, "GPU manifest exceeds the bounded read limit")
            return "too_large", None
        raw = _read(resolved_manifest, _MAX_MANIFEST_BYTES)
        manifest = _parse_message(raw)
        result["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    except FileNotFoundError:
        _append_gap(result, "GPU manifest is missing from the request directory")
        return "missing", None
    except (OSError, ValueError, RecursionError):
        _append_gap(result, "GPU manifest is incomplete or unreadable")
        return "invalid", None

    if not isinstance(manifest, dict) or manifest.get("requestId") != capture_id:
        _append_gap(result, "GPU manifest request id does not match the capture id")
        return "request_id_mismatch", None
    return "read", manifest


def _check_records(root: Path, capture_id: str, rows: list[dict], result: dict) -> None:
    if not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid trace")
    headers = [_catalog_payload(row) for row in rows if row.get("kind") == "session_header"]
    if (len(headers) != 1 or rows[0].get("kind") != "session_header"
            or _catalog_capture_id(headers[0]) != capture_id):
        raise ValueError("Missing or ambiguous header")
    header = headers[0]
    ends = [_catalog_payload(row) for row in rows if row.get("kind") == "session_end"]
    if not ends:
        result["status"] = "in_progress"
        return
    if rows[-1].get("kind") != "session_end":
        _append_gap(result, "records follow the terminal")
    if not isinstance(header.get("jobId"), str) or not isinstance(header.get("catalogId"), str):
        raise ValueError("Missing job or catalog binding")
    terminal = ends[0] if len(ends) == 1 and all(
        ends[0].get(key) == value for key, value in (("nativeRequestId", capture_id), ("jobId", header["jobId"]),
                                                   ("catalogId", header.get("catalogId")))
    ) else None
    end = terminal or {}
    reason = end.get("reason")
    dropped = end.get("droppedBeforeEnd")
    result["capture"] = {
        "jobId": _short_text(header["jobId"], 128),
        "catalogId": _short_text(header.get("catalogId"), 128),
        "actionId": header.get("actionId") if type(header.get("actionId")) is int else None,
        "terminal": terminal is not None,
        "droppedBeforeEnd": dropped if type(dropped) is int and dropped >= 0 else None,
    }
    if terminal is None:
        _append_gap(result, "catalog trace terminal is missing" if not ends else "catalog trace terminals are duplicated or mismatched")
    elif reason not in {"capture_window_complete", "gpu_capture_finished"}:
        _append_gap(result, "catalog capture ended with a non-success terminal reason")
    if terminal is not None and (type(dropped) is not int or dropped != 0):
        _append_gap(result, "catalog capture writer drop count is missing or nonzero")
    gpu = header.get("gpu")
    if not isinstance(gpu, dict) or gpu.get("enabled") is not True:
        _append_gap(result, "GPU evidence is required")
    elif terminal:
        result["gpu"]["manifestStatus"] = _verify_catalog_manifest(root, capture_id, gpu, end, result)


def get_result(root: Path, capture_id: str, *, alignment: bool = False) -> dict:
    """Only accept IDs. Identify the trace by its header and derive the manifest path."""
    if not isinstance(capture_id, str) or not CAPTURE_ID.fullmatch(capture_id):
        return {"ok": False, "status": "invalid_capture_id"}
    result = {"capture_id": capture_id, "status": "partial", "counts": {}, "gaps": [], "gpu": {}}
    try:
        root = root.resolve(strict=True)
        matches = [path for path in _candidate_names(root) if _header_id(path) == capture_id]
        if len(matches) != 1:
            result["status"] = "not_found" if not matches else "duplicate_capture_id"
            return result
        path = matches[0]
        if _has_symlink_component(root, path) or not _is_within(path.resolve(strict=True), root):
            raise ValueError("Unexpected path")
        before = _file_signature(path)
        raw = _read(path, _MAX_TRACE_BYTES)
        if not raw.endswith(b"\n"):
            _append_gap(result, "incomplete JSONL record")
            return result
        rows = [_parse_message(line) for line in raw.splitlines()]
        _check_records(root, capture_id, rows, result)
        manifest = result.pop("_manifest", None)
        if before != _file_signature(path):
            result["status"] = "partial"
            _append_gap(result, "trace changed during lookup")
            return result
        if manifest is None or result["gaps"]:
            return result
        result["trace_sha256"] = hashlib.sha256(raw).hexdigest()
        if alignment:
            # Never forward raw observations, file names or the full identity block to MCP.
            report = compare_recordings(rows, manifest)
            result["alignment"] = {
                "coverage": report["present_coverage"],
                "preceding_poses": report["same_present_preceding_candidates"],
                "draws": report["draw_candidates"],
                "prior_presents": report["pretrigger"]["available_prior_presents"],
                "atomic_snapshot": report["atomic_snapshot"],
            }
        result["status"] = "complete"
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError, OverflowError, OSError):
        result.pop("_manifest", None)
        result["status"] = "partial"
        _append_gap(result, "unreadable or inconsistent evidence")
    return result


def _short_text(value: Any, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.replace("\r", " ").replace("\n", " ").strip()
    return value[:maximum] if value else None
