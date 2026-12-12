# ContextMax One-Shot Repo Audit — `django-rest-framework`

> Generated 2026-12-12 13:20 UTC by ContextMax in **one** request to
> `subq-savant-1.4` (4M-token context). No chunking, no embeddings, no RAG:
> the entire repository below was in a single context window.
>
> | Scope | Value |
> |---|---|
> | Files in the single request | 387 |
> | Lines | 101,041 |
> | Bytes | 4,835,074 |
> | Estimated prompt tokens (chars/4) | ~1,323,228 |
> | Reasoning effort | high |
> | Response mode | streaming (SSE) |
> | API usage | prompt 1670190, completion 26249, total 1696439 tokens |
> | Estimated cost | ~$0.029831 at list price ($0.1/1M in, $0.5/1M out; promotions may make the actual charge lower) |
> | Wall time | 396.1s |

---

# One-shot repository audit

## 1. Executive Summary

This is the source of Django REST framework (DRF) 3.18.3: a Django toolkit that turns HTTP requests into authenticated, permission-checked, serialized API responses (`rest_framework/views.py:105`, `rest_framework/serializers.py:919`), plus a browsable HTML API (`rest_framework/renderers.py:398`), a token app (`rest_framework/authtoken/`), OpenAPI schema generation (`rest_framework/schemas/openapi.py:24`) and extensive documentation.

Overall risk posture is **moderate and mostly configuration-shaped**. The framework core is careful about the classic sinks: there is no `eval`/`exec`/`pickle`/`yaml.load` on request data in any shipped module, JSON and body parsing are bounded (`rest_framework/parsers.py:27`, `rest_framework/request.py:329`), `Accept` handling has explicit length/token caps (`rest_framework/negotiation.py:25`), and recent hardening (CSRF on session auth, `DATA_UPLOAD_MAX_MEMORY_SIZE` enforcement, admin-renderer permission re-check) is present. The weak points are *defaults that push risk onto the deployer*: an unauthenticated, unthrottled token endpoint, throttling that trusts a client-controlled `X-Forwarded-For` header, and a `$` search lookup that pipes a client regex into the database.

**Fix first:** put a throttle (and a documented permission) on `obtain_auth_token` (`rest_framework/authtoken/views.py:8-12`) and change the `NUM_PROXIES` default/behaviour (`rest_framework/throttling.py:29-40`, `rest_framework/settings.py:65`) so anonymous rate limits cannot be bypassed with a header.

## 2. Audit Scope & Long-Context Proof

* Files: **387**
* Lines of code/text: **101041**
* Bytes: **4835074**
* Types: `.py` 155, `.md` 76, `.po` 60, `.html` 53, `.yml` 12, `.js` 8, `.css` 8, no-extension 4, `.yaml` 2, `.map` 2, `.svg` 2, `.in` 1, `.txt` 1, `.fig` 1, `.toml` 1
* Skipped before the request: **202 paths** (139 binary extension, 62 binary content, 1 default-ignored directory)

The entire repository was supplied and analyzed in **one request, with no chunking and no retrieval step**. Everything below was reasoned over the whole context; where a file was among the skipped paths I say so instead of guessing.

Conclusions that only exist because distant files were visible together:

1. **The token endpoint's throttle is empty in `authtoken/views.py:9` *while* the docs at `docs/api-guide/authentication.md:215` say so in passing and `rest_framework/views.py:357` shows the throttle machinery that would have run.** No single file tells you this is an unthrottled password oracle.
2. **The `X-Forwarded-For` bypass** needs `rest_framework/throttling.py:29-40` (trusts the header), `rest_framework/settings.py:65` (`NUM_PROXIES: None` default), and `docs/api-guide/throttling.md:88-92` (what the setting means) read together.
3. **The regex-DoS path** needs `rest_framework/filters.py:57-61` (the `$` → `iregex` mapping), `:160` (the ORM sink), and the warning at `docs/api-guide/filtering.md:240-241` to see that the risk is known, documented, and unmitigated in code.

