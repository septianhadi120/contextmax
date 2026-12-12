# ContextMax One-Shot Repo Audit — `tiny-repo`

> Generated 2026-12-12 12:37 UTC by ContextMax in **one** request to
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
> | API usage | prompt 1678, completion 10596, total 12274 tokens |
> | Estimated cost | ~$0.005466 at list price ($0.1/1M in, $0.5/1M out; promotions may make the actual charge lower) |
> | Wall time | 161.0s |

---

## 1. Executive Summary

This is a small Flask-based demo shop API with three HTTP routes: product search, CSV export, and an admin user listing. Its overall risk posture is critical: unauthenticated request parameters reach a SQL query and a shell command, and an unauthenticated admin route returns password hashes. Debug mode is enabled by default and, when the file is run directly, the development server binds to all interfaces. The single most important thing to fix first is the export command injection at `app.py:23` → `utils.py:9`, because it gives an unauthenticated attacker arbitrary command execution as the application user.

## 2. Audit Scope & Long-Context Proof

Scope: **6 files**, **87 lines**, **1,969 bytes**; file types were **4 × .py**, **1 × no extension**, **1 × .txt**; **0 paths skipped**. The entire repository was analyzed in one request with no chunking and no retrieval/RAG.

Conclusions in this report that required seeing distant files together:

- The SQL injection is only visible by connecting the HTTP source at `app.py:16` to the string-built SQL and execution sink at `db.py:14` and `db.py:15`.
- The OS command injection is only visible by connecting the request parameter at `app.py:23` to the `shell=True` sink at `utils.py:9`.
- The debugger exposure is only visible by combining `config.py:3`, `app.py:11`, and `app.py:35`.
- The password-hash disclosure is only visible by connecting the unauthenticated route at `app.py:28` to the user query and serialization at `db.py:22` and `db.py:24`.

## 3. Architecture Map

Entry point: the Flask application object at `app.py:9`. Configuration is copied from `config.py` into the Flask app at `app.py:10` and `app.py:11`.

Main components:

- **HTTP routes** in `app.py`: `/search` at `app.py:14`, `/export` at `app.py:21`, `/admin/users` at `app.py:28`.
- **Configuration** in `config.py`: `DEBUG` at `config.py:3`, `SECRET_KEY` at `config.py:4`, and an unused `DATABASE_URL` at `config.py:5`.
- **Database layer** in `db.py`: SQLite connection at `db.py:8`, product search at `db.py:12`, and user listing at `db.py:20`.
- **Utilities** in `utils.py`: shell-backed export at `utils.py:7` and template loading at `utils.py:13`.

Data flow and trust boundaries: untrusted HTTP query parameters cross directly into SQL (`app.py:16` → `db.py:14`) and into a shell command (`app.py:23` → `utils.py:9`). The admin route has no authentication boundary at all (`app.py:28`, `app.py:30`). The debug setting crosses from configuration into both the app object (`app.py:11`) and the development server (`app.py:35`).

```mermaid
flowchart LR
    U[HTTP client] -->|GET /search?q=| A[Flask route app.py:14]
    U -->|GET /export?name=| B[Flask route app.py:21]
    U -->|GET /admin/users| C[Flask route app.py:28]
    A --> D[db.search_products db.py:12]
    B --> E[utils.run_export utils.py:7]
    C --> F[db.all_users db.py:20]
    D --> G[(SQLite shop.db db.py:5)]
    F --> G
    E --> H[subprocess shell utils.py:9]
    I[config.py:3] --> A
    I --> B
    I --> C
```

## 4. Security Findings

| Severity | Finding | Location | Confidence |
|---|---|---|---|
| Critical | OS command injection in `/export` | `app.py:23` → `utils.py:9` | Confirmed |
| Critical | SQL injection in `/search` | `app.py:16` → `db.py:14` | Confirmed |
| High | Unauthenticated admin endpoint returns password hashes | `app.py:28` → `db.py:22` | Confirmed |
| High | Debug mode enabled and bound to all interfaces when run directly | `config.py:3`, `app.py:35` | Confirmed config; exploitation conditional |
| Medium | Hardcoded Flask secret key | `config.py:4` | Confirmed |
| Medium | Unpinned and outdated dependency resolution | `requirements.txt:1` | Confirmed |
| Low | Path traversal in unused template loader | `utils.py:13` | Likely; not currently reachable |
| Low | Resource leaks and ignored export failure | `db.py:13`, `utils.py:9` | Confirmed |

### 4.1 Critical — OS command injection in `/export`

**Evidence:**

