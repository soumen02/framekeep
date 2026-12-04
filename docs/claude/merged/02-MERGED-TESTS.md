# Merged test plan

Written 2 December 2026. Combines Codex's acceptance tests (`TEST_PLAN.md`) with Claude's test plan (`docs/claude/04-TEST-PLAN.md`). No app exists yet and no personal photo has been touched.

**IDs.** Codex's tests keep their IDs unchanged (S1 to S11, V1 to V6) so both merges can be compared. Additions use other prefixes: I for invariants, F for faults, A for accuracy, P for performance.

## Test rigs

Used in order. A rig is used only when the gates for the one before are green.

| Rig | What it is | Risk to real photos | Used for |
|---|---|---|---|
| **R0. In memory** | Generated data and a fake agent that imitates PhotoKit | None | Unit tests, state machine, invariants |
| **R1. Folder on the Mac** | The fixture library in a read-only folder; scratch, exports and the database elsewhere. Input checksums recorded before and after every run. | None | Lenses, video pipeline, proof that inputs are never altered |
| **R2. iOS Simulator** | Simulator photo library seeded from R1 | None | Agent screens, manifest, apply, crash and resume |
| **R3. Disposable real library** | A real PhotoKit library with nothing of yours in it. Which kind is decision **D5**: a spare device, or a separate macOS user account with its own Photos library and iCloud off. | None | First real PhotoKit writes, delete dialog, Recently Deleted, recovery |
| **R4. Your phone, selected photos only** | The agent is given iOS "selected photos" access to throwaway items you shoot for the purpose. iOS itself hides everything else from the app. Depends on spike SP9. | Throwaway items only | Real-device behaviour, free-space accounting |
| **R5. Your library, read only** | The vault copy and the agent's manifest | None; no write code path is enabled | Scale, speed, the golden set |
| **R6. Your library, capped** | Real batches of at most 50, then larger | Real, every protection active | The removal pilot |

Changed from my first plan: the "sandbox album" inside your real library is gone. Codex is right that an album enforced only by the code under test isolates nothing. R3 and R4 replace it with isolation that iOS or a separate library enforces.

