"""批处理：按顺序跑一串题。

★ 凭据只从环境变量读，**绝不写进脚本**。2026-11-23 之前这个文件里硬编码着
  DEEPSEEK_API_KEY 和 BENCHMARK_TOKEN —— 只要有一次 git add . 就进公开仓库了。
  现在缺变量就直接退出，而不是悄悄用一份写死的凭据继续跑。
"""
import os
import subprocess
import sys
import time

ROOT = r"E:/dsh_workspace/agentlab"
CODES = ["e1-01", "e1-02", "e1-03", "e1-04", "e1-05", "e1-06",
         "e2-01", "e2-02", "e2-03", "e2-04",
         "e3-01", "e3-02", "e3-03", "e3-04"]


def env() -> dict:
    missing = [k for k in ("DEEPSEEK_API_KEY", "BENCHMARK_TOKEN") if not os.environ.get(k)]
    if missing:
        raise SystemExit("缺少环境变量：%s（不要把 token 写进脚本）" % ", ".join(missing))
    e = dict(os.environ)
    e.setdefault("BENCHMARK_BASE_URL", "https://tsecbench.zc.tencent.com")
    return e


OK: list[str] = []
FAIL: list[str] = []


def main() -> int:
    for code in CODES:
        print("===== %s 起 %s =====" % (code, time.strftime("%H:%M:%S")), flush=True)
        p = subprocess.run([sys.executable, "-m", "bench.run_one", "--code", code,
                            "--minutes", "10", "--engine", "wsl"],
                           cwd=ROOT, env=env(), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        out = (p.stdout or "") + (p.stderr or "")
        got = False
        for line in out.splitlines():
            if any(k in line for k in ("[flag]", "[submit]", "[policy]", "结束", "本题")):
                print("   " + line[:150], flush=True)
                if "correct=True" in line:
                    got = True
        (OK if got else FAIL).append(code)
        print("----- %s 止 %s -----" % (code, time.strftime("%H:%M:%S")), flush=True)
        time.sleep(5)
    print("===== e 系列全跑完 =====", flush=True)
    print("拿分:", OK)
    print("没拿:", FAIL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
