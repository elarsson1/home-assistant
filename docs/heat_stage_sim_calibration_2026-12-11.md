# Simulator room model against two weeks of field data (to 2026-12-11)

Follows [heat_stage_sim_calibration_2026-12-05.md](heat_stage_sim_calibration_2026-12-05.md)
(week 1, which added the building-mass node and raised `SUPPLY_TO_FLOOR`).
Field data: `data/heat_stage/2026-11-28_2026-12-05/` and
`data/heat_stage/2026-12-05_2026-12-11/`. Week 2's field report:
[heat_stage_controller_field_eval_2026-12-11.md](heat_stage_controller_field_eval_2026-12-11.md).

Week 2 added what week 1 lacked:
- a 70 °F setpoint held for 4.6 days;
- outdoors down to 40 °F;
- radiant duty of 60–74%;
- 11 assist episodes, giving heat-pump rises and coasts to validate against.

> **2026-12-18:** this calibration does not hold at either end of the following week: too much assist at 37-44 °F (31.5 h against 13.9 h) and too much radiant in the 60 °F spell. See [field eval 2026-12-18](heat_stage_controller_field_eval_2026-12-18.md), section 6. Superseded by [heat_stage_sim_calibration_2026-12-18.md](heat_stage_sim_calibration_2026-12-18.md); `CALIBRATION_2026_12_11` reproduces this model.

## 1. Summary

1. **The week-1 calibration holds on new data.** Without refitting, the
   simulator's floor/room/mass equations, replayed with the measured calling
   state, track the week-2 room within 0.16–0.50 °F RMSE per window (§2).
2. **A second, fast mass node fixes the coast** flagged in week 1's §5.2
   (room fell 2.1 °F in 30 min after a heat-pump run, against about 0.5 in the field).
   - The node is room air ↔ furnishings and surfaces, time constant about 0.7 h.
   - Room RMSE 0.477 → 0.381 over seven heat-pump-off windows.
   - The slow mass refits to a time constant of about 42 h.
3. **Heat-pump output, refit on 8 heat-pump episodes:** 81 with the fast mass (was 45). Much of it goes into the fast mass, which gives the field's quick rise and slow coast. Episode RMSE is 0.45 °F (§3).
4. **Two structural errors**, found by replaying both weeks' outdoor and setpoint
   history through the full simulator (controller included) and comparing with the field (§4):
   - **The Tekmar air loop integrates.**
     - Hourly duty in the field follows the load (setpoint − outdoor), not the room error. The error coefficient drops to 0.008 once load is in the regression.
     - The simulator's fixed-base proportional loop made the room settle warm in mild weather and short under load.
     - Fix: an integrating base duty, `AIR_LOOP_INTEGRAL = 0.2` per °F per hour.
   - **The slow mass is mostly the rest of the house**, which its own zones heat
     toward the same presence setpoint.
     - As passive mass it took 4 days to warm from 65 to 70 after the 12-06 raise. All that time it drained about as much heat from the room as the outdoors did, so the simulator needed assist 59–76 h against 23 h in the field.
     - Fix: `HOUSE_HEATING = 10` (heat into the slow node per °F it is below setpoint).
