# Heat stage controller: field evaluation, week of 2026-12-05

Revision 6.1 throughout (no controller change since the 2026-11-30 deploy).
Window 2026-12-05 00:00 → 2026-12-11 08:48 local (EST); data in
`data/heat_stage/2026-12-05_2026-12-11/` (pulled as in
[heat_stage_data_sources.md](heat_stage_data_sources.md) §5). Previous week:
[heat_stage_controller_field_eval_2026-12-05.md](heat_stage_controller_field_eval_2026-12-05.md).
Simulator work from this data:
[heat_stage_sim_calibration_2026-12-11.md](heat_stage_sim_calibration_2026-12-11.md).

```
python3 tools/heat_stage_sim/field_eval.py data/heat_stage/2026-12-05_2026-12-11 --split 2026-12-06T17:00:00-05:00
```

"True" room temperature is the AirGradient anchored into the Tekmar frame
(`field_eval.anchored_true_temp`). This week `field_eval.py` was fixed to hold
the first anchor's offset back to the start of the window (it used to leave the
hours before the first Tekmar transition without a true temperature). Week 1's
numbers are unchanged by the fix.

## 1. Summary

- **Two regimes.** The setpoint was 65 °F (ExtAway) until 12-06 17:00, then 70 °F
  (a 68 °F interlude on 12-07, 14:08–15:19). Outdoors ran 40–63 °F, the coldest
  so far: daily means 45–46 °F on 12-08 to 12-11. Radiant duty rose from 1% on
  12-05 to 74% on 12-10/11, and `heat_today` from 0.2 h to 17.5 h.
- **Comfort at 70 °F: within ±1 °F of setpoint 95.8% of 109.9 h controlled time,
  ±0.5 °F 58.9%, mean +0.07 °F.**
  - Below −1 °F: 0.9%. All of it came right after the raise (12-06 17:00–18:01 and 19:59–20:29) and in a 17-minute dip on 12-07 at 15:55.
  - Above +1 °F: 3.2%. That came on 12-07: a 77-minute window while the setpoint was 68, and 200 minutes on the mild evening after (§3.3).
  - From 12-08 on, the room stayed within −1.02 / +0.94 °F. Tekmar 2 °F short: 8 minutes all week, at the raise.
  - The 65 °F days were mild (mean outdoor 54.6 °F). Once the coast from 70 had settled, they held within ±1 °F 100% of the time.
- **The heat pump earned its place.** The 70 °F days ran in a daily rhythm:
  - The cycle: boost → assist (100–320 min) → taper → boost → release → radiant_only.
  - There were 11 assist episodes, 23.3 h in assist and 28.7 h in heat mode.
  - Assist started with the room 0.6–1.0 °F under setpoint and held it between −0.9 and +0.9 °F (§3.2).
- **What 6.1 did well:**
  - The rate limit held. Every heat-pump write was at least 10 minutes after the one before, by the controller's own timestamp. The three gaps under 10 minutes in the Kumo history are Kumo reporting latency (§3.2).
  - The level stayed inside its window: 67.1–69.5, never pinned at the top.
  - Recovery always handed over to assist promptly, and no assist episode ended in a deficit.
- **Problems, in order of weight:**
  1. **Setpoint dither in assist.** 62 heat-pump setpoint changes in 1,720 minutes of heat (2.2 per hour). 47 of them reversed the previous one, stepping 67 ↔ 68 ↔ 69 (§3.2). The rate limit spaced them out but did not stop the hunting.
  2. **Spurious turn-ons when the outdoor reading is missing.** 6 of the 17 turn-ons this week came from the controller's freeze-rest fallback ("outdoor not a number → rest the heat pump in heat at setpoint − 3"):
     - 5 were GW3000B dropouts of 10–28 minutes on 12-09 22:11 → 12-10 01:21, which made 5 on/off cycles.
     - 1 was the HA restart at 12-07 15:29.
     - The unit only idled (67 against a 70 °F room), but each one is a mode change on the head and a needless risk (§3.4).
  3. **Assist on a mild afternoon, then a 3-hour overshoot.**
     - On 12-07 the setpoint went back to 70 at 15:19 with 58 °F outdoors, and the Tekmar read 69 at 15:55.
     - That started recovery → assist, which carried the room to 71.
     - Then 3.3 h at +1.0 to +1.56 °F followed, on the floor's stored heat (§3.3).
  4. **Release handed back too early on the coldest days.** Three release → boost flips, after 24–57 minutes (12-09 08:45 → 09:37; 12-10 10:00 → 10:57 by way of radiant_only; 12-10 14:00 → 14:24) (§3.5).
  5. **Sag after the first taper following the raise.**
     - On 12-06, assist tapered out at 19:00. The floor was 76, still 4 °F below where it settled later in the week.
     - The room fell to −1.56 °F over the next 80 minutes, and recovery re-entered at 20:21 (§3.1).

