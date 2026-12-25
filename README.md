# RepoLens: Codebase Intelligence Engine

RepoLens ingests a public GitHub repository, parses its Python files, builds a file dependency graph, and traces statically resolved function calls. Repository code is never executed.

## Setup (Python 3.11+ and Git)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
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
| GET | `/repositories/{id}/calls` | call expressions, caller, resolution status (`resolved`, `likely`, `builtin`, or `unresolved`), target (when known), and unresolved reason |
| GET | `/repositories/{id}/graph` | nodes, edges, incoming/outgoing, circular groups |
| GET | `/repositories/{id}/code-health` | thresholded Tree-sitter function and import-graph findings with source locations |
| GET | `/repositories/{id}/architecture/summary` | detected API frameworks, endpoint counts, warnings, and truncation |
| GET | `/repositories/{id}/architecture/endpoints` | filtered and paginated API endpoints |
| GET | `/repositories/{id}/architecture/endpoints/{endpoint_id}` | endpoint details and its graph subgraph |
| GET | `/repositories/{id}/architecture/models` | database models |
| GET | `/repositories/{id}/architecture/findings` | architecture findings |
| GET | `/repositories/{id}/trace?path=...&symbol=...&max_depth=5` | bounded call tree, unresolved leaves, confidence, and truncation status |
| POST | `/repositories/{id}/insights` | AI-generated repository insights |
| POST | `/repositories/{id}/questions` | AI-generated answer for `{"question": "..."}` |