## 3. Architecture Map

**Entry points** (untrusted input):

* WSGI/ASGI Django request → `APIView.dispatch` (`rest_framework/views.py:490`), which wraps the request (`:509`) and runs `initial()` (`:404`).
* Function views via `@api_view` (`rest_framework/decorators.py:16`).
* URL routing through `ViewSetMixin.as_view` (`rest_framework/viewsets.py:58`) and routers (`rest_framework/routers.py:266`).
* The token endpoint `ObtainAuthToken` (`rest_framework/authtoken/views.py:8`).
* Schema views (`rest_framework/schemas/views.py:12`) and the `generateschema` management command (`rest_framework/management/commands/generateschema.py:8`).
* Management command `drf_create_token` (`rest_framework/authtoken/management/commands/drf_create_token.py:9`).

**Main components:**

* `Request` wrapper – lazy body parsing and lazy auth (`rest_framework/request.py:144`, `:329`, `:385`).
* Parsers – JSON/Form/MultiPart/FileUpload (`rest_framework/parsers.py:71`, `:94`, `:110`, `:139`), charset validation (`:27`).
* Content negotiation (`rest_framework/negotiation.py:22`) with header caps (`:25-27`).
* Authenticators (`rest_framework/authentication.py:33`, `:53`, `:112`, `:151`, `:214`).
* Permissions (`rest_framework/permissions.py:115`) and throttles (`rest_framework/throttling.py:12`).
* Generic views / mixins / viewsets (`rest_framework/generics.py:24`, `rest_framework/mixins.py:12`, `rest_framework/viewsets.py:218`).
* Serializers and fields (`rest_framework/serializers.py:89`, `:352`, `:919`; `rest_framework/fields.py:295`).
* Renderers and templates (`rest_framework/renderers.py:53`, `:398`, `:774`; `rest_framework/templates/rest_framework/base.html:1`).
* Settings facade (`rest_framework/settings.py:190`).

**Data flow:** client → `Request`/parsers → authenticators → permissions → throttles → view/mixins → serializer (validated_data) → renderer → `Response` (`rest_framework/response.py:14`) → client.

**Trust boundaries:**

1. HTTP request (untrusted) → parser/authenticator (`rest_framework/request.py:144`).
2. Authenticated principal → permission/object permission (`rest_framework/views.py:331`, `:344`).
3. Serializer → ORM (`rest_filters`/`queryset.get` at `rest_framework/relations.py:265`, `rest_framework/filters.py:160`).
4. Python data → HTML template (autoescape boundary, `rest_framework/templatetags/rest_framework.py:181-209`).
5. CI/runner (secrets, PyPI OIDC) → release workflow (`.github/workflows/release.yml:52`).

```mermaid
flowchart LR
  C[HTTP client] -->|untrusted| V[APIView.dispatch<br/>views.py:490]
  V --> R[Request wrapper<br/>request.py:144]
  R --> P[Parsers<br/>parsers.py:71]
  R --> N[Content negotiation<br/>negotiation.py:22]
  V --> A[Authenticators<br/>authentication.py:33]
  V --> PM[Permissions<br/>permissions.py:115]
  V --> T[Throttles<br/>throttling.py:12]
  V --> G[Generic views / ViewSets<br/>generics.py:24 / viewsets.py:218]
  G --> S[Serializers and fields<br/>serializers.py:919 / fields.py:295]
  S --> DB[(Database / ORM)]
  V --> REN[Renderers<br/>renderers.py:39]
  REN --> TPL[Templates<br/>templates/rest_framework/base.html:1]
  REN --> RESP[Response<br/>response.py:14]
  RESP --> C
```

## 4. Security Findings

