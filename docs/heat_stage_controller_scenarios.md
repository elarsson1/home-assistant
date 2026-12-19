# Heat stage controller: control logic explained with scenarios

Companion to [heat_stage_controller_design.md](heat_stage_controller_design.md). Written 2026-11-27, updated for revisions 5.1 and 5.2 on 2026-11-28. Updated for revision 6.1 on 2026-11-30: the scenarios, their charts and the steady-state runs show revision 6.1 with the realistic heat pump head (below), and the revision-against-revision sections keep the revisions and the plain head they were written with. Revision 6.1 changes only how the controller runs the heat pump, and adds a taper stage after assist; its winter scenarios are in the section "Revision 6.1: the heat pump in assist", and its full comparison is in the design doc, section 12.

**Model note (2026-12-05):** the numbers and charts in this document come from the room model *before* its calibration against field data. The simulator now has a building-mass node and a larger `SUPPLY_TO_FLOOR` ([heat_stage_sim_calibration_2026-12-05.md](heat_stage_sim_calibration_2026-12-05.md), section 5, has the before/after comparison). A second calibration ([heat_stage_sim_calibration_2026-12-11.md](heat_stage_sim_calibration_2026-12-11.md)) changed the model again: a fast mass, an integrating tekmar air loop and rest-of-house heating. Its section 7 compares the suites on the 12-05 and current models. A third on 2026-12-18 ([heat_stage_sim_calibration_2026-12-18.md](heat_stage_sim_calibration_2026-12-18.md)) refitted it to 19 days as one run. `heat_pump_model=UNCALIBRATED_MODEL` reproduces the numbers below; this document will be regenerated together with the next controller revision.

Every number and chart here comes from a simulation: the package's logic ported line by line to Python and run against a two-node room and floor model of the Living Room tuned to the observations in the design doc. The simulator and the script that regenerates every chart live in [`tools/heat_stage_sim/`](../tools/heat_stage_sim/). Read the results as behavior, not as forecasts.

## Summary

The stages form an escalation ladder. Shortfall moves the controller up one step at a time, radiant only → boost → assist, and a 2 °F gap from any stage takes a shortcut to recovery. Coming down is one step at a time: recovery → assist → taper → boost → release → radiant only.

Within that ladder, the learned floor level is what lets the room sit at setpoint instead of drooping below it: the 1 °F nudge says which way to move the floor, the level remembers where the floor has to be. When the room reads at setpoint the nudge has nothing to act on, so a rule built on the floor reading leaves the floor minimum at the floor reading, where the tekmar's floor loop runs about 55% and the floor sags. The level keeps the minimum a degree above the floor it actually produces, so the tekmar keeps running about 72% and the room stays put; when the room does read short, the level plus the nudge takes the minimum to floor + 2 and the floor loop runs flat out. Simulated at a steady 45 °F outdoors, the room read setpoint 85% of the time with the level, 55% with the nudge alone and 17% with the tekmar alone.

Revision 5 changed how recovery ends. Up to revision 4.1 recovery handed back to boost or radiant only with the staging integrator at 0. When the floor was behind the load, the room lost its degree again before assist could arm and went straight back into recovery: 19 times in a simulated cold front. Recovery now always hands off to assist, which finishes the gap on the tekmar reading, pushes the floor a degree above its reading and keeps the heat pump armed until the room holds. Time 2 °F short fell sharply in every scenario where the floor falls behind, at the cost of more heat pump hours.

Revision 5.1 changed how boost ends. Boost used to end only when the floor minimum was under the floor reading, which in boost happens only when the room reads over, so a boost with a well-learned level never ended, even in weather the tekmar handles alone. A new `release` stage now follows three quiet hours in boost: it steps the floor minimum down a degree every 30 minutes to 2 °F under the floor reading, where the tekmar's floor loop adds nothing, and hands over to radiant only if the room holds. If the room reads short, boost resumes with its level intact.

Revision 5.2 lets boost push harder. The top of the floor-minimum window moved from floor + 1 to floor + 2, where the tekmar's floor loop calls continuously, while the nudge stays at 1 °F, so boost only gets there when the learned level plus the nudge asks for it: the room reads short with the level at least half a degree above the floor. Assist stays at floor + 1. At 42 to 45 °F outdoors this cuts the time the room reads short by half or more and removes nearly all heat pump starts; at 40 °F the gain is smaller, and colder, the floor is at its cap and nothing changes.

Revision 6.1 changes how the controller runs the heat pump. Up to 5.2 assist set the heat pump to its own reading + 1 °F while the tekmar read short and − 1 °F otherwise, flipping it on every flicker of the whole-degree reading; in the simulator the compressor started several times an hour in cold weather. Assist now gives the heat pump a slow PI loop of its own, in its own sensor's frame: a learned level, half a degree higher while the room reads short and 2 °F lower while it reads over, kept within 2 °F of the head's reading and changed at most once every 10 minutes. It hands over to a new taper stage, which steps the heat pump down before boost takes over, only once the level has backed the heat pump off on its own (or, with the room reading over, has reached the bottom of its window). Recovery also works from the head's reading, and the freeze rest no longer uses the learned offset. In real cold assist now holds around the clock with the heat pump modulating. The scenarios below show revision 6.1; its winter scenarios have their own section.

Two things to know:

1. The comfort measure is the band: the room's true temperature within 1 °F of setpoint either way. Over 792 simulated hours of controlled time revision 6.1 is within it 97% of the time against 87% for 5.2, nearly all of the difference being time 5.2 spends more than 1 °F under (12% against 1%). In boost the room still sits in the bottom half of the band, about 67.5 °F against 68, because every decision runs on whole-degree readings; revision 6.1's assist holds it nearer setpoint, with a slow swing of about ±0.75 °F.
2. On a fireplace evening, boost still hands straight to radiant only three hours after the last short reading while the room is warm (the room reads over, so there is nothing to test), and the level it held is discarded. With the new hand-off the sag afterwards is caught by assist, so this no longer matters much.

## The control structure

![Control structure: Home Assistant supervisor with staging integrator, state machine, heat pump loop and floor loop above the Mitsubishi and the tekmar](images/heat_stage_controller/control_structure.png)