Errors are `{"detail": ...}` (request validation errors use FastAPI's list form): 404 unknown ID, 409 registry full, 413 size or count limit, 422 invalid input, 429 busy, 502 clone failed, 504 timeout.

Open `http://127.0.0.1:8000/` for the browser UI. It accepts a GitHub repository URL, lets you choose a function or method, and displays an expandable trace. Builtin and unresolved calls are hidden by default; the checkbox reveals them and always reports their hidden count. Unresolved reasons are translated into plain English in the trace view. Source links use the exact commit SHA captured from the shallow clone. Trace expansion is capped at depth 10 and 1,000 nodes; the response sets `truncated` and marks the affected node when a cap stops expansion. `max_depth` defaults to 5.

## Next.js frontend

The separate TypeScript/Tailwind frontend is in `frontend/` and uses the backend at `http://127.0.0.1:8000` by default. Run both servers:

```powershell
# Terminal 1
cd backend
.\.venv\Scripts\Activate.ps1
python -m app.main

# Terminal 2
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Set `NEXT_PUBLIC_REPOLENS_API_URL` if the backend runs at a different URL. The backend CORS default permits `http://localhost:3000`.

## Gemini AI features

Set `GOOGLE_API_KEY` in `backend/.env` to enable Generate Insights and AI Q&A.
`LLM_MODEL` is optional; it defaults to `gemini-2.0-flash`. The checked-in
`backend/.env.example` contains empty entries for both settings. AI requests run
only after a user action. The backend retains bounded function and import source
in memory for the lifetime of the analyzed repository, treats repository content
as untrusted, gives the model no tools, and only returns citations for source
lines included in the model context.

## Code health

The dashboard's Code health section reports cyclomatic complexity, function
length, incoming/outgoing file coupling, circular file groups, and duplicate
function bodies. Function metrics and normalized syntax hashes come from the
existing Tree-sitter parse; file coupling and cycles use the analyzed import
graph. Duplicate matching ignores comments, identifier names, and literal
values, and excludes functions below the configured minimum statement count.
Every finding includes its measured value, configured threshold, and an
evidence file/line. Thresholds are set with the `CODE_HEALTH_*` entries in
`backend/.env.example`. Findings are not combined into an overall score.

## API architecture

API endpoint facts are extracted statically from the Tree-sitter parse during
ingestion; repository code is never imported or executed. The initial
architecture phase detects FastAPI apps and routers, static route decorators,
`api_route`, `add_api_route`, and nested `include_router` prefixes. Dynamic
paths or methods are reported as `unresolved`. The endpoint list supports
method/text filtering and pagination, and handler source links use the
analyzed commit SHA. Flask/Django adapters, call graphs, SQLAlchemy models,
and architecture findings are not yet included in this phase.

## Change impact groundwork

During ingestion, RepoLens also builds a bounded in-memory dependency index
from the existing Python parse and resolved-call facts. It records symbol and
module containment, internal imports, resolved and unresolved calls, local
class inheritance and statically resolved references, together with source
evidence. Function signatures and call argument shapes are retained for later
parameter-change analysis. Reverse breadth-first traversal reports direct and
indirect dependents separately from outgoing dependencies; class and module
selection includes contained definitions without treating containment itself
as impact.

The current backend also estimates delete, rename, move, parameter-change,
and body-modification impact from that index. It records exact imported symbol
names and package re-exports, retains literal strings at dynamic access call
sites as uncertain evidence, and checks statically resolved calls against a
new function signature without executing repository code. Move analysis
reports dependencies and relative imports for the selected component; because
no destination path is supplied, it cannot determine destination-specific
import validity or cycles. The configurable point breakdown and Low/Medium/High/
Critical thresholds use `IMPACT_SCORE_*` settings in `backend/.env.example`.
The Change Impact API is available at
`GET /repositories/{id}/impact/components` and
`POST /repositories/{id}/impact/analyze`. It accepts indexed component IDs,
returns bounded impact paths with commit-pinned evidence links, and includes
statically linked FastAPI endpoints, SQLAlchemy model operations, and pytest/
unittest-related test nodes where those facts are available. Literal test
requests match parameterized route segments; fixture parameters link to
uniquely visible pytest fixtures. Endpoint-request links require a literal path
and a statically recognized `TestClient`, `requests`, or `httpx` caller;
unresolved client fixtures are not guessed. Filename-only test matches are
shown as heuristic candidates and leave the test-scoring input incomplete.
SQLAlchemy links require statically
recognized imports and Session evidence, and operations that cannot be tied to
a model remain `unknown` rather than being guessed. Database details also
include the selected component's resolved outgoing call chain, separately from
the dependents used for impact scoring. Scores mark missing or truncated
analysis inputs as incomplete. The Change Impact dashboard is not yet
implemented.

## Design and safety

- Only `https://github.com/owner/repo` is accepted. The clone URL is rebuilt, redirects and non-HTTPS protocols are disabled, and no shell is used.
- Symlinks are not checked out or followed. Binary files and dependency/build directories are skipped.
- Clones are deleted right after analysis. Only the results are kept, in memory.
- Function and import source retained for AI is bounded per item and per repository. Provider keys are read from the ignored `backend/.env` and are never returned by the API.
- Code-health analysis retains metrics and syntax hashes, not additional source text. It is capped at 25,000 function metrics, 2,000,000 syntax-hash nodes, and 2,000 returned findings; the response marks capped results as truncated.
- Limits are set in `.env.example`.

## Limitations

- Data is lost on restart. Run a single worker. No database yet.
- No authentication or rate limiting. Do not expose it publicly as is.
- Public repositories only. Renamed repositories need their new URL.
- The size limit is polled during cloning, so it can be briefly exceeded. For hard limits, run in a container with a disk quota.
- The analysis timeout is checked between files.
- Import resolution is static and heuristic. Dynamic imports and custom path setups are missed. Function-level and `TYPE_CHECKING` imports count as edges, so some reported cycles never occur at runtime.
- Call extraction records the callee expression as written and conservatively resolves same-file/enclosing definitions, supported `from` imports and module imports, `self.method()` within the current class, and methods on a local variable assigned once from a repository class constructor. A `with Class() as value` binding is resolved only when that class's `__enter__` directly returns `self`. Local-instance targets are marked `likely`; ambiguous classes, reassigned or branch-assigned variables, and undefined methods remain unresolved. It does not match unrelated same-named definitions or follow uncertain re-exports. `self.method()` targets are marked `likely` because subclasses can override them; unshadowed calls to Python built-ins are marked `builtin`, and other supported resolutions are `resolved`; calls that cannot be resolved are `unresolved` with a short reason. At most 10,000 calls are stored per repository; metadata sets `calls_truncated` when additional calls were found. Callee text is truncated to 500 characters. Parameters and local assignments shadow names for the whole function, including calls before the assignment. Calls in decorators and default arguments are attributed to the enclosing scope because they execute while defining the function. Calls in lambda bodies use the nearest named function or method; class-body calls use the enclosing function when one exists, otherwise their caller is null.
- `circular_dependencies` lists groups of mutually dependent files, not every individual cycle path.
- List endpoints are not paginated.
- Not built yet: PostgreSQL.
