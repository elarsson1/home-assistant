# Heat stage controller revision 6: hand-off for review

Branch `claude/heat-pump-modulation-options-d6mzrl`, based on revision 5.2 (commit `07b1116`). **Not deployed.** Validated in the simulator and by running the package itself in Home Assistant 2026.11.3 with stand-in entities (section 8). The design doc ([heat_stage_controller_design.md](heat_stage_controller_design.md)) and scenarios doc are updated for revision 6; this document is the review guide: what is new, what changed against 5.2, the new helpers, the new code, and what I would look at hardest.

Contents: 1 Summary · 2 Why · 3 New logic · 4 Changed logic, before and after · 5 Helpers · 6 Tunables · 7 New code in the repo · 8 Validation · 9 Risks and review notes · 10 Deploy, rollback, watch · 11 Open items · 12 Review checklist

## 1. Summary

Revision 6 changes only how the controller runs the heat pump. Boost, release, radiant only, the floor loop, the learned level and the staging thresholds are unchanged.

1. **Assist runs the heat pump on a PI loop of its own.** Setpoint = room setpoint + learned offset + trim (I), ± 0.5 °F while the room reads short or over (P). The trim integrates the room error slowly. Up to 5.2 assist flipped the setpoint between the head's own reading + 1 and − 1 on every flicker of the tekmar reading.
2. **Rate limit.** While the heat pump heats, its setpoint changes at most once every 10 minutes, in every stage.
3. **New stage `taper`** between assist and boost: once the room has held and the trim has backed the heat pump off by itself, step the heat pump down one more degree, then hand to boost and switch it off. A short reading in taper returns to assist without switching the heat pump off.
4. **The learned offset is frozen in assist and taper**, so the trim is the only thing moving the heat pump setpoint there.
5. Two new helpers per zone, a new stage option, eleven new tunables, one tunable removed.

Simulated effect over 838 hours of scenarios, 5.2 → 6: heat pump turn-ons 236 → 32, setpoint changes 3640 → 1337, modeled compressor starts 1635 → 306, hours the room reads short 304 → 171, hours 2 °F short 11.8 → 7.0; costs: hours reading over 71 → 106 and heat pump energy 120 → 147 full-load hours. In a sustained cold spell assist now holds around the clock with the floor at its cap and the heat pump modulating.

## 2. Why

- Assist was an on/off thermostat on top of an inverter. With the tekmar reporting whole degrees and assist holding the room on the rounding boundary, the heat pump setpoint flipped by 2 °F up to 24 times an hour. In the simulator at a steady 25 °F the compressor started 5.7 times an hour with a median run of 3 minutes.
- The room sat about 0.5 °F under setpoint in assist, because "satisfied" meant the reading had rounded up to setpoint.
- Assist ended by switching the heat pump off 20 minutes after the last short reading. With the radiant maxed out the room sagged and assist re-armed: in the simulated cold spell, 42 turn-ons in 6 days.
- The design's "heat pump starts" metric counted only off → heat mode changes, so the cycling inside assist was invisible in the earlier tables.

Decisions made along the way (yours): comfort first once in assist ("by the time we reach assist, we need the heat pump"); keep the floor at floor + 1 in assist; at most one setpoint change per 10 minutes; no new sensors on the Mitsubishi; the step-down as a separate stage, like release; no floor-cap gate, taper on the trim at −1.5 instead; hold off on the night-time re-arming fixes.

## 3. New logic

### 3.1 Heat pump PI loop in assist

```
heat pump setpoint = round( room setpoint + learned offset + trim + nudge )
nudge = +0.5 °F if the room reads short, −0.5 °F if it reads over, else 0      (trim_proportional_step)
```

The trim (`input_number.hsc_<zone>_hp_trim`, °F) moves only while the stage is `assist`, once per run, on the same interval error as the staging integrator (the error that applied over the minutes since the last run):

| Interval error | Trim change per minute | Tunable |
|---|---|---|
| ≥ 1 (short; anything over 1 counts as 1) | + 1/30 °F | `trim_rise_minutes_per_degree` 30 |
| 0 (at setpoint) | − 1/120 °F | `trim_settle_minutes_per_degree` 120 |
| ≤ −1 (over) | − 1/30 °F | `trim_over_minutes_per_degree` 30 |