No controller change is proposed here. §5 lists the candidates for the
simulator to test, now that the room model has been refit
([calibration doc](heat_stage_sim_calibration_2026-12-11.md)).

## 2. Numbers

| | 12-05 00:00 → 12-06 17:00 (65 °F) | 12-06 17:00 → 12-11 08:48 (70 °F) | week 1, 6.1 (65 °F) |
|---|---|---|---|
| Hours | 41.0 | 111.8 | 127.9 |
| Outdoor min / mean / max °F | 47.8 / 54.6 / 63.1 | 40.3 / 48.6 / 63.1 | 41.0 / 49.2 / 56.8 |
| Controlled time (settling excluded) | 15.7 h (25 h coast from 70) | 109.9 h | 114.8 h |
| Within ±1 / ±0.5 °F (true) | 100% / 59.0% | 95.8% / 58.9% | 100% / 72.5% |
| Below −1 / above +1 °F | 0 / 0 | 0.9% / 3.2% | 0 / 0 |
| Mean, min, max error °F | −0.13, −0.71, +1.00 | +0.07, −1.56, +1.56 | +0.02, −0.95, +0.99 |
| Tekmar reads −1 / 0 / +1 vs setpoint | 14% / 75% / 10% | 19% / 60% / 20% | 3% / 81% / 16% |
| Tekmar 2 °F short | 0 | 8 min | 0 |
| Stage hours | radiant_only 33.4, assist 3.9, boost 2.7, taper 0.5, release 0.5 | radiant_only 40.6, boost 36.4, assist 23.3, release 7.4, taper 3.1, recovery 1.2 | radiant_only 105, boost 11, release 0.9 |
| Heat pump: turn-ons, heat-mode minutes | 2, 267 | 17 (6 spurious, §3.4), 1,720 | 1, 120 |
| Heat pump setpoint changes, per hour in heat | 8, 1.8 | 62, 2.2 | 5 |
| Reversals | 2 | 47 | 1 |
| Radiant duty / calls / median call | 13.5% / 63 / 4.1 min | 60.3% / 544 / 7.2 min | 27% |
| Den duty | 0% | 14.6% | — |
| Floor (probe) / floor_level range °F | 67–74 / 70–73 | 74–82 / 75–82.6 | — |
| hp_offset (MHK2 − Tekmar) median | −0.95 | −1.23 | — |

