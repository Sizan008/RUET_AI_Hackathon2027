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
| Compiler | `night_watch/compiler.py` caches 256 rule texts and requests a JSON condition from Gemini for other wording. A failed ruleset returns 422 and consumes its sequence. |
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

### Configure Gemini

Set LLM_API_KEY to a fresh Google AI Studio key in the gitignored root .env.
Copy LLM_BASE_URL and LLM_MODELS from .env.example, or use their identical
built-in defaults. Existing installations can keep unrelated .env entries.
The API submits the keyword catalogue and rule text to Google's OpenAI-compatible
chat/completions endpoint. Model-specific rejection, throttling, service failure
or malformed output advances to the next configured model while time remains.
HTTP 401/403 stops the attempt. All candidates share one compilation deadline
(default 5 seconds, further limited by the remaining request budget).

Run `python scripts/check_gemini.py` for a real provider call and verify the
6999/7000/7001 decision boundary. Unit tests mock provider responses.
Start Uvicorn using the single-worker command above. From a second terminal:

```bash
source .venv/bin/activate
python scripts/check_deployment.py "$HOME/Downloads/Night_Watch_Night_0.json" --base-url http://127.0.0.1:8000 --report phase4-report.json
```

### Send an event in Swagger UI

Open http://127.0.0.1:8000/docs, expand **POST /decide**, then click
**Try it out**. In **Request body**, choose **1. Start a session** from
the examples dropdown and click **Execute**. Expect HTTP 200 with an ACK.
Select **2. End the same session** and execute again. To try edited events
as a fresh night, choose a new session_id and use it in both requests.

## Phase 4 · Render handoff

Choose the branch containing this patch and render.yaml. Configure the new
LLM_API_KEY in the service's Environment settings, including on existing
Blueprint services. Set LLM_BASE_URL, LLM_MODELS and LLM_TIMEOUT_SECONDS to
the .env.example values. Build with requirements.txt and start one Uvicorn
worker on 0.0.0.0:$PORT. Keep one instance. The service calls Gemini directly.
The previous MODEL_TRANSPORT, MODEL_RELAY_TOKEN, OLLAMA_BASE_URL and LLM_MODEL
settings can be removed. The laptop can go offline once the service is deployed.

Verify /health then rerun the deployment command with the public HTTPS origin
and --report phase4-public-report.json. Expect 44 correct responses under
eight seconds each, including the missing slot and real compilation scenario.
Provider latency, quota and model access must be checked on the team's key.
Submit the public URL, repository link and explanation video following organiser
cutoffs. Keep keys out of commits, screenshots and the video.

AI coding assistant: OpenAI Codex.
