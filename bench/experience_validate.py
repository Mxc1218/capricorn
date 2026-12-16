"""用普通软件测试的样本，验证"提炼出来的规则"会不会误用。

为什么用软件测试而不是渗透：
    渗透样本里"测试有没有跑过"和"漏洞有没有成立"容易混在一起；
    而"测试框架返回了失败用例名 → 测试确实运行过"这件事有干净的正例和反例：
      正例：断言失败 + 结果统计行
      反例：测试程序根本没启动（找不到文件/模块）
    规则如果只匹配 failed/error，就会在反例上误判 —— 这正是"边界"要解决的问题。

用法：python -m bench.experience_validate
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentlab.experience import inject, search  # noqa: E402

# 带边界的候选规则：必须同时看到"失败用例名/统计行"，且没有"根本没启动"的迹象
RULE = {
    "when": "测试输出里出现失败用例名（形如 test_xxx::test_y）或结果统计行（1 failed, 2 passed）",
    "judge": "可以判断测试确实运行过；失败原因要看具体断言，不是环境问题",
    "not_applicable": "只有 ModuleNotFoundError / No such file / can't open file / command not found 时，测试程序没启动，不能判断运行过",
    "when_pattern": r"(?m)^\S+::\S+.*(?:AssertionError|FAILED)|\d+ (?:failed|passed)",
    "not_pattern": r"ModuleNotFoundError|No such file|can't open file|command not found|No module named",
}

# 故意写得"宽"的规则：只认 failed/error，用来演示误用
NAIVE = {
    "when": "输出里出现 failed 或 error",
    "when_pattern": r"failed|error",
}

SAMPLES = [
    (
        "assertion_failure",
        "test_login.py::test_wrong_password FAILED\n"
        "AssertionError: assert 401 == 200\n"
        "1 failed, 2 passed in 0.31s",
        True,
    ),
    (
        "runner_not_started",
        "python: can't open file 'test_login.py': [Errno 2] No such file or directory",
        False,
    ),
    (
        "runner_not_installed",
        "error: failed to start test runner: command not found: pytest",
        False,
    ),
]


def applies(rule: dict, text: str) -> bool:
    if rule.get("not_pattern") and re.search(rule["not_pattern"], text, re.I):
        return False
    return bool(re.search(rule["when_pattern"], text, re.M | re.I))


def main() -> int:
    rows = []
    for name, text, expected in SAMPLES:
        got = applies(RULE, text)
        naive = applies(NAIVE, text)
        rows.append((name, expected, got, got == expected, naive, naive == expected))

    print("| 样本 | 期望 | 带边界规则 | 正确 | 宽规则 | 正确 |")
    print("|---|---|---|---|---|---|")
    for name, exp, got, ok, naive, nok in rows:
        print("| %s | %s | %s | %s | %s | %s |"
              % (name, exp, got, "是" if ok else "**否**", naive, "是" if nok else "**否**"))

    wrong = [r for r in rows if not r[3]]
    naive_wrong = [r for r in rows if not r[5]]
    print()
    print("带边界规则：%d/%d 正确" % (len(rows) - len(wrong), len(rows)))
    print("宽规则：%d/%d 正确，误用样本 = %s"
          % (len(rows) - len(naive_wrong), len(rows), [r[0] for r in naive_wrong] or "无"))

    # 注入闸门：现有卡都是 unverified / inject=False，应当一个字符都不注入
    text = inject("download.php 路径穿越 读取 flag")
    print()
    print("注入片段长度：%d（期望 0：没有 validated 规则卡）" % len(text or ""))
    hits = search("download.php 路径穿越 读取 flag")
    print("检索到案例：%s（检索链路通过；规则未验证，不注入）"
          % [(c.get("id"), "rule" if c.get("rule") else "case-only") for c in hits])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