| Severity | Finding | Location | Confidence |
|---|---|---|---|
| Medium | `obtain_auth_token` ships with no permissions and no throttling | `rest_framework/authtoken/views.py:9` | Confirmed |
| Medium | Anonymous throttling trusts client-supplied `X-Forwarded-For` by default | `rest_framework/throttling.py:29` | Confirmed |
| Medium | `$` search prefix pipes a client-controlled regex into the database | `rest_framework/filters.py:57` | Likely |
| Medium | All DRF views are `csrf_exempt`; CSRF depends solely on `SessionAuthentication` | `rest_framework/views.py:149` | Confirmed |
| Low | Crafted cursor reaches `queryset.filter()` with an unvalidated position | `ifc` `rest_framework/pagination.py:791` → `:575` | Needs verification |
| Low | Release workflow interpolates `workflow_dispatch` input into a shell before validating it | `.github/workflows/prepare-release.yml:19` | Confirmed |
| Low | Configuration guards use `assert`, which `python -O` strips | `rest_framework/serializers.py:870` | Confirmed |
| Low | Many-related input costs one DB query per item | `rest_framework/relations.py:527` → `:265` | Likely |
| Low | Pagination links are built from the (client-influenced) Host header | `rest_framework/pagination.py:269` | Needs verification |
| Low | Bundled front-end assets are end-of-life | `rest_framework/static/rest_framework/css/bootstrap.min.css:2` | Confirmed |
| Low | Requests without `Content-Length` are parsed as empty | `rest_framework/request.py:304` | Needs verification |
| Low | `FileUploadParser` bypasses the charset validation used by every other parser | `rest_framework/parsers.py:159` | Confirmed |

### M1. Unauthenticated, unthrottled token endpoint

**Evidence** (`rest_framework/authtoken/views.py:8-12`):

```python
class ObtainAuthToken(APIView):
    throttle_classes = ()
    permission_classes = ()
```

Reached through `AuthTokenSerializer.validate` (`rest_framework/authtoken/serializers.py:27-29`) which calls Django's `authenticate`, and `Token.objects.get_or_create` (`rest_framework/authtoken/views.py:30`).

**Impact:** the documented wiring (`docs/api-guide/authentication.md:200-205`) exposes an anonymous password-verification endpoint. Each attempt runs the project's password hasher, so it is both a credential-stuffing target and a CPU amplification vector. The docs only note it in passing (`docs/api-guide/authentication.md:215`).

**Remediation:** give it a default `ScopedRateThrottle` with its own scope, or make a throttle a documented requirement of the view; consider `permission_classes` opt-in hardening.

### M2. Throttle identity is spoofable by default

**Evidence** (`rest_framework/throttling.py:29-40`):

```python
xff = request.headers.get('x-forwarded-for')
...
return ''.join(xff.split()) if xff else remote_addr
```

with `'NUM_PROXIES': None` in `rest_framework/settings.py:65`.

**Impact:** with the default, a client that sends a fresh `X-Forwarded-For` value per request gets a fresh throttle bucket (`rest_framework/throttling.py:177-180`, `:199-202`), so anonymous/user/scoped throttles are trivially bypassed. `docs/api-guide/throttling.md:88-92` explains the setting but the default is the permissive one; the module itself documents that throttling is not a security control (`docs/api-guide/throttling.md:22`), which is exactly why the bypass matters when people treat it as one.

**Remediation:** ignore `X-Forwarded-For` when `NUM_PROXIES is None`, or default it to `0`. At minimum, set `NUM_PROXIES` in every deployment.

### M3. Client-controlled regex in `SearchFilter`

**Evidence** (`rest_framework/filters.py:56-61`, `:110`, `:160`):

```python
lookup_prefixes = {'^': 'istartswith', '=': 'iexact', '@': 'search', '$': 'iregex'}
...
return LOOKUP_SEP.join([field_name, lookup])
...
queryset = queryset.filter(reduce(operator.and_, conditions))
```

The search term is only sanitized for null characters and length-unbounded (`rest_framework/filters.py:80`: `CharField(trim_whitespace=False, allow_blank=True)`).

