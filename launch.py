"""Absolute-path entry point for clients started from any working directory."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from wechatdesk.__main__ import main

    raise SystemExit(main())
