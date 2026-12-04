# Merged plan: Local Photo Cleaner

Written 2 December 2026. This merges Claude's plan (`docs/claude/01` to `05`) with Codex's (`CODEX_PLAN.md`, `RESEARCH.md`, `TEST_PLAN.md`). What came from where is in [00-COMPARISON.md](00-COMPARISON.md). Nothing has been built.

Where this document and the earlier ones differ, this one wins. Where it points to an earlier document for detail, that detail stands unchanged.

Items marked **(D1)** to **(D12)** are your decisions, explained in [03-DECISIONS.md](03-DECISIONS.md). The plan shows the recommended default so it reads as a whole; changing a decision changes only the part it is attached to.

## 1. What is being built

A Mac app that copies your iPhone's photos and videos, groups them several ways with local models, and lets you decide what to keep, remove, file into albums, or shrink. A small app on the iPhone carries out the decisions you approve.

Fixed by your answers: iCloud Photos is off, the Apple ID is free, the phone is an iPhone 15 Pro, the AI and the control stay on the Mac, review is on the Mac first.

## 2. A cleanup session

The six screens, from Codex's plan, adapted to the Mac.

| Screen | What you see and do |
|---|---|
| **Library** | Entry points: Largest videos, Similar shots, Trips and events, Kinds of thing. Shows what has been scanned, what is still being analysed, and total sizes. Usable while the scan is still running. |
| **Compare** | A group side by side at the same zoom, with capture-time gaps, resolution, and the reason the items were grouped. Live Photos play. Videos play from an aligned point, with a marker where they diverge and a note if the sound differs. Choices: Keep both, Protect, Stage removal, Skip. A suggested keeper can be overridden, and the screen says which rule suggested it. |
| **Organize** | A trip or event as a timeline of photos and videos. Split or join events, drop an outlier, rename, stage items for an album. An item can be in several groups. Filing into an album saves no space, and the screen says so. |
| **Video preview** | The hardest-to-encode passage of the original beside the smaller version, with a scrubber for the rest. Shows dimensions, frame rate, audio, measured sizes, and anything that would be lost. Choices: Discard preview, Save smaller copy, Keep original only. |
| **Review changes** | The staging tray: album additions, new copies, and originals staged for removal, each group expandable. Every row can be undone. Shows unique item count and unique bytes, each counted once. Saving a smaller copy and removing its original are separate rows **(D4)**. |
| **History** | What the phone actually accepted, what was skipped and why, what needs another look, and the recovery route available for each past operation. |

A month-by-month swipe view is added as a second way through the Compare screen, because existing apps show that fast manual review is valuable even when suggestions are wrong.

## 3. Architecture

```mermaid
flowchart LR
  subgraph Phone["iPhone 15 Pro"]
    Lib[(Photo library)]
    Agent["Phone agent<br/>PhotoKit, small journal, no AI"]
    Lib <--> Agent
  end
  subgraph Mac["MacBook, M5 Pro, 48 GB"]
    Vault[("Vault<br/>verified copies of originals")]
    Brain["Brain<br/>index, lenses, ledger"]
    Models["Hashes, Apple Vision, DINOv2,<br/>EmbeddingGemma 2, Inkling 2 Mini"]
    UI["Review UI"]
    Enc["Video encoder"]
    Brain --- Models
    Brain --- UI
    Brain --- Enc
    Brain --- Vault
  end
  Lib -- "USB, read only" --> Vault
  Agent -- "manifest, content hashes" --> Brain
  Brain -- "approved change set" --> Agent
  Enc -- "smaller video" --> Agent
```

| Part | Job |
|---|---|
| **Brain** (Python, SQLite) | Copies originals into the vault, indexes them, builds the groups, keeps the ledger, serves the review UI |
| **Vault** | Checksummed copies of every original. Source for analysis, encoding and restore. |
| **Review UI** | Local web app in a browser **(D7)** |
| **Encoder and Vision helper** | Small Swift command-line tools on the Mac using Apple's own frameworks; ffmpeg for probing and quality checks |
| **Phone agent** (Swift) | Reports the library, hashes assets on request, applies change sets through PhotoKit. Keeps a small journal of jobs in flight. No analysis, no decisions. |

