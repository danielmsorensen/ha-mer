# Decisions

Why `ha-mer` is built the way it is. This is not a changelog or a review
transcript — it is the reasoning behind choices that a future maintainer,
including the author months from now, could not reconstruct from the code
alone. Each item also records what it costs if it turns out to have been the
wrong call, so re-opening a decision starts from a known price rather than a
guess. The undated sections come from the first build; the dated entries after them are
appended in order, and a later entry supersedes an earlier one. The README describes
current behaviour.

## Development environment

Tests run inside WSL2, not native Windows Python. Home Assistant
`2026.9.2` imports the POSIX-only `fcntl` module from `homeassistant.runner`,
and the test plugin loads that unconditionally, so the whole HA-dependent
test suite (everything exercising config flow, coordinator, entities,
diagnostics) simply cannot import on Windows. The WSL2 Ubuntu image on this
machine had no `pip`, no `ensurecpip`, and no passwordless `sudo`, so `pip`
was bootstrapped into a dedicated venv (`~/.venvs/ha-mer`, outside the repo)
from a wheel fetched by Windows `pip`, rather than asking for a sudo password
or adding a fake Windows `fcntl` shim that would hide real platform breakage.
Local runs go through the committed wrapper scripts — `scripts/test`,
`scripts/lint`, `scripts/format`, `scripts/bootstrap-dev` — which is why
those exist instead of bare `pytest`/`ruff` invocations in the docs. CI on
`ubuntu-latest` is unaffected and remains the authority.

Cost if wrong: local runs depend on WSL staying installed, and the venv
lives outside the repo, so a new machine must run `scripts/bootstrap-dev`
first. If a maintainer would rather install `python3.14-venv` via `sudo`,
`scripts/bootstrap-dev` becomes a two-line `apt` call and nothing else about
the setup needs to change.

## Testing choices

**Mocking library: `AiohttpClientMocker`, not `aioresponses`.** The spec and
original plan called for `aioresponses`, but `aioresponses==0.7.9` — the
newest release — is broken against the `aiohttp` version Home Assistant
`2026.9.2` pins. Rather than pin test dependencies to an unmerged fork commit
on someone's personal branch (which can be rebased or deleted, taking CI down
with it), the suite mocks with
`pytest_homeassistant_custom_component.test_util.aiohttp.AiohttpClientMocker`
throughout. It was verified to cover every assertion the tests make: form and
JSON bodies, query params, response headers/status/exceptions, and
sequential different responses to the same URL via `side_effect`.

Cost if wrong: the HA-free client tests now import a Home Assistant test
utility, so they cannot run without `pytest-homeassistant-custom-component`
installed — but the full suite already requires that package, and the
production client itself still imports nothing from `homeassistant`.
Sequential-response tests are somewhat more verbose via `side_effect` than
they would have been with `aioresponses`. One consequence: a test that used
to assert "no form body was sent alongside the JSON body" can no longer make
that assertion, because the mocker records `data or json` into a single
slot — confirmed to be a lost assertion, not a live failure mode in
`client.py`.

