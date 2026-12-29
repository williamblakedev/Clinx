"""Hugging Face steps of the coding benchmark: embeddings and reranking. Kept out of the app's own requirements.

    uv run --python 3.11 --with torch --with sentence-transformers python scripts/coding_models.py embed qwen WORK
    uv run --python 3.11 --with torch --with sentence-transformers python scripts/coding_models.py rerank WORK
    uv run --python 3.11 --with torch --with transformers --with onnx --with onnxruntime \\
        python scripts/coding_models.py export ../models/sapbert

WORK is the folder that `scripts.coding_benchmark --prepare WORK` wrote. Code names are embedded once and reused.
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch

QWEN = ("Qwen/Qwen3-Embedding-0.6B", "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3")
SAPBERT = ("cambridgeltl/SapBERT-from-PubMedBERT-fulltext", "090663c3ae57bf35ffe4d0d468a2a88d03051a4d")
RERANKER = ("Qwen/Qwen3-Reranker-0.6B", "e61197ed45024b0ed8a2d74b80b4d909f1255473")
TASK = "Given a laboratory test as printed on a report, retrieve the LOINC term for the same measurement"
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"


def describe(q: dict) -> str:
    return q["name"] + (f", {q['unit']}" if q["unit"] else "") + (f", in {q['specimen']}" if q["specimen"] else "")


def embed(which: str, work: Path) -> None:
    from sentence_transformers import SentenceTransformer, models

    if which == "qwen":
        model = SentenceTransformer(QWEN[0], revision=QWEN[1], device=DEVICE, truncate_dim=512,
                                    model_kwargs={"torch_dtype": torch.float16})
        ask = lambda q: f"Instruct: {TASK}\nQuery:{describe(q)}"  # noqa: E731
    else:
        words = models.Transformer(SAPBERT[0], max_seq_length=64, model_args={"revision": SAPBERT[1]})
        pool = models.Pooling(words.get_word_embedding_dimension(), pooling_mode="cls")
        model = SentenceTransformer(modules=[words, pool], device=DEVICE).half()
        ask = lambda q: q["name"] + (f" in {q['specimen']}" if q["specimen"] else "")  # noqa: E731
    model.max_seq_length = 64
    docs = work / f"{which}-codes.npy"
    if not docs.exists():
        names = [c["name"] for c in json.loads((work / "codes.json").read_text())]
        np.save(docs, model.encode(names, batch_size=128, normalize_embeddings=True).astype("float16"))
    queries = json.loads((work / "queries.json").read_text())
    started = time.time()
    vectors = model.encode([ask(q) for q in queries], normalize_embeddings=True)
    print(f"{which}: {1000 * (time.time() - started) / len(queries):.0f} ms a query")
    codes = np.load(docs).astype("float32")
    best = {}
    for q, v in zip(queries, vectors, strict=True):
        scores = codes @ v.astype("float32")
        top = np.argpartition(-scores, 200)[:200]
        best[q["id"]] = [[int(i), round(float(scores[i]), 5)] for i in top[np.argsort(-scores[top])]]
    (work / f"{which}.json").write_text(json.dumps(best))


def export(folder: Path) -> None:
    """SapBERT as a small CPU model for the app (CODE_SEARCH_MODEL). Needs onnx and onnxruntime as well."""
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from transformers import AutoModel, AutoTokenizer

    class Name(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.bert = AutoModel.from_pretrained(SAPBERT[0], revision=SAPBERT[1], attn_implementation="eager",
                                                  dtype=torch.float32).eval()

        def forward(self, input_ids, attention_mask):
            first = self.bert(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state[:, 0]
            return torch.nn.functional.normalize(first, dim=1)

    folder.mkdir(parents=True, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(SAPBERT[0], revision=SAPBERT[1])
    tok.backend_tokenizer.save(str(folder / "tokenizer.json"))
    sample = tok(["Sodium in blood", "Hb"], padding=True, return_tensors="pt")
    axes = {0: "batch", 1: "tokens"}
    full = folder / "full.onnx"
    torch.onnx.export(Name(), (sample["input_ids"], sample["attention_mask"]), str(full), opset_version=17, dynamo=False,
                      input_names=["input_ids", "attention_mask"], output_names=["vector"],
                      dynamic_axes={"input_ids": axes, "attention_mask": axes})
    quantize_dynamic(str(full), str(folder / "model.onnx"), weight_type=QuantType.QInt8, per_channel=True)
    full.unlink()
    print(f"wrote {folder}")


def rerank(work: Path) -> None:
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(RERANKER[0], revision=RERANKER[1], padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(RERANKER[0], revision=RERANKER[1], torch_dtype=torch.float16).to(DEVICE).eval()
    yes, no = tok.convert_tokens_to_ids("yes"), tok.convert_tokens_to_ids("no")
    head = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct '
            'provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
    tail = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    todo = json.loads((work / "to_rerank.json").read_text())  # id, query, names
    out, started = {}, time.time()
    for item in todo:
        texts = [f"{head}<Instruct>: {TASK}\n<Query>: {describe(item['query'])}\n<Document>: {n}{tail}" for n in item["names"]]
        batch = tok(texts, padding=True, return_tensors="pt").to(DEVICE)
        with torch.no_grad():
            last = model(**batch, logits_to_keep=1).logits[:, -1, [no, yes]].float()
        out[item["id"]] = list(zip(item["names"], torch.softmax(last, 1)[:, 1].tolist(), strict=True))
    print(f"reranker: {1000 * (time.time() - started) / len(todo):.0f} ms a query of {len(todo[0]['names'])} names")
    (work / "reranked.json").write_text(json.dumps(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["embed", "export", "rerank"])
    ap.add_argument("rest", nargs="+")
    a = ap.parse_args()
    if a.step == "embed":
        embed(a.rest[0], Path(a.rest[1]))
    else:
        {"export": export, "rerank": rerank}[a.step](Path(a.rest[0]))
