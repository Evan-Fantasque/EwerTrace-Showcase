# Field case · A white ring that flickered only in the composite

[简体中文](case-study.md) · **English** · [Overview](../README.en.md) · [Toolchain design](architecture.en.md)

A transient graphics effect showed a bright ring that alternated between visible and nearly hidden. The same component looked stable in isolation. The investigation needed evidence from a reference renderer and a second runtime.

## Distinguish motion from a rendering-order change

A moving texture can produce a large adjacent-frame difference. That alone does not establish flicker. The investigation used three controls.

- **Layer isolation** compared the full effect, the ring alone, and the composite with the ring hidden.
- **Repeated playback** held the camera, random seed and effect age constant across runs. The bright arcs sometimes changed on the same playback frame.
- **Forced ordering** rendered both possible layer orders. Six consecutive frames of the unmodified two-layer run alternated between those two appearances.

The reference draws consistently placed the ring before the occluding layer in the matched observations. In the second runtime the layers shared a sort priority and center. The fix assigned distinct transparent sort distances while retaining the geometry and opacity. A separate timing and orientation correction also shipped in the final build.

## What changed

The metric measures the strongest one-frame reversal in average ring brightness. For three adjacent frames, count a reversal only if the two changes have opposite signs, then take the smaller absolute change. The table reports the largest reversal during the specified interval, on a 0–255 display scale at 60 Hz.

| Local playback | Interval | Before | After |
| --- | --- | ---: | ---: |
| View A | 0.733–1.000 s | 9.66 | 0.18 |
| View B | 0.733–1.000 s | 9.53 | 0.16 |
| View A, independent replay | 0.700–1.000 s | 10.00 | 2.38 |
| View B, independent replay | 0.700–1.000 s | 8.71 | 2.35 |

The wider window includes a separate transition at 0.700 seconds. A controlled run that changed only sorting also reduced the reversal peak from 8.78 to 0.26 in View A. The evidence supports the ordering diagnosis within the tested views. Order classification came from image comparisons. No internal GPU sort key was read.

## How this informed the public demo

The analysis needed stable identities, a common clock and a way to reject mismatched samples. These checks live in the [pair reader](../ewertrace/evidence.py) and [timing code](../ewertrace/timing.py). The public agent exercises them using generated observations and changes its sampling window when the evidence is insufficient.

These figures are aggregate measurements from the private investigation. The public replay demonstrates the collection and verification logic. Reproducing the visual measurements would require the original scenes, assets and recordings, which are excluded from this repository.
