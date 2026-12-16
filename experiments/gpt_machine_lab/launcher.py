"""Windows 双击启动时的中文选择菜单。"""
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
options=[
 ("离线诊断 · 批处理超时",["main.py"]),
 ("离线诊断 · 分拣台延迟",["main.py","--case","line"]),
 ("分析三个时间窗口",["windows.py"]),
 ("本机只读快照 · 仅采样 CPU、内存、系统卷，需要 psutil",["main.py","--live"]),
 ("本机 Ollama · 多助手分析仿真分拣台",["main.py","--case","line","--model","qwen3:0.6b"]),
 ("本机 Ollama · 分析示例或自选文本日志",["loglab.py"]),
 ("分析时间序列 CSV · 不需要故障图",["signals.py"]),
 ("离线回归测试",["-m","unittest","-v"]),
 ("百万字检索和 48 根因规模测试",["stress.py"]),
 ("单策略与四策略比较 · 100 组",["benchmark.py","--count","100"]),
 ("打开使用指南",[]),
]
def launch():
    print("\nMachineLab 1.0    多智能体故障诊断\n")
    for i,(title,_) in enumerate(options,1):
        print(f"{i:>2}.  {title}")
    choice=input("\n输入编号，回车默认 1，0 退出 > ").strip() or "1"
    if not choice.isdigit() or int(choice) not in range(1,len(options)+1):
        return
    _,args=options[int(choice)-1]
    if not args:
        os.startfile(str(ROOT/"开始使用.html"))
        return
    if choice=="6":
        path=input("输入 UTF-8 文本路径，回车使用示例。选中的片段会发给本机 Ollama > ").strip().strip('"')
        if path:
            goal=input("想排查的症状 > ").strip()
            args=args+["--log",path,"--goal",goal or "排查本次异常的可能原因，列出反证。"]
    if choice=="7":
        path=input("CSV 文件路径，回车使用示例 > ").strip().strip('"')
        if path:
            args=args+["--csv",path,"--target",input("目标列名 > ").strip(),
                      "--baseline",input("开头正常采样点数，默认6 > ").strip() or "6"]
    if choice=="10":
        from datetime import datetime
        args=args+["--out",datetime.now().strftime("comparison-%Y%m%d-%H%M%S-%f.json")]
    before=set((ROOT/"runs").glob("*/report.html"))
    status=subprocess.run([sys.executable,"-B",*args],cwd=ROOT).returncode
    if status:
        print("执行未完成，请查看上方提示。")
        return
    newer=set((ROOT/"runs").glob("*/report.html"))-before
    if newer and os.name=="nt" and input("打开本次报告？[Y/n] ").strip().lower()!="n":
        os.startfile(str(max(newer,key=lambda p:p.stat().st_mtime_ns)))


if __name__=="__main__":
    launch()
