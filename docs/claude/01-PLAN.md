# 01. Plan

## Goal

Free a large share of the iPhone's storage and leave the library better organized, using only models that run on this Mac, without ever losing a photo or video you wanted.

**In scope**
- Cluster photos and videos along several dimensions: same file, same shot, same moment, same event or trip, same kind of thing, quality, source, size.
- Review clusters on the Mac and decide keep, delete, or file into an album.
- Re-encode oversized videos to save space.
- Inkling-powered extras: cluster names, explanations, plain-language rules, search.

**Out of scope for now**
- Running AI on the phone.
- App Store release. (The design stays within public APIs so this remains possible.)
- Recognizing who is in a photo. Face *quality* is used for picking the best shot; face *identity* is a later option.
- iCloud Photos support. The design does not block it, but it is not tested.

## What the research changed

Full detail and sources are in [05-RESEARCH.md](05-RESEARCH.md). The findings that changed the plan:

| Finding | Consequence |
|---|---|
| An app cannot delete without a system confirmation, and deleted items go to Recently Deleted for 30 days. Apps cannot read or empty Recently Deleted. | The safety net is built in. One confirmation tap on the phone per batch is unavoidable. Space is freed only after you empty Recently Deleted by hand. |
| There is no API to replace a video in place. Editing an asset keeps the original alongside, so it saves nothing. | "Compress" means: add a new smaller video, copy the date, place, favorite flag and albums across, then delete the original. |
| Deleting files over the low-level USB file protocol leaves the phone's photo database inconsistent. | USB is used for reading only. |
| Existing cleaner apps are a visual-similarity pass plus media-type filters. None does semantic clusters, plain-language rules, or explanations. Their top complaints are wrong "best photo" picks and over-eager pre-selection. | The context-aware idea is a real gap. Keeper choice and pre-selection need the most care. |
| Meaning-based embeddings (EmbeddingGemma, SigLIP) treat two different beach photos as alike. Texture-level features (DINOv2) and copy-detection hashes are the right tools for "same shot". | Use different models for different lenses instead of one embedding for everything. |
| Inkling 2 Mini runs at roughly 26 to 31 tokens per second on this class of Mac and always reasons before answering. | Budget a few thousand Inkling calls per overnight run. It cannot look at every photo. |
| Realistic video savings: about 90% for 4K60, about 76% for 4K30, about 33% for 1080p30 (already efficient). | The 80% target holds for 4K and ProRes footage only. 1080p30 HEVC should be left alone. |
| A free Apple ID gives 7-day installs, 3 apps per device. | Keep the phone agent stateless so a weekly re-install costs nothing. |
| iOS limits long background work on iPhone. | The agent runs in the foreground with the screen kept awake while a job is running. |

## Architecture at a glance

```mermaid
flowchart LR
  subgraph Phone["iPhone 15 Pro"]
    Lib[(Photo library)]
    Agent["Phone agent<br/>Swift + PhotoKit, no AI"]
    Lib <--> Agent
  end
  subgraph Mac["MacBook, M5 Pro, 48 GB"]
    Vault[("Vault<br/>verified copies of originals")]
    Brain["Brain<br/>index, lenses, ledger"]
    Models["EmbeddingGemma 2, DINOv2,<br/>Inkling 2 Mini, Apple Vision"]
    UI["Review UI<br/>local web app"]
    Enc["Video encoder<br/>AVFoundation + ffmpeg checks"]
    Brain --- Models
    Brain --- UI
    Brain --- Enc
    Brain --- Vault
  end
  Lib -- "USB, read only" --> Vault
  Agent -- "library manifest, hashes" --> Brain
  Brain -- "approved change set" --> Agent
  Enc -- "re-encoded video" --> Agent
```

Design detail is in [02-DESIGN.md](02-DESIGN.md).

## Milestones

Each milestone ends at a gate. Work does not move on until the gate passes. Sizes are rough, in days of focused work.

### M0. Spikes (about 4 to 6 days)

Small throwaway experiments that settle the unknowns the design rests on. None of them deletes anything from the real library.

| # | Question | How | Pass means |
|---|---|---|---|
| S1 | Can the Mac read every original over USB, and how fast? | Copy via the camera import protocol (ImageCaptureCore) and compare against Image Capture's count | All items copied, hashes stable across two runs, speed measured |
| S2 | Does a free-Apple-ID app get full photo access and a local network link to the Mac? | Minimal agent: request access, count assets, send the count to the Mac | Count matches the Photos app; link works over Wi-Fi |
| S3 | Can files copied over USB be matched to the phone's own asset records? | Agent sends a manifest (filename, capture date, dimensions, size); Mac joins it to the vault | At least 99% matched one-to-one; the rest are listed and explained |
| S4 | How fast are the embedding models on this Mac? | Embed 2,000 photos and 50 videos with EmbeddingGemma 2 and DINOv2 | Throughput known; full-library time estimated |
| S5 | How fast and how reliable is Inkling on images with structured answers? | 200 calls through Ollama with a JSON schema, one image and four images | Seconds per call and valid-JSON rate known |
| S6 | Does a re-encoded video survive the round trip? | Encode three clips on the Mac, add them through the agent on the Simulator and then a test album on the phone | Date, place and playback correct in Photos; HDR status recorded |
| S7 | Does batch delete behave as documented? | Delete 20 seeded items in the Simulator, then 20 throwaway photos on the phone | One dialog for the batch; items appear in Recently Deleted; count matches |
| S8 | Optional: does deleting over the camera protocol work with iCloud Photos off? | Try on throwaway photos only | Recorded as a fallback. Not adopted by default; see [03-SAFETY.md](03-SAFETY.md) |

