# Framekeep

**Make room for the photos and videos worth keeping.**

Framekeep is a local photo-library cleanup app: review on your Mac, approve changes, and let its iPhone companion carry them out through Apple Photos. Find exact copies, compare similar shots, and make smaller video copies without uploading your library to a service.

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
| [Changelog](CHANGELOG.md) | Current snapshot and earlier milestones |
| [Documentation index](docs/README.md) | Current guides and preserved research/design history |

```sh
uv run pytest -q
```

Databases, previews, fetched originals, archives, signing files, and build outputs stay outside version control. The dependency lockfile is tracked for repeatable installs.
