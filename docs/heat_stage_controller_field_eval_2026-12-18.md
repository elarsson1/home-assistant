# Heat stage controller: field evaluation, week of 2026-12-11

Revision 6.2, from 2026-12-11 10:20:38 (automation reload, 55 s after the commit).
Window 2026-12-11 00:00 to 2026-12-18 17:58 EST; data in
`data/heat_stage/2026-12-11_2026-12-18/`. Previous week:
[heat_stage_controller_field_eval_2026-12-11.md](heat_stage_controller_field_eval_2026-12-11.md).

```
D=data/heat_stage/2026-12-11_2026-12-18
python3 tools/heat_stage_sim/field_eval.py $D --split 2026-12-13T17:00:00-05:00
python3 tools/heat_stage_sim/field_episodes.py $D 2026-12-11T10:21:00-05:00 2026-12-18T17:58:00-05:00
python3 tools/heat_stage_sim/field_replay.py $D 2026-12-13T17:00:00-05:00 2026-12-18T17:10:00-05:00
```

`field_episodes.py` (episodes, heat pump command audit, excursions, traces) and
`field_replay.py` (the simulator on the field's weather and setpoints) are new.

## 1. Summary

- **Cold spell: good.** From 12-16 12:00 to 12-18 17:10, at 37-44 °F, the room was within ±1 °F of 70 all the time and within ±0.5 °F 71% of it.
- **Warm spell: over setpoint, with nothing for the controller to turn down.** On 12-14 and 12-15 (up to 62 °F) the room was more than 1 °F over for about 16 hours, at most +1.69 °F. The heat pump was off and the radiant was nearly idle.
- **The assist deadband works as written but did not halve the setpoint hunting.** Changes per hour in assist went from 1.93 to 1.69, and reversals from 1.16 to 1.34. Last week's report misread the cause (§3).
- **No needless heat pump starts.** All 7 starts at 70 °F were recovery or assist. The outdoor sensors only dropped out for 16 s or less, so the new dropout rule has barely been tested.
- **The floor is out of headroom at about 37-40 °F.** The learned floor level sat at the 85 °F cap most of 12-17 and 12-18. In colder weather the extra heat has to come from the heat pump.
- **The simulator does not hold up at either end of the week** (§6), so it should not decide cold-weather tuning yet.
- **Recommendation: no controller change this week.** *Updated the same day:* after the recalibration, the deadband is worth reverting; see the note in section 5.

## 2. Numbers

| | Cold spell, 12-16 12:00 to 12-18 17:10 | Warm spell, 12-14 07:00 to 12-16 06:00 | All of 70 °F, from 12-13 17:00 | Week 2 at 70 °F (6.1) |
|---|---|---|---|---|
| Within ±1 / ±0.5 °F (true room) | 100% / 71.4% | 66.9% / 30.2% | 86.5% / 53.7% | 94.2% / 57.8% |
| Mean error °F | −0.07 | +0.77 | +0.22 | +0.08 |
| Assist h, entries | 13.9, 6 | 0 | 17.1, 8 | 23.3, 12 |
| Heat pump h in heat, starts | 15.2, 5 | 0 | 19.5, 7 | 28.7, 17 (6 needless) |
| Radiant duty | 78% | 11% | 51% | 60% |
| Floor mean / max °F | 82.9 / 85 | 74.2 / 81 | 78.7 / 85 | 79.7 / 82 |

These include the raise itself, which `field_eval.py` leaves out (there: 87.0% and
95.8% within ±1 °F). The Tekmar never read 2 °F short outside the raise.

| Day | Outdoor min / mean | heat_today h | Radiant duty | True error mean / min | Assist h |
|---|---|---|---|---|---|
| 12-11 (70, 65 from 15:53) | 45.1 / 47.2 | 10.7 | 44% | +0.14 / −0.63 | 1.4 |
| 12-12 (65) | 42.4 / 45.2 | 4.7 | 20% | +0.21 / −0.32 | 0 |
| 12-13 (65, 70 from 17:00) | 40.6 / 46.9 | 16.4 | 69% | −0.27 / −0.98 | 1.2 |
| 12-14 | 49.5 / 55.2 | 10.6 | 44% | +0.60 / −0.68 | 2.0 |
| 12-15 | 56.4 / 60.4 | 0.0 | 0% | +0.86 / +0.30 | 0 |
| 12-16 | 39.6 / 46.5 | 10.5 | 43% | −0.28 / −0.65 | 0 |
| 12-17 | 36.9 / 39.8 | 20.6 | 86% | −0.10 / −0.79 | 8.2 |
| 12-18 (to 17:58; 65 from 17:10) | 36.7 / 39.8 | 13.9 | 78% | +0.18 / −0.73 | 5.7 |

## 3. The deadband, and a correction

**It is running.** `field_episodes.py` rebuilds what assist wanted at every setpoint write:

| Writes in assist | Week 2 (6.1) | Week 3 (6.2) |
|---|---|---|
| Writes | 53 | 34 |
| Wanted value at least 0.75 °F from the old setpoint | 40 | 34 |
| 5-minute checks where rounding would have moved the setpoint but it held | 0 | 37 |
| Writes caused by the step changing with the Tekmar reading | 35 | 27 |
| Changes / reversals per hour in assist | 1.93 / 1.16 | 1.69 / 1.34 |

**It removes the small moves, not the hunting.** Week 2's report blamed the level
wandering around x.5. That was the smaller part. Most writes come from the
proportional step: +0.5 °F while the Tekmar reads short, 0 at setpoint, −2 °F
while it reads over. The Tekmar reads whole degrees, so each flicker between 69,
70 and 71 (2.5 an hour in both weeks) moves the wanted setpoint by 0.5 to 2.5 °F.
A 0.75 °F deadband passes most of that. A typical run (12-17 03:40 to 04:14):
67 → 68 (reads short), → 66 (reads over), → 67 (at setpoint).

The simulator had promised 2.44 → 1.53 changes an hour on the week-2 replay.

**Is it a problem?** There is no sign of one in comfort: in this week's assist runs,
after the raise, the room stayed between −0.79 and +0.91 °F. The −2 °F step is doing
its job, cutting the heat pump back when the room goes over. Whether the changes
cost efficiency or wear cannot be seen from this data. Halving the over step to
1 °F made no difference in the simulator (1.15 → 1.20 changes an hour).

## 4. Episodes

| Start | Min | Outdoor | Room error range °F | Floor | Radiant duty | Changes / reversals |
|---|---|---|---|---|---|---|
| 12-13 17:01 (raise) | 120 | 51 | −3.72 to +0.55 | 78 → 79 | 91% | 4 / 1 |
| 12-14 02:41 | 135 | 50 | −0.63 to +0.60 | 80 → 81 | 86% | 3 / 1 |
| 12-17 01:26 | 255 | 39 | −0.79 to +0.57 | 82 → 83 | 84% | 7 / 5 |
| 12-17 07:21 | 205 | 37 | −0.65 to +0.60 | 84 → 84 | 84% | 6 / 4 |
| 12-17 12:21 | 85 | 41 | −0.62 to +0.76 | 84 → 85 | 71% | 2 / 0 |
| 12-18 00:46 | 180 | 39 | −0.70 to +0.60 | 84 → 85 | 92% | 8 / 4 |
| 12-18 05:36 | 190 | 37 | −0.57 to +0.91 | 85 → 84 | 36% | 6 / 4 |

- **Return, 12-13 17:00 (65 → 70).** Within 1 °F after 37 minutes, and no sag after the taper: the room stayed at 69.7-70.1. On 12-06 it fell 1.6 °F. The floor was already at 78 this time, against 74, because boost had been running at 65 since 04:10.
- **Cold spell.** Boost ran into assist each night, with the heat pump in heat for 15.2 of 53 hours. The learned floor level was at or above 84.5 °F for 16.4 h on 12-17 and 13.2 h on 12-18 (to 17:00), against a cap of 85.
- **Warm spell.** The controller had been in radiant_only since 06:45 on 12-14. The Tekmar kept calling into the afternoon while it read 70, with the floor at 80, and the stored heat carried the room to +1.57 °F that evening. On 12-15 nothing heated all day, and the room still reached +1.69 °F.
- **Release.** Four releases, all of which ended in radiant_only. None flipped back to boost; three of week 2's did.
- **Tekmar outage, 12-13 19:56, 13 minutes**, during a network-wide outage, with a false 82 °F from the MHK2. The controller was in boost. The stage and the learned offset were unaffected.

## 5. Week 2's candidates, revisited

| Candidate | Evidence this week |
|---|---|
| 1. Outdoor dropouts (6.2) | No needless starts. Only dropouts of 16 s or less at restarts, so not a real test |
| 2. Assist deadband (6.2) | Works as written, small effect (§3). Keep it: it costs nothing |
| 3. Recovery on mild afternoons | Did not recur |
| 4. Release on cold days | Did not recur: four releases, no flips |
| 5. Taper after a raise | Did not recur, with a warmer floor at the raise |

If the setpoint changes turn out to matter, the step is the thing to change, not the
deadband: for example, acting on an over or short reading only after it has held for
some minutes. That trades against overshoot and needs a simulator that gets assist
right in the cold.

> **Update, after the recalibration of the same day:** on the corrected model the deadband does not cost nothing. It only helps in mild weather, and in the scenario suite it adds setpoint changes and takes 2 points of ±0.5 °F time. Recommended: back to 0.5 ([calibration 2026-12-18](heat_stage_sim_calibration_2026-12-18.md), section 5).

## 6. The simulator against this week

> **Done since:** this led to the recalibration in [heat_stage_sim_calibration_2026-12-18.md](heat_stage_sim_calibration_2026-12-18.md). The cold spell now gives 12.3 h of assist and the warm spell 5% duty. This section describes the model before it.

Same model and settings as the 2026-12-11 calibration, internal gains 0:

| | Cold spell: field | sim | Warm spell: field | sim |
|---|---|---|---|---|
| Assist h | 13.9 | 31.5 | 0 | 1.5 |
| Radiant duty | 78% | 63% | 11% | 47% |
| Floor mean °F | 82.9 | 85.0 | 74.2 | 79.2 |
| Mean error °F | −0.07 | −0.29 | +0.77 | +0.06 |

The simulated house needs too much heat. Part of that is probably internal gains
(people, cooking, appliances, sun), which the replay leaves out. A constant gain
tested on all three weeks (units: the room's loss per °F):

| Gain | Warm spell: radiant duty (field 11%) | Cold spell: assist h (field 13.9) | Week 1, house empty: mean error (field −0.06) |
|---|---|---|---|
| 0 | 47% | 31.5 | +0.25 |
| 4 | 28% | 0 | +0.49 |
| 8 | 12% | 3.9 | +1.03 |

About 8 fits the warm spell with the house occupied, and about 0 fits the empty
house, which makes sense. But 8 then gives too little assist in the cold. There the
field needs more radiant duty (78% against 58%) for a similar floor, so the
floor-heating side is off as well. No single gain fixes both, and **the simulator's
defaults were not changed**. Next for the calibration: gains that depend on
occupancy, refit together with the supply-to-floor heat transfer on the 12-16 to
12-18 data, which is the first with the floor at its cap.

Until then, treat the simulator's cold-weather heat pump hours and assist
comparisons as unreliable, including those used to choose the deadband.

## 7. Still not seen in the field

- Weather below about 36 °F, where assist should run for much longer.
- The freeze rest (24-hour average below 20 °F), and so a sensor dropout while resting.