5. **With all of it** (`simulator.py` defaults now), the week-2 replay at 70 °F is close to the field:

   | | Field | Final model | 12-05 model |
   |---|---|---|---|
   | Assist / heat pump | 23 / 29 h | 18 / 20 h | 43 / 45 h |
   | Mean error | +0.08 | −0.03 | −0.16 |
   | Radiant duty | 60% | 67% | 64% |

   Week 1 at 65 °F (after the first day's coast) is also close:

   | | Field | Final model | 12-05 model |
   |---|---|---|---|
   | Within ±1 °F | 100% | 96.5% | 95.7% |
   | Mean error | −0.06 | +0.22 | +0.56 |
   | Boost | 11 h | 7 h | 0 h |

6. **Still off** (§6):
   - The simulated floor runs about 4 °F above the probe at 70 °F, and 3 °F below it at 65 °F.
   - The simulator has fewer, longer assist episodes than the field: 2 entries against 12 in week 2.
   - Heat-pump output and the fast mass trade off against each other.

   The simulator is now good enough to test the field report's candidates for
   comfort, heat-pump hours and setpoint churn (§7). It is not yet good enough
   for stage-transition counts or floor-minimum values.

## 2. Heat-pump-off fits (`calibrate_room.py`)

`calibrate_room.py` was rewritten:
- `--seg DIR START END` (repeatable) or `--segfile`, with named `--free` / `--fix` parameters.
- Each window gets its own starting floor and slow-mass offsets, which are always fitted.
- An optional second mass node (`Cm2`, `h_m2`).

Windows are listed in `tools/heat_stage_sim/calibration_segments.txt`:
- week 1, 11-29 14:30 → 12-04 22:00;
- week 2's 65 °F coast;
- five 70 °F stretches between assist episodes.

Each window starts at least 15 minutes after the heat pump was last in heat.

```
python3 tools/heat_stage_sim/calibrate_room.py --segfile tools/heat_stage_sim/calibration_segments.txt --free s2f,Cm,h_m,Cm2,h_m2
```

| Model | Room RMSE | Floor excess | Fitted |
|---|---|---|---|
| Uncalibrated (no mass, s2f 0.7) | 3.159 | 4.386 | — |
| 12-05 calibration, as is | 0.477 | 1.424 | — |
| 12-05 structure, refit | 0.462 | 1.412 | s2f 0.89, Cm 158, h_m 5.5 (tau 29 h) |
| **+ fast mass** | **0.381** | 1.401 | **s2f 0.90, Cm 225, h_m 5.35 (tau 42 h), Cm2 29.4, h_m2 40.5 (tau 0.73 h)** |
| + fast mass, k_fr and Cf free | 0.356 | 1.387 | k_fr 1.02, Cf 12.3, s2f 0.55, Cm 717 (tau 181 h): slow mass becomes a constant; rejected |
| + constant gain and solar | 0.374 | 1.402 | gains −0.9, solar peak 2.9: nets to about 0 over a day; not adopted |
| + floor-probe bias, Cf free | 0.386 | 1.379 | probe 0.13, Cf 22.3: does not explain the floor residual |

Per window, the 12-05 model was 0.16–0.50 °F on week 2's 70 °F stretches. It
was 0.54 on week 1's long window, whose coast from 70 was its weak spot; the
fast mass brings that to 0.37. `FLOOR_TO_ROOM` (1/0.6) and `FLOOR_CAPACITY`
(20, tau 12 h) hold. Freeing them only trades against the mass terms.

**Floor residual.** The floor error is under 0.3 °F in five windows. In 12-09
13:15 → 22:15 and 12-10 07:45 → 12-11 05:35 it is 1.1–2.5 °F. In those two
windows, the model's starting slab is 3–4 °F below the probe reading. So under
sustained 70%+ duty, the probe reads well above the slab temperature that
explains the room. A probe bias proportional to the heat going in does not fix
it (last row). This is the open item in §6.

## 3. Heat-pump episodes

Replay of the room model plus the head's own thermostat (simulator logic: start
0.5 °F below its setpoint, stop 1 °F above, inverter integral), driven by the
logged heat-pump mode and setpoint. Eight episodes: week 1's 12-04 raise, and
week 2's raise and six assist episodes.

| Model | `HEAT_PUMP_FULL_OUTPUT` fitted | Episode RMSE | 12-04 raise: +60 min / at heat-pump off (field 69.81 / 68.86) | 12-06 raise: +30 / +60 (field 68.06 / 68.99) |
|---|---|---|---|---|
| 12-05 (one mass) | 31 | 0.436 | 68.80 / 68.01 | 68.20 / 69.54 |
| Two masses | 81 | 0.452 | 69.18 / 69.10 | 67.85 / 68.91 |

- Overall, the two are equally good.
- The two-mass model is better on the raises, the events that matter for recovery and assist tuning. It also no longer under-predicts the room at heat-pump off, which is the coast problem.
- With one mass, the heat pump had to be weakened to 31 to avoid overshooting the room, and the coast was then too fast.
- Fitting the head's sensor offset as well did not converge better than −1.5. The field's median MHK2 − Tekmar offset was −0.95 to −1.23 this week, so −1.5 stays for now.

## 4. Field replay: the whole loop against the field

`simulate()` with the field's outdoor temperature (GW3000B, forward-filled) and
radiant setpoint, gains 0, realistic head (`MITSUBISHI_TABLE`,
`HEATING_SENSOR_SHIFT −1`), 36 h warm-up on the preceding history. The fits in
§2–3 use the measured calling state. This test lets the simulated Tekmar and
controller decide, so it checks the heat balance and the loops, not just the
thermal model.

### 4.1 The Tekmar air loop

