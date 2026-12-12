# Mizan API (MVP)

FastAPI backend for `frontend/mizan-workbench.html`: accounts with JWT, the onboarding profile, and the
legal workbench. It also serves the page, so the browser only ever talks to one origin.

## Run

From `backend/`, with the workbench's virtual environment:

```
../legal-workbench/.venv/Scripts/python -m pip install -r requirements.txt
cp .env.example .env          # then set MIZAN_JWT_SECRET
../legal-workbench/.venv/Scripts/python -m uvicorn mizan_api.main:create_app --factory --port 8000
```

Open http://localhost:8000. The real workbench loads the collection at startup (about 30 s; `GET /api/health`
says `ready`). `MIZAN_WORKBENCH=mock` starts at once with canned answers from the sample chunks.

## Endpoints

| Method | Path | Auth | Body → Response |
| --- | --- | --- | --- |
| POST | `/api/auth/signup` | – | `{username, password}` → `{access_token, token_type, user}` (201; 409 if taken) |
| POST | `/api/auth/login` | – | `{username, password}` → same (401 if wrong) |
| GET | `/api/me` | Bearer | → `user` |
| PUT | `/api/profile` | Bearer | `{background, intents[], domains[]}` → `user` |
| POST | `/api/workbench` | Bearer | multipart `question`, `lang` (fr/ar), `files` (PDF/DOCX, ≤ 5, ≤ 20 MB) → `{answer, refused, citations[], passages[]}` |
| GET | `/api/health` | – | → `{ok, workbench}` |
| GET | `/api/pdf?url=` | – | a Journal Officiel issue (joradp.dz URL) → the PDF, same-origin |

`user` is `{username, role, profile, created_at}`. The role is the onboarding *background*
(`pro | student | business | citizen`); `profile` is `null` until the onboarding is completed or skipped,
which is when the page asks it.

A question with documents attached is a document check (the `instruction` + `document` task of the
competition); a question alone is a question task. Each citation carries `page_url`, the Journal Officiel
issue on joradp.dz, for the page's source viewer.

## Notes

- Users are in SQLite (`data/mizan.db`, not committed). Passwords are bcrypt hashes; usernames are unique
  whatever their case.
- Without `MIZAN_JWT_SECRET` a random secret is used and every session ends when the server restarts.
- The source viewer reads the PDFs through `/api/pdf`, because joradp.dz blocks cross-origin reads. They
  come from the local copy of the issues (`MIZAN_PDF_DIR`, default `../../Melio_team-pdfs/data`, a worktree
  of the commit that still held them), else are downloaded once from joradp.dz into `data/pdf-cache/`.
  Citations carry `page` and `highlight` (the passage text), which the viewer finds and highlights.
- One request runs one task through the competition pipeline (guardrails, Executor, Judge): 20 s to 2 min.

## Tests

```
../legal-workbench/.venv/Scripts/python -m pytest -q
```
