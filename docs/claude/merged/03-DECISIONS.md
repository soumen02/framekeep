# Decisions for you

Written 2 December 2026. These are the choices in the merged plan that depend on what you want, not on what can be measured. Each has the options, what each costs, and a recommendation. The merged plan currently assumes the recommended option everywhere, so you only need to act on the ones you disagree with.

## At a glance

| # | Decision | Recommended | Needed by |
|---|---|---|---|
| D0 | How the two agents' work becomes one plan | You pick one merge as the base; work is then split by folder | Before any code |
| D1 | What "full phone" should be solved by | Prune and shrink, with the Mac vault as the safety copy | Before M1 |
| D2 | Phone agent, or turn iCloud Photos on and work only on the Mac | Phone agent | Before M0 |
| D3 | What may be ticked for removal before you look | Exact copies only | Before M2 |
| D4 | Shrinking a video: one approval or two | Two | Before M4 |
| D5 | Where the first real library writes are tested | Separate macOS user account, then "selected photos" on your phone | Before M4 |
| D6 | Private tool or public portfolio project | Private now, kept publishable | Before the first commit |
| D7 | Review UI technology, and whether the phone ever gets review screens | Local web app; phone review later if wanted | Before M1 |
| D8 | What the vault is, how long it keeps things, and the second backup | Safety copy, 90 days after removal, second backup before the first removal | Before M5 |
| D9 | Whether Inkling runs in overnight batches | Yes, for cluster names only, if it earns its place | Before M2 |
| D10 | Video conversion defaults | 1080p for old 4K footage; standard-range video only at first | Before M6 |
| D11 | Paid developer account | Not yet | Any time |
| D12 | How much labelling you will do | About 1,500 photos, two to three hours | Before M2 |

---

## D0. How the two agents' work becomes one plan

You gave Codex the same merge request, so there will be two merged plans. They need to become one before building starts, or the two agents will build different things in the same repository.

| Option | For | Against |
|---|---|---|
| **A. You pick one merge as the base** and tell the other agent to list only its remaining objections | One document, one owner; objections stay visible | You read both |
| B. One agent merges the two merges | Less reading for you | The merging agent's preferences win quietly; could go round in circles |
| C. Keep both plans and split the build by component | Uses both agents | Two designs for one system; the join between them is where bugs live |

**Recommended: A.** Then split the build by folder so the agents never edit the same files. A natural split is by language: one agent owns the Python brain and review UI, the other owns the Swift phone agent and Mac helper tools, with the message format between them written down first and changed only by agreement.

Until you decide, I write only inside `docs/claude/` and commit nothing.

---

## D1. What should "full phone" be solved by?

Codex raised this, and it is worth settling first because one answer needs no app at all.

| Option | What it means | For | Against |
|---|---|---|---|
| A. Keep everything, just get it off the phone | Turn on iCloud Photos with Optimize iPhone Storage | Built in, no work, nothing is lost | Monthly fee for as long as you keep the library; the library keeps growing; no cleanup and no project |
| B. Keep everything, archive on the Mac | Copy all to the Mac, then remove old or large items from the phone | No subscription; simple | The Mac becomes the only home for those items, so it needs a real backup; no cleanup |
| **C. Prune and shrink** | Remove what you do not want, convert oversized videos, keep the rest on the phone | Smaller library everywhere; this is the project you described | Review time; conversion loses some quality |
| D. C plus B | Prune and shrink, and also move rarely viewed items to the Mac | Most space freed | Two kinds of "not on the phone" to keep track of |

**Recommended: C**, with the vault as a safety copy (see D8). D is easy to add later, because the vault already holds everything.

---

## D2. Phone agent, or iCloud Photos and a Mac-only app?

The biggest fork in the architecture. Codex kept the iCloud route open; I set it aside because iCloud Photos is off. It deserves a conscious choice because it removes an entire component.

