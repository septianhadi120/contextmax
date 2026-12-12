# ContextMax — Big Demo Run Log (12 Dec 2026 night, WIB)

Status: **FAILED — no report produced.** All three attempts (initial run +
2 retries, the maximum allowed for this task) were cut off by the server
with the identical error at the identical wall-clock point (~272–275 s).
`examples/big-audit-report.md` was therefore **not** created. No further
runs were attempted after retry 2.

Free window check: runs happened Sat 12 Dec 2026 19:48–20:03 WIB, well
inside the free Savant window (until Mon 14 Dec 2026 14:59 WIB). No paid
credit was intentionally spent; because no response ever returned, the API
reported no usage numbers, so measured token usage / actual charge for
these attempts is **unknown** (see cost section).

## Target selection (dry-run measured, nothing sent)

Shallow clones (`git clone --depth 1`) under `demo-target/`, read-only —
target code was never executed. Dry-run stats from
`python3 contextmax.py <repo> --dry-run` (token estimate = CLI heuristic,
chars/4 over the whole prompt incl. line numbers):

| Repo | License | Files | Lines | Bytes | Est. prompt tokens | Verdict |
|---|---|---:|---:|---:|---:|---|
| Django REST Framework | BSD-3-Clause | 387 | 101,041 | 4,835,074 | ~1,323,228 | **Chosen for run 1 + retry 1** — whole repo, no excludes; auth/permissions/throttling/serializers/parsers cross-file surface |
| Werkzeug | BSD-3-Clause | 267 | 49,218 | 1,959,094 | ~553,094 | **Chosen for retry 2** (smaller) — whole repo, no excludes; WSGI/routing/sessions/security/debugger surface |
| Flask | BSD-3-Clause | 231 | 36,338 | 1,447,561 | ~408,717 | Candidate, not run |
| Starlette | BSD-3-Clause | 148 | 31,950 | 1,421,395 | ~395,942 | Candidate, not run |
| Fastify | MIT | 396 | 104,821 | 3,154,090 | ~920,939 | Candidate, not run |
| Tornado | Apache-2.0 | 347 | 75,899 | 2,888,974 | ~821,406 | Candidate, not run |
| Sanic | MIT | 643 | 111,056 | 3,682,933 | ~1,059,482 | Candidate, not run |
| Litestar | MIT | 1,416 | 152,767 | 6,154,915 | ~1,739,016 | Above target range |
| PocketBase | MIT | 802 | 210,380 | 7,850,513 | ~2,238,178 | Above target range |
| Datasette | Apache-2.0 | 455 | 204,630 | 7,954,357 | ~2,259,278 | Above target range |
| FastAPI | MIT | 3,019 | 391,177 | 22,603,360 | ~5,591,303 | Over the CLI 3.5M guardrail; dry-run aborted, nothing sent |

Chosen targets, pinned:

- Django REST Framework — https://github.com/encode/django-rest-framework.git
  commit `4edaac7e2ea55bc57578a2753fc3bd401eea2777` (2026-12-09),
  BSD-3-Clause (`LICENSE.md`, Encode OSS Ltd), at
  `demo-target/django-rest-framework/`. Skipped by collector: 202 paths
  (139 binary extension, 62 binary content, 1 default-ignored dir).
- Werkzeug — https://github.com/pallets/werkzeug.git
  commit `0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f` (2026-11-09),
  BSD-3-Clause (`LICENSE.txt`, Pallets), at `demo-target/werkzeug/`.
  Skipped by collector: 28 paths (21 binary extension, 6 binary content,
  1 default-ignored dir).

Other candidate clones remain in `demo-target/candidates/` (~141 MB) as
fallbacks. No `--exclude` was used in any actual run: both targets went in
as the whole repository in one request, no chunking/RAG.

For reference, a scoped DRF variant was also dry-run measured but not run:
excluding `tests/**`, `docs/**`, `rest_framework/locale/**` gives
171 files / 21,255 lines / 1,912,355 bytes / ~506,908 est. tokens.

## Attempts

Model `subq-savant-1.4`, temperature 1 (CLI-enforced), API key read by the
CLI from `~/.config/subq.env` (never printed). Client `--timeout 10800`
(3 h) on every attempt — the client never timed out; the server closed
the connection first, every time at ~272–275 s.

