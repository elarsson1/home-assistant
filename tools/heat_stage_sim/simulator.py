"""Simulator for the heat stage controller (packages/heat_stage_controller.yaml).

Two parts:

* HeatStageController: a line-by-line port of steps 3 to 8 of the controller
  automation, revision 6.1, with the Living Room tunables. revision="5.2",
  "5.1", "5" and "4.1" run earlier logic, for comparison; revision="6" runs
  a candidate that was simulated but never deployed (the heat pump setpoint
  built on the learned offset plus a trim).

* RoomModel: a simplified two-node model of the Living Room (floor and room
  air) plus the tekmar 561, the boiler supply and the heat pump. It is tuned
  to the observations in docs/heat_stage_controller_design.md, not fitted to
  data, so treat its timings as approximate.

`simulate()` runs the two together minute by minute and returns one row per
minute. Temperatures are in degrees F, time in minutes.
"""
import math
import random

# Living Room tunables, as at the top of the controller automation (revision 6.1).
DEFAULT_TUNABLES = dict(
    freeze_protect_outdoor_temp=20,
    rest_droop=3,
    recovery_start_error=2,
    recovery_stop_error=1,
    min_minutes_recovery=15,
    min_minutes_heat_pump_off=15,
    boost_start_degree_minutes=30,
    assist_start_degree_minutes=60,
    assist_carry_degree_minutes=30,
    integral_decay_at_setpoint=0.25,
    staging_integrator_minimum=-30,
    assist_hold_minutes=20,
    assist_call_delta=1,
    level_settling_minutes=45,
    integral_minutes_per_degree=90,
    floor_behind_margin=1,
    learning_shortfall_weight=0.5,
    floor_stop_holding_error=2,
    floor_proportional_step=1,
    floor_max_lead=2,
    floor_max_lag=2,
    boost_release_minutes=180,
    release_step_minutes=30,
    assist_floor_lead=1,
    offset_learning_rate=0.05,
    offset_max_deviation=3,
    # Revision 6: the heat pump in assist and taper
    heat_pump_min_minutes_between_changes=10,
    heat_pump_command_deadband=0.5,     # revision 6.2: assist command hysteresis (0.5 = plain rounding, 6.1)
    assist_start_bias=-0.5,
    level_rise_minutes_per_degree=30,
    level_settle_minutes_per_degree=120,
    level_over_minutes_per_degree=30,
    heat_pump_proportional_step=0.5,
    heat_pump_over_step=2,       # revision 6.1: heat pump setpoint step down while the room reads over
    trim_min=-3,                 # revision 6 only (the trim)
    trim_max=2,
    taper_start_backoff=-1.5,
    taper_step_minutes=15,
    taper_end_trim=-2.5,         # revision 6 only
    # Revision 6.1: the heat pump level, in the head's own frame
    heat_pump_window_lead=2,            # heat pump command at most this far above the head's reading
    heat_pump_window_lag=2,             # ...and at most this far below it
    taper_end_below_reading=2,   # taper steps down to the head's reading minus this
    recovery_min_lead=2,         # recovery asks for at least the head's reading plus this (while short)
    taper_at_window_bottom="over",  # review 1.2: also taper once the level sits at the bottom of the window:
                                    # "over" while the room reads over, "always", or "off"
)

# Tunables that differed in earlier revisions
REVISION_TUNABLES = {
    "6.3": {},  # deadband back to 0.5: in the simulator the same as 6.1 (the outdoor-missing guard is not modeled)
    "6.2": {"heat_pump_command_deadband": 0.75},  # deployed 2026-12-11
    "6.1": {},
    "6": {"assist_start_bias": 0},          # simulated candidate, never deployed
    "5.2": {},
    "5.1": {"floor_max_lead": 1},
    "5": {"floor_max_lead": 1},
    "4.1": {"rest_droop": 2, "freeze_protect_outdoor_temp": 30, "floor_max_lead": 1},
}
LADDER_REVISIONS = ("5", "5.1", "5.2")     # recovery hands off to assist, and so on
RELEASE_REVISIONS = ("5.1", "5.2", "6", "6.1", "6.2", "6.3")  # boost ends through the release stage
LADDER_REVISIONS = LADDER_REVISIONS + ("6", "6.1", "6.2", "6.3")
TRIM_REVISIONS = ("6", "6.1", "6.2", "6.3")             # heat pump PI loop in assist, rate limit, taper
LEVEL_REVISIONS = ("6.1", "6.2", "6.3")                 # the loop's I term is a level in the head's own frame

FLOOR_SENSOR_CAP = 85  # tekmar floor sensor cap, max_temp of the _floor entity

# Mitsubishi's Fahrenheit <-> Celsius tables, as in hass-kumo 1.0.1
# (custom_components/kumo/temperature.py). The unit works in 0.5 C steps;
# HA shows and sends whole F through these tables, which are uneven at 64-66
# and 69-72 F. Used by RoomModel when MITSUBISHI_TABLE is on.
KUMO_F_TO_C = {61: 16.0, 62: 16.5, 63: 17.0, 64: 17.5, 65: 18.0, 66: 18.5, 67: 19.5, 68: 20.0,
               69: 21.0, 70: 21.5, 71: 22.0, 72: 22.5, 73: 23.0, 74: 23.5, 75: 24.0, 76: 24.5,
               77: 25.0, 78: 25.5, 79: 26.0, 80: 26.5}
KUMO_C_TO_F = {16.0: 61, 16.5: 62, 17.0: 63, 17.5: 64, 18.0: 65, 18.5: 66, 19.0: 67, 19.5: 67,
               20.0: 68, 20.5: 69, 21.0: 69, 21.5: 70, 22.0: 71, 22.5: 72, 23.0: 73, 23.5: 74,
               24.0: 75, 24.5: 76, 25.0: 77, 25.5: 78, 26.0: 79, 26.5: 80}


def kumo_f_to_c(fahrenheit):
    """hass-kumo f_to_c: table, else standard conversion to the nearest 0.5 C."""
    if int(fahrenheit) in KUMO_F_TO_C:
        return KUMO_F_TO_C[int(fahrenheit)]
    return math.floor((fahrenheit - 32) * 5 / 9 * 2 + 0.5) / 2


def kumo_c_to_f(celsius):
    """hass-kumo c_to_f: table, else standard conversion rounded."""
    if celsius in KUMO_C_TO_F:
        return KUMO_C_TO_F[celsius]
    return round(celsius * 9 / 5 + 32)


