# ContextMax One-Shot Repo Audit — `tiny-repo`

> Generated 2026-12-12 13:08 UTC by ContextMax in **one** request to
> `subq-savant-1.4` (4M-token context). No chunking, no embeddings, no RAG:
> the entire repository below was in a single context window.
>
> | Scope | Value |
> |---|---|
> | Files in the single request | 6 |
> | Lines | 87 |
> | Bytes | 1,969 |
> | Estimated prompt tokens (chars/4) | ~1,483 |
> | Reasoning effort | low |
> | Response mode | streaming (SSE) |
> | API usage | prompt 1678, completion 11224, total 12902 tokens |
> | Estimated cost | ~$0.005780 at list price ($0.1/1M in, $0.5/1M out; promotions may make the actual charge lower) |
> | Wall time | 216.0s |

---

## 1. Executive Summary

`tiny-repo` is a small Flask demo shop API backed by SQLite, with product search, a file-export helper, and an unfinished admin endpoint. Its overall risk posture is **critical**: the HTTP layer passes untrusted request parameters directly into a SQL string and into a shell command, and an unauthenticated admin route returns password hashes. Debug mode is also enabled in configuration and the development server is bound to `0.0.0.0`. The single most important thing to fix first is the `/export` command injection, because it gives an attacker direct remote code execution.

## 2. Audit Scope & Long-Context Proof

- **Files:** 6
- **Lines of code/text:** 87
- **Bytes:** 1,969
- **File types:** `.py`: 4, no extension: 1, `.txt`: 1
- **Skipped paths:** none

The entire repository was analyzed in one request with no chunking and no retrieval/RAG step. The following conclusions required seeing distant files together:

- The SQL injection is only fully visible by connecting the HTTP source in `app.py:16`–`app.py:17` to the SQL sink in `db.py:14`–`db.py:15`.
- The command injection spans `app.py:23`–`app.py:24`, `utils.py:8`, and the `shell=True` sink at `utils.py:9`.
- The debug-mode exposure is a three-file chain: `config.py:3` sets the flag, `app.py:11` applies it, and `app.py:35` binds the debug server to all interfaces.
- The password-hash disclosure requires connecting the unauthenticated route at `app.py:31` to the query and return value at `db.py:22`–`db.py:24`.

## 3. Architecture Map

**Entry points**

- Flask application and route registrations: `/search` at `app.py:14`, `/export` at `app.py:21`, `/admin/users` at `app.py:28`.
- Process entry point: `app.py:34`–`app.py:35`, running the Flask development server on `0.0.0.0:5000`.

**Main components**

- `app.py`: HTTP request handling, Flask configuration, and response serialization (`app.py:9`–`app.py:31`).
- `config.py`: application configuration constants (`config.py:3`–`config.py:5`).
- `db.py`: SQLite connection and query helpers (`db.py:8`–`db.py:24`).
- `utils.py`: export and template-loading filesystem helpers (`utils.py:7`–`utils.py:15`).
- `requirements.txt`: Python dependency declarations (`requirements.txt:1`–`requirements.txt:4`).
- `.gitignore`: excludes local database, exports, and `.env` files (`.gitignore:1`–`.gitignore:4`).

**Data flow and trust boundaries**

- Untrusted HTTP query parameters cross from the Flask routes into database and shell operations: `app.py:16`–`app.py:17` → `db.py:14`–`db.py:15`; `app.py:23`–`app.py:24` → `utils.py:8`–`utils.py:9`.
- The `/admin/users` route has no authentication boundary at all (`app.py:28`–`app.py:31`) and returns password hashes from `db.py:22`–`db.py:24`.
- Configuration crosses into runtime behavior through `app.py:10`–`app.py:11`; `config.DATABASE_URL` at `config.py:5` is not actually used by `db.py`, which hard-codes `DB_PATH` at `db.py:5`.

