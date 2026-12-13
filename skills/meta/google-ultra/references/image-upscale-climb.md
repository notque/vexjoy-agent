# Hill-climbing an image upscale

Load before upscaling or restoring a batch of small legacy images on Colab,
especially faces (old CG renders, sprites, portraits). Read
`references/local-model-climb.md` for the general climb rules; this page holds
what is specific to images. Measured on 7,000+ 120 px CG face renders on a
baked-in background, upscaled to 480 px with alpha for a dark card at about
200 px (Dec 2026).

## Before round 1

- **Ask for the source assets.** If the original 3D or vector sources exist,
  re-rendering at any size beats every upscaler.
- **Freeze a stratified eval set** with a fixed seed and a `manifest.json`;
  never change it mid-climb. Include 2 random images per group, a run of 4
  consecutive sibling variants (to check consistency), and the darkest and
  lightest images. 42 images was enough.
- **Keep the old assets as the fallback.** Write outputs to a new folder; never
  overwrite.

## Each round

1. One Colab job: all candidates, metrics, one tarball, fetched with
   `colab_job.py --download`.
2. Build contact sheets locally: the current image in the left column, one
   column per candidate. Show an overview at display size and close-ups of the
   eyes and mouth at 300 to 340 px. Composite on the real target background,
   never the old one. Send the sheets to the user every round.
3. Change one thing per candidate against the kept version; keep or revert and
   log both. When the user gives no clear preference, pick a
   favourite, say why, and keep climbing.

## Metrics

Compute on the VM against the original small image.

| Metric | How | Use |
|---|---|---|
| Shrink-back PSNR | Downscale with `INTER_AREA` to the source size; compare Lab L | Safety floor only: blur wins it |
| Skin dE | Lab mean difference over the central face box | Catches lightened or shifted skin |
| Eye chroma | Mean abs delta a,b over the eye band; report mean and max | Catches eye-colour drift that skin dE misses; one face's max exposed it |
| Sharpness | Laplacian variance over the central crop at output size | Catches soft or waxy output |
| Identity | A face embedder with commercial-use terms (not yet built) | Catches identity drift |

## Results (120 px to 480 px faces)

| Candidate | PSNR / skin dE / sharpness | Verdict |
|---|---|---|
| Lanczos + unsharp | 49.3 / 0.46 / 10 | Faithful but soft |
| RealESRNet x4plus | 41.4 / 0.30 / 23 | Clean, a bit waxy |
| RealESRGAN x4plus | 33.4 / 2.90 / 129 | Cartoonish eye rims and teeth |
| SwinIR-M classical x4 | 47.1 / 0.04 / 39 | Safe, soft |
| SwinIR-L realSR GAN x4 | 37.9 / 2.25 / 111 | Best of the GANs |
| GFPGAN 1.4 at 60 to 100% | 37.6 to 34.4 PSNR | Rejected: changed identity (brown eyes to blue, real-photo pores and stubble) |
| SeedVR2 3B at 480 + colour lock | 37.2 / 0.81 / 165; max eye chroma 1.8 | Kept: most natural |
| SeedVR2 3B at 960, then downscaled | sharpness 92 | Reverted: softer |

- **Colour lock** (required for diffusion and face-prior models): keep the
  upscale's luminance and replace its low-frequency Lab a,b with those of a
  Lanczos upscale of the original (Gaussian sigma 3 at 480 px). Unlocked,
  SeedVR2 turned one face's eyes teal (eye chroma 9.9); locked, the max was 3.0.
- **Three failure modes** for AI upscales of old CG faces: waxy skin, identity
  drift from face priors trained on photos (eye colour, pores, stubble), and
  lightened dark skin. Guard each with a metric and with the sheets.

## Background removal

- BiRefNet (`ZhengPeng7/BiRefNet`, MIT, `trust_remote_code`): run at 1024 on
  the upscaled image, resize the matte to output size. Very good, but it can
  keep a patch of the old background between hair and chin.
- Fix: intersect the matte with a chroma key of the original (for a green
  field: HSV hue 40 to 85, sat above 90, G above R+25 and B+25, 1 px blur).
  Then despill: in a 17 px dilated band around alpha below 0.999, clamp G to
  max(R, B).

## Tooling

- `spandrel` loads Real-ESRGAN, SwinIR, and GFPGANv1Clean straight from the
  official release `.pth` URLs. GFPGAN through spandrel takes input in [0, 1].
- `facexlib` `FaceRestoreHelper` (`retinaface_resnet50`, `use_parse`) does
  align and paste-back without `basicsr`, which avoids its torchvision
  `functional_tensor` breakage.
- SeedVR2 CLI: clone `numz/ComfyUI-SeedVR2_VideoUpscaler`, install its
  requirements, run `python inference_cli.py IN_DIR --output OUT --resolution 480 --seed 42 [--dit_model NAME]`.
  Models download without a token; the default is
  `seedvr2_ema_3b_fp8_e4m3fn.safetensors`. Valid 7B names include
  `seedvr2_ema_7b_fp8_e4m3fn_mixed_block35_fp16.safetensors` and
  `seedvr2_ema_7b_fp16.safetensors`; a plain `seedvr2_ema_7b_fp8_e4m3fn` name
  exits with code 2. Save `--help` to a file inside the job and download it:
  printing a tail cuts the option list.
- SeedVR2 renames outputs. A `startswith` match mapped `face_186` onto
  `face_1` and silently overwrote another image. Rename inputs to fixed-width
  indices (`img000.png`) and map back by index.
- Speed and cost: SeedVR2 3B on an L4 took about 10 minutes for 42 faces,
  mostly model load. SwinIR and ESRGAN on a T4 took seconds (about 0.06 units
  a round); SeedVR2 rounds cost 0.6 to 1.4 units.

## Licences (checked Dec 2026; recheck before shipping)

| Commercial use | Models |
|---|---|
| Allowed | SeedVR and SeedVR2 code and weights (Apache-2.0), GFPGAN code (Apache-2.0), Real-ESRGAN weights (BSD-3), BiRefNet (MIT), spandrel (MIT) |
| Not allowed | CodeFormer (S-Lab, non-commercial), OpenModelDB `4x-Faces-04-N` (CC-BY-NC-SA), InsightFace and ArcFace pretrained weights (non-commercial) |

For identity checks, consider AdaFace or AuraFace after checking their
training-data terms. Rights in upscaled images follow the source images, not
the model.