**Rate-limit skip semantics are intentional and pinned by a test.** When a
poll cycle is skipped to conserve the observed portal rate-limit budget, the
coordinator returns cached data and `last_update_success` goes back to
`True` before the portal has actually been re-contacted. This looks like a
bug (data appears fresh when it merely wasn't re-fetched) but was decided to
be the better trade: blanking every entity to "unavailable" for a full cycle
just because the integration chose to be polite is worse for the user than
serving one-cycle-stale data. The semantics are documented in the coordinator
and locked in with an assertion so the decision is tested rather than
accidental.

Cost if wrong: after a rate-limit skip, entities show one cycle of
stale-but-recent data instead of going unavailable. If that proves
misleading in practice, the fix is a two-line change — re-raise
`UpdateFailed` on the skipped cycle instead of returning cached data.

**Coordinator refresh atomicity.** `_refresh_details` and `_refresh_account`
build their result locally and assign it to `self._details`/`self._wallet`
once, at the end, rather than writing fields as each call succeeds. This
closes an edge case rather than documenting it: a failure partway through no
longer leaves cached state ahead of the last successfully published poll.
(Note: a later task on the per-charger notify switch reintroduced a
comparable partial-write hazard on a different field — see the notify-switch
race below — so this invariant is not universal across the file.)

## What the portal does and does not expose

The two load-bearing reverse-engineering findings — that
`findCurrentTransactionStartTime` returns elapsed milliseconds rather than a
timestamp, and that the energy field named `totalKw` actually holds kWh, not
power — are documented with the supporting arithmetic in
[`docs/api.md`](api.md#findcurrenttransactionstarttime-returns-no-start-time)
and are not repeated here. Both were discovered from a live charging session
captured on 2026-09-17 (transaction 9088676, socket 11242 on station 6041),
which invalidated two of the three synthetic session fixtures the plan had
assumed and forced a client method signature change
(`find_current_transaction_start_time` → `find_current_transaction`, which
now returns a parsed transaction rather than a datetime, since deriving a
start time needs a wall clock the client should not own).

**Capabilities that exist in the payload but have no driver-portal
endpoint.** `getStationCapabilitiesAndValidate` and the logged-in account's
own permissions describe operations well beyond start/stop: **setting the
charging current** (`SET_CHARGE_CURRENT`), **charge-full-speed**
(`CHARGE_FULL_SPEED`), **unlocking a socket** (`UNLOCK_SOCKET`), **charging
profiles**, and **boost**. None of these has a corresponding endpoint
anywhere in the driver portal's own JavaScript bundles — they are
operator-portal operations, surfaced in the shared capability/permission
data without a driver-facing endpoint to invoke them. This integration
deliberately does not implement them. Do not add a "set current" or "boost"
service on the strength of the capability list alone: doing so means
guessing at an unpublished operator-portal endpoint, not calling something
the driver portal actually exposes. (Full detail and the search method are
in [`docs/api.md`](api.md#what-the-portal-does-not-expose).)

By contrast, **notify-me-when-available** is reachable through three
`customerFacade` endpoints and is implemented as a per-charger switch.

Cost if wrong (capabilities exclusion): if those operator operations do
exist under names the driver bundles never reference, working features have
been left on the table; confirming that would need traffic captured from an
operator account, which this project does not have.

## Integration design and entity layout

**Session visibility follows the charger, not just the account.** Beyond
the originally planned account-level "current session" sensors, a live
charge is also mirrored onto the specific charger device in use: a
per-charger "my session here" binary sensor, a per-charger stop button that
refuses to act when the session belongs to a different charger, and
per-charger sensors for session energy, cost, start time and duration. This
was a deliberate widening of scope on request, traded against creating more
entities per charger than the original design — a user can hide the extra
entities but not un-create them.

**Socket price unit is derived, not hardcoded.** The price-per-energy sensor
computes its unit from the socket's own tariff currency
(`SocketPrice.currency`) rather than a fixed `"GBP/kWh"` string, because this
Mer tenant's login payload lists two active currencies (GBP for the UK, EUR
for Ireland) — a hardcoded unit would mislabel an Irish account's prices.
Home Assistant tolerates a sensor whose unit is computed as long as it does
not change for a given account, and a currency does not.

**Diagnostics redaction is scoped, not by field name globally.** Several
identifiers are generically named `id` (stations, sockets, the wallet, and
transactions all use it), so redacting every field literally called `id`
would hide the very identifiers diagnostics exist to show. Instead, specific
nested objects get a second, targeted `async_redact_data` pass: the last
transaction's `id` (identifies one person's specific charge) and the
wallet's `id` (a per-account handle structurally equivalent to the
already-redacted customer id, not a shared-resource key like a station or
socket id). A test pins the other half of the contract — that station and
socket ids stay visible — so a later, broader redaction change can't
silently blank them. Diagnostics also serialize `timedelta` fields
explicitly, since active-session and estimate data include durations that
would otherwise fail to serialize during the one situation — a live
charge — when someone is most likely to pull diagnostics.

**Notify-switch write race, resolved with a lock.** `self._notify` (the
per-charger notify-when-available switch state) has two writers with
different consistency needs: a user's toggle, and the hourly details
refresh that can overwrite it with a stale snapshot if the two interleave.
Considered and rejected: a per-key merge (would require writing to
`self._notify` before every call in a refresh has succeeded, undoing the
atomicity invariant described above) and re-applying the toggle after a
refresh completes (needs a generation counter — more machinery than the
problem warrants). Chosen instead: a shared `asyncio.Lock` held across the
fetch-and-commit side of the refresh and the call-and-write side of the
toggle.

Cost if wrong: a toggle issued exactly during an hourly refresh is delayed by
about the length of two network calls (roughly a second), rather than being
silently lost or momentarily disagreeing with the portal for up to an hour.

**Coordinator polling burden.** The steady-state design polls one charger's
full details per cycle and rotates, to keep the per-minute call budget low.
On first setup, reload, or an options change, every selected charger is
primed in a single cycle instead — an un-detailed charger has no socket
names, model, or serial yet, so its entity unique-ids would freeze wrong
without this (verified empirically: omitting it broke entity-id assertions
in six tests). Steady-state worst case is a constant 6+2N calls regardless
of charger count; the one-time priming burst can exceed that, but only on
user-initiated, infrequent events (setup, reload, adding or changing chargers), not on
the recurring poll.

## Deferred and parked trade-offs

**Optional-endpoint failures degrade silently.** `_refresh_optional` swallows portal
errors from the wallet, history and detail refreshes, so one broken endpoint cannot make
every availability sensor unavailable. The cost is that a real permissions change on one
of them shows only as a debug log and a stale sensor. Raising the log level after repeated
failures would be a reasonable refinement.

**Deferred minor findings.** The first build's final review judged about twenty minor
findings non-blocking. They are duplicated helpers, untested but traced-safe failure
paths, cosmetic organisation such as `sensor.py`'s size, and narrow forward risks such as
an unread DC fixture and an unchecked wheel glob in `scripts/bootstrap-dev`. The
item-by-item list was not kept.

## 2026-09-23: chargers are config subentries; setup asks only for credentials

*Per-charger subentries were replaced by per-site ones in the next entry.*

**Decision.** Initial setup takes the e-mail and password and nothing else. Each
monitored charger is a Home Assistant config *subentry* of type `charger` on the
account entry, added from the integration page's "Add charger" button (site search →
site → tick chargers, already-added ones hidden) and removed from its own card. The
site device and its three aggregate entities are gone; the aggregates now live on the
account device and cover every added charger, since one entry can hold chargers from
several sites. Configure keeps only the poll interval.

**Why.** The maintainer asked for setup to stop requiring a charger up front and for chargers
to be searchable and addable afterwards. Subentries are HA's native shape for exactly
that: per-charger cards, an Add button, per-charger delete, and automatic removal of
the devices and entities registered under a deleted subentry. An options-flow
"manage chargers" menu would have reimplemented all of that by hand and left the
orphaned-device problem the README used to warn about.

