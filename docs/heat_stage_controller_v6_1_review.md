# Heat stage controller revision 6.1: review comments

Review of the change from revision 5.2 (commit `07b1116`) to 6.1, against the hand-off ([heat_stage_controller_v6_1_handoff.md](heat_stage_controller_v6_1_handoff.md)), the design doc and `packages/heat_stage_controller.yaml`. Date: 2026-11-30.

**Scope.** A read of the hand-off, the package, the simulator port and the design doc changes, looking for logic problems and for places where the code does not behave as described. The simulations and the Home Assistant harness were not re-run; their results are taken as given. The one thing executed was a check of how Jinja rounds exact halves.

**Result.** No outright defects in the stage machine or the simulator port. Four places where 6.1 will behave differently from how the hand-off and design doc describe it (section 1), and several description mismatches (section 2). Nothing here has been changed in the code.

Line numbers are for `packages/heat_stage_controller.yaml` at commit `835979a`.

## 1. Logic issues

### 1.1 Taper is often zero-length, so the heat pump goes straight from assist to off

- The gate fires when the level is 1.5 °F under setpoint + offset (`heat_pump_backed_off`, `:929`).
- The taper length is `taper_step_minutes × (taper_start − taper_end)`, both measured from the live head reading (`:922`, `:939`).
- When the head reads at or above setpoint + offset at that moment, the level is already at the bottom of the window. `taper_start` then equals `taper_end` and `taper_minutes_needed` is 0.
- The next run, within 5 minutes, takes taper → boost and switches the heat pump off (`:1096`).

The docs say the last step is "held for one more step (15 minutes)" and that taper is "usually one or two steps". That only holds when the head reads below setpoint + offset at entry. Because the offset is the running average of (head reading − room reading), the head reads above it about as often as below.

The effect on the heat pump is small, because assist's command at setpoint was already reading − 2. What is lost is the check that the room holds for one more step before the heat pump is switched off.

**Suggested change:** a minimum of one step, `[taper_start − taper_end, 1] | max` in `taper_minutes_needed`, and the same in the simulator.

### 1.2 The taper gate and the anti-windup floor are in different frames, 0.5 °F apart

- The level stops falling at head reading − 2 (`level_at_bottom`, `:896`).
- The gate needs the level at setpoint + offset − 1.5 (`:931`).

With the head reading exactly setpoint + offset there is 0.5 °F between the two. The head's reading is in whole degrees and the offset is a fractional average, so that margin is often not there.

Consequences:

- **Head reads 0.5 °F or more above setpoint + offset:** the level freezes before it reaches the gate. Assist stays armed until the offset average catches up, and the taper that follows is the zero-length one from 1.1.
- **Room reads over:** the gate cannot be newly met. One degree over, the window bottom is about setpoint + offset − 1, so the faster fall while over (`level_over_minutes_per_degree`) stops 0.5 °F short of the gate. Taper always needs time at setpoint as well.
- **Setpoint lowered in assist** (a night setback, for example): the same, for the whole coast down. Assist holds with the heat pump in heat mode at reading − 2, its setpoint following the reading down. Revision 5.2 switched it off after 20 minutes.

This is probably part of the "assist stays armed" behaviour in the hand-off's risk 7. The hand-off says an error in the offset "only moves when taper starts"; it can also block taper outright.

**Suggested change:** judge "backed off" in the same frame as the anti-windup, for example the level within 0.5 °F of the bottom of the window, or keep the offset reference and let the level fall to the gate value regardless of the window. Either needs a simulator run; the design doc records that a gate on head reading + gap tripped on cold afternoons, so the first option is not free.

### 1.3 The 10-minute rate limit will be about 15 minutes for tick-driven changes

- The stamp is written after `climate.set_temperature` returns (`:248`), and after the 5 s delay when the heat pump is being turned on.
- The 5-minute tick ten minutes later therefore sees about 9.99 minutes and fails `m >= min_minutes_between_changes` (`:220`).
- The change waits for the next tick, or for the next room-reading trigger.

The simulator works in whole minutes and allows the change at exactly 10. The harness back-dates the stamps. Neither shows this.