| # | Start (WIB) | Repo | Est. input tokens | Reasoning | Max output | Duration | Result |
|---|---|---|---:|---|---:|---:|---|
| Run 1 | 12 Dec 19:48:49 | Django REST Framework | ~1,323,228 | high | 64,000 | 274 s | `RemoteDisconnected` |
| Retry 1 | 12 Dec 19:53:34 | Django REST Framework | ~1,323,228 | low | 32,000 | 275 s | `RemoteDisconnected` |
| Retry 2 | 12 Dec 19:58:52 | Werkzeug | ~553,094 | low | 32,000 | 272 s | `RemoteDisconnected` |

Commands:

```bash
python3 -u contextmax.py demo-target/django-rest-framework \
  -o examples/big-audit-report.md \
  --reasoning-effort high --timeout 10800 --max-output-tokens 64000

python3 -u contextmax.py demo-target/django-rest-framework \
  -o examples/big-audit-report.md \
  --reasoning-effort low --timeout 10800 --max-output-tokens 32000

python3 -u contextmax.py demo-target/werkzeug \
  -o examples/big-audit-report.md \
  --reasoning-effort low --timeout 10800 --max-output-tokens 32000
```

Exact error, identical on all three attempts (traceback tail):

```
File ".../contextmax.py", line 461, in call_savant
    with urllib.request.urlopen(request, timeout=timeout) as response:
...
http.client.RemoteDisconnected: Remote end closed connection without response
```

Note: `call_savant` catches `HTTPError`/`URLError` but not
`RemoteDisconnected`, so the CLI dies with a raw traceback instead of its
clean error message. (Observation only — CLI was not edited in this task.)

## Diagnosis

Three attempts differing in repo size (1.32M vs 553k est. tokens),
reasoning effort (high vs low) and output cap (64k vs 32k) all died at
272–275 s. That signature points to a **server/gateway-side ~270 s cap on
a single non-streaming request**, not to client timeout, repo size, or
reasoning settings. Context: the earlier tiny-repo run (1,678 prompt
tokens, low effort, 10,596 completion tokens) succeeded in 161.0 s — i.e.
even a trivial audit needs ~2.7 minutes of generation, so a big-repo
report cannot finish inside a ~270 s non-streaming window.

Implication for the contest build: the one-request design needs
**streaming** (`stream: true`, SSE) so tokens flow while the model works
and the connection stays alive, or an async/polling mode if SubQ offers
one. Alternatives that stay within the current CLI — much smaller repo
and/or a much smaller `--max-output-tokens` — would shrink the
long-context proof and risk truncated/empty reports (reasoning tokens
count against the output budget). Which route to take is a build decision
for the CLI owner; the free window runs until Mon 14 Dec 14:59 WIB.

## Cost

No response returned on any attempt, so the API reported no `usage`:
measured prompt/completion tokens and actual charge are unknown. Runs were
inside the free window. List-price equivalent of the input alone
($0.10/1M input tokens, estimate from the CLI heuristic):
run 1 / retry 1 ≈ $0.13 each, retry 2 ≈ $0.06, plus unknown output
($0.50/1M). The $15 credit was not intentionally spent.

## Report verification / spot-check

Not applicable: no report was produced, so there are no findings,
file:line citations, or attack chains to spot-check, and no invented-CVE
check to run. `examples/big-audit-report.md` does not exist; the only
report in `examples/` remains the earlier `tiny-audit-report.md`.

---

## Streaming fix + successful big run (12 Dec 2026, later that night, WIB)

Status: **SUCCESS — `examples/big-audit-report.md` produced** (26,275
bytes, all 9 report sections, finish_reason=stop).

### What changed in the CLI

`contextmax.py` now streams by default (`stream: true`, SSE): it reads
chunks as they arrive, joins `delta.content`, counts
`reasoning_content` characters, captures `usage` from the final chunk
when the API sends it, and prints progress every ~30s. `--no-stream`
keeps the old behaviour. `RemoteDisconnected` / `ConnectionResetError` /
`IncompleteRead` / timeouts now exit with a clean, actionable error
(elapsed time, partial characters received, what to change — including
the measured ~272–275s non-streaming cutoff when `--no-stream` was
used) instead of a traceback. Unit tests grew from 4 to 12 (SSE parsing
with mock data, streaming payload shape, clean connection errors; no
API calls), all passing:
`python3 -m unittest discover -s tests -v` → 12 tests OK.

### Tiny-repo streaming test (before the big run)

```bash
python3 -u contextmax.py examples/tiny-repo \
  -o examples/tiny-streaming-report.md \
  --reasoning-effort low --timeout 1800 --max-output-tokens 32000
```

