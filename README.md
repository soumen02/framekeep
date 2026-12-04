# Local Photo Cleaner

A Mac app that reads the iPhone's photo library through a small companion app, groups it, and lets you review with the keyboard. Changes reach the phone only when you press Apply. The plan is in [docs/PLAN.md](docs/PLAN.md). Milestones 1 to 4 are built; removal has not yet been run on a real phone.

## With the iPhone

Open **Photo Cleaner** from Applications. It starts the analysis engine itself and shows a pairing code. To rebuild the Mac app after changing it:

```sh
cd mac && xcodegen generate && xcodebuild -project PhotoCleaner.xcodeproj -scheme PhotoCleaner -configuration Release build
```

Then install the companion app once (it needs Xcode signed in with an Apple ID, and Developer Mode on the phone):

```sh
cd ios && xcodegen generate && open CleanerLink.xcodeproj   # choose your team, pick the phone, press Run
```

Open Cleaner Link on the phone, scan the code, and choose Limit Access to try it on a few items. The Mac reads through the app, and changes the phone only for what you approve in the Tray. The phone's index goes to `~/PhotoCleanerWorkspace-phone`; with the archive on, a copy of everything removed goes to `~/PhotoCleanerArchive`.

## With a folder instead

```sh
uv run photocleaner demo            # builds a small made-up library and scans it
uv run photocleaner serve --no-open # starts the engine; then open the Photo Cleaner app
uv run photocleaner scan /path/to/a/folder/of/copies
```

The index, previews and any smaller video copies go to `~/PhotoCleanerWorkspace` (change with `--workspace`). Nothing private is written inside this repository. Scanning again only analyses files that changed.

## What is here

This is version 1: a storage-saving tool. Grouping by event, by place and by people is left for version 2, after the cleanup. An earlier Events screen was taken out before v1 because it was not good enough to be worth keeping; its code is in the first commit of this repository.

| Screen | What it does |
|---|---|
| Overview | Timeline of photos, videos and screenshots by month, by size or count. Drag across it to work on one period. |
| Exact Copies | Byte-identical items, all but one ticked for deletion |
| Similar Shots | Re-saved copies and shots seconds apart, with a suggested keeper; nothing ticked |
| Screenshots, Videos, All Items | Tile grids with multi-select. Hover a video to skim it. Videos are staged for compression here and the setting is chosen per clip in review. |
| Review | One item or group at a time, from the keyboard: delete, keep, lock, zoom, play, choose compression, undo |
| Tray | Everything staged, then Apply to iPhone: what will happen, progress, and what was done |
| iPhone | Pairing code, connection, progress of the read |

Every screen lists its keys along the bottom. ⌘1 to ⌘9 switch screens.

**A big library is listed first.** When the phone lists more than 2,000 new items, the Mac takes only the listing (sizes, dates, kinds) and reads no pictures until you pick a period on the Overview or select tiles and press Read.

**Home** shows the phone's free space, one bar for the whole library (freed, staged, looked at and kept, not looked at yet) and a short list of sittings ordered by where the space is: the heavy videos (the clips that hold half of all video), screenshots, copies and look-alikes, the other videos, then year by year. Starting a sitting reads its items from the phone; "Done · keep the rest" (⌘Return) closes it. Progress is counted per item, in bytes, so sittings can be redrawn later without losing it. See `src/photocleaner/plan.py`.

An unchanged library is not listed again when the phone reconnects, and a listing that arrives short is ignored, never taken as deletions.

**Logs** are in `~/Library/Logs/PhotoCleaner/`: `engine.log` (the engine, the phone link, every apply step), `app.log` (screens, choices, messages shown, answers the app could not read) and `engine-stderr.log`. They hold file names and counts, never pictures.

**Video compression** uses Apple's own writer (`tools/hdrcopy`, built on first use): HDR clips stay HDR with Dolby Vision, sound and the phone's data tracks are copied untouched, and each copy is verified before it is offered. The suggestion for an HDR clip keeps its size and frame rate.

**Similar shots** are found two ways: a perceptual hash, and Apple Vision feature prints computed on this Mac (`tools/featureprint`). Neither ever ticks anything for deletion.

## Tests

```sh
uv run pytest
```

Needs `ffmpeg` and `ffprobe` on the path. The companion app is in `ios/` and builds with `xcodegen` and Xcode.
