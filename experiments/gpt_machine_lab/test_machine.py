"""离线验收。不会调用本机模型、联网或更改机器状态。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

import loglab
from causal import Diagram,entropy
from environment import Sim,Replay
from scenarios import SERVER,LINE
from memory import Dependencies,Journal
from retrieval import Library
from report import render
from main import withdraw
from office import initial,Office
from windows import process

ROOT=Path(__file__).resolve().parent


def build(spec=SERVER,truth=None,path=":memory:",**changes):
    g=Diagram(spec)
    if truth is None:
        truth=dict(roots=["cause1_1","cause2_0"],lost=["stage2:1"],flip=["stage1:1"])
    j=Journal(path)
    cfg=dict(samples=4,workers=4,context=1200,batch=3,budget=70,threshold=.9,rounds=36,model="",timeout=15)
    cfg.update(changes)
    state=j.latest() or initial(cfg,{})
    state["mode"]="test"
    return Office(g,Sim(spec,truth),state,j,Library(j.db))


class Tests(unittest.TestCase):
    def office(self,*args,**kwargs):
        o=build(*args,**kwargs)
        self.addCleanup(o.journal.close)
        return o

    def test_twin_faults(self):
        s=self.office().run()
        self.assertEqual(s["result"],"仿真对照通过")
        self.assertEqual(s["rank"][0]["roots"],["cause1_1","cause2_0"])
        self.assertEqual(len(s["experiments"]),3)
        self.assertTrue(any(r["value"] is None for r in s["rows"]))
        self.assertTrue(any(q["depth"]>1 for q in s["questions"].values()))

    def test_alternate_machine(self):
        s=self.office(LINE,{"roots":["cause0_0"]}).run()
        self.assertEqual(s["result"],"仿真对照通过")
        self.assertEqual(s["rank"][0]["roots"],["cause0_0"])

    def test_recover_then_retract(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"case.db"
            a=build(path=path)
            partial=a.run(steps=3)
            prior=partial["rows"].copy()
            a.journal.close()
            b=build(path=path)
            try:
                state=b.run()
                self.assertEqual(prior,state["rows"][:len(prior)])
                self.assertEqual(state["result"],"仿真对照通过")
                old="verified_"+state["current"]
                withdraw(b,"E1")
                self.assertFalse(b.dep.nodes[old]["active"])
                self.assertTrue(b.dep.nodes["E1"]["active"])
                b.run()
                self.assertEqual(state["result"],"仿真对照通过")
                self.assertNotIn("E1",b.dep.leaves(state["current"]))
            finally:
                b.journal.close()

    def test_alternative_support(self):
        d=Dependencies()
        d.add("A","原文甲")
        d.add("B","原文乙")
        d.add("C","推论",["A"],["B"])
        d.add("D","二阶推论",["C"])
        self.assertEqual(d.revoke("A"),["A"])
        self.assertEqual(d.leaves("D"),["B"])
        self.assertEqual(set(d.revoke("B")),{"B","C","D"})

    def test_no_self_support(self):
        with self.assertRaises(ValueError):
            Dependencies().add("A","循环",["A"])

    def test_no_cycle(self):
        with self.assertRaises(ValueError):
            Diagram(dict(nodes=[dict(id="one",parents=["one"])],goal="one"))

    def test_correct_counterfactual(self):
        g=Diagram(LINE)
        self.assertTrue(g.project(["cause0_1","cause3_1"],["cause3_1"])[g.goal])
        self.assertFalse(g.project(["cause0_1","cause3_1"],["cause0_1","cause3_1"])[g.goal])

    def test_and_gate(self):
        spec=dict(title="联合作用",goal="out",nodes=[
            dict(id="x",area="甲",label="条件甲"),dict(id="y",area="乙",label="条件乙"),
            dict(id="out",area="目标",label="停滞",parents=["x","y"],gate="all")])
        s=self.office(spec,dict(roots=["x","y"])).run()
        self.assertEqual(s["result"],"仿真对照通过")
        self.assertTrue(all(not t["expected"] for t in s["experiments"]))

    def test_contradictory_intervention(self):
        o=self.office()
        orig=o.env.read
        def wrong(k,n,blocked=()):
            r=orig(k,n,blocked)
            if len(blocked)==2:
                r["value"]=True
            return r
        o.env.read=wrong
        self.assertEqual(o.run()["result"],"尚未验证")

    def test_budget(self):
        for n in [0,1,2,3,5,10,25,40]:
            s=self.office(budget=n).run()
            self.assertGreaterEqual(s["left"],0)
            if n<=10:
                self.assertNotEqual(s["result"],"仿真对照通过")

    def test_deduplicate(self):
        o=self.office()
        r=dict(phase="base",key="cause0_0",source="重复通道",value=True)
        self.assertEqual(o.g.estimate([r,r]),o.g.estimate([r]))

    def test_unknown(self):
        o=self.office()
        self.assertEqual(o.g.estimate([]),o.g.estimate([dict(phase="base",key="stage0",source="A",value=None)]))

    def test_no_symptom(self):
        o=self.office(LINE,{"roots":[]})
        self.assertNotEqual(o.run()["result"],"仿真对照通过")

    def test_stop_ambiguous(self):
        spec=json.loads(json.dumps(LINE))
        for n in spec["nodes"]:
            if n["id"].startswith("cause"):
                n["hidden"]=True
        o=self.office(spec,dict(roots=["cause1_1"]))
        self.assertEqual(o.run()["result"],"证据不足")

    def test_model_error_visible(self):
        with patch("agents.infer",side_effect=TimeoutError):
            s=self.office(model="fixture").run(steps=1)
        props=[e["proposal"] for e in s["events"] if "proposal" in e]
        self.assertTrue(props and all(x["error"] for x in props))

    def test_context_fit(self):
        s=self.office(context=220).run()
        self.assertTrue(all(e["proposal"]["chars"]<=220 for e in s["events"] if "proposal" in e))
        self.assertIn("关联",s["agents"])

    def test_measured_bits(self):
        g=Diagram(SERVER)
        p=g.estimate([])
        self.assertAlmostEqual(sum(p),1)
        self.assertTrue(all(0<=g.info(p,k)<=1 for k in g.nodes))
        self.assertAlmostEqual(entropy(.5),1)

    def test_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            history=process(ROOT/"data/windows.jsonl",SERVER,Path(tmp)/"out")
            self.assertEqual([x["symptom"] for x in history],["异常","异常","未见异常"])
            self.assertNotEqual(history[0]["candidate"],history[1]["candidate"])
            self.assertTrue(all(x["result"]!="仿真对照通过" for x in history))

    def test_mixed_window_rejected(self):
        o=self.office()
        with self.assertRaises(ValueError):
            Replay(o.journal.db,ROOT/"data/windows.jsonl",o.g.nodes)

    def test_numeric_no_graph(self):
        from signals import analyse
        r=analyse(ROOT/"data/metrics.csv","latency_ms")
        self.assertEqual(r["items"][0]["metric"],"write_wait_ms")
        self.assertEqual(r["items"][0]["lead_seconds"],60)
        self.assertLess(r["items"][-1]["lead_seconds"],0)
        self.assertNotIn("cpu_pct",[x["metric"] for x in r["items"]])

    def test_no_symptom_trend(self):
        from signals import analyse
        self.assertFalse(analyse(ROOT/"data/metrics.csv","ram_pct")["onset"])

    def test_scale(self):
        from stress import trial
        r=trial(823,100)
        self.assertTrue(r["matched"] and r["index_hit"])
        self.assertEqual(r["candidates"],1177)

    def test_report_escape(self):
        o=self.office()
        s=o.run()
        s["rows"][0]["raw"]="<script>bad</script>"
        html=render(s,o.g)
        self.assertNotIn("<script>",html)
        self.assertIn("E1",html)

    def test_search(self):
        o=self.office()
        o.lib.put([("X","处理器一直繁忙"),("Y","交班进行中")])
        self.assertEqual(o.lib.find("CPU")[0][0],"X")

    def test_bad_numbers(self):
        self.assertTrue(loglab.check_numbers("从40%上升到38%",["40%","38%"]))
        self.assertTrue(loglab.check_numbers("从52%增长至52%",["52%"]))
        self.assertFalse(loglab.check_numbers("从4毫秒上升至320毫秒",["4毫秒","320毫秒"]))

    def test_text_refs(self):
        obj=dict(hypothesis="无依据",refs=["L9"],against="缺口",query="复查",next="下一步")
        with patch("loglab.chat",return_value=obj):
            item=loglab.ask("探索","调查","",[("L1","记录")],"test",1,[])
        self.assertIn("error",item)

    def test_free_resume(self):
        j=Journal(":memory:")
        self.addCleanup(j.close)
        def fixture(m,p,t,ids):
            return dict(hypothesis="需要核对延迟",refs=[ids[0]],against="需对照",next="什么因素改变了任务耗时？",query="耗时")
        with patch("loglab.chat",side_effect=fixture):
            args=(j,ROOT/"data/machine.txt","调查","fixture")
            first=loglab.run(*args,steps=1)
            self.assertEqual(first["turn"],1)
            s=loglab.run(*args)
            self.assertTrue(s["done"])
            self.assertIn("review",s)
            self.assertLessEqual(len(s["history"])+1,12)


if __name__=="__main__":
    unittest.main()
