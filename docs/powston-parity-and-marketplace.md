# Powston feature parity and Home Assistant Marketplace listing

Status (2026-12-07): **Marketplace prep merged to `main` and released as
[`0.2.0`](https://github.com/rbollar/ha-powston/releases/tag/0.2.0)** (commit
`a4c7270`, CI run 47744747796 all green). Catalog PR to `hacs/default` not opened
yet. Parity work: **tuning writes, scheduled-change cancel and `exportLimit` built on
branch `tuning-writes`** (2026-12-08), tested against mocks; no live write yet.

**Catalog PR opened 2026-12-07: <https://github.com/hacs/default/pull/15839>**
(user: "Yes"). All 14 catalog checks pass; it's waiting for HACS team review, which
takes months. Don't request reviews: the template says that gets the PR closed.

Two goals, set by the user on 2026-12-07:

1. "make sure we're current with all of Powston's latest features, including their
   api and mcp read and write"
2. "look at making it available via the HA Marketplace"

## Baseline

- Released: `v0.1.0` (GitHub release, 2026-09-02). `manifest.json` `version` is
  `0.1.0`. `main` is three commits ahead of the tag (brand logo, site-device
  ordering fix, README).
- REST client: `custom_components/powston/api.py`. Live data: `mqtt.py`
  (aiomqtt to `mqtt.powston.com:8883`).
- CI: `.github/workflows/validate.yml` (hassfest, HACS action, pytest, ruff). GitHub
  had disabled it for inactivity after the 2026-11-02 run. The user said "re-enable
  and run the validate workflow on GitHub", so on 2026-12-07 it was re-enabled and
  run on `main`: all four jobs passed (run 47743660112). That run's pytest job
  installed **HA 2026.2.3**, because Python 3.13 can't install newer HA. The branch
  moves the test job to Python 3.14.

## Part 1: Powston API and MCP

### Sources (fetched 2026-12-07)

- OpenAPI: `https://app.powston.com/api/openapi.json` (public, no credential).
  The spec describes itself as "currently undocumented officially".
- Agent setup and MCP tool list: `https://app.powston.com/api/agent-setup/prompt.md`
- MCP endpoint: `https://app.powston.com/api/mcp`. Versioned aliases `/api/mcp/1`,
  `/api/mcp/2`, … serve the same server.

### Credentials: what can reach what

| Credential | MCP | REST |
|---|---|---|
| OAuth connector token | Scope-checked: `read:site` by default, plus `write:tuning` / `write:holds` if the user opts in | **No.** "confined to the scope-checked MCP and Google Home interfaces" |
| Profile API key (what this integration uses) | Read-only | **Full account authority** |

So the integration must keep using REST with the Profile key. It cannot use MCP
OAuth. The README should warn that the key it asks for has full account authority.
Today it only says where to find the key.

### Endpoints this integration uses: all still present

`user`, `sites`, `site/{id}`, `inverters/{site_id}`, `runtime_params/{inv}`,
`inverter_params/{inv}`, `inverter_action/{inv}`, `my_price/{site}`,
`site_statistics/{site}`, `manual_actions/{inv}`, `set_manual_action/{inv}`,
`user_codes/{inv}`, `enable_code/{id}`, `disable_code/{id}`,
`scheduled_changes/{site}` (GET and POST).

Request bodies checked against the spec:

- `set_manual_action` (`NewManualAction`) has a new boolean **`exportLimit`**.
  The client doesn't send it.
- `scheduled_changes` POST (`ScheduleRequest`): `kind`, `inverter_id`, `mode`,
  `start`, `end`, `effective_at`, `params`, `acknowledge_below_advised_guide`,
  `reason`, `notes`. The service already exposes `acknowledge_below_advised_guide`.
- `disable_code`: the spec shows no request-body schema, but the description
  documents the optional JSON body `{resume_at, reason, note}`. That matches what
  the client sends, so this is not a bug.

**Unverified:** response-field drift for these endpoints, and MQTT topic and
payload drift. MQTT has no published spec.

### MCP tool → REST → integration coverage

| MCP tool | REST equivalent | In the integration? |
|---|---|---|
| `get_site_snapshot`, `get_battery_soc` | `runtime_params`, `site_data/{site}`, MQTT | Yes |
| `get_current_price` | `my_price`, `aemo/{state}`, `current_price/{state}` | Yes |
| `get_today_summary` | `site_statistics` (yesterday only) | Partly: no "today so far" |
| `get_upcoming_actions` | `inverter_actions_summary/{inv}`? (needs checking) | No |
| `get_inverter_status`, `get_inverter_connection` | `inverter/{inv}`, `diagnose/runtime/{inv}` | Partly: no connection verdict |
| `get_command_history` | `inverter_actions/{inv}` | No |
| `get_tuning_parameters` / **`update_tuning_parameters`** | `GET/POST training_parameters/{site}` | **No** |
| `list_scheduled_changes` | `GET scheduled_changes/{site}` | Client only, no entity |
| **`schedule_tuning_change`**, **`schedule_battery_hold`** | `POST scheduled_changes/{site}` | Yes (`powston.schedule_change`) |
| **`cancel_scheduled_change`** | `DELETE scheduled_changes/{site}/{change_id}` | **No** |
| `get_p2p_starter_plan` | `p2p_guide/{site}`; settings via `GET/POST p2p_settings/{site}` | No |
| `get_occupancy_signal` | `site/{site}/occupancy_signal` | No |
| `get_roi` | `market_roi/{inv}` | No |
| `get_bill_to_date`, `get_bill_day_detail`, `get_meter_match` | Unclear: `meter_records`, `day_rates`, `meter_inverter_data` may cover them | No |
| `get_ev_charger`, `search_ev_models` | No public REST path found (`/api/ev_models` is referenced by MCP but not in the spec) | No |
| `get_decision_code`, `simulate_decision_code`, `get_code_edit_history` | `current_user_code`, `sim_code`, `test_code` | Script on/off switches only |
| `report_problem`, `get_support_history`, `get_release_notes`, `get_controller_help` | None useful to HA | Out of scope |

