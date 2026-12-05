# Heat stage controller: field evaluation, week of 2026-11-28

Living Room zone, real Home Assistant history from 2026-11-28 00:00 to
2026-12-05 09:26 (HA local time, America/New_York). Revision 5.2 ran until the
6.1 deploy restart at **2026-11-30 01:33**, and revision 6.1 ran after that.
The raw data is in `data/heat_stage/2026-11-28_2026-12-05/`, and the numbers
below come from `python3 tools/heat_stage_sim/field_eval.py <dir> --split
2026-11-30T01:33:00-05:00`. Retrieval is described in
[heat_stage_data_sources.md](heat_stage_data_sources.md).

**How the true temperature is measured.** The AirGradient is shifted into the
Tekmar's frame. Each whole-degree change in the Tekmar reading pins the true
temperature at the half degree between the two readings, and the shift is
interpolated between those points (data sources doc, section 3). There were
158 such points; the median shift was +0.54 °F, ranging from −0.18 to +1.72.
After each setpoint change, the time until the room first gets within 1 °F of
the new setpoint is left out of the comfort figures, as in the simulator.

## 1. Summary

- **Comfort under 6.1: the true temperature was within ±1 °F 100% of controlled time (114.8 h), and within ±0.5 °F 72.5% of it.** The mean error was +0.02 °F (worst −0.95 / +0.99). The Tekmar never read 2 °F short; it read 1 short 2.7% of the time.
- **The week was mild,** with outdoor temperatures from 41 to 57 °F (mean 49). At the held 65 °F the controller never needed the heat pump: 112 of 128 hours were radiant_only, and two boost episodes held the room without arming assist.
- **Only one assist episode ran under 6.1,** and it came from a setpoint raise from 65 to 70 at 12-04 22:52 that lasted 88 minutes. The heat pump command behavior was what 6.1 promised:
  - 1 turn-on
  - 5 setpoint changes in 183 minutes of heat mode
  - at least 12.8 minutes between changes, with no Kumo echo (risk 9.2 cleared)
  - 1 reversal

  For comparison, 5.2 on 11-28/29 had 6 turn-ons and 21 changes, 9 of them less than 10 minutes apart (the shortest 12 s apart). It also had 15 reversals, flipping 67 ↔ 69.
- **Observation: after the setpoint dropped back to 65, the heat pump stayed in heat for 95 more minutes,** with the room reading 70 (5 °F over). Section 3.2 explains why: the level had to walk down to a window bottom that kept moving down. The simulator showed about 20 minutes for the similar setback coast-down (scenario 3). The 70 °F raise came from the airport presence automation, and the drop back to 65 from switching presence to ExtAway by hand, so this is an unusual sequence. **Decision (2026-12-05): no controller change based on this run.**
- **Not exercised this week:** sustained cold-weather assist, taper hand-backs to assist, a level held at the window edges, and dropouts during assist. The handoff's watch items 2–4 still need a cold spell.

## 2. Numbers

| | 5.2 (11-28 00:00 → 11-30 01:33) | 6.1 (11-30 01:33 → 12-05 09:26) |
|---|---|---|
| Hours | 49.5 | 127.9 |
| Radiant setpoint | 65 for 25.9 h, 70 for 23.6 h | 65 for 126.4 h, 70 for 1.5 h |
| Outdoor min / mean / max | 44.1 / 48.6 / 53.4 | 41.0 / 49.2 / 56.8 |
| Controlled time (settling excluded) | 22.5 h | 114.8 h |
| True within ±1 °F | 100% | 100% |
| True within ±0.5 °F | 47.4% | 72.5% |
| True mean error (min / max) | −0.16 (−0.99 / +0.68) | +0.02 (−0.95 / +0.99) |
| Tekmar reading −1 / 0 / +1 | 33.9% / 49.0% / 17.1% | 2.7% / 81.3% / 16.1% |
| Tekmar 2 °F short | 0 min | 0 min |
| Stage hours | radiant_only 31.6, boost 12.8, assist 4.1, recovery 1.0 | radiant_only 112.2, boost 11.7, assist 2.2, release 0.9, recovery 0.6, taper 0.25 |
| Heat pump turn-ons | 6 | 1 |
| Heat pump setpoint changes (per hour in heat) | 21 (4.1/h) | 5 (1.6/h) |
| Changes < 10 min apart / shortest gap | 9 / 0.2 min | 0 / 12.8 min |
| Direction reversals | 15 | 1 |
| Radiant duty, calls, median call | 38.2%, 170, 5.2 min | 25.7%, 423, 4.1 min |
| Den radiant duty | 9.9% | 2.5% |
| hp_offset median (range) | −1.40 (−1.90 … −0.24) | −1.42 (−1.91 … −0.64) |
| MHK2 dropouts detected | 3 (91, 82, 79 °F on 11-29) | 2 (73 on 12-03, 74 on 12-04) |