The alternative architecture, turning iCloud Photos on and doing everything on the Mac with no phone app, is decision **(D2)**.

Component detail, the data model and technology reasons: `../02-DESIGN.md`.

## 4. Identity: what authorizes a change on the phone

Changed from my first plan after Codex's objection.

1. A file in the vault and an asset on the phone are **bound only by content hash**: the SHA-256 of every resource of the asset, computed on the phone by the agent, equal to the vault copy's.
2. Filename, date, dimensions and size are used only to guess which assets to hash first. A metadata match alone never authorizes anything.
3. The binding is re-checked at apply time. If the asset has changed since, it drops out of the batch and returns to review.
4. An asset with no binding, or more than one candidate, can be viewed but not acted on.

Fallback if on-phone hashing is too slow or unreliable (spike SP3): the agent streams originals itself, so every vault file arrives already tied to its asset.

## 5. Groupings

Separate lenses with different meanings. Signals from one lens are used in another only as a gate.

| # | Lens | Rule | What may be suggested |
|---|---|---|---|
| 1 | **Exact copies** | Every resource hashes equal, including a Live Photo's video and RAW companions. Edits, favorites and albums compared separately and shown. | Offer Apple's own Duplicates merge first, since it keeps library context. Otherwise keep one. The only lens pre-ticked by default **(D3)**. |
| 2 | **Same picture** | Perceptual hash and DINOv2 features: re-saved, resized, forwarded, screenshotted | Suggest, not pre-ticked |
| 3 | **Same moment** | Burst identifier, DINOv2 similarity, gated by capture time and device. Every member is checked against the proposed keeper so chains (A like B, B like C) cannot merge unlike shots. A visual search across dates catches re-imports. | Suggest a keeper with the reason; not pre-ticked |
| 4 | **Event or trip** | Time gaps, then place; visual continuity when GPS is missing. A return to the same place months later is a separate event. | Albums only. Never stages removal. |
| 5 | **Kind of thing** | EmbeddingGemma 2: text-prompt matching for a fixed list, graph clustering for the rest | Browsing, rules and albums. Topic membership alone never stages removal. |
| 6 | **Quality** | Sharpness, exposure, Apple Vision aesthetic and face quality | Ranking only. An intentional blur can be the keeper. |
| 7 | **Source** | Screenshot, screen recording, saved from a chat app, camera | Filters |
| 8 | **Size** | Bytes, duration, resolution, codec, bitrate | Sorted lists |
| 9 | **Related videos** | Sampled frames compared in order with time offsets, plus an audio fingerprint. Five outcomes: full copy, same recording re-encoded, partial overlap or trim, same picture with different sound, distinct takes. | Only "full copy" and "same recording" can be suggested as interchangeable. Everything else: both kept by default. |

Starting thresholds, the keeper ranking order and clustering mechanics: `../02-DESIGN.md`. Protect and Keep override every lens: an item protected in one view cannot be staged for removal from another.

## 6. Models: a measurement ladder

From Codex: each step is added only if it measurably beats the step before on the same labelled photos.

| Step | Adds | Kept if |
|---|---|---|
| 0 | Metadata, file and pixel hashes, perceptual hash, time and place | Always |
| 1 | Apple Vision on the Mac: feature prints, aesthetic score, face quality, text recognition | Baseline for lenses 2, 3 and 6 |
| 2 | DINOv2 | Better pair precision and recall than step 1 on lenses 2 and 3 |
| 3 | EmbeddingGemma 2 on images and sampled video frames | Better search and topic results than step 1, at acceptable index time and memory |
| 3b | EmbeddingGemma 2 on whole clips with audio | Beats sampled frames on held-out clips. Needs new code: the existing lab wrapper turns audio off and has no video call. |
| 4 | Inkling 2 Mini | Each use below beats its non-AI fallback |
| Reserve | SigLIP 2, Qwen3-VL-Embedding, SSCD | Only if a class of matches is being missed |

