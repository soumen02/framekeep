# Architecture

The Mac does indexing and review; the iPhone owns Photos access and executes approved changes.

| Component | Source | Responsibility |
| --- | --- | --- |
| Mac app | `mac/Sources/` | SwiftUI review, keyboard controls, comparison, staging, approval, progress |
| Engine | `src/photocleaner/` | API, SQLite, grouping, media processing, approval/execution journals |
| Companion | `ios/Sources/` | PhotoKit inventory, requested resources, polling, confirmed writes and verification |
| Vision helper | `tools/featureprint/main.swift` | Apple Vision feature prints |
| Video helper | `tools/hdrcopy/main.swift` | AVFoundation encoding and HDR-aware writing |

## Connections

The Mac launches the engine from its checkout when needed and uses a loopback HTTP API on 8765. The root page is informational; no browser review application remains.

The phone initiates requests to a separate network listener on 8766. A QR code shares addresses, port, and a random 256-bit key. Python `cryptography` and Swift CryptoKit seal messages with AES-GCM. This is application encryption over HTTP, not TLS. The loopback API is a trusted local interface without a separate login; do not expose it through a public binding or proxy.

Only the companion resolves/modifies Photos identities. Copied-folder paths never become phone identities. Technical names retain the `photocleaner` identity.

## Inventory

1. The phone lists metadata/resource roles first using user-library sources, excluding hidden items.
2. Incomplete listings are rejected rather than interpreted as deletions. Unchanged stamps avoid unnecessary relists, with periodic refresh.
3. More than 2,000 new items triggers listing-only mode until a subset is requested.
4. Exact candidates are shortlisted by resource size and checked with complete-resource checksums. Eligible redundant copies can be pre-staged under keeper/protection rules.
5. Similar groups use perceptual hashes, capture-time proximity, and local Vision feature prints. Similarity alone never stages removal.
6. Originals are fetched on demand. Ordinary viewing scratch has a 10 GiB eviction budget; bounded cleanup has separate stricter accounting.

No hosted model is required. Events, people recognition, semantic search, and model experiments in early proposals are not current features.

## Persistent approval

`db.py` stores assets/resources, groups, decisions/undo, draft albums, jobs, replacement verification, batches, operation ledgers, and approved runs. Receipts retain Photos keys beyond the lifetime of local row IDs.

`scope.capture()` binds reviewed identities/revisions, decisions, presets, prepared-file identity, groups/keepers, album members, and replacement evidence. Its manifest hash is the review token. `Coordinator.start()` verifies it and stores approval; album destination tags are pinned before execution.

Each pass intersects current eligibility with immutable scope. New staging cannot join the run. Changed sources, groups, protection, or outputs invalidate affected work. Future original removal needs up-front opt-in plus a matching verified import from the same run.

## Bounded execution

| Limit | Implementation |
| --- | --- |
| Item window | At most 200 selected items per operation window |
| Media transfer window | 2 GB decimal; unknown-size/oversized video work is deferred |
| Mac cleanup media | 9 GB across scratch/derived files, also constrained by free space and a recorded floor |
| Headroom | Additional room on both devices; logical deletion never counts as reclaimed space |

`runs.py` schedules windows through `Applier`. States include preparation, delivery/verification, refresh, phone/storage waits, and terminal states. The UI has a persistent banner and separate progress window.

Write intent is journaled before delivery. Missing responses are reconciled with the phone/receipts; delivered ambiguous writes are not blindly replayed. Restart restores approval and requests a fresh listing. Definite pre-write storage refusal has a bounded retry path. Cancellation keeps completed effects and receipts.

`whole_groups.py` binds complete-group deletion confirmation to members, revisions, and choices. Overlapping approvals share a deletion window; held overlaps block it. `trial_hold.py` excludes trial identities from removal/compression using Photos-key metadata that survives reindexing.

## Video pipeline

`media.py` inspects tracks/formats with FFmpeg/ffprobe. `video.py` builds the Apple writer into a source-hash-addressed cache and computes options. `server.py` coordinates fetch/encode/verification; `video_time.py` estimates work from observed timing.

The native writer is designed to retain supported HDR/Dolby Vision and copy audio/data tracks. Outputs are inspected before offering them and checked again after import. Bounded execution refuses an unbounded fallback when the native helper is unavailable.

Edited, Camera-cropped, ProRes, slow-motion, Cinematic, spatial, and multi-track media have distinct eligibility/disclosures. Some require override; others are refused. Preserved playback does not imply preserved edit history or universal fidelity.

## Module map

| Module | Role |
| --- | --- |
| `cli.py`, `fixtures.py`, `scan.py` | Entry points, synthetic media, folder scanning |
| `db.py`, `groups.py`, `plan.py` | State, grouping, storage-oriented sittings |
| `server.py`, `link.py` | API, companion protocol, listing/fetch |
| `apply.py` | Single writer, preflight, archive, import, removal, receipts |
| `scope.py`, `batches.py`, `runs.py` | Frozen scope, bounded selection, coordination |
| `whole_groups.py`, `trial_hold.py` | Whole-group approval, identity holds |
| `media.py`, `video.py`, `vision.py`, `video_time.py` | Inspection, encoding, similarity, timing |
| Mac `Store.swift`, `Models.swift` | Engine process, API models, state |
| `Home.swift`, `Browser.swift`, `Review.swift`, `Screens.swift` | Sittings, grids, review, Apply |
| `Details.swift`, `VideoTimeline.swift`, `Compare.swift` | Metadata, skimming, comparisons |
| iPhone `Agent.swift`, `App.swift` | Photos access, companion UI, notifications |