**Impact:** any view declaring `search_fields = ['$title']` lets anonymous clients submit catastrophic-backtracking patterns evaluated by the database regex engine (Postgres `~*`, SQLite `REGEXP`) → CPU exhaustion. The docs warn (`docs/api-guide/filtering.md:240-241`) but nothing enforces the warning.

**Remediation:** cap search-term length (e.g. 200 chars) for `iregex`, or remove `$` from the defaults, and require throttling for regex search.

### M4. CSRF protection is a single, optional authenticator

**Evidence** (`rest_framework/views.py:143-149`):

```python
view.login_required = False
# Note: session based authentication is explicitly CSRF validated,
# all other authentication is CSRF exempt.
return csrf_exempt(view)
```

and the only CSRF check in the package is `SessionAuthentication.enforce_csrf` (`rest_framework/authentication.py:130`, `:135-148`).

**Impact:** every DRF view bypasses Django's CSRF middleware by construction. If a project authenticates via cookies through a custom authenticator (or drops `SessionAuthentication` while keeping cookie auth), unsafe methods are unprotected and middleware cannot help. This is documented (`docs/api-guide/authentication.md:289`) but is a sharp edge with high impact.

**Remediation:** add a system check that warns when a view has cookie-based authentication without an authenticator that calls `CSRFCheck`, and state explicitly in the custom-authentication docs (`docs/api-guide/authentication.md:313-334`) that cookie authenticators must enforce CSRF.

### L1. Cursor position flows into a queryset filter

**Evidence** (`rest_framework/pagination.py:791-804` then `:568-579`):

```python
position = tokens.get('p', [None])[0]
...
kwargs = {order_attr + '__lt': current_position}
queryset = queryset.filter(**kwargs)
```

**Impact:** only `TypeError/ValueError` from cursor *parsing* are caught. A base64 cursor carrying a non-coercible `p` value against an integer ordering field raises during filtering and escapes as a 500 → log noise/DoS probing. I could not execute it in this environment, hence "Needs verification".

**Remediation:** wrap the filter in `try/except (TypeError, ValueError, ValidationError)` and raise `NotFound(self.invalid_cursor_message)`.

### L2. Workflow input expanded before validation

**Evidence** (`.github/workflows/prepare-release.yml:19`):

```yaml
if ! echo "${{ github.event.inputs.version }}" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; then
```

(also `:37`, `:132`, `:135`, `:142`).

**Impact:** GitHub expands `${{ }}` before the shell runs, so command substitution in the input executes on the runner in the very step meant to validate it. Requires write access, so it is a privilege-escalation/self-compromise risk on a runner that holds release tokens.

**Remediation:** pass inputs through `env:` and use `"$VERSION"` in the script.

### L3. `assert` as a configuration guard

**Evidence:** `rest_framework/serializers.py:870-916` (writable nested/dotted source), `rest_framework/relations.py:109-116` (queryset vs read-only), `rest_framework/fields.py:318-321`, `rest_framework/viewsets.py:82-85`.

**Impact:** under `python -O` (used in some containers) these vanish, silently disabling the guards that prevent writable nested writes and queryset-less relational fields.

**Remediation:** replace with explicit `raise AssertionError/TypeError`.

### L4. Per-item query amplification in many-related validation

**Evidence** (`rest_framework/relations.py:527-536` → `:261-265`):

```python
return [self.child_relation.to_internal_value(item) for item in data]
...
return queryset.get(pk=data)
```

**Impact:** N ids → N queries; `DATA_UPLOAD_MAX_MEMORY_SIZE` still allows tens of thousands of tiny items, and `ManyRelatedField` has no `max_length`.

**Remediation:** resolve once with `pk__in` and validate the set, or document/enforce `max_length`.

### L5. Pagination links derive from the Host header

**Evidence** (`rest_framework/pagination.py:269`, `:421`, `:431`): `url = self.request.build_absolute_uri()`.

**Impact:** with permissive `ALLOWED_HOSTS` (or `USE_X_FORWARDED_HOST`), `next`/`previous` links can be poisoned with an attacker host. The weakness is Django's, but DRF emits the links.

