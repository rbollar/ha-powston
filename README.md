# Powston for Home Assistant

<!-- ha-marketplace:exclude-start -->
[![Validate](https://github.com/rbollar/ha-powston/actions/workflows/validate.yml/badge.svg)](https://github.com/rbollar/ha-powston/actions/workflows/validate.yml)
<!-- ha-marketplace:exclude-end -->

A Home Assistant integration for [Powston](https://powston.com.au) battery intelligence.

**MQTT first, REST fallback.** Live inverter data comes from Powston's MQTT broker using
the credentials Powston already issued to your site. The integration keeps its own
connection to `mqtt.powston.com`, so it works even if Home Assistant's single MQTT
integration is busy with your local broker. The Powston REST API fills in decision
context, prices, statistics and control, and it takes over live data automatically
if MQTT goes quiet.

## What you get

Per inverter:

- Battery state of charge, battery energy and capacity, battery / grid / house / solar power
- Action, reason, last action, decision reason, status line, suggested action
- Buy and sell price, spot price (with the 24-hour forecast as attributes), tariffs
- Daily and lifetime energy counters where your inverter reports them (Energy dashboard ready)
- Telemetry stale, telemetry stale hold (Powston is holding `auto` ahead of your script), price stale, schedule
  stale, Powston managed, daytime, peak period
- **Manual action** select (auto / charge / discharge / import / export / stopped)
- One **switch per decision script** to enable or pause it

Per site:

- Site buy / sell / spot price with hourly forecasts
- Cheapest 1 to 5 hour prices published by Powston (for pool pumps, hot water and the like)
- AEMO spot price for your state
- Yesterday's import, export and consumption, fleet rank
- MQTT connected diagnostic

Services:

| Service | What it does |
|---|---|
| `powston.set_manual_action` | Override the decision script for a period, with optional SoC and price bounds and Powston's export limit flag |
| `powston.update_tuning` | Change tuning parameters (reserve, overnight SoC, export price guide, EV charging and more), with Powston's safety limits. See [Tuning](#tuning) |
| `powston.schedule_change` | Schedule a hold or tuning change. Tuning changes get the same safety checks |
| `powston.cancel_scheduled_change` | Cancel a scheduled hold or tuning change. Canceling an active hold ends it now |

The site device also has read-only **Tuning** sensors (diagnostic) and a **Scheduled
changes** sensor that lists what's queued, with each change's ID in its attributes.

A repair issue is raised if Powston reports the subscription as inactive.

<!-- ha-marketplace:exclude-start -->
## Installation

> **HACS is now the Marketplace.** Starting with Home Assistant 2026.11, the
> community store is built into Home Assistant and is called the **Marketplace**.
> HACS can't be installed on 2026.11 or later. If you're on 2026.10 or earlier, use
> the HACS steps below.

### Home Assistant Marketplace (2026.11 and later)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=rbollar&repository=ha-powston&category=integration)

1. Click the button above. It opens this repository in your Home Assistant's Marketplace.
2. Install the integration from the page that opens
3. Restart Home Assistant
4. Continue with [Setup](#setup) below

Once Powston is accepted into the Marketplace catalog, you can also search the
Marketplace for **Powston** instead of using the button.

### HACS (Home Assistant 2026.10 and earlier)

[![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=rbollar&repository=ha-powston&category=integration)

1. Open **HACS** in Home Assistant, then use the ⋮ menu (top right) → **Custom repositories**
2. Repository: `https://github.com/rbollar/ha-powston`, Type: **Integration**, then **Add**
3. Search HACS for **Powston** and click **Download**
4. Restart Home Assistant
5. Continue with [Setup](#setup) below

When you upgrade to 2026.11, Home Assistant moves anything you installed with HACS
into the Marketplace. It stays installed and keeps getting updates.

### Manual

Copy `custom_components/powston` into your Home Assistant `custom_components`
directory and restart.
<!-- ha-marketplace:exclude-end -->

## Setup

Settings → Devices & services → **Add integration** → **Powston**.

You only need your **Powston API key**: sign in at <https://app.powston.com>, open
your profile and copy the API key. The
integration validates it, lists your sites, and reads the site's MQTT username and
password from your account. If your account has more than one site, pick one; add
the integration again for another site.

Treat the API key like a password. On Powston's REST API it has full authority over
your account, not just read access, so don't share it or paste it anywhere public.
Home Assistant stores it in its own configuration.

### Options

| Option | Default | Notes |
|---|---|---|
| Use Powston MQTT | on | Turn off to run REST-only. Live data then refreshes every minute or so from REST, and the AEMO spot price and cheapest-hour price sensors stay empty, because only MQTT carries them |
| MQTT host / port / TLS | `mqtt.powston.com` / `8883` / on | Port 1883 without TLS also works |
| MQTT topic prefix | your MQTT username | Change only if Powston told you to |
| REST refresh interval | 300 s | Decision context, prices, scripts |
| Manual action duration | 60 min | Used by the manual action select |

## Coexisting with Powston's MQTT discovery

Powston can also publish Home Assistant MQTT-discovery entities under
`<username>/homeassistant/...` if you point the core MQTT integration at Powston's
broker (or bridge it). This integration uses different unique IDs, so both can run
side by side while you migrate dashboards. Once you are happy, remove Home
Assistant's MQTT connection to Powston's broker (or the bridge), and the discovery
entities go with it.

Leave Powston's discovery publishing on. This integration reads the **Cheapest 1 to 5
hour price** sensors from those same discovery topics, and Powston's REST API doesn't
provide them. Powston is making site MQTT logins read-only, so you won't be able to
clear the retained discovery topics yourself, and you don't need to.

## Tuning

> **Untested.** Tuning writes have never been run against a site whose enabled script
> is PowstonAutoTuned, so it isn't known whether Powston keeps the settings you leave
> out of a change. The safety checks and refusals below are tested; the write itself
> isn't. Use `preview: true` first, and check the result on <https://app.powston.com>.

`powston.update_tuning` changes the same tuning parameters as the Learning card on
the Powston website, <https://app.powston.com>. Your API key can change anything, so
the integration applies the safety rules Powston gives AI agents before it writes:

- A state-of-charge setting moves **at most 5 points per change**. For a bigger move,
  step it over a few days and watch how the battery behaves in between.
- If the PowstonAutoTuned script doesn't set a setting itself, Powston reports only a
  default, so a safe step can't be checked and the change is refused. Set it on
  <https://app.powston.com> first.
- Lowering the **export price guide** needs `acknowledge_below_advised_guide: true`.
- Lowering the **EV export limit** follows the 5-point rule; raising it doesn't.
- Values are checked against the settings Powston reports at the moment you call, and
  only the settings that change are sent.
- If Powston answers that it wrote nothing, the action fails with Powston's message.

Set `preview: true` to see what would change without writing anything:

```yaml
action: powston.update_tuning
target:
  device_id: <your Powston site device>
data:
  battery_soc_needed: 85
  reason: Holding more overnight during the heatwave
  preview: true
response_variable: tuning
```

Powston applies tuning parameters only through its **PowstonAutoTuned** decision
script. If a different script is the enabled one on your inverter (for example your
own custom code), tuning would have no effect and Powston reports only defaults. On
those sites the integration refuses tuning changes, including scheduled ones, and
doesn't show tuning sensors: they're created disabled, with no value. If you later
switch to PowstonAutoTuned, reload the integration and enable them. A preview still
answers, with `in_effect: false` and a warning that names the enabled script. Powston
also refuses these writes itself ("No enabled tunable user code for this site").

Tuning changes are suggestions that guide Powston's next training run, so the
auto-tuner may adjust them later.

## Sign conventions

Powston reports `battery_power` positive when discharging and `grid_power` positive
when exporting. Sensors pass those values through unchanged.

## Feeding data back to Powston

Earlier versions had a `powston.publish_mqtt_data` action that published Home
Assistant data to your site's `mqtt_data` topics. Powston is making site MQTT logins
read-only, so the action was removed in 0.4.0. The integration now only reads from
MQTT. If Powston adds a supported way to send data in, the action will come back.

## Connecting an AI agent to Powston

Independently of Home Assistant, Powston publishes an MCP server for AI agents
(Claude, ChatGPT, Codex, Cursor and others). If you use an agent, give it the
official setup prompt and ask it to connect to your account:

```
See https://app.powston.com/api/agent-setup/prompt.md and connect to my Powston account.
```

The agent then registers `https://app.powston.com/api/mcp` for you and signs in with
OAuth (read-only by default). Sign in to <https://app.powston.com> in your browser
first. That gives the agent live SoC, prices, upcoming actions and a decision-script
simulator; it is a companion to this integration, not a replacement for it.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install pytest-homeassistant-custom-component ruff
ruff check . && ruff format --check .
```

The Powston API is self-documenting at <https://app.powston.com/api/docs>.

## License

MIT