| | **Phone agent (current plan)** | iCloud Photos route |
|---|---|---|
| How changes reach the phone | A small app on the phone applies them | The Mac changes its own synced library and iCloud carries the change to the phone |
| Phone app needed | Yes | No |
| Weekly re-install with a free Apple ID | Yes | No |
| Confirmation | A tap on the phone per batch | On the Mac (behaviour not yet verified) |
| Cost | None | iCloud storage at least the size of your library, monthly |
| Getting started | Copy over USB | The full phone must first upload everything, which can take days |
| A wrong removal | Affects the phone; the Mac vault has the original | Affects every device signed in; Recently Deleted still applies, except that an account over its storage limit loses items immediately |
| Extra information | None | The Mac can read Apple's own labels, quality scores and people groups |
| Works offline | Yes | Needs sync to finish before and after each change |
| Engineering | Two programs and a message format | One program |

**Recommended: the phone agent.** It matches what you said (photos live on the phone, no subscription, local only) and keeps mistakes contained to one device. Choose the iCloud route if you would rather pay for storage than maintain a phone app. The analysis, lenses, review UI and tests are the same either way; only the last step differs, and M1 and M2 do not depend on this choice.

---

## D3. What may be ticked for removal before you look?

The sharpest disagreement between the two plans, and the main complaint about existing apps.

| Option | For | Against |
|---|---|---|
| A. Nothing. You tick every item yourself (Codex) | Nothing is ever removed by default | Slow on a library with thousands of duplicates; tempting to "select all" out of fatigue, which is worse |
| **B. Exact copies only** | Every byte matches, so nothing is lost whichever copy goes; removes the dullest work | Does not help with bursts |
| C. Exact copies, plus the strictest tier of similar shots once it passes a measured accuracy gate (Claude) | Fastest review | A wrong "best shot" is a real loss, and automatic keeper choice agrees with people only about three times in four |

**Recommended: B to start.** Move a lens to C only after you have used it on real batches and its measured error rate on your own library is below 1 in 300. Under every option, favorites, edited items, anything in your albums and anything you protect are never ticked.

For exact copies there is one more choice: use Apple's own Duplicates merge in the Photos app where it has found the same pair. Apple's merge keeps captions, albums and the best version, which delete-one-keep-one does not. Apps cannot read Apple's duplicate list, so the app can only remind you to check the Duplicates album in Photos and merge there first.

---

## D4. Shrinking a video: one approval or two?

