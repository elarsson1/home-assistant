# Simulator room and floor model against field data, week of 2026-11-28

> Superseded in part by [heat_stage_sim_calibration_2026-12-11.md](heat_stage_sim_calibration_2026-12-11.md),
> which refits these parameters on two weeks of data and adds a fast mass node, an
> integrating Tekmar air loop and rest-of-house heating. `CALIBRATION_2026_12_05` in
> `simulator.py` reproduces the model described here.

This note checks the thermal model in `tools/heat_stage_sim/simulator.py`
(`RoomModel`) against a week of Living Room history. Suggestions 1 and 2 in
section 3 have been applied to the simulator; section 5 has the
before/after comparison. The controller is unchanged (decision of
2026-12-05): it waits for the colder week to refine the model, then more
simulations, and only then controller suggestions based on the field
evaluation and the refined simulator.

**Data.** The history is in `data/heat_stage/2026-11-28_2026-12-05/`
(retrieval: [heat_stage_data_sources.md](heat_stage_data_sources.md)).

**Method.** `tools/heat_stage_sim/calibrate_room.py` replays the model's
floor and room equations minute by minute. Its inputs are the measured
radiant calling state (`climate.living_room_radiant` hvac_action, which is
authoritative) and the measured outdoor temperature. It fits parameters
against:
- the room temperature, from the AirGradient shifted into the Tekmar's frame (field evaluation doc, method note)
- the Tekmar floor probe, counting only error beyond its 1 °F resolution

**Window.** 2026-11-29 14:30 → 12-04 22:00 (127 h), with the heat pump off
throughout. It starts with a clean 27-hour coast with the radiant off: the
setpoint dropped 70 → 65, the floor fell 81 → 66 and the room fell 70.6 → 65.0.
After that the radiant ran alone at 65 °F with the outdoor between 41 and
57 °F.

Command for the suggested fit (parameter indices are listed in the script):

```
FIX="0=1.6667,1=20,2=6,4=0" python3 tools/heat_stage_sim/calibrate_room.py \
    data/heat_stage/2026-11-28_2026-12-05 \
    2026-11-29T14:30:00-05:00 2026-12-04T22:00:00-05:00 35789 --trace
```

## 1. Results

| Model | Room RMSE | Floor RMSE beyond ±0.5 |
|---|---|---|
| Current `RoomModel` (only the starting floor temperature fitted) | 3.98 °F | 5.60 °F |
| Current + `SUPPLY_TO_FLOOR` fitted (1.06) | 2.70 | 2.98 |
| Current + `SUPPLY_TO_FLOOR` 0.97 + building-mass node (capacity 129, coupling 7.1) | **0.54** | **1.40** |
| Same, also freeing `FLOOR_TO_ROOM` and `FLOOR_CAPACITY` | 0.53 | 1.41 (they stay at 1.65 and 18.4) |
| Large single room capacity (70–300) with an interior node | 0.26–0.30 | 1.32–1.36 |

The last row fits the slow data slightly better but can't be right. On
12-04 the room rose 3 °F in 37 minutes with the heat pump running, which
rules out a room time constant of 8–26 h. The fast-air-plus-mass model
predicts that recovery well: with capacity 6, mass coupling 7.1 and 45 units
of heat-pump output, the rise is 45 / (1 + 1.67 + 7.1) × (1 − e^(−0.62/0.61)),
about +2.9 °F, against +3.0 measured. The current model gives about +4.0 °F.

## 2. What holds and what doesn't