**Consequences.** Entry `VERSION` is 2 with no migration; no version-1 entry existed
outside the dev instance. A flow can return only one subentry, so when several
chargers are ticked the extras are added through `async_add_subentry` before the
flow finishes; each addition triggers a reload, which is fine for the handful of
chargers anyone monitors. Aggregate unique ids moved from `<entry>_site_<key>` to
`<entry>_account_<key>`.

## 2026-09-23: one subentry per site, not per charger

**Decision.** A charging site is the subentry (type `site`, data `site_id`, `site_name`,
`station_ids`); its chargers' devices are registered under it, so the integration page
shows one group per site with its chargers inside. Adding chargers at a site that
already has a subentry extends it. A site's "Change chargers" (subentry reconfigure)
unticks chargers; setup then deletes devices of chargers no longer monitored. Entry
`VERSION` 3, with a migration from version 2's one-subentry-per-charger.

**Why.** Per-charger subentries put every charger in its own group titled with its own
name, a duplicate of the device inside it. The maintainer asked for chargers to sit together
under their site. The account device's "Devices that don't belong to a sub-entry"
group is Home Assistant's fixed label for entry-level devices and cannot be renamed.

## 2026-09-24: start/stop presses wait for the outcome; push channel for live status

**Decision.** A start or stop press holds the service call open until the charger shows
the result (charging / ready for cable / stopped), raising after 60 s if the portal
accepted the command but nothing visible happened. Outcomes are recorded on a "Last
command" sensor and fired as `mer_command_result`. The coordinator also keeps the
portal websocket open: pushed socket status changes for monitored chargers and session
estimates are applied immediately, the waiter resolves on them, and polling drops to
5 minutes while connected, returning to the configured interval (with an immediate
catch-up poll) when the channel drops. Reconnects back off from 5 s to 5 min.

**Why.** Before, a press returned on the portal's acknowledgement and one poll ran 5 s
later, usually before the charger had changed state, so the UI gave no feedback and the
entities lagged up to a minute. HA's frontend already shows a spinner, tick or cross for
a held-open press, so waiting is the native way to show the outcome. The websocket was
probed read-only first: it is a broadcast the client filters, costs nothing against the
rate limit, and carries exactly the socket status and pending-command flags needed.

**Consequences.** Command polling costs up to 12 requests per press when the push
channel is down; it stops early at rate-limit headroom 2. Wallet, history and details
still come from the poll. Connection behaviour over many hours is untested; the loop
assumes drops and reconnects, and the "Live status" diagnostic sensor (first called "Live
updates") shows the state. A 3-minute silence watchdog was added later for connections that
stay open but stop delivering.

## 2026-09-24: pushes must not reschedule the poll; session duration is a local ticker

*The ticker was removed later the same day; see the next entry.*

**Decision.** Pushed updates, command polls and command results are published through
`MerCoordinator._publish`, which sets the data and notifies entities without touching
the poll schedule. The running session's duration is advanced by a local 30-second
ticker (`async_track_time_interval`) that runs only while a session with a known start
is in the data; it is re-evaluated after every publish via `async_update_listeners`, so
a poll, a pushed status change or a completed stop command that ends the session also
stops the ticker. Each poll re-reads the duration from the portal and corrects drift.

**Why.** `async_set_updated_data` pushes the next scheduled poll a full interval into the
future. With estimates arriving every ~45 s over the push channel, the 5-minute poll
never ran: energy tracked the app while the duration, wallet and history froze for over
an hour on a live instance (diagnostics, 2026-09-24). Nothing pushes the duration,
and polling it every 5 minutes would make it jump in 5-minute steps, so it is kept
locally. 30 s rather than 1 s because the sensors show hours and minutes and every state
change is recorded; the "Active session started" timestamp sensor gives a live
per-second readout for free.

**Consequences.** The ticker is not registered as a coordinator listener (that would keep
the coordinator polling after entities unload); it hooks `async_update_listeners`. It is
cancelled on entry unload and Home Assistant shutdown. README's "What comes from where"
table records which data is pushed and which is polled.

## 2026-09-24 (later): no local duration ticker after all

**Decision.** The 30-second session-duration ticker added earlier the same day is
removed. The duration sensors update on polls only; the "Active session started"
timestamp sensor is the live view.

**Why.** The maintainer preferred it: fewer recorder rows, no extra timer and separate code path
to reason about, and it matches how other integrations present a running total. The
timestamp sensor already gives a per-second display for free, so the ticker bought
little. The push-versus-poll table and the no-reschedule publish path stay.

## 2026-09-24: counts instead of "any socket available"; per-charger count; session seam; no power sensor

**Decision.** The account's "Any socket available" binary sensor is removed: a numeric
trigger `above: 0` on "Available sockets" is no more work, and that sensor now carries
the free-socket list plus `total_sockets` and `chargers`. Each charger gets its own
"Available sockets" count with `total_sockets`. Per-charger and per-socket session
lookups go through `MerData.sessions` / `session_on_station` / `session_on_socket`, so
multi-session support later only changes how `sessions` is filled. No "session power"
sensor: `rateEstimation` is not live power (see docs/api.md) and energy steps too coarsely
to derive one usefully. *The "no power sensor" part was reversed in the next entry.*

## 2026-09-24 (later): socket status replaces socket "available"; charging rate after all

**Decision.** The socket "available" binary sensor is removed; its `charger`, `socket` and
`start_button` attributes move to the socket status sensor, and the "offer a free charger"
blueprint picks socket status sensors and triggers on `available`. Session "charging rate"
sensors (account and per charger) expose `rateEstimation` in kW.

**Why.** Same reasoning as the account-level count: a state trigger on `available` is no
more work than on `on`, and the status says why a socket is not free. On the rate, the
earlier "not live power" conclusion was drawn from differencing energy snapshots that turn
out to lag the meter unpredictably; against the Mer app's "estimated rate" and the car's
own battery-side reading (5.9 kW vs 6.55 at the charger) the field is the charger-side
rate, refreshed with each meter reading.

## 2026-09-28: start via approveStartCharge with the account's card

**Decision.** Starting a charge looks up the account's charging cards for the socket
(`findCustomerCardsBySocketId`) and sends `approveStartCharge` with the first card's
number, as the portal's own web app does on "connect and swipe". `startChargeNow` is no
longer used.

**Why.** The first real start from Home Assistant was refused as not authorised. Reading
the web app's code showed `startChargeNow` is the separate "Charge now" button, offered
only when the socket's allowed operations include `START_CHARGE_NOW`; the normal start is
`approveStartCharge` with a card. The start endpoint had been taken from the API surface
during development without a live start, by design, so this was untested until now.
Accounts with several cards get the first; the web app asks, which could become an
option later.

## 2026-09-28: one start button; the method comes from socket capabilities

**Decision.** Each socket keeps a single start button. On press, the coordinator reads the
socket's capabilities (`getStationCapabilitiesAndValidate`, which covers the whole
charger) and sends `approveStartCharge` if `START_CHARGE_FROM_SERVER` is allowed, else
`startChargeNow` if `START_CHARGE_NOW` is, else fails with the denial reason without
sending anything. The button's availability uses the same capabilities, re-read 5 s after
a charger's socket statuses change (poll or push) and falling back to the status rule
when unknown. The start method is recorded on Last command and the event.

