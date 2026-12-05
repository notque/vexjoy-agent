#!/usr/bin/env python3
"""Gemini API client for Google AI Ultra credits: ask, video, music, speech, batch, models.

Stdlib only (Python 3.10+), so it runs on any machine and runtime. Reads the key
from GEMINI_API_KEY (or GOOGLE_API_KEY), sends it only in the x-goog-api-key
header to Google API hosts, and drops it on any redirect to another host. Never
prints the key. Model ids drift: run `models` and override a default with
--model or the GEMINI_*_MODEL env vars in DEFAULTS.

Usage:
  gemini.py models [--filter veo]
  gemini.py ask "prompt" --use-api-credits [--file clip.mp4 ...] [--search] [--urls] [--schema s.json] [--system s.txt] [--out a.md]
  gemini.py video "prompt" --out clip.mp4 --yes [--image first.png] [--last-frame last.png] [--resolution 1080p]
  gemini.py video --resume operations/ID --out clip.mp4
  gemini.py music "prompt" --out track.wav --yes [--clip]
  gemini.py speech "line to say" --out line.wav [--voice Kore] [--style "gruff, tired"]
  gemini.py batch submit prompts.jsonl --yes  |  gemini.py batch get batches/ID [--out results.jsonl]
Every command takes --dry-run (print the request, send nothing). Paid generation
(video, music, batch submit) needs --yes. --out never overwrites without --force.
Text work (ask, batch) runs on the signed-in Gemini CLI through second_opinion.py,
not on API credits: ask and batch send only with --use-api-credits, which the
owner must ask for.
Exit codes: 0 ok, 1 API or input error, 2 no key, 3 paid call without --yes,
5 text call without --use-api-credits.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://generativelanguage.googleapis.com"
API = f"{BASE}/v1beta"
KEY_HEADER = "x-goog-api-key"
# Request shapes and ids follow the Gemini API docs as read 2026-12-04 (veo, music-generation,
# speech-generation, batch-api pages). When one 404s, run `models` and override.
DEFAULTS = {
    "GEMINI_TEXT_MODEL": "gemini-4-neon",
    "GEMINI_VIDEO_MODEL": "veo-3.1-generate-preview",
    "GEMINI_MUSIC_MODEL": "lyria-3.5",
    "GEMINI_MUSIC_CLIP_MODEL": "lyria-3-clip-preview",
    "GEMINI_TTS_MODEL": "gemini-3.8-flash-tts",
}
INLINE_LIMIT = 15 * 2**20  # larger files go through the Files API (request cap is 20 MB)
SECRET_NAME = re.compile(
    r"(^\.env(\..*)?$|\.(pem|key|p12|pfx|kdbx)$|^id_(rsa|dsa|ecdsa|ed25519)|^\.(netrc|npmrc|pypirc|git-credentials)$"
    r"|credential|secret|^token\.json$|^\.tokens?$|password)",
    re.I,
)
SECRET_DIRS = (".ssh", ".gnupg", ".aws", ".config", ".kube", ".docker", ".password-store")


class ApiError(RuntimeError):
    pass


class _KeySafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but never carry the API key to a host other than the one it was sent to."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            for h in list(new.headers):
                if h.lower() == KEY_HEADER:
                    del new.headers[h]
        return new


OPENER = urllib.request.build_opener(_KeySafeRedirect)


def model(env: str, override: str | None) -> str:
    return override or os.environ.get(env) or DEFAULTS[env]


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        print("error: set GEMINI_API_KEY to an AI Studio key from the project that holds the Ultra credits",
              file=sys.stderr)  # fmt: skip
        sys.exit(2)
    return key


def request(method: str, url: str, body=None, headers=None, raw: bytes | None = None, want_headers=False):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    hdrs = {KEY_HEADER: api_key(), **({"Content-Type": "application/json"} if body is not None else {})}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with OPENER.open(req, timeout=600) as resp:
            payload = resp.read()
            if want_headers:
                return resp.headers, payload
            ctype = resp.headers.get("Content-Type", "")
            return json.loads(payload) if "json" in ctype and payload else payload
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        hint = {
            400: "check the request flags",
            403: "key lacks access: is billing or the Ultra credit on this key's project?",
            404: "model id not found: run `models --filter <family>`",
            429: "rate or quota limit: wait, or check credits in AI Studio",
        }.get(e.code, "retry later")
        raise ApiError(f"HTTP {e.code} on {method} {url.split('?')[0]} ({hint}): {detail}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise ApiError(f"network error on {method} {url.split('?')[0]}: {e}") from None


def check_sendable(path: Path) -> None:
    """Refuse files that look like secrets or live in credential directories."""
    resolved = path.expanduser().resolve()
    if SECRET_NAME.search(resolved.name) or any(d in resolved.parts for d in SECRET_DIRS):
        raise ApiError(f"refusing to send {path}: it looks like a secret or credential file")
    if resolved.parts[:2] == ("/", "etc"):
        raise ApiError(f"refusing to send {path}: system config")
    if not resolved.is_file():
        raise ApiError(f"no such file: {path}")


def check_out(path: str, force: bool) -> None:
    if Path(path).exists() and not force:
        raise ApiError(f"{path} exists; pass --force to overwrite")


def upload(path: Path) -> dict:
    """Files API resumable upload; waits until the file is ACTIVE. Files expire after 48 h."""
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    size = path.stat().st_size
    hdrs, _ = request(
        "POST", f"{BASE}/upload/v1beta/files", body={"file": {"display_name": path.name}}, want_headers=True,
        headers={"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                 "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime},
    )  # fmt: skip
    info = request("POST", hdrs["X-Goog-Upload-URL"], raw=path.read_bytes(),
                   headers={"X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"})  # fmt: skip
    f = (json.loads(info) if isinstance(info, bytes) else info)["file"]
    while f.get("state") == "PROCESSING":
        time.sleep(5)
        f = request("GET", f"{API}/{f['name']}")
    if f.get("state") == "FAILED":
        raise ApiError(f"file processing failed: {path.name}")
    return f


def file_part(path: Path, dry: bool) -> dict:
    check_sendable(path)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.stat().st_size <= INLINE_LIMIT:
        data = "<base64 omitted>" if dry else base64.b64encode(path.read_bytes()).decode()
        return {"inline_data": {"mime_type": mime, "data": data}}
    if dry:
        return {"file_data": {"mime_type": mime, "file_uri": f"<upload {path.name}>"}}
    f = upload(path)
    return {"file_data": {"mime_type": f.get("mimeType", mime), "file_uri": f["uri"]}}


def parts_of(resp: dict) -> list[dict]:
    """Parts of the first candidate; a blocked or empty answer raises with the API's reason."""
    cands = resp.get("candidates") or []
    if not cands:
        reason = (resp.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise ApiError(f"no answer: {reason} (often a safety block; rephrase the prompt)")
    parts = (cands[0].get("content") or {}).get("parts") or []
    if not parts:
        raise ApiError(f"empty answer: finishReason={cands[0].get('finishReason', '?')}")
    return parts


def text_of(resp: dict) -> str:
    parts = [p for c in resp.get("candidates", []) for p in (c.get("content") or {}).get("parts", [])]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def sources_of(resp: dict) -> list[str]:
    meta = (resp.get("candidates") or [{}])[0].get("groundingMetadata", {})
    return [c["web"]["uri"] for c in meta.get("groundingChunks", []) if "web" in c]


def pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1, bits: int = 16) -> bytes:
    block = channels * bits // 8
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, channels, rate,
                         rate * block, block, bits, b"data", len(pcm))  # fmt: skip
    return header + pcm


