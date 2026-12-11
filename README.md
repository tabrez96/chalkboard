<!-- about -->

# Chalkboard

**Teacher-approved sources in, cited course plans out**

Website: [dmi.tabrez.xyz/p/chalkboard](https://dmi.tabrez.xyz/p/chalkboard)

## How to use it

Setting it up and using it, step by step: [the guide](design/guide.md).

## Screens

### S01 · Sign in

Sign in to the teacher's account

![S01 Sign in](design/screens/S01-sign-in/screen.png)

### S02 · Subjects

See every subject at a glance and create a new one

![S02 Subjects](design/screens/S02-subjects/screen.png)

### S03 · Sources

Add, review and remove the sources a subject's plans are written from

![S03 Sources](design/screens/S03-sources/screen.png)

### S04 · Overview

![S04 Overview](design/screens/S04-overview/screen.png)

### S05 · Chapters and classes

Write, approve and split each chapter into class-length lessons

![S05 Chapters and classes](design/screens/S05-chapters/screen.png)

### S06 · Today

Teach today's lesson from its plan, with its sources and an assistant

![S06 Today](design/screens/S06-today/screen.png)

### S07 · Students

Keep the class list for a subject

![S07 Students](design/screens/S07-students/screen.png)

### S08 · Settings

Connect the Ollama server, choose allowed websites, theme, backups and deletion

![S08 Settings](design/screens/S08-settings/screen.png)

### S09 · Teacher Guide

![S09 Teacher Guide](design/screens/S09-teacher-guide/screen.png)
<!-- /about -->

## Development

Prerequisites: Docker with Compose, uv 0.13.9, Node.js (for `npx`).

- Install dependencies: `uv sync`
- Run everything: `docker compose up --build`, then http://localhost:8000/healthz returns `{"status": "ok"}`.
- Run the app locally against the Compose database: `docker compose up -d db`, `uv run alembic upgrade head`, `uv run flask --app chalkboard run --debug`
  - If `.env` sets a custom `POSTGRES_PASSWORD`, first run `export CHALKBOARD_DATABASE_URL="postgresql+psycopg://chalkboard:<POSTGRES_PASSWORD>@localhost:5432/chalkboard"`. Host commands don't read `.env`.
- Web search: `docker compose up -d searxng` serves SearXNG on http://127.0.0.1:8888 for local runs.
- New migration: `uv run alembic revision --autogenerate -m "<what changes>"`; apply it with `uv run alembic upgrade head`.
- Tests: `docker compose up -d db`, then `uv run pytest` (creates and drops `chalkboard_test`; override the URL with `CHALKBOARD_TEST_DATABASE_URL`). Rules only: `uv run pytest tests/rules`.
- Create the first account: `uv run flask --app chalkboard create-teacher --email you@example.com --name "Your name"` (with Compose: `docker compose exec web flask --app chalkboard create-teacher ...`). It asks for the password twice.
- The first account created is the owner. Only the owner sees the Invites card in Settings. Move ownership with `flask --app chalkboard set-owner <email>`; send an invite from the server with `flask --app chalkboard invite <email>` (the link works once and expires after 7 days).
- "Forgot password?" on Sign in emails a one-time link that expires after 1 hour. It uses the same SMTP settings, and the email is sent by the worker (`worker-local`). Requests are limited to 3 per email and 10 per IP per hour; behind a reverse proxy every request has the proxy's IP, so the IP limit then covers the whole server.
- Reset a password: `uv run flask --app chalkboard reset-password --email you@example.com`.
- Run the worker locally: `uv run flask --app chalkboard worker` (Compose runs it as the `worker` service). It runs all jobs, with a separate lane for local jobs and one for reading uploaded files, so a long writing job does not hold up uploads.
- `uv run flask --app chalkboard worker --local-only` runs only the jobs that don't need Ollama (optional extra capacity; Compose runs it as `worker-local`).
- `uv run flask --app chalkboard worker --embed-only` runs only the jobs that use just the embedding model: reading uploaded files and re-embedding (optional extra capacity; Compose runs it as `worker-embed`).
- The backup integration test needs `pg_dump` and `pg_restore` 19 on `PATH`; it is skipped locally without them and always runs in CI.
- Fonts: Inter and Raleway are bundled in `chalkboard/static/fonts/`; see its `README.md` for the source packages and licences.
- Format: `uv run ruff format . && npx prettier@3.10.1 --write .`
- Checks (same as CI): `uv run ruff format --check . && uv run ruff check .` and `npx prettier@3.10.1 --check .`

## Rules

These rules hold for every release; each is guarded by tests in `tests/rules/`. To run them: `docker compose up -d db`, then `uv run pytest tests/rules` (CI runs it as its own step).

- Only Ollama, SearXNG and allowed page hosts are contacted; no external AI service: `test_outbound.py` (`test_other_host_refused_before_connecting`, `test_other_port_and_scheme_refused`, `test_ollama_client_cannot_reach_other_hosts`, `test_searxng_client_cannot_reach_other_hosts`, `test_no_http_outside_guard`, `test_ai_code_contacts_only_ollama_and_searxng`).
- Student names never reach the model: `test_names.py` (`test_no_student_name_in_any_model_request`, `test_no_student_name_reaches_model_in_any_flow`, `test_student_name_typed_in_chat_never_reaches_model`, `test_model_client_is_always_redacting`, `test_no_ollama_client_outside_ai`).
- Every plan sentence cites a source chunk: `test_plans.py` (`test_every_stored_sentence_has_a_citation_to_an_existing_chunk`, `test_database_rejects_a_sentence_without_citation`, `test_store_version_refuses_uncited_or_unknown_chunks`) and `test_end_to_end.py`.
- Plan content is insert-only; changes create a new version: `test_plans.py` (`test_updating_version_content_fails`, `test_changes_only_insert_a_new_version`).
- No page fetch to a disallowed domain: `test_pages.py` (all three tests) and the `fetch_page` tests in `test_outbound.py` (`test_page_from_unticked_domain_never_connects`, `test_redirect_to_unticked_domain_never_connects`, `test_private_address_refused`).
- End to end, empty subject to approved overview to chapter to lessons with the fake model: `test_end_to_end.py`.

## Backups and restore

Backups are `chalkboard-YYYYMMDD-HHMMSS.tar.gz` archives in the `backups` volume: a `db.dump` of the database plus the `data/` folder with your source files. The worker makes one every day and keeps the newest 14. To make one now: `docker compose exec web flask backup` (or **Back up now** in Settings, shown to the owner only).

Every teacher can use **Download my data** in Settings > Backups to get a zip of their own subjects, sources, plan versions, students and timetable (`manifest.json` lists everything). The newest zip is kept in `backups/exports/<account id>/`, and **Delete everything** removes it.

To restore into an empty database:

1. `docker compose stop web worker worker-local worker-embed`
2. `docker compose exec db dropdb -U chalkboard chalkboard && docker compose exec db createdb -U chalkboard chalkboard`
3. `docker compose run --rm web flask restore /app/backups/<file>`
4. `docker compose up -d`

`flask restore` refuses a database that already has tables. It also deletes the `backups/exports/` folder, because restored account ids can be reused.

Configuration (environment variables):

- `CHALKBOARD_DATABASE_URL`: SQLAlchemy URL of the PostgreSQL database.
- `CHALKBOARD_SECRET_KEY`: key that signs sessions.
- `CHALKBOARD_DATA_DIR`: where uploaded files and other data are stored.
- `CHALKBOARD_BACKUP_DIR`: where backups are written.
- `CHALKBOARD_DAILY_BACKUP`: `true` (default) lets the worker back up daily; `false` turns that off.
- `CHALKBOARD_OLLAMA_URL`: address of the Ollama server (default `http://localhost:11434`); Settings can override it.
- `CHALKBOARD_EMBED_MODEL`: embedding model (default `qwen3-embedding:0.6b`); Settings can override it.
- `CHALKBOARD_WRITE_MODEL`: writing model (default `qwen3.5:9b`); Settings can override it.
- `CHALKBOARD_SEARXNG_URL`: address of the SearXNG server (default `http://localhost:8888`; Compose sets `http://searxng:8080`).
- `CHALKBOARD_BASE_URL`: public address of this server (default `http://localhost:8000`); invite links are built from it, e.g. `https://chalkboard.example.org`.
- `CHALKBOARD_SMTP_HOST`, `CHALKBOARD_SMTP_PORT` (default `587`): the mail server used to send invites, e.g. `smtp.example.org`. Without a host, invites and password reset emails can't be sent.
- `CHALKBOARD_SMTP_SECURITY`: `starttls` (default), `ssl` or `none`.
- `CHALKBOARD_SMTP_USERNAME`, `CHALKBOARD_SMTP_PASSWORD`: sign-in for the mail server; leave the username empty for none.
- `CHALKBOARD_SMTP_PASSWORD_FILE`: path to a file holding the password (e.g. a Docker secret); wins over `CHALKBOARD_SMTP_PASSWORD`.
- `CHALKBOARD_SMTP_FROM`: the sender address, e.g. `Chalkboard <chalkboard@example.org>`.
- `CHALKBOARD_CONTACT_EMAIL`: the address teachers write to about their account and data, e.g. `owner@example.org`. Shown on the Terms and Privacy pages; leave it empty to tell teachers to ask the person who invited them.
- `SEARXNG_SECRET`: secret of the SearXNG container; set a real value in `.env` (`openssl rand -hex 32`).

Set a real `CHALKBOARD_SECRET_KEY` and `POSTGRES_PASSWORD` in a `.env` file next to `compose.yaml` for anything but local development. The password is placed inside the database URL, so use URL-safe values (no `@`, `:` or `/`): generate both with `openssl rand -hex 32`.

---

<sub>Created with ❤️ by Dunder Mifflin agents</sub>
