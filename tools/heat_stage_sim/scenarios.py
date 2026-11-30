"""Scenario definitions used in docs/heat_stage_controller_scenarios.md.

Each scenario is a schedule function of the minute since its start (negative
during warm-up) returning outdoor temperature, tekmar setpoint and internal
gains, plus the clock time it starts at and how long it runs.

Internal gains are in the room model's units (multiples of the room's loss
per degree F): a person about 2, cooking 6, the fireplace 20, sun up to 10.
"""
import math
from dataclasses import dataclass, field
from typing import Callable

from simulator import ramp

HOUR = 60
PERSON, COOKING, FIREPLACE, PEAK_SUN = 2, 6, 20, 10


def between(minute, start_hour, end_hour):
    return start_hour * HOUR <= minute < end_hour * HOUR


@dataclass
class Scenario:
    key: str
    number: int
    title: str               # chart title: the finding
    description: str         # chart subtitle: the conditions
    start_hour: float        # clock time at minute 0
    minutes: int
    schedule: Callable
    events: list = field(default_factory=list)  # (minute, label) markers
    warmup_minutes: int = 36 * HOUR              # simulated before minute 0

    def clock(self, minute):
        total = int(self.start_hour * HOUR + minute)
        return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def cold_front(minute):
    """16:00 start. Outdoors 47 F until 22:00, 27 F by 07:00, 35 F by 16:00.
    Two people home 18:00-23:00, cooking 18:30-19:30, one person 07:00-08:30."""
    outdoor = ramp(minute, [(0, 47), (6 * HOUR, 46), (15 * HOUR, 27), (18 * HOUR, 27), (24 * HOUR, 35)])
    gains = 0
    if between(minute, 2, 7):
        gains += 2 * PERSON
    if between(minute, 2.5, 3.5):
        gains += COOKING
    if between(minute, 15, 16.5):
        gains += PERSON
    return dict(outdoor=outdoor, setpoint=68, gains=gains)


def fireplace_evening(minute):
    """14:00 start. Outdoors 44 F easing to 39 F. Two people 18:00-23:00,
    fireplace 19:00-20:45."""
    outdoor = ramp(minute, [(0, 44), (4 * HOUR, 42), (10 * HOUR, 40), (14 * HOUR, 39)])
    gains = 0
    if between(minute, 4, 9):
        gains += 2 * PERSON
    if between(minute, 5, 6.75):
        gains += FIREPLACE
    return dict(outdoor=outdoor, setpoint=68, gains=gains)


def setback_and_raise(minute):
    """21:00 start. Setpoint 62 F from 22:30 to 06:30, 70 F from 18:00.
    Outdoors 38 F, 33 F at dawn, 41 F in the afternoon."""
    outdoor = ramp(minute, [(0, 38), (9 * HOUR, 33), (14 * HOUR, 40), (19 * HOUR, 41), (24 * HOUR, 37)])
    setpoint = 68
    if between(minute, 1.5, 9.5):
        setpoint = 62
    if between(minute, 21, 25):
        setpoint = 70
    gains = 0
    if between(minute, 9.5, 11):
        gains += PERSON
    if between(minute, 20, 24):
        gains += 2 * PERSON
    return dict(outdoor=outdoor, setpoint=setpoint, gains=gains)


def mild_day_and_party(minute):
    """06:00 start. Outdoors 38 F to 56 F and back to 44 F. Sun 11:00-16:00,
    dinner party with eight people 18:00-22:00, cooking 18:00-19:30."""
    outdoor = ramp(minute, [(0, 38), (8 * HOUR, 55), (10 * HOUR, 56), (14 * HOUR, 48), (18 * HOUR, 44)])
    gains = 0
    if between(minute, 5, 10):
        gains += PEAK_SUN * math.sin(math.pi * (minute - 5 * HOUR) / (5 * HOUR))
    if between(minute, 12, 16):
        gains += 8 * PERSON
    if between(minute, 12, 13.5):
        gains += COOKING
    return dict(outdoor=outdoor, setpoint=68, gains=gains)


