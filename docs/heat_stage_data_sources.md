# Heat stage controller: data sources for simulation comparison

Reference for pulling real-world data from Home Assistant to replay through
the simulation in `tools/heat_stage_sim/simulator.py` and tune the RoomModel
and controller parameters.

Written against controller v6.1 (deploy restart 2026-11-30 01:33 HA local
time; 5.2 ran before that).  The house is unoccupied with the setpoint mostly
held at 65 °F, so outdoor weather drives most thermal variation — ideal for
isolating the model's physical parameters.  **Check the setpoint history
anyway:** in the first pull the radiant, den and Mitsubishi setpoints went to
70 °F together for 23.6 h (11-28 16:45) and 88 min (12-04 22:52), from a
script or preset rather than the controller.

HA runs in **America/New_York** (−05:00 in winter), not the laptop's zone.
All times in these docs and in `field_eval.py` output are HA local time.

The first pull and evaluation (week of 2026-11-28) are in
`data/heat_stage/2026-11-28_2026-12-05/` and
[heat_stage_controller_field_eval_2026-12-05.md](heat_stage_controller_field_eval_2026-12-05.md).
The second (week of 2026-12-05, 70 °F from 12-06 17:00, outdoors to 40 °F) is in
`data/heat_stage/2026-12-05_2026-12-11/` and
[heat_stage_controller_field_eval_2026-12-11.md](heat_stage_controller_field_eval_2026-12-11.md).
The third (week of 2026-12-11, controller 6.2, a 60 °F and a 37 °F spell) is in
`data/heat_stage/2026-12-11_2026-12-18/` and
[heat_stage_controller_field_eval_2026-12-18.md](heat_stage_controller_field_eval_2026-12-18.md).


## 1. Entity inventory

### Temperature sensors

| Sim variable | Entity | Resolution | Update rate | Notes |
|---|---|---|---|---|
| `room_reading` | `sensor.living_room_radiant_temperature` | 1 °F | on change | Tekmar 561 air sensor, mounted high on the wall. This is what the controller reads. |
| `true_room_temp` | `sensor.i_9psl_temperature` | 0.018 °F | ~60 s | AirGradient "Living Room Air Quality Temperature." Sub-degree ground truth for validating the RoomModel. Reads lower than the Tekmar due to vertical air stratification (sensor is lower on the wall). |
| `floor_reading` | `sensor.living_room_radiant_floor_temperature` | 1 °F | on change | Tekmar 561 floor probe in the slab. |
| `heat_pump_reading` | `sensor.living_room_current_tempterature` | 1 °F | on change | Mitsubishi MHK2 wireless thermostat. **Apply the dropout filter** (see section 4). Note the typo in the entity name ("tempterature") — it is correct in HA. |
| `outdoor_temp` | `sensor.gw3000b_outdoor_temperature` | 0.18 °F | ~5 min | Ecowitt GW3000B weather station, real-time. |

The controller's zone config (`packages/heat_stage_controller.yaml` line 391)
uses `sensor.outside_gw3000b_outdoor_temp_24h_average` for its outdoor
reference.  For the simulation comparison, prefer the real-time entity above
for higher resolution; pull the 24 h average as well if the simulation's
outdoor input is meant to match what the controller saw.

### Setpoints and calling state

| Sim variable | Entity | What to pull | Notes |
|---|---|---|---|
| `radiant_setpoint` | `climate.living_room_radiant` | `temperature` attribute | Main Tekmar climate entity. Changes as the controller and preset system adjust the air-loop setpoint. |
| `floor_setpoint` | `climate.living_room_radiant_floor` | `temperature` attribute | Floor minimum setpoint, stepped by the controller. |
| `heat_pump_setpoint` | `climate.living_room` | `temperature` attribute | Mitsubishi setpoint as set by the controller. |
| `radiant_calling` | `climate.living_room_radiant` | `hvac_action` attribute | **Authoritative** for when the radiant system is calling (air loop or floor loop). This is the only entity whose calling state reflects actual relay state. |
| `heat_today` | `sensor.living_room_radiant_heat_today` | state (hours) | Daily duty accumulator from the Tekmar. More accurate than counting state-change intervals from cloud-polled history. |

### Controller internal state

