# Local iPhone Photo Cleaner

> Historical proposal. See [current Framekeep documentation](docs/README.md) for implemented features and setup.

**Design proposal · 2 December 2026 · for review before implementation**

**Yes, this is feasible.** I would start on your Mac with a folder of copied photos and videos. The first useful result should be a screen where you can compare a burst, put its keepers into a draft album, and watch a smaller version of a large video alongside the original. You should be able to close the app, reopen it, change every decision, and find every source file intact.

The eventual iPhone app owns access to the phone’s Photos library. Your Mac is already equipped for the expensive experiments. Whether the finished app needs the Mac is a question we can answer with measurements. You can leave the phone disconnected until we test Photos permissions, playback, or storage on hardware. The [research notes](RESEARCH.md) cover the apps, Apple APIs, prior chat, and installed models. The [test plan](TEST_PLAN.md) defines the evidence needed to advance.

## What a cleanup session feels like

Imagine a weekend trip with two bursts at the same viewpoint, a screenshot of a booking, and three long videos. All belong in the trip album. Only the burst frames are candidates for a best-shot comparison. One video might be worth shrinking even if it is the only recording of the trip.

| Screen | What you see and decide |
|---|---|
| **Library** | Start with **Largest videos**, **Similar shots**, or **Trips and events**. Show the scan scope, known original sizes, items still awaiting analysis, and cloud-only items requiring a download. A partial scan is useful immediately. |
| **Compare** | Show matching crops at the same zoom, capture-time gap, resolution, motion or sound, and why the shots were grouped. Play Live Photos. For video, show aligned timelines, scrubbable frames, audio, and where clips diverge. Choose **Keep both**, **Protect**, **Stage removal**, or **Skip**. A recommended keeper can be overridden. |
| **Organize** | Show a trip timeline across photos and videos. Split or join events, remove an outlier, rename a group, or stage selected items for an album. One item can belong to several groups. Filing a photo into an album contributes zero bytes to savings. |
| **Video preview** | Show the hardest passage to encode alongside the original, with a scrubber for the rest. Display dimensions, frame rate, audio, measured file sizes, and any features that would be lost. Choose **Discard preview**, **Save smaller copy**, or **Keep original only**. |
| **Review changes** | List album additions, new copies, and individual originals staged for removal. Expand every group. Resolve conflicts, undo any row, and see which library will change. Creating a copy and removing its original are separately approved actions. |
| **History** | Show what Photos actually accepted, what was skipped, and what needs another review. Before applying, Undo is immediate. After applying, show the specific recovery route available for that operation. |

## Where the work runs

| Route | When to use it | How changes reach the iPhone |
|---|---|---|
| **Mac with copied files** | First milestone. Read a chosen folder, use installed models, write only into a separate app workspace. A USB import with originals retained is one way to obtain copies. | None automatically. A file copy gets its own identity. Do not turn a filename, timestamp, or nearest-neighbor match into a phone deletion. |
| **Mac with iCloud Photos** | Useful if the Mac’s System Photo Library and the phone already sync through the same account. After fixture tests, the Mac can provide the whole review experience through PhotoKit. | Approved library changes propagate through iCloud. They can affect every synced device. This route needs no cable. |
| **Native iPhone app** | The route for a phone-only library and the long-term mobile experience. SwiftUI for review, PhotoKit for assets and changes, Vision and AVFoundation for local processing. | Review and apply on the phone against freshly fetched asset IDs. If phone-only models meet the quality and resource targets, ship this route independently. |

**My choice for the first version:** develop the analysis and review rules on copies, then deliver an iPhone read-only vertical slice before adding library writes. It tests the existing models cheaply while exposing iOS-specific failures early. A Mac-first permanent product makes sense if you already use iCloud Photos and prefer desktop review. An iPhone-first prototype makes sense if interactive review away from the Mac is the most important outcome.