```mermaid
flowchart LR
  Client[HTTP client] --> Search["app.py /search<br/>app.py:14"]
  Client --> Export["app.py /export<br/>app.py:21"]
  Client --> Admin["app.py /admin/users<br/>app.py:28"]
  Search --> SearchDB["db.py search_products<br/>db.py:12"]
  Export --> ExportUtil["utils.py run_export<br/>utils.py:7"]
  Admin --> AllUsers["db.py all_users<br/>db.py:20"]
  SearchDB --> SQLite[(SQLite shop.db)]
  AllUsers --> SQLite
  ExportUtil --> Shell["OS shell<br/>utils.py:9"]
  Config["config.py<br/>config.py:3-5"] --> FlaskConfig["Flask config<br/>app.py:10-11"]
  FlaskConfig --> Search
  FlaskConfig --> Export
  FlaskConfig --> Admin
```

## 4. Security Findings

| Severity | Finding | Location | Confidence |
|---|---|---|---|
| Critical | Command injection in `/export` | `app.py:23`, `app.py:24`, `utils.py:9` | Confirmed |
| Critical | SQL injection in `/search` | `app.py:16`, `app.py:17`, `db.py:14`, `db.py:15` | Confirmed |
| High | Unauthenticated `/admin/users` exposes password hashes | `app.py:28`, `app.py:31`, `db.py:22`, `db.py:24` | Confirmed |
| High | Flask debug mode enabled on all interfaces | `config.py:3`, `app.py:11`, `app.py:35` | Confirmed |
| Medium | Hard-coded Flask secret key | `config.py:4`, `app.py:10` | Confirmed |
| Medium | Unpinned and outdated dependencies | `requirements.txt:1`, `requirements.txt:2`, `requirements.txt:3`, `requirements.txt:4` | Needs verification |
| Low | Path traversal in `load_template` | `utils.py:13`, `utils.py:14` | Likely |
| Low | Database connections leak on exceptions | `db.py:13`, `db.py:16`, `db.py:21`, `db.py:23` | Confirmed |

### Critical — Command injection in `/export`

**Evidence**

- `app.py:23`: `filename = request.args.get("name", "report")`
- `app.py:24`: `path = utils.run_export(filename)`
- `utils.py:8`: `output = f"/tmp/exports/{filename}.csv"`
- `utils.py:9`: `subprocess.run(f"cp data/products.csv {output}", shell=True)`

**Impact.** An attacker can execute arbitrary shell commands as the application user by supplying shell metacharacters in `name`; this is remote code execution.

**Remediation.** Do not use `shell=True`. Use an argument list or, better, `shutil.copyfile` with a validated destination. Reject path separators and shell metacharacters, for example with `werkzeug.utils.secure_filename`, and resolve the final path under `/tmp/exports` with `os.path.commonpath`.

### Critical — SQL injection in `/search`

**Evidence**

- `app.py:16`: `term = request.args.get("q", "")`
- `app.py:17`: `rows = db.search_products(term)`
- `db.py:14`: `query = "SELECT id, name, price FROM products WHERE name LIKE '%" + term + "%'"`
- `db.py:15`: `rows = conn.execute(query).fetchall()`

**Impact.** An attacker can alter the SQL query and read arbitrary data from the SQLite database, including the `users` table contents, via `UNION` or boolean-based payloads.

**Remediation.** Use a parameterized query:

```python
query = "SELECT id, name, price FROM products WHERE name LIKE ?"
rows = conn.execute(query, (f"%{term}%",)).fetchall()
```

Also manage the connection with `try/finally` or `contextlib.closing`.

### High — Unauthenticated `/admin/users` exposes password hashes

**Evidence**

- `app.py:30`: `# TODO: add authentication before launch`
- `app.py:31`: `return jsonify(db.all_users())`
- `db.py:22`: `rows = conn.execute("SELECT id, email, password_hash FROM users").fetchall()`
- `db.py:24`: returns `password_hash` in the JSON-serializable dictionaries

**Impact.** Anyone who can reach the service can enumerate user emails and obtain password hashes for offline cracking.

**Remediation.** Add authentication and authorization before the route can return data. Never return `password_hash` from an API; select and return only non-sensitive fields such as `id` and `email`. Add rate limiting and audit logging for admin access.