Each model has its own versioned index. Vectors from different models, versions or settings are never compared. Implementation pitfalls (EmbeddingGemma must not run in float16; Inkling always reasons first and favours the first image shown): `../02-DESIGN.md`.

## 7. Inkling's role

| Use | When | Fallback |
|---|---|---|
| Turn a question into visible filters ("which long videos from the trip could I shrink?") | On demand | Build the filter by hand |
| Explain a match or a keeper suggestion, from supplied facts only | On demand | A fixed template |
| Name a cluster or propose an album title | Batch **(D9)** | Nearest text prompt plus a count |
| Break a tie between keeper candidates, shown in both orders | Batch **(D9)** | Leave the tie to you |
| Check a rule that needs looking at the image ("unless it shows a booking code") | On demand, per staged candidate | Text recognition alone |

Limits, from both plans:
- Inkling has no way to change the library and no tools. Its output can stage at most; only you apply.
- It never decides who a person is, where exactly a photo was taken, or what matters to you.
- Every date, count, size and place it states must come from facts it was given.

## 8. Safety

### Layers
1. Analysis is read only; the phone is not modified.
2. Decisions sit in a staging tray that survives a restart and can be discarded whole.
3. An item can be removed only if its original is in the vault with a matching checksum, and a sample restore from the vault has been demonstrated.
4. Content-hash binding, checked again at apply time.
5. Protected classes are never pre-ticked: favorites, edited, in your albums, hidden, shared, RAW in its own batches, anything you mark.
6. The count staged, the count in the system dialog and the count applied must be equal.
7. The system confirmation on the phone.
8. Recently Deleted on the phone. Normally 30 days, but **shown as conditional, never promised**.
9. The vault keeps the original after the phone copy is gone **(D8)**.

Optional rehearsal, **trial hide**: hide a batch for a week before removing it.

### Actions are separate
From Codex. Adding to an album, saving a smaller copy, and removing an original are three different operations, each approved on its own. Declining the removal leaves both the original and the copy in the library.

### Life of a change
Proposed, Staged, Preflighted, Sent, then Applied or Declined, Verified, and finally Settled or Restored. Intent is written to the ledger before anything is sent. After any interruption the batch is marked unknown and the brain reconciles against what is actually in the library before doing anything else. It never re-sends blindly. Diagram and rules: `../03-SAFETY.md`.

### Invariants
The ten in `../03-SAFETY.md` stand, with number 2 replaced and four added:

- **2 (replaced).** No change is sent for an asset that is not bound by content hash.
- **11.** Protect and Keep win across every group an item belongs to.
- **12.** Each item and its bytes are counted once in any total.
- **13.** At most one new copy and one intended operation per source, even across crashes and retries.
- **14.** A successful encode or a successful import report is not enough to offer removal of the original. The imported copy must be fetched back and verified.

### Recovery
| When | How | What comes back |
|---|---|---|
| Before Apply | Undo the row | Nothing had changed |
| During trial hide | Unhide | Everything |
| While the item is in Recently Deleted | Recover in Photos | Everything, including edits and albums |
| After that | Re-import from the vault | The media, date, place, favorite and albums. Not the old identity, edit history or memories. The app says this plainly. |

### Space accounting
Three separate numbers, never merged: **estimated** before an action, **measured** file sizes after, and **observed** change in the phone's free space. While a smaller copy and its original both exist, the library has grown. Space is reported as freed only when the phone says so.

## 9. Video

| Topic | Merged position |
|---|---|
| First supported class | Ordinary, unedited, standard-dynamic-range H.264 or HEVC videos with one video track |
| Inventoried but not converted yet | HDR and Dolby Vision, ProRes and Log, Cinematic, spatial, slow-motion, multi-track, Live Photo videos, edited videos. Each needs its own preservation test first. |
| Not worth converting | 1080p30 HEVC, about 33% saving for a visible loss |
| Options offered | Original resolution at a lower bitrate, and 1080p **(D10)** |
| Where encoding runs | On the Mac, from the vault copy, one video at a time |
| Encoder | Apple's first, because it keeps location and HDR format. ffmpeg for probing, the quality score, and as an alternative. |
| Expected savings | About 90% for 4K60, 76% for 4K30 HEVC, 69% for 1080p H.264. No fixed promise; an output that is larger or visibly worse is discarded. |
| Before removal is offered | Full decode with no errors; duration within one frame; audio within 50 ms; tracks, orientation, colour tags, date and place read back; quality score against the source; and the imported copy fetched back from the phone and checked |
| Full phone | Remove clear junk first, empty Recently Deleted, then convert in batches that fit. The brain refuses a batch that would not fit. The original is never removed to make room. |

