#!/usr/bin/env bash
# Merge LoRA adapter and export GGUF for Ollama (run after train_lora.py).
set -euo pipefail
BASE_MODEL="${BASE_MODEL:-Qwen/Qwen2.5-7B-Instruct}"
ADAPTER_PATH="${ADAPTER_PATH:-./output/clinx-lora-adapter}"
OUTPUT_GGUF="${OUTPUT_GGUF:-./clinx-qwen7b-q4.gguf}"

echo "Merge adapter and export GGUF — use HuggingFace llama.cpp convert scripts or"
echo "Unsloth export on Colab. Place resulting file at: ${OUTPUT_GGUF}"
echo "Then: ollama create clinx-extractor -f Modelfile"
