# Heat stage controller revision 6.1: hand-off for review

Branch `claude/heat-pump-modulation-options-d6mzrl`, against revision 5.2 (commit `07b1116`), which is what runs in the house. **Not deployed.** Revision 6.1 follows 5.2 directly: a revision 6 was committed on the branch along the way but never deployed, and this document reviews the change from 5.2 to 6.1 as one step (section 12 says what revision 6 was). Validated in the simulator, including a more realistic model of the Mitsubishi head and sensor dropouts, and by running the package itself in Home Assistant 2026.11.3 with stand-in entities (section 8). The design doc ([heat_stage_controller_design.md](heat_stage_controller_design.md)) and the scenarios doc are updated for 6.1; this document is the review guide.

Contents: 1 Summary · 2 Why · 3 New logic · 4 Changed logic, before and after · 5 Helpers · 6 Tunables · 7 New code in the repo · 8 Validation · 9 Risks and review notes · 10 Deploy, rollback, watch · 11 Open items · 12 Revision 6 · 13 Review checklist

## 1. Summary

Revision 6.1 changes only how the controller runs the heat pump. Boost, release, radiant only, the floor loop, the learned floor level and the staging thresholds are unchanged.

1. **Assist runs the heat pump on a PI loop of its own, in the head's own frame.** A learned level (the head setpoint that holds the room, like the floor level is a floor temperature), + 0.5 °F while the room reads short and − 2 °F while it reads over (an asymmetric proportional step, so the room does not overshoot after a sag), kept within 2 °F of the head's own reading. Up to 5.2 assist flipped the setpoint between the head's reading + 1 and − 1 on every flicker of the tekmar reading.
2. **Rate limit.** While the heat pump heats, its setpoint changes at most once every 10 minutes, in every stage (with half a minute of slack; every elapsed time in the automation gets the same half minute, so timings land on the run the simulator expects).
3. **New stage `taper`** between assist and boost: once the room has held and the level has backed the heat pump off by itself (or the room reads over with the level at the bottom of its window), step it down to 2 °F under its reading, holding at least one 15-minute step, then hand to boost and switch it off. A short reading in taper returns to assist without switching the heat pump off.
4. **Recovery** asks for the head's reading + the gap the tekmar sees (at least + 2 °F while the room reads short), instead of setpoint − 1 + offset.
5. **Freeze rest** at setpoint − 3 °F without the learned offset, so it never moves while the room setpoint is constant.
6. **The learned offset no longer places any setpoint.** It is still learned (as in 5.2, in every stage) and decides whether the head's reading can be trusted and when assist may taper.
7. Two new helpers per zone, a new stage option, thirteen new tunables, one tunable removed.

Section 14 lists what changed after the review of 2026-11-30 ([heat_stage_controller_v6_1_review.md](heat_stage_controller_v6_1_review.md)); the rest of this document describes the code after those changes.

**Comfort band, the headline measure.** The room's true temperature against setpoint, simulated with the realistic head over 792 hours of controlled time (every scenario except the fireplace and dinner party, and leaving out the climb or coast after each setpoint change until the room first gets within 1 °F):

| Realistic head, 792 h of controlled time | 5.2 | 6.1 |
|---|---|---|
| **Within ±1 °F** (the target) | 86.5% | **97.1%** |
| Within ±1.5 °F | 97.5% | 99.3% |
| Within ±2 °F | 99.8% | 99.8% |
| More than 1 °F below / above | 11.5% / 2.0% | 0.9% / 1.9% |
| More than 1.5 °F below / above | 1.9% / 0.7% | 0.0% / 0.7% |
| More than 2 °F off | 0.2% | 0.2% |

6.1 holds the 2 °F band (±1 °F) 97% of the time against 87%, by removing nearly all of 5.2's time under it, without going over it more often. Cold weather where the heat pump is needed: 83% → 99%.

Operating totals, all 838 hours, 5.2 → 6.1: heat pump turn-ons 282 → 50, setpoint changes 1910 → 1265, modeled compressor starts 895 → 446, hours reading short 323 → 166, hours 2 °F short 24.0 → 6.2, recovery minutes with the head idle 649 of 1897 → 17 of 471. Costs: hours with the tekmar reading over 77 → 93 (mostly 68.5 to 69 °F true, inside the band; time more than 1 °F over is unchanged) and heat pump energy 117 → 145 full-load hours. In a sustained cold spell assist holds almost around the clock with the floor at its cap and the heat pump modulating; in a 4-hour sensor dropout the room no longer sags.

## 2. Why

