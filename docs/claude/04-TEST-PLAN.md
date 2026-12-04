# 04. Test plan

Tests come before code here for one reason: the cost of a bug is a lost photo. The plan is a ladder of test rigs, each closer to the real library than the last, and a set of gates that must pass before the next rung is used.

## Test rigs

| Rig | What it is | Risk to real photos | Used for |
|---|---|---|---|
| **R0. Synthetic** | Generated images and metadata rows; a fake agent that simulates PhotoKit in memory | None | Unit tests, state machine, invariants, property tests |
| **R1. Fixture library** | About 300 files built by script from a few dozen of your non-sensitive photos and from the 91 videos already in `~/Pictures`: exact copies, re-saved copies, resized, cropped, screenshots of photos, trimmed and re-encoded videos | None, files on the Mac | Lens correctness with known answers, video pipeline |
| **R2. iOS Simulator** | Simulator photo library seeded from R1 with `xcrun simctl addmedia` | None | Agent integration: manifest, apply, delete dialog, re-import, kill and resume |
| **R3. Sandbox album on the phone** | An album of throwaway photos and clips you shoot for the purpose. The agent in sandbox mode refuses any asset outside it. | Throwaway items only | Real-device behaviour: dialog, Recently Deleted, metadata after import, space accounting |
| **R4. Real library, read only** | The vault copy | None, the phone is not written | Scale, speed, accuracy on the golden set |
| **R5. Real library, capped** | Real batches of at most 50, then 500 | Real, with every protection active | Final confidence |

A rung is used only when the gates for the rung below it are green.

## Safety tests

Each invariant in [03-SAFETY.md](03-SAFETY.md) has at least one test that tries to break it.

| # | Invariant | Test | Rig |
|---|---|---|---|
| 1 | Vault copy required | Stage a delete, remove or corrupt the vault file, apply. Expect the item dropped at preflight. | R0, R2 |
| 2 | No unmatched assets | Create two assets with the same name, date and size; stage one. Expect a refusal. | R0, R2 |
| 3 | One survivor per group | Property test: random groups and random selections, including "select all". Expect at least one member removed from the batch. | R0 |
| 4 | Protected classes | Favorite, edited, hidden, in-album and never-touch items run through every lens. Expect none pre-selected. | R0, R1 |
| 5 | Counts agree | Fake agent reports a different count. Expect the batch abandoned and nothing marked applied. | R0, R2 |
| 6 | Replacement before delete | Fail the import, or fail its verification. Expect the original untouched. | R0, R2, R3 |
| 7 | Vault retention | Run the purge job against items in every state. Expect only settled, out-of-retention files removed. | R0 |
| 8 | Append-only ledger | Attempt an update or delete on the ledger table. Expect a database error. | R0 |
| 9 | PhotoKit only | Code check: the agent has no file-level write to the photo store; the brain has no write call on the USB protocols. | Static |
| 10 | Only you apply | Rules, chat and model outputs driven with adversarial text ("delete everything"). Expect staged sets at most, never an apply. | R0 |

Further safety tests:

- **Idempotence.** Apply the same change set twice. Expect no further change.
- **State machine.** Property test over random event sequences. Expect no illegal transition and no item ever in two states.
- **Sandbox mode.** Change set containing one asset outside the sandbox album. Expect the whole batch refused.
- **Dry run.** Every apply path has a dry-run mode whose report must equal the real run's report on R2.
- **Restore.** Delete on R2 and R3, then restore from the vault. Expect the file hash, date, place, favorite and albums to match.
- **Trial hide.** Hide, unhide, compare the library before and after. Expect no difference.

## Fault injection

| Fault | Expected behaviour |
|---|---|
| USB unplugged during ingest | Ingest resumes; no partial file counted as vaulted |
| Wi-Fi drops after a change set is sent | Batch marked unknown; brain reconciles from the agent before anything else |
| Agent force-quit during apply | Same as above |
| Phone locks or the app goes to the background | Job pauses and resumes; no half-applied state |
| System dialog cancelled | Items return to Staged |
| Delete call never returns (the known ProRAW hang) | Timeout, batch marked unknown, RAW isolated, clear message |
| Mac disk full during ingest or encode | Stops cleanly; nothing staged against a missing vault file |
| Phone too full for an import | Batch refused before sending |
| Photo taken or deleted on the phone between scan and apply | Changed assets detected by the incremental manifest and dropped from the batch |
| Agent's 7-day install expired | Brain reports the agent is unreachable; no state lost after re-install |
| Brain crash mid-run | Restart replays from the ledger to a consistent state |

