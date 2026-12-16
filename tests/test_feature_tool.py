import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.board import Board
from agentlab.tools import board_registry


class FeatureToolTests(unittest.TestCase):
    def test_record_feature_card(self):
        with tempfile.TemporaryDirectory() as td:
            work = pathlib.Path(td)
            board = Board(work / "board.jsonl")
            reg = board_registry(work, board, "collector")
            tool = reg.get("record_feature_card")
            out = tool.call({
                "url": "http://x/form",
                "purpose": "submit inquiry",
                "actors": ["external"],
                "inputs": ["a", "b"],
                "processing": "POST /x",
                "downstream_consumers": [
                    {"type": "human", "role": "admin", "status": "inferred", "confidence": 0.5}
                ],
            })
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertEqual(data["gate"], "verify_consumer")
            self.assertTrue((work / "feature_cards.json").exists())

    def test_record_feature_card_requires_consumer(self):
        with tempfile.TemporaryDirectory() as td:
            work = pathlib.Path(td)
            reg = board_registry(work, Board(work / "board.jsonl"), "collector")
            out = reg.get("record_feature_card").call({
                "url": "http://x/form",
                "purpose": "submit",
                "actors": ["u"],
                "inputs": ["a"],
                "processing": "POST /x",
                "downstream_consumers": [],
            })
            self.assertIn("拒绝", out)


if __name__ == "__main__":
    unittest.main()