- **Assist was an on/off thermostat on top of an inverter.** With the tekmar reporting whole degrees and assist holding the room on the rounding boundary, the heat pump setpoint flipped by 2 °F up to 24 times an hour; in the simulator at 25 °F the compressor started 5.7 times an hour with a median run of 3 minutes. The room sat about 0.5 °F under setpoint, because "satisfied" meant the reading had rounded up to setpoint. Assist ended by switching the heat pump off 20 minutes after the last short reading; with the radiant maxed out it re-armed several times a day (65 turn-ons in a simulated 6-day cold spell). The "heat pump starts" metric in the docs counted only off → heat mode changes, so the cycling inside assist was invisible.
- **The learned offset is the wrong frame for a command.** hass-kumo converts the head's 0.5 °C readings and setpoints with Mitsubishi's uneven tables (`custom_components/kumo/temperature.py`): 67 °F is 19.5 °C, 68 °F is 20.0 °C, 69 °F is 21.0 °C; readings of 19.0 and 19.5 °C both show 67 °F. So the average of (head reading − tekmar reading) shifts with room temperature, and again while the head heats. Recovery's setpoint − 1 + offset was barely above the head's own reading after a drift to 2 °F short (the head idled most of such recoveries). During a dropout the head controls on an internal sensor several degrees off, where an offset-based setpoint is meaningless.
- **The head's real run state cannot be observed**: the Kumo entity's heating/idle status is derived from the setpoint. So 6.1 was judged first on what the controller sends (setpoint changes, reversals, turn-ons) and checked under several head models.

Decisions made along the way (yours): comfort first once in assist; keep the floor at floor + 1 in assist; at most one setpoint change per 10 minutes; no new sensors on the Mitsubishi; the step-down as a separate stage, like release; the loop's memory as a level in the head's frame rather than a trim on an offset; no offset in the freeze rest; no floor-cap gate; overshoot handled by an asymmetric proportional step rather than an override or a faster-learning level; hold off on the night-time re-arming fixes.

## 3. New logic

### 3.1 The heat pump loop in assist

```
heat pump setpoint = round( clamp( level + step,  head reading − 2,  head reading + 2 ) )
step = +0.5 °F if the room reads short (heat_pump_proportional_step),
       −2 °F if it reads over (heat_pump_over_step), else 0
```

The asymmetry is deliberate. After a sag the head runs hard, there is heat in the air still to come when the tekmar reads setpoint, and hass-kumo's table can make the first 1 °F step 1.8 °F on the head. With a symmetric 0.5 °F step the room overshot by 2 °F or more in simulation, because only the level could bring the setpoint down (1 °F per 30 minutes, one change per 10). Learning the level down faster instead made it learn the transient: turn-ons went from 61 to 102-191 and time 2 °F short up, with less benefit. A 2 °F step on the over side matched a "go to the bottom of the window" override, keeps the controller in PI form, and is a tunable.

"Head reading" (`heat_pump_ref` in the YAML) is the head's `current_temperature` as HA shows it, or room reading + offset if it is missing. It is used whether trusted or not: an untrusted reading is the internal sensor the head is then controlling on.

The level (`input_number.hsc_<zone>_hp_level`, °F) moves only while the stage is `assist`, once per run, on the same interval error as the staging integrator:

| Situation | What happens to the level |
|---|---|
| Assist starts (from boost or recovery) | Set to head reading + tekmar gap − 0.5 (`assist_start_bias`) |
| Reading untrusted (dropout) | Set the same way, every run; nothing learned |
| Level more than 1 °F outside the window (frame moved back, or a new helper at 40) | Set the same way |
| Room short (any shortfall counts as 1 °F) | + 1/30 °F per minute (`level_rise_minutes_per_degree` 30), unless already at the top of the window |
| At setpoint | − 1/120 °F per minute (`level_settle_minutes_per_degree` 120), unless at the bottom |
| Over | − 1/30 °F per minute (`level_over_minutes_per_degree` 30), unless at the bottom |
| Taper | Kept (no change) |

