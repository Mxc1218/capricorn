"""静态 HTML 与 JSON 输出。"""
from html import escape
import json
from pathlib import Path


def render(s,g):
    def h(text):
        return escape(str(text))
    def refs(keys):
        return " ".join(f'<a href="#{h(x)}">{h(x)}</a>' for x in keys)
    def bar(v):
        return f'<meter value="{v:.6f}" max="1"></meter> {100*v:.2f}%'
    def table(cols, data):
        head="".join(f"<th>{x}</th>" for x in cols)
        body="".join("<tr>"+"".join(f"<td>{x}</td>" for x in row)+"</tr>" for row in data)
        return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
    def show(v):
        return {True:"异常",False:"正常",None:"未知"}[v]
    cfg=s["settings"]
    used=cfg["budget"]-s["left"]
    active=[r for r in s["rows"] if r["phase"]=="base" and not r.get("void")]
    calls=[e for e in s["events"] if "proposal" in e and cfg["model"]]
    errors=sum(bool(e["proposal"]["error"]) for e in calls)
    parts=["""<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <title>MachineLab · 诊断工作簿</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f4f5f2;color:#193745;font:15px/1.7 'Microsoft YaHei',sans-serif}
    main{max-width:1100px;margin:auto;padding:36px 4%}header{padding:28px 32px;background:#123746;color:#fff;border-radius:16px}
    h1{font-size:clamp(23px,4vw,34px);margin:10px 0}header small{color:#ace5d4;letter-spacing:1px}
    h2{margin:30px 0 11px;font-size:20px}p{margin:8px 0}section,details,article{padding:14px 20px;background:white;margin:9px 0;border-radius:10px}
    nav{display:flex;flex-wrap:wrap;gap:18px;margin:18px 0}a{color:#04675e;text-underline-offset:4px}
    aside{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}b{font-size:21px;display:block}
    small{color:#546e7c}table{width:100%;background:#fff;border-collapse:collapse;text-align:left;font-size:14px}
    th,td{padding:10px;border-bottom:1px solid #dde7e7;min-width:70px;vertical-align:top;overflow-wrap:anywhere}th{background:#dcebe8}
    .scroll{overflow:auto;border-radius:10px}.note{border-left:5px solid #ce792d}summary{cursor:pointer;font-weight:bold}
    article:target{outline:3px solid #d69245}article{overflow-wrap:anywhere}meter{width:130px;accent-color:#087f73}
    @media(max-width:690px){aside{grid-template-columns:1fr 1fr}main{padding:16px}header{padding:20px}}
    </style><main id="top">"""]
    parts.append(f'<header><small>MACHINE LAB　 /　1.0　 /　{h(s["mode"])}　 /　{h(cfg["model"] or "离线策略")}</small><h1>{h(g.spec["title"])}</h1>调查目标　{h(g.labels[g.goal])}</header>')
    parts.append('<nav><a href="#result">诊断</a><a href="#compare">竞争解释</a><a href="#check">对照实验</a><a href="#work">选题与预算</a><a href="#facts">原始证据</a></nav>')
    parts.append("<aside>"+"".join(f"<section>{a}<b>{b}</b></section>" for a,b in [
        ("调查轮次",s["turn"]),("基线观测",len(active)),("消耗 / 预算",f'{used} / {cfg["budget"]}'),("模型调用 / 失败",f"{len(calls)} / {errors}")])+"</aside>")
    a=s["audit"]
    parts.append(f'<h2 id="result">{h(s["result"])}</h2><section class="note">{h(s["reason"] or "已保存本轮，可继续。")}</section>')
    if errors:
        parts.append('<section>部分本机模型调用失败，已记录错误并由离线策略补位。</section>')
    if s["rank"]:
        parts.append(f'<p>当前首选解释　<strong>{h(g.title(s["rank"][0]["roots"]))}</strong></p>')
    for path in a.get("paths",[]):
        text=[]
        for k in path:
            ids=[r["id"] for r in active if r["key"]==k and r["value"] is True]
            text.append(h(g.labels[k])+" "+(refs(ids) or "【待查】"))
        parts.append("<section>"+" → ".join(text)+"</section>")
    for k,v in a.get("gaps",{}).items():
        parts.append(f"<p>待查　{h(g.labels[k])} · {h(v)}</p>")
    for risk in a.get("risks",[]):
        parts.append(f"<p>保留意见　{h(risk)}</p>")
    if s["rank"]:
        parts.append('<h2 id="compare">竞争解释</h2><p>权重以公开候选图、先验和读数误差假设为条件。未建模的原因不在比较范围内。</p>')
        def contrary(row):
            pred=g.project(row["roots"])
            return refs([x["id"] for x in active if x["value"] is not None and x["value"]!=pred[x["key"]]]) or "未发现"
        parts.append(table(["候选","模型内权重","不符读数"],[(h(g.title(x["roots"])),bar(x["weight"]),contrary(x)) for x in s["rank"]]))
        parts.append("<details><summary>每轮第一候选的变化</summary>"+table(["轮次","候选","权重"],[
          (x["turn"],h(g.title(x["rank"][0]["roots"])),bar(x["rank"][0]["weight"])) for x in s["history"]])+"</details>")
    parts.append('<h2 id="check">隔离对照</h2>')
    if s["experiments"]:
        parts.append(table(["仿真条件","预测症状","实际观测","依据"],[(h(x["test"]),show(x["expected"]),show(x["got"]),refs([x["ref"]])) for x in s["experiments"]]))
        parts.append("<small>每行使用单独的仿真副本。对照结果不代表真实机器已经恢复。</small>")
    else:
        parts.append("<p>未执行干预。没有用状态相关性代替因果验证。</p>")
    parts.append('<h2 id="work">选题与预算</h2><p>各分支已有有效读数的指标数量</p><section>'+h("　".join(k+" · "+str(v) for k,v in s["coverage"].items()))+"</section>")
    parts.append("<details><summary>问题图与行动代价</summary>"+table(["问题","源证据","预期信息量","成本","结果"],[
        (h(q["question"]),refs(q["parents"]),f'{q["expected_bits"]:.3f} bit',q["cost"],refs([q["result"]]) if "result" in q else h(q["state"])) for q in s["questions"].values()])+"</details>")
    parts.append("<details><summary>调查流水与助手读过的证据</summary>"+table(["轮","活动","说明","工作记忆","余额"],[
        (e["turn"],h(e["kind"]),h(e["text"]),refs(e.get("proposal",{}).get("read",[])),e["left"]) for e in s["events"]])+"</details>")
    parts.append('<h2 id="facts">原始证据</h2>')
    for r in s["rows"]:
        parts.append(f'<article id="{r["id"]}"><strong>{r["id"]}　{h(g.labels[r["key"]])}　{show(r["value"])}</strong>　{("已撤回" if r.get("void") else "")}<br><small>{h(r["instant"])} · {h(r["source"])} · {h(r["phase"])}</small><p>{h(r["raw"])}</p></article>')
    return "".join(parts)+'<a href="#top">返回顶部</a></main></html>'


def write_report(out,s,g):
    for name,text in [("result.json",json.dumps(s,ensure_ascii=False,indent=2)),("report.html",render(s,g))]:
        tmp=out/(name+".tmp")
        tmp.write_text(text,encoding="utf8")
        tmp.replace(out/name)
