"""Calibrate the simulator's RoomModel thermal parameters against field data.

Replays the RoomModel's floor / room / mass equations (simulator.py,
RoomModel.step) with the measured radiant calling state and outdoor
temperature, and fits parameters by Nelder-Mead (pure Python; numpy/scipy not
needed).  Optional structure beyond the simulator, to test it before adding
it there: a second (faster) mass node, a constant gain, a daytime solar term
and a floor-probe bias.

Usage (from the repo root):
    python3 tools/heat_stage_sim/calibrate_room.py \\
        --seg data/heat_stage/2026-11-28_2026-12-05 2026-11-29T14:30:00-05:00 2026-12-04T22:00:00-05:00 \\
        --seg data/heat_stage/2026-12-05_2026-12-11 <start> <end> \\
        --free s2f,Cm,h_m,Cm2,h_m2 [--fix Cr=6,...] [--trace]
    python3 tools/heat_stage_sim/calibrate_room.py --segfile tools/heat_stage_sim/calibration_segments.txt --free ...

Each --seg is a window with the heat pump off (its output is not observable).
Every segment gets its own starting floor and slow-mass offsets, which are
always fitted; the fast mass starts at the room temperature.  Defaults are
the simulator's current values (the second mass is off: h_m2=0).  Room error
is against the AirGradient anchored into the Tekmar frame
(field_eval.anchored_true_temp); floor error counts only what lies outside
the 1 F reading resolution.  Cost = room RMSE + 0.5 x floor RMSE.

See docs/heat_stage_sim_calibration_2026-12-05.md and its 2026-12-11 update.
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_eval as F  # noqa: E402

# Global parameters and the simulator's current values
DEFAULTS = dict(k_fr=1 / 0.6, Cf=20.0, Cr=6.0, s2f=0.95, gains=0.0, solar=0.0,
                Cm=130.0, h_m=7.0, Cm2=20.0, h_m2=0.0, probe=0.0)
STEPS = dict(k_fr=0.3, Cf=5, Cr=2, s2f=0.2, gains=1, solar=1, Cm=30, h_m=2, Cm2=5, h_m2=2, probe=0.5)
START = dict(gains=1.0, solar=2.0, h_m2=3.0, probe=1.0)   # where a parameter fixed at 0 starts when freed


class Segment:
    def __init__(self, d, a, b):
        E = lambda e: F.load(d, e)
        tek = F.Series(E("sensor.living_room_radiant_temperature"))
        ag = F.interp_series(E("sensor.i_9psl_temperature"))
        ftemp = F.Series(E("sensor.living_room_radiant_floor_temperature"))
        out = F.interp_series(E("sensor.gw3000b_outdoor_temperature"))
        call = F.Series(E("climate.living_room_radiant"), "hvac_action", numeric=False)
        self.label = f"{F.fmt(F.parse_ts(a))}->{F.fmt(F.parse_ts(b))}"
        self.ts = list(range(int(F.parse_ts(a)), int(F.parse_ts(b)), 60))
        self.room, _ = F.anchored_true_temp(tek, ag, self.ts)
        first = next(i for i, v in enumerate(self.room) if v is not None)
        self.ts, self.room = self.ts[first:], self.room[first:]
        self.out = F.interp_at(out, self.ts)
        self.calling = [call.at(t) == "heating" for t in self.ts]
        self.floor = [ftemp.at(t) for t in self.ts]
        self.hours = [((t - 5 * 3600) % 86400) / 3600 for t in self.ts]

    def run(self, p, f0, m0, trace=False):
        Tf, Tr = self.floor[0] + f0, self.room[0]
        Tm, Tm2 = Tr + m0, Tr
        fh = boost = cc = 0
        se_r = se_f = 0.0
        n, rows = 0, []
        lag = 1 - math.exp(-1 / 4)
        for i in range(len(self.ts)):
            c = self.calling[i]
            cc = cc + 1 if c else 0
            if cc > 15:
                boost = min(boost + 0.3, 30)
            elif not c:
                boost = max(boost - 1.0, 0)
            supply = min(140, 100 + (70 - self.out[i]) + boost)
            fh += ((p["s2f"] * (supply - Tf) if c else 0.0) - fh) * lag
            h = self.hours[i]
            sol = p["solar"] * math.sin(math.pi * (h - 7) / 10) if 7 <= h <= 17 else 0.0
            q1 = p["h_m"] * (Tr - Tm)
            q2 = p["h_m2"] * (Tr - Tm2)
            Tf += (fh - p["k_fr"] * (Tf - Tr)) / p["Cf"] / 60
            Tr += (p["k_fr"] * (Tf - Tr) - (Tr - self.out[i]) - q1 - q2 + p["gains"] + sol) / p["Cr"] / 60
            Tm += q1 / p["Cm"] / 60
            Tm2 += q2 / p["Cm2"] / 60
            probe = Tf + p["probe"] * fh / 10
            if self.room[i] is not None and self.out[i] is not None:
                se_r += (Tr - self.room[i]) ** 2
                ef = max(0.0, abs(probe - self.floor[i]) - 0.5)
                se_f += ef * ef
                n += 1
            if trace:
                rows.append((Tr, probe, Tm, Tm2))
        return rows if trace else (se_r, se_f, n)


def nelder_mead(f, x0, steps, iters):
    n = len(x0)
    pts = [x0] + [[x0[j] + (steps[j] if j == i else 0) for j in range(n)] for i in range(n)]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        c = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        xr = [c[j] + (c[j] - pts[-1][j]) for j in range(n)]
        fr = f(xr)
        if fr < vals[0]:
            xe = [c[j] + 2 * (c[j] - pts[-1][j]) for j in range(n)]
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = [c[j] + 0.5 * (pts[-1][j] - c[j]) for j in range(n)]
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0]] + [[pts[0][j] + 0.5 * (p[j] - pts[0][j]) for j in range(n)] for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]
    i = min(range(n + 1), key=lambda i: vals[i])
    return pts[i], vals[i]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seg", nargs=3, action="append", default=[], metavar=("DIR", "START", "END"))
    ap.add_argument("--segfile", help="file with one 'DIR START END' per line (# comments allowed)")
    ap.add_argument("--free", default="")
    ap.add_argument("--fix", default="")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--trace-every", type=int, default=180)
    args = ap.parse_args()
    if args.segfile:
        for line in open(args.segfile):
            line = line.split("#")[0].split()
            if line:
                args.seg.append(line)
    if not args.seg:
        ap.error("give --seg or --segfile")

    base = dict(DEFAULTS)
    for kv in filter(None, args.fix.split(",")):
        k, v = kv.split("=")
        base[k] = float(v)
    free = [k for k in args.free.split(",") if k]
    for k in free:
        if base[k] == 0.0:
            base[k] = START[k]
    segs = [Segment(*s) for s in args.seg]
    fit_mass0 = base["h_m"] > 0 or "h_m" in free

    def unpack(x):
        p = dict(base)
        for k, v in zip(free, x):
            p[k] = v
        rest = x[len(free):]
        offs = [(rest[2 * i], rest[2 * i + 1] if fit_mass0 else 0.0) for i in range(len(segs))]
        return p, offs

    def ok(p):
        return (p["k_fr"] > 0.05 and p["Cf"] > 1 and p["Cr"] > 0.3 and p["s2f"] >= 0 and p["Cm"] > 1
                and p["Cm2"] > 0.3 and p["h_m"] >= 0 and p["h_m2"] >= 0 and p["solar"] >= 0)

    def totals(x):
        p, offs = unpack(x)
        if not ok(p):
            return None
        sr = sf = n = 0
        per = []
        for s, (f0, m0) in zip(segs, offs):
            a, b, c = s.run(p, f0, m0)
            sr, sf, n = sr + a, sf + b, n + c
            per.append((math.sqrt(a / c), math.sqrt(b / c)))
        return math.sqrt(sr / n), math.sqrt(sf / n), per

    def cost(x):
        t = totals(x)
        return 1e9 if t is None else t[0] + 0.5 * t[1]

    x = [base[k] for k in free] + [0.0, 0.0] * len(segs)
    steps = [STEPS[k] for k in free] + [0.5, 1.0] * len(segs)
    for scale, iters in ((1, 900), (0.3, 900), (0.1, 700)):
        x, _ = nelder_mead(cost, x, [s * scale for s in steps], iters)
    p, offs = unpack(x)
    r, f, per = totals(x)
    print(f"free [{','.join(free)}] fix [{args.fix}]: room RMSE {r:.3f}  floor excess {f:.3f}")
    print("   " + " ".join(f"{k}={v:.3g}" for k, v in p.items()))
    tau_room = p["Cr"] / (p["k_fr"] + 1 + p["h_m"] + p["h_m2"])
    print(f"   floor tau {p['Cf'] / p['k_fr']:.1f} h, air tau {tau_room:.2f} h, "
          f"mass tau {p['Cm'] / p['h_m'] if p['h_m'] else float('inf'):.1f} h, "
          f"fast mass tau {p['Cm2'] / p['h_m2'] if p['h_m2'] else float('inf'):.2f} h")
    for s, (f0, m0), (rr, ff) in zip(segs, offs, per):
        print(f"   segment {s.label}: room {rr:.3f} floor {ff:.3f} (start floor {f0:+.2f}, slow mass {m0:+.2f})")
    if args.trace:
        for s, (f0, m0) in zip(segs, offs):
            rows = s.run(p, f0, m0, trace=True)
            for i in range(0, len(s.ts), args.trace_every):
                print(f"  {F.fmt(s.ts[i])} out {s.out[i]:5.1f} room {s.room[i]:6.2f} model {rows[i][0]:6.2f} | "
                      f"floor {s.floor[i]:3.0f} model {rows[i][1]:5.1f} | mass {rows[i][2]:5.1f} fast {rows[i][3]:5.1f}"
                      f" | call {sum(s.calling[i:i + args.trace_every]) / max(1, len(s.calling[i:i + args.trace_every])):.2f}")


if __name__ == "__main__":
    main()
