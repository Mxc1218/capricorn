# Kali 单机运行

目标：Agent、工具、UI、traces 全部在同一台 Kali VM，不再走宿主机 + WSL + Gateway。

## 1. 共享目录

VMware 已把宿主机的 E:\dsh_workspace\boxes 挂到 Kali：

```
/mnt/hgfs/boxes
```

把仓库放到共享目录，或在 Kali 里复制到 /opt：

```
sudo mkdir -p /opt/capricorn
sudo cp -a /mnt/hgfs/boxes/capricorn/. /opt/capricorn/
cd /opt/capricorn
```

## 2. 安装

```
sudo ./deploy/kali/install.sh
```

## 3. 运行

```
export DEEPSEEK_API_KEY=...
export MINLOOP_TARGET=10.10.10.7
export MINLOOP_MACHINE=Moonraker
export MINLOOP_GOAL='root flag'
./deploy/kali/run.sh
```

然后打开：

```
http://<Kali-IP>:8000/
```

## 4. 一个窗口里看全过程

```
tmux new -s capricorn
# pane 1
./deploy/kali/run.sh
# pane 2
htop
# pane 3
tcpdump -i eth0 -nn
# pane 4
tail -f bench/vulnhub10/moonraker/traces/*.jsonl
```

## 5. 说明

- UI 是现有 viz 前端，读同一个 bench/vulnhub10；
- Agent 直接在本机 subprocess 调 nmap/ffuf/sqlmap；
- 不再需要 GATEWAY_URL；
- 每次测评前给 Kali 打快照，结束后回滚；
- AGENTLAB_SHELL=sh，避免走 WSL 分支；
- 第一次跑先确认能访问靶机网段。
