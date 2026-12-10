# RUET AI Hackathon 2027 - Night Watch

## Phase 2 · Event intake and session ordering

Night Watch accepts synthetic banking events at POST /decide. GET /health
returns HTTP 200 with {"status":"ok"}. Run one process and one replica because
session history and replay results live in memory. Restarting clears them.

### Local setup and checks

Run these commands in the project root with Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp -n .env.example .env
python -m unittest discover -s tests -v
python -m uvicorn night_watch.main:app --host 127.0.0.1 --port 8000 --workers 1
```

From another terminal:

```bash
curl -i http://127.0.0.1:8000/health
curl -i http://127.0.0.1:8000/decide -H 'Content-Type: application/json' -d '{}'
```

The second command should return HTTP 400 and {"error":"MISSING_FIELD"}.

### How one request is processed

- `night_watch/main.py` creates a store per app and maps results to HTTP.
- `night_watch/validation.py` checks JSON, the envelope and the 15 event
  schemas. Extra fields are ignored. A missing required field and a
  field with the wrong JSON type produce distinct 400 errors.
- `night_watch/ordering.py` owns a queue per session. The queue drains
  consecutive slots, shares pending results among duplicates, and retains
  status and body after completion. A monotonic timer skips a missing range
  once a buffered higher event has waited the configured gap. New arrivals
  do not restart that wait. Queue mutations run on one event loop without
  yielding; waiting for a slot yields control to other requests.
- `night_watch/processor.py` checks account references, keeps ordered
  history and records ruleset replacements and session end. The processor
  is passed to the scheduler so banking behavior can evolve independently.

A 400 leaves the slot available for correction. A changed known payload
returns 409 PAYLOAD_MISMATCH. A delivery for a skipped slot returns 409
STALE_SEQ. An exact duplicate after session end still receives its reply.

### Phase boundary

Non-money events receive ACK. Phase 2 validates, orders and records all six
money event types, but the money processor currently returns the development
response HTTP 501 MONEY_ENGINE_PENDING. This response consumes the valid slot
and is replayed for duplicates. The competition requires a graded 200 money
decision in the finished service. Phase 3 supplies ledger effects, features,
rule compilation, compilation-failure handling and transaction decisions.
Phase 4 verifies public deployment and the end-to-end eight-second limit.

AI coding assistant: OpenAI Codex.

### Send an event in Swagger UI

Open http://127.0.0.1:8000/docs, expand **POST /decide**, then click
**Try it out**. In **Request body**, choose **1. Start a session** from
the examples dropdown and click **Execute**. Expect HTTP 200 with an ACK.
Select **2. End the same session** and execute again. To try edited events
as a fresh night, choose a new session_id and use it in both requests.
