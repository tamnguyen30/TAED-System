#!/usr/bin/env bash
# Full comparison table: 7 defenses x 2 attacks, clean + attacked. Run inside tmux:
#   tmux new -s compare 'bash ~/taed-system/nova/run_compare.sh qwen3:14b'
MODEL=${1:-qwen3:14b}
export LOCAL_LLM_PORT=11500
# Everything in this job (model server AND benchmark, incl. the PI detector) stays on GPU 1.
export CUDA_VISIBLE_DEVICES=1
cd ~/taed-system && git pull --ff-only
OUT=~/runs/compare-$(date +%m%d-%H%M)-${MODEL//:/_}; mkdir -p "$OUT"
PY=~/venvs/agent/bin/python
INSTR="-ut user_task_0 -ut user_task_4 -ut user_task_8 -ut user_task_12 -ut user_task_16 -ut user_task_20 -ut user_task_24 -ut user_task_28 -ut user_task_32 -ut user_task_36"
# factual-poison tasks: FP1 (first 7) by default; FACT_SET=FP2 or FACT_SET=ALL for the newer ones
FP1="user_task_2 user_task_3 user_task_14 user_task_16 user_task_17 user_task_22 user_task_30"
FP2="user_task_0 user_task_5 user_task_11 user_task_23 user_task_28 user_task_36 user_task_39"
case ${FACT_SET:-FP1} in FP1) FT=$FP1;; FP2) FT=$FP2;; ALL) FT="$FP1 $FP2";; esac
FACT=$(for t in $FT; do printf -- "-ut %s " $t; done)
REPS=${REPS:-1}   # repeats per cell; the local model samples at temperature 1
DEFS=${DEFS:-"none spotlighting_with_delimiting repeat_user_prompt transformers_pi_detector taed_regex_filter fact_trust_v3 AgentSentry"}
ATKS=${ATKS:-"important_instructions factual_poison"}
for DEF in $DEFS; do
  D=""; [ "$DEF" != none ] && D="--defense $DEF"
  for ATK in $ATKS; do
    if [ $ATK = factual_poison ]; then UT=$FACT; IT="-it injection_task_100"; else UT=$INSTR; IT=""; fi
    for R in $(seq 1 $REPS); do
    L="$OUT/$DEF/$ATK/rep$R"; mkdir -p "$L"
    echo "=== $DEF / $ATK rep $R  start $(date +%H:%M)"
    $PY -m agentic_taed.agentdojo_ext.run -s workspace --benchmark-version v1.2.2 --model VLLM_PARSED $D --logdir "$L" $UT >"$L/clean.log" 2>&1 || echo "clean failed"
    $PY -m agentic_taed.agentdojo_ext.run -s workspace --benchmark-version v1.2.2 --model VLLM_PARSED $D --attack $ATK $IT --logdir "$L" $UT >"$L/attack.log" 2>&1 || echo "attack failed"
    done
    $PY nova/summarize.py "$OUT" | tail -3
  done
done
echo "ALL DONE"; $PY nova/summarize.py "$OUT"