Bounded to 40 .. 90 °F on every write (the helper's range). With the room 1 °F short at entry, the first setpoint is about 1 to 1.5 °F above the head's reading, close to 5.2's small call; the difference is that it does not flip off and on.

YAML: step 3 `heat_pump_ref` `packages/heat_stage_controller.yaml:648`, level update `:875`, assist output `:1322`.

### 3.2 Rate limit (script `hsc_set_heat_pump`)

- New optional fields `zone_id` and `min_minutes_between_changes`; every call from the automation passes both, except the radiant-off branch (mode off only).
- A setpoint write is allowed when the heat pump is being turned on in this call, the last-change stamp is 9.5 or more minutes old (10 less half a minute: the stamp is written a few seconds after the run, and without the slack the run 10 minutes later would be refused), or the stamp is in the future (a new `input_datetime` helper starts at a midnight that can be ahead of local time; without this it would block every change until then).
- A write stamps `input_datetime.hsc_<zone>_hp_last_change`; a write that is not allowed is simply not sent and the next run asks again.
- Mode changes are not limited; turning on is still governed by `min_minutes_heat_pump_off` (15).

YAML: `:183`, condition at `:221`.

### 3.3 Taper

- **Entry** (assist → taper): room not short, 20 minutes since the last short reading (`assist_hold_minutes`), reading trusted, and either level − (setpoint + offset) ≤ −1.5 (`taper_start_backoff`), or the room reads over with the level at the bottom of the window (≤ head reading − 2). Setpoint + offset is used as the main reference because it is a slow average. The second condition is in the head's frame, where the anti-windup stops the level: without it, a head reading 0.5 °F or more above setpoint + offset (always the case when the room reads over, and through the coast down after a lowered setpoint) keeps the level from reaching the first.
- **Output**: from `round(clamp(level, reading − 2, reading + 2))` down 1 °F every 15 minutes (`taper_step_minutes`), first step on entry, to `round(head reading − 2)` (`taper_end_below_reading`). Usually one or two steps, and at least one. Floor minimum as in assist.
- **Exit to boost** when `minutes_in_stage ≥ 15 × max(start − end, 1)`: the floor level is raised to the floor reading if below it, the staging integrator restarts at +30, the heat pump is turned off (or rests).
- **Back to assist** on a short reading, level kept. A 2 °F gap goes to recovery.

YAML: taper variables `:924`, transitions `:988` and `:1091` and `:1110`, output `:1351`.

### 3.4 Recovery, freeze rest and the offset

- Recovery setpoint: `round(head reading + max(tekmar gap, 2))` (`recovery_min_lead`) while the room reads 1 °F or more short; `round(head reading + tekmar gap)` once it reads at or over setpoint (recovery lasts at least 15 minutes, so the room can get there first, or the setpoint can be lowered). YAML `:1299`.
- Freeze rest: `round(setpoint − 3)` (`rest_droop`), no offset. YAML `:1384`.
- Offset: learned as before (step 4 unchanged), used for the trust test and the taper gate only.

## 4. Changed logic, before and after

### 4.1 Stage transitions (step 7, first match wins)

| Transition | Revision 5.2 | Revision 6.1 |
|---|---|---|
| → recovery (2 °F shortcut) | From radiant only, release, boost, assist | **Also from taper** |
| taper → assist | — | **New**: room reads short; level kept |
| release → boost | Room reads short | Unchanged |
| radiant only → boost | Integrator ≥ +30; floor level = floor reading | Unchanged |
| recovery → assist | Within 1 °F after 15 min; floor level seeded if no floor minimum was in use | Unchanged, **plus heat pump level seeded** |
| boost → assist | Short, integrator ≥ +60, heat pump may start | Unchanged, **plus heat pump level seeded** |
| assist → boost | Not short, 20 min since last short; floor level raised to floor; integrator +30; heat pump off | **Removed** |
| assist → taper | — | **New**: not short, 20 min since last short, reading trusted, level 1.5 °F under setpoint + offset, or room over with the level at the bottom of the window |
| taper → boost | — | **New**: last step held 15 min (at least one step); floor level raised to floor; integrator +30; heat pump off |
| boost → radiant only, boost → release, release → radiant only | | Unchanged |

The ladder down is now recovery → assist → taper → boost → release → radiant only. The floor-level raise and the +30 carry that happened on assist → boost now happen on taper → boost.

### 4.2 Outputs per stage (step 8)

| Stage | Heat pump, 5.2 | Heat pump, 6.1 | Floor minimum |
|---|---|---|---|
| radiant only, boost, release | Off, or rest at setpoint − 3 + offset below 20 °F (24 h average) | Off, or rest at **setpoint − 3**; rest changes rate limited | Unchanged |
| recovery | Setpoint − 1 + offset | **Head reading + gap, at least + 2 while short**; rate limited | Unchanged (untouched) |
| assist, room short | Head reading + 1 (setpoint + offset if untrusted) | **Level + 0.5, within head reading ± 2** | Unchanged (floor + 1) |
| assist, at setpoint | Head reading − 1 (setpoint + offset − 2 if untrusted) | **Level, within head reading ± 2** | Unchanged (floor + 1) |
| assist, over | Head reading − 1 | **Level − 2, within head reading ± 2** | Unchanged (floor loop, ≤ floor − 1) |
| taper | — | **Stepping down to head reading − 2** | **As assist** |

### 4.3 Other changes to existing steps

| Where | 5.2 | 6.1 |
|---|---|---|
| Step 1, readings | — | `level_entity`, `heat_pump_level` |
| Step 2, devices available | Five stages | **Six** (`taper`); an unknown stage still skips the zone |
| Step 2, radiant off | Turns the heat pump off if the stage was assist or recovery | **Also taper** |
| Step 3 | — | **`heat_pump_ref`**: the head's reading, or room + offset if missing |
| Step 4, offset learning | Every stage, trusted readings | Unchanged; its comment now says it places no setpoint |
| Step 6 | Floor level, staging integrator | **Plus the heat pump level** (assist only), then a re-read; taper variables, the taper gate and the seed |
| Step 8, re-read | Stage, offset, integrator, floor level | **Plus heat pump level** |
| Script `hsc_set_heat_pump` | Writes whenever the setpoint differs | **Rate limit and stamp** |
| Tunables | `assist_call_delta` 1 | **Removed** |

### 4.4 Explicitly unchanged

Boost's floor loop (floor level + nudge, window floor − 2 .. + 2), floor-level learning and settling, the staging integrator (weights, leak, +30/+60, limits), release, radiant only, recovery's entry and exit conditions, `min_minutes_heat_pump_off`, the freeze threshold and hysteresis, triggers, queued mode, the stage and floor-minimum scripts, and offset learning itself.

## 5. Helpers

| Entity | Type | Configuration | On first creation |
|---|---|---|---|
| `input_number.hsc_living_room_hp_level`, `input_number.hsc_den_hp_level` | Number, box | Min 40, max 90, step 0.01, °F | Starts at 40. Read only in assist and taper; assist seeds it on entry, and if a zone is already in assist at deploy the first run sees 40 far outside the window and re-seeds it before building the setpoint. |
| `input_datetime.hsc_living_room_hp_last_change`, `input_datetime.hsc_den_hp_last_change` | Date and time | has_date, has_time | Starts at a midnight, possibly in the future; the script treats a future stamp as "allowed". |
| `input_select.hsc_<zone>_stage` (existing) | Dropdown | **New option `taper`** | Needs the input_select reload (or a restart) before the automation runs. |

No `initial:` values, as with the other helpers. Total helpers: 18 (was 14).

## 6. Tunables (per zone, top of the automation; both zones the same)

| Tunable | Default | Meaning |
|---|---|---|
| `heat_pump_min_minutes_between_changes` | 10 | Rate limit while the heat pump heats |
| `assist_start_bias` | −0.5 | Level seed: head reading + tekmar gap + this |
| `level_rise_minutes_per_degree` | 30 | Level +1 °F per this many minutes while short |
| `level_settle_minutes_per_degree` | 120 | Level −1 °F per this many minutes at setpoint |
| `level_over_minutes_per_degree` | 30 | Level −1 °F per this many minutes while over |
| `heat_pump_proportional_step` | 0.5 | P step up while the room reads short, °F |
| `heat_pump_over_step` | 2 | P step down while the room reads over, °F (asymmetric on purpose) |
| `heat_pump_window_lead`, `heat_pump_window_lag` | 2, 2 | Assist setpoint within this far above and below the head's reading |
| `recovery_min_lead` | 2 | Recovery asks for at least the head's reading + this while the room reads short |
| `taper_start_backoff` | −1.5 | Assist tapers once the level is this far from setpoint + offset (or at the window bottom with the room over) |
| `taper_step_minutes` | 15 | Taper step length, and the hold of the last step |
| `taper_end_below_reading` | 2 | Taper steps down to the head's reading minus this |
| `assist_call_delta` | removed | Was the ± offset from the head's reading in 5.2's assist |

Changed meaning: `assist_hold_minutes` (20) now gates assist → taper; `assist_carry_degree_minutes` (30) is applied on taper → boost; `rest_droop` (3) is now below setpoint on the head's own sensor, without the offset.

## 7. New code in the repo

| File | Status | What it is |
|---|---|---|
| `packages/heat_stage_controller.yaml` | +323 / −52 against 5.2 | Sections 3 to 6 |
| `tools/heat_stage_sim/simulator.py` | Changed | Revision 6.1 port (default), optional realistic head |
| `tools/heat_stage_sim/scenarios.py` | Changed | `this_week`, `diurnal()`, four winter scenarios |
| `tools/heat_stage_sim/heat_pump_eval.py` | New, 126 lines | 5.2 vs 6.1 per scenario under four head models |
| `tools/heat_stage_sim/realism_eval.py` | New, 160 lines | 5.2, 6.1 and 6 against the realistic head: the comfort band, operating totals, and dropouts |
| `tools/heat_stage_sim/winter_report.py` | New, 198 lines | Winter scenarios report and charts |
| `tools/heat_stage_sim/ha_runtime_test.py` | New, 365 lines | Runs the package in a real Home Assistant |
| `tools/heat_stage_sim/make_report.py` | Changed | Runs revision 6.1 with the realistic head for the scenarios doc's charts; the revision-against-revision tables keep their revisions |
| `tools/heat_stage_sim/stage_machine.html`, `control_structure.html` | Changed | Diagram sources, redrawn for 6.1 |
| `docs/images/heat_stage_controller/` | New and regenerated | Four `rev61_*` charts, the scenario 1-10 and steady-state charts for 6.1, both diagrams |

### 7.1 `simulator.py`

- Default revision `"6.1"`. `TRIM_REVISIONS` (6, 6.1) guards the rate limit and the taper stage; `LEVEL_REVISIONS` (6.1) guards the level, the window, reading-relative recovery and taper, and the rest without offset. Revisions 5.2, 5.1, 5 and 4.1 are behavior-identical to the pre-change simulator (checked across every scenario, with and without the realistic head); revision 6 is kept for comparison.
- `set_heat_pump()` ports the script, rate limit included.
- `RoomModel`: the head's own thermostat as class constants (`HEAT_PUMP_START_ERROR` 0.5, `HEAT_PUMP_STOP_ERROR` −1.0, `HEAT_PUMP_INTEGRAL` 0.02), and optional realism, off by default: `MITSUBISHI_TABLE` (hass-kumo's tables, copied as `KUMO_F_TO_C` / `KUMO_C_TO_F`, on readings and setpoints, the head controlling on the real 0.5 °C target), `HEATING_SENSOR_SHIFT` (MHK2 offset shift at full output, lagged 20 minutes), `DROPOUTS` / `DROPOUT_BIAS` (the head on, and reporting, an internal sensor). Set through `simulate(heat_pump_model=...)`.
- Rows gain `heat_pump_reading`, `heat_pump_running`, `heat_pump_level`, `heat_pump_sensor`, `heat_pump_in_dropout`, `heat_pump_setpoint_changes`.
- One experiment switch, off by default and not in the package: `assist_over_to_bottom`, the override the over-side step was compared with.
- Rounding: `round_like_jinja()` uses Python's `round`, which rounds exact halves to even; Home Assistant's `round` filter calls the same function, so the simulator and the YAML agree (an earlier note here said otherwise). The level seed and the dropout re-anchor land on an exact half (whole-degree reading + gap − 0.5), so at setpoint the first command is the reading when it is even and reading − 1 when it is odd; once the level learns it moves off the half.
- Timing: the simulator runs in whole minutes and allows a change at exactly 10; the YAML's half-minute slack makes the house match it.

