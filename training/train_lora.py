"""
QLoRA fine-tuning scaffold for Clinx clinical extraction.

Requires: pip install transformers peft datasets bitsandbytes accelerate trl
Run from repo root after exporting JSONL:
  python training/train_lora.py --data training/data/clinx_train.jsonl

For AMD Vega 64 / Windows: prefer Google Colab (free T4) for training,
then download GGUF and register with Ollama (see training/README.md).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="training/data/clinx_train.jsonl")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-7B-Instruct")
    parser.add_argument("--output", default="training/output/clinx-lora-adapter")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--max-samples", type=int, default=0)
    args = parser.parse_args()

    data_path = Path(args.data)
    if not data_path.exists():
        raise SystemExit(
            f"No training data at {data_path}. Run:\n"
            "  docker compose exec api python -m scripts.export_training_data"
        )

    rows = load_jsonl(data_path)
    if args.max_samples:
        rows = rows[: args.max_samples]
    if len(rows) < 10:
        print(f"Warning: only {len(rows)} examples — recommend 50+ before fine-tuning.")

    try:
        from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments
        from peft import LoraConfig, get_peft_model
        from trl import SFTTrainer
        from datasets import Dataset
    except ImportError as exc:
        raise SystemExit(
            "Install training deps: pip install transformers peft datasets bitsandbytes accelerate trl"
        ) from exc

    texts = []
    for row in rows:
        msgs = row["messages"]
        text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in msgs)
        texts.append({"text": text})

    dataset = Dataset.from_list(texts)
    tokenizer = AutoTokenizer.from_pretrained(args.base_model, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        device_map="auto",
        trust_remote_code=True,
    )
    lora = LoraConfig(r=16, lora_alpha=32, target_modules="all-linear", task_type="CAUSAL_LM")
    model = get_peft_model(model, lora)

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    trainer = SFTTrainer(
        model=model,
        train_dataset=dataset,
        processing_class=tokenizer,
        args=TrainingArguments(
            output_dir=str(out),
            num_train_epochs=args.epochs,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=4,
            learning_rate=2e-4,
            logging_steps=10,
            save_steps=100,
            fp16=True,
        ),
    )
    trainer.train()
    model.save_pretrained(out)
    tokenizer.save_pretrained(out)
    print(f"Adapter saved to {out}. Export GGUF then: ollama create clinx-extractor -f training/Modelfile")


if __name__ == "__main__":
    main()