Savings table, encoder reasoning and verification thresholds: `../02-DESIGN.md` and `../05-RESEARCH.md`.

## 10. Spikes

Short experiments before building. Labelled SP so they do not clash with Codex's test IDs.

| # | Question | Pass |
|---|---|---|
| SP1 | Can the Mac read every original over USB, and how fast? | All items copied, hashes stable across two runs |
| SP2 | Does a free-account app get photo access and a local link to the Mac? | Asset count matches Photos; link works |
| SP3 | Can the agent hash originals on the phone quickly, and do they equal the USB copies? Include an edited photo, a Live Photo and a re-import. | Zero wrong bindings; time per GB known |
| SP4 | Model throughput on this Mac, steps 1 to 3 of the ladder | Photos per second and memory known |
| SP5 | Inkling: seconds per call and valid structured answers, with one and four images | Numbers known |
| SP6 | Does a re-encoded standard video keep date, place and playback through import? | Correct in Photos on the Simulator and on a disposable library |
| SP7 | Does batch delete behave as documented, and when is space actually freed? | One dialog per batch; counts match; space behaviour recorded |
| SP8 | Optional: does delete over the USB camera protocol work with iCloud Photos off? | Recorded only |
| SP9 | Under "selected photos" access: can the agent delete the selected items, and can it use albums it created? | Recorded; decides the isolation rung in **(D5)** |

## 11. Milestones

| # | Milestone | Delivers | Gate to move on |
|---|---|---|---|
| M0 | Spikes and fixtures | SP1 to SP9 answered; the fixture library built | Any "no" resolved by a design change |
| M1 | Mac dry run on copies | Vault, inventory, Library and Compare screens, largest videos, same-shot groups, trip grouping, staging tray with undo, one side-by-side video conversion. Ladder steps 0 and 1 only. | Vault originals pass checksum checks before and after; totals reconcile with the phone's storage screen; identical results on a second run; tests S1 and S2 pass |
| M2 | Accuracy | Golden set labelled; ladder steps 2 to 4 measured against the baseline; Organize screen; cluster names | Accuracy gates met; every model in the default path has earned its place |
| M3 | Read-only agent | Manifest, content hashes, binding. No writes exist in the code yet. | Binding is one-to-one on the real library; S3 and S5 pass |
| M4 | Additive operations | Album changes; importing a verified smaller video, in a disposable library first **(D5)** | S7, S8, S9, V2, V4, V6 pass; a crash after import never duplicates |
| M5 | Removal pilot | Individually reviewed ordinary items, capped batches, independent backup in place | The removal gate: zero unapproved writes, zero lost keepers, zero changed vault hashes, zero duplicate imports in the fault suite; a demonstrated restore; your explicit go-ahead for the first real batch |
| M6 | Video replacement at scale | Policy engine, batch planning by free space, History screen | 20-video pilot: measured savings, no metadata loss, blind check passed |
| M7 | Optional | Plain-language rules, search and chat, more video classes, phone-side review, incremental re-scan | Each shows a measured benefit over what already works |

Tests referenced here are defined in [02-MERGED-TESTS.md](02-MERGED-TESTS.md).

## 12. Facts still needed from you

Neither plan could assume these. They are collected in [03-DECISIONS.md](03-DECISIONS.md), section "Facts I need".

- The phone's iOS version, total capacity, free space, and roughly how many photos and videos it holds.
- Whether you use Shared Library or shared albums.
- Whether you have a spare iPhone or iPad that could be a disposable test device.
