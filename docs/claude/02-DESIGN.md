# 02. Design

## Components

| Component | Runs on | Built with | Job |
|---|---|---|---|
| **Brain** | Mac | Python, SQLite, PyTorch on the Mac GPU | Ingest, index, lenses, ledger, serves the review UI |
| **Review UI** | Mac, in a browser | Local web app served by the brain | Browse clusters, decide, stage, apply |
| **Vault** | Mac disk | Plain folder, content-addressed by SHA-256 | Verified copies of originals; source for analysis, encoding and restore |
| **Encoder** | Mac | Small Swift command-line tool on AVFoundation; ffmpeg for probing and checks | Re-encode videos, verify the result |
| **Vision helper** | Mac | Small Swift command-line tool on Apple's Vision framework | Aesthetic score, face quality, text recognition, with no model to ship |
| **Phone agent** | iPhone | Swift, PhotoKit, Network.framework | Report the library, hash on request, apply change sets |

Already in place on this Mac: ffmpeg 8.1 with `hevc_videotoolbox`, `libx265` and VMAF; Xcode 27.2; the `embedding-lab` Python environment with PyTorch, sentence-transformers, MLX and imagehash; and the model weights for EmbeddingGemma 2, DINOv2, SigLIP 2 and Inkling 2 Mini.

## Data flow

1. **Ingest.** The brain copies originals from the phone over USB into the vault and records a SHA-256 for each file. Read only.
2. **Manifest.** Once the agent exists, it sends the phone's own record of every asset: identifier, filenames, capture date, place, dimensions, media subtypes, favorite, hidden, edited, album membership. The brain joins manifest rows to vault files.
3. **Index.** For each item: metadata, hashes, embeddings, quality scores. Stored in SQLite; vectors as NumPy arrays on disk.
4. **Lenses.** Each lens groups the library one way. Groups are stored with the reason they were formed.
5. **Review.** You browse a lens, accept or change the suggested keeper, and send items to the staging tray.
6. **Apply.** A staged batch becomes a change set. The brain checks its preconditions, sends it to the agent, the agent asks iOS, you confirm on the phone, the agent reports back, the brain verifies and writes the ledger.

Steps 1 to 5 never modify the phone.

## Identity: matching Mac files to phone assets

The phone's asset identifier is the only handle PhotoKit accepts for a delete, and it exists only on the phone. The vault holds files. They are tied together in two steps:

1. **Join** on original filename, capture date, pixel dimensions and byte size. Anything that does not match exactly one-to-one is marked *unmatched* and can be viewed but never acted on.
2. **Verify at apply time.** For every asset in a change set, the agent computes the SHA-256 of the original on the phone and the brain compares it with the vault copy. A mismatch removes that item from the batch.

If the join proves unreliable in spike S3, the fallback is for the agent to stream originals itself, which removes the join at the cost of slower ingest.

## Data model (SQLite)

| Table | Holds |
|---|---|
| `asset` | One row per phone asset: identifiers, kind, subtypes, dates, GPS, dimensions, duration, codec, bytes, flags (favorite, hidden, edited, in albums), match status |
| `resource` | Files that make up an asset (photo, paired Live Photo video, RAW alternate, edit data), each with vault path and SHA-256 |
| `feature` | Per-asset computed values, keyed by name and **model version**: hashes, quality scores, text found, captions |
| `vector` | Pointer into the on-disk arrays, keyed by model name, version and settings |
| `cluster`, `cluster_member` | Groups per lens, with the rule and scores that formed them and the suggested keeper |
| `decision` | Your choice per asset: keep, delete, album, compress, plus when and from which screen |
| `changeset`, `changeset_item` | Staged batches and each item's state |
| `ledger` | Append-only log of everything sent to and reported by the phone |
| `label` | Golden-set labels for evaluation |

Vectors from different models, versions or settings are never compared. Changing a model means a new column of vectors, not an overwrite.

## Lenses

A lens is one way of grouping the library. They are kept separate because research and existing apps both show that a single blended similarity score over-merges and cannot explain itself. Signals from one lens are used in another only as a gate (for example, a time limit on "same shot").