def round_like_jinja(value):
    """`value | round(0) | int` in the Home Assistant templates."""
    return int(round(value))


class HeatStageController:
    """State and logic of one zone of the heat stage controller."""

    def __init__(self, mode="full", tunables=None, revision="6.3"):
        # mode "full": the controller as written
        # mode "nudge_only": no stored level; the floor minimum is built on
        #     the floor reading (floor reading + nudge, same window)
        # mode "off": controller disabled (tekmar alone, heat pump off)
        if mode not in ("full", "nudge_only", "off"):
            raise ValueError(f"unknown mode {mode!r}")
        if revision not in REVISION_TUNABLES:
            raise ValueError(f"unknown revision {revision!r}")
        self.mode = mode
        self.revision = revision
        self.tunables = {**DEFAULT_TUNABLES, **REVISION_TUNABLES[revision], **(tunables or {})}

        # Helpers (input_* entities in the package)
        self.stage = "radiant_only"
        self.stage_since_minute = -10_000
        self.last_short_minute = None
        self.staging_integrator = 0.0
        self.learned_floor_level = 0.0  # 0 means never set
        self.heat_pump_offset = -1.5
        self.heat_pump_trim = 0.0              # revision 6, input_number.hsc_<zone>_hp_trim
        self.heat_pump_level = 0.0             # revision 6.1, input_number.hsc_<zone>_hp_level
        self.heat_pump_last_change_minute = -10_000  # revision 6, input_datetime.hsc_<zone>_hp_last_change

        self.last_run_minute = None
        self.stage_changes = []  # (minute, from_stage, to_stage)

    # script.hsc_set_stage
    def set_stage(self, minute, new_stage, integrator_value=0.0):
        self.stage_changes.append((minute, self.stage, new_stage))
        self.stage = new_stage
        self.stage_since_minute = minute
        self.staging_integrator = float(integrator_value)

    # script.hsc_set_heat_pump
    def set_heat_pump(self, minute, devices, mode, setpoint=None):
        if self.revision not in TRIM_REVISIONS:
            devices.set_heat_pump(minute, mode, setpoint)
            return
        # Revision 6: a setpoint change while the heat pump is already in heat
        # mode waits until heat_pump_min_minutes_between_changes have passed
        # since the last one. Turning it on (with its setpoint) is not delayed;
        # how soon it may start again is decided by min_minutes_heat_pump_off.
        turning_on = mode == "heat" and devices.heat_pump_mode != "heat"
        if devices.heat_pump_mode != mode:
            devices.set_heat_pump(minute, mode, devices.heat_pump_setpoint)
        if mode == "heat" and setpoint != devices.heat_pump_setpoint and (
                turning_on or minute - self.heat_pump_last_change_minute
                >= self.tunables["heat_pump_min_minutes_between_changes"]):
            devices.set_heat_pump(minute, mode, setpoint)
            self.heat_pump_last_change_minute = minute

    def run(self, minute, devices, trigger="tick", value_before_change=None):
        """One run of the automation for this zone.

        trigger: "tick" (5-minute pattern or start-up), "room" (the tekmar
        reading changed) or "setpoint" (the tekmar setpoint changed).
        value_before_change: the reading or setpoint from before the change,
        for "room" and "setpoint" triggers.
        """
        tun = self.tunables
        if self.mode == "off":
            self.last_run_minute = minute
            return

        # Minutes since the automation last ran, capped at 10
        if self.last_run_minute is None:
            minutes_since_last_run = 5
        else:
            minutes_since_last_run = round(min(minute - self.last_run_minute, 10), 2)
        self.last_run_minute = minute

        # ---- 1. Readings ----
        setpoint = devices.setpoint
        room_temp = devices.room_reading
        heat_pump_reading = devices.heat_pump_reading
        floor_temp = devices.floor_reading
        floor_cap = FLOOR_SENSOR_CAP
        floor_minimum_now = devices.floor_minimum
        outdoor_24h = devices.outdoor_24h_average
        integrator = self.staging_integrator
        offset = self.heat_pump_offset
        stage = self.stage

        # ---- 3. Derived values ----
        error = setpoint - room_temp  # positive = room below setpoint
        minutes_in_stage = minute - self.stage_since_minute
        minutes_since_last_short = (minute - self.last_short_minute
                                    if self.last_short_minute is not None else 9999)
        heat_pump_can_start = (devices.heat_pump_mode == "heat"
                               or minute - devices.heat_pump_mode_changed_minute
                               >= tun["min_minutes_heat_pump_off"])
        heat_pump_reading_trusted = (abs(heat_pump_reading - (room_temp + offset))
                                     <= tun["offset_max_deviation"])

        # The error that applied over the minutes since the last run
        interval_room_temp = value_before_change if trigger == "room" else room_temp
        interval_setpoint = value_before_change if trigger == "setpoint" else setpoint
        interval_error = interval_setpoint - interval_room_temp
        error_increment = (interval_error * minutes_since_last_run
                           if (interval_error >= 1 or interval_error <= -1) else 0.0)

        if self.mode == "nudge_only":
            floor_level = floor_temp
        else:
            floor_level = self.learned_floor_level if self.learned_floor_level > 0 else floor_temp
        floor_upper_limit = min(floor_temp + tun["floor_max_lead"], floor_cap)
        floor_lower_limit = floor_temp - tun["floor_max_lag"]

        radiant_behind = (floor_temp <= floor_level - tun["floor_behind_margin"]
                          or floor_temp >= floor_cap - 1)
        floor_level_may_learn = (stage == "boost"
                                 and minutes_in_stage >= tun["level_settling_minutes"]
                                 and 1 <= abs(interval_error) < 2)
        floor_level_learning_upward = (floor_level_may_learn
                                       and interval_error >= 1
                                       and floor_temp > floor_level - tun["floor_behind_margin"])

        # ---- 4. Heat pump offset (slow running average) ----
        # Revision 6: frozen in assist and taper, where the heat pump setpoint
        # is built on it, so the trim is the only thing that moves the command.
        offset_frozen = self.revision == "6" and stage in ("assist", "taper")
        if heat_pump_reading_trusted and not offset_frozen:
            weight = min(tun["offset_learning_rate"] * minutes_since_last_run / 5, 1)
            blended = offset + weight * ((heat_pump_reading - room_temp) - offset)
            self.heat_pump_offset = round(max(-3, min(3, blended)), 2)

        # ---- 5. Last short ----
        if error >= 1:
            self.last_short_minute = minute

        # ---- 6. Learned floor level ----
        if self.mode == "full":
            if floor_level_learning_upward:
                level_start = max(floor_level, floor_temp)
                self.learned_floor_level = round(
                    min(level_start + error_increment / tun["integral_minutes_per_degree"], floor_cap), 2)
            elif floor_level_may_learn and interval_error <= -1:
                self.learned_floor_level = round(
                    max(floor_level + error_increment / tun["integral_minutes_per_degree"], setpoint), 2)

        # ---- 6. Staging integrator ----
        if floor_level_learning_upward and not radiant_behind:
            staging_increment = error_increment * tun["learning_shortfall_weight"]
        else:
            staging_increment = error_increment
        if error_increment != 0:
            self.staging_integrator = round(max(min(integrator + staging_increment,
                                                    tun["assist_start_degree_minutes"]),
                                                tun["staging_integrator_minimum"]), 1)
        else:
            leak = tun["integral_decay_at_setpoint"] * minutes_since_last_run
            if integrator > 0:
                self.staging_integrator = round(max(integrator - leak, 0), 1)
            elif integrator < 0:
                self.staging_integrator = round(min(integrator + leak, 0), 1)
        integrator = self.staging_integrator

        # ---- 6. Heat pump trim (revision 6) ----
        # The I term of the heat pump loop, in F added to setpoint + offset.
        # It moves only in assist: it rises while the room reads short,
        # falls slowly while it reads at setpoint (so the heat pump backs off
        # once the floor has caught up) and faster while it reads over.
        # Anything 1 F or more short counts as 1 F, so a large gap
        # (recovery's job) cannot wind it up. In taper it holds, so a failed
        # taper resumes assist where it was.
        if self.revision in TRIM_REVISIONS and stage == "assist":
            if interval_error >= 1:
                trim_rate = 1 / tun["level_rise_minutes_per_degree"]
            elif interval_error <= -1:
                trim_rate = -1 / tun["level_over_minutes_per_degree"]
            else:
                trim_rate = -1 / tun["level_settle_minutes_per_degree"]
            if self.revision in LEVEL_REVISIONS:
                # Revision 6.1: the level is the head setpoint itself, in the
                # head's own frame.
                #  - Reading untrusted (the head is on its internal sensor, a
                #    different frame): no learning; the level tracks the head's
                #    reading plus the tekmar gap, proportional only.
                #  - Level far outside the window (the frame moved, e.g. the
                #    MHK2 came back): re-anchor it the same way.
                #  - Otherwise learn, but not past the edge of the window in the
                #    direction it is moving (anti-windup).
                change = trim_rate * minutes_since_last_run
                anchor = heat_pump_reading + error
                far_outside = (self.heat_pump_level > heat_pump_reading + tun["heat_pump_window_lead"] + 1
                               or self.heat_pump_level < heat_pump_reading - tun["heat_pump_window_lag"] - 1)
                at_top = self.heat_pump_level >= heat_pump_reading + tun["heat_pump_window_lead"]
                at_bottom = self.heat_pump_level <= heat_pump_reading - tun["heat_pump_window_lag"]
                if not heat_pump_reading_trusted or far_outside:
                    self.heat_pump_level = float(anchor + tun["assist_start_bias"])
                elif not (change > 0 and at_top) and not (change < 0 and at_bottom):
                    self.heat_pump_level = round(self.heat_pump_level + change, 2)
            else:
                self.heat_pump_trim = round(max(tun["trim_min"], min(tun["trim_max"],
                    self.heat_pump_trim + trim_rate * minutes_since_last_run)), 2)
        # Revision 6, taper stage: like release, but for the heat pump. Its
        # setpoint steps down 1 F per taper_step_minutes from where the trim
        # put it to setpoint + offset + taper_end_trim, the first step on
        # entry, and the last one is held for one more step.
        if self.revision in LEVEL_REVISIONS:
            # Revision 6.1: from the level, inside the window, down to the head's
            # reading - taper_end_below_reading (satisfied on its own sensor)
            taper_start = round_like_jinja(min(max(self.heat_pump_level, heat_pump_reading - tun["heat_pump_window_lag"]),
                                               heat_pump_reading + tun["heat_pump_window_lead"]))
            taper_end = round_like_jinja(heat_pump_reading - tun["taper_end_below_reading"])
            # Backed off: the level is well under where the head would hold
            # the room at setpoint, setpoint + offset. The offset keeps
            # learning in every stage in 6.1 and only decides when to taper;
            # it never sets a command.
            # Or (review 1.2) the level has come down to the bottom of the
            # window, where the anti-windup stops it: the head is asked for
            # 2 F under its own reading and the room still holds. Without
            # this, a head reading 0.5 F or more above setpoint + offset (or
            # a room reading over, or a lowered setpoint) keeps the level
            # above the offset gate and assist armed.
            level_at_bottom = self.heat_pump_level <= heat_pump_reading - tun["heat_pump_window_lag"]
            heat_pump_backed_off = heat_pump_reading_trusted and (
                self.heat_pump_level - (setpoint + offset) <= tun["taper_start_backoff"]
                or (level_at_bottom and (tun["taper_at_window_bottom"] == "always"
                                         or (tun["taper_at_window_bottom"] == "over" and error <= -1))))
        else:
            taper_start = round_like_jinja(setpoint + offset + self.heat_pump_trim)
            taper_end = round_like_jinja(setpoint + offset + tun["taper_end_trim"])
            heat_pump_backed_off = self.heat_pump_trim <= tun["taper_start_backoff"]
        # At least one step (review 1.1): when the level is already at the
        # bottom of the window, taper still holds the last setpoint for one
        # step and checks that the room holds before the heat pump goes off.
        taper_min_steps = 1 if self.revision in LEVEL_REVISIONS else 0
        taper_minutes_needed = tun["taper_step_minutes"] * max(taper_start - taper_end, taper_min_steps)
        # Revision 6.1: where assist starts the level: the head's reading plus
        # the gap the tekmar sees, i.e. the head setpoint that would close it
        assist_level_start = heat_pump_reading + error + tun["assist_start_bias"]

        # Revision 5.1, release stage: where the floor minimum steps down from
        # (the level, but no higher than the top of the window), and how long
        # the steps to the bottom of the window take, the last one included
        release_start = round_like_jinja(min(floor_level, floor_upper_limit))
        release_minutes_needed = tun["release_step_minutes"] * (release_start - floor_lower_limit)

        # ---- 7. Stage transitions (first match wins) ----
        recovery_done = (stage == "recovery" and error <= tun["recovery_stop_error"]
                         and minutes_in_stage >= tun["min_minutes_recovery"])
        if self.revision in RELEASE_REVISIONS:
            shortcut_stages = ("radiant_only", "boost", "assist", "release", "taper")
        elif self.revision == "5":
            shortcut_stages = ("radiant_only", "boost", "assist")
        else:
            shortcut_stages = ("radiant_only", "boost")
        if (stage in shortcut_stages and error >= tun["recovery_start_error"]
                and heat_pump_can_start):
            # The shortcut to the top of the ladder. Revision 5 takes it from
            # assist too, so a setpoint step made while assist is running gets
            # recovery's full output instead of assist's small call.
            self.set_stage(minute, "recovery")
        elif stage == "taper" and error >= 1:
            # Revision 6: the room read short while the heat pump was being
            # stepped down. Back to assist, keeping the trim where it is.
            self.set_stage(minute, "assist")
        elif stage == "release" and error >= 1:
            # Revision 5.1: the room read short with the floor support stepped
            # down, so the tekmar cannot hold it alone. Back to boost; the
            # level is unchanged and the integrator starts at 0.
            self.set_stage(minute, "boost")
        elif stage == "radiant_only" and integrator >= tun["boost_start_degree_minutes"]:
            if self.mode == "full":
                self.learned_floor_level = float(floor_temp)
            self.set_stage(minute, "boost")
        elif recovery_done and self.revision in LADDER_REVISIONS:
            # Revision 5: recovery always hands off to assist. With no floor
            # minimum in use (recovery came from radiant only) the stored
            # level is stale, so start it from the floor reading.
            if floor_minimum_now <= 0 and self.mode == "full":
                self.learned_floor_level = float(floor_temp)
            # Revision 6: assist starts the trim afresh
            self.heat_pump_trim = float(tun["assist_start_bias"])
            if self.revision in LEVEL_REVISIONS:
                self.heat_pump_level = float(assist_level_start)
            self.set_stage(minute, "assist")
        elif recovery_done and floor_minimum_now > 0:
            # Revision 4.1
            self.set_stage(minute, "boost")
        elif recovery_done:
            # Revision 4.1
            self.set_stage(minute, "radiant_only")
        elif (stage == "boost" and error >= 1
              and integrator >= tun["assist_start_degree_minutes"] and heat_pump_can_start):
            self.heat_pump_trim = float(tun["assist_start_bias"])
            if self.revision in LEVEL_REVISIONS:
                self.heat_pump_level = float(assist_level_start)
            self.set_stage(minute, "assist")
        elif (stage == "assist" and error < 1 and self.revision in TRIM_REVISIONS
              and minutes_since_last_short >= tun["assist_hold_minutes"]
              and heat_pump_backed_off):
            # Revision 6: the room has held and the trim has backed the heat
            # pump off by itself; step it down in taper instead of switching
            # it off. In real cold the trim stays above taper_start_backoff, so
            # assist holds and the heat pump keeps modulating.
            self.set_stage(minute, "taper")
        elif stage == "taper" and minutes_in_stage >= taper_minutes_needed:
            # Revision 6: the heat pump has been stepped down to its last
            # setpoint and the room held for one more step. Hand back to
            # boost, as assist did up to 5.2.
            if self.mode == "full":
                self.learned_floor_level = float(max(self.learned_floor_level, floor_temp))
            self.set_stage(minute, "boost", tun["assist_carry_degree_minutes"])
        elif (stage == "assist" and error < 1 and self.revision not in TRIM_REVISIONS
              and minutes_since_last_short >= tun["assist_hold_minutes"]):
            if self.revision in LADDER_REVISIONS and self.mode == "full":
                # The floor rose while the heat pump ran: start boost with the
                # level at least at the floor reading.
                self.learned_floor_level = float(max(self.learned_floor_level, floor_temp))
            self.set_stage(minute, "boost", tun["assist_carry_degree_minutes"])
        elif (stage == "boost" and error < 1 and self.revision in RELEASE_REVISIONS
              and minutes_since_last_short >= tun["boost_release_minutes"]
              and (error <= -1 or round_like_jinja(floor_level) < floor_temp)):
            # Revision 5.1: boost is not holding the floor up (the room reads
            # over, or the floor is above the learned level), so release at once.
            self.set_stage(minute, "radiant_only")
        elif (stage == "boost" and error < 1 and self.revision in RELEASE_REVISIONS
              and minutes_since_last_short >= tun["boost_release_minutes"]):
            # Revision 5.1: quiet for 3 hours; find out whether the tekmar can
            # hold the room alone.
            self.set_stage(minute, "release")
        elif (stage == "release"
              and (error <= -1 or minutes_in_stage >= release_minutes_needed)):
            # Revision 5.1: the steps reached the bottom of the window and the
            # room held for the last one (or it reads over).
            self.set_stage(minute, "radiant_only")
        elif (stage == "boost" and error < 1 and self.revision not in RELEASE_REVISIONS
              and minutes_since_last_short >= tun["boost_release_minutes"]
              and floor_minimum_now < floor_temp):
            self.set_stage(minute, "radiant_only")

        # ---- 8. Outputs for the stage we are in now ----
        stage = self.stage
        offset = self.heat_pump_offset
        if self.mode == "nudge_only":
            floor_level = floor_temp
        else:
            floor_level = self.learned_floor_level if self.learned_floor_level > 0 else floor_temp
        # Revision 6: the trim (6.1: the level) may have just been set by a stage change
        if self.revision in LEVEL_REVISIONS:
            taper_start = round_like_jinja(min(max(self.heat_pump_level, heat_pump_reading - tun["heat_pump_window_lag"]),
                                               heat_pump_reading + tun["heat_pump_window_lead"]))
            taper_end = round_like_jinja(heat_pump_reading - tun["taper_end_below_reading"])
        else:
            taper_start = round_like_jinja(setpoint + offset + self.heat_pump_trim)
            taper_end = round_like_jinja(setpoint + offset + tun["taper_end_trim"])

        # 8a. Floor minimum
        if stage in ("assist", "taper") and self.revision in LADDER_REVISIONS and error > -1:
            # Revision 5: the radiant is behind while the heat pump assists,
            # so push it: top of the window unless the room reads over.
            # (Revisions 5 and 5.1 held the top of the window, floor + 1 with
            # floor_max_lead 1. Revision 5.2 widens the window to floor + 2 and
            # pins assist at floor + assist_floor_lead.)
            devices.floor_minimum = round_like_jinja(min(floor_temp + tun["assist_floor_lead"], floor_cap))
        elif stage == "radiant_only":
            devices.floor_minimum = 0
        elif stage == "release":
            # Revision 5.1: step down 1 F per release_step_minutes from where
            # boost held the minimum, to the bottom of the window. The first
            # step is taken on entry.
            minutes_in_release = minute - self.stage_since_minute
            steps_taken = int(minutes_in_release / tun["release_step_minutes"]) + 1
            devices.floor_minimum = round_like_jinja(max(release_start - steps_taken, floor_lower_limit))
        elif stage == "recovery":
            pass  # left exactly as it is
        elif error <= -tun["floor_stop_holding_error"]:
            devices.floor_minimum = round_like_jinja(floor_lower_limit)
        else:
            if error >= 1:
                nudge = tun["floor_proportional_step"]
            elif error <= -1:
                nudge = -tun["floor_proportional_step"]
            else:
                nudge = 0
            upper_limit_now = floor_temp - 1 if error <= -1 else floor_upper_limit
            wanted = min(max(floor_level + nudge, floor_lower_limit), upper_limit_now)
            devices.floor_minimum = round_like_jinja(wanted)

        # 8b. Heat pump
        if stage == "recovery" and self.revision in LEVEL_REVISIONS:
            # Revision 6.1: in the head's own frame: its reading plus the gap
            # the tekmar sees, at least reading + recovery_min_lead while the
            # room reads short; once it reads at or over setpoint, just the
            # gap, so the head is satisfied on its own sensor (review 1.4)
            lead = max(error, tun["recovery_min_lead"]) if error >= 1 else error
            self.set_heat_pump(minute, devices, "heat", round_like_jinja(heat_pump_reading + lead))
        elif stage == "recovery":
            self.set_heat_pump(minute, devices, "heat",
                               round_like_jinja(setpoint - tun["recovery_stop_error"] + offset))
        elif stage == "assist" and self.revision in LEVEL_REVISIONS:
            # Revision 6.1: level (I) + an asymmetric nudge (P): +0.5 F while
            # the room reads short, -2 F while it reads over, inside a window
            # around the head's own reading. The large over-side step stops
            # the overshoot after a sag without the level having to learn a
            # transient.
            nudge = (tun["heat_pump_proportional_step"] if error >= 1
                     else -tun["heat_pump_over_step"] if error <= -1 else 0)
            wanted = min(max(self.heat_pump_level + nudge, heat_pump_reading - tun["heat_pump_window_lag"]),
                         heat_pump_reading + tun["heat_pump_window_lead"])
            command = round_like_jinja(wanted)
            # Revision 6.2: keep the current command until the wanted value
            # is at least the deadband away from it (0.5: plain rounding, 6.1)
            current = devices.heat_pump_setpoint
            if (devices.heat_pump_mode == "heat" and tun["heat_pump_command_deadband"] > 0.5
                    and abs(wanted - current) < tun["heat_pump_command_deadband"]):
                command = current
            self.set_heat_pump(minute, devices, "heat", command)
        elif stage == "assist" and self.revision in TRIM_REVISIONS:
            # Revision 6: setpoint + learned offset + trim (I), + or - a
            # nudge while the room reads short or over (P). The script makes
            # every change wait out the minimum time since the last one.
            nudge = (tun["heat_pump_proportional_step"] if error >= 1
                     else -tun["heat_pump_proportional_step"] if error <= -1 else 0)
            self.set_heat_pump(minute, devices, "heat",
                               round_like_jinja(setpoint + offset + self.heat_pump_trim + nudge))
        elif stage == "taper":
            # Revision 6: step down from where the trim put it
            steps_taken = int((minute - self.stage_since_minute) / tun["taper_step_minutes"]) + 1
            self.set_heat_pump(minute, devices, "heat", max(taper_start - steps_taken, taper_end))
        elif stage == "assist" and error >= 1:
            devices.set_heat_pump(minute, "heat", round_like_jinja(
                heat_pump_reading + tun["assist_call_delta"] if heat_pump_reading_trusted
                else setpoint + offset))
        elif stage == "assist":
            devices.set_heat_pump(minute, "heat", round_like_jinja(
                heat_pump_reading - tun["assist_call_delta"] if heat_pump_reading_trusted
                else setpoint + offset - 2))
        else:
            freeze_threshold = (tun["freeze_protect_outdoor_temp"]
                                + (2 if devices.heat_pump_mode == "heat" else 0))
            if outdoor_24h < freeze_threshold:
                # Revision 6.1: no offset, so a constant room setpoint gives the
                # resting heat pump a constant setpoint
                rest_offset = 0 if self.revision in LEVEL_REVISIONS else offset
                self.set_heat_pump(minute, devices, "heat",
                                   round_like_jinja(setpoint - tun["rest_droop"] + rest_offset))
            else:
                self.set_heat_pump(minute, devices, "off")


