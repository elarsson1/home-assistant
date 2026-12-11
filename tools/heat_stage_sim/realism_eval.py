"""Revision 5.2, 6 and 6.1 against a more realistic heat pump head.

The room model's head can optionally:
  - read and take setpoints through hass-kumo's Fahrenheit/Celsius tables
    (0.5 C steps, uneven at 64-66 and 69-72 F), MITSUBISHI_TABLE;
  - read relatively colder (or warmer) while it heats, HEATING_SENSOR_SHIFT,
    which is what makes the learned offset drift;
  - lose its wireless MHK2 for a while and control on, and report, an internal
    sensor that reads well off the room, DROPOUTS and DROPOUT_BIAS.

Revision 6 builds the assist setpoint on setpoint + learned offset (frozen in
assist) + trim; revision 6.1 keeps a level in the head's own frame, clamps the
command to a window around the head's reading, sets recovery and taper from
the head's reading, rests without the offset, and uses the offset only to
decide when to taper and to spot a dropout.

The headline comfort metric is the comfort band: the share of controlled time
the room's true temperature is within 1, 1.5 and 2 F of setpoint, and how
often it is beyond 1, 1.5 and 2 F below or above. Controlled time leaves out
what no controller can hold: the climb after each setpoint change, until the
room first gets within 1 F of the new setpoint, and the fireplace and
dinner-party scenarios (extra heat). The aim is within 1 F either way.

Prints, under several head conditions, the comfort band and then the
operating totals (turn-ons, setpoint changes, energy...) over every scenario
(the ten, this week, the steady sweep and the four winter scenarios), then
the dropout cases. Usage, from the repo root:
  python3 tools/heat_stage_sim/realism_eval.py
"""
import statistics
import sys
from multiprocessing import Pool

from simulator import simulate
from heat_pump_eval import heat_pump_metrics, cases, HEAD_MODELS
from scenarios import WINTER_SCENARIOS

REVISIONS = ("5.2", "6.1", "6.2")
REALISTIC = dict(MITSUBISHI_TABLE=True, HEATING_SENSOR_SHIFT=-1.0)
CONDITIONS = {"idealized head": {}, "realistic": REALISTIC,
              "realistic, reads warmer while heating": dict(MITSUBISHI_TABLE=True, HEATING_SENSOR_SHIFT=1.0)}
for _name, _model in HEAD_MODELS.items():
    if _name != "as modeled":
        CONDITIONS[f"realistic, {_name}"] = dict(REALISTIC, **_model)
ALL_CASES = list(cases()) + [(s.key, s.schedule, s.minutes, s.warmup_minutes) for s in WINTER_SCENARIOS]
WINTER = {s.key: s for s in WINTER_SCENARIOS}
GAIN_SCENARIOS = {"fireplace", "mild_party"}   # extra heat: left out of controlled time
DROPOUT_CASES = [("cold_spell", 74 * 60, 75 * 60, "in assist, 1 hour"),
                 ("cold_spell", 74 * 60, 78 * 60, "in assist, 4 hours"),
                 ("cold_return", 17 * 60, 19 * 60, "through recovery, 2 hours")]


def controlled_deviations(rows):
    """True room minus setpoint, per minute, leaving out the climb or coast after
    each setpoint change until the room first gets within 1 F of the new one."""
    deviations, settling = [], False
    for i, r in enumerate(rows):
        d = r["room_true"] - r["setpoint"]
        if i and r["setpoint"] != rows[i - 1]["setpoint"]:
            settling = True
        if settling and abs(d) <= 1.0:
            settling = False
        if not settling:
            deviations.append(d)
    return deviations


def comfort_band(deviations):
    n = len(deviations)
    share = lambda test: sum(1 for d in deviations if test(d)) / n
    return dict(hours=n / 60,
                within_1=share(lambda d: abs(d) <= 1.0), within_1_5=share(lambda d: abs(d) <= 1.5),
                within_2=share(lambda d: abs(d) <= 2.0),
                below_1=share(lambda d: d < -1.0), above_1=share(lambda d: d > 1.0),
                below_1_5=share(lambda d: d < -1.5), above_1_5=share(lambda d: d > 1.5),
                beyond_2=share(lambda d: abs(d) > 2.0),
                mean=statistics.mean(deviations), sd=statistics.pstdev(deviations))