**Remediation:** deployment guidance (strict `ALLOWED_HOSTS`); optionally allow a configured base URL.

### L6. End-of-life vendored assets

**Evidence:** `rest_framework/static/rest_framework/css/bootstrap.min.css:2` (Bootstrap 3.4.1, EOL since 2019), `rest_framework/static/rest_framework/css/font-awesome-4.0.3.css:2` (2014), `docs/theme/js/prettify-1.0.js:1`.

**Impact:** the browsable API ships unmaintained JS/CSS; future XSS fixes will not arrive. jQuery itself is current (`rest_framework/static/rest_framework/js/jquery-3.7.1.min.js:1`).

**Remediation:** plan a Bootstrap 5 migration; track advisories for the 3.x stack meanwhile.

### L7. Bodyless parsing when `Content-Length` is absent

**Evidence** (`rest_framework/request.py:304-313`): `content_length` defaults to `0`, so `self._stream = None`; `:348-354` then returns empty data.

**Impact:** chunked requests (or WSGI servers that omit `CONTENT_LENGTH`) silently lose their body, so a view may treat a real payload as empty. Not a memory-safety issue; a correctness one.

**Remediation:** when `CONTENT_LENGTH` is missing, fall back to the request stream rather than `None`.

### L8. `FileUploadParser` skips charset validation

**Evidence** (`rest_framework/parsers.py:159`):

```python
encoding = parser_context.get('encoding', settings.DEFAULT_CHARSET)
```

whereas JSON/Form/MultiPart use `get_encoding()` (`:84`, `:106`, `:126`) precisely to reject bytes-to-bytes codecs (`:27-46`).

**Impact:** the same untrusted charset reaches Django's upload handlers (`:179-183`) unvalidated. Lower impact than for body decoding, but it is an inconsistent trust boundary.

**Remediation:** use `get_encoding(parser_context)` here as well.

## 5. Cross-File Attack Chains

**Chain A – unlimited credential guessing (Medium).**
Client sets an arbitrary `X-Forwarded-For` → `BaseThrottle.get_ident` returns it (`rest_framework/throttling.py:29-40`) → cache key varies per request (`rest_framework/throttling.py:177-180`, `:247-250`); independently, `ObtainAuthToken` declares no throttle at all (`rest_framework/authtoken/views.py:9`) → `AuthTokenSerializer.validate` runs `authenticate()` (`rest_framework/authtoken/serializers.py:28-29`) → `Token.objects.get_or_create` (`rest_framework/authtoken/views.py:30`) → token returned (`:31`). Net effect: password guessing plus password-hashing CPU burn. Break the chain with a scoped throttle and a sane `NUM_PROXIES`.

**Chain B – regex denial of service (Medium).**
`GET /items?search=(a+)+$` → `SearchFilter.get_search_terms` (`rest_framework/filters.py:74-82`) → `construct_search('$title')` → `title__iregex` (`rest_framework/filters.py:57-61`) → `queryset.filter(...)` (`rest_framework/filters.py:160`) → database regex engine. No term length cap exists at the source (`rest_framework/filters.py:80`). The docs warn (`docs/api-guide/filtering.md:240-241`) but nothing in code does.

**Chain C – cursor probe to 500 (Low).**
`?cursor=<b64 'p=not-an-int'>` → `CursorPagination.decode_cursor` (`rest_framework/pagination.py:790-802`) → `current_position` → `queryset.filter(**{order_attr + '__lt': current_position})` (`rest_framework/pagination.py:575-579`) → unhandled coercion error.

**No credible chain to code execution or object deserialization** was found: the shipped modules contain no `eval`, `exec`, `pickle.load`, `yaml.load` or `subprocess` on request data (YAML is only *dumped* at `rest_framework/renderers.py:930`; `mark_safe` sites escape their interpolations at `rest_framework/templatetags/rest_framework.py:185`, `:204`, `:206`, `:208` and use `format_html` at `:76`, `:92`, `:122`). The remaining HTML risk is the designed one: Markdown rendering of developer-authored docstrings (`rest_framework/utils/formatting.py:58-67`).