def audio_bytes(part: dict) -> tuple[bytes, str]:
    inline = part.get("inlineData") or part.get("inline_data")
    data = base64.b64decode(inline["data"])
    mime = inline.get("mimeType") or inline.get("mime_type") or ""
    if "l16" in mime.lower() or "pcm" in mime.lower():
        rate = int(m.group(1)) if (m := re.search(r"rate=(\d+)", mime)) else 24000
        return pcm_to_wav(data, rate), "audio/wav"
    return data, mime


def emit(args, payload, paid: bool = False) -> None:
    """Dry run prints and exits 0; a paid call without --yes prints and exits 3."""
    if args.dry_run or (paid and not args.yes):
        print(json.dumps(payload, indent=2))
        if not args.dry_run:
            print("paid generation: re-run with --yes to send", file=sys.stderr)
        sys.exit(0 if args.dry_run else 3)


def write_out(path: str, data: bytes) -> None:
    Path(path).write_bytes(data)
    print(f"wrote {path} ({len(data)} bytes)")


# ---------- commands ----------


def cmd_models(args) -> None:
    emit(args, {"GET": f"{API}/models"})
    out, token = [], None
    while True:
        resp = request("GET", f"{API}/models?pageSize=200" + (f"&pageToken={token}" if token else ""))
        out += resp.get("models", [])
        token = resp.get("nextPageToken")
        if not token:
            break
    for m in out:
        name = m["name"].removeprefix("models/")
        if args.filter and args.filter.lower() not in name.lower():
            continue
        print(f"{name:45} {','.join(m.get('supportedGenerationMethods', []))}")


