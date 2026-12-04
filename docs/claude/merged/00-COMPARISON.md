# Comparison: Claude's plan and Codex's plan

Written 2 December 2026. Compares `docs/claude/01` to `05` with `CODEX_PLAN.md`, `RESEARCH.md` and `TEST_PLAN.md` at the project root. The merged result is in [01-MERGED-PLAN.md](01-MERGED-PLAN.md); choices that are yours are in [03-DECISIONS.md](03-DECISIONS.md).

## Summary

The two plans agree on the foundations and differ mostly in emphasis. Codex's plan is stronger on what the app feels like to use and on being cautious about claims. Mine is stronger on the specific architecture for your setup, on measured facts, and on the mechanics of safety. They were written from different information: Codex did not have your four answers (iCloud Photos off, free Apple ID, iPhone 15 Pro with the AI on the Mac, review on the Mac first), so it kept three routes open where I committed to one.

## Where both plans agree

- Start on the Mac with copied files; the phone is not written to until much later.
- Every write to the phone's library goes through Apple's PhotoKit, with the system confirmation.
- Several kinds of grouping with different meanings, not one similarity threshold.
- Decisions are staged in a durable local record and can all be discarded.
- A video is replaced by adding a verified smaller copy and then removing the original, never by deleting first.
- Special video types (HDR, slow-motion, Cinematic, spatial, Live Photo, ProRes) are listed but not converted at first.
- Inkling cannot change the library, and every Inkling feature has a non-AI fallback.
- Apple's encoder first, ffmpeg as reference and inspector.
- SQLite, versioned indexes per model, an independent backup before the first real removal.

## What the merged plan takes from Codex

| # | Codex's point | Why it is better | Effect on the merged plan |
|---|---|---|---|
| 1 | Screen-by-screen description of a cleanup session | My plan had no user-experience design | Six screens adopted as the UI specification |
| 2 | Start from a simple baseline and add each model only if it measurably helps | I assumed all the models from the start | A measurement ladder: metadata and hashes, then Apple Vision, then DINOv2, then EmbeddingGemma 2, then Inkling |
| 3 | Saving a smaller video and removing its original are two separately approved actions | Mine chained them once checks passed | Two approvals by default; see decision D4 |
| 4 | A test album inside your real library gives no real isolation, because only my own code would enforce it | Correct. My "sandbox album" rung trusted the code under test | First real writes happen in a disposable library, then under iOS's own "selected photos" limit; see decision D5 |
| 5 | Hash the whole resource set, including a Live Photo's video and RAW companions, before calling two items identical | Mine hashed files without stating this | "Exact copy" now means every resource matches |
| 6 | Video relationships have five kinds: full copy, same recording, partial overlap, different soundtrack, distinct takes. Audio is compared. | Mine compared frames only, so two clips with the same picture and different sound would have looked identical | Audio fingerprint added; only full copies can be suggested as interchangeable |
| 7 | A crash right after Photos imports a new video must not cause a second import or a wrong delete | My "agent holds no state" could not reconcile this case cleanly | Each import carries a job tag and is reconciled by tag and content hash; the agent keeps a small journal |
| 8 | Protect and Keep win across every group an item belongs to; each item and its bytes are counted once | Mine guaranteed a survivor per group but said nothing about conflicts between lenses | Added as invariants |
| 9 | Never promise a recovery period; show recovery as conditional | Mine said "30 days" too flatly | Wording changed everywhere |
| 10 | Report estimated size, measured size and observed free-space change as three separate numbers | More honest than one "savings" figure | Adopted in the UI and the ledger |
| 11 | Fixture set with named hard cases; calibration and evaluation split so a source and its copies stay together; thresholds frozen before looking at held-out results | Mine risked leaking near-duplicates between tuning and evaluation | Adopted |
| 12 | Privacy test with the network disabled, index reset, and purge of derived data when access is revoked | Mine stated privacy as a property but did not test it | Adopted |
| 13 | Speed targets for the UI and a "minutes of review per useful GB" measure | Mine measured throughput only | Adopted |
| 14 | Point to Apple's own Duplicates merge for exact copies, because a merge keeps library context that delete-one-keep-one loses | True, and free | Offered as the first option for exact copies |
| 15 | The lab's EmbeddingGemma wrapper turns the audio part off and has no video method (I confirmed this in `embedding-lab/lab/models.py`) | My plan assumed whole-video embedding was ready to use | Sampled frames first; whole-clip embedding is a measured challenger |
| 16 | Ask which storage pressure you are trying to relieve, and compare against Apple's Optimize Storage | A fair challenge to whether an app is needed at all | Decision D1 |

## What the merged plan keeps from mine

| # | My point | Why it stays |
|---|---|---|
| 1 | One committed architecture: Mac brain plus thin phone agent | It follows from your answers. Codex's phone-first route and its iCloud route do not fit them. |
| 2 | Eight spikes before any building | They settle the facts both plans depend on |
| 3 | Vault precondition and on-phone hash check before any delete | The strongest single protection in either plan |
| 4 | State machine, ten invariants, fault-injection table, release gates | Codex's tests say what to observe; these say what the system must guarantee |
| 5 | Golden set labelled from your own library | Codex's fixture set is small and synthetic; both are needed |
| 6 | Specific starting parameters and pitfalls: hash and cosine thresholds, time gates, EmbeddingGemma's float16 problem, Inkling's reasoning cost and first-image bias, the ProRAW delete hang, free-account limits | Codex's plan leaves these to be discovered |
| 7 | Video specifics: the savings table by source type, ffmpeg's location and Dolby Vision gaps, leave 1080p30 HEVC alone | Sets realistic expectations before any encoding |
| 8 | The full-phone ordering: delete junk, empty Recently Deleted, then compress in batches sized to free space | Codex says "never delete the source to make the encode fit" but not how to make room |
| 9 | Trial hide | A reversible rehearsal that neither Apple nor Codex's plan offers |
| 10 | Research with sources on competitors, complaints and the open gaps | Codex's research covers four apps from vendor pages |