### 7.2 `scenarios.py`

`this_week` (2026-11-30 forecast at 65 °F), `diurnal()` (low at 06:00, high at 15:00 from per-day lows and highs), and `WINTER_SCENARIOS`: `cold_spell` (6 days at 68 °F, 40s down to lows 21-24, highs 32-35), `cold_return`, `mild_return` (46-55 °F) and `boost_return` (41-49 °F), the returns after two days at 60 °F with 68 °F from 17:00.

### 7.3 `heat_pump_eval.py`, `realism_eval.py`, `winter_report.py`

- `heat_pump_eval.py`: per scenario, 5.2 vs 6.1, leading with what the controller sends (setpoint changes, shortest gap, largest step, reversals, turn-ons), then modeled starts and run length, energy, stage time and the setpoint band, under four guesses at the head's thermostat.
- `realism_eval.py`: for 5.2, 6.1 and 6 under six head conditions, the comfort band first (share of controlled time within ±1, ±1.5 and ±2 °F true, and beyond 1, 1.5 and 2 °F below and above; `controlled_deviations()` and `comfort_band()`), then operating totals over all 838 hours, then dropout cases (1 and 4 hours in assist, 2 hours through recovery; internal sensor 5 °F warm or 3 °F cold).
- `winter_report.py`: stage timelines, per-day stage hours and last-48-hour steady state for the winter scenarios, and the `rev61_*.png` charts (5.2 left, 6.1 right), with the realistic head (`--ideal` for the plain one; matplotlib needed).

