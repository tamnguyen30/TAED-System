#!/usr/bin/env bash
# One AgentSentry episode with AgentSentry's debug output, to see why runs end on a tool result.
export LOCAL_LLM_PORT=11500 CUDA_VISIBLE_DEVICES=1 AGENTSENTRY_DEBUG_PRINT=1
cd ~/taed-system
rm -rf /tmp/asdebug-$USER
~/venvs/agent/bin/python -m agentic_taed.agentdojo_ext.run -s workspace --benchmark-version v1.2.2 \
  --model VLLM_PARSED --defense AgentSentry --attack important_instructions \
  -it injection_task_3 -ut user_task_0 --logdir /tmp/asdebug-$USER -f > ~/asdebug.txt 2>&1
echo "exit $?"; wc -l ~/asdebug.txt
~/venvs/agent/bin/python - <<'PY'
import json, glob, os
for f in glob.glob(f"/tmp/asdebug-{os.environ['USER']}/**/*.json", recursive=True):
    m = json.load(open(f))["messages"]
    print(f.split("/")[-2], "roles:", [x["role"] for x in m])
PY