### High — Flask debug mode enabled on all interfaces

**Evidence**

- `config.py:3`: `DEBUG = True`
- `app.py:11`: `app.config["DEBUG"] = config.DEBUG`
- `app.py:35`: `app.run(host="0.0.0.0", port=5000, debug=config.DEBUG)`

**Impact.** Debug mode exposes detailed tracebacks and enables the Werkzeug interactive debugger, which can lead to code execution if the service is reachable and an exception is triggered.

**Remediation.** Default `DEBUG` to `False`, load it from an environment variable, and never enable the debugger in production. Bind the development server to `127.0.0.1` or remove `app.run` entirely in favor of a production WSGI server.

### Medium — Hard-coded Flask secret key

**Evidence**

- `config.py:4`: `SECRET_KEY = "EXAMPLE-ONLY-not-a-real-secret"`
- `app.py:10`: `app.config["SECRET_KEY"] = config.SECRET_KEY`

**Impact.** If deployed with this value, an attacker who knows it can forge Flask session cookies or other signed values, undermining authentication and CSRF protections that rely on the secret.

**Remediation.** Read the secret from a managed environment variable or secret store, fail closed if it is missing, and rotate any deployed value. Do not commit real secrets; `.gitignore` already excludes `.env` at `.gitignore:4`.

### Medium — Unpinned and outdated dependencies

**Evidence**

- `requirements.txt:1`: `flask`
- `requirements.txt:2`: `requests==2.19.1`
- `requirements.txt:3`: `pyyaml`
- `requirements.txt:4`: `gunicorn>=20.0`

**Impact.** Builds are not reproducible, and `requests==2.19.1` is a very old pinned release. Whether any specific dependency version is vulnerable must be checked against a vulnerability database rather than assumed.

**Remediation.** Pin exact versions in a lock file, add hashes where practical, upgrade `requests` to a maintained release, and run `pip-audit`, OSV, or an equivalent scanner in CI. Remove dependencies that are not imported anywhere in this repository.

### Low — Path traversal in `load_template`

**Evidence**

- `utils.py:13`: `def load_template(name):`
- `utils.py:14`: `with open(os.path.join("templates", name)) as handle:`

**Impact.** If a future caller passes untrusted `name`, values such as `../config.py` can read files outside `templates`. No caller exists in this repository today, so this is a latent issue.

**Remediation.** Normalize the joined path and verify it remains under the `templates` directory, or restrict `name` to an allowlist of known template files.

### Low — Database connections leak on exceptions

**Evidence**

- `db.py:13`: `conn = _connect()`
- `db.py:15`: `rows = conn.execute(query).fetchall()`
- `db.py:16`: `conn.close()`
- `db.py:21`: `conn = _connect()`
- `db.py:23`: `conn.close()`

**Impact.** If `execute` raises, the connection is never closed, which can exhaust SQLite handles under repeated failures.

**Remediation.** Use `try/finally` or `contextlib.closing`, for example `with closing(_connect()) as conn:`.

## 5. Cross-File Attack Chains

1. **Remote code execution via `/export`.**  
   Attacker controls `name` → `app.py:23` → `app.py:24` → `utils.py:8` builds the output path → `utils.py:9` passes it to `subprocess.run(..., shell=True)`. This is credible and direct; the shell interprets metacharacters in `filename`.

2. **Database exfiltration via `/search`.**  
   Attacker controls `q` → `app.py:16` → `app.py:17` → `db.py:14` concatenates the value into SQL → `db.py:15` executes it → `app.py:18` returns the rows as JSON. A payload such as `' UNION SELECT id,email,password_hash FROM users--` can place user data into the returned columns. This chain is only visible by connecting the route in `app.py` to the query helper in `db.py`.

3. **Unauthenticated credential disclosure via `/admin/users`.**  
   Any HTTP client → `app.py:28` route with no auth check → `app.py:31` calls `db.all_users()` → `db.py:22` selects `password_hash` → `db.py:24` returns it → response JSON. This is credible without any exploit beyond a single GET request.

