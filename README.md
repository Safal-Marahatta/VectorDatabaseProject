# Feline Finder

A lost-cat search web app. Upload a photo of a cat, and PostgreSQL with pgvector finds the most
similar found cats using CLIP image embeddings. There are no accounts or logins.

`db/schema.sql` is the single source of truth for the database. The first Alembic migration
runs that file as is. Later schema changes go in new migrations.

**Project status:** the backend search is complete. The website has the home page and Find a Cat.

## Quick demo

With the stack running, load the fictional demo cats once:

```bash
docker compose exec api python /app/scripts/seed_demo.py
```

Open <http://localhost:5173/find> and upload a photo from `data/demo_search_photos/`. Those are
cropped, mirrored copies of cats in the demo set, so the matching cat should come first. The first
search takes a few extra seconds while the model loads.

## Prerequisites

| Tool | Version | Needed for |
| --- | --- | --- |
| Docker Desktop | current | All Docker setups, and the database in the hybrid setup |
| Python | 3.11 or newer | Running the backend without Docker |
| Node.js | 22 | Running the frontend without Docker, and `npm run gen:api` |

## Run everything with Docker (recommended)

Start Docker Desktop first. The first run downloads images and can take a few minutes.

Windows (PowerShell):

```powershell
Copy-Item .env.example .env
docker compose up -d --build
```

Mac/Linux:

```bash
cp .env.example .env
docker compose up -d --build
```

| What | URL |
| --- | --- |
| Web app | <http://localhost:5173> |
| API health check | <http://localhost:8000/api/health> |
| API docs | <http://localhost:8000/api/docs> |
| PostgreSQL | `127.0.0.1:5433`, user and password from `.env` |

The `api` container applies the migrations each time it starts.

```bash
docker compose ps             # service status
docker compose logs -f api    # follow one service's logs
docker compose down           # stop, keeping the data
docker compose down -v        # stop and DELETE the database
```

## Run without Docker

### Option A: database in Docker, everything else on your machine

This is the easiest route without Docker for the application, because pgvector needs no
installation.

Windows (PowerShell):

```powershell
Copy-Item .env.example .env
docker compose up -d db

# Terminal 1: API
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Terminal 2: worker
cd backend
.\.venv\Scripts\Activate.ps1
python -m worker.embed_worker

# Terminal 3: frontend
cd frontend
npm install
npm run dev
```

On Linux, run this before `pip install -r requirements-dev.txt` to avoid downloading several GB
of GPU libraries: `pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 torchvision==0.29.2`.

If PowerShell blocks `Activate.ps1`, run
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal first.

Mac/Linux:

