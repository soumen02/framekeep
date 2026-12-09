# Safety, privacy, and recovery

This describes code, not proof of validated physical-device deletion or restore. Begin with synthetic files and Limited Access to disposable phone assets.

## Selection and writes

- Folder scanning is read-only; generated data goes into a separate workspace.
- Phone choices are local until Apply. The companion uses PhotoKit and Apple's deletion confirmation.
- Eligible exact copies may arrive staged; similar shots do not. Inspect targets before approving.
- Keep, Protect, favorites, edits, access, revisions, and keepers are checked as applicable. Late protection can withdraw pending work.
- Deleting an entire group needs separate confirmation bound to exact members/choices. This explicitly overrides the normal surviving-keeper rule.
- Draft albums are references, not backups. A conflicting title creates a separate album.
- Saving a copy and removing its source are independent choices. Original removal is off by default and needs a matching verified replacement.
- Cancel stops further work without reversing accepted Photos operations.

## Recovery modes

| Mode | Retained data | Limits |
| --- | --- | --- |
| Normal bounded run | Receipts; originals go through Photos deletion | No permanent Mac export. Recently Deleted depends on Apple's retention/account conditions. |
| Full-Tray archive | Checksum-verified resources before eligible removals | Needs storage and destination access; not subject to bounded-mode limits and can be disabled in restricted workspaces. |

The default archive is `~/PhotoCleanerArchive`, potentially on the internal disk. It is not automatically an independent backup. Exports cannot fully reconstruct Photos identities, edit history, relationships, or sync state. Demonstrate a restore before relying on it for irreplaceable originals.

Photos commonly retains deletions for up to 30 days; Framekeep cannot guarantee that period. Permanent erasure and account conditions affect recovery. iCloud Photos can propagate deletion to other devices. Framekeep does not empty Recently Deleted.

Staged savings and accepted deletions are not measured reclaimed storage. Replacement initially needs both copies. The app never deletes an original to make an encode fit.

## Interrupted work

Approval/write intent are durable. Disconnection or storage shortages pause eligible work without widening scope. Reconnect/restart reconciles current state. A missing response to a delivered write is uncertain, not permission to replay it.

Inspect receipts and confirm whether a playable copy exists before a separate retry. Do not delete journals or edit the database to force execution.

## Media and access

Checksums establish resource equality; similarity does not. Keeper suggestions cannot assess sentimental importance. Inspect important frames and sound yourself.

HDR/Dolby Vision, ProRes, slow motion, Cinematic, spatial, multi-track, and edited clips have distinct requirements. Smaller rendered files can lose editability/source data. Verification covers supported paths, not every format/device combination.

Normal inventory uses user-library source types and excludes hidden assets, Shared Album sources, and synced-library sources. This does not establish coverage of every Shared Library/iCloud configuration.

## Privacy

Analysis runs on the Mac. The companion sends metadata, previews, requested originals, and approved operations locally. This source has no external inference service or application telemetry integration.

| Data | Boundary |
| --- | --- |
| Pairing key | QR code, Mac workspace, phone preferences. Treat as a credential. |
| Transfers | AES-GCM application messages over HTTP; not an independently audited TLS/authentication system. |
| Mac API | Loopback trusted interface without a separate login. |
| Workspace/cache | Not encrypted at rest by this app; rely on device/account protections. |
| Logs | Filenames, asset IDs, paths, counts, errors; pictures are not embedded. Redact before sharing. |
| Terminal output | `photocleaner phone` prints the pairing URI/key; captures and redirected output are sensitive. |

Package installation can contact dependency services. Apple's iCloud downloads are separate from local analysis. Keep media, pairing codes, databases, and credentials out of Git/issues.