Defer live Mac–phone pairing. If measurements justify it, the phone can issue a job for an explicitly selected batch, with opaque per-job IDs, source revisions, and only the required media. The Mac returns suggestions or a derivative. The phone resolves its own IDs and revalidates everything before displaying the result. Use authenticated local transfer and explicit pairing. A portable file-only report is sufficient until pairing earns its complexity. [Apple’s transfer guide](https://support.apple.com/en-mide/120267) · [Apple’s cross-device identifiers](https://developer.apple.com/videos/play/wwdc2021/10046/)

## How to group the library

Use overlapping collections and expose the evidence behind each relationship. Give “same bytes,” “two takes of the same moment,” and “same subject” different meanings in the interface. A single similarity threshold cannot express all three.

| Question | Signals and grouping rule | Available decision |
|---|---|---|
| Are these exact media copies? | Shortlist by known size and resource types. Stream and hash the complete original resource set, including paired motion or RAW companions. Record roles and multiplicities. Compare edits, favorites and album context separately. If resources are missing or edits differ, disclose it and withhold an interchangeable-copy recommendation. | Inspect versions and choose keepers. For a Photos-native duplicate merge, use Apple’s Duplicates collection. |
| Are these alternative shots of one moment? | Combine burst identifier, time gap, perceptual hash, Vision feature-print distance, and available location. Compare each member with the proposed keeper, and check that the group stays visually coherent. Break chains where A resembles B and B resembles C but A and C show different moments. Keep a visual-neighbor search across dates for reimports. | Zoom and compare. Rank by preference signals, sharpness, exposure, resolution and blink/motion cues where reliable. An intentional blur can be the keeper. |
| Do these belong in the same event or topic? | Build candidate events from capture-time gaps and geography, with visual continuity when GPS is absent. Use EmbeddingGemma 2 for image/text retrieval and topic memberships. Expose uncertain boundaries. A return to the same venue months later is a useful topic match and a separate event. | Search, split, join, pin, or stage album membership. Topic membership alone never stages removal. |
| Are these two clips related? | Retrieve candidates using duration, dimensions and several frames per clip. Compare ordered frame sequences with time offsets. Use audio where available and distinguish full copies, overlapping trims, different soundtracks, and distinct takes. A common opening frame earns a closer look. | Play both clips from an aligned point. Show unmatched intervals and sound differences. Partial overlap goes to review with both retained by default. |

**Local AI experiment.** Start with metadata, perceptual hashes, Apple Vision, and basic video sampling. Add your cached multimodal **EmbeddingGemma 2** and measure what improves. Your lab already exposes image and text embedding calls. Compare frame-based video retrieval with native clip/audio encoding on the same held-out clips before taking on the extra decode cost. DINOv2 or SigLIP2 from your cache are useful challengers if Gemma misses a class of matches. Each model gets its own versioned index. [Google model card](https://huggingface.co/google/embeddinggemma-2) · [Apple Vision feature prints](https://developer.apple.com/documentation/vision/analyzing-image-similarity-with-feature-print)

**Inkling’s role.** Invoke it on demand for questions like “Which long videos from the trip could I shrink?” Resolve the question into visible filters and show the underlying results. It can propose an album title or explain an observed match using supplied facts and selected thumbnails. A deterministic formatter handles the same screens when Inkling is unavailable. The model has no library writer or executable tool access. Never infer a person’s identity, an exact location, or an item’s sentimental value from a generated explanation. [Inkling model card](https://huggingface.co/thinkingmachines/Inkling-2-Mini)

**Analysis pipeline.** Enumerate lightweight metadata first, then cache thumbnails and compute candidate pairs by time window, size buckets and visual nearest neighbors. Decode originals only for shortlisted hashes, close comparisons or requested conversions. Store library-scoped identity, resource and edit revisions, model/preprocessor versions, memberships with supporting scores, review choices, and operation receipts in local SQLite. Bound the scratch cache. Checkpoint per asset so lock, heat, or cancellation can pause work. Invalidate only affected evidence after a library change. Apply the user’s protection choice across every group containing that asset.

## The temporary workspace and the point of deletion

1. **Stage intentions.** A swipe changes a durable local review record. An album proposal is a list of references. Neither requires copying or moving originals. A staged batch survives a restart and can be discarded in full.
2. **Isolate actual bytes.** A conversion writes a named temporary derivative into app-controlled storage with a space budget. It can be discarded. A transient preview, thumbnail cache, Photos album, and synced copy are all unsuitable as independent backups.
3. **Resolve a change set.** Turn approved choices into exact asset IDs and versions. Protect and Keep take priority across overlapping groups. Require a surviving keeper for every duplicate set being culled. Show unique assets and unique bytes once. For an ordinary removal the user explicitly selects each target, including any multi-selection.
4. **Apply through a single writer.** Re-fetch targets and keepers, check current access, editability, version, and protection, then use PhotoKit change requests. A changed original, inaccessible keeper or ambiguous identity sends the affected set back to review. Submit only reviewed operations. Respect system confirmation and cancellation. Record intent before submission and reconcile actual state after completion or interruption. An ambiguous result pauses that operation.
5. **Treat removal as a separate decision.** Saving a derivative leaves both assets in Photos. Offer removal of its source only after reopening and verifying the saved copy and showing the user the trade-off. For the first real deletion pilot, use ordinary personal assets with a verified independent export on the Mac and a successful sample restore. Show the difference between restoring the media bytes and reconstructing Photos-specific edits, relationships, and history.

**Recovery has a boundary.** Apple normally offers 30 days in Recently Deleted, and deletion propagates to devices using the same iCloud Photos library. Apple also documents immediate removal when the iCloud storage quota is exceeded. Shared Albums have different deletion behavior. A full iPhone and a full iCloud account are different conditions. The app must never promise a recovery period for a given deletion. Where ownership, recoverability, or supported resource types are uncertain, keep the item in review. [Apple’s storage and recovery rules](https://support.apple.com/en-us/108922) · [PhotoKit change requests](https://developer.apple.com/documentation/photokit/requesting-changes-to-the-photo-library)

## Video compression on a nearly full phone

Start with ordinary, unedited SDR H.264/HEVC personal videos with one video track and supported audio. Offer **original resolution** and **1080p** trials, keeping orientation, aspect ratio, frame timing and audio by default. Compare a hardware-supported HEVC encode with H.264 where playback compatibility matters. AVFoundation is the first implementation candidate. The installed Mac FFmpeg is useful as a reference encoder and inspector. Decide whether to bundle it only if a specific codec or quality-control gap justifies the distribution work. [AVAssetExportSession](https://developer.apple.com/documentation/avfoundation/avassetexportsession) · [FFmpeg licensing](https://ffmpeg.org/legal.html)

For a 1,000 MB source and a verified 200 MB derivative, potential library savings after source removal are 800 MB, or 80%. While both exist, the derivative **adds** 200 MB plus temporary working space. On an optimized phone, the local source may occupy much less than 1,000 MB. Show estimated output before encoding, measured output after encoding, and observed device free-space change separately. Skip any conversion that grows the file. There is no fixed savings promise.

Preflight download, scratch, output, import overhead and a safety reserve on the device doing each step. Process one video at a time. If headroom is insufficient, keep the review queue available and offer a Mac copy-based conversion. Never delete the source to make the encode fit. Before offering removal, reopen the imported asset, verify duration, video/audio tracks, timing, color, orientation, expected metadata and end-to-end decodability. Reapply the supported capture date, location, favorite and approved album memberships where authorized. Show any known loss and preserve the original if verification is incomplete.

Inventory HDR/Dolby Vision, ProRes/Log, Cinematic, spatial, slo-mo, multi-track, Live Photo pairs and edited assets from day one. Let the user find and play these large items. Defer replacement until each class has its own preservation and playback tests. A visually convincing movie can still lose its HDR metadata, depth, slow-motion timing or editability. [Apple’s HDR metadata guidance](https://developer.apple.com/documentation/technotes/tn3145-hdr-video-metadata)

## Delivery sequence and decisions

| Milestone | Deliverable | Decision to advance |
|---|---|---|
| 0 · Design review, now | This plan, research and acceptance tests. | Compare proposals against the same cases below. Select the initial build route and supported media classes. |
| 1 · Mac dry run | Copied-folder inventory, largest videos, shot comparison, trip grouping, undoable queue, and one SDR comparison export. | Originals pass checksum checks. Users can keep both, stage, undo, split an event and judge a clip. Measure the baseline and Gemma on the same fixtures. |
| 2 · Read-only iPhone trial | Selected-library inventory, local/cloud coverage, video playback, resumable scan, and the same review concepts. | On hardware, measure accuracy, first-result time, memory, thermal behavior, available storage and battery. Decide whether the Mac remains optional or supplies expensive features. |
| 3 · Additive Photos operations | Confirmed album writes and verified new video assets in a disposable Photos library. | Limited/full access, crash recovery and metadata/playback tests pass. Verify iCloud propagation separately in a disposable synced setup. |
| 4 · Removal pilot | Independently backed-up, individually reviewed personal assets. | Zero unapproved writes or lost keepers in the fault suite, a demonstrated restore, and explicit approval of the first real batch. |
| 5 · Optional improvements | Inkling explanations and query filters, richer clip matching, additional media formats, or a paired Mac worker. | Each addition shows a measurable benefit over the working baseline. Publish synthetic examples and independent benchmark results if releasing the portfolio project. |

Before the hardware trial, record the iPhone model/iOS version, device and Mac free space, library scale, iCloud Photos/Optimize settings, and use of Shared Library. These determine which route and fixtures apply. They do not block the design or folder prototype.

## Brief for an independent Claude proposal

Give Claude this file and, if possible, the two companion files. Ask for an independent architecture, its strongest disagreement with this plan, and a test that could settle it. Use the same four cases: a full phone with an optimized cloud-only 4K video, a Live Photo pair with matching stills and different motion, two clips with identical frames and different sound, and a crash immediately after Photos imports a derivative.

Judge proposals first on whether they preserve originals and can recover from ambiguous writes. Then compare the accuracy of shot and event groups, minutes of review per useful GB recovered, measured video quality and savings, offline behavior, and complexity on the actual devices. Choose components independently. A phone-first review UI and Mac-based video experiments can both win.