def deep_cold(minute):
    """Noon start. Outdoors 38 F falling to 14 F by 05:00, 22 F by noon.
    Two people 18:00-23:00."""
    outdoor = ramp(minute, [(0, 38), (4 * HOUR, 36), (17 * HOUR, 14), (20 * HOUR, 14), (24 * HOUR, 22)])
    gains = 2 * PERSON if between(minute, 6, 11) else 0
    return dict(outdoor=outdoor, setpoint=68, gains=gains)


def away_return_mild(minute):
    """10:00 start. Away setback at 60 F (two days, so the floor is cold),
    setpoint back to 68 F at 15:00. Outdoors 50-54 F. Two people home from
    15:00, cooking 18:30-19:30."""
    outdoor = ramp(minute, [(0, 50), (5 * HOUR, 54), (10 * HOUR, 51), (24 * HOUR, 48)])
    setpoint = 60 if minute < 5 * HOUR else 68
    gains = 0
    if between(minute, 5, 13):
        gains += 2 * PERSON
    if between(minute, 8.5, 9.5):
        gains += COOKING
    return dict(outdoor=outdoor, setpoint=setpoint, gains=gains)


def cold_snap_setback(minute):
    """18:00 start, after two days near 17 F (24 h average under 20 F, so an
    idle heat pump rests). Setpoint 62 F from 22:00 to 06:00, then 68 F.
    Outdoors 17 F falling to 10 F by 05:00, 19 F by 18:00."""
    outdoor = ramp(minute, [(0, 17), (11 * HOUR, 10), (14 * HOUR, 11), (24 * HOUR, 19)])
    setpoint = 62 if between(minute, 4, 12) else 68
    gains = 2 * PERSON if between(minute, 0, 4) or between(minute, 12, 14) else 0
    return dict(outdoor=outdoor, setpoint=setpoint, gains=gains)


def raise_after_assist(minute):
    """12:00 start. Outdoors 40 F. Setpoint raised 68 -> 70 F at 13:18, eight
    minutes after an assist run ended (heat pump off less than 15 minutes)."""
    outdoor = 40
    setpoint = 70 if minute >= RAISE_MINUTE else 68
    return dict(outdoor=outdoor, setpoint=setpoint, gains=0)


RAISE_MINUTE = 1 * HOUR + 18  # chosen for revision 5.2, 8 minutes after an assist run ended there


def mild_raise(minute):
    """07:00 start. Setpoint 65 F, raised to 67 F at 09:00 and left there.
    Outdoors 47 F, 51 F by 15:00, 48 F by 23:00, 47 F by 07:00, 48 F by 13:00:
    weather in which the tekmar holds 65 F on its own."""
    outdoor = ramp(minute, [(0, 47), (8 * HOUR, 51), (16 * HOUR, 48), (24 * HOUR, 47), (30 * HOUR, 48)])
    setpoint = 67 if minute >= 2 * HOUR else 65
    return dict(outdoor=outdoor, setpoint=setpoint, gains=0)


def quiet_45(minute):
    """Noon start, after 64 hours at a steady 45 F (the warm-up is long so the
    window holds a release attempt). Setpoint 68 F, no gains: weather in which
    boost is doing real work, so release should fail."""
    return dict(outdoor=45, setpoint=68, gains=0)


def this_week(minute):
    """Noon Monday start, house empty, setpoint 65 F. Forecast for the week of
    2026-11-30: days in the low to mid 40s, nights falling to the low 30s on
    Tuesday and Wednesday. No internal gains."""
    outdoor = ramp(minute, [(0, 44), (3 * HOUR, 46), (18 * HOUR, 37), (27 * HOUR, 43), (42 * HOUR, 31),
                            (51 * HOUR, 41), (66 * HOUR, 32), (72 * HOUR, 38)])
    return dict(outdoor=outdoor, setpoint=65, gains=0)