class RoomModel:
    """Two-node Living Room model, the tekmar 561, the boiler and the heat pump.

    Units: heat in multiples of the room's loss per degree F of room-to-outdoor
    difference, so the loss coefficient is 1.

        floor: FLOOR_CAPACITY dTf/dt = Q_floor - FLOOR_TO_ROOM (Tf - Tr)
        room:  ROOM_CAPACITY  dTr/dt = FLOOR_TO_ROOM (Tf - Tr) - (Tr - To)
                                       - MASS_COUPLING (Tr - Tm) + Q_hp + Q_gains
                                       - FAST_MASS_COUPLING (Tr - Tm2)
        mass:  MASS_CAPACITY  dTm/dt = MASS_COUPLING (Tr - Tm)
                                       + HOUSE_HEATING max(0, setpoint - Tm)
                                       - HOUSE_LOSS (Tm - To)
        fast mass: FAST_MASS_CAPACITY dTm2/dt = FAST_MASS_COUPLING (Tr - Tm2)

    The floor is heated by water that rises much less than the boiler supply
    (FLOOR_WATER_*), and Q_gains includes OCCUPIED_GAINS while the house is in
    use. Both, and most constants, were refitted on 2026-12-18 to three whole
    weeks of field data (docs/heat_stage_sim_calibration_2026-12-18.md).

    The mass node is the structure and the rest of the house, the fast mass the
    furnishings and surfaces. Earlier models can be passed as heat_pump_model
    to simulate(): CALIBRATION_2026_12_11, CALIBRATION_2026_12_05 (one mass) and
    UNCALIBRATED_MODEL (none); docs/heat_stage_sim_calibration_*.md has each.
    """
    ROOM_LOSS = 1.0
    # Fitted 2026-12-18 to 19 days of field data as one run (calibrate_weeks.py --joined)
    FLOOR_TO_ROOM = 1.02           # (was 1 / 0.6)
    FLOOR_CAPACITY = 11.8          # floor time constant about 12 h, as before (was 20)
    ROOM_CAPACITY = 6.0            # the air; not identifiable from slow data, kept
    SUPPLY_TO_FLOOR = 2.91         # heat transfer from the floor water when calling
    # Water reaching the floor: min(supply, AT_110 + SLOPE x (supply - 110)).
    # It rises far less than the boiler supply (a mixing valve or the loop's
    # flow; not measured). 140 and 0 send the supply straight to the floor.
    FLOOR_WATER_AT_110 = 81.5
    FLOOR_WATER_SLOPE = 0.328
    OCCUPIED_GAINS = 18.0          # steady heat with the house in use: people, appliances, warmer rooms
    OCCUPIED_SETPOINT = 66         # ...applied from this setpoint up (away is 60-65)
    MASS_COUPLING = 3.3            # room air <-> building mass, in room-loss units
    MASS_CAPACITY = 873.0          # building mass; time constant about 265 h (11 days), so where it
                                   # starts matters: see initial_mass in simulate()
    # Where the mass starts against the first setpoint, from the 19-day run: it
    # never settled, staying below 70 F when occupied and above 65 F when away
    OCCUPIED_MASS_OFFSET = -2.0
    AWAY_MASS_OFFSET = 2.0
    HOUSE_HEATING = 0.0            # heats the mass toward the setpoint, units per F short (2026-12-11: 10)
    HOUSE_LOSS = 0.0               # the rest of the house's own loss to outdoor, in room-loss units per F
    FAST_MASS_COUPLING = 40.5      # room air <-> fast mass (furnishings, surfaces)
    FAST_MASS_CAPACITY = 29.4      # time constant 29.4 / 40.5 = about 0.7 h
    HEAT_PUMP_FULL_OUTPUT = 68.6   # fitted with the fast mass, which absorbs much of it
    FLOOR_CALL_LIMIT = 86          # radiant stops calling at this floor temperature. The field calls
                                   # 70-80% at a reading of 85 (the cap only limits the floor minimum)
    HEAT_PUMP_SENSOR_OFFSET = -1.5 # the MHK2 reads this much below the tekmar
    TEKMAR_CYCLE_MINUTES = 14
    # tekmar air loop: proportional, 100% at 1.5 F below setpoint and 0% at
    # 1.5 F above, around a base duty. The field data (2026-12-11) show hourly
    # duty following the load (setpoint - outdoor), not the room error, so the
    # base duty integrates the error (per F per hour) and settles where the
    # load needs it. 0 gives the earlier fixed 50% base.
    AIR_LOOP_INTEGRAL = 0.2        # base duty per F of error per hour (fitted to both weeks' replays)
    # The head's own thermostat. Not observable (the Kumo entity's heating /
    # idle status is derived from the setpoint, not reported by the unit), so
    # these are guesses; run_sweeps varies them.
    HEAT_PUMP_START_ERROR = 0.5    # starts this far below its setpoint
    HEAT_PUMP_STOP_ERROR = -1.0    # stops this far above it
    HEAT_PUMP_INTEGRAL = 0.02      # how fast the inverter adjusts its output
    # Optional realism (all off by default, so earlier results are unchanged):
    MITSUBISHI_TABLE = False       # readings and setpoints through hass-kumo's F/C tables, 0.5 C steps
    HEATING_SENSOR_SHIFT = 0.0     # F added to the MHK2's offset at full heat pump output (negative:
                                   # it reads relatively colder while the head heats), lagged
    SENSOR_SHIFT_MINUTES = 20      # time constant of that shift
    DROPOUTS = ()                  # (start, end) minutes when the MHK2 link is down and the head
                                   # controls on, and reports, its internal sensor
    DROPOUT_BIAS = 5.0             # internal sensor reads this much above the room

    # tekmar floor loop duty against (floor minimum - floor temperature),
    # from the observations in the design doc, section 7
    # (2026-12-18: measured over three weeks, 30-minute windows)
    FLOOR_LOOP_DUTY_POINTS = [(-3, 0.0), (-2, 0.15), (-1, 0.50), (0, 0.65), (1, 0.84), (2, 1.0)]

    def __init__(self, room_temp, floor_temp, seed=1):
        self.room_temp = room_temp
        self.floor_temp = floor_temp
        self.mass_temp = room_temp
        self.fast_mass_temp = room_temp
        self.floor_heat = 0.0          # lagged heat into the floor
        self.heat_pump_heat = 0.0      # lagged heat pump output
        self.navien_boost = 0.0        # supply temperature added by Navien boost
        self.continuous_call_minutes = 0
        self.calling = False
        self.heat_pump_running = False
        self.heat_pump_modulation = 0.6
        self.random = random.Random(seed)
        self.room_sensor_noise = 0.0
        self.heat_pump_sensor_noise = 0.0
        self.duty = 0.0
        self.air_loop_base = 0.5       # tekmar air loop base duty (integral)
        self.heat_pump_setpoint_changes = 0  # writes while in heat mode, and turn-ons
        self.sensor_shift = 0.0
        self.current_minute = -10_000
        self.heat_pump_compressor_starts = 0  # modeled only

        # What the controller reads and writes
        self.setpoint = 68
        self.floor_minimum = 0
        self.heat_pump_mode = "off"
        self.heat_pump_mode_changed_minute = -10_000
        self.heat_pump_setpoint = 66
        self.outdoor = 40
        self.outdoor_24h_average = 40

    # script.hsc_set_heat_pump
    def set_heat_pump(self, minute, mode, setpoint=None):
        if mode != self.heat_pump_mode:
            self.heat_pump_mode = mode
            self.heat_pump_mode_changed_minute = minute
        if mode == "heat":
            if setpoint != self.heat_pump_setpoint:
                self.heat_pump_setpoint_changes += 1
            self.heat_pump_setpoint = setpoint

    @property
    def room_reading(self):
        """tekmar air reading, whole degrees."""
        return round_like_jinja(self.room_temp + self.room_sensor_noise)

    @property
    def floor_reading(self):
        return round_like_jinja(self.floor_temp)

    @property
    def in_dropout(self):
        return any(start <= self.current_minute < end for start, end in self.DROPOUTS)

    @property
    def heat_pump_sensor(self):
        """What the head controls on, in F: the MHK2, or its internal sensor during a dropout."""
        if self.in_dropout:
            return self.room_temp + self.DROPOUT_BIAS + self.heat_pump_sensor_noise
        return self.room_temp + self.HEAT_PUMP_SENSOR_OFFSET + self.heat_pump_sensor_noise + self.sensor_shift

    @property
    def heat_pump_reading(self):
        """The head's reading as HA shows it, whole degrees F."""
        if self.MITSUBISHI_TABLE:
            celsius = math.floor((self.heat_pump_sensor - 32) * 5 / 9 * 2 + 0.5) / 2
            return kumo_c_to_f(celsius)
        return round_like_jinja(self.heat_pump_sensor)

    @property
    def heat_pump_target_f(self):
        """The head's real target in F for the setpoint HA sent."""
        if self.MITSUBISHI_TABLE:
            return kumo_f_to_c(self.heat_pump_setpoint) * 9 / 5 + 32
        return self.heat_pump_setpoint

    def supply_temperature(self, outdoor):
        """Navien outdoor reset plus boost, limited by the mixing valve."""
        return min(140, 100 + (70 - outdoor) + self.navien_boost)

    def floor_water_temperature(self, outdoor):
        supply = self.supply_temperature(outdoor)
        return min(supply, self.FLOOR_WATER_AT_110 + self.FLOOR_WATER_SLOPE * (supply - 110))

    def floor_loop_duty(self):
        if self.floor_minimum <= 0:
            return 0.0
        difference = self.floor_minimum - self.floor_temp
        points = self.FLOOR_LOOP_DUTY_POINTS
        if difference <= points[0][0]:
            return points[0][1]
        if difference >= points[-1][0]:
            return points[-1][1]
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if x0 <= difference <= x1:
                return y0 + (y1 - y0) * (difference - x0) / (x1 - x0)
        return 0.0

    def step(self, minute, outdoor, gains):
        """Advance one minute."""
        self.current_minute = minute
        # Slowly wandering sensor noise, a tenth of a degree or so
        self.room_sensor_noise = 0.9 * self.room_sensor_noise + self.random.gauss(0, 0.04)
        self.heat_pump_sensor_noise = 0.9 * self.heat_pump_sensor_noise + self.random.gauss(0, 0.04)

        # tekmar 561: air loop (proportional, 1.5 F either side of a base
        # duty that integrates the error; see AIR_LOOP_INTEGRAL) on the
        # unrounded temperature, and the floor loop; it calls when either asks
        air_error = self.setpoint - (self.room_temp + self.room_sensor_noise)
        air_loop_duty = max(0.0, min(1.0, self.air_loop_base + air_error / 3))
        if self.AIR_LOOP_INTEGRAL and self.floor_temp < self.FLOOR_CALL_LIMIT:
            self.air_loop_base = max(0.0, min(1.0, self.air_loop_base + self.AIR_LOOP_INTEGRAL * air_error / 60))
        duty = max(air_loop_duty, self.floor_loop_duty())
        if self.floor_temp >= self.FLOOR_CALL_LIMIT:
            duty = 0.0
        self.duty = duty
        phase = minute % self.TEKMAR_CYCLE_MINUTES
        self.calling = phase < duty * self.TEKMAR_CYCLE_MINUTES - 1e-9 or duty >= 0.999
        self.continuous_call_minutes = self.continuous_call_minutes + 1 if self.calling else 0

        # Navien boost: supply climbs after 15 minutes of continuous call
        if self.continuous_call_minutes > 15:
            self.navien_boost = min(self.navien_boost + 0.3, 30)
        elif not self.calling:
            self.navien_boost = max(self.navien_boost - 1.0, 0)
        floor_heat_target = (self.SUPPLY_TO_FLOOR * (self.floor_water_temperature(outdoor) - self.floor_temp)
                             if self.calling else 0.0)
        self.floor_heat += (floor_heat_target - self.floor_heat) * (1 - math.exp(-1 / 4))

        # Heat pump on its own thermostat: starts 0.5 F below its setpoint,
        # stops 1 F above, inverter modulation with a slow integral
        if self.heat_pump_mode == "heat":
            heat_pump_error = self.heat_pump_target_f - self.heat_pump_sensor
            if not self.heat_pump_running and heat_pump_error >= self.HEAT_PUMP_START_ERROR:
                self.heat_pump_running = True
                self.heat_pump_compressor_starts += 1
                self.heat_pump_modulation = 0.6
            elif self.heat_pump_running and heat_pump_error <= self.HEAT_PUMP_STOP_ERROR:
                self.heat_pump_running = False
            if self.heat_pump_running:
                self.heat_pump_modulation = max(0.25, min(1.0, self.heat_pump_modulation
                                                          + self.HEAT_PUMP_INTEGRAL * heat_pump_error))
                fraction = max(0.25, min(1.0, self.heat_pump_modulation + 0.3 * heat_pump_error))
                heat_pump_target = self.HEAT_PUMP_FULL_OUTPUT * fraction
            else:
                heat_pump_target = 0.0
        else:
            self.heat_pump_running = False
            heat_pump_target = 0.0
        self.heat_pump_heat += (heat_pump_target - self.heat_pump_heat) * (1 - math.exp(-1 / 4))
        shift_target = self.HEATING_SENSOR_SHIFT * self.heat_pump_heat / self.HEAT_PUMP_FULL_OUTPUT
        self.sensor_shift += (shift_target - self.sensor_shift) * (1 - math.exp(-1 / self.SENSOR_SHIFT_MINUTES))

        if self.setpoint >= self.OCCUPIED_SETPOINT:
            gains = gains + self.OCCUPIED_GAINS
        hours = 1 / 60
        floor_change = (self.floor_heat - self.FLOOR_TO_ROOM * (self.floor_temp - self.room_temp)) / self.FLOOR_CAPACITY
        mass_flow = self.MASS_COUPLING * (self.room_temp - self.mass_temp)
        fast_mass_flow = self.FAST_MASS_COUPLING * (self.room_temp - self.fast_mass_temp)
        room_change = (self.FLOOR_TO_ROOM * (self.floor_temp - self.room_temp)
                       - self.ROOM_LOSS * (self.room_temp - outdoor)
                       - mass_flow - fast_mass_flow
                       + self.heat_pump_heat + gains) / self.ROOM_CAPACITY
        self.floor_temp += floor_change * hours
        self.room_temp += room_change * hours
        house_heat = (self.HOUSE_HEATING * max(0.0, self.setpoint - self.mass_temp)
                      - self.HOUSE_LOSS * (self.mass_temp - outdoor))
        self.mass_temp += (mass_flow + house_heat) / self.MASS_CAPACITY * hours
        self.fast_mass_temp += fast_mass_flow / self.FAST_MASS_CAPACITY * hours


