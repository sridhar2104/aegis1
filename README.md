# AEGIS — AI Disruption Recovery & Asset Response Orchestrator

> A storm closes a runway, or a signal fails on a rail corridor. **AEGIS spots it in the live feed, works out how far it
> spreads across flights, trains, crew and passengers, builds three costed recovery plans with confidence scores, finds
> the likely root cause and raises a work order, waits for a human controller to approve, then sends every affected
> traveller a personal message in their own language.** That takes about a minute, against roughly 45 minutes by hand.

**Stack:** Next.js 15 · Tailwind CSS v4 · Python · FastAPI · LangGraph · Gemini API · PostgreSQL / SQLite · WebSockets

## 🌐 Live demo

| | Link |
|---|---|
| **Control Tower** (operations controller) | **https://aegis1-delta.vercel.app** |
| Traveller self-service | https://aegis1-delta.vercel.app/passenger |
| API docs (Swagger) | https://aegis-backend-qz9a.onrender.com/docs |

Sign in with `controller` / `controller` (or `viewer` / `viewer` to look around, `supervisor` / `supervisor` to reset
the day). See [Sign-in and roles](#sign-in-and-roles).

> **First load can take ~50 s.** The backend runs on Render's free plan, which sleeps after 15 minutes without traffic.
> Open the API docs link once to wake it before a demo. Data resets whenever the backend restarts.
>
> **"This site can't be reached" / `ERR_CONNECTION_RESET`?** Some Indian ISPs (notably Jio) block every `*.vercel.app`
> site. The app is fine: try another network (mobile data from a different provider, office Wi-Fi) or Cloudflare's free
> 1.1.1.1 / WARP app. See [section 4c](#4c-deployment-vercel--render).

---

## 1. What it does (mapped to the brief)

| Requirement | Where it lives | How |
|---|---|---|
| Detect disruption from simulated feed | `agents/sentinel.py`, `sim/feeds.py` | 2 s feed loop. Rule layer (gust ≥ 35 kt, visibility, WMO thunderstorm codes; asset telemetry deviation + z-score) fires instantly, then Gemini classifies severity and duration as structured JSON. Baseline weather is **live Open-Meteo** (no key). **Flight/train status feed:** every departing flight and running train reports its delay every 2 s; 3+ Delhi departures or 2+ trains on one section with ≥25 min *unexplained* delay raise a status event (🛫 Departures late, 🚆 Trains late). **Live ADS-B:** real aircraft circling near Delhi are flagged as *holding* on the map. |
| Show impacted flights/trains, passengers, crew | `agents/impact.py` | NetworkX dependency graph (aircraft rotations, crew pairings, passenger connections). A BFS cascade gives the knock-on *waves* (animated on the map), delay propagation with slot-controlled reopening, missed connections, **crew duty-time (FDP 13 h) breaches** and priority passengers. |
| ≥ 2 recovery options + trade-offs + confidence | `agents/planner.py`, `engine.py`, `agents/critic.py` | **3 materially different strategies** per disruption type, each evaluated by a deterministic engine. *Cancel & Consolidate* uses **greedy local search** over cancellation sets. Pareto analysis, weighted ranking, radar chart, and a confidence score broken down into 4 explainable parts. |
| Controller approval → traveller notifications | `graph.py` (LangGraph `interrupt()`), `agents/comms.py` | Human-in-the-loop checkpoint: **Approve / Modify (protect flights, re-weight priorities) / Reject**, plus an "Ask the explainer" chat. On approval it sends thousands of notifications in **6 languages** (English, Hindi, Tamil, Telugu, Bengali, Marathi), priority passengers first. |
| Infra fault triage + work order + repair window | `agents/infra.py` | Ranked root causes, crew with the right skills, parts check, **log-normal P50/P90 repair window**. The P50 becomes the planner's outage duration, and the P50–P90 spread lowers confidence. |
| Dynamic re-planning | `agents/replanner.py` | Nowcast updates, field reports ("it's cable damage, not the relay") and work-order completion each trigger a **new revision** with a *what-changed* diff. Self-service choices are locked. |
| Self-service rebooking | `/passenger/[pnr]` | Accept / switch to a live alternative (flight, 1-stop or **rail**) / refund, with seat inventory updated live. |
| **Bonus** multilingual voice agent | `/passenger/[pnr]` + `agents/passenger.py` | Web Speech API (speech in and out, `hi-IN`, `ta-IN` …) plus Gemini intent and reply in the native script, with a keyword fallback. |
| **Bonus** vision crowd agent | `agents/crowd.py`, Crowd & Vision tab | Zone densities from the twin, and CCTV frame → Gemini Vision head-count, density, queue length and re-route advice. |
| **Bonus** automated work orders | Work Orders tab | Steps, safety note, crew ETA, parts source. **Mark repaired triggers an automatic re-plan.** |

All four minimum-scope items (detect → impact → ≥ 2 plans with confidence → approve → notify) are covered end to end
by `backend/tests/test_pipeline.py::test_weather_flow`.

## 1b. Data (mapped to the suggested data)

| Suggested data | Where it lives | What's there |
|---|---|---|
| Mock schedule of 50–100 flights/trains | `data/seed.py` → `generate_world()` | **105 trips: 83 flights + 22 trains** across 20 stations. Flights are chained into aircraft rotations with turnaround times; trains have stops and track segments. Fixed seed (42), so every run is identical. |
| Passenger bookings | `data/seed.py` | **~16,700 bookings** with PNR, fare class, loyalty tier, special needs (wheelchair, medical, unaccompanied minor, pet in cabin / hold), preferred language (6) and channel (WhatsApp / SMS / email). **~990 are connecting itineraries.** |
| Crew rosters | `data/seed.py` | **45 crew sets (23 flight, 22 train), 198 named crew members** with role, base, assigned legs, duty start and a 13 h FDP limit. 55% of flight crews start with tight duty time. Reserve crews (DEL 2, BOM 1, BLR 1), 7 maintenance gangs with skills and ETAs, and a parts inventory. |
| Public weather API | `sim/feeds.py` → `fetch_live_weather()` | **Open-Meteo** current conditions for DEL, BOM, BLR (no key). Refreshes every 10 min (retries after 60 s on failure); falls back to a simulated baseline when offline. `LIVE_WEATHER=0` turns it off. Each card shows whether its reading is `live`, `simulated` or `scenario`. |
| Simulated asset-health event stream | `sim/feeds.py` → `asset_tick()` | **13 assets** (track circuits, signal, point machine, overhead line, ILS, runway friction, jet bridges, baggage system, ground power unit, aircraft engine) each emit a reading every 2 s. Injected faults make readings drift toward failure; the Sentinel detects it with thresholds + a z-score. |

Extra feeds: a **flight/train status feed** (`status_tick()`, delays per departing flight / running train) and **live ADS-B**
aircraft positions from OpenSky, with adsb.lol / adsb.fi as automatic fallbacks (`sim/live_air.py`, see section 4b).

## 2. Why the design is trustworthy

1. **The LLM never does the arithmetic.** Delay propagation, crew legality, seat inventory, cost and CO₂ all come from
   `engine.py`. Gemini classifies, ranks root causes, explains trade-offs and writes messages. Every Gemini output is
   **schema-validated and clamped** by rules (for example, the storm duration can't move outside 0.6–1.6× the rules estimate).
2. **Every agent has a deterministic fallback.** No API key, a timeout or invalid JSON still gives a correct, complete
   demo. The UI marks each step `✦ gemini` or `rules`. When Gemini answers *503 high demand*, *504* or *429*, the
   call moves to the next model (`GENERATION_LLM_MODELS`, then `LLM_FALLBACK_MODELS`) until `LLM_TIMEOUT` runs out,
   and only then uses the rules.
3. **Glass-box:** a live agent reasoning trace, cost breakdowns, confidence components, the cases behind the
   historical-similarity score, and an immutable audit log (`human:*` vs `agent:*`, including AI-override flags).
4. **Humans stay in charge:** nothing irreversible runs without approval. A low-severity, high-confidence auto-approve
   policy exists but is off by default (`AUTO_APPROVE_LOW`).

### Confidence score
```
confidence = 0.35·constraint_satisfaction   (unresolved crew breaches, overnight strandings)
           + 0.25·data_freshness            (feed age; rail seat inventory adds 6 min staleness)
           + 0.20·forecast_certainty        (P50–P90 spread × strategy sensitivity to duration)
           + 0.20·historical_similarity     (similarity-weighted outcomes of past disruptions)
```

### Strategies
| Air (runway closure) | Rail (corridor block) |
|---|---|
| **A Hold & Delay**: retime, slot-controlled reopening (~24 arr/h), reserve crew | **A Hold for Repair**: hold until work-order P50 |
| **B Cancel & Consolidate**: local search cancels low-load round trips to free aircraft and crew | **B Divert**: alternate route, +55 min, no waiting |
| **C Multimodal Bridge**: short-haul passengers to Shatabdi / Vande Bharat (DEL⇄JAI, DEL⇄LKO) | **C Manual line-clear working**: paper authority, 15 km/h, headway |

Re-accommodation engine: priority-ordered (special assistance → pets → premium → connecting) and capacity-constrained. Options
are direct, 1-stop via hub, **air→rail**, **interline partner seats**, or a protected next-morning departure with hotel.
**Pet-safe:** each trip has a limited number of pet places by vehicle type (`PET_LIMIT` in `seed.py`, illustrative). Travellers with
a pet are only moved to, or offered, trips with a free place, and never to a partner airline.
**Families:** travellers linked by a `group` in `seed.py` (2–4 people on the same trips, each with their own PNR) are rebooked as one
party at the priority of their highest-ranked member. One of them can choose for everyone; a refund only covers the person who asks.

**Traveller self-service** also covers special needs (wheelchair, medical, pet: priority changes at once and staff see "please check")
and **Talk to a person**, which hands the chat to the **Help desk** tab, where a controller replies (`agents/helpdesk.py`).

### Cost model (₹, illustrative, see `engine.COST`)
Meals for delays over 2 h, hotels for overnight strandings, rebooking handling, goodwill on planned cancellations,
**airline-caused compensation for crew-legality cancellations**, reserve crew call-out, flight-delay ops cost,
cancelled-flight savings, rail transfers, interline seats, train diversion and manual working. A **reactive baseline**
(no reserves, no proactive rebooking) is computed for each disruption to report "₹ saved".

## 3. Architecture

```mermaid
graph LR
  F[Weather API · flight/train status · asset telemetry] -->|2s ticks| S(Sentinel)
  S --> T(Infra Triage) --> I(Impact) --> P(Planner + engine) --> C(Critic/Explainer)
  C -->|interrupt| H{{Controller}}
  H -->|modify| P
  H -->|approve| X(Execute) --> M(Comms) --> PAX[Travellers: SMS/WhatsApp/app/kiosk/voice]
  R(Re-planner) -.new info.-> I
  subgraph LangGraph StateGraph + SQLite checkpointer
  S;T;I;P;C;X;M
  end
  X --> DB[(PostgreSQL / SQLite)]
  C -. WebSocket .-> UI[Next.js Control Tower]
```

* `backend/app/graph.py`: LangGraph `StateGraph` with `interrupt()` approval and a SQLite checkpointer. Each
  re-plan runs as its own thread `<disruption>:r<n>`. If LangGraph isn't installed, `MiniRunner` gives the same
  routing and pause semantics.
* `backend/app/twin.py`: the digital twin. Base schedule, approved overlays per disruption, sim clock and stores.
* `backend/app/db.py`: portable persistence. SQLite by default, PostgreSQL via `DATABASE_URL`.
* Seed data: **83 flights, 22 trains, ~16,700 passengers, ~990 connecting itineraries, 198 crew in 45 sets** (55% of
  flight crews with tight duty), 13 assets with telemetry baselines, 7 maintenance gangs and a parts inventory. See section 1b.

## 4. Run it

You run **two programs at the same time**, each in its own terminal window:

| | Folder | Runs on | What it is |
|---|---|---|---|
| **1. Backend** | `backend/` | http://localhost:8000 | FastAPI + LangGraph agents, simulation, database |
| **2. Frontend** | `frontend/` | http://localhost:3000 | Next.js Control Tower UI. **This is what you open in the browser.** |

Start the backend first, then the frontend.

### Prerequisites
* **Python 3.11+** (`python --version`)
* **Node.js 20+** (`node --version`)
* *(Optional)* a **Gemini API key** from https://aistudio.google.com/apikey. Without it everything still works on the
  rules fallback. With it, the explanations, notifications, voice replies and vision use Gemini (the UI shows `✦ gemini`).

### Windows (PowerShell)

**Terminal 1: backend**
```powershell
cd aegis\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
copy .env.example .env                # optional: open .env and paste GEMINI_API_KEY=...
uvicorn app.main:app --reload --port 8000
```
Wait for `Application startup complete`. Check it at http://localhost:8000/api/health.

**Terminal 2: frontend**
```powershell
cd aegis\frontend
npm install
npm run dev
```
Open **http://localhost:3000**.

### macOS / Linux

```bash
# Terminal 1: backend
cd aegis/backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # optional: add GEMINI_API_KEY
uvicorn app.main:app --reload --port 8000

# Terminal 2: frontend
cd aegis/frontend
npm install
npm run dev                           # open http://localhost:3000
```
(`make install`, `make backend`, `make frontend` do the same on macOS/Linux.)

### Next time
You only install once. After that:
* **Backend:** `cd aegis\backend`, then `.\.venv\Scripts\Activate.ps1`, then `uvicorn app.main:app --reload --port 8000`
* **Frontend:** `cd aegis\frontend`, then `npm run dev`

### Pages
| URL | Who it's for |
|---|---|
| http://localhost:3000 | **Operations controller**: map, impact, recovery plans, approval, work orders, crowd |
| http://localhost:3000/passenger | **Traveller** self-service: pick a sample PNR |
| http://localhost:3000/passenger/<PNR> | One traveller's rebooking page with the 🎙 voice assistant (use Chrome or Edge for voice) |
| http://localhost:8000/docs | Interactive API docs (Swagger) |

The header has a Light/Dark toggle; the choice is remembered in the browser.

### Sign-in and roles
The Control Tower asks you to sign in, so every decision in the audit trail carries a real name and role
(the server takes the approver from the signed token, never from the browser). Demo accounts, password = username:

| User | Role | Can |
|---|---|---|
| `viewer` | Viewer | See everything, ask AEGIS why. Can't change anything. |
| `controller` | Controller | Approve or re-plan, run scenarios and the guided demo, move work orders, pause the clock. |
| `supervisor` | Supervisor | Everything a controller can, plus **reject all plans** (manual control) and **Reset the day**. |

Set your own users with `AEGIS_USERS=user:password:role:Display Name;...` in `backend/.env` (the demo accounts then
disappear from the sign-in page), `AUTH_SECRET` to keep sessions across backend restarts, or `AUTH_ENABLED=0` to turn
sign-in off. The traveller pages never need sign-in.

### Guided demo and keyboard shortcuts
**Guided demo** (top of "Simulate an event", or press `D`) plays the demo script below against the live backend with
captions: storm → detection → impact → plans → "why not B?" → approve → storm clears early → revision 2 → result.
It starts from a clean day, so if events exist it needs a supervisor (it resets first).

| Key | Does |
|---|---|
| `A` | Approve the recommended plan for the selected event (asks to confirm) |
| `1`–`8` | Switch workspace tab |
| `J` / `K` | Next / previous event |
| `/` | Ask AEGIS why |
| `Space` | Pause or resume the clock |
| `D` | Start or stop the guided demo |
| `?` | Show all shortcuts |

### Real SMS / WhatsApp to your phone (optional)
The seeded travellers have made-up numbers, so AEGIS never texts them. With Twilio set up, it sends the **real
personalised message** of the highest-priority traveller to **one demo phone** on every approval, and the Travellers tab
gets a **Send to my phone** button on every message. Add to `backend/.env`:
```
TWILIO_ACCOUNT_SID=ACxxxxxxxx
TWILIO_AUTH_TOKEN=xxxxxxxx
DELIVERY_CHANNEL=whatsapp            # or sms
TWILIO_FROM=whatsapp:+14155238886    # Twilio WhatsApp sandbox number, or your Twilio SMS number
DEMO_RECIPIENT=+9198xxxxxxxx         # your phone
AUTO_LIVE_DELIVERY=1
```
For the WhatsApp sandbox, first send the `join <code>` message from your phone to the sandbox number (Twilio console).

### Docker, all-in-one with PostgreSQL
```bash
cd aegis
docker compose up --build             # UI :3000 · API :8000 · Postgres :5432
```

### Tests
```powershell
cd aegis\backend
.\.venv\Scripts\python -m pytest -q tests      # macOS/Linux: python -m pytest -q tests
```
15 tests run the full workflows (thunderstorm, rail signal failure, runway flood, engine fault, flight and train status
feeds, no false alarms on a calm network) plus sign-in and roles, in about 15 s, and don't need an API key.

### Troubleshooting
* **The UI shows no data or "disconnected"**: the backend isn't running, or isn't on port 8000. If you changed the port, put
  `NEXT_PUBLIC_API_URL=http://localhost:<port>` in `frontend/.env.local` and restart `npm run dev`.
* **`ENOENT … .next\server\app\page.js` (Runtime Error on localhost:3000)**: two `npm run dev` were running at the same
  time and broke each other's build folder. Close every frontend window (Ctrl + C), delete `frontend\.next`, then run
  `npm run dev` **once**. Run exactly one backend and one frontend.
* **`{"detail":"Not Found"}` on localhost:8000**: that port is the API, not the app. Open **http://localhost:3000**.
* **Port already in use**: close the old terminal, or run on another port, for example `--port 8001`, and update `NEXT_PUBLIC_API_URL`.
* **Reset the demo**: sign in as `supervisor` and click Reset in the header (`POST /api/reset`), or stop the backend and delete `backend/aegis.db` and `backend/checkpoints.db`.
* **"Sign in to do this" after restarting the backend**: sessions are signed with a key made at startup. Sign in again, or set `AUTH_SECRET` in `backend/.env`.
* **PostgreSQL on Windows: `no pq wrapper available` / "Application Control policy has blocked this file"**: Windows blocked
  psycopg's bundled DLL. AEGIS automatically falls back to the `libpq.dll` of your local PostgreSQL install
  (`C:\Program Files\PostgreSQL\<ver>\bin`, or set `PG_BIN`). Without PostgreSQL installed, use `DATABASE_URL=sqlite:///./aegis.db`.
  Both `postgresql://` and `postgresql+psycopg2://` URLs work.
* **Voice doesn't work**: use Chrome or Edge and allow microphone access. Firefox has no Web Speech recognition.
* **Crowd camera says "Simulated estimate — Gemini is busy"**: every Gemini model answered *high demand* within
  `LLM_TIMEOUT`. Try again a minute later. If it says "set GEMINI_API_KEY", the key really is missing.

## 4b. Live map: simulation vs real air traffic

The **Live network** panel has two modes (toggle in its top-left corner):

| Mode | What you see | Data |
|---|---|---|
| **Simulation (digital twin)** | The 83 mock flights and 22 trains AEGIS plans against. Click an aircraft for flight number, aircraft type (A320/A321/ATR72), registration, scheduled vs estimated times, delay, altitude, speed | Mock schedule (this is what the agents re-plan) |
| **● Live ADS-B** | **Every real aircraft over India right now**, as flight-tracker icons with labels like `AIC829 A321 / ^32,000 450kt / DEL TRV 02:09`. Click one for airline, route, type, registration, altitude, speed, heading, vertical rate, squawk and ETA. During a storm, real aircraft inside the 80 km storm cell turn red and are counted | [OpenSky Network](https://opensky-network.org) positions, falling back to [adsb.lol](https://adsb.lol) / [adsb.fi](https://adsb.fi), + [adsbdb](https://www.adsbdb.com) type/route lookup. No key needed |

* Views: **India**, **North corridor**, **Delhi airspace**. **🏷 Labels** shows tags on every aircraft, **🗺 Map** toggles the dark basemap (Esri, no key).
* Positions refresh every 15 s and are dead-reckoned (speed × heading) in between, so aircraft move smoothly.
* Type and route lookups fill in over the first 1–2 minutes (the header shows "N identified").
* Direct links for the demo: `http://localhost:3000/?map=live&view=delhi` or `?map=live&view=delhi&labels=1`.
* Free OpenSky quota (anonymous) is about 75 minutes of live map per day. If it runs out, the map keeps the last known
  positions and says "rate-limited". For more, create a free OpenSky API client and put `OPENSKY_CLIENT_ID` /
  `OPENSKY_CLIENT_SECRET` in `backend/.env`.
* **On a cloud host** (Render, AWS …) OpenSky blocks or stalls anonymous requests. AEGIS then switches to the free
  community feeds **adsb.lol**, then **adsb.fi** (fetched area by area: Delhi, Mumbai, Kolkata, Bengaluru), retries
  OpenSky every 10 minutes, and the map footer says *Community ADS-B*. Fetching runs in the background, so a slow feed
  never stalls the API. Set `LIVE_FLIGHTS_SOURCE=adsblol` to skip OpenSky entirely, or `opensky` to use only OpenSky.
* API: `GET /api/live-flights` returns the same data as JSON, including `storm_cells` (real aircraft inside each active
  storm), `source` and, if the feeds fail, the underlying `error`.

## 4c. Deployment (Vercel + Render)

The hosted demo is two services, both deployed straight from this GitHub repo. Every `git push` to `main` redeploys both.

| Part | Host | Settings |
|---|---|---|
| **Frontend** (`frontend/`) | **Vercel**: https://aegis1-delta.vercel.app | Root directory `frontend`, framework Next.js. Env: `NEXT_PUBLIC_API_URL=https://aegis-backend-qz9a.onrender.com` (no trailing `/`; it is baked in at build time, so redeploy after changing it) |
| **Backend** (`backend/`) | **Render**: https://aegis-backend-qz9a.onrender.com | Blueprint in [`render.yaml`](render.yaml): Python, `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, free plan, `AUTH_SECRET` generated |

**Why the backend isn't on Vercel:** it holds a WebSocket (`/ws`), runs background loops (feed tick, live weather) and
keeps state in memory and SQLite. Vercel runs short-lived serverless functions, so the backend needs a long-running
host like Render, Railway or Fly.io.

**Backend environment on Render** (Render → aegis-backend → Environment → *Add from .env*): paste `backend/.env`, but
* **leave out `DATABASE_URL`** if it points at `localhost`: Render can't reach a database on your laptop. Without it the
  backend uses SQLite, which is reset on each restart on the free plan. For lasting data use a cloud Postgres (Neon,
  Render Postgres, Supabase) and set `DATABASE_URL` to it.
* set `PORTAL_BASE_URL=https://aegis1-delta.vercel.app` so links in traveller messages open the hosted portal.
* `CORS_ORIGINS=*` is safe: sign-in uses a bearer token, not cookies.

**Before a public demo:** set your own `AEGIS_USERS` on Render, since the demo passwords above are public.

## 5. Four-minute demo script

1. **00:00** Calm network: aircraft and trains moving on the live map, asset sparklines steady, weather from Open-Meteo.
2. **00:15** Click **⛈ Thunderstorm DEL**. Gusts jump to 52 kt and the Sentinel rule layer fires on the next tick. Watch the trace:
   Sentinel → Infra Triage (runway FOD inspection) → Impact (cascade waves ripple across the map) → Planner → Critic.
3. **00:45** The **Recovery & Approval** tab opens by itself: 3 plans, radar chart, confidence breakdowns, and the AI recommendation.
4. **01:15** Ask *"Why not plan B?"*. Move the **Passengers** slider up and **protect** a flight, then **Re-plan with my constraints**.
5. **01:50** **Approve**. Thousands of notifications go out in 6 languages. Click **Open as traveller ↗**.
6. **02:10** On the phone view, pick the **train** alternative, or tap 🎙 and ask in Hindi *"कोई ट्रेन विकल्प?"* ("Any train option?").
7. **02:40** Click **Storm clears early**. The Re-planner opens revision 2 with a *what changed* banner (−₹ cost, −passenger-minutes). Approve.
8. **03:05** Click **🚦 Signal failure NDLS–AGC**. Telemetry decays, the anomaly is detected, a work order is raised with P50/P90, and
   the map zooms to the corridor. Approve **Manual line-clear**, then **Field: cable damage**. Triage re-ranks the cause, the repair window
   grows and the plan is revised.
9. **03:40** In Work Orders, click **Mark repaired**. The section is restored early and AEGIS re-plans on its own. KPI strip: decision time in
   seconds vs ~45 min manual, ₹ saved vs reactive baseline, same-day re-accommodation %.

10. **Extra scenarios** (spec `docs/specs/0001`): click **🌊 Runway flood DEL**. The runway friction sensor falls, Delhi closes
    (heavy rain on the weather card, blue cell on the map) and a drainage work order is raised. Or click **✈ Engine fault**:
    one Delhi A320 is grounded (AOG) when it lands, and the planner compares **Hold for Repair / Spare Aircraft Swap /
    Cancel & Rebook**. Mark either work order repaired to see the automatic re-plan.

Tip: set the clock to `2×` or `4×` with the selector in the header to fast-forward. Gemini answers are cached, so run each
scenario once before a live demo; if Gemini is slow or overloaded the app tries other models for up to `LLM_TIMEOUT`
seconds before using its rules. On the hosted demo, wake the backend a minute before you start (see [Live demo](#-live-demo)).

## 6. API (selected)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/state` | Twin snapshot (stations, trips, disruptions, assets, KPIs, traces) |
| WS | `/ws` | `tick`, `trace`, `disruption`, `impact`, `plans`, `approval_required`, `plan_executed`, `work_order`, `notifications`, `self_service` |
| GET | `/api/scenarios` | List scenarios and updates |
| POST | `/api/scenarios/{thunderstorm_del\|signal_failure_agc\|runway_flood_del\|engine_fault_del\|departures_late_del\|trains_late_ndls_cnb}/inject` | Perturb a feed |
| POST | `/api/updates/{storm_clears_early\|storm_extends\|repair_extended}` | New information → re-plan |
| GET | `/api/disruptions/{id}/plans` | Plans with KPIs, confidence, radar, explanation |
| POST | `/api/disruptions/{id}/decision` | `{action: approve\|modify\|reject, plan_id, protect[], weights{}}` |
| POST | `/api/disruptions/{id}/ask` | Explainer Q&A |
| POST | `/api/workorders/{id}/status` | `en_route \| in_progress \| resolved` (resolved → re-plan) |
| GET/POST | `/api/passengers/{pnr}`, `/options`, `/choice` | Self-service |
| POST | `/api/auth/login`, GET `/api/auth/me` | Sign in (returns a bearer token) / who is signed in. Changing endpoints need `Authorization: Bearer <token>` |
| GET | `/api/delivery`, POST `/api/notifications/{id}/send-live` | Real-delivery status / send one message to the demo phone |
| GET | `/api/notifications`, `/api/notifications.csv` | Traveller outbox (filter by disruption, language, category, channel, PNR); CSV export |
| POST | `/api/assistant` | Multilingual voice/text assistant |
| POST | `/api/tts`, `/api/transcribe` | Read a message aloud in 6 languages (edge-tts, no key) / speech-to-text fallback (Gemini) |
| GET | `/api/weather`, `/api/live-flights` | Current weather per station (+ source) / live ADS-B aircraft |
| GET/POST | `/api/crowd`, `/api/crowd/analyze` | Crowd density / Gemini Vision |
| GET | `/api/audit`, `/api/graph` | Audit trail, LangGraph Mermaid |

## 7. Honest limitations and next steps
* Crew rules are a simplified FDTL (13 h FDP, 30 min post-flight). Real DGCA CAR-7 tables plug into `engine.crew_check`.
* The air-side optimiser is a greedy local search. An OR-Tools CP-SAT model can replace `_search_cancellations` behind the same interface.
* Costs and compensation values are illustrative and configurable in `engine.COST`.
* Deliveries to travellers are simulated; real SMS/WhatsApp goes only to one configured demo phone (`app/delivery.py`).
  WhatsApp Business templates or FCM would replace the demo-phone target there.
* Sign-in uses a user list in the environment and HMAC-signed tokens. A real deployment would use the airline's SSO.