def cmd_ask(args) -> None:
    if args.out:
        check_out(args.out, args.force)
    parts = [file_part(Path(f), args.dry_run) for f in args.file] + [{"text": args.prompt}]
    body: dict = {"contents": [{"role": "user", "parts": parts}]}
    tools = ([{"google_search": {}}] if args.search else []) + ([{"url_context": {}}] if args.urls else [])
    if tools:
        body["tools"] = tools
    if args.system:
        body["systemInstruction"] = {"parts": [{"text": Path(args.system).read_text(encoding="utf-8")}]}
    if args.schema:
        body["generationConfig"] = {"responseMimeType": "application/json",
                                    "responseJsonSchema": json.loads(Path(args.schema).read_text(encoding="utf-8"))}  # fmt: skip
    url = f"{API}/models/{model('GEMINI_TEXT_MODEL', args.model)}:generateContent"
    emit(args, {"POST": url, "body": body})
    resp = request("POST", url, body)
    parts_of(resp)
    text = text_of(resp)
    if args.search and (src := sources_of(resp)):
        text += "\n\nSources:\n" + "\n".join(f"- {s}" for s in src)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out} ({len(text)} chars)")
    else:
        print(text)


def image_inline(path: str, dry: bool) -> dict:
    p = Path(path)
    check_sendable(p)
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    data = "<base64 omitted>" if dry else base64.b64encode(p.read_bytes()).decode()
    return {"inlineData": {"mimeType": mime, "data": data}}


def cmd_video(args) -> None:
    check_out(args.out, args.force)
    if args.resume:
        name = args.resume
        emit(args, {"GET": f"{API}/{name}"})
    else:
        if not args.prompt:
            raise ApiError("video needs a prompt, or --resume operations/ID")
        inst: dict = {"prompt": args.prompt}
        if args.image:
            inst["image"] = image_inline(args.image, args.dry_run)
        if args.last_frame:
            inst["lastFrame"] = image_inline(args.last_frame, args.dry_run)
        params = {k: v for k, v in (("resolution", args.resolution), ("aspectRatio", args.aspect),
                                    ("negativePrompt", args.negative)) if v}  # fmt: skip
        body = {"instances": [inst], **({"parameters": params} if params else {})}
        url = f"{API}/models/{model('GEMINI_VIDEO_MODEL', args.model)}:predictLongRunning"
        emit(args, {"POST": url, "body": body}, paid=True)
        name = request("POST", url, body)["name"]
        print(f"started {name} (resume with: video --resume {name} --out {args.out})", file=sys.stderr)
    start, op = time.time(), request("GET", f"{API}/{name}")
    while not op.get("done"):
        if time.time() - start > args.timeout:
            raise ApiError(
                f"still rendering after {args.timeout}s; resume with: video --resume {name} --out {args.out}"
            )
        time.sleep(10)
        op = request("GET", f"{API}/{name}")
    if "error" in op:
        raise ApiError(f"video failed: {op['error']}")
    samples = ((op.get("response") or {}).get("generateVideoResponse") or {}).get("generatedSamples") or []
    if not samples:
        raise ApiError(f"no video returned (often a safety filter): {json.dumps(op.get('response'))[:300]}")
    write_out(args.out, request("GET", samples[0]["video"]["uri"]))