# Earlier room models, for comparisons (pass as heat_pump_model; they can be
# combined with other overrides: dict(CALIBRATION_2026_12_05, **REALISTIC))
_BEFORE_2026_12_18 = dict(FLOOR_TO_ROOM=1 / 0.6, FLOOR_CAPACITY=20.0, FLOOR_WATER_AT_110=140.0, FLOOR_WATER_SLOPE=0.0,
                          OCCUPIED_GAINS=0.0, OCCUPIED_MASS_OFFSET=0.0, AWAY_MASS_OFFSET=0.0,
                          FLOOR_CALL_LIMIT=FLOOR_SENSOR_CAP,
                          FLOOR_LOOP_DUTY_POINTS=[(-2, 0.0), (-1, 0.05), (0, 0.55), (1, 0.72), (2, 1.0)])
CALIBRATION_2026_12_11 = dict(_BEFORE_2026_12_18, SUPPLY_TO_FLOOR=0.90, MASS_COUPLING=5.35, MASS_CAPACITY=225.0,
                              HOUSE_HEATING=10.0, HEAT_PUMP_FULL_OUTPUT=81.0)
CALIBRATION_2026_12_05 = dict(_BEFORE_2026_12_18, SUPPLY_TO_FLOOR=0.95, MASS_COUPLING=7.0, MASS_CAPACITY=130.0,
                              FAST_MASS_COUPLING=0.0, HEAT_PUMP_FULL_OUTPUT=45.0,
                              AIR_LOOP_INTEGRAL=0.0, HOUSE_HEATING=0.0)