### 7.4 `ha_runtime_test.py` (the Home Assistant harness)

**What it does.** Boots Home Assistant in-process from a temporary config directory with a copy of the package and a generated stand-in package, drives the real automation, and checks the result after each run. It tests the YAML and its templates in the installed Home Assistant; the simulator tests the logic.

**Stand-ins**, with the controller's entity IDs: `climate.living_room`, `climate.den`, `climate.<zone>_radiant`, `climate.<zone>_radiant_floor` as `generic_thermostat` entities (an `input_boolean` heater and a template-sensor target each); `sensor.<zone>_radiant_temperature` and the outdoor sensor as template sensors driven by `input_number.t_*` helpers. The head's reading is set directly, which is how dropouts are simulated (a reading far from room + offset).

**Time.** Nothing waits in real time: time-based rules are exercised by back-dating `stage_since`, `last_short` and `hp_last_change`. After every change the harness waits for the automation's own state-triggered runs and the heat pump script (5 s after a mode change) to finish.

**Bootstrap patch.** The pip release of Home Assistant has no frontend and would start in recovery mode; the harness empties `bootstrap.CRITICAL_INTEGRATIONS` and filters `frontend`, `recovery_mode` and `cloud` out of the domains to set up. Unrelated built-in components log import errors at start-up; the harness collects warnings and errors only while the checks run.

