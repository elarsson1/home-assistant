"""Assist episodes, heat pump command audit and comfort excursions from pulled HA history.

Companion to field_eval.py (which gives the totals).  Usage, from the repo root:
    python3 tools/heat_stage_sim/field_episodes.py <data_dir> START END [--trace START END MINUTES]

START/END are ISO times with offset.  The command audit rebuilds what assist
wanted (level + step, inside the window around the head's reading) at each
setpoint write and compares it with the setpoint before and after, so it shows
which rule (plain rounding, or the revision 6.2 deadband) produced the write
and what moved the wanted value.
"""
import argparse
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_eval as F  # noqa: E402

STEP_SHORT, STEP_OVER, WINDOW = 0.5, 2, 2


class Data:
    def __init__(self, d):
        E = lambda e: F.load(d, e)
        self.tek = F.Series(E("sensor.living_room_radiant_temperature"))
        self.ag = F.interp_series(E("sensor.i_9psl_temperature"))
        self.out = F.interp_series(E("sensor.gw3000b_outdoor_temperature"))
        self.floor = F.Series(E("sensor.living_room_radiant_floor_temperature"))
        rad = E("climate.living_room_radiant")
        self.sp = F.Series(rad, "temperature")
        self.call = F.Series(rad, "hvac_action", numeric=False)
        self.fmin = F.Series(E("climate.living_room_radiant_floor"), "temperature")
        head = E("climate.living_room")
        self.mode = F.Series(head, "state", numeric=False)
        self.hsp = F.Series([r for r in head if r["state"] == "heat"], "temperature")
        self.head = F.Series([r for r in head if r["current_temperature"]], "current_temperature")
        self.stage = F.Series(E("input_select.hsc_living_room_stage"), numeric=False)
        self.level = F.Series(E("input_number.hsc_living_room_hp_level"))
        self.integral = F.Series(E("input_number.hsc_living_room_integral"))
        self.stamps = [F.parse_ts(r["ts_utc"]) for r in E("input_datetime.hsc_living_room_hp_last_change")]


def episodes(D, ts, room, out):
    print("ASSIST EPISODES (recovery, assist and taper in a row)")
    runs, start = [], None
    for i, t in enumerate(ts + [None]):
        active = t is not None and D.stage.at(t) in ("assist", "taper", "recovery")
        if active and start is None:
            start = i
        elif not active and start is not None:
            runs.append((start, i))
            start = None
    for a, b in runs:
        ch = [(t, v) for t, v in D.hsp.changes(ts[a], ts[b - 1] + 90) if D.mode.at(t) == "heat"]
        vals = [v for _, v in ch]
        rev = sum((y - x) * (z - y) < 0 for x, y, z in zip(vals, vals[1:], vals[2:]))
        err = [room[i] - D.sp.at(ts[i]) for i in range(a, b) if room[i] is not None]
        duty = sum(D.call.at(ts[i]) == "heating" for i in range(a, b)) / (b - a)
        print(f"  {F.fmt(ts[a])} {b - a:4d} min  out {st.mean(out[a:b]):4.1f}  err {err[0]:+.2f} [{min(err):+.2f}..{max(err):+.2f}]"
              f"  floor {D.floor.at(ts[a]):.0f}->{D.floor.at(ts[b - 1]):.0f}  radiant {duty:.0%}  changes {len(ch)} rev {rev} {[int(v) for v in vals]}")


def audit(D, a, b):
    print("\nASSIST COMMAND AUDIT: at each write, prev -> new | wanted, tekmar error, head reading, level")
    n = round_ok = band_ok = 0
    causes = {}
    last = None
    for t in D.stamps:
        if not a <= t <= b or D.stage.at(t + 1) != "assist":
            last = None if a <= t <= b else last
            continue
        prev, new = D.hsp.at(t - 2), D.hsp.at(t + 110)
        head, level = D.head.at(t - 1), D.level.at(t + 1)
        if None in (prev, new, head, level) or prev == new:
            continue
        err = D.sp.at(t) - D.tek.at(t)
        step = STEP_SHORT if err >= 1 else -STEP_OVER if err <= -1 else 0
        wanted = min(max(level + step, head - WINDOW), head + WINDOW)
        n += 1
        round_ok += round(wanted) == new
        band_ok += abs(wanted - prev) >= 0.74
        cause = "first write"
        if last:
            if step != last[0]:
                cause = "step changed (tekmar reading)"
            elif abs(wanted - (level + step)) > 0.01:
                cause = "window (head reading)"
            else:
                cause = "level"
        causes[cause] = causes.get(cause, 0) + 1
        last = (step,)
        print(f"  {F.fmt(t)} {prev:.0f}->{new:.0f} | wanted {wanted:6.2f} ({wanted - prev:+.2f} from prev)  err {err:+.0f} step {step:+.1f}  head {head:.0f}  level {level:.2f}  {cause}")
    print(f"  {n} writes: new = round(wanted) in {round_ok}; wanted at least 0.75 from prev in {band_ok}; causes {causes}")


