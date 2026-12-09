# Changelog

## Public CI portability fixes

- Fixed Tray savings selection on SQLite versions used by Linux Python builds.
- Added preset-selection regressions and corrected Apple-encoder test categorization.

## Public repository preparation

- Added the supplied artwork to the README and both native app icon catalogs.
- Added the MIT license, contribution invitations, issue/PR templates, and security-reporting guidance.
- Added live CI badges, public JUnit reports, and pytest category tags.
- Documented known issues, workarounds, and suggested first contributions.
- Replaced local-only documentation links and removed personal measurements from current research pages. Earlier commits remain in Git history.

## 2026-12-09 — Framekeep snapshot

### Cleanup and review

- Durable approved runs span bounded batches without expanding to later staging.
- Storage/connection pauses retain progress; journals reconcile interrupted writes.
- Tokens bind identities, settings, outputs, albums, and group/keeper context.
- Complete-group confirmation accounts for overlaps; trial holds protect reconciled identities.
- Video timing, metadata details, timeline skimming, comparisons and format-specific choices improve review.
- Mac/phone screens expose progress and storage notifications.
- Regression coverage includes scope, runs, interruption, headroom, cancellation and media processing.

### Project preparation

- Named the app **Framekeep** and companion **Framekeep Link**, preserving commands, schemes, bundle IDs, pairing and paths.
- Added setup, architecture, safety, development, validation and documentation-index guides.
- Preserved and labeled research/proposals.
- Tracked the Python lockfile and expanded runtime/build/credential exclusions.

See [validation](docs/VALIDATION.md). This snapshot is not a binary release or proof of physical-device acceptance testing.

## Earlier milestones

- `7091417` — Storage-focused version 1; Events removed.
- `44c67c3` — Initial snapshot, Events implementation and design research.
