"""Field evaluation of the heat stage controller from pulled HA history.

Reads the per-entity CSVs written by the retrieval sub-agents (see
docs/heat_stage_data_sources.md, section 5) and prints a compact summary
for one or more periods: comfort band (Tekmar reading and AirGradient-based
true temperature against setpoint), stage time, heat pump command activity,
radiant duty and calling, offset/dropouts.

Usage:
    python3 field_eval.py <data_dir> [--split ISO_LOCAL ...]

Times are printed in HA local time (America/New_York).
"""
import csv
import sys
import statistics
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOCAL = timezone(timedelta(hours=-5))  # America/New_York, no DST in Nov-Mar
STEP = 60  # resample step, seconds


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def fmt(t):
    return datetime.fromtimestamp(t, LOCAL).strftime("%m-%d %H:%M")


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


class Series:
    """Step (forward-filled) series. Non-numeric states keep the last value."""

    def __init__(self, rows, key="state", numeric=True):
        self.t, self.v = [], []
        for r in rows:
            val = r.get(key, "")
            if numeric:
                val = num(val)
                if val is None:
                    continue
            elif val in ("", "unavailable", "unknown"):
                continue
            t = parse_ts(r["ts_utc"])
            if self.v and self.v[-1] == val:
                continue
            self.t.append(t)
            self.v.append(val)

    def at(self, t):
        i = bisect_right(self.t, t) - 1
        return self.v[i] if i >= 0 else None

    def changes(self, a, b):
        return [(t, v) for t, v in zip(self.t, self.v) if a <= t < b]


def load(d, entity):
    p = Path(d) / f"{entity}.csv"
    return list(csv.DictReader(open(p))) if p.exists() else []


def interp_series(rows):
    pts = [(parse_ts(r["ts_utc"]), num(r["state"])) for r in rows]
    return [(t, v) for t, v in pts if v is not None]


def interp_at(pts, ts):
    """Linear interpolation of pts onto ts (both sorted)."""
    out, j = [], 0
    for t in ts:
        while j + 1 < len(pts) and pts[j + 1][0] <= t:
            j += 1
        if j + 1 < len(pts) and pts[j][0] <= t:
            (t0, v0), (t1, v1) = pts[j], pts[j + 1]
            out.append(v0 + (v1 - v0) * (t - t0) / (t1 - t0) if t1 > t0 else v0)
        else:
            out.append(pts[j][1] if pts and pts[j][0] <= t else None)
    return out


def anchored_true_temp(tekmar, ag_pts, ts):
    """AirGradient corrected into the Tekmar frame.

    Each Tekmar whole-degree transition pins the true temperature at the
    half degree between the two readings; the AG - true offset is
    interpolated linearly between anchors (doc section 3).
    """
    ag = interp_at(ag_pts, ts)
    anchors = []
    for i in range(1, len(tekmar.t)):
        a, b = tekmar.v[i - 1], tekmar.v[i]
        if abs(b - a) == 1:
            t = tekmar.t[i]
            ag_t = interp_at(ag_pts, [t])[0]
            if ag_t is not None:
                anchors.append((t, (a + b) / 2 - ag_t))
    if anchors and ts and ts[0] < anchors[0][0]:
        # hold the first anchor's offset back to the start of the window
        anchors = [(ts[0], anchors[0][1])] + anchors
    off = interp_at(anchors, ts) if anchors else [None] * len(ts)
    return [None if (g is None or o is None) else g + o for g, o in zip(ag, off)], anchors


def pct(n, d):
    return f"{100 * n / d:5.1f}%" if d else "   n/a"


