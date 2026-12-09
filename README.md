<p align="center">
  <img src="assets/framekeep-icon.png" width="160" height="160" alt="Framekeep app icon: colorful photo petals in a glass">
</p>

# Framekeep

[![Tests](https://github.com/soumen02/framekeep/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/soumen02/framekeep/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](pyproject.toml)
[![Contributions welcome](https://img.shields.io/badge/contributions-welcome-brightgreen)](CONTRIBUTING.md)

**Make room for the photos and videos worth keeping.**

Framekeep is a local photo-library cleanup app: review on your Mac, approve changes, and let its iPhone companion carry them out through Apple Photos. Find exact copies, compare similar shots, and make smaller video copies without uploading your library to a service.

![Framekeep Mac overview and real iPhone run progress, with connected status, in device frames joined by an illustrated cable](assets/screenshots/mac-and-iphone.png)

**Two apps, one workflow.** Review and stage changes on the Mac. Framekeep Link on the iPhone carries out approved changes through Photos, shows run progress, and presents deletion confirmations there. The mockup uses real screenshots supplied from both apps.

The cable illustrates the intended physical setup. Current builds use the encrypted local-network companion protocol; a dedicated USB transfer mode is not implemented.

The Mac app is **Framekeep**; the companion is **Framekeep Link**. Earlier builds were Photo Cleaner and Cleaner Link. The Python package, `photocleaner` command, Xcode schemes, pairing format, bundle identifiers, and data locations retain their existing names for compatibility.

## Features

| Feature | Behavior |
| --- | --- |
| Overview and guided sittings | Browse a storage timeline, focus on a period, or start with the largest opportunities. Progress survives reopening. |
| Exact Copies | Compare complete resource checksums. Eligible redundant copies arrive staged; Apply still requires approval. |
| Similar Shots | Group images using perceptual hashes, capture-time proximity, and local Apple Vision feature prints. Nothing is automatically staged for removal. |
| Screenshots, Videos, All Items | Multi-select, inspect metadata, review with the keyboard, and skim video timelines. |
| Video compression | Choose settings per clip, compare outputs, and save verified smaller copies. Original removal is a separate, off-by-default choice. |
| Draft albums | Stage album membership before creating albums on the phone. |
| Resumable cleanup | Approve a fixed set once. Process small batches, pause for storage or disconnection, and record results. |

A library with more than 2,000 new items is listed before previews are requested. Choose a period or items to read rather than copying the whole library to the Mac.

## A closer look

![Video review showing a ski clip, a skimmable timeline, compression choices, and progress applying changes to the iPhone](assets/screenshots/mac-video-review.png)

**Choose compression per video.** Skim the clip, compare resolution and size estimates, and make a trial copy before applying. The progress banner shows work continuing on the iPhone while you review.

![Similar Shots review showing side-by-side photographs, a selected keeper, and the keyboard review controls](assets/screenshots/mac-similar-shots.jpg)

**Compare before deciding.** Inspect similar shots side by side, choose keepers, and stage the rest from the keyboard. These captures show development builds; displayed library sizes and savings are examples from that library, not a performance or savings promise.

## Quick start

The source build uses macOS, Python 3.11+, `uv`, FFmpeg, XcodeGen, and Xcode. Deployment targets are macOS 14 and iOS 17; current iPhone code needs the iOS 27 SDK to compile. See [setup](docs/SETUP.md) for signing and device installation.

```sh
brew install uv ffmpeg xcodegen
uv sync --locked

# Generate and index synthetic media; no phone required.
uv run photocleaner demo
uv run photocleaner serve --no-open
```

In another terminal, from the repository root:

```sh
xcodegen generate --spec mac/project.yml
xcodebuild -project mac/PhotoCleaner.xcodeproj -scheme PhotoCleaner \
  -configuration Release -derivedDataPath build/mac build
open "build/mac/Build/Products/Release/Framekeep.app"
```

For your iPhone library, stop the folder engine and reopen Framekeep. It starts the phone engine and shows a pairing code. Install Framekeep Link, scan the code, and begin with **Limited Access** to disposable items.

The HTTP address serves the native app's data; there is no browser review UI. The Mac app currently needs its source checkout to remain available.

## Before Apply

Choices live in a local Tray until you apply them. iPhone deletion goes through PhotoKit and its system confirmation. An approved automatic run has a fixed scope: later staging is excluded, and changed or newly protected items are rechecked.

Normal bounded mode makes **no permanent Mac backup**. Optional full-Tray archive mode can export and checksum originals before removal. Recently Deleted has recovery limits; deletion does not immediately reclaim storage. Read [safety and recovery](docs/SAFETY.md) before using either mode on valuable media.

This is a development project, not an App Store release. Automated tests cover synthetic media, simulated phones, and native helpers. Physical-device deletion, restore, iCloud behavior, and visual quality require separate verification.

## Documentation

| Guide | Contents |
| --- | --- |
| [Setup](docs/SETUP.md) | Requirements, builds, pairing, folder mode, paths, troubleshooting |
| [Architecture](docs/ARCHITECTURE.md) | Components, indexing, approval scope, batches, video processing |
| [Safety and recovery](docs/SAFETY.md) | Protection, whole-group deletion, archives, interruptions, privacy |
| [Development](CONTRIBUTING.md) | Tests, build checks, signing overrides, conventions |
| [Validation](docs/VALIDATION.md) | Recorded checks and their limits |
| [Known issues](KNOWN_ISSUES.md) | Limitations, workarounds, and places to help |
| [Changelog](CHANGELOG.md) | Current snapshot and earlier milestones |
| [Documentation index](docs/README.md) | Current guides and preserved research/design history |

```sh
uv run pytest -q
```

Databases, previews, fetched originals, archives, signing files, and build outputs stay outside version control. The dependency lockfile is tracked for repeatable installs.

## Public tests

The [test suite](tests/) and [GitHub Actions results](https://github.com/soumen02/framekeep/actions/workflows/tests.yml) are public. The badge above reflects live workflow status. CI runs the portable suite on Linux with Python 3.11/3.12, the full suite on macOS, and an unsigned Mac app build. Each test job publishes a summary and downloadable JUnit results, including skips.

Tests are tagged so you can focus on an area:

```sh
uv run pytest -m safety       # approval, protection, writes, and recovery
uv run pytest -m protocol     # pairing, listing, and reconnects
uv run pytest -m media        # grouping, inspection, conversion, and timing
uv run pytest -m native       # Apple Vision / AVFoundation on macOS
uv run pytest -m 'not native' # portable suite; FFmpeg still required
```

Passing synthetic tests is not a physical-device safety certification. See [validation](docs/VALIDATION.md) for the boundary.

## Contributions welcome

Help make local photo cleanup easier to trust and use. We welcome bug reports, documentation fixes, accessibility improvements, synthetic regression fixtures, and Mac packaging work. Start with [known issues and suggested tasks](KNOWN_ISSUES.md), read [CONTRIBUTING.md](CONTRIBUTING.md), then [open an issue](https://github.com/soumen02/framekeep/issues/new/choose) or send a pull request. Discuss larger changes first.

Please use disposable/synthetic media in reports and never attach your Photos database, pairing code, or private library.

## License

Framekeep is available under the [MIT license](LICENSE).