```bash
cp .env.example .env
docker compose up -d db

# Terminal 1: API
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Terminal 2: worker
cd backend
source .venv/bin/activate
python -m worker.embed_worker

# Terminal 3: frontend
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>.

### Option B: no Docker at all

You need PostgreSQL 16 with pgvector 0.8 or newer. The other three extensions ship with
PostgreSQL's contrib modules.

- **Debian/Ubuntu**, with the [PGDG apt repository](https://www.postgresql.org/download/linux/):
  `sudo apt install postgresql-16 postgresql-16-pgvector`
- **Mac:** `brew install postgresql@16`, then build pgvector against it using the
  [pgvector instructions](https://github.com/pgvector/pgvector#installation).
- **Windows:** install PostgreSQL 16, then compile pgvector from an "x64 Native Tools Command
  Prompt" using the [Windows instructions](https://github.com/pgvector/pgvector#windows).
  This requires Visual Studio's C++ tools.

Create the role and database. The role must be a superuser because `CREATE EXTENSION vector`
requires it and the tests create databases:

```sql
CREATE ROLE feline LOGIN SUPERUSER PASSWORD 'change_me';
CREATE DATABASE feline_finder OWNER feline;
```

In `.env`, change port `5433` to your server's port (normally `5432`) in both `DATABASE_URL`
and `TEST_DATABASE_URL`. Then follow the three terminals in Option A, skipping
`docker compose up -d db`.

## Verify that it works

1. <http://localhost:8000/api/health> returns `"status":"ok"` and lists `citext`, `cube`,
   `earthdistance` and `vector`.
2. <http://localhost:5173> shows a small "API connected" indicator under the heading.
3. Run the backend tests:

   ```bash
   docker compose exec api pytest
   ```

   Without Docker, run `pytest` inside `backend/` with the virtual environment active.

The tests create a separate database (`TEST_DATABASE_URL`), apply the real migration to it,
and drop it on the next run. The name must end in `_test`, or the tests refuse to run.

To look around the database:

```bash
docker compose exec db psql -U feline -d feline_finder
```

Then try `\dt`, `\dv`, `\dm`, or `\df search_cats_clip_b32`.

## Adding found cats

There are no accounts, so the API is read-only apart from searching. To add found cats, put a
photo in `data/demo_cats/<folder>/`, add a row to `CATS` in `scripts/seed_demo.py`, and run it:

```bash
docker compose exec api python /app/scripts/seed_demo.py
```

The script skips cats that already exist. The worker then embeds the new photos.

## API

Open <http://localhost:8000/api/docs> to try these in the browser.

| Method and path | Purpose |
| --- | --- |
| `POST /api/search` | Find the cats most similar to 1-5 photos, with optional `lat`, `lon`, `radius_km` and `found_after`. Add `?aggregation=max`, `mean` or `centroid`. The photos are not stored |
| `GET /api/cats/{id}` | Cat details, photos and status history |
| `GET /api/shelters/{id}` | One shelter |
| `GET /api/shelters/{id}/cats` | Cats of a shelter (`status`, `page`, `page_size`) |
| `GET /api/enums` | Allowed values for sex, coat pattern and status |
| `GET /api/admin/embedding-progress` | Embedding job counts per status |

Errors always have the form `{"error": {"code": "...", "message": "..."}}`.

The worker refreshes `cat_centroid_clip_b32` when it starts and every 24 hours after that, so
`aggregation=centroid` only sees cats embedded before the last refresh. Run
`docker compose restart worker` to refresh it immediately.

## The embedding worker

The worker runs as its own process and consumes a job queue stored in PostgreSQL. Inserting a
photo creates its jobs through a database trigger. The worker then:

1. Claims up to 16 pending jobs atomically with `FOR UPDATE SKIP LOCKED`.
2. Loads the images and embeds them as one batch.
3. Stores each vector and marks its job `done` in one transaction.

A job that fails goes back to `pending` with the error in `last_error`, and becomes `failed`
after 3 attempts. Jobs left `running` for over 10 minutes by a crashed worker are released.

The first start downloads the CLIP weights (about 350 MB). Docker keeps them in the
`model_cache` volume.

```bash
docker compose logs -f worker              # throughput per batch
docker compose up -d --scale worker=2      # run two workers at once
docker compose up -d --scale worker=1      # back to one
docker compose exec db psql -U feline -d feline_finder -c "select * from v_embedding_progress"
```

`GET /api/admin/embedding-progress` returns the same numbers.

Tests marked `model` load the real weights. To skip them: `pytest -m "not model"`.

## Frontend commands

Run these inside `frontend/`. They need `npm install` on your machine, even if the app itself
runs in Docker.

| Command | Purpose |
| --- | --- |
| `npm run gen:api` | Regenerate `src/api/types.ts` from the running API. Do this after API changes |
| `npm run typecheck` | Strict TypeScript check |
| `npm run lint` | ESLint |
| `npm run format` | Prettier |
| `npm run build` | Production build into `frontend/dist` |

FastAPI serves `frontend/dist` with an SPA fallback whenever that folder exists. In
development, the Vite dev server serves the frontend and proxies `/api` and `/media` to the API.

## Database migrations

```bash
docker compose exec api alembic current       # show the applied revision
docker compose exec api alembic upgrade head  # apply new migrations
docker compose exec api alembic downgrade -1  # undo the last one
```

Write new migrations by hand and do not use `--autogenerate`, because the schema is defined in
SQL. Keep `app/models.py` in step: `tests/test_models.py` fails if it drifts from the database.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `failed to connect to the docker API` | Docker Desktop is not running |
| `copy .env.example to .env` | The `.env` file is missing |
| Port 5433, 8000 or 5173 is already in use | Change `POSTGRES_HOST_PORT`, `API_HOST_PORT` or `FRONTEND_HOST_PORT` in `.env`. If you change the database port, update the URLs too |
| The database connection stalls on Windows | Use `127.0.0.1` rather than `localhost` in `.env` |
| `copy .env.example to .env` after updating the project | A new setting was added. Copy the new lines from `.env.example` into `.env` |
| The password was changed after the first start | Postgres keeps the original password. Change it back, or run `docker compose down -v` to delete the database and start again |

## Dependencies beyond the core stack

| Package | Why it is here |
| --- | --- |
| `python-multipart` | Required by FastAPI to read form and file uploads |
| `pillow` | Decodes uploads to check their real type, width and height |
| `torchvision` | Required by `open_clip_torch` for image preprocessing |
| `numpy` | The embedder's output format, and what pgvector stores from |
| `httpx2` (dev) | Required by FastAPI's `TestClient` |
| `postcss`, `autoprefixer` (dev) | Tailwind CSS 3 runs as a PostCSS plugin |
| `typescript-eslint`, `@eslint/js`, `globals` (dev) | ESLint for TypeScript and browser code |
| `eslint-plugin-react-hooks`, `eslint-plugin-react-refresh` (dev) | React correctness rules |
| `eslint-config-prettier` (dev) | Stops ESLint formatting rules from conflicting with Prettier |
| `@types/react`, `@types/react-dom`, `@types/node` (dev) | Type definitions for strict TypeScript |