Bold = write tools. MCP gates them behind the opt-in scopes. Its tuning writes
are a two-step preview and confirm, and its safety rules cap SOC moves at 5
points per step and refuse lowering `DEFAULT_EXPORT` below the advised band
without `acknowledge_below_advised_guide`. Over REST with a Profile key, the
integration would have to enforce any such guardrails itself.

`POST training_parameters` keys: `min_soc`, `max_soc`, `c_rating`,
`BATTERY_SOC_NEEDED`, `BATTERY_SOC_AC`, `ALWAYS_IMPORT_SOC`, `GOOD_SUN_HOUR`,
`DEFAULT_EXPORT`, `MIN_EXPORT_MARGIN`, `IMPORT_FACTOR`, `GRID_MEASURE`, the
`EV_*` keys (charge kWh, day and night windows, max price, export limit), the
`P2P_*` keys, and the `OVERNIGHT_LOAD_*` model keys, plus `reason` and
`regex_pattern`. MCP also accepts EV km-budget keys (`EV_OVERNIGHT_KM`,
`EV_DAYTIME_KM`, `EV_MODEL_ID`, `EV_KWH_PER_100KM`), but those are stored on the
EV charger and are not in the REST schema.

### Other changes worth knowing

- `POST /api/site/rename` can **rotate a site's MQTT password** (admin-only). The
  integration stores the MQTT password in the config entry at setup and never
  refreshes it. After a rotation, MQTT auth fails and the integration falls back
  to REST. Re-reading `site/{id}` when MQTT auth fails would fix this.
- `GET /api/fleet/latest_action` gives the freshest action across all of the
  user's sites.

## Part 2: Home Assistant Marketplace

### What it is (sources fetched 2026-12-07)

- HA 2026.11 built the Marketplace into Home Assistant. It replaces HACS, and HACS
  can't be installed on 2026.11+. Downloads made with HACS stay installed and keep
  getting updates.
- Since 2026-12-01, Core accepts no new integrations. New integrations go to the
  Marketplace.
- **The catalog is still `hacs/default`.** You get in by adding
  `rbollar/ha-powston` alphabetically to the `integration` file in a pull request
  from a personal account. Only the repository owner or a major contributor may
  open it. The PR template needs a link to the latest release, a passing HACS action
  run without `ignore`, and a passing hassfest run.
- Review "still take[s] months".
- Docs: <https://contributors.home-assistant.io/blog/2026/12/01/new-integrations-go-to-the-marketplace/>,
  <https://contributors.home-assistant.io/marketplace/guides/catalog/>,
  <https://contributors.home-assistant.io/marketplace/reference/validation/>,
  <https://contributors.home-assistant.io/marketplace/guides/releases/>,
  <https://hacs.xyz/docs/marketplace/>, <https://hacs.xyz/docs/publish/include>

### Readiness check

| Requirement | State |
|---|---|
| Public GitHub repo, MIT license, issues on, description, topics | ✅ |
| `hacs.json` with `name` | ✅ (`homeassistant: 2025.6.0`) |
| manifest `domain`, `name`, `version`, `documentation`, `issue_tracker`, `codeowners` | ✅ |
| `custom_components/powston/brand/icon.png` | ✅ (plus `icon@2x.png` and `logo.png`) |
| `translations/en.json` | ✅ |
| Full GitHub release whose tag matches the manifest version | ⚠️ `v0.1.0` exists, but `main` has moved. Cut a new release. Whether a `v` prefix counts as "matching" isn't documented; HACS has always accepted it. |
| Passing hassfest and HACS runs | ⚠️ The workflow is disabled for inactivity. Re-enable it and run it. |
| Optional manifest `connectivity` (e.g. `["cloud"]`) and `categories` (1–3) | ❌ Missing. An unknown value fails the HACS action, so check the reference pages for allowed values first. |
| README | ⚠️ It still says "HACS" and links `hacs_repository`. The Marketplace My link is `marketplace_repository`. |
| CI test target | ⚠️ Python 3.13 with an unpinned `homeassistant`. HA 2026.11 may need 3.14, so check which version pip resolves. |

## Marketplace prep done (branch, 2026-12-07)

The user asked to "start the Marketplace prep on this branch".

- `manifest.json`: `"categories": ["energy.solar_batteries", "energy.energy_prices"]`,
  `"connectivity": ["cloud", "mqtt"]`, `version` `0.2.0`. Keys ordered domain, name,
  then alphabetical. `iot_class` stays `cloud_push`, because MQTT is the main data
  path.
  - Allowed connectivity values: bluetooth, cloud, dali, dect, enocean, esphome,
    homekit, host, infrared, insteon, knx, lorawan, matter, modbus, mqtt, network,
    onewire, rf, serial, x10, zigbee, zwave. `mqtt` is "Devices and services that
    talk through an MQTT broker".
  - Energy categories: `energy.backup_power`, `energy.energy_prices`,
    `energy.ev_charging`, `energy.meters_monitoring`, `energy.solar_batteries`.
    Don't list a category next to one of its own subcategories.
- README: a "HACS is now the Marketplace" note at the top of Installation (user: "note in our readme that it's called Marketplace not HACS now"), Marketplace My link badge
  (`https://my.home-assistant.io/redirect/marketplace_repository/?owner=rbollar&repository=ha-powston&category=integration`),
  HACS steps kept for 2026.10 and earlier, and an API key warning. The CI badge and
  the install section are wrapped in `<!-- ha-marketplace:exclude-start -->` …
  `<!-- ha-marketplace:exclude-end -->`, which the Marketplace honors from HA 2026.12.
