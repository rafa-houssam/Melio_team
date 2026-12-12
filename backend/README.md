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
| GET | `/api/auth/providers` | – | → `{password, google}`: sign-in methods offered |
| GET | `/api/auth/google` | – | redirects to Google; back at `/api/auth/google/callback`, then `/#google_token=…` |
| GET | `/api/me` | Bearer | → `user` |
| PUT | `/api/profile` | Bearer | `{name, background, intents[], domains[]}` → `user` (no `name`: kept) |
| POST | `/api/workbench` | Bearer | multipart `question`, `lang` (fr/ar), `files` (PDF/DOCX, ≤ 5, ≤ 20 MB) → `{answer, refused, citations[], passages[]}` |
| GET | `/api/health` | – | → `{ok, workbench}` |
| GET | `/api/pdf?url=` | – | a Journal Officiel issue (joradp.dz URL) → the PDF, same-origin |

`user` is `{username, name, provider, role, profile, created_at}`; `name` is what the page calls the user,
asked as the first onboarding step (a Google account starts with its first name). The role is the onboarding *background*
(`pro | student | business | citizen`); `profile` is `null` until the onboarding is completed or skipped,
which is when the page asks it.

A question with documents attached is a document check (the `instruction` + `document` task of the
competition); a question alone is a question task. Each citation carries `page_url`, the Journal Officiel
issue on joradp.dz, for the page's source viewer.

## Google sign-in

Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` (read from `backend/.env` or `legal-workbench/.env`); the
button appears when both are set. In the Google Cloud console, the OAuth client (type *Web application*) must
list this **authorized redirect URI**, exactly:

    http://localhost:8000/api/auth/google/callback

(and the deployed one, e.g. `https://<domain>/api/auth/google/callback`; behind a proxy set `MIZAN_PUBLIC_URL`).
The flow runs on the server (authorization code + PKCE): the client secret never reaches the browser. A Google
account gets its own user, linked by its Google id; it has no password.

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

## Moderation (`/admin`)

After each answer, the fast model checks the question: a request for help to commit, prepare or hide an
offence is flagged (questions about the law are not). A user with `MIZAN_FLAG_THRESHOLD` flags in
`MIZAN_FLAG_WINDOW_DAYS`, or one serious or confirmed flag, is listed on `/admin`. Administrators are the
accounts named in `MIZAN_ADMINS` (they sign in as usual; the menu then shows "Modération"). They confirm or
dismiss each flag, prepare a dossier, download it and record its transmission. Nothing is sent automatically.

## PDF export

"Enregistrer en PDF" (under each answer) and "Exporter la conversation (PDF)" (user menu) call
`POST /api/export/pdf`, which renders `mizan_api/pdf/template.html` (the design team's layout) with WeasyPrint.
WeasyPrint needs Pango: on Linux `apt install libpango-1.0-0 libpangoft2-1.0-0`; on Windows install MSYS2, then
`pacman -S mingw-w64-ucrt-x86_64-pango` (found in `C:/msys64/ucrt64/bin`, or set `MIZAN_PDF_DLLS`). Without it
the endpoint answers 503 and the rest of the app works.
