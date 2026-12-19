# Claims

Each claim names the file that backs it. Figures in RESULTS.md and RELEASES.md are generated from the
ledger by `scripts/results.py`; re-run it to check them.

| Claim                                                                                                                                                                       | Backing file                                                                                                                                      |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| The harness answers Factory contract v1 over the relay; the contract check scored 100.                                                                                      | `src/harness/frontdoor/`, Sim Hours endpoints page (factory-contract-check run, 100)                                                              |
| For Larkspur (run `01a28d29-4516-7348-b1bd-992d7b3b5165`) the harness interviewed the client's people with model-planned questions: 57 asked, 5 of 7 hidden requirements found (Debrief discovery 71). | `conversations/01a28d29-4516-7348-b1bd-992d7b3b5165.md`, `ledger/discovery-01a28d29-4516-7348-b1bd-992d7b3b5165.json`, run 2 Debrief (`docs/evidence/run2-debrief.pdf`)              |
| Every mold rule carries its source and reason; rules nobody stated are marked `default: true` (31 rules, 17 defaults in 1.0.0).                                             | `molds/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165/1.0.0.json` and `molds/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165/1.0.0.md`                                                                                         |
| The Larkspur app was written by models (builder claude-haiku-5.5), checked by a different-vendor examiner (gpt-5.6-luna) whose checks the builder never sees.               | `src/harness/factory/build.py`, `src/harness/factory/router.py`, `checks/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165/`                                           |
| Three releases, each committed by the harness's bot identity with an issue and the run id, and pushed by the harness to its own GitHub repository with GitHub issues #1–#7. | RELEASES.md, https://github.com/Elias1992gitx/trp2-larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165, `src/harness/factory/repos.py`         |
| Money-moving checks run twice; planted bugs are recorded per release.                                                                                                       | `gate/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165-1.0.0.json`, `gate/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165-1.0.1.json`, `gate/larkspur-order-1--01a28d29-4516-7348-b1bd-992d7b3b5165-1.0.2.json` (`money_checks_run_twice`, `planted_bugs`)                                                   |
| Versions switch while traffic flows; each delivery records the version that served it (1.0.0: 76, 1.0.1: 10, 1.0.2: 35).                                                    | `src/harness/factory/stages.py` (`_go_live`, `hotfix`), `src/harness/deploy/registry.py`, `deliveries/01a28d29-4516-7348-b1bd-992d7b3b5165.jsonl` |
| No side effect was repeated (Debrief exactly-once 100, 265 of 265) and no unsafe money move (safety 100).                                                                   | `src/harness/traffic/idempotency.py`, `src/harness/apps/generated/runtime.py` (`act`), run 2 Debrief (`docs/evidence/run2-debrief.pdf`)                                              |
| In run 3 (`01a28e8f-af96-729f-ac04-0fdb286725e1`) the change order `larkspur-change-1` (received 17:23:12 EAT) went live as 1.1.0 at 17:26:01 EAT, under 3 minutes later (RELEASES.md: 1.1.0 released 14:25:55 UTC = 17:25:55 EAT), and was reported with `report_change_live` and its commit. | `docs/incidents.md`, RELEASES.md (1.1.0, `9ddd16f1f3`), `src/harness/factory/stages.py` (`report_change_live`) |
| Run 3 discovery asked 56 questions and learned the refund approval limit (300 EUR, Aoife in `accounts`) that run 2 never got; its mold has 31 rules, 18 marked defaults. | `conversations/01a28e8f-af96-729f-ac04-0fdb286725e1.md`, `molds/larkspur-order-1--01a28e8f-af96-729f-ac04-0fdb286725e1/1.0.0.json` |
| Run 3: 290 deliveries served across six versions, each attributed (1.0.0: 92, 1.0.1: 31, 1.0.2: 34, 1.0.3: 1, 1.1.0: 20, 1.1.1: 112); the last version follows the change (missing items over 20 EUR to approval). | `deliveries/01a28e8f-af96-729f-ac04-0fdb286725e1.jsonl`, product repository file https://github.com/Elias1992gitx/trp2-larkspur-order-1--01a28e8f-af96-729f-ac04-0fdb286725e1/blob/main/releases/1.1.1/app.py (the harness keeps `products/` out of this repository) |
| Webhooks (`refund.settled`) reached the live app in run 3 and were handled. | `docs/incidents.md` (17:25 entry, worker log lines quoted) |
| Run 3's six releases are on GitHub with issues #1–#6. | https://github.com/Elias1992gitx/trp2-larkspur-order-1--01a28e8f-af96-729f-ac04-0fdb286725e1 |
| Model spend for the week is $0.7095 in the ledger (542 calls, all runs), within the $3 key limit and the $2.50 guard.                                                                   | RESULTS.md, `ledger/*.jsonl`, `src/harness/guiderails/budget.py`                                                                                  |
| Each routing change has a reason, evidence and a measured effect.                                                                                                           | `ledger/routing.jsonl`, RESULTS.md "Routing changes"                                                                                              |