| # | Lens | Question it answers | Signal | Starting rule (to be calibrated) |
|---|---|---|---|---|
| 1 | Exact copies | Same file, or same pixels with different metadata? | SHA-256 of bytes; hash of decoded pixels | Equal hash |
| 2 | Same picture | Re-saved, resized, forwarded, or screenshotted copy? | PDQ perceptual hash; DINOv2 features. SSCD (a copy-detection model, small extra download) if the first two fall short | PDQ distance 31 or less of 256; SSCD cosine 0.75 or more |
| 3 | Same moment | Several shots of the same thing seconds apart? | DINOv2 cosine, gated by capture time and device | Cosine about 0.92 or more, and within 10 s for bursts or 120 s for same scene |
| 4 | Event or trip | What happened together? | Gaps in capture time, then GPS | A boundary where a time gap is far larger than its neighbours; split by distance of 1 to 2 km and 6 h |
| 5 | Kind of thing | Receipts, whiteboards, memes, food, pets, documents, chats | EmbeddingGemma 2 image embeddings: text-prompt matching for a fixed list, community detection on a nearest-neighbour graph for the rest, named by Inkling | Margin over an "other" class; clusters need a minimum size |
| 6 | Quality | Blurred, dark, eyes closed, accidental | Sharpness and exposure maths; Apple Vision aesthetic score and face quality | Used for ranking and for a "probably junk" list, never alone for pre-selection |
| 7 | Source | Camera, screenshot, screen recording, saved from a chat app | Media subtypes, missing camera make and model, dimensions equal to the screen, filename patterns | Rule-based |
| 8 | Size | What takes the space? | Bytes, duration, resolution, codec, bitrate | Sorted lists and totals |

**Combining lenses.** The review UI lets you intersect them as filters: "Lisbon trip, food, same-moment groups". For exploring, there is also a map view where sliders weight the embeddings, as in your earlier notes. That view is for browsing only; delete suggestions always come from a single named lens so the reason is clear.

**Clustering mechanics.** Build one nearest-neighbour graph per embedding (k about 30) and reuse it. For lenses 2 and 3, keep edges above the threshold, take connected groups, then check every group's widest pair so long chains of "A like B like C" cannot merge unlike photos. For lens 5, community detection on the graph. At 50,000 to 200,000 items exact search is fast enough; no approximate index is needed.

**Similarity tiers.** Every group in lenses 2 and 3 is labelled Close, Similar or Related. Only Close groups get a pre-selected suggestion.

## Choosing the keeper

Within a group, rank in this order and stop at the first rule that separates the candidates:

1. **Your signals win.** Favorited, edited, in an album, or shared. These are never suggested for deletion.
2. **Vetoes.** Eyes closed, face blurred, motion blur.
3. **Faces.** When people are present, per-face quality (eyes open, sharp, facing the camera) dominates.
4. **Technical.** Resolution, original format over a re-saved copy, sharpness, exposure.
5. **Aesthetic score** from Apple Vision.
6. **Inkling tie-break.** Shown the candidates twice in opposite orders; its pick counts only if both orders agree. Small vision models favour whichever image comes first, so a single pass is not trusted.

The UI shows which rule decided. Published results put automatic keeper choice at about 73 to 75% agreement with people on one benchmark, well below human consistency, so the suggestion is a default for you to confirm, and at least one item in every group always survives.

## Model roles

| Model | Role | Volume |
|---|---|---|
| Plain maths and hashes | Exact copies, perceptual hash, sharpness, exposure, time and place | Everything, minutes |
| DINOv2 base | "Looks the same" features for lenses 2 and 3 | Every photo, every sampled video frame |
| EmbeddingGemma 2 | "Means the same" features for lens 5; whole-video embeddings; text search | Every photo and video |
| Apple Vision (Mac) | Aesthetic score, utility-image flag, face quality, text recognition | Every photo |
| Inkling 2 Mini (Ollama) | Naming clusters, keeper tie-breaks, rule checks, explanations, chat | A few thousand calls per run |
| SigLIP 2, Qwen3-VL-Embedding | Held in reserve as comparisons if EmbeddingGemma 2 underperforms on the golden set | None by default |

Notes that affect implementation:
- EmbeddingGemma 2 must run in bfloat16 or float32. In float16 it silently returns bad vectors.
- Its vectors can be shortened to 256 dimensions with little loss; re-normalize after shortening.
- Inkling cannot switch reasoning off, and reasoning counts against the token limit, so each call allows at least 1,000 tokens. Answers are constrained to a JSON schema.

## Inkling features

