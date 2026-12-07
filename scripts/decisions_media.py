"""Media (video, image, audio, PDF) for Gemini decisions.

Gemini's Decisions API takes ``input`` as a list of content blocks, so one
request can judge a whole video clip, not only still frames. Questions stay
text-only: name the media by its label in the question ("Does the robe in
`nedo_kick` pass through the arm?").

``Media(source, label)`` takes a local path, an HTTPS URL, or a Files API URI.
Local files go inline as base64 when the request stays under
``INLINE_LIMIT_BYTES``; bigger ones are uploaded through the Files API
(resumable upload, polled until ``ACTIVE``) and deleted after the call.

Media bytes are never redacted: do not send screenshots or recordings that
show secrets, terminals, or personal data.

Docs (read 2026-12-07): https://aistudio.google.com/docs/decisions-api,
https://aistudio.google.com/docs/files, https://aistudio.google.com/docs/video-understanding.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

KINDS = ("video", "image", "audio", "document")
RESOLUTIONS = ("low", "medium", "high", "ultra_high")
# Google recommends inline for requests under 20 MB; the hard inline cap is 100 MB.
INLINE_LIMIT_BYTES = 20 * 1024 * 1024
UPLOAD_MAX_BYTES = 2 * 1024 * 1024 * 1024
UPLOAD_POLL_TIMEOUT_S = 300.0
UPLOAD_POLL_INTERVAL_S = 2.0

_MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".mpeg": "video/mpeg",
    ".mpg": "video/mpeg",
    ".mov": "video/mov",
    ".avi": "video/avi",
    ".webm": "video/webm",
    ".wmv": "video/wmv",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".aiff": "audio/aiff",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".pdf": "application/pdf",
}

# Rough token rates for the run budget (video page, default and low resolution); the reply's usage is exact.
VIDEO_TOKENS_PER_S = {"low": 100, None: 300}
AUDIO_TOKENS_PER_S = 32
IMAGE_TOKENS = 1_100
PDF_TOKENS_PER_MB = 2_000


class MediaError(ValueError):
    """Media cannot be sent: bad path, type, size, or upload failure."""


@dataclass
class Media:
    """One media block. ``label`` is how questions refer to it."""

    source: str | Path
    label: str
    mime_type: str | None = None
    resolution: str | None = None

    def __post_init__(self) -> None:
        if not self.label or not str(self.label).strip():
            raise MediaError("media needs a label so questions can name it")
        if self.resolution is not None and self.resolution not in RESOLUTIONS:
            raise MediaError(f"resolution must be one of {RESOLUTIONS}")
        src = str(self.source)
        if self.mime_type is None:
            ext = Path(src.split("?", 1)[0]).suffix.lower()
            self.mime_type = _MIME_BY_EXT.get(ext)
        if self.mime_type is None and not _is_remote(src):
            raise MediaError(f"{self.label}: unknown media type for {Path(src).name}; pass mime_type")
        if not _is_remote(src) and not Path(src).is_file():
            raise MediaError(f"{self.label}: file not found: {src}")

    @property
    def kind(self) -> str:
        mime = self.mime_type or ""
        if mime == "application/pdf":
            return "document"
        head = mime.split("/", 1)[0]
        if head in KINDS:
            return head
        raise MediaError(f"{self.label}: unsupported mime type {mime!r}")

    @property
    def is_remote(self) -> bool:
        return _is_remote(str(self.source))

    def size_bytes(self) -> int:
        return 0 if self.is_remote else Path(self.source).stat().st_size


def _is_remote(src: str) -> bool:
    return src.startswith("https://")


def video_seconds(path: str | Path) -> float | None:
    """Duration from ffprobe, or None when ffprobe is missing or fails."""
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout.strip()
        return float(out)
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def estimate_tokens(media: Media) -> int:
    """Rough input tokens for one media block (run budget only)."""
    kind = media.kind
    if kind == "image":
        return IMAGE_TOKENS
    if media.is_remote:
        return 30_000  # unknown length: assume about 100 s of video
    if kind == "document":
        return max(1, int(media.size_bytes() / 1_048_576 * PDF_TOKENS_PER_MB))
    seconds = video_seconds(media.source) or media.size_bytes() / 250_000  # ~2 Mbit/s fallback
    if kind == "audio":
        return int(seconds * AUDIO_TOKENS_PER_S)
    rate = VIDEO_TOKENS_PER_S["low"] if media.resolution == "low" else VIDEO_TOKENS_PER_S[None]
    return int(seconds * (rate + AUDIO_TOKENS_PER_S))


# ---------------------------------------------------------------------------
# Files API
# ---------------------------------------------------------------------------

Opener = Callable[[urllib.request.Request, float], Any]


def _json_call(opener: Any, request: urllib.request.Request, timeout: float) -> tuple[dict[str, Any], Any]:
    with opener.open(request, timeout=timeout) as response:
        body = response.read()
        headers = response.headers
    return (json.loads(body) if body else {}), headers


def upload(media: Media, *, api_key: str, base_url: str, opener: Any, timeout: float) -> tuple[str, str]:
    """Upload a local file with the resumable Files API; wait for ACTIVE. Return ``(uri, name)``."""
    path = Path(media.source)
    size = path.stat().st_size
    if size > UPLOAD_MAX_BYTES:
        raise MediaError(f"{media.label}: {size} bytes is over the 2 GB Files API limit")
    root = base_url.rsplit("/v1beta", 1)[0]
    start = urllib.request.Request(
        f"{root}/upload/v1beta/files",
        data=json.dumps({"file": {"display_name": media.label}}).encode(),
        method="POST",
        headers={
            "x-goog-api-key": api_key,
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(size),
            "X-Goog-Upload-Header-Content-Type": media.mime_type or "application/octet-stream",
            "Content-Type": "application/json",
        },
    )
    try:
        _, headers = _json_call(opener, start, timeout)
        upload_url = headers.get("x-goog-upload-url") or headers.get("X-Goog-Upload-URL")
        if not upload_url:
            raise MediaError(f"{media.label}: Files API returned no upload URL")
        send = urllib.request.Request(
            upload_url,
            data=path.read_bytes(),
            method="POST",
            headers={
                "Content-Length": str(size),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
        )
        info, _ = _json_call(opener, send, max(timeout, 120.0))
        file = info.get("file", info)
        uri, name, state = file.get("uri"), file.get("name"), file.get("state")
        if not uri or not name:
            raise MediaError(f"{media.label}: Files API reply has no uri")
        deadline = time.monotonic() + UPLOAD_POLL_TIMEOUT_S
        while state not in (None, "ACTIVE"):
            if state == "FAILED":
                raise MediaError(f"{media.label}: Google failed to process the file")
            if time.monotonic() > deadline:
                raise MediaError(f"{media.label}: file still {state} after {UPLOAD_POLL_TIMEOUT_S:.0f} s")
            time.sleep(UPLOAD_POLL_INTERVAL_S)
            poll = urllib.request.Request(f"{base_url}/{name}", headers={"x-goog-api-key": api_key})
            file, _ = _json_call(opener, poll, timeout)
            state = file.get("state")
        return uri, name
    except urllib.error.HTTPError as exc:
        raise MediaError(f"{media.label}: Files API HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise MediaError(f"{media.label}: Files API error {type(exc).__name__}") from None


def delete(name: str, *, api_key: str, base_url: str, opener: Any, timeout: float) -> None:
    """Best-effort delete of an uploaded file (Google also deletes after 48 hours)."""
    request = urllib.request.Request(f"{base_url}/{name}", method="DELETE", headers={"x-goog-api-key": api_key})
    try:
        _json_call(opener, request, timeout)
    except Exception:
        pass


def blocks(
    media: list[Media], *, api_key: str, base_url: str, opener: Any, timeout: float
) -> tuple[list[dict[str, Any]], list[str]]:
    """Content blocks for ``media`` (a label line before each) and the uploaded file names to delete."""
    labels = [m.label for m in media]
    if len(set(labels)) != len(labels):
        raise MediaError("media labels must be unique")
    inline_total = 0
    out: list[dict[str, Any]] = []
    uploaded: list[str] = []
    try:
        for m in media:
            block: dict[str, Any] = {"type": m.kind, "mime_type": m.mime_type}
            if m.resolution and m.kind != "audio":
                block["resolution"] = m.resolution
            if m.is_remote:
                block["uri"] = str(m.source)
            elif inline_total + m.size_bytes() <= INLINE_LIMIT_BYTES:
                inline_total += m.size_bytes()
                block["data"] = base64.b64encode(Path(m.source).read_bytes()).decode()
            else:
                uri, name = upload(m, api_key=api_key, base_url=base_url, opener=opener, timeout=timeout)
                uploaded.append(name)
                block["uri"] = uri
            out.append({"type": "text", "text": f"\n\n[{m.label}] ({m.kind}):\n"})
            out.append(block)
    except BaseException:
        for name in uploaded:
            delete(name, api_key=api_key, base_url=base_url, opener=opener, timeout=timeout)
        raise
    return out, uploaded


def media_from_args(paths: list[str], resolution: str | None = None) -> list[Media]:
    """``path`` or ``label=path`` strings as Media; the label defaults to the file stem."""
    out = []
    for item in paths:
        label, sep, src = item.partition("=")
        if not sep or os.path.exists(item):
            label, src = Path(item).stem, item
        out.append(Media(src, label, resolution=resolution))
    return out
