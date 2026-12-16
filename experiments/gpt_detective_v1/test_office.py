"""无需模型或网络的端到端回归测试。"""
import io
import json
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from cases import Gallery, Queue
from engine import Office
from report import page
from sample_adapter import create


class Fixture:
    kind = "test"
    name = "test"

    def ask(self, prompt, choices=None, schema=None):
        if choices:
            return {"id":choices[0],"question":"请描述"+choices[0]}
        if "pass" in schema["properties"]:
            return {"pass":True,"comment":"两项证据"}
        return {"ready":True,"hypotheses":["说法甲","说法乙"],"refs":["E2","E3"],
                "answer":"仅为测试","missing":[]}


class Tests(unittest.TestCase):
    def test_time_boundary(self):
        for lag in (-2,0,3,4,6,9):
            r = Office(Gallery(lag)).run()
            self.assertEqual(r["status"],"已结案")
            self.assertIn("来不及" if lag<4 else "也能到场",r["answer"])
            self.assertTrue(r["archive"])

    def test_contradiction(self):
        class Conflict(Gallery):
            def perform(self, a, q):
                r = super().perform(a,q)
                if a.key=="validate":
                    r.facts["timecheck"] += 1
                return r
        self.assertEqual(Office(Conflict()).run()["status"],"未结案")

    def test_budget(self):
        for n in range(35):
            r=Office(Gallery(),budget=n).run()
            self.assertGreaterEqual(r["left"],0)
            self.assertEqual(n-r["left"],sum(e.get("cost",0) for e in r["events"]))
            if n<14:
                self.assertIsNone(r["answer"])

    def test_parallel_agents(self):
        barrier = Barrier(3,timeout=5)
        class Sync(Fixture):
            def ask(self, prompt, choices=None, schema=None):
                if choices:
                    barrier.wait()
                return super().ask(prompt,choices,schema)
        r=Office(Gallery(),Sync(),rounds=1).run()
        self.assertEqual((r["calls"],r["errors"]),(3,0))

    def test_dynamic_work(self):
        for n in (1,2,4,8):
            r=Office(Gallery(),workers=n,budget=40).run()
            self.assertEqual(r["status"],"已结案")
            self.assertGreater(r["jobs"]["clock"]["created"],1)
            keys=[e["key"] for e in r["events"] if e["kind"]=="行动"]
            self.assertEqual(len(keys),len(set(keys)))

    def test_state_history(self):
        r=Office(Queue()).run()
        self.assertEqual(r["status"],"已结案")
        self.assertEqual(r["records"][-1]["version"],1)
        self.assertIn("backlog",r["records"][-2]["invalid"])
        self.assertIn("积压12件",r["records"][0]["raw"])
        self.assertFalse(any("12件" in c["text"] for c in r["claims"]))
        self.assertTrue(any("12件" in c["text"] for c in r["archive"]))
        steps=[e for e in r["events"] if e["kind"]=="行动"]
        tick=next(e["turn"] for e in steps if e["write"])
        self.assertEqual(sum(e["turn"]==tick for e in steps),1)

    def test_model_failure(self):
        m=Fixture()
        m.ask=lambda *args,**kwargs: {}
        r=Office(Gallery(),m).run()
        self.assertTrue(r["errors"])
        self.assertEqual(r["status"],"未结案")

    def test_dissent(self):
        class Dissent(Fixture):
            def ask(self,*a,**kw):
                r=super().ask(*a,**kw)
                if "pass" in r:
                    r["pass"]=False
                return r
        r=Office(Gallery(),Dissent()).run()
        self.assertEqual(r["status"],"未结案")
        self.assertIsNotNone(r["answer"])

    def test_open(self):
        r=Office(create(),Fixture()).run()
        self.assertEqual(r["status"],"待人工确认")
        self.assertEqual(r["refs"],["E2","E3"])

    def test_invalid_citation(self):
        class Bad(Fixture):
            def ask(self,*a,**kw):
                r=super().ask(*a,**kw)
                if "refs" in r:
                    r["refs"].append("E999")
                return r
        r=Office(create(),Bad(),rounds=1).run()
        self.assertIsNone(r["answer"])
        self.assertGreater(r["errors"],0)

    def test_event_log(self):
        buf=io.StringIO()
        r=Office(Gallery(),log=buf).run()
        self.assertEqual(len(r["events"]),len([json.loads(x) for x in buf.getvalue().splitlines()]))
        r["records"][0]["raw"]="<script>alert(9)</script>"
        html=page(r)
        self.assertNotIn("<script>",html)
        for anchor in re.findall('href="#([^"]+)"',html):
            self.assertIn('id="'+anchor+'"',html)

    def test_attempt_once(self):
        g=Gallery()
        g.parallel_reads=False
        with patch.object(g,"perform",side_effect=RuntimeError) as action:
            with self.assertRaises(RuntimeError):
                Office(g).run()
            self.assertEqual(action.call_count,1)


if __name__=="__main__":
    unittest.main()
