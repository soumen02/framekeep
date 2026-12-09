# Validation record

Recorded 9 December 2026 for the Framekeep naming/documentation snapshot, following implementation commit `d5ae5cf`.

## Environment

| Tool | Version |
| --- | --- |
| Python | 3.12.16 |
| uv | 0.6.14 |
| FFmpeg | 8.1.2 |
| XcodeGen | 2.44.0 |
| Xcode | 27.2, build 27B52 |

## Completed checks

| Check | Result |
| --- | --- |
| Original implementation tests | `uv run pytest -q`: 96 passed in 48.55 seconds |
| Final tests after naming changes | `uv run pytest -q`: 96 passed in 50.76 seconds; no skips |
| Dependency reproducibility | `uv sync --locked` succeeded |
| Mac Release compile | Generated `PhotoCleaner` project; `xcodebuild` succeeded with signing disabled |
| iOS Simulator Debug compile | Generated `CleanerLink` project; `xcodebuild` succeeded for the generic simulator destination with signing disabled |
| Built bundle metadata | Display names are Framekeep / Framekeep Link; original bundle identifiers retained |
| Whitespace | `git diff --check` passed |
| Current documentation links | Relative file targets in current guides checked locally |
| Repository hygiene | Common credential-pattern scan found no matches in candidate files or 340 historical Git blobs checked before this documentation commit |

The credential scan checks known patterns, not every possible secret. Runtime data, build outputs, local credentials, and generated Xcode projects are excluded from version control; the dependency lockfile is included.

## Existing compiler warnings

Both builds succeeded with warnings. The Mac build reports implicit weak/strong capture behavior and Combine types used without an explicit import in one source file. The companion reports deprecated synchronous AVFoundation property/track accessors. These remain follow-up work; the build is not warning-free.

## Not established by these checks

- Physical-iPhone installation/signing and the full Photos permission matrix.
- A new real-library deletion pilot, permanent archive restore, or iCloud propagation test.
- Visual/audio quality of every supported video format on target devices.
- Measured production-library performance, battery/thermal behavior, or storage recovery.
- Standalone app packaging, notarization, App Store readiness, or independent security auditing.

Earlier planning documents contain additional acceptance cases. Their presence does not mean those cases have been executed. See [safety](SAFETY.md) and the [historical index](README.md).

## Public-repository preparation

The staged public-repository snapshot passed 96 tests in 46.88 seconds with no skips. Two unrelated, newer local engine/test edits were excluded from that snapshot and left untouched. Pytest category collection, JUnit summary generation, YAML parsing, 60 relative documentation links, and staged credential patterns were checked. Both apps compiled with the supplied icon catalogs; built bundle metadata selects AppIcon.

Public GitHub Actions results are available from the [Tests workflow](https://github.com/soumen02/framekeep/actions/workflows/tests.yml). Linux checks exclude Apple-native and encoder-capability-dependent cases; macOS attempts the full suite and reports any skips. Hosted results and their logs are separate evidence from these local checks.
