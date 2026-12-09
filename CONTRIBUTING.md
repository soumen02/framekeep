# Development

See [setup](docs/SETUP.md) and [architecture](docs/ARCHITECTURE.md). Framekeep retains technical compatibility with earlier Photo Cleaner builds.

## Python checks

```sh
uv sync --locked
uv run pytest -q
git diff --check
```

Commit `uv.lock` when changing dependencies. Python 3.11+ is declared; recorded local tests use Python 3.12. FFmpeg/ffprobe are needed for media coverage. Native tests require macOS/developer tools and may skip when unavailable; inspect skips before calling a run complete.

| Tests | Coverage |
| --- | --- |
| `test_dry_run.py` | Source immutability, grouping, undo, video classification/encoding |
| `test_link.py` | Pairing, manifests, incremental reads, reconnects, resources, edited metadata |
| `test_apply.py` | Archives, protection, keepers, imports, cancellation, uncertain responses, budgets |
| `test_scope.py` | Fixed membership/settings, albums, keepers, replacement scope |
| `test_runs.py` | Multiple batches, pauses, restart recovery, late protection, whole groups |
| `test_video_time.py`, `test_vision.py` | Timing and native similarity |

## Compile both apps

Generate from tracked specifications; generated projects are not the source of truth.

```sh
xcodegen generate --spec mac/project.yml
xcodebuild -project mac/PhotoCleaner.xcodeproj -scheme PhotoCleaner \
  -configuration Release -derivedDataPath build/mac CODE_SIGNING_ALLOWED=NO build

xcodegen generate --spec ios/project.yml
xcodebuild -project ios/CleanerLink.xcodeproj -scheme CleanerLink \
  -configuration Debug -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath build/ios CODE_SIGNING_ALLOWED=NO build
```

Compile checks do not exercise device permissions. Use signing for installation. Xcode 27.2 was used locally; current iPhone code requires the iOS 27 SDK.

Specifications retain the original team/bundle IDs to update the paired app. Another developer must use their own, for example:

```sh
xcodebuild -project ios/CleanerLink.xcodeproj -scheme CleanerLink \
  -destination 'generic/platform=iOS' DEVELOPMENT_TEAM=YOUR_TEAM_ID \
  PRODUCT_BUNDLE_IDENTIFIER=your.reverse.domain.framekeep.link build
```

For Mac builds configure a suitable signing identity/style. Keep credentials and provisioning files out of Git. Changing the phone bundle ID installs another app and may lose pairing/preferences.

## Change conventions

- Use synthetic fixtures; keep media, databases, logs, and workspaces outside Git.
- Preserve read-only folder scans; never infer phone deletion targets from filenames.
- Keep Photos writes in companion change handlers and engine writes behind applier journals.
- Keep approval fixed; revalidate identity/protection before delivery.
- Update current guides; preserve historical proposals as history.
- Record limits. Simulated tests are not physical-device restore evidence.

No open-source license has been selected for this private project. Source availability does not imply redistribution permission.
