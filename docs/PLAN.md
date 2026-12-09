# Local Photo Cleaner: the plan

> Historical plan. See the [current documentation](README.md). The app has no browser review UI and supports bounded runs without a permanent Mac archive.

Written 3 December 2026, updated 4 December. This is the single plan. It merges Codex's proposal (`CODEX_PLAN.md`, `docs/codex-synthesis/`) and Claude's (`docs/claude/`) and applies the owner's answers of 3 December. Those folders stay as background; where they disagree with this file, this file wins.

## What is being built

A tool on the Mac that looks at the iPhone's photos and videos, groups them, and lets you decide what to remove, what to shrink and what to file into albums. A small app on the iPhone later carries out the approved changes. All analysis runs on the Mac with local models. Nothing is uploaded.

The goal, in order: free space on the phone, then leave the library tidier.

## Owner's answers and what they change

| Answer | Effect on the plan |
|---|---|
| iPhone 15 Pro on iOS 27.2.1, iCloud Photos off, free Apple ID | Mac decides, phone app executes. The phone app is reinstalled weekly and must lose nothing when that happens. |
| A 512 GB phone with a 309 GB photo library and about 100 GB free; the Mac has about 312 GB free | A full copy of the library on the Mac is impossible as well as unwanted. See "Index without a copy" below. The phone has room for conversions in capped batches. |
| No spare device; a handful of throwaway photos and videos instead | The first runs use iOS's "Limit Access", so the system itself stops the app seeing anything but the items you pick. |
| No full copies; use compute, save storage | The Mac keeps a small index and small previews, never the originals. Originals pass through in batches and are dropped once analysed. |
| Exact copies arrive ticked for removal | Adopted, with the guard rails in "Selection" below. Nothing else is ever ticked for you. |
| Shared albums must not be touched | Shared albums are excluded at the first step: never scanned, never shown, never written to. |
| A mix of every kind of video | The first inventory reports bytes per video type (standard, HDR, ProRes, slow-motion). That report decides whether keeping HDR through conversion is the first video task. |
| A spinning external hard drive is available | It becomes the archive for originals you remove. It is needed before the first real removal and not before. Spinning is fine for this job. |
| First build: space first, grouping too if possible | The first build has both: largest videos with a shrink preview, exact copies, similar shots and events. |

## Index without a copy

The Mac never holds the library. It holds what it learned from it. Everything comes through the companion app on the phone, not the cable, because the app sees what the cable cannot: albums, favourites, edits, and which items sit in shared albums.

1. **List.** The phone sends a record of each item: dates, place, dimensions, type, favourite, edited, your albums, and the size of every file that makes it up.
2. **Preview.** For each item the phone sends one 1280-pixel image (for a video, a poster frame and its format). The Mac computes a fingerprint and a sharpness score from it, keeps a 640-pixel preview, and discards the rest.
3. **Check for exact copies.** Only files that share an exact size with another file are read in full, on the phone, to compute a checksum. Nothing is transferred for this.
4. **Fetch on request.** An original crosses to the Mac only when you open it at full size or convert it. Those copies live in a scratch area capped at 10 GB, oldest dropped first.

For a library of this size the index and previews are a few gigabytes.

**The archive.** Before any original is removed from the phone, a checksum-verified copy of it is written to the external drive. Nothing else goes there. Originals of converted videos stay until you release them; other removed items are kept at least 90 days, and day 90 is a reminder to review, never an automatic purge. If you would rather rely only on the phone's Recently Deleted folder and have no archive, that is your call to make before the removal pilot, and it is the one place I would argue against it.

## Architecture

| Part | Runs on | Built with | Job |
|---|---|---|---|
| Brain | Mac | Python, SQLite | Scan, index, group, record decisions, serve the review screens |
| Review screens | Mac | Native SwiftUI app ("Photo Cleaner") that starts the brain and talks to it on loopback only. A browser version of the same screens remains. | iPhone, library, largest videos, exact copies, similar shots, screenshots, events, tray |
| Encoder | Mac | Apple's hardware HEVC encoder; ffmpeg for inspection and checks | Make smaller video copies and verify them |
| Phone app ("Cleaner Link") | iPhone | Swift, PhotoKit | List the library, send previews, checksum on request, send an original on request; later, apply approved changes |
| Archive | External drive | Plain folder addressed by checksum | Originals of removed items only |