- Clamped to `trim_min` −3 .. `trim_max` +2 on every write and on every read (the helper itself allows −5 .. +5).
- Set to `assist_start_trim` (0) when assist starts from boost or from recovery. Not reset when assist resumes from taper.
- With a fresh trim and the room 1 °F short, the setpoint is setpoint + offset + 0.5, which is about a degree above the head's own reading: the same small call as 5.2. The difference is that it does not flip off and on with the reading.
- The head's own reading is no longer used to place the setpoint in assist. (It is still read, for offset learning outside assist and taper.)
- At the extremes: trim −3 with the room over gives setpoint + offset − 3.5, the head satisfied but still in heat mode; trim +2 with the room short gives setpoint + offset + 2.5.

YAML: trim update `packages/heat_stage_controller.yaml:849`, assist output `:1237`.

### 3.2 Rate limit (script `hsc_set_heat_pump`)

- New optional fields `zone_id` and `min_minutes_between_changes`. Every call from the automation passes both, except the radiant-off branch, which only turns the heat pump off.
- A setpoint write is allowed when (a) the heat pump is being turned on in this call, or (b) the last change stamp is 10 or more minutes old, or (c) the stamp is in the future. (A brand-new `input_datetime` helper starts at a midnight that can be hours ahead of local time, depending on the Home Assistant version and time zone; the runtime test caught this, and without (c) it would block every change until then.)
- When a write happens, `input_datetime.hsc_<zone>_hp_last_change` is stamped.
- A write that is not allowed is simply not sent; the next run asks again.
- Mode changes (off → heat, heat → off) are not limited by this; turning on is still governed by `min_minutes_heat_pump_off` (15) in the automation.
- Applies in every stage: recovery and the freeze rest are limited too.

YAML: `packages/heat_stage_controller.yaml:183` (script), `:218` (the condition).

### 3.3 Taper stage

- **Entry** (assist → taper): room not short, 20 minutes since it last read short (`assist_hold_minutes`), and trim ≤ −1.5 (`taper_start_trim`).
- **Output**: heat pump setpoint steps from `round(setpoint + offset + trim)` down 1 °F every 15 minutes (`taper_step_minutes`), first step on entry, to `round(setpoint + offset − 2.5)` (`taper_end_trim`). With the entry condition that is usually one step. Floor minimum as in assist (floor + 1 unless the room reads over). The trim does not move.
- **Exit to boost**: when `minutes_in_stage ≥ 15 × (start − end)`, i.e. the last step has been held one step. The level is raised to the floor reading if below it, the staging integrator restarts at +30 (`assist_carry_degree_minutes`), and the heat pump is turned off (or rests, in freeze-risk weather).
- **Back to assist**: the room reads short. The trim is kept, the heat pump stays in heat mode.
- **Shortcut**: a 2 °F gap goes to recovery from taper too.
- If the setpoint start is already at the end value (rounding), taper exits on the next run.

YAML: taper variables `:878`, taper → assist `:914`, assist → taper `:1017`, taper → boost `:1036`, taper output `:1259`.

### 3.4 Offset frozen in assist and taper

Step 4 now also requires `stage not in ['assist', 'taper']` before blending a trusted heat pump reading into the offset (`:709`). Reason: the offset is part of the assist setpoint; letting it drift under the trim would give two integrators acting on one output, and if the head's reading shifts while it heats (stratification near a ceiling cassette), the offset could feed back into the command.

## 4. Changed logic, before and after

### 4.1 Stage transitions (step 7, first match wins)

| Transition | Revision 5.2 | Revision 6 |
|---|---|---|
| → recovery (2 °F shortcut) | From radiant only, release, boost, assist | **Also from taper** |
| taper → assist | — | **New**: room reads short; trim kept |
| release → boost | Room reads short | Unchanged |
| radiant only → boost | Integrator ≥ +30; level = floor reading | Unchanged |
| recovery → assist | Within 1 °F after 15 min; level seeded if no floor minimum was in use | Unchanged, **plus trim set to 0** |
| boost → assist | Short, integrator ≥ +60, heat pump may start | Unchanged, **plus trim set to 0** |
| assist → boost | Not short, 20 min since last short; level raised to floor; integrator +30; heat pump off | **Removed** |
| assist → taper | — | **New**: not short, 20 min since last short, trim ≤ −1.5 |
| taper → boost | — | **New**: last step held 15 min; level raised to floor; integrator +30; heat pump off |
| boost → radiant only | 3 h not short and room over or floor above level | Unchanged |
| boost → release | 3 h not short | Unchanged |
| release → radiant only | Last step held, or room over | Unchanged |