The two periods are not directly comparable. The 5.2 period includes almost
a day at 70 °F with four assist arm/disarm cycles; the 6.1 period is almost
all 65 °F in mild weather. The difference in the ±0.5 °F share is mostly
weather and setpoint, not the controller. The radiant-only stage leaves
control to the Tekmar's own air loop, and the room sits on the lower rounding
edge of the 65 reading, near 64.5 true, on colder days.

### Per day (local)

| Day | Outdoor min / mean | heat_today (h) | LR duty | Den duty | True mean err (min) | Stages (h) |
|---|---|---|---|---|---|---|
| 11-28 | 44.1 / 47.5 | 8.0 | 33.6% | 12.2% | −0.39 (−0.99) | radiant_only 16.8, boost 4.5, assist 1.7, recovery 1.0 |
| 11-29 | 44.2 / 49.3 | 10.9 | 45.3% | 8.3% | −0.08 (−0.90) | radiant_only 13.2, boost 8.3, assist 2.4 |
| 11-30 | 47.4 / 52.4 | 0.5 | 1.8% | 0.0% | +0.44 (−0.37) | radiant_only 24.0 |
| 12-01 | 43.7 / 46.2 | 6.9 | 29.0% | 1.7% | −0.38 (−0.70) | radiant_only 20.0, boost 4.0 |
| 12-02 | 41.0 / 44.8 | 12.7 | 52.8% | 5.1% | −0.28 (−0.65) | radiant_only 16.1, boost 7.0, release 0.9 |
| 12-03 | 42.3 / 47.6 | 9.2 | 38.6% | 4.5% | +0.26 (−0.34) | radiant_only 24.0 |
| 12-04 | 48.4 / 52.8 | 3.4 | 13.8% | 2.2% | +0.14 (−0.95) | radiant_only 22.9, recovery 0.6, assist 0.5 |
| 12-05 (partial) | 54.5 / 55.0 | 0.2 | 2.6% | 0.0% | −0.07 (−0.12) | radiant_only 6.8, assist 1.7, boost 0.8, taper 0.2 |

Radiant duty follows outdoor temperature closely. The 11-30 near-zero day
followed the 11-28/29 period at 70 °F, when the floor was charged to 82 °F.

## 3. Episodes under 6.1

### 3.1 Boost at 65 °F (12-01 02:00–06:00, 12-02 14:29–22:22)

Both episodes were started by the Tekmar reading 64 for 20–40 minutes, with
the true temperature at about 64.5, sitting on the rounding edge. Boost raised
the floor minimum and the room recovered without arming the heat pump:
- 12-01: the floor minimum went to 70 and the true temperature held at about 64.5–64.6 for the full boost. Boost ended after 4 h.
- 12-02: the floor minimum went to 77–78 and the room climbed to about 65.5 over 6 h.

On 12-02, release began at 18:25. A 2-minute flicker of the Tekmar to 64 at
18:28 returned it to boost, which restarted the 180-minute boost timer, so
release did not happen until 21:30. This is as designed: a short reading in
release goes back to boost. The cost was about 3 more hours at a floor
minimum of 77 with the room already at or above 65 true. If this happens
often, consider requiring the short reading to persist for a run, or not
resetting the boost timer on a return from release.

