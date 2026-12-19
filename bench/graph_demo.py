"""Build a typed graph from a run's board and optional feature cards."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.graph import FeatureCard, GraphStore


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", help="run directory containing board.jsonl")
    ap.add_argument("--out", default="", help="graph JSON output path")
    ap.add_argument("--cards", default="", help="feature_cards.json path")
    args = ap.parse_args()

    run = pathlib.Path(args.run_dir)
    store = GraphStore()
    n = store.ingest_board(run / "board.jsonl")
    cards_path = pathlib.Path(args.cards) if args.cards else run / "feature_cards.json"
    added = 0
    if cards_path.exists():
        data = json.loads(cards_path.read_text(encoding="utf-8"))
        for item in data if isinstance(data, list) else data.get("features", []):
            store.add_feature(FeatureCard.from_dict(item))
            added += 1
    out = pathlib.Path(args.out) if args.out else run / "graph.json"
    store.save(out)
    print("ingested facts:", n)
    print("feature cards:", added)
    print(store.brief())
    print("saved:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