**Why.** This is the web app's own logic. A live read showed `START_CHARGE_NOW` denied
with `INVALID_CARD` for the app's virtual card on every socket, so "Charge now" is for
other card types, which a distributed integration should still support. Reading
capabilities only on status changes keeps the cost to a few requests an hour at a busy
site, against a rate limit whose refill is unknown. The "Charge now" path is untested live.

## 2026-10-05: the socket's status, not cached capabilities, decides state-based starts

**Decision.** A start button is available when the socket's status allows a start (free,
or plugged in and waiting) and the cached capabilities do not refuse both starts for a
reason other than the socket's state. A denial of `OPERATION_NOT_ALLOWED_IN_CURRENT_SOCKET_STATE`
defers to the status. **Refresh now** also re-reads every charger's capabilities.

**Why.** On a live instance a socket showed available while its start button stayed
greyed out, and Refresh now did not help. The capabilities are read once, 5 s after a status
change. If the portal still saw the old state then, its "not allowed in the current socket
state" answer stuck until the socket next changed. A read-only probe showed the portal
judges each socket by its real state whatever status is sent, so the status the
integration already has is the better source for state. The capabilities still grey out
starts refused for other reasons, such as the card. A wrong "available" costs little: the
press re-reads the capabilities and fails with the portal's reason without sending
anything.

## 2026-10-06: the Charging sensor remembers where your last session ended

**Decision.** When a session ends, the coordinator records where it ran and when
(`last_session_end`) and re-reads the charge history in the same poll, or straight after a
pushed end. The Charging sensor's attributes give the current session's charger, socket and
ids, or the last session's with `ended_at`; after a restart the history's last session stands
in, without its socket. Socket status sensors gain `station_id` and `socket_id`.

**Why.** The free charger blueprint offered the charger the user had just unplugged from. The
blueprint leaves out the charger whose session ended after the tracker arrived in the zone,
comparing ids rather than names. The history alone could not do it: it refreshes every
15 minutes and records no socket.

**Load, measured.** Three minutes of the push channel (2026-10-06): 354 messages, all status
for other chargers; 48 µs of parsing each; 0.07% of one core for the whole process including
TLS; about 6 MiB an hour of JSON before compression. No "only at work" switch was added: the
CPU cost is negligible, and only the bandwidth would matter, on a metered connection.

## 2026-10-07: Android taps carry no action_data; a socket starting to charge polls

**What happened.** Read from a live instance (automation traces and history). The offer
went out the moment the tracker arrived. About a minute later, six Start taps over 20
seconds, from the car and the phone, were all ignored: the Android app sends back the
notification's own fields (tag, title, message, `action_1_title`), but not `action_data`, so
the blueprint never matched them. A press in Home Assistant 10 s later worked, reaching
"Ready, plug in" 6 s after that. The socket went to charging about a minute later, but the
session was only recognised at the next 5-minute poll, nearly 5 minutes on, so the
notification stayed until then.

**Decision.**
- The blueprint recognises its own notification by the tag, and on Android starts the socket
  on offer now, provided `action_1_title` still names it. If the offer has changed, it says
  "Too late" rather than starting another socket. A repeat tap within a minute of a press is
  ignored; one tap was reported twice, by the car and the phone.
- A status push showing a socket on your chargers starting to charge, while no session of
  yours is known and no command is running, polls straight away. A charge by someone else
  costs one extra poll.
- A refresh requested from a push handler is requested after the push is published. Mocked
  requests can complete before the handler returns, and the handler's publish then
  overwrote the poll's result.
