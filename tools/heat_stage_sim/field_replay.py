"""Run the whole simulator on the field's outdoor and setpoint history and compare it with the field.

Usage, from the repo root:
    python3 tools/heat_stage_sim/field_replay.py <data_dir> START END \\
        [--variant NAME '{"revision": "6.3", "tunables": {...}, "model": {...}, "gains": 0, "preset": ""}'] ...

The room, floor and building mass start (36 h before START) where the model
itself puts them when run from 2026-11-29 on the measured calling state and
heat pump commands; the mass is too slow to settle in the warm-up.  A variant
with a preset (an earlier calibration, e.g. CALIBRATION_2026_12_11) starts it
at the setpoint, as those models did.  Daytime sun is added as SUN units.

START should have 36 h of history before it in the data (the warm-up), or the
first value is held back.  gains is a constant heat gain in the simulator's units
(1 = the room's loss per degree F), default 0.  Model defaults to the realistic head.
"""
import argparse
import json
import math
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_eval as F  # noqa: E402
from field_episodes import Data  # noqa: E402
import simulator  # noqa: E402
from simulator import simulate  # noqa: E402
from calibrate_weeks import DEFAULTS, Week  # noqa: E402

REALISTIC = dict(MITSUBISHI_TABLE=True, HEATING_SENSOR_SHIFT=-1.0)
WARMUP = 36 * 60
SUN = 3.05                      # fitted with the 2026-12-18 calibration
NAMES = dict(k_fr="FLOOR_TO_ROOM", Cf="FLOOR_CAPACITY", s2f="SUPPLY_TO_FLOOR", cap="FLOOR_WATER_AT_110",
             slope="FLOOR_WATER_SLOPE", Cm="MASS_CAPACITY", h_m="MASS_COUPLING", Cm2="FAST_MASS_CAPACITY",
             h_m2="FAST_MASS_COUPLING", house="HOUSE_HEATING", g_home="OCCUPIED_GAINS", Qhp="HEAT_PUMP_FULL_OUTPUT")
START_MASS, START_FLOOR = -3.05, -0.83   # fitted offsets on 2026-11-29 14:30


def sun(t):
    h = ((t - 5 * 3600) % 86400) / 3600
    return SUN * math.sin(math.pi * (h - 7) / 10) if 7 <= h <= 17 else 0.0


_open_loop = {}


def start_state(overrides, t):
    """Room, floor and mass at time t from the open-loop run over all the data."""
    key = json.dumps(overrides, sort_keys=True)
    if key not in _open_loop:
        p = dict(DEFAULTS, g_sun=SUN)
        for name, const in NAMES.items():
            p[name] = overrides.get(const, getattr(simulator.RoomModel, const))
        w = Week.joined([1, 2, 3])
        _open_loop[key] = (w.ts[0], w.run(p, START_FLOOR, START_MASS, full=True))
    first, rows = _open_loop[key]
    return rows[(t - first) // 60][:3] if 0 <= (t - first) // 60 < len(rows) else None


def summary(name, stages, heat, hsp, error, room, sp, duty, floor):
    n = len(stages)
    err = [r - s for r, s in zip(room, sp) if r is not None]
    hours = lambda *names: sum(s in names for s in stages) / 60
    ch, step_driven, prev = [], 0, None
    last_err = None
    assist = 0
    for i in range(n):
        if stages[i] != "assist" or not heat[i] or hsp[i] is None:
            prev = None
            continue
        assist += 1
        if prev is not None and hsp[i] != prev:
            ch.append((prev, hsp[i]))
        prev = hsp[i]
    rev = sum((b - a) * (d - c) < 0 for (a, b), (c, d) in zip(ch, ch[1:]))
    flick = sum(a != b for a, b, s in zip(error, error[1:], stages) if s == "assist" and a is not None and b is not None)
    ons = sum(b and not a for a, b in zip(heat, heat[1:]))
    entries = sum(a != "assist" and b == "assist" for a, b in zip(stages, stages[1:]))
    ah = max(assist / 60, 1e-9)
    print(f"{name:26s} {hours('radiant_only'):6.1f} {hours('boost', 'release'):6.1f} {hours('assist'):6.1f} {entries:4d} {sum(heat) / 60:6.1f} {ons:4d} |"
          f" {sum(abs(e) <= 1 for e in err) / len(err):6.1%} {sum(abs(e) <= .5 for e in err) / len(err):6.1%} {st.mean(err):+5.2f} {min(err):+5.2f} {max(err):+5.2f} |"
          f" {sum(duty) / n:4.0%} {st.mean(f for f in floor if f is not None):5.1f} {max(f for f in floor if f is not None):5.1f} |"
          f" {len(ch) / ah:5.2f} {rev / ah:5.2f} {flick / ah:5.2f}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data_dir")
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--variant", nargs=2, action="append", default=[], metavar=("NAME", "JSON"))
    args = p.parse_args()
    D = Data(args.data_dir)
    t0, t1 = int(F.parse_ts(args.start)), int(F.parse_ts(args.end))
    ts = list(range(t0 - WARMUP * 60, t1, 60))
    first_sp = next(D.sp.at(t) for t in ts if D.sp.at(t))
    out = F.interp_at(D.out, ts)
    first_out = next(o for o in out if o is not None)
    out = [first_out if o is None else o for o in out]
    sps = [D.sp.at(t) or first_sp for t in ts]
    fts = ts[WARMUP:]
    room, _ = F.anchored_true_temp(D.tek, D.ag, fts)
    print(f"{'':26s} radian boost+ assist ent  hp h  ons | within1 w0.5  mean   min   max | duty floor  max | in assist, per hour: changes, reversals, tekmar flicks")
    heat = [D.mode.at(t) == "heat" for t in fts]
    summary("field", [D.stage.at(t) for t in fts], heat, [D.hsp.at(t) for t in fts],
            [None if D.tek.at(t) is None else D.sp.at(t) - D.tek.at(t) for t in fts], room,
            [D.sp.at(t) for t in fts], [D.call.at(t) == "heating" for t in fts], [D.floor.at(t) for t in fts])
    for name, spec in args.variant or [("sim 6.3", "{}")]:
        spec = json.loads(spec)
        g = spec.get("gains", 0)
        preset = spec.get("preset")
        model = dict(getattr(simulator, preset) if preset else {}, **spec.get("model", {}))
        state = None if preset else start_state(model, ts[0])
        light = (lambda t: 0.0) if preset else sun
        schedule = lambda m: dict(outdoor=out[m + WARMUP], setpoint=int(sps[m + WARMUP]), gains=g + light(ts[m + WARMUP]))
        rows, _ = simulate(schedule, len(fts), warmup_minutes=WARMUP, initial=state[:2] if state else (sps[0], 75),
                           revision=spec.get("revision", "6.3"), tunables=spec.get("tunables"),
                           heat_pump_model=dict(REALISTIC, **model), initial_mass=state[2] if state else None)
        summary(name, [r["stage"] for r in rows], [r["heat_pump_mode"] == "heat" for r in rows],
                [r["heat_pump_setpoint"] for r in rows], [r["setpoint"] - r["room_reading"] for r in rows],
                [r["room_true"] for r in rows], [r["setpoint"] for r in rows],
                [bool(r["tekmar_calling"]) for r in rows], [r["floor_true"] for r in rows])


if __name__ == "__main__":
    main()