The tekmar keeps its own two proportional loops and the Mitsubishi its own inverter control; Home Assistant only moves the floor minimum (the setpoint of the tekmar's floor loop) and the Mitsubishi's mode and setpoint. Each is an outer loop on room temperature over a local inner loop: the floor loop in boost, and from revision 6.1 the heat pump loop in assist. Living Room and Den run the same logic.

**The equipment.** The radiant floor is a Navien NFC boiler, monitored through NaviLink, feeding two zones, each run by a tekmar 561 thermostat with a room sensor and a floor sensor; "the tekmar" below means a zone's 561 and its floor. The heat pump is a Mitsubishi Smart Multi Hyper-Heat system with four indoor heads. The Living Room and Den heads, MLZ-KP one-way ceiling cassettes, are the ones controlled here, each through a Kumo Cloud Wi-Fi module and with an MHK2 wireless wall thermostat as its room sensor; "the Mitsubishi", or the heat pump, means the zone's head. The design doc describes the equipment in section 1.

## The six stages

![Revision 6.1 state machine: radiant only, release, boost, taper, assist and recovery with their transitions](images/heat_stage_controller/stage_machine.png)

Rules are checked in order on every run and the first match wins. "Short" means the tekmar reads 1 °F or more below setpoint. The 2 °F shortcut to recovery applies from every other stage, provided the heat pump has been off 15 minutes or is already in heat mode (resting, or running in assist or taper). The colors are the same in every scenario chart below: grey radiant only, purple release, blue boost, orange assist, yellow taper (revision 6.1 charts only), green recovery.

## How the floor minimum is set

The floor minimum is a floor setpoint for the tekmar's own proportional floor loop.

**In boost**, the controller sets it in two steps. First the PI output:

    floor minimum = learned level + nudge
    nudge = +1 (room reads short), 0 (at setpoint), -1 (reads over)

Then the result is clipped to a window around the floor reading and rounded to a whole degree. The level itself is never clipped.

| Room reads | Floor minimum allowed |
| --- | --- |
| Short or at setpoint | floor reading − 2 to floor reading + 2, and under the 85 °F cap |
| 1 °F over | floor reading − 2 to floor reading − 1 |
| 2 °F or more over | floor reading − 2 (stop holding the floor) |

**In assist and taper**, the radiant is behind by definition, so the floor minimum is held at floor reading + 1, a degree under the top of the window, unless the room reads over. (Holding it at floor + 2 through a long assist was simulated: it saved heat pump hours but overshot after setbacks and the fireplace.) The level stays frozen and is raised to the floor reading, if it is below it, when taper hands back to boost (in revision 5.2, when assist did). **In recovery** the floor minimum is left as it is, and **in radiant only** it is always 0.

**In release** the floor minimum steps down 1 °F every 30 minutes, from where boost held it at setpoint (the level, no higher than the top of the window) to floor − 2, the first step on entry. Boost usually holds the minimum at floor + 1, so release usually takes three steps and 90 minutes. The level does not learn in release.

![tekmar floor-loop duty against floor minimum minus floor reading](images/heat_stage_controller/floor_loop_duty.png)

**The heat pump setpoint** (revision 6.1). Every active setpoint is placed relative to the head's own reading, the sensor it controls on. In assist it is the heat pump level, plus 0.5 °F while the room reads short and minus 2 °F while it reads over (the larger step stops the overshoot after a sag), kept within 2 °F of the head's reading. The level rises 1 °F per 30 minutes while the room reads short, falls 1 °F per 120 minutes at setpoint and per 30 minutes over, and starts at the head's reading + the tekmar gap − 0.5 °F whenever assist starts. In taper the setpoint steps down 1 °F every 15 minutes to 2 °F under the head's reading. In recovery it is the head's reading + the tekmar gap (at least + 2 °F), and when resting in freeze-risk weather setpoint − 3 °F, with no offset. While the heat pump heats, its setpoint changes at most once every 10 minutes, in every stage. The design doc, section 8, has the details.

*From the observations in the design doc, section 7. The −1 °F point is a single 15-minute sample; points are joined for reading only.*

The window moves with the floor, so it limits how hard the floor is pushed at any moment, not where the floor can end up. A minimum held at floor + 1 or + 2 keeps asking for more as the floor climbs.

**Where the outer loop actually changes anything.** The tekmar's air loop runs 100% at 1.5 °F below setpoint, 50% at setpoint and 0% at 1.5 °F above, on a finer reading than it reports. The tekmar calls when either loop asks, so the floor minimum only matters when it asks for more than the air loop:

- **Room reads 1 °F short:** the air loop already asks for 67-100%. With the level half a degree or more above the floor, level + nudge rounds to floor + 2 and the floor loop calls continuously, which is more than the air loop asks for; with the level closer to the floor, the minimum is floor + 1 (about 72%), and the air loop decides. A shortfall that lasts lifts the level into the first case within about 45 minutes.
- **Room reads at setpoint:** the air loop asks for 33-67%. This is where the floor minimum decides the outcome, and in boost its position comes from the level. In assist this is also when the floor + 1 rule matters: the heat pump is satisfied, and the radiant keeps pushing.
- **Room reads over:** the air loop asks for less than 33%, and the minimum sits at least a degree under the floor, where the tekmar barely calls.

So in boost the level chooses the duty, at setpoint and when the room reads short:

| Level vs floor reading | Floor minimum at setpoint | Floor minimum while short | tekmar on-time from the floor loop |
| --- | --- | --- | --- |
| 1.5 °F or more above (stale, after the floor cooled) | floor + 2 (top of window) | floor + 2 | continuous |
| 0.5 to 1.5 °F above (the usual steady state) | floor + 1 | floor + 2 | about 72%, continuous while short |
| Within 0.5 °F | the floor | floor + 1 | about 55%, about 72% while short |
| 2 °F or more below (stale) | floor − 2 (bottom of window) | floor − 1 or lower | little or none; the air loop alone |

**How the level moves.** It moves 1 °F per 90 degree-minutes (`integral_minutes_per_degree`), which is 1 °F per 90 minutes with the room 1 °F off. It learns only in boost, only after the first 45 minutes, and only when the room is exactly 1 °F off:

| Room | Floor vs level | Level |
| --- | --- | --- |
| 1 °F short | floor above level − 1 | Rises; jumps to the floor reading first if the floor is above it |
| 1 °F short | floor 1 °F or more under the level | Holds: the floor is still catching up |
| 1 °F over | anywhere | Falls at the same rate, no jump down |
| At setpoint, or 2 °F or more off | anywhere | Holds |

Besides learning, the level is set in three places: to the floor reading on entering boost from radiant only, to the floor reading when recovery started from radiant only hands off to assist, and up to at least the floor reading when assist hands back to boost.

## What the integral adds: a steady 45 °F day

With the learned level the floor minimum sits at 82 °F and steps to 83 when the room reads short, and the room reads short 10% of the time; with the 1 °F nudge alone the room reads short 31% of the time, and the heat pump has to step in three times in 12 hours.

Three controllers were run against the same room: the tekmar alone (controller disabled), a nudge-only version where the floor minimum is built on the floor reading with no stored level, and the controller as written.

![Floor minimum over 12 hours at 45 F: nudge only flips between 81 and 82, the learned level holds 82 and lifts to 83 when the room reads short](images/heat_stage_controller/steady_45_floor_minimum.png)

**Why the nudge alone falls short.** In the model, holding 68 °F at 45 °F needs the floor near 81.8 °F. The nudge pushes the minimum to floor + 1 while the room reads short, and the room recovers. As soon as it reads 68, the nudge goes to zero and the minimum drops back onto the floor reading, where the tekmar only runs about 55%. The floor slips, the room sags back to 67, and the cycle repeats. The floor reading is its only memory, and "hold the floor where it is" lets it slip because the tekmar's floor loop droops too.

**What the level does instead.** The level sits at 82.0 °F, a degree above the 81 °F the floor actually settles at. That degree is the inner loop's own droop, learned. At setpoint the minimum stays at 82, the tekmar keeps the floor at 81 and a bit, and the room holds. When the room reads short, level + nudge is 83, floor + 2, and the floor loop runs flat out until the room reads 68 again, typically within minutes. Otherwise the tekmar gets one steady command and does its own modulation.

In this run (revision 6.1, realistic head) the controller starts in assist after the warm-up, hands over to boost within the hour, and tries `release` twice, at 2.5 and 10.3 hours; both fail when the room reads short, and boost resumes with its level. That is the release trade-off from scenario 9 at work: at 45 °F the tekmar alone cannot quite hold the room.

The tekmar alone gets the floor high enough only by letting the room droop: its air loop needs about 73% on, which it asks for about 0.7 °F below setpoint. It read 67 for 83% of the day.

![Share of time at setpoint and mean room temperature by outdoor temperature for the three controllers](images/heat_stage_controller/steady_state_by_outdoor.png)

*24 simulated hours at each outdoor temperature, after a 36-hour warm-up; revision 6.1 with the realistic heat pump head.*

Across outdoor temperatures the picture has three bands:

- **50 °F:** the tekmar holds setpoint on its own and the controller never leaves radiant only.
- **45 to 40 °F:** the band where the level earns its keep, the radiant could hold setpoint but the tekmar's proportional control will not.
- **35 °F and colder:** the floor reaches its 85 °F cap, the level and the nudge behave the same, and the heat pump carries the rest; the room reads setpoint 80% of the time.

The gain in true temperature: at 45 °F the mean room moves from 67.44 to 67.75 °F, at 40 °F from 67.12 to 67.94 °F, where the heat pump's loop helps (10% of its output on average); at 35 and 30 °F the floor is at its cap and the heat pump holds the room near 67.85 °F, against 66.25 and 64.37 °F for the tekmar alone. Nothing in a whole-degree reading separates 67.6 from 68.4, so the floor loop can only hold the room just above the point where the reading turns to 68. Getting closer to a true 68 would need a sub-degree room sensor in the decision.

## Revision 5 against revision 4.1

![Time 2 F short, heat pump starts and heat pump hours for each scenario, revision 4.1 against revision 5](images/heat_stage_controller/revision_comparison.png)

| Scenario | Revision | Reads setpoint | 2 °F short | Heat pump off → heat | Heat pump full-load hours | Stage changes |
| --- | --- | --- | --- | --- | --- | --- |
| 1. Cold front | 4.1 → 5 | 32% → 67% | 21% → 3% | 19 → 5 | 2.5 → 4.0 | 40 → 14 |
| 2. Fireplace evening | 4.1 → 5 | 55% → 65% | 9% → 2% | 7 → 4 | 0.6 → 0.7 | 16 → 10 |
| 3. Setback and raise | 4.1 → 5 | 51% → 59% | 13% → 5% | 12 → 9 | 2.2 → 3.2 | 26 → 21 |
| 4. Mild day and party | 4.1 → 5 | 96% → 96% | 0% → 0% | 1 → 1 | 0.1 → 0.1 | 4 → 3 |
| 5. Deep cold | 4.1 → 5 | 49% → 50% | 0% → 0% | 8 → 7 | 7.6 → 8.0 | 16 → 13 |
| 6. Away return, mild | 4.1 → 5 | 60% → 61% | 10% → 5% | 5 → 4 | 0.9 → 1.5 | 11 → 9 |
| 7. Setback in a cold snap | 4.1 → 5 | 45% → 52% | 7% → 5% | 0 → 0 | 11.4 → 11.5 | 8 → 5 |
| 8. Raise right after assist | 4.1 → 5 | 31% → 51% | 18% → 2% | 6 → 5 | 1.0 → 1.3 | 12 → 10 |

What changed, and why:

1. **Recovery always hands off to assist.** Recovery does two jobs: closing a gap made by raising the setpoint, and rescuing a room that drifted 2 °F short because the radiant could not keep up. Restarting the staging integrator at 0 afterwards is right for the first and wrong for the second, and in revision 4.1 a room that was losing ground went straight back into recovery. Handing off to assist works for both: the heat pump finishes the last degree on the tekmar reading and stays armed through assist's 20-minute hold. The alternatives considered are listed in the design doc, section 12.
2. **In assist the floor minimum sits at the top of its window** (floor + 1 then; revision 5.2 widened the window and kept assist at floor + 1). With assist running for hours after a setback, a frozen level let the floor minimum sink to the bottom of the window whenever the heat pump had the room at setpoint, so the heat pump carried load the radiant could have taken. Pushing the floor during assist cut heat pump hours in the setback scenario from 3.6 to 3.2, at the cost of the room reading 67 a little more often while the floor catches up.
3. **The level is raised to the floor reading when assist hands back to boost**, so boost does not start with a level below the floor and leave the floor unsupported through its 45-minute settling time.
4. **The 2 °F shortcut to recovery applies from assist too.** A setpoint step made while assist is running gets recovery's full-output target instead of assist's 1 °F call. The heat pump is already in heat mode, so there is no minimum off time to wait out.
5. **The freeze rest moved to 3 °F below setpoint** (`rest_droop`), and **the freeze threshold to 20 °F** (`freeze_protect_outdoor_temp`, was 30 °F). Anything above 50 °F indoors protects the pipes, and in the model the radiant alone, on the tekmar's own control, holds about 50 °F down to roughly 10 °F outdoors, so 20 °F leaves margin. Neither change affected stage changes in the simulations: the recovery in scenario 7 comes from the radiant being unable to hold the setback, not from the resting heat pump.

The room is held instead of sitting 1 to 2 °F short, and that costs heat pump hours: 45 to 60% more in the cold front and the setback, where gas would have been the cheaper heat.

## Revision 5.1 against revision 5

Scenarios 2, 3 and 5 to 8 are identical in both revisions: boost there either ends with the room reading over or never goes three hours without a short reading. The differences:

| Scenario | Revision | Reads setpoint | Reads short | 2 °F short | Heat pump off → heat | Heat pump full-load hours | Stage changes | Hours in boost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1. Cold front | 5 → 5.1 | 67% → 68% | 33% → 32% | 3% → 2% | 5 → 5 | 4.0 → 4.1 | 14 → 12 | 5.9 → 2.9 |
| 4. Mild day and party | 5 → 5.1 | 96% → 95% | 4% → 5% | 0% → 0% | 1 → 1 | 0.1 → 0.1 | 3 → 4 | 4.2 → 3.3 |
| 9. Mild day, 2 °F raise | 5 → 5.1 | 91% → 85% | 9% → 15% | 0% → 0% | 1 → 1 | 0.3 → 0.3 | 3 → 7 | 27.3 → 17.0 |
| 10. Release tried at 45 °F | 5 → 5.1 | 71% → 71% | 29% → 29% | 0% → 0% | 2 → 2 | 0.1 → 0.1 | 3 → 5 | 9.3 → 9.1 |

The steady cases show what the change is for, and what it costs. 48 hours each, after a warm-up:

| Case | Revision | Hours in boost | Reads short | Mean shortfall °F | Releases tried | Back to boost | Radiant only reached | Heat pump starts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 65 °F at 48.5 °F, from a cool floor | 5 → 5.1 | 46.5 → 7.5 | 7% → 7% | −0.02 → 0.02 | 0 → 1 | 0 → 0 | 0 → 1 | 1 → 1 |
| 65 °F at 44 °F | 5 → 5.1 | 48.0 → 0.0 | 0% → 0% | 0.21 → 0.21 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| 68 °F at 47 °F | 5 → 5.1 | 48.0 → 23.7 | 0% → 14% | 0.10 → 0.37 | 0 → 2 | 0 → 0 | 0 → 2 | 0 → 0 |
| 68 °F at 45 °F | 5 → 5.1 | 46.3 → 44.4 | 22% → 23% | 0.39 → 0.40 | 0 → 4 | 0 → 4 | 0 → 0 | 5 → 6 |
| 68 °F at 44 °F | 5 → 5.1 | 42.1 → 42.2 | 34% → 34% | 0.42 → 0.42 | 0 → 1 | 0 → 1 | 0 → 0 | 17 → 17 |

- **Where boost was doing nothing** (65 °F at 48.5 °F and at 44 °F), revision 5 held boost for the whole run, with the floor and room where the tekmar alone puts them. Revision 5.1 hands over, with the same room temperature. (At 44 °F release ran in the warm-up, so the run starts and stays in radiant only.)
- **At the boundary** (68 °F at 47 °F), boost was quietly trimming the tekmar's droop: 0.10 °F under setpoint on average against 0.37 °F, invisible on the whole-degree reading most of the time. Release hands over, and the room reads 67 14% of the time instead of never.
- **Below the boundary** (45 °F and 44 °F), release is tried and fails within minutes to an hour. The extra heat pump start at 45 °F falls at the end of the 48 hours; over five days both revisions start the heat pump 15 times.

## Revision 5.2 against revision 5.1

Revision 5.2 widens the top of the floor-minimum window from floor + 1 to floor + 2 and pins assist at floor + 1. In steady weather:

| 68 °F, 48 h | Revision | Reads short | Mean shortfall °F | Heat pump off → heat | Heat pump full-load hours | Hours at floor + 2 | Floor minimum writes per hour |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 47 °F | 5.1 → 5.2 | 14% → 14% | 0.37 → 0.36 | 0 → 0 | 0.0 → 0.0 | 0.0 → 1.1 | 1.5 → 2.2 |
| 45 °F | 5.1 → 5.2 | 23% → 12% | 0.40 → 0.37 | 6 → 1 | 0.3 → 0.0 | 0.0 → 3.7 | 0.2 → 3.5 |
| 42 °F | 5.1 → 5.2 | 43% → 15% | 0.45 → 0.39 | 26 → 0 | 1.6 → 0.0 | 0.0 → 7.2 | 0.0 → 5.3 |
| 40 °F | 5.1 → 5.2 | 51% → 41% | 0.50 → 0.44 | 33 → 23 | 3.1 → 1.4 | 0.0 → 18.1 | 0.0 → 4.5 |
| 35, 30, 25 °F | 5.1 → 5.2 | unchanged: the floor is at its 85 °F cap | | | | | |

The scenarios:

| Scenario | Revision | Reads setpoint | Reads short | Reads over | 2 °F short | Heat pump off → heat | Heat pump full-load hours | Stage changes | Floor minimum writes per hour |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1. Cold front | 5.1 → 5.2 | 68% → 67% | 32% → 33% | 10% → 10% | 2% → 2% | 5 → 5 | 4.1 → 4.1 | 12 → 12 | 0.9 → 0.7 |
| 2. Fireplace evening | 5.1 → 5.2 | 65% → 68% | 35% → 32% | 25% → 29% | 2% → 2% | 4 → 4 | 0.7 → 0.6 | 10 → 11 | 0.9 → 2.6 |
| 3. Setback and raise | 5.1 → 5.2 | 59% → 70% | 41% → 30% | 24% → 26% | 5% → 4% | 9 → 7 | 3.2 → 3.3 | 21 → 17 | 1.2 → 1.3 |
| 4. Mild day and party | 5.1 → 5.2 | 95% → 98% | 5% → 2% | 71% → 74% | 0% → 0% | 1 → 1 | 0.1 → 0.1 | 4 → 4 | 0.2 → 0.2 |
| 5. Deep cold | 5.1 → 5.2 | 50% → 50% | 50% → 50% | 0% → 0% | 0% → 0% | 7 → 8 | 8.0 → 7.7 | 13 → 15 | 0.1 → 0.0 |
| 6. Away return, mild | 5.1 → 5.2 | identical | | | | | | | |
| 7. Setback in a cold snap | 5.1 → 5.2 | identical | | | | | | | |
| 8. Raise right after assist | 5.1 → 5.2 | 51% → 38% | 49% → 62% | 0% → 0% | 2% → 4% | 5 → 6 | 1.3 → 1.0 | 10 → 13 | 1.4 → 3.2 |
| 9. Mild day, 2 °F raise | 5.1 → 5.2 | 85% → 85% | 15% → 15% | 0% → 0% | 0% → 0% | 1 → 1 | 0.3 → 0.3 | 7 → 8 | 2.2 → 2.7 |
| 10. Release tried at 45 °F | 5.1 → 5.2 | 71% → 89% | 29% → 11% | 0% → 0% | 0% → 0% | 2 → 0 | 0.1 → 0.0 | 5 → 2 | 0.2 → 4.8 |

- **Where the floor has headroom** (40 to 45 °F, scenarios 3 and 10), the room reads short far less and the heat pump is needed less. In the setback scenario boost and assist take turns less often after the morning return.
- **Where the floor is at its cap** (35 °F and colder, scenarios 5 and 7), nothing changes: there is no headroom to push into.
- **Scenario 8 is worse, but not like for like.** Its raise moved to 13:18 so that it still lands eight minutes after an assist run in revision 5.2; in revision 5.1 that run ended earlier, so the raise there starts recovery at once instead of waiting out the heat pump's off time. At the original 14:48 raise the two revisions were within two points (41% and 39% at setpoint).
- **The cost is writes to the tekmar.** The floor minimum now steps between floor + 1 and floor + 2 each time the reading flickers between short and setpoint: 3 to 5 writes an hour between 40 and 45 °F, against almost none before.

## Revision 6.1: the heat pump in assist

Revision 6.1 gives the heat pump in assist a slow PI loop of its own, in the head's own frame: a learned level, the head setpoint that holds the room, plus 0.5 °F while the room reads short and minus 2 °F while it reads over, kept within 2 °F of the head's reading and changed at most once every 10 minutes. Up to 5.2 assist flipped the heat pump between its own reading + 1 and − 1 on every flicker of the tekmar reading. When the room has held for 20 minutes and the level has come down 1.5 °F under setpoint + offset (or the room reads over with the level at the bottom of its window, as after a setback), a new `taper` stage steps the heat pump down to 2 °F under its reading and hands back to boost. The design doc, section 8, has the rules, and why they work in the head's frame rather than on the learned offset (hass-kumo's uneven °F/°C tables, and a sensor offset that shifts while the head heats).

