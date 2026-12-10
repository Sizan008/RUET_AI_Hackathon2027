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

## Phase 3 · Rule decisions and balances

Start and update events compile enabled English rules in priority and ID order.
A session has one asynchronous processor. Pending duplicate requests share the
same result while compilation yields to other sessions. Rule changes preserve
history, past responses and open holds.

| Module | Responsibility |
|---|---|
| English parser | `night_watch/english.py` recognises explicit grammar, protects quoted literals and extracts the outcome and stop flag. |
| Compiler | `night_watch/compiler.py` caches 256 rule texts and requests a JSON condition from Ollama for other wording. A failed ruleset returns 422 and consumes its sequence. |
| Rule evaluator | `night_watch/rule_tree.py` validates condition structure and types, evaluates nested groups and produces ordered matches. |
| Fact lookup | `night_watch/features.py` defines each official window, key, filter, aggregation and current-event exception. Missing values become null. |
| Ledger | `night_watch/ledger.py` maintains available balances, reservations, frozen accounts, hourly capacity, settlement and confirmed payees. |

Incoming money always credits the account. Outgoing payments first check
freeze and funds. A final HOLD reserves once. LEGIT captures a reservation and
credits an INTERNAL destination. FRAUD releases the source reservation.
Ordinary money events use deterministic Python. Only rule text and keyword
definitions go to the model. Transaction memos and histories stay in the API.

**Multiple matching rules.** The supplied documents specify evaluation order
and stop behavior. For the unspecified final aggregation, this implementation
uses DECLINE, then HOLD, then APPROVE in descending severity. It returns unique
fraud reasons in match order, with NONE when no fraud reason remains.
The policy is isolated in `rule_tree.evaluate` pending organiser clarification.

### Verify Phase 3

Run the unit suite and start Uvicorn using the local setup commands above.
Download the organiser's practice JSON to Downloads. From a second terminal
inside the project with the virtual environment active:

```bash
python scripts/replay_night.py "$HOME/Downloads/Night_Watch_Night_0.json"
```

The runner starts a fresh session, follows the practice delivery wave (4 before
3), checks HTTP status, graded fields and the presence of explanations. Expect
seven deliveries to pass and sequence 6 to HOLD 15000 against an opening 80000,
with R-ATO-03 and available balance 65000. Use `--base-url` for a different port.

### Verify the optional model path locally

The practice rules compile offline. The fallback uses the root .env settings
OLLAMA_BASE_URL, LLM_MODEL (qwen2.5:3b) and LLM_TIMEOUT_SECONDS (default 5
seconds for a whole ruleset). An adapter failure or malformed tree returns 422.
A compiled start failure leaves the default in effect. A failed update retains
the previous compiled ruleset. Shape checks cannot prove translation accuracy.

```bash
ollama list
curl -fsS http://127.0.0.1:11434/api/tags
ollama run qwen2.5:3b "Reply OK"
python scripts/check_qwen.py
```

If Ollama is stopped, run `ollama serve` in a separate terminal before the
probe. The probe forces a real fallback and verifies amounts just below, at
and above 7000. Local unit tests exercise model success, failure, invalid
trees and concurrent requests using a test double. Phase 4 measures the
deployed service including live model latency under load.

AI coding assistant: OpenAI Codex.

### Send an event in Swagger UI

Open http://127.0.0.1:8000/docs, expand **POST /decide**, then click
**Try it out**. In **Request body**, choose **1. Start a session** from
the examples dropdown and click **Execute**. Expect HTTP 200 with an ACK.
Select **2. End the same session** and execute again. To try edited events
as a fresh night, choose a new session_id and use it in both requests.

The fallback compiler normalises the observed Qwen fact name `txn.amount` to
`event.amount` before caching the validated condition. The payment-boundary
test exercises 6999, 7000 and 7001 Taka through the ledger.
