#!/usr/bin/env bash
# One-time setup on nova. Everything goes in your home folder; no sudo.
set -euo pipefail
cd ~
echo "== internet check"; curl -fsSI https://pypi.org >/dev/null && echo ok

echo "== uv (Python manager)"
[ -x ~/.local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=~/.local/bin:$PATH

echo "== code"
[ -d ~/taed-system ] || git clone -b research/agentic-taed https://github.com/tamnguyen30/taed-system ~/taed-system
git -C ~/taed-system pull --ff-only

echo "== Python env"
uv venv --python 3.12 ~/venvs/agent
VIRTUAL_ENV=~/venvs/agent uv pip install 'agentdojo[transformers]==0.1.35' 'openai==3.46.0' pyyaml

echo "== AgentSentry into AgentDojo"
rm -rf /tmp/agentsentry-$USER
git clone --depth 1 https://github.com/CyberGuardianAI/AgentSentry /tmp/agentsentry-$USER
AP=$(~/venvs/agent/bin/python -c "import agentdojo.agent_pipeline as a, os; print(os.path.dirname(a.__file__))")
cp /tmp/agentsentry-$USER/{pi_detector.py,agentsentry_profiles.py,agentsentry_integration.py,google_llm.py} "$AP"/

echo "== Ollama (user install, no root)"
if [ ! -x ~/ollama/bin/ollama ]; then
  mkdir -p ~/ollama
  curl -fL https://ollama.com/download/ollama-linux-amd64.tgz | tar -xz -C ~/ollama
fi
~/ollama/bin/ollama --version || true
echo "SETUP DONE"
