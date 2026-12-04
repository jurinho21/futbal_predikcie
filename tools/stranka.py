"""Zostavenie public/index.html, keď na počítači (v shelli zariadenia) chýbajú knižnice.

1. na zariadení, v koreni projektu:  python3 stranka.py zbal
2. v pracovnom prostredí Claude:     python3 stranka.py zostav <priečinok so staged projektom>
Spustí `web.build` bez --update (nič nesťahuje) nad kópiou projektu a vypíše len zmenené súbory.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PACK = Path("_zalohy") / "_stranka_vstup.tgz"
SKIP = {"_zalohy", "__pycache__", ".git", "public"}
OUT = Path("/mnt/user-data/outputs/stranka")


def pack(project: Path) -> None:
    (project / "_zalohy").mkdir(exist_ok=True)
    with tarfile.open(project / PACK, "w:gz") as tar:
        for item in sorted(project.iterdir()):
            if item.name not in SKIP:
                tar.add(item, arcname=item.name,
                        filter=lambda t: None if "__pycache__" in t.name else t)
    print(f"zbalené: {PACK}")
    print("Teraz stiahni (stage) tento archív a tiež tieto súbory:")
    for path in [project / "public" / "index.html", project / "data" / "auto_tipy.json",
                 *sorted(project.glob("data/*/tips.csv"))]:
        if path.exists():
            print(" ", path.relative_to(project).as_posix())


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


def build(staged: Path) -> int:
    work = Path(tempfile.mkdtemp(prefix="stranka_"))
    with tarfile.open(staged / PACK) as tar:
        tar.extractall(work, filter="data")
    before = snapshot(work)
    # časy výkopov a čítaní sú v slovenskom čase
    env = {**os.environ, "TZ": "Europe/Bratislava", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "web.build"], cwd=work, env=env)
    if done.returncode:
        print("STOP: zostavenie zlyhalo, nič nezapisuj.")
        return done.returncode
    shutil.rmtree(OUT, ignore_errors=True)
    changed = [name for name, digest in snapshot(work).items() if before.get(name) != digest]
    for name in sorted(changed):
        data = (work / name).read_bytes()
        original = staged / name
        if name.endswith(".csv") and original.exists() and b"\r\n" in original.read_bytes():
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")   # ako zapisuje Windows
        target = OUT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"ZAPÍSAŤ {name} <- {target}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["zbal"]:
        pack(Path.cwd())
    elif len(sys.argv) == 3 and sys.argv[1] == "zostav":
        sys.exit(build(Path(sys.argv[2]).resolve()))
    else:
        sys.exit(__doc__)