## 6. Risky Dependencies

From `pyproject.toml`, `tox.ini`, `.pre-commit-config.yaml` and the workflows:

* **Direct-from-VCS dependency:** `djangomain = ["django @ https://github.com/django/django/archive/main.tar.gz"]` (`pyproject.toml:65`) – unpinned code from a moving branch in a dev group. Fine for CI-by-design (`tox.ini:26-27`), but it must never leak into a release environment.
* **Unpinned runtime-optional packages:** `django-filter` (`pyproject.toml:68`), `requests` (`:76`), `uritemplate` (`:77`), `markdown>=3.3.7` (`:72`), `django-guardian>=2.4.0,<3.6` (`:69`), `psycopg[binary]>=3.1.8` (`:73`), `pyyaml>=5.3.1,<6.1` (`:75`), `pygments==2.21.*` (`:74`), `inflection==0.5.1` (`:70`).
* **Core dependency has no upper bound:** `dependencies = [ "django>=5.2" ]` (`pyproject.toml:33`) – intentional (classifiers list 5.2/6.0/6.1 at `:17-19`), but a future Django major will install untested.
* **Test/docs pins:** `pytest==9.*`, `pytest-cov==7.*`, `pytest-django>=4.5.2,<5`, `dj-database-url>=3.1.0`, `importlib-metadata<10.0` (`pyproject.toml:46-52`); `mkdocs==1.6.1`, `mkdocs-material[imaging]==9.7.7`, `mkdocs-redirects==1.2.3`, `pylinkvalidator==0.3` (`:55-60`).
* **Pre-commit hooks:** revisions are pinned (good, e.g. `.pre-commit-config.yaml:3`, `:12`, `:16`), but `additional_dependencies` are not (`:19-22`, `:27-28`).
* **CI installs unpinned tooling:** `pip install --upgrade pip setuptools virtualenv wheel` and `pip install --upgrade tox` (`.github/workflows/main.yml:62`, `:65`).
* **GitHub Actions:** pinned to mutable major tags (`actions/checkout@v7` at `.github/workflows/main.yml:17`, `:53`), while others are exact (`j178/prek-action@v3.1.2` `:18`, `codecov/codecov-action@v7.1.1` `:76`). The release workflow is otherwise strong: OIDC trusted publishing, no stored PyPI password (`release.yml:52-53`, `:75-76`), Sigstore signing (`:102-103`).
* **Vendored front-end code:** jQuery 3.7.1 (current), Bootstrap 3.4.1 (EOL), Font Awesome 4.0.3 (2014), Google prettify – see L6.
* **No install hooks:** no `setup.py`, no `[tool.setuptools] cmdclass`, no post-install scripts. `[build-system] requires = ["setuptools>=77.0.3"]` (`pyproject.toml:1-3`).

I did **not** find any suspicious or typosquatting-looking package name, and I am **not** claiming any CVE: versions above should be checked against a vulnerability database (e.g. OSV/PyPI advisory feeds) at release time rather than trusted from this report.

## 7. Reliability & Code-Quality Risks

