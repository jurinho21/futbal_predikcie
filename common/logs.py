"""Nastavenie logovania pre spustenie z príkazového riadku (volať len v main())."""

import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    # Windows konzola: aby diakritika v logoch nespadla na UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
