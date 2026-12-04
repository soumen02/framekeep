# Decisions for the project owner

**Companion to the [merged plan](MERGED_PLAN.md) · 2 December 2026**

Claude’s intake already establishes Mac-first review, AI on the Mac, an iPhone 15 Pro, iCloud Photos off, and a free developer account. We can design the copied-folder trial with those answers. The decisions below are open. Each recommendation is a proposed starting point you can change.

## Choices that shape the first prototype

| Decision | Options and trade-off | My recommendation | Your choice |
|---|---|---|---|
| **1. What would make the first session worthwhile?** | **Videos first** gives the fastest feedback on the full-phone problem. **Bursts and trips first** tests the distinctive clustering idea sooner. A broad dashboard provides an overview but leaves less time for a polished comparison workflow. | Videos first, with one working burst comparison and one draft trip album alongside it. Judge success by a clip you would actually shrink and a group you would actually keep. | Open |
| **2. Where should Mac review happen?** | A **local browser UI** gets the Python model experiments into your hands quickly. **Native macOS** offers deeper media playback and desktop integration with more up-front Swift work. Both keep inference local. | Try browser review first. Switch the comparison screen to a native player if the browser loses HDR fidelity, fails on your formats or makes synchronized scrubbing awkward. | Open |

## Choices to make with examples in front of you

| Decision | Options and trade-off | My recommendation | Your choice |
|---|---|---|---|
| **3. How much authority should suggestions have?** | A **keeper highlight** requires you to stage removals and makes errors easy to notice. **Opt-in preselection** of close matches reduces clicks but makes a wrong recommendation easier to approve. **End-of-session batch review** works with either. | Start with highlights and explicit staging. Simulate preselection against at least 300 owner judgments. Review its worst mistake and the minutes saved before enabling it. | Open |
| **4. What video quality is worth the space?** | **Keep source resolution and frame rate** preserves more detail and motion, usually with smaller savings. **1080p at source frame rate** keeps motion smoother. **1080p capped at 30 fps** may save more and can visibly change sports, panning or family footage. Per-clip overrides cost a little review time. | Run a blind comparison on 10 varied clip pairs on the iPhone. Start with source frame rate. Let actual savings and the clips you prefer determine whether a compact preset becomes your default. | Open |
| **5. What is always protected?** | Favorites, edits, personal albums and document-like images can be **excluded from removal suggestions**, or **included for manual inspection**. Excluding every album can hide a large share of the library. An opt-in inspection view lets you decide about those items yourself. | Make your own Protect flag absolute across groups. Exclude favorites, edits and document-like items from suggestions by default. Let you inspect album members while clearly showing their memberships. Shared or ambiguous items stay outside the first removal pilot. | Open |

## Choices required before the first personal deletion

| Decision | Options and trade-off | My recommendation | Your choice |
|---|---|---|---|
| **6. How much should the archive contain?** | **Everything accessible** gives a browsable collection after the phone is disconnected, but the archive and second copy may exceed available disk. **Only reviewed candidates** uses less disk and may require reconnecting to fetch originals. **Selected trips/date ranges** offer a bounded middle ground. | Start with selected ranges and archive every original approved for removal. Decide about a full mirror after measuring actual source bytes, free space and headroom for encoding. | Open |
| **7. Where and for how long should originals survive?** | A **single Mac volume** protects against a mistaken phone deletion but leaves one disk failure capable of losing the original. **Two independently verified copies**, preferably on separate physical devices, cost capacity and time. **Indefinite retention** preserves future options. **Timed eligibility for purge** returns Mac space and ends recovery for purged media. | Before the first personal deletion, prefer two copies and demonstrate a restore. Keep original videos until you explicitly release them. For other removals, use 90 days as a reminder to review the archive, with manual purge. Pick a disk budget and retention rule you can sustain. | Open |
| **8. What is an acceptable pilot?** | **Keep original removal disabled indefinitely** and use search, grouping, album filing with suitable permission, and smaller exports. **A small removal pilot** tests real savings but requires a deliberate source-removal decision and some loss of Photos-specific history on archive restore. | Stay in review/additive mode until you choose the recovery policy. If you want a removal pilot, choose 5–10 ordinary, independently backed-up items yourself and review every receipt before growing the batch. | Open |

Free developer provisioning is sufficient for the initial trial. Decide whether to pay for a different distribution setup only if weekly rebuild/reinstall becomes a real nuisance or you decide to distribute the app. Phone-side review and an exploratory visual map can likewise wait until you know which actions you repeat most. [Apple membership comparison](https://developer.apple.com/support/compare-memberships/)

## Where the two merges still differ

Claude starts with exact copies pre-ticked and a full-library vault. This proposal starts with empty removal selections and a bounded archive. Rows 3 and 6 cover those choices once. Identical files can still have different favorites, albums or edits. For row 7, also specify whether day 90 is a reminder or permission to purge. [Claude’s decision sheet and crosswalk](../claude/merged/03-DECISIONS.md)

Three later preferences are worth recording when they become relevant:

- **Personal labels.** Labeling as you review costs little up front but gives biased examples. A dedicated held-out sample across dates and difficult cases costs owner time and gives a fairer estimate of errors. Begin with fixtures and budget a separate personal session only if you want broader automated suggestions.
- **Inkling batches.** On-demand explanations minimize compute. Overnight cluster naming makes search and browsing more pleasant if the names are useful. Try one bounded batch and compare the names with simple labels before making it a recurring workload.
- **Private tool or portfolio release.** Private development with synthetic demo material leaves publication open. A public release adds distribution, dependency licensing, and support work. Keep the archive, index, extracted text, labels and private thumbnails outside the repository from the first build.

## Questions the prototype should answer for you

| Technical question | Experiment and decision |
|---|---|
| Does USB yield the resources we need? | Compare read-only USB copies to phone manifests and hashes for ordinary, edited, duplicate and paired assets. Use phone-assisted transfer for missing resources. Every candidate for removal needs an unambiguous identity regardless of the overall match rate. |
| Which local models earn their runtime? | Score the same held-out families with hash/Vision alone, with DINOv2, then with Gemma. Measure quality, index time, and review minutes. Test Inkling against simple explanations and manually built filters. Keep only improvements worth their cost. |
| Which encoder or quality score should we trust? | Test AVFoundation presets and bitrate-controlled output against a reference encode. Validate after reimport, measure actual savings, and compare blind owner preferences with the metric. VMAF can flag bad passages. A good average cannot approve an encode you dislike. |
| How much phone space actually comes back, and when? | Track original and derivative resource sizes, scratch high-water mark, and timestamped device readings on isolated fixtures. Optical quality, library byte reduction, and phone free space are distinct outcomes. |
| Will the design survive phone disconnects and reinstall? | Interrupt each stage, including the interval after successful import but before receipt. Confirm that the original survives, a retry never duplicates the derivative, and unresolved state returns to review. |

**Decision timing:** only rows 1–2 influence the shape of the first mock-up. Rows 3–5 benefit from real comparisons. Rows 6–8 determine whether and how the project may touch originals in a later personal pilot. No answers are assumed by writing this synthesis.