```python
app.py:23    filename = request.args.get("name", "report")
utils.py:8   output = f"/tmp/exports/{filename}.csv"
utils.py:9   subprocess.run(f"cp data/products.csv {output}", shell=True)
```

**Impact:** an unauthenticated attacker controls part of a shell command. Shell metacharacters in `name` can execute arbitrary commands as the application user, leading to full host compromise.

**Remediation:** remove `shell=True`; pass an argument vector, for example `subprocess.run(["cp", "data/products.csv", output], check=True)`, or use `shutil.copyfile`. Validate `filename` with an allowlist such as `^[A-Za-z0-9_-]+$` and reject path separators.

### 4.2 Critical — SQL injection in `/search`

**Evidence:**

```python
app.py:16    term = request.args.get("q", "")
db.py:14     query = "SELECT id, name, price FROM products WHERE name LIKE '%" + term + "%'"
db.py:15     rows = conn.execute(query).fetchall()
```

**Impact:** unauthenticated SQL injection. An attacker can use `UNION` against the three-column query to read `users.email` and `users.password_hash` from `db.py:22`, or otherwise manipulate the SQLite database.

**Remediation:** use a parameterized query: `conn.execute("SELECT id, name, price FROM products WHERE name LIKE ?", (f"%{term}%",))`. Add input length limits and avoid returning sensitive columns from any shared database.

### 4.3 High — Unauthenticated admin endpoint returns password hashes

**Evidence:**

```python
app.py:28    @app.route("/admin/users")
app.py:30    # TODO: add authentication before launch
app.py:31    return jsonify(db.all_users())
db.py:22     rows = conn.execute("SELECT id, email, password_hash FROM users").fetchall()
db.py:24     return [{"id": r[0], "email": r[1], "password_hash": r[2]} for r in rows]
```

**Impact:** anyone who can reach the service receives every user’s email and password hash. That enables offline password cracking and account takeover where hashes are reused or weak.

**Remediation:** require authentication and authorization before `app.py:31`, and never serialize `password_hash`. Select only the fields the admin UI needs; add rate limiting and audit logging.

### 4.4 High — Debug mode enabled and bound to all interfaces

**Evidence:**

```python
config.py:3  DEBUG = True
app.py:11    app.config["DEBUG"] = config.DEBUG
app.py:35    app.run(host="0.0.0.0", port=5000, debug=config.DEBUG)
```

**Impact:** running `python app.py` exposes the Werkzeug debugger on all interfaces. If reachable, the debugger can lead to code execution and leaks stack traces and environment details.

**Remediation:** default `DEBUG` to `False`, override only from a local environment variable, and never run the Flask development server in production. Use Gunicorn and bind to `127.0.0.1` for local development.

### 4.5 Medium — Hardcoded Flask secret key

**Evidence:**

```python
config.py:4  SECRET_KEY = "EXAMPLE-ONLY-not-a-real-secret"
```

**Impact:** if this value is reused in a deployment, session cookies and other Flask-signed data can be forged. The `.env` entry in `.gitignore:4` is not actually used by `config.py`.

**Remediation:** load the secret from a secret manager or environment variable, generate a strong random value, and rotate any deployed secret that resembles this one.

### 4.6 Medium — Unpinned and outdated dependency resolution

**Evidence:** `requirements.txt:1` (`flask`), `requirements.txt:2` (`requests==2.19.1`), `requirements.txt:3` (`pyyaml`), `requirements.txt:4` (`gunicorn>=20.0`).

**Impact:** builds are not reproducible and may silently upgrade to incompatible or vulnerable versions. `requests==2.19.1` is a very old pin and should be checked against current advisories. `requests` and `pyyaml` are not imported anywhere in the four Python files (`app.py:3`, `db.py:3`, `utils.py:3`), so they may be unnecessary attack surface.

**Remediation:** pin every direct and transitive dependency with a lockfile and hashes, run `pip-audit` or OSV scanning, and remove unused direct dependencies after confirming no runtime need.

### 4.7 Low — Path traversal in unused template loader

**Evidence:**

```python
utils.py:13  def load_template(name):
utils.py:14      with open(os.path.join("templates", name)) as handle:
```

**Impact:** if `name` becomes user-controlled, `../` or an absolute path escapes the `templates` directory. No current route calls `load_template`, so this is not presently reachable.

**Remediation:** reject absolute paths, use `os.path.basename`, resolve the final path, and verify it is inside the templates directory before opening.

### 4.8 Low — Resource leaks and ignored export failure

