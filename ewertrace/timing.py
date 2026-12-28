"""Correlate pose observations with command timestamps inside Present intervals."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import json
from math import isfinite
import re


def frame_bounds(manifest):
    draws = manifest['draws']
    for draw in draws:
        if (type(draw.get('qpc')) is not int or draw['qpc'] <= 0
                or type(draw.get('presentSerial')) is not int or draw['presentSerial'] < 0):
            raise ValueError("Invalid draw timestamp or present serial")
    t = manifest.get('presentTimeline')
    if t is None:
        # Two draws carrying the same serial bound only the interval between them.
        groups = defaultdict(list)
        for d in draws:
            groups[d['presentSerial']].append(d['qpc'])
        return 'within_saved_draws_only', {s: (min(q), max(q)) for s, q in groups.items()}
    ticks, first = t.get('qpc'), t.get('firstSerial')
    if (t.get('schemaVersion') != 1 or t.get('omitted') != 0 or not isinstance(ticks, list)
            or not 2 <= len(ticks) <= 2048 or type(first) is not int or first < 0
            or any(type(x) is not int or x <= 0 for x in ticks)
            or any(a >= b for a, b in zip(ticks, ticks[1:]))):
        raise ValueError('incomplete or invalid Present timeline')
    for d in draws:
        i = bisect_right(ticks, d['qpc']) - 1
        if not 0 <= i < len(ticks) - 1 or first + i != d['presentSerial']:
            raise ValueError('native draw serial disagrees with timeline')
    return 'contiguous_present_serials', {first + i: (a, b) for i, (a, b) in enumerate(zip(ticks, ticks[1:]))}


def event_data(rows, kind):
    return [row["data"] for row in rows if row["kind"] == kind]


def one(rows, label):
    if len(rows) != 1:
        raise ValueError(f"Expected one {label}, found {len(rows)}")
    return rows[0]


def frame_clock_valid(pose):
    frame = (pose.get("frameworkClock") or {}).get("frame")
    delta = (pose.get("frameworkClock") or {}).get("deltaSeconds")
    return type(frame) is int and frame >= 0 and type(delta) in (int, float) and isfinite(delta) and delta >= 0


def source_context(rows, manifest):
    header = one(event_data(rows, "session_header"), "capture header")
    end = one(event_data(rows, "session_end"), "capture end")
    request = manifest["requestId"]
    if not request or header["nativeRequestId"] != request or end["nativeRequestId"] != request:
        raise ValueError("Managed and GPU request identities differ")
    if manifest["state"] != "complete":
        raise ValueError("GPU manifest is incomplete")

    profile = manifest["profile"]
    source = header["source"]
    managed = header["gpuProfile"]
    if isinstance(managed, str):
        managed = json.loads(managed)
    if not re.fullmatch(r"[a-f0-9]{64}", profile["sourceSha256"]):
        raise ValueError("Recorded source SHA-256 is missing or malformed")
    fingerprint = (source, header["actionId"], header["jobId"], profile["sourceSha256"])
    for saved in (profile, managed):
        if (saved["effect"], saved["actionId"], saved["jobId"], saved["sourceSha256"]) != fingerprint:
            raise ValueError("Capture profile, source digest or action differs")
    if manifest["target"]["effect"] != source or manifest["target"]["actionId"] != header["actionId"]:
        raise ValueError("GPU target differs from the managed profile")

    mark = one([m for m in event_data(rows, "gpu_window_source_marked") if m["path"] == source], "source mark")
    clock = manifest["clock"]
    frequency, tick = clock["qpcFrequency"], clock["sourceMarkQpc"]
    if (type(frequency) is not int or frequency <= 0 or type(tick) is not int or tick <= 0
            or mark["requestId"] != request or mark["markResult"] != 1
            or frequency != mark["qpcFrequency"] or not mark["markEnteredQpc"] <= tick <= mark["markReturnedQpc"]):
        raise ValueError("Source mark does not fit the shared QPC clock")
    generation = mark["instanceSequence"]
    if type(generation) is not int or generation < 0:
        raise ValueError("Source generation is missing")
    frame_mark = {key: mark.get(key) for key in ("createEnteredQpc", "createReturnedQpc", "markEnteredQpc", "markReturnedQpc")}
    return {
        "request_id": request, "source": source, "profile_source_sha256": profile["sourceSha256"],
        "action_id": header["actionId"], "job_id": header["jobId"], "source_instance_sequence": generation,
        "capture_mode": header.get("captureMode"), "plugin_version": header.get("pluginVersion"),
        "qpc_frequency": frequency, "source_mark_qpc": tick, "source_intervals": frame_mark,
    }


def source_poses(rows, context, endpoint):
    actions = [row.get("targetId") for row in event_data(rows, "action_call")
               if row.get("actionId") == context["action_id"]]
    target = actions[0] if len(actions) == 1 and type(actions[0]) is int and actions[0] > 0 else None
    poses, rejected = [], Counter()
    key = (context["request_id"], context["source"], context["source_instance_sequence"], context["qpc_frequency"])
    for row in event_data(rows, "trajectory_framework_pose"):
        if tuple(row.get(field) for field in ("requestId", "path", "instanceSequence", "qpcFrequency")) != key:
            rejected["foreign_source_or_clock"] += 1
            continue
        actor = row.get("observedActorId")
        if row.get("subjectMatch") is not True or type(actor) is not int or actor <= 0:
            rejected["unmatched_subject"] += 1
            continue
        if endpoint == "recipient" and (target is None or actor != target):
            rejected["target_unavailable" if target is None else "recorded_actor_differs_from_target"] += 1
            continue
        start, end = row.get("beginQpc"), row.get("endQpc")
        if type(start) is not int or type(end) is not int or not 0 < start <= end or not frame_clock_valid(row):
            rejected["missing_or_invalid_sdk_clock"] += 1
            continue
        if poses and poses[-1]["endQpc"] > start:
            raise ValueError("SDK observation QPC intervals overlap or reverse")
        poses.append(row)
    if len({row["observedActorId"] for row in poses}) > 1:
        raise ValueError("SDK observations switch actors within one source")
    return poses, rejected, target is not None


def compare_draws(poses, manifest, frequency, window_kind, bounds):
    starts = [row["beginQpc"] for row in poses]
    ends = [row["endQpc"] for row in poses]
    candidates = []
    for index, draw in enumerate(manifest["draws"]):
        serial, recorded = draw["presentSerial"], draw["qpc"]
        command = draw.get("indexedCommand") or {}
        indexed = command.get("captureQpc")
        if command.get("stableRead") is True and type(indexed) is int and 0 < indexed <= recorded:
            tick, clock = indexed, "indexed_call_qpc"
        else:
            tick, clock = recorded, "draw_recorded_qpc"
        left = bisect_right(ends, tick) - 1
        right = bisect_left(starts, tick)
        before = poses[left] if left >= 0 else None
        after = poses[right] if right < len(poses) else None
        wrap = after["beginQpc"] - before["endQpc"] if before and after else None
        start, end = bounds[serial]
        causal_same_present = bool(window_kind == "contiguous_present_serials" and before
                                   and start <= before["beginQpc"] <= before["endQpc"] <= tick < end)
        candidates.append({
            "index": index, "present": serial, "qpc": tick, "clock": clock,
            "previous_sdk_frame": before["frameworkClock"]["frame"] if before else None,
            "following_sdk_frame": after["frameworkClock"]["frame"] if after else None,
            "previous_age_ms": (tick - before["endQpc"]) * 1000 / frequency if before else None,
            "bracket_ms": wrap * 1000 / frequency if wrap is not None else None,
            "same_present_preceding_pose": causal_same_present,
        })
    return candidates


def pretrigger_summary(context, window_kind, bounds, draws):
    mark = context["source_mark_qpc"]
    to_ms = 1000 / context["qpc_frequency"]
    preceding = [(serial, start, stop) for serial, (start, stop) in bounds.items() if stop <= mark]
    last_two = (sorted(preceding)[-2:] if window_kind == "contiguous_present_serials" else [])
    return {
        "scope": "completed_present_intervals_before_source_mark",
        "available_prior_presents": len(preceding) if window_kind == "contiguous_present_serials" else 0,
        "recorded_prior_presents": [{"serial": serial, "start_ms": (start - mark) * to_ms,
                                     "end_ms": (stop - mark) * to_ms} for serial, start, stop in last_two],
        "first_post_mark_candidate_ms": min(((row["qpc"] - mark) * to_ms for row in draws if row["qpc"] >= mark),
                                            default=None),
        "evidence_kind": "present_metadata_and_candidate_timestamps",
    }


def compare_recordings(rows, manifest, endpoint="observed"):
    context = source_context(rows, manifest)
    poses, rejected, target_known = source_poses(rows, context, endpoint)
    window_kind, bounds = frame_bounds(manifest)
    if window_kind == "contiguous_present_serials" and not any(
            begin <= context["source_mark_qpc"] < end for begin, end in bounds.values()):
        raise ValueError("Source mark outside recorded timeline")
    draws = compare_draws(poses, manifest, context["qpc_frequency"], window_kind, bounds)
    brackets = [row["bracket_ms"] for row in draws if row["bracket_ms"] is not None]
    same_present = [row for row in draws if row["same_present_preceding_pose"]]
    budget = manifest.get("sourceWindow") or {}
    return {
        "schema_version": 1, "identity": context,
        "endpoint_selection": endpoint, "action_target_recorded": target_known,
        "present_coverage": window_kind, "pose_samples": len(poses), "pose_rejections": dict(rejected),
        "draw_candidates": len(draws), "present_candidates": len({row["present"] for row in draws}),
        "time_bracketed_candidates": len(brackets), "maximum_bracket_ms": max(brackets, default=None),
        "same_present_preceding_candidates": len(same_present),
        "same_present_preceding_serials": len({row["present"] for row in same_present}),
        "atomic_snapshot": "not_recorded_by_these_streams",
        "pretrigger": pretrigger_summary(context, window_kind, bounds, draws),
        "geometry_retention": {
            "used_vertex_inputs_complete": sum((draw.get("vertexInputEvidence") or {}).get("usedInputsComplete") is True
                                               for draw in manifest["draws"]),
            "full_vertex_stride_saved": sum((draw.get("vertexInputEvidence") or {}).get("fullStrideComplete") is True
                                            for draw in manifest["draws"]),
            "bytes_saved": budget.get("byteBudgetUsed"),
            "draw_budget_used": budget.get("drawBudgetUsed"),
            "draw_budget_limit": budget.get("totalDrawBudget"),
            "omitted_candidates": budget.get("candidateDrawsOmittedCount"),
        },
        "indexed_call_layout_states": dict(Counter((draw.get("indexedCommand") or {}).get("status", "absent")
                                                   for draw in manifest["draws"])),
        "draws": draws,
    }
