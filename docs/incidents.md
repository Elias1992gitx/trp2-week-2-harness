# Incidents

## Larkspur run 1 (01a28add-a998-7455-988c-2828fb37e73f): the world never answered

- 2026-12-18 23:35 EAT: run started; `submit_order` received and accepted over the relay.
- 23:37: world tool discovery failed. The world MCP (`/api/mcp`) accepted the run's tokens but never
  answered `initialize` or `tools/list`. Factory and app tokens both hung (25-120 s timeouts); an
  invalid token got `401 unauthenticated` in 0.5 s, so the server was up and the run's world was not.
  Tokens were valid until 22:35 UTC (01:35 EAT).
- The run page showed `endpoint.called`, `endpoint.answered`, `driver.drained` and no world calls.
- 23:41: harness restarted with a fix: discovery now retries every 2 minutes, and every world call has a
  time limit (before, a failed discovery left the build with no tool list).
- Retried for 2 hours; the order ended `failed` ("the world never listed its tools"). No interview,
  mold, build or delivery happened. No money moved. The run closed with no score; one of six attempts used.
- Reported to 10 Academy staff by the trainee.

## Larkspur run 2 (01a28d29-4516-7348-b1bd-992d7b3b5165): operator interventions

- Interview restarted twice by the operator (10:18-10:30 EAT) to fix the question planner (compound
  questions got canned answers; planner ran out of tokens). Questions already asked were kept and counted.
- Build restarted four times (10:35-10:54) for builder token limits and gate contract fixes; each change is
  in ledger/routing.jsonl with evidence. Two model test calls ($0.0012 total) are not in the ledger.