**Evidence:** `db.py:13`–`db.py:16` and `db.py:21`–`db.py:24` open connections and close them only on the success path. `utils.py:9` calls `subprocess.run` without `check=True`, so a failed copy is reported as successful.

**Impact:** database handles can leak on exceptions, and `/export` can return a path even when nothing was written.

**Remediation:** use context managers for SQLite connections and `check=True` with explicit error handling in the export path.

## 5. Cross-File Attack Chains

1. **Unauthenticated remote command execution:** attacker sends `GET /export?name=...` → `app.py:21` route → `app.py:23` reads `name` → `utils.py:8` interpolates it into `output` → `utils.py:9` executes with `shell=True`. This requires no authentication and is the highest-impact chain.
2. **SQL injection to credential theft:** attacker sends `GET /search?q=...` → `app.py:16` reads `q` → `db.py:14` concatenates it into SQL → `db.py:15` executes it. A `UNION` can read the same `users` table used by `db.py:22`, exposing password hashes.
3. **Direct credential disclosure:** attacker sends `GET /admin/users` → `app.py:28` has no auth check → `app.py:31` calls `db.all_users()` → `db.py:22` selects `password_hash` → `db.py:24` serializes it into JSON.
4. **Debugger exposure:** `config.py:3` sets `DEBUG = True` → `app.py:11` applies it to the Flask app → `app.py:35` starts the development server on `0.0.0.0`. If the port is reachable, the debugger is an additional code-execution path.

`utils.load_template` at `utils.py:13` has no caller in this repository, so there is no credible end-to-end chain for it today.

## 6. Risky Dependencies

The only manifest is `requirements.txt`.

- `requirements.txt:1` — `flask` is unpinned; any resolver result is possible.
- `requirements.txt:2` — `requests==2.19.1` is a very old pin. I am not asserting a specific CVE; check this exact version against OSV, GitHub Advisory, and the PyPA advisory database before deployment.
- `requirements.txt:3` — `pyyaml` is unpinned and is not imported by the repository code. Pin it or remove it if unused.
- `requirements.txt:4` — `gunicorn>=20.0` has only a lower bound; a future major version could break the deployment.

There are no install scripts, no suspicious package names, and no hashes or lockfile in the repository. The absence of a lockfile is itself a supply-chain reproducibility risk.

## 7. Reliability & Code-Quality Risks

- **Database connections leak on exceptions** at `db.py:13` and `db.py:21`; `conn.close()` is only reached on success.
- **Export failures are silent** at `utils.py:9`; `subprocess.run` returns a non-zero status without raising, and `/export` still reports success at `app.py:25`.
- **Configured database URL is ignored**: `config.py:5` defines `DATABASE_URL`, but `db.py:5` hardcodes `DB_PATH = "shop.db"`. A deployment that sets `DATABASE_URL` would still connect to the local file.
- **Search has no limit or pagination** at `app.py:16`–`app.py:18` and `db.py:15`, so a broad `LIKE` query can return and serialize the entire products table.
- **Template loading has no path or encoding handling** at `utils.py:14`; errors propagate as generic exceptions.

## 8. Prioritized Remediation Roadmap

**Now**

- Remove `shell=True` and validate `filename` in the export path (§4.1) — **S**.
- Parameterize the `/search` SQL query (§4.2) — **S**.
- Add authentication/authorization to `/admin/users` and stop returning `password_hash` (§4.3) — **M**.
- Default `DEBUG` to `False` and stop binding the development server to `0.0.0.0` (§4.4) — **S**.

**Next**

- Move `SECRET_KEY` to an environment/secret manager and rotate it (§4.5) — **S**.
- Pin dependencies with a lockfile and run an advisory scan; remove unused packages (§4.6) — **M**.
- Canonicalize and constrain `load_template` paths before any route uses it (§4.7) — **S**.

**Later**

- Use database context managers, handle export errors, and reconcile `DATABASE_URL` with `db.py` (§4.8 and §7) — **M**.
- Add regression tests for malicious `q` and `name` values plus an integration test for the admin route (§4.1, §4.2, §4.3) — **M**.

## 9. Coverage & Limitations

The whole repository was included and analyzed: 6 files, 87 lines, 1,969 bytes, with no skipped paths. There is no runtime configuration, no deployed version information, no lockfile, no test suite, and no database file in the repository; `shop.db` is ignored by `.gitignore:2`. The actual reachability of the debug port and the admin route depends on deployment networking and authentication added outside this repository. A human should next verify the deployed environment variables, confirm `DEBUG` is off, rotate any real Flask secret, add an auth layer in front of `/admin/users`, and run the pinned dependency set through an advisory scanner.
