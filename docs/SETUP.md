# Setup and use

## Requirements

| Requirement | Notes |
| --- | --- |
| Mac | App deployment target: macOS 14+. macOS is the supported development environment. |
| Xcode | Built locally with Xcode 27.2. iPhone code references iOS 27 SDK APIs despite its iOS 17 deployment target. |
| Python | 3.11+, managed with `uv`. |
| FFmpeg | Both `ffmpeg` and `ffprobe` must be on the path. |
| XcodeGen | Generates projects from `mac/project.yml` and `ios/project.yml`. |
| iPhone | iOS 17+ deployment target; test permissions and media behavior on the actual device/OS. |
| Signing | An Apple ID and team are needed for a real iPhone. Enable Developer Mode when requested. Free provisioning may expire and require reinstalling. |

```sh
git clone git@github.com:soumen02/framekeep.git
cd framekeep
brew install uv ffmpeg xcodegen
uv sync --locked
```

Signing settings preserve the original installed app identity. Another developer must select their own team and suitable bundle identifier; see [development](../CONTRIBUTING.md). Team IDs are configuration, not signing credentials. Certificates and provisioning profiles are not included.

## Mac build

From the repository root:

```sh
xcodegen generate --spec mac/project.yml
xcodebuild -project mac/PhotoCleaner.xcodeproj -scheme PhotoCleaner \
  -configuration Release -derivedDataPath build/mac build
open "build/mac/Build/Products/Release/Framekeep.app"
```

You can copy the app to Applications, but keep the checkout in place. The build-time `BrainProject` property points there; the app launches `uv run photocleaner phone --no-open` from that directory. Moving the checkout requires rebuilding. This is not yet a standalone packaged app.

When no engine is available, opening the app starts the phone engine. Allow project-folder access if macOS requests it. The app looks for `uv` in `~/.local/bin`, `/opt/homebrew/bin`, and `/usr/local/bin`.

## iPhone build and pairing

```sh
xcodegen generate --spec ios/project.yml
open ios/CleanerLink.xcodeproj
```

1. Sign into Xcode, choose your team, and select the connected phone.
2. Run the `CleanerLink` scheme. The installed app is **Framekeep Link**.
3. Put both devices on a local network permitting communication. Transfer uses the network, not USB.
4. Open Framekeep on the Mac and scan its code in Framekeep Link.
5. Grant Local Network and Photos permissions. Start with **Limited Access** to disposable items. Camera access scans the code.
6. Keep the companion in the foreground for transfers and Photos prompts. iOS suspension pauses communication.

The QR code contains the shared encryption key: treat it as a credential. Pairing persists in phone preferences and the Mac workspace. Updating the same bundle ID preserves app identity; deleting the app or changing the ID may require pairing again.

## Copied-folder mode

```sh
uv run photocleaner scan /path/to/copied-media
uv run photocleaner serve --no-open
```

Open the Mac app after starting that engine. Folder scans read inputs and write indexes, previews, and derived videos to a separate workspace. They do not modify the source folder or map filenames to phone deletion targets.

For another workspace, put the option before the command and use it consistently:

```sh
uv run photocleaner --workspace /path/to/framekeep-workspace scan /path/to/copied-media
uv run photocleaner --workspace /path/to/framekeep-workspace serve --no-open
```

The workspace must be outside the input folder. Unchanged scans reuse analysis. `uv run photocleaner demo` generates synthetic inputs at `~/PhotoCleanerDemoLibrary`. Stop the folder engine before switching to phone mode.

## Reviewed cleanup

Stage decisions, open **Tray → Review and apply**, and inspect each operation category. Compression saves new copies and keeps originals unless you enable original removal. Keep the Mac app running and respond to iPhone deletion prompts.

Normal mode records a fixed approval and executes bounded batches. It waits for a disconnected phone or insufficient storage and resumes eligible work when conditions improve. Notifications can report storage warnings in the background. Cancel stops further work without undoing completed operations.

The optional full-Tray archive toggle uses another execution path and is unavailable in small-batch-only workspaces. See [recovery limits](SAFETY.md).

## Local files and ports

Paths remain compatible with Photo Cleaner builds.

| Location / port | Purpose |
| --- | --- |
| `~/PhotoCleanerWorkspace` | Copied-folder workspace |
| `~/PhotoCleanerWorkspace-phone` | Phone index, decisions, pairing key, cache, receipts |
| `~/PhotoCleanerDemoLibrary` | Synthetic inputs |
| `~/PhotoCleanerArchive` | Default permanent export location in archive mode |
| `~/Library/Logs/PhotoCleaner/` | `engine.log`, `app.log`, `engine-stderr.log` |
| `~/Library/Caches/LocalPhotoCleaner/` | Compiled native helpers |
| `127.0.0.1:8765` | Native app API, reachable from this Mac |
| Network port `8766` | Encrypted companion protocol in phone mode, bound to all interfaces |

The CLI supports `serve --port` and `phone --port --link-port`. `PHOTOCLEANER_PORT` points a test app at an already-running alternate API port; it does not change engine launch arguments.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Engine does not start | Run `uv sync --locked`; check checkout path, `uv` location, and `engine-stderr.log`. |
| Phone cannot connect | Open companion; check Local Network permission, network/firewall access to 8766, pairing. |
| Few items visible | Check Limited Access and period filters. Large libraries list before preview reads. |
| Waiting for storage | Free space on the named device/volume. Review Recently Deleted yourself before permanent erasure; the app never empties it. |
| Communication stops | Reopen companion and keep it visible. Inspect receipts before retrying ambiguous writes. |
| Workspace in use | Reuse the engine or stop it before starting another against that workspace. |
| Unknown API during build | Use the required SDK; availability checks cannot make an older SDK compile unknown symbols. |

Logs can contain private filenames, asset IDs, and paths. Inspect and redact before sharing.