| Sim variable | Entity | Notes |
|---|---|---|
| `stage` | `input_select.hsc_living_room_stage` | radiant_only / recovery / boost / release / assist / taper |
| `integral` | `input_number.hsc_living_room_integral` | PI staging integrator (°F·min). |
| `floor_level` | `input_number.hsc_living_room_floor_level` | Learned floor minimum target. |
| `hp_level` | `input_number.hsc_living_room_hp_level` | Heat pump level (v6.1). New helper — history starts 2026-11-30. |
| `hp_offset` | `input_number.hsc_living_room_hp_offset` | Learned MHK2-to-Tekmar offset. Clustered around −1.3 to −1.5 °F. |
| `stage_since` | `input_datetime.hsc_living_room_stage_since` | When the current stage started. |
| `hp_last_change` | `input_datetime.hsc_living_room_hp_last_change` | Last heat-pump setpoint write (v6.1 rate limiter). |
| `enabled` | `input_boolean.hsc_living_room_enabled` | Controller enable flag. |

### Navien boiler

| Sim variable | Entity | Notes |
|---|---|---|
| `boiler_mode` | `sensor.boiler_ch1_ch1_unit1_operation_mode` | 0 = idle, 16 = space heating, 32 = DHW. **Authoritative** hardware state from the boiler. |
| `boiler_supply` | `sensor.boiler_ch1_ch1_unit1_heating_supply_temp` | Supply loop temperature (°F). Very high update rate (~30 s during operation). |
| `boiler_return` | `sensor.boiler_ch1_ch1_unit1_heating_return_temp` | Return loop temperature (°F). |
| `boiler_power` | `sensor.boiler_ch1_ch1_heating_power` | Firing rate in **%** (unit `%`, device class `power_factor`, 0.5 steps), not kW. 0 = off, 6.5 = minimum fire (most space heating), up to ~96 (DHW). |
| `boiler_gas` | `sensor.boiler_ch1_ch1_unit1_current_gas_use` | Instantaneous gas consumption (BTU/h). |
| `boiler_gas_total` | `sensor.boiler_ch1_ch1_unit1_cumulative_gas_use` | Cumulative gas meter. |
| `boiler_setpoint` | `sensor.boiler_ch1_ch1_heating_setpoint` | Heating loop setpoint as the boiler sees it. Only two values in the first week: 180, then 155 °F from 2026-11-29 15:23. The actual supply follows the outdoor reset (about 121–123 °F at 46–50 °F outdoor). |
| `boiler_outdoor` | `sensor.boiler_ch1_ch1_outdoor_temp` | Outdoor temp from the boiler's own sensor. |


## 2. Authoritative vs. fabricated data

The Watts Home and hass-kumo integrations synthesize HVAC states from
temperature vs. setpoint comparisons, not from hardware feedback.  The
fabricated fields look plausible but are unreliable.

| Entity | `hvac_action` reliability | Use for |
|---|---|---|
| `climate.living_room_radiant` | **Authoritative** — reports actual Tekmar relay state | Calling state (heating / off) |
| `climate.living_room_radiant_floor` | **Fabricated** — inferred from floor temp vs. floor setpoint | Setpoint + temp history only; ignore hvac_action |
| `climate.living_room` | **Fabricated** — inferred from room temp vs. setpoint | Setpoint + temp history only; ignore hvac_action |

The boiler's `operation_mode` is also authoritative hardware state, but it
serves both the living room and den radiant zones plus DHW.  Cross-reference
it with `climate.living_room_radiant` hvac_action to isolate living room
calls.  The den is **not** held low: it sits at 65 °F like the living room
and called 136 times (about 8 h) in the first week, so always use the
cross-reference.

**Sensor to ignore:** `sensor.living_room_temperature` is a Philips Hue motion
sensor temperature reading — inaccurate and unrelated to the heating system.


## 3. AirGradient-to-Tekmar offset

The AirGradient (`sensor.i_9psl_temperature`) reads lower than the Tekmar air
sensor (`sensor.living_room_radiant_temperature`) because of vertical air
stratification — the Tekmar is mounted higher on the wall where warm air
accumulates.

The offset is **not constant** — it varies with heating state:

| Condition | Typical offset (AG − Tekmar) |
|---|---|
| Steady state / cooling | −0.3 to −0.5 °F |
| Active heating | −1.0 to −1.5 °F |
| Transient (recovery start) | up to −1.7 °F |

**Recommended approach for simulation comparison:**

1. Use the Tekmar whole-degree readings as the simulation's `room_reading`
   input (what the controller actually sees).
2. Use the AirGradient as the sub-degree ground truth for validating the
   RoomModel's temperature predictions.
3. Anchor the offset dynamically: each Tekmar whole-degree transition pins the
   actual temperature at X.5 °F.  Between transitions, the AirGradient's
   sub-degree movement tracks the true trajectory.