- Release tag: the releases guide says "use the same version in `manifest.json` as
  in the tag" and never mentions a `v` prefix. Tag the next release **`0.2.0`**,
  without the `v`, to match exactly.
- Sources: <https://contributors.home-assistant.io/blog/2026/12/03/marketplace-connectivity/>,
  <https://contributors.home-assistant.io/blog/2026/11/25/leave-readme-sections-out-of-the-marketplace/>,
  <https://contributors.home-assistant.io/core/integrations/connectivity/>,
  <https://contributors.home-assistant.io/core/integrations/categories/>,
  <https://contributors.home-assistant.io/marketplace/reference/repository-structure/>

### CI on the branch (2026-12-07)

- Run 47744094727: hassfest and the HACS action **accepted the new manifest keys**,
  but pytest crashed at startup (`TypeError: required field "lineno" missing from
  alias`). Installing `homeassistant` unpinned next to
  `pytest-homeassistant-custom-component` let pip pick HA 2026.12.0 and fall back to
  test package 0.2.1 with pytest 6.2.2, which can't run on Python 3.14.
- Fix: install only `pytest-homeassistant-custom-component`, which pins its matching
  HA. Run 47744484787: all four jobs green, 6 tests passed, on HA 2026.10.4 with
  pytest 9.0.3 and test package 0.13.375. That's the newest HA the test package
  covered on 2026-12-07.

### Catalog checks are stricter than ours (2026-12-07)

The catalog's Hassfest check failed at first, though ours passed on the same commit.
The catalog clones the repo's **default branch** (`git clone --depth 1`), runs
`ghcr.io/home-assistant/hassfest:latest`, and **fails new additions on brand-image
warnings**, which plain hassfest only prints:

```
[WARNING] [BRAND_IMAGES] brand/logo.png is 512x512, but its shortest side must be between 128 and 256 pixels
```

`logo.png` was a copy of the 512 px icon. Fixed in `6053ff9`: `logo.png` is now the
256 px icon and `logo@2x.png` the 512 px one. An empty commit on the PR branch
re-ran the checks, and they passed. Release `0.2.0` still has the old logo, but the
catalog validates `main`.

## Tuning writes (branch `tuning-writes`, 2026-12-08)

User decisions:
- "Yes." (2026-12-08) to this design: tuning values as read-only sensors; changes only
  through a `powston.update_tuning` service that enforces Powston's rules, with no
  sliders; a cancel service plus a scheduled-changes sensor; `export_limit` on manual
  actions; writes tested on mocks first, and the user asked before any live change.

What was built:
- `tuning.py`: the 20 tunable keys (field → Powston key, range, rule) and the rules:
  - SOC keys (`min_soc`, `max_soc`, `BATTERY_SOC_NEEDED`, `BATTERY_SOC_AC`,
    `ALWAYS_IMPORT_SOC`) move ≤ 5 points per change, and are refused when Powston
    reports no current value.
  - `EV_EXPORT_LIMIT` is limited only when lowered.
  - Any decrease of `DEFAULT_EXPORT` needs `acknowledge_below_advised_guide`. This is
    stricter than MCP, which refuses only below an "advised band" REST doesn't expose.
  - Not offered: P2P keys (their hour encodings differ between MCP, 1–24 exclusive,
    and the training schema, 0–24), `OVERNIGHT_LOAD_*`, `regex_pattern` (it disables
    Powston validation), and legacy EV keys.
  - EV hours use MCP's 0–23 ranges, not the schema's 0–47 legacy encoding.
- `powston.update_tuning`: GETs `training_parameters/{site}` fresh at call time (not
  the coordinator cache), checks, then POSTs **only the changed keys** plus `reason`.
  `preview: true` returns the from→to diff without writing (`SupportsResponse.OPTIONAL`).
- `powston.schedule_change` with `kind: tuning` runs the same checks on keys it knows.
  Unknown keys, such as P2P, pass through to Powston.
- `powston.cancel_scheduled_change` → `DELETE scheduled_changes/{site}/{change_id}`.
- `set_manual_action` `export_limit` → body `exportLimit`, sent only when set (the
  spec types it as a non-nullable boolean).
- Sensors: 9 diagnostic tuning sensors (created disabled when the value is missing at
  setup), and **Scheduled changes** (count; the items as returned in `changes`).
- Hardening after review:
  - The tuning and scheduled-changes **reads are optional**: any Powston error keeps
    the previous value. Without this, a 403, for example from missing control rights,
    would have raised `ConfigEntryAuthFailed` and pushed every existing install into
    reauth.
  - `update_tuning` **rejects unknown fields**, such as a typo or `DEFAULT_EXPORT` in
    Powston's spelling, instead of dropping them.
  - Every targeted site is checked before anything is written.
  - `grid_measure` is refused unless the site has a Deye inverter ("DEYE brand only").
- Tests: `tests/test_tuning.py`, 18 tests. All 24 pass locally on HA 2026.10.4 /
  Python 3.14, **on mocks only**. No REST call to these endpoints has been made.

Evidence, read-only via MCP, the maintainer's site (2026-12-08):
- `get_tuning_parameters`: `min_soc` 5, `BATTERY_SOC_NEEDED` 80, `BATTERY_SOC_AC` 0,
  `ALWAYS_IMPORT_SOC` 20, EV values as defaults. `max_soc`, `c_rating` and
  `DEFAULT_EXPORT` have no current value. All are "effective default/site setting
  (not explicitly in the script)". `tuning_safety.max_soc_step_percentage_points`: 5.