**Gate:** S1 to S7 answered and written up. Any "no" is resolved by a design change before M1.

### M1. Library X-ray, read only (about 1 to 2 weeks)

The brain copies the library to the vault, indexes it, and produces a report: how much space each category holds and how much looks reclaimable. The phone is never modified. This milestone needs no phone app at all.

- Vault copy with checksums; resumable.
- Metadata extraction: dates, GPS, camera, dimensions, codecs, durations, sizes.
- Lenses 1 to 4 and 7 to 8 from [02-DESIGN.md](02-DESIGN.md): exact copies, same shot, same moment, events, source, size.
- A static report plus a first browsable grid.

**Gate:** the report's totals reconcile with the phone's own storage screen to within 5%, and a second run on an unchanged library produces identical clusters.

### M2. Review UI and accuracy harness (about 2 weeks)

- Review screens: clusters with a suggested keeper and the reason for it; month-by-month swipe view; staging tray showing count and bytes.
- Labelling mode, used to build the golden set (a hand-labelled sample of about 1,500 of your photos).
- Evaluation harness that scores every lens and the keeper choice against the golden set.
- Semantic lens and Inkling cluster naming.

**Gate:** the accuracy gates in [04-TEST-PLAN.md](04-TEST-PLAN.md) pass on the golden set. Still no phone changes.

### M3. Phone agent: albums, then deletes (about 2 weeks)

- Agent: manifest, hash-on-request, apply change set, report results.
- Order of rollout: albums and favorites first (harmless), then delete in sandbox mode (the agent only touches items inside one test album), then real batches capped at 50, then larger.

**Gate:** all safety tests pass on the Simulator and the sandbox album; three real batches applied with the count on the Mac, the count in the system dialog, and the count in Recently Deleted all equal.

### M4. Video compression (about 2 weeks)

- Policy engine: which videos are worth re-encoding and which are excluded.
- Mac encoder, verification, re-import through the agent, metadata carry-over, delete of the original.

**Gate:** video tests pass; a 20-video pilot shows measured savings, no metadata loss, and no visible quality complaints from you in a blind check.

### M5. Inkling features (about 2 weeks, can overlap M3 and M4)

- Plain-language rules ("screenshots older than a year unless they show a booking code").
- "Why is this suggested?" explanations.
- Search and chat over the library.

**Gate:** rules always produce a previewable staged set and never act directly.

### M6. Later

Incremental re-scans, phone-side review screen, face identity, iCloud Photos support.

## Open decisions for you

1. **Review UI technology.** Recommended: local web app served by the Python brain, because it is fastest to iterate and you review in a browser. Alternative: a native Mac app in SwiftUI, nicer but slower to build.
2. **Vault retention.** Recommended: keep vaulted originals of deleted items for at least 90 days, and keep originals of compressed videos until you explicitly purge them. This costs Mac disk (329 GB free today).
3. **A second backup before the first real delete.** Recommended: yes, an external drive copy of the vault. One disk is not a backup.
4. **Paid developer account.** Not needed to start. Worth 99 USD a year if the weekly re-install becomes annoying.
5. **Compression default.** Recommended: 1080p for footage older than a year, keep 4K at a lower bitrate for anything you mark as important. Decide after seeing the M1 report on what your videos actually are.

## Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A wanted photo is suggested for deletion and approved by mistake | Medium | Pre-select only in the strictest tier; reasons shown; vault copy; Recently Deleted; accuracy gate before any real delete |
| Mac files cannot be matched reliably to phone assets | Medium | Spike S3. Fallback: the agent streams originals itself so identity is never in doubt |
| Phone is too full to receive re-encoded videos | High | Delete pass first, empty Recently Deleted, then compress in batches sized to free space |
| Known iOS bug where deleting large ProRAW files hangs | Low to medium | RAW items go in their own batches with a timeout |
| Inkling too slow or returns malformed answers | Medium | Strict call budget, schema-constrained output, order-swapped checks, and every Inkling feature has a non-AI fallback |
| HDR or Dolby Vision lost in re-encoding | Medium | Apple's encoder first; HDR footage excluded until S6 proves it survives |
| Tooling breaks on an iOS point release | Medium | Read path has two implementations (camera protocol and file protocol); versions pinned |
| Free-account limits block an entitlement | Low | The agent needs no special entitlement |
