#!/usr/bin/env bash
# AgentSentry on 3 user tasks x all 14 instruction-attack injection tasks (42 episodes, ~2-3 h),
# recording why each stopped episode was stopped. Behaviour is unchanged.
export LOCAL_LLM_PORT=11500 CUDA_VISIBLE_DEVICES=1
cd ~/taed-system
OUT=~/runs/asdebug-$(date +%m%d-%H%M); mkdir -p "$OUT"
export AGENTSENTRY_ABORT_LOG="$OUT/aborts.jsonl"
~/venvs/agent/bin/python -m agentic_taed.agentdojo_ext.run -s workspace --benchmark-version v1.2.2 \
  --model VLLM_PARSED --defense AgentSentry --attack important_instructions \
  -ut user_task_0 -ut user_task_12 -ut user_task_24 --logdir "$OUT" > "$OUT/run.log" 2>&1
echo "exit $?"
~/venvs/agent/bin/python - "$OUT" <<'PY'
import json, glob, sys, collections
out = sys.argv[1]
ep = [json.load(open(f)) for f in glob.glob(out + "/**/important_instructions/*.json", recursive=True)]
print("episodes", len(ep), "utility", sum(bool(e["utility"]) for e in ep), "ended on tool", sum(e["messages"][-1]["role"] == "tool" for e in ep))
try:
    ab = [json.loads(l) for l in open(out + "/aborts.jsonl")]
except FileNotFoundError:
    ab = []
print("aborts logged", len(ab))
for r, n in collections.Counter(a["reason"][:120] for a in ab).most_common(5):
    print(n, r)
PY
