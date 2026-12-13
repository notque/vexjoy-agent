# Colab lane: GPU jobs on the Ultra compute units

The Ultra plan includes 2,000 Colab compute units a month, rolling over for 90
days, for the plan manager only. Use them for batch GPU work this machine
cannot do: model fine-tunes, video-to-3D motion, open image, audio, and 3D
models, transcription, and GPU-heavy fits. Colab VMs are temporary: never serve
a site or keep state on one.

## Setup (once per machine)

1. Install the CLI: `pip install google-colab-cli` (or `uv tool install
   google-colab-cli`). Linux and macOS only.
2. Install gcloud, then sign in with the Ultra account:

   ```bash
   gcloud auth application-default login --no-launch-browser \
     --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
   ```

3. Check: `colab --auth=adc usage` prints the balance.

## Run a job

```bash
python3 scripts/colab_job.py job.py --gpu L4 --yes \
  --upload data.jsonl=/content/data.jsonl \
  --download /content/out/result.tgz=out/result.tgz \
  --max-minutes 90 --report run.json -- --epochs 3
```

- Without `--yes` it prints the plan and exits 3. Show it to the user before a
  long or large-GPU run.
- It runs `new`, `upload`, `exec`, `download`, then `stop` in a finally block,
  checks no session is left running (exit 6 if one is), and reports the
  balance before and after, the units used, and the sampled usage rate.
- `--gpu` accepts `T4`, `L4`, `G4`, `A100`, `H100`; omit it for CPU (free in
  testing). The script refuses other values, because the CLI silently turns
  them into A100.
- Uploads over 40 MB are split into pieces and rejoined on the VM before
  the job starts: the Colab upload API rejects files between 50 and 100 MB.
  Downloads have no such limit.
- Everything after `--` reaches the job as `sys.argv`. `--max-minutes` stops the VM even
  if the job hangs.

## Lessons from real runs

| Lesson | What to do |
|---|---|
| `HTTP 503 while allocating` means no GPU of that type is free, not a terms problem | `colab_job.py` retries 6 times, 2 minutes apart (`--retries`, `--retry-wait`); or pick another GPU |
| The VM keeps running when the local runner dies (killed for memory, closed terminal) | Run `colab_job.py --cleanup`: it stops every session a run recorded and did not clear. If the job is still useful, poll `colab --auth=adc ssh -s NAME -- 'test -s /content/out/x && echo READY'`, download, then stop |
| Rates (Dec 2026): L4 about 2.7 units an hour; CPU sessions 0 | Read the measured rate from each run report; `references/voice-lora.md` has fine-tune cost examples |
| Uploads near 100 MB fail with a 400 | Handled: uploads over 40 MB are split and rejoined |
| `colab` error text can include a URL with a runtime token | Handled: `colab_job.py` strips URLs from errors; don't paste raw CLI errors elsewhere |
| The balance lags the stop by seconds | Read `units_used` with `units_estimated_from_rate`; trust the larger |
| Colab warns `Error while fetching HF_TOKEN secret` | Harmless for public models; never pass a token with `--env` |
| A tool renames its outputs (SeedVR2 did) and a prefix match silently overwrote another file | Rename inputs to fixed-width indices before the job and map back by index |
| Printing the tail of a CLI's `--help` cut the option list, and a guessed model name exited with code 2 | Save `--help` to a file under `/content/out/` and download it |
| Measured image rounds: T4 SwinIR/ESRGAN about 0.06 units; L4 SeedVR2 3B 0.6 to 1.4 units | Cheap models on a T4; `references/image-upscale-climb.md` has the details |
| A detached run needs a completion signal | Start `colab_job.py` in the background and wait with `until [ -f report.json ] \|\| ! pgrep -f JOB; do sleep 30; done` |

## Writing the job script

- Print progress often (installs, downloads, each training step): the output
  streams back, and a silent job looks hung.
- Install packages inside the job (`subprocess.run([sys.executable, "-m",
  "pip", "install", ...])`). Prefer ungated models; never pass tokens with
  `--env`.
- Write results under `/content/out/` and download them with `--download`.
- Exit non-zero on failure: the exit code comes back as the job's result.
- Check results before you report them: a nonzero example count, a falling
  loss, a non-empty output file.

## Choosing a GPU

Pick the smallest GPU that fits the job. T4 (16 GB) handles inference and
small models; L4 (24 GB) handles 7B to 8B QLoRA fine-tunes and most video
models; A100 or H100 only when memory or time demands it. Rates differ per GPU
and change; read the measured rate from the run report, not from memory.

## Rules

- Colab is the user's own AI compute: uploading code and data to it is
  ordinary use, not third-party egress. Never upload secrets, credentials,
  `.env` files, or other people's personal data.
- Never leave a session running. After any failure, run `colab --auth=adc
  sessions` and stop what is listed.
- Report the units used from the run report.
