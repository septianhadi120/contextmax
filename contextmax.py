#!/usr/bin/env python3
"""
ContextMax — one-shot repository audit.

The whole repository (every text file that survives the ignore rules) is
packed into ONE chat-completion request to SubQ Savant
(model ``subq-savant-1.4``, 4M-token context). No chunking, no embeddings,
no RAG retrieval step that can silently drop the file where the bug lives.
The response is streamed (SSE) by default: a non-streaming request was
measured being cut by the gateway at ~272-275s, before a big-repo report
can finish generating.

Stdlib only. The API key is read at runtime from ``~/.config/subq.env``
(or ``$SUBQ_API_KEY``) and is never printed, logged, or written to disk.
"""

from __future__ import annotations

import argparse
import fnmatch
import http.client
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_API_BASE = "https://api.subq.ai/v1"
DEFAULT_MODEL = "subq-savant-1.4"
DEFAULT_ENV_FILE = Path.home() / ".config" / "subq.env"

# List-price estimate only (USD per 1M tokens). Actual billing depends on
# the account/plan/promotion in force; the report labels this an estimate.
PRICE_INPUT_PER_1M = 0.10
PRICE_OUTPUT_PER_1M = 0.50
PRICE_CACHED_PER_1M = 0.01

# Directories that are never source-of-truth for an audit and would burn
# context: VCS internals, dependency trees, build output, caches.
DEFAULT_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
    "target", ".next", ".nuxt", "coverage", ".terraform", "vendor/bundle",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".class", ".jar", ".war",
    ".pyc", ".pyo", ".wasm", ".mp3", ".mp4", ".mov", ".avi", ".wav",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".db", ".sqlite", ".bin",
    ".parquet", ".npy", ".npz", ".pkl", ".pickle", ".onnx", ".pt", ".pth",
}

# Lockfiles are huge, machine-generated, and low-signal line-by-line; the
# manifest next to them carries the dependency story. Skippable via flag.
LOCKFILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock",
    "poetry.lock", "Pipfile.lock", "composer.lock", "Gemfile.lock",
    "go.sum", "flake.lock",
}


# --------------------------------------------------------------------------
# .gitignore (simple, dependency-free subset)
# --------------------------------------------------------------------------

@dataclass
class IgnoreRule:
    pattern: str
    negated: bool = False
    dir_only: bool = False
    anchored: bool = False


def parse_gitignore(text: str) -> list[IgnoreRule]:
    rules: list[IgnoreRule] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:].strip()
        if not line:
            continue
        dir_only = line.endswith("/")
        if dir_only:
            line = line.rstrip("/")
        anchored = line.startswith("/") or "/" in line.strip("/")
        line = line.lstrip("/")
        if line:
            rules.append(IgnoreRule(line, negated, dir_only, anchored))
    return rules


def _rule_matches(rule: IgnoreRule, rel_posix: str, is_dir: bool) -> bool:
    if rule.dir_only and not is_dir:
        # A dir-only rule also ignores everything under that directory.
        parts = rel_posix.split("/")
        return any(
            _rule_matches(rule, "/".join(parts[: i + 1]), True)
            for i in range(len(parts) - 1)
        )
    pat = rule.pattern
    if rule.anchored:
        return (
            fnmatch.fnmatch(rel_posix, pat)
            or fnmatch.fnmatch(rel_posix, pat + "/**")
            or rel_posix == pat
            or rel_posix.startswith(pat.rstrip("/") + "/")
        )
    # Unanchored: match the basename or any trailing path segment run.
    parts = rel_posix.split("/")
    for i in range(len(parts)):
        if fnmatch.fnmatch("/".join(parts[i:]), pat):
            return True
        if fnmatch.fnmatch(parts[i], pat):
            return True
    return False


def is_ignored(rules: list[IgnoreRule], rel_posix: str, is_dir: bool) -> bool:
    ignored = False
    for rule in rules:  # last matching rule wins, like git
        if _rule_matches(rule, rel_posix, is_dir):
            ignored = not rule.negated
    return ignored


# --------------------------------------------------------------------------
# Repository collection
# --------------------------------------------------------------------------

@dataclass
class RepoFile:
    rel_path: str
    text: str
    lines: int
    size_bytes: int


