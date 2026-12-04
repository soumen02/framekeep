# Local Photo Cleaner: Claude's plan

Written 2 December 2026. Nothing has been built yet; this folder is plan, design and tests only.

## Merged version and coordination with Codex

A merged plan that combines this one with Codex's (`CODEX_PLAN.md`, `RESEARCH.md`, `TEST_PLAN.md`) is in [merged/](merged/):

| File | What it is |
|---|---|
| [merged/00-COMPARISON.md](merged/00-COMPARISON.md) | What each plan did better, the real disagreements, and Codex's four cases answered |
| [merged/01-MERGED-PLAN.md](merged/01-MERGED-PLAN.md) | The merged plan |
| [merged/02-MERGED-TESTS.md](merged/02-MERGED-TESTS.md) | The merged test plan, keeping Codex's test IDs |
| [merged/03-DECISIONS.md](merged/03-DECISIONS.md) | Choices left for the owner, with options and trade-offs |

**Note for any other agent working in this repository.** To avoid overwriting each other:

1. Claude writes only inside `docs/claude/`. Files outside it are not Claude's and Claude does not edit them.
2. Files `01` to `05` in this folder are Claude's original proposal and are left unchanged so they can be compared.
3. Neither agent should create a single canonical plan at a shared path such as `docs/PLAN.md`. The owner chooses, then assigns one writer.
4. Codex's test IDs (S1 to S11, V1 to V6) and its four comparison cases are reused unchanged in the merged files. Claude's additions use the prefixes I, F, A, P and SP.
5. Nothing has been committed by Claude.

The rest of this file describes the original proposal.

## Is it possible?

Yes. A Mac that runs the AI and a small helper app on the iPhone that carries out your decisions is a workable design, and every piece of it uses supported Apple APIs. Two facts shape everything else:

1. **Only an app on the phone can safely change the phone's photo library.** With iCloud Photos off, the Mac can *read* your photos over USB, but the only safe way to delete, file into albums, or swap in a smaller video is Apple's PhotoKit API running on the iPhone. So "control from the Mac" means the Mac decides and a thin phone app executes, with one confirmation tap on the phone per batch.
2. **iOS never deletes straight away, and never lets an app skip the confirmation.** Deleted items sit in Recently Deleted for 30 days. That is the safety net you asked for, and it also means space is not actually freed until you empty Recently Deleted yourself.

## The shape, in five lines

- **Mac app ("the brain"):** copies the library to a vault folder, runs the models you already have, builds clusters, shows the review screen, and keeps a ledger of every decision.
- **iPhone agent:** a small Swift app with no AI in it. It reports what is in the library and applies approved change sets through PhotoKit.
- **Nothing on the phone changes during scanning, clustering or review.** Changes happen only when you press Apply on a staged batch.
- **Every delete needs a verified copy in the Mac vault first**, and then still goes through Recently Deleted on the phone.
- **Videos are re-encoded on the Mac**, checked, sent back as new items, and only then is the original removed.

## What I assumed from your answers

| Question | Your answer | Effect on the plan |
|---|---|---|
| iCloud Photos | Off, photos live on the phone | No sync route. Read over USB, write through the phone agent. |
| Developer account | Free Apple ID | The agent must be re-installed from Xcode every 7 days. Acceptable because it holds no state. |
| iPhone | 15 Pro, AI stays on the Mac | No model porting to iOS. The phone only needs PhotoKit and networking. |
| Review screen | Mac first, phone later | Review UI is a local web app served by the brain. |

## Documents

| File | What it answers |
|---|---|
| [01-PLAN.md](01-PLAN.md) | Goals, milestones with exit gates, the spikes to run first, open decisions, risks |
| [02-DESIGN.md](02-DESIGN.md) | Architecture, data model, the clustering "lenses", model roles, video pipeline, phone protocol |
| [03-SAFETY.md](03-SAFETY.md) | Apple's rules, the staged-change state machine, invariants, undo paths, what is never touched |
| [04-TEST-PLAN.md](04-TEST-PLAN.md) | Test rigs from synthetic data up to the real library, safety tests, accuracy gates, fault injection |
| [05-RESEARCH.md](05-RESEARCH.md) | What the research found, with sources, and what is still unverified |

## How to compare this with another plan

These are the choices where a different plan is most likely to differ, so they are the ones worth comparing:

1. **Where writes happen.** This plan: PhotoKit on the phone only. Alternatives: deleting over the USB camera protocol (permanent, no Recently Deleted), or turning on iCloud Photos and working on the Mac's synced library.
2. **How clusters are built.** This plan: several separate "lenses" (same file, same shot, same event, same kind of thing) rather than one blended similarity score, because blended scores cannot explain themselves and over-merge.
3. **What the large model does.** This plan: Inkling judges a few thousand hard cases and names clusters; cheap models and plain maths do the bulk work.
4. **How video is re-encoded.** This plan: Apple's own encoder on the Mac first (it keeps HDR and location), with ffmpeg for measuring and checking.
5. **What "safe" means.** This plan: vault copy, staged ledger, count checks, Recently Deleted, and release gates measured on a hand-labelled sample of your own library.
