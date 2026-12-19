# trp2-week-2-harness

A **delivery harness** for TRP2 Week 2 (10 Academy). It takes a client's request for an app from a
conversation to a running, checked app, with agents writing the code, then serves that app's live
traffic and ships changes while it runs.

Sim Hours plays the client. The harness talks to it through **Factory contract v1** over the
**Relay** transport.

> **Status:** working. Contract check 100; Halden interim 91 (hand-directed app); Larkspur runs built by the
> factory against a 46 no-app baseline: run 2 50, run 3 68 (best), run 4 61. Design: DESIGN.md. What is proven and what is not: CLAIMS.md.
> Releases: RELEASES.md. Cost, time and routing: RESULTS.md (regenerate with `uv run python scripts/results.py`).

---

## What the harness does

| #   | Part                                                                                                                                        | Module                     |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| 1   | **Front door**: MCP tools `describe`, `submit_order`, `order_status`, `deliver`                                                             | `harness/frontdoor/`       |
| 2   | **Discovery**: asks the client's people questions and writes the **mold** (the spec). Defaults are marked.                                  | `harness/discovery/`       |
| 3   | **Home per product**: a repository with issues per product, created by the harness under its own identity                                   | `harness/factory/repos.py` |
| 4   | **Stage loop + routing**: analyse → plan → implement → evaluate, each stage routed to a harness and model, every run recorded in the ledger | `harness/factory/`         |
| 5   | **Checks + gate**: an examiner (not the builder) writes holdout checks the builders cannot read; a version is released only if they pass    | `harness/factory/build.py` |
| 6   | **Deployment**: runs each released version, health-checks it, knows which one is live                                                       | `harness/deploy/`          |
| 7   | **Traffic channel**: passes each `deliver` call to the live version in time; the same `request_id` twice returns the first result           | `harness/traffic/`         |
| 8   | **Change while live**: blue-green switch with no delivery dropped                                                                           | `harness/factory/stages.py` |
| 9   | **Guiderails**: test mode only, budget and kill switch, approvals above the money limit, customer text treated as data                      | `harness/guiderails/`      |
| 10  | **Watching** (optional): logs of deliveries, errors, retries and latency                                                                    | `deliveries/`, `ledger/`   |

---

## Requirements

- [uv](https://docs.astral.sh/uv/). It installs and manages Python 3.12 for this project (see `.python-version`).
- A Sim Hours endpoint registered with contract **`factory`** and transport **Relay**.
- Your own model API keys. Sim Hours sends no model gateway in Week 2, and free tiers are enough.

## Setup

```bash
# 1. Install Python 3.12 and the dependencies into .venv
uv sync

# 2. Create your local settings file
cp .env.example .env
# then fill in SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY
```

### Environment variables

| Variable             | Meaning                                                                               |
| -------------------- | ------------------------------------------------------------------------------------- |
| `SIMHOURS_RELAY_URL` | The Sim Hours relay MCP server (`https://<sim-hours-host>/api/mcp/relay`)             |
| `SIMHOURS_RELAY_KEY` | The `swrelay.v1.…` key Sim Hours shows **once** when you register the endpoint        |
| `HARNESS_WORKDIR`    | Where product checkouts and running versions live (default `workspace/`, git-ignored) |

`.env` is git-ignored. Never commit keys or tokens, and never put personal credentials inside the harness.

## Run

```bash
uv run harness               # connect to the relay and serve (keep it running)
uv run harness --list-tools  # print the relay's tool schemas (uses no health checks)
```

## Test

```bash
uv run pytest -v
```

The tests use a fake relay session: no network, no key, and none of the 100 daily health checks.

## Register in Sim Hours

1. Go to **My agents → Endpoints** and add an endpoint: contract `factory`, transport **Relay**.
2. Copy the relay key into `.env` straight away. It is shown only once.
3. Start the harness, then press **Check health** (calls `describe`) and **Check contract**
   (tests every tool, repeats, a change order and the signature).
4. Run the short `factory-contract-check` scenario, then the **Halden Trail** scenario.
5. Mark the run you submit. If you mark none, your last closed run counts.

---

## Project structure

```
trp2-week-2-harness/
├── src/harness/
│   ├── main.py              entry point (`uv run harness`)
│   ├── config.py            settings from .env
│   ├── frontdoor/           Factory contract v1
│   │   ├── relay.py           relay loop: inbox_next → inbox_ack → handle → endpoint_reply
│   │   ├── tools.py           describe, submit_order, order_status, deliver
│   │   └── signing.py         Standard Webhooks signature checks
│   ├── world/client.py      world tools: view, ask_person, mark_build_complete,
│   │                        report_change_live, practice_reset, scenario services
│   ├── discovery/           interviewer (questions) + mold (the spec)
│   ├── factory/             stages, router, ledger, product repos
│   ├── checks/              examiner + gate (holdout checks live elsewhere)
│   ├── deploy/              runner (blue-green) + registry (which version is live)
│   ├── traffic/             channel (routing by version) + idempotency
│   └── guiderails/          budget and kill switch
├── ledger/                  every stage run for every product
├── conversations/           question-and-answer logs behind each mold
├── deliveries/              every delivery served: request_id, version, status, time
├── DESIGN.md                1–2 page design
├── RELEASES.md              each release: product, version, commit, time, Sim Hours run
├── RESULTS.md               cost and time per stage, change and delivery; routing changes
├── CLAIMS.md                each claim with the file that backs it, known gaps, note to a client
├── .env.example             settings template
└── pyproject.toml           project and dependencies (uv)
```

## Repositories

| Repository                                        | Created by                                                                 | Holds                                                                 |
| ------------------------------------------------- | -------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| **This repo** (harness)                           | Us                                                                         | The harness and its records                                           |
| **Product repos** (Halden Trail, Friday's client) | **The harness**, under its own identity (e.g. a GitHub App), never by hand | The mold, the code, issues, and commits that name their issue and run |
| **Checks repo**                                   | Kept apart from the builders                                               | Holdout checks. The building agents hold no credentials for it.       |

---

## Submissions

| Submission                   | Due (UTC)       | Deliverable                                             |
| ---------------------------- | --------------- | ------------------------------------------------------- |
| Interim: Halden Trail run    | Wednesday 20:00 | The marked Sim Hours run                                |
| Final 1: Friday scenario run | Saturday 20:00  | The marked Sim Hours run                                |
| Final 2: sandbox run         | Saturday 20:00  | linux/amd64 OCI image serving the front door on `$PORT` |
| Final 3: code                | Saturday 20:00  | This repo, the product repos and the checks repo        |

## Roadmap

- [ ] Front door over Relay: `describe` passes **Check health**
- [ ] `submit_order`, `order_status`, `deliver` pass **Check contract**
- [ ] World client and delivery log in `deliveries/`
- [ ] Halden Trail: policy R1–R12, approvals via webhook, idempotency keys, the change order
- [ ] Discovery and mold, with logs in `conversations/`
- [ ] Stage loop, router and ledger
- [ ] Examiner, holdout checks and gate
- [ ] Blue-green deploy and traffic switch
- [ ] Dockerfile for the sandbox run

## Credits

| Source                                                               | Used for              | Ours?   |
| -------------------------------------------------------------------- | --------------------- | ------- |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP client and server | Library |
| [python-dotenv](https://github.com/theskumar/python-dotenv)          | Loading `.env`        | Library |

All other code in `src/harness/` is ours unless marked otherwise.