Net effect on the ladder: down is now recovery → assist → taper → boost → release → radiant only. The level raise and the +30 carry that used to happen on assist → boost now happen on taper → boost.

### 4.2 Outputs per stage (step 8)

| Stage | Heat pump, 5.2 | Heat pump, 6 | Floor minimum, 5.2 | Floor minimum, 6 |
|---|---|---|---|---|
| radiant only, boost, release | Off, or rest at setpoint − 3 + offset below 20 °F (24 h avg) | Same, **rest setpoint rate limited** | As before | Unchanged |
| recovery | Setpoint − 1 + offset | Same, **rate limited** (a change made while the heat pump already heats can wait up to 10 min) | Untouched | Unchanged |
| assist, room short | Head reading + 1 (fallback setpoint + offset if reading untrusted) | **Setpoint + offset + trim + 0.5** | Floor + 1, under cap | Unchanged |
| assist, at setpoint | Head reading − 1 (fallback setpoint + offset − 2) | **Setpoint + offset + trim** | Floor + 1 | Unchanged |
| assist, room over | Head reading − 1 | **Setpoint + offset + trim − 0.5** | Floor loop rule (≤ floor − 1) | Unchanged |
| taper | — | **Stepping down to setpoint + offset − 2.5** | — | **Same as assist** |

### 4.3 Other changes to existing steps

| Where | 5.2 | 6 |
|---|---|---|
| Step 1, readings | — | Reads and clamps `heat_pump_trim`; `trim_entity` added |
| Step 2, devices available | Stage must be one of five | **Six** (adds `taper`); an unknown stage still skips the zone |
| Step 2, radiant thermostat off | Turns the heat pump off if the stage was assist or recovery | **Also taper** |
| Step 4, offset learning | Every stage | **Not in assist or taper** |
| Step 6 | Level and staging integrator | **Plus the trim update** (assist only), then a re-read |
| Step 8, re-read | Stage, offset, integrator, level | **Plus trim** |
| Script `hsc_set_heat_pump` | Writes whenever the setpoint differs | **Rate limit and stamp** (3.2) |
| Tunables | `assist_call_delta` 1 | **Removed** (unused) |

### 4.4 Explicitly unchanged

Boost's floor loop (level + nudge, window floor − 2 .. + 2), level learning rules and settling, the staging integrator (weights, leak, thresholds +30/+60, limits), release, radiant only, recovery entry and exit conditions, `min_minutes_heat_pump_off`, freeze threshold and hysteresis, triggers, queued mode, the stage and floor-minimum scripts.

## 5. Helpers

| Entity | Type | Configuration | On first creation |
|---|---|---|---|
| `input_number.hsc_living_room_hp_trim`, `input_number.hsc_den_hp_trim` | Number, box | Min −5, max 5, step 0.01, °F | Starts at its minimum (−5); the controller clamps to −3 and overwrites it with 0 whenever assist starts. Only read in assist and taper. |
| `input_datetime.hsc_living_room_hp_last_change`, `input_datetime.hsc_den_hp_last_change` | Date and time | has_date, has_time | Starts at a midnight, possibly in the future; the script treats a future stamp as "allowed". |
| `input_select.hsc_<zone>_stage` (existing) | Dropdown | **New option `taper`** | Needs the input_select reload (or a restart) before the automation runs, or the stage write fails. |

No `initial:` values, as with the other helpers, so values persist across restarts. Total helpers: 18 (was 14).

## 6. Tunables (per zone, top of the automation)

| Tunable | Default | Meaning |
|---|---|---|
| `heat_pump_min_minutes_between_changes` | 10 | Rate limit while the heat pump heats |
| `assist_start_trim` | 0 | Trim when assist starts |
| `trim_rise_minutes_per_degree` | 30 | Trim +1 °F per this many minutes while short |
| `trim_settle_minutes_per_degree` | 120 | Trim −1 °F per this many minutes at setpoint |
| `trim_over_minutes_per_degree` | 30 | Trim −1 °F per this many minutes while over |
| `trim_proportional_step` | 0.5 | P nudge, °F |
| `trim_min`, `trim_max` | −3, 2 | Trim limits |
| `taper_start_trim` | −1.5 | Assist tapers only at or below this trim |
| `taper_step_minutes` | 15 | Taper step length, and the hold of the last step |
| `taper_end_trim` | −2.5 | Where taper stops stepping (setpoint + offset + this) |
| `assist_call_delta` | removed | Was the ± offset from the head's reading |

