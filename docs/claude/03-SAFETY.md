# 03. Safety model

The requirement: never lose a photo or video you wanted. This document covers what Apple enforces, what the app adds on top, and how a mistake is undone.

## What Apple enforces

| Rule | Detail | Status |
|---|---|---|
| Every delete is confirmed by the system | One dialog per batch, showing the count. An app cannot suppress it. | Verified in Apple docs |
| Deletes are soft | Items go to Recently Deleted for 30 days | Verified |
| Apps cannot see or empty Recently Deleted | Restoring and emptying are done by you in Photos | Verified (Apple engineer statement) |
| Space is not freed until Recently Deleted is emptied | | Widely reported; Apple does not state it. To confirm in spike S7 |
| No replacing a video in place | An edit keeps the original beside the new version | Verified |
| New assets can carry | Capture date, location, favorite, hidden, caption, album membership | Verified |
| New assets cannot carry | The old identifier, date added, edit history, burst grouping, people and memories links, shared-album membership | Verified by absence from the API |
| Apps cannot read Apple's own duplicate groups, people, or scores | | Verified by absence |

One exception to soft delete matters only if iCloud Photos is turned on later: when an account is over its iCloud quota, deleted items are removed immediately.

## Layers of protection

From first to last line of defence:

1. **Read-only analysis.** Scanning, clustering and review work on the Mac's copies. The phone is not modified.
2. **Staging tray.** Decisions collect in a tray that shows count and bytes. Nothing is sent to the phone until you press Apply.
3. **Vault precondition.** An item can be deleted only if its original is in the vault with a matching checksum.
4. **Identity check on the phone.** The agent hashes the asset on the phone before acting; a mismatch drops the item.
5. **Protected classes.** Listed below; never pre-selected, some never deletable.
6. **Count check.** The number staged on the Mac must equal the number in the system dialog. The agent states the expected number on screen beside the dialog.
7. **System confirmation.** Your tap on the phone.
8. **Recently Deleted.** 30 days on the phone.
9. **Vault retention.** The original stays on the Mac after the phone copy is gone.

Optional extra step, **trial hide**: instead of deleting straight away, the agent marks a batch as hidden for a week. If you do not miss anything, the batch is then deleted. Hiding is instantly reversible.

## Life of a change

Every item in a change set moves through these states. The ledger records each move with a timestamp, and is append-only.

```mermaid
stateDiagram-v2
  [*] --> Proposed: lens or rule suggests
  Proposed --> Staged: you approve
  Staged --> Proposed: you remove from tray
  Staged --> Preflighted: vault copy and identity hash verified
  Preflighted --> Sent: change set sent to the agent
  Sent --> Declined: you cancel the system dialog
  Sent --> Applied: system reports success
  Applied --> Verified: agent confirms the item is gone or changed
  Verified --> Settled: 30 days pass, or you empty Recently Deleted
  Verified --> Restored: you undo
  Declined --> Staged
```

Rules for the state machine:
- A failed preflight removes the item from the batch and says why. It does not block the rest.
- A batch is all-or-nothing on the phone (that is how PhotoKit works), so the agent's report is reconciled item by item afterwards.
- If the link drops or the agent is killed mid-apply, the brain treats the batch as *unknown* and asks the agent for the current state of each item before doing anything else. It never re-sends blindly.
- Applying the same change set twice has no further effect.

## Invariants

These must hold always. Each has a test in [04-TEST-PLAN.md](04-TEST-PLAN.md).

1. No delete is sent for an asset without a vault copy whose checksum matches the phone's.
2. No delete is sent for an unmatched or ambiguous asset.
3. At least one member of every group survives a batch.
4. Protected classes are never pre-selected.
5. The staged count, the dialog count and the applied count are equal, or the batch is abandoned.
6. A video original is not staged for deletion until its replacement has been imported and verified on the phone.
7. No vault file is removed while its asset is anywhere before Settled, or inside the retention period.
8. The ledger is never edited, only appended to.
9. Nothing is written to the phone outside PhotoKit.
10. A rule, a model or a chat message can stage; only you can apply.

## Protected classes

| Class | Treatment |
|---|---|
| Favorites | Never suggested for deletion |
| Edited photos | Never suggested |
| In an album you made | Never pre-selected; shown with a warning |
| Hidden | Never suggested |
| Shared albums, shared library | Not acted on at all |
| RAW and ProRAW | Own batches with a timeout, because of a known iOS bug where deleting large ProRAW files can hang |
| Live Photos | Deleted as a whole; never split; their videos never re-encoded |
| Slow-motion, Cinematic, Spatial | Never re-encoded |
| Anything you mark "never touch" | Excluded from all lenses' suggestions |
| Photos that look like identity documents | Flagged, never pre-selected |

Pre-selection is limited to the Close tier of lenses 1 to 3 and only when the keeper rule that decided was rule 1 to 4. Everything else is shown without a tick.

## Undo paths

| When | How | What comes back |
|---|---|---|
| Before Apply | Remove from the tray | Nothing was changed |
| During trial hide | Agent unhides | Everything, exactly |
| Within 30 days | Recover in Photos, Recently Deleted | Everything, exactly: same identifier, albums, edits |
| After 30 days or after emptying | Agent re-imports from the vault | The original file, date, place, favorite and albums. Not the old identifier, edit history or memories links |
| Compressed video you dislike | Agent re-imports the original from the vault and removes the compressed one | As above |

The app shows the honest state: "pending in Recently Deleted, 12.4 GB will be freed when you empty it", never "freed".

## The full-phone problem

Importing a re-encoded video needs free space, and the phone is full. Space only appears after Recently Deleted is emptied. So the order is:

1. Delete pass on clear junk (exact copies, obvious screenshots, accidental clips).
2. You empty Recently Deleted on the phone.
3. Compress in batches sized to the free space, emptying Recently Deleted between batches.

The brain plans batch sizes from the phone's reported free space and refuses a batch that would not fit.

## Why not delete over USB

With iCloud Photos off, the camera import protocol that Image Capture uses can delete items from the phone. It would need no phone app and would free space immediately. It is not the default because:

- It is permanent. There is no Recently Deleted, so the vault would be the only copy.
- It works on files, not on library items, so Live Photos, edited photos and bursts need careful handling to avoid leaving halves behind.
- It cannot create albums or bring a re-encoded video back, so the phone agent is needed anyway.

Spike S8 records whether it works on the current iOS. It may be useful later as an expert mode for categories where permanence is fine, such as exact copies with two verified backups.

The low-level file protocol (reading the DCIM folder directly) is never used for writing. Removing files that way leaves the photo database pointing at files that no longer exist.

## Data and privacy

- Photos, embeddings, captions and the ledger stay on this Mac. No cloud service is called.
- No analytics. Model calls go to the local Ollama server and local Python processes only.
- The agent accepts commands only from the paired Mac.
- The vault and database are as sensitive as the photo library. Keep them on an encrypted disk (FileVault) and include them in the second backup.
