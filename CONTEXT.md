# Mer

Home Assistant integration for Mer UK EV chargers, via the reverse-engineered Driivz driver portal.

## Language

### Places

**Site**:
A charging location with one or more chargers.
_Avoid_: location, park

**Charger**:
One charging post; the portal calls it a station.
_Avoid_: station (in user-facing text), post

**Socket**:
One connector on a charger, each with its own status.
_Avoid_: plug, connector, outlet

### Data sources

**Poll**:
A request-driven read of chargers, your session, wallet and history.
_Avoid_: refresh (except "Refresh now"), fetch

**Push**:
A message from the portal's websocket: a socket's status change or your session's estimate.
_Avoid_: event, notification

**Status change**:
A socket's status differing from the one last seen, by poll, push or a command's poll. Each re-reads its charger's capabilities, and a free socket forgets its driver.
_Avoid_: update (too vague)

### Your session

**Session**:
Your charge running on a socket. The portal reports at most one ("last active").
_Avoid_: transaction (that's the history record), charge

**Session end**:
The moment the integration saw your session stop, by poll or push.
_Avoid_: stop (that's the command)

**Pushed end**:
A session end seen by push. Trusted over polls still reporting the session for a short while.
A pushed fault, out of service or unknown is not one.

**Left socket**:
The socket your last session ran on, after it ended.
_Avoid_: last socket, previous socket

**Freed**:
The left socket has been available since your session ended.

**Reused**:
Someone else started using the left socket after it freed.
_Avoid_: taken (blueprint wording for any socket)

**Held back**:
A free socket not to be offered since your session ended: free since before it ended, or the left socket until reused. Never while a session of yours runs.
_Avoid_: excluded, skipped

**Own start**:
A start command of yours on a socket, running, or recent and not rejected; its charging is expected to be your session.

**Driver**:
The account charging on a socket, known by its customer id (the portal's `customerIdentifier`); a **known driver** is one you named. Learned from any push or charger detail that carries one; forgotten only when the socket is free.
_Avoid_: user, customer (alone), owner

**Lookup**:
Reading a charger's detail for the driver of a socket in session (in use past preparing) that no push named. Once per session, found or not; found nothing shows as `none`.
_Avoid_: driver refresh

**Session watch**:
Repeatedly asking the portal for your session after an own start begins charging, until it appears.

**Session tracker**:
The integration's one view of your session: running, just ended, and what to look for next.

### Commands

**Command**:
A start or stop you sent to a socket, held open until the charger shows how it went.
_Avoid_: action (that's the Home Assistant action that sends one), request

**Outcome**:
How a command ended: charging, awaiting cable, stopped, rejected (refused, nothing waited for), or unconfirmed (accepted, nothing seen in time).
_Avoid_: result (except as the field on Last command, the event and a command action's response), status

**Command action**:
The Home Assistant action that sends a command and returns its outcome, for automations; the buttons are for dashboards.

**Start method**:
The normal start, or Charge now; the portal's capabilities pick it.

**Capabilities**:
What the portal allows this account on a socket, and why it refuses the rest. Only refusals for a reason other than the socket's state count; the status decides those.
_Avoid_: permissions

### What entities read

**Snapshot**:
Everything the entities show, as one immutable whole at a moment in time.
_Avoid_: state, data (too vague)

**Publish**:
Handing a new snapshot to the entities.
_Avoid_: update, push (that's the websocket)

**Socket view**:
A socket as automations see it: charger and socket names, their ids, and its start button.

**Session view**:
Where a session runs: charger and socket names and their ids.
_Avoid_: session place

**Start button**:
The one button per socket that starts a charge there, picking the start method itself.
