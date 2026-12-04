from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

DEFAULT_WORKSPACE = Path.home() / "PhotoCleanerWorkspace"
PHONE_WORKSPACE = Path.home() / "PhotoCleanerWorkspace-phone"


def _gb(n: int) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="photocleaner",
                                description="Scan a folder of photos and videos, group them, review in a browser. "
                                            "The scanned folder is never modified.")
    p.add_argument("--workspace", type=Path, default=None,
                   help=f"where the index, previews and smaller video copies go (default {DEFAULT_WORKSPACE}, "
                        f"or {PHONE_WORKSPACE} for the phone)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="inventory a folder and build the groups")
    s.add_argument("folder", type=Path)
    v = sub.add_parser("serve", help="open the review screens")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--no-open", action="store_true")
    ph = sub.add_parser("phone", help="connect the iPhone companion app and review its library")
    ph.add_argument("--port", type=int, default=8765)
    ph.add_argument("--link-port", type=int, default=8766)
    ph.add_argument("--no-open", action="store_true")
    d = sub.add_parser("demo", help="generate a small made-up library and scan it")
    d.add_argument("--folder", type=Path, default=None)
    args = p.parse_args(argv)
    args.workspace = args.workspace or (PHONE_WORKSPACE if args.cmd == "phone" else DEFAULT_WORKSPACE)

    if args.cmd in ("scan", "demo"):
        from . import scan
        folder = args.folder
        if args.cmd == "demo":
            from . import fixtures
            folder = folder or Path.home() / "PhotoCleanerDemoLibrary"
            fixtures.build(folder)
            print(f"Made-up library written to {folder}")
        result = scan.scan(folder, args.workspace,
                           progress=lambda done, total: print(f"  analysed {done} of {total}", file=sys.stderr))
        print(f"Analysed {result['analysed']} items ({result['unchanged']} unchanged, {result['gone']} gone).")
        print(f"Groups: {result['exact']} exact-copy, {result['similar']} similar-shot, {result['event']} events.")
        print(f"Next: photocleaner --workspace '{args.workspace}' serve")
    elif args.cmd in ("serve", "phone"):
        from . import log, server
        log.setup()
        log.event("engine", "started", cmd=args.cmd, workspace=str(args.workspace), port=args.port)
        httpd = server.serve(args.workspace, args.port, args.link_port if args.cmd == "phone" else None)
        url = f"http://127.0.0.1:{args.port}/"
        print(f"Review screens at {url} (this Mac only). Ctrl-C to stop.")
        if httpd.link:
            print(f"Waiting for the companion app on port {args.link_port}. Pairing code: {httpd.link.pairing_uri()}")
        if not args.no_open:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