The Mac cannot safely change the phone's library through the cable, so it is not used. Reading and, later, every change go through the phone app and Apple's PhotoKit, which keeps the library consistent and sends removed items to Recently Deleted.

**The link.** The phone calls the Mac over the local network; the Mac never calls the phone. Pairing is a QR code shown on the Mac that carries a 256-bit key. Every message is sealed with that key (AES-GCM), and the Mac's network-facing port answers nothing else. The review screens stay on a separate port that only this Mac can reach.

## Groupings

Several separate groupings with different meanings, never one similarity score.

| Grouping | Meaning | Signal | Can anything be ticked for you? |
|---|---|---|---|
| Exact copies | Every file that makes up the item is byte-identical, including a Live Photo's video, a RAW companion and edit data | Checksums | Yes |
| Same picture | Re-saved, resized or forwarded copy | Perceptual fingerprint, later DINOv2 | No |
| Same moment | Shots seconds apart | Fingerprint distance within a time window, then Apple Vision feature prints computed on this Mac; every pair in the group checked | No |
| Events | What happened together | Gaps in time, then distance | No. Used for albums. **Not in version 1:** the first attempt was taken out; to be redone in version 2. |
| Kind of thing | Receipts, screenshots, food | EmbeddingGemma 2 | No |
| Size | What takes the space | Bytes, format, bitrate | No |

Video relationships (same recording, partial overlap, different soundtrack, distinct takes) are compared by ordered frames and by audio. Only a full byte-identical copy counts as interchangeable.

**Models are added one at a time and must earn their place.** Order: checksums and fingerprints, then Apple Vision, then DINOv2, then EmbeddingGemma 2, then Inkling. Each is measured against the step before it on the same labelled items. Inkling names groups and explains suggestions; it can never change the library, and every Inkling feature has a plain fallback.

## Selection

- **Exact copies are ticked for removal**, all but one per group.
- **The survivor inherits.** Before a ticked copy is removed, its album memberships and favourite flag are added to the copy that stays. This answers Codex's objection that two identical files can sit in different albums.
- **Never ticked:** anything you protected, favourites, edited items, and any copy whose removal would leave its group with no survivor.
- **Everything else is your tick.** A suggested keeper is highlighted with the reason; removal choices start empty.
- Similar shots may earn pre-ticking later only after their measured error rate on your own library is below 1 in 300 and you say so.

## Safety rules

1. Scanning, grouping and review never change the phone or the input files.
2. Decisions are a local record. They survive a restart, can be undone one step at a time, and can all be discarded.
3. Protect wins everywhere. A protected item cannot be staged for removal from any screen.
4. Every group keeps at least one survivor. The tray refuses a batch that breaks this.
5. Each item and its bytes are counted once, however many groups it appears in.
6. A change on the phone is authorised only by the phone's own record of the exact item you reviewed, plus matching checksums. A matching name or date is never enough.
7. No removal without a verified archive copy of every file that makes up the item.
8. Saving a smaller video and removing its original are two separate approvals. The original is never removed to make room for the conversion.
9. A crash or lost connection is settled by inspecting what the library actually contains. A missing confirmation is never taken as proof that an import failed, and nothing is retried on a guess.
10. Shared albums, the Hidden album and anything with unclear ownership are outside the tool.
11. Recovery is described as conditional. Recently Deleted normally lasts 30 days; the tool never promises that.

## Video

- First supported class: ordinary standard-range H.264 and HEVC with one video track.
- **HDR and Dolby Vision clips are converted by Apple's own writer** (`tools/hdrcopy`), never by ffmpeg, which drops Dolby Vision. Proven on real clips from the phone (1080p60 landscape and portrait): the copy is 10-bit HLG with Dolby Vision 8.4, the sound and the phone's three data tracks are byte-identical, the date and camera carry over, and every copy is checked for exactly that before it is offered. The suggested setting keeps size and frame rate (9 Mbps at 1080p60, accepted by the owner by eye on a 578 MB clip: 54% smaller). Standard clips go through the same writer; ffmpeg remains only as the fallback for standard clips where the writer cannot be built.
- ProRes, slow-motion, Cinematic, spatial and edited-in-Photos clips are listed with their sizes and can be played, and are not converted until each class passes its own preservation test. Edited clips are the largest such class in the owner's library (1,709 clips, about 80 GB).
- Three levers, offered per clip and only where they change something: re-encode only (same size and frame rate, H.264 to HEVC), lower resolution (1080p, 720p), lower frame rate (to 30). Each option shows its estimated size; a trial copy gives the measured size and a side-by-side comparison. The bitrate table is a starting point that a blind comparison still has to confirm.
- Three numbers are always shown separately: estimated size before encoding, measured size after, and observed change in the phone's free space.
- A conversion that comes out larger is discarded. 1080p30 HEVC is left alone.
- Before the original can even be offered for removal: the copy decodes fully, duration and audio match, orientation and date read back correctly, and the phone app has reopened it after import.