4. The simulation's RoomModel predicts `room_temp` which is the physical air
   temperature — compare it against the AirGradient (corrected to the Tekmar's
   frame) rather than against the Tekmar's staircase.

For model tuning, the AirGradient's thermal response curve (shape and time
constants) is more informative than the Tekmar's infrequent step changes.


## 4. MHK2 dropout filter

The Mitsubishi reads from a wireless MHK2 thermostat.  When the radio link
drops, the unit falls back to its internal sensor, which reads several degrees
higher.  The package filters these at lines 599–612
(`packages/heat_stage_controller.yaml`):

```yaml
heat_pump_reading_trusted: >-
  {{ is_number(heat_pump_reading)
     and (heat_pump_reading - (room_temp + heat_pump_offset)) | abs
         <= zone.offset_max_deviation }}
```

When pulling raw history from `sensor.living_room_current_tempterature`, apply
the same logic: a reading more than `offset_max_deviation` (3 °F) away from
`room_temp + hp_offset` is a dropout.  Typical dropout spikes are 79 °F,
82 °F, 91 °F — far above the room.

The learned offset (`input_number.hsc_living_room_hp_offset`) is typically
−1.3 to −1.5 °F, so the MHK2 reads about 1.4 °F below the Tekmar air sensor.


## 5. Pulling history from Home Assistant

### Use sub-agents, and write the data to files

**Do not pull history in the main conversation.** A week of these entities
is 15,000+ rows, and every `ha_get_history` page lands in the context of
whoever calls it.  Delegate the pull to sub-agents (Agent tool,
`general-purpose`), split into groups of entities and launched in parallel,
and have each one write CSVs into the repo.  The main conversation reads only
their short reports and then analyses the files with a script
(`tools/heat_stage_sim/field_eval.py`).  The grouping used for the first pull
(about 2–3 minutes and 130–140k tokens per agent):

1. High-frequency: AirGradient, outdoor real-time, outdoor 24 h average.
2. Tekmar air/floor, MHK2 reading, `heat_today`, boiler mode.
3. Climate entities with attributes: LR radiant, LR floor, Mitsubishi, den
   radiant.
4. Controller helpers (LR and den stage, integral, levels, offset, the two
   datetimes, enabled), plus the HA log check.

Brief each agent with:

- **Read-only:** never call any service or change anything in HA.
- **A fixed window.** Give explicit offsets, e.g.
  `2026-11-28T00:00:00-05:00` → `2026-12-05T09:29:00-05:00`.  Do not use
  `now`, or pages can shift between calls.  All agents should use the same
  window.
- **The output directory** `data/heat_stage/<start>_<end>/`, one
  `<entity_id>.csv` per entity, and **only its own files.**  Agents share
  the output directory, the scratchpad and the harness's `tool-results`
  folder.  In the first pull, one agent's build script picked up every
  persisted result in `tool-results/` and overwrote or deleted two sibling
  CSVs, which then had to be rebuilt.  Tell agents to filter persisted
  results by entity_id, to name their scripts uniquely (e.g. a per-agent
  subfolder of the scratchpad), and to list files explicitly instead of
  globbing `*.csv`.
- **CSV schema:** `ts_utc,state` for sensors and helpers.  For climate
  entities, `ts_utc,state,temperature,current_temperature,hvac_action,preset_mode`
  using `last_updated` (attribute-only changes do not move `last_changed`),
  with consecutive duplicate rows dropped.  Use ISO 8601 UTC with a `Z`.
- **Verification:** row count = the API's `total_count`, sorted ascending,
  no duplicates across pages.  The report should hold counts, ranges and
  quirks, never data.

### `ha_get_history` call

```
ha_get_history(
    entity_ids="<entity_id>",            # one per call when paging (see below)
    start_time="2026-11-28T00:00:00-05:00",
    end_time="2026-12-05T09:29:00-05:00",
    minimal_response=true,               # sensors/helpers
    no_attributes=true,                  # sensors/helpers
    fields=["entities"],                 # drop query_params/period blocks
    significant_changes_only=false,
    order="asc",
    limit=1000,                          # hard cap: anything above fails VALIDATION_FAILED
    offset=0
)
```

For climate entities, where you need attribute history (setpoints,
`hvac_action`), set `minimal_response=false` and leave out `no_attributes`.

For daily summaries (how long in each state), use `summary=true`:

```
ha_get_history(
    entity_ids="sensor.boiler_ch1_ch1_unit1_operation_mode",
    start_time="7d",
    summary=true
)
```