@dataclass
class Collection:
    root: Path
    files: list[RepoFile] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    skipped_paths: list[str] = field(default_factory=list)

    @property
    def total_lines(self) -> int:
        return sum(f.lines for f in self.files)

    @property
    def total_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)

    def extensions(self) -> Counter:
        return Counter(
            Path(f.rel_path).suffix.lower() or "(no extension)"
            for f in self.files
        )


def looks_binary(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return True
    try:
        data[:8192].decode("utf-8")
    except UnicodeDecodeError:
        # A multi-byte char split at the 8K boundary also lands here;
        # only call it binary if most of the sample fails to decode.
        text = data[:8192].decode("utf-8", errors="ignore")
        return len(text) < len(data[:8192]) * 0.7
    return False


def collect_repo(
    root: Path,
    *,
    max_file_bytes: int = 1_000_000,
    include_lockfiles: bool = False,
    use_default_ignores: bool = True,
    extra_excludes: list[str] | None = None,
) -> Collection:
    root = root.resolve()
    if not root.is_dir():
        raise SystemExit(f"error: not a directory: {root}")

    rules: list[IgnoreRule] = []
    gitignore = root / ".gitignore"
    if gitignore.is_file():
        rules = parse_gitignore(
            gitignore.read_text(encoding="utf-8", errors="replace")
        )
    for pat in extra_excludes or []:
        rules.append(IgnoreRule(pat.lstrip("/"), anchored="/" in pat))

    col = Collection(root=root)

    def skip(reason: str, rel: str) -> None:
        col.skipped[reason] += 1
        if len(col.skipped_paths) < 200:
            col.skipped_paths.append(f"{rel} ({reason})")

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(root).as_posix()
        kept_dirs = []
        for name in sorted(dirnames):
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if use_default_ignores and name in DEFAULT_SKIP_DIRS:
                skip("default-ignored dir", rel + "/")
                continue
            if is_ignored(rules, rel, is_dir=True):
                skip("gitignore", rel + "/")
                continue
            if (current / name).is_symlink():
                skip("symlinked dir", rel + "/")
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs

        for name in sorted(filenames):
            path = current / name
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if is_ignored(rules, rel, is_dir=False):
                skip("gitignore", rel)
                continue
            if not include_lockfiles and name in LOCKFILES:
                skip("lockfile", rel)
                continue
            if path.suffix.lower() in BINARY_EXTENSIONS:
                skip("binary extension", rel)
                continue
            try:
                # Never follow a symlink out of the audited tree.
                resolved = path.resolve()
                resolved.relative_to(root)
                size = resolved.stat().st_size
            except (OSError, ValueError):
                skip("unreadable / escapes repo", rel)
                continue
            if size > max_file_bytes:
                skip(f"too large (>{max_file_bytes} bytes)", rel)
                continue
            try:
                data = resolved.read_bytes()
            except OSError:
                skip("unreadable", rel)
                continue
            if looks_binary(data):
                skip("binary content", rel)
                continue
            text = data.decode("utf-8", errors="replace")
            col.files.append(
                RepoFile(
                    rel_path=rel,
                    text=text,
                    lines=text.count("\n") + (0 if text.endswith("\n") or not text else 1),
                    size_bytes=size,
                )
            )

    col.files.sort(key=lambda f: f.rel_path)
    return col


# --------------------------------------------------------------------------
# Prompt construction
# --------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """Rough heuristic (~4 chars/token). Labeled an estimate everywhere."""
    return max(1, round(len(text) / 4))


SYSTEM_PROMPT = """\
You are a senior application-security auditor and software architect.
You have been given an ENTIRE repository in a single request: every file,
with line numbers, in one context window. There was no chunking and no
retrieval step, so you can and must reason across files: trace data from
entry point to sink, connect config to code, and connect manifests to the
imports that actually run.

Rules:
- Evidence only. Every finding cites `path:line` exactly as numbered in
  the input. Never invent a file, line, version, or CVE. If you are not
  sure a dependency version is vulnerable, say what to check instead of
  claiming a CVE.
- Prefer cross-file findings (source in one file, sink in another) over
  single-line nitpicks; call out explicitly when a finding is only visible
  because the whole repo is in context.
- Rate severity Critical/High/Medium/Low with one sentence of impact and
  a concrete fix. Mark confidence (Confirmed / Likely / Needs verification).
- Be specific and concise. No generic security boilerplate that could
  apply to any repo.
- Write GitHub-flavored Markdown, in English, using exactly the section
  structure the user asks for.
"""


def build_user_prompt(col: Collection, *, line_numbers: bool = True) -> str:
    ext_summary = ", ".join(
        f"{ext}: {n}" for ext, n in col.extensions().most_common(15)
    )
    skipped_summary = (
        ", ".join(f"{reason}: {n}" for reason, n in col.skipped.most_common())
        or "none"
    )
    header = f"""\
# One-shot repository audit

Repository: `{col.root.name}`
Files included in this single request: {len(col.files)}
Total lines of code/text: {col.total_lines}
Total bytes: {col.total_bytes}
File types: {ext_summary}
Skipped before sending ({sum(col.skipped.values())} paths): {skipped_summary}

The complete repository follows. Each file starts with a
`===== FILE: <path> (<n> lines) =====` marker and every line is prefixed
with its line number as `<n>| `. Cite findings as `path:line`.

Produce the audit report with EXACTLY these sections:

## 1. Executive Summary
What this software is, its overall risk posture in 3-5 sentences, and the
single most important thing to fix first.

## 2. Audit Scope & Long-Context Proof
Restate the scope numbers above (files, lines, bytes) and state plainly
that the entire repository was analyzed in one request with no chunking
or RAG. Name 2-3 conclusions in this report that required seeing distant
files together.

## 3. Architecture Map
Entry points, main components and their responsibilities, data flow, and
trust boundaries. Include a small Mermaid diagram. Cite `path:line` for
each component.

## 4. Security Findings
A summary table (Severity | Finding | Location `path:line` | Confidence),
then one subsection per finding: evidence (short quoted snippet), impact,
and a concrete remediation. Order by severity.

## 5. Cross-File Attack Chains
End-to-end paths an attacker could take across multiple files
(source -> ... -> sink), each hop cited as `path:line`. If none is
credible, say so and explain why.

## 6. Risky Dependencies
From the manifests in the repo: unpinned or very old versions, install
scripts, suspicious/unusual packages, and anything that should be checked
against a vulnerability database. Cite `path:line`. Do not invent CVEs.

## 7. Reliability & Code-Quality Risks
Bugs, missing error handling, and maintainability risks that matter,
each cited as `path:line`. Skip pure style nitpicks.

## 8. Prioritized Remediation Roadmap
Now / Next / Later lists, each item tied to a finding above, sized
(S/M/L effort).

## 9. Coverage & Limitations
What was skipped or could not be verified from source alone, and what a
human should check next (runtime config, deployed versions, secrets
management outside the repo).

---
REPOSITORY BEGINS
"""
    parts = [header]
    for f in col.files:
        parts.append(f"\n===== FILE: {f.rel_path} ({f.lines} lines) =====\n")
        if line_numbers:
            numbered = "\n".join(
                f"{i}| {line}"
                for i, line in enumerate(f.text.splitlines(), start=1)
            )
            parts.append(numbered + "\n")
        else:
            parts.append(f.text if f.text.endswith("\n") else f.text + "\n")
    parts.append("\nREPOSITORY ENDS\n")
    return "".join(parts)


# --------------------------------------------------------------------------
# API call (exactly one request; no retries — that is the point)
# --------------------------------------------------------------------------

def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def resolve_config(args: argparse.Namespace) -> tuple[str, str, str]:
    env_file = load_env_file(Path(args.env_file).expanduser())
    api_key = os.environ.get("SUBQ_API_KEY") or env_file.get("SUBQ_API_KEY", "")
    api_base = (
        args.api_base
        or os.environ.get("SUBQ_API_BASE")
        or env_file.get("SUBQ_API_BASE")
        or DEFAULT_API_BASE
    ).rstrip("/")
    model = (
        args.model
        or os.environ.get("SUBQ_MODEL")
        or env_file.get("SUBQ_MODEL")
        or DEFAULT_MODEL
    )
    return api_key, api_base, model


@dataclass
class StreamResult:
    """Accumulated result of one streamed chat completion."""

    content: str = ""
    usage: dict = field(default_factory=dict)
    finish_reason: str = "unknown"
    reasoning_chars: int = 0
    chunks: int = 0


def _extract_text(value) -> str:
    """Delta content is normally a string; tolerate content-part lists."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(item.get("text") or item.get("content") or "")
        return "".join(p for p in parts if isinstance(p, str))
    return ""


def _apply_stream_payload(result: StreamResult, payload) -> None:
    if not isinstance(payload, dict):
        raise SystemExit(
            "error: unexpected streaming chunk shape (not a JSON object). "
            f"First 500 chars: {str(payload)[:500]}"
        )
    if payload.get("error"):
        raise SystemExit(
            "error: API reported an error mid-stream: "
            f"{str(payload['error'])[:500]}"
        )
    usage = payload.get("usage")
    if isinstance(usage, dict) and usage:
        # Usage usually arrives only in the final chunk (if at all);
        # keep the latest non-empty copy.
        result.usage = usage
    choices = payload.get("choices") or []
    if not choices:
        return
    choice = choices[0] if isinstance(choices[0], dict) else {}
    delta = choice.get("delta") or choice.get("message") or {}
    if isinstance(delta, dict):
        result.content += _extract_text(delta.get("content"))
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(reasoning, str):
            result.reasoning_chars += len(reasoning)
    if choice.get("finish_reason"):
        result.finish_reason = choice["finish_reason"]


def parse_sse_lines(lines, *, result: StreamResult | None = None,
                    on_progress=None) -> StreamResult:
    """Parse an OpenAI-style SSE stream (``data: {...}`` / ``data: [DONE]``).

    ``lines`` may yield ``str`` or ``bytes`` (a live HTTP response yields
    bytes). Comment/keepalive lines (``: ...``) and ``event:``/``id:``
    fields are ignored; multi-line ``data:`` payloads are joined per the
    SSE spec. A bare JSON line (some gateways answer a stream request
    with a plain JSON body) is treated as a single payload. The optional
    ``result`` accumulator lets the caller inspect partial content if the
    connection drops mid-stream.
    """
    if result is None:
        result = StreamResult()
    data_buffer: list[str] = []

    def dispatch() -> bool:
        """Flush buffered data lines. Returns True on [DONE]."""
        if not data_buffer:
            return False
        raw = "\n".join(data_buffer)
        data_buffer.clear()
        if raw.strip() == "[DONE]":
            return True
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            raise SystemExit(
                "error: could not parse a streaming chunk as JSON. "
                f"First 500 chars: {raw[:500]}"
            ) from None
        result.chunks += 1
        _apply_stream_payload(result, payload)
        if on_progress is not None:
            on_progress(result)
        return False

    for raw_line in lines:
        line = (
            raw_line.decode("utf-8", errors="replace")
            if isinstance(raw_line, (bytes, bytearray))
            else str(raw_line)
        ).rstrip("\r\n")
        if line == "":
            if dispatch():
                return result
            continue
        if line.startswith(":"):
            continue  # SSE comment / keepalive
        if line.startswith("data:"):
            value = line[len("data:"):]
            if value.startswith(" "):
                value = value[1:]
            data_buffer.append(value)
            continue
        if ":" in line and line.split(":", 1)[0] in ("event", "id", "retry"):
            continue
        if line.lstrip().startswith("{"):
            data_buffer.append(line.strip())
            if dispatch():
                return result
            continue
        # Unknown field: ignore, per SSE spec.
    dispatch()
    return result


def _connection_error(exc: BaseException, *, stream: bool, elapsed: float,
                      partial_chars: int = 0) -> SystemExit:
    """Clean, actionable error for a dropped/timed-out connection."""
    timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or (
        "timed out" in str(exc).lower() or "timeout" in str(exc).lower()
    )
    what = "timed out" if timed_out else "was closed by the server"
    partial = (
        f" {partial_chars:,} characters of the report had arrived and "
        "were discarded (no report file was written)."
        if partial_chars else " No report content arrived."
    )
    if stream:
        hint = (
            "Streaming was already on, so tokens should have been flowing; "
            "retry the run, and if it repeats, lower --reasoning-effort or "
            "--max-output-tokens, or check the network path."
        )
    else:
        hint = (
            "This was a non-streaming request: the SubQ gateway was "
            "measured cutting those off at ~272-275s (12 Dec 2026, three "
            "attempts), before a big-repo report can finish. Drop "
            "--no-stream so the response streams and the connection "
            "stays alive."
        )
    if timed_out:
        hint += " Also consider raising --timeout."
    return SystemExit(
        f"error: connection to the API {what} after {elapsed:.1f}s "
        f"({type(exc).__name__}: {exc}).{partial} {hint}"
    )


def call_savant(
    *, api_key: str, api_base: str, model: str, system: str, user: str,
    max_output_tokens: int, timeout: float, reasoning_effort: str = "high",
    stream: bool = True, on_progress=None,
) -> tuple[str, dict, float, str]:
    url = (
        api_base
        if api_base.endswith("/chat/completions")
        else api_base + "/chat/completions"
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        # Savant rejects any temperature other than 1 (verified live:
        # HTTP 400 "Unsupported value: 'temperature' must be 1").
        "temperature": 1,
        # Reasoning is always on (low/high/max) and reasoning tokens are
        # billed as output and count against max_tokens (SubQ docs), so
        # the output budget must cover thinking + the report itself.
        "reasoning_effort": reasoning_effort,
        "max_tokens": max_output_tokens,
        # Streaming is the default: measured live 12 Dec 2026, the
        # gateway cuts a non-streaming request at ~272-275s
        # (RemoteDisconnected, 3/3 attempts, 553k-1.32M est. tokens,
        # reasoning high and low alike) — far sooner than a big-repo
        # report can be generated. With stream=true, SSE chunks flow
        # while the model works and the connection stays alive.
        "stream": bool(stream),
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if stream:
        headers["Accept"] = "text/event-stream"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    started = time.monotonic()
    streamed = StreamResult()
    body = ""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if stream:
                # Iterating the response yields SSE lines as they arrive;
                # --timeout is the socket idle timeout between reads,
                # not a cap on the whole generation.
                parse_sse_lines(response, result=streamed,
                                on_progress=on_progress)
            else:
                body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            detail = "(could not read error body)"
        raise SystemExit(
            f"error: API returned HTTP {exc.code}. Response (truncated): {detail}"
        ) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (http.client.RemoteDisconnected,
                                   ConnectionError, TimeoutError,
                                   socket.timeout)):
            raise _connection_error(
                exc.reason, stream=stream,
                elapsed=time.monotonic() - started,
                partial_chars=len(streamed.content),
            ) from None
        raise SystemExit(f"error: could not reach API: {exc.reason}") from None
    except (http.client.RemoteDisconnected, ConnectionError,
            http.client.IncompleteRead, TimeoutError, socket.timeout) as exc:
        raise _connection_error(
            exc, stream=stream, elapsed=time.monotonic() - started,
            partial_chars=len(streamed.content),
        ) from None
    elapsed = time.monotonic() - started

    if stream:
        content = streamed.content
        usage = streamed.usage
        finish_reason = streamed.finish_reason
        reasoning_len = streamed.reasoning_chars
    else:
        try:
            parsed = json.loads(body)
            choice = parsed["choices"][0]
            message = choice["message"]
            content = message.get("content") or ""
            finish_reason = choice.get("finish_reason") or "unknown"
        except (json.JSONDecodeError, KeyError, IndexError, TypeError,
                AttributeError):
            raise SystemExit(
                "error: unexpected API response shape (no choices[0].message). "
                f"First 500 chars: {body[:500]}"
            ) from None
        usage = parsed.get("usage") or {}
        reasoning_len = len(message.get("reasoning_content") or "")
    if not content.strip():
        # Savant is a reasoning model: with too small an output budget it
        # can spend every completion token reasoning and return no final
        # content (verified live: finish_reason=length, content=null).
        raise SystemExit(
            "error: API returned no report content "
            f"(finish_reason={finish_reason}, usage={usage}, "
            f"reasoning_chars={reasoning_len}). "
            "Raise --max-output-tokens (SubQ docs recommend >16000) or "
            "lower --reasoning-effort, then run again."
        )
    return content, usage, elapsed, finish_reason


def estimate_cost_usd(usage: dict) -> float | None:
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if prompt is None and completion is None:
        return None
    cached = 0
    details = usage.get("prompt_tokens_details") or {}
    if isinstance(details, dict):
        cached = details.get("cached_tokens") or 0
    billable_input = max(0, (prompt or 0) - cached)
    return (
        billable_input * PRICE_INPUT_PER_1M
        + cached * PRICE_CACHED_PER_1M
        + (completion or 0) * PRICE_OUTPUT_PER_1M
    ) / 1_000_000


# --------------------------------------------------------------------------
# Report assembly / CLI
# --------------------------------------------------------------------------

def stats_lines(col: Collection, est_tokens: int) -> list[str]:
    return [
        f"Repository : {col.root}",
        f"Files      : {len(col.files)} included, "
        f"{sum(col.skipped.values())} skipped "
        f"({', '.join(f'{r}: {n}' for r, n in col.skipped.most_common()) or 'none'})",
        f"Lines      : {col.total_lines:,}",
        f"Bytes      : {col.total_bytes:,}",
        f"Est. tokens: ~{est_tokens:,} (heuristic: chars/4, whole prompt)",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="contextmax",
        description=(
            "Audit an entire repository in ONE SubQ Savant request "
            "(4M-token context). No chunking, no RAG."
        ),
    )
    parser.add_argument("repo", help="path to the repository to audit")
    parser.add_argument(
        "-o", "--output", default="audit-report.md",
        help="Markdown report path (default: audit-report.md)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="collect files and build the prompt, print stats, send nothing",
    )
    parser.add_argument(
        "--prompt-out", metavar="PATH",
        help="also write the exact prompt that would be sent to this file",
    )
    parser.add_argument(
        "--max-tokens", type=int, default=3_500_000, metavar="N",
        help="safety guard: abort if the estimated prompt size exceeds N "
             "tokens (default: 3500000, leaving room for the reply inside "
             "the 4M context)",
    )
    parser.add_argument(
        "--max-output-tokens", type=int, default=32_000, metavar="N",
        help="max generated tokens, reasoning + report together "
             "(default: 32000; SubQ docs recommend >16000 because "
             "reasoning counts against this budget)",
    )
    parser.add_argument(
        "--reasoning-effort", choices=["low", "high", "max"], default="high",
        help="Savant reasoning effort (default: high; low is cheaper/faster "
             "for smoke tests, max for the hardest audits). Reasoning "
             "cannot be turned off.",
    )
    parser.add_argument(
        "--max-file-bytes", type=int, default=1_000_000, metavar="N",
        help="skip individual files larger than N bytes (default: 1000000)",
    )
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="GLOB",
        help="extra gitignore-style exclude pattern (repeatable)",
    )
    parser.add_argument(
        "--include-lockfiles", action="store_true",
        help="include lockfiles (skipped by default: huge, low signal)",
    )
    parser.add_argument(
        "--no-default-ignores", action="store_true",
        help="do not skip .git/node_modules/build dirs automatically",
    )
    parser.add_argument(
        "--no-line-numbers", action="store_true",
        help="send raw file text (saves tokens, weakens file:line cites)",
    )
    parser.add_argument("--model", help=f"model id (default: {DEFAULT_MODEL})")
    parser.add_argument("--api-base", help=f"API base (default: {DEFAULT_API_BASE})")
    parser.add_argument(
        "--env-file", default=str(DEFAULT_ENV_FILE),
        help="env file holding SUBQ_API_KEY (default: ~/.config/subq.env)",
    )
    parser.add_argument(
        "--no-stream", action="store_true",
        help="send one non-streaming request and wait for the whole "
             "response (default: stream via SSE). Warning: measured "
             "12 Dec 2026, the gateway cut non-streaming requests at "
             "~272-275s, before a big-repo report can finish",
    )
    parser.add_argument(
        "--timeout", type=float, default=900.0, metavar="SECONDS",
        help="socket timeout for the single request (default: 900; with "
             "streaming this is the idle gap between chunks, not a cap "
             "on total generation time)",
    )
    args = parser.parse_args(argv)

    col = collect_repo(
        Path(args.repo).expanduser(),
        max_file_bytes=args.max_file_bytes,
        include_lockfiles=args.include_lockfiles,
        use_default_ignores=not args.no_default_ignores,
        extra_excludes=args.exclude,
    )
    if not col.files:
        raise SystemExit("error: no text files found to audit under that path.")

    user_prompt = build_user_prompt(
        col, line_numbers=not args.no_line_numbers
    )
    est_tokens = estimate_tokens(SYSTEM_PROMPT + user_prompt)

    for line in stats_lines(col, est_tokens):
        print(line)

    if args.prompt_out:
        Path(args.prompt_out).expanduser().write_text(
            user_prompt, encoding="utf-8"
        )
        print(f"Prompt     : written to {args.prompt_out} "
              f"({len(user_prompt):,} chars)")

    if est_tokens > args.max_tokens:
        raise SystemExit(
            f"error: estimated prompt ~{est_tokens:,} tokens exceeds "
            f"--max-tokens {args.max_tokens:,}. Nothing was sent. "
            "Exclude paths with --exclude or raise the guard deliberately."
        )

    if args.dry_run:
        print("Dry run    : prompt built, nothing sent to the API.")
        return 0

    api_key, api_base, model = resolve_config(args)
    if not api_key:
        raise SystemExit(
            "error: no API key found. Set SUBQ_API_KEY or put it in "
            f"{args.env_file} (the key itself is never printed)."
        )

    stream = not args.no_stream
    print(f"Sending ONE request to {model} "
          f"(~{est_tokens:,} est. input tokens, whole repo, no chunking, "
          f"{'streaming' if stream else 'NON-streaming'})...",
          flush=True)
    send_started = time.monotonic()
    last_progress = [0.0]

    def on_progress(result: StreamResult) -> None:
        now = time.monotonic()
        if result.chunks == 1 or now - last_progress[0] >= 30.0:
            last_progress[0] = now
            print(f"  streaming: {now - send_started:.0f}s elapsed, "
                  f"{result.chunks} chunks, "
                  f"{len(result.content):,} report chars, "
                  f"{result.reasoning_chars:,} reasoning chars",
                  flush=True)

    content, usage, elapsed, finish_reason = call_savant(
        api_key=api_key, api_base=api_base, model=model,
        system=SYSTEM_PROMPT, user=user_prompt,
        max_output_tokens=args.max_output_tokens, timeout=args.timeout,
        reasoning_effort=args.reasoning_effort, stream=stream,
        on_progress=on_progress if stream else None,
    )

    cost = estimate_cost_usd(usage)
    usage_text = (
        f"prompt {usage.get('prompt_tokens', '?')}, "
        f"completion {usage.get('completion_tokens', '?')}, "
        f"total {usage.get('total_tokens', '?')} tokens"
        if usage else "not reported by API"
    )
    cost_text = (
        f"~${cost:.6f} at list price "
        f"(${PRICE_INPUT_PER_1M}/1M in, ${PRICE_OUTPUT_PER_1M}/1M out; "
        "promotions may make the actual charge lower)"
        if cost is not None else "unknown (no usage in response)"
    )
    print(f"Done in {elapsed:.1f}s (finish_reason={finish_reason}). "
          f"Usage: {usage_text}. Estimated cost: {cost_text}.")
    if finish_reason == "length":
        print("WARNING: report hit the output-token limit and may be "
              "truncated. Re-run with a larger --max-output-tokens.")

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    header = f"""\
# ContextMax One-Shot Repo Audit — `{col.root.name}`

> Generated {generated} by ContextMax in **one** request to
> `{model}` (4M-token context). No chunking, no embeddings, no RAG:
> the entire repository below was in a single context window.
>
> | Scope | Value |
> |---|---|
> | Files in the single request | {len(col.files)} |
> | Lines | {col.total_lines:,} |
> | Bytes | {col.total_bytes:,} |
> | Estimated prompt tokens (chars/4) | ~{est_tokens:,} |
> | Reasoning effort | {args.reasoning_effort} |
> | Response mode | {'streaming (SSE)' if stream else 'non-streaming'} |
> | API usage | {usage_text} |
> | Estimated cost | {cost_text} |
> | Wall time | {elapsed:.1f}s |

---

"""
    output_path = Path(args.output).expanduser()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(header + content.rstrip() + "\n", encoding="utf-8")
    print(f"Report     : written to {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