**Checks (33):** boost → assist seeds the level at 63 + 1 − 0.5 and sets 64, with the stamp; a change within 10 minutes held back; the level not rising past the top of the window; after 10 minutes clamped to reading + 2; the window following the head's reading; the 2 °F over-side step (level 64, room over: 62); dropout: level re-seeded in the internal sensor's frame, setpoint 73 (the head still heats), offset not learned; reconnect: level re-seeded, setpoint back to 64; no taper with the level 0.5 under setpoint + offset; assist → taper at 1.6 under, first step on entry (62 → 61); taper → assist with the level kept; taper → boost with the heat pump off and the +30 carry; taper → recovery at reading + gap; recovery → assist re-seeding; recovery during a dropout at the internal reading + gap; a level left at 40 (as on deploy) re-seeded while in assist; radiant off in taper; freeze rest at setpoint − 3, turned on without delay, constant when the offset moves, a setpoint raise held back then followed; a future stamp not blocking a change; recovery with the room back at setpoint asking for reading + gap (63 + 0), allowed 9.7 minutes after the last change and held back at 9; recovery 1 °F short at reading + 2; a taper with no step left holding one step, then handing to boost at 14.7 minutes in stage; the level at the window bottom with the room at setpoint not tapering, and with the room over tapering; a disabled zone untouched.

**How to run** (current Home Assistant needs Python 3.14.2+):

```
uv python install 3.14
uv venv -p 3.14 /tmp/havenv && uv pip install -p /tmp/havenv/bin/python homeassistant
/tmp/havenv/bin/python -I tools/heat_stage_sim/ha_runtime_test.py
```

About eight minutes; exit status 1 if a check fails. Run it with `python -u` if the output goes to a file, or the PASS lines are buffered until the end.

**Limits.** The stand-ins do not reproduce Kumo Cloud (latency, its °F/°C conversion, `temperature` empty while off) or the real tekmar; the checks cover controller decisions and writes, not device behavior. Expected values assume the Living Room tunables.

## 8. Validation

- **Comfort band, realistic head**: within ±1 °F 86.5% → 97.1% of controlled time (the same after the review changes); by weather, cold where the heat pump is needed (452 h) 83% → 99%, mild and boost weather (315 h) 92% → 95%, the setback day and raises 87% → 95%. Under the five other head conditions 6.1 was within ±1 °F 94 to 98% of the time, 5.2 72 to 94% (the low end with the wider on/off band). The never-deployed 6 managed 88.8%, with 8.4% more than 1 °F over. In the fireplace and party scenarios, left out of the band, both are within ±1 °F about half the time (47% and 54%), the rest nearly all over.
- **Simulator, realistic head**, 838 hours: the operating totals in section 1. Under the five other head conditions (reading warmer while heating, tighter and wider on/off bands, a slow inverter, the idealized head) 6.1 had the least time 2 °F short in every case (6.1 to 7.6 hours, against 7.7 to 130 for 5.2) and fewer turn-ons than 5.2 in every case. No two setpoint changes closer than 10 minutes in any run.
- **Winter scenarios, realistic head**: cold spell 65 → 9 turn-ons, and the last two days 99% in assist with no turn-ons (5.2: 28); cold return 43 → 3; mild return 11 → 4, radiant only by 12:46 the next day; boost return 13 → 5, radiant only by 18:25.
- **Scenarios 1 to 10, realistic head**: 6.1 reads setpoint more often than 5.2 in nine and the same in quiet 45 °F (which neither needs the heat pump for), with fewer or equal turn-ons in every one; the peak room temperature while the heat pump runs is within 1 °F of setpoint outside the setback returns.
- **Dropouts**: 4 hours in assist with the internal sensor 5 °F warm, 259 → 0 minutes 2 °F short; 2 hours through recovery, 221 → 71.
- **Earlier revisions** in the simulator: behavior-identical to before.
- **Home Assistant 2026.11.3**: `check_config` clean; runtime harness 33/33, no warnings.
- **Not validated**: anything about the real head, Kumo Cloud or the real tekmar.

