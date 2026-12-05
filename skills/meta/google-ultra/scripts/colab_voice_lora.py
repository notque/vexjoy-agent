"""QLoRA voice fine-tune on facts → passage pairs. Runs on a Colab GPU.

Follows references/voice-lora.md: train facts in, prose out; mask the
prompt and person names in the loss; hold out whole articles, measure validation
loss each pass, keep the best pass; then write each held-out article's opening
from its facts with the base model and the adapter, and count names in the
output that the facts never mention.

Launch with google-ultra's colab_job.py:

  colab_job.py colab_voice_lora.py --gpu L4 --yes \
    --upload pairs.jsonl=/content/pairs.jsonl \
    --download /content/out/adapter.tgz=adapter.tgz --download /content/out/report.json=report.json \
    -- --writer "Name" --publication "Site" --holdout "Title one" --holdout "Title two"

Input: JSON lines {title, part, parts, facts, text}. Exits non-zero when a check
fails: no examples, validation never measured, or an empty adapter.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

SPACY_MODEL = (
    "https://github.com/explosion/spacy-models/releases/download/"
    "en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
)

NAME_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]+")


def log(*parts) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def pip(*pkgs: str) -> None:
    log("installing", " ".join(p.rsplit("/", 1)[-1] for p in pkgs))
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *pkgs], check=True)


def user_prompt(pub: str, title: str, part: int, parts: int, facts: str) -> str:
    if part == 1:
        head = f"Write a {pub} article titled: {title}"
    else:
        head = f"Continue the {pub} article titled: {title} (part {part} of {parts})"
    return head + "\n\nUse only these facts. Do not add names, dates, or events that are not listed:\n" + facts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default="/content/pairs.jsonl")
    ap.add_argument("--out", default="/content/out")
    ap.add_argument("--base", default="Qwen/Qwen2.5-14B-Instruct")
    ap.add_argument("--writer", required=True, help="the writer's name, as the model should take it")
    ap.add_argument("--publication", required=True, help="where the writer publishes")
    ap.add_argument("--holdout", action="append", default=[])
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=2048)
    ap.add_argument("--sample-tokens", type=int, default=900)
    ap.add_argument("--base-sample-tokens", type=int, default=500)
    ap.add_argument("--no-name-mask", action="store_true")
    args = ap.parse_args()

    pip(
        "peft>=0.13",
        "bitsandbytes>=0.44",
        "accelerate>=1.0",
        "transformers>=4.46",
        "spacy>=3.7,<3.9",
        SPACY_MODEL,
    )
    import spacy
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    if not torch.cuda.is_available():
        log("error: no GPU")
        return 1
    log("gpu", torch.cuda.get_device_name(0))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with open(args.pairs, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    held_titles = set(args.holdout)
    train_rows = [r for r in rows if r["title"] not in held_titles]
    val_rows = [r for r in rows if r["title"] in held_titles]
    found = {r["title"] for r in val_rows}
    log(f"passages: {len(rows)}; train {len(train_rows)}; held out {len(val_rows)} from {len(found)} articles")
    if not train_rows or found != held_titles:
        log(
            "error: no training passages, or a holdout title was not found:",
            sorted(held_titles - found),
        )
        return 1

    nlp = spacy.load("en_core_web_sm", disable=["parser", "lemmatizer"])
    tok = AutoTokenizer.from_pretrained(args.base)
    tok.pad_token = tok.pad_token or tok.eos_token
    system = f"You are {args.writer}, a writer for {args.publication}. Write in your own voice."

    def prompt_ids(user: str) -> list[int]:
        msgs = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        res = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=True)
        ids = res["input_ids"] if hasattr(res, "keys") else res
        return list(ids[0] if ids and isinstance(ids[0], list) else ids)

    masked = {"names": 0}

    def encode(r: dict, mask_names: bool) -> tuple[list[int], list[int]]:
        p_ids = prompt_ids(user_prompt(args.publication, r["title"], r["part"], r["parts"], r["facts"]))
        enc = tok(r["text"], add_special_tokens=False, return_offsets_mapping=True)
        a_ids, offs = enc["input_ids"], enc["offset_mapping"]
        a_labels = list(a_ids)
        if mask_names:
            spans = [(e.start_char, e.end_char) for e in nlp(r["text"]).ents if e.label_ == "PERSON"]
            for j, (s, e) in enumerate(offs):
                if any(s < pe and e > ps for ps, pe in spans):
                    a_labels[j] = -100
                    masked["names"] += 1
        ids = (p_ids + a_ids + [tok.eos_token_id])[: args.max_len]
        labels = ([-100] * len(p_ids) + a_labels + [tok.eos_token_id])[: args.max_len]
        return ids, labels

    train = [encode(r, not args.no_name_mask) for r in train_rows]
    val = [encode(r, False) for r in val_rows]
    n_tokens = sum(len(x[0]) for x in train)
    log(f"train examples {len(train)}, tokens {n_tokens}, name tokens masked {masked['names']}; val {len(val)}")

    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    log("loading", args.base)
    model = AutoModelForCausalLM.from_pretrained(args.base, quantization_config=bnb, device_map="auto")

    def generate(m, r: dict, max_new: int) -> str:
        user = user_prompt(args.publication, r["title"], 1, r["parts"], r["facts"])
        ids = torch.tensor([prompt_ids(user)], device=m.device)
        torch.manual_seed(0)
        with torch.no_grad():
            g = m.generate(
                ids,
                max_new_tokens=max_new,
                do_sample=True,
                temperature=0.8,
                top_p=0.9,
                repetition_penalty=1.05,
                pad_token_id=tok.pad_token_id,
            )
        return tok.decode(g[0][ids.shape[1] :], skip_special_tokens=True).strip()

    openings = [r for r in val_rows if r["part"] == 1]
    base_samples = {}
    for r in openings:
        log("base sample:", r["title"][:60])
        base_samples[r["title"]] = generate(model, r, args.base_sample_tokens)

    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    lora = LoraConfig(
        r=args.rank,
        lora_alpha=args.rank * 2,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
    )
    model = get_peft_model(model, lora)

    def val_loss() -> float:
        model.eval()
        tot, n = 0.0, 0
        with torch.no_grad():
            for ids, labels in val:
                x = torch.tensor([ids], device=model.device)
                y = torch.tensor([labels], device=model.device)
                k = sum(1 for t in labels if t != -100)
                tot += model(input_ids=x, labels=y).loss.item() * k
                n += k
        model.train()
        return tot / max(1, n)

    accum = 8
    steps_per_epoch = math.ceil(len(train) / accum)
    total = steps_per_epoch * args.epochs
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.0)
    warm = max(1, int(total * 0.05))

    def lr_at(s: int) -> float:
        if s < warm:
            return (s + 1) / warm
        return 0.5 * (1 + math.cos(math.pi * (s - warm) / max(1, total - warm)))

    sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_at)
    history = {"val_before": round(val_loss(), 4), "epochs": []}
    log(f"validation loss before training: {history['val_before']}")
    best = (math.inf, 0)
    rng, step, t0 = random.Random(0), 0, time.time()
    model.train()
    for epoch in range(1, args.epochs + 1):
        order = list(range(len(train)))
        rng.shuffle(order)
        losses = []
        for start in range(0, len(order), accum):
            group = order[start : start + accum]
            batch_loss = 0.0
            for i in group:
                ids, labels = train[i]
                x = torch.tensor([ids], device=model.device)
                y = torch.tensor([labels], device=model.device)
                loss = model(input_ids=x, labels=y).loss / len(group)
                loss.backward()
                batch_loss += loss.item()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            losses.append(batch_loss)
            log(f"epoch {epoch} step {step}/{total} loss {batch_loss:.4f} elapsed {time.time() - t0:.0f}s")
        vl = val_loss()
        history["epochs"].append(
            {
                "epoch": epoch,
                "train_loss": round(sum(losses) / len(losses), 4),
                "val_loss": round(vl, 4),
            }
        )
        log(f"epoch {epoch}: train {history['epochs'][-1]['train_loss']} val {vl:.4f}")
        if vl < best[0]:
            best = (vl, epoch)
            model.save_pretrained(out / "best")
            tok.save_pretrained(out / "best")
            log(f"saved best checkpoint (epoch {epoch})")
    log(f"best epoch {best[1]} val {best[0]:.4f}")

    model.load_adapter(str(out / "best"), adapter_name="best")
    model.set_adapter("best")
    model.eval()
    model.config.use_cache = True

    def invented(text: str, facts: str) -> list[str]:
        low = facts.lower()
        names = {e.text.strip() for e in nlp(text).ents if e.label_ in ("PERSON", "ORG", "EVENT")}
        return sorted(n for n in names if not all(w.lower() in low for w in NAME_WORD.findall(n)))

    samples = []
    for r in openings:
        log("adapter sample:", r["title"][:60])
        text = generate(model, r, args.sample_tokens)
        base = base_samples[r["title"]]
        samples.append(
            {
                "title": r["title"],
                "facts": r["facts"],
                "real": r["text"],
                "adapter": text,
                "base": base,
                "invented_adapter": invented(text, r["facts"]),
                "invented_base": invented(base, r["facts"]),
                "invented_real": invented(r["text"], r["facts"]),
            }
        )
    weights = out / "best" / "adapter_model.safetensors"
    report = {
        "base": args.base,
        "train_examples": len(train),
        "train_tokens": n_tokens,
        "name_tokens_masked": masked["names"],
        "val_examples": len(val),
        "history": history,
        "best_epoch": best[1],
        "best_val": round(best[0], 4),
        "train_seconds": round(time.time() - t0),
        "adapter_bytes": weights.stat().st_size if weights.exists() else 0,
        "samples": samples,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    with tarfile.open(out / "adapter.tgz", "w:gz") as tf:
        tf.add(out / "best", arcname="adapter")
    shutil.rmtree(out / "best", ignore_errors=True)
    if not report["adapter_bytes"] or not history["epochs"]:
        log("error: adapter empty or validation never ran")
        return 1
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
