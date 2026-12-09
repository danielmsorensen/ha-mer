# Mer EV Charging for Home Assistant

An unofficial custom integration for Mer UK EV chargers, installed through the Home
Assistant Marketplace (HACS before 2026.11). It shows
whether each socket on the chargers you pick is free, occupied or charging, starts and
stops charges, and reports your active session, last session and wallet balance.

> **Unofficial.** Not affiliated with or supported by Mer or Driivz. There is no public
> Mer API: everything here was reverse-engineered from the Mer driver portal
> (driver.uk.mer.eco), which can change without notice and break this integration. Use
> it at your own risk, on your own account.

## Installation

[![Open your Home Assistant instance and open this repository.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=danielmsorensen&repository=ha-mer&category=integration)

The button opens the repository in the Marketplace (Home Assistant 2026.11+) or HACS
(older). Then install **Mer EV Charging (UK)**.

- **2026.11+:** no restart needed to install; an update asks for a restart with a repair.
- **Older, HACS:** restart Home Assistant after installing or updating.

Without the button: search **Mer EV Charging** in **Settings → Marketplace** (or HACS).

## Setup

[![Open your Home Assistant instance and start setting up Mer.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=mer)

**Settings → Devices & services → Add integration → Mer** asks only for the e-mail and
password of your Mer app account. That creates the account device; chargers come next.

On the integration's page, **Add charger**:

1. **Search for the site** by any part of its name as the Mer app shows it ("riverside"
   finds "Riverside Retail Park - Anytown"), and pick it. The list ends with **Search
   again**.
2. **Tick the chargers** to monitor. Each becomes a device in that site's group; chargers
   already added are not offered. A **go back** checkbox returns to the site list.

A site's menu has **Change chargers** (untick to stop monitoring one) and **Delete**.
The account device sits under Home Assistant's "Devices that don't belong to a
sub-entry", since it belongs to the whole integration.

**Configure** has the poll interval (30–600 seconds, default 60) and **Known drivers**
(see [Who is charging](#who-is-charging)). If your password changes, Home Assistant
prompts you to re-authenticate.

## Entities

Entity names are prefixed with the device name, e.g. "Charger A Left status" or "Mer
account wallet balance". A charger's model and serial number are on its device page.

### Charger device

| Entity | Meaning |
| --- | --- |
| Status | The charger's own status (`available`, `charging`, `faulted`, …) |
| Available sockets | Free sockets on this charger; `total_sockets` attribute |
| My session here | On while your session runs on this charger; `socket` attribute |
| Session energy, cost, charging rate, started, duration | Your session on this charger; unavailable otherwise |
| Stop charge | Stops your session if it is on this charger; greyed out otherwise |
| Notify me when available | Mer's own notify-me subscription; see [below](#the-notify-me-switch) |

Each socket (often "Left" and "Right") adds:

| Entity | Meaning |
| --- | --- |
| *Socket* status | The socket's status, whoever is using it. Attributes: `charger`, `socket`, `station_id`, `socket_id`, `start_button`, `my_session`, `max_power_kw`, `connector`; `held_back` (free, but not offered since your last session ended: free since before it ended, or the socket you left until someone else has used it) and `own_start` (a start of yours there running, or in the last 10 minutes and not rejected); `driver_id` and `driver` (who is charging there; see [Who is charging](#who-is-charging)) |
| *Socket* price | Your tariff's price per kWh; billing plan, fixed price, per-minute rate and transaction fee as attributes |
| *Socket* start charge | Starts a charge; greyed out unless the socket is free (or plugged in and waiting) and the portal allows you a start on it |

### Account device

| Entity | Meaning |
| --- | --- |
| Available sockets | Free sockets on your chargers. Attributes: `available_sockets` (each with `charger`, `socket`, `station_id`, `socket_id`, `start_button`, in charger order), `total_sockets`, `chargers` |
| Sockets in use | Sockets on your chargers in any in-use state |
| Charging | On while you have an active session anywhere. Attributes `charger`, `socket`, `station_id` and `socket_id` say where it runs, or where your last session ran once it has ended, with `ended_at` |
| Active session | Where it is running, as *charger socket*, with ids as attributes |
| Active session started, energy, cost, duration | As named; unavailable while not charging |
| Active session charging rate | The portal's estimated rate in kW at the charger, refreshed with each meter reading (the car sees roughly 10% less) |
| Active session price | Price per kWh on the socket in use, with the tariff summary and plan as attributes |
| Stop charge | Stops the active session wherever it is; greyed out while not charging |
| Last session energy, cost, started | Your last completed session |
| Wallet balance | Your Mer wallet |

Diagnostic entities on the account device:

| Entity | Meaning |
| --- | --- |
| Live status | On while the portal's push channel is connected; `connected_since` attribute |
| Last poll | Last successful poll; the attributes give the poll interval, whether the last poll succeeded, and its error |
| Portal requests remaining | The portal's rate-limit headroom after the last request. Disabled by default: the portal stopped reporting it on 6 October 2026, so it shows unknown; it fills in again if that changes |
| Last command | Outcome of the last start or stop, with charger, socket (names and ids), method, times and any error |
| Refresh now | Polls the portal immediately |

Session durations are in hours. Nothing pushes them, so they change on each poll; for a
live readout use the *started* timestamp, which dashboards show as "2 hours ago" and keep
ticking.

## Starting and stopping

When you press a start button, the integration asks the portal what your account may do
on that socket, as the Mer web app does. It sends the normal start (approved against your
charging card) or, if only that is allowed, "Charge now". If neither is allowed it fails
at once with the portal's reason. The button is greyed out when the socket's status
rules out a start, or when the portal refuses you a start there for another reason, such
as your card. That check is re-read a few seconds after any socket on the charger changes,
and on **Refresh now**. The "Charge now" path is untested live: the Mer app's virtual card
is refused for it.

A press stays open until the charger shows the outcome: the button spins, then shows a
tick or a red cross with the reason. The outcomes are:

| Outcome | Means |
| --- | --- |
| **Charging** | The charge has started |
| **Ready, plug in** | The socket was free and the charger is waiting for the cable |
| **Stopped** | The charge has ended |
| **Rejected** | The portal refused the command |
| **Not confirmed** | Nothing visible happened within 60 s, though the portal accepted the command |

The portal does not say how long a free socket waits for the cable, so press start at the
charger, or plug in first. Each outcome goes to **Last command** and is fired as a
`mer_command_result` event (`command`, `result`, `station_name`, `socket_name`,
`message`):

In an automation, the **Start charge** and **Stop charge** actions (`mer.start_charge`,
`mer.stop_charge`) do what pressing a button does and respond with its outcome, with the
same fields as Last command. A rejection or timeout comes back as the `result` rather than
an error. Pass the socket's start button, or the account's or a charger's stop button. A
button that would be greyed out fails at once, sending nothing.

```yaml
actions:
  - action: mer.start_charge
    data:
      entity_id: button.charger_a_left_start_charge
    response_variable: outcome
  - action: notify.mobile_app_your_phone
    data:
      message: "{{ outcome.socket_name }}: {{ outcome.result }} {{ outcome.message or '' }}"
```

Or react to every outcome, however the command was sent:

```yaml
triggers:
  - trigger: event
    event_type: mer_command_result
actions:
  - action: notify.mobile_app_your_phone
    data:
      message: >-
        {{ trigger.event.data.command | capitalize }} on
        {{ trigger.event.data.station_name }} {{ trigger.event.data.socket_name }}:
        {{ trigger.event.data.result }}
```

## Blueprint

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdanielmsorensen%2Fha-mer%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fmer%2Foffer_free_charger.yaml)

**Mer: Free charger notification.** You choose:

- a person or device tracker, such as a car's;
- a zone;
- the sockets to watch, in order of preference, by picking their *socket* status sensors;
- your phone.

When you arrive, and whenever a socket frees up that becomes your best option while you
are there and not charging, it sends **Mer charger free** with the charger's name and a
button such as **Start Right**. A less preferred socket freeing up doesn't alert you again
for an offer already showing.

- Arriving with everything taken sends **No Mer charger free**.
- Once you have stopped charging, only sockets that free up afterwards are offered, and
  the socket you left only after someone else has used it. Stop to go home and you aren't
  offered the ones already free; stop early to let someone else charge and you can still
  top up when one frees up, yours included.
- If someone else takes the socket on offer, the notification quietly changes to your
  next free socket, or to **No Mer charger free**.
- Tapping Start says **Starting…**, starts that socket with **Start charge**, and waits
  for the charger. Once it is charging the notification is dismissed; otherwise it is
  replaced with **Plug in**, **Start sent** (Mer accepted it but the charger hasn't
  confirmed it yet) or **Couldn't start** with the reason. If the socket has been taken it
  says **Too late**. Further taps while your start is running or just made are ignored.
- The notification stays when tapped, and clears once you are charging or leave the
  zone. Crossing the zone's edge within 2 minutes of the last crossing isn't an arrival
  or a leave: phone locations often bounce across it as you drive in or off.
- Restarts, reloads and portal outages don't count: entities coming back from unavailable
  aren't a charge starting, a socket freed or one taken.
- **Preview:** choose **Run actions** from the automation's ⋮ menu. It sends what
  arriving would send right now, skipping the zone and charging checks. If nothing is
  free it sends **No Mer charger free** even when that option is off. Its Start button
  is real.

Notifications are sent at high priority, as time-sensitive on an iPhone, and on their
own **Mer charger** channel on Android. Updates to a notification already showing don't
sound again.

The optional settings are in collapsible sections:

| Section | Settings |
| --- | --- |
| **Only offer when** | Your own conditions, for example the car's charge level being below its target, which a preview skips; and **Notify even while the account is charging**, for a second car, a friend or a shared account. With it on, offers ignore the account's charging and the after-stop rules, and a charge starting moves the notification on to the next free socket instead of clearing it |
| **"Charger free" notification** | Its title and message, which can use `{{ charger }}` and `{{ socket }}` |
| **"Nothing free" notification** | Whether to send it on arrival, and its title and message |
| **Both notifications** | A page to open when tapped, such as `/dashboard-ev/0`; and **Extra notification data**, merged into every notification, for any other [Companion app option](https://companion.home-assistant.io/docs/notifications/notifications-basic/) such as `notification_icon: mdi:ev-station` |
| **When charging starts** | Your own actions, run when your charge starts on one of the chosen sockets, however you started it |
| **Advanced** | How long a socket must stay free before it is offered (30 s), and the Charging sensor |

Re-import the blueprint from its ⋮ menu to update it. Existing automations keep their
settings.

### In the car

**Android Auto** shows the notifications, Start button included, on the car's screen.
On the phone:

1. Use the Home Assistant Companion app.
2. In Android Auto's settings, keep Home Assistant enabled in the launcher. If it is
   hidden there, the notifications reach the phone but not the car.
3. If the notification doesn't pop up over the map, open the Home Assistant app's
   notification settings on the phone and set its **Mer charger** channel to pop up on
   screen. The channel appears after the first notification.

**CarPlay** can't show the notification usefully. The iPhone app only puts *critical*
notifications on the CarPlay screen, and those can't have buttons. Instead, add your
sockets' start buttons to CarPlay under **Companion App Settings → CarPlay → Quick
Access**. A button only acts while the portal allows a start. Android Auto can do the same
from **Settings → Companion app → Android Auto favorites**, when parked.

### Your own automations

The socket status attributes and the account's `available_sockets` list are enough to
work without naming chargers. For example, to start the first free socket and get the
outcome:

```yaml
actions:
  - action: mer.start_charge
    data:
      entity_id: >-
        {{ (state_attr('sensor.mer_account_available_sockets',
        'available_sockets') | first).start_button }}
    response_variable: outcome
```

To trigger on "anything free", use a numeric state trigger on that sensor, `above: 0`.

## Sessions

The portal reports one active session per account, wherever it is. On a charger you have
not added, such as a public one, the account's session sensors, price and **Stop charge**
all still work. If you run two charges at once, the integration follows the most recently
started one; the other socket still shows **Charging**, but not as yours.

## Who is charging

The portal gives each socket in use the charging account's customer id: a number, the
same every time that account charges, with no name, card or car. A socket status
sensor shows it as `driver_id` (yours too, when it's your session), and empty while
the socket is free or the id isn't known yet. `none` means the charger's details were
read and Mer has no account for the session: most likely it was started with another
provider's card.

To put names to them, **Configure → Known drivers**, one per line:

```text
123456: Sam
234567: Alex
```

The sensor's `driver` attribute then shows the name, as soon as you save: changing only
the names doesn't reload the integration. To learn an id, look at
`driver_id` (or its history) while someone you know is charging.

- **When it shows:** often in the push as the session starts; otherwise from the
  charger's details, read once per session at the next poll (up to 5 minutes).
- **When it clears:** when the socket is free. A fault or out of service mid-session
  keeps it.
- **Privacy:** these are other Mer customers' account ids. They stay in your Home
  Assistant; diagnostics redact them and your names for them.

## Live status and polling

The integration keeps open the websocket the Mer web app uses. While it is connected,
**Live status** is on and polling drops to every 5 minutes.

- **If it drops:** one poll runs straight away, polling returns to the configured
  interval, and it reconnects with growing delays of up to 5 minutes.
- **If it goes quiet:** a channel silent for 3 minutes is treated as dropped and reopened
  after a fresh login.

Pushes do not count against the portal's rate limit.

| Data | Pushed | Polled |
| --- | --- | --- |
| Charger and socket status | As it changes | Every poll |
| Your session's energy, cost, charging rate | About every 45 s | Every poll |
| Session start and end | End: as the socket stops charging (a fault or out of service doesn't count; the next poll decides), and for 2 minutes a poll that still reports the session doesn't bring it back. Start: a socket on your chargers starting to charge, or the session's first estimate, triggers a poll; after your own start the portal is asked again at 10, 20, 30, 60 and 120 s until it reports the session | Every poll |
| Session started time and duration | No | Every poll |
| Wallet, last session | No | Every 15 minutes |
| Socket names, tariffs, model, notify-me state | No | Hourly, one charger per poll |
| Who is charging (`driver_id`) | Sometimes, as a session starts | Once per session if not pushed, and hourly |
| Which start a socket allows | No | A few seconds after a socket on the charger changes, and on **Refresh now** |

Extra polls run after a start or stop resolves, when the channel drops, on **Refresh
now** and on reload. While a command waits for its outcome it also polls every 5 seconds
if nothing is pushed.

**Rate limits.** Until 6 October 2026 every portal response carried
`X-Rate-Limit-Remaining`, about 9 at rest; since about 06:00 UK time that day it has not
been sent at all. A poll makes two calls while idle and four during a session, and setup
and reload fetch every charger's details at once. In the 9.4 days of history checked on
19 October, about 3,000 polls and the extra calls around starts met no rate-limit refusal.
If the header comes back, the integration uses it again: when the headroom is nearly used
up, the next poll is skipped and the entities keep their last values.

**Load.** Measured on 2026-10-06, the push channel delivered about 120 messages a minute,
almost all for chargers elsewhere on the network. Handling them used 0.07% of one CPU
core, and Home Assistant only writes state when one of your chargers or your session
changes. The data is about 6 MiB an hour (roughly 140 MiB a day) before compression:
nothing on home broadband, but worth knowing on a metered connection.

## The notify-me switch

The switch mirrors the Mer app's "notify me when this charger frees up" subscription.
Mer's own notification did not reliably arrive during development, so use the blueprint
for alerts you can depend on.

## Development

Home Assistant cannot be imported on native Windows Python, so the tooling runs in WSL.
Run `scripts/bootstrap-dev` once, and again whenever `requirements_test.txt` changes. It
creates `~/.venvs/ha-mer`. The scripts call `wsl.exe` themselves, so you can run them
from Windows:

| Script | Does |
| --- | --- |
| `scripts/test` | `pytest`, passing your arguments through |
| `scripts/lint` | `ruff check` and `ruff format --check` |
| `scripts/format` | `ruff format` |
| `scripts/dev-hass` | A throwaway Home Assistant instance at <http://localhost:8123>, config in `~/ha-mer-dev`; `--reset` wipes it |
| `scripts/release <version> "<notes>"` | Sets the manifest version, commits, tags `v<version>`, pushes, and publishes the GitHub release. Runs in the Windows shell, so needs Python and the GitHub CLI there. CI fails a tag that does not match the manifest |

On Linux or macOS, `pip install -r requirements_test.txt` into a virtualenv and run
`pytest` and `ruff` directly.

**WSL needs a compiler.** Home Assistant's voice packages must be built from source.
Without a compiler, the dev UI fails with `No module named 'pymicro_vad'`.
`scripts/bootstrap-dev` warns when the compiler is missing. Install it once; it asks for
your WSL password:

```bash
wsl -d Ubuntu -- sudo apt update
```

```bash
wsl -d Ubuntu -- sudo apt install -y build-essential python3-dev
```

**VS Code.** The configurations in `.vscode/`:

- **F5** on "Dev Home Assistant (start, open, debug)" starts the dev instance, attaches
  the debugger on port 5678 and opens the UI. **Disconnect** (Shift+F5) stops the
  instance.
- **Ctrl+Shift+B** starts the instance without the debugger.
- "Attach only" attaches to an instance that is already running. With nothing running it
  fails with `ECONNREFUSED`.
- If your WSL user or config directory differs from the defaults, adjust `remoteRoot` in
  `launch.json`.

Only one instance runs at a time. A second one reports "Another Home Assistant instance
is already running".

**Brand images** live in `custom_components/mer/brand/`, where Home Assistant serves them
directly. `scripts/generate_brand_icon.py` rebuilds them from the logo on Mer's website.

**Updates.** The Marketplace (or HACS) offers each new GitHub release as an update.
Releases need the manifest `version` to match the tag; CI checks it. Blueprints aren't
in the Marketplace: users re-import them from the README link, so never rename an input
and give new inputs a default.