## Milestones

**Version 1** is the state tagged `v1`: the storage-saving tool, used for the first full cleanup of the phone. **Version 2** starts after that cleanup: events, places, people and content-based albums.

| # | Milestone | Delivers | Gate |
|---|---|---|---|
| 1 | Mac dry run on a folder | Inventory, largest videos with shrink preview, exact copies, similar shots, tray with undo. (An events screen was built too and removed before version 1.) | **Built.** Input files identical before and after; same groups on a second run; decisions survive restart |
| 2 | Read the phone | Companion app, pairing, listing, previews, checksums for size-twins, originals on request, screenshots view. A library of more than 2,000 new items is listed first (sizes, dates, kinds) and pictures are read only for the periods or items chosen on the Mac | **Built, running on the phone under Limit Access** (461 items read, no errors). Listing first is proven against a stand-in phone only. Still to prove: survives lock, disconnect and reinstall at full-library size |
| 3 | Additive changes | Album filing; importing a verified smaller video with its original date, place, favourite flag and albums | **Built.** On the phone, one smaller copy was saved under Limit Access with its date and albums carried over, and a repeat of the same job did not duplicate it (simulator). Album creation is proven on the simulator only |
| 4 | Removal pilot | Archive on the external drive; 5 to 10 items you pick; exact copies with albums merged into the survivor; a demonstrated restore | **Run on the phone under Limit Access:** 48 items removed after the phone's own confirmation (47 chosen, plus the original of one compressed video), library 461 to 413, 49 files archived on the Mac first. Apply now makes any missing smaller copies itself. Still to prove on the phone: album creation, merging albums into a surviving copy, a restore from the archive |
| 5 | Accuracy | Labelled sample; Apple Vision, DINOv2 and EmbeddingGemma 2 each measured against the baseline; topic albums | Zero false "exact" labels; each model kept only if it measurably helps. **Apple Vision is built** (390 stills in 1.7 s) with a cautious cutoff of 0.145 set on made-up scenes; it is not yet measured on a labelled sample of real photos |
| 6 | At scale | Batches sized so the phone's temporary extra stays small, history screen, more video classes | Measured savings; blind quality check passed |
| 7 | Optional | Plain-language rules, search, group names, review on the phone | Each shows a measured benefit |

Milestones 3 and 4 moved ahead of accuracy work because the owner's main worries are about writes: dates on converted videos and stray copies. Before milestone 4, short experiments on the phone settle: hashing speed on the real library, whether removal works under "Limit Access", and when space is actually freed after a removal.

**What converting a video cannot carry over.** The new copy gets the original capture date, place, favourite flag and albums. It shows at the end of the "Recents" view, which sorts by date added. Captions are not available to apps and are lost. Edit history is lost, which is why edited videos are browse-only.

**Logs.** The engine and the Mac app write what happened to `~/Library/Logs/PhotoCleaner/` (`engine.log`, `app.log`, `engine-stderr.log`): the phone link, every apply step, choices, messages shown, slow or failed requests. File names and counts only, never pictures.

## Tests

The working test list is `docs/claude/merged/02-MERGED-TESTS.md`, which keeps Codex's IDs (S1 to S11, V1 to V6). Two cases from Codex's review are added to it:

- Two byte-identical items in different albums, one protected: the protected one survives and the survivor carries both sets of albums.
- An interrupted import followed by an empty lookup caused by limited access or a slow Photos update: the job pauses; it does not re-import.

## Still open

| Question | Needed by |
|---|---|
| Whether Shared Library (as distinct from shared albums) is on | Milestone 4 |
| Archive on the external drive, or no archive | Milestone 6 |
| Video presets, after seeing the bytes-per-type report and a blind comparison | Milestone 5 |
| Whether Inkling names groups overnight | Milestone 8 |
