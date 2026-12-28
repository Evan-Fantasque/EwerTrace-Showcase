# From a goal to a verifiable capture

[简体中文](architecture.md) · **English** · [Overview](../README.en.md) · [Field case](case-study.en.md)

The host knows a target history length and a capture budget. The server owns the recorder, the catalog and the evidence directory. They share a protocol and can be tested in separate processes.

## Use another MCP host

Start the server in the repository root with `python -m ewertrace.server`. A host that accepts a command, arguments and working directory can use the following configuration. Replace the placeholder with the local checkout. Host configuration formats vary.

```json
{
  "mcpServers": {
    "ewertrace": {
      "command": "python",
      "args": ["-m", "ewertrace.server", "--scenario", "recover"],
      "cwd": "<checkout>"
    }
  }
}
```

Suggested instruction for an agent host

> Obtain a capture with two complete presentation intervals before the source mark. Start with the smallest window. Use at most three captures and three polls per capture. Require every draw to have an earlier pose in the same presentation interval. Reuse exactly the original request on uncertain delivery. If a poll budget expires, cancel only the matching capture. Report the observed frame counts and any gaps.

The [session](../ewertrace/protocol.py) supports the tools subset of MCP over newline-delimited JSON-RPC. It negotiates the 2025-11-25 and 2025-06-18 protocol versions. Complete initialization before tool discovery. Each request is limited to 64 KiB. The server reserves stdout for protocol messages. Duplicate keys and non-finite JSON numbers are rejected.

| Tool | Required arguments | Contract |
| --- | --- | --- |
| `get_status` | None | Report busy state and remaining capture capacity |
| `list_capture_jobs` | None | Return a digest and stable pages. Optional filters are `action_id`, `job_id`, `limit` and `offset` |
| `arm_capture_job` | `job_id`, `request_id`, `catalog_sha256` | Check catalog freshness and start one job |
| `get_result` | `capture_id` | Advance one virtual tick and check the saved pair |
| `audit_alignment` | `capture_id` | Reopen the pair and report timing coverage |
| `stop_capture_job` | `capture_id`, `request_id` | Stop the matching active capture |

Request IDs and capture IDs are 32 lowercase hexadecimal characters. The former identify logical mutations. The latter identify stored evidence. Use a fresh request ID for each new operation and retain it across identical retries. The server remembers successful receipts for the lifetime of one process. A process restart loses that memory. Never assume an operation across restarts has exactly-once delivery.

### Independent client check

The optional [SDK consumer](../scripts/sdk-smoke.mjs) was exercised with the JavaScript MCP SDK 1.32.3. From a disposable checkout with Node and npm available, run

```sh
npm install --ignore-scripts --no-save --no-package-lock @modelcontextprotocol/sdk@1.32.3
node scripts/sdk-smoke.mjs
```

This check uses the SDK to initialize a session, enumerate tools, submit an identical mutation twice, poll the result and confirm the timing measurement. It also compares text and structured tool results.

## Where the agent makes decisions

```mermaid
sequenceDiagram
    participant A as Policy agent
    participant S as MCP server
    participant R as Replay recorder
    A->>S: Discover tools and pin the catalog
    A->>S: Arm short probe with request K
    S->>R: Start once
    R-->>S: Accepted, receipt cached
    S-->>A: Delivery uncertain
    A->>S: Retry identical request K
    S-->>A: Return original capture ID
    A->>S: Poll until terminal
    A->>S: Audit pose and draw timing
    S-->>A: Two aligned draws, zero prior presents
    A->>S: Arm wider window with a new request
    S->>R: Start second capture
    A->>S: Poll and audit
    S-->>A: Two aligned draws, two prior presents
```

In the default run the first profile is a low-cost probe. A shortfall changes the next requirement to the **requested lead of the current profile plus the missing interval count**. The agent selects the smallest profile that meets the new requirement. When only one of two requested frames arrives, the next profile must request at least three. The catalog offers four.

The policy terminates on an occupied recorder, stale catalog, conflicting identity, invalid manifest, missing pose coverage, exhausted budget or lack of an adequate profile. A known active capture can be stopped after a poll timeout. A transport failure without a trusted receipt ends the session without guessing an ID. The public recorder deliberately models lost acknowledgements at the tool layer. A dead transport is a separate failure.

## Evidence contract

Each replay emits a JSONL trace and a JSON manifest. The reader matches the capture ID in the first record, rejects ambiguous matches and derives the manifest location from the validated ID. It ignores manifest paths inside trace data. The trace and manifest each have an 8 MiB read limit. The public reader targets small local timing runs.

1. Require one header and one matching terminal, a successful outcome and zero writer drops.
2. Compare the GPU request identity, completion state and number of draws. Keep a content digest of both files so the agent can detect changes between verification and audit.
3. Require matching source profiles and clock frequency. Verify the source mark falls within its declared interval and validate the sequence of presentation boundaries.
4. Exclude foreign poses, then use binary search over ordered pose intervals. Count a same-present predecessor only when the entire pose observation precedes the selected draw timestamp inside the same presentation interval.
5. Count completed intervals before the mark. A same-present match establishes temporal ordering. Atomic sampling and ownership of a final pixel remain unproven.

The simulator advances on polls so tests do not rely on wall-clock delays. While a single session is alive, the recorder allows one pending capture and at most eight starts. The agent imposes a tighter budget of one to three captures. Replay files are temporary by default. The optional save directory is set by the operator at startup. MCP callers have no path or command arguments.

## Counting capture work

The [comparison script](../scripts/compare_plans.py) starts a fresh MCP process per run. Each policy uses the same catalog, receipt checks, polling and evidence audit, with a three-capture budget. The stepwise baseline starts small and stops when the goal is met. The adaptive policy uses `Agent.run`. The widest-first policy selects the longest window immediately.

The recorder's start count must match the number of capture IDs and completed audits. The script counts policy `tools/call` requests. In these fixtures, preparation costs one status query and two catalog pages. Each capture adds one start, two polls and one audit. Initialization, `tools/list` and the independent counter check are excluded. The lost-receipt example incurs an extra request and is separate from these comparisons. Polls advance a virtual clock, so these counts cannot predict elapsed time.

## Publication boundaries

| Component | Origin and adaptation |
| --- | --- |
| [Protocol](../ewertrace/protocol.py) | EwerTrace MCP initialization, framing, JSON-RPC dispatch and structured replies. The public toolbox is injected at the session boundary. |
| [Catalog](../ewertrace/catalog.py) | EwerTrace catalog pagination, projection, size limits and digest. Profiles use a small synthetic schema. |
| [Evidence](../ewertrace/evidence.py) | EwerTrace capture header, terminal and GPU manifest checks. Reduced to timing pairs and bounded read-only lookup. |
| [Timing](../ewertrace/timing.py) | Extracted from the existing offline diagnostics and presentation-window analysis. Private runtime identifiers are omitted from the public output. |
| [Agent](../ewertrace/agent.py), [host](../ewertrace/client.py) and [recorder](../ewertrace/replay.py) | Standalone public implementations of the decision cycle, subprocess transport and fault-injection harness. |

The original live integration, native probes, client SDKs, process controls, private catalogs, configuration, assets, real trace files and historical Git metadata are excluded. All replay input is generated locally. The publication check scans staged text and path types. It cannot certify arbitrary files as anonymous or clear third-party rights. Review changes before publishing.