| Room error (setpoint − true), 30-min windows, radiant_only, no floor minimum, heat pump off | −0.75 | −0.5 | −0.25 | 0 | +0.25 | +0.5 |
|---|---|---|---|---|---|---|
| Field duty | 0.13 | 0.22 | 0.30 | 0.32 | 0.28 | 0.38 |
| at 65 °F / at 70 °F | 0.00 / 0.30 | 0.16 / 0.50 | 0.18 / 0.45 | 0.28 / 0.43 | 0.26 / 0.54 | 0.36 / 0.63 |
| Model (0.5 + e/3) | 0.25 | 0.33 | 0.42 | 0.50 | 0.58 | 0.67 |

Regression over 168 one-hour windows:

| Predictors | Coefficients | RMSE |
|---|---|---|
| duty = a + b·error | 0.281, 0.134 | 0.169 |
| duty = a + b·error + c·load | −0.199, **0.008**, 0.027 | 0.131 |
| duty = a + c·load | −0.217, 0.028 | 0.131 |

At a given load, the duty barely depends on the error. The Tekmar 561 finds
the duty the load needs, as an integrating controller would. The simulator's
fixed 50% base meant the room had to sit off setpoint to get any other duty:
about +0.8 °F in mild weather (week 1's replay ran +0.56 warm after day 1) and
short under load (more boost and assist in week 2). The new `AIR_LOOP_INTEGRAL`
moves the base duty by 0.2 per °F of error per hour (clamped 0–1, frozen at the
floor sensor cap). A sweep of 0.05–0.4 changed little; 0.2 gave week 1's
best match.

### 4.2 The slow node is the rest of the house

In the week-2 replay the slow mass (tau 42 h) took about 4 days to rise from 65
to 70 after the raise: 66.2 after 12 h, 68.2 after 48 h, 69.4 after 4 days.
With h_m = 5.35 it drew 20+ units from the room, about the outdoor loss, so the
simulated floor sat at its 85 °F cap for 4 days and assist ran 59 h. In the
field, the 70 °F windows' fitted slow-mass offsets are within +1 °F of the room
from 12-07 on. The rest of the house was heated: the den and the other zones
follow the same presence setpoint, and the den ran 14.6% duty. `HOUSE_HEATING`
heats the slow node toward the room setpoint:

| Week 2 at 70 °F | Assist h | Heat pump h | Within ±1 | Mean | Duty | Floor mean |
|---|---|---|---|---|---|---|
| Field | 23.3 | 28.7 | 94.2% | +0.08 | 60% | 79.7 (probe) |
| 12-05 model | 43.0 | 44.9 | 98.0% | −0.16 | 64% | 83.0 |
| Two-mass, no other change | 75.8 | 78.1 | 97.5% | −0.30 | 70% | 83.3 |
| + air-loop integral 0.2 | 58.6 | 61.2 | 97.6% | −0.25 | 76% | 84.8 |
| + house heating 5 | 24.9 | 26.7 | 97.6% | −0.14 | 72% | 84.3 |
| **+ house heating 10 (adopted)** | **18.4** | **20.0** | 97.6% | **−0.03** | 67% | 83.7 |
| + house heating 20 | 17.3 | 18.9 | 97.6% | +0.01 | 64% | 83.3 |

| Week 1 at 65 °F, from day 2 | Boost h | Within ±1 | Mean | Duty | Floor mean |
|---|---|---|---|---|---|
| Field | 11.0 | 100% | −0.06 | 33% | 74.8 (probe) |
| 12-05 model | 0 | 95.7% | +0.56 | 35% | 74.9 |
| + air-loop integral 0.2, no house heating | 13.6 | 100% | +0.10 | 31% | 73.0 |
| **+ house heating 10 (adopted)** | 6.7 | 96.5% | +0.22 | 22% | 71.1 |
| + house heating 20 | 6.8 | 92.8% | +0.31 | 18% | 70.5 |

- House heating trades week 1 (whole house steady at 65) against week 2 (a raise, and a heated house).
- Ten is the compromise. Week 1's first day is excluded because it is the coast from 70, which the replay starts in the middle of.
- A version giving the house node its own outdoor loss (2–10) was worse in both weeks: week 1 then needed assist, and week 2 ran 31–87 h of assist.

### 4.3 Assist setpoint dither

The adopted model's week-2 replay makes 48–51 heat-pump setpoint changes in
20–22 h of heat, 2.2–2.6 per hour, and 70% of them are reversals. The field made
62 in 28.7 h, 2.2 per hour, with 76% reversals. The level wanders across
66.5–68.6 and the rounded command steps 66–69, as in the field. So the field
report's dither candidate can be tested in the simulator.

## 5. Applied (`tools/heat_stage_sim/simulator.py`)

| Constant | Was (12-05) | Now |
|---|---|---|
| `SUPPLY_TO_FLOOR` | 0.95 | 0.90 |
| `MASS_COUPLING` / `MASS_CAPACITY` | 7.0 / 130 (tau 18 h) | 5.35 / 225 (tau 42 h) |
| `FAST_MASS_COUPLING` / `FAST_MASS_CAPACITY` (new node) | — | 40.5 / 29.4 (tau 0.73 h) |
| `HEAT_PUMP_FULL_OUTPUT` | 45 | 81 |
| `AIR_LOOP_INTEGRAL` (new) | 0 (fixed 0.5 base) | 0.2 |
| `HOUSE_HEATING` (new) | 0 | 10 |
| `HOUSE_LOSS` (new) | — | 0 (tested, not used) |

- `simulate()` starts both mass nodes at the schedule's first setpoint.
- Rows gain no new columns; `mass_true` is the slow node.
- Presets, passed as `heat_pump_model` and combinable with the realism switches:
  - `CALIBRATION_2026_12_05` reproduces the 12-05 model.
  - `UNCALIBRATED_MODEL` reproduces the model before any calibration.
  - Both were checked row for row against the 12-05 `simulator.py` on five scenarios.

## 6. Still open

1. **Floor frame.**
   - The simulated slab runs about 4 °F above the field probe at 70 °F and about 3 °F below it at 65 °F.
   - The heat-pump-off fits say the reverse of a simple offset: under sustained duty, the slab that explains the room is 3–4 °F below the probe.
   - Until this is resolved, the simulator's floor-minimum values and its floor-cap episodes are not field-accurate, and neither are `floor_max_lead` / `floor_max_lag` behaviour. Comfort and heat-pump hours are.
   - A probe model (probe = slab + f(supply, duty)) needs a supply-to-probe study: the Navien supply and return are now in the data.
2. **Assist cadence.**
   - The field went boost → assist → taper → boost every 4–8 h (12 assist entries). The replay holds assist for long stretches (2–4 entries).
   - Likely the same floor-frame issue: the field's boost floor minimum (in probe terms) lets the room slip to Tekmar 69 sooner.
   - The simulator's stage-change counts are therefore not yet comparable with the field.
3. **Heat-pump output against the fast mass.** These are identifiable only together (31 with one mass, 81 with two). Field heat-pump power isn't measured. A Kumo or energy-meter reading would pin it.
4. **Head sensor offset.** The field median is −0.95 to −1.23 °F; the model uses −1.5. This is low priority, since 6.1 learns the offset.
5. **Solar.** The fitted daytime peak is about 3 units (about 0.1 °F per hour in the air). The scenarios model it themselves (`PEAK_SUN`), so it is not added to the room model.
6. **A day below 35 °F** has not happened in the field yet. The simulator's cold scenarios (floor at cap, continuous assist) are still extrapolation.

## 7. Scenario suite on the adopted model (revision 6.1, realistic head)

`realism_eval.py`, 838 h (the ten scenarios, this_week, the steady sweep, the
four winter scenarios), 12-05 model → adopted:

| | 12-05 | Adopted |
|---|---|---|
| Within ±1 °F | 98.1% | 99.9% |
| Below −1 / above +1 | 0.2% / 1.7% | 0.1% / 0.0% |
| Mean, sd | −0.13, 0.38 | −0.10, 0.35 |
| Heat pump turn-ons | 26 | 47 |
| Setpoint changes | 960 | 875 |
| Modeled compressor starts | 300 | 316 |
| Reads short h / 2 °F short h | 133 / 13.7 | 120 / 13.1 |
| Over h | 78 | 83 |
| Full-load h | 163 | 88 |

Per scenario (`heat_pump_eval.py`, 6.1, as-modeled head), 12-05 → adopted:

| Case | Short | Over | 2 °F short | Changes/h | Reversals/h | Turn-ons | Full-load h | Assist h |
|---|---|---|---|---|---|---|---|---|
| cold_front | 18 → 15% | 7 → 0% | 0 | 1.2 → 0.6 | 0.8 → 0.3 | 1 → 1 | 2.8 → 1.4 | 13.2 → 7.8 |
| fireplace | 17 → 3% | 19 → 32% | 0 | 0.1 → 0 | | 1 → 0 | 0.2 → 0 | 1.2 → 0 |
| setback | 13 → 17% | 35 → 33% | 2 → 1% | 1.3 → 0.8 | 0.8 → 0.6 | 1 → 2 | 4.0 → 3.0 | 14.0 → 9.3 |
| mild_party | 2 → 0% | 58 → 68% | 0 | 0 | | 0 | 0 | 0 |
| deep_cold | 25 → 19% | 2 → 0% | 0 | 2.0 → 1.1 | 1.4 → 0.7 | 1 → 1 | 7.3 → 3.9 | 20.3 → 15.6 |
| away_return | 25 → 32% | 37 → 0% | 12 → 21% | 1.4 → 1.6 | 0.6 → 0.7 | 1 → 1 | 7.5 → 5.4 | 7.3 → 5.8 |
| cold_snap_setback | 17 → 18% | 31 → 33% | 4 → 5% | 1.7 → 1.5 | 1.2 → 1.2 | 0 | 11.1 → 6.7 | 17.5 → 15.7 |
| raise_after_assist | 16 → 20% | 1 → 0% | 2 → 1% | 1.2 → 1.4 | 1.2 → 1.0 | 1 | 2.6 → 1.6 | 6.4 → 5.3 |
| mild_raise | 4 → 9% | 1 → 16% | 0 | 0.5 → 0.3 | 0.3 → 0.2 | 1 → 2 | 1.0 → 2.0 | 7.0 → 8.5 |
| this_week | 4 → 10% | 0 → 9% | 0 | 0 → 0.4 | 0 → 0.2 | 0 → 3 | 0 → 1.2 | 0 → 14.4 |
| steady_35F | 22 → 20% | 4 → 0% | 0 | 2.6 → 1.0 | 0.9 → 0.3 | 0 → 3 | 4.5 → 1.6 | 48 → 30.2 |
| steady_30F | 21 → 22% | 3 → 0% | 0 | 2.4 → 0.9 | 1.4 → 0.5 | 0 → 6 | 10.0 → 4.9 | 48 → 26.5 |
| steady_25F | 19 → 20% | 0 | 0 | 1.4 → 1.8 | 1.2 → 0.8 | 0 | 14.7 → 7.9 | 48 → 47.8 |

Winter scenarios (`winter_report.py`, revision 6.1):

| Scenario | Short / over / 2 °F short | Turn-ons | Changes/h | Reversals/h | Full-load h |
|---|---|---|---|---|---|
| cold_spell | 17 / 2 / 0% → 16 / 6 / 0% | 3 → 11 | 1.5 → 1.2 | 0.7 → 0.2 | 23.1 → 12.2 |
| cold_return | 29 / 2 / 6% → 22 / 5 / 3% | 1 → 6 | 1.6 → 2.0 | 1.1 → 0.8 | 41.5 → 21.2 |
| mild_return | 14 / 25 / 3% → 9 / 16 / 4% | 3 → 1 | 0.9 → 0.4 | 0.6 → 0.1 | 14.2 → 6.5 |
| boost_return | 15 / 18 / 3% → 12 / 11 / 4% | 2 → 2 | 1.1 → 0.6 | 0.5 → 0.3 | 17.3 → 7.7 |

What changes for the controller picture:

- **Comfort under 6.1 is better than the 12-05 model said** (99.9% within ±1 °F),
  and the heat pump does about half the full-load hours. The integrating Tekmar
  and the heated rest of the house carry more of the load.
- **More turn-ons, shorter assist** in steady 30–35 °F weather (0 → 3–6 turn-ons,
  assist 48 → 26–30 h of 48). The field shows the same pattern: assist in episodes,
  not continuously.
- **Returns from away are the weak spot, now on the short side.**
  `away_return` is 2 °F short 21% of the time (was 12%) and is no longer over.
  The rest of the house starts cold, which is the realistic case.
  `mild_raise` and `this_week` now show some overshoot (9–16%), as 12-07 did in
  the field. That is where the field report's candidates 3 and 5 apply.
- Setpoint churn: 0.3–2.0 changes per hour in the scenarios, 2.2–2.6 in the
  week-2 replay, 2.2 in the field. Candidate 2 (deadband or longer rate limit in assist) can
  now be measured against that.

## 8. Next

1. Test the field report's candidates (§5 there) in the simulator:
   - the outdoor-missing fallback, with an injected dropout;
   - the assist deadband / rate limit;
   - mild-weather recovery;
   - release under load;
   - the first taper after a raise.
   Use the week-2 replay (§4) as an additional scenario: it now matches the field's heat-pump hours and comfort within a few points.
2. Floor frame (§6.1): fit probe = slab + f(supply − slab, duty) using the Navien supply data, then recheck boost floor minimums and assist cadence.
3. Re-run this calibration after the first day below 35 °F.
