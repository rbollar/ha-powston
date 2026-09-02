# Powston for Home Assistant

[![Validate](https://github.com/rbollar/ha-powston/actions/workflows/validate.yml/badge.svg)](https://github.com/rbollar/ha-powston/actions/workflows/validate.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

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
- Telemetry stale, price stale, schedule stale, Powston managed, daytime, peak period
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
| `powston.set_manual_action` | Override the decision script for a period, with optional SoC and price bounds |
| `powston.publish_mqtt_data` | Publish JSON to `<prefix>/mqtt_data/<key>` so your script can read it from `mqtt_data` |
| `powston.schedule_change` | Schedule a hold or tuning change |

A repair issue is raised if Powston reports the subscription as inactive.

## Installation

### HACS (recommended)

1. HACS → Integrations → ⋮ → **Custom repositories**
2. Add `https://github.com/rbollar/ha-powston` with category **Integration**
3. Download **Powston**, then restart Home Assistant

### Manual

Copy `custom_components/powston` into your Home Assistant `custom_components`
directory and restart.

## Setup

Settings → Devices & services → **Add integration** → **Powston**.

You only need your **Powston API key** (Powston app → profile → API key). The
integration validates it, lists your sites, and reads the site's MQTT username and
password from your account. If your account has more than one site, pick one; add
the integration again for another site.

### Options

| Option | Default | Notes |
|---|---|---|
| Use Powston MQTT | on | Turn off to run REST-only |
| MQTT host / port / TLS | `mqtt.powston.com` / `8883` / on | Port 1883 without TLS also works |
| MQTT topic prefix | your MQTT username | Change only if Powston told you to |
| REST refresh interval | 300 s | Decision context, prices, scripts |
| Manual action duration | 60 min | Used by the manual action select |

## Coexisting with Powston's MQTT discovery

Powston can also publish Home Assistant MQTT-discovery entities under
`<username>/homeassistant/...` if you point the core MQTT integration at Powston's
broker (or bridge it). This integration uses different unique IDs, so both can run
side by side while you migrate dashboards. Once you are happy, you can turn the
discovery entities off in Powston or clear the retained discovery topics.

## Sign conventions

Powston reports `battery_power` positive when discharging and `grid_power` positive
when exporting. Sensors pass those values through unchanged.

## Feeding data back to Powston

Your decision script can read anything you publish under `<prefix>/mqtt_data/`:

```yaml
action: powston.publish_mqtt_data
target:
  device_id: <your Powston site device>
data:
  key: solar_estimate
  payload:
    solar_estimate_remaining: "{{ states('sensor.solcast_remaining_today') | float }}"
    combined_pv_battery_state_of_charge: "{{ states('sensor.battery_soc') | float }}"
```

In the script: `mqtt_data.get("solar_estimate", {}).get("solar_estimate_remaining")`.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install homeassistant pytest-homeassistant-custom-component ruff
ruff check . && ruff format --check .
```

The Powston API is self-documenting at <https://app.powston.com/api/docs>.

## License

MIT