- `get_tuning_history`: every recorded change is "Powston auto-tuner", the last on
  2026-07-21. The auto-tuner moves values freely (`ALWAYS_IMPORT_SOC` 38 → 61), so
  the 5-point rule is Powston's rule for agents, not a server limit.
- `get_code_edit_history`: the site runs **a custom decision script**,
  last edited by the user 2026-10-15. The spec says `POST training_parameters`
  "update[s] the PowstonAutoTuned user code for the site's primary inverter", so on
  this site **tuning writes may have no effect** unless that script reads them.
  The integration now refuses tuning writes there (see the read-only REST results below).
- `list_scheduled_changes`: none queued.

Unknowns that block a live write:
1. **Does a partial POST reset omitted keys?** `TrainingParametersRequest` declares
   defaults (`min_soc` 0, `max_soc` 100, `BATTERY_SOC_NEEDED` 80, `ALWAYS_IMPORT_SOC`
   20, `DEFAULT_EXPORT` 20, `c_rating` 5). If the server fills them in, a one-key POST
   would rewrite the others. The history holds no partial write to check against.
2. **Does REST GET return effective values or schema defaults?** The response schema
   defaults `min_soc` to 0, while MCP reports 5. The 5-point check needs the real
   value. Compare one read-only REST GET with the MCP values above.
3. **Response shape of `GET scheduled_changes`** (unpublished). The client accepts a
   list or `{"scheduled_changes": [...]}`.