* **Exception masking in debug:** `rest_framework/views.py:479-485` reads `request.accepted_renderer` with a bare `getattr(..., 'format')`; if `initial()` failed before negotiation stored a renderer, the debug path raises `AttributeError` and hides the original exception (`rest_framework/request.py:422-431` proxies the missing attribute to the Django request). Medium-low, fix by `getattr(..., 'format', None)` with a fallback.
* **Nondeterministic metadata order:** `for method in {'PUT', 'POST'} & set(view.allowed_methods)` iterates a set (`rest_framework/metadata.py:79`) – harmless today, but output ordering is unspecified.
* **Renderer decode assumption:** `content.decode('utf-8')` in `rest_framework/renderers.py:444` will raise `UnicodeDecodeError` for a text renderer with a non-UTF-8 charset.
- **Attribute errors from nested slug sources** surface as 500s: `attrgetter(slug)(obj)` at `rest_framework/relations.py:474` is unguarded.
- **Broad `except Exception`** in schema generation (`rest_framework/schemas/openapi.py:282-285`) can hide model introspection bugs.
- **Deprecation debt:** the list-serializer error format is dual-maintained behind `LIST_SERIALIZER_ERRORS_AS_DICT` (`rest_framework/serializers.py:713-724`, `rest_framework/settings.py:90`) and is scheduled for removal in 3.20 (`docs/api-guide/serializers.md:164`) – the compatibility branch is a good candidate for test-heavy cleanup.
- **`.po` catalogues are stale by years** (e.g. `rest_framework/locale/ach/LC_MESSAGES/django.po:10` has a 2016 POT date while messages have since moved); translations reference old line numbers throughout, so translation coverage is silently decaying. (Compiled `.mo` files were among the skipped binaries and could not be checked.)

## 8. Prioritized Remediation Roadmap

**Now**
1. Add a default throttle (and documented permission) to `obtain_auth_token` – M1 – **S**.
2. Ignore or stop trusting `X-Forwarded-For` when `NUM_PROXIES is None` (or default it to 0) – M2 – **S**.
3. Wrap the cursor-position filter and raise `NotFound` – L1 – **S**.
4. Move `${{ github.event.inputs.version }}` into `env:` – L2 – **S**.

**Next**
5. Cap search-term length for `iregex` (or drop the `$` default) and require throttling for regex search – M3 – **S/M**.
6. Add a system check for cookie-based auth without CSRF enforcement, and document the requirement for custom authenticators – M4 – **M**.
7. Replace `assert` guards with explicit exceptions – L3 – **S**.
8. Use `get_encoding()` in `FileUploadParser` – L8 – **S**.
9. Fall back to the raw stream when `Content-Length` is absent – L7 – **S/M**.

**Later**
10. Batch many-related lookups (`pk__in`) or enforce `max_length` – L4 – **M**.
11. Harden `raise_uncaught_exception` and other broad `getattr`s – section 7 – **S**.
12. Plan the Bootstrap 5 / asset refresh – L6 – **L**.
13. Document strict `ALLOWED_HOSTS` for paginated APIs – L5 – **S** (docs).

## 9. Coverage & Limitations

* **Skipped material:** 202 paths were not in this request (139 binary extension, 62 binary content, 1 ignored dir) – fonts, images, compiled `.mo` translation files, the Figma logo. I cannot vouch for any of them; in particular, translations could not be verified because only the `.po` sources were visible.
* **What was analyzed:** all 387 supplied files as a single context. That includes most of the `rest_framework` package, the docs, templates, static assets and the workflows, but only part of the test suite (~35 `tests/*.py` files); several test modules were not supplied, so a finding could be covered by a test I could not read.
* **Not verifiable from source alone:** whether the L1 cursor error really escapes as a 500 (needs a live ORM evaluation), the L7 chunked-body behaviour (depends on the WSGI server), L5 (depends on `ALLOWED_HOSTS`/`USE_X_FORWARDED_HOST`), and the practical worst-case runtime of M3 (depends on the database engine and the deployed regex).
* **Runtime/deployment items for a human:** set `NUM_PROXIES`, throttle `obtain_auth_token`, keep `ALLOWED_HOSTS` strict, audit any custom cookie-based authenticator for CSRF, confirm `DEFAULT_PERMISSION_CLASSES` is not left at `AllowAny` (`rest_framework/settings.py:44-46`), and confirm the browsable API is not exposed on unauthenticated production endpoints.
* **Secrets:** nothing sensitive was found in the repository; the only secret-like string is the test-only `SECRET_KEY='not very secret in tests'` (`tests/conftest.py:65`). Real secrets live in GitHub environments and PyPI trusted publishing (`release.yml:49-53`, `:72-76`), outside the repo, and should be reviewed in that system rather than here.