| Assumption | Current | Field data | Verdict |
|---|---|---|---|
| Floor time constant `FLOOR_CAPACITY / FLOOR_TO_ROOM` | 12 h | 11–12 h in every fit. The coast from 81 to 66 °F matches about 0.8 °F/h at a 10 °F floor-to-room difference. | **Holds** |
| Steady-state floor `Tr + 0.6 (Tr − To)` (`FLOOR_TO_ROOM` = 1/0.6) | 0.6 | 0.58 and 0.63 on the settled heating days 12-02 and 12-03. 0.52 over the whole stretch with the heat pump off, which includes the post-70 °F discharge. | **Holds** |
| `SUPPLY_TO_FLOOR` | 0.7 | Relative to `FLOOR_TO_ROOM`, about 0.59 in every fit (current 0.42). With `FLOOR_TO_ROOM` kept, **about 0.95–1.0**. | **Too low.** At the measured 28% duty the current model loses about 4 °F over the week; in closed loop it would call more than the real Tekmar does. |
| Supply temperature `100 + (70 − To)`, capped at 140 | | Measured during living-room-only calls: 121–123 °F, against 123 from the model. | **Holds** |
| Navien boost after 15 min of continuous call | | Calls rarely last more than 12 min (90th percentile 9.2 min), so boost is barely used. A few calls over 30 min reached about 131 °F supply. | Not tested |
| `TEKMAR_CYCLE_MINUTES` | 14 | On + off period median 13.4 min. On-time median 4.1 min (10th–90th percentile 2.1–9.2). | **Holds** |
| Room node only: `ROOM_CAPACITY` 6, loss to outdoor, coupling to floor | 2.25 h time constant | The room coasted much more slowly than the model and held flat at 65.5–65.7 for 10 h on 11-30 with the floor only about 3 °F above it. The model said −1.1 °F/h. | **Missing a node:** the building's mass and the rest of the house |
| Tekmar air loop: 50% duty at setpoint, linear over ±1.5 °F | | In radiant only: about 0% at 0.75 °F over setpoint, 0.20 at 0.5 over, 0.30 at setpoint, 0.40 at 0.5 under, about 0.55 at 1 under (from the Tekmar reading 1 short). | **Lower and steeper** than modeled. The room sits about 0.6–1 °F cooler for the same duty. Load and error are confounded, so treat this as indicative. |
| `FLOOR_LOOP_DUTY_POINTS` (`(-2,0) (-1,.05) (0,.55) (1,.72) (2,1)`) | | Measured duty, including the air loop: −1: 0.40, 0: 0.62, +1: 0.81, +2: 1.0. One stretch at −2 showed 0.17. Each bin has only 4–12 h of data. | **Roughly holds,** perhaps (0, 0.6) and (1, 0.8). Too little data to change. |
| Solar gain | none | A daytime sinusoid fits to zero in the mass model. There's no solar sensor (the GW3000B has no enabled solar or UV entity). | No evidence this week (mostly mild, and possibly cloudy) |

## 3. Suggested simulator changes

Suggestions 1 and 2 were applied on 2026-12-05 (section 5). Suggestion 3
waits for the colder week.

1. **Raise `SUPPLY_TO_FLOOR` from 0.7 to about 0.95.** This is the clearest
   finding: it alone cuts the replay error by a third, and it is stable
   across every structural variant (it always comes out at about 0.59 ×
   `FLOOR_TO_ROOM`). Expect lower simulated radiant duty, and a floor
   minimum that has more effect per degree.
2. **Add a building-mass node** between the room air and the house. The
   room exchanges heat with it, and the floor and the heat pump keep heating
   the air:

       room:  ROOM_CAPACITY dTr/dt = FLOOR_TO_ROOM (Tf − Tr) − (Tr − To) − MASS_COUPLING (Tr − Tm) + Q_hp + gains
       mass:  MASS_CAPACITY dTm/dt = MASS_COUPLING (Tr − Tm)

   Start with `MASS_COUPLING` ≈ 7 and `MASS_CAPACITY` ≈ 130 (mass time
   constant about 18 h), and keep `ROOM_CAPACITY` 6 for the air. Initialize
   the mass at the room temperature in `simulate()`'s warm-up. It represents
   the furniture, walls and the open connection to the den and the rest of
   the house, which the other zones hold near the same setpoint.

   Consequences to look at in the scenarios:
   - Setpoint raises and returns from away get slower, because heat also
     goes into the mass.
   - Setbacks coast down more slowly.
   - The heat pump's fast first-hour gain in recovery is about 25% smaller.
   - The fireplace and party gains are absorbed more.

   The coupling is identified mainly by the one 27-hour coast; a second
   transient in the colder week would firm it up.