`assist_hold_minutes` (20) and `assist_carry_degree_minutes` (30) keep their values; the first now gates assist → taper, the second is applied on taper → boost. Den and Living Room use the same values.

## 7. New code in the repo

| File | Status | What it is |
|---|---|---|
| `packages/heat_stage_controller.yaml` | Changed (+252/−47 against 5.2) | Sections 3 to 6 |
| `tools/heat_stage_sim/simulator.py` | Changed | Revision 6 port and room-model knobs |
| `tools/heat_stage_sim/scenarios.py` | Changed | `this_week`, `diurnal()`, four winter scenarios |
| `tools/heat_stage_sim/heat_pump_eval.py` | New, 126 lines | 5.2 vs 6 comparison under four head models |
| `tools/heat_stage_sim/winter_report.py` | New, 193 lines | Winter scenarios report and charts |
| `tools/heat_stage_sim/ha_runtime_test.py` | New, 306 lines | Runs the package in a real Home Assistant |
| `tools/heat_stage_sim/make_report.py` | Changed, 9 lines | Pinned to revision 5.2 (its charts describe 5.2) |
| `tools/heat_stage_sim/stage_machine.html`, `control_structure.html` | Changed | Diagram sources, redrawn for revision 6 |
| `docs/images/heat_stage_controller/*.png` | New and regenerated | Four `rev6_*` charts, both diagrams |

### 7.1 `simulator.py`

- `HeatStageController` default revision is now `"6"`; `TRIM_REVISIONS = ("6",)` guards every new rule, so 5.2, 5.1, 5 and 4.1 still run their own logic. I checked that all four give bit-identical results to the pre-change simulator across every scenario.
- New state: `heat_pump_trim`, `heat_pump_last_change_minute` (the two helpers).
- New method `set_heat_pump()` ports the script, including the rate limit; earlier revisions bypass it.
- Step 4 offset freeze, step 6 trim, step 7 taper transitions and seeding, step 8 assist and taper outputs, mirroring the YAML.
- `RoomModel`: the head's own thermostat is now three class constants (`HEAT_PUMP_START_ERROR` 0.5, `HEAT_PUMP_STOP_ERROR` −1.0, `HEAT_PUMP_INTEGRAL` 0.02) that `simulate(heat_pump_model=...)` can override; counters for setpoint changes and modeled compressor starts; rows gain `heat_pump_reading`, `heat_pump_running`, `heat_pump_trim`, `heat_pump_setpoint_changes`.
- One known difference from the YAML, pre-existing: Python rounds exact halves to even, Jinja's `round` rounds them up, so the two can differ by 1 °F on an exact .5.

### 7.2 `scenarios.py`

- `this_week`: the forecast for 2026-11-30 at 65 °F (lows to 31 °F).
- `diurnal(minute, start_hour, days)`: outdoor temperature with the low at 06:00 and the high at 15:00 from a list of (low, high) per day.
- `WINTER_SCENARIOS`: `cold_spell` (6 days at 68 °F, 40s down to lows 21-24 °F and highs 32-35 °F), `cold_return`, `mild_return` (46-55 °F) and `boost_return` (41-49 °F), each with two days at 60 °F before a return to 68 °F at 17:00.

### 7.3 `heat_pump_eval.py`

Runs every scenario, `this_week` and a steady 25-40 °F sweep for 5.2 and 6 under four head models (as modeled, tighter band, wider band, slow inverter), and prints per case: reads short/over/2 °F short, true-temperature mean and spread, setpoint changes per hour, the shortest gap between changes and the largest step, call/satisfied reversals, turn-ons, modeled compressor starts and median run, full-load hours, stage changes, hours in assist and taper, and the band of heat pump setpoints relative to the room setpoint. It leads with what the controller sends, because the head's real run state cannot be observed. `heat_pump_metrics()` is reused by the winter report.

### 7.4 `winter_report.py`

Runs the four winter scenarios for 5.2 and 6, prints stage timelines, stage hours per day, the last time in assist/recovery/boost, and steady-state numbers over the last 48 hours of the cold scenarios; writes `docs/images/heat_stage_controller/rev6_<scenario>.png` (5.2 left, 6 right: room and outdoor; floor and floor minimum with the cap; heat pump output and its setpoint relative to the room setpoint; stage background). Needs matplotlib for the charts; `--no-figures` skips them.