### 3.2 Setpoint raise 65 → 70 and back (12-04 22:52 – 12-05 02:40)

At 22:52 the radiant, den and Mitsubishi setpoints all changed together.
This was the airport presence automation reacting to the return from the
trip. The house was not actually going to be occupied, so at 00:20 presence
was set to ExtAway by hand, which reset the setpoint to 65.

| Time | Event |
|---|---|
| 22:52 | Recovery. The heat pump turned on at 67, then went to 68 at 23:05 and 69 at 23:25 as the head's reading rose (rate limit respected). True temperature 65.5 → 68.5 in 37 min. |
| 23:29 | Assist, level seeded at 68.5. True temperature reached 69 at about 23:37 and 70.0 at 00:20, without overshoot. The level peaked at 68.96. |
| 00:20 | The setpoint dropped back to 65 with the room reading 70. The stage stayed **assist**. |
| 00:22–01:40 | The heat pump setpoint stepped 68 → 67 → 66 as the head's reading fell from 70 to 68. The level walked 68.7 → 66.0. |
| 01:40 | Taper (level at the window bottom = head reading − 2 = 66), lasting 15 min. |
| 01:55 | Boost, heat pump off, 95 min after the setpoint drop. |
| 02:40 | radiant_only. The room reached 68 true at 03:00 and then coasted down. |

The taper gate for "the room reads over" needs the level at the window bottom
(head reading − 2). The window bottom moves down as the room cools, and the
level falls only at its settle rate, so it chased a moving target for 80
minutes. The heat pump setpoint was at or below the head's reading
throughout, so the head was probably idle for most of it (hvac_action is
fabricated and can't confirm this). The comfort and energy cost was likely
small, but the heat pump stayed in heat mode the whole time. The simulator's
setback case (scenario 3) tapered 20 minutes after the setback.

Options if this recurs (not acted on; see the decision in section 1):
- (a) When the room reads over by more than `recovery_start_error`, or after a setpoint decrease of 2 °F or more, go straight to taper, or seed the level to the window bottom.
- (b) Clamp the level to the window, which already exists as a reseed when it is out by more than 1 °F, and test against `level_at_bottom` with a tolerance.

The rate limit was not visibly binding. The recovery commands were 13 and 20
minutes apart, and the first lower setpoint after the 00:20 drop went out at
00:22, nearly an hour after the previous change.

## 4. Other observations

- **hp_level** stayed at its initial 40.0 from creation until the first assist. That is harmless, because it is seeded on entry. **hp_last_change** reset to 2026-11-26 00:00 at creation (11-30 01:38), so the first command was not rate limited, as intended.
- **hp_offset** under 6.1 had a median of −1.42 (range −1.91 to −0.64), matching the doc. Both MHK2 dropouts under 6.1 were caught by the 3 °F test; neither happened in assist.
- **Kumo:** 41 coordinator "Failed to update" errors over the week (22 for the Living Room), clustered on 11-29 morning, 11-30 03:49–04:53 and 12-03/04. None fell inside the 6.1 assist episode. HA restarted 7 times in the window (see `ha_log_findings.txt`).
- **The den calls more than the data sources doc assumed:** 136 calls, about 8 h, at a setpoint of 65 (and 70 during the same raises). Overnight on 12-02 and 12-03 it ran about 2 min on and 14.5 min off. Boiler mode 16 cannot be taken as the Living Room without the cross-reference.
- **The Tekmar calls short and often:** median 4.1 min, 423 calls over 128 h, with the longest 49 min. Keep this in mind for `TEKMAR_CYCLE_MINUTES` (14 min) in the RoomModel.

## 5. Next

1. Calibrate the simulator's room and floor model against this week's data: [heat_stage_sim_calibration_2026-12-05.md](heat_stage_sim_calibration_2026-12-05.md).
2. Repeat this evaluation at the end of the week of 2026-12-07, when colder spells are expected. That should cover watch items 3 and 4: the level at the window edges, and how often taper hands back to assist.
