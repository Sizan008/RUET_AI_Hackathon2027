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

## Phase 4 · Deployment code and teammate handoff

The public API still accepts GET /health and POST /decide. In relay mode the
same Uvicorn process also accepts one authenticated inference worker on the
WebSocket path /model-relay. The worker connects out from the Ubuntu machine
running qwen2.5:3b. The laptop needs outbound internet access; Ollama listens
on loopback. The team does not need an inference domain or router port mapping.

**Who does what:** the developer applies the patch and runs local tests. The
teammate connects the repository to Render, starts the worker on the model
host, verifies the public URL and completes submission. No public result is
recorded until the deployment check runs on that URL.

### Developer · verify the code locally

Use the existing virtual environment from the repository root:

```bash
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

For an end-to-end local test with your real model, warm Ollama and start the
local-mode API in one terminal. Stop an older API process before reusing its
port. Local mode connects directly to the existing loopback Ollama.

```bash
ollama run qwen2.5:3b "Reply OK"
MODEL_TRANSPORT=local python -m uvicorn night_watch.main:app --port 8000 --workers 1
```

From a second terminal at the same project root:

```bash
source .venv/bin/activate
python scripts/check_deployment.py "$HOME/Downloads/Night_Watch_Night_0.json" \
  --base-url http://127.0.0.1:8000 --report phase4-report.json
```

### Teammate · publish the API and connect Qwen

1. Before the organiser's cutoff, ensure the selected GitHub branch includes
   the application, tests, scripts and root render.yaml. Keep the real .env
   out of Git. The repository owner can grant Render access to the private
   repository.
2. In the Render dashboard choose New → Blueprint, select that repository
   and the correct branch, review the Free web service and apply. The service
   builds with requirements.txt and binds Uvicorn to 0.0.0.0 on Render's PORT.
   Keep one worker and one instance because each session lives in memory.
   Auto-deploy is off in the blueprint. Copy the public HTTPS base URL.
3. In the Render service's Environment settings, privately retrieve the
   generated MODEL_RELAY_TOKEN. Render sets MODEL_TRANSPORT=relay. Share the
   token privately only with the operator of the model host. If it leaks,
   replace it on Render and restart the worker with the new token. Keep the
   public API URL and the private token separate.
4. On the Ubuntu PC with the installed model, use this patched project and
   install requirements.txt in the venv. Keep Ollama bound to its normal
   loopback address. Run the following, replacing the sample URL with the
   actual one. The worker asks for the secret via a hidden prompt. A trusted
   local .env may alternatively provide MODEL_RELAY_TOKEN.

```bash
cd "$HOME/Documents/Night Watch"
source .venv/bin/activate
python -m pip install -r requirements.txt
ollama list
ollama run qwen2.5:3b "Reply OK"
export NIGHT_WATCH_URL='https://YOUR-SERVICE.onrender.com'
python scripts/model_worker.py --base-url "$NIGHT_WATCH_URL"
```

Wait for **Worker connected. Waiting for model requests.** The worker uses
WSS for remote connections, sends its credential in a header, and retries
connection failures after five seconds. Only rule text crosses the relay.
Returned conditions pass the Phase 3 compiler validation. Keep this machine
powered, online, awake and running Ollama and the worker throughout evaluation.
A disconnected worker can cause a ruleset needing inference to receive 422.
A Render restart creates fresh in-memory session state.

### Teammate · public acceptance and submission

Run from a separate terminal with the real public URL and practice JSON:

```bash
cd "$HOME/Documents/Night Watch"
source .venv/bin/activate
export NIGHT_WATCH_URL='https://YOUR-SERVICE.onrender.com'
python scripts/check_deployment.py "$HOME/Downloads/Night_Watch_Night_0.json" \
  --base-url "$NIGHT_WATCH_URL" --report phase4-report.json
```

The check polls /health at five-second intervals during initial readiness, up
to 90 seconds. Each subsequent /decide call has a separate eight-second
wall-clock deadline. The test compares the seven practice replies, then skips
seq 2 in a fresh session and sends a RULES_UPDATE at seq 3. A varying numeric
threshold exercises fallback on a normally uncached English rule. It verifies
the gap duration, stale replay and decisions below, at and above that threshold.
Finally it sends 30 concurrent payments in reverse sequence and validates each
resulting balance. The report contains one entry per request with status when
available, elapsed time and correctness. A failure returns a nonzero exit.
The readiness polling ends once the service is ready. A free service can
still sleep or restart. Local results and health pings alone cannot establish
public end-to-end timing.

Expected successful summary: **PASS: 44 requests under 8s**. If the combined
check returns 422, inspect the laptop worker console, check the model tag and
run the local check_qwen.py probe. For a 403 during worker startup, verify
the token, relay mode and that a second worker is not already connected.
A timeout on a cold model requires measuring the actual model host and warming
it before evaluation. Preserve the eight-second acceptance threshold.

Submission handoff: collect the public HTTPS base URL, correct GitHub repo link,
and the short explanation video. For the video show a practice transfer and
its matched rule, then the ordered burst and measured deadline results. Use
the organiser's Bangladesh-time cutoff (10 Dec, 10 PM for commits and deploys),
repository visibility instructions and required uptime window. Submit verified
URLs through the organiser's form. AI coding assistant: OpenAI Codex.

Provider docs: [Render Blueprints](https://render.com/docs/blueprint-spec),
[WebSockets](https://render.com/docs/websocket), [free service lifecycle](https://render.com/docs/free).
