# Clinx LoRA Fine-Tuning

Train a custom **`clinx-extractor`** Ollama model from validated corrections.

## Prerequisites

- **50+ validated documents** (mix of patient reports and discharge summaries)
- Ollama installed on host with base model: `ollama pull qwen2.5:7b-instruct`

## Step 1 — Export training data

From repo root (with Docker stack running):

```powershell
docker compose exec api python -m scripts.export_training_data -o /tmp/clinx_train.jsonl
docker compose cp api:/tmp/clinx_train.jsonl ./training/data/clinx_train.jsonl
```

Output format: chat JSONL with system prompt, document text, and gold corrected JSON.

**PHI warning:** training files contain clinical text. Keep `training/data/` local and add to `.gitignore`.

## Step 2 — Fine-tune

### Recommended: Google Colab (free T4)

1. Upload `training/data/clinx_train.jsonl` to Colab
2. Install: `transformers peft datasets trl bitsandbytes accelerate`
3. Run `training/train_lora.py` (copy script into notebook or clone repo)
4. Export merged model to GGUF using Unsloth or llama.cpp convert
5. Download `clinx-qwen7b-q4.gguf` into `training/`

### Local (AMD Vega 64 / CPU overnight)

```powershell
pip install transformers peft datasets trl accelerate
python training/train_lora.py --data training/data/clinx_train.jsonl
```

Local GPU QLoRA on Vega 64 is slow/unreliable on Windows; CPU works but expect hours.

## Step 3 — Register with Ollama

Place GGUF at `training/clinx-qwen7b-q4.gguf`, then:

```powershell
cd training
ollama create clinx-extractor -f Modelfile
```

Update `.env`:

```env
LLM_MODEL=clinx-extractor
```

Restart worker: `docker compose restart worker`

## Step 4 — Compare quality

```powershell
curl http://localhost:8000/metrics/extraction-quality
```

Compare `correction_rate` and `avg_confidence` for `qwen2.5:7b-instruct` vs `clinx-extractor:lora-v1`.
