#!/usr/bin/env bash
# Serves the model on GPU 1 only, on a private port, inside tmux.
MODEL=${1:-qwen3:14b}
PORT=11500
tmux has-session -t ollama 2>/dev/null || tmux new -d -s ollama \
  "CUDA_VISIBLE_DEVICES=1 OLLAMA_HOST=127.0.0.1:$PORT OLLAMA_MODELS=$HOME/ollama/models OLLAMA_CONTEXT_LENGTH=16384 OLLAMA_NUM_PARALLEL=4 OLLAMA_MAX_LOADED_MODELS=1 $HOME/ollama/bin/ollama serve"
sleep 5
OLLAMA_HOST=127.0.0.1:$PORT ~/ollama/bin/ollama pull "$MODEL"
OLLAMA_HOST=127.0.0.1:$PORT ~/ollama/bin/ollama run "$MODEL" "Say OK" --verbose 2>&1 | tail -4
nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv
