"""命令行入口。所有输出在项目目录的 runs 文件夹。"""
import argparse
import importlib
import json
from datetime import datetime
from pathlib import Path
import sys
from brains import Model
from cases import Gallery, Queue
from engine import Office
from open_case import load_case
from report import page


def main():
    p = argparse.ArgumentParser(description="多智能体调查 · 第一版")
    p.add_argument("--case",choices=["gallery","queue"],default="gallery")
    p.add_argument("--mode",choices=["offline","ollama","chat"],default="offline")
    p.add_argument("--model",help="本机默认 qwen3:0.6b，远端请指定自己的模型名")
    p.add_argument("--budget",type=int,default=26)
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--rounds",type=int,default=12)
    p.add_argument("--context",type=int,default=1800,help="每份助手材料的字符上限，不含提示和候选项")
    p.add_argument("--timeout",type=int,default=90)
    p.add_argument("--lag",type=int,default=6,help="内置展厅例子的钟差，-15到30")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--interactive",metavar="FILE",help="读入 JSON 案件，模型自由提问，用户输入回答")
    g.add_argument("--adapter",metavar="MODULE:FACTORY",help="加载自己编写的本地环境工厂")
    g.add_argument("--replay",metavar="FILE",help="使用已保存的 result.json 重新生成报告，不重发动作")
    a = p.parse_args()
    if a.timeout <= 0 or not -15<=a.lag<=30:
        p.error("超时必须为正数，钟差范围 -15 到 30。")
    directory = Path(__file__).resolve().parent/"runs"/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if a.replay:
        r = json.loads(Path(a.replay).read_text(encoding="utf8"))
        directory.mkdir(parents=True)
    else:
        if a.mode == "chat":
            import os
            if not a.model or not os.environ.get("DETECTIVE_CHAT_URL","").startswith("https://"):
                p.error("远程模式需要 --model 和环境变量 DETECTIVE_CHAT_URL（完整 HTTPS 地址）")
        model = None if a.mode=="offline" else Model(a.mode,a.model or "qwen3:0.6b",a.timeout)
        if a.interactive:
            env = load_case(a.interactive)
        elif a.adapter:
            module,factory = a.adapter.split(":")
            env = getattr(importlib.import_module(module),factory)()
        else:
            env = Gallery(a.lag) if a.case=="gallery" else Queue()
        print(f"调查开始  {env.title}  /  {a.mode}  /  {a.workers} 位助手",flush=True)
        directory.mkdir(parents=True)
        with (directory/"events.jsonl").open("w",encoding="utf8") as log:
            r = Office(env,model,a.budget,a.workers,a.rounds,a.context,log).run()
    (directory/"result.json").write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding="utf8")
    report = directory/"report.html"
    report.write_text(page(r),encoding="utf8")
    for e in r["events"]:
        if e["kind"] in ("行动","观察","提案","状态更新","模型复核"):
            print(f'  {e["turn"]:02} {e["kind"]}  {e["text"]}')
    print(f'\n{r["status"]}  {r["stop"]}\n{r["answer"] or "暂无结论"}')
    print(f'消耗 {r["initial"]-r["left"]}/{r["initial"]}，模型调用 {r["calls"]}，失败 {r["errors"]}')
    print("报告",report)
    if not a.replay and r["errors"]:
        print("模型调用异常，请查看流水。内置模式可能有规则补位。",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