3. **Optionally, flatten and shift the Tekmar air loop** toward the measured
   curve, e.g. `AIR_LOOP_DUTY_POINTS` against (setpoint − room) of
   `(-0.75, 0) (-0.5, 0.2) (0, 0.3) (0.5, 0.4) (1, 0.55) (1.5, 1.0)`, in
   place of `0.5 + error / 3`. The lower, steeper curve means the room sits
   on the cool side of the setpoint in radiant only, as observed (12-01 and
   12-02 averaged 0.3–0.4 °F under). Change this after 1 and 2, because a
   larger `SUPPLY_TO_FLOOR` also lowers the duty.
4. **Keep** `FLOOR_TO_ROOM`, `FLOOR_CAPACITY`, `TEKMAR_CYCLE_MINUTES`, the
   supply curve and `HEAT_PUMP_SENSOR_OFFSET` (the learned offset's median
   is −1.42 against −1.5).

## 4. Open questions for the colder week

- **Floor residuals have a pattern** that no variant removes:
  - On the 12-01 recharge the probe rose faster than the model (74 against 71 after 6 h).
  - It then held flat (75 for 18 h, 77 for 18 h) where the model swung ±2 °F.
  - On 12-04 it declined more slowly (73 against 70.6).

  That points to a probe that sees a slower, deeper part of the slab than
  the single floor node, possibly a second slab layer. Next week, also pull
  the boiler return during long calls. The boiler-side supply − return
  difference is only 0.4–2 °F at 6.5% minimum fire, so it can't measure
  heat into the slab.
- **Heat pump output** (`HEAT_PUMP_FULL_OUTPUT` 45) can't be fitted without
  an observable run state. The 12-04 recovery agrees with 45 once the mass
  node is in, but that's a single event. Assist periods in the cold week will
  give more.