**The comfort band.** The headline measure is how far the room's true temperature strays from setpoint, over controlled time: every simulated hour except the fireplace and dinner-party scenarios (extra heat takes the room over whatever the controller does) and the climb or coast after each setpoint change, until the room first gets within 1 °F of the new setpoint. That is 792 of 838 hours. The target is within 1 °F either way, a 2 °F band; crossing setpoint more often is fine if the band is narrower.

| Realistic head, 792 h of controlled time | 5.2 | 6.1 |
|---|---|---|
| **Within ±1 °F** (the target) | 86.5% | **97.1%** |
| Within ±1.5 °F | 97.5% | 99.3% |
| Within ±2 °F | 99.8% | 99.8% |
| More than 1 °F below / above | 11.5% / 2.0% | 0.9% / 1.9% |
| More than 1.5 °F below / above | 1.9% / 0.7% | 0.0% / 0.7% |
| More than 2 °F off | 0.2% | 0.2% |

Revision 6.1 removes almost all of 5.2's time under the band and does not add time over it. By weather, within ±1 °F, 5.2 → 6.1: cold weather where the heat pump is needed 83% → 99%, mild and boost weather 92% → 95%, the setback day and raises 87% → 95%. [`realism_eval.py`](../tools/heat_stage_sim/realism_eval.py) prints the band under six head conditions; 6.1 is within ±1 °F 94 to 98% of the time in all of them.

