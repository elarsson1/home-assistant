# Heat stage controller: design

Status: active since 2026-11-26 and being tested in live operation for performance and tuning. This document describes revision 6 of the control logic (2026-11-30). Revision 5 (2026-11-27) made the stages an escalation ladder: recovery always hands off to assist, the floor minimum is held a degree above the floor during assist, and the freeze rest is 3 F below setpoint below a 20 F outdoor average. Revision 5.1 adds a `release` stage between `boost` and `radiant_only`, which steps the floor support down to find out whether the tekmar can hold the room on its own. Revision 5.2 lets boost push the floor to 2 F above its reading, where the tekmar calls continuously, when the learned level and the nudge ask for it. Revision 6 stops assist switching the heat pump between a call and satisfied on every flicker of the tekmar reading: the heat pump gets a slow PI loop of its own, its setpoint changes at most once every 10 minutes, and a new `taper` stage steps it down before it is switched off. All four come from simulation (section 12). Thresholds and timings are starting values and are expected to change.

Simulated scenarios that walk through each stage and transition, and the simulator behind them, are in [heat_stage_controller_scenarios.md](heat_stage_controller_scenarios.md). A review guide for revision 6 (new logic, before and after, helpers, new code) is in [heat_stage_controller_v6_handoff.md](heat_stage_controller_v6_handoff.md).

## Summary

This is a supervisory staging controller: a small state machine that sits above the two thermostats and decides which heat source should be working, using accumulated error to move between stages.

The tekmar and the heat pump each keep running their own control loops. A supervisor in Home Assistant watches room temperature against the tekmar's setpoint and tracks how far and how long the room has been off target, in degree-minutes. A persistent shortfall starts an outer PI loop on room temperature whose output is the tekmar's floor minimum, with the tekmar's own floor control as the inner loop. If the room stays short while the floor loop is working, the shortfall keeps accumulating and the heat pump is armed (sooner when the floor loop has nothing more to offer). It then runs on a slow PI loop of its own: its setpoint is the room setpoint plus the learned sensor offset plus a trim that rises while the room reads short and falls while it does not, changed at most once every 10 minutes so the inverter can settle and modulate. A large gap skips straight to the heat pump for a fast recovery, which then hands off to the same assist behavior. Coming down is one step at a time: assist, then a taper stage that steps the heat pump down before switching it off, then boost, then a release stage that steps the floor support down to find out whether the tekmar can hold the room on its own, and only then radiant only.

It combines three standard control ideas:

- **Lead/lag staging.** The radiant is the lead source and the heat pump is the lag source, brought on only when the lead cannot hold the load. This is the pattern a two-stage thermostat or a multi-boiler plant uses.
- **Integral (degree-minute) staging.** Stage changes are driven by accumulated error, not instantaneous error, so a small persistent shortfall eventually escalates and a brief dip does not.
- **Supervisory (cascade) control.** The supervisor does not switch equipment directly. It adjusts the setpoints of the local controllers (floor minimum, heat pump setpoint) and lets them do the fast work. This is why a failure leaves both devices at sane settings.

The tekmar is a proportional-only controller, which is why it droops below setpoint under load. The boost stage supplies the missing integral action from outside: a cascade in which a PI loop on room temperature sets the floor target and the tekmar holds the floor near it.

It is not a PID loop in the usual sense, and it is not model-predictive. It has no thermal model and makes no forecasts. It reacts only to measured room temperature, which was the goal after the regression approach.

## 1. Purpose

Coordinate the radiant floor and the heat pump in the Living Room and Den so that:

- The radiant floor carries as much of the load as it can.
- The heat pump runs only when the radiant cannot hold or reach setpoint in a reasonable time.
- The room does not overshoot setpoint.
- A loss of Home Assistant or of either thermostat leaves both devices at ordinary settings.

It replaced two earlier automations, both now removed: one that set the floor minimum from a heat-loss regression on outdoor temperature, and one that switched the heat pump on and off from outdoor temperature alone (section 2).

### Equipment

Each zone, the Living Room and the Den, has two heat sources, each with its own controls:

- **Radiant floor: "the tekmar".** A Navien NFC boiler supplies hot water to two radiant floor zones and sets the supply temperature on its own outdoor reset. A NaviLink interface is used for monitoring. Each zone is run by a tekmar 561 thermostat with a room (air) sensor and a floor sensor. The 561 decides when its zone calls for heat, from the room temperature against its setpoint and the floor temperature against its floor minimum (section 7). In this document "the tekmar" means a zone's 561 and the radiant floor it controls.
- **Heat pump: "the Mitsubishi".** A Mitsubishi Smart Multi Hyper-Heat system: one outdoor unit and four indoor heads. The two heads controlled here, in the Living Room and the Den, are MLZ-KP one-way ceiling cassettes. Each has a Kumo Cloud Wi-Fi module, through which Home Assistant reads and sets it, and an MHK2 wireless wall thermostat, which supplies the room temperature the head controls on (section 8). The other two heads are not part of this controller. "The Mitsubishi", or "the heat pump", means the head in the zone being discussed.

Home Assistant writes only each tekmar's floor minimum and each Mitsubishi head's mode and setpoint (section 3).

## 2. What was tried before

Until 2026-11-26 two automations shared the job. Both worked from outdoor temperature alone:

- **Floor minimum from a heat-loss regression** (`radiant_floor_minimum_outdoor_reset`). Every 5 minutes, while both the heat pump and the radiant thermostat were on, it set the floor minimum to setpoint + k × (setpoint − outdoor temperature) + c, rounded down and capped at the floor sensor's maximum; otherwise it set 0. k and c came from a regression of heat loss against outdoor temperature fitted to logged data: k 0.97 and c −8.5 for the Living Room, on the 24-hour outdoor average, and k 0.21 and c −4.0 for the Den, on the 6-hour average. c was lowered by hand once (from −7.8 and −3.5) to reduce overshoot. In effect it was an outdoor reset curve for the floor: it chose the floor temperature the weather should need, and never looked at the room.
- **Heat pump by outdoor temperature** (`HVACSupplementalHeat`). The heat pump was put in heat below one outdoor threshold and turned off above another, each held for 10 minutes, whatever the room was doing.

The regression made a reasonable baseline. On a steady night it held a sensible floor minimum and the radiant carried the base load; section 12 compares it with the first night of revision 1. Its weakness was that nothing closed the loop on room temperature:

| Problem | Cause |
|---|---|
| The room overshot setpoint | The regression floor minimum was open-loop. It never looked at room temperature, so internal gains (occupancy, appliances, sun) became overshoot. On Nov 25, with the heat pump on, the room averaged 70.7 F and peaked at 71.9 F against a 70 F setpoint. |
| The heat pump could not help after a setback | It was switched by outdoor temperature only. On Nov 22 the radiant alone took about 4 hours to bring the room from 67 F to 70 F. |
| The heat pump ran when it was not needed | Same cause. |
| The room sat about 1 F low for hours overnight | The tekmar 561 is a proportional controller (see below). The regression only set a floor minimum while the heat pump was on, so at other times nothing corrected the droop. |

### Finding: the tekmar 561 droops by design

In radiant mode the 561 sets its on-time from the distance to setpoint: 100% at 1.5 F below, 50% at setpoint, 0% at 1.5 F above. The manual describes no integral correction and no setting to change this.

Consequences:

- The room holds setpoint exactly only when the load happens to equal 50% on-time. A heavier load settles below setpoint.
- Call duty is not a usable "radiant is maxed out" signal. In a week of data it reached 90% in 3 hours out of 117.
- During three overnight shortfalls (Nov 19, 20, 24) duty averaged 58% and the floor ran 68-78 F against an 85 F cap. The radiant had headroom it was not using.

The floor minimum is the lever that overrides this: the manual states the floor minimum overrides the air temperature.

Source: tekmar WiFi Thermostat 561 Installation, Operation and Maintenance manual (IOM-T-561), https://aerco.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/488444-source/iom-t-561-2215

## 3. Design principles