- **Solar:** check for a disabled solar or UV entity on the Ecowitt (the
  search can't see disabled entities without `ha_mcp_tools`). Without one,
  sunny cold days will show up as unexplained daytime residuals.
- **The rest of the house:** when the living room setpoint differs from the
  other zones, the mass coupling makes that difference costly. Watch for it
  if a schedule ever splits them.

## 5. Applied: suggestions 1 and 2, and the re-run (2026-12-05)

### 5.1 Changes in `simulator.py`

- `SUPPLY_TO_FLOOR`: 0.7 → **0.95**.
- A building-mass node, `MASS_COUPLING` **7.0** and `MASS_CAPACITY` **130.0**,
  exchanging heat with the room air (`mass_temp`, written to the rows as
  `mass_true`).
- `simulate()` starts the mass at the schedule's first setpoint. Its 18-hour
  time constant is too slow for the 36-hour warm-up to settle it from the
  default starting room temperature of 68. Without this, the away scenarios
  started with the house "held at 60" actually at about 64 °F.
- `UNCALIBRATED_MODEL = dict(SUPPLY_TO_FLOOR=0.7, MASS_COUPLING=0.0)`,
  passed as `heat_pump_model`, reproduces the old model. It was checked row
  for row against the previous `simulator.py` in all 19 cases.

The scenario charts and tables in the design and scenarios docs, the
handoff and the README still show the old model (the scenarios doc now says
so). Regenerate them after the colder week's calibration rather than now.

### 5.2 Validation against the one heat-pump event (12-04 raise 65 → 70)

The raise was replayed at 49 °F outdoor (the field event was at 48–52), with
the realistic head and revision 6.1, after a 3-day warm-up at 65. This event
was not used in the fit.

| | Old model | Calibrated | Field |
|---|---|---|---|
| Room at 65 before the raise (true) | 65.10 | **65.47** | 65.46 |
| +3 °F reached | 29 min | **40 min** | ~37 min |
| 69 °F reached | 38 min | **52 min** | ~45 min |
| 70 °F reached / peak | 48 min / 70.64 | **85 min / 69.94** | ~88 min / 70.0 |
| Drop of the room in the first ~30 min after returning to 65 | 0.9 °F | 2.1 °F | **~0.5 °F** |
| Heat pump off after the drop back to 65 | 82 min | 167 min | 95 min |

The rise now matches the field closely. The coast after the drop is too fast
in the calibrated model. The air is pulled toward a mass that warmed only
about 0.7 °F during the 88-minute raise, while in the field the room coasted
slowly. Something near the air, such as furniture and surfaces, warms with
the room on a time scale of hours. A single slow mass can't represent that,
and the slow heat-pump-off data from this week couldn't separate the two.
**Next calibration: fit a second, faster mass node, including heat-pump
events from the cold week.** The late heat-pump-off time (167 min) reflects
the same slow assist exit the field showed (95 min, field evaluation section
3.2); in the model the room falls faster, so the level chases the window
bottom for longer.

### 5.3 Scenario suite, revision 6.1, realistic head

`realism_eval.py` covers 838 h: the ten scenarios, this week's forecast,
the steady sweep and the four winter scenarios.

| | Old model | Calibrated |
|---|---|---|
| Controlled time | 792 h | 770 h (slower settling after setpoint changes) |
| Within ±1 °F | 97.1% | **98.1%** |
| Within ±1.5 °F | 99.3% | **100.0%** |
| More than 1 °F below / above | 0.9% / 1.9% | 0.2% / 1.7% |
| More than 2 °F off | 0.2% | 0.0% |
| Heat pump turn-ons | 50 | **26** |
| Setpoint changes | 1265 | **960** |
| Modeled compressor starts | 446 | 300 |
| Hours reading short | 166 | 133 |
| **Hours 2 °F short** | 6.2 | **13.7** |
| Hours reading over | 93 | 78 |
| Heat pump full-load hours | 145 | **163** |
| Recovery minutes (head idle) | 471 (17) | **922** (0) |

The other five head conditions show the same pattern. With the calibrated
model, 6.1 is within ±1 °F 97.8–98.3% of the time under every head model (it
was 93.7–97.8%), and 2 °F short 13.7–13.9 h (it was 6.1–7.6). For 5.2 under
the realistic head: within ±1 °F 86.5% → 92.8%, 2 °F short 24.0 → 20.9 h,
turn-ons 282 → 228. The ranking of the revisions is unchanged.

**Why:** the stronger floor carries more of the load, so mild and moderate
weather needs the heat pump less or not at all. This week's forecast and the
steady 40 °F case go from 7–9 turn-ons and about 31 h of assist to none.
That matches the field week, where the house held 65 at 41–57 °F outdoor
without the heat pump. But every return from a setback now also has to warm
the building mass. Recoveries take about twice as long, the room stays 2 °F
short for longer, and the heat pump runs more on those days.

### 5.4 Per scenario (6.1, realistic head; old → calibrated)

| Case | Within ±1 °F | Over 1 °F | Mean error | Tekmar duty | Turn-ons | HP full-load h | Assist h |
|---|---|---|---|---|---|---|---|
| cold_front | 98 → 100% | 0 → 0% | −0.06 → −0.07 | 0.66 → 0.58 | 1 → 1 | 4.6 → 2.7 | 15.0 → 13.2 |
| fireplace (gains) | 75 → 88% | 22 → 12% | +0.43 → +0.08 | 0.56 → 0.54 | 2 → 1 | 1.0 → 0.3 | 6.0 → 1.2 |
| setback | 95 → 100% | 0 → 0% | −0.16 → −0.15 | 0.57 → 0.48 | 2 → 2 | 3.9 → 4.2 | 12.6 → 12.1 |
| mild_party (gains) | 37 → 55% | 63 → 45% | +2.11 → +0.84 | 0.23 → 0.28 | 0 → 0 | 0.2 → 0.0 | 3.1 → 0.0 |
| deep_cold | 100 → 100% | 0 → 0% | −0.18 → −0.25 | 0.72 → 0.57 | 1 → 1 | 8.7 → 7.5 | 23.1 → 20.2 |
| away_return | 80 → 67% | 19 → 33% | +0.31 → +0.35 | 0.55 → 0.58 | 2 → 1 | 1.8 → 7.5 | 5.3 → 7.3 |
| cold_snap_setback | 97 → 98% | 2 → 0% | −0.12 → −0.17 | 0.69 → 0.48 | 0 → 0 | 12.4 → 11.1 | 22.9 → 16.8 |
| raise_after_assist | 95 → 100% | 2 → 0% | −0.01 → −0.14 | 0.70 → 0.64 | 1 → 1 | 1.6 → 2.8 | 6.8 → 6.4 |
| mild_raise | 100 → 100% | 0 → 0% | −0.23 → −0.19 | 0.64 → 0.64 | 1 → 2 | 0.3 → 0.9 | 0.2 → 5.4 |
| quiet_45 | 100 → 100% | 0 → 0% | −0.38 → −0.06 | 0.75 → 0.55 | 0 → 0 | 0 → 0 | 0 → 0 |
| this_week | 100 → 100% | 0 → 0% | −0.12 → −0.06 | 0.67 → 0.56 | 7 → 0 | 4.4 → 0.0 | 30.6 → 0.0 |
| steady 40 °F | 100 → 100% | 0 → 0% | −0.09 → −0.29 | 0.71 → 0.64 | 9 → 0 | 4.4 → 0.0 | 32.4 → 0.0 |
| steady 35 °F | 100 → 100% | 0 → 0% | −0.16 → −0.13 | 0.71 → 0.60 | 2 → **8** | 7.6 → 4.8 | 45.8 → 35.9 |
| steady 30 °F | 99 → 100% | 0 → 0% | −0.17 → −0.19 | 0.71 → 0.55 | 1 → 0 | 10.8 → 9.8 | 47.1 → 47.7 |
| steady 25 °F | 100 → 100% | 0 → 0% | −0.16 → −0.27 | 0.71 → 0.55 | 0 → 0 | 16.2 → 14.7 | 48.0 → 47.5 |
| cold_spell | 99 → 100% | 0 → 0% | −0.16 → −0.20 | 0.71 → 0.58 | 9 → 3 | 30.1 → 23.1 | 118 → 96 |
| cold_return | 98 → 100% | 0 → 0% | −0.15 → −0.23 | 0.71 → 0.59 | 3 → 1 | **26.2 → 41.5** | 85 → 72 |
| mild_return | 90 → 90% | 10 → 9% | +0.19 → +0.12 | 0.54 → 0.58 | 4 → 3 | **4.3 → 14.2** | 18.0 → 29.2 |
| boost_return | 92 → 96% | 7 → 3% | +0.02 → +0.03 | 0.62 → 0.61 | 5 → 2 | **6.0 → 17.3** | 21.5 → 35.9 |

Notes:
- **away_return's lower band is all before the return.** At the 60 °F setback both models hold the room about 1.1 °F over (the modeled Tekmar sits warm at low duty, suggestion 3). After the return, the calibrated model is within ±1 °F 100% of the time once settled, but it takes 131 min to get within 1 °F of 68 (old model: 49 min).
- **Tekmar duty drops by about 0.1–0.15** across the board. Under 6.1 the modeled duty at 65–68 °F in mild weather is now 0.5–0.6. The field week measured 0.26 at 65 °F and a 49 °F outdoor average, so the air loop (suggestion 3) still overstates duty.
- **steady 35 °F** re-arms the heat pump more often (2 → 8 turn-ons). That's the mild-weather night-time re-arming noted as open item 9.8 in the handoff, now at a colder temperature because the radiant carries more. Watch for it in the cold-week field data.
- **The winter returns** (`winter_report.py`): cold_return reads short 22% → 29% and is 2 °F short 1% → 6% of the time, with 41.5 full-load hours instead of 26.2. In the cold-spell dropout cases 6.1 now spends 0 minutes 2 °F short (before: up to 3). In the 2-hour dropout during the cold return it is short for the whole window (300 min 2 °F short, against 71 before), because the recovery itself is slower.

### 5.5 What this means (no controller change)

The controller ranking and the case for 6.1 are unchanged. What has moved:
1. **Mild weather is now the radiant's job.** The real house showed the same.
2. **Returns from setback, and setpoint raises in general, are the weak spot.** That is now the case to evaluate in the field and to tune once the model is refined. Possible levers, later: recovery start thresholds, arming the heat pump sooner on a large raise, and pre-heating before a known return.
3. **The model's coast after a drop is too fast,** so anything in the simulator that depends on the coast down after a setpoint decrease (taper timing, the assist exit) is pessimistic until the second mass node is in.