def held(D, a, b):
    """Ticks in assist where plain rounding would have moved the setpoint but it stayed."""
    n = total = 0
    for t in range(int(a) // 300 * 300 + 60, int(b), 300):
        if D.stage.at(t) != "assist" or D.mode.at(t) != "heat" or D.level.at(t) is None:
            continue
        err = D.sp.at(t) - D.tek.at(t)
        step = STEP_SHORT if err >= 1 else -STEP_OVER if err <= -1 else 0
        head, cur = D.head.at(t), D.hsp.at(t + 60)
        wanted = min(max(D.level.at(t) + step, head - WINDOW), head + WINDOW)
        total += 1
        since = min((t - s for s in D.stamps if s <= t), default=1e9)
        if round(wanted) != cur and abs(wanted - cur) < 0.75 and since > 630:
            n += 1
    print(f"  5-minute ticks in assist {total}; setpoint held where plain rounding (past the rate limit) would have moved it: {n}")


def excursions(D, ts, room, out):
    print("\nEXCURSIONS beyond 1 F (true room)")
    groups = []
    for i, t in enumerate(ts):
        if room[i] is None:
            continue
        e = room[i] - D.sp.at(t)
        if abs(e) > 1:
            if not groups or i - groups[-1][1] > 15:
                groups.append([i, i, []])
            groups[-1][1] = i
            groups[-1][2].append(e)
    for i, j, e in groups:
        duty = sum(D.call.at(ts[k]) == "heating" for k in range(i, j + 1)) / (j - i + 1)
        print(f"  {F.fmt(ts[i])} - {F.fmt(ts[j])} ({j - i + 1} min) {min(e):+.2f}..{max(e):+.2f}  {D.stage.at(ts[i])} -> {D.stage.at(ts[j])}"
              f"  out {out[i]:.0f}->{out[j]:.0f}  floor {D.floor.at(ts[i]):.0f}->{D.floor.at(ts[j]):.0f}  radiant {duty:.0%}  hp {D.mode.at(ts[i])}")


def trace(D, a, b, minutes):
    ts = list(range(int(a), int(b), minutes * 60))
    room, _ = F.anchored_true_temp(D.tek, D.ag, ts)
    out = F.interp_at(D.out, ts)
    for t, r, o in zip(ts, room, out):
        hp = f"{D.hsp.at(t):.0f}" if D.mode.at(t) == "heat" else "off"
        print(f"  {F.fmt(t)} out {o:4.1f} sp {D.sp.at(t):.0f} tek {D.tek.at(t):.0f} true {r if r is None else round(r, 2)} | {D.stage.at(t):12s} I {D.integral.at(t):6.1f}"
              f" | floor {D.floor.at(t):.0f} min {D.fmin.at(t) or 0:.0f} {D.call.at(t)} | hp {hp} head {D.head.at(t):.0f} level {D.level.at(t):.2f}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data_dir")
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--trace", nargs=3, action="append", default=[], metavar=("START", "END", "MINUTES"))
    args = p.parse_args()
    D = Data(args.data_dir)
    if args.trace:
        for x, y, m in args.trace:
            print(f"TRACE {x}")
            trace(D, F.parse_ts(x), F.parse_ts(y), int(m))
        return
    a, b = F.parse_ts(args.start), F.parse_ts(args.end)
    ts = list(range(int(a), int(b), 60))
    room, _ = F.anchored_true_temp(D.tek, D.ag, ts)
    out = F.interp_at(D.out, ts)
    episodes(D, ts, room, out)
    audit(D, a, b)
    held(D, a, b)
    excursions(D, ts, room, out)


if __name__ == "__main__":
    main()
