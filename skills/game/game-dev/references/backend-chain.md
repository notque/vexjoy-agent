# Image backend chain

`sprite_generate.py` picks a backend on every generation call:

1. **Codex CLI**, if `codex --version` exits 0 within 10 s. This proves that the CLI runs, not that it is signed in.
2. **Nano Banana**, if `GEMINI_API_KEY` or `GOOGLE_API_KEY` is set.
3. Otherwise it raises `BackendUnavailableError` with both fixes and exits 3.

A failed Codex generation does not fall through to Nano Banana. The script returns the Codex exit code. To use Nano Banana when Codex is installed but broken, fix the Codex sign-in or take `codex` off `PATH` for that run.
Each call logs `[backend] selected=<name>`, so you can see which account paid.

Both backends bill accounts the user already set up. Do not add a third paid fallback: never read `OPENAI_API_KEY`, and never call a hosted background remover. Do not cache the detection result, because sign-ins expire.

## Codex contract (0.125 and later)

```bash
codex exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
  [-i <ref1> <ref2> --] "<wrapped prompt>"
```

- Codex has no flags for output path, aspect ratio, reference role, or seed. `generate_via_codex` writes them into the prompt, tells the agent to use its `image_gen` tool, and gives the absolute save path.
- End the `-i` list with `--`. Without it, Codex reads the prompt as another image path.
- Codex accepts several references, so it gets the canvas template and the character together.
- The timeout is 420 s. A zero exit with a missing or empty file counts as a failure (exit 5).

## Nano Banana contract

`generate_via_nano_banana` runs `nano-banana-generate.py generate`, or `with-reference` when it has a reference, with `--model pro` and a 300 s timeout.
It looks in `~/.claude/skills/image-gen/scripts/`, then `~/.claude/scripts/`, then `skills/content/image-gen/scripts/`.

- It takes one reference. The canvas wins over the character, so identity drifts more than on Codex.
- The seed is not passed.
- Portraits use 4:5. Characters use 1:1.

The scripts send the same prompt to both backends. If magenta is ignored on Codex, repeat the background instruction at the start and end of the prompt. Nano Banana follows prompts under about 400 characters best.
