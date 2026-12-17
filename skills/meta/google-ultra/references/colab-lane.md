# Colab lane: GPU jobs on the Ultra compute units

The Ultra plan includes 2,000 Colab compute units a month, rolling over for 90
days, for the plan manager only. Use them for batch GPU work this machine
cannot do: model fine-tunes, video-to-3D motion, open image, audio, and 3D
models, transcription, and GPU-heavy fits. Colab VMs are temporary: never serve
a site or keep state on one.

## Setup (once per machine)

1. Install the CLI: `pip install google-colab-cli` (or `uv tool install
   google-colab-cli`). Works on Linux, macOS, and Windows (tested from Git
   Bash; see the Windows lessons below).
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
| The upload API returns occasional `500 Server Error` on one piece (Dec 2026: twice in a row on a 2.7 GB dataset) | Handled: each piece is retried 4 times, 20 s apart. Still shrink big datasets first (see "Training a vision model") |
| Windows: detached jobs died at once with exit 1 and no log, because the launcher ran `cd \content` | Fixed (Dec 2026). If a detached job ever exits 1 with an empty log, add `--download /content/colab_job.txt=vm.log` and read it |
| Git Bash rewrites `--upload a=/content/a` into `a=C:/Program Files/Git/content/a`, so the job never finds its data | Handled: VM paths under the Git folder are repaired with a note; other Windows-looking VM paths are refused. Setting `MSYS_NO_PATHCONV=1` avoids the rewrite |
| Windows: job logs with emoji (Ultralytics prints them) crashed the CLI and this script on the cp1252 console | Handled: child processes run with UTF-8 and output decodes with replacement |
| `colab download` of a `.py` file returns notebook JSON, not the source | The job runs on the VM as `/content/colab_job.src` and logs to `/content/colab_job.txt`; download those names when debugging |
| A pipeline change on a GPU run can fail after 15 minutes of upload | Prove the whole path first on a free CPU session (omit `--gpu`) with a tiny dataset and `--detach --poll-seconds 15`: it costs 0 units and takes about 2 minutes |

## Training a vision model (Ultralytics YOLO)

Measured on a 25-keypoint pose model trained on rendered game frames (Dec 2026).

- **Pack the dataset small.** Images at 1280x720 and JPEG quality 75 run about
  140 KB each; 12.7k images made a 1.8 GB tar that uploaded in about 15
  minutes. At quality 88 it was 2.7 GB and the upload failed. Use a plain `tar`
  (JPEGs don't compress further) and leave out check images.
- **Extract and repoint on the VM.** The job untars `/content/ds.tgz`, rewrites
  `path:` in `data.yaml` to the extracted folder, then calls `model.train(...)`.
- **Bound training by time, not epochs.** Pass Ultralytics `time=` (hours) so
  training ends, validates, and saves `best.pt` before `--max-minutes` stops the
  VM. Set `--max-minutes` to upload time + training hours + 20 minutes.
- **Throughput on an L4:** `yolo26m-pose` at `imgsz=1280`, `batch=16` used 21
  of 24 GB and ran 1.3 batches a second: about 18 minutes per epoch on 11.2k
  images, so 2.2 hours gives about 7 epochs. Use an A100 or H100 for more
  epochs or a larger model at 1920.
- **Pack the outputs.** Put `best.pt`, `last.pt`, `results.csv`, `args.yaml`, and
  the plots in one `/content/out/*.tgz` and exit 1 if there is no `best.pt`.
- **Run variants in parallel.** Each run keeps its own session and CLI state
  file, so several `colab_job.py` processes can run at once (model sizes,
  image sizes, data mixes), each reporting its own units. If allocation is
  refused (exit 4), no GPU of that type is free or a session limit was
  reached: wait for a run to finish or pick another GPU.
- **Score on real data.** Training metrics on rendered validation images say
  little about real footage; score each model on the same held-out real
  clips before picking a winner.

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