- 1.0.0 went live at 10:56 with 8/20 holdout checks passing (released by the gate's best-attempt rule).
- During the shift (11:03-11:06) the operator read three live records read-only with the app token, posted
  three test messages on the PRACTICE copy to learn channel names (no '#'), and asked Aoife one more
  question (canned answer). Findings were added to docs/world-samples/ for the change-order build.
  No live record was changed by hand; no money was moved by hand.
- 1.0.0 sent its approval requests to "#office-orders" (channel_unknown), so those tickets went to a person.
- 11:10-11:12 the operator read one live skip ticket and tried seven subscription ids read-only to find the id pattern (order LMO-4 -> subscription LMS-4); added to samples.
- 11:34 the operator (user approved) requested harness-built hotfix 1.0.1 for run 2 via `uv run harness hotfix`; no change order had arrived and 1.0.0 handed most tickets to a person.
- 11:36 hotfix 1.0.1 live (commit 87e6a82b51, issue #6, gate 14/24, planted bugs 1/6). It fixed prices and subscription ids but still sent approvals to "#office-orders" (refunds also belong in accounts); the gate did not catch it because the fake world accepted any channel. Gate fix prepared: FakeSvc rejects channels the live world did not answer "ok" for.
- 11:41 the operator (user approved) restarted the worker (worker 8) to load the channel check in the gate, then requested harness-built hotfix 1.0.2.
- 12:07 found from the Sim Hours event log that deliver times out at 60 s (endpoint_timeout, latency_ms 60518); the harness had assumed 120 s (world-call retries up to 75 s). Fix: the channel answers "deferred" by 45 s and finishes in the background; retries cut to 25 s. Tested; not yet loaded in the worker.
- 12:09 the operator (user approved) restarted the worker (worker 9) during the Sim Hours outage to load the 45 s answer rule and GitHub publishing. No deliveries were arriving at the time.
- 12:13 TRP2 team notice: the 502 Bad Gateway errors came from a new Sim Hours deployment fixing observed issues; service expected back in a few minutes. (Confirms the 11:52 outage was platform-side.)
- 12:15 TRP2 team follow-up: do not start a new graded Larkspur run until the team posts an all-clear; runs lost to the outage will be reviewed together with the previous night's.
- 16:39 run 2 closed (Debrief: 50, Average; no-app baseline 46; outcomes 8, safety 100, discovery 71, exactly once 100, availability 29 = 77 of 265 in time, change 17; the change order larkspur-change-1 got no answer, and no trace of it reached the harness). Worker restarted idle (worker 10) to load the live read-only probe and earlier-run facts for discovery. Worker log gaps 13:14-14:36-16:09-16:27 match the laptop sleeping or losing network.
- 17:12 run 3 (01a28e8f): 1.0.0 went live at 17:06 with gate 2/30 and handed every ticket to a person (it expected ticket kinds missing_item/address_change/meal_swap; live kinds are address, missing-item, pause, skip, swap, message). The operator read 15 live tickets read-only to list the kinds and requested harness-built hotfix 1.0.1.
- 17:16 run 3: 1.0.1 (commit d418d59e7e, gate 13/26) ignored the hotfix findings: implement only passed change text when there was previous code, and samples were cut at 12,000 characters with live facts last. Fixed in build.py (findings always passed, live facts first, 20,000 chars) and the ticket kinds added as an observed fact. A second worker was started by mistake while the first was still running; it was stopped within seconds (connected 17:16:07, no delivery logged by it).
- 17:17 run 3: after restarting the worker (worker 12, user approved) to load the build fix, the operator requested the same hotfix again; it builds as 1.0.2.
- 17:23 run 3: 1.0.2 (commit 458835c059, gate 12/24) mapped the real ticket kinds; one credit issued correctly (LK-37, R11, under the 300 EUR limit). Its subscription id rule only matched ids starting with O- (live ids are LMO-4 etc.); the operator requested harness-built hotfix 1.0.3.
- 17:27 run 3: the change order larkspur-change-1 (received 17:23:12; missing-item refunds over 20 EUR need approval, spoiled items with a photo refunded to the card, Thursday cutoff to Tuesday 12:00) went live as 1.1.0 at 17:26:01 (commit 9ddd16f1f3) and was reported with report_change_live. 1.1.0 was built fresh from the mold and lost 1.0.3's subscription fix, so the operator re-requested the same subscription hotfix; it builds as 1.1.1. Its text still mentioned the old 300 EUR limit, so the operator checked the built code against the 20 EUR change.
- 17:25 run 3: refund.settled webhooks reached the live app and were handled (worker log: "17:25:10 webhook refund.settled handled by 1.0.2", "17:25:47 webhook refund.settled handled by 1.0.2"); 7 webhooks recorded in the store for this run.
- 17:52 run 3: last delivery (290 served). 18:55-21:23 the laptop running the worker slept (DNS errors, then reconnect at 21:23:35); the run reached its 120-minute cap around 18:48, so nothing was lost to the sleep, but the Debrief was not captured before the records were written.
- 21:45 after run 3 (Debrief 68): carried hotfix findings into later first builds (recorded as observed:finding facts), change orders now build on a live hotfix version and wait for a hotfix in progress, and a ticket re-sent under a new request id gets its first decision. Run 3 lessons written as three clean findings in its samples.
- 21:53 a Halden Trail run (01a28fa7, halden-order-1) was started by mistake instead of Larkspur run 4; the harness served it with the hand-built Halden app. The interim Halden submission (91) is unchanged.
- 22:12 run 4: Sim Hours world service errors (MCPError "Server returned an error response") on most service calls from 22:08; an operator probe of one read-only call (helpdesk_get_ticket) failed 2 of 3 times. Many tickets handed to a person as unreadable after 25 s of retries. 1.0.0 gate 11/25.
- 22:31 run 4: worker restarted (worker 14, user approved) to load a 90 s service retry window (was 25 s); the channel already answers deferred at 45 s. By then the service errors had eased and the change order larkspur-change-1 was live as 1.1.0 (gate 10/20, built fresh because 1.0.0 passed 11/25).