def totals(job):
    condition, revision = job
    t = dict(turn_ons=0, changes=0, starts=0, short=0.0, two_short=0.0, over=0.0, full_load=0.0,
             recovery=0, recovery_idle=0, rest_changes=0)
    controlled = []
    for key, schedule, minutes, warmup in ALL_CASES:
        rows, changes = simulate(schedule, minutes, warmup_minutes=warmup, revision=revision,
                                 heat_pump_model=CONDITIONS[condition])
        if key not in GAIN_SCENARIOS:
            controlled += controlled_deviations(rows)
        m = heat_pump_metrics(rows, changes)
        hours = minutes / 60
        t["turn_ons"] += m["turn_ons"]
        t["changes"] += m["changes_per_hour"] * hours
        t["starts"] += m["compressor_starts_per_hour"] * hours
        t["short"] += m["reads_short"] * hours
        t["two_short"] += m["two_short"] * hours
        t["over"] += m["reads_over"] * hours
        t["full_load"] += m["full_load_hours"]
        t["recovery"] += sum(r["stage"] == "recovery" for r in rows)
        t["recovery_idle"] += sum(r["stage"] == "recovery" and not r["heat_pump_running"] for r in rows)
        t["rest_changes"] += sum(1 for a, b in zip(rows, rows[1:])
                                 if b["stage"] in ("radiant_only", "boost", "release") and a["stage"] == b["stage"]
                                 and a["heat_pump_mode"] == "heat" == b["heat_pump_mode"]
                                 and a["heat_pump_setpoint"] != b["heat_pump_setpoint"])
    t["band"] = comfort_band(controlled)
    return condition, revision, t


def dropout(key, start, end, bias, revision):
    scenario = WINTER[key]
    model = dict(REALISTIC, DROPOUTS=((start, end),), DROPOUT_BIAS=bias)
    rows, _ = simulate(scenario.schedule, scenario.minutes, warmup_minutes=scenario.warmup_minutes,
                       revision=revision, heat_pump_model=model)
    window = [r for r in rows if start <= r["minute"] < end + 3 * 60]
    during = [r for r in rows if start <= r["minute"] < end]
    return dict(output=statistics.mean(r["heat_pump_output_pct"] for r in during),
                coldest=min(r["room_true"] for r in window),
                short=sum(r["setpoint"] - r["room_reading"] >= 1 for r in window) / len(window),
                two_short=sum(r["setpoint"] - r["room_reading"] >= 2 for r in window),
                over=sum(r["room_reading"] - r["setpoint"] >= 1 for r in window) / len(window),
                stages=sorted({r["stage"] for r in window}))


def main():
    hours = sum(m for _, _, m, _ in ALL_CASES) / 60
    with Pool(4) as pool:
        results = pool.map(totals, [(c, r) for c in CONDITIONS for r in REVISIONS])
    current = None
    for condition, revision, t in results:
        if condition != current:
            current = condition
            print(f"\n=== {condition} ({hours:.0f} h) ===")
            band_hours = next(x[2]["band"]["hours"] for x in results if x[0] == condition)
            print(f"Comfort band, true room vs setpoint, {band_hours:.0f} h of controlled time:")
            print(f"{'rev':4s} {'within 1':>8s} {'within 1.5':>10s} {'within 2':>8s} {'below 1':>8s} {'above 1':>8s} "
                  f"{'below 1.5':>9s} {'above 1.5':>9s} {'beyond 2':>8s} {'mean':>6s} {'sd':>5s}")
            for _, rev, tt in [x for x in results if x[0] == condition]:
                b = tt["band"]
                print(f"{rev:4s} {b['within_1']:8.1%} {b['within_1_5']:10.1%} {b['within_2']:8.1%} {b['below_1']:8.1%} "
                      f"{b['above_1']:8.1%} {b['below_1_5']:9.1%} {b['above_1_5']:9.1%} {b['beyond_2']:8.1%} "
                      f"{b['mean']:+6.2f} {b['sd']:5.2f}")
            print("Operating totals, all hours:")
            print(f"{'rev':4s} {'turn-ons':>8s} {'setpoint chg':>12s} {'modeled starts':>14s} {'short h':>7s} "
                  f"{'2 F short h':>11s} {'over h':>6s} {'full-load h':>11s} {'recovery idle':>14s} {'rest chg':>8s}")
        print(f"{revision:4s} {t['turn_ons']:8d} {t['changes']:12.0f} {t['starts']:14.0f} {t['short']:7.0f} "
              f"{t['two_short']:11.1f} {t['over']:6.0f} {t['full_load']:11.0f} "
              f"{t['recovery_idle']:6d}/{t['recovery']:<7d} {t['rest_changes']:8d}")
    print("\nDropouts (realistic head): the window is the dropout and the 3 hours after it")
    for key, start, end, label in DROPOUT_CASES:
        for bias in (5.0, -3.0):
            print(f"\n{key}, {label}, internal sensor {bias:+.0f} F")
            for revision in REVISIONS:
                d = dropout(key, start, end, bias, revision)
                print(f"  {revision:4s} heat pump output during {d['output']:3.0f}%, coldest {d['coldest']:.1f} F, "
                      f"short {d['short']:.0%}, 2 F short {d['two_short']} min, over {d['over']:.0%}, "
                      f"stages {', '.join(d['stages'])}")


if __name__ == "__main__":
    sys.exit(main())