### 7.5 `ha_runtime_test.py` (the Home Assistant harness)

**What it does.** Boots Home Assistant in-process from a temporary config directory containing a copy of the package and a generated stand-in package, then drives the real automation and checks the results after each run. It tests the YAML and its templates in the installed Home Assistant version; the simulator tests the logic.

**Stand-ins**, with the controller's real entity IDs:
- `climate.living_room`, `climate.den` (the heads), `climate.<zone>_radiant`, `climate.<zone>_radiant_floor`: `generic_thermostat` entities, each with an `input_boolean` heater and a template-sensor target, so mode, setpoint, `current_temperature` and `max_temp` behave like real climate entities.
- `sensor.<zone>_radiant_temperature`, `sensor.outside_gw3000b_outdoor_temp_24h_average`: template sensors driven by `input_number.t_*` helpers the test sets.

**How time is handled.** Nothing waits in real time. Rules that depend on time are exercised by back-dating the helper timestamps (`stage_since`, `last_short`, `hp_last_change`) before a run. After every change the harness waits for the automation's own state-triggered runs and the heat pump script (which waits 5 s after a mode change) to finish, so manual triggers do not race them.

**Bootstrap patch.** The pip release of Home Assistant has no frontend, and without it bootstrap falls into recovery mode. The harness empties `bootstrap.CRITICAL_INTEGRATIONS` and filters `frontend`, `recovery_mode` and `cloud` out of the domains to set up. Unrelated built-in components still log import errors at start-up (ffmpeg, numpy and so on); those are outside the package and the harness ignores them.

**Checks (18):** boost → assist and the first setpoint (65 − 1 + 0 + 0.5); the change stamp; a change within 10 minutes held back; allowed after 10; offset frozen in assist; no taper with the trim at 0.5 or at −1.2; assist → taper with the first step on entry; taper → assist with the trim kept; taper → boost with the heat pump off and the +30 carry; taper → recovery on a 2 °F gap; recovery → assist with the trim reset; radiant off in taper turns the heat pump off; freeze rest turned on without delay, its setpoint raise held back, then followed after 10 minutes; a future stamp does not block a change; a disabled zone (Den) is untouched. It also collects any warning or error logged while the checks run; there were none.

**How to run.**

```
uv python install 3.14            # current Home Assistant needs Python 3.14.2 or later
uv venv -p 3.14 /tmp/havenv && uv pip install -p /tmp/havenv/bin/python homeassistant
/tmp/havenv/bin/python -I tools/heat_stage_sim/ha_runtime_test.py
```

About four minutes; exit status 1 if a check fails.

**Limits.** The stand-ins do not reproduce Kumo Cloud (latency, °F/°C conversion, `temperature` being empty while off), the real tekmar's floor loop, or sensor dropouts; the checks cover controller decisions and writes, not device behavior. The check list is specific to the Living Room tunables; a tunable change can need new expected values.

## 8. Validation

- **Simulator**, 838 hours: the ten scenarios, `this_week`, steady 25-40 °F, the four winter scenarios; results in the design doc, section 12, and in the summary above. Under all four head models revision 6 had fewer turn-ons, setpoint changes and modeled starts and less time short; the cost was more time over and more heat pump energy in each. No two setpoint changes closer than 10 minutes in any run.
- **Earlier revisions**: bit-identical to the pre-change simulator.
- **Home Assistant config check** (`hass --script check_config`) on 2026.11.3: no errors.
- **Runtime test**: 18/18 on 2026.11.3 with no warnings; an earlier version passed 17/17 on 2026.2.3.
- **Not validated**: anything about the real head, Kumo Cloud or the real tekmar (section 9).

## 9. Risks and review notes

Things I would look at hardest, most important first.