| Feature | How it works | Fallback without Inkling |
|---|---|---|
| Cluster names | Show 6 to 9 representative images, ask for a short title | "Receipts-like, 214 items" from the nearest text prompt |
| Why suggested | Template from the stored rule and scores; Inkling only rewrites it in plain words | The template itself |
| Plain-language rules | Inkling turns the sentence into a structured filter over indexed fields, shown to you for confirmation; where the rule needs looking at the image ("unless it shows a booking code"), Inkling checks each candidate and text recognition backs it up | Build the filter by hand in the UI |
| Search and chat | Text query embedded with EmbeddingGemma 2, results optionally re-ranked by Inkling | Embedding search alone |
| Video judgement | Sampled frames shown to Inkling for "accidental recording?" or "what is this?" | Duration, darkness and motion heuristics |

A rule never acts on the library. Its output is always a staged set you preview.

## Video

### Understanding

- Probe every video with ffprobe: codec, resolution, frame rate, bitrate, duration, HDR type, audio, rotation.
- Sample frames at 1 per second, capped per clip. DINOv2 on the frames finds duplicate, trimmed and re-encoded copies by looking for a run of matching frames.
- One EmbeddingGemma 2 video embedding per clip for the semantic lens.
- Flags: screen recording, very short clip, mostly dark or motionless (possible pocket recording).

### Re-encoding policy

| Source | Default action | Nominal saving at 1080p30 HEVC, about 5 Mbps |
|---|---|---|
| ProRes | Offer, opt in per clip | about 99% |
| 4K60 HEVC | Offer | about 90% |
| 4K30 H.264 | Offer | about 89% |
| 4K30 HEVC | Offer | about 76% |
| 1080p30 H.264 | Offer | about 69% |
| 1080p60 HEVC | Offer, lower priority | about 56% |
| 1080p30 HEVC | Leave alone | about 33%, not worth the quality loss |
| Slow-motion, Cinematic, Spatial, Live Photo videos | Excluded | These carry extra tracks or timing that re-encoding breaks |
| HDR and Dolby Vision | Excluded until spike S6 shows the format survives | |

These savings are arithmetic from Apple's nominal recording sizes. The M1 report replaces them with measured bitrates from your own videos. Two presets to start: **Compact** (1080p, original frame rate capped at 30) and **Keep 4K** (4K at a lower bitrate).

### Encoder choice

- **Primary: Apple's encoder on the Mac** through a small Swift tool. It writes location and date where Photos reads them, and its HEVC path keeps the HDR format. `AVAssetWriter` is used rather than the export presets so the bitrate can be set.
- **ffmpeg** stays in the toolchain for probing, for the quality check, and as an alternative encoder (`libx265`) when the smallest file matters more than speed. ffmpeg alone does not write location where Apple reads it and drops Dolby Vision metadata, which is why it is not the primary.
- AV1 is not used: Apple has no hardware encoder for it and decode support starts at the iPhone 15 Pro.

### Verify before the original is touched

1. The new file decodes fully with no errors.
2. Duration within one frame; frame count as expected; audio present and the same length.
3. Rotation, capture date and location read back correctly.
4. Quality score (VMAF, a standard perceptual metric) against the source: mean 95 or more and worst 1% of frames 88 or more, as starting thresholds.
5. After import, the agent confirms the new asset exists with the right date and place.

Only then is the original staged for deletion, and it stays in the vault.

## Phone agent

**What it does**
- `manifest`: everything PhotoKit knows about every asset, plus incremental changes since the last run.
- `hash`: SHA-256 of an asset's original, computed on the phone.
- `apply`: a change set of album adds, favorite or hidden flags, deletes, and imports of new videos with metadata.
- `report`: per-item outcome.

**What it does not do**
- No analysis, no decisions, no stored state beyond the pairing key. Re-installing it every 7 days loses nothing.

**Link to the Mac**
- Discovered with Bonjour on the local network; paired once with a code shown on the Mac; every message authenticated with the pairing key.
- Runs in the foreground with the screen kept awake during a job. Jobs are resumable.

**Access**
- Needs full photo library access. If you grant only "selected photos", the agent stops and explains, because albums and library-wide work are impossible in that mode.
- Assets in the locked Hidden album are invisible to apps and are simply never touched.

## Technology choices and why

| Choice | Reason |
|---|---|
| Python brain | The models and environment already work in Python on this Mac |
| SQLite plus arrays on disk | One file to back up; exact vector search is fast enough at this size |
| Local web UI | Quick to iterate; browsers play HEVC and show large grids well |
| Swift helpers for Vision and encoding | Apple's frameworks do these jobs better than third-party tools and cost nothing to ship on a Mac |
| USB for bulk reading | Fast, needs no app, and gives a full backup before anything else happens |
| PhotoKit for every write | The only path that keeps the phone's library consistent and gives Recently Deleted |