- A pushed session end no longer polls at once to refresh the history. The portal can still
  report the session briefly, and that poll would bring it back. The history is re-read at
  the next poll instead.

The minute's delay before the notification appeared in the car is not on Home Assistant's
side: it sent the notification in the same second as the arrival.

## 2026-10-12: after your own start, keep asking for the session until it appears

**What happened.** Read from a live instance. A start reached "Ready, plug in" after 21 s.
21 s later the socket went to "paused" (a charging state), and the 2026-10-07 rule polled
once, but the portal did not report the session yet. 4 s after that it went from paused to
charging, which is not a new start of charging, so there was no second poll. The session
appeared at the next regular poll, about 5 minutes later, which cleared the "Plug in"
notification and enabled Stop.

**Decision.** When a socket you recently started (a start on it within 10 minutes that wasn't
rejected) begins charging and no session is known, the coordinator asks
`findLastActiveChargeSocket` at 10, 20, 30, 60 and 120 s, one request each, and polls fully
as soon as it reports the session. Charges by others keep the single poll. The watch is tied
to the config entry, so it is cancelled on unload.

## 2026-10-15: after you stop, only sockets that free up later are offered

*The rules stand; the timestamp gave way to a flag on 2026-11-05.*

**What happened.** Read from a live instance. The user stopped charging on Charger A to go
home. Once its socket had been free for 30 s, the blueprint offered Charger B, which had
been free all along. Charger A was correctly left out as the charger just left. The "Only
offer when" condition (the car below its target) held at 96.8% of 100%.

**Decision.** Once a charge of yours has ended since you arrived, only sockets that become
free after it ended are offered, and still never on the charger you left. Stopping to go
home offers nothing already free, and you are out of the zone before anything else frees.
Stopping early to let someone else charge still offers one that frees up later, so you can
top up. The "taken" update applies the same rule, so a socket that was never on offer being
taken changes nothing. A socket freeing up now sends the offer only when it is the one to
offer. Before, any socket freeing up re-sent the current best offer, alerting again for an
offer already showing.

**Refined the same day.** Leaving out the whole charger you left for the rest of the visit
was too broad. Now only the socket you left is held back, and only until someone else has
used it. The coordinator records when that socket, having freed after your session, next
goes into use (`socket_reused_at` on the Charging sensor). The blueprint offers it again
only if it freed after that time. A timestamp rather than a flag, because the flag flips in
the same update that has the socket taken: the "taken" check then counted the socket as
having been on offer when it never was.

## 2026-10-19: the portal stopped sending its rate-limit header

**What happened.** A live instance's Portal requests remaining sensor had read "unknown" for as long
as the recorder's 10-day history went back. Its long-term statistics show it moving every
hour (5 to 9) from 2026-09-24, then frozen at 8 from 05:00 UTC on 2026-10-06, and unknown
after the v0.7.2 restart that morning. The client kept its last value when a response had no
header, which is why it froze rather than cleared. A read-only probe on 2026-10-19, from
another network and with plain requests, found no rate-limit header on any response. The
reading code has not changed since 2026-09-17. So the change was Mer's or Driivz's: a
weekday 06:00 UK deployment, by the look of it.

**Decision.** Keep reading the header, so the safeguards work again if it returns. An API
response without it now clears the value instead of keeping a stale one; HTML page fetches
leave it alone. The sensor is disabled by default for new installs and stays enabled where it
already exists. In the 9.4 days checked, about 3,000 polls met no rate-limit refusal.

## 2026-10-19: an option to notify even while the account is charging

**Decision.** The blueprint gains "Notify even while the account is charging", off by
default. With it on, offers ignore the account's Charging sensor and the after-stop rules,
and a charge starting moves the notification on to the next free socket, quietly, instead
of clearing it. The zone check and the user's own conditions still apply.

**Why.** The maintainer raised three cases where the account's charging says nothing about whether
an offer is wanted: a second car, looking out for a friend or colleague, and an account
shared with family or colleagues, whose charges elsewhere would otherwise suppress offers.

**Why an option, not a default condition.** A default in the "Only offer when" conditions
would not reach automations that already set their own conditions: the maintainer's would have
started offering while charging after a re-import. It also could not switch off the
after-stop rules or change what happens when a charge starts, and a default cannot refer to
the Charging sensor chosen in another input. Narrower rules come from turning the option on
and adding a condition, such as the user's own car not charging.

## 2026-11-02: a pushed end stays ended; a zone-edge bounce is not an arrival

**What happened.** Read from a live instance. Stop charge from Home Assistant worked,
reaching "Stopped" 30 s after the press, the first stop confirmed live. Six seconds after
the press, a push showed the socket had stopped charging and Charging went off. 0.1 s later,
the stop command's own poll still found the session in the portal and brought it back, until
the portal caught up 24 s later. That "on" counted as a charge starting, so the blueprint
ran the user's "When charging starts" actions for nothing. Then, leaving the zone, the
phone's location went back inside the zone for 10 s. The blueprint took that as an arrival
after the stop, outside the after-stop rules, and offered the charger just unplugged.

**Decision.**
- A session ended by a push stays ended against polls for 2 minutes (`PUSHED_END_TRUST`),
  unless a push shows that socket charging again. This covers regular and command polls,
  so a stop also resolves as soon as the push arrives.
- The blueprint ignores a re-entry within 2 minutes of leaving the zone. Real arrivals come
  from further away; the bounce seen was 10 s.


## 2026-11-05: one session tracker owns "your session"