### Pagination

- **`limit` is capped at 1000** (an earlier version of this doc said
  10000; that fails validation before anything reaches HA).
- Each entity in the response carries `total_count`, `offset`, `limit`,
  `count`, `has_more` and `next_offset`, so the first page tells you how
  many calls are needed.  Paging in `asc` order with a fixed end time was
  stable, and overlapping pages matched exactly.
- **`offset > 0` works only with a single entity_id.**  Several entities
  can be combined only at offset 0.
- Every call warns *"No ha_mcp_tools component answered, so the full history
  window was downloaded"*.  The `ha_mcp_tools` custom component is not
  installed, so paging happens client-side and every page re-downloads the
  whole window.  This is slow but correct.

Row counts for 2026-11-28 00:00 → 12-05 09:29 (7.4 days,
`significant_changes_only=false`):

| Entity | Rows | | Entity | Rows |
|---|---|---|---|---|
| AirGradient | 8,076 | | Mitsubishi (with attributes) | 6,751 |
| Outdoor real-time | 1,304 | | LR radiant (with attributes) | 1,343 |
| Outdoor 24 h average | 386 | | Den radiant | 395 |
| Boiler mode | 1,270 | | LR floor climate | 137 |
| hp_offset | 1,499 | | integral | 799 |
| heat_today | 531 | | Tekmar air / floor | 162 / 71 |
| MHK2 reading | 150 | | stage / hp_level | 31 / 36 |
| Boiler supply / return | 5,385 / 4,155 | | Boiler firing / setpoint / outdoor | 1,825 / 18 / 280 |

Most of the Mitsubishi's rows are changes to other attributes (rssi,
runstate, fan); only 187 remain after keeping the setpoint, mode and action.

### Getting results into files without retyping them

A tool result above a size threshold is saved by the harness to
`~/.claude/projects/<proj>/<session>/tool-results/*.txt` as one line of JSON,
which python3 can parse directly.  Smaller results come back inline, and then
the agent would have to retype the values.  The threshold was inconsistent:
results up to about 48 KB came back inline, while 49.6 KB and larger were
saved.  In the second pull every result was 117 KB or more and all were
saved, including combined offset-0 calls of 250–960 KB (four climate entities
with attributes: 959 KB).  Rows are about 115–120 chars without attributes, about 250 with
Tekmar attributes, and about 450 for the Mitsubishi.  So:

- Use `limit=1000` pages.
- For the last page, or for a small entity, request `offset=max(0,
  total_count − 1000)` so the result is large enough to be saved, then
  deduplicate by absolute index (offset + i).  Another way is to bundle
  several small entities into one offset-0 call.
- One offset-0 call with several entities and `limit=1000` returns every
  entity's `total_count`, delivers small entities completely, and is large
  enough to be saved: the five boiler entities took one such call plus
  single-entity pages for the big ones.
- If something still comes back inline, an agent can parse it from its own
  transcript (`<session>/subagents/agent-*.jsonl`) instead of retyping it.
- The second pull took 2–10 calls per group (temps 8, Tekmar 2, climate 8,
  helpers 3, boiler 10).

### Response format quirks

- Rows are in `data.entities[i].states[]` as `{state, last_updated,
  last_changed[, attributes]}`.  Timestamps are ISO 8601 in HA local time
  with an offset and microseconds (`2026-12-03T11:42:24.330817-05:00`).
  Metadata includes `home_assistant_timezone`.
- **The first row is a synthetic snapshot** at exactly `start_time` (no
  microseconds, full attributes).  Treat it as the initial state, not a
  change.  Entities created after `start_time` (e.g. `hp_level` and
  `hp_last_change`, created at the 6.1 deploy) have no snapshot and come with
  the warning "Recorded states start after start_time".
- States are strings and their formats differ: Tekmar values are `"65.0"`,
  MHK2 values are `"65"`, boiler mode is `"0"`, `"16"` or `"32"`.
  `unavailable` blips of 15 s to 2 min appear around HA restarts and Tekmar
  reconnects.  Keep them in the CSV and skip them in analysis.
- `minimal_response` does **not** strip attributes from `input_datetime`
  rows.  Each HA restart writes an extra same-state row whose `timestamp`
  attribute changes from float to int.  Use `input_select` for stage
  transitions, not `stage_since`.
- `input_select.hsc_*_stage`'s `options` attribute in history is stale
  (it lacks release and taper).  The states themselves are correct.
