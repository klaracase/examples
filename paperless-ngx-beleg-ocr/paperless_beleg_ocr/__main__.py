"""Allow `python3 -m paperless_beleg_ocr` invocation."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
