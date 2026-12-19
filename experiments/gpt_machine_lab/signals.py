"""未知结构的数值日志。用等间隔 CSV 的事前基线生成候选线索，不能据此推断因果。"""
import argparse
import csv
import json
import math
import statistics
from datetime import datetime
from pathlib import Path
from html import escape

ROOT=Path(__file__).resolve().parent


def parse(path,target):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        table=csv.DictReader(f)
        names=table.fieldnames or []
        if not names or names[0]!="time" or target not in names[1:] or len(names)!=len(set(names)):
            raise ValueError("首列应为 time，指标名不得重复，必须含目标列")
        data={k:[] for k in names[1:]}
        times=[]
        for row in table:
            times.append(datetime.fromisoformat(row["time"]))
            for k in data:
                val=row.get(k)
                try:
                    v=float(val)
                except (ValueError,TypeError):
                    v=None
                data[k].append(v if v is not None and math.isfinite(v) else None)
    if len(times)<8:
        raise ValueError("至少提供8个等间隔时点")
    delta=(times[1]-times[0]).total_seconds()
    if delta<=0 or any((b-a).total_seconds()!=delta for a,b in zip(times,times[1:])):
        raise ValueError("要求时间升序等间隔，缺测时请留空单元格")
    return times,data,delta


def deviations(series,n):
    sample=[x for x in series[:n] if x is not None]
    if len(sample)<max(3,math.ceil(n*.7)):
        return None
    med=statistics.median(sample)
    scale=max(1e-8,abs(med)*.03,1.4826*statistics.median(abs(x-med) for x in sample))
    return med,[(x-med)/scale if x is not None else None for x in series]


def first_run(flags,start):
    return next((i for i in range(start,len(flags)-1) if flags[i] and flags[i+1]),None)


def analyse(path,target,n=6,level=4):
    times,data,delta=parse(path,target)
    if n<4 or n>len(times)-3 or not 0<level<1e6:
        raise ValueError("基线至少4个时点，且需留出3个时点观察")
    def stamp(i):
        return times[i].isoformat() if i is not None else None
    baseline=deviations(data[target],n)
    if not baseline:
        raise ValueError("目标基线缺失过多")
    y=[v is not None and v>=level for v in baseline[1]]
    onset=first_run(y,n)
    result=dict(target=target,baseline_count=n,baseline=baseline[0],onset=stamp(onset),
                samples=len(times),interval_seconds=delta,status="未发现连续两点的目标上升",items=[],skipped=[])
    if onset is None:
        return result
    result["status"]="观察到共同变化，需进一步核对"
    for name,values in data.items():
        if name==target:
            continue
        d=deviations(values,n)
        if d is None:
            result["skipped"].append(name)
            continue
        flags=[v is not None and abs(v)>=level for v in d[1]]
        start=first_run(flags,n)
        if start is None:
            continue
        indices=[i for i in range(n,len(y)) if data[target][i] is not None and values[i] is not None]
        if len(indices)<3:
            result["skipped"].append(name)
            continue
        union=sum(y[i] or flags[i] for i in indices)
        intersection=sum(y[i] and flags[i] for i in indices)
        overlap=intersection/max(union,1)
        lead=onset-start
        mismatches=[stamp(i) for i in indices if flags[i]!=y[i]]
        score=overlap*len(indices)/(len(y)-n)/(1+.1*abs(lead))*(.3 if lead<0 else 1.0)
        result["items"].append(dict(metric=name,baseline=d[0],changed=values[start],
              time=stamp(start),lead_seconds=lead*delta,overlap=round(overlap,4),
              mismatches=mismatches[:6],missing=len(y)-n-len(indices),priority=round(score,5),
              question=(f"{name}变化晚于症状，是否属于下游影响？" if lead<0 else
                        f"是否有其他时段仅{name}发生变化而{target}保持正常？")))
    result["items"].sort(key=lambda r:-r["priority"])
    if not result["items"]:
        result["status"]="发现目标异常，其他列缺少可比的持续变化"
    return result


def html(r):
    h=lambda x:escape(str(x))
    body=['<!DOCTYPE html><html lang="zh"><meta charset="utf-8"><title>时序调查</title>',
          '<style>body{font:16px/1.8 "Microsoft YaHei",sans-serif;background:#f4f5f2;color:#143343;margin:38px auto;max-width:860px;padding:0 18px}article{background:white;border-left:5px solid #087766;padding:18px;margin:14px 0}h2{margin:0}small{color:#47636f}</style>',
          f'<h1>时序调查 · {h(r["target"])}</h1><p>{h(r["status"])}。时间重合不证明因果。</p>',
          f'<p>目标基线 {h(r["baseline"])}，异常起点 {h(r["onset"] or "未识别")}，采样间隔 {r["interval_seconds"]} 秒。</p>']
    for item in r["items"]:
        body.append(f'<article><h2>{h(item["metric"])}</h2>基线 {item["baseline"]} → {item["changed"]}　·　起点 {h(item["time"])}<br>'
                    f'领先目标 {item["lead_seconds"]} 秒（负数表示滞后），异常时段重合度 {item["overlap"]:.1%}，缺失 {item["missing"]} 点。'
                    f'<br>下一问　{h(item["question"])}<br><small>变化不同步的时点　{h("、".join(item["mismatches"]) or "未发现")}</small></article>')
    body.append('<p>可用数据不足的指标　'+h("、".join(r["skipped"]) or "无")+'</p>')
    return "".join(body)+"</html>"


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--csv",default=ROOT/"data"/"metrics.csv")
    p.add_argument("--target",default="latency_ms")
    p.add_argument("--baseline",type=int,default=6)
    p.add_argument("--level",type=float,default=4)
    args=p.parse_args()
    result=analyse(args.csv,args.target,args.baseline,args.level)
    out=ROOT/"runs"/datetime.now().strftime("metrics-%Y%m%d-%H%M%S-%f")
    out.mkdir(parents=True)
    (out/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    (out/"report.html").write_text(html(result),encoding="utf8")
    print(result["status"], [x["metric"] for x in result["items"][:5]])
    print("报告",out/"report.html")
