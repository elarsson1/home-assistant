# Heat stage controller: data sources for simulation comparison

Reference for pulling real-world data from Home Assistant to replay through
the simulation in `tools/heat_stage_sim/simulator.py` and tune the RoomModel
and controller parameters.

Written against controller v6.1 (installed 2026-11-29).  The house is
unoccupied with the setpoint held at 65 °F, so outdoor weather drives all
thermal variation — ideal for isolating the model's physical parameters.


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
| `boiler_power` | `sensor.boiler_ch1_ch1_heating_power` | Firing rate in kW. 0 = off, ~6.5 = low fire, ~90 = high fire (DHW). |
| `boiler_gas` | `sensor.boiler_ch1_ch1_unit1_current_gas_use` | Instantaneous gas consumption (BTU/h). |
| `boiler_gas_total` | `sensor.boiler_ch1_ch1_unit1_cumulative_gas_use` | Cumulative gas meter. |
| `boiler_setpoint` | `sensor.boiler_ch1_ch1_heating_setpoint` | Heating loop setpoint as the boiler sees it. |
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
calls.  The den rarely calls during this test period (setpoint held low), so
most mode=16 events are living room, but verify with the cross-reference.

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

### API approach

Use the HA history API via the `home-assistant-admin` MCP server:

```
ha_get_history(
    entity_ids="<comma-separated list>",
    start_time="<ISO datetime or lookback like '7d'>",
    end_time="<ISO datetime or 'now'>",
    minimal_response=true,       # omit attributes for sensor entities
    significant_changes_only=true,
    order="asc",
    limit=10000                  # raise for high-frequency entities
)
```

For climate entities where you need attribute history (setpoints,
hvac_action), set `minimal_response=false`.

For daily summaries (how long in each state), use `summary=true`:

```
ha_get_history(
    entity_ids="sensor.boiler_ch1_ch1_unit1_operation_mode",
    start_time="7d",
    summary=true
)
```

### Pagination

High-frequency entities (AirGradient, boiler supply temp) will exceed the
default limit of 100.  For a full week:

- AirGradient: ~7,700 points (3,297 per 72 h)
- Boiler supply temp: ~4,800 points (2,072 per 72 h)
- Boiler mode: ~960 points (413 per 72 h)
- HP offset: ~1,400 points (604 per 72 h)

Set `limit=10000` and paginate with `offset` if `has_more` is true in the
response.  Pull in ascending order so pagination is stable.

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

After a week of v6.1 operating (data available from ~2026-11-30 onward):

- Pull `start_time="2026-11-30T00:00:00"` to `end_time="2026-12-07T00:00:00"`
  (or whenever the comparison session starts).
- Look for periods with significant outdoor temperature swings — these stress
  the model's thermal coupling and capacity parameters.
- A constant 65 °F setpoint with the house unoccupied means no occupancy
  gains, no setpoint changes, and no manual overrides — the cleanest possible
  test of the radiant-only stage and recovery behavior.


## 6. RoomModel parameters to tune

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
den zone — verify against `climate.den_radiant` if needed.

The boiler's supply and return temps during confirmed LR calls give the actual
heat delivery to the living room slab, which is the most direct input for
calibrating `SUPPLY_TO_FLOOR`.
