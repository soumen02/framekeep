"""One running record of what happened, kept on this Mac, so a problem can be traced without anyone
having to describe it. Lines carry file names and counts, never pictures or the pairing key.

The engine writes engine.log; the Mac app writes app.log beside it. Tests write nowhere.
"""
from __future__ import annotations

import logging
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

DIR = Path.home() / "Library" / "Logs" / "PhotoCleaner"
_log = logging.getLogger("photocleaner")
_log.addHandler(logging.NullHandler())
_log.propagate = False


def setup(directory: Path = DIR) -> Path:
    """Start writing to `directory`/engine.log. Called once, by the command line."""
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / "engine.log", maxBytes=4 << 20, backupCount=4)
    handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(levelname)-5s %(message)s", "%Y-%m-%d %H:%M:%S"))
    _log.addHandler(handler)
    _log.setLevel(logging.INFO)

    def crashed(args):  # a background thread that died would otherwise leave no trace
        problem("thread", f"{args.thread.name if args.thread else '?'} stopped",
                "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
    threading.excepthook = crashed
    return directory / "engine.log"


def _fields(fields: dict) -> str:
    return "".join(f" {k}={str(v)[:300]!r}" if isinstance(v, str) else f" {k}={v}" for k, v in fields.items() if v is not None)


def event(area: str, what: str, **fields) -> None:
    _log.info("%-6s %s%s", area, what, _fields(fields))


def problem(area: str, what: str, detail: str | None = None, **fields) -> None:
    _log.error("%-6s %s%s%s", area, what, _fields(fields), ("\n" + detail.rstrip()) if detail else "")