4. **Debugger-assisted compromise.**  
   `config.py:3` enables debug → `app.py:11` applies it to Flask → `app.py:35` exposes the debug server on `0.0.0.0`. If an exception is triggered, the Werkzeug debugger may expose interactive traceback functionality. This chain depends on deployment reachability and debugger protection, so it should be verified at runtime.

## 6. Risky Dependencies

Only `requirements.txt` is present; there are no other manifests, lock files, or install scripts in the repository.

- `flask` is unpinned (`requirements.txt:1`). A resolver may install different versions across environments.
- `requests==2.19.1` pins a 2018-era release (`requirements.txt:2`). It should be checked against OSV/NVD and upgraded; no specific CVE is asserted here.
- `pyyaml` is unpinned (`requirements.txt:3`) and is not imported anywhere in the repository, so it appears unused.
- `gunicorn>=20.0` has only a lower bound (`requirements.txt:4`), allowing older 20.x releases depending on the environment.
- There are no `--index-url`, VCS, local-path, or install-script entries in `requirements.txt`, and no unusual package names were found.

## 7. Reliability & Code-Quality Risks

- **Export ignores subprocess failure.** `utils.py:9` does not use `check=True`, and `utils.py:10` returns the output path regardless of whether `cp` succeeded. The `/tmp/exports` directory is also assumed to exist (`utils.py:8`).
- **Database connection leaks.** `db.py:13`–`db.py:16` and `db.py:21`–`db.py:23` close connections only on the success path.
- **Configuration drift.** `config.py:5` defines `DATABASE_URL`, but `db.py:5` hard-codes `DB_PATH = "shop.db"` and never uses the configured URL.
- **No route error handling.** `app.py:14`–`app.py:31` has no exception handling; combined with debug mode at `app.py:11`, errors may expose stack traces.
- **Dead/latent helper.** `utils.load_template` at `utils.py:13`–`utils.py:15` is not called anywhere in this repository, so its path-traversal risk is currently latent rather than reachable.

## 8. Prioritized Remediation Roadmap

**Now**

- Remove `shell=True` and validate/contain the export filename. Tie: command injection finding. Effort: **S**.
- Replace SQL string concatenation with parameterized queries. Tie: SQL injection finding. Effort: **S**.
- Add authentication/authorization to `/admin/users` and stop returning `password_hash`. Tie: admin disclosure finding. Effort: **M**.
- Disable debug mode by default and stop binding the development server to `0.0.0.0`. Tie: debug exposure finding. Effort: **S**.

**Next**

- Move `SECRET_KEY` to an environment/secret manager and rotate it. Tie: hard-coded secret finding. Effort: **S**.
- Pin and lock dependencies, upgrade `requests`, and add a vulnerability scan to CI. Tie: dependency finding. Effort: **M**.
- Harden `load_template` path handling before any caller uses it. Tie: path traversal finding. Effort: **S**.
- Use `try/finally` or `contextlib.closing` for SQLite connections. Tie: connection leak finding. Effort: **S**.
- Fix export error handling and reconcile `DATABASE_URL` with `DB_PATH`. Tie: reliability risks. Effort: **S**.

**Later**

- Add route-level error handling, tests for the search/export/admin paths, and CI checks for secrets and dependency vulnerabilities.
- Review deployment configuration outside the repository: environment variables, reverse proxy exposure, debugger reachability, and `/tmp/exports` permissions.

## 9. Coverage & Limitations

The entire repository was sent and reviewed statically. No runtime behavior was executed, and no dependency vulnerability database was queried. The repository contains no tests, templates, `data/products.csv`, `shop.db`, or `.env`, so those runtime artifacts could not be inspected. Whether `DEBUG` is enabled in a real deployment, whether `/tmp/exports` exists, and whether the admin route is protected by an upstream proxy are outside the source and must be checked by a human. Password hashing algorithm and user data were not available for review. Secret management, deployed dependency versions, and production WSGI configuration should be verified next.
