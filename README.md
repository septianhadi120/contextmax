# ContextMax — One-Shot Repo Audit

**Your whole repository. One request. One audit.**

ContextMax packs an entire codebase — every text file, with line numbers —
into a **single** chat-completion request to
[SubQ Savant](https://docs.subq.ai/endpoints/chat-completions-api/)
(`subq-savant-1.4`, 4M-token context) and gets back a structured audit
report in Markdown: executive summary, architecture map, security findings
cited as `file:line`, cross-file attack chains, risky dependencies, and a
prioritized remediation roadmap.

No chunking. No embeddings. No RAG.

## How this project uses Savant

Savant does the core long-context work, and nothing else could substitute
for it: ContextMax sends the **entire repository in one
`/v1/chat/completions` request** to `subq-savant-1.4` — every included
file, line-numbered, in a single 4M-token context window — and Savant
performs the cross-file reasoning (source-to-sink tracing, architecture
mapping, dependency review) that produces the audit. There is no
chunking, embedding, or retrieval layer; a short-context model with RAG
would have to guess which files matter before seeing them, which is
exactly how split-across-files vulnerabilities get missed. The report
header records the file/line/token scope of that single request plus the
API's own usage numbers, so the long-context claim is verifiable from the
output itself.

## Why one 4M-token request beats chunking/RAG for audits

Retrieval pipelines answer questions about the chunks they happened to
retrieve. Audits fail exactly where retrieval fails:

- **The bug is split across files.** A user input enters in `app.py:21`,
  flows through a helper, and reaches a SQL string concatenation in
  `db.py:14`. A retriever that returns one of those files sees two
  innocent-looking halves. With the whole repo in one context window, the
  model traces the full source-to-sink path and reports it as one finding.
- **Nothing is silently dropped.** Chunking decides in advance what might
  matter. ContextMax sends everything that survives your `.gitignore`, so
  the config file, the manifest, and the forgotten debug route are all in
  scope — and the report states exactly how many files/lines/tokens were
  in the single request, so coverage is auditable, not assumed.
- **Architecture needs the whole picture.** Entry points, trust
  boundaries, and data flow only make sense when every component is
  visible at once. The report includes a Mermaid architecture diagram
  grounded in `file:line` citations.
- **It is cheap.** At Savant list prices ($0.10/1M input tokens,
  $0.50/1M output), even a million-token repository costs about ten cents
  of input. ContextMax prints the real token usage and an estimated cost
  after every run.

## Quick start

Requirements: Python 3.10+ (standard library only — nothing to install)
and a SubQ API key.

```bash
# Put your key in ~/.config/subq.env (chmod 600) or export it:
#   SUBQ_API_KEY=...
export SUBQ_API_KEY=...        # or use the env file; the key is never printed

# 1. Dry run: collect files, build the prompt, show stats, send nothing
python3 contextmax.py /path/to/repo --dry-run

# 2. The audit: one request, Markdown report out
python3 contextmax.py /path/to/repo -o audit-report.md
```

Try it on the bundled sample (a tiny Flask shop with textbook
vulnerabilities deliberately split across files, purely so the audit has
something to find — it contains no exploit code and is not meant to be
deployed):

```bash
python3 contextmax.py examples/tiny-repo --dry-run
python3 contextmax.py examples/tiny-repo -o examples/tiny-audit-report.md \
    --reasoning-effort low
```

## What the report contains

1. **Executive Summary** — what the software is, overall risk, fix-first item.
2. **Audit Scope & Long-Context Proof** — files/lines/bytes in the single
   request, plus conclusions that required seeing distant files together.
3. **Architecture Map** — entry points, components, data flow, trust
   boundaries, Mermaid diagram, `file:line` citations.
4. **Security Findings** — severity table, then evidence, impact, and a
   concrete fix per finding, each cited as `path:line`.
5. **Cross-File Attack Chains** — end-to-end attacker paths across files,
   every hop cited.
6. **Risky Dependencies** — unpinned/ancient/suspicious packages from your
   manifests (no invented CVEs; it tells you what to check).
7. **Reliability & Code-Quality Risks.**
8. **Prioritized Remediation Roadmap** — Now / Next / Later, effort-sized.
9. **Coverage & Limitations** — what was skipped and what a human should
   verify next.

## Options

| Flag | Default | Purpose |
|---|---|---|
| `repo` | — | Path to the repository to audit |
| `-o, --output` | `audit-report.md` | Markdown report path |
| `--dry-run` | off | Build the prompt and print stats; send nothing |
| `--prompt-out PATH` | — | Also write the exact prompt to a file |
| `--max-tokens N` | `3500000` | Safety guard: abort before sending if the estimated prompt exceeds N tokens |
| `--max-output-tokens N` | `32000` | Generated-token budget (reasoning + report; SubQ recommends >16000) |
| `--reasoning-effort` | `high` | `low` (fast/cheap smoke test), `high`, or `max` (hardest audits). Reasoning cannot be turned off on Savant |
| `--max-file-bytes N` | `1000000` | Skip individual files larger than N bytes |
| `--exclude GLOB` | — | Extra gitignore-style exclude (repeatable) |
| `--include-lockfiles` | off | Include lockfiles (skipped by default: huge, low signal) |
| `--no-default-ignores` | off | Don't auto-skip `.git`/`node_modules`/build dirs |
| `--no-line-numbers` | off | Send raw text (saves tokens, weakens `file:line` citations) |
| `--model` / `--api-base` | `subq-savant-1.4` / `https://api.subq.ai/v1` | Overrides |
| `--env-file` | `~/.config/subq.env` | Where `SUBQ_API_KEY` is read from |
| `--no-stream` | off | Wait for the whole response in one non-streaming request (see the ~270s cutoff below — streaming is the default for a reason) |
| `--timeout` | `900` | Socket timeout in seconds; with streaming this is the idle gap between chunks, not a cap on total generation time |

## How files are selected

- Respects the repo's root `.gitignore` (globs, directory patterns,
  negation, anchored paths).