| Option | How it goes | For | Against |
|---|---|---|---|
| **A. Two approvals** (Codex) | You approve saving the smaller copy. Later, after it has been verified on the phone, you separately approve removing the original. | You see the real result in Photos before the original goes | Twice the confirmations; until the second step the phone holds both, which a full phone may not have room for |
| B. One approval (Claude's first plan) | You approve "replace". The original is removed automatically once checks pass. | Less effort | You never see the copy on the phone before the original leaves |
| C. Two approvals, with the second prepared for you | After verification, a removal row appears in the tray, unticked | Middle ground | Still two taps on the phone |

**Recommended: A for the pilot, C once you trust the checks.** Either way the original stays in the Mac vault.

---

## D5. Where are the first real library writes tested?

Codex was right that a test album inside your real library isolates nothing, since only the code being tested would respect it.

| Option | Isolation | For | Against |
|---|---|---|---|
| A. A spare iPhone or iPad | Complete | The real thing, with nothing of yours on it | Needs a spare device; it counts toward the free account's three devices |
| **B. A separate macOS user account with its own Photos library, iCloud off** | Complete | Free, available today, real PhotoKit | Tests the shared PhotoKit code on the Mac, not the iPhone app itself; dialogs may differ |
| **C. Your phone, with the agent given "selected photos" access to throwaway shots only** | Enforced by iOS: the app cannot see anything else | Real device, real behaviour, no risk to other items | Depends on spike SP9 showing that removal works under that access |
| D. The Simulator only | Complete | No setup | Not real hardware, and some behaviour differs |

**Recommended: B, then C,** with D throughout for automated tests. Use A as well if you have a spare device; please tell me if you do.

---

## D6. Private tool or public portfolio project?

Codex's research found your earlier chat describing this as a possible public portfolio project. The answer changes a few things from the first commit.

| | **Private now, publishable later** | Public from the start | Private only |
|---|---|---|---|
| Repository | Vault, database, thumbnails and labels kept outside it from day one | Same, plus a synthetic demo library and published benchmark results | No constraints |
| Phone app | Public APIs only, so the App Store stays possible | Same, plus review-guideline care | Could use shortcuts |
| ffmpeg | Fine on the Mac | Licence terms apply if it is ever bundled | Fine |
| Extra work | Small | Meaningful: demo data, documentation, screenshots without personal photos | None |

**Recommended: private now, publishable later.** The discipline costs little and keeps the door open.

---

## D7. Review UI technology, and review on the phone

**Part 1: what the Mac review screens are built with.**

| Option | For | Against |
|---|---|---|
| **A. Local web app served by the brain** | Fastest to build and change; good at large grids and video playback; lives next to the Python models | Feels like a web page; no system integration |
| B. Native Mac app in SwiftUI | Feels right on a Mac; could share code with the phone agent | Slower to build; needs a bridge to the Python models |
| C. Web app now, native later | Learn what the screens should be before investing | Some rework |

**Recommended: A, which becomes C if the project lasts.**

**Part 2: does the phone ever get review screens?** Codex's plan leans toward a phone app that can eventually stand alone. Your answer was "Mac first, phone later".

| Option | For | Against |
|---|---|---|
| **A. Agent only, for now** | Smallest phone app; everything interesting stays on the Mac | Review needs the Mac |
| B. Add a swipe-review screen to the agent later, fed by the Mac's groups | Review on the sofa | More phone work; the weekly re-install matters more |
| C. Standalone phone app with on-phone models | No Mac needed | Gives up Inkling; a different project |

**Recommended: A, designed so B is possible.** C is out of scope unless you say otherwise.

---

## D8. What is the vault, and how long does it keep things?

| Question | Options | Recommended |
|---|---|---|
| Role | **Safety copy** (kept for a while after removal) or **archive** (the permanent home for things removed from the phone) | Safety copy. An archive is a larger promise: it needs its own backup forever. |
| Retention after removal | 30 days, **90 days**, a year, forever | 90 days, three times the phone's own window |
| Originals of converted videos | Same as above, or **kept until you purge them** | Until you purge them. Quality regret can come much later. |
| Second backup | None, or **an external drive copy before the first real removal** | External drive. One disk is not a backup, and the vault will be the only copy of some originals. |
| Where | Internal disk (329 GB free today) or external | Internal to start; depends on your library's size |

The vault is as sensitive as your photo library. Keep it on an encrypted disk.

---

## D9. Does Inkling run in overnight batches?

| Option | For | Against |
|---|---|---|
| A. On demand only (Codex) | No long runs; simplest | Clusters have generic names until you ask |
| **B. Batch for cluster names only** | The Kinds view reads well the next morning; a few hundred calls | A few hours of compute, heat and fan |
| C. Batch for names and keeper tie-breaks (Claude's first plan) | Better suggestions waiting for you | Thousands of calls; a small model's judgement on your photos |

**Recommended: B, and only if measurement shows its names beat the plain fallback.** Tie-breaks move to on demand.

---

## D10. Video conversion defaults

| Question | Options | Recommended |
|---|---|---|
| Target size | Keep resolution at a lower bitrate; **1080p**; ask each time | 1080p for 4K footage older than a year; keep resolution for anything you mark important; always shown as a preview first |
| Format | **HEVC**, or H.264 for older players | HEVC. Everything you own plays it. |
| HDR and Dolby Vision | Convert to standard range; **leave alone until preservation is proven**; convert and accept the loss | Leave alone. Much of what an iPhone 15 Pro records is HDR by default, so this exclusion may cover a large share of your videos. If the M1 report shows that, preserving HDR becomes the first video task instead of the last. |
| ProRes | **Offer one at a time**; exclude | Offer one at a time. The biggest savings are here, but anyone who shot ProRes may have wanted it. |
| 1080p30 HEVC | Leave alone; convert anyway | Leave alone. About a third saved for a visible loss. |

Decide after the M1 report shows what your videos actually are.

---

## D11. Paid developer account

| | Free Apple ID | Paid, 99 USD a year |
|---|---|---|
| Phone app lifetime | 7 days, then re-install from Xcode | A year |
| Devices | 3 | Many |
| TestFlight | No | Yes |

**Recommended: start free.** The agent is designed to survive re-installs. Pay if the weekly step becomes a nuisance, or if D6 moves toward public release.

---

## D12. How much labelling will you do?

Accuracy claims are only as good as the labelled sample behind them.

| Option | Effort | What it supports |
|---|---|---|
| A. Fixture library only (Codex's 240 photos and 50 videos) | An hour to check the labels | Proves the methods work on known cases; says little about your library |
| **B. About 1,500 of your photos and 100 videos** | Two to three hours, once, inside the review UI | Error rates you can trust for D3 |
| C. Label as you go | None up front | Slower to reach trustworthy numbers; your decisions during real review become the labels |

**Recommended: A in M0, B in M2.** C happens anyway and keeps the numbers current.

---

## How this sheet lines up with Codex's

Codex finished its own merge while I was writing this one, in `docs/codex-synthesis/` (read at 12:32 on 2 December; it may have changed since). Its decision sheet is `OWNER_DECISIONS.md`. The two merges now agree on most of the design. This table shows where the two decision sheets overlap, so you can answer each question once.

| Topic | Here | Codex's sheet | Do the recommendations agree? |
|---|---|---|---|
| Review UI technology | D7 | 2 | Yes: browser first. Codex adds a useful trigger for going native: the browser losing HDR fidelity or making synchronized scrubbing awkward. |
| What may be pre-ticked | D3 | 3 | **No.** Codex: highlight a keeper, tick nothing, and simulate pre-ticking against 300 of your judgements before enabling it. Mine: tick exact copies from the start. |
| Video quality and size | D10 | 4 | **Partly.** Codex keeps the source frame rate and lets a blind test of 10 clip pairs decide. My Compact preset capped at 30 frames per second, which can visibly change sports and panning shots. Codex's caution is better; treat the cap as an option the blind test must earn. |
| What is always protected | Fixed list in the merged plan | 5 | Nearly. Codex makes items in your albums inspectable on request instead of hidden from suggestions, which avoids hiding a large share of the library. Adopt that. |
| How much the vault holds | D8 | 6 | **No.** Codex: copy selected date ranges plus every original approved for removal. Mine: copy everything first. A full copy makes analysis simpler and is a complete backup, but may not fit on the Mac with a second copy. Decide once the library's size is known. |
| Retention and second copy | D8 | 7 | Yes: two copies before the first real removal, video originals kept until you release them, 90 days otherwise. |
| The removal pilot | Gates in the merged test plan | 8 | Nearly. Codex starts with 5 to 10 items you pick yourself; I capped at 50. Start with Codex's number. |
| Paid developer account | D11 | Closing note | Yes: start free. |

**Raised only by Codex**
- **What the first session should focus on (its decision 1).** Videos first gives the fastest relief for a full phone; bursts and trips first tests the clustering idea sooner. Codex recommends videos first with one burst comparison and one draft trip album. I agree, and M1 in the merged plan already orders the work that way.

**Raised only here**
- D0, how the two merges become one plan.
- D1, whether an app is the right answer to a full phone at all.
- D2, phone agent or the iCloud route.
- D4, one approval or two for shrinking a video. Codex's merge fixes this at two.
- D5, where the first real writes are tested.
- D6, private or public.
- D9, Inkling in batches.
- D12, how much labelling.

## Facts I need from you

Not decisions, just things neither plan could know.

1. The phone's iOS version.
2. Its capacity, free space, and roughly how many photos and videos it holds (Settings, General, iPhone Storage, Photos).
3. Whether you use Shared Library or shared albums.
4. Whether you have a spare iPhone or iPad (for D5).
5. Whether you have an external drive for the second backup (for D8).
6. Whether your camera is set to record HDR video, and whether you ever shot ProRes (for D10).

## Questions that measurement will answer

Listed so you know they are open, but they are settled by the spikes, not by you.

- Whether the phone can hash originals fast enough for the binding in section 4 of the merged plan (SP3).
- Whether space is freed before Recently Deleted is emptied (SP7).
- Whether removal works under "selected photos" access (SP9).
- How fast the models are on this Mac, and whether each one earns its place (SP4, SP5, test A6).
- Whether HDR survives Apple's encoder at a chosen bitrate (SP6).
- What your videos really are, and so what conversion can save (the M1 report).