def main(d, splits):
    E = lambda e: load(d, e)
    tek = Series(E("sensor.living_room_radiant_temperature"))
    floor_t = Series(E("sensor.living_room_radiant_floor_temperature"))
    mhk = Series(E("sensor.living_room_current_tempterature"))
    out24 = Series(E("sensor.outside_gw3000b_outdoor_temp_24h_average"))
    outdoor = interp_series(E("sensor.gw3000b_outdoor_temperature"))
    ag_pts = interp_series(E("sensor.i_9psl_temperature"))
    rad_rows = E("climate.living_room_radiant")
    sp = Series(rad_rows, "temperature")
    calling = Series(rad_rows, "hvac_action", numeric=False)
    den_calling = Series(E("climate.den_radiant"), "hvac_action", numeric=False)
    fl_rows = E("climate.living_room_radiant_floor")
    floor_sp = Series(fl_rows, "temperature")
    mit_rows = E("climate.living_room")
    hp_mode = Series(mit_rows, "state", numeric=False)
    hp_sp = Series([r for r in mit_rows if r["state"] == "heat"], "temperature")
    stage = Series(E("input_select.hsc_living_room_stage"), numeric=False)
    hp_level = Series(E("input_number.hsc_living_room_hp_level"))
    hp_off = Series(E("input_number.hsc_living_room_hp_offset"))
    floor_lvl = Series(E("input_number.hsc_living_room_floor_level"))
    boiler = Series(E("sensor.boiler_ch1_ch1_unit1_operation_mode"))
    heat_today = interp_series(E("sensor.living_room_radiant_heat_today"))

    t_start = max(tek.t[0], ag_pts[0][0])
    t_end = ag_pts[-1][0]
    bounds = [t_start] + [parse_ts(s) for s in splits] + [t_end]

    ts = list(range(int(t_start), int(t_end), STEP))
    true_t, anchors = anchored_true_temp(tek, ag_pts, ts)
    print(f"Window {fmt(t_start)} -> {fmt(t_end)} local; {len(anchors)} Tekmar anchors for the AG offset")
    if anchors:
        offs = [o for _, o in anchors]
        print(f"  AG->Tekmar-frame offset: median {statistics.median(offs):+.2f}, range {min(offs):+.2f}..{max(offs):+.2f}")

    # "settling" after a setpoint change: excluded from comfort until the
    # true temperature first gets within 1 F of the new setpoint
    settle_until = list(zip(sp.t[1:], sp.v[1:]))
    mask = [False] * len(ts)
    for tc, v in settle_until:
        k = bisect_right(ts, tc)
        while k < len(ts) and true_t[k] is not None and abs(true_t[k] - v) > 1 and sp.at(ts[k]) == v:
            mask[k] = True
            k += 1

    for a, b in zip(bounds[:-1], bounds[1:]):
        idx = [i for i, t in enumerate(ts) if a <= t < b]
        hours = len(idx) * STEP / 3600
        print(f"\n=== {fmt(a)} -> {fmt(b)} ({hours:.1f} h) ===")
        # setpoints
        sps = Counter(sp.at(ts[i]) for i in idx)
        print("Radiant setpoint (h):", {k: round(v * STEP / 3600, 1) for k, v in sps.items()})
        outs = [o for o in interp_at(outdoor, [ts[i] for i in idx]) if o is not None]
        if outs:
            print(f"Outdoor: min {min(outs):.1f}  mean {statistics.mean(outs):.1f}  max {max(outs):.1f} F")

        # comfort
        ctl = [i for i in idx if not mask[i] and true_t[i] is not None and sp.at(ts[i]) is not None]
        err_true = [true_t[i] - sp.at(ts[i]) for i in ctl]
        err_tek = [tek.at(ts[i]) - sp.at(ts[i]) for i in ctl]
        n = len(ctl)
        print(f"Comfort, controlled time {n * STEP / 3600:.1f} h (settling after setpoint changes excluded: "
              f"{sum(mask[i] for i in idx) * STEP / 60:.0f} min)")
        print(f"  true (AG anchored): within +-1 {pct(sum(abs(e) <= 1 for e in err_true), n)}  "
              f"+-0.5 {pct(sum(abs(e) <= .5 for e in err_true), n)}  "
              f"<-1 {pct(sum(e < -1 for e in err_true), n)}  >+1 {pct(sum(e > 1 for e in err_true), n)}  "
              f"mean {statistics.mean(err_true):+.2f}  min {min(err_true):+.2f}  max {max(err_true):+.2f}" if n else "  n/a")
        c = Counter(int(round(e)) for e in err_tek)
        print("  Tekmar reading - setpoint (share of time):",
              {k: pct(v, n).strip() for k, v in sorted(c.items())})
        short2 = sum(e <= -2 for e in err_tek) * STEP / 60
        print(f"  Tekmar 2 F short: {short2:.0f} min")

        # stage
        st = Counter(stage.at(ts[i]) for i in idx)
        print("Stage hours:", {k: round(v * STEP / 3600, 2) for k, v in st.most_common()})
        trans = stage.changes(a, b)
        print("Stage changes:", ", ".join(f"{fmt(t)} {v}" for t, v in trans) or "none")

        # heat pump
        modes = hp_mode.changes(a, b)
        turn_ons = sum(1 for t, v in modes if v == "heat")
        heat_min = sum(hp_mode.at(ts[i]) == "heat" for i in idx) * STEP / 60
        spc = [(t, v) for t, v in hp_sp.changes(a, b) if hp_mode.at(t) == "heat"]
        gaps = [(t2 - t1) / 60 for (t1, _), (t2, _) in zip(spc, spc[1:])]
        print(f"Heat pump: turn-ons {turn_ons}, heat-mode {heat_min:.0f} min, setpoint changes {len(spc)}"
              + (f" ({len(spc) / (heat_min / 60):.1f}/h in heat), min gap {min(gaps):.1f} min, "
                 f"gaps < 10 min: {sum(g < 9.5 for g in gaps)}" if heat_min and gaps else ""))
        rev = sum(1 for (_, x), (_, y), (_, z) in zip(spc, spc[1:], spc[2:]) if (y - x) * (z - y) < 0)
        if spc:
            print(f"  direction reversals {rev}; values {[v for _, v in spc]}")

        # radiant calling
        on_runs, cur = [], None
        for t, v in zip(calling.t, calling.v):
            if not (a <= t < b):
                continue
            if v == "heating" and cur is None:
                cur = t
            elif v != "heating" and cur is not None:
                on_runs.append((t - cur) / 60)
                cur = None
        duty = sum(calling.at(ts[i]) == "heating" for i in idx) / max(len(idx), 1)
        den_duty = sum(den_calling.at(ts[i]) == "heating" for i in idx) / max(len(idx), 1)
        if on_runs:
            print(f"Radiant calling: duty {duty * 100:.1f}%, {len(on_runs)} calls, median {statistics.median(on_runs):.1f} min, "
                  f"max {max(on_runs):.0f} min; den duty {den_duty * 100:.1f}%")

        # offset / dropouts / levels
        offs = [v for t, v in hp_off.changes(a, b)]
        if offs:
            print(f"hp_offset: {min(offs):+.2f}..{max(offs):+.2f}, median {statistics.median(offs):+.2f}, last {offs[-1]:+.2f}")
        drop = [(t, v) for t, v in mhk.changes(a, b)
                if tek.at(t) is not None and hp_off.at(t) is not None and abs(v - (tek.at(t) + hp_off.at(t))) > 3]
        print(f"MHK2 dropouts (>3 F from Tekmar+offset): {len(drop)} " + ", ".join(f"{fmt(t)}={v:.0f}" for t, v in drop))
        fl = floor_lvl.changes(a, b)
        if fl:
            print(f"floor_level: {min(v for _, v in fl):.1f}..{max(v for _, v in fl):.1f}, last {fl[-1][1]:.1f}")
        ft = [floor_t.at(ts[i]) for i in idx if floor_t.at(ts[i]) is not None]
        if ft:
            print(f"Floor temp: {min(ft):.0f}..{max(ft):.0f} F")

    # per local day
    print("\nPer local day: outdoor min/mean, 24h-avg, heat_today max, LR duty, den duty, true mean err, true min err, stage hours")
    day = defaultdict(list)
    for i, t in enumerate(ts):
        day[datetime.fromtimestamp(t, LOCAL).strftime("%m-%d")].append(i)
    ht = defaultdict(float)
    for t, v in heat_today:
        dt = datetime.fromtimestamp(t, LOCAL)
        if dt.hour == 0 and dt.minute < 5:
            continue
        k = dt.strftime("%m-%d")
        ht[k] = max(ht[k], v)
    for k, idx in sorted(day.items()):
        outs = [o for o in interp_at(outdoor, [ts[i] for i in idx]) if o is not None]
        o24 = [out24.at(ts[i]) for i in idx if out24.at(ts[i]) is not None]
        errs = [true_t[i] - sp.at(ts[i]) for i in idx if true_t[i] is not None and not mask[i]]
        duty = sum(calling.at(ts[i]) == "heating" for i in idx) / len(idx)
        dd = sum(den_calling.at(ts[i]) == "heating" for i in idx) / len(idx)
        st = Counter(stage.at(ts[i]) for i in idx)
        print(f"{k}: out {min(outs):5.1f}/{statistics.mean(outs):5.1f}  24h {statistics.mean(o24):5.1f}  "
              f"heat_today {ht.get(k, 0):4.1f}  LR {duty * 100:4.1f}%  den {dd * 100:4.1f}%  "
              f"err {statistics.mean(errs):+.2f} min {min(errs):+.2f}  "
              + " ".join(f"{s}:{c * STEP / 3600:.1f}" for s, c in st.most_common()))

    # true-temperature trace at 30-min resolution around active stages
    if "--trace" in sys.argv:
        for i in range(0, len(ts), 30):
            t = ts[i]
            print(f"{fmt(t)} sp {sp.at(t)} tek {tek.at(t)} true {true_t[i] and round(true_t[i], 2)} "
                  f"floor {floor_t.at(t)}/{floor_sp.at(t)} stage {stage.at(t)} hp {hp_mode.at(t)}/{hp_sp.at(t)} "
                  f"lvl {hp_level.at(t)} mhk {mhk.at(t)} call {calling.at(t)}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--trace"]
    d = args[0]
    splits = [args[i + 1] for i, a in enumerate(args) if a == "--split"]
    main(d, splits)
