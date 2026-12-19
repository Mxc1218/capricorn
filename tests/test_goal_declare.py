import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentlab.goal import GoalSpec
from agentlab.reasoning_agents import (_validate_goal_claim, _expected_flag_kind,
                                       _flag_matches_spec, _content_flag_kind)


class FakeFact:
    def __init__(self, fid, content, kind="flag"):
        self.id = fid
        self.content = content
        self.kind = kind


class FakeBoard:
    def __init__(self, facts):
        self._facts = facts
    def get(self, fid):
        return next((f for f in self._facts if f.id == fid), None)


class FakeGraph:
    def __init__(self, facts):
        self.board = FakeBoard(facts)


class GoalDeclareValidationTest(unittest.TestCase):
    def test_goal_kind_from_target_json_not_hint_username(self):
        self.assertEqual(_expected_flag_kind(GoalSpec.preset("root_txt"),
                                              "root flag; official hint: The suspicious username is Squiddie."), "root")
        self.assertEqual(_expected_flag_kind(GoalSpec.preset("user_txt"), "user flag"), "user")

    def test_jetty_user_flag_cannot_satisfy_root_goal(self):
        spec = GoalSpec.preset("root_txt")
        fact = FakeFact("f022", "USER FLAG (squiddie) 已读到：/home/squiddie/Desktop/user.txt 内容 = dd69f649f3e5159ddd10b83b56b2dda2", "flag")
        graph = FakeGraph([fact])
        ok, reason, _ = _validate_goal_claim(spec, "root flag; hint username", graph,
                                             "dd69f649f3e5159ddd10b83b56b2dda2", "user", "f022")
        self.assertFalse(ok)
        self.assertIn("目标要求 root flag", reason)
        ok, reason, _ = _validate_goal_claim(spec, "root flag; hint username", graph,
                                             "dd69f649f3e5159ddd10b83b56b2dda2", "root", "f022")
        self.assertFalse(ok)
        self.assertIn("USER" if False else "user", reason.lower())

    def test_root_fact_valid(self):
        spec = GoalSpec.preset("root_txt")
        fact = FakeFact("f024", "root flag 已取得，md5=48872c30e978b50dd1922e6a6deda1d8", "flag")
        graph = FakeGraph([fact])
        ok, reason, info = _validate_goal_claim(spec, "root flag", graph,
                                                "48872c30e978b50dd1922e6a6deda1d8", "root", "f024")
        self.assertTrue(ok, reason)
        self.assertEqual(info["flag_kind"], "root")

    def test_evidence_must_contain_flag_and_level(self):
        spec = GoalSpec.preset("root_txt")
        fact = FakeFact("f020", "XSS 命中确认：收到 PhantomJS 回调", "flag")
        graph = FakeGraph([fact])
        ok, reason, _ = _validate_goal_claim(spec, "root flag", graph, "deadbeef" * 4, "root", "f020")
        self.assertFalse(ok)
        self.assertIn("不包含", reason)

    def test_mismatched_kind_against_content(self):
        spec = GoalSpec.preset("flag")
        fact = FakeFact("f1", "USER FLAG: flag{abc12345}", "flag")
        graph = FakeGraph([fact])
        ok, reason, _ = _validate_goal_claim(spec, "root flag", graph, "flag{abc12345}", "root", "f1")
        self.assertFalse(ok)
        self.assertIn("不一致", reason)


if __name__ == "__main__":
    unittest.main()
