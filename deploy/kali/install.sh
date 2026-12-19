#!/usr/bin/env bash
set -euo pipefail

# Kali single-machine bootstrap. Run from the repository root:
#   sudo ./deploy/kali/install.sh

sudo apt-get update
sudo apt-get install -y \
  python3 python3-venv python3-pip python3-yaml \
  nmap ffuf gobuster sqlmap hydra netcat-openbsd \
  jq curl git

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install pyyaml

echo "installed. Next: export DEEPSEEK_API_KEY=... && ./deploy/kali/run.sh"