**Decision.** `session_tracker.SessionTracker`, pure and with no Home Assistant imports, owns
whether your session runs, when it ended (left socket freed and reused), the pushed-end trust,
and the own-start window. The coordinator feeds it every poll, status push, estimate push and
command with `now`. It publishes the tracker's `active` and `last_session_end` (now on
`MerData`), and carries out the intents it returns: `PollNow`, `WatchForSession(delays)`,
`RereadHistory`. The windows moved from `const.py` into the tracker. Behaviour from 2026-10-07,
10-12, 10-15 and 11-02 is unchanged; terms are in CONTEXT.md.

**Why.** The rules were spread over six coordinator fields and eight methods, with unwritten
caller rules: filter every session fetch, note the end before assigning, follow the left
socket on every publish. Tests had to drive the websocket and call private methods. They are
now table tests of the tracker; a few coordinator tests prove the intents run.

**Consequences.**
- A poll that fails after fetching the session keeps what the tracker saw. The end is recorded
  once, at first sight, instead of again at the next good poll.
- A start/stop cancelled mid-wait counts as finished and not rejected, so its socket's
  charging is treated as your own start.
- A publish takes the session from the tracker. A push handler's publish therefore cannot undo
  a session found by a poll it triggered. Intents still run after publishing, so stations
  aren't overwritten either.

## 2026-11-05: entities read one snapshot; views composed once

**Decision.**
- `MerData` is the only state entities read, frozen. It now also holds capabilities, live-status
  connection, last poll and configured order, plus the lookups (`station`, `socket`,
  `configured_stations`, `start_allowed`).
- The coordinator keeps one private field per item and builds `MerData` in `_snapshot()` only.
  Every change is a field write then `_publish()`. No `replace(self.data, ...)`, no mirrors.
- `socket_view` / `session_view` (entity.py) build the names/ids/start-button dicts. Socket
  unique-id format defined once (`socket_unique_id`).
- `active` and `last_session_end` come from the session tracker (entry above) via `_snapshot()`.
- Stay off the snapshot: `last_push_at` (diagnostics, no publish), HA's `last_update_success`/`last_exception`/`update_interval`, and
  `client.rate_limit_remaining`. "Last poll" attributes and "Requests remaining" read the coordinator.

**Why.** State was split between `MerData` and coordinator attributes, mirrored state was written
twice, capability reads republished unchanged data, and the socket dict was built four ways.
Attribute logic is now pure functions of a snapshot and tested without Home Assistant.

**Rejected.** `MerData` as the only store (`replace(self.data, ...)` everywhere): a poll building
its result from `self.data` could overwrite a notify toggle landing mid-poll, the race
`_notify_lock` exists for.

**Cost if wrong.** Entity ids, unique ids, attribute names and values unchanged; only the
status sensor's attribute order moved. Reverting is internal.

## 2026-11-05: one commands module owns start/stop and its outcome

**Decision.**
- `commands.Commands`: `start(station, socket, status_before)` / `stop(station, socket)` →
  `Outcome` (result, method, message, error, capabilities read). No Home Assistant imports.
  Inside: start method from capabilities, send, wait, pure outcome rules.
- Waits on a `Changes` port: `pushed(timeout)` (a view after a pushed change, else None) and
  `poll()` (fetch, publish, view). Policy (push first, rate floor, failed poll skips) in the
  module; mechanics in the coordinator's adapter. The Driivz client is the portal port.
- Capability rules on `SocketCapabilities`: `start_method`, `start_refusal`,
  `refuses_start_whatever_the_state`. `MerData.start_allowed` delegates.
- `Cadence(interval_seconds, max_polls)` injected; `commands.cadence` public. `COMMAND_*` in
  const.py gone; `RATE_LIMIT_FLOOR` lives in commands.py. Unconfirmed message's seconds come
  from the cadence.
- Coordinator keeps the HA side: tracker started/finished, merges capabilities read, records
  Last command, fires the event, raises `DriivzError` / `CommandUnconfirmed`.

**Why.** `_run_command` took closures (`done`, `send`, `method_of` over a `nonlocal`), and
`_await_outcome` mixed push-vs-poll, the floor and publishing. Capability rules were split
between start and availability. Tests patched constants and drove presses for every outcome;
outcomes are now table tests of the module, buttons test only the error mapping.

**Consequences.**
- Outcomes, methods, messages and the event unchanged (ADR 09-24, 09-28, 10-05).
- Capabilities read at a press are kept when the command finishes, not before sending. A
  refused start's are kept at once, as before.

**Cost if wrong.** Internal only; reverting restores the closures in the coordinator.

## 2026-11-05: tests run against one fake portal

**Decision.**
- `tests/fake_portal.FakePortal` replaces the conftest `MagicMock` client, `charging_socket`,
  blueprint `busy()`, button `with_socket_status()` and `test_commands`' `make_client`. One
  `portal` fixture; every client the integration creates is that portal.
- State: chargers, details, capabilities, subscriptions, wallet, history, your session.
  Verbs `charge`, `await_cable`, `stop`, `free`, `take` change sockets and your session
  together, and push the status while live (`go_live()`).
- `calls[name]` records arguments; `fail(name, error, times)` / `clear(name)` inject errors;
  `hold(name)` parks one call. Start/stop only record: the test scripts the charger.
- No lag knobs. The tracker's table tests own the lags; the few integration tests that need
  one desync state explicitly, with a comment.
- `test_fake_portal` checks every public client coroutine has a fake with the same
  parameters. Production code unchanged; client tests stay on `AiohttpClientMocker`.

