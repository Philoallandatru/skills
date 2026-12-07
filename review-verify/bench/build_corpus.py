"""Freeze the public corpus catalog and print its balance report."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
from corpus import catalog, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "bench" / "corpus" / "catalog.json")
    args = parser.parse_args()
    cases = sorted(catalog().values(), key=lambda case: case.id)
    payload = {"protocol": "review-corpus.v1", "stats": stats(cases),
               "cases": [case.descriptor() for case in cases]}
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload["stats"], ensure_ascii=False, indent=2))
    grid = Counter((case.source, case.mode, case.language) for case in cases)
    print("\nsource x language")
    for (source, mode, language), count in sorted(grid.items()):
        print(f"  {source:12s} {mode:4s} {language:12s} {count:4d}")
    print(f"\nwrote {len(cases)} cases to {args.out}")


if __name__ == "__main__":
    main()
