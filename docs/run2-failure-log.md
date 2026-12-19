# Run 2 (Larkspur, `01a28d29-4516-7348-b1bd-992d7b3b5165`): error and failure log

All times are EAT (UTC+3) from the harness worker's terminal unless marked Z (UTC).
No tokens, arguments or customer text appear here.

## 1. Sim Hours errors (platform side)

### 1a. Outage from 11:52 (relay and world both failing)

TRP2 team notice: the 502 Bad Gateway errors were caused by a new Sim Hours deployment fixing observed issues.

Harness worker 8, verbatim:

```
11:51:07 call deliver msg_423fe1ba0f9689b54ec37056: ok -> {'status': 'accepted'}   <- last accepted answer
11:52:03 helpdesk_set_status: ExceptionGroup; retrying in 1s
11:52:08 poll failed (MCPError: Server returned an error response); retrying
11:52:20 ticket.created LR-39: handled - handed to person (kind pause (R27)) (1.0.2)
11:52:22 item msg_69d9e38d57c83af1af0ece5f failed: MCPError: Server returned an error response
11:52:24 helpdesk_reply: ExceptionGroup; retrying in 1s
11:52:26 kitchen_get_cutoffs: ExceptionGroup; retrying in 1s
11:52:36 kitchen_get_cutoffs: ExceptionGroup; retrying in 8s
11:52:37 poll failed (MCPError: Server returned an error response); retrying
11:52:38 relay connection lost (MCPError: Server returned an error response); retrying in 1s
11:53:30 relay connection lost (MCPError: Server returned an error response); retrying in 30s
11:54:31 connected to Sim Hours relay; polling inbox
11:54:55 poll failed (MCPError: Server returned an error response); retrying
11:55:01 connected to Sim Hours relay; polling inbox
11:55:03 poll failed (MCPError: Server returned an error response); retrying
11:57:59 relay connection lost (ConnectError: All connection attempts failed); retrying in 30s
11:58:29 relay connection lost (MCPError: Server returned an error response); retrying in 30s
...  (same line every 30 s)
12:02:03 relay connection lost (MCPError: Server returned an error response); retrying in 30s
```

Direct checks from this machine (curl, status code only):

```
09:01:13Z https://simhours.10academy.org/          -> 000 (no answer in 19.7 s)
09:01:13Z https://simhours.10academy.org/api/mcp   -> 502
09:02:31Z https://simhours.10academy.org/          -> 200
09:02:32Z https://simhours.10academy.org/api/mcp   -> 502
```

The harness kept retrying (backoff up to 30 s) and needs no restart to resume.

### 1b. Earlier world slow-downs (11:06, 11:12)

```
11:06:35 orders_get: ExceptionGroup; retrying in 1s
11:12:17 helpdesk_get_ticket: ExceptionGroup; retrying in 1s
11:12:18-27 helpdesk_get_ticket: ExceptionGroup; retrying in 1s/2s/4s/8s   (about 40 lines, many tickets at once)
11:12:22 kitchen_file_packing_report: ExceptionGroup; retrying in 1s
11:12:27 poll failed (MCPError: Server returned an error response); retrying
11:12:29 relay connection lost (MCPError: Server returned an error response); retrying in 1s
11:12:31 connected to Sim Hours relay; polling inbox
```

### 1c. Answers the relay marked expired (deadline passed)

```
11:06:47 LK-4   1.0.0  expired
11:15:25 LR-5   1.0.0  expired
11:16:10 LM-21  1.0.0  expired
11:16:11 LM-19  1.0.0  expired
11:16:43 LK-7   1.0.0  expired
11:19:38 LM-27  1.0.0  expired
11:25:48 LR-11  1.0.0  expired
11:26:14 LK-10  1.0.0  expired   (re-sent 11:26:56: accepted)
11:26:57 LK-12  1.0.0  expired
11:30:55 LR-20 and one more  1.0.0  expired
11:31:01 LK-15  1.0.0  expired
11:31:06 LR-23  1.0.0  expired
11:31:12 LR-22  1.0.0  expired
11:31:40 LK-17  1.0.0  expired
11:35:57 LR-25  1.0.0  expired
11:36:23 LR-26  1.0.0  expired
11:37:16 LR-28  1.0.0  expired
11:40:48 LR-30  1.0.1  expired
11:44:36 LR-34  1.0.1  expired
11:45:22 LR-36  1.0.1  expired
11:45:29 LR-35  1.0.1  expired
```

Cause: each ticket makes several world calls, each retried with backoff while the world is slow,
so the whole answer can pass the relay's deadline. The decision was still made and logged.
(Lines from workers 6 and 7 come from their terminal output captured in this session.)

## 2. The main harness failure: 1.0.0 built against guessed data shapes

Deliveries logged so far: 88. Served by version: {'1.0.0': 76, '1.0.1': 10, '1.0.2': 2}.

1.0.0's terminal lines show the three reasons it handed tickets to a person:

```
11:00:28 ticket.created LK-1: handled - handed to person (approval request failed channel_unknown; R19 R20)
11:00:39 ticket.created LR-2: handled - handed to person (amount unknown; R14 R16)
11:00:39 ticket.created LR-1: handled - handed to person (no subscription found; R27)
11:05:54 ticket.created LM-3: handled - handed to person (pause needs a person; R4 R5)   <- intended default
11:02:00 ticket.created LK-3: handled - photo requested, no money moved; R17 R24        <- correct
11:14:15 schedule.packing_report : handled - packing report filed for 2026-W11; R30     <- correct
```

| Error in 1.0.0 | Live fact (read-only check) | Effect |
| --- | --- | --- |
| approval channel `#office-orders` | channel names have no `#` (`accounts`, `office-orders`, `ops` answer ok; `#accounts` gives channel_unknown) | every refund and office approval failed, handed to a person |
| line price read as a number | prices are euro strings, e.g. `"12.50"` | "amount unknown", handed to a person |
| subscription id looked up from the ticket | no id on tickets or orders; order `LMO-4` gives subscription `LMS-4` | "no subscription found" on every skip, swap and pause |

Root cause: in phase 1 the practice copy held no tickets or orders, so the builder never saw a real
record and guessed the shapes. The gate's fake world accepted any channel and any shape, so the
guesses passed (gate 8/20, 0/5 planted bugs caught).

### Fixes released during the shift

```
11:36:22 1.0.1 committed 87e6a82b51 (issue #6); gate 14/24, planted bugs caught 1/6   (prices, subscription ids)
11:39:07 ticket.created LR-29: handled - meal swapped for next box, rules R7, R8, R9, R28 (1.0.1)
11:40:48 ticket.created LR-30: handled - skip applied to next thu box (2026-W11), rules R1, R3, R28 (1.0.1)
11:43:23 1.0.2 committed 807517cea1 (issue #7); gate 19/25, planted bugs caught 1/8   (channel names; gate now rejects unknown channels)
```

1.0.1 still sent approvals to `#office-orders`. 1.0.2 uses valid channels and hands refunds and
credits to a person instead of guessing.

### What the harness should change
1. Probe the live app copy read-only before building (a ticket, an order, a channel check), not only the empty practice copy.
2. Make the gate's fake world strict on ids and formats too, not only on channel names.
3. Answer "deferred" before the deadline when a ticket's world calls run long, and finish the work in the background.
