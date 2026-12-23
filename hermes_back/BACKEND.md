# Hermes Back - Technical Documentation

> Generated from the source code of `hermes_back` (package name `nxixb-hermes`, version `0.1.6` per `pyproject.toml`).
> Every statement is based on files that were read. Where information could not be determined the text says **"Not found in the code"**.
> No secret is reproduced: values are shown as placeholders such as `<SECRET_KEY>`.
> Companion front end: `hermes_front` (Angular).

## Table of contents

1. [Overview](#1-overview)
2. [Technology stack](#2-technology-stack)
3. [Project structure](#3-project-structure)
4. [Application entry point and lifecycle](#4-application-entry-point-and-lifecycle)
5. [API reference](#5-api-reference-exhaustive)
6. [Data layer](#6-data-layer)
7. [Business logic and services](#7-business-logic-and-services)
8. [Authentication, authorization and security](#8-authentication-authorization-and-security)
9. [Configuration and environments](#9-configuration-and-environments)
10. [External integrations](#10-external-integrations)
11. [Front end <-> Back end integration](#11-front-end---back-end-integration)
12. [Logging, monitoring and error handling](#12-logging-monitoring-and-error-handling)
13. [Build, run and deploy](#13-build-run-and-deploy)
14. [Testing](#14-testing)
15. [Known limitations and technical debt](#15-known-limitations-and-technical-debt)

---

## 1. Overview

### 1.1 Purpose

Hermes Back is the Python API of **HERMES** ("Contrôle de données financières", `app/api/app.py`), a system that automates financial data controls. A *control* is a versioned JSON definition (`data/controls/<control_id>/vNNN.json`) that describes:

1. how to **ingest** source files (Excel, CSV, EasyMorph `.dset`),
2. how to **transform** them (a registered Python function, a SQL query run in DuckDB, or a pass-through),
3. which **rules** judge each row (`ok` / `ko` / `pending`),
4. which **action** follows (Excel report, PDF/DOCX report, simulated send).

Users launch executions, review anomalies row by row, record *dispositions* (accepted / rejected / to_follow), follow a calendar of control *occurrences*, and can query the results through an LLM chatbot. A dedicated CC&C / DATR review workflow exists for the control `manual_entries_categorization`.

Three controls ship in `data/controls/` (read from the JSON files):

| control_id | Champion | Engine / transform reference |
|---|---|---|
| `manual_entries_categorization` | v004 | python `manual_entries_categorization.apply_rules@v1` |
| `od_data_generation` | v002 | python `od_data_generation.build@v1` |
| `section_setting` | v013 | python `section_setting.build_analysis@v1` |

> The root `README.md` still describes an older "UC-012" hexagonal architecture (`/api/ctrl012/...`, `app/application/`, `app/routers/`). Those folders and routes do **not** exist in the current code (see [section 15](#15-known-limitations-and-technical-debt)). This document follows the code.

### 1.2 Role in the overall system

```mermaid
flowchart LR
    U[User browser] -->|HTTPS, cookies| F[hermes_front<br/>Angular 21]
    F -->|REST /api, withCredentials| B[hermes_back<br/>FastAPI]
    B -->|OIDC auth-code flow| SSO[SSO / IdP<br/>MyCompany]
    B -->|OAuth2 client_credentials<br/>/texts| LLM[GenAI gateway]
    B --> DB[(SQLite hermes.db<br/>+ activity_logs.db)]
    B --> FS[(Files: data/ and untracked/<br/>JSON, parquet, xlsx)]
    B -.optional.-> ML[(MLflow SQLite store)]
```

### 1.3 Architecture style

A **modular monolith**: one FastAPI process, an in-process thread pool for executions, SQLite for state and files for artifacts. Internally it is layered:

| Layer | Folder | Notes |
|---|---|---|
| HTTP | `app/api/` | Routers and request dependencies |
| Application services | `app/services/`, `app/core/` | Orchestration, stores, LLM access |
| Domain | `app/domain/` | Pure business rules (scheduling, audit identity, categorization evaluation, ML) |
| Pipeline | `app/main_pipeline_control/` | LangGraph graph with 4 nodes |
| Persistence | `app/core/database.py`, `app/core/repository.py`, `app/services/stores/`, `app/models/` | SQLAlchemy ORM **and** raw `sqlite3` side by side |

Execution flow:

```mermaid
flowchart LR
    S1[data_ingestion] --> S2[data_transformation] --> S3[process_control] --> S4[action]
```

(`app/main_pipeline_control/graph/builder.py`: nodes `data_ingestion`, `data_transformation`, `process_control`, `action`, linked `START -> ... -> END`, no conditional edges.)

---

## 2. Technology stack

### 2.1 Runtime and tooling

| Technology | Version | Role | Source |
|---|---|---|---|
| Python | `>= 3.12` | Language | `pyproject.toml`, `Dockerfile` (`ubi9/python-312`) |
| `venv` + `pip` | n/a | Virtual environment and installer (`.venv`, `pip install -r requirements.txt`) | `README.md`, `AGENTS.md` |
| Poetry / Pipenv / conda | n/a | **Not found in the code** | |
| `uvicorn[standard]` | `~=0.52.0` | ASGI server (`uvicorn app.api.app:create_app --factory`) | `requirements.txt`, `start.ps1`, `app/main.py` |
| gunicorn / hypercorn | n/a | **Not found in the code** | |

### 2.2 Production dependencies (`requirements.txt`)

| Library | Constraint | Role |
|---|---|---|
| `fastapi` | `~=0.115` | Web framework |
| `starlette` | `>=0.52.2` | ASGI toolkit, pinned for CVE fixes (comment in file) |
| `python-multipart` | `~=0.0.32` | Multipart/form uploads |
| `sse-starlette` | `~=3.4` | Declared; no SSE endpoint found in `app/api/` |
| `itsdangerous` | `~=2.2` | Required by Starlette `SessionMiddleware` |
| `pydantic` | `~=2.13.0` | Validation and serialization |
| `pydantic-settings` | `~=2.13.1` | Settings (`app/config.py`) |
| `SQLAlchemy` | unpinned | ORM for chat, workbooks, sessions, drafts, descriptors, generated SQL |
| `alembic` | unpinned | Declared; **not used** (no Alembic config or revision found; migrations are hand-written, see section 6) |
| `pandas` | `~=2.3.0` | DataFrames in the pipeline |
| `numpy` | `==2.5.4` | Numerics |
| `scikit-learn` | `==1.9.1` | ML support |
| `scipy` | `==1.18.1` | Numerics |
| `lightgbm` | `==4.7.0` | Optional LightGBM categorization model (`app/domain/categorization_ml_lgbm.py`) |
| `duckdb` | `~=1.5` | SQL transform engine and audit/evaluation queries over parquet |
| `pyarrow` | `>=15.0.0` | Parquet and Arrow schemas |
| `python-calamine` | `~=0.8.2` | Fast Excel reading |
| `openpyxl` | `~=3.1.5` | Excel read/write |
| `pyxlsb` | `~=1.0` | `.xlsb` reading |
| `xlrd` | `~=2.0` | Legacy Excel |
| `pdfplumber` | `~=0.11` | PDF text extraction (`app/services/readers/pdf_reader.py`) |
| `rapidfuzz` | `~=3.10` | Fuzzy matching |
| `python-ulid` | `~=3.0` | Run identifiers (ULID) |
| `requests` | `~=2.32` | JWKS fetch, GenAI token and chat calls (`langchain_MyCompany.py`) |
| `httpx` | `~=0.28` | Other LLM calls (`chat_service`, `sql_gen_service`, `audit_chat_service`, `assistant_provider`) |
| `authlib` | `~=1.6` | OIDC client (`app/services/auth/oauth_client.py`) |
| `joserfc` | `~=1.7` | JWKS `KeySet` and `JoseError` in `app/services/auth/auth_service.py` |
| `cryptography` | `>=49.0.1` | AES-GCM for tokens and drafts, pinned for a CVE |
| `PyJWT` | `~=2.13` | ID token validation |
| `python-dotenv` | `~=1.2.0` | `.env` loading in `assistant_settings.py` |
| `langchain-core` | `>=1.4.7,<2` | Chat model base class (`MyCompanyChatModel(BaseChatModel)`) |
| `langgraph` | `>=1.2.12` | The 4-node pipeline graph |
| `mlflow` | `>=3.16.1` | Optional run, metric and trace tracking |
| `jinja2` | `~=3.1` | Report templates (sandboxed) |
| `weasyprint` | `~=69.0` | HTML to PDF |
| `docxtpl`, `python-docx` | `~=0.20`, `~=1.0` | DOCX reports |
| `python-pptx` | `~=1.0` | PPTX chat artifacts |
| `reportlab` | `~=4.4` | PDF generation |
| `loguru` | `~=0.7` | Logging sink |
| `psutil` | `~=7.2` | Memory diagnostics (`app/core/mem_debug.py`) |

Optional, commented out in `requirements.txt`: `pandasql`, `xhtml2pdf`.

### 2.3 Development dependencies (`requirements-dev.txt`)

| Tool | Constraint | Role |
|---|---|---|
| `pytest` | `~=9.1` | Test runner |
| `pytest-cov` | `~=7.0` | Coverage |
| `pytest-asyncio` | `~=1.4` | Async tests (`asyncio_mode = auto`) |
| `ruff` | `~=0.16` | Lint and format (line length 140) |
| `pylint` | `~=3.0` | Lint |
| `pre-commit` | `~=4.6.2` | Hook framework |
| `mypy` | `~=1.13` | Type checking (pydantic plugin) |
| `pandas-stubs`, `types-openpyxl` | unpinned | Type stubs |

### 2.4 Categories requested by the brief

| Category | Finding |
|---|---|
| Web framework | FastAPI |
| ORM / driver | SQLAlchemy 2.x (`DeclarativeBase`) and stdlib `sqlite3`; DuckDB for analytics |
| Migration tool | Custom runner `app/core/migrations/runner.py` (no Alembic usage) |
| Validation | Pydantic v2 |
| Authentication | Authlib (OIDC), PyJWT, `cryptography` (AES-GCM), server-side opaque sessions. `passlib` / password hashing: **Not found in the code** (no local passwords) |
| Task queue / scheduler | Celery, RQ, APScheduler, Redis, RabbitMQ, Kafka: **Not found in the code**. Background work uses in-process `ThreadPoolExecutor` pools |
| Caching | A file-based LLM cache (`app/core/llm_cache.py`) and in-memory token caches. Redis: **Not found in the code** |
| Testing | pytest, pytest-cov, pytest-asyncio |
| Lint / format / types | ruff, pylint, mypy, pre-commit, plus a custom gate `scripts/validate.py` |

---

## 3. Project structure

### 3.1 Annotated tree

```
hermes_back/
├── app/
│   ├── main.py                      # CLI: run | show | docs | resolve | serve
│   ├── config.py                    # Settings (pydantic-settings), the only module reading the environment
│   ├── config_control.py            # Pure business constants (statuses, reserved columns)
│   ├── config_pricing.py            # LLM price table and cost estimation
│   ├── api/                         # FastAPI routers (HTTP layer)
│   │   ├── app.py                   # create_app(): middlewares, lifespan, router mounting
│   │   ├── deps.py                  # AppContext + `context` dependency
│   │   ├── schemas.py               # Pydantic DTOs for most routers
│   │   ├── auth.py, session.py      # SSO and session/draft endpoints
│   │   ├── controls.py, executions.py, inputs.py, templates.py, dispositions.py,
│   │   │   evidence.py, dashboard.py, closing.py, schedules.py, occurrences.py
│   │   ├── reruns.py                # Helpers only (no router) used by executions.py
│   │   ├── categorization_evaluations.py        # Sub-router nested in executions.router
│   │   ├── categorization_evaluation_models.py  # Pydantic models only
│   │   ├── mapping_assistance.py    # Routes registered on controls.router
│   │   ├── categorization_ml.py, categorization_ml_data.py   # Admin ML endpoints
│   │   ├── ai_sql.py, assistant.py  # SQL generation, chat, guided assistant
│   │   ├── workbooks.py, databases.py, datasets.py, sources.py, logs.py, user_profiles.py
│   ├── core/                        # Cross-cutting technical building blocks
│   │   ├── database.py              # SQLAlchemy engine + raw sqlite3 helpers
│   │   ├── migrations/runner.py     # 50 numbered migrations
│   │   ├── repository.py            # Raw SQL for executions, sends, dispositions, planning
│   │   ├── control_store.py         # Versioned control JSON + CHAMPION marker
│   │   ├── langchain_MyCompany.py        # GenAI gateway chat model and embeddings
│   │   ├── llm.py, llm_cache.py, budget.py, prompts.py, tracking.py (MLflow), progress.py ...
│   ├── domain/                      # Pure logic: scheduling/, audit_*, categorization_*
│   ├── infrastructure/              # activity_logger, activity_decorator, rule_engine*, sun_exporter*
│   ├── jobs/daily_occurrences.py    # Occurrence generation job (run at startup)
│   ├── main_pipeline_control/       # LangGraph pipeline
│   │   ├── graph/                   # builder, execute, nodes, state
│   │   ├── models/control_params.py # ControlParams schema
│   │   ├── orchestrator/runner.py   # ExecutionRunner (thread pool)
│   │   ├── step1_data_ingestion/ ... step4_action/
│   │   └── multisheet.py
│   ├── models/                      # SQLAlchemy models and legacy DTOs
│   ├── prompts/                     # Versioned LLM prompts (system.txt / user.txt)
│   ├── schemas/                     # Pydantic schemas (ai, assistant, dashboard, datasets, session ...)
│   ├── services/                    # Business services (audit_*, categorization_*, ai/, auth/, stores/, readers/)
│   └── utils/miscellaneous.py
├── data/                            # Controls (tracked), db/, inputs/, evidence/, templates/, admins.json
├── tests/                           # api, core, equivalence, integration, services, unit
├── scripts/                         # validate.py gate, ML worker/CLIs, maintenance tools
├── tools/                           # Knowledge/rules extraction tools
├── .githooks/, .pre-commit-config.yaml, kilo.jsonc, AGENTS.md
├── Dockerfile, Jenkinsfile, start.ps1
└── pyproject.toml, pytest.ini, requirements*.txt, conftest.py
```

`*` `rule_engine.py` and `sun_exporter.py` import `app.domain.models`, `app.domain.ports` and `app.domain.rules`, none of which exist (see section 15).

Runtime directories (created on demand, gitignored): `data/db/`, `data/inputs/`, `data/templates/`, `untracked/`, `tmp_exports/`.

### 3.2 Role of each main folder

| Folder | Role |
|---|---|
| `app/api` | One module per resource; `app.py` is the **only** place where routes are mounted. Handlers are mostly sync `def` (run in the Starlette threadpool). |
| `app/core` | Database access, migrations, control store, LLM client, budget, MLflow facade, path safety (`utils_io.confine`), error types. |
| `app/domain` | Side-effect-free business logic and contracts. |
| `app/services` | Use cases. `ai/` holds LLM-related services, `auth/` the session and OIDC logic, `stores/` persistence of ORM entities, `readers/` Excel/PDF/SQLite parsing. |
| `app/main_pipeline_control` | The pipeline. Each step folder has a README. |
| `app/models` vs `app/schemas` | `models` = SQLAlchemy tables (plus a few legacy Pydantic DTOs); `schemas` = Pydantic request/response models. |
| `app/prompts` | Prompt families with `vNNN/system.txt` and `user.txt` plus a `CHAMPION` marker. |
| `scripts` | The validation gate, hooks installer, offline ML tools, maintenance scripts. |

### 3.3 Conventions and patterns

- **Versioned artifacts with a `CHAMPION` marker file**: controls (`data/controls/<id>/CHAMPION`), prompts, SQL queries and templates all use `vNNN` plus an extensionless `CHAMPION` file. Versions are immutable; the version number comes from the **file name**, not the document.
- **Identifiers** are validated by `app/core/utils_io.validate_identifier` and file access is confined by `confine()`.
- **Module-level singletons**: `settings` (`app/config.py`), `log_service` (`activity_logger.py`), `app` (`app/api/app.py`).
- **Dependency injection** through FastAPI `Depends` and an `AppContext` dataclass stored in `app.state.context`.
- **Strict request models**: request bodies extend a base with `extra="forbid"`; unknown fields give HTTP 422.
- Comments, docstrings and messages are mostly in French; code identifiers are English.
- Commit messages are in French (`feat(...)`, `fix(...)`, `chore(harnais): ...`), per `AGENTS.md`.

---

## 4. Application entry point and lifecycle

### 4.1 Entry points

| Entry | File | Behavior |
|---|---|---|
| ASGI app factory | `app/api/app.py: create_app(app_context=None)` | Builds the FastAPI app. A module-level `app = create_app()` also exists (`app.py:300`). |
| CLI | `app/main.py` (`python -m app.main`) | Sub-commands `run`, `show`, `docs`, `resolve`, `serve`. |
| Dev script | `start.ps1` | Runs `uvicorn app.api.app:create_app --factory`; `--reload` in dev, 4 workers with `-Prod`; default host `127.0.0.1`, port `8000`. |

CLI sub-commands (`app/main.py`):

| Command | Purpose |
|---|---|
| `run <control.json> --source NAME=PATH` | Execute a control from the command line |
| `show <control.json>` | Validate a definition and print its summary |
| `docs` | Generate diagrams and HTML documentation |
| `resolve <control.json> --input NAME=PATH [--source NAME] [--yes]` | **Paid** LLM range resolution; writes a new version; asks for `--yes` above 0.20 EUR |
| `serve [--host] [--port] [--reload]` | Start uvicorn with the factory; refuses a non-loopback host when `IS_DEV_MODE` is on |

### 4.2 Logging bootstrap

`app/api/app.py` configures **Loguru first**, before any application import (`_setup_logging()`), then redirects stdlib logging (uvicorn, SQLAlchemy, LangGraph) to Loguru through `_InterceptHandler`. This is why `pyproject.toml` ignores rule `E402` for that file. Details in [section 12](#12-logging-monitoring-and-error-handling).

### 4.3 Startup and shutdown (`lifespan`, `app/api/app.py:153`)

Startup order:

1. `ctx.ensure_directories()` creates `data/controls`, `data/templates`, `data/inputs`, `data/evidence`.
2. `initialize_raw_db(ctx.db_path)` applies the raw SQL migrations.
3. `assistant.service.purge_snapshots(ctx)` reconciles private assistant snapshots.
4. `ctx.runner.sweep_interrupted()` (via `asyncio.to_thread`) marks `queued`/`running` runs as `failed` ("interrompu par un redémarrage du backend").
5. `init_db()` runs `Base.metadata.create_all` plus column patches.
6. `SessionService().purge_expired(db)` removes expired sessions and drafts.
7. `init_logs_table()` creates the activity log table.
8. `log_service.purge_old_logs()` applies the TTL (`LOG_TTL_DAYS`, default 90).
9. `_validate_all_controls()` validates every champion JSON; **degraded mode** (warning only).
10. `run_daily_job(ctx)` generates and refreshes control occurrences (errors are only logged).
11. An `asyncio` task `purge_loop` purges expired sessions/drafts every 3600 s.

Shutdown: stop the purge loop, `ctx.runner.shutdown(wait=False)`, `legacy_checkpoint()` (`PRAGMA wal_checkpoint(TRUNCATE)`), set `app.state.context = None`.

### 4.4 Middlewares

Declared in this order in `create_app`; Starlette applies the **last added as outermost**:

| Order (outermost -> innermost) | Middleware | Behavior |
|---|---|---|
| 1 | `CORSMiddleware` | `allow_origins=settings.cors_origins` (from `APP_ORIGINS`), `allow_credentials=True`, methods `*`, headers `*` |
| 2 | `OriginValidationMiddleware` | For methods other than GET/HEAD/OPTIONS on `/api/*`: if an `Origin` header is present and not in `cors_origins`, returns `403 {"detail": "Origin not allowed"}` |
| 3 | `SessionMiddleware` | Cookie `hermes_starlette_session`, `max_age=600`, `same_site="lax"`, `https_only = not IS_DEV_MODE`. Used only to hold the OAuth `state` during login. |

Rate limiting: **Not found in the code**. Security response headers (HSTS, CSP, etc.): **Not found in the code** (only `Cache-Control: no-store` on session and assistant responses).

### 4.5 Exception handlers

| Exception | HTTP | Body |
|---|---|---|
| `NotFoundError` | 404 | `{"detail": "<message>"}` |
| `ConflictError` | 409 | `{"detail": "<message>"}` |
| `HermesError` (other) | 500 | `{"detail": "<message>"}` and an error log |

Defined in `app/core/errors.py`; registered in `app/api/app.py`.

### 4.6 Dependency injection

| Dependency | File | Provides |
|---|---|---|
| `context(request)` | `app/api/deps.py:42` | `AppContext` from `request.app.state.context` (500 if not initialized). Aliased `Context = Annotated[AppContext, Depends(context)]` |
| `get_db()` | `app/core/database.py` | One synchronous SQLAlchemy `Session` per request, closed afterward. Routes using it must be `def`. |
| `get_current_user` | `app/services/auth/security.py:140` | `CurrentUser` (session cookie) |
| `get_scope` | `app/core/scope.py:14` | `Scope(all, user_sub, user_name)`: managers/admins see everything, controllers their own scope |
| `get_auth_service` | `app/services/auth/setup.py` | `AuthService` |

`AppContext` (`app/api/deps.py:12`, dataclass): `db_path`, `controls_root`, `templates_root`, `inputs_root`, `evidence_root`, `untracked_dir`, `runner` (`ExecutionRunner`). `from_config()` derives them from `config.get_data_dir()`. Tests build their own context on temporary directories (`tests/conftest.py`).

---

## 5. API reference (exhaustive)

### 5.1 General conventions

| Topic | Value |
|---|---|
| Prefix | `/api` for every route (set in router prefixes or in `include_router(..., prefix="/api")`) |
| Versioning | **Not found in the code** (no `/v1`). The application version is `config.VERSION` |
| Interactive docs | FastAPI defaults: Swagger UI `/docs`, ReDoc `/redoc`, OpenAPI JSON `/openapi.json` (no override in `create_app`) |
| Authentication | Cookie `hermes_session` through `get_current_user` (router-level on most routers). `IS_DEV_MODE` returns a fake admin |
| CSRF | Enforced only where noted (`auth`, `session`, `assistant`, `categorization_ml*`): cookie `hermes_csrf` compared to header `X-CSRF-Token` |
| Content types | JSON, multipart (uploads), `text/csv`, xlsx streams/files |
| SSE / WebSocket | **Not found in the code.** Long jobs are polled; chat is request/response |
| Pagination | Offset style `limit` / `offset` (maxima vary: 100 occurrences, 200 executions and section-setting data, 500 rows/audit/evaluations). Controls history uses a cursor (`limit` <= 50, `cursor`, `next_cursor`). Page responses carry totals (`total`, `limit`, `offset`) |
| Filtering | Dedicated query params (`control_id`, `status`, `since`, `until`, `rule_name`, `include_revoked`, `period`); JSON strings for `filters` (section-setting) and `column_filters` (evaluations) |
| Sorting | Only `section-setting-results/{view_key}` (`sort`, `direction=asc|desc`) and `audit/trouver-ligne` (`sort_by`, `descending`); other lists have fixed order |
| Strictness | Request models forbid extra fields; audit and evaluation routes reject unknown or repeated query parameters (422) |

**Standard error format.** Most errors are FastAPI's `{"detail": "<string>"}`. Structured business errors use `{"detail": {"code": "<CODE>", "message": "..."}}` (reruns, audit, evaluations, session, assistant, ML admin). Validation errors are FastAPI's default 422 list. Status conventions: `201` creation (including some control-rule operations), `202` asynchronous launch, `204` deletion (exception: `DELETE .../categorization-rules/{rule_id}` returns 201), `402` budget exceeded, `403` role/CSRF/origin, `404` not found or out of scope (the manager dashboard also uses 404 for forbidden), `409` conflict, `503` pool/publication/provider failure, `507` disk full.

**Endpoint totals** (counted from the router files):

| Group | Count |
|---|---|
| Public/system (`/api/health`) | 1 |
| Auth and session | 4 + 9 = 13 |
| Controls (21 in file + 3 mapping routes) | 24 |
| Executions (25 + 27 nested evaluation routes) | 52 |
| Inputs, templates, dispositions, evidence | 5 + 2 + 3 + 4 = 14 |
| Dashboard, closing, schedules, occurrences | 2 + 2 + 3 + 5 = 12 |
| Loader (workbooks, databases, datasets, demo sources) | 6 + 5 + 7 + 5 = 23 |
| AI (sql-gen/chat 14, assistant 22) | 36 |
| Admin (user profiles 3, categorization ML 10 + 6) | 19 |
| Logs | 5 |
| **Total** | **199** |

### 5.2 Authentication dependencies used in the tables

| Label | Meaning |
|---|---|
| **Session** | `get_current_user` (cookie `hermes_session`); 401 `SESSION_MISSING` / `SESSION_EXPIRED` |
| **Scope** | `get_scope` on top of Session (controllers limited to their runs/controls) |
| **CSRF** | Cookie/header check |
| **Admin** | `role == admin` (and e-mail in `data/admins.json` for `user_profiles`) |
| **Public** | No dependency |

### 5.3 System and authentication

| Method | Path | Handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/health` | `app/api/app.py:236 health` (def) | Public | none | `HealthResponse` 200 (`name`, `version`, `mlflow_tracking`, `mlflow_traces`, `mlflow_tracking_url`, `warnings`) | Version and tracking state |
| GET | `/api/login` | `app/api/auth.py:47 login` (async) | Public | none | Redirect to the IdP (dev: redirect to `{APP_ORIGINS}/sso` after creating a fake session), 400 OAuth error, 500 | Start SSO |
| GET | `/api/openid` | `auth.py:103 auth` (async) | Public | `code`/`state` read by Authlib | Redirect to `{APP_ORIGINS}/sso`; sets cookies `hermes_session`, `hermes_csrf`. 401 token errors, 400, 500 | OAuth callback |
| GET | `/api/me` | `auth.py:169 me` (async) | Session | none | JSON with claims, `role`, `profiles`, `can_switch_view`; `Cache-Control: no-store` | Current user |
| POST | `/api/logout` | `auth.py:203 logout` (async) | CSRF | none | Redirect to `{APP_ORIGINS}/login`, cookies deleted. 403 | Revoke session |

### 5.4 Session and encrypted drafts (`app/api/session.py`, base `/api/session`)

Every response is `Cache-Control: no-store`. Schemas: `app/schemas/session.py`.

| Method | Path | Handler | Auth | Request | Response | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/session` | `:23 session_status` (def) | Public (reads cookie) | none | 200 `{status:"active", user, idle_expires_at, absolute_expires_at}`; 401 `{status: absent|locked|revoked|expired}` | Session state, does not extend it |
| POST | `/api/session/refresh` | `:49 refresh` (async) | Session + CSRF | none | 200 `{status, user}`; 401, 403 | Rotate the OIDC refresh token |
| POST | `/api/session/lock` | `:85 lock` (def) | CSRF | none | 200 `{status:"locked"}`, cookie deleted | Lock and revoke |
| POST | `/api/session/drafts/encrypt` | `:102 encrypt_draft` | Session + CSRF | `DraftEncryptRequest` (`draft_type`, `schema_version`, `label?`, `payload`) | Envelope; 413 if larger than `DRAFT_MAX_BYTES`; one draft per `(owner, draft_type)` | Encrypt a draft |
| POST | `/api/session/drafts/decrypt` | `:136 decrypt_draft` | Session + CSRF | `DraftDecryptRequest{envelope}` | `{payload}`; 403 owner mismatch, 400 | Decrypt a draft |
| GET | `/api/session/drafts` | `:146 list_drafts` | Session | none | `{drafts:[...]}` | List the owner's drafts |
| GET | `/api/session/drafts/{draft_id}` | `:176 get_draft` | Session | path | Envelope; 404 | Fetch an envelope |
| DELETE | `/api/session/drafts/by-type/{draft_type}` | `:198 delete_draft_by_type` | Session + CSRF | path | `{status:"deleted"}` (idempotent) | Delete by type |
| DELETE | `/api/session/drafts/{draft_id}` | `:207 delete_draft` | Session + CSRF | path | `{status:"deleted"}` (idempotent) | Delete one draft |

### 5.5 Controls (`app/api/controls.py`, prefix `/api/controls`, router dependency Session)

| Method | Path | Handler | Request | Response / errors | Purpose |
|---|---|---|---|---|---|
| GET | `/api/controls` | `:137 list_controls` | none | `list[ControlSummary]` | Controls with champion and last execution |
| GET | `/api/controls/{control_id}` | `:155 get_control` | path | `ControlSummary`; 404, 422 | Detail with versions |
| GET | `/api/controls/{control_id}/history` | `:170 get_history` | `limit` (1-50, default 50), `cursor` | `HistoryResponse`; 404, 422 | Cursor-paginated business history |
| GET | `/api/controls/{control_id}/versions/{version}` | `:220 get_version` | path | raw JSON dict; 404 | Raw version document |
| POST | `/api/controls` | `:229 create_control` | `ControlCreateRequest` | `ControlVersionResponse` 201; 409, 422 | Create control as v001 (champion) |
| POST | `/api/controls/{control_id}/versions` | `:238 create_version` | `ControlVersionRequest` | 201; 422 | New immutable version |
| PUT | `/api/controls/{control_id}/champion` | `set_champion` | `SetChampionRequest{version}` | 200; 403, 404, 422 | Promote a version; 403 when the role of the caller may not promote (see "Promotion right" below) |
| PUT | `/api/controls/{control_id}/planning` | `:300 update_planning` | `UpdatePlanningRequest{risk_level, planning, make_champion=true}` | 200 | Planning/risk -> new version |
| DELETE | `/api/controls/{control_id}/versions/{version}` | `:321 delete_version_endpoint` | path | 204; 404, 409 (champion) | Delete a non-champion version |
| POST | `/api/controls/{control_id}/versions/{version}/toggle-rules` | `:346 toggle_rules` | `ToggleRulesRequest` | 201 | New version with rules toggled |
| POST | `/api/controls/{control_id}/executions` | `:401 start_execution` (`@log_action(StartExecution)`) | `ExecutionRequest{sources, version, rules_source, control_date, period_key}` | `ExecutionAccepted` 202; 404, 422, 503 `POOL_SUBMISSION_FAILED` | Launch an asynchronous run |
| POST | `/api/controls/{control_id}/validate-source` | `:465 validate_source_route` | `ValidateSourceRequest` | `ValidateSourceResponse` 200 (business errors as `ok=false`) | Validate an uploaded file |
| POST | `/api/controls/{control_id}/resolve` | `:640 resolve_ranges` | `ResolveRequest{sources, version}` | `ResolveResponse{…, is_champion}`; 402 budget, 404, 422 | LLM range resolution, new version: the champion only when the caller's role may promote, else it waits |
| POST | `/api/controls/{control_id}/dry-run` | `:692 dry_run_route` | `DryRunRequest{sources, version, sample_rows 1-1000, rules_source}` | `DryRunResponse` | Sampled dry run |
| POST | `/api/controls/{control_id}/suggest-rules` | `:834 suggest_rules` | multipart `file` (.xlsx/.xlsm/.pdf), `question`, `history`, `data_files` | `SuggestRulesResponse`; 422 | LLM rule suggestion |
| GET | `/api/controls/{control_id}/categorization-rules` | `:1041 get_categorization_rules` | path | `list[dict]`; 422, 404 | Champion categorization rules |
| POST | `/api/controls/{control_id}/categorization-rules/activity` | `:1063 get_categorization_rule_activity` (Scope) | optional `CategorizationRuleActivityRequest` | `CategorizationRuleActivityResponse`; 403, 404, 422 | Replay rules, no writes |
| POST | `/api/controls/{control_id}/categorization-rules/save` | `save_categorization_rules` | `SaveCategorizationRulesRequest{rules, base_version?, make_champion}` | 201; 403, 409, 422 | The draft of the rules page as ONE version: every rule wanted is sent, a missing rule is deleted. A rule whose content did not change is stored again exactly as it was (`categorization_rules_draft.plan_save`). 409 when `base_version` is no longer the champion (`detail.champion`), 422 when nothing changes or when an added/changed rule cannot be written back as mapping formulas (`rule_formulas`). History: `categorization_rules_saved` with the counts of added/changed/removed/enabled/disabled rules, then `champion_changed` when promoted |
| POST | `/api/controls/{control_id}/toggle-categorization-rules` | `toggle_categorization_rules` | `ToggleCategorizationRulesRequest` | 201; 403 | Enable/disable rules (new version). Kept for compatibility: the rules page now saves through `/categorization-rules/save` |
| POST | `/api/controls/{control_id}/upsert-categorization-rule` | `upsert_categorization_rule` | `UpsertCategorizationRuleRequest` | 201; 403 | Add/replace a rule (new version). Kept for compatibility |
| DELETE | `/api/controls/{control_id}/categorization-rules/{rule_id}` | `delete_categorization_rule` | `rule_id` int, `make_champion` | **201**; 403, 404, 422 | Delete a rule (new version). Kept for compatibility |
| POST | `/api/controls/{control_id}/validate-categorization-rules` | `:1259` | none | `ColumnsValidationResponse` | Compare rule columns with the last OD file |
| POST | `/api/controls/{control_id}/mapping-diagnostics` | `mapping_assistance.py:201 diagnostics` (Scope) | `MappingContext` | dict; 404, 409, 422 | Compile mapping, return diagnostics |
| POST | `/api/controls/{control_id}/mapping-assistance` | `mapping_assistance.py:207 assistance` (Scope) | `MappingAssistanceRequest` | dict; 409, 422 | LLM explanation of diagnostics |
| POST | `/api/controls/{control_id}/mapping-corrections` | `mapping_assistance.py:242 corrections` (Scope) | `MappingCorrectionsRequest` | dict **201**; 409, 422, 503 | Publish a corrected mapping copy |

**Promotion right (NXHMD75-3182).** Making a version the champion is a right set by role in the administration console: `PUT /api/admin/promotion-roles` `{roles}` (admin only; 422 for an unknown role or a list without `admin`, who always keeps the right), read back in `GET /api/admin/overview` (`promotion.roles`, `promotion.changes`: the last 20 changes with author and date). The setting lives in `<data>/admin_settings.json` (`promotion_roles`, `promotion_roles_changes`; `app/services/promotion_rights.py`); never set, every role promotes. It holds on every path that promotes: `PUT /champion`, and `make_champion` on `/versions`, `/planning`, `/description`, `/versions/{v}/toggle-rules`, `/categorization-rules/save`, `/categorization-rules/import`, `/toggle-categorization-rules`, `/upsert-categorization-rule` and the rule `DELETE` answer 403 ("Votre rôle ne permet pas de passer une version en champion.") and write nothing. Without `make_champion` the same call saves a version that waits. `POST /resolve`, which has no such flag and used to promote every version it creates, promotes only when the caller's role may; otherwise the version waits and the answer says `is_champion: false`. `POST /reference-tables` is reserved to administrators, who always may. `GET /api/controls/{control_id}` says whether the caller may promote (`can_promote`). The rule routes and the import write `champion_changed` after their own event when they promote, so the history names who saved and who promoted.

The three `mapping_assistance.py` routes are only valid for `control_id == manual_entries_categorization` (otherwise 422).

### 5.6 Executions (`app/api/executions.py`, prefix `/api/executions`, router dependency Session, handlers use Scope)

| Method | Path | Handler | Request | Response / errors | Purpose |
|---|---|---|---|---|---|
| GET | `/api/executions` | `:95 list_executions` | `control_id`, `status`, `since`, `until`, `limit` 1-200, `offset` | `list[ExecutionSummary]` | Paginated history |
| GET | `/api/executions/{run_id}` | `:134 get_execution` | path | `ExecutionDetail`; 404 | Status and counters (front polls every 2 s) |
| GET | `/api/executions/{run_id}/steps` | `:155 get_execution_steps` | path | `list[StepProgress]` | Steps and sub-steps |
| DELETE | `/api/executions/{run_id}` | `:301 delete_execution` | path | 204; 404, 409 | Delete a terminal run and its artifacts |
| GET | `/api/executions/{run_id}/rerun-context` | `:76 rerun_context` | path | `RerunContextResponse`; 404, 409 | Rerun preflight |
| POST | `/api/executions/{run_id}/rerun` | `:82 rerun_execution` | `RerunRequest{idempotency_key, context_token, control_date, sources, acknowledged_warnings, rules_source}` | `ExecutionAccepted` 202; structured 401/404/409/422/503 | Idempotent historical rerun |
| POST | `/api/executions/{run_id}/continue` | `:156 continue_execution` (delegates to `execution_gate.continue_run`) | optional `ContinueRequest{steps: {step: bool}}`; absent or `{}` plays pass 1 only | `ExecutionAccepted` 202; 404, 409 (not halted, step unavailable for this run, enrichment changed), 422 (unknown step, pass 1 unchecked), 503 pool | Resume a fused run halted at its gate, once, with the chosen categorization steps |
| GET | `/api/executions/{run_id}/sections-summary` | `:332` | path | `list[SectionSummary]` | Section x rule aggregate |
| GET | `/api/executions/{run_id}/rows` | `:454 list_rows` | `status`, `rule_name`, `limit` 1-500, `offset` | `RowsPageResponse` | Paginated judged rows |
| GET | `/api/executions/{run_id}/rows/{identity_key}/audit-detail` | `:500 row_audit_detail` | `rule_name`, `limit`, `evaluations_offset`, `links_offset` | dict; 404, 409 | Anomaly dossier |
| GET | `/api/executions/{run_id}/rules-summary` | `:545` | path | `list[RuleSummary]` | Per-rule aggregate |
| GET | `/api/executions/{run_id}/export-excel` | `:626 export_excel` | path | xlsx `StreamingResponse` | Excel export (3 sheets) |
| GET | `/api/executions/{run_id}/section-setting-results` | `:968` | path | `SSResultsMeta`; 404, 409, 422 | KPIs and 10 views metadata |
| GET | `/api/executions/{run_id}/section-setting-results/{view_key}` | `:1103` | `limit` 1-200, `offset`, `search`, `sort`, `direction`, `filters` | `SSDataPage` | Filtered/sorted view data |
| GET | `/api/executions/{run_id}/section-setting-reporting` | `:1239` | path | dict | Unpaginated reporting data |
| GET | `/api/executions/{run_id}/artifacts` | `:1264 list_artifacts` | path | `list[ArtifactEntry]` | Files of the run directory |
| GET | `/api/executions/{run_id}/artifacts/{name}` | `:1283 download_artifact` | path | `FileResponse`; 404, 422 | Download an artifact |
| GET | `/api/executions/{run_id}/audit/bilan-execution` | `:1383` | none allowed | dict | Occurrence counters and proofs |
| GET | `/api/executions/{run_id}/audit/trouver-ligne` | `:1394` | search modes, `limit`, `offset`, `sort_by`, `descending` | dict | Occurrence search |
| GET | `/api/executions/{run_id}/audit/parcours-ligne/{row_uid}` | `:1410` | `limit`, `offset`, `links_offset` | dict | Lineage of one occurrence |
| GET | `/api/executions/{run_id}/audit/lignes-par-regle/{regle_id}` | `:1418` | `dimension`, `limit`, `offset` | dict | Assignments of a rule |
| GET | `/api/executions/{run_id}/audit/decisions-ia` | `:1426` | `dimension`, `decision`, `issue_technique`, `limit`, `offset` | dict | AI decisions |
| GET | `/api/executions/{run_id}/audit/comparer-executions/{other_run_id}` | `:1433` | `limit`, `offset` | dict; 409 | Compare two audits |
| GET | `/api/executions/{run_id}/audit` | `:1480 get_audit` | path | `ExecutionAudit` | Audit summary (SQLite only) |
| GET | `/api/executions/{run_id}/audit/data` | `:1553 get_audit_data` | `stage` (`raw|transformed|processed`), `source`, `limit` 1-500, `offset` | `AuditDataResponse`; 403, 404, 422 | Data preview by stage |
| GET | `/api/executions/{run_id}/chat-context` | `:1797 get_chat_context` | path | `ChatContextSummary`; 404, 409, 422 | Parquet summary for the LLM |

Audit error mapping (`_audit_errors`, `executions.py:1312`): `audit_query_invalid` -> 422, `audit_query_timeout` -> 504, `audit_query_budget_exceeded` -> 413, `audit_query_failed` -> 503, other audit codes -> 409; a 404 is rewritten to `audit_run_unavailable`.

**Nested categorization evaluation routes** (`app/api/categorization_evaluations.py`, router prefix `/{run_id}/categorization-evaluations`, mounted by `executions.py:1804`, hence under `/api/executions`). Only valid for `manual_entries_categorization` (otherwise 422 `categorization_control_not_eligible`). Business profile `ccc` or `datr` is required for writes (403 `profile_required`).

| Method | Sub-path (after `/api/executions/{run_id}/categorization-evaluations`) | Handler (`categorization_evaluations.py`) | Notes |
|---|---|---|---|
| GET | `` | `:128 list_evaluations` | filters `status`, `categories_modified`, `origins`, `operator_id`, `my_lines`, `limit`, `offset` -> `EvaluationPage` |
| GET | `/processed-rows` | `:161 list_processed_rows` | + `column_filters` JSON -> `ProcessedRowsPage` |
| GET | `/taxonomy` | `:213 get_taxonomy` | `list[TaxonomyMacro]` |
| GET | `/analysis` | `:220 get_analysis` | `AnalysisState` |
| POST | `/close` | `:227 close_analysis` | profile `datr` |
| POST | `/reopen` | `:237 reopen_analysis` | `ReopenRequest` |
| POST | `/decisions/bulk` | `:251 decide_bulk` | `WorkflowBulkDecision` |
| GET | `/{row_uid}/workflow` | `:270 get_workflow` | `WorkflowRow` |
| GET | `/{row_uid}/revisions` | `:277 get_revisions` | `list[RevisionItem]` |
| POST | `/{row_uid}/decision` | `:284 decide_row` | `WorkflowDecision` |
| GET | `/summary` | `:300 summary` | `EvaluationSummary` |
| GET | `/comments` | `:306 comments` | `list[CommentOption]` |
| GET | `/operators` | `:313 operator_options` | `EvaluationOperators` |
| POST | `/bulk` | `:319 bulk_evaluations` | profile `ccc` |
| POST | `/bulk-by-filter` | `:366 bulk_by_filter_evaluations` | profile `ccc`; 202 `BulkJob` (background thread) |
| POST | `/decisions/bulk-by-filter` | `:387 decide_by_filter` | profile `datr`; 202 `BulkJob` |
| GET | `/bulk-jobs/{job_id}` | `:408 get_bulk_job` | polled `BulkJob` |
| POST | `/full-export` | `:423 start_full_export` | 202 `ExportJob` |
| GET | `/full-export/{job_id}` | `:461 get_full_export` | `ExportJob` |
| GET | `/full-export/{job_id}/file` | `:474 download_full_export` | xlsx `FileResponse`, `Cache-Control: no-store` |
| GET | `/export` | `:501 export_evaluations` | xlsx, header `X-Evaluation-Export-Id` |
| POST | `/import/preview` | `:566 preview_evaluations` (async, reads `request.stream()`) | profile `ccc` |
| POST | `/import/{preview_id}/commit` | `:596 commit_evaluations` | profile `ccc` |
| GET | `/{row_uid}` | `:623 get_evaluation` | `EvaluationRow` |
| GET | `/{row_uid}/application-proposal` | `:631 get_application_proposal` | `ApplicationProposal` |
| GET | `/{row_uid}/rationale` | `:660 get_rationale` | `EvaluationRationale` |
| PATCH | `/{row_uid}` | `:675 patch_evaluation` | `EvaluationPatch` |

Error codes used by these routes: 401 (no principal), 403 `profile_required`, 404 (`categorization_occurrence_not_found`, `categorization_bulk_job_not_found`, `categorization_export_job_not_found`, `categorization_export_file_unavailable`, `audit_run_unavailable`), 409 (`analysis_closed`, `analysis_rows_pending`, `workflow_state_conflict`, `categorization_evaluation_version_conflict`, `categorization_bulk_selection_changed`, `categorization_export_job_active`, `categorization_bulk_job_active`, `categorization_taxonomy_unavailable`, `audit_unavailable`), 422 (`categorization_occurrence_not_eligible`, `categorization_evaluation_invalid`, `categorization_evaluation_my_operator_unavailable`).

### 5.7 Inputs, templates, dispositions, evidence

| Method | Path | Handler | Auth | Request | Response / errors | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/inputs` | `inputs.py:64 list_inputs` | Session | none | `list[InputFileEntry]` | Catalog of `data/inputs/` |
| POST | `/api/inputs` | `:81 upload_input` (async) | Session | multipart `file`; `sheet`, `control_id` | `InputFileUploaded` 201; 422, 507 | Upload (limits: 3 MB xlsx/xlsm, 100 MB xlsb converted to csv, 300 MB csv/dset) |
| POST | `/api/inputs/upload/init` | `:360 chunked_init` | Session | `ChunkedUploadInit` | `ChunkedUploadInitResponse` | Start chunked upload (5 MB chunks) |
| POST | `/api/inputs/upload/{upload_id}/chunk` | `:417 chunked_upload_chunk` (async) | Session | `index`, multipart `file` | `{index, status}`; 404, 409, 422, 507 | Receive a chunk |
| POST | `/api/inputs/upload/{upload_id}/complete` | `:476 chunked_complete` | Session | path | `InputFileUploaded` 201 | Reassemble and finalize |
| GET | `/api/templates` | `templates.py:18 list_templates` | Session | none | `list[dict]` | Template catalog |
| POST | `/api/templates` | `:22 upload_template` (async) | Session | multipart `template_id`, `file` | `TemplateResponse` 201; 422 | Hardened template upload |
| POST | `/api/executions/{run_id}/rows/{identity_key}/disposition` | `dispositions.py:27 judge_row` | Scope | `DispositionRequest{rule_name, judgment, reason, author}` | `DispositionResponse` 201; 404, 409 | Judge an anomaly |
| GET | `/api/controls/{control_id}/dispositions` | `:90 list_dispositions` | Scope | `include_revoked` | `list[DispositionResponse]` | List dispositions |
| DELETE | `/api/dispositions/{disposition_id}` | `:110 revoke` | Scope | path | 204; 404 | Revoke (sets `revoked_at`) |
| GET | `/api/controls/{control_id}/evidence` | `evidence.py:93 list_evidence` | Session | path | `EvidenceListResponse` | List attachments |
| POST | `/api/controls/{control_id}/evidence` | `:106 upload_evidence` (async) | Session | multipart `file` (.xlsx .xlsm .csv .pdf, 25 MB) | `EvidenceFileRead` 201; 409, 422, 507 | Upload an attachment |
| GET | `/api/controls/{control_id}/evidence/{filename}` | `:205 download_evidence` | Session | path | `FileResponse` | Download |
| DELETE | `/api/controls/{control_id}/evidence/{filename}` | `:229 delete_evidence` | Session | path | 204 | Delete |

### 5.8 Dashboard, closing, schedules, occurrences

| Method | Path | Handler | Auth | Request | Response / errors | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/dashboard/controller` | `dashboard.py:107 get_controller_dashboard` | Scope | `period` (YYYY-MM) | `ControllerDashboardResponse` | Controller dashboard |
| GET | `/api/dashboard/manager` | `:227 get_manager_dashboard` | Session + role check | `period` | `ManagerDashboardResponse`; **404** if not manager/admin | Manager dashboard |
| GET | `/api/closing/milestones` | `closing.py:11 get_milestones` | Session | `period` (required) | `list[MilestoneItem]` | Closing milestones |
| PUT | `/api/closing/milestones/{milestone_id}` | `:24 update_milestone` | Session + manager/admin | `UpdateMilestoneRequest` | `MilestoneItem`; 403, 404 | Update a milestone |
| GET | `/api/schedules` | `schedules.py:11 list_schedules` | Session | none | `list[ScheduleRead]` | List schedules |
| GET | `/api/schedules/{control_id}` | `:15 get_schedule` | Session | path | `ScheduleRead`; 404 | One schedule |
| PUT | `/api/schedules/{control_id}` | `:22 update_schedule` | Session + **admin** (403) | `ScheduleUpdate` | `ScheduleRead` | Upsert a schedule |
| GET | `/api/controls/{control_id}/occurrences` | `occurrences.py:16 list_occurrences` | Scope | `limit` 1-100 (default 24) | `list[OccurrenceRead]` | Occurrences of a control |
| GET | `/api/occurrences/{occurrence_id}` | `:40 get_occurrence` | Session | path | `OccurrenceRead`; 404 | One occurrence |
| POST | `/api/occurrences/{occurrence_id}/close` | `:51 close_occurrence` | Session | none | `OccurrenceRead`; 404 | Manual close |
| POST | `/api/occurrences/{occurrence_id}/validate` | `:64 validate_occurrence` | Session + manager/admin (in service) | none | `OccurrenceRead`; 403, 404 | Manager validation |
| POST | `/api/occurrences/{occurrence_id}/waive` | `:77 waive_occurrence` | Session + manager/admin (in service) | `WaiveRequest{reason >= 3 chars}` | `OccurrenceRead`; 403, 404, 422 | Waive |

### 5.9 Loader: workbooks, databases, datasets, demo sources (all Session)

| Method | Path | Handler | Request | Response / errors | Purpose |
|---|---|---|---|---|---|
| POST | `/api/workbooks` | `workbooks.py:46 upload_workbook` | multipart `file` (.xlsx/.xlsm, <= `UPLOAD_MAX_BYTES`) | `WorkbookSummaryRead` 201; 422 | Upload a workbook |
| POST | `/api/workbooks/batch` | `:67 upload_workbooks` | `files` (<= 50) | `BatchUploadRead` **207 always** | Batch upload |
| GET | `/api/workbooks` | `:92` | none | `list[WorkbookSummaryRead]` | List |
| GET | `/api/workbooks/{workbook_id}` | `:95` | path | `UploadedWorkbookRead`; 404 | Workbook with parsed sheets |
| GET | `/api/workbooks/{workbook_id}/detection` | `:107` | path | `dict[str,str]` | Detected ranges |
| DELETE | `/api/workbooks/{workbook_id}` | `:114` | path | 204; 404 | Delete |
| POST | `/api/databases` | `databases.py:43 upload_database` | multipart (.sqlite/.sqlite3/.db, <= `SQLITE_MAX_BYTES`) | `DatabaseSummaryRead` 201; 422 | Upload a SQLite DB |
| GET | `/api/databases` | `:73` | none | list | List |
| GET | `/api/databases/{database_id}` | `:76` | path | `UploadedDatabaseRead` | Schema |
| POST | `/api/databases/{database_id}/query` | `:98 run_query` | `SqlQueryRun{sql}` | `UploadedQueryResultRead`; 404, 422 | Read-only SQL (single SELECT/WITH, timeout and row cap) |
| DELETE | `/api/databases/{database_id}` | `:118` | path | 204 | Delete |
| POST | `/api/datasets` | `datasets.py:18 create_descriptor` | `DatasetDescriptorCreate` | 201; 422 | Create descriptor |
| GET | `/api/datasets` | `:24 list_descriptors` | `filename?` | list | List |
| GET | `/api/datasets/{descriptor_id}` | `:33` | path | `DatasetDescriptorRead`; 404 | One |
| PATCH | `/api/datasets/{descriptor_id}` | `:39` | `DatasetDescriptorUpdate` | 200 | Update |
| DELETE | `/api/datasets/{descriptor_id}` | `:48` | path | 204 | Delete |
| POST | `/api/datasets/{descriptor_id}/apply` | `:52` | `DatasetApplyRun{workbook_id}` | `DatasetExtractionRead` | Apply to a workbook |
| POST | `/api/datasets/{descriptor_id}/apply-all` | `:61` | none | `DatasetConsolidationRead` | Apply to all and consolidate |
| GET | `/api/workbook` | `sources.py:17` | none | `WorkbookRead` | **Demo** data |
| GET | `/api/detection` | `:21` | none | `dict` | Demo |
| GET | `/api/database` | `:25` | none | `DatabaseRead` | Demo |
| GET | `/api/sql/default` | `:29` | none | `DefaultSqlRead` | Demo |
| POST | `/api/sql/execute` | `:33` | `SqlQueryRun` | `SqlResultRead` | Demo: canned result, SQL is never executed |

### 5.10 AI: SQL generation and contextual chat (`app/api/ai_sql.py`, base `/api/ai`, Session on every handler)

| Method | Path | Handler | Request | Response / errors | Purpose |
|---|---|---|---|---|---|
| POST | `/api/ai/sql-gen` | `:421 generate_sql` (`@log_action(GenerateSql)`) | `SqlGenRequest` | `SqlGenResponse` 201; 503 | Generate SQL (stub when LLM disabled) |
| GET | `/api/ai/sql-gen` | `:473` | `control_id?`, `limit` (1-200), `offset` | `GeneratedSqlListSchema` | List generated SQL |
| GET | `/api/ai/sql-gen/{record_id}` | `:499` | path | `GeneratedSqlRead`; 404 | One |
| DELETE | `/api/ai/sql-gen/{record_id}` | `:520` | path | 204; 404. Docstring says "(ADMIN)" but **no role check exists** | Delete |
| GET | `/api/ai/chat/models` | `:540 list_chat_models` | none | `ChatModelsResponse` | Model catalogue (`gpt-5.6-sol`, `claude-sonnet-4.6`) |
| POST | `/api/ai/chat` | `:556 chat_with_context` | `ChatRequest` | `ChatResponse`; 503 | Legacy stateless chat (no run authorization) |
| POST | `/api/ai/chat/v2` | `:798 chat_with_persistence` | `ChatRequestV2` (`mode`: `contextuel` or `audit`) | `ChatResponseV2`; 403, 404, 409, 503 and audit codes | Persisted chat turn |
| POST | `/api/ai/chat/conversations` | `:602 create_conversation` | `ChatConversationCreate` | 201 | Create a conversation |
| GET | `/api/ai/chat/conversations` | `:677` | `run_id?`, `limit` (1-100), `offset` | `ChatConversationList` | List |
| GET | `/api/ai/chat/conversations/{conversation_id}` | `:708` | path | `ChatConversationDetail`; 404, 409 | One |
| DELETE | `/api/ai/chat/conversations/{conversation_id}` | `:752` | path | 204 | Delete |
| DELETE | `/api/ai/chat/conversations` | `:769` | none | 204 | Delete all of the user's |
| GET | `/api/ai/chat/conversations/{conversation_id}/artifacts` | `:780` | path | `list[ChatArtifact]` | Office deliverables |
| GET | `/api/ai/chat/conversations/{conversation_id}/messages/{message_id}/audit-evidence` | `:302 get_chat_audit_evidence` | `proof_index`, `offset`, `links_offset` | dict; 404, 409, 422, 503 | Audit proof pagination |

### 5.11 AI: guided assistant (`app/api/assistant.py`, base `/api/ai/assistant`)

Router-wide: Session, `Cache-Control: no-store`, structured errors `ErrorDetail{code, message, recovery, blockers, warnings}`. Write routes use the `mutation` dependency = `csrf_write` (Origin check + CSRF; 403 `origin_not_allowed` / `csrf_validation_failed`) plus a feature flag (503 `assistant_disabled` unless `HERMES_ASSISTANT_ENABLED=true`). All objects are owner-scoped (foreign objects give 404 `private_object_not_found`). DTOs: `app/schemas/assistant_api.py`.

| Method | Path | Handler | Request | Response | Purpose |
|---|---|---|---|---|---|
| GET | `/capabilities` | `:90 capabilities` | none | `Capabilities` | Flags and limits |
| GET | `/controls` | `:116 search_controls` | `query`, `limit` | `list[ControlSummary]` | Search controls |
| GET | `/controls/{control_id}/versions/{version}` | `:119 get_control` | path (patterns) | `ControlDetail` | Control definition |
| GET | `/inputs` | `:122 list_inputs` | `limit`, `offset` | `list[InputEntry]` | Input files (sha256 refs) |
| POST | `/conversations` | `:125` (mutation) | `ConversationCreate` | `ConversationRead` 201 | Create |
| GET | `/conversations` | `:131` | `limit`, `offset` | `ConversationList` | List |
| GET | `/conversations/{conversation_id}` | `:137` | UUID | `ConversationRead` | One |
| DELETE | `/conversations/{conversation_id}` | `:141` (mutation) | UUID | 204 | Delete |
| DELETE | `/conversations` | `:146` (mutation) | none | 204 | Delete all |
| POST | `/operations` | `:150` (mutation) | `OperationCreate` | `OperationRead` 201 | Create an operation |
| GET | `/operations` | `:154` | `conversation_id?`, `limit`, `offset` | list | List |
| GET | `/operations/{operation_id}` | `:174` | UUID | `OperationRead` | One |
| PUT | `/operations/{operation_id}/sources` | `:177` (mutation) | `SourceSelection` | `OperationRead`; 409 | Bind inputs |
| POST | `/operations/{operation_id}/prepare` | `:180` (mutation) | `PrepareRequest{revision}` | `PreparationResult` | Validate and prepare |
| POST | `/operations/{operation_id}/confirm` | `:183` (mutation) | `ConfirmationRequest{revision, preparation_fingerprint, key}` | `ConfirmationRead` **202** | Confirm and submit (idempotent through `key`) |
| GET | `/operations/{operation_id}/status` | `:186` | UUID | `OperationStatus` | Poll run status |
| GET | `/operations/{operation_id}/summary` | `:190` | UUID | `ExecutionSummary` | Result summary |
| POST | `/conversations/{conversation_id}/acknowledgement` | `:201` (mutation) | `ChatAcknowledgement` | `ConversationRead` | Acknowledge paid-chat notice (`chat-paid-v1`) |
| POST | `/conversations/{conversation_id}/messages` | `:206 send_message` (`csrf_write` only) | `MessageCreate{request_id, content, model}` | `TurnRead` 200 or 202; 409, 422, 503 | Chat turn, idempotent by `request_id` |
| GET | `/conversations/{conversation_id}/turns/{request_id}` | `:212` | UUIDs | `TurnRead` | Poll a turn |
| GET | `/conversations/{conversation_id}/artifacts` | `:215` | UUID | always `[]` | Placeholder |
| GET | `/conversations/{conversation_id}/artifacts/{artifact_id}/download` | `:220` | UUIDs | always 404 | Placeholder |

### 5.12 Administration and logs

| Method | Path | Handler | Auth | Request | Response / errors | Purpose |
|---|---|---|---|---|---|---|
| GET | `/api/admin/user-profiles` | `user_profiles.py:24 list_profiles` | Admin (role + `data/admins.json`) | none | `list[UserProfile]` | List CCC/DATR grants |
| PUT | `/api/admin/user-profiles` | `:27 grant_profile` | Admin; **no CSRF** | `UserProfileGrant{email, profile: ccc|datr}` | `UserProfile` 201; 409, 422 | Grant |
| DELETE | `/api/admin/user-profiles/{profile_id}` | `:35 revoke_profile` | Admin; **no CSRF** | path | 204; 404 | Revoke |
| GET | `/api/logs` | `logs.py:39 get_logs` | API key (if configured) | `action`, `email`, `from_date`, `to_date`, `search`, `limit` (1-2000, default 500), `offset` | `LogsResponse` | Activity logs |
| GET | `/api/logs/stats` | `:61` | API key | none | `LogsStatsResponse` | Stats |
| GET | `/api/logs/export` | `:64` | API key | filters (cap 10000 rows) | CSV stream | Export (formula-injection guard) |
| DELETE | `/api/logs` | `:97` | API key | `from_date`, `to_date` | `LogsDeleteResponse` | Delete by date range |
| DELETE | `/api/logs/purge` | `:105` | API key | `ttl_days` (1-3650, default 90) | `LogsDeleteResponse` | TTL purge |

**API key behavior (`logs.py:26`).** The `X-API-Key` header is compared with `NXIXB_GP_API_KEY` using `secrets.compare_digest`. The key is read **once at import time**; if it is empty, the guard does nothing and **all five log routes, including the DELETE ones, are public**. There is no `get_current_user`, CSRF or role check on these routes.

### 5.13 Categorization ML administration (`/api/admin/categorization-ml`)

Shared dependencies (`categorization_ml.py`): **Admin** (role `admin`; for non-GET methods also Origin check and CSRF), **Store** (503 `ML_DISABLED` unless `CATEGORIZATION_ML_ENABLED=true`; 503 `LOCAL_ROOT_REQUIRED` unless storage is `local` and `CATEGORIZATION_ML_ROOT` is set), **Body** (JSON only, 415 `JSON_REQUIRED`; cap 16 MiB, 413 `IMPORT_TOO_LARGE`). Bodies are raw JSON parsed manually (no Pydantic body models). `categorization_ml_data` is mounted **before** `categorization_ml` so `GET /{kind}` does not shadow `/campaigns` and `/taxonomy/...`.

| Method | Path | Handler | Status | Purpose |
|---|---|---|---|---|
| POST | `/datasets/import` | `categorization_ml.py:66 import_dataset` | 201 | Import a dataset snapshot |
| POST | `/jobs` | `:69 create_job` | 202 | Enqueue an offline training job (`{dataset_id, seed?}`) |
| GET | `/deployment` | `:77` | 200 | Deployment state |
| GET | `/deployment/history` | `:80` | 200 | Deployment history (`limit`) |
| POST | `/deployment/{action}` | `:83 deploy` | 200 | `promote` or `rollback` the active model |
| POST | `/observations` | `:98` | 201 | Record campaign metrics |
| GET | `/observations` | `:106` | 200 | List observations |
| GET | `/metrics/drift` | `:109 drift` | 200 | Drift (`campaign_id`, `baseline_campaign_id?`, `min_support`) |
| GET | `/{kind}` | `:112 list_entries` | 200 | List `datasets`, `jobs` or `models` (`limit` 1-100, `offset`) |
| GET | `/{kind}/{identifier}` | `:115 detail` | 200 | One entry |
| GET | `/campaigns` | `categorization_ml_data.py:112` | 200 | Eligible campaigns (succeeded runs) |
| POST | `/datasets/campaigns` | `:124 campaign_dataset` | 201 | Dataset from a campaign run |
| POST | `/datasets/labels` | `:156 label_dataset` | 201 | Attach reviewed labels |
| POST | `/datasets/preview` | `:168 preview_dataset` | 200 | Preview without storing |
| POST | `/comparisons` | `:171 comparison` | 200 | Offline comparison of model variants |
| GET | `/taxonomy/{control_version}` | `:206 taxonomy` | 200 | Effective taxonomy of a control version |

Error mapping: `RegistryError` codes ending `CONFLICT` -> 409, `NOT_FOUND` -> 404, `IMPORT_TOO_LARGE` -> 413, other -> 400; `OSError` / `sqlite3.Error` -> 503 `STORAGE_UNAVAILABLE`.

---

## 6. Data layer

### 6.1 Databases and connection configuration

| # | Store | Technology | Location | Opened by |
|---|---|---|---|---|
| A | Main application DB, ORM side | SQLAlchemy 2.x on SQLite | `data/db/hermes.db` | `app/core/database.py` (`engine`, `SessionLocal`) |
| B | Same file, raw side | stdlib `sqlite3`, one connection per thread and path (`threading.local`) | `data/db/hermes.db` | `app/core/database.py:get_connection` |
| C | Activity log DB | stdlib `sqlite3`, one connection per call | `<DATA_BASE_PATH>/data/db/activity_logs.db`, or `app/infrastructure/data/db/activity_logs.db` when `DATA_BASE_PATH` is unset | `app/infrastructure/activity_logger.py` |
| D | ML registry | stdlib `sqlite3` | `<CATEGORIZATION_ML_ROOT>/registry.sqlite3` (only when ML is enabled) | `app/services/categorization_ml_registry.py` |
| E | MLflow store | MLflow on a SQLite URI | `untracked/mlflow/mlflow.db` by default | `app/config.py` (`mlflow_tracking_uri_resolved`) |
| F | Uploaded SQLite files | read-only queries on a temporary copy (`mode=ro&immutable=1`) | built from `database_files.content` | `app/services/readers/sqlite_reader.py` |
| G | In-memory DuckDB | `duckdb.connect(":memory:")` over parquet | none | SQL transform engine, audit and evaluation queries |

A and B are the **same physical file**. There is no client/server database (PostgreSQL, MySQL, MongoDB: **Not found in the code**).

**Paths and variables.** `PROJECT_ROOT` is the parent of `app/`. `DATA_DIR` (default `<root>/data`) and `UNTRACKED_DIR` (default `<root>/untracked`) relocate persistent and regenerable data. The SQLite URL is `sqlite:///<DATA_DIR>/db/hermes.db`; the parent folder is created automatically.

**Pragmas and pool** (`app/core/database.py`):

| Connection | Settings |
|---|---|
| SQLAlchemy engine | `check_same_thread=False`, `pool_pre_ping=True`, `pool_size=5`, `max_overflow=10`, `echo=IS_DEV_MODE` |
| Engine `connect` event | `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL` |
| Session factory | `autocommit=False`, `autoflush=False`, `expire_on_commit=False` |
| Raw `get_connection` | `timeout=5.0`, `row_factory=sqlite3.Row`, WAL, `busy_timeout=5000`, `foreign_keys=ON` |
| Migration runner | its own connection with WAL, `busy_timeout=5000`, `foreign_keys=ON` |
| `LogService` | plain `sqlite3.connect` per call, default journal mode |

SQLAlchemy sessions are synchronous: routes that use `get_db` must be `def`, not `async def`.

### 6.2 Tables of `hermes.db`

*Raw* = created by a numbered migration in `app/core/migrations/runner.py`. *ORM* = created by `Base.metadata.create_all`. *Both* = migration plus ORM mapping. All 29 business tables were verified to exist in the inspected live file; they were empty except `schema_migrations`.

#### 6.2.1 Execution and control tables (Raw)

| Table | Key columns | Constraints and indexes | Used by |
|---|---|---|---|
| `schema_migrations` | `version` PK, `description`, `applied_at` | | `runner.py` |
| `executions` | `run_id` PK, `control_id`, `control_version`, `status` (`queued/running/succeeded/failed`), `current_node`, `sources_json`, `sources_sha_json`, counters (`n_rows`, `n_ok`, `n_ko`, `n_pending`, `n_new_ko`), `status_counts_json`, `duration_s`, `send_status`, `report_format`, `excel_available`, `started_at`, `ended_at`, `mlflow_run_id`, `error`; added later: `mlflow_trace_id`, `control_date`, `ingested_paths_json`, `transformed_path`, `processed_path`, `rules_snapshot_json`, `parent_run_id`, `rerun_key`, `rerun_owner`, `rerun_request_fingerprint`, `rerun_fingerprint`, `submission_error`, `launched_by`, `launched_by_name`, `occurrence_id` (FK `control_occurrences.id`), `transform_metrics_json`, `node_durations_json` | Indexes `idx_executions_control (control_id, started_at DESC)`, `idx_executions_status`, UNIQUE partial `idx_execution_rerun_key (rerun_owner, rerun_key) WHERE rerun_key IS NOT NULL`, `ix_executions_launched_by`, `ix_exec_occ` | `app/core/repository.py` |
| `sends` | `send_id` PK, `run_id` FK `executions`, `control_id`, `target`, `simulated` (default 1), `payload_sha256`, `status`, `sent_at` | | `repository.record_send` |
| `dispositions` | `disposition_id` PK, `control_id`, `identity_key`, `rule_name`, `judgment`, `reason`, `author`, `created_at`, `revoked_at`, `control_version_at_disposition`, `run_id_at_disposition`, `valid_from_period`, `valid_until_period` | UNIQUE partial `idx_disposition_active (control_id, identity_key, rule_name) WHERE revoked_at IS NULL`. Revocation sets `revoked_at`, never deletes | `repository.py` |
| `llm_calls` | `call_id` PK AUTOINCREMENT, `run_id`, `model`, `purpose`, `tokens_in`, `tokens_out`, `cost_eur`, `cached`, `called_at` | `idx_llm_calls_day`, `idx_llm_calls_run` | `app/core/budget.py` |
| `execution_steps` | PK `(run_id, step_key)`, `parent_key`, `ordinal`, `label`, `status` (`pending/running/done/failed/skipped`), `done`, `total`, `unit`, timestamps, `message` | `ix_execution_steps_run (run_id, ordinal)`; no FK | `app/core/progress.py` |
| `history_events` | `event_id` PK, `correlation_id`, `control_id`, `action_type`, `occurred_at`, `result`, `description`, `run_id`, `parent_run_id`, `control_version`, `author_id`, `author_label`, `origin` (`user/system`), `metadata_json`, `provenance` | UNIQUE `uq_history_event_dedup (correlation_id, action_type, result)`, `idx_history_control_time` | `app/services/history_store.py` |
| `planning_step_state` | PK `(control_id, campaign_date, step_id)`, `auto_status`, `auto_reason`, `manual_status`, `manual_reason`, `manual_author`, `manual_at`, `updated_at` | `ix_planning_step_state_control_campaign` | `repository.py`, `planning_service.py` |
| `closing_milestones` | `id` PK, `period`, `label`, `due_date`, `status` (default `pending`), `sort_order` | `ix_closing_milestones_period` | `api/closing.py`, `api/dashboard.py` |
| `control_schedules` | `control_id` PK, `frequency`, `interval`, `due_offset_days` (10), `due_in_business_days` (1), `default_period` (`previous`), `default_owner_sub/name`, `disposition_policy` (`carry_over`), `disposition_validity_periods`, `requires_validation`, `active`, `updated_at`, `updated_by` | | `occurrence_service.py` |
| `control_occurrences` | `id` PK, `control_id`, `period_key`, `period_start`, `period_end`, `due_at`, `owner_sub`, `owner_name`, `status` (`planned`), `control_version`, `current_run_id`, `ko_total`, `ko_unjudged`, `waived_reason`, `closed_at/by`, `validated_at/by`, `created_at` | `UNIQUE(control_id, period_key)`, `ix_occ_owner`, `ix_occ_due` | `occurrence_service.py`, `core/scope.py` |
| `control_planning_templates` | `id` PK, `control_id`, `name`, `owner_sub/name`, `trigger`, `offset_start_days`, `offset_end_days`, `sort_order` | `ix_tmpl_control` | `occurrence_service.py` |
| `occurrence_steps` | `id` PK, `occurrence_id` FK `control_occurrences` ON DELETE CASCADE, `name`, `owner_sub/name`, `start_date`, `end_date`, `status`, `sort_order` | `ix_occ_steps_occ`, `ix_occ_steps_owner` | `occurrence_service.py` |

#### 6.2.2 Authentication and chat tables

| Table | Origin | Key columns | Constraints and indexes |
|---|---|---|---|
| `auth_sessions` | Both (`app/models/auth_session.py`) | `id` PK, `session_id_hash` UNIQUE (HMAC-SHA256), `user_sub`, `user_email`, `user_json`, `encrypted_token_set`, `token_key_version`, `created_at`, `last_activity_at`, `idle_expires_at`, `absolute_expires_at`, `locked_at`, `revoked_at`, `revocation_reason`, `version` (optimistic lock) | `ix_auth_sessions_active (session_id_hash, revoked_at)` |
| `encrypted_drafts` | Both (`app/models/encrypted_draft.py`) | `id` PK, `owner_sub`, `draft_type`, `label`, `schema_version`, `nonce` BLOB, `ciphertext` BLOB, `key_version`, `created_at`, `updated_at`, `expires_at` | `ix_encrypted_drafts_owner_updated`; no UNIQUE on `(owner_sub, draft_type)`; duplicates are removed in code at startup |
| `chat_conversations` | Both (`app/models/chat_conversation.py`) | `id` PK, `owner_id`, `mode` (`execution`/`assistant`), `run_id`, `control_id`, `title`, `model`, `assistant_version`, `source_run_id`, `source_artifact_rel`, `source_sha256`, `can_send_reason`, `created_at`, `updated_at` | CHECK `mode IN ('execution','assistant')` and `mode='assistant' OR run_id IS NOT NULL`; 5 indexes (owner, run, owner+updated, owner+run+updated, owner+mode+updated) |
| `chat_messages` | ORM only | `id` PK, `conversation_id` FK `chat_conversations` ON DELETE CASCADE, `sequence`, `role` (`user/assistant`), `content`, `model`, `request_id`, `artifacts_json`, `audit_details_json`, `created_at` | UNIQUE `uq_chat_msg_conv_seq (conversation_id, sequence)`, `ix_chat_msg_conv_request_id` |
| `assistant_operations` | Raw (v17) | `id` PK, `owner_id`, `conversation_id`, `control_id`, `control_version`, `definition_sha`, `revision` (>=1), `state` (`draft/prepared/submitted/expired`), `sources_json`, `snapshots_json`, `control_date`, `preparation_json`, `preparation_fingerprint`, `capabilities_json`, `warnings_json`, `estimation_json`, `expires_at`, `idempotency_key`, `request_fingerprint`, `run_id` UNIQUE, timestamps, `submission_error` | State-dependent CHECKs; UNIQUE partial `(owner_id, idempotency_key)`; 2 more indexes |
| `assistant_chat_acknowledgements` | Raw (v18) | PK `(owner_id, conversation_id)`, `notice_version`, `acknowledged_at` | |
| `assistant_chat_turns` | Raw (v18, v19) | PK `(owner_id, request_id)`, `conversation_id`, `request_sha`, `question`, `model`, `state` (`pending/completed/ambiguous`), `response_json`, `actions_json`, `usage_json`, `diagnostic_json`, `sequence`, timestamps | UNIQUE partial `(owner_id, conversation_id) WHERE state='pending'` (one pending turn per conversation) |

#### 6.2.3 Categorization review (CC&C / DATR) tables (Raw)

| Table | Key columns | Constraints |
|---|---|---|
| `categorization_evaluations` | PK `(run_id, row_uid)`, `initial_macro/submacro`, `publication_json`, `business_macro/submacro`, `status` (`new/accepted/rejected/to_follow`), `reason`, `comment_code`, `version` (>=1), `author`, `created_at`, `updated_at`; later: `datr_macro`, `datr_submacro`, `datr_reason`, `datr_comment_code`, `datr_author`, `datr_updated_at`, `ticket_link`, `final_macro`, `final_submacro`, `final_comment`, `validated_by`, `validated_at` | FK `run_id` -> `executions` ON DELETE RESTRICT |
| `categorization_evaluation_revisions` | PK `(run_id, row_uid, version)`, `state_json`, `author`, `created_at` | FKs to `executions` and to `categorization_evaluations(run_id,row_uid)`, both RESTRICT; append-only |
| `user_profiles` | `id` PK, `email`, `profile` (`ccc/datr`), `granted_by`, `granted_at` | `UNIQUE(email, profile)` |
| `categorization_workflow` | PK `(run_id, row_uid)`, `workflow_state` (`a_traiter/proposee_ccc/validee`), `decision` (`ccc/app`), `decided_by`, `decided_by_name`, `decided_at`, `author_name`, `updated_at` | FK `run_id` -> `executions` RESTRICT |
| `categorization_workflow_events` | `id` PK, `run_id`, `row_uid`, `kind`, `actor`, `actor_name`, `actor_profile`, `detail_json`, `created_at` | `ix_workflow_events_row`; no FK |
| `categorization_analyses` | `run_id` PK FK `executions` RESTRICT, `status` (`ouverte/cloturee`), `closed_by`, `closed_by_name`, `closed_at`, `reopened_by`, `reopened_by_name`, `reopened_at`, `reopen_reason` | |
| `categorization_bulk_jobs` | `job_id` PK, `run_id` FK RESTRICT, `action` (`ccc/decision`), `status` (`queued/running/succeeded/failed`), `total`, `processed`, `error_code`, `error_detail_json`, `started_at`, `ended_at`, `author`, `created_at`, `updated_at` | `ix_categorization_bulk_jobs_run` |
| `categorization_export_jobs` | `job_id` PK, `run_id` FK RESTRICT, `status`, `total`, `processed`, `error_code`, `started_at`, `ended_at`, `author`, timestamps | `ix_categorization_export_jobs_run` |

> Caution (derived from the code, not executed): these `ON DELETE RESTRICT` foreign keys combined with `PRAGMA foreign_keys=ON` mean that `repository.delete_execution`, which only deletes `executions` and `execution_steps`, would hit a foreign-key violation for a run that has evaluations, workflow rows, analyses or jobs. `DELETE /api/executions/{run_id}` has no handling for this case.

#### 6.2.4 ORM-only tables for the loader (`create_all`)

| Table | Model | Columns |
|---|---|---|
| `workbook_files` | `app/models/workbook.py` | `id` PK, `filename`, `size_bytes`, `content` BLOB, `sheet_names` JSON, `uploaded_at` |
| `database_files` | `app/models/database.py` | `id` PK, `filename`, `size_bytes`, `content` BLOB, `table_names` JSON, `uploaded_at` |
| `dataset_descriptors` | `app/models/dataset_descriptor.py` | `id` PK, `name` UNIQUE (indexed), `source` (`excel`/`db`), `filename_pattern`, `sheet_name`, `cell_range`, `sql`, `cols` JSON, `mapping` JSON, `created_at`, `updated_at` |
| `generated_sql_queries` | `app/models/generated_sql.py` | `id` PK, `sql_ref` (indexed), `control_id` (indexed), `sql_query`, `business_spec`, `generated_by`, `is_stub`, `generated_at` |

`app/models/requests.py` and `responses.py` are legacy Pydantic DTOs without persistence.

### 6.3 Activity log DB (`activity_logs.db`)

Table `logs`: `id` PK AUTOINCREMENT, `email`, `full_name`, `action`, `action_start_time`, `action_end_time`, `version`, `description` (JSON string); indexes `idx_logs_email`, `idx_logs_action`, `idx_logs_start_time` (`app/infrastructure/activity_logger.py`). Personal fields are base64-encoded when read (`get_logs`).

### 6.4 ML registry (`registry.sqlite3`, optional)

Created by `Registry.__init__` (`app/services/categorization_ml_registry.py`): `ml_datasets`, `ml_jobs` (UNIQUE partial index `ml_one_running` so only one job runs at a time), `ml_models`, `ml_deployment` (singleton row, seeded with mode `off`), `ml_deployment_history`, `ml_campaigns`, `ml_campaign_temporal_contexts`, `ml_observations`. Files live under `<root>/datasets/<id>/snapshot.json` and `<root>/models/<id>/{model.json,report.json,manifest.json}`.

### 6.5 Entity-relationship diagram

Real foreign keys are drawn as links; logical references (no constraint) are listed after the diagram.

```mermaid
erDiagram
    executions ||--o{ sends : "FK run_id"
    control_occurrences ||--o{ executions : "FK occurrence_id"
    control_occurrences ||--o{ occurrence_steps : "FK CASCADE"
    executions ||--o{ categorization_evaluations : "FK RESTRICT"
    executions ||--o{ categorization_evaluation_revisions : "FK RESTRICT"
    categorization_evaluations ||--o{ categorization_evaluation_revisions : "FK run_id,row_uid"
    executions ||--o{ categorization_workflow : "FK RESTRICT"
    executions ||--o| categorization_analyses : "FK RESTRICT"
    executions ||--o{ categorization_bulk_jobs : "FK RESTRICT"
    executions ||--o{ categorization_export_jobs : "FK RESTRICT"
    chat_conversations ||--o{ chat_messages : "FK CASCADE"
    ml_datasets ||--o{ ml_jobs : "FK dataset_id"
    ml_jobs ||--o| ml_models : "FK job_id"
    ml_datasets ||--o{ ml_models : "FK dataset_id"
    ml_campaigns ||--o| ml_campaign_temporal_contexts : "FK"
    ml_campaigns ||--o| ml_observations : "FK"
```

Logical references with no constraint: `execution_steps.run_id`, `llm_calls.run_id`, `history_events.run_id/parent_run_id`, `executions.parent_run_id`, `dispositions.run_id_at_disposition`, `categorization_workflow_events.run_id`, `assistant_operations.run_id` (UNIQUE) and `*.conversation_id`, `assistant_chat_turns.conversation_id`, `chat_conversations.run_id/source_run_id`, `control_occurrences.current_run_id`, and every `control_id` column (it designates a folder in `data/controls/`; there is **no `controls`, `users` or `templates` table**).

Standalone tables: `schema_migrations`, `auth_sessions`, `encrypted_drafts`, `workbook_files`, `database_files`, `dataset_descriptors`, `generated_sql_queries`, `closing_milestones`, `user_profiles`, `logs`.

### 6.6 Migration strategy

**Mechanism** (`app/core/migrations/runner.py`, `app/core/database.py`):

- `MIGRATIONS` is an append-only list of `(version, description, sql)`. The header says: never edit or delete a migration, increment strictly.
- `schema_migrations(version, description, applied_at)` tracks what ran. `run_migrations(path)` applies each missing version in order, one transaction per migration (the SQL is split on `;`; `executescript` is avoided because of its implicit COMMIT).
- `initialize_raw_db(path)` runs it once per process and path; it is called at startup and defensively before raw reads and writes.
- `ALTER TABLE ... ADD COLUMN` migrations are guarded by `PRAGMA table_info` (idempotent). When the column already exists the version is **not** recorded, so it is re-checked on every start.
- Migration v16 uses a dedicated path that rebuilds `chat_conversations` (copy, drop, rename) with `foreign_keys` disabled so that `chat_messages` is not cascade-deleted.
- A second, ORM-side mechanism, `_migrate_orm_tables` in `database.py`, adds missing columns to ORM tables (`chat_messages.artifacts_json`, `chat_messages.audit_details_json`, five `chat_conversations` columns, `encrypted_drafts.label`) and de-duplicates `encrypted_drafts`.
- **Alembic**: listed in `requirements.txt` but **Not found in the code** (only a comment in `app/models/__init__.py` mentions it). No `alembic.ini` or revision folder exists.

**Complete ordered list (50 migrations)**:

| v | Description | Effect |
|---|---|---|
| 1 | initial schema | `executions`, `sends`, `dispositions`, `llm_calls` and indexes |
| 2-7 | audit columns | `executions.mlflow_trace_id`, `control_date`, `ingested_paths_json`, `transformed_path`, `processed_path`, `rules_snapshot_json` |
| 8 | server session and drafts | `auth_sessions`, `encrypted_drafts` |
| 9-14 | rerun provenance | `parent_run_id`, `rerun_key`, `rerun_owner`, `rerun_request_fingerprint`, `rerun_fingerprint`, `submission_error` |
| 15 | atomic rerun reservation | UNIQUE partial index `idx_execution_rerun_key` |
| 16 | conversation modes | rebuilds `chat_conversations` (special path) |
| 17 | assistant operations | `assistant_operations` |
| 18 | assistant chat | `assistant_chat_acknowledgements`, `assistant_chat_turns` |
| 19 | chat turn diagnostics | `diagnostic_json`, `sequence` |
| 20 | launcher | `executions.launched_by` |
| 21 | history | `history_events` |
| 22 | planning | `planning_step_state` |
| 23-24 | launcher name and index | `launched_by_name`, `ix_executions_launched_by` |
| 25 | closing | `closing_milestones` |
| 26 | scheduling | `control_schedules`, `control_occurrences` |
| 27 | occurrence link and disposition validity | `executions.occurrence_id`, `dispositions.valid_from_period/valid_until_period` |
| 28 | planning templates and steps | `occurrence_steps`, `control_planning_templates` |
| 29 | ensure history | repeats v21 (`IF NOT EXISTS`) |
| 30-31 | campaign summary | `transform_metrics_json`, `node_durations_json` |
| 32 | evaluations | `categorization_evaluations`, `categorization_evaluation_revisions` |
| 33 | progress | `execution_steps` |
| 34 | workflow | `user_profiles`, `categorization_workflow`, `categorization_workflow_events`, `categorization_analyses` |
| 35-46 | DATR and final columns | `datr_*`, `ticket_link`, `final_*`, `validated_by`, `validated_at` on `categorization_evaluations` |
| 47 | data fix | migrates rejected/accepted evaluation statuses (UPDATE only) |
| 48 | bulk jobs | `categorization_bulk_jobs` |
| 49 | export jobs | `categorization_export_jobs` |
| 50 | decision reason category | `dispositions.reason_category` (incorrect data, obsolete rule, authorised exception; NULL on earlier decisions) |

The inspected `data/db/hermes.db` had versions 1-47 applied; v48 to v50 exist in code and are applied on the next start.

### 6.7 Non-relational persistence

| Location | Content | Source |
|---|---|---|
| `data/controls/<control_id>/vNNN.json` + `CHAMPION` | Versioned control definitions. `save_version` validates with `ControlParams`, writes atomically, never reuses a number; `promote` rewrites `CHAMPION`; the champion cannot be deleted | `app/core/control_store.py` |
| `data/controls/manual_entries_categorization/` | Side files: `categorization_rules.json`, `categorization_knowledge.json`, `accounting_event_glossary.json`, two `.md` documents | transform and arbitration code |
| `data/inputs/` | Uploaded sources (`.xlsx .xlsm .csv .dset`; `.xlsb` is converted to csv). Chunk staging in `data/inputs/.chunks/<upload_id>` | `app/api/inputs.py` |
| `data/evidence/<control_id>/` | Attachments (`.xlsx .xlsm .csv .pdf`, 25 MB) | `app/api/evidence.py` |
| `data/templates/<template_id>/vNNN.<ext>` + `CHAMPION` | Report templates (`.html`, `.docx`) | `step4_action/postprocess/templates.py` |
| `data/admins.json` | Allow-list of admin e-mails (key `admins`); contents not reproduced | `app/services/auth/security.py` |
| `data/db/` | `hermes.db` (+ WAL files), `app.log`, `assistant_private/<operation_id>/...` snapshots | |
| `untracked/runs/<control_id>/<run_id>/` | Per-run parquet files (`*_data_ingestion_*`, `*_data_transformation_*`, `*_processed_*`), `run.log`, `audit/<generation_id>/` published audit parquet shards and manifest, `.audit-staging/`, `control-trace/` | `utils_io.py`, `audit_publication.py`, `control_trace.py` |
| `untracked/execution_captures/...` | Frozen inputs and manifest for categorization runs | `execution_manifest.py` |
| `untracked/fake_db/<control_id>/<run_id>.json` | Simulated send receipts | `step4_action/write_data/sinks.py` |
| `untracked/mlflow/` | MLflow SQLite store and artifacts | `config.py` |
| `tmp_exports/` | SUN export workbook (legacy exporter) | `infrastructure/sun_exporter.py` |
| LLM cache | One JSON per key, root supplied by the caller | `app/core/llm_cache.py` |

Neither `untracked/` nor `tmp_exports/` existed in the inspected checkout; their layout comes from the code.

### 6.8 Seed data and fixtures

- No application seed rows, except the single `ml_deployment` row in the ML registry.
- `scripts/migrate_occurrences.py` accepts a CSV of schedules (default `data/schedules_seed.csv`), which is **not present** in the repository.
- Demo workbooks (`demo_*.xlsx`, `uc1_...` to `uc7_...`, `ctrl_12_*`) are in `data/inputs/`.
- Tests use an in-memory SQLite engine (`StaticPool`) and temporary directories; no `.sql`/`.db`/`.parquet` fixture files.

---

## 7. Business logic and services

### 7.1 The control pipeline (`app/main_pipeline_control/`)

**LangGraph graph** (`graph/builder.py`): nodes `data_ingestion`, `data_transformation`, `process_control`, `action`, linked `START -> ... -> END`; no conditional edges. Nodes have the normative signature `node_xxx(state: ControlState, config: RunnableConfig) -> dict` (`from __future__ import annotations` is forbidden in `graph/`). `ControlState` (`graph/state.py`, `TypedDict`) carries only file paths between nodes, never DataFrames.

| Node | Behavior |
|---|---|
| `data_ingestion` | Reads each declared source (`xlsx`, `xlsb`/`csv`, `dset`; `bdd` is a stub that always raises `SourceUnavailableError`), optionally re-resolves the range with the LLM (`mode == each_run`), writes one parquet per source, computes sha256, expands multi-sheet sources (`multisheet.py`) |
| `data_transformation` | Applies the engine: `python` (registered function), `sql` (DuckDB `:memory:` with `enable_external_access=false`), or `none`; raises `EmptyResultError` on 0 rows and `GrainNotRespectedError` if `_source_*` columns are lost |
| `process_control` | `apply_control` evaluates rules (first matching rule wins) and adds `control_status`, `control_rule`, `control_detail`, `identity_key`; attaches active dispositions read from SQLite; counts statuses and new KO |
| `action` | Always writes the Excel report; control-specific outputs (`section_setting` business workbook, categorization perimeter outputs, OD CSV set); optional PDF/DOCX report; optional **simulated** send (`FakeResultSink`) |

`execute_control(agent, state, params, *, transform_root=None, mode="cli", on_node_completed=None)` (`graph/execute.py`) is the single execution entry point: it sets up MLflow, streams the graph with `stream_mode="updates"`, logs outcome metrics and re-raises on failure.

**`ControlParams`** (`models/control_params.py`, all models frozen with `extra="forbid"`): `control_id` (`^[a-z0-9][a-z0-9_-]{0,63}$`), `label`, `description`, `owner`, `periodicity` (`monthly|quarterly|semi-annual|annual`), `risk_level` (`bas|moyen|élevé|critique`), `planning`, and four blocks:

| Block | Content |
|---|---|
| `data_ingestion.sources` | map of identifier to `SourceParams`: `mode` (`xlsx|xlsb|csv|dset|bdd`), `sheet`, `cell_range`, `header`, `separator`, `encoding`, `decimal_separator`, `instruction`, `resolution` (`frozen|each_run`, anchor, end rule, header signature, expected row count, tolerance 0.20), `connection_ref`, `sql_ref`, `required` |
| `data_transformation` | `engine` (`python|sql|none`), `transform_ref`, `sql_ref`, `params` (python requires `transform_ref`; sql requires `sql_ref` and forbids `params`) |
| `process_control` | `identity_columns`, `default_status`, `rules` (`name`, `status`, `enabled`, exactly one of `any_of|all_of|none_of` of `Condition{column, op, value, other_column}`) with 18 operators (`eq, ne, lt, le, gt, ge, between, between_exclusive, in, not_in, is_null, not_null, contains, starts_with, matches, col_eq, col_lt, col_gt`); regexes capped at 200 characters |
| `action` | `action`, `create_report`, `format` (`pdf|docx`), `template_id`, `send`, `send_target` |

The version is **not** in the JSON; it comes from the file name `vNNN.json`.

**Registered transforms** (`transform/registry.py`, decorator `@register(name, *, version, grain)`):

| Reference | File |
|---|---|
| `section_setting.build_analysis@v1` | `transform/section_setting.py` |
| `revenue.normalize@v1`, `passthrough.copy@v1` | `transform/revenue.py` |
| `od_data_generation.build@v1` | `transform/od_data_generation.py` |
| `manual_entries_categorization.apply_rules@v1` | `transform/manual_entries_categorization.py` |

SQL registry (`transform/sql_registry.py`, `sql/<name>/vNNN.sql` + `CHAMPION`): `budget.check`, `revenue.reconcile`, `sales.check`, `sections.reconcile`, `stock.check` (all `v001`). A query must be a single `SELECT` or `WITH`.

`manual_entries_categorization.apply_rules` priority: rules (pass 1), macro-only rules (pass 2), Q-1 history reuse, optional ML suggestions, then the AI arbitration fallback. `categorization_source` is one of `RULE`, `Q1`, `AI_FALLBACK`, `AI_UNRESOLVED`.

**Chosen steps (ticket NXHMD75-3185, 2026-12-23).** `apply_rules(..., steps=None)` keeps the behaviour above. With a selection (`transform/categorization_steps.py`: `ORDER = rules_pass1, rules_pass2, q1, ml, ai, preexisting`, `parse`, `StepSelection`; pass 1 cannot be unchecked, an unknown step is refused):

- an unchecked step does not run (pass 2 not evaluated, Q-1 without eligible row, ML not loaded, AI off; `preexisting` unchecked leaves the rows at `Missing` instead of falling back on the category of the file);
- each step removes its rows from the next one. Pass 2 is the only exception (`transform/categorization_priority.py`, `Pass2Proposals`): its macros are held apart as proposals, Q-1 / ML / AI see those rows as `Missing` and replace the proposal when they answer; what is left is written after the AI stage. Output columns `pass2_macro`, `pass2_replaced_by`; the `rules_pass2` stage details carry `proposed`, `kept`, `replaced{step: n}`;
- `campaign_summary.step_selection` (the six steps) and `campaign_summary.filters` (see the filter report below) are written only with a selection, so a run without one keeps its historical summary.

The ML batch helpers moved unchanged to `transform/categorization_ml_batches.py` so that the engine file does not grow.

**OD enrichment additions (same ticket).** `od_data_generation.build` now also writes:

- `Validator_Name`, looked up like `Operator_Name` by identifier (`transform/od_person_names.py`), and the origins of a missing operator or validator name (`od_anomaly_origins`); every origin carries `actor` = `business` (a file to fix), `pipeline` (a gap in our processing) or `review` (a finding, nothing to fix in a file);
- `transform_metrics.coherence_checks`: one entry `{key, columns, status, n_rows}` per declared check (`transform/od_coherence_checks.py`, `CHECKS`). A check is `ko` (blocking) when the missing data can change the perimeter or the category (PCI classification, typology, department, BU3_BU5, section not T, entry type, PCI exclusion missing), `pending` (to review) otherwise (typology known but not STANDARD, operator name, validator name, four eyes, application description). A check is declared by its rules and by nothing else: what it counts is what the judge finds with them, evaluated by the judge's own `step3_process_control.rules.rule_predicate` (exact comparisons, no trimming, no case folding), so the announced count cannot drift from the judged status. A rule has one composition mode, so the four-eyes check (a human operator, and no validator or the operator as validator) is three `all_of` rules named `four_eyes_*`; the others are one rule named after the check. The status of a row is still decided by the rules of the control definition (versioned data): `recommended_rules()` returns the fourteen rules that apply this list, blocking ones first, to save as a new version of `od_data_generation` in each environment;
- `transform_metrics.filter_report`: `{start, filters: [{key, removed, remaining}], final}` (`transform/filter_report.py`). Filters in order `empty_rows`, `entity` (when entities are selected), `section_nt`, `entry_type_auto`, `pci_excluded`, `account_typology`, `normative_code`; an entry is counted once, at the first filter that removes it, so `start - sum(removed) = final`. The categorization adds `not_fdi` and `blank_key` in `campaign_summary.filters`.

Measured on synthetic data (2026-12-23, 2 cores, no ML/AI call): engine at 60 000 rows 5.8 s / 348 MB on develop, 5.6 s / 348 MB with `steps=None`, 3.9 s with pass 1 alone, 5.8 s / 355 MB with pass 1 + pass 2 + Q-1 + preexisting; on 300 000 enriched rows the twelve coherence checks cost 0.3 s, the validator name 0.15 s, the filter report 5 ms (it reuses the masks the perimeter filter already computes). Not timed on a real run.

### 7.2 Execution orchestration (`orchestrator/runner.py`: `ExecutionRunner`)

- **Pool**: `ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="hermes-run")`; **threads, not processes**; `MAX_WORKERS` default 4. One runner per process (`AppContext.from_config`).
- **`submit(...)`**: reads the control, prepares params, checks and confines sources under `data/inputs`, validates statically, verifies expected digests (reruns), captures inputs for categorization, then inserts the `executions` row with status `queued` **before** `pool.submit`. A pool rejection raises `PoolSubmissionError` (HTTP 503 `POOL_SUBMISSION_FAILED`).
- **Status transitions** (`app/core/repository.py`): `queued -> running -> succeeded | failed`; `mark_submission_failed` goes straight to `failed`; `sweep_interrupted` (startup) moves `queued`/`running` to `failed`. A fused run also goes `running -> halted -> queued` (below).
- **Gate of a fused run** (`orchestrator/fused_gate.py`, 2026-12-23): a fused run (`manual_entries_categorization` with an `enrichment` block, `orchestrator/fused_run.py`) **always** stops at `halted` after its enrichment. `transform_metrics.fusion.gate = {reason, ko, escalated, available}`: `reason` is `ko` when the enrichment has rows judged KO or an escalated check, `choice` otherwise (the stop only asks for the categorization steps); `escalated` lists the `pending` coherence checks that have rows and whose column is read by an inline categorization rule of the run (they block this run; with a mapping file nothing is escalated); `available` says which steps can be chosen (Q-1 only when its optional source was frozen at launch, ML when a model decides on this server, AI unless switched off). `ExecutionRunner.resume(run_id, author_id, launched_by, steps)` validates the selection against the gate, then `repository.reserve_continue` writes in one transaction `fusion.steps = {selection, by, by_name, at}` and, only when there were KO or escalated checks, `fusion.accepted`; history events `categorization_steps_chosen` and `enrichment_gaps_accepted`. The selection is injected in `data_transformation.params["steps"]` at the deferred capture (frozen in the manifest), and the optional Q-1 source is not handed to the categorization when Q-1 is unchecked. A refused resume leaves the run halted and says why (422/409 above).
- **Run body**: per-run log file, `ProgressReporter` (4 steps), optional audit runtime, graph execution, audit publication, `mark_succeeded`, history event, simulated send (a send failure does not change `succeeded`). Any `BaseException` is recorded as `"{ExceptionType}: {msg}"` plus the failing node.
- `enqueue_reserved` is the entry used by the assistant; `wait(run_id, timeout)` serves tests and the CLI.
- Audit capacity is limited by a non-blocking counter that raises `AuditCapacityError` (`audit.capacity_exhausted`).

### 7.3 Domain (`app/domain/`)

| Module | Purpose |
|---|---|
| `scheduling/periods.py` | `Frequency` enum, `Period` (`for_date`, `parse`, `next`, `previous`), `add_business_days`, `due_date` |
| `scheduling/schedules.py` | Pydantic `Schedule*`, `OccurrenceRead`, `WaiveRequest`; enums `DispositionPolicy` (`carry_over|per_period|expire_after`), `DefaultPeriod`, `OccurrenceStatus` (`planned, open, in_progress, to_judge, done, validated, blocked, late, waived`) |
| `audit_contracts.py` | Pydantic contracts of audit records (execution, source line, evaluation, rule/history/AI/ML evaluation, result, lineage) |
| `audit_identity.py` | Business-key and occurrence identity (`occurrence_uid`) |
| `audit_queries.py` | Read-side error types and `LineSearch` |
| `audit_rule_misses.py` | Compact storage of non-applicable rule evaluations |
| `categorization_evaluations.py` | Merge rules for CC&C / DATR evaluation fields |
| `categorization_ml.py` | Offline hierarchical decision-tree trainer and data-only JSON runtime (never call from an async endpoint) |
| `categorization_ml_data.py` | Bounded import of attested examples, leakage checks |
| `categorization_ml_evaluation.py` | `compare_variants`, `categorical_drift` |
| `categorization_ml_lgbm.py` | LightGBM trainer/runtime; artifact is a JSON envelope, never pickle |

### 7.4 Services (`app/services/`)

**Audit family** (Parquet/Arrow/DuckDB evidence store, **disabled by default**; pilot allow-list `manual_entries_categorization@v001`, qualified list adds `@v004`):

| Module | Purpose |
|---|---|
| `audit_settings.py` | Flags and limits: `HERMES_AUDIT_ENABLED` (exactly `true`/`false`), `HERMES_AUDIT_RESOURCE_LIMITS` (JSON), `HERMES_AUDIT_CHAT_POLICY` |
| `audit_arrow.py`, `audit_store.py` | Arrow schemas for 9 tables (`execution`, `ligne_donnee`, `evaluation`, `evaluation_regle`, `evaluation_historique`, `evaluation_ia`, `evaluation_ml`, `resultat`, `lignage`) and bounded private parquet staging |
| `audit_runtime.py`, `audit_ingestion.py` | Run-local side channel binding read observations to Arrow batches |
| `audit_publication.py` | `publish_audit(...)`: hashing and DuckDB validation, atomic publication; the reference is stored in `executions.transform_metrics_json` |
| `audit_reconciliation.py` | Startup-only verification and retention pass |
| `audit_availability.py` | `audit_available(execution)` |
| `audit_queries.py` | Consultations: `bilan_execution`, `trouver_ligne`, `parcours_ligne`, `dossier_categorisation`, `lignes_par_regle`, `decisions_ia`, `comparer_executions` (DuckDB with explicit budgets) |
| `audit_chat_queries.py` | Closed deterministic tools for the audit chat |
| `row_audit_detail.py` | Anomaly dossier |
| `control_trace.py` | `ControlTraceWriter`: bounded judge evidence linking processed rows to audit occurrences |
| `execution_manifest.py` | Input capture and frozen effective rules for categorization runs (`rules_source` `mapping|inline`) |

**Categorization review family**: `categorization_evaluations.py`, `categorization_evaluation_source.py`, `categorization_evaluation_processed_rows.py`, `categorization_evaluation_taxonomy.py`, `categorization_evaluation_operators.py`, `categorization_evaluation_excel.py` (re-importable exchange workbooks), `categorization_evaluation_full_export.py` (background export, 2000-row chunks, 2 h TTL), `categorization_bulk_by_filter.py` (bulk edits, 100-row chunks), `categorization_workflow.py` (profiles `ccc`/`datr`, states `a_traiter`/`proposee_ccc`/`validee`, close and reopen).

Source of these routes (`categorization_evaluation_source.select_mode`): the audit publication when the run has one, otherwise the run outputs, that is a complete `control-trace/` whose manifest declares `categorization_link: verified`. Without audit the link (`categorization-output-link.json`) is written during the run at **every version** of `manual_entries_categorization`: the audit allow-list guards the audit only, and each mapping import or rule save creates a version. A run without either source answers 409 `audit_unavailable`; the link is written while the run executes, so such a run has to be launched again.

**ML family**: `categorization_ml_bundle.py` (frozen JSON bundle, optional pinned SHA-256), `categorization_ml_registry.py` (local SQLite catalogue plus the training worker), `categorization_ml_sources.py` (campaign inputs).

**Other services**:

| Module | Purpose |
|---|---|
| `history_store.py` | Append-only business history; `append_event` uses `ON CONFLICT ... DO NOTHING` |
| `occurrence_service.py` | `OccurrenceService`: schedules, occurrence generation (`ensure_occurrences`), `mark_late`, `close`, `validate`, `waive`, planning templates and steps |
| `mapping_correction.py` | In-memory correction of categorization mappings |
| `draft_crypto_service.py` | AES-GCM encryption of draft envelopes with key versioning |
| `readers/` | `excel_reader`, `pdf_reader` (pdfplumber), `sqlite_reader` (single SELECT/WITH, limits) |
| `legacy/mock_sources.py` | Seeded demo data behind `/api/workbook`, `/api/database`, etc. |
| `stores/` | Persistence of ORM entities (`workbook_store`, `database_store`, `dataset_descriptors`, `sql_query_store`, `chat_history_store`) and raw-SQL stores (`assistant_operation_store`, `assistant_turn_store`) |

Compatibility shims: `services/sqlite_reader.py`, `services/rule_suggestion_service.py` and `services/sql_gen_service.py` re-export the modules in `services/readers/` and `services/ai/`.

**AI services** (`app/services/ai/`):

| Module | Purpose |
|---|---|
| `assistant_service.py`, `assistant_chat.py`, `assistant_tools.py`, `assistant_provider.py`, `assistant_native_adapter.py`, `assistant_oauth_cache.py`, `assistant_usage.py`, `assistant_settings.py` | Guided assistant: deterministic preparation, confirmed submission, durable chat turns, closed tool protocol, GenAI `/texts` transport. Off by default (`HERMES_ASSISTANT_*`) |
| `chat_service.py`, `chat_tool_service.py`, `chat_source_resolver.py`, `chat_artifact_service.py` | Contextual chatbot over the `section_setting` parquet; simulated tool-call loop (max 4 iterations); DOCX/PDF/PPTX artifact generation |
| `audit_chat_service.py` | Read-only audit chat with closed `AuditChatQueries` tools and quotas |
| `categorization_arbitration_service.py` | LLM arbitration of categorizations in batches (default 30), recursive batch splitting on failure, optional concurrency (`CATEGORIZATION_AI_CONCURRENCY`, 1-16) |
| `categorization_ml_context.py` | Campaign-local ML suggestions (never decisions) |
| `sql_gen_service.py` | SQLite SELECT generation; commented stub when the LLM is disabled |
| `rule_suggestion_service.py` | Rule suggestions with the `suggest_rules` prompt (model `claude-sonnet-4-6`) |
| `mapping_assistance.py` | Explains compiler diagnostics (max 5 per call, 30 s budget, concurrency 2) |

### 7.5 Core building blocks (`app/core/`)

| Module | Purpose |
|---|---|
| `control_store.py` | Versioned control JSON with `CHAMPION` marker |
| `repository.py` | Raw SQL for executions, sends, dispositions, planning-step state |
| `budget.py` | `check_before_spending` (raises before the call), `record_call`; defaults 1.0 EUR per run and 5.0 EUR per day. Used only by `step1_data_ingestion/resolution.py` |
| `llm_cache.py` | One JSON per key; the raw response is written **before** parsing |
| `prompts.py` | `load_prompts(family, version=None)`; reads the `CHAMPION` marker when no version is given; `str.format` rendering; SHA-256 feeds the cache key |
| `langchain_MyCompany.py` | GenAI gateway chat model and embeddings (see section 10) |
| `tracking.py`, `cost_tracking.py` | MLflow facade (no MLflow import at module import; no-op run when disabled) and price table |
| `progress.py` | `ProgressReporter` persisting `execution_steps` (min interval 2 s; stall threshold `HERMES_STALL_AFTER_S`, default 900) |
| `scope.py` | `get_scope`, `ensure_in_scope` |
| `error_reformulator.py`, `issue_explainer.py`, `issue_templates.py`, `data_issues.py` | Plain-language error reformulation (model `claude-sonnet-4-6`, 8 s timeout, fallback to the raw message); OD failure explanations with deterministic French templates as fallback (`HERMES_ISSUE_LLM_ENABLED=false` disables the LLM) |
| `utils_io.py`, `utils_hash.py` | Identifier validation, `confine`, atomic writes, hashing |
| `errors.py` | `HermesError`, `NotFoundError`, `ConflictError`, `PipelineError`, `ValidationError` |

Prompt families (`app/prompts/`, CHAMPION read from marker files): `categorize_arbitration` (v001-v006, champion v004), `categorize_submacro_completion` (v001-v004, champion v003), `error_reformulation` (v001), `issue_explanation` (v001), `suggest_rules` (v001), `mapping_assistance` (unversioned `system.txt`), plus `resolve_range` (v001) in `step1_data_ingestion/prompts/`.

### 7.6 Background jobs and scheduled tasks

| Mechanism | Location | Trigger and purpose |
|---|---|---|
| Execution pool | `orchestrator/runner.py` | `ThreadPoolExecutor` `hermes-run` (4 workers by default): control executions |
| Bulk edit pool | `services/categorization_bulk_by_filter.py` | `ThreadPoolExecutor` `hermes-bulk` (2 workers): CC&C/DATR edits by filter; a job with no heartbeat for 15 min (running) or 30 min (queued) is reported as failed/interrupted |
| Export pool | `services/categorization_evaluation_full_export.py` | `ThreadPoolExecutor` `hermes-export` (2 workers): full Excel export; one active job per author per run; files expire after 2 h |
| LLM batch pool | `services/ai/categorization_arbitration_service.py` | `ThreadPoolExecutor` `hermes-ai-batch` created per call |
| One-thread pools | `core/issue_explainer.py`, `core/error_reformulator.py` | LLM calls with a timeout |
| Heartbeat thread | `services/categorization_ml_registry.py` | Daemon thread during ML training |
| Purge loop | `api/app.py` lifespan | `asyncio` task every 3600 s purging expired sessions and drafts |
| Daily occurrences | `jobs/daily_occurrences.py: run_daily_job` | Run **once at startup** (and via `__main__`); there is **no scheduler**, so it does not repeat unless called externally |
| ML training worker | `scripts/categorization_ml_worker.py` | **Separate process**, not started by the API; requires `CATEGORIZATION_ML_ENABLED=true` and `local` storage; holds an OS file lock `worker.lock` |

`ProcessPoolExecutor`, `BackgroundTasks`, APScheduler, Celery: **Not found in the code**.

### 7.7 Infrastructure helpers

- `infrastructure/activity_decorator.py`: `@log_action(action, ...)` writes an `Ongoing` log entry, then closes it with `Success` or `Failed` (the error is re-raised).
- `infrastructure/activity_logger.py`: `LogAction` enum (21 actions) and `LogService` (see sections 6.3 and 12).
- `infrastructure/rule_engine.py`, `infrastructure/sun_exporter.py`: legacy UC-012 code that imports non-existent modules (section 15).
- `dashboard/status.py`: pure `compute_status(...)`; no importer found.

---

## 8. Authentication, authorization and security

### 8.1 Login flow (OIDC authorization code)

```mermaid
sequenceDiagram
    participant B as Browser (Angular)
    participant A as hermes_back
    participant I as IdP (SSO)
    B->>A: GET /api/login
    A->>I: redirect to authorize (state kept in hermes_starlette_session)
    I->>A: GET /api/openid?code&state
    A->>I: token exchange (client_secret_post)
    A->>A: validate id_token (JWKS, RS256/RS512, audience, issuer)
    A->>A: create server session, encrypt token set
    A->>B: Set-Cookie hermes_session (HttpOnly) + hermes_csrf, redirect to {APP_ORIGINS}/sso
    B->>A: GET /api/me (cookie)
```

- Client: Authlib, registered **only when not in dev mode** (`app/services/auth/oauth_client.py`), `token_endpoint_auth_method=client_secret_post`, scopes from `SCOPES` (default `openid profile email`). **PKCE: Not found in the code.**
- ID token: `AuthService.parse_and_validate_id_token` (`app/services/auth/auth_service.py`) fetches the JWKS with `requests.get(JWKS_URI, timeout=10, verify=True)`, caches keys by `kid`, accepts `RS256` and `RS512`, checks `audience = CLIENT_ID` and `issuer = ISSUER`.
- **Dev mode** (`IS_DEV_MODE=true`): `/api/login` skips OAuth, creates a session for a fake user and redirects to `{APP_ORIGINS}/sso`; `get_current_user` returns a fake admin (`sub` `dev-user-001`). Never enable in production.

### 8.2 Sessions, cookies and tokens

The session is **opaque and server-side** (`app/services/auth/session_service.py`, table `auth_sessions`): the cookie holds a random 32-byte token; the database stores only its HMAC-SHA256 hash keyed with `SESSION_PEPPER`. OIDC tokens are encrypted at rest with AES-GCM (`token_cipher.py`, key `TOKEN_ENCRYPTION_KEY`, versioned). Hermes does not issue JWTs itself.

| Cookie | HttpOnly | Lifetime | Notes |
|---|---|---|---|
| `hermes_session` (`SESSION_COOKIE_NAME`) | yes | `SESSION_ABSOLUTE_TIMEOUT_SECONDS` (28800) | opaque token; `secure = not local`; `samesite` is `lax` locally and `none` otherwise; domain from `SESSION_COOKIE_DOMAIN`, else none locally or a fixed deployment domain otherwise (`app/api/auth.py`) |
| `hermes_csrf` (`CSRF_COOKIE_NAME`) | no (read by the front) | browser session | random `token_urlsafe(32)` |
| `hermes_starlette_session` | managed by Starlette | 600 s | holds the OAuth `state` during login only |

| Timing | Default | Variable |
|---|---|---|
| Idle timeout | 1800 s | `SESSION_IDLE_TIMEOUT_SECONDS` |
| Absolute timeout | 28800 s | `SESSION_ABSOLUTE_TIMEOUT_SECONDS` |
| Touch interval | 30 s | `SESSION_TOUCH_INTERVAL_SECONDS` |

- **Refresh**: `POST /api/session/refresh` rotates the OIDC refresh token under a per-session lock; with no refresh token it only touches the session. Touching also happens implicitly in `get_current_user` (at most once per touch interval). There is no heartbeat endpoint.
- **Lock**: `POST /api/session/lock` revokes the session (used by the front on inactivity).
- **Purge**: expired sessions and drafts are purged at startup and every hour.
- **Drafts**: `POST /api/session/drafts/encrypt` stores one AES-GCM encrypted draft per `(owner, draft_type)`, limited to `DRAFT_MAX_BYTES` and retained `DRAFT_RETENTION_DAYS` days.

### 8.3 Roles and access control

Roles (`app/services/auth/security.py`): `controller`, `manager`, `admin`. `resolve_role` applies, in order:

1. `HERMES_DEV_ROLE` override.
2. Groups read from claim `HERMES_ROLE_CLAIM` (default `groups`), falling back to `MyCompany-PrflFedrIden` or `roles`.
3. Mapping through `HERMES_ROLE_MAP` (default: `GRP_HERMES_MANAGERS` -> manager, `GRP_HERMES_CONTROLEURS` -> controller, `GRP_HERMES_ADMINS` -> admin).
4. Literal role names and the `ROLE_ADMIN` / `ROLE_USER_MANAGER` / `ROLE_USER` values.
5. Priority admin > manager > controller; fallback `HERMES_DEFAULT_ROLE` (`controller`).

The allow-list `data/admins.json` then demotes any admin whose e-mail is not listed to manager; if the file is missing or invalid the role is unchanged.

| Rule | Where |
|---|---|
| Scope: managers and admins see every run; controllers only their own runs and the controls they are responsible for (out of scope returns 404) | `app/core/scope.py` (`get_scope`, `ensure_in_scope`) |
| Role checks are written inline (no `require_roles` helper) | handlers and `OccurrenceService` |
| Manager dashboard, milestone update, occurrence validate and waive: manager or admin | `dashboard.py`, `closing.py`, `occurrence_service.py` |
| Schedule update: admin | `schedules.py` |
| User profiles and ML admin: admin (user profiles also require the e-mail in `data/admins.json`) | `user_profiles.py`, `categorization_ml.py` |
| Business profiles `ccc` / `datr` (table `user_profiles`) gate the categorization review writes | `categorization_evaluations.py`, `categorization_workflow.py` |
| Chat and assistant data are filtered by `owner_id` (`sub`, else lower-cased e-mail) | `owner_identity.py`, stores |

Password hashing (passlib, bcrypt, etc.): **Not found in the code**; there is no local credential storage.

### 8.4 CORS, CSRF, rate limiting, headers, validation

| Control | Implementation |
|---|---|
| CORS | `CORSMiddleware`, origins from `APP_ORIGINS` (comma separated, default `http://localhost:4200`), credentials allowed, all methods and headers |
| Origin check | `OriginValidationMiddleware` on non-safe methods under `/api/` |
| CSRF | Double-submit (cookie `hermes_csrf` vs header `X-CSRF-Token`, `secrets.compare_digest`) enforced on `/api/logout`, `/api/session/*` writes, assistant writes and ML admin writes. **Not enforced** on the other mutating routes (controls, executions, inputs, evaluations, `/api/ai/chat*`, `/api/ai/sql-gen`, workbooks, databases, datasets, `/api/admin/user-profiles`, closing, dispositions, evidence). Those rely on the Origin check and on the session cookie, which is `SameSite=Lax` locally but `SameSite=None` when deployed |
| Rate limiting | **Not found in the code** (LLM spending is capped by a per-run and per-day budget instead) |
| Security headers | **Not found in the code** (only `Cache-Control: no-store` on selected responses) |
| Input validation | Pydantic with `extra="forbid"`; identifier regexes; path confinement (`utils_io.confine`); upload size and type limits; SQL on uploaded databases limited to a single `SELECT`/`WITH` with timeout and row cap; template uploads checked for extension, zip size, DOCTYPE and Jinja AST; Jinja rendering in a sandbox; regex rules capped at 200 characters; DuckDB transforms run with external access disabled |
| API key | `X-API-Key` on `/api/logs*`, disabled when `NXIXB_GP_API_KEY` is empty |
| CSV export | Cells starting with `= + - @` are prefixed with `'` (`logs.py`) |

### 8.5 Secrets and sensitive configuration

- All secrets come from environment variables or `.env` through `Settings` (`app/config.py`); no secret is hard-coded in the code that was read.
- Startup validators (`Settings` model validators) **refuse to start** when: `IS_DEV_MODE` is on with a non-loopback `API_HOST`; `SECRET_KEY` is still `change-me-in-production` outside dev; `SESSION_PEPPER`, `DRAFT_ENCRYPTION_KEY` or `TOKEN_ENCRYPTION_KEY` are empty outside dev; `HERMES_LLM_ENABLED=true` with missing gateway variables; invalid chat model keys or protocols.
- Key rotation: `DRAFT_ENCRYPTION_KEY_VERSION` with `PREVIOUS_DRAFT_ENCRYPTION_KEYS`, and `TOKEN_ENCRYPTION_KEY_VERSION` with `PREVIOUS_TOKEN_ENCRYPTION_KEYS`.
- Logged personal data: activity-log e-mails and names are base64-encoded when read (encoding, not encryption).
- Dependency pins reference CVE fixes (comments in `requirements.txt`).
- TLS verification of gateway calls is inconsistent (section 10 and section 15).

---

## 9. Configuration and environments

### 9.1 Mechanism

`app/config.py` is the **only module meant to read the environment** (`Settings(BaseSettings)` from `pydantic-settings`, `env_file=<root>/.env`, `case_sensitive=False`, `extra="ignore"`). `settings = get_settings()` is a cached singleton. Computed fields derive `cors_origins`, `data_dir_path`, `untracked_dir_path`, `db_path`, `database_url`, MLflow URIs and flags. Module-level shims (`VERSION`, `LLM_MODEL`, `API_HOST`, ...) keep older callers working. `VERSION` and `NAME` come from the installed package metadata (`nxixb-hermes`) and fall back to `0.0.0+local`.

Business thresholds that do not vary by environment live in `app/config_control.py` (pure constants). LLM prices live in `app/config_pricing.py`.

A few modules still read the environment directly (section 9.3). The file `.env.example` could not be read (access restricted by the security policy), so the table below is derived from `app/config.py` and the code.

### 9.2 Variables defined in `app/config.py`

Names are the upper-case form of the field. "Required" means startup fails without a value outside dev mode.

| Variable | Purpose | Required | Default |
|---|---|---|---|
| `APP_NAME` | Application name | no | `HERMES` |
| `APP_ORIGINS` | CORS origins (comma separated) | no | `http://localhost:4200` |
| `IS_DEV_MODE` | Bypass SSO, inject fake admin | no | `false` |
| `SECRET_KEY` | Starlette session middleware key | yes outside dev | `change-me-in-production` (refused) |
| `SESSION_PEPPER` | HMAC key for session ids | yes outside dev | empty |
| `DRAFT_ENCRYPTION_KEY` | Draft encryption key | yes outside dev | empty |
| `DRAFT_ENCRYPTION_KEY_VERSION`, `PREVIOUS_DRAFT_ENCRYPTION_KEYS` | Draft key rotation | no | `v1`, empty |
| `TOKEN_ENCRYPTION_KEY` | OIDC token encryption key | yes outside dev | empty |
| `TOKEN_ENCRYPTION_KEY_VERSION`, `PREVIOUS_TOKEN_ENCRYPTION_KEYS` | Token key rotation | no | `v1`, empty |
| `SESSION_COOKIE_NAME` | Session cookie name | no | `hermes_session` |
| `SESSION_COOKIE_DOMAIN` | Session cookie domain | no | empty |
| `SESSION_IDLE_TIMEOUT_SECONDS` | Idle timeout | no | `1800` |
| `SESSION_TOUCH_INTERVAL_SECONDS` | Touch interval | no | `30` |
| `SESSION_ABSOLUTE_TIMEOUT_SECONDS` | Absolute timeout | no | `28800` |
| `CSRF_COOKIE_NAME` | CSRF cookie name | no | `hermes_csrf` |
| `DRAFT_RETENTION_DAYS` | Draft retention | no | `7` |
| `DRAFT_MAX_BYTES` | Max draft size | no | `5000000` |
| `LOG_LEVEL` | stderr log level | no | `INFO` |
| `LOG_TTL_DAYS` | Activity log retention | no | `90` |
| `DEBUG` | FastAPI debug flag | no | `false` |
| `CLIENT_ID`, `CLIENT_SECRET` | OIDC client credentials | yes for SSO | empty |
| `TOKEN_URI`, `AUTHORIZATION_URI`, `USER_INFO_URI`, `JWKS_URI`, `ISSUER`, `SERVER_METADATA_URL` | OIDC endpoints and issuer | yes for SSO | empty |
| `SCOPES` | OIDC scopes | no | `openid profile email` |
| `REDIRECT_URI` | OIDC callback | no | `http://localhost:8000/api/openid` |
| `SSL_CA_BUNDLE` | CA bundle path | no | empty |
| `ROLE_USER`, `ROLE_USER_MANAGER`, `ROLE_ADMIN` | Role claim values | no | `NXIH1-ASHTAG_FINSAIGHT_HERMES_USER`, `..._USER_MANAGER`, `..._ADMIN` |
| `HERMES_ROLE_CLAIM` | Claim holding groups | no | `groups` |
| `HERMES_ROLE_MAP` | JSON group-to-role map | no | `{"GRP_HERMES_MANAGERS":"manager","GRP_HERMES_CONTROLEURS":"controller","GRP_HERMES_ADMINS":"admin"}` |
| `HERMES_DEFAULT_ROLE` | Fallback role | no | `controller` |
| `HERMES_DEV_ROLE` | Forced role | no | unset |
| `NXIXB_GP_API_KEY` | `/api/logs` API key (empty disables the check) | no | empty |
| `API_HOST`, `API_PORT` | CLI `serve` defaults | no | `127.0.0.1`, `8000` |
| `DATA_BASE_PATH` | UC-012 legacy period folder; also locates `activity_logs.db` | no | empty |
| `DATA_DIR` | Persistent data root | no | `<root>/data` |
| `UNTRACKED_DIR` | Regenerable data root | no | `<root>/untracked` |
| `CATEGORIZATION_ML_ENABLED` | Enable ML admin endpoints | no | `false` |
| `CATEGORIZATION_ML_ROOT` | ML registry root | no | empty |
| `CATEGORIZATION_ML_STORAGE` | ML storage kind | no | `local` |
| `CATEGORIZATION_ML_BUNDLE_PATH`, `CATEGORIZATION_ML_BUNDLE_SHA256` | Frozen model bundle and pinned hash | no | empty |
| `CATEGORIZATION_ML_MODE` | `off`, `shadow` or `decide` | no | `off` |
| `CATEGORIZATION_ML_CONFIDENCE_THRESHOLD` | Top-1 score threshold (0-1) | no | `0.9` |
| `CATEGORIZATION_ML_USE_BUNDLE_TAXONOMY` | Predict every couple in the bundle | no | `false` |
| `CATEGORIZATION_AI_ENABLED` | Global switch of the AI arbitration | no | `true` |
| `CATEGORIZATION_AI_CONCURRENCY` | Concurrent AI batches (1-16) | no | `1` |
| `HERMES_LLM_ENABLED` | Enable LLM calls (false = stubs) | no | `false` |
| `HERMES_LLM_MODEL` | Default model | no | `gemini-3.5-flash` |
| `HERMES_LLM_CLIENT_ID`, `HERMES_LLM_CLIENT_SECRET` | Gateway OAuth credentials | yes if LLM enabled | empty |
| `HERMES_LLM_TOKEN_URL`, `HERMES_LLM_API_BASE_URL` | Gateway endpoints | yes if LLM enabled | empty |
| `HERMES_CHAT_MODEL_GPT_56_SOL_ID`, `HERMES_CHAT_MODEL_CLAUDE_SONNET_46_ID` | Gateway ids of the chat models | yes if LLM enabled | empty |
| `HERMES_CHAT_DEFAULT_MODEL` | `gpt-5.6-sol` or `claude-sonnet-4.6` | no | `gpt-5.6-sol` |
| `HERMES_ASSISTANT_CHAT_PROTOCOL_GPT_56_SOL`, `HERMES_ASSISTANT_CHAT_PROTOCOL_CLAUDE_SONNET_46` | `json` or `native` | no | `json` |
| `HERMES_LLM_SSL_VERIFY` | TLS verification for gateway calls | no | `"False"` |
| `LLM_PROVIDER` | Provider label | no | `MyCompany` |
| `GENAI_ENVIRONMENT` | Gateway environment `dev`, `prod` or `bench` | no | `dev` |
| `TEMPERATURE`, `SEED` | LLM temperature and seed | no | `0.0`, `42` |
| `HERMES_AUDIT_ENABLED`, `HERMES_AUDIT_RESOURCE_LIMITS` | Audit gate and limits | no | unset (audit disabled) |
| `MAX_WORKERS` | Execution pool size | no | `4` |
| `INGESTION_AGENT_MAX_ITERATIONS` | Resolver agent iterations | no | `12` |
| `RULE_REGEX_MAX_LEN` | Max regex length in rules | no | `200` |
| `MANUAL_ENTRIES_REEVALUATE_PREEXISTING` | Re-evaluate already categorized rows | no | `true` |
| `SQLITE_MAX_BYTES` | Max uploaded SQLite size | no | `52428800` |
| `SQL_TIMEOUT_SECONDS`, `SQL_MAX_ROWS` | SQL limits | no | `5.0`, `5000` |
| `UPLOAD_MAX_BYTES` | Max workbook upload | no | `10485760` |
| `EXCEL_MAX_CELLS` | Max cells read | no | `2000000` |
| `REPORT_MAX_ROWS` | Rows exposed to a template | no | `200` |
| `TEMPLATE_MAX_SIZE_MB`, `TEMPLATE_MAX_UNZIPPED_MB` | Template size limits | no | `20`, `100` |
| `BUDGET_MAX_EUR_PER_RUN`, `BUDGET_MAX_EUR_PER_DAY` | LLM spending caps | no | `1.0`, `5.0` |
| `MLFLOW_TRACKING_URI`, `MLFLOW_UI_URL`, `MLFLOW_ARTIFACT_ROOT` | MLflow locations | no | local SQLite, `http://127.0.0.1:5000`, local folder |
| `MLFLOW_TRACKING`, `MLFLOW_TRACES` | Tracking switches | no | `off`, `off` |
| `SHAREPOINT_SITE_HOSTNAME`, `SHAREPOINT_SITE_RELATIVE_PATH`, `SHAREPOINT_CLIENT_ID`, `SHAREPOINT_CLIENT_SECRET`, `SHAREPOINT_TENANT_ID` | Declared but **unused** (section 10) | no | empty |

### 9.3 Variables read outside `Settings`

| Variable | File | Purpose | Default |
|---|---|---|---|
| `HERMES_ASSISTANT_<FIELD>` (`ENABLED`, `CONFIRMATION_ENABLED`, `CHAT_ENABLED`, `AUDITED_CONTROLS`, plus numeric limits) | `services/ai/assistant_settings.py` | Assistant gates and limits (limits can only be reduced) | all gates `false` |
| `HERMES_AUDIT_CHAT_POLICY` | `services/audit_settings.py` | Audit chat policy | unset |
| `HERMES_ISSUE_LLM_ENABLED` | `core/issue_explainer.py` | Disable the LLM issue explainer | `true` |
| `HERMES_STALL_AFTER_S` | `core/progress.py` | Stall threshold | `900` |
| `DATA_BASE_PATH`, `APP_NAME`, `VERSION`, `LOG_TTL_DAYS` | `infrastructure/activity_logger.py`, `activity_decorator.py` | Log DB location and metadata | empty, `HERMES`, `unknown`, `90` |
| `REQUESTS_CA_BUNDLE`, `SSL_CA_BUNDLE`, `CURL_CA_BUNDLE` | `config.py`, `Dockerfile` | CA bundle discovery | unset |
| `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS` | `config.py: configure_categorization_ml_worker_threads` | Forced to `1` for the ML worker | |

### 9.4 Dev / test / prod differences

| Aspect | Dev (`IS_DEV_MODE=true`) | Test | Production |
|---|---|---|---|
| Auth | SSO bypassed, fake admin (`dev-user-001`); `/api/login` creates a fake session | Root `conftest.py` sets `IS_DEV_MODE=true` by default (Jenkins has no `.env`); the `client` fixture overrides `get_current_user` with a fake admin | OIDC; `SECRET_KEY`, `SESSION_PEPPER`, `DRAFT_ENCRYPTION_KEY`, `TOKEN_ENCRYPTION_KEY` required |
| Listening host | Must be loopback (validator and CLI refuse otherwise) | n/a | Any |
| Cookies | `secure=false`, `samesite=lax` | | `secure=true`, `samesite=none` |
| Starlette session cookie | `https_only=false` | | `https_only=true` |
| Server | `start.ps1` with `--reload` | `TestClient` | 4 workers with `start.ps1 -Prod`; the `Dockerfile` has no start command (section 13) |
| SQL logging | `echo=true` on the engine | | off |
| LLM | `HERMES_LLM_ENABLED=false` by default (stubs) | no network | enabled with gateway variables |
| Data | project `data/` and `untracked/` | in-memory DB and `tmp_path` directories | `data/` and `untracked/` under the project root, or `DATA_DIR` / `UNTRACKED_DIR` |

---

## 10. External integrations

| System | Purpose | Files | Configuration | Authentication |
|---|---|---|---|---|
| **OIDC SSO** ("MyCompany") | User login, ID token validation | `services/auth/oauth_client.py`, `auth_service.py`, `security.py`, `session_service.py`; `api/auth.py`, `api/session.py` | `CLIENT_ID`, `CLIENT_SECRET`, `TOKEN_URI`, `AUTHORIZATION_URI`, `USER_INFO_URI`, `JWKS_URI`, `ISSUER`, `SCOPES`, `REDIRECT_URI`, `SERVER_METADATA_URL`, `SSL_CA_BUNDLE`, role variables | Authorization code via Authlib (`client_secret_post`); id_token validated against the JWKS |
| **GenAI gateway (LLM)** | Chat, categorization arbitration, SQL generation, rule suggestion, mapping assistance, error reformulation, assistant, audit chat, range resolution | `core/langchain_MyCompany.py`, `core/llm.py`, `services/ai/assistant_provider.py`, `chat_service.py`, `sql_gen_service.py`, `audit_chat_service.py` | `HERMES_LLM_*`, `HERMES_CHAT_*`, `HERMES_ASSISTANT_*`, `GENAI_ENVIRONMENT`, `LLM_PROVIDER`, `TEMPERATURE`, `SEED`, budget variables | OAuth2 `client_credentials` (HTTP Basic with client id and secret) to the token URL, then Bearer on the `/texts` endpoint |
| **MLflow** | Run, params, metrics, artifacts and traces of executions | `core/tracking.py`, `core/cost_tracking.py`, `graph/execute.py`, `graph/nodes.py`, `orchestrator/runner.py` | `MLFLOW_*` | none in code; default store is local SQLite; `/api/health` reports its state |
| **EasyMorph** | No runtime integration: `.dset` files are parsed and the logic is reproduced in Python | `step1_data_ingestion/easymorph.py`, `transform/easymorph_expression.py`, `categorization_mapping_compiler.py` | none | file parsing only |
| **Result sending** | Downstream send of control results | `step4_action/write_data/sinks.py` | `action.send`, `action.send_target` | **Simulated** (`FakeResultSink`, receipt `simulated: true`, written under `untracked/fake_db/`); no real target |
| **SUN export** | Anomaly workbook | `infrastructure/sun_exporter.py` | `tmp_exports_path` | Local file only; not wired (no importer; depends on a missing module) |
| **SharePoint** | Declared in settings | `app/config.py` only | `SHAREPOINT_*` | **Not used in code** |
| E-mail, notifications, Teams/webhooks | | | | **Not found in the code** |
| Cloud SDKs (AWS, Azure), message brokers, object storage | | | | **Not found in the code** |
| HTTP proxy | | | | No proxy-specific code found; only `assistant_provider` sets `trust_env=False` |

**GenAI gateway details** (`app/core/langchain_MyCompany.py`): `MyCompanyChatModel(BaseChatModel)` with `model_name` default `gemini-3.5-flash`, `max_tokens` 65535, `request_timeout=180`, `token_timeout=30`, `max_attempts` 1-3, `environment` `dev|prod|bench`. The token is cached per instance and refreshed on 401. The request body is Vertex-style (`modelId`, `input.messages`, `generationConfig`). Retries: 429/500/502/503/504 with exponential back-off (429 honors `Retry-After`); 400 is never retried. Tool calling is simulated (schemas injected in the prompt, a JSON `tool_calls` block parsed from the answer). Gateway host values are placeholders in the code read. An embeddings class exists (`MyCompanyEmbeddings`, default `gemini-embedding-001`) but no caller was found in `app/`.

**Other LLM transports**: `chat_service`, `sql_gen_service` and `audit_chat_service` call the gateway with `httpx` (timeouts 15 s token / 60 s call); `assistant_provider` uses `httpx` with a strict TLS context that refuses `verify=false`.

**Models in use**: the public chat catalogue is `gpt-5.6-sol` and `claude-sonnet-4.6` (hard-coded in `api/ai_sql.py` and `assistant_provider.py`). Other services use `gemini-3.8-flash` (arbitration, mapping assistance) and `claude-sonnet-4-6` (rule suggestion, error reformulation).

---

## 11. Front end <-> Back end integration

### 11.1 How `hermes_front` consumes the API

Source: `hermes_front` (read-only inspection of `package.json`, `src/app/app.config.ts`, `src/app/core/*`, `src/app/services/*`, `public/env.template.js`).

| Topic | Finding |
|---|---|
| Framework | Angular `^21.0.6`, standalone bootstrap, zoneless change detection; `@MyCompany/neo-ng`, `@ngx-translate`, `rxjs ~7.8` |
| Base URL | `src/app/environments/environment.ts` copies `window.env.*`, generated from `public/env.js` (template `public/env.template.js`, variable `ENV_API_URL`). The local `env.js` sets `apiUrl = 'http://localhost:8000/api'`. `src/app/core/api.ts` resolves `API` as `window.HERMES_API_URL ?? environment.apiUrl`, with a fallback to `/api` on localhost or the front host name with `-front` removed plus `/api` |
| Proxy | No `proxy.conf.json`, no `proxyConfig` in `angular.json`; `nginx.conf` serves static files only. In development the front calls the back end **cross-origin**, hence the need for CORS with credentials |
| HTTP client | `provideHttpClient(withFetch(), withInterceptors([credentialsInterceptor, sessionInterceptor]))` |
| Credentials | `credentialsInterceptor` sets `withCredentials: true` on every request (cookie `hermes_session`) |
| Session handling | `sessionInterceptor`: on a 401 for a GET/HEAD it calls `POST /session/refresh` once and retries with header `X-Hermes-Retry: 1`; any other 401 triggers a session lock. Excluded paths: `/login`, `/openid`, `/logout`, `/session*`, `/me` |
| CSRF | **No global interceptor.** `X-CSRF-Token` (cookie `hermes_csrf`) is added manually only in: `Authenticate.logout`, `SessionCoordinator.csrfHeaders`, the `Sso` component, `SourcesApiService.mlCsrf` (ML admin POSTs) and `Api.assistantWriteOptions`. Other POST/PUT/PATCH/DELETE calls send no CSRF header, which is consistent with the back end enforcing CSRF only on those routes (section 8.4) |
| Login | Full-page redirect `window.location.href = ${apiUrl}/login`; after the callback the back end redirects to the front route `/sso`, which calls `GET /me` and `GET /session/drafts`. `/openid` is never called by the front |
| Logout | `POST /logout` with CSRF, then redirect to `/login` |
| Guards | `AuthGuard` (calls `GET /me`; on error saves the return URL and goes to `/login`), `mlAdminGuard` (requires `role === 'admin'`), `roleGuard` (defined, unused) |
| Session timers | `SessionCoordinator`: 30 min idle, warning 2 min before, leader election across tabs (localStorage and `BroadcastChannel`); only the leader tab calls `/session/refresh` and `/session/lock`. Drafts are stored client-side in IndexedDB and mirrored encrypted through `/session/drafts/*` |
| Data formats | JSON, multipart uploads, blobs for xlsx downloads (`responseType: 'blob'`) and plain links (`<a download>`) for artifacts and `export-excel` |
| Streaming | `EventSource`, `WebSocket`, `XMLHttpRequest` and raw `fetch()`: **Not found in the code**. Long jobs are polled with `setTimeout` (execution list and detail, full export, bulk jobs); chat is request/response |
| i18n | `GET /i18n/{lang}.json` is a same-origin static file, not an API call |

Back-end side requirements that follow from this: `APP_ORIGINS` must contain the front origin (CORS and `OriginValidationMiddleware`), cookies must be sent cross-origin (`SameSite=None; Secure` when deployed), and the callback `REDIRECT_URI` must point to the back end `/api/openid`.

### 11.2 Cross-check method

The back-end routes were collected from the decorators in `app/api/*.py` (199 routes). The front calls were collected from every non-spec `*.ts` file under `hermes_front/src/app` (`this.http.<verb>(...)`) and compared after replacing path parameters by a placeholder. Because the front builds many URLs from helper constants (for example `${this.mlBase}`, `${this.baseUrl}`), automatic matching was followed by targeted greps to confirm each remaining difference. Calls using only a constant prefix were verified by reading `core/api.ts`, `core/api/sources-api.service.ts`, `core/api/dashboard-api.service.ts` and `execution-audit/services/audit-api.service.ts`.

### 11.3 Called by the front but not found in the back end

| Front call | Front location | Finding |
|---|---|---|
| `POST /api/controles` | `src/app/core/api.ts:234` (`createControl`) | **Mismatch.** The back end exposes `POST /api/controls`; no `/api/controles` route exists in `app/api/`. Every other control call in the front uses `/controls`. A comment in `features/controls/controls-list/controls-list.ts:19` also mentions `GET /api/controles`, while the code calls `GET /controls`. As written, control creation from the wizard (`controle-creation.component.ts:103`) would receive a 404 |
| `window.open('/api/dashboard/manager?period=...')` | `features/dashboard/manager-overview/manager-overview.component.ts:108` | Not an API mismatch but a defect: the URL is hard-coded to `/api` and ignores `apiUrl`, so in development it targets the front origin (`localhost:4200`). It also opens the JSON dashboard endpoint, not an Excel export (the back end has no dashboard export route) |

No other front call to a missing back-end path was found after manual verification.

### 11.4 Exposed by the back end but not called by the front

Confirmed by grep (no non-spec caller found):

| Group | Endpoints |
|---|---|
| Occurrences | `GET /api/occurrences/{occurrence_id}`, `POST /api/occurrences/{occurrence_id}/close`, `/validate`, `/waive` (the front only calls `GET /api/controls/{id}/occurrences`) |
| Schedules | `GET /api/schedules`, `GET /api/schedules/{control_id}`, `PUT /api/schedules/{control_id}` |
| Templates | `GET /api/templates`, `POST /api/templates` |
| Logs | all five `/api/logs*` routes |
| Controls | `POST /api/controls/{control_id}/resolve` |
| Executions | `GET /api/executions/{run_id}/steps`; audit routes `audit/bilan-execution`, `audit/trouver-ligne`, `audit/lignes-par-regle/{regle_id}`, `audit/decisions-ia`, `audit/comparer-executions/{other_run_id}` (the front only uses `audit`, `audit/data` and `audit/parcours-ligne/{row_uid}`) |
| AI | `GET /api/ai/sql-gen`, `GET /api/ai/sql-gen/{record_id}`, `DELETE /api/ai/sql-gen/{record_id}`; `POST /api/ai/chat` (defined in `Api.chatWithContext` but with no caller); `DELETE /api/ai/assistant/conversations` and `DELETE /api/ai/assistant/conversations/{id}`; `GET /api/ai/assistant/conversations/{id}/artifacts/{artifact_id}/download` |
| ML admin | `POST /api/admin/categorization-ml/observations`, `GET /api/admin/categorization-ml/observations` |
| System | `GET /api/health`, `GET /api/openid` (called by the IdP redirect, not by the front code) |

The front also calls `/api/ai/sql-gen` (POST) from `controle-creation/steps/step-logic/step-logic.component.ts`; a comment elsewhere says it is planned "en V2".

Other observations:

- Demo endpoints `/api/workbook`, `/api/detection`, `/api/database`, `/api/sql/default`, `/api/sql/execute` are called by the front (`SourcesApiService`) but are served by `app/api/sources.py` from canned data; `/api/sql/execute` never runs the submitted SQL.
- `mock-data*` files in the front: **Not found in the code**. `ControleCreationService` keeps state in memory with a static controller list "to be replaced by /api/users in V2" (no such endpoint exists in the back end).
- The front-end CSRF coverage matches the back-end enforcement list, but `PUT/DELETE /api/admin/user-profiles` and most other mutating routes are not CSRF-protected on the back end (section 15).

---

## 12. Logging, monitoring and error handling

### 12.1 Logging

| Aspect | Implementation |
|---|---|
| Library | Loguru, configured **first** in `app/api/app.py` (`_setup_logging`); stdlib logging (uvicorn, SQLAlchemy, LangGraph) is redirected to Loguru through `_InterceptHandler` |
| stderr sink | Level `LOG_LEVEL` (default `INFO`), no ANSI colors (container runtime) |
| File sink | `<DATA_DIR>/db/app.log`, level always `DEBUG`, rotation 10 MB, retention 7 days |
| Noisy loggers | `httpx`, `httpcore`, `urllib3`, `multipart` set to `WARNING` |
| Per-run log | `untracked/runs/<control_id>/<run_id>/run.log` (`app/core/run_logging.py`) |
| Activity (audit-of-use) log | SQLite table `logs` in `activity_logs.db`; written by `@log_action(...)` and `log_service.add_log` / `end_action`; 21 `LogAction` values (for example `Login`, `Logout`, `StartExecution`, `CreateControl`, `GenerateSql`, `UpdateSchedule`); TTL purge `LOG_TTL_DAYS` (90) at startup and via `DELETE /api/logs/purge`; read through `/api/logs*` |
| Business history | Append-only `history_events` table (`app/services/history_store.py`) exposed by `GET /api/controls/{id}/history` |
| Repository rule | Any `try` block that calls `log_service.add_log(... 'Ongoing')` must have an `except Exception` calling `end_action()` or `end_action_by_id()`; enforced by `scripts/check_logging_pattern.py` |
| LLM usage | `llm_calls` table (tokens, cost, cache flag) for range resolution; optional MLflow tracking |

### 12.2 Error handling strategy

- Domain errors derive from `HermesError` (`app/core/errors.py`): `NotFoundError` (404), `ConflictError` (409), other (500, logged). Other typed errors exist near their domain (`PoolSubmissionError`, `AuditCapacityError`, `EmptyResultError`, `GrainNotRespectedError`, `NodeFailureError`, `BudgetExceededError`, `InvalidDefinitionError`, `RegistryError`, audit query errors).
- Most routers raise `HTTPException` with either a string `detail` or a structured `{"code", "message"}` object (section 5.1).
- Pipeline failures are stored in `executions.error` as `"{ExceptionType}: {message}"` with the failing node in `current_node`; the front shows a reformulated message produced by `error_reformulator` (falls back to the raw message if the LLM is unavailable). For `od_data_generation`, `issue_explainer` builds a structured failure report.
- A restart marks in-flight runs as failed (`sweep_interrupted`).
- LLM failures degrade gracefully: stubs when disabled, offline messages in the chat, deterministic templates for issue explanations.

### 12.3 Health check and monitoring

| Item | Detail |
|---|---|
| Health endpoint | `GET /api/health` (public, sync, lightweight): returns `name`, `version`, `mlflow_tracking`, `mlflow_traces`, `mlflow_tracking_uri` and `warnings` (tracking warnings). It does **not** check the database or the LLM |
| Metrics (Prometheus, StatsD, OpenTelemetry) | **Not found in the code** |
| MLflow | Optional (`MLFLOW_TRACKING`, `MLFLOW_TRACES`, default `off`): parent run per execution, nested runs per node, metrics `control/n_<status>`, `control/n_rows`, `control/n_new_ko`, `control/ko_rate`, traces, logged control JSON, prompts and partial artifacts on failure. The facade never imports MLflow at module import and falls back to a no-op run |
| Progress | Table `execution_steps` (throttled to one write per 2 s) powers the front progress view; stall threshold `HERMES_STALL_AFTER_S` (default 900 s) |
| Memory diagnostics | `app/core/mem_debug.py` (`log_mem`, `log_dataframe_mem`) |
| Alerting | **Not found in the code** |

---

## 13. Build, run and deploy

### 13.1 Install

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt                    # production
pip install -r requirements.txt -r requirements-dev.txt   # development
python scripts/install_hooks.py                    # activate versioned git hooks
```

Copy `.env.example` to `.env` and fill in values (the file content is not documented here; see section 9).

### 13.2 Run

| Mode | Command | Notes |
|---|---|---|
| Development | `.\start.ps1` | Sets `IS_DEV_MODE=true`, `uvicorn app.api.app:create_app --factory --reload`, host `127.0.0.1`, port `8000` |
| Production-like | `.\start.ps1 -Prod` | 4 uvicorn workers, no reload. With several workers every process has its **own** thread pool and runs its own startup sweep (`sweep_interrupted`), see section 15 |
| Custom | `.\start.ps1 -Port 8080 -HostAddr 0.0.0.0` | |
| CLI server | `python -m app.main serve [--host H] [--port P] [--reload]` | Refuses a non-loopback host when `IS_DEV_MODE` is on |
| Direct | `uvicorn app.api.app:create_app --factory --host 127.0.0.1 --port 8000` | |
| CLI controls | `python -m app.main run <control.json> --source NAME=PATH`, `show`, `docs`, `resolve` | See section 4.1 |

URLs once started: `/api/health`, `/docs` (Swagger), `/redoc`, `/openapi.json`.

### 13.3 Migrate

Migrations are applied automatically at startup (`initialize_raw_db`, then `init_db`). There is no separate migrate command and no Alembic. Maintenance scripts (all in `scripts/`): `migrate_occurrences.py` (`--dry-run`), `backfill_launched_by.py` (`--dry-run`), `purge_audit_artifacts.py` (dry run by default, `--apply`, application must be stopped; the script itself warns against production use before "lot 3"), `verify_audit_publications.py` (exit codes 0/1/2).

### 13.4 Test and lint

```powershell
.venv\Scripts\python.exe -m pytest tests/unit/test_x.py -p no:cacheprovider   # targeted
.venv\Scripts\python.exe -m ruff check
.venv\Scripts\python.exe -m ruff format --check
python scripts/validate.py --fast     # pre-commit gate (tens of seconds)
python scripts/validate.py --full     # pre-push gate: ruff, mypy ratchet, full pytest (about 10 minutes)
```

The full suite takes roughly 8.5 minutes; do not run it in the foreground with a short timeout (`AGENTS.md`).

### 13.5 Container image (`Dockerfile`)

- Base image `ubi9/python-312` from an internal registry, runs initially as root to install the corporate CA bundle (`update-ca-trust`) and set `SSL_CA_BUNDLE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`.
- Configures `pip` for an internal PyPI proxy, removes `httpd` packages, installs `libgomp` (needed by LightGBM), installs `requirements.txt` (note: **not** `requirements-dev.txt`).
- Creates `/hermes_back/untracked/{mlflow,runs}`, copies `app/` and `data/`, then `chown 1001:0` and **`chmod -R 777`** on `/hermes_back`, and switches to user `1001` (OpenShift).
- `EXPOSE 8000`. **No `CMD` or `ENTRYPOINT`** in the file: the start command is not defined here and must be supplied by the platform (**Not found in the code**).

### 13.6 CI/CD

- `Jenkinsfile` (shared library `ulg-jenkinssharedlibs`): `environment IS_DEV_MODE=true`; agent `python3.12`; stages for branch `.*master` and the default branch pattern: `cleanws`, `checkout`, `pytest` (path `tests`, requirements `requirements-dev.txt`), `QA Quality Analysis` (Sonar, on a `sonar-scanner` agent), `variabilisation`, `Sast Security Analysis` (Checkmarx SAST), `Sca Security Analysis` (Checkmarx SCA), `checkGates`, `prepareBuildImage`, `buildImage` (OpenShift, build size `XXL`). Branches matching `.*test` and `.*logs` skip tests and scans and only build the image.
- docker-compose, Kubernetes manifests, Helm charts, process managers (systemd, supervisor): **Not found in the code**.
- Local gate: `.githooks/pre-commit` runs `scripts/validate.py --fast --staged`; `.githooks/pre-push` runs `--full --range`; `.pre-commit-config.yaml` (ruff, ruff-format, generic hygiene hooks, `no-commit-to-branch` on `main`/`master`, local logging-pattern hook) is inactive once `core.hooksPath` is set. The gate is **not** executed by Jenkins (`AGENTS.md`).

---

## 14. Testing

### 14.1 Strategy and layout

| Folder | Files (`.py`) | Content |
|---|---|---|
| `tests/unit/` | 101 (plus `src/main_pipeline_control/{models,step3_process_control}`) | Pure and fast tests of core, domain, services, transforms, harness scripts (`test_validate_scripts.py`) |
| `tests/api/` | 41 | Router tests through `TestClient` |
| `tests/services/` | 24 | Service-level tests |
| `tests/core/` | 6 | Core modules |
| `tests/integration/` | 6 | Integration scenarios |
| `tests/equivalence/` | 2 | Excluded from collection (`EasyMorph` equivalence; marker `easymorph` requires EasyMorph Desktop) |
| `tests/` root | 23 | Misc. (`test_ingestion.py`, `test_rules.py` are excluded legacy tests) |

Counted by static search: about **197 `test_*.py` files and about 2,844 `def test_` functions** (including excluded folders). This is a source count, not an execution result.

### 14.2 Configuration and fixtures

- `pytest.ini`: `testpaths = tests`, `pythonpath = app`, `asyncio_mode = auto`, marker `easymorph`.
- Root `conftest.py`: sets `IS_DEV_MODE=true` **before** any `app.*` import (so the settings validators do not demand production secrets, notably on Jenkins which has no `.env`), and excludes `tests/equivalence`, `tests/test_ingestion.py`, `tests/test_rules.py` from collection.
- `tests/conftest.py`: fixtures `db_session` (in-memory SQLite with `StaticPool`), `app_context` (temporary directories and an `ExecutionRunner`), `client` (`TestClient` with `get_db` and `get_current_user` overridden by an admin `CurrentUser`), `xlsx` (in-memory workbook factory). Dependency overrides are used instead of monkeypatching.
- Tests are deterministic and avoid external network access; async-safety rules require a deterministic test for any work moved off the event loop.

### 14.3 Quarantine and quality ratchet

- `tests/known-failures.txt` (17 lines) lists tests that already fail; they are passed to pytest as `--deselect`. Entries must not be added to hide a failure; `--update-known-failures` is reserved to humans.
- `scripts/quality-baseline.json` freezes existing ruff and mypy violations per `file::rule`; only an increase fails. `--write-baseline` is reserved to humans.
- Coverage: `pytest-cov` is a dev dependency and a `coverage.xml` exists in the repository root. The coverage percentage was **not computed** for this document (**Not found in the code**: no threshold is configured in `pytest.ini` or `pyproject.toml`).

### 14.4 How to run

See section 13.4. Single file: `.venv\Scripts\python.exe -m pytest tests/unit/test_x.py -p no:cacheprovider`. Jenkins runs `pytest` on the `tests` path with `IS_DEV_MODE=true`.

---

## 15. Known limitations and technical debt

Items are grouped by theme; each was observed in the code that was read, except where flagged as derived.

### 15.1 Broken or inconsistent code

| Issue | Evidence |
|---|---|
| **Resolved (commit `1768f50`).** `app/core/llm.py` imported `MyCompanyChatModel` from `app.core.langchain_MyCompany`, which did not exist because the module was still named `langchain_bpce.py`. The module is now `langchain_MyCompany.py`, the import is fixed, and `app.core.llm` imports cleanly, so `build_chat_model` (used by categorization arbitration, rule suggestion, error reformulation, mapping assistance and range resolution) loads. An earlier note that `tests/unit/test_mapping_transport.py` shared the broken import was dropped: that file is not in this repository | `app/core/llm.py:6`, `app/core/langchain_MyCompany.py` |
| `rule_engine.py` and `sun_exporter.py` import `app.domain.models`, `app.domain.ports` and `app.domain.rules`, which do not exist. `sun_exporter` has no importer; `rule_engine` is only imported by a legacy test excluded from collection | `app/infrastructure/` |
| **Front/back path mismatch**: the front calls `POST /api/controles`, the back end serves `POST /api/controls` | section 11.3 |
| `README.md` and `python_files.md` describe the former UC-012 hexagonal design (`/api/ctrl012/*`, `app/application/`, `app/routers/`) that no longer exists | `README.md` |
| `graph/README.md` says "3 edges"; the graph has 5 `add_edge` calls | `graph/builder.py` |
| `start.ps1` header comments mention `src/api/app.py` and an old `app/` backend | `start.ps1` |
| `auth.py` docstring says logout is GET; the route is POST. `logs.py` docstring omits `/purge`; `ai_sql.py` docstring omits `/chat/v2`, artifacts and audit-evidence | handlers |
| `FeatureNotInV1Error` is defined but unused in `graph/builder.py` | |
| `dashboard/status.py` (`compute_status`) has no importer | |
| `requirements.txt` lists `alembic`, `sse-starlette` and `joserfc` extras that are unused or barely used: Alembic has no configuration; `sse_starlette` has no import in `app/`; `xlrd`, `python-calamine` and `pyxlsb` are not imported by name (pyxlsb is used through `pandas` engine `pyxlsb`; calamine through pandas/engine strings) | `requirements.txt` |
| Unpinned `SQLAlchemy` and `alembic` in `requirements.txt` while everything else is pinned | |

### 15.2 Security concerns

| Concern | Evidence |
|---|---|
| **`/api/logs*` are fully public when `NXIXB_GP_API_KEY` is empty**, including `DELETE /api/logs` and `/purge`; the key is read once at import time; there is no user authentication or role check on these routes | `app/api/logs.py`, `app/api/app.py` docstring |
| **TLS verification disabled** for gateway calls: `httpx` calls with `verify=False` are hard-coded in `sql_gen_service.py` (lines 138, 179), `chat_service.py` (174, 237) and `audit_chat_service.py` (163, 185), and the setting `HERMES_LLM_SSL_VERIFY` defaults to `"False"`. Other paths (`langchain_MyCompany`, `assistant_provider`) apply stricter verification | `app/services/ai/` |
| CSRF is enforced only on session, logout, assistant and ML-admin routes. Controls, executions, inputs, evaluations, datasets, workbooks, databases, chat, SQL generation, closing, dispositions, evidence and `/api/admin/user-profiles` (grant and revoke) are mutating routes without CSRF validation; protection relies on the Origin check, which only rejects requests that carry an `Origin` header, and on cookies that are `SameSite=None` when deployed | `app/api/*` |
| `DELETE /api/ai/sql-gen/{id}` is documented "(ADMIN)" but only requires a session | `app/api/ai_sql.py:520` |
| `POST /api/ai/chat` (legacy) and `POST /api/ai/chat/conversations` do not authorize the requested `run_id` against the user's scope | `app/api/ai_sql.py` |
| `POST /api/occurrences/{id}/close` has no role or scope check; `GET /api/occurrences/{id}` has no scope check | `app/api/occurrences.py` |
| `GET /api/session` is public and reads the cookie directly (no dev-mode bypass) | `app/api/session.py` |
| `Dockerfile` applies `chmod -R 777` to the application tree | `Dockerfile` |
| `SECRET_KEY`, `SESSION_PEPPER` and encryption keys are validated for presence only; there is no minimum-length check | `app/config.py` |
| No rate limiting and no HTTP security headers | section 8.4 |
| Activity-log personal data is only base64-encoded, not encrypted | `app/infrastructure/activity_logger.py` |
| Cookie domain for non-local deployments falls back to a fixed value in code when `SESSION_COOKIE_DOMAIN` is empty | `app/api/auth.py` |

### 15.3 Concurrency, async-safety and scalability

- **Blocking work inside `async def` handlers**: `upload_template` reads the file in memory and calls a synchronous `store_template`; `upload_evidence` uses blocking `tempfile`/`os` calls and `append_event` on the event loop. This contradicts the repository's own async-safety rule (`AGENTS.md`). `OriginValidationMiddleware` is a `BaseHTTPMiddleware`. Other handlers are sync `def` and run in the Starlette threadpool.
- **Startup work on the event loop**: `purge_snapshots`, `init_db`, `initialize_raw_db`, `purge_expired`, `purge_old_logs`, `_validate_all_controls` and `run_daily_job` run synchronously inside the `lifespan` coroutine (only `sweep_interrupted` is offloaded with `asyncio.to_thread`).
- **Multiple workers**: with `uvicorn --workers 4` each process has its own `ExecutionRunner` pool, in-memory chunked-upload registry (`_active_uploads` in `inputs.py`), `assistant_oauth_cache` and the "bulk"/"export" executors. A chunk sent to another worker returns 404; and each worker's startup `sweep_interrupted` would mark runs launched by a sibling worker as `failed`. The `Dockerfile` does not define the start command, so the production worker count is not determinable from the code.
- Thread pools are in-process: a restart loses queued and running work (mitigated by `sweep_interrupted`).
- Daily occurrence generation runs only at startup; there is no scheduler.
- The ML training worker is a separate manual process.
- `ExecutionRunner` creates the `executions` row before submission; a crash between insert and submit leaves a `queued` row until the next restart sweep.

### 15.4 Data layer

- **Run deletion vs foreign keys** (derived, not executed): `DELETE /api/executions/{run_id}` removes only `executions` and `execution_steps`, but five tables reference `executions` with `ON DELETE RESTRICT` and `foreign_keys=ON`.
- No Alembic; two independent migration mechanisms (numbered raw SQL and `_migrate_orm_tables`) plus `create_all`. `chat_messages` and the loader tables have no raw migration, so raw code touching `chat_messages` depends on `init_db()` having run. Version-recording of idempotent `ADD COLUMN` migrations is skipped when the column already exists.
- Many logical references have no foreign key (`execution_steps`, `llm_calls`, `history_events`, `assistant_operations.run_id`, `control_occurrences.current_run_id`).
- `workbook_files` and `database_files` store whole files as BLOBs in SQLite; `LogService` opens a new connection per call and leaves the default journal mode.
- SQLite is a single-writer store; there is no client/server database option in the code.
- Version control of controls relies on files; there is no `controls` table, so referential integrity of `control_id` is not enforced.

### 15.5 Functional gaps, stubs and incomplete features

- `bdd` ingestion mode is a stub that always raises `SourceUnavailableError`.
- The downstream send is simulated (`FakeResultSink`); no real target exists.
- SharePoint settings exist (`SHAREPOINT_*`) but no code uses them.
- `GET/POST /api/workbook`, `/api/detection`, `/api/database`, `/api/sql/*` (`sources.py`) return canned demo data; `POST /api/sql/execute` ignores the SQL.
- Assistant artifact endpoints always return `[]` / 404 (generation "intentionally unavailable").
- `MyCompanyEmbeddings` has no caller. `reruns.py` exposes helpers only. `GET /api/health` does not probe dependencies.
- Dashboard `period` defaults to a hard-coded `"2026-09"`, and an invalid `period` raises an unhandled `ValueError` (500) (`dashboard.py`).
- `POST /api/workbooks/batch` always answers 207, even when every file is rejected.
- Mixed status codes: `DELETE .../categorization-rules/{rule_id}`, `toggle` and `upsert` return 201; the manager dashboard returns 404 instead of 403 for forbidden roles.
- Inconsistent error shapes (string `detail` vs structured `{code, message}`).
- No API versioning.
- Daily job and `HERMES_AUDIT_*` pilot gating: the audit feature is limited to an allow-list (`manual_entries_categorization@v001`/`@v004`) and `purge_audit_artifacts.py` warns against production use before "lot 3".
- The ML categorization admin is "local-only; production storage/resources are not approved" (comment in `app/config.py`).
- `TODO` markers found: `app/api/executions.py:1246` (create `build_reporting_views_only()` if performance is insufficient), `app/main_pipeline_control/step4_action/postprocess/section_setting_excel.py:810` (validate the definition of "FDI" with the business), `app/services/ai/sql_gen_service.py:84` (stub SQL text).
- Hard-coded model names (`gemini-3.0-flash`, `claude-sonnet-4-6`, `gpt-5.6-sol`, `claude-sonnet-4.6`) and a hard-coded chat model catalogue in code rather than configuration.
- Naming drift in code and comments (`MyCompany`, `langchain_MyCompany`, `NXIXB_GP_API_KEY`, `Hermes`/`Hermès`) caused by anonymization or rebranding.
- `extract_sheets.py` at the repository root has hard-coded absolute user paths and is not part of the application; stray files at the root (`debug.log`, `diffmen.txt`, `diff_men.txt`, `coverage.xml`, `workflow_categorisation_ecritures_manuelles.docx`, `agent.env`).

### 15.6 Front-end consequences

- The CSRF header is attached manually and inconsistently in the front; adding global CSRF enforcement to the back end would break most front calls.
- Several back-end audit routes and the occurrence, schedule, template and logs routes have no front-end consumer (section 11.4).

### 15.7 Items explicitly **Not found in the code**

Alembic configuration; API versioning; rate limiting; security headers; password hashing; PKCE; SSE and WebSocket endpoints; Celery, RQ, APScheduler, Redis, Kafka, RabbitMQ; `ProcessPoolExecutor`; e-mail or notification sending; cloud SDKs; metrics exporters (Prometheus, OpenTelemetry); `docker-compose`; Kubernetes or Helm files; a container `CMD`; a coverage threshold; `.env.example` content (access restricted for this analysis).