(The 12-05 00:00 period starts in the tail of 12-04's 70 °F excursion, already
covered in last week's report; assist ended at 01:40.)

### Per day (local)

| Day | Outdoor min / mean | heat_today h | LR duty | Den duty | True error mean / min | Main stages (h) |
|---|---|---|---|---|---|---|
| 12-05 | 54.5 / 57.8 | 0.2 | 1% | 0% | −0.54 / −0.70 | radiant_only 21.3 |
| 12-06 | 47.8 / 50.1 | 10.3 | 42% | 10% | −0.01 / −1.56 | radiant_only 12.1, assist 5.0, boost 4.0 |
| 12-07 | 49.2 / 57.4 | 9.2 | 38% | 4% | +0.33 / −1.51 | radiant_only 12.0, boost 8.0, assist 2.3 |
| 12-08 | 43.3 / 46.4 | 13.3 | 56% | 19% | −0.04 / −1.02 | radiant_only 7.8, boost 7.2, assist 6.6 |
| 12-09 | 40.3 / 45.1 | 16.1 | 67% | 16% | +0.08 / −0.84 | radiant_only 8.2, assist 6.6, boost 5.8, release 2.9 |
| 12-10 | 41.4 / 45.6 | 17.5 | 73% | 13% | −0.03 / −0.67 | boost 10.1, radiant_only 8.6, assist 3.6 |
| 12-11 (to 08:48) | 45.1 / 46.3 | 6.6 | 74% | 17% | −0.00 / −0.63 | radiant_only 3.9, boost 3.2, assist 1.4 |

## 3. Episodes

### 3.1 Raise 65 → 70 (12-06 17:00), and the sag after the first taper

| Time | True °F | Tekmar | Stage | Heat pump | Floor / floor min |
|---|---|---|---|---|---|
| 17:00 | 65.1 | 65 | → recovery (setpoint 70) | heat 69 | 74 / 0 |
| 17:20 | 66.6 | 67 | recovery | 68 | 74 / 0 |
| 17:34 | ~68.5 | 69 | → assist (level 67.6) | 68 | 75 / 76 |
| 18:30 | 70.1 | 70 | assist | 69 | 75 / 76 |
| 19:00 | 70.4 | 70 | → taper (18:50) | 68 → 67 | 76 / 77 |
| 19:30 | 69.6 | 70 | → boost (19:20), heat pump off | off | 76 / 76 |
| 20:20 | 68.5 | 69 | boost | off | 77 / 77 |
| 20:21 | — | 69 | → recovery, → assist 20:40 | heat 70 → 68 | 77 / 78 |

- Recovery closed 5 °F in about 85 minutes, matching last week's 12-04 raise: 70 at about 88 minutes.
- Assist tapered out after 1 h 16 min, because the room had crossed setpoint and the Tekmar read 71. The floor was still 6 °F short of its eventual 80–82 °F, so boost could not hold the room.
- The room lost 1.9 °F in 50 minutes, and recovery and assist had to start again.
- Every later taper this week ended into boost without a sag: the floor was 78–82 °F by then.

### 3.2 Assist at 70 °F: the daily rhythm, and setpoint dither

| Assist start | Minutes | Outdoor | True error at start / range | Heat pump setpoints (in order) | Reversals | Level |
|---|---|---|---|---|---|---|
| 12-06 17:01 (raise) | 140 | 49 | −4.9 / −4.9…+0.6 | 68 69 68 67 | 1 | 67.5–68.9 |
| 12-06 20:21 | 125 | 51 | −1.5 / …+0.6 | 70 68 67 | 0 | 67.6–68.5 |
| 12-07 03:01 | 135 | 58 | −0.6 / …+0.7 | 67 68 67 68 67 | 3 | 67.4–68.8 |
| 12-07 16:04 | 52 | 58 | −1.5 / …+1.1 | 69 68 69 | 1 | 69.1–69.5 |
| 12-08 01:31 | 160 | 47 | −1.0 / …+0.7 | 70 69 68 67 | 0 | 67.6–69.0 |
| 12-08 06:56 | 105 | 44 | −0.6 / …+0.7 | 67 68 67 | 1 | 67.2–68.7 |
| 12-08 11:41 | 180 | 47 | −0.9 / …+0.6 | 67 68 67 | 1 | 67.4–69.0 |
| 12-09 01:56 | 320 | 42 | −0.8 / …+0.7 | 67 68 69 68 66 67 68 69 68 67 68 67 | 5 | 67.1–68.9 |
| 12-09 11:11 | 105 | 45 | −0.7 / …+0.6 | 67 68 67 | 1 | 67.1–68.8 |
| 12-10 03:36 | 230 | 43 | −0.7 / …+0.9 | 67 68 69 68 69 67 68 67 68 | 6 | 67.3–68.9 |
| 12-11 05:36 | 100 | 46 | −0.6 / …+0.9 | 67 68 67 68 | 2 | 67.3–68.8 |

- **Entry.** Each assist after the raise started from boost, with the Tekmar reading 69, a true error of −0.6 to −1.0 °F and the floor at 76–82 °F. In cold weather, boost alone could not hold 70 for long. Assist ran 1.7–5.3 h, then tapered (head reading ≥ setpoint + 1) and handed back to boost. The cycle repeated every 4–8 hours.
- **Level.**
  - The level (head frame) stayed between 67.1 and 69.5, and was at the window's top 0% of the time.
  - It sat at the window's bottom only 1–7% of the time, in the 12-06, 12-10 and 12-11 episodes.
  - So 6.1's window and anti-windup were not in the way.
- **Dither.**
  - The commanded setpoint is the level rounded to a whole degree. With the level wandering ±0.8 around 68, the command stepped back and forth between 67, 68 and 69: 62 changes, 47 of them reversals.
  - The 10-minute rate limit capped this at 6 per hour; the actual rate was 2.2 per hour in heat.
  - The room did not suffer (±0.9 °F), but each step is a Kumo write, and on the unit a setpoint step changes inverter demand.
- **Rate limit check.**
  - The three heat-pump setpoint changes less than 10 minutes apart in the Kumo history (8.8–9.0 minutes) were 10-minute writes by `hsc_living_room_hp_last_change`. Examples: 03:35:01 and 03:45:01 on 12-07; 01:45:00 and 01:55:00 on 12-08; 05:05:00 and 05:15:00 on 12-09.
  - Kumo reported them 5–73 seconds late, the first one later than the second.
  - The rate limit held. When measuring gaps, use the controller's timestamp, not the Kumo state.

### 3.3 12-07: mild afternoon, a 68 °F interlude and a 3-hour overshoot

- 14:08–15:19: setpoint 68. The room was 71 (true); outdoor 61 °F, so the sun was likely in the room. That is +3 against 68 for 77 minutes, which this report counts but which no heating controller could prevent.
- At 15:19 the setpoint returned to 70. The room had cooled to 69.0 (Tekmar 69 at 15:55, outdoor 59 °F), and at 16:03 the controller started **recovery** with the heat pump at 71.
- Assist took over at 16:20. The head read 71 by 16:40; assist tapered out at 16:55 and boost took over at 17:10.
- Then the room sat at 70.9–71.5 °F from 17:38 to 20:57, outdoors 52–56 °F. During that time:
  - Boost's integral ran to its −30 floor.
  - The floor minimum stepped down only to 75, two below the 77 °F floor: `floor_max_lag` keeps the minimum within 2 °F of the measured floor.
  - The Tekmar air loop stopped calling (duty 3% for those 6 h).
  - The overshoot was the floor's own stored heat plus what the heat pump had just added, on a mild evening. Nothing in boost could remove it any faster.
- The questionable step is recovery at 16:03. On a 58 °F afternoon with a floor at 77, the radiant alone would have closed 1 °F within the hour. The heat pump made the room arrive at 71, not 70.

### 3.4 Heat pump turned on by a missing outdoor reading

The radiant_only / boost / release branch rests the heat pump in heat mode at
setpoint − 3 when the 24-hour outdoor average is below 20 °F **or is not a
number** (`packages/heat_stage_controller.yaml`, "Freeze-risk weather (or outdoor
reading missing)"). Every time the GW3000B sensors went unavailable, the 24-hour
average went with them:

| Outdoor unavailable | Heat pump | Cause |
|---|---|---|
| 12-07 15:29 | heat 67, 15:30–15:31 | HA restart |
| 12-09 22:11 → 22:22 | heat 67, 22:15–22:23 | GW3000B dropout |
| 12-09 23:06 → 23:23 | heat 67, 23:10–23:24 | dropout |
| 12-09 23:45 → 12-10 00:13 | heat 67, 23:49–00:16 | dropout |
| 12-10 00:37 → 00:49 | heat 67, 00:41–00:50 | dropout |
| 12-10 01:11 → 01:21 | heat 67, 01:15–01:26 | dropout |

- The room was at 70.0–70.6, so the head (67) never called heat. Kumo reported idle throughout, and there was no comfort effect.
- But 6 of the week's 17 turn-ons are these, and so are 5 mode-change pairs in 3 hours.
- The other restarts (12-05 ×5, 12-07 20:01/20:03, 12-08 21:32, 12-10 19:03–19:29) did not catch it. Either the heat pump was already in heat (assist) or no tick fell inside the gap.
- The fallback is meant for "HA is about to lose the outdoor sensor for good, so leave the heat pump as a safety net", not for a 10-minute blip.

### 3.5 Release → boost flips on the coldest days

| Release | Back to boost | After | Outdoor | Comment |
|---|---|---|---|---|
| 12-09 08:45 | 12-09 09:37 | 52 min | 42 °F | release from boost after the morning assist cycle |
| 12-10 09:00 → radiant_only 10:00 | 12-10 10:57 | 57 min after radiant_only | 43 °F | |
| 12-10 14:00 | 12-10 14:24 | 24 min | 47 °F | |

At 41–47 °F with a 70 °F setpoint, the Tekmar's air loop alone ran 67–74% duty
and still let the Tekmar slip to 69. Release was tried, failed and was undone
three times. Comfort did not suffer (true error stayed above −0.9 °F), so this
is a churn issue, not a comfort one. The release test probably needs to
consider the load (outdoor or radiant duty) as well as the room.

## 4. Other observations

- **Kumo:** 61 "Failed to update" timeouts over the week (Living Room 47). All four units failed together at 12-09 08:45–09:01. No controller writes were lost: hsc_set_heat_pump continues on error, and the next tick re-sends.
- **MHK2 dropouts:** 2 clear ones (12-07 15:58 = 73, 12-09 08:59 = 76; 1 minute each) and one borderline (12-07 16:12 = 71). The controller's hp_offset learning did not jump at either.
- **HA restarts:** 12 in the window (5 on 12-05). Each writes an extra `input_datetime` row, so `stage_since` has 83 rows against 71 stage changes.
- **Tekmar reconnects:** air, floor and `heat_today` go unavailable at the same second (12-05 16:52; 12-06 09:06, 11:19, 12:18; 12-08 22:45). The MHK2 doesn't, so these are Tekmar-side.
- **Navien:** the nightly 02:00 unavailable blip stopped after 12-08. Firing supply median 124 °F (outdoor reset 100 + (70 − outdoor), as modeled).
- **Den:**
  - 272 calls, 16.3 h; 3.6 minutes per call on average, so it short-cycles even more than the living room (7 minutes).
  - The den stage machine ran boost / assist / taper on 12-06 to 12-09 and stayed in radiant_only from 12-10 01:30.

## 5. Candidate controller adjustments (to test in the simulator first)

> **Correction, 2026-12-18:** most of the setpoint dither comes from assist's proportional step following the Tekmar's whole-degree reading (35 of 53 writes), not from the level wandering around a rounding boundary as §3.2 says. The deadband therefore had only a small effect in the field. See [heat_stage_controller_field_eval_2026-12-18.md](heat_stage_controller_field_eval_2026-12-18.md), section 3.

> **2026-12-11:** 1 and 2 are applied as revision 6.2 (deadband 0.75; see the design doc, section 12). 3 made no difference in simulation and is dropped for now; 4 and 5 wait for the floor-frame fix in the simulator.

None of these is applied. They are listed with what the simulator, now refit
([calibration doc](heat_stage_sim_calibration_2026-12-11.md)), has to show before
any of them goes to the controller.

1. **Outdoor-missing fallback (§3.4).**
   - Change: rest the heat pump only after the outdoor reading has been missing for a sustained time (e.g. 2 h). Until then use the last good 24-hour average, or fall back to the Navien's own outdoor sensor (`sensor.boiler_ch1_ch1_outdoor_temp`).
   - This is a robustness fix and doesn't need the simulator to justify it, but the simulator's outdoor schedule can test it with a dropout injected.
2. **Setpoint dither in assist (§3.2).**
   - Options: a deadband on the rounded command (change only when the level is at least 0.75–1 °F from the current command), a longer rate limit in assist (15–20 min), or both.
   - Measures: setpoint changes and reversals per hour, against comfort ±0.5 °F, in the cold scenarios.
3. **Recovery on a mild afternoon (§3.3).**
   - Option: when the 24-hour average is mild (above roughly 55 °F) and the gap is 1 °F, enter boost, not recovery.
   - Measure overshoot hours as well as time short in `mild_raise`, `mild_return` and a replay of 12-07.
4. **Release in cold weather (§3.5).** Make release require low load, e.g. 24-hour outdoor average above a threshold, or the floor minimum well below the cap.
5. **First taper after a raise (§3.1).**
   - Option: don't taper until the floor has reached its learned level, or until assist has run for a minimum time.
   - Measure with a 65 → 70 raise replay at about 50 °F, which the simulator now reproduces (calibration doc §3).

Next field check: the next cold spell, ideally with a day below 35 °F, which
neither week has had. That will show whether the floor hits its cap and
whether assist then holds continuously, as the simulator predicts.