20:05:10–20:08:46 WIB. First chunk after ~1s, reasoning streamed
continuously (27,703 reasoning chars), report text followed.
**Done in 216.0s, finish_reason=stop, usage captured from the stream:
prompt 1,678 / completion 11,224 / total 12,902 tokens**, list-price
estimate ~$0.005780 (inside the free window, so no actual charge
expected). Report: `examples/tiny-streaming-report.md` (15,755 bytes,
9 sections).

### Big run: Django REST Framework, streaming, reasoning high

```bash
python3 -u contextmax.py demo-target/django-rest-framework \
  -o examples/big-audit-report.md \
  --reasoning-effort high --timeout 10800 --max-output-tokens 64000
```

- **Attempt 1 (20:08:48 WIB): interrupted by a local runtime restart**
  at ~257–281s (2,907 chunks received, first chunk at 65s), *not* by
  the API — no server error was observed and no report was written.
  This does not count as evidence about the ~270s cutoff either way.
- **Retry 1 (20:13:33 WIB, detached so a restart could not kill it):
  SUCCESS.** First chunk at 9s, chunks flowed continuously
  (~450/30s), the run sailed past the 272–275s non-streaming wall,
  reasoning totalled 98,286 chars, report text started around 310s.
  **Done in 396.1s, finish_reason=stop.**
  Raw progress log: `examples/big-run-streaming.log`.

Measured usage (reported by the API in the final streaming chunk):
**prompt 1,670,190 / completion 26,249 / total 1,696,439 tokens** for
387 files / 101,041 lines / 4,835,074 bytes in ONE request. Note the
CLI's chars/4 heuristic estimated ~1,323,228 prompt tokens — the real
tokenizer count is ~26% higher, so the heuristic under-counts on this
repo (worth remembering for the 3.5M guardrail).

Cost: run inside the free Savant window (until Mon 14 Dec 2026
14:59 WIB), so no paid credit was intentionally spent. The CLI's
list-price estimate was **~$0.029831**, which implies almost the whole
prompt was served from cache (the identical prompt from the
interrupted attempt; cached input lists at $0.01/1M). Uncached
list-price equivalent: 1,670,190 × $0.10/1M + 26,249 × $0.50/1M ≈
**$0.18**.

### Spot-check of the big report (5 findings vs. source)

Checked against `demo-target/django-rest-framework/` at the pinned
commit. **No CVE is claimed anywhere in the report** (grep for `CVE-`
returns nothing), consistent with the prompt rules.

| Finding | Report cite | Source check | Verdict |
|---|---|---|---|
| M1 unthrottled `obtain_auth_token` | `authtoken/views.py:8-12`, `:30` | `throttle_classes = ()`, `permission_classes = ()` at lines 9–10; `Token.objects.get_or_create` at line 30 | Accurate |
| M2 XFF throttle spoofing | `throttling.py:29-40`, `settings.py:65` | `x-forwarded-for` read at line 29, whole-header fallback return at line 40, `'NUM_PROXIES': None` at settings line 65 | Accurate |
| M3 `$` → `iregex` search | `filters.py:56-61`, `:80`, `:110`, `:160` | `'$': 'iregex'` line 60; unbounded `CharField` line 80; `LOOKUP_SEP.join` line 110; `queryset.filter(reduce(...))` line 160 | Accurate |
| M4 all views `csrf_exempt` | `views.py:143-149`, `authentication.py:130`, `:135-148` | `return csrf_exempt(view)` line 149 with the exact comment; `enforce_csrf` called line 130, defined line 135 | Accurate |
| L2 workflow input in shell | `.github/workflows/prepare-release.yml:19` | Line 19 interpolates `${{ github.event.inputs.version }}` into the validation `run:` shell | Accurate |

Also verified: the report's "DRF 3.18.3" matches
`rest_framework/__init__.py:11`, and its docs citations for M1/M2
(`docs/api-guide/authentication.md` ~200–215,
`docs/api-guide/throttling.md` ~88–92) point at the right passages.
One cosmetic model glitch: the findings table contains a stray `` `ifc` ``
token in the cursor-pagination row. Severities are the model's
judgement (4 Medium / 8 Low, no Critical/High) — plausible for a
mature framework, but still a first pass for a human to triage.

### Conclusion

Streaming removes the ~270s wall: a 1.67M-token measured prompt
(387 files, whole repo, no chunking/RAG) completed in 396.1s in one
request. The earlier non-streaming failures above stand as the
measured evidence for why streaming is now the default.
