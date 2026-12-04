# 05. Research findings

Researched 2 December 2026 against current sources (iOS 27, Xcode 27.2). Each finding is marked:

- **V** checked in a current source during this research
- **O** from an older source or general knowledge, not re-confirmed on iOS 27
- **E** an estimate or my own arithmetic

Anything marked O or E that the design depends on has a spike in [01-PLAN.md](01-PLAN.md).

## 1. Apple platform rules

### Deleting
- **V** One confirmation dialog per change block; many assets in one call means one dialog. No API suppresses it. [Apple: requesting changes](https://developer.apple.com/documentation/photokit/requesting-changes-to-the-photo-library)
- **V** Deleted items go to Recently Deleted for 30 days. Exception: an account over its iCloud quota loses them immediately. [Apple support](https://support.apple.com/en-us/104967), [iCloud Photos](https://support.apple.com/en-us/108922)
- **V** Apps cannot fetch, restore from or empty Recently Deleted. [Apple forum, engineer reply](https://developer.apple.com/forums/thread/719540)
- **O** Space is not freed until Recently Deleted is emptied. Apple does not state this; community reports agree.
- **O** No documented limit on batch size.
- **V** A known bug: deleting 48 MP ProRAW files can hang with no dialog, reported from iOS 18.5 through 27.0 and acknowledged by Apple support in August 2026. [Forum thread](https://developer.apple.com/forums/thread/806349)
- **V** Apps cannot tell personal items from Shared Library items. [Forum thread](https://developer.apple.com/forums/thread/798440)

### Permissions
- **V** Full access is needed. Limited ("selected photos") access hides the rest of the library and blocks album features. [Apple: enhanced privacy](https://developer.apple.com/documentation/photokit/delivering-an-enhanced-privacy-experience-in-your-photos-app)
- **V** Items in the locked Hidden album are not returned to apps. [Forum thread](https://developer.apple.com/forums/thread/719540)
- **V** No permission-model change found in the iOS 27 release notes. [Release notes](https://developer.apple.com/documentation/ios-ipados-release-notes/ios-ipados-27-release-notes)

### Sizes
- **V** iOS 27 adds a public `PHAssetResource.dataSize`. Sum it across an asset's resources. [Apple docs](https://developer.apple.com/documentation/photos/phassetresource)
- **V** The older trick of reading `fileSize` through key-value coding is discouraged by Apple support and may be rejected. [Forum thread](https://developer.apple.com/forums/thread/771861)
- In this design sizes come from the vault copy, so neither is load-bearing.

### Replacing video
- **V** No in-place replace. A content edit keeps the original as a separate resource, so it saves no space. [Apple: change request](https://developer.apple.com/documentation/photos/phassetchangerequest), [editing asset content](https://developer.apple.com/documentation/photokit/editing-asset-content)
- **V** A new asset can be given capture date, location, favorite, hidden, caption and album membership. It cannot be given the old identifier, date added, edit history, burst grouping or people links.
- **O** Reports of recent regressions when rebuilding Live Photos from parts on iOS 26.6. One more reason Live Photos are excluded from re-encoding.

### Special asset types
- **V** Media subtypes to branch on: Live Photo, depth effect, high frame rate (slow-motion), Cinematic, Spatial, time-lapse, screenshot, screen recording, HDR, panorama. [Apple docs](https://developer.apple.com/documentation/photos/phassetmediasubtype)
- **V** Bursts expose a shared identifier. RAW plus JPEG is one asset with two resources.

### Long-running work on the phone
- **V** Background processing tasks get minutes and often do not run. iOS 26 added continued processing tasks that start from a user action and show progress. [Apple docs](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados)
- **V** Background GPU use is reported as iPad-only; iOS 27 requires an entitlement for background Neural Engine use.
- Consequence: heavy work stays on the Mac, and the agent runs in the foreground.

### Apple's own features
- **V** Photos has a Duplicates collection with Merge, covering exact or near-exact copies only. No "similar shots" grouping. [Apple guide](https://support.apple.com/guide/iphone/merge-duplicate-photos-and-videos-iph1978d9c23/ios)
- **V** iOS 27 Photos added keywords, star ratings and new utility collections. "Clean Up" is object removal inside a photo, not library cleanup. [MacRumors guide](https://www.macrumors.com/guide/ios-27-photos-app/)
- **V** Apple's duplicate groups, people clusters, scene labels and curation scores are not exposed to apps.

### Developer account
- **V** Free personal team: 7-day profiles, 3 apps per device, 10 app identifiers per week. [Apple: compare memberships](https://developer.apple.com/support/compare-memberships/)
- **V** PhotoKit needs only a usage description, no special entitlement. Local networking needs `NSLocalNetworkUsageDescription` and `NSBonjourServices`. [Apple technote](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy)

## 2. How the Mac can reach the phone

| Route | Read | Write | Verdict |
|---|---|---|---|
| iCloud Photos mirror on the Mac | Full, plus Apple's labels through the osxphotos tool | PhotoKit on the Mac, synced to the phone | Not available: iCloud Photos is off, and the phone would have to upload everything first |
| Camera import protocol over USB (ImageCaptureCore) | Original files | Has a delete call; believed to work only with iCloud Photos off; permanent | Chosen for reading. Delete recorded as a fallback only. |
| File protocol over USB (pymobiledevice3, libimobiledevice) | The DCIM folder | Unsafe: leaves the photo database inconsistent | Second read path. Never for writing. |
| Companion app plus Mac | Anything PhotoKit offers | Full PhotoKit | Chosen for writing |
| Everything on the phone | Full | Full | Rejected: no room for Inkling, and no benefit while the Mac is available |

- **V** `ICCameraDevice` exposes download and delete calls. [Apple docs](https://developer.apple.com/documentation/imagecapturecore/iccameradevice)
- **O** Image Capture disables delete when iCloud Photos is on.
- **V** pymobiledevice3 needed an update for iOS 27.2 after a folder-listing change. Pin versions. [Project](https://github.com/doronz88/pymobiledevice3)
- **O** Deleting DCIM files directly orphans database rows; the folk fix loses albums and favorites.
- No existing project uses exactly the Mac-brain plus phone-agent split. Immich is the nearest: a phone client plus a separate machine-learning service. [Immich architecture](https://docs.immich.app/developer/architecture/)

## 3. Models

### EmbeddingGemma 2 (on this Mac)
- **V** 740 M parameters; text, image, video and audio into one 768-dimension space; can be shortened to 512 or 256 with little loss; 128 is poor for images. From the local model card.
- **V** Must run in bfloat16 or float32. float16 silently gives bad vectors.
- **V** An image costs 280 tokens by default; a video frame 140; context is 8,192 tokens, so about 58 frames per clip.
- **V** A phone build exists (about 70 ms per image on an iPhone 18 Pro). Not used here, and phone vectors would not match Mac vectors.
- **E** About 37 ms per image on an M5 GPU, so roughly 20 minutes for 30,000 photos. To be measured in spike S4.

### Inkling 2 Mini (on this Mac)
- **V** 26.4 B parameters with about 3.4 B active per token; text and image input; released 20 November 2026; Apache 2.0.
- **V** Local Ollama build reports vision, tools and thinking, with a 1 M token context.
- **V** Ollama supports answers constrained to a JSON schema together with images. Not yet confirmed for this model specifically. [Ollama docs](https://docs.ollama.com/capabilities/structured-outputs)
- **V** Reported speed on an M4 Pro with 48 GB: about 26 to 31 tokens per second, 16 to 22 GB of memory. [Model card with benchmarks](https://huggingface.co/VisualInference/Inkling-2-Mini-MLX-2bit)
- **V** Reasoning cannot be fully disabled and counts against the token limit. It can loop in reasoning and sometimes emits malformed tool calls.
- **E** Roughly 10 to 30 seconds per image, so a few thousand calls per night.
- **V** It cannot run on any iPhone: per-app memory tops out near 6 to 7 GB.

### Other tools
- **V** Apple Vision offers image feature prints, an aesthetic score with a "utility image" flag, face capture quality, text and document recognition, and lens-smudge detection, all available on the Mac too. [Apple Vision](https://developer.apple.com/documentation/vision)
- **V** Feature prints from different revisions cannot be compared. [Forum thread](https://developer.apple.com/forums/thread/732876)
- **E** At 200,000 items, exact vector search takes tens of milliseconds. No approximate index is needed.

## 4. How existing cleaner apps work

| App | What it detects | Review style | Safety | Notable complaints |
|---|---|---|---|---|
| CleanMyPhone (MacPaw) | Duplicates, similar, blurred, screenshots, screen recordings; fixed topic folders | Groups with everything pre-selected | System delete | Wrong best-shot picks; a selected count that did not match the confirm dialog |
| Cleanup (Codeway) | Duplicate and similar photos and videos, screenshots | Groups with a "Best" mark | Final review screen | Unrelated photos grouped; heavy tracking; weekly pricing |
| Clever Cleaner | Similar, large videos, screenshots, Live Photos | Groups, plus swipe by month | Preview with count and size, per-item restore | Free tier reduced |
| Swipewipe, Slidebox, GetSorted | Nothing; manual swipe | Month by month | Review list or in-app trash | Tedious; price |
| Google Photos | Large, blurry, screenshots | Category grids | Only removes backed-up items | Cloud based |
| Apple Photos | Exact duplicates; utility collections | Merge | Recently Deleted | No similar-shot grouping |

Sources: [TechCrunch on CleanMyPhone](https://techcrunch.com/2024/03/05/macpaws-new-app-helps-you-remove-redundant-photos-from-your-iphone), [teardown of Cleanup's tracking](https://connortumbleson.com/2025/01/13/predatory-ios-cleanup-applications/), [Clever Cleaner review](https://www.insanelymac.com/blog/clever-cleaner-review/), [Swipewipe review](https://www.insanelymac.com/blog/swipewipe-photo-cleaner-review/).

**How they work underneath**
- **V** The common base is Apple's image feature print with a distance threshold.
- **V** Apple's burst-keeper patent is the best public recipe: for portraits score each face on eyes, smile and sharpness; for action keep the sharpest frame per stage. [US10523894](https://patents.google.com/patent/US10523894)
- **V** MacPaw says only that favorites are never auto-selected and that edits and faces are considered.

**Open-source work worth borrowing**
- **V** Ente: similar-image cleanup in three tiers (Close, Similar, Related), with on-phone indexing gated on heat and battery. [Ente blog](https://ente.com/blog/vector-db/)
- **V** Immich: when duplicates are merged, the keeper inherits albums, favorite and description. [Immich docs](https://docs.immich.app/features/duplicates-utility)
- **V** czkawka and imagededup: perceptual hashing practice. [imagededup](https://github.com/idealo/imagededup)
- **V** digiKam: quality sorter for blur, noise and exposure. [digiKam docs](https://docs.digikam.org/en/maintenance_tools/maintenance_quality.html)

**Gaps none of them fill**
- Semantic junk clusters with a cleanup flow (receipts, whiteboards, parking spots, forwarded memes).
- Grouping that combines time, place and content.
- Plain-language rules.
- Explanations for a suggestion or a keeper choice.
- Understanding of video content; videos are handled by size alone.
- Carrying albums and favorites across when merging.

## 5. Clustering and keeper choice

- **V** Meaning-level embeddings over-merge for duplicate finding; a study of ImageNet's flaws rejected CLIP for this and used DINOv2. [Paper](https://arxiv.org/pdf/2412.00076)
- **V** SSCD, a copy-detection model, reaches 90% precision at cosine 0.75 on its benchmark. [SSCD](https://github.com/facebookresearch/sscd-copy-detection)
- **V** PDQ hash reference threshold: 31 of 256 bits.
- **O** DINOv2 thresholds around 0.90 to 0.95 appear in published pipelines; no authoritative value. Calibrate on the golden set.
- **V** Event segmentation by adaptive time gaps comes from Microsoft's PhotoTOC work. [Paper](https://microsoft.com/en-us/research/wp-content/uploads/2002/02/tr-2002-17.pdf)
- **V** Space-and-time clustering keeps separate thresholds for each rather than one fused metric. [ST-DBSCAN](https://arxiv.org/pdf/1711.04710)
- **V** Apple's own people clustering uses a cautious first pass followed by merging. [Apple ML research](https://machinelearning.apple.com/research/recognizing-people-photos)
- **V** Density clustering on raw 768-dimension vectors labels many points as noise; reduce dimensions first or use graph methods. [UMAP docs](https://umap-learn.readthedocs.io/en/latest/clustering.html)
- **V** Automatic keeper choice reaches about 73 to 75% agreement with people on the Adobe and Princeton triage set, below human consistency; faces dominate when present. [Paper](https://pixl.cs.princeton.edu/pubs/Chang_2016_ATF/chang2016-triage-preprint.pdf)
- **V** Small vision-language models used as judges favour the first image; one study saw 49% first-position picks against 28% by chance. Hence the order-swapped check. [Paper](https://arxiv.org/pdf/2610.01243)

## 6. Video

### Nominal recording sizes per minute
Apple shows these in the Camera settings screen; relayed by [third-party summaries](https://videoproc.com/iphone-video-processing/iphone-video-size-per-minute.htm).

| Mode | HEVC | H.264 |
|---|---|---|
| 720p30 | 40 MB | 60 MB |
| 1080p30 | 60 MB | 130 MB |
| 1080p60 | 90 MB | 175 MB |
| 4K24 | 135 MB | 270 MB |
| 4K30 | 170 MB | 350 MB |
| 4K60 | 400 MB | n/a |
| ProRes 4K | about 6 GB | |

HDR adds roughly 10%.

### Findings
- **E** Savings going to 1080p30 HEVC at about 5 Mbps: 4K60 about 90%, 4K30 HEVC about 76%, 1080p30 HEVC about 33%. An 80% saving is realistic only for 4K, ProRes and H.264 4K sources.
- **V** AV1: hardware decode on A17 Pro and later; no Apple hardware encoder. Not worth using. [Bitmovin](https://bitmovin.com/blog/apple-av1-support/)
- **V** Apple's export presets for HEVC keep the HDR format including Dolby Vision; they offer no bitrate control. [WWDC 2020](https://developer.apple.com/videos/play/wwdc2020/10010)
- **V** ffmpeg does not write location where Apple reads it; the ticket has been open since 2014. [ffmpeg ticket 4209](https://fftrac-bg.ffmpeg.org/ticket/4209)
- **V** ffmpeg re-encodes lose Dolby Vision metadata without extra tooling; ffmpeg cannot encode spatial video and mishandles slow-motion timing.
- **V** Winning entries in Meta's video similarity challenge all used sampled frames, at up to one per second. [Write-up](https://blog.drivendata.org/blog/meta-vsc-winners)
- **V** One VMAF step of about 6 points is roughly a just-noticeable difference. [Streaming Learning Center](https://streaminglearningcenter.com/blogs/finding-the-just-noticeable-difference-with-netflix-vmaf.html)
- **V** This Mac's ffmpeg 8.1 has `hevc_videotoolbox`, `libx265` and the VMAF filter (checked locally).
- **V** ffmpeg licensing matters only if it is shipped inside an app. Used on the Mac for personal use, there is no obligation. The phone agent uses no ffmpeg.

## 7. Checked on this Mac

| Item | Result |
|---|---|
| Hardware | M5 Pro, 48 GB memory, 329 GB free disk |
| Software | macOS 26.6, Xcode 27.2, ffmpeg 8.1.2, Ollama with `inkling-2-mini` |
| Model weights | EmbeddingGemma 2, DINOv2 base, SigLIP 2, Qwen3-VL-Embedding 2B, Inkling 2 Mini (MLX 4-bit), Qwen3.8 27B |
| Python environment | `~/Documents/embedding-lab` has PyTorch 2.15, sentence-transformers 6.3, MLX, mlx-vlm, imagehash, OpenCV, scikit-learn, UMAP. Missing: HEIC reader (`pillow-heif`), graph clustering libraries |
| Mac Photos library | Effectively empty (2 items), consistent with iCloud Photos being off |
| Test material | 91 videos already in `~/Pictures`, 21.7 GB in total, 94 to 764 MB each |
| Earlier notes | Obsidian note "Embedding editor and photo clustering ideas" and the chat "Local open source model setup" proposed the same split of work between models; this plan keeps it |

## 8. Still unverified

1. Whether space is freed before Recently Deleted is emptied (spike S7).
2. Whether files read over USB match the phone's asset records one-to-one, including edited photos and Live Photos (spike S3).
3. Whether delete over the camera protocol works on iOS 27 with iCloud Photos off (spike S8).
4. Inkling's real speed per image and its structured-output reliability (spike S5).
5. EmbeddingGemma 2 throughput on this Mac (spike S4).
6. Whether HDR and Dolby Vision survive Apple's encoder at a custom bitrate (spike S6).
7. Whether the original-filename field is still available to apps on iOS 27; the release notes mention a deprecation I did not read in full.
8. The phone's iOS version. The plan assumes iOS 26 or later.
9. Reddit and forum complaints about cleaner apps did not surface in search; complaint data is from App Store reviews and review sites.
