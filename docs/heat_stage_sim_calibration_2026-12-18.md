# Simulator recalibration on 19 days of field data (2026-12-18)

Replaces the parameters of
[heat_stage_sim_calibration_2026-12-11.md](heat_stage_sim_calibration_2026-12-11.md),
which did not hold in the following week's cold and warm spells
([field eval 2026-12-18](heat_stage_controller_field_eval_2026-12-18.md), section 6).
Data: the three pulls in `data/heat_stage/`, joined from 11-29 14:30 to 12-18 17:00.

## 1. Summary

- **The house model now fits 19 days as one continuous run** with 0.43 °F room and 0.65 °F floor error. Run on whole weeks, the 2026-12-11 model has 0.89 and 2.13 °F.
- **It predicts a week it has not seen.** Fitted on weeks 1 and 2 only, it predicts week 3 with 0.42 °F room and 0.68 °F floor error.
- **With the controller in the loop**, assist in the cold spell is 12.3 h (field 13.9, before 31.5) and radiant duty in the warm spell 5% (field 11%, before 47%).
- **The 6.2 deadband loses its case.** On this model it does not reduce setpoint changes in cold weather and costs a little comfort (§5).
- Still weak: how often stages change, setpoint hunting (too little of it), and anything that depends on the house staying at one temperature for weeks (§6).

## 2. What was wrong