UNCALIBRATED_MODEL = dict(_BEFORE_2026_12_18, SUPPLY_TO_FLOOR=0.7, MASS_COUPLING=0.0, FAST_MASS_COUPLING=0.0,
                          HEAT_PUMP_FULL_OUTPUT=45.0, AIR_LOOP_INTEGRAL=0.0, HOUSE_HEATING=0.0)


def simulate(schedule, minutes, mode="full", warmup_minutes=36 * 60, initial=(68, 80),
             seed=1, tunables=None, revision="6.3", heat_pump_model=None, initial_mass=None):
    """Run the controller against the room model.

    schedule(minute) returns dict(outdoor=..., setpoint=..., gains=...) and is
    called for minute = -warmup_minutes ... minutes - 1.
    heat_pump_model: optional overrides of RoomModel's constants (HEAT_PUMP_*,
    the realism switches, or an earlier calibration such as UNCALIBRATED_MODEL).
    initial_mass: building mass temperature at the start (default: the first
    setpoint, plus OCCUPIED_MASS_OFFSET or AWAY_MASS_OFFSET).
    Returns (rows, stage_changes) for minute >= 0, one row per minute.
    """
    room = RoomModel(*initial, seed=seed)
    for name, value in (heat_pump_model or {}).items():
        setattr(room, name, value)
    controller = HeatStageController(mode, tunables, revision)
    outdoor_history = []
    rows = []
    room.setpoint = schedule(-warmup_minutes)["setpoint"]
    # The building mass is too slow for the warm-up to settle it from `initial`
    # (no effect with UNCALIBRATED_MODEL, where the mass is decoupled)
    if initial_mass is None:
        initial_mass = room.setpoint + (room.OCCUPIED_MASS_OFFSET if room.setpoint >= room.OCCUPIED_SETPOINT
                                        else room.AWAY_MASS_OFFSET)
    room.mass_temp = initial_mass
    room.fast_mass_temp = room.setpoint
    previous_room_reading = room.room_reading

    for minute in range(-warmup_minutes, minutes):
        conditions = schedule(minute)
        outdoor_history.append(conditions["outdoor"])
        if len(outdoor_history) > 1440:
            outdoor_history.pop(0)
        room.outdoor = conditions["outdoor"]
        room.outdoor_24h_average = sum(outdoor_history) / len(outdoor_history)

        # Setpoint change at the wall or from a preset: run right away
        if conditions["setpoint"] != room.setpoint:
            old_setpoint = room.setpoint
            room.setpoint = conditions["setpoint"]
            controller.run(minute, room, "setpoint", old_setpoint)

        room.step(minute, conditions["outdoor"], conditions["gains"])

        # Room reading change: run right away
        if room.room_reading != previous_room_reading:
            controller.run(minute, room, "room", previous_room_reading)
            previous_room_reading = room.room_reading

        # 5-minute time pattern
        if minute % 5 == 0:
            controller.run(minute, room, "tick")

        if minute >= 0:
            rows.append(dict(
                minute=minute,
                outdoor=round(conditions["outdoor"], 1),
                gains=round(conditions["gains"], 1),
                setpoint=room.setpoint,
                room_true=round(room.room_temp, 2),
                room_reading=room.room_reading,
                floor_true=round(room.floor_temp, 2),
                floor_reading=room.floor_reading,
                mass_true=round(room.mass_temp, 2),
                floor_minimum=room.floor_minimum,
                learned_floor_level=round(controller.learned_floor_level, 2),
                staging_integrator=controller.staging_integrator,
                stage=controller.stage,
                heat_pump_output_pct=round(room.heat_pump_heat / room.HEAT_PUMP_FULL_OUTPUT * 100),
                heat_pump_mode=room.heat_pump_mode,
                heat_pump_setpoint=room.heat_pump_setpoint,
                heat_pump_reading=room.heat_pump_reading,
                heat_pump_running=1 if room.heat_pump_running else 0,
                heat_pump_trim=controller.heat_pump_trim,
                heat_pump_level=controller.heat_pump_level,
                heat_pump_sensor=round(room.heat_pump_sensor, 2),
                heat_pump_in_dropout=1 if room.in_dropout else 0,
                heat_pump_setpoint_changes=room.heat_pump_setpoint_changes,
                tekmar_calling=1 if room.calling else 0,
                heat_pump_offset=controller.heat_pump_offset,
            ))
    changes = [change for change in controller.stage_changes if change[0] >= 0]
    return rows, changes


def ramp(minute, points):
    """Piecewise-linear value through points [(minute, value), ...]."""
    if minute <= points[0][0]:
        return points[0][1]
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= minute <= t1:
            return v0 + (v1 - v0) * (minute - t0) / (t1 - t0)
    return points[-1][1]