The same applies to taper's 15-minute steps, which will land at 20 minutes, and to the taper → boost hand-off. Release already had this pattern at 30 minutes in 5.2.

It matters most for the over-side step: the 2 °F step down that stops the overshoot can wait 15 minutes after the previous change instead of 10.

**Suggested change:** compare against the limit less half a minute, or stamp before the write. Then the house matches the simulator.

### 1.4 Recovery's "at least reading + 2" never satisfies while recovery lasts

- Once the gap is under 2 °F, the target (`:1288`) is head reading + 2, and it follows the reading up.
- For the rest of the 15-minute minimum the head is asked for about setpoint + offset + 1 or more. Revision 5.2 asked for setpoint − 1 + offset throughout.
- If the setpoint is lowered during recovery, the head still heats toward reading + 2 until the 15 minutes are up. Assist then sends it to reading − 2.

The comment at `:1277` and the design doc say that if Home Assistant went down "it would stop about at setpoint on its own sensor". That is only true while the gap is 2 °F or more.

**Suggested change:** either correct the description, or drop the minimum lead once the room reads over (target the head's reading + the gap, whatever it is, when the gap is 0 or less).

## 2. Description mismatches

### 2.1 Freeze rest against the recovery threshold

The design doc says setpoint − 3 is "below the 2 °F recovery threshold" and, in the same paragraph, "about 2 °F under setpoint in tekmar terms".

With the simulator's −1.5 °F offset and its assumed 0.5 °F start band, the resting head starts heating at about 2 °F short on the tekmar: level with the recovery threshold, not below it. With a more negative real offset it would heat during boost and radiant only.

**To check before deploying:** the Living Room's actual learned offset (`input_number.hsc_living_room_hp_offset`). The Den is not affected (its freeze threshold is −20 °F).

### 2.2 Rounding of exact halves (hand-off 7.1)

The hand-off lists as a known difference: "Python rounds exact halves to even, Jinja up". Jinja's `round` filter calls Python's `round` and rounds halves to even as well. Checked in Jinja: 64.5 → 64, 63.5 → 64, 65.5 → 66. Home Assistant's own round filter does the same as far as I know; that was not checked in a running Home Assistant.

So the simulator and the YAML agree, and the note can be removed.

One consequence worth knowing: the level seed and the dropout re-anchor always land on an exact half (whole-degree reading + whole-degree gap − 0.5). At setpoint during a dropout the command is therefore the reading when the reading is even, and reading − 1 when it is odd. Once the level starts learning it moves off the half, so this shows only at the seed and during dropouts.

### 2.3 Rate-limit risk 9.9 is narrower than the code

The hand-off mentions only a setpoint raise made while the heat pump heats. Two more cases wait up to 10 minutes (15, by 1.3), because the heat pump is already in heat mode:

- the first recovery setpoint when recovery is entered from assist or taper;
- the first assist or recovery setpoint when leaving a freeze rest, if the rest setpoint changed recently.

### 2.4 Small items

- The `hsc_set_stage` field description (`:153`) does not list `taper`.
- The hand-off names the branch `claude/heat-pump-modulation-options-d6mzrl`; the work is on `claude/heat-stage-controller-review-5wknwl`.

## 3. What matched

- The line references in the hand-off, the count of 13 new tunables and 18 helpers, and the transition order in step 7.
- Level seeding on both entries to assist (from boost and from recovery), and the re-seed on an untrusted reading or a level more than 1 °F outside the window.
- The level kept through taper, and taper → assist on a short reading ahead of taper → boost.
- The future-stamp guard in the script, and the radiant-off branch covering taper.
- The floor-level raise and the +30 carry moved from assist → boost to taper → boost.
- The simulator's 6.1 paths, which follow the YAML line for line apart from the timing in 1.3.

## 4. Suggested order

1. Check the Living Room's learned offset against 2.1. It needs no code change and decides whether the freeze rest is a concern.
2. 1.3 (rate-limit comparison): a one-line change that brings the house in line with what was simulated.
3. 1.1 (minimum one taper step): a one-line change in the YAML and the simulator, then a re-run.
4. 1.2 (the gate's frame): a design decision, and needs simulation.
5. 1.4 and the description fixes in section 2.
