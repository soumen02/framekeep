# Branding assets

`framekeep-icon.png` is the maintainer-supplied app artwork, resized to 1024 × 1024 for the repository README.

The Mac and iPhone asset catalogs in `mac/Resources/Assets.xcassets` and `ios/Resources/Assets.xcassets` contain platform-sized versions of the same image. XcodeGen includes these catalogs and selects their `AppIcon` sets.

The artwork is included under the project's [MIT license](../LICENSE). No external model or image-generation service is required to build these assets.

## Screenshots and device mockup

| Asset | Source |
| --- | --- |
| [Mac overview](screenshots/mac-overview.png) | Updated maintainer-supplied Home capture, replacing the earlier overview |
| [Video review](screenshots/mac-video-review.png) | Maintainer-supplied video review showing compression choices, skimming, and apply progress |
| [Similar Shots](screenshots/mac-similar-shots.jpg) | Maintainer-supplied app screenshot from 4 December 2026 |
| [iPhone connection screen](screenshots/iphone-connect.png) | Actual Framekeep Link running in a fresh iPhone 17 Pro / iOS 27.2 simulator, captured 9 December 2026 |
| [Mac and iPhone mockup](screenshots/mac-and-iphone.png) | Composition of the real Mac overview and real companion capture inside illustrated device frames |

The screen content is not generated or redrawn. The mockup crops the Mac screenshot's outer transparent surround and scales both captures to fit the frames. The companion shows its unpaired connection screen; no active connection or live library state is invented. Its scanner button is unavailable in the simulator. Library figures in the supplied Mac captures describe that example, not a benchmark or guaranteed savings. Source metadata is omitted from published copies.

The illustrated cable replaces the earlier Wi-Fi connection symbol at the maintainer's request and depicts the intended physical desk setup. The current application transport remains the encrypted local-network protocol; the image does not establish a dedicated USB transfer implementation or tested USB-only operation. The phone capture's native status bar is preserved as captured.

Rebuild the composition from the committed captures with:

```sh
uv run python tools/readme/render_mockup.py
```

The renderer uses Pillow and installed SF fonts on macOS, with DejaVu Sans as a Linux fallback. No font binaries, simulator state, pairing keys, or private library database are included.