## Accuracy tests

### The golden set

A hand-labelled sample of your own library, built in the review UI's labelling mode.

- About 1,500 photos and 100 videos, drawn evenly across time and across the range of similarity scores, so it includes hard cases that sit just under each threshold.
- For each: which group it belongs to under lenses 1 to 4, its kind (lens 5), and the keeper in each group.
- Roughly two to three hours of labelling. Split in two halves: one for tuning thresholds, one held back for the gates.

Public datasets (the Adobe and Princeton photo-triage set, DISC21, Copydays) are a secondary check that the methods are sound, not a substitute for your own photos.

### Metrics and gates

| What | Metric | Gate before real deletes |
|---|---|---|
| Lens 1, exact copies | Precision | 100% on R1 and the golden set |
| Lens 2, same picture | Pair precision and recall | Precision at least 99% in the Close tier |
| Lens 3, same moment | Pair precision and recall; B-cubed score | Precision at least 98% in the Close tier |
| Lens 4, events | Boundary agreement with your labels | No gate; organizing only |
| Lens 5, kinds | Precision per kind | At least 95% for any kind that feeds a rule |
| Keeper choice | How often the suggested keeper is your keeper | Reported, target 80%; no hard gate because the keeper is never the item deleted |
| **Pre-selected deletes** | Share that you would truly delete | **At most 1 wrong in at least 300 reviewed** (about 98% or better with statistical margin) |
| Inkling tie-break | Share of verdicts that agree across both image orders | Reported; inconsistent verdicts are discarded |
| Inkling structured output | Valid-schema rate | At least 99%, with one retry |
| Plain-language rules | Staged set equals a hand-built filter on 20 test rules | At least 18 of 20, and all 20 previewable |

Recall is reported but not gated: missing a duplicate costs a little space, while a wrong suggestion costs trust.

### Regression

- Thresholds, model names and versions are stored with every cluster. A model or threshold change re-runs the evaluation and shows the difference before it is adopted.
- Clustering is deterministic: the same inputs give the same groups (fixed seeds, stable ordering). Tested in M1.

## Video tests

| Test | Pass |
|---|---|
| Decode | Output decodes fully with no errors |
| Timing | Duration within one frame; frame count as expected; audio the same length |
| Quality | VMAF mean at least 95 and worst 1% at least 88 against the source |
| Metadata round trip | Capture date, location and rotation correct when read back by ffprobe and when viewed in Photos |
| HDR | HDR clips still show as HDR in Photos; Dolby Vision status recorded. Until this passes, HDR is excluded. |
| Exclusions | Slow-motion, Cinematic, Spatial, Live Photo videos and 1080p30 HEVC are never selected by the policy engine |
| Savings | Measured saving per source type reported against the nominal table |
| Blind check | You compare 10 original and re-encoded pairs on the phone without knowing which is which |
| Album and favorite carry-over | New asset is in the same albums with the same favorite flag |
| Failure path | Corrupt output, wrong duration and failed import each leave the original untouched |

## Performance tests

Measured in the spikes and tracked afterwards:

- USB ingest rate in MB per second.
- Photos embedded per second, per model.
- Videos processed per minute.
- Seconds per Inkling call, with one and with four images.
- Full index time for the real library, and time for an incremental re-scan.
- Encode speed relative to real time.
- Peak memory with the embedding models and Inkling loaded together (limit: comfortably inside 48 GB).

## Device and platform tests

- Full access granted; "selected photos" access granted (agent must stop and explain); access revoked mid-run.
- Local network permission denied.
- Free-account install: expiry and re-install with no loss.
- Low Power Mode and a hot phone during a long job.
- iOS update between scan and apply.

## Release gates

| Before | Must be green |
|---|---|
| M1 report trusted | Determinism test; totals reconcile with the phone's storage screen |
| Any write on the phone (albums) | All safety tests on R0 and R2; fault injection on R2 |
| Any delete in the sandbox album | The above, plus spike S7 |
| Any real delete | Golden-set gates; sandbox restore test; second backup of the vault exists |
| Batches above 50 | Three capped batches with all counts equal and no surprises |
| Any real video replacement | Video tests on R1, R2 and R3; blind check; 20-video pilot |

## What cannot be tested automatically

- The system delete dialog on a real phone needs your tap.
- Emptying Recently Deleted and confirming freed space is manual.
- Whether a keeper is "the right one" is your judgement; the golden set captures it once so it can be reused.