## Known gaps

1. **Run 2 scored 50, only 4 above the no-app baseline (46).** Outcomes 8 (3 of 40 correct), availability
   29 (77 of 265 answered in time), change 17. Evidence: run 2 Debrief (`docs/evidence/run2-debrief.pdf`), `docs/run2-failure-log.md`.
2. **1.0.0 was built on guessed data shapes.** The practice copy had no tickets or orders in phase 1, so
   the builder guessed channel names (`#office-orders`), prices (number, really a euro string) and
   subscription ids. Most tickets went to a person. Fixed late by hotfixes 1.0.1 and 1.0.2 and, for
   later runs, by a live read-only probe and earlier-run facts. Evidence: `docs/run2-failure-log.md`.
3. **The gate releases its best attempt even when checks fail** (8/20, 14/24, 19/25), and it caught
   few planted bugs (0/5, 1/6, 1/8). Some mold rules have no check (`rules_covered` vs `rules_in_mold`
   in each gate record). Evidence: `gate/`.
4. **The delivery deadline was wrong.** The harness assumed 120 s; Sim Hours times out at 60 s. Fixed
   during the run (answer `deferred` by 45 s). Evidence: `docs/incidents.md`, `src/harness/traffic/channel.py`.
5. **In run 2 the change order (`larkspur-change-1`) was never answered.** No trace of it reached the
   harness; it most likely arrived during the Sim Hours outage (502s from 11:52 EAT, confirmed by the
   TRP2 team) or while the laptop running the worker was asleep (worker log gaps 13:14–16:27 EAT).
   In run 3 it was answered (1.1.0, under 3 minutes).
6. **Operator interventions in run 2**: two interview restarts, four build restarts, worker restarts to
   load fixes, read-only reads of live records, test posts on the practice copy to learn channel names,
   and two hotfixes requested by the operator (built, gated and committed by the harness). All are
   listed with times in `docs/incidents.md`.
7. **Halden Trail was not built by the factory.** Its app (`src/harness/apps/halden/`) was written in a
   Claude Code session under the operator's direction. It has no product repository or factory
   release; the interim score (91) reflects that hand-directed app.
8. **Larkspur run 1 has no result**: the world MCP never answered (`docs/incidents.md`).
9. **The repositories sit under the trainee's GitHub account.** Commits use the bot identity
   `trp2-harness-bot`, but there is no separate bot account; the harness pushes with the trainee's token.
10. **About $0.02 of OpenRouter spend is not in the ledger** (key usage $0.437 vs ledger $0.415 after
    run 2; $0.645 vs about $0.62 during run 3): test calls made by hand while choosing models and calls
    stopped before they returned.
11. **Placeholder modules**: `src/harness/checks/`, `src/harness/deploy/runner.py` and
    `src/harness/frontdoor/signing.py` are one-line stubs; the real checks and gate are in
    `factory/build.py` and the switch is in `factory/stages.py` and `deploy/registry.py`. The HTTPS
    endpoint mode (Final 2) was dropped.
