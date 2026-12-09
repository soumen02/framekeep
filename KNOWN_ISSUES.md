# Known issues and limitations

Framekeep is an early development project. This page records verified constraints and incomplete validation, not a claim that every listed risk has caused an incident. Check [open issues](https://github.com/soumen02/framekeep/issues) before reporting a duplicate.

Contributions are welcome. Pick a focused task below, describe your approach in an issue, and see [CONTRIBUTING.md](CONTRIBUTING.md).

| ID | Issue / limitation | Workaround or current boundary | Help wanted |
| --- | --- | --- | --- |
| FK-001 | Mac app depends on its source checkout and external Python/FFmpeg tools | Keep the checkout in place; rebuild after moving it. Follow [setup](docs/SETUP.md). No standalone installer/notarized release exists. | Design reproducible Mac packaging and a clean-machine install check. |
| FK-002 | iPhone code needs the iOS 27 SDK despite an iOS 17 deployment target | Build with Xcode 27.2 or an SDK that provides the referenced APIs. An older SDK cannot compile `PHAssetResource.dataSize` behind an availability guard. | Evaluate a documented SDK baseline and add an unsigned iPhone CI build when hosted runners support it. |
| FK-003 | Companion communication requires foreground activity | Keep Framekeep Link visible for transfers and Photos prompts. iOS may suspend background communication. | Improve reconnection explanations and add lifecycle/device regression evidence. |
| FK-004 | Full physical-device acceptance matrix is incomplete | Use Limited Access and disposable assets. Synthetic/fake-phone tests do not establish deletion, restore, permissions, or iCloud propagation on every device. | Publish a reproducible, privacy-preserving hardware test checklist and results. |
| FK-005 | Recently Deleted is not a permanent backup or immediate reclaimed space | Normal bounded runs do not export a Mac archive. Retention is subject to Apple/account conditions. Review [safety](docs/SAFETY.md) before deletion. | Improve receipt wording and recovery documentation without promising a guaranteed recovery period. |
| FK-006 | Special video formats can lose editability or be ineligible | Read each format disclosure. Verify picture/sound on target devices and keep originals when uncertain. Spatial/multi-track and some edited paths are intentionally refused. | Add synthetic clips and preservation checks for clearly scoped media classes. |
| FK-007 | Existing compiler warnings remain | Builds currently pass locally. Mac code has Combine-import and capture warnings; iPhone code uses deprecated synchronous AVFoundation accessors. | Add explicit Combine imports, then tackle async AVFoundation migration in separate PRs. |
| FK-008 | Older iOS size lookup uses undocumented key-value access | Resource sizes may be unavailable or unreliable. Do not assume every listed size equals resident device storage. | Replace the fallback with a supported, bounded approach that keeps unknown sizes explicit. |
| FK-009 | Hardware-specific CI cases may skip on hosted Macs | Read the public JUnit summary and skip reasons. A green workflow is not a hardware-quality certification. | Improve synthetic coverage and report runner capabilities explicitly. |
| FK-010 | Event grouping, people recognition, and semantic search are absent | Historical proposals discuss them; the current release is focused on storage/review. | Discuss scope before implementing a new feature. |

## Good first contributions

- Improve troubleshooting for missing tools, firewall permissions, and Limited Access.
- Fix explicit Combine imports with an unsigned Mac build as validation.
- Add accessibility labels or keyboard documentation for one existing screen.
- Add a small synthetic regression fixture for a reproducible grouping or metadata problem.
- Improve documentation links and setup wording from a fresh clone.

## Reporting a new issue

Use the [bug-report form](https://github.com/soumen02/framekeep/issues/new/choose). Include versions, steps, expected/actual behavior, and a minimal synthetic reproduction when possible. Redact paths, asset IDs, album titles, and logs. Do not upload private media, pairing codes, Photos databases, or credentials.

For security issues, follow [SECURITY.md](SECURITY.md). When a limitation is resolved, update this page and link the fixing pull request.

## Recently resolved

- The first Linux CI run exposed a correlated SQLite ordering expression that older SQLite versions rejected. The Tray now selects the matching staged preset in a supported WHERE clause, then falls back to the smallest ready copy. Three regression cases cover preset selection, unavailable output, and the default setting.
- Encoder-dependent tests are now tagged native and report missing helper capabilities as skips; Linux does not attempt those Apple-specific paths.
