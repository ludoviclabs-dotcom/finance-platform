"""
build_case_pack.py — calcule le paquet de cas « Groupe Asterion » (100 % fictif).

Les entrées (`demo/scenarios/groupe-asterion-v1/*.json`, hors fichiers générés)
sont la seule source des chiffres de la vitrine. Ce script les calcule avec les
moteurs purs de `services/calculations` et écrit :

  * `results.json`  — lignes, sous-totaux, scopes, totaux LB/MB, intensités ;
  * `manifest.json` — empreintes SHA-256 des entrées et des résultats ;
  * `apps/carbon/data/case-pack/groupe-asterion-v1.json` — paquet servi au front.

Toute correction se fait dans les entrées, jamais dans un fichier généré.

Usage, depuis apps/api :
    python scripts/build_case_pack.py           # régénère les fichiers
    python scripts/build_case_pack.py --check   # vérifie sans écrire (CI)

La comparaison de `--check` porte sur le contenu JSON, pas sur les octets : un
fichier rendu en CRLF par Git sous Windows reste valide.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

from demo.case_pack.build import (  # noqa: E402
    MANIFEST_FILE,
    RESULTS_FILE,
    load_pack,
    render,
)

PACK_DIR = API_ROOT / "demo" / "scenarios" / "groupe-asterion-v1"
FRONT_FILE = API_ROOT.parent / "carbon" / "data" / "case-pack" / "groupe-asterion-v1.json"


def targets() -> dict[str, Path]:
    return {
        RESULTS_FILE: PACK_DIR / RESULTS_FILE,
        MANIFEST_FILE: PACK_DIR / MANIFEST_FILE,
        "__front__": FRONT_FILE,
    }


def main(argv: list[str]) -> int:
    rendered = render(load_pack(PACK_DIR))
    check = "--check" in argv
    stale: list[str] = []
    for key, path in targets().items():
        expected = rendered[key]
        if check:
            if not path.exists():
                stale.append(f"absent : {path}")
            elif json.loads(path.read_text(encoding="utf-8")) != json.loads(expected):
                stale.append(f"périmé : {path}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(expected, encoding="utf-8", newline="\n")
        print(f"écrit : {path.relative_to(API_ROOT.parent.parent)}")
    if stale:
        print("Paquet de cas à régénérer (python scripts/build_case_pack.py) :", file=sys.stderr)
        for s in stale:
            print(f"  - {s}", file=sys.stderr)
        return 1
    if check:
        print("Paquet de cas à jour.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