def cmd_music(args) -> None:
    check_out(args.out, args.force)
    gen: dict = {"responseModalities": ["AUDIO", "TEXT"]}
    if args.out.lower().endswith(".wav"):
        gen["responseFormat"] = {"audio": {"mimeType": "AUDIO_WAV"}}
    body = {"contents": [{"parts": [{"text": args.prompt}]}], "generationConfig": gen}
    env = "GEMINI_MUSIC_CLIP_MODEL" if args.clip else "GEMINI_MUSIC_MODEL"
    url = f"{API}/models/{model(env, args.model)}:generateContent"
    emit(args, {"POST": url, "body": body}, paid=True)
    resp = request("POST", url, body)
    audio = [p for p in parts_of(resp) if p.get("inlineData") or p.get("inline_data")]
    if not audio:
        raise ApiError(f"no audio returned: {text_of(resp)[:300]}")
    write_out(args.out, audio_bytes(audio[0])[0])
    if notes := text_of(resp):
        notes_path = Path(args.out).with_suffix(".txt")
        if not notes_path.exists() or args.force:
            notes_path.write_text(notes, encoding="utf-8")
            print(f"wrote {notes_path} (lyrics or structure)")


def cmd_speech(args) -> None:
    check_out(args.out, args.force)
    part: dict = {"text": args.text}
    if args.style:
        part["speech_metadata"] = {"style": args.style}
    body = {"contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"voice": args.voice}}}}  # fmt: skip
    url = f"{API}/models/{model('GEMINI_TTS_MODEL', args.model)}:generateContent"
    emit(args, {"POST": url, "body": body})
    audio = [p for p in parts_of(request("POST", url, body)) if p.get("inlineData") or p.get("inline_data")]
    if not audio:
        raise ApiError("no audio returned")
    write_out(args.out, audio_bytes(audio[0])[0])


def cmd_batch(args) -> None:
    if args.action == "submit":
        reqs = []
        for i, line in enumerate(Path(args.target).read_text(encoding="utf-8").splitlines()):
            if line.strip():
                row = json.loads(line)
                req = row["request"] if "request" in row else {"contents": [{"parts": [{"text": row["prompt"]}]}]}
                reqs.append({"request": req, "metadata": {"key": str(row.get("key", i))}})
        body = {"batch": {"display_name": Path(args.target).stem, "input_config": {"requests": {"requests": reqs}}}}
        url = f"{API}/models/{model('GEMINI_TEXT_MODEL', args.model)}:batchGenerateContent"
        emit(args, {"POST": url, "requests": len(reqs)}, paid=True)
        resp = request("POST", url, body)
        print(f"submitted {resp['name']} ({len(reqs)} requests); check with: batch get {resp['name']}")
        return
    if args.out:
        check_out(args.out, args.force)
    emit(args, {"GET": f"{API}/{args.target}"})
    resp = request("GET", f"{API}/{args.target}")
    meta = resp.get("metadata", resp)
    print(f"{args.target}: {meta.get('state', '?')}", file=sys.stderr)
    inlined = (meta.get("output") or resp.get("response") or {}).get("inlinedResponses", {})
    rows = inlined.get("inlinedResponses", []) if isinstance(inlined, dict) else inlined
    lines = [
        json.dumps({"key": (r.get("metadata") or {}).get("key"), "text": text_of(r.get("response") or {}),
                    "error": r.get("error")})
        for r in rows
    ]  # fmt: skip
    if args.out and lines:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {len(lines)} results to {args.out}")
    elif lines:
        print("\n".join(lines))


def build_parser() -> argparse.ArgumentParser:
    # SUPPRESS defaults let these flags go before or after the subcommand without the
    # subparser resetting a value given earlier.
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS, help="print the request and send nothing"
    )
    common.add_argument("--yes", action="store_true", default=argparse.SUPPRESS, help="confirm a paid generation call")
    common.add_argument(
        "--force", action="store_true", default=argparse.SUPPRESS, help="overwrite an existing --out file"
    )
    common.add_argument(
        "--use-api-credits",
        action="store_true",
        default=argparse.SUPPRESS,
        help="send ask or batch on API credits (only when the owner asks; default lane is second_opinion.py)",
    )
    common.add_argument("--model")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("models", parents=[common])
    p.add_argument("--filter")
    p = sub.add_parser("ask", parents=[common])
    p.add_argument("prompt")
    p.add_argument("--file", action="append", default=[], help="image, video, audio, PDF or text; repeatable")
    p.add_argument("--search", action="store_true", help="ground with Google Search and list sources")
    p.add_argument("--urls", action="store_true", help="let the model read URLs named in the prompt")
    p.add_argument("--schema", help="JSON schema file for structured output")
    p.add_argument("--system", help="file with a system instruction")
    p.add_argument("--out")
    p = sub.add_parser("video", parents=[common])
    p.add_argument("prompt", nargs="?")
    p.add_argument("--out", required=True)
    p.add_argument("--resume", help="operations/ID printed when a render started")
    p.add_argument("--image")
    p.add_argument("--last-frame")
    p.add_argument("--resolution", choices=["720p", "1080p", "4k"])
    p.add_argument("--aspect", choices=["16:9", "9:16"])
    p.add_argument("--negative")
    p.add_argument("--timeout", type=int, default=900)
    p = sub.add_parser("music", parents=[common])
    p.add_argument("prompt")
    p.add_argument("--out", required=True)
    p.add_argument("--clip", action="store_true", help="30 s clip or loop model")
    p = sub.add_parser("speech", parents=[common])
    p.add_argument("text")
    p.add_argument("--out", required=True)
    p.add_argument("--voice", default="Kore")
    p.add_argument("--style")
    p = sub.add_parser("batch", parents=[common])
    p.add_argument("action", choices=["submit", "get"])
    p.add_argument("target", help="prompts.jsonl for submit; batches/ID for get")
    p.add_argument("--out")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for flag, default in (
        ("dry_run", False),
        ("yes", False),
        ("force", False),
        ("use_api_credits", False),
        ("model", None),
    ):
        if not hasattr(args, flag):  # parents share action objects, so defaults are filled here
            setattr(args, flag, default)
    if args.cmd in ("ask", "batch") and not (args.use_api_credits or args.dry_run):
        print("error: Gemini text work runs on the signed-in CLI quota, not API credits: use "
              "`second_opinion.py \"...\" [--file F]`; pass --use-api-credits only when the owner asks",
              file=sys.stderr)  # fmt: skip
        return 5
    try:
        {"models": cmd_models, "ask": cmd_ask, "video": cmd_video, "music": cmd_music,
         "speech": cmd_speech, "batch": cmd_batch}[args.cmd](args)  # fmt: skip
    except ApiError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        print(f"error: unexpected API response shape ({type(e).__name__}: {e}); run `models` and check the docs",
              file=sys.stderr)  # fmt: skip
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
