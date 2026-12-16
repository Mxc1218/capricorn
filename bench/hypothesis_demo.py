"""Rank hypotheses for a run and show the planner-facing decision."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.hypothesis import Hypothesis, HypothesisStore


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--covered", default="", help="comma separated confirmed consumers")
    ap.add_argument("--failed", default="", help="comma separated target|class")
    args = ap.parse_args()

    run = pathlib.Path(args.run_dir)
    path = run / "hypotheses.json"
    if not path.exists():
        print("no hypotheses.json in", run)
        return 1
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("hypotheses", [])
    store = HypothesisStore()
    for item in items:
        try:
            store.add(Hypothesis.from_dict(item))
        except ValueError as e:
            print("rejected:", e)
    covered = {x.strip() for x in args.covered.split(",") if x.strip()}
    failed = set()
    for pair in args.failed.split(","):
        if "|" in pair:
            failed.add(tuple(pair.split("|", 1)))
    ranked = store.rank(covered, failed)
    for score, h in ranked:
        print("%.4f  %s  consumer=%s  class=%s  expected=%s:%s" % (
            score, h.id, h.consumer, h.klass, h.expected.channel, h.expected.match))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