1. **The method.** The earlier fits used short windows with the heat pump off, each with its own starting floor and mass temperature. Errors in the steady heat balance disappeared into those starts. `calibrate_weeks.py` runs whole weeks from one start, with the measured radiant calls, weather, setpoints and heat pump commands.
2. **The floor water.** The boiler supply follows the modeled curve (138 °F in the cold spell). The heat reaching the floor does not: the transfer factor that explains the floor fell from 1.06 in week 1 to 0.50 in the cold spell. The fitted water temperature is 81.5 °F at 110 °F supply, rising 0.33 °F per °F of supply. A mixing valve or the loop's flow would do that; neither is measured.
3. **Gains.** With the house in use there is a steady 18 units of heat (1 unit = the room's loss per °F) that the empty house does not have. The 19-day fit pins it down: room error 0.64 °F at 6, 0.52 at 10, 0.43 at 18-19.
4. **The heavy mass is slower than thought**, about 11 days instead of 42 hours. `HOUSE_HEATING`, added on 2026-12-11 to make up for this, fits to zero and is off.
5. **The floor cap does not stop the radiant.** The model stopped calling at 85 °F. In the field the Tekmar called 72-80% of the time with the floor reading 85. The cap only limits the floor minimum. Calls now stop at 86, the first value not seen.
6. **The floor loop** calls more near its minimum than assumed. Measured over three weeks (minimum − floor reading → duty): −2 → 0.15, −1 → 0.50, 0 → 0.65, +1 → 0.84, +2 → 1.0.

## 3. Parameters

| Constant | 2026-12-11 | 2026-12-18 |
|---|---|---|
| `FLOOR_TO_ROOM`, `FLOOR_CAPACITY` | 1.67, 20 | 1.02, 11.8 (time constant still 12 h) |
| `SUPPLY_TO_FLOOR` | 0.90 | 2.91, on the floor water |
| `FLOOR_WATER_AT_110`, `FLOOR_WATER_SLOPE` | the supply itself | 81.5, 0.328 |
| `OCCUPIED_GAINS` (setpoint 66 and up) | 0 | 18 |
| `MASS_COUPLING`, `MASS_CAPACITY` | 5.35, 225 | 3.3, 873 |
| `HOUSE_HEATING` | 10 | 0 |
| `HEAT_PUMP_FULL_OUTPUT` | 81 | 68.6 |
| `FLOOR_CALL_LIMIT` | 85 | 86 |

The fast mass, the air loop and the head are unchanged. `CALIBRATION_2026_12_11`,
`CALIBRATION_2026_12_05` and `UNCALIBRATED_MODEL` reproduce the earlier models row
for row (checked on four scenarios).

**Where the mass starts now matters**, because it never settles within a scenario.
By default it starts 2 °F below an occupied setpoint and 2 °F above an away one, as
the 19-day run shows. `simulate(initial_mass=...)` sets it, and `field_replay.py`
takes it from that run.

```
python3 tools/heat_stage_sim/calibrate_weeks.py --joined --iters 1500 \
    --fix g_home=18,house=0,cap=82,slope=0.32,s2f=2.5,Cm=600,h_m=4,k_fr=1.1,Cf=13,Qhp=62,g_sun=2.5 \
    --free s2f,cap,slope,g_sun,Qhp,Cm,h_m,k_fr,Cf
```

## 4. Against the field, controller in the loop

| | | Field | 12-11 model | New model |
|---|---|---|---|---|
| Week 1 at 65, from 12-01 03:00 | Assist h / duty | 0 / 33% | 0 / 21% | 7.2 / 32% |
| | Floor mean, mean error °F | 74.9, −0.05 | 70.8, +0.22 | 74.7, +0.13 |
| Week 2 at 70 | Assist h / duty | 23.3 / 60% | 18.4 / 67% | 18.8 / 67% |
| | Floor mean, mean error °F | 79.7, +0.08 | 83.7, −0.03 | 80.7, +0.04 |
| Week 3 at 70 | Assist h / duty | 17.1 / 51% | 44.4 / 60% | 21.8 / 56% |
| | Floor mean, mean error °F | 78.7, +0.22 | 82.3, −0.15 | 79.1, +0.16 |
| Warm spell | Assist h / duty | 0 / 11% | 1.5 / 47% | 0 / 5% |
| | Mean, max error °F | +0.77, +1.69 | +0.06, +0.63 | +0.74, +1.14 |
| Cold spell | Assist h / duty | 13.9 / 78% | 31.5 / 63% | 12.3 / 97% |
| | Floor mean, mean error °F | 82.9, −0.07 | 85.0, −0.29 | 84.6, −0.22 |

Fitted on weeks 1-2 only, the model gives 11.9 h of assist for week 3, 8.0 h in the
cold spell and 6% duty in the warm spell. So the shape holds on unseen data, but
assist hours carry an error of several hours.

The week 1 assist (7 h against none) is new and wrong: with the room held near 65
the model is slightly short of heat.

## 5. The scenario suite, and the 6.2 deadband

Realistic head, 838 h, revision 6.2, 12-11 model → new: within ±1 °F 99.9 → 98.9%,
turn-ons 40 → 37, setpoint changes 895 → 857, 2 °F short 12.8 → 13.2 h, full-load
hours 87 → 93. 6.1 and 6.2 both still beat 5.2 clearly (98.4%, 260 turn-ons).

The deadband, as the same 12 noise seeds with and without it (difference ± standard error):

| 6.2 minus 6.1 | Week 2 replay | Week 3 replay | Scenario suite |
|---|---|---|---|
| Setpoint changes in assist | −8.2 ± 1.2 (of 31) | −1.8 ± 1.9 (of 21) | **+83 ± 5 (of 492)** |
| Reversals | −5.2 ± 1.0 | +0.7 ± 1.3 | +11 ± 4 |
| Assist h | +3.6 ± 0.7 | +4.0 ± 1.1 | +12.7 ± 1.2 |
| Within ±0.5 °F, points | −0.6 ± 0.3 | −0.2 ± 0.6 | **−2.0 ± 0.2** |
| Turn-ons | +0.2 ± 0.1 | +0.2 ± 0.2 | −2.3 ± 0.7 |

It was chosen on the 12-11 model, which showed changes falling from 2.44 to 1.53 an
hour at no cost. Here it helps in mild weather only. In the suite, which is mostly
colder, it makes more changes and holds the room less tightly, because assist keeps
the old setpoint longer, overshoots and stays in assist. The field agrees that the
gain is small (1.93 → 1.69 changes an hour, more reversals). The effects are modest
either way. **Recommendation: set `heat_pump_command_deadband` back to 0.5** (plain
rounding, as in 6.1). The outdoor dropout rule of 6.2 is unaffected. *Done the same
day as revision 6.3.*

Other options, with 3 seeds: a 1.0 °F deadband and a smaller over step do no better,
and a 20-minute rate limit costs about 5 points of ±0.5 °F time and 8 turn-ons.

## 6. Limits

- **Assist cadence and hunting.** The field enters assist about twice as often, in shorter runs, and changes the setpoint 1.69 times an hour in week 3 against 0.9 in the model. Conclusions about setpoint churn, including the one above, rest on a model that shows too little of it.
- **Gains and mass.** Both are needed, but the house never stayed at one temperature for two weeks, so a long steady stay is extrapolation. `OCCUPIED_GAINS` also stands for the rest of the house being warm, and switches on at a setpoint of 66, which is crude for a night setback.
- **The cold spell duty** is too high (97% against 78%) and the floor 1.7 °F too warm.
- **Below 36 °F** there is still no field data.
