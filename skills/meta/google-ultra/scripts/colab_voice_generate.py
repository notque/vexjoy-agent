"""Generate articles with a trained voice LoRA adapter. Runs on a Colab GPU.

Launch with google-ultra's colab_job.py: upload the adapter .tgz and a prompts
JSON file ([{"title": ..., "facts": "..." or ""}]), download /content/out/generated.json.

  colab_job.py colab_voice_generate.py --gpu L4 --yes \
    --upload adapter.tgz=/content/adapter.tgz --upload prompts.json=/content/prompts.json \
    --download /content/out/generated.json=generated.json -- --writer "Name" --publication "Site"
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path


def log(*parts) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", default="/content/adapter.tgz")
    ap.add_argument("--prompts", default="/content/prompts.json")
    ap.add_argument("--out", default="/content/out/generated.json")
    ap.add_argument("--base", default="Qwen/Qwen2.5-14B-Instruct")
    ap.add_argument("--writer", required=True, help="the writer's name, as the model should take it")
    ap.add_argument("--publication", required=True, help="where the writer publishes")
    ap.add_argument("--max-tokens", type=int, default=1200)
    ap.add_argument("--temperature", type=float, default=0.8)
    args = ap.parse_args()

    log("installing peft, bitsandbytes, accelerate")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "peft>=0.13", "bitsandbytes>=0.44",
                    "accelerate>=1.0", "transformers>=4.46"], check=True)  # fmt: skip
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    with tarfile.open(args.adapter) as tf:
        tf.extractall("/content/adapter_x", filter="data")
    adapter_dir = next(Path("/content/adapter_x").rglob("adapter_config.json")).parent
    with open(args.prompts, encoding="utf-8") as fh:
        prompts = json.load(fh)
    log(f"prompts: {len(prompts)}; loading {args.base}")
    tok = AutoTokenizer.from_pretrained(args.base)
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.bfloat16)  # fmt: skip
    model = AutoModelForCausalLM.from_pretrained(args.base, quantization_config=bnb, device_map="auto")
    model = PeftModel.from_pretrained(model, str(adapter_dir))
    model.eval()
    system = f"You are {args.writer}, a writer for {args.publication}. Write in your own voice."
    results = []
    for i, p in enumerate(prompts, 1):
        user = f"Write a {args.publication} article titled: {p['title']}"
        if p.get("facts"):
            user += "\n\nUse only these facts. Do not add names, dates, or events that are not listed:\n" + p["facts"]
        out = tok.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            add_generation_prompt=True,
            tokenize=True,
        )
        ids = out["input_ids"] if hasattr(out, "keys") else out
        ids = torch.tensor([list(ids)], device=model.device)
        log(f"generating {i}/{len(prompts)}: {p['title']}")
        torch.manual_seed(i)
        with torch.no_grad():
            gen = model.generate(ids, max_new_tokens=args.max_tokens, do_sample=True, temperature=args.temperature,
                                 top_p=0.9, repetition_penalty=1.05, pad_token_id=tok.eos_token_id)  # fmt: skip
        text = tok.decode(gen[0][ids.shape[1] :], skip_special_tokens=True).strip()
        log(f"  {len(text.split())} words")
        results.append({**p, "text": text})
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False))
    if not results or not all(r["text"] for r in results):
        log("error: empty generation")
        return 1
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