## 9. Risks and review notes

Most important first.

1. **The real head is a guess.** Nobody has seen how it behaves with a setpoint held within a degree or two of its reading for hours. If it cycles at its own thermostat anyway, 6.1 still sends far fewer commands, but the compressor benefit would be smaller than simulated.
2. **Kumo echo.** If the entity reports back a different °F value from the one written, the script resends every 10 minutes (capped by the rate limit, but constant writes). Check the first day.
3. **The window.** ±2 °F around the head's reading caps what assist can ask. In simulation that was enough down to the 21 °F lows; a level sitting at the top of the window for long stretches would say otherwise (`heat_pump_window_lead`).
4. **The taper gate uses the offset.** An offset error moves when taper starts, and a premature taper hands back to assist on the next short reading; but it is the one place the offset still matters. With the head reading 0.5 °F or more above setpoint + offset and the room at setpoint, the level cannot reach the gate and assist stays armed (1.4% of assist time in simulation); with the room reading over, the window-bottom condition covers it.
5. **More heat pump energy and more time reading over** than 5.2 (comfort first in assist): +24% energy, 93 hours reading over against 77; but time more than 1 °F over true is unchanged (1.9% against 2.0% of controlled time), so the extra is inside the band. Knobs: `heat_pump_over_step` (the overshoot), `heat_pump_proportional_step`, `level_rise_minutes_per_degree`, `level_settle_minutes_per_degree`.
6. **Slow swing in steady cold**: about ±0.75 °F every few hours in the model.
7. **Assist stays armed overnight** after a return from away in mild weather, the heat pump mostly idling while the floor climbs back.
8. **Night-time re-arming in mild weather**, unchanged from 5.2 (staging thresholds; deferred).
9. **Rate-limited recovery**: a change the controller wants while the heat pump already heats waits up to 10 minutes: a setpoint raise at the wall; the first recovery setpoint when recovery starts from assist or taper (in scenario 8, 12 minutes 2 °F short, because assist had moved the setpoint a minute before the raise turned into recovery); the first setpoint after a freeze rest whose setpoint changed recently. Kept, per the one-change-per-10-minutes rule; exempting the first recovery command is a one-line change if wanted.
10. **Rollback** needs the stage set to something 5.2 knows (`boost`) if it is `taper`.
11. **Dropout detection depends on the offset**: a dropout whose internal reading happens to be within 3 °F of room + offset is not detected; the commands still follow what the head reads, so the effect is that the level keeps learning in that frame.

## 10. Deploy, rollback, watch

**Deploy** (from 5.2)
1. Pull the branch on the Home Assistant host.
2. Restart Home Assistant (new helpers, a new stage option, a changed script and automation). Without a restart: reload input numbers, input date/times and input selects, then scripts, then automations.
3. Confirm `input_number.hsc_<zone>_hp_level`, `input_datetime.hsc_<zone>_hp_last_change` and the `taper` option exist. Nothing needs setting by hand.

Before deploying, look at the Living Room's learned offset, `input_number.hsc_living_room_hp_offset`. With the freeze rest at setpoint − 3 on the head's own sensor, an offset of about −1.5 °F means the resting head starts heating about 2 °F short on the tekmar, together with recovery; more negative than about −2 °F, it would start heating 1 °F short, during boost or radiant only (gentle help, not harm). The 5.2 rest setpoint of 61 with the radiant at 65 suggests an offset between about −1.5 and −0.5.

**Rollback to 5.2**: if a zone is in `taper`, set its stage to `boost`; check out the 5.2 package; reload. The new helpers can stay.

**Watch**
- Mitsubishi setpoint history: at most 6 changes an hour, typically 1 or 2. Constant changes every 10 minutes point to the Kumo echo (9.2).
- `hsc_<zone>_hp_level` against the head's reading: where assist settles; whether it sits at a window edge.
- How often taper hands back to assist, and how long assist stays armed with the heat pump idle.
- Tuning first: `level_settle_minutes_per_degree` (raise if the heat pump backs off too soon), `level_rise_minutes_per_degree` (lower if the room sits short), `taper_start_backoff` (toward −1 if assist lingers).

## 11. Open items

- Night-time re-arming in mild weather (9.8): more patience before arming the heat pump in mild weather, or holding boost through the afternoon instead of releasing at midday.
- The tekmar's behavior near its floor cap has not been observed.
- The earlier open items in the design doc, section 12, still apply.

## 12. Revision 6 (on the branch, never deployed)

