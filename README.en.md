# EwerTrace Showcase

**An agent-driven graphics diagnostics framework for game development** · MCP / Python 3.12+ / JSON-RPC over stdio

[简体中文](README.md) · **English** · [Design and failure modes](docs/architecture.en.md) · [Field case study](docs/case-study.en.md)

EwerTrace helps developers **verify real-time visual effects when porting them between engines**. An agent collects samples, pairs event traces with GPU draw records and checks for missing frames while there is still time to capture them again.

Consider a white ring that looks stable on its own but flickers when another layer appears. Even with identical meshes, textures and animations, engines can differ in their coordinate systems, shader calculations, transparency sorting and animation timing. To distinguish those causes, investigators need images, poses and draw records from the same point in playback.

**[Download the offline showcase](https://github.com/Evan-Fantasque/EwerTrace-Showcase/archive/refs/heads/main.zip)** · Extract the archive and open `index.html` in a browser. Choose **English** in the upper right. Use the arrow keys to inspect 67 tool calls across eight scenarios. No Python installation or credentials are required for the viewer.

[Agent](ewertrace/agent.py) · [MCP server](ewertrace/server.py) · [Replay exporter](scripts/export_replay.py) · [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)

## From an engineering question to comparable evidence

A developer working with an agent connected to the full capture environment might ask for the following investigation.

> Find out why the ring flickers periodically after the port. Hold the camera, random seed and playback time constant. Compare the full effect, the isolated ring and both forced layer orders. Locate the first brightness reversal and check the preceding poses and draws. Repeat the comparison after the fix.

In the [ring investigation](docs/case-study.en.md), six consecutive frames alternately matched the two forced render orders. Changing only the sort order reduced the peak brightness reversal in View A from 8.78 to 0.26. The diagnosis required frame-by-frame image comparisons. EwerTrace helps investigators decide which records are comparable and what still needs to be captured.

| Application | Engineering question |
| --- | --- |
| Effect fidelity | At the same playback time, do particle positions, sizes, rotations and lifetimes match? |
| Animation synchronization | When the character turns or swings a weapon, does the effect origin follow the correct bone and socket? |
| Rendering diagnostics | Does layer order explain the flicker? Why do particles cut off abruptly near the ground? |
| Regression testing | How much did the discrepancy change when the fix was tested under the same camera and playback conditions? |
| Autonomous investigation | Should the agent retry an existing request, widen the window or stop and report an evidence gap? |

### What the public edition reproduces

This sanitized showcase retains six MCP tools and real subprocess communication. The operator sets a history goal and a capture budget. A deterministic agent selects a window, checks the event trace against a GPU manifest and decides whether to collect another sample. It uses a synthetic recorder and requires no language model.

The example investigation describes the full workflow. Visual measurements are aggregates from the original tests. The original scenes, client integration and live recordings are excluded. The offline viewer presents the capture decisions, and the Python demo runs that part of the workflow again.

## Explore the replay in one minute

1. Open **Lost receipt** and compare the request IDs in steps 04 and 05. Two identical requests produced one capture.
2. Select step 08. Both draws have matching poses, but there are no complete frames before the trigger. Check why step 09 uses a different window and request ID.
3. Switch between **Capture again** and **Budget reached**. The same evidence gap leads to different decisions when the budget changes.

[![Inspecting a recovered request receipt in the offline viewer](docs/preview.en.png)](https://github.com/Evan-Fantasque/EwerTrace-Showcase/archive/refs/heads/main.zip)

## Run it in 30 seconds

From the repository root, run

```sh
python -m ewertrace.agent
```

The host starts a separate MCP server over stdin/stdout. No keys, game installation, GPU or network connection are required. The default scenario loses an acknowledgement after the recorder accepts the first job.

```text
  arm_capture_job     delivery_uncertain            decision=retry with the same request ID
  arm                accepted                      profile=probe  replayed=True
  verify             complete                      polls=2  manifest=verified
  audit              contiguous_present_serials    prior=0  aligned=2  draws=2
  plan               insufficient_history          need=2  next_minimum=2
  arm                accepted                      profile=context  replayed=False
  verify             complete                      polls=2  manifest=verified
  audit              contiguous_present_serials    prior=2  aligned=2  draws=2
VERIFIED  goal_met  captures=2
```

Three start calls produce **two distinct captures**. The retry recovers the original receipt. The second capture fills the evidence gap.

```mermaid
flowchart LR
    A["Agent · goal and budget"] -->|MCP stdio| B["Tool server"]
    B --> C["Catalog and recorder"]
    C --> D["Event trace + draw manifest"]
    D --> E["Identity and timing checks"]
    E -->|observations| A
    A --> F["Verified or blocked · decision log"]
```

## Measuring the work avoided

When the goal is four prior frames, a stepwise search tries 0, 2 and 4. The agent measures a four-frame gap after the probe and skips the two-frame window. Both runs deliver four prior frames. Against the stepwise baseline this saves **one of three captures (33.3%) and four of fifteen MCP tool calls (26.7%)**.

Each cell shows **distinct captures / tool calls** on matching synthetic inputs.

| Task | Stepwise | Adaptive agent | Widest first |
| --- | ---: | ---: | ---: |
| Normal, four prior frames | 3 / 15 | **2 / 11** | 1 / 7 |
| Normal, two prior frames | 2 / 11 | 2 / 11 | 1 / 7 |
| One frame missing per positive window, two required | 3 / 15 | 3 / 15 | 1 / 7 |

With a two-frame goal the adaptive policy ties the stepwise baseline. Going straight to the widest window minimizes calls in these examples. Starting small gives the agent an opportunity to reject mismatched sources, draw counts or poses before requesting a larger window. These are operation counts. No real-world latency, GPU cost or labor savings were measured.

Run `python -m scripts.compare_plans` to reproduce all nine runs. See the [script](scripts/compare_plans.py) and [counting method](docs/architecture.en.md#counting-capture-work).

## Change one condition

| Run with `python -m ewertrace.agent` | Expected decision |
| --- | --- |
| `--scenario normal --prior 0` | Accept the first probe |
| `--scenario recover` | Resolve an uncertain start, then widen the window |
| `--scenario shortfall` | Request a third profile after the second delivers only one prior frame |
| `--scenario shortfall --budget 2` | Stop at the capture limit |
| `--scenario corrupt` | Block on a draw-count mismatch |
| `--scenario foreign` | Reject poses from the wrong subject |
| `--scenario stalled` | Cancel the owned capture after three pending polls |
| `--scenario busy` | Leave the occupied recorder alone |

Verified runs exit with code 0. Blocked runs exit with code 2. Use `--json` for the decision record.

### Keep a run and inspect it offline

```sh
python -m ewertrace.agent --scenario recover --save runs/first
python -m ewertrace.audit runs/first <capture-id>
```

Replace `<capture-id>` with the last ID printed by the first command. Each save requires a new directory. The offline reader reopens the JSONL and manifest after the server exits. The agent's decisions are in `runs/first/run.json`. A complete pair can still fall short of the agent's requested history.

## What to review

| Engineering question | Implementation |
| --- | --- |
| How can another MCP host use the tools? | [Protocol and framing](ewertrace/protocol.py) · [Six tool schemas](ewertrace/server.py) · [JavaScript SDK smoke test](scripts/sdk-smoke.mjs) |
| What does the agent decide on its own? | [Policy and budgets](ewertrace/agent.py) · [Subprocess transport](ewertrace/client.py) |
| How is evidence checked across systems? | [Pair verification](ewertrace/evidence.py) · [Clock alignment](ewertrace/timing.py) |
| How can failures be reproduced? | [Recorder adapter](ewertrace/replay.py) · [Regression tests](tests/) |

The public edition adapts the original EwerTrace MCP session, catalog, trace checks and timing analysis. A synthetic recorder replaces the private client integration. The included agent uses a deterministic policy. An LLM host can call the same tools through [the server entry point](docs/architecture.en.md#use-another-mcp-host). No model is called in the demo.

## Checks

```sh
python -m unittest discover -s tests -v
python -m scripts.export_replay
python scripts/check_public.py
```

The second command replays all eight scenarios and compares the results with the offline viewer data. The third command checks the Git index for unexpected files and common sensitive patterns. See [publication boundaries](docs/architecture.en.md#publication-boundaries) for scope and limitations.

## License

The [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE), identified as `LicenseRef-MITNC-1.0`, applies only to original contributions exclusively owned by Evan-Fantasque and licensable under those terms. Third-party works retain their applicable licenses and restrictions.