1. **The tekmar air setpoint is the single source of truth.** The controller reads it and never writes it. Changes at the wall and from presets are honored on the next run.
2. **Two outputs per zone.** The tekmar floor minimum, and the heat pump's mode and setpoint.
3. **Feedback, not a heat-loss model.** Decisions come from measured room temperature against setpoint. The only weather input is the freeze-protection threshold.
4. **Radiant first.** A persistent shortfall first pushes the radiant harder (boost). The floor level learned there is kept and adjusted slowly, so the radiant goes on carrying the base load. The heat pump comes in only if that is not enough (assist), or for a large gap (recovery, which always hands off to assist). While the heat pump assists, the radiant is pushed as hard as the window allows.
5. **Sane settings at all times.** The heat pump is only ever set within a few degrees of the room setpoint (in its own sensor's terms, through the learned offset), and while it heats its setpoint changes at most once every 10 minutes. No extreme setpoints are used as switches.
6. **State lives in helpers.** Every run recomputes from helpers and live readings, so a restart resumes where it left off.

## 4. Entities

| Role | Living Room | Den |
|---|---|---|
| Mitsubishi head, through Kumo Cloud | `climate.living_room` | `climate.den` |
| tekmar 561, air (setpoint) | `climate.living_room_radiant` | `climate.den_radiant` |
| tekmar 561, floor (floor minimum, cap) | `climate.living_room_radiant_floor` | `climate.den_radiant_floor` |
| Room temperature (the tekmar's air reading) | `sensor.living_room_radiant_temperature` | `sensor.den_radiant_temperature` |
| Outdoor temperature | `sensor.outside_gw3000b_outdoor_temp_24h_average` | same |

The room temperature entity is a per-zone parameter. Both zones use the tekmar's own air reading, which is also what the tekmar controls on.

An earlier draft used the Living Room AirGradient as a rate-of-change input. That was dropped: a replay of one week of data showed the same boost timing with or without it, apart from one extra boost entry after a return from away. The controller now has a single room input per zone.

### Which entities show a real heat call

Only `hvac_action` on the main radiant climate entity (`climate.<zone>_radiant`) reflects the tekmar's actual heat call. `binary_sensor.<zone>_radiant_radiant_heating` and the status of the `_floor` climate entity do not: over 12 hours on Nov 25-26 the binary sensor changed state once while `hvac_action` cycled every 12-14 minutes. The controller uses neither; it reads only setpoints and temperatures.

## 5. Stages

| Stage | Heat pump | Floor minimum | Meaning |
|---|---|---|---|
| `radiant_only` | Off, or resting at setpoint - 3 F in freeze-risk weather | Always 0 (disabled) | The tekmar runs on its own air control. |
| `boost` | Off, or resting as above | Set by the floor loop (section 7) | The outer PI loop is active. This is a long-lived state and is expected to be the normal winter state for the Living Room. |
| `assist` | Heat, on its own PI loop: setpoint + offset + trim, ± 0.5 F while the room reads short or over (section 8) | Floor reading + 1 F (`assist_floor_lead`) unless the room reads over; the learned level is frozen | The radiant is not holding the room. |
| `taper` | Heat, stepped down 1 F every 15 minutes to setpoint + offset − 2.5 F (section 8) | As in assist | Assist has held the room for 20 minutes and its trim has backed the heat pump off. Finding out whether the room holds without it. |
| `recovery` | Heat, at setpoint - 1 F | Left exactly as it is | Large gap. The heat pump closes most of it at full output, then hands off to assist. |
| `release` | Off, or resting as in `radiant_only` | Steps down 1 F every 30 minutes, from where boost held it to the floor reading - 2 F (section 7) | Boost has been quiet for 3 hours. Finding out whether the tekmar can hold the room without the floor support. |

Each stage means one thing. In particular, `radiant_only` never carries a floor minimum; whenever a floor minimum is in use, the stage is `boost`, `release`, `assist` or `taper`.

### Transitions

| From | To | Condition |
|---|---|---|
| `radiant_only` | `boost` | Staging integrator at or above +30. The learned floor level starts at the current floor reading. |
| `radiant_only`, `release`, `boost`, `assist` or `taper` | `recovery` | Room 2 F or more below setpoint, and the heat pump may start |
| `recovery` | `assist` | Room within 1 F of setpoint, and at least 15 minutes in recovery. If no floor minimum was in use (recovery came from `radiant_only`), the learned level starts at the floor reading. The heat pump trim starts at 0. |
| `boost` | `assist` | Room reads short, staging integrator at or above +60, and the heat pump may start. The heat pump trim starts at 0. |
| `assist` | `taper` | Room not short, 20 minutes since it last read short, and the heat pump trim at or below −1.5 F (`taper_start_trim`) |
| `taper` | `assist` | Room reads short. The trim is kept. |
| `taper` | `boost` | The heat pump setpoint has stepped down to setpoint + offset − 2.5 F and the room held for one more step (15 minutes). The heat pump is turned off, the staging integrator restarts at +30, and the learned level is raised to the floor reading if it is below it. |
| `boost` | `radiant_only` | Room has not read short for 3 hours, and boost is plainly not holding the floor up: the room reads over, or the floor reading is above the learned level |
| `boost` | `release` | Room has not read short for 3 hours (otherwise) |
| `release` | `boost` | Room reads short. The learned level is unchanged and the staging integrator restarts at 0. |
| `release` | `radiant_only` | The floor minimum has reached the floor reading - 2 F and the room has held for one more step (30 minutes), or the room reads over |

Notes:

- "The heat pump may start" means it is already in heat mode (resting), or has been off for at least 15 minutes.
- "Short" means the room reads 1 F or more below setpoint.
- The stages form an escalation ladder: `radiant_only` → `boost` → `assist`, one step at a time on accumulated shortfall, with a shortcut to `recovery` from any other stage, `assist` included, on a 2 F gap. Coming down is also one step at a time: `recovery` → `assist` → `taper` → `boost` → `release` → `radiant_only`. Boost skips `release` only when there is nothing to test.
- Recovery always hands off to assist, whether it started from a setpoint step or from a drift. Up to revision 4.1 it returned to `boost` or `radiant_only` with the staging integrator at 0; when the floor was behind, the room lost its degree again within 15 to 30 minutes, before assist could arm, and went back into recovery (section 12). The cost of the hand-off is that the heat pump also finishes the last degree after a setpoint raise, where the radiant might have.
- Boost should end when the tekmar can hold the room on its own. The room reading cannot say so: in boost the tekmar's floor loop holds the floor at the minimum, so a room held at setpoint by boost looks the same as one the tekmar would hold anyway. Up to revision 5 boost ended when the floor minimum was under the floor reading, which in boost only happens when the room reads over, so a boost with a well-learned level never ended (section 12). Release answers the question by trying it: it steps the floor support away one degree at a time and watches the room. When the room reads over, or the floor is above the learned level, boost is plainly not holding the floor up and goes straight to `radiant_only`. The learned level starts afresh the next time boost is entered from `radiant_only`.
- In boost, shortfall counts toward arming the heat pump at half weight while the floor level is learning upward, and in full whenever it is not (section 6).

## 6. Integrating the error

Each run computes one increment: the error that applied over the minutes since the last run, multiplied by those minutes. The increment is zero while the room read at setpoint.

Which error applied depends on what triggered the run:

| Trigger | Error used for the increment |
|---|---|
| This zone's room reading changed | Setpoint minus the reading from before the change |
| This zone's setpoint changed | The setpoint from before the change, minus the reading |
| 5-minute tick, start-up, or the other zone | The current error (nothing changed here since the last run) |

This is what makes a reading that flickers between two values count by how long each one lasted. The heat pump trim (section 8) uses the same interval error. The automation runs in queued mode so that every change gets its own run. Everything else (stage changes, the floor minimum, the heat pump) acts on the current error.

It feeds two accumulators, which need different memory:

| Accumulator | Units | Leaks at setpoint | Reset | Range |
|---|---|---|---|---|
| Learned floor level | F, at 1 F per 90 degree-minutes | No | Set to the floor reading on entering boost from radiant only | Room setpoint to floor cap |
| Staging integrator | Degree-minutes, signed | Yes, 0.25 per minute | On a stage change (to +30 when taper hands back to boost; up to revision 5.2, on leaving assist) | -30 to +60 |

### The learned floor level

The level is the floor temperature that holds the room at setpoint. It is a real memory: it is not tied to the current floor reading.

It learns only on valid evidence:

- the stage is `boost`, and has been for at least 45 minutes (`level_settling_minutes`). Coming from assist, the room still holds the heat pump's heat; coming from `radiant_only`, the room has not yet responded to the floor. The pause is timed from the stage change, so it also applies when the heat pump stays in heat mode in freeze-risk weather;
- the room was exactly 1 F off. Larger gaps are treated as disturbances (the fireplace, cooking, sun, a setback, an open door) and teach nothing.

| Room | Floor vs. level | Level |
|---|---|---|
| 1 F short | Floor within 1 F of the level, or above it | Rises. If the floor is above the level, it first jumps up to the floor reading. |
| 1 F short | Floor 1 F or more under the level | Holds. The floor is still climbing toward the level, so the error does not yet say whether the level is enough. Without this the level would run away upward. |
| 1 F over | Anywhere | Falls, at the same slow rate. There is no jump down to the floor reading. |
| At setpoint, or 2 F or more off | Anywhere | Holds |

The asymmetry is deliberate. After the fireplace has been on, the floor is well below the level while the room passes back through "1 F over"; a downward jump would erase the level at exactly the moment it is needed.

### The staging integrator

Shortfall counted toward arming the heat pump. Time over setpoint works it back down and a little below zero, so a room that has just been over is slower to escalate. The negative side is capped at -30 (`staging_integrator_minimum`): enough to add about 30 minutes of patience after a spell over setpoint, but not so much that a long warm spell or an evening with the fireplace on builds up a debt that delays the heat pump. The positive side is capped at +60 (`assist_start_degree_minutes`), the highest threshold anything reads. In `assist`, `taper` and `recovery` nothing reads the integrator, and it is set again on leaving, so a larger value would mean nothing.

| Situation | Weight of shortfall |
|---|---|
| `radiant_only`, `recovery`, `assist`, `taper` | Full |
| `boost`, level learning upward: room 1 F short, past the first 45 minutes of boost, floor within 1 F of the level or above it, and not within 1 F of the cap | Half |
| `boost`, any other time | Full |

Half weight is patience while the floor loop is still working on the problem. Whenever the level cannot learn, the floor loop has nothing more to offer, and the shortfall counts in full.

What it triggers:

| In stage | Reaches | Action |
|---|---|---|
| `radiant_only` | +30 | Enter boost |
| `boost` | +60, with the room reading short | Arm the heat pump (assist) |

Simulated times to arm the heat pump with the room steadily 1 F short:

| Situation | Time |
|---|---|
| Floor at the cap | About 1 hour |
| Floor well under the level | About 1 hour |
| The same, straight after a long spell over setpoint (for example the fireplace), with the integrator at its -30 minimum | About 1.5 hours |
| Just back in boost from taper (integrator starts at +30) | About 30 minutes |
| Boost just started from `radiant_only` | About 1.25 hours (45 minutes at full weight, then half) |
| Long-running boost, level learning upward | About 2 hours |

- **Why it leaks and does not reset:** the tekmar reports whole degrees, so a room that is really 0.5 F short flickers between "at setpoint" and "1 F short". Resetting at setpoint would mean it never accumulates.
- **Carry after assist:** when taper hands back to boost (up to revision 5.2, on leaving assist) it restarts at +30, half way to the +60 that arms the heat pump. If the room sags again soon, the heat pump is re-armed in about 30 minutes, because shortfall counts in full while the level is paused after the stage change. If the room holds, the leak fades that memory in about 2 hours. The carry must stay below `assist_start_degree_minutes`.
- Elapsed minutes are capped at 10 per run, so an outage cannot add a large amount.

## 7. The floor loop (boost, assist and release)

The tekmar modulates its heat call around the floor minimum as well as around the air setpoint, and it does so on a finer temperature reading than it reports. Observed:

| Floor minimum vs. floor reading | tekmar behavior | Observed |
|---|---|---|
| 0 (disabled), room at setpoint | Pulses of 3-7 minutes in every 14 or so | Several periods |
| 2 F above | Continuous call (100-131 minutes) | Both boost runs, Nov 26 |
| 1 F above | Pulsing, about 72% on | Nov 25 23:30 to Nov 26 02:52 (minimum 77, floor 76) |
| At the reading | Pulsing, about 55% on | Nov 26 02:52 to 07:11 (minimum 77, floor 77) |
| 1 F below | One 1-minute call in 15 minutes | Nov 27 00:10 to 00:25, room 2 F over. A single short sample. |
| 2 F or more below | No calls | Several periods |

So the floor minimum is the setpoint of an inner proportional loop on floor temperature. It saturates about 2 F above the reading and appears to do little from 1 F below. The band at and below the reading is thinly observed; section 12 lists the measurement still to be made. The controller runs an outer loop on room temperature and writes its output to the floor minimum:

    floor minimum = learned level                 (I)
                  + 1 F if the room reads short   (P)
                  - 1 F if the room reads over

The output, but not the level, is then limited to a window around the floor reading:

| Room | Window for the floor minimum |
|---|---|
| Short or at setpoint | Floor reading - 2 F to floor reading + 2 F, and under the cap |
| 1 F over | Floor reading - 2 F to floor reading - 1 F |
| 2 F or more over | Floor reading - 2 F: stop holding the floor. The level is kept. |

At the top of the window the tekmar's floor loop calls continuously; below the bottom it contributes nothing. In between it modulates. The nudge stays at 1 F, so boost reaches floor + 2 only when the learned level plus the nudge asks for it: with the room reading short and the level at least half a degree above the floor, which is the usual steady state, since the level carries the floor loop's own droop. A shortfall that lasts lifts the level there within about 45 minutes. At setpoint the minimum is the level, usually floor + 1. While the room reads 1 F over, the minimum is never higher than 1 F under the floor reading, whatever the level says.

Up to revision 5.1 the top of the window was floor + 1, on the reasoning that a 2 F swing would turn the tekmar's proportional control into an on/off switch. With a learned level the full call is no longer a fixed rule but something the level and the nudge ask for, and in simulation it cut the time the room reads short by half or more between 42 and 45 F outdoors (section 12). The nudge and the level still move one degree at a time; a change from reading short to reading over now moves the minimum by up to 3 F, from floor + 2 to floor - 1.

How this plays out (simulated):

- **Cold snap.** The room reads short with the floor at the level. The minimum leads the floor by a degree, then two as the level creeps up, and the floor follows. If the room stays short, the heat pump is armed within one to two hours.
- **Fireplace or cooking.** The room goes several degrees over. The level holds, the minimum drops to the bottom of the window, and the floor cools. When the room comes back to setpoint the level is still where it was, so the minimum goes straight to the top of the window, floor + 2 if the level is that far above the floor. If the room then reads short, the radiant is behind and the heat pump is armed in about an hour and a half.
- **Mild day.** The room reads 1 F over. The level comes down slowly and the minimum sits under the floor reading. After three hours with no short reading, boost hands straight to `radiant_only`.
- **Mild day, room at setpoint.** The level is right and the room holds at setpoint without reading over. After three hours with no short reading, boost hands to `release`, which steps the floor support down. If the room holds, `radiant_only` follows 60 to 90 minutes later.
- **Stale level.** If the load falls while learning is blocked, the level stays too high. At setpoint the minimum then pushes, the room goes 1 F over, the minimum backs off, and the level comes down a little each time. This is slow (hours) and costs about 1 F of overshoot at a time. It is the accepted price of keeping the level while the fireplace is on; a long warm spell usually ends boost anyway (directly, or through `release`), which resets the level on the next entry.

The thermostat takes whole degrees, so the output is rounded. Each degree of floor moves the room about 0.5 F.

In `assist` and `taper` the radiant is, by definition, behind, so the floor minimum is held at floor reading + 1 F (`assist_floor_lead`, under the cap) whatever the level says, unless the room reads over; then the rules above apply. Holding it at floor + 2, the top of the window, through a long assist was simulated for revision 5.2: it saved some heat pump hours, but after setbacks and the fireplace the floor overshot once the heat pump stopped, and the room then read short more often and the heat pump started more often (section 12). The level stays frozen during assist and taper and is raised to the floor reading, if it is below it, when taper hands back to boost (up to revision 5.2, when assist did). Without this, a long assist left the level where it started while the floor rose, the minimum sank to the bottom of the window whenever the room read setpoint, and the heat pump carried load the radiant could have taken.

In `release` the floor minimum steps down 1 F every 30 minutes (`release_step_minutes`), starting from where boost held it at setpoint (the learned level, no higher than the top of the window) and stopping at the floor reading - 2 F, where the tekmar's floor loop adds nothing. The first step is taken on entry. In steady boost the minimum usually sits at floor + 1, because the level carries the floor loop's own droop, so release normally takes three steps (floor, floor - 1, floor - 2) and lasts 90 minutes; from floor it takes two and lasts 60, and from a stale level at floor + 2, four and 120. The steps are one degree, for the same reason as above. The level does not learn in `release`, and if the room reads short, boost resumes with the level as it was and with its 45-minute settling time, so the shortfall release caused does not raise the level.

In `recovery` the floor minimum and the level are not touched. In `radiant_only` the floor minimum is always 0.

No derivative term is used yet. It would need a sub-degree room reading; see section 12 for the sensor comparison.

## 8. Heat pump setpoint and sensor offset

### In assist: a PI loop of its own

Up to revision 5.2 assist set the heat pump to its own reading + 1 F while the tekmar read short and its own reading − 1 F otherwise, and rewrote it every time the tekmar reading changed. That is an on/off thermostat on top of an inverter: the tekmar reports whole degrees, the room sits on the boundary while assist holds it, and the setpoint flipped by 2 F many times an hour (section 12). Revision 6 gives the heat pump a steady target and changes it slowly:

    heat pump setpoint = room setpoint + learned offset + trim      (I)
                         + 0.5 F while the room reads short          (P)
                         − 0.5 F while it reads over

The trim moves only in assist, on the same interval error as the staging integrator (section 6):

| Room over the interval | Trim |
|---|---|
| 1 F or more short | Rises 1 F per 30 minutes (`trim_rise_minutes_per_degree`). Anything over 1 F counts as 1 F, so a large gap, which is recovery's job, cannot wind it up. |
| At setpoint | Falls 1 F per 120 minutes (`trim_settle_minutes_per_degree`), so the heat pump backs off once the floor has caught up |
| 1 F or more over | Falls 1 F per 30 minutes (`trim_over_minutes_per_degree`) |

It is limited to −3 F to +2 F, and starts at 0 whenever assist starts from boost or recovery. With the room 1 F short and a fresh trim, the heat pump is asked for about a degree more than it reads, the same small call as before; the difference is that the call does not flip off and on as the reading flickers.

The heat pump's own reading is no longer used in assist, so a dropout of its wireless sensor (below) no longer moves the assist setpoint. The learned offset is frozen in assist and taper, so the trim is the only thing that moves the setpoint there.

**Rate limit.** While the heat pump is in heat mode, `script.hsc_set_heat_pump` changes its setpoint at most once every 10 minutes (`heat_pump_min_minutes_between_changes`), in every stage, and stamps `input_datetime.hsc_<zone>_hp_last_change` when it does. A change that has to wait is not sent; the next run asks again. Turning the heat pump on, with its setpoint, is not delayed (how soon it may start again is `min_minutes_heat_pump_off`), and a stamp in the future never blocks a change. The cost is that a setpoint change made at the wall while the heat pump is heating reaches it up to 10 minutes later.

**Leaving assist: taper.** Assist hands over to `taper` once the room has not read short for 20 minutes (`assist_hold_minutes`) and the trim has fallen to −1.5 F (`taper_start_trim`), meaning the heat pump has already backed off on its own. In real cold the trim stays above that, so assist holds and the heat pump keeps modulating; in the simulated cold spell assist ran 24 hours a day once the floor reached its cap. Taper is release for the heat pump: its setpoint steps down 1 F every 15 minutes (`taper_step_minutes`) from where the trim put it to setpoint + offset − 2.5 F (`taper_end_trim`), the first step on entry, and the last step is held one more step. That is usually one step and 15 minutes. If the room holds, taper hands to boost and the heat pump is turned off (or rests, in freeze-risk weather); if the room reads short, assist resumes with the trim as it was, without the heat pump being switched off and on. A 2 F gap takes the shortcut to recovery from taper too.

Up to revision 5.2 assist ended 20 minutes after the room last read short and switched the heat pump off. With the radiant maxed out, the room sagged again and assist was re-armed, so the heat pump was turned off and on several times a day (section 12).

If Home Assistant goes down in assist or taper, the heat pump is left in heat mode between 3 F below and 2.5 F above setpoint + offset.

### Learned offset

The controller keeps a slow running average of (heat pump reading - room reading), clamped to +/-3 F. The weight of a new reading is scaled by the time since the last run, so the average adapts at the same pace however often the automation runs. It is used for every heat pump setpoint, which are expressed in tekmar terms:

| Situation | Heat pump setpoint |
|---|---|
| `recovery` | Setpoint - 1 F + offset |
| `assist` | Setpoint + offset + trim ± 0.5 F |
| `taper` | Stepping down to setpoint + offset - 2.5 F |
| Resting (freeze-risk weather) | Setpoint - 3 F + offset |

The offset is learned in every stage except assist and taper, where it is frozen (revision 6).

- The MHK2 does not depend on airflow through the unit, so the offset is learned in every mode, including off (but not in the assist and taper stages, above).
- If the wireless link drops, the unit falls back to its internal sensor, which can be far off (for example warm coils from other zones calling while this unit is off). Any reading more than 3 F (`offset_max_deviation`) from where it is expected, which is the tekmar reading plus the learned offset, is treated as that fallback: it is ignored for learning. (Up to revision 5.2 it was also not used to place the assist setpoint; assist no longer uses the reading.) If the true offset ever moved by more than 3 F from the learned one, readings would stay untrusted and the offset could not relearn; that would indicate a sensor problem, and the offset helper can be set by hand.
- During such a dropout the heat pump is controlling on its internal sensor. The controller does not detect or correct for this beyond not trusting the reading.

### Freeze protection

When the heat pump is not needed (`radiant_only` or `boost`):

- 24-hour outdoor average below `freeze_protect_outdoor_temp`, or outdoor reading missing: rest in heat mode at setpoint - 3 F (`rest_droop`), below the 2 F recovery threshold.
- Otherwise: off.

The threshold is set well above the outdoor temperature at which the radiant alone could no longer hold about 50 F in an unoccupied house, which is enough to keep the pipes from freezing. The Living Room uses 20 F (30 F up to revision 4.1, sized for 60 F); in the simulator the radiant alone, on the tekmar's own control, holds about 50 F down to roughly 10 F outdoors. The Den is set to -20 F, which effectively disables it. There is 2 F of hysteresis.

## 9. Failure behavior

| Event | Behavior |
|---|---|
| Thermostat or heat pump unavailable | The zone is skipped for that run. Nothing is written. |
| A required reading is missing | The zone is skipped for that run. |
| Radiant thermostat set to off | Floor minimum set to 0 and stage reset. The heat pump is left alone, unless the stage was `assist`, `taper` or `recovery`: then the controller had it running, and turns it off. |
| Heat pump in cool, dry or fan | The heat pump is left alone. |
| Controller disabled for a zone | Nothing is written; devices keep their current settings, including the floor minimum. |
| Home Assistant restarts | Stage, integrator, offset and timestamps are restored from helpers. The automation also runs at start. |
| Home Assistant down, in `radiant_only` or `recovery` | Both devices sit at ordinary settings. |
| Home Assistant down, in `boost` | The floor minimum stays where it was. This can overheat the room if the weather warms. It is the accepted risk of using the floor minimum, and is the same exposure the earlier regression control had. |
| Home Assistant down, in `assist` or `taper` | As for boost, and the heat pump is left in heat mode between 3 F below and 2.5 F above setpoint + offset. |
| Home Assistant down in freeze-risk weather | The heat pump is already resting at setpoint - 3 F and acts as a backstop. |

## 10. Helpers

Per zone, where `<zone>` is `living_room` or `den`. Eighteen helpers in total, defined in YAML in the package (section 14). They are not editable in the UI.

| Entity | Type | Configuration |
|---|---|---|
| `input_boolean.hsc_<zone>_enabled` | Toggle | |
| `input_select.hsc_<zone>_stage` | Dropdown | Options: `radiant_only`, `recovery`, `boost`, `release`, `assist`, `taper` |
| `input_datetime.hsc_<zone>_stage_since` | Date and time | When the current stage began |
| `input_datetime.hsc_<zone>_last_short` | Date and time | Last run on which the room read 1 F or more below setpoint, in any stage |
| `input_number.hsc_<zone>_integral` | Number | Staging integrator. Min -100, max 100, step 0.1. The controller keeps it between `staging_integrator_minimum` and `assist_start_degree_minutes`, which must stay inside these bounds. |
| `input_number.hsc_<zone>_floor_level` | Number | Learned floor level in F. Min 0, max 100, step 0.01 |
| `input_number.hsc_<zone>_hp_offset` | Number | Min -3, max 3, step 0.01 |
| `input_number.hsc_<zone>_hp_trim` | Number | Heat pump trim in F (revision 6). Min -5, max 5, step 0.01; the controller clamps it to `trim_min` .. `trim_max` on every read |
| `input_datetime.hsc_<zone>_hp_last_change` | Date and time | When the controller last changed the heat pump's setpoint while it was heating (revision 6, the rate limit) |

None of these has an `initial:` value set, so Home Assistant restores the last value on restart.

## 11. Tunables

Set per zone at the top of the automation.

| Name | Default | Meaning |
|---|---|---|
| `freeze_protect_outdoor_temp` | 20 (Living Room), -20 (Den) | Below this 24-hour outdoor average, an idle heat pump rests in heat mode |
| `rest_droop` | 3 | Resting heat pump target, in F below setpoint |
| `recovery_start_error` | 2 | Enter recovery at this many F below setpoint |
| `recovery_stop_error` | 1 | Recovery stops this many F short of setpoint |
| `min_minutes_recovery` | 15 | Minimum time in recovery |
| `min_minutes_heat_pump_off` | 15 | Minimum heat pump off time before it may start |
| `boost_start_degree_minutes` | 30 | Shortfall that starts boost |
| `assist_start_degree_minutes` | 60 | Weighted shortfall, in boost, that arms the heat pump. Also the most the staging integrator will hold. |
| `assist_carry_degree_minutes` | 30 | Staging integrator value when taper hands back to boost. Keep below `assist_start_degree_minutes`. |
| `integral_decay_at_setpoint` | 0.25 | Degree-minutes lost per minute at setpoint |
| `staging_integrator_minimum` | -30 | Most excess the staging integrator will remember |
| `assist_hold_minutes` | 20 | Assist may hand to taper this long after the room last read short (and once the trim is at `taper_start_trim`) |
| `level_settling_minutes` | 45 | The floor level does not learn for this long after boost starts |
| `integral_minutes_per_degree` | 90 | The floor level moves 1 F per this many degree-minutes of error |
| `floor_behind_margin` | 1 | The radiant is behind when the floor is this far under the level |
| `learning_shortfall_weight` | 0.5 | Weight of shortfall toward assist while the level is learning upward |
| `floor_stop_holding_error` | 2 | Room this far over setpoint: stop holding the floor |
| `floor_proportional_step` | 1 | Floor minimum nudge, in F, while the room reads short or over |
| `floor_max_lead` | 2 | In boost and release, the floor minimum is never more than this above the measured floor (1 up to revision 5.1) |
| `assist_floor_lead` | 1 | In assist, the floor minimum is held this far above the measured floor |
| `floor_max_lag` | 2 | ...or more than this below it |
| `boost_release_minutes` | 180 | Boost ends after this long without a short reading: into `release`, or straight to `radiant_only` if boost is plainly not holding the floor up |
| `release_step_minutes` | 30 | In `release`, the floor minimum steps down 1 F per this many minutes, and the last step is held this long |
| `offset_learning_rate` | 0.05 | Weight of a new offset observation, per 5 minutes |
| `offset_max_deviation` | 3 | Heat pump readings further than this from the room reading plus the learned offset are not trusted |
| `heat_pump_min_minutes_between_changes` | 10 | While the heat pump heats, its setpoint changes at most once per this many minutes (revision 6) |
| `assist_start_trim` | 0 | Heat pump trim on entering assist, in F added to setpoint + offset |
| `trim_rise_minutes_per_degree` | 30 | The trim rises 1 F per this many minutes while the room reads short |
| `trim_settle_minutes_per_degree` | 120 | ...falls 1 F per this many minutes while it reads at setpoint |
| `trim_over_minutes_per_degree` | 30 | ...and 1 F per this many minutes while it reads over |
| `trim_proportional_step` | 0.5 | Heat pump setpoint nudge, in F, while the room reads short (+) or over (−) |
| `trim_min`, `trim_max` | -3, 2 | Trim limits |
| `taper_start_trim` | -1.5 | Assist hands to taper only once the trim has fallen to this |
| `taper_step_minutes` | 15 | Taper lowers the heat pump setpoint 1 F per this many minutes, and holds the last step this long |
| `taper_end_trim` | -2.5 | Taper steps down to setpoint + offset + this |

## 12. Test status and revision history

### Revision 1: first day of live operation (2026-11-26, 11:30-20:00)

Living Room, setpoint 65 F, outdoor 45-47 F. Two nearly identical cycles about 5.5 hours apart:

| Step | Cycle 1 | Cycle 2 |
|---|---|---|
| Room drops to 64 F | 11:56 | 17:21 |
| Boost starts | 12:25 | 17:50 |
| Floor rises its first 1 F | 13:42 (77 min in) | 19:32 (102 min in) |
| Assist starts (90-minute limit) | 13:55 | 19:20 |
| Room reaches 65 F | 14:00 (5 min) | 19:28 (8 min) |
| Room peaks at 67 F | 14:11 | 19:41 |
| Heat pump off | 14:20 (25 min run) | 19:45 (25 min run) |
| Boost drops to radiant only | 14:30 | 20:00 |

The Den stayed in `radiant_only` all day at 66-67 F.

What this showed:

- **Heat pump overshoot.** The room reached setpoint 5-8 minutes after the heat pump started, but revision 1 needed 20 degree-minutes above setpoint before leaving assist, so the heat pump ran 25 minutes and the room went 2 F over.
- **Boost needs more time.** During boost the tekmar called continuously, but the boiler supply sat near 120 F for the first 15 minutes and then climbed slowly, reaching about 170 F after 100 minutes. The floor's first degree arrived just as assist cut in.
- **Fast de-escalation was pointless.** The floor minimum stepped down 2 F per run from 79 F against a floor at 77 F, so the radiant shut off on the first step.
- **Dropping the floor minimum to 0 caused the cycle.** With no floor minimum the tekmar's own loop ran only 20-30% duty at setpoint. The room sagged, boost had to drive the floor back up from behind, the heat pump covered the gap and overshot, and the floor minimum was dumped again.

Compared with the regression control overnight on Nov 25-26 (same 65 F setpoint, outdoor in the mid-40s, floor minimum held at 76-77 F, heat pump in heat mode at 65 F):

| | Regression (23:33-07:11) | Revision 1 (11:35-20:11) |
|---|---|---|
| Room range | 65-68 F | 64-67 F |
| Average vs. setpoint | +1.3 F | -0.3 F |
| Time at the most common reading | 68% at 66 F | 49% at 64 F |
| Time within +/-1 F of setpoint | 92% | 93% |
| Time below setpoint | 0% | 49% |
| tekmar call pattern | Steady: about 10 min on, 4 off | About 3 min on, 10 off; then 100 min continuous; then 45 min off |

The regression ran warm but steady, because a sensible floor minimum was held all the time and the radiant kept delivering the base load. Revision 1 was centered better but swung.

### Revision 2 (2026-11-26)

Changes made in response:

1. Boost is a long-lived state that keeps and slowly trims the floor minimum. It ends only when the minimum has been trimmed to within 3 F of the room setpoint.
2. The 2 F-per-run step-down is replaced by a 1 F trim after 30 degree-minutes of excess.
3. The 90-minute boost timer is removed. A single signed integrator arms the heat pump at +120.
4. Assist follows the tekmar reading and ends 20 minutes after the room last read short, with the integrator restarting at +90.
5. Recovery no longer zeroes the floor minimum, and returns to `boost` or `radiant_only` depending on whether one is set.
6. The automation also runs on every change of the tekmar reading.
7. The integrator is plainly signed. It no longer clears the opposite side when the sign changes.
8. A `last_short` helper per zone was added.

Goal: hold the room within +/-1 F of setpoint.

#### Revision 2: first night (2026-11-26 20:00 to 2026-11-27 09:00)

Living Room, setpoint 65 F, outdoor rising from 48 to 54 F. The heat pump never ran.

| Time | Event |
|---|---|
| 20:00-21:55 | Radiant only. Room flickers between 64 and 65 F. |
| 21:55 | Boost starts. Floor minimum set to 82 F (floor + 2). |
| 21:59-00:10 | tekmar calls continuously for 131 minutes. |
| 22:43 | Room reaches 65 F. The minimum is held at 82 F, so the call continues. |
| 23:58-03:12 | Room at 67 F. |
| 00:10-02:55 | Minimum trimmed 1 F every 15 minutes, from 79 to 68 F. No effect; it was below the floor throughout. |
| 03:00 | Boost releases to radiant only. No heat call from 00:18 to at least 08:40. |

What this showed:

- **"Hold" kept pushing.** A minimum 2 F above the floor reading is a full-on command, and it was held after the room reached setpoint.
- **A 2 F lead defeats the tekmar's own modulation.** Within about 1 F of the floor reading the tekmar pulses; at 2 F it calls continuously.
- **The signed integrator delayed the trim.** About +44 degree-minutes accumulated while the room was short had to be worked off before the -30 trim threshold could be reached, about 20 minutes later than otherwise.
- **The trigger-on-change did improve the integrator.** The 64/65 F flicker was weighted by time, which correctly held boost off for 80 minutes.
- **The weather warmed**, which stretched the overshoot. The Den sat at 67-68 F all night in radiant only.

#### The tekmar reading swings more than the room

In the last two events the tekmar moved two to three times as far as either independent sensor in the Living Room:

| Event | tekmar | AirGradient | Hue motion sensor |
|---|---|---|---|
| Boost, night of Nov 26 | +2.7 F | +0.9 F | +0.8 F |
| Heat pump run, Nov 26 14:00 | +2.1 F | +0.7 F | +1.2 F |

The cause is not known. The tekmar remains the reference, since its own loop acts on that reading, but part of a "2 F over" reading may be local to the thermostat.

#### Sub-degree sensors for a future derivative term (72 hours, hourly)

| | AirGradient | Hue, Living Room | Hue, Office (vs. Den tekmar) |
|---|---|---|---|
| Hourly change correlated with tekmar | 0.77 | 0.78 | 0.47 |
| tekmar change per 1 F sensor change | 1.7 F | 1.0 F | 0.5 F |
| Update rate | Every minute | Every 5-10 minutes | Every 5-10 minutes |
| Step size | 0.02 F | 0.18 F | 0.18 F |

The AirGradient is the better rate source for the Living Room: the Hue's 0.18 F steps would put about +/-0.5 F per hour of noise on a 30-60 minute rate. The Office sensor sees swings the Den tekmar does not and is not usable for the Den.

### Revision 3 (2026-11-27)

Changes made in response:

1. The floor minimum is set by an outer PI loop on room temperature (section 7), replacing the push/hold/trim rules.
2. The floor minimum is limited to between the floor reading - 2 F and + 1 F, so the tekmar's own floor control keeps modulating.
3. A learned floor level per zone holds the integral term. It is frozen in assist and for 45 minutes after the heat pump stops.
4. The staging integrator, in boost, counts only shortfall the floor loop could not absorb. The heat pump is armed at +60 of that.
5. Boost ends when the room has not read short for 3 hours and the floor minimum is at its lower limit, replacing the "within 3 F of the room setpoint" test, which the new limits made unreachable.
6. A `floor_level` helper per zone was added.

Revision 3 was deployed on the morning of 2026-11-27 and superseded the same day, before it produced enough data to assess.

### Revision 4 (2026-11-27)

Reviewing revision 3 showed that its learned level changed very little. Because the level was clamped to the same window around the floor reading as the output, it could only shift the floor minimum by about a degree, and after a spell over setpoint it delayed the push by 90 to 180 minutes. It also could not arm the heat pump while the floor was still rising, however slowly.

Changes:

1. The learned level is no longer tied to the floor reading. Only the output is limited to the window (section 7).
2. The level learns only when the room is exactly 1 F off, and upward only once the floor has reached it (section 6). It holds through large excursions such as the fireplace running.
3. With the room 2 F or more over, the floor minimum goes to the bottom of the window. With the room 1 F over, it is never more than 1 F under the floor reading.
4. Shortfall counts toward arming the heat pump in full when the radiant is behind, and at half weight otherwise, replacing the "unabsorbed shortfall" routing.
5. The staging integrator's negative side is capped at -30.
6. Boost ends when the room has not read short for 3 hours and the floor minimum is under the floor reading.

Checked for revision 4: the YAML parses, the new expressions were evaluated against live entities in the Home Assistant template engine, and the floor loop was simulated for the cold, fireplace, mild and stale-level cases. Two faults found by the simulation were fixed before release: a downward jump that erased the level after the fireplace had been on, and an uncapped negative integrator debt that blocked the heat pump.

On the same day the scripts, the automation and the helpers were moved into one package, with the helpers defined in YAML (section 14).

### Revision 4.1 (2026-11-27): external review

An external review of the package found three bugs and two design problems. Four were accepted and fixed; one rested on an error in this document.

1. **Error credited to the wrong reading (bug).** Each run multiplied the current error by the minutes since the last run, but when a change of reading triggered the run, those minutes were spent at the old reading. A one-minute dip was credited with however long the room had sat at setpoint before it. Fixed: the increment uses the value from before the change (section 6), and the automation is queued so no change is dropped.
2. **Learning pause could be skipped (bug).** The 45-minute pause after assist was tied to the heat pump being off, so it never applied in freeze-risk weather, where the heat pump stays in heat mode. Fixed: the level does not learn for the first 45 minutes of any boost period.
3. **Heat pump trust window off-centre (bug).** Readings were compared with the room reading, not with the room reading plus the learned offset. Fixed.
4. **Floor minimum 1 F under the reading (not changed).** The review argued that the minimum still does work 1 F under the floor reading, so the cap while the room is over and the boost release test were both too lenient. It relied on a table in section 7 that was wrong: the steady pulsing was seen 1 F above and at the reading, not at and 1 F below it. The one sample at 1 F below shows almost no calls. The table is corrected and the rules are kept, pending the measurement below. The alternative, dropping the minimum 2 F under the floor on any over-reading, would defeat the tekmar's proportional control.
5. **Half weight applied while the level could not learn.** Fixed: shortfall counts at half weight only while the level is learning upward (section 6).

Smaller fixes: the staging integrator's positive side is capped at `assist_start_degree_minutes` in place of an arbitrary 1000; the offset average is scaled by elapsed time; the heat pump is turned off if the radiant thermostat is turned off during assist or recovery.

One consequence to watch: with the room steadily 1 F short, the heat pump is now armed about 1.25 hours after boost starts from `radiant_only`, where revision 4 took 1.7 to 2 hours. Raise `assist_start_degree_minutes` if that gives boost too little time.

Checked for revision 4.1: the YAML parses, and the trigger expressions were evaluated in the Home Assistant template engine for a reading change, a setpoint change and a time tick.

### Revision 5 (2026-11-27): the escalation ladder

Revision 4.1 was simulated (the simulator and the scenarios are in [heat_stage_controller_scenarios.md](heat_stage_controller_scenarios.md)) before it had run end to end. The simulation showed that when the load outruns the floor, as in a cold front or the morning after a setback, recovery handed back to `boost` or `radiant_only` with the staging integrator at 0. The room then lost its degree again in 15 to 30 minutes, before assist could arm, and went back into recovery. In a simulated cold front this happened 19 times in 16 hours, with 19 heat pump starts and the room 2 F short for 21% of the day. Alternatives considered: returning from recovery with the integrator already at +60; sending a 2 F gap in boost to assist instead of recovery; starting recovery only on setpoint steps; choosing the hand-off by whether the floor had reached the learned level (rejected: the level is most likely to be stale exactly when recovery fires); and pausing the boost release clock while the room is 2 F or more over (no longer needed once the hand-off was fixed).

Changes:

1. Recovery always hands off to assist. Recovery → `boost` and recovery → `radiant_only` are removed. When recovery came from `radiant_only`, the learned level starts at the floor reading.
2. In assist the floor minimum is held at the top of its window, then floor + 1, unless the room reads over (section 7).
3. On assist → boost the learned level is raised to the floor reading if it is below it.
4. `rest_droop` is 3 (was 2), and the Living Room's `freeze_protect_outdoor_temp` is 20 F (was 30 F): anything above 50 F indoors protects the pipes. In simulation neither made a difference to stage changes: the recovery in a cold-snap setback came from the radiant being unable to hold the setback, not from the resting heat pump.
5. The 2 F shortcut to recovery also applies from assist, so a setpoint step made while assist is running gets recovery's full-output target instead of assist's 1 F call. The simulator cannot show a gain here: its heat pump already reaches full output on a 1 F call. A real inverter on a 1 F differential is expected to be gentler.

Simulated results, revision 4.1 against revision 5:

| Scenario | Time 2 F short | Heat pump off → heat | Heat pump full-load hours |
|---|---|---|---|
| Cold front overnight | 21% → 3% | 19 → 5 | 2.5 → 4.0 |
| Setback and evening raise | 13% → 5% | 12 → 9 | 2.2 → 3.2 |
| Fireplace evening | 9% → 2% | 7 → 4 | 0.6 → 0.7 |
| Setback in a cold snap | 7% → 5% | 0 → 0 (resting) | 11.4 → 11.5 |

The room is held instead of sitting 1 to 2 F short, which costs heat pump hours. Coming back from a setback on a mild day, boost and assist take turns for several hours while the floor catches up, and radiant only follows boost's 3-hour release.

### Revision 5.1 (2026-11-28): leaving boost

Finding: boost could not end while it was working. Up to revision 5, boost ended after 3 hours without a short reading if the floor minimum was under the floor reading, meant as "the minimum is not what is holding the floor up". But in boost the tekmar's floor loop holds the floor at the minimum, so the floor gets above it only when the room reads over (the minimum is then capped 1 F under the floor) or after the level has learned down below the floor, which also takes the room reading over. The test meant "the room has more heat than it needs", not "the tekmar would hold it". Once the level is right, the room holds at setpoint, never reads over, and boost never ends. The Living Room on 2026-11-27/28 showed the conditions: the tekmar alone held 65 F for a day at a 48.5 F outdoor average, with the floor at 69 to 74 F. In simulation, the same conditions entered from a cool floor stayed in boost for 46 of 48 hours, with the floor and room where radiant only puts them.

The reading alone cannot settle it. Near the boundary boost does real work that whole-degree readings hide: at 47 F outdoors and 68 F, boost holds the room 0.10 F under setpoint on average and the tekmar alone 0.37 F, with the reading at 68 nearly all the time either way. The only way to know whether the tekmar can hold the room is to let it try.

Alternatives considered: ending boost after 3 quiet hours unconditionally (in simulation it released and re-entered at 44 to 46 F, the room read short 30% of the time instead of 22% at 45 F, and the level was discarded each time); the same step-down run inside `boost`, timed from the last short reading (the same behavior, but invisible in the stage history, and it needs an extra rule for the run on which the room first reads short); steps fixed to the floor reading (floor - 1, then floor - 2), rejected because boost usually holds the minimum at floor + 1, so the first step would be a 2 F drop; and the `_floor` entity's call status, which does not reflect the heat call (section 4).

Changes:

1. New stage `release`, entered from `boost` after 3 hours without a short reading. It steps the floor minimum down 1 F every 30 minutes from where boost held it to the floor reading - 2 F, the first step on entry (section 7). If the room holds through the last step, it hands to `radiant_only`; if it reads short, back to `boost` with the level unchanged and the integrator at 0; a 2 F gap takes the shortcut to `recovery`.
2. `boost` → `radiant_only` directly when the room reads over or the floor reading is above the learned level: revision 5's test, written in terms of the level because release lowers the minimum on purpose. `release` → `radiant_only` as soon as the room reads over.
3. New tunable `release_step_minutes` (30). `boost_release_minutes` (180) now starts release.
4. New option `release` on the stage helpers.

Simulated results, revision 5 against 5.1:

| Case | Revision 5 | Revision 5.1 |
|---|---|---|
| 65 F at 48.5 F outdoors, from a cool floor, 48 h | 46.5 h in boost, never released | Radiant only 10 h in, after a 60-minute release; room reads short 7% of the time either way |
| 65 F at 44 F, 48 h | 48 h in boost | Radiant only throughout, same room temperature |
| Setpoint 65 → 67 F, outdoors 47 to 51 F, 30 h (scenario 9) | In boost from 09:40 to the end | `release` 15:50 to 17:20, radiant only until 00:40, then boost; reads short 9% → 15% |
| 68 F at 47 F, 48 h | Boost throughout; reads short 0%, 0.10 F under on average | Two releases; reads short 14%, 0.37 F under |
| 68 F at 45 F, 48 h (and five days) | Boost and assist; 15 heat pump starts in five days | Four releases tried in 48 h, all back to boost within an hour; 15 heat pump starts in five days |

Scenarios 1 to 8 are unchanged except two. In the cold front, boost had already handed over in the 47 F lead-in (2 F short 3% → 2%, the same five heat pump starts). On the mild day, `release` started at 09:40 and ended at 10:32 when the room read over, two minutes after revision 5 released.

The cost is at the boundary. Release hands over when the tekmar can hold the room at that moment; when the load comes back, on a cooler night for instance, getting back into boost takes radiant only's usual +30 degree-minutes. In scenario 9 the room flickered between 66 and 67 from 22:31, reading short for 52 of the 129 minutes before boost returned at 00:40.

### Revision 5.2 (2026-11-28): letting boost push

Finding: boost could not run the radiant flat out. Before the learned level existed, the controller pushed the floor minimum 2 F above the floor reading whenever more heat was needed, which forces the tekmar's floor loop to 100% and defeats its proportional control. Revision 4 capped the minimum at floor + 1 to keep the tekmar modulating. With a learned level that also capped what the level could ask for: with the room reading short and the level a degree above the floor, level + nudge wanted floor + 2 and got floor + 1, about 72% on, while the radiant had headroom.

Change: the top of the window is floor + 2 (`floor_max_lead` 2); the nudge stays at 1 F, so boost only reaches floor + 2 when the level and the nudge ask for it. Assist is pinned at floor + 1 (new tunable `assist_floor_lead`), where it was before.

Alternatives simulated: the same window with assist at floor + 2, the top of the window (fewer heat pump hours in most scenarios, but after a setback the room read short 40% of the day against 30%, with 11 heat pump starts against 7, and the fireplace evening read short 41% against 32%); a window of floor + 2 only while the room reads short, to stop a stale level asking for 100% at setpoint; and capping release's starting point at floor + 1. The last two made no difference in any run and were dropped.

Simulated results, revision 5.1 against 5.2, 68 F for 48 hours:

| Outdoor | Reads short | Heat pump starts | Heat pump full-load hours | Floor minimum writes per hour |
|---|---|---|---|---|
| 45 F | 23% → 12% | 6 → 1 | 0.3 → 0.0 | 0.2 → 3.5 |
| 42 F | 43% → 15% | 26 → 0 | 1.6 → 0.0 | 0.0 → 5.3 |
| 40 F | 51% → 41% | 33 → 23 | 3.1 → 1.4 | 0.0 → 4.5 |
| 35 F and colder | unchanged; the floor is at its cap | | | |

In the scenarios, the setback-and-raise day read setpoint 70% of the time against 59%, with 7 heat pump starts against 9; the 45 F afternoon read setpoint 89% against 71%, with no heat pump starts against 2; the cold front, deep cold, cold snap and away return were unchanged or within a point. Time reading over did not rise in the steady runs, and rose a few points in the fireplace and setback scenarios (25% to 29%, 24% to 26%).

The cost is writes to the tekmar: the floor minimum now steps between floor + 1 and floor + 2 each time the reading flickers between short and setpoint, 3 to 5 times an hour between 40 and 45 F, against almost none before.

Not yet established:

- Revision 5.2 has not run.
- How often `release` fails at the boundary in the real house, and whether the room reads short noticeably more often after it hands over. If it does, a longer `boost_release_minutes` or `release_step_minutes` makes the test stricter.
- How much work the floor minimum does at and below the floor reading. To measure: with a zone disabled in the controller, set the floor minimum by hand to 1 F under the floor reading for about an hour, then 2 F under, with the room at setpoint and again with it 1 F over, and record the heat call duty from `hvac_action`. If the tekmar still calls substantially at 1 F under, the cap while the room is over needs to move down a degree. (Release already ends at 2 F under, so its outcome does not depend on this.)
- Whether the tekmar integration and the thermostat tolerate the floor minimum being rewritten as the room reading flickers: 3 to 5 times an hour between 40 and 45 F in revision 5.2.
- How a level learned at one setpoint behaves after the setpoint is changed.
- Whether a 1 F call in assist is gentle enough, and how the room behaves when the radiant is maxed out and the heat pump is carrying load. Assist has not run since revision 2, and in revision 5 it runs much longer (hours after a setback).
- Whether holding the floor minimum at floor + 1 F through a long assist overshoots once the heat pump stops.
- Behavior in weather cold enough for the floor to approach its cap.

Open observation from the backtest: on the Nov 22 return the room was 2-3 F low but recorded call duty was 80%, where the tekmar manual implies 100%. This may be the 0.1-hour resolution of the heat-hours counter.

### Revision 6 (2026-11-30): the heat pump in assist

Finding: assist drove the inverter heat pump like an on/off thermostat. It set the heat pump to its own reading + 1 F while the tekmar read short and − 1 F otherwise, and rewrote it on every change of the tekmar reading. The tekmar reports whole degrees and assist holds the room on the boundary, so the setpoint flipped by 2 F up to 24 times an hour. In the simulator at a steady 25 °F the compressor started 5.7 times an hour with a median run of 3 minutes, and the room averaged 0.5 F under setpoint, because "satisfied" meant the reading had rounded up to setpoint. The design's "heat pump starts" metric counted only off → heat mode changes (2 in that run), so none of this showed in the earlier tables. Assist also ended by switching the heat pump off 20 minutes after the last short reading; with the radiant maxed out the room sagged and assist re-armed, several times a day.

The Kumo entity's heating/idle status is derived from the setpoint, not reported by the unit, so the head's real run state cannot be observed, and the simulator's head (starts 0.5 F under its setpoint, stops 1 F over, a slow integral on its output) is a guess. Revision 6 was therefore judged first on what the controller itself sends (setpoint changes, call/satisfied reversals, turn-ons) and checked under four guesses at the head's behavior. Priorities set for it: once in assist the heat pump is needed, so comfort comes first; the floor stays at floor + 1 in assist; no more than one heat pump setpoint change per 10 minutes.

Changes:

1. Assist runs the heat pump on a PI loop: setpoint + learned offset + trim, ± 0.5 F while the room reads short or over. The trim rises 1 F per 30 minutes while the room reads short, falls 1 F per 120 minutes at setpoint and per 30 minutes over, is limited to −3 .. +2 F and starts at 0 (section 8). The heat pump's own reading is no longer used in assist; the learned offset is frozen in assist and taper.
2. `script.hsc_set_heat_pump` changes the setpoint of a heating heat pump at most once every 10 minutes, in every stage. Turning it on is not delayed.
3. New stage `taper`, between `assist` and `boost`: entered when assist has gone 20 minutes without a short reading and the trim has fallen to −1.5 F; steps the setpoint down 1 F per 15 minutes to setpoint + offset − 2.5 F, then hands to boost and turns the heat pump off. A short reading returns to assist with the trim kept.
4. New helpers `input_number.hsc_<zone>_hp_trim` and `input_datetime.hsc_<zone>_hp_last_change`, and the `taper` option on the stage helpers. Tunable `assist_call_delta` removed.

Alternatives simulated:

- **Minimum call and rest times on the old rule** (20 and 15 minutes). Compressor starts at 25 °F fell from 5.7 to 0.6 an hour, but the room swung more (standard deviation 0.22 → 0.81 F), and the rest periods let assist time out and restart (turn-ons 2 → 28).
- **A pure integral trim aimed under setpoint** (gas first). Few setpoint changes, but slow: the room spent about twice as long 2 F short as revision 5.2, and a taper that ate the trim under heavy load produced a taper → sag → recovery loop through a cold-snap night. Adding the 0.5 F proportional step, once comfort in assist came first, fixed both.
- **Floor + 2 in assist.** Slightly fewer heat pump hours, more time 2 F short; floor + 1 kept, so the radiant is held up without pushing it flat out.
- **Remembering the trim between assist runs.** No effect once assist starts at 0.
- **Holding assist while the floor is within 1 F of its cap.** It held the cold steady state, but its margin rests on the floor reading 84 rather than 83 near a tekmar limit that has not been observed, and its only way out is the room reading over. Requiring the trim to fall to −1.5 F (rather than −1) before tapering gives the same cold steady state without depending on the floor, and halves turn-ons elsewhere. With taper starting at −1.5, ending it at −2 left almost no step (most tapers lasted 0 to 5 minutes), so the end moved to −2.5, one 15-minute step.

Simulated, 838 hours (the ten scenarios, the week of 2026-11-30 at 65 °F, steady 25 to 40 °F and the four winter scenarios below), revision 5.2 → 6, under four guesses at the head's own thermostat:

| Head model | Turn-ons | Modeled compressor starts | Setpoint changes | Reads short (h) | 2 F short (h) | Reads over (h) | Heat pump full-load h |
|---|---|---|---|---|---|---|---|
| As modeled | 236 → 32 | 1635 → 306 | 3640 → 1337 | 304 → 171 | 11.8 → 7.0 | 71 → 106 | 120 → 147 |
| Tighter band (on 0.25 F under, off 0.5 F over) | 216 → 25 | 2119 → 649 | 4175 → 1380 | 298 → 151 | 8.8 → 6.6 | 72 → 75 | 122 → 142 |
| Wider band (on 1 F under, off 2 F over) | 263 → 96 | 267 → 199 | 1105 → 1074 | 377 → 210 | 72.6 → 10.1 | 72 → 190 | 109 → 156 |
| Slow inverter | 236 → 33 | 1713 → 329 | 3762 → 1211 | 308 → 165 | 11.5 → 6.6 | 72 → 99 | 121 → 146 |

No two setpoint changes were closer than 10 minutes in any run. Winter scenarios (charts in [heat_stage_controller_scenarios.md](heat_stage_controller_scenarios.md)):

| Scenario | Revision 5.2 | Revision 6 |
|---|---|---|
| Cold spell: 6 days at 68 °F, from a day in the 40s down to lows 21-24 °F, highs 32-35 °F | 42 turn-ons. Last 48 h: assist 89%, 11 setpoint changes/h, 4.6 modeled starts/h, reads short 36% | 2 turn-ons. Assist all day from day 2 with the floor at its cap and the heat pump averaging 29% output. Last 48 h: 2.0 changes/h, 0.42 modeled starts/h, reads short 22%, over 3% |
| Cold return: away at 60 °F, 68 °F from 17:00 | 24 turn-ons, recovery 5 times | 1 turn-on: recovery 17:00-18:08, then assist throughout, 1.9 changes/h |
| Mild return: 46-55 °F | 13 turn-ons; radiant only at 12:45 the next day | 3 turn-ons; assist held overnight while the floor climbed back from 67 to 78 °F (room short 23% against 52%), radiant only at 13:42 the next day |
| Boost return: 41-49 °F | 17 turn-ons | 5 turn-ons; assist held until 11:25 the next day while the floor climbed from 70 to 80 °F, radiant only at 14:25 |

The costs: 20 to 40% more heat pump energy, because the room is held nearer setpoint; more time reading over; in steady cold the room makes a slow sawtooth of about ±0.75 F every 3 to 4 hours, the limit of a loop on a whole-degree reading; and assist stays armed longer after a return from away, with the heat pump mostly idling. In the mild and boost-weather returns the heat pump is still re-armed for short runs on the following nights. That comes from the staging thresholds, not from assist (revision 5.2 does the same, with more turn-ons): radiant only discards the learned level at midday, boost restarts from the floor reading in the evening, and in mild weather the floor recovers slowly.

Checked for revision 6: the earlier revisions in the simulator give results identical to before the change; [`ha_runtime_test.py`](../tools/heat_stage_sim/ha_runtime_test.py) runs the package in a real Home Assistant with stand-in entities and passes all 18 checks on 2026.11.3 (stage changes, setpoints, the rate limit, a stamp in the future, the frozen offset, radiant off in taper, the freeze rest, a disabled zone), with no warnings logged.

Not yet established for revision 6:

- How the real head responds to a setpoint held within a degree of its reading for hours: whether it modulates down or cycles on and off at its own thermostat.
- Whether Kumo Cloud reports back the setpoint written. The unit works in 0.5 °C steps; if it reports a different °F value, the script resends the setpoint every 10 minutes, which the rate limit caps but which shows as extra writes.
- Whether one change per 10 minutes is quick enough when the load steps in the real house, and the size of the sawtooth there.
- The overnight re-arming in mild weather (above).

The open items under revision 5.2 still apply, except the one on assist's 1 F call, which revision 6 replaces.

## 13. Rollout

Done:

1. The fourteen helpers in section 10 were created in the UI. They have since been replaced by YAML helpers with the same entity IDs, with their values restored.
2. The scripts and the automation were added and loaded (revision 1, 2026-11-26). They now live in the package (section 14).
3. The regression floor-minimum automation and the outdoor-temperature heat pump automation were removed.
4. A "Heat stage controller" section was added to the Heating Plant dashboard view, including "Last read short" and "Floor level (learned)" tiles per zone.
5. Both zones were enabled at 11:30 on 2026-11-26.

To deploy revision 6:

1. Check that neither zone is in `assist` or `recovery`. (A zone already in assist when the new helpers appear starts with the trim at its lower limit, so the heat pump is asked for 3 F under setpoint + offset until the trim climbs, about 2 F an hour while the room reads short. Safe, but slow; setting `input_number.hsc_<zone>_hp_trim` to 0 avoids it.)
2. Pull the repo on the Home Assistant host.
3. Restart Home Assistant. Revision 6 adds input_number and input_datetime helpers and a stage option, and changes a script and the automation; a restart loads them together. (Without a restart: reload input numbers, input date/times and input selects first, then scripts, then automations.)
4. Check that `input_number.hsc_<zone>_hp_trim` and `input_datetime.hsc_<zone>_hp_last_change` exist and that the stage dropdowns offer `taper`.

To roll back to revision 5.2: set both stage helpers to `boost` first (revision 5.2 skips a zone whose stage it does not know, such as `taper`), then check out the revision 5.2 package and reload. The new helpers can be left in place.

Things to watch and tune first:

- Revision 6: in the Mitsubishi's history, its setpoint should change at most 6 times an hour and typically once or twice; `hsc_<zone>_hp_trim` shows what assist is asking for. `trim_rise_minutes_per_degree`: lower it if the room sits short in assist. `trim_settle_minutes_per_degree`: raise it if the heat pump backs off and the room sags. `taper_start_trim`: raise it toward −1 if assist stays armed too long with the heat pump idle; lower it if taper often hands back to assist. `heat_pump_min_minutes_between_changes`: the rate limit. `trim_proportional_step`: the immediate response to a short reading.

- `floor_max_lead`: at 2 boost can take the tekmar to a continuous call when the level and the nudge ask for it; at 1 it is capped at about 72% on. Go back to 1 if the floor minimum is rewritten more often than the tekmar tolerates, or if the room starts overshooting after a shortfall.
- `assist_floor_lead`: raise it to 2 to push the radiant flat out during assist, at the cost of overshoot after setbacks (section 12).
- `integral_minutes_per_degree`: lower it if the level is slow to find the right floor temperature; raise it if the room cycles slowly around setpoint.
- `learning_shortfall_weight`: raise it toward 1 if the room sits 1 F low too long while the floor is at the level.
- `assist_start_degree_minutes`: lower it if the room sits 1 F low for too long before the heat pump is armed; raise it to give the floor more time.
- `boost_release_minutes`: how long boost must be quiet before `release` tries handing over. Lengthen it if `release` is tried and fails often.
- `release_step_minutes`: how long the room has to hold at each step. Lengthen it if the room drifts short soon after `release` hands over.
- `assist_hold_minutes`: shorten it if the idle-but-armed period is a nuisance; lengthen it if the heat pump is being switched off and back on.
- Heat pump heat presets for these two zones are overwritten within 5 minutes while a zone is enabled. Radiant presets work as before.

## 14. Code

The code lives in one package, [`packages/heat_stage_controller.yaml`](../packages/heat_stage_controller.yaml): the helpers (section 10), the three `hsc_*` scripts and the controller automation, with its tunables at the top. It is loaded by `homeassistant: packages: !include_dir_named packages` in `configuration.yaml`.

A Python port of the controller, with a room model for trying changes before deploying them, is in [`tools/heat_stage_sim/`](../tools/heat_stage_sim/), with `heat_pump_eval.py` and `winter_report.py` for the revision 6 comparisons and `ha_runtime_test.py`, which runs the package itself in a real Home Assistant.