## Real disagreements

### 1. Can a Mac copy ever authorize a change on the phone?

- **Codex:** "Do not turn a filename, timestamp, or nearest-neighbor match into a phone deletion." Its fix is for the phone to issue jobs with its own identifiers and resolve them itself.
- **Mine:** matched vault files to phone assets by name, date, dimensions and size, then verified with a content hash computed on the phone at apply time.
- **Resolution:** Codex is right that a metadata match must never be the authorization. The merged plan makes the content hash the only binding. The name and date match survives purely as a shortcut for deciding which assets to hash first.
- **Test that settles it:** spike SP3 plus an adversarial fixture: two assets with the same name, date and size but different bytes; an edited photo; a Live Photo; a re-imported copy. Pass means zero wrong bindings. If hashing on the phone proves too slow or unreliable, fall back to Codex's approach, where the agent streams the originals itself and no matching is needed.

### 2. Should anything be ticked for deletion before you look?

- **Codex:** you explicitly select every item to remove. A precision score never becomes permission to delete.
- **Mine:** pre-tick suggestions in the strictest tier once a 99% precision gate passes.
- **Resolution:** yours to decide; see decision D3. The merged default is the cautious middle: pre-tick only exact copies.

### 3. Where does review live in the long run?

- **Codex:** leans to a native iPhone app that could eventually stand alone, with the Mac optional.
- **Mine:** Mac is the product; the phone app is an executor.
- **Resolution:** your answer was Mac first, phone later. The merged plan builds the agent so its screens can grow later, but does not plan phone-side AI. See decision D7.

### 4. Does the phone agent keep state?

- **Mine:** none, so the 7-day re-install is free.
- **Codex:** intent is recorded before submission and reconciled after any interruption.
- **Resolution:** the agent keeps a small journal. The Mac's ledger stays authoritative, and reconciliation works from the library's actual contents, so losing the journal is survivable.

### 5. How much should the big model do?

- **Codex:** Inkling only on demand, for questions and explanations.
- **Mine:** also a nightly batch for cluster names and keeper tie-breaks.
- **Resolution:** settled by measurement. Each use must beat its non-AI fallback on the golden set to stay.

## Codex's four comparison cases

Codex asked that both designs be judged on these. Under the merged plan:

| Case | What happens |
|---|---|
| **Full phone, 4K video whose original is only in iCloud** | iCloud Photos is off on your phone, so every original is local. If that changes, the agent reports the item as "original not on device", never hashes or converts a preview in its place, and downloads nothing without being asked. For the full phone: encoding happens on the Mac from the vault copy, so the phone needs space only for the finished file. The brain checks the phone's free space and refuses a batch that would not fit. The original is never removed to make room. |
| **Live Photo pair: identical stills, different motion** | "Exact copy" requires every resource to match, including the paired video. These two are not exact copies. They appear in the same-moment lens, where you can play both, and neither is pre-ticked. A Live Photo is only ever removed whole. |
| **Two clips: identical frames, different sound** | The frame comparison says "same picture"; the audio fingerprint says "different sound". The pair is labelled "different soundtrack", both are kept by default, and the compare screen plays them from an aligned point. |
| **Crash immediately after Photos imports the smaller video** | Before submitting, the brain writes the intent to the ledger with a job tag, and the tag is put in the new file's name. After the crash, the agent looks for an asset carrying that tag and checks its content hash against the file the brain sent. Found once: the import is recorded and verification continues. Found never: the import is retried. Found more than once, or hash mismatch: the job pauses for you. The original is untouched in every branch, because its removal is a separate, later approval. |

## Research points where the two disagree

| Topic | Codex's research | My research | Action |
|---|---|---|---|
| Albums under "selected photos" access | Since iOS 15, an app with limited access can work with albums it created | Limited access blocks album features (from Apple's 2020 material) | Codex's source is newer. Checked in spike SP9. |
| Deleting under "selected photos" access | Not covered | Undocumented | Checked in spike SP9, because decision D5 depends on it |
| Size of an asset | New size field in iOS 27; some sizes stay unknown | Same | Agreed. Sizes come from the vault copy. |
| Shared albums | Removal is immediate | Not acted on at all | Agreed: excluded |
| Local setup | Inventory only, nothing run | Environment inspected, nothing run either | Neither plan has measured model speed yet |

## How the two agents avoid colliding

You gave Codex the same request, so it is probably writing its own merge now. To keep the two from overwriting each other:

1. **Ownership by path.** I write only inside `docs/claude/`. I have not edited `CODEX_PLAN.md`, `RESEARCH.md`, `TEST_PLAN.md`, or anything else outside that folder, and will not.
2. **My originals are untouched.** `docs/claude/01` to `05` are exactly as Codex would have read them for its comparison. The merge is in the new `docs/claude/merged/` folder.
3. **No shared file.** Neither agent should create the single canonical plan (for example `docs/PLAN.md`). You pick or blend, and then one agent writes it.
4. **Shared labels.** I reuse Codex's test IDs (S1 to S11, V1 to V6) and its four cases unchanged, and give my additions different prefixes, so the two merges can be laid side by side.
5. **No commits.** Nothing is committed. Two agents committing to one branch is the easiest way to collide.

This note is repeated at the top of `docs/claude/README.md`, where Codex will see it if it reads my folder.
