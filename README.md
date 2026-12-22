# RepoLens: Codebase Intelligence Engine

Backend milestone 1: ingest a public GitHub repository, parse its Python files and build a file dependency graph. Repository code is never executed.

## Setup (Python 3.11+ and Git)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env             # optional
python -m app.main               # http://127.0.0.1:8000/docs
pytest
```

## API (prefix `/api/v1`)

| Method | Path | Result |
|---|---|---|
| GET | `/health` | status |
| POST | `/repositories` | body `{"url": "https://github.com/owner/repo"}`, returns 201 and metadata including `calls_truncated` |
| GET | `/repositories` | all metadata |
| GET / DELETE | `/repositories/{id}` | one record / remove it |
| GET | `/repositories/{id}/files` | Python files and parse status |
| GET | `/repositories/{id}/symbols` | functions, classes, methods with line ranges |
| GET | `/repositories/{id}/imports` | import statements with line ranges |
| GET | `/repositories/{id}/calls` | call expressions, caller, resolution status, target (when known), and unresolved reason |
| GET | `/repositories/{id}/graph` | nodes, edges, incoming/outgoing, circular groups |

Errors are `{"detail": ...}` (request validation errors use FastAPI's list form): 404 unknown ID, 409 registry full, 413 size or count limit, 422 invalid input, 429 busy, 502 clone failed, 504 timeout.

## Design and safety

- Only `https://github.com/owner/repo` is accepted. The clone URL is rebuilt, redirects and non-HTTPS protocols are disabled, and no shell is used.
- Symlinks are not checked out or followed. Binary files and dependency/build directories are skipped.
- Clones are deleted right after analysis. Only the results are kept, in memory.
- Limits are set in `.env.example`.

## Limitations

- Data is lost on restart. Run a single worker. No database yet.
- No authentication or rate limiting. Do not expose it publicly as is.
- Public repositories only. Renamed repositories need their new URL.
- The size limit is polled during cloning, so it can be briefly exceeded. For hard limits, run in a container with a disk quota.
- The analysis timeout is checked between files.
- Import resolution is static and heuristic. Dynamic imports and custom path setups are missed. Function-level and `TYPE_CHECKING` imports count as edges, so some reported cycles never occur at runtime.
- Call extraction records the callee expression as written and conservatively resolves same-file/enclosing definitions, supported `from` imports and module imports, and `self.method()` within the current class. It does not match unrelated same-named definitions or follow uncertain re-exports. `self.method()` targets are marked `likely` because subclasses can override them; other supported resolutions are `resolved`, and all other calls are `unresolved` with a short reason. At most 10,000 calls are stored per repository; metadata sets `calls_truncated` when additional calls were found. Callee text is truncated to 500 characters. Parameters and local assignments shadow names for the whole function, including calls before the assignment. Calls in decorators and default arguments are attributed to the enclosing scope because they execute while defining the function. Calls in lambda bodies use the nearest named function or method; class-body calls use the enclosing function when one exists, otherwise their caller is null.
- `circular_dependencies` lists groups of mutually dependent files, not every individual cycle path.
- List endpoints are not paginated.
- Not built yet: PostgreSQL, frontend, AI features.
