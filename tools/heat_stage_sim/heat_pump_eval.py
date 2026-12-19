"""Heat pump behavior in the heat stage controller, revision 5.2 against 6.1.

The Kumo entity's heating/idle status is derived from its setpoint, not
reported by the unit, so the head's real run state cannot be observed. This
script therefore leads with what the controller itself does to the heat pump,
which is the same whatever the head does with it:

  setpoint changes per hour, the shortest gap between two of them, how often
  the command crosses the head's own reading (call <-> satisfied), and how
  often the heat pump is switched from off to heat.

Modeled compressor starts and run lengths follow; they depend on the room
model's guess at the head's own thermostat, so the head-model sweep at the end
runs the same cases under several guesses.

Usage, from the repo root:
  python3 tools/heat_stage_sim/heat_pump_eval.py
"""
import statistics

from simulator import simulate
from scenarios import SCENARIOS, HOUR, steady, this_week

REVISIONS = ("5.2", "6.1", "6.2")
HEAD_MODELS = {
    "as modeled": {},
    "tighter band": dict(HEAT_PUMP_START_ERROR=0.25, HEAT_PUMP_STOP_ERROR=-0.5),
    "wider band": dict(HEAT_PUMP_START_ERROR=1.0, HEAT_PUMP_STOP_ERROR=-2.0),
    "slow inverter": dict(HEAT_PUMP_INTEGRAL=0.005),
}


def heat_pump_metrics(rows, stage_changes):
    n = len(rows)
    hours = n / 60
    error = [r["setpoint"] - r["room_reading"] for r in rows]
    true_error = [r["room_true"] - r["setpoint"] for r in rows]

    # Setpoint changes made while the heat pump stayed in heat mode, and the gap
    # between consecutive ones (a turn-on is not a change of setpoint)
    change_minutes = [b["minute"] for a, b in zip(rows, rows[1:])
                      if a["heat_pump_mode"] == "heat" and b["heat_pump_mode"] == "heat"
                      and a["heat_pump_setpoint"] != b["heat_pump_setpoint"]]
    gaps = [b - a for a, b in zip(change_minutes, change_minutes[1:])]
    steps = [abs(b["heat_pump_setpoint"] - a["heat_pump_setpoint"]) for a, b in zip(rows, rows[1:])
             if a["heat_pump_mode"] == "heat" and b["heat_pump_mode"] == "heat"
             and a["heat_pump_setpoint"] != b["heat_pump_setpoint"]]

    calling = [r["heat_pump_mode"] == "heat" and r["heat_pump_setpoint"] > r["heat_pump_reading"] for r in rows]
    reversals = sum(a != b for a, b in zip(calling, calling[1:]))

    runs, current, starts = [], 0, 0
    for a, b in zip(rows, rows[1:]):
        if b["heat_pump_running"]:
            current += 1
        if b["heat_pump_running"] and not a["heat_pump_running"]:
            starts += 1
        if a["heat_pump_running"] and not b["heat_pump_running"]:
            runs.append(current)
            current = 0

    in_heat = [r["heat_pump_setpoint"] - r["setpoint"] for r in rows if r["heat_pump_mode"] == "heat"]
    return dict(
        reads_short=sum(e >= 1 for e in error) / n,
        reads_over=sum(e <= -1 for e in error) / n,
        two_short=sum(e >= 2 for e in error) / n,
        mean=statistics.mean(true_error),
        sd=statistics.pstdev(true_error),
        changes_per_hour=len(change_minutes) / hours,
        shortest_gap=min(gaps) if gaps else None,
        largest_step=max(steps) if steps else 0,
        reversals_per_hour=reversals / hours,
        turn_ons=sum(a["heat_pump_mode"] == "off" and b["heat_pump_mode"] == "heat" for a, b in zip(rows, rows[1:])),
        compressor_starts_per_hour=starts / hours,
        median_run=statistics.median(runs) if runs else 0,
        runs_under_10=sum(r < 10 for r in runs),
        full_load_hours=sum(r["heat_pump_output_pct"] for r in rows) / 100 / 60,
        stage_changes=len(stage_changes),
        hours_assist=sum(r["stage"] == "assist" for r in rows) / 60,
        hours_taper=sum(r["stage"] == "taper" for r in rows) / 60,
        setpoint_band=(min(in_heat), max(in_heat)) if in_heat else None,
    )


def cases():
    for scenario in SCENARIOS:
        yield scenario.key, scenario.schedule, scenario.minutes, scenario.warmup_minutes
    yield "this_week", this_week, 72 * HOUR, 48 * HOUR
    for outdoor in (40, 35, 30, 25):
        yield f"steady_{outdoor}F", steady(outdoor), 48 * HOUR, 36 * HOUR


HEADER = (f"{'case':20s} {'rev':4s} {'short':>5s} {'over':>5s} {'2short':>6s} {'mean':>6s} {'sd':>5s} "
          f"{'chg/h':>5s} {'gap':>4s} {'step':>4s} {'rev/h':>5s} {'on':>3s} {'cmp/h':>5s} {'run':>4s} "
          f"{'<10':>4s} {'flh':>5s} {'stg':>4s} {'asst':>5s} {'tapr':>5s} band")


def line(key, revision, m):
    gap = "-" if m["shortest_gap"] is None else str(m["shortest_gap"])
    band = "" if m["setpoint_band"] is None else f"{m['setpoint_band'][0]:+d}..{m['setpoint_band'][1]:+d}"
    return (f"{key:20s} {revision:4s} {m['reads_short']:5.0%} {m['reads_over']:5.0%} {m['two_short']:6.0%} "
            f"{m['mean']:+6.2f} {m['sd']:5.2f} {m['changes_per_hour']:5.1f} {gap:>4s} {m['largest_step']:4d} "
            f"{m['reversals_per_hour']:5.1f} {m['turn_ons']:3d} {m['compressor_starts_per_hour']:5.2f} "
            f"{m['median_run']:4.0f} {m['runs_under_10']:4d} {m['full_load_hours']:5.1f} {m['stage_changes']:4d} "
            f"{m['hours_assist']:5.1f} {m['hours_taper']:5.1f} {band}")


def main(tunables=None, revisions=REVISIONS, head_models=HEAD_MODELS):
    print("Columns: reads short / over / 2 F short; mean and sd of the true room error (F);")
    print("setpoint changes per hour in heat mode, shortest gap between them (min), largest step (F);")
    print("command reversals per hour; off -> heat turn-ons; modeled compressor starts per hour, median")
    print("run (min), runs under 10 min; full-load hours; stage changes; hours in assist and taper;")
    print("heat pump setpoint minus room setpoint while in heat mode (F).")
    for head, model in head_models.items():
        print(f"\n=== head model: {head} ===")
        print(HEADER)
        for key, schedule, minutes, warmup in cases():
            for revision in revisions:
                rows, changes = simulate(schedule, minutes, warmup_minutes=warmup, revision=revision,
                                         tunables=tunables if revision in ("6.1", "6.2", "6.3") else None,
                                         heat_pump_model=model)
                print(line(key, revision, heat_pump_metrics(rows, changes)))


if __name__ == "__main__":
    main()