def diurnal(minute, start_hour, days):
    """Outdoor temperature with the day's low at 06:00 and high at 15:00.
    days: [(low, high), ...] per calendar day from the start; minutes before
    the start (warm-up) use the first day, after the end the last."""
    clock = start_hour * HOUR + minute
    day = int(clock // (24 * HOUR))
    hour = (clock / HOUR) % 24

    def low_high(d):
        return days[max(0, min(d, len(days) - 1))]
    if 6 <= hour < 15:
        low, high = low_high(day)[0], low_high(day)[1]
        return low + (high - low) * (1 - math.cos(math.pi * (hour - 6) / 9)) / 2
    # falling from today's high (yesterday's, before 06:00) to the next low
    if hour >= 15:
        high, low, since = low_high(day)[1], low_high(day + 1)[0], hour - 15
    else:
        high, low, since = low_high(day - 1)[1], low_high(day)[0], hour + 9
    return high - (high - low) * (1 - math.cos(math.pi * since / 15)) / 2


COLD_SPELL_DAYS = [(40, 48), (34, 43), (28, 38), (23, 34), (21, 32), (22, 33), (24, 35)]


def cold_spell(minute):
    """Midnight start after a day in the 40s; three days of cooling into a
    January spell with lows in the low 20s and highs in the low-mid 30s.
    Setpoint 68 F throughout, no gains. The radiant cannot hold 68 F below
    about 38 F outdoors, so the heat pump is needed from day 2 on."""
    return dict(outdoor=diurnal(minute, 0, COLD_SPELL_DAYS), setpoint=68, gains=0)


def return_at_17(setpoint_before=60, setpoint_after=68):
    return lambda minute: setpoint_after if minute >= 17 * HOUR else setpoint_before


def cold_return(minute):
    """Midnight start in the cold spell (lows 21-24 F, highs 32-35 F) after
    two days away at 60 F; back to 68 F at 17:00."""
    return dict(outdoor=diurnal(minute, 0, COLD_SPELL_DAYS[3:]), setpoint=return_at_17()(minute), gains=0)


MILD_DAYS = [(46, 54), (47, 55), (46, 53), (47, 55)]


def mild_return(minute):
    """Midnight start, days in the low-mid 50s and nights in the mid-upper
    40s, after two days away at 60 F; back to 68 F at 17:00. The tekmar can
    hold 68 F on its own most of the time here."""
    return dict(outdoor=diurnal(minute, 0, MILD_DAYS), setpoint=return_at_17()(minute), gains=0)


BOOST_DAYS = [(42, 48), (41, 48), (42, 49), (42, 48)]


def boost_return(minute):
    """Midnight start, 41-49 F, after two days away at 60 F; back to 68 F at
    17:00. Boost can hold 68 F here without the heat pump."""
    return dict(outdoor=diurnal(minute, 0, BOOST_DAYS), setpoint=return_at_17()(minute), gains=0)


WINTER_SCENARIOS = [
    Scenario("cold_spell", 11, "", "Cold spell · 6 days from midnight · setpoint 68 °F · 40s cooling to lows 21-24 °F, highs 32-35 °F",
             0, 6 * 24 * HOUR, cold_spell, [], warmup_minutes=48 * HOUR),
    Scenario("cold_return", 12, "", "Cold return · 4 days from midnight · away at 60 °F, 68 °F from 17:00 · lows 21-24 °F, highs 32-35 °F",
             0, 4 * 24 * HOUR, cold_return, [(17 * HOUR, "back to 68")], warmup_minutes=48 * HOUR),
    Scenario("mild_return", 13, "", "Mild return · 3 days from midnight · away at 60 °F, 68 °F from 17:00 · 46-55 °F",
             0, 3 * 24 * HOUR, mild_return, [(17 * HOUR, "back to 68")], warmup_minutes=48 * HOUR),
    Scenario("boost_return", 14, "", "Boost return · 3 days from midnight · away at 60 °F, 68 °F from 17:00 · 41-49 °F",
             0, 3 * 24 * HOUR, boost_return, [(17 * HOUR, "back to 68")], warmup_minutes=48 * HOUR),
]


SCENARIOS = [
    Scenario("cold_front", 1, "The front pushed the room 2 °F short at 00:28; recovery handed to assist, which carried the rest of the day",
             "Scenario 1 · 24 h from 16:00 · setpoint 68 °F · outdoors 47 °F falling to 27 °F",
             16, 24 * HOUR, cold_front, [(150, "cooking"), (360, "front arrives"), (900, "27 °F")]),
    Scenario("fireplace", 2, "Assist tapered out before the fireplace; release handed to the tekmar at 19:12 and the late sag went recovery to assist",
             "Scenario 2 · 14 h from 14:00 · setpoint 68 °F · fireplace 19:00 to 20:45",
             14, 14 * HOUR, fireplace_evening, [(300, "fireplace"), (405, "fireplace off")]),
    Scenario("setback", 3, "The setback tapered assist out at 22:50; the morning return and the evening raise went recovery to assist",
             "Scenario 3 · 24 h from 21:00 · setpoint 62 °F overnight, 68 °F day, 70 °F from 18:00",
             21, 24 * HOUR, setback_and_raise, [(90, "setback 62"), (570, "back to 68"), (1260, "raised to 70")]),
    Scenario("mild_party", 4, "Assist tapered out at 09:25; sun and party were left to the floor's heat",
             "Scenario 4 · 18 h from 06:00 · setpoint 68 °F · outdoors 38 °F to 56 °F",
             6, 18 * HOUR, mild_day_and_party, [(300, "sun"), (720, "party"), (960, "party ends")]),
    Scenario("deep_cold", 5, "With the floor near its cap, assist stayed armed from 14:35 on, the heat pump modulating",
             "Scenario 5 · 24 h from noon · setpoint 68 °F · outdoors 38 °F falling to 14 °F",
             12, 24 * HOUR, deep_cold, [(530, "assist holds"), (1020, "14 °F")]),
    Scenario("away_return", 6, "Back from away: recovery, then assist while the floor climbed, tapering out twice",
             "Scenario 6 · 14 h from 10:00 · away setback 60 °F until 15:00, then 68 °F · outdoors 48 to 54 °F",
             10, 14 * HOUR, away_return_mild, [(300, "back to 68")]),
    Scenario("cold_snap_setback", 7, "At 10 °F assist carried the night; the morning return went to recovery and back to assist",
             "Scenario 7 · 24 h from 18:00 · setpoint 62 °F 22:00 to 06:00 · outdoors 17 °F to 10 °F",
             18, 24 * HOUR, cold_snap_setback, [(240, "setback 62"), (720, "back to 68")]),
    Scenario("raise_after_assist", 8, "The raise landed in assist; recovery waited out the rate limit, closed the gap and assist took over",
             "Scenario 8 · 8 h from 12:00 · outdoors 40 °F · setpoint 68 then 70 °F",
             12, 8 * HOUR, raise_after_assist, [(RAISE_MINUTE, "raised to 70")]),
    Scenario("mild_raise", 9, "The raise went recovery, assist, taper, boost in 45 minutes; release handed back at 16:50",
             "Scenario 9 · 30 h from 07:00 · setpoint 65 °F, 67 °F from 09:00 · outdoors 47 to 51 °F",
             7, 30 * HOUR, mild_raise, [(2 * HOUR, "raised to 67")]),
    Scenario("quiet_45", 10, "Release was tried at 17:15; the room read 67 at 18:02 and boost resumed, pushing at floor + 2",
             "Scenario 10 · 10 h from noon · setpoint 68 °F · outdoors a steady 45 °F",
             12, 10 * HOUR, quiet_45, [], warmup_minutes=64 * HOUR),
]


def steady(outdoor, setpoint=68):
    """Constant outdoor temperature, no gains."""
    return lambda minute: dict(outdoor=outdoor, setpoint=setpoint, gains=0)