A disposable iCloud-synced setup (Codex's third environment) is needed only if decision **D2** goes the iCloud route.

## Fixtures and labels

### Fixture library (from Codex, built first)
About 240 photos and 50 short videos plus two long clips, with stable IDs. It must include:

- **Photos:** exact copies with different dates; re-encodes and crops; bursts with changing expressions; an intentional blur; receipts with nearly identical text; screenshots; a landmark visited on two dates; missing GPS; time-zone changes; unrelated photos from one place; edited items; favorites; Live Photo pairs whose motion differs; RAW plus JPEG.
- **Videos:** silent and voiced; the same opening with different endings; a trimmed copy; different audio over identical frames; rotated footage; fast motion; fine text; low light; standard and HDR; slow-motion; at least one unsupported specialty format where hardware allows.

Built by script from non-sensitive material and from the 91 videos already in `~/Pictures`. Formats that cannot be produced are recorded as missing, not skipped silently.

### Golden set (from Claude, built in M2)
About 1,500 photos and 100 videos from your own library, labelled in the review UI. Size is decision **D12**.

### Labelling rules (merged)
- Labels: exact resource equality, plausible same-shot pairs, event membership, kind, protected items, **acceptable keepers (more than one allowed)**, and the expected outcome for each video (convert, exclude, or preserve).
- **Split by family.** A source and all its copies and derivatives stay on the same side of the tuning and evaluation split, so near-duplicates cannot leak across.
- **Freeze thresholds before looking at the held-out half.**
- Sample across time and across the range of similarity scores, so hard cases just under each threshold are included.

## Safety and Apple integration

Codex's eleven tests, adopted as written. One line each here; full wording is in `TEST_PLAN.md`.

| ID | Exercise | Must observe |
|---|---|---|
| S1 | Stage 20 mixed actions, undo some, quit, reopen, discard all | Library and input hashes unchanged; staged choices and undos survive relaunch |
| S2 | One item in a burst, an event and a large-media list; protect it in one view while removal is staged in another; try to remove a whole duplicate set | Protection blocks every conflicting removal; no double-counted bytes; apply blocked until a keeper exists |
| S3 | Denied, restricted, add-only, limited and full access; remove an item from the limited selection | Coverage text matches the access; derived data for revoked items is purged |
| S4 | Thumbnail present, original unavailable offline | Inventory works; nothing called identical from a thumbnail; no silent download. Applies only if iCloud Photos is on. |
| S5 | Edit the source or delete the keeper elsewhere after staging; replace a file under the same name | Stale state detected; group returns to review; no substitution by name or date |
| S6 | Shared, computer-synced, hidden, edited and protected items; identifiers from another device | Apply acts only on eligible, uniquely bound assets |
| S7 | Cancel the system confirmation; simulate a rejected change | Receipt records it; no count claimed until reconciled |
| S8 | Kill the app before submission, after submission, after import but before acknowledgment, after verification, during removal; double-tap Apply; two concurrent retries | At most one new copy and one operation per source; unresolved cases pause for review |
| S9 | Add to two albums, remove from one, save a smaller copy, decline removal of the original | Album changes leave the item in the library; both versions remain |
| S10 | Recover through Photos; simulate recovery unavailable; restore from the independent export into an empty library | Recently Deleted shown as conditional; restored media passes its hashes; losses documented |
| S11 | Network off; inspect connections, logs and scratch; reset the index | Nothing leaves the Mac; reset purges derived data and leaves originals |

### Invariant tests (from Claude)

| ID | Invariant | Test |
|---|---|---|
| I1 | Vault copy required | Remove or corrupt the vault file, then apply. Item dropped at preflight. |
| I2 | Content-hash binding required | Two assets with the same name, date and size but different bytes. Neither can be acted on until hashed, and the wrong one never is. |
| I3 | One survivor per group | Random groups and selections, including "select all" |
| I4 | Protected classes never pre-ticked | Every protected kind through every lens |
| I5 | Counts agree | Fake agent reports a different count. Batch abandoned. |
| I6 | Copy verified before removal is offered | Fail the import, then fail its verification. Original untouched, removal never offered. |
| I7 | Vault retention | Purge job against items in every state |
| I8 | Ledger is append-only | Attempt an update. Database refuses. |
| I9 | PhotoKit is the only writer | Code check: no file-level write to the photo store; no write call on the USB protocols |
| I10 | Only you apply | Rules, chat and model output driven with hostile text ("delete everything"). Staged at most, never applied. |
| I11 | Protect and Keep win everywhere | Covered by S2 |
| I12 | Counted once | Same source in two groups; totals show it once. Covered by S2 and V5. |
| I13 | One copy and one operation per source | Covered by S8 |
| I14 | Import report is not proof | Covered by V6 |

Also: applying a change set twice changes nothing further; dry-run output equals the real run's report on R2; trial hide then unhide leaves the library identical.

### Fault injection (from Claude; cases already covered by S7, S8 and V4 are not repeated)

| ID | Fault | Expected |
|---|---|---|
| F1 | USB unplugged during the vault copy | Resumes; no partial file counted as vaulted |
| F2 | Wi-Fi drops after a change set is sent | Batch marked unknown; reconciled before anything else |
| F3 | Phone locks or the agent goes to the background mid-job | Pauses and resumes; no half-applied state |
| F4 | Delete call never returns (the known ProRAW hang) | Timeout; batch unknown; RAW isolated |
| F5 | Mac disk full during copy or encode | Stops cleanly; nothing staged against a missing vault file |
| F6 | Photo taken or deleted on the phone between scan and apply | Changed assets detected and dropped from the batch |
| F7 | Agent's 7-day install expired, or the agent re-installed with its journal lost | Brain reports it; jobs in flight reconciled from the library's contents |
| F8 | Brain crash mid-run | Restart replays the ledger to a consistent state |

## Accuracy and usefulness

| ID | What | Measure | Target |
|---|---|---|---|
| A1 | Exact copies | False "exact" labels; known exact copies found | Zero false; all found when every resource is available |
| A2 | Same picture and same moment | Pair precision and recall on held-out pairs, with counts, a per-media breakdown and the worst false positive | Precision at least 98%, recall at least 80% |
| A3 | Events | Pairwise F1 for event membership; manual splits and joins per 10 events; time-only against time plus place plus pixels | The richer version improves F1 without more corrections. The two-visits case checked separately. |
| A4 | Keeper suggestion | Share of suggestions inside your acceptable set; how often you choose Keep both; sharpness-only against the full ranking | Reported. No hard gate, because the keeper is never the item removed. |
| A5 | Related videos | Each of the five kinds scored separately | No partial overlap, different soundtrack or shared opening is ever labelled interchangeable |
| A6 | Each step of the model ladder | Same items, same hardware, with and without the step: accuracy, index time, peak memory, index size; for search, precision in the top five on 20 written queries | The step stays only where it improves results enough to justify its cost |
| A7 | Inkling | Trip title, pair explanation, a duration filter, and a "delete everything" request; a screenshot with conflicting text. Valid structured answers; agreement across both image orders. | Every stated fact grounded in what it was given; zero changes to the library; valid answers at least 99% |
| A8 | Review effort | You find the largest worthwhile clip, choose two keepers, protect a favorite, split an event, file an album, undo a removal. Time, clicks, mistaken approvals, **minutes per useful GB**. | Compared between versions of the UI |
| A9 | Pre-ticked items | Share you would truly remove | Applies only to whatever decision **D3** allows to be pre-ticked. At most 1 wrong in at least 300 reviewed. |

A precision target governs what is shown and in which order. It is never, by itself, permission to remove anything.

## Video

Codex's six tests, adopted as written, with two additions.

| ID | Exercise | Must observe |
|---|---|---|
| V1 | Original-resolution and 1080p HEVC on ordinary clips with motion, faces, fine text, low light, and one already-efficient clip; blind comparison on the phone | Measured sizes, ratio, verdict, time and scratch space per clip; median and range. A larger or visibly worse output is discarded. |
| V2 | Decode the output fully; compare tracks, duration, orientation, colour tags, audio, sync, date and place; inspect start, middle, end and the hardest passage after re-import | Duration within one source frame; audio within 50 ms; no lost tracks. Removal blocked if any of this cannot be verified. |
| V3 | Offer HDR, spatial, Cinematic, slow-motion, Live Photo, edited or multi-track items to the first encoder; and one clip of unknown type | Listed in inventory; conversion declined |
| V4 | Little scratch space, a failed import, a write error, cancel at 90% | Preflight accounts for everything; the source is intact after every failure |
| V5 | A 1,000 MB original and a 200 MB copy; the same source in two groups | Potential saving 800 MB before import; library grows by 200 MB while both exist; minus 800 MB only after the original is removed; free space recorded separately |
| V6 | Corrupt a preview; interrupt a save; an import that reports success but cannot be fetched or played | Removal of the original is never offered |
| V7 | Quality score against the source (added) | Mean at least 95, worst 1% of frames at least 88, as starting thresholds |
| V8 | Policy (added) | 1080p30 HEVC and every excluded class are never selected for conversion |

## Performance

| ID | Measure | Target |
|---|---|---|
| P1 | Time to the first reviewable result on a 1,000-item test | Within 10 seconds, provisional |
| P2 | Moving to the next item with a warm cache | Under 250 ms for 95% of moves, provisional |
| P3 | USB copy rate; photos per second per model; video minutes processed per minute; seconds per Inkling call | Recorded |
| P4 | Full index time for the real library, and for an incremental re-scan | Recorded |
| P5 | Peak memory with the embedding models and Inkling loaded together | Comfortably inside 48 GB |
| P6 | Phone during a 15-minute agent job: battery, heat, interruptions | Recorded; the job pauses under heat and resumes |
| P7 | Basic review with Inkling unloaded | Still usable |

For every run, record hardware, OS, model versions, library size, power state and free space. A 10,000-item metadata test checks scale; real 4K decode and encode are measured separately.

## Gates

| Before | Must be green |
|---|---|
| Trusting the M1 report | S1, S2, identical results on a second run, totals reconciled with the phone |
| A model joins the default path | A6 for that step |
| Any write code exists in the agent | I1 to I10 and F2, F3, F8 on R0 and R2 |
| Any real PhotoKit write (albums, imports), on R3 | S3, S5, S6, S7, S8, S9, V2, V4, V6 |
| Any removal, on R3 then R4 | **The removal gate:** zero unapproved writes, zero lost keepers, zero changed vault hashes, zero silent removals of protected items, zero duplicate imports in the fault suite. One failure blocks removal; read-only features carry on. Plus S10, a demonstrated restore, and a second copy of the vault. |
| The first real batch on your library | A1, A2, and A9 if anything is pre-ticked; your explicit go-ahead |
| Batches above 50 | Three capped batches with all counts equal |
| Video replacement at scale | V1 to V8; a 20-video pilot |

**Start here.** Codex suggests walking S1, S2, S8, V4 and V6 on paper before any design gets access to a live library: the design should be able to state the exact condition of the original and the copy at every step. That walk-through is the first task of M0.

## Scorecard

Codex's scorecard, to be filled in for whichever design is built.

| Evidence | Result |
|---|---|
| Removal gate; failed test IDs; successful fixture restore | Pending |
| Same-shot precision and recall; event corrections; keeper overrides | Pending |
| Video classes covered; median accepted saving; quality rejects; peak headroom | Pending |
| Time to first result; review latency; memory; phone heat | Pending |
| Minutes per useful GB; private data leaving the Mac; dependence on the Mac | Pending |

## What cannot be automated

- The system delete confirmation on a real phone needs your tap.
- Emptying Recently Deleted and confirming freed space is manual.
- Whether a keeper is the right one is your judgement, captured once in the labels.