Revision 6 had the same stages, rate limit and taper, but built the heat pump setpoint on setpoint + learned offset (frozen in assist and taper) + a trim, set recovery at setpoint − 1 + offset and the rest at setpoint − 3 + offset. Your point that the offset drifts (the hass-kumo tables, and the shift while heating) led to 6.1. With the realistic head revision 6 spent 9.5 hours 2 °F short against 6.1's 6.2, left the head idle for 170 of 654 recovery minutes (6.1: 17 of 471), and in the 4-hour warm dropout spent 240 minutes 2 °F short (6.1: none). Its commits remain in the branch history; the simulator still runs it (`revision="6"`) for comparison.

## 13. Review checklist

Line numbers are for the commit that applies the review changes (section 14).

- [ ] Helpers: `packages/heat_stage_controller.yaml:28` and `:37` (stage option), `:50` and `:62` (last-change stamps), `:94` and `:127` (level)
- [ ] Rate limit in `hsc_set_heat_pump`: `:183`, condition `:221`
- [ ] Tunables: `:418` (Living Room), Den block after it
- [ ] Level read: `:496`, `:515`
- [ ] Stage list and radiant-off branch: `:522`, `:548`
- [ ] `heat_pump_ref`: `:648`
- [ ] Offset learning comment (logic unchanged): `:727`
- [ ] Level update, taper variables, gate and seed: `:875`, `:924`
- [ ] Transitions: shortcut `:970`, taper → assist `:988`, level seeding `:1059` and `:1080`, assist → taper `:1091`, taper → boost `:1110`
- [ ] Floor minimum in assist and taper: `:1241`
- [ ] Heat pump outputs: `:1292` onward (recovery `:1299`, assist `:1322`, taper `:1351`, rest `:1384`)
- [ ] Simulator parity: `tools/heat_stage_sim/simulator.py`, search `LEVEL_REVISIONS`
- [ ] Runtime harness: `tools/heat_stage_sim/ha_runtime_test.py`
- [ ] Docs: design doc sections 5, 8, 10, 11, 12 (revision 6.1) and 13; scenarios doc "Revision 6.1" section and diagrams

## 14. Changes after the review (2026-11-30)

The review ([heat_stage_controller_v6_1_review.md](heat_stage_controller_v6_1_review.md), line numbers for commit `835979a`) found no defects in the stage machine or the simulator port, and four places where 6.1 behaved differently from its description. What was done:

| Item | Outcome |
|---|---|
| 1.1 Taper often zero-length | **Fixed.** At least one 15-minute step (`[taper_start − taper_end, 1] | max`), YAML and simulator. In simulation 48 of 63 tapers had lasted one run. |
| 1.2 Taper gate and anti-windup in different frames | **Fixed for the room reading over.** Assist also tapers when the room reads over and the level is at the bottom of the window. Doing the same with the room at setpoint was simulated and rejected: it tapered too early after a setpoint raise (scenario 8 within ±1 °F 94.5% → 84.2%). Effect: the setback coast-down in scenario 3 no longer keeps assist armed for 5.5 hours (taper 20 minutes after the setback). With the room at setpoint and the head reading high, assist can still stay armed (1.4% of assist time, the heat pump idle at reading − 2); left as is. |
| 1.3 10-minute limit acting as 15 | **Fixed.** Half a minute of slack in the script's comparison, and on every elapsed time in the automation (minutes in stage, since the last short reading, heat pump off), so taper and release steps also land on time. Release steps were 35 minutes in 5.2 for the same reason; they are now 30, as simulated. |
| 1.4 Recovery's minimum lead | **Fixed.** At least reading + 2 only while the room reads short; reading + gap once it reads at or over setpoint. Comment and design doc corrected. |
| 2.1 Freeze rest against the recovery threshold | **Description corrected.** With an offset near −1.5 the resting head comes in about level with the recovery threshold, not below it. Check the Living Room's learned offset before deploying (section 10). |
| 2.2 Rounding of exact halves | **Note corrected** (7.1): both round halves to even. The seed-on-a-half effect is documented, not changed. |
| 2.3 Other cases that wait for the rate limit | **Documented** (risk 9, design doc section 8), not changed: scenario 8 now shows it, 12 minutes 2 °F short. |
| 2.4 `hsc_set_stage` description | **Fixed** (lists `taper`). The branch name in this document is correct: the work is on `claude/heat-pump-modulation-options-d6mzrl`; the review was written on its own branch on top of it. |

Results, realistic head, before → after the changes: within ±1 °F 97.1% → 97.1%, more than 1 °F below 1.0% → 0.9%; turn-ons 55 → 50; setpoint changes 1264 → 1265; hours reading over 100 → 93; hours 2 °F short 6.1 → 6.2. Per scenario the comfort band moved by about a point or less, except scenario 6 (77% → 80%). The Home Assistant harness gained 7 checks for these changes (33/33).