These runs use the realistic head: readings and setpoints through hass-kumo's tables, and an MHK2 that reads up to 1 °F relatively colder while the head heats, as on the first live day. The head's real run state cannot be observed (the Kumo entity's heating/idle status is derived from the setpoint), so the modeled compressor starts depend on a guess at the head's own thermostat; setpoint changes and turn-ons are what the controller itself sends. In each chart revision 5.2 is on the left and revision 6.1 on the right: room and outdoor temperature at the top, floor and floor minimum in the middle (the dotted line is the 85 °F cap), heat pump output and its setpoint relative to the room setpoint at the bottom. The background shows the stage.

**Cold spell.** Six days at 68 °F, from a day in the 40s down to lows of 21 to 24 °F and highs of 32 to 35 °F. Both revisions climb the ladder over the first two days. Once the floor reaches its cap, revision 6.1 stays in assist around the clock from day 3 (99% of the last two days, the rest brief tapers handed straight back) and the heat pump modulates around 29% of its output, its setpoint changing about twice an hour, with no turn-ons in the last two days; revision 5.2 keeps switching between assist, boost and recovery, 28 turn-ons in the same two days. Revision 6.1's room makes a slow sawtooth of about ±0.75 °F, the limit of a loop on a whole-degree reading, and reads short 20% of the last two days against 54%.

![Cold spell: revision 5.2 against revision 6.1](images/heat_stage_controller/rev61_cold_spell.png)

**Back from away into the cold.** The same weather, 60 °F until 17:00, then 68 °F. Recovery runs until 18:09, assist takes over (one more short recovery at 19:23) and holds for most of the four days, with three turn-ons in total; revision 5.2 turns the heat pump on 43 times and keeps going back into recovery.

![Cold return: revision 5.2 against revision 6.1](images/heat_stage_controller/rev61_cold_return.png)

**Back from away in mild weather (46 to 55 °F).** The floor has to climb back about 10 °F, which takes the night at mild outdoor temperatures. Revision 6.1 keeps assist armed through it, the heat pump mostly idling, tapers at 08:15, hands back to boost at 08:30 and reaches radiant only at 12:46; revision 5.2 switches the heat pump on and off through the night. On the following night both revisions re-arm the heat pump for short runs: radiant only discards the learned level at midday, and boost restarts from the floor reading in the evening.

![Mild return: revision 5.2 against revision 6.1](images/heat_stage_controller/rev61_mild_return.png)

**Back from away in boost weather (41 to 49 °F).** As the mild return, but colder: assist holds until 10:10 the next day (one taper at 07:35 handed straight back), then boost, release and radiant only follow at 18:25; the heat pump is re-armed for short runs on later nights, as in revision 5.2, with 5 turn-ons in three days against 13.

![Boost return: revision 5.2 against revision 6.1](images/heat_stage_controller/rev61_boost_return.png)

**Sensor dropouts.** With the head on its internal sensor reading 5 °F warm for four hours during assist, revision 5.2 let the room fall to 62.8 °F (259 minutes 2 °F short), because the head thought the room was warm; revision 6.1 works from whatever the head reads, so the head kept heating, the room stayed above 66.5 °F and never went 2 °F short.

Regenerate these with `python3 tools/heat_stage_sim/winter_report.py` (`--ideal` for the plain head model), which also prints the stage timelines; `realism_eval.py` prints the totals and dropout cases, `heat_pump_eval.py` the per-scenario comparison under four guesses at the head's own thermostat.

## Scenario 1: a cold front overnight

The front pushed the room 2 °F short at 00:28; recovery handed to assist, which carried the rest of the day with one heat pump turn-on.

![Scenario 1: cold front](images/heat_stage_controller/scenario_1_cold_front.png)

Conditions: 16:00 to 16:00, setpoint 68 °F. Outdoors 47 °F until 22:00, falling to 27 °F by 07:00, back to 35 °F by 16:00. Two people home 18:00 to 23:00, cooking 18:30 to 19:30.

1. **16:00 to 00:10, radiant only.** At 47 °F the tekmar holds the room on its own; the people and the cooking help through the evening.
2. **00:10, radiant only → boost.** The room reads 67 and the integrator reaches +30; the level starts at the floor reading, 79 °F.
3. **00:28, boost → recovery.** As the front arrives the room drops to 66 before boost can lift the floor, and recovery asks the heat pump for its own reading + the gap.
4. **00:45, recovery → assist.** The room reads 68. The heat pump level starts at the head's reading + the gap − 0.5.
5. **00:45 to 15:45, assist.** The floor climbs from 79 to 83.5 °F under floor + 1 while the heat pump modulates, averaging 30% of its output and running 36% of the time. The room's true temperature stays between 67.1 and 68.7 °F, and the heat pump's setpoint changes 1.7 times an hour.
6. **15:45, assist → taper.** As the afternoon warms to 35 °F the level has backed off 1.5 °F under setpoint + offset, and taper starts stepping the heat pump down.

Over the 24 hours, with the realistic head, the room read setpoint 83% of the time (revision 5.2: 59%) and was never 2 °F short (5.2: 5%). The heat pump was switched on once (5.2: 10 times, as assist and boost took turns through the night) and ran 4.6 full-load hours (5.2: 3.9).

## Scenario 2: a fireplace evening

Assist tapered out before the fireplace; release handed to the tekmar at 19:12 and the late sag went recovery to assist.

![Scenario 2: fireplace evening](images/heat_stage_controller/scenario_2_fireplace.png)

Conditions: 14:00 to 04:00, setpoint 68 °F, outdoors 44 °F easing to 39 °F. Two people home 18:00 to 23:00. Fireplace on 19:00 to 20:45, adding several times what two people do.

1. **14:00 to 15:35, boost.** Boost from the warm-up, the floor level at 82.4 °F.
2. **15:35, boost → assist.** The integrator reaches +60 with the room reading 67.
3. **15:35 to 18:10, assist.** The heat pump averages 14% of its output; when the room reads over, its setpoint is stepped 2 °F down from the level, so the head is satisfied at once.
4. **18:10 to 18:25, assist → taper → boost.** With two people home the level backs off, taper takes its step and boost carries on with the floor level at 82.7 °F.
5. **18:35, boost → release; 19:12, release → radiant only.** Three hours without a short reading start release; the fireplace takes the room over, and release hands to radiant only. The floor coasts through the fireplace.
6. **00:17, radiant only → recovery; 00:35, recovery → assist.** The floor has cooled to 79 °F and the room drops to 66; recovery closes the gap and assist starts with the floor level at the floor reading.

The room read setpoint 80% of the time (revision 5.2: 73%) and was never 2 °F short (5.2: 4%), with 2 heat pump turn-ons (5.2: 3) and 1.0 full-load hours (5.2: 0.6). It read over 30% of the time (5.2: 29%), almost all of it the fireplace.

## Scenario 3: overnight setback and an evening setpoint raise

The setback tapered assist out at 22:50; the morning return and the evening raise went recovery to assist.

![Scenario 3: setback and setpoint raise](images/heat_stage_controller/scenario_3_setback.png)

Conditions: 21:00 to 21:00. Setpoint 68 °F, 62 °F from 22:30 to 06:30, raised to 70 °F at 18:00. Outdoors 38 °F, 33 °F at dawn, 41 °F in the afternoon. One person up 06:30 to 08:00, two home from 17:00.

1. **21:00 to 22:50, assist.** Assist from the warm-up. At 22:30 the setpoint drops to 62 and the room reads 6 °F over; the heat pump's level is at the bottom of its window (its reading − 2), so the room reading over is enough to taper.
2. **22:50 to 00:55, taper → boost → radiant only.** Taper takes its step and hands to boost at 23:05; with three hours since the last short reading and the room reading over, boost has nothing to test and hands to radiant only at 00:55. The room coasts down to 62.
3. **06:10, radiant only → boost; 06:30, setpoint 62 → 68, boost → recovery.** The room reads 61. Recovery asks the heat pump for its reading + the gap, and the room is within 1 °F at 07:22.
4. **07:22 to 18:00, assist.** The floor climbs from 78 to 81 °F at floor + 1. The room slips 2 °F short once more at 08:45 while the floor is still low (recovery to 09:00), and one taper at 16:40 hands back to assist at 16:55.
5. **18:00, setpoint 68 → 70, assist → recovery.** Recovery runs to 18:15 and the room overshoots to 71; assist tapers at 18:30 (the level backed off) and hands to boost at 18:45.
6. **20:17, boost → recovery → assist.** 70 °F at 38 °F needs more floor than its cap allows, so the room slips 2 °F short once more and assist takes over at 20:35, tapering again at 20:55 when the room reads over with the level at the bottom of its window.

The room read setpoint 75% of the time (revision 5.2: 61%) and was 2 °F short 4% of the time, mostly during the setpoint steps (5.2: 8%). The heat pump was switched on twice (5.2: 9 times) and ran 3.9 full-load hours (5.2: 3.2).

## Scenario 4: a mild sunny day and a dinner party

Assist tapered out at 09:25; sun and party were left to the floor's heat.

![Scenario 4: mild sunny day and dinner party](images/heat_stage_controller/scenario_4_mild_party.png)

Conditions: 06:00 to midnight, setpoint 68 °F. Outdoors 38 °F at dawn, 55 °F by 14:00, 44 °F at midnight. Sun through the windows 11:00 to 16:00. Dinner party 18:00 to 22:00 with eight people and cooking.

1. **06:00 to 09:25, assist, with two tapers handed back.** After a cold night assist is armed from the warm-up; tapers at 06:45 and 07:15 hand back to assist within ten minutes when the room reads 67. The heat pump runs little (5% of its output on average).
2. **09:25 to 09:40, taper → boost.** As the day warms the level backs off and taper hands to boost.
3. **10:45, boost → radiant only.** Three hours without a short reading with the room reading over: nothing to test.
4. **10:45 to midnight, radiant only.** Sun, then the party, take the room to 69 to 71 °F; the floor coasts. The heat pump is not needed.

The room read over 70% of the time, the sun and the party (5.2: 77%), and setpoint or over 96% (5.2: 95%). The heat pump, already on from the night, was not switched on again (5.2: once).

## Scenario 5: deep cold with the floor at its cap

With the floor near its cap, assist stayed armed from 14:35 on, the heat pump modulating.

![Scenario 5: deep cold](images/heat_stage_controller/scenario_5_deep_cold.png)

Conditions: noon to noon, setpoint 68 °F. Outdoors 38 °F at noon, falling to 14 °F by 05:00, 22 °F by noon. Two people home 18:00 to 23:00.

1. **12:00 to 13:55, assist → taper → boost.** In the warmest part of the day the level backs off and taper hands to boost.
2. **14:35, boost → assist.** The room reads 67 again as the afternoon cools.
3. **14:35 to noon, assist.** The floor sits between 82.3 and 84.4 °F, against its cap, and the heat pump carries the rest: it runs 65% of the time, averaging 38% of its output, its setpoint changing 2.3 times an hour. The room's true temperature stays between 67.1 and 68.8 °F.

The room read setpoint 79% of the time (revision 5.2: 51%) and was never 2 °F short (5.2: 2%). The heat pump was switched on once (5.2: 8 times), its setpoint changed 2.3 times an hour (5.2: 7.5) and the modeled compressor started 0.46 times an hour (5.2: 3.3); it ran 8.7 full-load hours (5.2: 7.6).

## Scenario 6: back from away on a mild day

Back from away: recovery, then assist while the floor climbed, tapering out twice.

![Scenario 6: away return on a mild day](images/heat_stage_controller/scenario_6_away_return.png)

Conditions: 10:00 to midnight. Away setback at 60 °F for two days, setpoint back to 68 °F at 15:00. Outdoors 50 to 54 °F. Two people home from 15:00, cooking 18:30 to 19:30.

1. **15:00, radiant only → recovery.** The room reads 62 with the floor at 66 °F. The heat pump runs at full output for 45 minutes.
2. **15:45, recovery → assist.** The room reads 67; the floor level is seeded at the floor reading, 68 °F, and the floor minimum goes to floor + 1.
3. **15:45 to 19:30, assist.** The floor climbs about a degree an hour; the heat pump averages a fifth of its output, and the cooking helps.
4. **19:30, assist → taper → boost; 21:25, boost → assist; 23:00, assist → taper → boost.** Boost and assist take turns while the floor climbs to 74 °F by midnight. Each taper hands to boost after its 15-minute step, with the floor level raised to the floor reading.

The floor needs about 79 °F to hold 68 on its own at these temperatures, so radiant only is not reached by midnight. The room read setpoint 76% of the time (revision 5.2: 63%), 2 °F short 5% of it, all in the first hour after the raise, as in 5.2. The heat pump was switched on twice (5.2: 4 times).

## Scenario 7: a setback during a cold snap

At 10 °F assist carried the night; the morning return went to recovery and back to assist.

![Scenario 7: setback during a cold snap](images/heat_stage_controller/scenario_7_cold_snap_setback.png)

Conditions: 18:00 to 18:00, after two days near 17 °F, so the 24-hour average is under the 20 °F freeze threshold and an idle heat pump rests in heat mode at setpoint − 3 °F. Setpoint 62 °F from 22:00 to 06:00, then 68 °F. Outdoors 17 °F falling to 10 °F by 05:00, 19 °F by 18:00.

1. **18:00 to 06:00, assist.** The floor is near its cap and the heat pump carries the rest. At 22:00 the setpoint drops to 62; while the room reads over, the heat pump setpoint is stepped 2 °F down from the level, so it stops until the room has coasted down, then picks up again and holds the room at 61 to 62 for the rest of the night.
2. **06:00, setpoint 62 → 68, assist → recovery.** The 6 °F step takes the shortcut. Recovery asks for the head's reading + the gap; the room is within 1 °F at 07:08.
3. **07:08 to 18:00, assist.** The heat pump runs 79% of the time in assist, averaging half its output.

The room read setpoint 77% of the time (revision 5.2: 46%) and was 2 °F short 5% of it (5.2: 11%), mostly in the morning return. The heat pump never left heat mode in either revision; its setpoint changed 2.7 times an hour (5.2: 9.0) and the modeled compressor started 0.33 times an hour (5.2: 3.5). It ran 12.4 full-load hours (5.2: 10.8).

## Scenario 8: a setpoint raise in assist

The raise landed in assist; recovery waited out the rate limit, closed the gap and assist took over.

![Scenario 8: setpoint raise in assist](images/heat_stage_controller/scenario_8_raise_after_assist.png)

Conditions: noon to 20:00, outdoors 40 °F, setpoint 68 °F raised to 70 °F at 13:18. (The raise time was chosen in revision 5.2 to land eight minutes after an assist run had ended and the heat pump been switched off, to show the 15-minute off time delaying recovery. In revision 6.1 the heat pump is still in assist, in heat mode.)

1. **12:00 to 13:19, assist.** From the warm-up. The room reads 68 to 69 and the head mostly idles, its setpoint 2 °F under its reading.
2. **13:18, setpoint 68 → 70.** Assist sees the room 1 °F short and raises the head's setpoint by its proportional step; a minute later the room reads 2 °F short and recovery starts.
3. **13:19 to 13:36, recovery.** Recovery asks for the head's reading + the gap, but assist changed the setpoint a minute earlier, so the rate limit holds the new one until 13:30; the head starts heating hard only then. This is the cost of one change per 10 minutes: 12 minutes 2 °F short that a recovery entered from radiant only or boost would not have.
4. **13:36 to 16:25, assist.** The room reaches 70 and runs over for a while; the over-side step stops the head, and assist tapers at 16:25 and hands to boost at 16:40.
5. **17:20 onward, assist.** 70 °F at 40 °F needs more floor than the cap allows; assist holds.

The room read setpoint 71% of the time (revision 5.2: 45%), 2 °F short 4% of it (5.2: 2%), with one heat pump turn-on (5.2: 5). It read over 22% of the time (5.2: 0%) after the raise. In 5.2 the raise had to wait out the heat pump's 15-minute off time; in 6.1 it waits out the 10-minute rate limit instead, when assist has just moved the setpoint.

## Scenario 9: a mild day with the setpoint raised 2 °F

The raise went recovery, assist, taper, boost in 45 minutes; release handed back at 16:50.

![Scenario 9: mild day with a 2 F raise](images/heat_stage_controller/scenario_9_mild_raise.png)

Conditions: 07:00 to 13:00 the next day. Setpoint 65 °F, raised to 67 °F at 09:00 and left there. Outdoors 47 °F, 51 °F by 15:00, 48 °F by 23:00, 47 °F by 07:00. No internal gains. These are close to the Living Room's conditions on 2026-11-27 and 28, when the tekmar held 65 °F on its own for a day.

1. **07:00 to 09:00, radiant only.** The tekmar holds 65 °F.
2. **09:00, setpoint 65 → 67.** The room is 2 °F short: recovery, then assist at 09:15 (the floor level seeded at 76 °F), taper at 09:30 and boost at 09:45. The heat pump ran for about 45 minutes.
3. **09:45 to 15:50, boost.** The room reads 66 on and off in the morning, and the level learns up to 77.3 °F.
4. **15:50, boost → release; 16:50, release → radiant only.** In the warm afternoon the tekmar can hold 67 °F on its own, and release hands over after an hour.
5. **23:30, radiant only → boost.** The cooler night brings the room to 66 and boost back, with the level starting at the floor reading, 78 °F. Release is tried again at 04:50 and hands to radiant only at 05:50.

The room read setpoint 92% of the time (revision 5.2: 88%), never 2 °F short, with one heat pump turn-on (5.2: 2).

## Scenario 10: release tried on a 45 °F afternoon

Release was tried at 17:15; the room read 67 at 18:02 and boost resumed, pushing at floor + 2.

![Scenario 10: release tried at 45 F](images/heat_stage_controller/scenario_10_quiet_45.png)

Conditions: noon to 22:00, setpoint 68 °F, outdoors a steady 45 °F (after 64 hours of it), no gains.

1. **12:00 to 17:15, boost.** The level is 82 °F and the floor 81, so the minimum sits at 82 (floor + 1), and at 83 during the few short readings.
2. **17:15, boost → release.** After three quiet hours release steps the floor minimum down.
3. **18:02, release → boost.** The room reads 67 and boost resumes with its level, taking the minimum to floor + 2 while the room reads short.

The heat pump was not needed. This scenario runs the same in revisions 5.2 and 6.1: the room read setpoint 88% of the time. (Revision 5.1, capped at floor + 1, needed an assist here.)

## Which scenario shows what

Times are for revision 6.1 with the realistic head, scenarios 1 to 10 and, in the last rows, the winter scenarios.

| Transition or behavior | Where to see it |
| --- | --- |
| radiant only → boost (integrator +30, level reset to floor reading) | Scenario 1 at 00:10, Scenario 9 at 23:30, Scenario 3 at 06:10 |
| radiant only → recovery (2 °F gap) | Scenario 6 at 15:00, Scenario 9 at 09:00, Scenario 2 at 00:17 |
| boost → recovery (2 °F gap) | Scenario 1 at 00:28 (drift), Scenario 3 at 06:30 (setpoint step) and 20:17 (drift) |
| assist → recovery (2 °F gap) | Scenario 7 at 06:00, Scenario 3 at 18:00, Scenario 8 at 13:19 (setpoint raises), Scenario 3 at 08:45 (drift) |
| taper → recovery (2 °F gap) | Not in these runs; the Home Assistant harness checks it |
| recovery → assist, floor level seeded from the floor reading | Scenario 6 at 15:45, Scenario 9 at 09:15, Scenario 2 at 00:35 |
| recovery → assist, floor level kept | Scenario 1 at 00:45, Scenario 3 at 07:22, Scenario 7 at 07:08, Scenario 8 at 13:36 |
| boost → assist (integrator +60, room short) | Scenario 2 at 15:35, Scenario 5 at 14:35, Scenario 6 at 21:25, Scenario 8 at 17:20 |
| assist → taper (20 min not short, heat pump level 1.5 °F under setpoint + offset) | Scenario 6 at 19:30, Scenario 9 at 09:30, Scenario 5 at 13:40, Scenario 4 at 09:25 |
| assist → taper (room reads over, heat pump level at the bottom of its window) | Scenario 3 at 22:50 (after the setback) and 20:55 |
| Recovery's first setpoint held back by the rate limit | Scenario 8 at 13:19 to 13:30 |
| taper → boost (stepped down and held; heat pump off, carry +30, floor level raised) | Scenario 6 at 19:45 and 23:15, Scenario 4 at 09:40, Scenario 3 at 23:05 |
| taper → assist (room reads short; heat pump level kept) | Scenario 4 at 06:55 and 07:24, Scenario 3 at 16:55 |
| assist held while the radiant is maxed out, heat pump modulating | Scenario 5 from 14:35, Scenario 7 throughout, Scenario 1 from 00:45 |
| heat pump setpoint stepped 2 °F down from the level while the room reads over | Scenario 7 after the 22:00 setback, Scenario 8 after the raise, Scenario 2 after 15:35 |
| boost → radiant only (3 h not short, room reads over) | Scenario 3 at 00:55, Scenario 4 at 10:45 |
| boost → release (3 h not short, room at setpoint) | Scenario 9 at 15:50 and 04:50, Scenario 10 at 17:15, Scenario 2 at 18:35 |
| release → radiant only (room held through the last step, or reads over) | Scenario 9 at 16:50 and 05:50, Scenario 2 at 19:12 (reads over) |
| release → boost (room reads short) | Scenario 10 at 18:02 |
| Floor minimum at floor + 2 (room short, level above the floor) | Scenario 10 at 18:02, Scenario 3 at 20:17 |
| Floor minimum at floor + 1 during assist and taper | Every assist period |
| Level learning upward in boost | Scenario 9 before noon, Scenario 6 in the evening |
| Floor minimum stops holding at 2 °F over | Scenario 3 after the 22:30 setback, Scenario 7 after the 22:00 setback |
| Winter: assist held around the clock, heat pump modulating, floor at its cap | Cold spell from day 3 (99% of the last two days), cold return from 19:40 |
| Winter: assist held overnight after a return from away while the floor climbs back | Mild return 17:48 to 08:15, boost return 17:57 to 10:10 |

The freeze rest does not appear in revision 6.1's runs: in scenario 7, the one below the freeze threshold, assist stays armed throughout.

## What to watch

- **Release at the boundary.** In weather the tekmar can only just handle, release hands over when the room holds at that moment, and when the load comes back (a cooler night) radiant only waits for +30 degree-minutes before boost returns, as in scenario 9. If the room reads short noticeably more often after release, lengthen `boost_release_minutes` or `release_step_minutes`. In colder weather release is tried and fails within the hour, which costs little (scenario 10). With boost pushing harder, the room goes three hours without reading short more often, so release is tried more often at 44 to 46 °F; at 45 °F it can hand over and the room drifts short within the hour, as in the 45 °F section above.
- **Writes to the tekmar.** In revision 5.2 the floor minimum steps between floor + 1 and floor + 2 as the reading flickers between short and setpoint: 3 to 5 writes an hour between 40 and 45 °F. Whether the tekmar integration and the thermostat take that in their stride is not yet known.
- **Long assists.** Assist now runs for hours after a setback and through cold nights, with the floor minimum at floor + 1. Whether that overshoots once the heat pump stops has not been seen live.
- **Heat pump hours.** The room is held instead of sitting short, so the heat pump runs more: 45 to 60% more in the cold front and the setback. `assist_start_degree_minutes` still sets how readily boost escalates; `assist_hold_minutes` sets how long assist stays armed.
- **The shortcut from assist.** The simulator cannot show what it gains, because its heat pump already runs at full output on assist's 1 °F call. Watch how fast a setpoint step made during assist closes, compared with one made from boost.
- **Heat pump cycling inside assist** (revision 5.2). The setpoint flipped between the heat pump's own reading + 1 and − 1 each time the tekmar reading moved between short and setpoint, and in the long assists of scenarios 5 and 7 the modeled compressor stopped and started every 15 to 20 minutes. Revision 6.1 replaces that rule; see its section above and the design doc, section 12.
- **Revision 6.1 in the real house.** Whether the head modulates down on a setpoint held within a degree or two of its reading or cycles at its own thermostat (the simulator's head is a guess: the Kumo entity does not report the real run state); whether Kumo Cloud reports back the setpoint written, since the unit works in 0.5 °C steps; whether one setpoint change per 10 minutes keeps up when the load steps; whether ±2 °F around the head's reading is enough room in deep cold; and the size of the room's slow swing in steady cold.
- **The room sits in the bottom half of the setpoint band** in boost, around 67.5 to 67.7 °F against 68. A whole-degree reading cannot do better. Revision 6.1's assist sits nearer setpoint. Watch the comfort band on the real house: time more than 1 °F under or over setpoint, on a sensor finer than the tekmar's whole degree.
- **What the model cannot tell.** The tekmar's floor-loop duty below the floor reading (the measurement listed in the design doc, section 12), why the tekmar reading swings two to three times more than the room, and how the real heat pump modulates with the MHK2.

## How the simulation works

The controller is the package's automation (steps 3 to 8) ported line by line to Python; the house is a two-node model of the Living Room tuned to the observations in the design doc, so the controller's behavior is exact and the room's is approximate.

**Controller.** Every stage rule, the level and integrator updates, the window, the heat pump setpoints and the offset learning are as written in [`packages/heat_stage_controller.yaml`](../packages/heat_stage_controller.yaml), with the default Living Room tunables. It runs on every change of the tekmar reading, on every setpoint change, and on the 5-minute tick, and integrates the error from before the change exactly as the automation does. Each run starts from a 36-hour warm-up. The default is revision 6.1; revisions 6 (a simulated candidate, never deployed), 5.2, 5.1, 5 and 4.1 can still be run for comparison (`revision="5.2"` and so on). The scenario charts and steady-state runs use 6.1 with the realistic heat pump head; the revision-against-revision tables use the plain head.

**Room and floor.** In units where 1 is the room's heat loss per °F of room-to-outdoor difference:

    C_floor dT_floor/dt = Q_floor - H (T_floor - T_room)
    C_room  dT_room/dt  = H (T_floor - T_room) - (T_room - T_outdoor) + Q_heat_pump + Q_gains

(as used for the results in this document; since 2026-12-05 the room also exchanges heat with a building-mass node, see the model note at the top)

| Part | Model | Matched to |
| --- | --- | --- |
| Floor needed to hold the room | room + 0.6 × (room − outdoor), same form as the k formula used for the old regression control | Radiant topping out at an 85 °F floor near 45 °F outdoors with a 70 °F setpoint |
| tekmar air loop | 100% at 1.5 °F below setpoint, 50% at setpoint, 0% at 1.5 °F above, on the unrounded room temperature | IOM-T-561 |
| tekmar floor loop | Duty from floor minimum minus floor: 0, 5, 55, 72, 100% at −2 to +2 °F | Design doc section 7 (one 1-minute call in 15 observed at −1 °F) |
| tekmar call | Either loop, on a 14-minute cycle; none at the 85 °F floor cap | Observed 12-14 minute cycling |
| Supply water | 100 + (70 − outdoor) °F, at most 140 °F; Navien boost adds 0.3 °F a minute after 15 minutes of continuous call | Supply near 120 °F early in a long call, climbing slowly |
| Floor response | About 0.8 °F an hour rising under full call, 1.2 °F an hour falling with none | First degree after 77-100 minutes of continuous call |
| Room | Time constant about 2.3 hours | Room reaching setpoint 5-8 minutes into a heat pump run |
| Heat pump | Full output 1.2 times the 30 °F design loss; inverter modulation with its own slow integral; starts 0.5 °F below its setpoint, stops 1 °F above. These are guesses (the head's run state is not observable); `heat_pump_eval.py` repeats the comparison with tighter and wider bands and a slower inverter. Optionally (the revision 6.1 runs): readings and setpoints through hass-kumo's °F/°C tables, an MHK2 offset that shifts up to 1 °F while the head heats, and dropouts to an internal sensor | Overshoot on its own thermostat |
| Sensors | tekmar and MHK2 round to whole degrees with about 0.1 °F of wandering noise; MHK2 reads 1.5 °F below the tekmar | Heat pump reading below the tekmar on Nov 26 |
| Gains | Person 2, cooking 6, fireplace 20, sun up to 10 | A fireplace taking the room several degrees over |

**Checks.** With the controller off at 45 °F, the tekmar settles about 0.55 °F below setpoint at 73% duty and reads 67 most of the time, like the overnight shortfalls in the design doc. With the controller on, the level converges to 82 °F, a degree above the 81 °F floor that holds the room.

**Limits.** One room node, so no wall mass; the tekmar reading equals the room temperature, so the extra swing seen at the thermostat is not modeled; the sun is a simple bump; the Den is not simulated. The results show how the rules interact, not how many minutes a real recovery will take.

To regenerate the charts and tables: `python3 tools/heat_stage_sim/make_report.py` from the repo root for scenarios 1 to 10, `winter_report.py` for the revision 6.1 winter scenarios, and `realism_eval.py` and `heat_pump_eval.py` for the revision 6.1 comparisons (see the simulator's [README](../tools/heat_stage_sim/README.md)). The two diagrams are drawn from [`tools/heat_stage_sim/control_structure.html`](../tools/heat_stage_sim/control_structure.html) and [`tools/heat_stage_sim/stage_machine.html`](../tools/heat_stage_sim/stage_machine.html).