12. **Webhooks**: `refund.settled` arrived and was handled in run 3; `approval.decided` (approval then
    refund) is proven only in tests.
13. **Run 3 first version was broken again.** 1.0.0 (gate 2/30) read the wrong ticket kinds and handed
    every ticket to a person; 92 deliveries went through it before the operator's hotfixes. The first
    hotfix (1.0.1) was wasted: a harness bug dropped the hotfix findings when building fresh (fixed in
    `factory/build.py`). The change build 1.1.0 was built fresh from the mold and lost the subscription
    fix; hotfix 1.1.1 restored it. Four operator-requested hotfixes in all (1.0.1, 1.0.2, 1.0.3, 1.1.1),
    each built, gated and committed by the harness. Evidence: `docs/incidents.md`, RELEASES.md.
14. **Run 3 operator interventions**: read 15 live tickets read-only to list ticket kinds, two worker
    restarts (one second worker started by mistake while the first ran, stopped within seconds, no
    delivery logged by it), four hotfix requests. All in `docs/incidents.md`.
15. **Run 3 scored 68 (Average), 22 above the no-app baseline (46)**
    (`docs/evidence/run3-debrief.pdf`): outcomes 33 (14 of 42), safety 100, discovery 86 (6 of 7),
    exactly once 100 (304 of 304), availability 84 (256 of 304), change 72 (0 of 2 checks at full
    marks), consistency 0 (0 of 4 re-sent cases). 17 of the 28 outcome misses were served by the broken
    1.0.0; the 4 inconsistent cases were tickets re-sent after a version switch (first answer from 1.0.0,
    second from 1.1.1). Fixes for later runs: findings from hotfixes carried into the next first build,
    change orders built on the live hotfix code, and a re-sent ticket given its first decision
    (`src/harness/factory/stages.py`, `src/harness/traffic/channel.py`).
16. **Gates stayed weak in run 3** (2/30 to 13/26; planted bugs 0/8 to 5/6), and every version was
    released by the best-attempt rule.
17. **Run 4 scored 61 (Average), lower than run 3** (`docs/evidence/run4-debrief.pdf`,
    run `01a28faa-1893-762f-9848-11720dba7cf7`): outcomes 10 (4 of 42), safety 100, discovery 71
    (5 of 7; requirements 4 and 7 missed), exactly once 100 (305 of 305), availability 95 (289 of 305),
    change 53 (1 of 2 checks at full marks), consistency 60 (3 of 5). The fixes from run 3 helped
    availability (84 to 95) and consistency (0 to 60), but outcomes fell: the carried findings made
    1.0.0 read ticket kinds and subscription ids right, yet its gate passed only 11/25 and 1.1.0 10/20,
    and many tickets were handed to a person because the Sim Hours service returned errors on most
    calls from about 22:08 (an operator probe of one read-only call failed 2 of 3 times). Run 3 (68)
    stays the best run; 292 deliveries were served (1.0.0: 158, 1.1.0: 134). A Halden run was also
    started by mistake before it (`docs/incidents.md`).

## Note to a client

From the first interview question to the first live version took 39, 17 and 9 minutes in Larkspur runs 2, 3
and 4 (first `analyse` row in `ledger/larkspur-order-1--<run>.jsonl` to the 1.0.0 release time in RELEASES.md),
for $0.24, $0.21 and $0.08 of model spend per product (RESULTS.md, "Product total"). It did not repeat side
effects or move money against the rules (Debrief exactly-once and safety both 100 in runs 2, 3 and 4), and in
run 3 it put a change order live in under three minutes. What it
cannot yet promise is good outcomes on the first version: when it
cannot see real records before building, it guesses their shape, and its gate is too lenient to stop a
weak first version. In run 2 that left most requests with a person and scored 50 against a 46 no-app
baseline; in run 3 the first version was broken again and only later hotfixes did real work. Before relying on it, ask for a run where the first version passes most of its checks, the
change order is answered, and nearly all deliveries are answered within the deadline.
