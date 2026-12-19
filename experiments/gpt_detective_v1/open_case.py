"""开放案件。模型提出自然语言问题，赛方接口或本地操作员返回原话。
不含标准答案。适配器可以继承 OpenCase 并实现 perform。
"""
import json
from pathlib import Path
from cases import Action, Reply


class OpenCase:
    parallel_reads = False
    generative = True

    def __init__(self, config):
        self.title, self.goal = config["title"], config["goal"]
        self.intro, self.targets = config["intro"], config["targets"]
        self.hypotheses = []
        self.steps = 0
        self.latest = "首次调查。分别提出不同的解释和问题。"
        if not self.targets or len(self.targets)>100:
            raise ValueError("至少提供一个、最多100个调查对象")

    def start(self):
        return Reply(self.intro, tags=("初始资料",), when="开局")

    def actions(self, f):
        self.steps += 1
        # 同一人物允许多轮追问。ID 用于选对象，自由问题文本才是发送内容。
        return [Action(f"r{self.steps}t{i}", t["name"],t["about"],
                       tuple(t.get("tags",[t["name"]])),t.get("value",5),t.get("cost",2),
                       t.get("write",False)) for i,t in enumerate(self.targets)]

    def perform(self, action, question):
        print(f"\n向【{action.subject}】提问：{question}")
        raw = input("录入环境原话（空行表示暂未得到回答）> ").strip()
        return Reply(raw or "未取得回复，不可据此推断。", tags=action.tags,when=f"第{self.steps}轮")

    def reason(self, facts):
        return [], None, [], ["等待独立的材料汇总与复核"]

    def synthesize(self, model, mem, limit):
        # 这里不把候选假设伪装成证据；提供最近材料及初始状态。
        items = []
        for r in [mem.records[0],*reversed(mem.records[1:])]:
            line = f'{r["id"]} v{r["version"]} {r["when"]} {r.get("subject","")} {r.get("question","")} → {r["raw"]}'[:500]
            if sum(map(len,items))+len(line) <= limit:
                items.append(line)
        valid = {line.split()[0] for line in items}
        fields = {"hypotheses":{"type":"array","items":{"type":"string"},"maxItems":3},
                  "answer":{"type":"string"},
                  "refs":{"type":"array","items":{"type":"string","enum":sorted(valid)},"maxItems":8},
                  "missing":{"type":"array","items":{"type":"string"},"maxItems":3},
                  "ready":{"type":"boolean"}}
        schema = {"type":"object","properties":fields,"required":list(fields)}
        prompt = ("依据原始记录做一次独立判断。证据不足不得猜测。区分时间基准。"
                  "输出JSON。hypotheses为两个不同假设的字符串数组。answer直接回答目标并给出根据。"
                  "refs是支持判断的原始记录编号数组。missing仅列出回答此目标还缺什么，已足够则为[]。"
                  "ready为布尔值，目标已经回答且证据充分时为true。"
                  f"\n原始记录：{items}\n目标：{self.goal}")
        r = model.ask(prompt, schema=schema)
        hyps, refs, missing = r["hypotheses"],r["refs"],r["missing"]
        if not all(isinstance(v,list) and all(isinstance(k,str) for k in v) for v in (hyps,refs,missing)):
            raise ValueError("模型返回了错误的列表结构")
        self.hypotheses = list(dict.fromkeys(x[:160] for x in hyps if x.strip()))[:6]
        valid = {line.split()[0] for line in items}
        refs = list(dict.fromkeys(refs))
        if not set(refs)<=valid:
            raise ValueError("引用了未提供的材料")
        summary = str(r.get("answer") or "").strip()[:700]
        if summary and refs:
            mem.claims = [{"text":summary,"refs":refs}]
        sources = {r.get("subject") for r in mem.records[1:] if r["id"] in refs and
                   r["raw"] and not r["raw"].startswith("未取得回复")}
        if len(sources)<2:
            missing.append("需要来自两个不同调查对象的有效回复")
        if not summary or len(self.hypotheses)<2:
            missing.append("缺少竞争解释或判断")
        self.latest = "、".join(missing)[:350] or "验证当前解释的反例"
        return (summary if r.get("ready") is True and not missing else None), refs, missing


def load_case(path):
    return OpenCase(json.loads(Path(path).read_text(encoding="utf-8-sig")))