1. **The real head is a guess.** The Kumo entity's heating/idle status is derived from the setpoint, so nobody has seen how the head behaves with a setpoint held within a degree of its reading for hours. If it cycles at its own thermostat anyway, revision 6 still sends far fewer commands, but the compressor benefit would be smaller than simulated.
2. **Kumo echo.** The unit works in 0.5 °C steps. If the entity reports back a different °F value from the one written, the script sees a difference and resends every 10 minutes. The rate limit caps it at 6 an hour, but it would show as constant writes. Worth checking the first day.
3. **More heat pump energy and more time reading over** (106 vs 71 h in simulation). This is the comfort-first choice in assist; the knobs are `trim_proportional_step`, `trim_rise_minutes_per_degree` and `trim_settle_minutes_per_degree`.
4. **Slow swing in steady cold.** About ±0.75 °F every 3 to 4 hours in the model: the limit of a loop on whole-degree readings with a 10-minute rate limit.
5. **Assist stays armed longer** after a return from away in mild weather (overnight while the floor climbs back 10 °F). The heat pump runs about a fifth of its output then, and holds the room better than 5.2 (short 23% against 52%).
6. **Night-time re-arming in mild weather**, unchanged from 5.2 but still there: after radiant only at midday, boost restarts from the floor reading in the evening and the heat pump is re-armed for short runs. Deferred at your request.
7. **Rate-limited recovery.** A setpoint raise made while the heat pump is already heating (assist, taper, or the freeze rest) reaches it up to 10 minutes later.
8. **Deploying while a zone is in assist** starts the trim at −3 (helper minimum, clamped), so the heat pump is asked for 3 °F under setpoint + offset until the trim climbs, about 2 °F an hour while short. Safe but slow; avoided by deploying from another stage or setting the trim to 0.
9. **Rollback** needs the stage set to something 5.2 knows (`boost`) first; 5.2 skips a zone in `taper`.
10. **Taper length depends on rounding**: usually one 15-minute step, occasionally none (exits on the next run).
11. `minutes_since_last_run` is shared by both zones (automation-level `last_triggered`), as in 5.2: a run triggered by one zone splits the other zone's interval, but every minute is still counted once, so the trim's total movement over time is right.

## 10. Deploy, rollback, watch

**Deploy**
1. Check neither zone is in `assist` or `recovery` (both were in radiant only on 2026-11-30).
2. Pull the branch on the Home Assistant host.
3. Restart Home Assistant (new helpers, a new stage option, a changed script and automation). Without a restart: reload input numbers, input date/times and input selects, then scripts, then automations.
4. Confirm `input_number.hsc_<zone>_hp_trim`, `input_datetime.hsc_<zone>_hp_last_change` and the `taper` option exist.

**Rollback to 5.2**: set both stage helpers to `boost`, check out the 5.2 package, reload. The new helpers can stay.

**Watch**
- Mitsubishi setpoint history: at most 6 changes an hour, typically 1 or 2. Constant changes every 10 minutes would point to the Kumo echo (9.2).
- `hsc_<zone>_hp_trim`: where assist settles; whether it sits at a limit.
- How often taper hands back to assist (taper fails) and how long assist stays armed with the heat pump idle.
- Tuning first: `trim_settle_minutes_per_degree` (raise if the heat pump backs off too soon), `trim_rise_minutes_per_degree` (lower if the room sits short), `taper_start_trim` (toward −1 if assist lingers).

## 11. Open items

- The night-time re-arming in mild weather (9.6): options discussed were more patience before arming the heat pump in mild weather, or holding boost through the afternoon instead of releasing at midday.
- The tekmar's behavior near its floor cap has not been observed (it matters less now that taper does not depend on it).
- The earlier open items in the design doc, section 12, still apply.

## 12. Review checklist

Line numbers are for the commit that adds this document.

- [ ] Helpers: `packages/heat_stage_controller.yaml:28` (stage option), `:50` and `:62` (last-change stamps), `:94` and `:127` (trim)
- [ ] Rate limit in `hsc_set_heat_pump`: `:183`, condition at `:218`
- [ ] Tunables: `:406` (Living Room), Den block after it
- [ ] Trim read and clamp: `:480` and the step 1 variables below it
- [ ] Stage list and radiant-off branch: `:507`, `:533`
- [ ] Offset freeze: `:709`
- [ ] Trim update and taper variables: `:849`, `:878`
- [ ] Transitions: shortcut `:896`, taper → assist `:914`, trim seeding `:985` and `:1006`, assist → taper `:1017`, taper → boost `:1036`
- [ ] Floor minimum in assist and taper: `:1168`
- [ ] Heat pump outputs: assist `:1237`, taper `:1259`, recovery and rest calls passing the rate limit
- [ ] Simulator parity: `tools/heat_stage_sim/simulator.py`, search for `TRIM_REVISIONS`
- [ ] Runtime harness: `tools/heat_stage_sim/ha_runtime_test.py`
- [ ] Docs: design doc sections 5, 8, 10, 11, 12 (revision 6) and 13; scenarios doc "Revision 6" section and diagrams
