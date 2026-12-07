"""Obnoví v hotovej stránke len prehľad tipov podľa tips.csv.

Nič nevyhodnocuje, nezapisuje tipy a zápasy ani kurzy v stránke neprepočítava.

    python -m tools.obnov_prehlad            # prepíše public/index.html
"""
import json
import re
import sys

from web import build


def refresh(page=None) -> int:
    page = page or build.DEFAULT_OUT
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>',
                      page.read_text(encoding="utf-8"), re.S)
    if not found:
        raise ValueError(f"V stránke {page} sa nenašli dáta.")
    data = json.loads(found.group(1))
    data["tips"] = build.tips_payload()
    temp = page.with_suffix(".tmp")
    temp.write_text(build.render(data), encoding="utf-8")
    temp.replace(page)
    return len(data["tips"]["rows"])


if __name__ == "__main__":
    print(f"Prehľad tipov obnovený, riadkov: {refresh()}")
    sys.exit(0)
