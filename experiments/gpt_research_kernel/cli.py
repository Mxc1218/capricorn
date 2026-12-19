"""python -m research_kernel.cli --demo"""
import argparse
import json
from pathlib import Path
from .fake_environment import FakeEnvironment
from .runtime import Runtime


def main(argv=None):
    p=argparse.ArgumentParser(description="从空图开始的未知环境调查")
    p.add_argument("--demo", action="store_true", required=True)
    p.add_argument("--seed",type=int,default=0)
    p.add_argument("--agents",type=int,default=3)
    p.add_argument("--budget",type=int,default=16)
    p.add_argument("--window",type=int,default=12)
    p.add_argument("--trace",type=Path,help="可选，写入新的 JSON 文件")
    a=p.parse_args(argv)
    if a.agents<=0 or a.budget<0 or a.window<=0:
        p.error("非法参数")
    rt=Runtime(FakeEnvironment(a.seed),budget=a.budget,agents=a.agents,window=a.window)
    print("初始实体 0，事实 0，原始观察 0")
    result=rt.run()
    for event in result["trace"]:
        if event["kind"]=="action":
            move=event["intent"]
            print(f'{event["agent"]} {event["question"]}  v{event["before"]}→v{event["after"]}  '
                  f'{move["verb"]} {move["target"]} {move["item"]}')
        else:
            print(f'  {event["hypothesis"]}  {event["verdict"]}')
    print(f'实体 {len(result["entities"])}，问题 {len(result["questions"])}，'
          f'过期事实 {len(result["invalidations"])}，剩余预算 {result["remaining"]}')
    print("结果",result["status"],"目标",result["goal"] or "未确认")
    if a.trace:
        with a.trace.open("x",encoding="utf-8") as f:
            json.dump(result,f,ensure_ascii=False,indent=2)
    return 0 if rt.goal else 1


if __name__=="__main__":
    raise SystemExit(main())