**Why.** Two mocks (session, chargers) were set separately, so states contradicted
themselves: the default session ran on 11242 while the chargers showed it free. Pushes came
from a websocket fake that knew nothing of either.

**Rejected.**
- Lag knobs and named incident scenarios: duplicate the session tracker's table tests.
- `AsyncMock(wraps=...)` around the fake: keeps `await_count`, but `return_value` could
  still bypass the state.
- A `Portal` Protocol in production: nothing type-checks it; the parity test does.

**Cost if wrong.** Tests only. The fake can drift from portal behaviour it assumes (a
charger's status follows the socket last changed); fix the fake, not each test.

## 2026-11-05: socket status sensors say what the blueprint used to work out

**Decision.** Socket status sensors gain `held_back` and `own_start` (terms in CONTEXT.md), from
the session tracker. The blueprint's free list drops held-back sockets once a charge of yours
ended since arrival. Its "taken" branch reads `held_back` from `trigger.from_state` and
`own_start` from `trigger.to_state`, instead of recomputing from the Charging sensor and finding
Last command. Charging loses `socket_reused_at`. Last command gains `station_id`, `socket_id`.

**Why.** The blueprint re-derived what the tracker knows, the offerable rule twice. It matched
Last command by display names, scanning every Mer entity. Its own-start window (5 min)
disagreed with the tracker's (10 min). Rules now sit in table tests on the tracker; blueprint
tests only check the wiring.

**Flag over timestamp, reversing 2026-10-15.** That entry rejected a flag because it flips in
the update that has the socket taken. `trigger.from_state` holds the value before that update.

**Consequences.**
- Own start: 10 min, as the tracker; a running start counts (a dashboard press is taken
  mid-command); a rejected one doesn't.
- "Already free" is tracked by the integration: free in the snapshot before the end and since.
  A socket's sensor going unavailable no longer restarts its free spell.
- After a restart nothing is held back; the blueprint's `last_changed` comparison did the same.

## 2026-11-05: coming back from unavailable is not a change

**What happened.** Read from a live instance. Two restarts during a charge turned Charging
`unavailable → on`; each ran the blueprint's "When charging starts" actions.

**Decision.** The blueprint ignores entity-unavailable transitions:
- Charging started: `not_from` unavailable/unknown.
- Freed/taken: skipped when either side lacks `socket_id`. HA drops an unavailable entity's
  own attributes; a socket whose portal status is `UNAVAILABLE` (out of service) keeps them,
  so a charger back in service is still freed.

**Cost if wrong.** A socket freed, or a charge started, while Home Assistant is down isn't
announced until its next change.

## 2026-11-05: a fault is not a pushed end

**What happened.** Read from a live instance. Mid-session the socket flapped between paused
and charging, then was pushed `FAULTED` for 4 minutes. That counted as a pushed end: Charging
went off. The portal kept the session; after the 2-minute trust a poll brought it back, and
that "on" ran the blueprint's "When charging starts" actions. The user's stop then ended it.

**Decision.** A push of `FAULTED`, `UNAVAILABLE` or `UNKNOWN` on your socket doesn't end the
session (`NOT_AN_END`). Polls, and a later `FINISHING`/`AVAILABLE` push, still do.

**Cost if wrong.** A session that a fault really ends shows as charging until the next poll
(up to the poll interval).

## 2026-11-09: a bounce on arrival isn't a leave

**What happened.** Read from a live instance. Arriving, the phone reported in the zone, out
10 ms later, and in again 11 s later. The arrival sent "No Mer charger free"; the "leave"
cleared it; the re-entry fell in the 2-minute bounce window, so nothing replaced it.

**Decision.** The bounce rule is symmetric: a leave within 2 minutes of entering is ignored,
as an arrival within 2 minutes of leaving already was.

**Cost if wrong.** Driving in and out within 2 minutes leaves the notification showing
until the next leave.

## 2026-11-25: who is charging, by customer id

**What happened.** A read-only probe (docs/api.md, Who is charging) found the charging
account's customer id on in-use sockets in `findStationById`, and sometimes in the push.

**Decision.** Socket status sensors show it as `driver_id`, with `driver` from a Known
drivers option (`id: name` lines in Configure). The coordinator keeps socket → customer id:

- **Set** from any push or detail that carries one; an empty push changes nothing, since
  pushes mostly omit it.
- **Cleared** only when the socket is free (poll, push or detail), so a mid-session fault
  keeps it.
- **Looked up** when a session past preparing has no id: that charger's detail is read at
  the next poll, once per session found or not, ahead of the hourly refresh in the
  one-charger-per-poll budget.

Names live in options, not a helper or template, so the attribute carries them and
diagnostics can redact them.

**Cost if wrong.** A swap between polls with no push in between keeps the previous driver
until the hourly detail. The ids are other customers'; if Mer drops the field, `driver_id`
stays empty and nothing else breaks.

## 2026-11-26: no customer id shows as none

**What happened.** Read from a live instance. A charging socket's detail had no customer
id, and nothing else the portal returns named the session; `driver_id` stayed empty, the
same as "not looked up yet".

**Decision.** Once a session's charger detail has been read without an id, `driver_id` is
`none` until an id turns up or the socket is free.

**Cost if wrong.** If the portal only adds the id late, `none` shows until the next push
that carries it or the hourly detail.

## 2026-12-09: one intake for socket statuses

**What happened.** Statuses came in three ways, each with its own follow-up. A command's poll
(push down) stored new statuses without re-reading capabilities or forgetting free sockets'
drivers; the next poll then saw no change, so a start button could keep capabilities read
before the command (the 2026-10-05 symptom), and a driver stayed until that poll.

**Decision.** `MerCoordinator._take_statuses(reading, complete=)` is the one way statuses
come in: poll (`complete`, replaces), a command's poll and a push (merged). It keeps only
configured chargers (others reach the session tracker only), re-reads capabilities on a
status change, learns pushed drivers and forgets free sockets', and feeds the tracker.
It returns the tracker's intents; callers publish, then execute them, as before.
- A poll takes statuses at fetch time, with the tracker, not at the end of the cycle.
- A stop on a charger you haven't added no longer stores it or reads its capabilities.
- The detail refresh still learns and forgets drivers on its own; unifying driver
  sources is for a Drivers module behind this method.

**Rejected.** A pure intake module now, like the session tracker: it would have to own
drivers, pre-empting the Drivers module.

**Cost if wrong.** Internal. A poll that fails after fetching keeps the fetched statuses,
unpublished until the next publish, as the tracker already did.

## 2026-12-09: no push connection supervisor

**Decision.** The push lifecycle (reconnect backoff, silence watchdog, fresh login, poll
interval, catch-up poll) stays in `MerCoordinator.async_run_push`. No separate supervisor
module with an injected clock.

**Why.** An architecture review suggested one. Its rules are a handful of lines; the rest is
websocket I/O that stays in the coordinator. One caller, two behaviour changes since
2026-09-24, no flaky tests. Its interface would be about as big as the rules, and the
integration tests would swap a patched constant for an injected sleep: no simpler.

**Revisit** when the lifecycle gains a third behaviour (jitter, a second channel, another
relogin rule) or its tests turn flaky.

## 2026-12-09: command actions return the outcome; the blueprint stops hunting for it

**Decision.**
- `mer.start_charge` / `mer.stop_charge`: one `entity_id` (a start button; the account's or a
  charger's stop button), response only, flat: Last command's fields (`as_event_data`).
  Rejected and unconfirmed are returned, not raised. `ServiceValidationError` for a non-Mer
  or wrong button, or when the button would be greyed out (no portal request).
- The coordinator returns the `CommandResult` whatever the outcome; the button raises from it,
  messages unchanged. Two adapters on one seam.
- Blueprint: calls the action instead of `button.press` and scanning every Mer entity for a
  `requested_at` within 5 s. Repeat taps: skipped if any chosen socket has `own_start`,
  checked before "Too late". Android's "Too late" for an outdated offer says "The socket
  you tapped", not `message` + `action_1_title[6:]`: `message` is the user's template.

**Why.** The integration had the outcome; the blueprint guessed it by time. The repeat-tap
guard read the button's last press, which a queued second tap reached only after a good
start had greyed the button, so it said "Too late" over a start that worked.

**Rejected.**
- `wait_for_trigger` on `mer_command_result`: `button.press` returns after the event, so it
  needs `parallel`, whose variables don't leave the branch.
- Response keyed by entity (HA `target`): a start is for one socket; flat is simpler Jinja.
- Start button in the notification's action key, to drop Android's `still_offered`: the
  trigger can't match a prefix, so every notification action would run the automation.
  Untested live.
- The action catching the button's exceptions and reading Last command back: hunting again.

**Cost if wrong.** Two public actions to keep. The button and event are unchanged.

## 2026-12-09: one Drivers module

**What happened.** The Driver rules (2026-11-25, 2026-11-26) were spread over coordinator
fields and inline writes with three filters: detail learned on in use (preparing too),
lookups used in session (past preparing), and a kept detail still carried its ids, stale
after the session, in diagnostics.

**Decision.** `drivers.py`, pure like the session tracker. `_take_statuses` feeds it every
reading (`seen`), the detail refresh every detail (`read`, which returns the detail without
ids to keep); `_stations_due` asks `needs_lookup(charger)`; the snapshot carries its
`answers`, socket → id or `none` (one field, was two).
- Learned: any id a push or detail carries, whatever the status (was in use, for detail).
- Forgotten: free only. In session: in use past preparing, for lookups only.
- Looked-up marks use the detail's own statuses; the lookup queue the polled ones.

**Cost if wrong.** A detail with an id on a faulted socket now names it, as a push would.
Internal otherwise; `driver_id`/`driver` unchanged.

## 2026-12-09: no Poll plan module

**Decision.** The request budget (first cycle reads every charger and fails hard; then one
charger per cycle, lookups first, hourly detail; wallet and history every 15 min; skip the
next poll at 1 remaining or after a 429, warning at most hourly) stays in `MerCoordinator`.
No pure plan module returning skip or what to fetch.

**Why.** An architecture review suggested one. The rules are about 30 lines with one caller,
changed twice since the first build (the stagger, lookups first). Its interface (plan, mark
polled, report remaining, 429, re-read history) would be about as big as the rules, and the
coordinator would keep the I/O, error mapping and stamping a swallowed failure. The skip at
1 remaining does nothing while the portal sends no rate-limit header (2026-10-19). Tests
check the budget by portal calls per tick, not private fields.
- The skip threshold (poll, const.py) and `RATE_LIMIT_FLOOR` (follow-ups, commands.py) stay
  apart: they guard different requests.

**Revisit** when the rate-limit header returns and the skip or floor rules need changing, a
third periodic read joins wallet and detail, or a budget bug turns up that tick tests can't
pin.