- `hp_last_change` was set to 2026-11-26 00:00 at creation and stayed
  there until the first heat pump write.
- `heat_today` steps in 0.1 h and resets between 15 s and 2 min after local
  midnight.  When taking daily maxima, ignore the first minutes after
  midnight.
- Long gaps in the outdoor series are unchanged values, not outages (HA
  records only changes).  Forward-fill them.
- **All Navien entities went `unavailable` together for about 15 s at about
  02:00 local** on most nights (none on 12-09 to 12-11 and 12-13), and now
  and then at other times.  The re-report makes slow entities such as the boiler setpoint look
  as if they changed daily.
- **A state can be JSON `null`**, not a string (once, on the 24 h outdoor
  average).  Write it as an empty state; `float(s)` on it crashes.
- The MHK2 (`sensor.living_room_current_tempterature`) marks gaps as
  `unknown`, not `unavailable`; skip both.  Tekmar air, floor and
  `heat_today` go `unavailable` at the same second on Tekmar reconnects
  (the MHK2 doesn't).
- **The GW3000B outdoor sensors go `unavailable` at every HA restart, and in
  sensor dropouts of 10–30 min** (five on 12-09 22:11 → 12-10 01:21).  The
  24 h average goes with them, and the controller rests the heat pump in heat
  when it is not a number (field eval 2026-12-11 §3.4).
- `climate.living_room_radiant_floor`: a target `temperature` of 0 means no
  floor minimum; its idle `hvac_action` is `idle` (the air zones use `off`).
- Setpoints can flicker within one minute (den 65 → 70 → 65 → 70 at 12-06
  17:00).  Collapse changes less than a minute apart.
- **Kumo reports late.**  A heat pump setpoint write shows up in
  `climate.living_room` 5–75 s after the controller sent it, so gaps between
  Kumo setpoint changes can look shorter than the rate limit.  Measure the
  rate limit on `input_datetime.hsc_living_room_hp_last_change` rows.  The
  Mitsubishi's `temperature` attribute is blank while it is off.
- **Restarts don't show in `automation.*` history** with
  `minimal_response=true`: same-state rows are dropped, so only reloads
  (`unavailable`) appear.  Take restarts from the HA log.
- The Tekmar can stay `unavailable` for longer than a blip (13 min on 12-13
  19:56, a network outage), and the MHK2 can report a false value meanwhile
  (82 °F).  The AirGradient has `unavailable` blips of 1-3 min.
- `heat_today` has no rows on a day without heating (12-15); forward-fill
  from the midnight reset.
- Python's `csv.writer` writes CRLF line endings.  Strip `\r` before using
  line-based shell tools on the CSVs.
- The boiler's supply − return difference is only 0.4–2 °F at 6.5% minimum
  fire.  It cannot measure the heat delivered to the slab.
- No solar radiation, UV or illuminance entity exists for the GW3000B among
  the enabled entities.  `ha_search include_disabled=true` cannot see
  disabled ones without `ha_mcp_tools`.

### HA logs

`ha_get_logs` with `source="system"` covers only the time since the last
restart, and the structured / time-window modes need the missing
`ha_mcp_tools` component.  For a week, use `source="system_service"`,
`slug="core"`, `hours_back=<n>` with `search` (case-sensitive, limit at most
500, newest first).  `start_time` / `end_time` fail with
COMPONENT_NOT_INSTALLED.  The 500-line cap keeps only the newest lines, so
search narrowly: `kumo` matched 1,707 lines and reached back only 3 days,
while `custom_components.kumo` (66 lines) covered the week.  Restarts show up
as loader warnings followed by integration setup lines (e.g. the Navien
deprecation warnings); a loader burst without setup lines is a config check.

### Time alignment

Entities update at different rates (AirGradient ~60 s, Tekmar on degree
change, boiler ~30 s during operation).  For the simulation replay:

1. Resample all series to a common interval (5 min matches the controller's
   run cycle).
2. For state-change entities (Tekmar, setpoints, stage), forward-fill: the
   last reported value holds until the next change.
3. For continuous entities (AirGradient, outdoor temp), interpolate or use
   nearest.
4. For calling state (boolean), forward-fill.

### Recommended comparison window

v6.1 data is available from the deploy restart at 2026-11-30 01:33 HA local
time onward; pull from a day or two earlier to have 5.2 to compare against,
and pass the deploy time to `field_eval.py --split`.
- Look for periods with significant outdoor temperature swings — these stress
  the model's thermal coupling and capacity parameters.
- A constant 65 °F setpoint with the house unoccupied means no occupancy
  gains, no setpoint changes, and no manual overrides — the cleanest possible
  test of the radiant-only stage and recovery behavior.


## 6. RoomModel parameters to tune

Current calibration (19 days to 2026-12-18, one continuous run):
[heat_stage_sim_calibration_2026-12-18.md](heat_stage_sim_calibration_2026-12-18.md).
Use `calibrate_weeks.py --joined`, not short windows, and check the result
with `field_replay.py`.  New pulls should adjoin the last one so the run can
be extended (add the week to `WEEKS`).

Second calibration (both weeks, to 2026-12-11):
[heat_stage_sim_calibration_2026-12-11.md](heat_stage_sim_calibration_2026-12-11.md).
It added a fast mass node, an integrating Tekmar air loop and rest-of-house
heating of the slow node, refit the heat pump output, and replays the field's
outdoor and setpoint history through the full simulator as a check.

First calibration (week of 2026-11-28):
[heat_stage_sim_calibration_2026-12-05.md](heat_stage_sim_calibration_2026-12-05.md),
using `tools/heat_stage_sim/calibrate_room.py`.  In short: the floor time
constant, the steady-state floor ratio, the supply curve and the cycle
length hold; `SUPPLY_TO_FLOOR` is about 40% low; and the room needs a
building-mass node.

The RoomModel in `tools/heat_stage_sim/simulator.py` (line 561+) has these
physical parameters to calibrate against real data:

| Parameter | Current value | What it controls | How to observe |
|---|---|---|---|
| `FLOOR_TO_ROOM` | 1 / 0.6 | Thermal coupling between slab and room air | Rate at which room temp follows floor temp changes |
| `FLOOR_CAPACITY` | 20.0 h·units/°F | Thermal mass of the slab | How slowly floor temp responds to heating calls |
| `ROOM_CAPACITY` | 6.0 h·units/°F | Thermal mass of the room air | How quickly room temp responds to floor and heat pump |
| `SUPPLY_TO_FLOOR` | 0.7 | Heat transfer from supply water to slab when calling | Floor temp rise rate during active radiant calls |
| `HEAT_PUMP_FULL_OUTPUT` | 45.0 | Heat pump output at full modulation | Room temp rise rate during assist with heat pump running |
| `HEAT_PUMP_SENSOR_OFFSET` | −1.5 °F | MHK2 reads this far below the Tekmar | Compare with learned `hp_offset` history (expect −1.3 to −1.5) |
| `TEKMAR_CYCLE_MINUTES` | 14 min | On/off cycle length of the radiant loop | Measure from `climate.living_room_radiant` hvac_action transitions |
| `FLOOR_LOOP_DUTY_POINTS` | see code | Duty cycle vs. (floor min − floor temp) | Compare predicted calling time with `heat_today` accumulator |

### Tuning approach

1. **Thermal response curves.** During a recovery from 63–65 °F back to 65 °F
   (radiant only), plot the AirGradient alongside the boiler supply/return
   delta and the floor sensor.  The shape of the AirGradient curve constrains
   `FLOOR_TO_ROOM`, `FLOOR_CAPACITY`, and `ROOM_CAPACITY`.

2. **Overnight decay.** With the setpoint at 65 °F and outdoor temps varying,
   the room will drift slightly around the setpoint.  The rate of drift when
   the radiant is off constrains the room loss coefficient (currently
   normalized to 1.0) and `ROOM_CAPACITY`.

3. **Boiler-informed floor heat.** The supply−return delta from the Navien,
   multiplied by flow rate (if available) or proxied by firing rate, gives
   actual heat delivered to the slab.  Compare with `SUPPLY_TO_FLOOR`.

4. **Duty cycle validation.** Compare the simulation's predicted radiant duty
   against `sensor.living_room_radiant_heat_today` for each day.


## 7. Boiler zone disambiguation

The Navien serves DHW and two radiant zones (living room and den).  To isolate
living room radiant calls:

```
LR radiant calling = (boiler_mode == 16) AND (climate.living_room_radiant hvac_action == "heating")
```

Mode 32 is always DHW (short bursts, ~35 s each in the 72 h sample).  Mode 16
during periods when `climate.living_room_radiant` shows "off" is likely the
den zone — verify against `climate.den_radiant` (its `hvac_action` is
authoritative like the living room's; pull it with the climate group).

The boiler's supply and return temps during confirmed LR calls give the actual
heat delivery to the living room slab, which is the most direct input for
calibrating `SUPPLY_TO_FLOOR`.