- Always skips VCS internals, `node_modules`, virtualenvs, build output,
  and caches (unless `--no-default-ignores`).
- Skips binary files (extension blocklist + content sniffing), lockfiles,
  files over `--max-file-bytes`, and symlinks that escape the repo.
- Everything skipped is counted by reason in the terminal output and in
  the report header — coverage is never a mystery.

## Streaming (default) and the ~270-second non-streaming cutoff

ContextMax streams the response by default (`stream: true`, Server-Sent
Events): it reads SSE chunks as they arrive, joins the `delta.content`
pieces into the report, captures `usage` if the API sends it in a final
chunk (and reports "not reported by API" honestly if it doesn't), and
prints progress (elapsed, chunks, report/reasoning characters) while a
long audit generates. It is still exactly **one** request with the whole
repository — streaming only changes how the answer comes back.

This is not a cosmetic choice. Measured live on 12 Dec 2026, three
non-streaming big-repo attempts were all cut off by the server at
**272–275 seconds** with `RemoteDisconnected: Remote end closed
connection without response`:

| Attempt | Repo | Est. input tokens | Reasoning | Died after |
|---|---|---:|---|---:|
| 1 | Django REST Framework (387 files) | ~1,323,228 | high | 274s |
| 2 | Django REST Framework (387 files) | ~1,323,228 | low | 275s |
| 3 | Werkzeug (267 files) | ~553,094 | low | 272s |

Repo size, reasoning effort, and output cap made no difference, and the
client timeout was 3 hours — the signature of a server/gateway-side
~270s cap on a single non-streaming request. Even a tiny-repo audit
needs ~161s of generation, so a big-repo report simply cannot finish
inside that window without streaming. `--no-stream` keeps the old
behaviour available, and if a connection does drop or time out,
ContextMax now exits with a clean, actionable error (how long it ran,
how much partial content arrived, what to change) instead of a Python
traceback. Full log: `examples/big-run-log.md`.

## Savant quirks ContextMax handles for you

Learned the hard way, encoded so you don't have to:

- `temperature` must be exactly `1` (anything else is HTTP 400).
- Reasoning is always on and reasoning tokens are billed as output and
  count against `max_tokens`. Too small an output budget returns
  `content: null` with `finish_reason: "length"` — ContextMax detects
  this and tells you exactly what to raise instead of writing an empty
  report.
- Input and output share the 4M-token window; the `--max-tokens` guard
  keeps the prompt from crowding out the answer.

## Privacy & safety

- The **entire repository is sent to the SubQ API**. Don't audit code you
  don't have the right to share, and check `--dry-run --prompt-out` first
  if you're unsure what's included. Your `.gitignore` is your friend:
  secrets files listed there never leave your machine.
- The API key is read at runtime from the environment or
  `~/.config/subq.env` and is never printed, logged, or written into the
  report.
- An LLM audit is a first pass, not a guarantee. Verify findings before
  acting; the report marks confidence per finding for exactly this reason.

## Development

```bash
python3 -m unittest discover -s tests -v   # stdlib only, no API calls
```

## Status

Built for the SubQ Contextmaxxing contest. The full-scale proof run is
done: on 12 Dec 2026 ContextMax audited the whole Django REST
Framework repository (387 files, 101,041 lines) in **one streaming
request** — measured usage **1,670,190 prompt tokens**, 26,249
completion tokens, 396.1s wall time, reasoning `high` — producing
`examples/big-audit-report.md` (4 Medium / 8 Low findings, spot-checked
against source, no invented CVEs). Full log, including the
non-streaming failures that motivated streaming:
`examples/big-run-log.md`.
