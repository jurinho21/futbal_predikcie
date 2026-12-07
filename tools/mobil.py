"""Mobilná kópia stránky: pripraví ju, len keď sa stránka od posledného nahratia zmenila.

    python -m tools.mobil             # BEZ ZMENY, alebo ZMENA <cesta k súboru na nahratie>
    python -m tools.mobil --nahrate   # po úspešnom nahratí si zapamätá, čo je na mobile

Nahratie do claude.ai robí naplánovaná úloha v aplikácii Claude; tento skript nič neposiela.
"""
import argparse
import hashlib
import subprocess
import sys

from common.seasons import PROJECT_ROOT

PAGE = PROJECT_ROOT / "public" / "index.html"
SCRIPT = PROJECT_ROOT / "mobil" / "priprav_mobil.py"
OUT_DIR = PROJECT_ROOT / "_build" / "mobil"
OUT = OUT_DIR / "index.html"
PREPARED = OUT_DIR / "pripraveny_hash.txt"
UPLOADED = OUT_DIR / "posledny_hash.txt"


def fingerprint() -> str:
    """Odtlačok stránky aj skriptu úprav: zmena ktoréhokoľvek znamená nové nahratie."""
    return hashlib.sha256(PAGE.read_bytes() + SCRIPT.read_bytes()).hexdigest()


def read(path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def prepare() -> int:
    current = fingerprint()
    if current == read(UPLOADED):
        print("BEZ ZMENY")
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    result = subprocess.run([sys.executable, "-X", "utf8", "-I", str(SCRIPT), str(PAGE), str(OUT)],
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode or "UPOZORNENIE" in result.stderr:
        print(f"CHYBA {result.stderr.strip()}")
        return 1
    PREPARED.write_text(current, encoding="utf-8")
    print(f"ZMENA {OUT}")
    return 0


def mark_uploaded() -> int:
    if not read(PREPARED):
        print("CHYBA nič nie je pripravené")
        return 1
    UPLOADED.write_text(read(PREPARED), encoding="utf-8")
    print("OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Mobilná kópia stránky")
    parser.add_argument("--nahrate", action="store_true")
    sys.stdout.reconfigure(errors="replace")
    return mark_uploaded() if parser.parse_args().nahrate else prepare()


if __name__ == "__main__":
    sys.exit(main())