Live test plan (each step needs the user's OK):

1. **Read-only REST GETs.** The user runs these with the key in an environment
   variable, so it never enters a transcript:
   ```bash
   export POWSTON_KEY=...   # Powston app → profile → API key
   SITE=...; INVERTER=...   # your site and inverter ids
   for p in training_parameters/$SITE scheduled_changes/$SITE tuning_user_code/$INVERTER user_codes/$INVERTER; do
     echo "== $p"; curl -s -H "Authorization: Bearer $POWSTON_KEY" "https://app.powston.com/api/$p"; echo
   done
   ```
   These settle three things:
   - Whether GET returns effective values or schema defaults. Compare with MCP above:
     `min_soc` 5 vs 0. If it returns schema defaults, the tuning sensors and the step
     check are both wrong.
   - Whether the endpoints answer at all, or return 403.
   - The `scheduled_changes` response shape.

   They also show whether a `PowstonAutoTuned` code exists, and which code is enabled.
2. **The MCP read is not the write target on the test site.** The POST writes to
   `PowstonAutoTuned`, but the site runs a custom script. July's history ended with
   `ALWAYS_IMPORT_SOC` 99 and `BATTERY_SOC_NEEDED` 3, while MCP now reports 20 and 80.
   So diffing MCP before and after could pass falsely. Read the target directly
   before and after: `GET tuning_user_code/{inverter_id}` and
   `GET user_code_vars/{code_id}`.
3. **Snapshot the `enabled` flags** from `user_codes/{inverter_id}` before and after.
   Nothing shows whether the POST creates or enables a `PowstonAutoTuned` script on a
   site running another one. If no `PowstonAutoTuned` code exists, tell the user before
   asking for any write.
4. **Only then, one no-op write:** set a key to its current value, then repeat the
   reads in 1–3. Don't use `max_soc`, which has no current value. Don't plan "one
   point and back" either: the write turns an effective default into an explicit
   value in the script.
5. **Watch the first write from the orchestrator side** (asked by the session that owns
   the maintainer's orchestrator, 2026-12-10). The site's custom executor takes its
   thresholds from its own MQTT payload and constants, not from `training_parameters`,
   so tuning writes aren't needed there. The risk is a side effect: if a partial POST
   resets omitted keys, `min_soc` could change, and on Sungrow that output maps to the
   backup reserve register (13100). Do the first live write only with the orchestrator
   session watching, so a tuning side effect can be told apart from an executor decision.

### Read-only REST results (2026-12-10, the maintainer's site)

All four GETs returned 200 with a Profile API key. (A first attempt failed with
"Invalid or missing credentials" only because the header had two spaces after `Bearer`.)

- **`GET training_parameters/{site}` returns schema defaults, not effective values:**
  `min_soc` 0, `max_soc` 100, `c_rating` 5, `BATTERY_SOC_NEEDED` 80, `BATTERY_SOC_AC` 0,
  `ALWAYS_IMPORT_SOC` 20, `DEFAULT_EXPORT` 20, `MIN_EXPORT_MARGIN` 0, `IMPORT_FACTOR` 20.0.
  MCP reports `min_soc` 5 for the same site, as an "effective default/site setting (not
  explicitly in the script)". Inferred from this one site: REST reads the
  `PowstonAutoTuned` script's variables and falls back to schema defaults for any the
  script doesn't set (here, none). Unknown 2 is **not settled** for sites that run
  `PowstonAutoTuned`. If the script there doesn't set `min_soc`, REST may still say 0
  while 5 is in effect, and the 5-point check would use a false baseline.
- **`GET tuning_user_code/{inverter}`** returns `{user_code, site_id, training_runs}`.
  A `PowstonAutoTuned` script exists, copied from an older custom script, and it is
  **disabled**. It sets none of the tuning variables, and `training_runs` is empty.
- **`GET user_codes/{inverter}`**: exactly one script is enabled, a newer custom
  executor. The disabled `PowstonAutoTuned` copy is the POST target.
- **`GET scheduled_changes/{site}`** returns `{"site_id": …, "scheduled_changes": []}`,
  a shape the client already accepts (unknown 3 settled).

What this means for the branch:
- On a site whose enabled script isn't `PowstonAutoTuned`, the tuning sensors show
  defaults that nothing uses, and the 5-point check compares against those defaults
  (`min_soc` 0, not the 5 in effect). Both are misleading there.
- A write on such a site edits a disabled script, so it changes nothing, unless the
  POST also enables that script. That is still unknown (unknown 4), and if it happened
  it would replace the live executor. **No live write is planned on this site.**
- Unknown 1 (partial POST resetting omitted keys) can't be tested safely here. It
  would need a site that runs `PowstonAutoTuned`.

### Read-only check on a site that runs `PowstonAutoTuned` (2026-12-10)

The account can see a second site, not the maintainer's, with two inverters. Rick said
"Yes" to read-only requests there. REST `inverters`, `training_parameters`,
`user_codes` and `tuning_user_code` were compared with MCP `get_tuning_parameters`.
Nothing was written.

- Each inverter has its own `PowstonAutoTuned: …` script. Only the first inverter's is
  enabled. The second inverter runs a custom follower script, and its
  `PowstonAutoTuned` copy is disabled and holds different values.
- `GET training_parameters/{site}` matched the enabled inverter's script exactly. For
  every key the script sets literally, REST, MCP ("explicitly set in the site's decision
  script") and the script text agree.
- For keys the script doesn't set, REST returns a schema default (`MIN_EXPORT_MARGIN`
  0) or leaves the key out (the EV energy keys). MCP gives those as "effective
  default/site setting" or no value.
- So **unknown 2 is settled**: REST reports the script's literals. A key the script
  doesn't set comes back as a schema default, which can differ from the value in effect
  (the maintainer's site: REST `min_soc` 0, MCP 5). The 5-point check is sound only for
  keys the script sets.
- Multi-inverter: `training_parameters` followed the enabled `PowstonAutoTuned` script.
  `auto_tuned_in_effect` uses "any inverter", which was right here. It would be wrong if
  a non-primary inverter's copy were the enabled one. Not seen yet.
- Unknown 1 (partial POST resetting omitted keys) stays open. Writing on someone else's
  site to test it isn't an option.

Possible follow-up: read `tuning_user_code/{inverter}` and treat a key the script
doesn't set as having no known current value. That would make the step rule refuse it,
with "set it in the Powston app first".

### Live write on the maintainer's site (2026-12-10 09:43)

Rick said "yes" to one no-op write while the orchestrator session watched:
`POST training_parameters/{site}` with `{"IMPORT_FACTOR": 20, "reason": "HA integration
test: no-op write to PowstonAutoTuned"}`, where 20 is the value REST already reported.
It went out as a direct request, since the integration now refuses this site.

- Response: **HTTP 200** with
  `{"status": false, "report": "No enabled tunable user code for this site; no variables were written.", "problems": []}`.
- Before and after: the same enabled-script list (the custom executor only), the same
  sha256 for the disabled `PowstonAutoTuned` copy (still disabled), and a byte-identical
  `training_parameters`. Nothing changed, and no rollback was needed.
- The orchestrator session confirmed at 09:44–09:45: the same enabled list, an unchanged
  hash for the live script, and the next interval's decision still came from the live
  script, carrying on the planned grid charge. With a custom script enabled, Powston
  refuses tuning writes itself, which backs up the integration's own guard.
- **Unknown 4 is settled:** the POST doesn't enable a disabled `PowstonAutoTuned` script.
  Powston refuses the write on its own.
- **Bug found and fixed:** Powston reports a refusal as a 200, so the client treated it
  as success. `post_training_parameters` now raises `PowstonRefusedError` on
  `"status": false`, and `update_tuning` reports it as `tuning_failed` with Powston's
  report. Tests: `test_api_status_false_is_a_refusal` and
  `test_update_tuning_reports_powston_refusal`.
- Unknown 1 (partial POST resetting omitted keys) needs a site with an enabled
  `PowstonAutoTuned` script, so it can't be tested here.
- Open: check whether `POST scheduled_changes` also answers 200 with `"status": false`.

Recipe (run only with the user's OK; the key is in `$POWSTON_KEY`):
```bash
curl -s -X POST -H "Authorization: Bearer $POWSTON_KEY" -H "Content-Type: application/json" \
  --data '{"IMPORT_FACTOR": 20, "reason": "no-op test"}' \
  "https://app.powston.com/api/training_parameters/$SITE"
curl -s -H "Authorization: Bearer $POWSTON_KEY" "https://app.powston.com/api/user_codes/$INVERTER"   # enabled flags
# If the wrong script ends up enabled: POST enable_code/{live_code_id}
```

Built after the REST results (2026-12-10; Rick: "yes" to applying tuning only when
`PowstonAutoTuned` is the enabled script):
- `tuning.auto_tuned_in_effect(codes)`: true when an enabled script's name starts with
  `PowstonAutoTuned`, because Powston names its copy `PowstonAutoTuned: <original>`.
- Sensors: `ParamsData.tuning_in_effect`. When it's false the tuning sensors have no
  source, so they're created disabled and stay unavailable.
- `update_tuning` reads the inverters' scripts fresh at call time. When they aren't in
  effect, it refuses with `tuning_not_in_effect` and sends nothing. A preview still
  answers, with `in_effect: false`, the warning, and step-rule results under
  `refusals` rather than raised, since they'd be measured against defaults.
- `schedule_change` with `kind: tuning` and known keys is refused the same way.
- Cancel and `export_limit` don't depend on the script and are unchanged.
- Tests: `test_auto_tuned_in_effect`, `test_update_tuning_refused_off_auto_tuned`,
  `test_tuning_sensors_off_auto_tuned`; 26 pass.

Also seen: the integration calls `device_registry.async_get_or_create` with
`via_device`, deprecated and "will stop working in Home Assistant 2027.8.0"
(`switch.py` line 44 path). This predates this work.

## Open items

- [ ] User decision: which parity gaps to build.
- [x] Merge and publish GitHub release `0.2.0`, without a `v` prefix (user: "Yes",
      2026-12-07).
- [x] Open the `hacs/default` PR: [#15839](https://github.com/hacs/default/pull/15839),
      from fork `rbollar/default`, branch `add-powston`.
- [x] Release [`0.2.1`](https://github.com/rbollar/ha-powston/releases/tag/0.2.1)
      with the fixed logo (user: "Yes, push release 0.2.1", 2026-12-07). CI run
      47745887753 was green with no BRAND_IMAGES warnings. The catalog PR's links now
      point at 0.2.1 and that run.
- [ ] Consider making our own CI fail on hassfest brand warnings, as the catalog does.
- [x] Tuning writes: read-only REST GETs (2026-12-10). The results are above.
- [x] Tuning writes off `PowstonAutoTuned` (user: "yes", 2026-12-10): see "Built after
      the REST results" above.
- [ ] Tuning writes: a live write needs a site whose enabled script is
      `PowstonAutoTuned`. None is planned on the maintainer's site.
- [x] Unknown 2 checked read-only on a `PowstonAutoTuned` site (2026-12-10): REST
      reports the script's literals, and unset keys come back as schema defaults.
- [x] Keys the script doesn't set count as unknown (2026-12-10): `update_tuning` reads
      `tuning_user_code` for each inverter, and `tuning.only_explicit` turns any tracked key
      no enabled `PowstonAutoTuned` script assigns into an unknown, so the step rule refuses
      it and points to app.powston.com. Checked against the second site's real script.
- [x] Merged `tuning-writes` into `main` (fast-forward to be63425, CI green), per Rick
      (2026-12-10): "merge them. Someone else will have to test."
- [x] Released [`0.3.0`](https://github.com/rbollar/ha-powston/releases/tag/0.3.0)
      (2026-12-11; Rick: "Release it as a new version"). It includes the tuning writes
      (labeled untested), scheduled-change cancel, `export_limit`, and the telemetry stale
      hold sensor.
- [ ] Unknown 1 needs testing by someone whose site's enabled script is
      `PowstonAutoTuned`.
- [x] Rick (2026-12-10): "We can't test. Note they are untested." Neither available site
      can test unknown 1: the maintainer's runs a custom script, and the other isn't his
      to write to. The README and the service description now say tuning writes are
      untested.
- [x] Rick (2026-12-10): user-facing text sends people to Powston's website,
      app.powston.com, not "the Powston app": "This isn't directly related to my Powston
      App. It need to send the user to Powston's site app.powston.com".
- [ ] Multi-inverter sites: `auto_tuned_in_effect` passes if any inverter has the
      script enabled, but Powston's spec says the POST targets the primary inverter's
      script.
- [x] Replace the deprecated `via_device` with `via_device_id` before HA 2027.8: released
      in 0.4.1 (2026-12-19); see "Device info for HA 2026.12" below.
- [ ] Optional: a `logo.png` sized to the brand rules (landscape, shortest side
      128–256 px) and dark variants. Only `icon.png` is required.
- [ ] Check response-field drift against a live site (read-only).
- [x] Catalog review (frenck, 2026-12-15, on #15839): diagnostics exposed the MQTT
      login, prefix and site name, and dumped manual actions, codes and price unredacted.
      Fixed in 0.4.0; see "Catalog review fixes" below.
- [x] Released [`0.4.0`](https://github.com/rbollar/ha-powston/releases/tag/0.4.0)
      (2026-12-15; Rick: "yes"). CI run 49377409676 on main was green. The #15839 body
      now links 0.4.0 and that run, and a comment there tells frenck what changed. The
      API refused a formal review re-request (404, no rights on hacs/default); the
      comment's mention notifies him instead.
- [x] hacs-bot turns the catalog PR back into a draft after a "changes requested"
      review. In hacs/default, marking it **Ready for review** is how the author asks for
      another review. Done 2026-12-15 (`gh pr ready 15839 --repo hacs/default`; Rick: "go
      ahead").
- [x] frenck approved and merged #15839 (2026-12-17 22:58 UTC). HACS publishes its
      catalog from the `generate-hacs-data` workflow in hacs/integration (cron every
      4 hours; a maintainer approves the publish step). Rick confirmed Powston is in the
      Marketplace on 2026-12-19. data-v2.hacs.xyz lists it at 0.4.0 (repository id
      1354529279). The Home Assistant session was told; ha-config still had a manual
      0.2.1 copy at the time.
- [ ] Propose a supported way for Home Assistant to send data to Powston (scoped MQTT
      write, or a REST ingest) now that site MQTT logins are going read-only.

## Recipes

```bash
# Endpoint list from the public spec
curl -s https://app.powston.com/api/openapi.json -o openapi.json
python3 -c "import json;d=json.load(open('openapi.json'))
for p,o in d['paths'].items():
  for m,x in o.items(): print(m.upper(),p,'|',x.get('summary',''))"

# Request schema for one endpoint
python3 -c "import json;d=json.load(open('openapi.json'));S=d['components']['schemas'];print(sorted(S['TrainingParametersRequest']['properties']))"

# MCP tool list and auth rules
curl -s https://app.powston.com/api/agent-setup/prompt.md

# CI state, re-enable and run
gh workflow list --all
gh workflow enable validate.yml && gh workflow run validate.yml
gh release list
```

## Telemetry stale hold sensor (2026-12-08, on main, not yet released)

`binary_sensor.<inverter>_telemetry_stale_hold` from the `telemetry_stale_hold` field of `inverter_params`, which
the integration already polls. It is the flag Powston acts on: while true the platform holds `auto` ahead of the
user's decision script, with the reason "Stale telemetry: logger fallback aggregate incomplete … holding auto
[powston:stale-telemetry]". The existing `telemetry_stale` is a different flag; on the maintainer's site it stayed false through
all 7 holds of 2026-11-08..12-08, while `telemetry_stale_hold` and the reason text agreed 7 of 7. The maintainer's HA uses
the new sensor to power-cycle the dongle after a 20-minute hold.
Requested by Rick (2026-12-08): "Yes" to exposing the real hold flag rather than matching reason text.
Absent means off: Powston drops the key when a hold clears (true -> absent, 2026-09-18), and the generic flag
reader would have shown `unavailable` outside every hold. Test `test_telemetry_stale_hold_absent_is_off` fails
on the generic reader and passes on the fix. Tests: 7 passed locally (Python 3.14); ruff clean.

## Privacy scrub (2026-12-08)

This repo is public, so it carries no household details: no bills or invoices, no real
site, inverter or code ids, no MQTT username. Rick agreed (2026-12-08) to:
- move the bill-check feasibility doc to his private config repo and drop the commit
  that added it from `main`'s history (force-pushed);
- replace the real ids in the tests and docs with made-up ones (site 42, inverter
  10001, code 3001, username `demo`).

Releases 0.2.0 and 0.2.1 predate the removed commit and were not touched. GitHub can
still serve a removed commit to anyone holding its direct link until GitHub Support
purges it; Rick sent that request (done, 2026-12-10). Write future findings that involve the
maintainer's own site in the private repo, and keep only generic results here.

## Catalog review fixes (branch `review-fixes`, 2026-12-15)

frenck requested changes on hacs/default#15839: the diagnostics download exposed
account identifiers.

- `diagnostics.py`: `TO_REDACT` now covers `mqtt_user`, `mqtt_prefix`, `site_name`,
  `username`, `email`, `name`, `display_name`, `notes` and `address`. Entry options,
  runtime site, manual actions, codes and price now go through `async_redact_data`.
  The mqtt block reports the prefix as redacted and gives a topic count, not the
  topics.
- `tests/test_diagnostics.py` sets up an entry with distinctive login, site name,
  manual action note and script name, and fails if any of them, the MQTT password or
  the API key appears in the download. It fails against the old `diagnostics.py`.

### MQTT writes removed

Powston (Ian, on Discord, 2026-12-15): "I will change the MQTT users to read only for
security reasons". Users'
`powston.publish_mqtt_data` calls would fail. Rick: "And I suppose we will remove mqtt
writes as we do this."

Removed: the `publish_mqtt_data` service (handler, schema, `services.yaml`, strings,
icon), `PowstonMqtt.async_publish`, `PowstonMqttNotConnected`, the `mqtt_not_enabled`
and `mqtt_not_connected` exceptions, and the README example. MQTT is now read-only in
the integration. Every remaining write goes through the REST API with the profile API
key. No automation in the maintainer's Home Assistant config called the action.
Version bumped to 0.4.0 because removing an action is a breaking change.

## README check after 0.4.0 (2026-12-15)

Rick asked to verify the README, especially "Coexisting with Powston's MQTT discovery".
Two statements there were wrong:

- "turn the discovery entities off in Powston": the integration's **Cheapest 1 to 5
  hour price** sensors read `<prefix>/homeassistant/sensor/+/state` (`mqtt.py`
  `topics`, handled by `handle_mqtt_site_value`), which are Powston's discovery state
  topics. REST has no source for them, so turning discovery off would leave them empty.
- "clear the retained discovery topics": that needs MQTT write, which site logins are
  losing.

The section now says to remove Home Assistant's own MQTT connection to Powston's broker
instead, and to leave discovery publishing on. The options table now says REST-only
mode leaves the AEMO spot price and cheapest-hour sensors empty, since only MQTT
carries them (`aemo/<STATE>/price` and the discovery topics).

Not checked live: whether Powston still offers a switch to turn discovery publishing
off (the site record has an `ha_publish` field).

## Device info for HA 2026.12 (released in 0.4.1, 2026-12-19)

0.4.0 from the Marketplace went live on Rick's HA 2026.12.2 on 2026-12-19 (restart
07:40 AEST). The config entry carried over: 262 powston entities, Scheduled changes 0,
no errors. The ha-config session reported two frame-helper deprecation warnings from
`powston`:

1. "calls `DeviceInfo.keys()` or unpacks it; use `as_dict()` instead". In 2026.12
   `DeviceInfo` is a dataclass, not a TypedDict. `__init__.py` unpacked
   `site_device_info(...)` into `async_get_or_create`.
2. `async_get_or_create` got the deprecated `via_device` (four times at setup, once per
   inverter device). `via_device_id` was added in 2026.8.0, and `via_device` is
   removed in 2027.8.

Fix:

- `entity.site_device_fields()` returns plain keyword arguments. `__init__.py` passes
  those to `async_get_or_create` and stores the site device's id on
  `PowstonData.site_device_id`. `site_device_info()` builds its `DeviceInfo` from the
  same fields.
- Inverter devices use `via_device_id=<site device id>` on HA 2026.8 and later, and
  `via_device` on older versions (`hacs.json` still allows 2025.6). `async_get_or_create`
  has had a `via_device_id` parameter only since 2026.8.0 (checked in core's
  `device_registry.py` at tags 2025.6.0, 2026.1.0, 2026.3.0, 2026.5.0, 2026.6.0,
  2026.7.0, 2026.8.0 and 2026.9.0).
- New test `test_inverter_device_is_linked_to_site_device`: the inverter device's
  `via_device_id` is the site device's id, and no deprecation is logged.

Confirmed live (ha-config session, 2026-12-19): 0.4.1 running on HA 2026.12.2 since the
13:50 AEST restart. By 14:07 the log had neither warning and no other powston warnings
or errors, apart from the loader's standard custom-integration notice. 262 entities.
The local tests couldn't show the `as_dict()` warning: they run on HA 2026.10.4
(pytest-homeassistant-custom-component 0.13.375 is still the latest).

## Scheduled CI failure (2026-12-21)

The weekly run 50778102940 failed in Pytest on f20d953, the commit that passed on
2026-12-19 (run 50452518495). Tests errored at setup with `habluetooth.util ... does
not have the attribute 'recover_adapter'`. The integration doesn't use habluetooth.
It comes in through Home Assistant with no upper limit, and went from 9.0.0 in the
passing run to 10.0.1 in the failing one (10.0.0 was released 2026-12-20). The test
package was 0.13.375 in both. Fix: CI installs `habluetooth<10`. Remove the cap once a
newer test package works without it.

## Code review fixes (branch `fixes-0.4.2`, 2026-12-31, pre-release 0.5.0)

An outside review of 0.4.1 is in `docs/review-2026-12-31.md`, with verification notes at
the end. The reviewer agreed with the notes. Two commits:

1. Fixes:
   - Diagnostics redact `user_code_name` and `paused_reason`. Script names had still
     leaked, although the 0.4.0 notes and the #15839 reply said they were hidden.
     Diagnostics also work before setup has succeeded.
   - Price and per-inverter decision data go unavailable after 15 minutes or two refresh
     intervals without a good answer, whichever is longer, with one warning. Live data
     for one inverter does the same after 15 minutes.
   - MQTT freshness is per inverter. MQTT messages no longer restart the REST poll timer
     (`async_set_updated_data` does; `_push` doesn't), and values that arrive during a
     poll are kept.
   - AEMO and cheapest-hour sensors start enabled on new installs. Existing installs
     keep their current setting.
   - Scheduled changes is unavailable, not 0, until Powston has answered once.
   - `set_manual_action` rejects unknown fields. `start_time` and `end_time`, which used
     to pass through unlisted, are still accepted.
2. MQTT is always encrypted. Rick asked: "Is there a good reason to allow a user to
   disable mqtt encryption?" None was found. The option is gone; config entry minor
   version 2 drops the saved switch and moves port 1883 to 8883. Breaking for a local
   broker relay without TLS.

Left alone: M4 to M8 (hypothetical, unreachable or cosmetic) and the remaining lows.
Tests use mocks on HA 2026.10.4. Live results are under Open.

Rick approved the encryption change (2026-12-31): "Yes, always encrypt MQTT". The version
is 0.5.0, because removing the option is a breaking change.

Open:

- [x] Published 0.5.0 as a GitHub pre-release from `f3997cc` on `fixes-0.4.2`,
      2026-12-31, after all four checks passed. 0.4.1 is still the latest full release.
- [ ] Merge into main and make 0.5.2 the full release, after a clean diagnostics check
      (needs Rick's go-ahead).
- [x] Live check of 0.5.0 on HA 2026.12.2 (2026-12-31, by the ha-config session): no
      Powston errors or warnings in about 3 minutes after the restart; config entry at
      minor version 2; MQTT connected; no REST live-data call in the one poll cycle
      watched. All entities kept, none newly unavailable.
- [x] Real diagnostics download from 0.5.0: NOT clean. See "Diagnostics leak" below.
- [x] Published 0.5.1 with the diagnostics fix as a GitHub pre-release from `b7f4fe2`,
      2026-12-31, after all four checks passed.
- [x] Real 0.5.1 download, searched by value as well as key name (2026-12-31): one leak
      left, the site id inside key names. See below. Log clean, MQTT connected.
- [x] Published 0.5.2 with that fix as a GitHub pre-release from `ca6be05`, 2026-12-31,
      after all four checks passed.
- [x] Real 0.5.2 download (2026-12-31): no identifiers found in the integration's data,
      searching by value and key name. Every match on the site id's digits was opened, and
      none was the id. Log clean, MQTT connected, file still useful for a bug report.

Not checked live: moving a saved port 1883 to 8883 (that install already used 8883), an
inverter going quiet, data expiring after 15 minutes, Scheduled changes when Powston
doesn't answer, `set_manual_action` with unknown fields, and new-install defaults. The
tests cover these with mocks.

### Diagnostics leak found in 0.5.0, fixed in 0.5.1 (2026-12-31)

A real download still contained email addresses (`problem_email` in the script list), the
site id, inverter ids (as values and as dictionary keys), and other fields named like ids
(`vendor_uuid`, `amber_site_id`, `owner_user_id` and similar; not checked for real
values). No API key, MQTT login, prefix, site name or script name was found. Earlier
versions used the same kind of list, so files from them can contain these too.

Cause: an exact list of key names, which misses any field not on it. This was the second
miss after `user_code_name`. `diagnostics.py` now hides any key containing a word such as
`id`, `uuid`, `email`, `name` or `key` (except `product_name`), hides email addresses
inside text, and shows inverter ids as `inverter_1`, `inverter_2`. The new test uses the
field names from the real download with made-up values, and fails on the 0.5.0 code.

### Site id in key names, found in 0.5.1, fixed in 0.5.2 (2026-12-31)

`mqtt_data` in the decision data had keys of the form `site_<id>_sell_kw`. 0.5.1 cleaned
values and whole keys, not ids within a key. 0.5.2:

- hides `mqtt_data` entirely: it's whatever the owner's own system publishes
- cleans ids inside key names and text. The site id is replaced only next to the word
  "site", because a short id also matches percentages and interval numbers
- hides `install_cost` and keys containing `note`

Left readable on purpose, as useful in bug reports: timezone, network, tariff, battery
model, and the script's own output (`reason`, `user_reason`, `info`, `decisions`). A script
could write something personal there. Not checked on a real download: NMI (no value to
search for), a failed setup, more than one inverter. Home Assistant's own part of the file
includes the config entry id.
