"""Fit the simulator's RoomModel to whole weeks of field data, run continuously.

calibrate_room.py fits short heat-pump-off windows, each with its own starting
floor and mass temperature.  Those free starts hide errors in the steady heat
balance, so a model can fit every window and still need twice the heat over a
week.  Here each week is one run from a single start, driven by the measured
radiant calling state, outdoor temperature, setpoint and heat pump commands
(mode and setpoint; the head's own thermostat is the simulator's).

Usage, from the repo root:
    python3 tools/heat_stage_sim/calibrate_weeks.py --free s2f,cap,g_home,Qhp \\
        [--fix Cr=6,...] [--weeks 1,2,3] [--joined] [--test 2] [--iters 900]

Floor water = min(supply, cap + slope x (supply - 110)): cap is the water
temperature at 110 F supply; cap=140 slope=0 is the plain boiler supply.

--weeks are fitted, --test weeks are only predicted (with their own start
fitted).  Cost = room RMSE + 0.5 x floor RMSE outside the 1 F reading.
Also prints the mean error per period, where steady errors show.
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_eval as F  # noqa: E402
from calibrate_room import nelder_mead  # noqa: E402
from field_episodes import Data  # noqa: E402

BASE = "data/heat_stage/"
WEEKS = {
    1: ("2026-11-28_2026-12-05", "2026-11-29T14:30", "2026-12-05T02:15"),
    2: ("2026-12-05_2026-12-11", "2026-12-05T02:15", "2026-12-11T00:00"),
    3: ("2026-12-11_2026-12-18", "2026-12-11T00:00", "2026-12-18T17:00"),
}
PERIODS = [
    (1, "65 away", "2026-12-01T01:00", "2026-12-04T22:00"),
    (2, "65 away, mild", "2026-12-05T18:00", "2026-12-06T16:00"),
    (2, "70 mild", "2026-12-07T06:00", "2026-12-08T06:00"),
    (2, "70 at 46 F", "2026-12-08T12:00", "2026-12-11T08:00"),
    (3, "65 away", "2026-12-12T12:00", "2026-12-13T16:00"),
    (3, "70 warming", "2026-12-14T06:00", "2026-12-15T00:00"),
    (3, "70 at 60 F", "2026-12-15T00:00", "2026-12-16T04:00"),
    (3, "70 at 40 F", "2026-12-16T18:00", "2026-12-18T17:00"),
]
# The 2026-12-11 calibration, in this script's terms
DEFAULTS = dict(k_fr=1 / 0.6, Cf=20.0, Cr=6.0, s2f=0.90, cap=140.0, slope=0.0, Cm=225.0, h_m=5.35, Cm2=29.4, h_m2=40.5,
                house=10.0, g_home=0.0, g_away=0.0, g_eve=0.0, g_sun=0.0, Qhp=81.0, hoff=-1.5)
STEPS = dict(k_fr=0.3, Cf=4, Cr=2, s2f=0.2, cap=-12, slope=0.1, Cm=60, h_m=1.5, Cm2=8, h_m2=10, house=5,
             g_home=3, g_away=1, g_eve=3, g_sun=3, Qhp=-20, hoff=0.3)
LOW = dict(k_fr=0.2, Cf=3, Cr=1, s2f=0.1, cap=70, slope=0, Cm=10, h_m=0, Cm2=1, h_m2=0, house=0, g_home=-5, g_away=-5,
           g_eve=0, g_sun=0, Qhp=0, hoff=-4)


class Week:
    def __init__(self, n):
        d, a, b = WEEKS[n]
        self.n, D = n, Data(BASE + d)
        self.ts = list(range(int(F.parse_ts(a + ":00-05:00")), int(F.parse_ts(b + ":00-05:00")), 60))
        self.room, _ = F.anchored_true_temp(D.tek, D.ag, self.ts)
        out = F.interp_at(D.out, self.ts)
        self.floor = []
        rows, last_floor, last_sp = [], None, None
        for i, t in enumerate(self.ts):
            last_floor = D.floor.at(t) or last_floor
            last_sp = D.sp.at(t) or last_sp
            self.floor.append(last_floor)
            h = ((t - 5 * 3600) % 86400) / 3600
            heat = D.mode.at(t) == "heat"
            rows.append((D.call.at(t) == "heating", out[i], last_sp, last_sp >= 68,
                         1.0 if 16 <= h < 23 else 0.0, math.sin(math.pi * (h - 7) / 10) if 7 <= h <= 17 else 0.0,
                         D.hsp.at(t) if heat else None))
        self.rows = rows
        self.start = next(r for r in self.room if r is not None)

    @classmethod
    def joined(cls, numbers):
        """The weeks as one run with one start (their windows must adjoin)."""
        parts = [cls(n) for n in numbers]
        w = parts[0]
        w.n = "+".join(str(n) for n in numbers)
        for q in parts[1:]:
            k = (q.ts[0] - w.ts[0]) // 60
            assert k <= len(w.ts), "gap between weeks"
            for name in ("ts", "room", "floor", "rows"):
                setattr(w, name, getattr(w, name)[:k] + getattr(q, name))
        return w

    def run(self, p, f0, m0, full=False):
        Tr, Tf, Tm, Tm2 = self.start, self.floor[0] + f0, self.start + m0, self.start
        fh = boost = hp = 0.0
        cc, on, mod = 0, False, 0.6
        lag = 1 - math.exp(-1 / 4)
        k_fr, Cf, Cr, s2f, cap, slope = p["k_fr"], p["Cf"] * 60, p["Cr"] * 60, p["s2f"], p["cap"], p["slope"]
        Cm, h_m, Cm2, h_m2, house = p["Cm"] * 60, p["h_m"], p["Cm2"] * 60, p["h_m2"], p["house"]
        gh, ga, ge, gs, Q, hoff = p["g_home"], p["g_away"], p["g_eve"], p["g_sun"], p["Qhp"], p["hoff"]
        sr = sf = 0.0
        n, tr = 0, []
        for (c, To, sp, home, eve, sun, hsp), room, floor in zip(self.rows, self.room, self.floor):
            if c:
                cc += 1
                if cc > 15:
                    boost = min(boost + 0.3, 30)
                supply = min(140, 170 - To + boost)
                fh += (s2f * (min(supply, cap + slope * (supply - 110)) - Tf) - fh) * lag
            else:
                cc = 0
                boost = max(boost - 1.0, 0)
                fh -= fh * lag
            target = 0.0
            if hsp is not None:
                err = hsp - Tr - hoff
                if not on and err >= 0.5:
                    on, mod = True, 0.6
                elif on and err <= -1:
                    on = False
                if on:
                    mod = max(0.25, min(1, mod + 0.02 * err))
                    target = Q * max(0.25, min(1, mod + 0.3 * err))
            else:
                on = False
            hp += (target - hp) * lag
            q1, q2, qf = h_m * (Tr - Tm), h_m2 * (Tr - Tm2), k_fr * (Tf - Tr)
            g = (gh + ge * eve if home else ga) + gs * sun
            Tf += (fh - qf) / Cf
            Tr += (qf - (Tr - To) - q1 - q2 + hp + g) / Cr
            Tm += (q1 + (house * (sp - Tm) if sp > Tm else 0.0)) / Cm
            Tm2 += q2 / Cm2
            if room is not None:
                e, ef = Tr - room, max(0.0, abs(Tf - floor) - 0.5)
                sr += e * e
                sf += ef * ef
                n += 1
            if full:
                tr.append((Tr, Tf, Tm, hp))
        return tr if full else (sr, sf, n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--free", default="")
    ap.add_argument("--fix", default="")
    ap.add_argument("--weeks", default="1,2,3")
    ap.add_argument("--test", default="")
    ap.add_argument("--joined", action="store_true", help="fit the --weeks as one continuous run")
    ap.add_argument("--iters", type=int, default=900)
    args = ap.parse_args()
    base = dict(DEFAULTS)
    for kv in filter(None, args.fix.split(",")):
        k, v = kv.split("=")
        base[k] = float(v)
    free = [k for k in args.free.split(",") if k]
    numbers = [int(w) for w in args.weeks.split(",")]
    weeks = [Week.joined(numbers)] if args.joined else [Week(n) for n in numbers]
    tests = [Week(int(w)) for w in args.test.split(",") if w]

    def cost_of(p, x0s, ws):
        sr = sf = n = 0
        for w, (f0, m0) in zip(ws, x0s):
            a, b, c = w.run(p, f0, m0)
            sr, sf, n = sr + a, sf + b, n + c
        reg = sum((f0 / 2) ** 2 + (m0 / 3) ** 2 for f0, m0 in x0s) / len(x0s)
        return math.sqrt(sr / n), math.sqrt(sf / n), reg

    def fit(names, b, ws):
        def unpack(x):
            return dict(b, **dict(zip(names, x))), [tuple(x[len(names) + 2 * i:len(names) + 2 * i + 2]) for i in range(len(ws))]

        def cost(x):
            p, s = unpack(x)
            if any(p[k] < LOW[k] for k in names):
                return 1e6
            try:
                r, f, reg = cost_of(p, s, ws)
            except OverflowError:
                return 1e6
            return r + 0.5 * f + 0.02 * reg

        x = [b[k] for k in names] + [0.0, 0.0] * len(ws)
        steps = [STEPS[k] for k in names] + [0.5, 1.0] * len(ws)
        for scale in (1, 0.4, 0.15):
            x, v = nelder_mead(cost, x, [s * scale for s in steps], args.iters)
        return unpack(x)

    p, starts = fit(free, base, weeks)
    print(f"free [{args.free}] fix [{args.fix}] weeks {args.weeks} test {args.test or '-'}")
    print("  " + " ".join(f"{k}={v:.3g}" for k, v in p.items()))
    runs = list(zip(weeks, starts, ["fit "] * len(weeks)))
    if tests:
        runs += list(zip(tests, fit([], p, tests)[1], ["TEST"] * len(tests)))
    r, f, _ = cost_of(p, starts, weeks)
    print(f"  fitted weeks together: room RMSE {r:.3f} floor {f:.3f}")
    for w, s, tag in runs:
        a, b, c = w.run(p, *s)
        print(f"  {tag} week {w.n}: room RMSE {math.sqrt(a / c):.3f} floor {math.sqrt(b / c):.3f} (start floor {s[0]:+.2f} mass {s[1]:+.2f})")
        tr = w.run(p, *s, full=True)
        for wn, name, x, y in PERIODS:
            if str(wn) in str(w.n).split("+"):
                i, j = ((int(F.parse_ts(z + ":00-05:00")) - w.ts[0]) // 60 for z in (x, y))
                idx = [k for k in range(max(i, 0), min(j, len(tr))) if w.room[k] is not None]
                m = lambda g: sum(g(k) for k in idx) / len(idx)
                print(f"       {name:14s} room {m(lambda k: tr[k][0] - w.room[k]):+.2f}  floor {m(lambda k: tr[k][1] - w.floor[k]):+.2f}  hp {m(lambda k: tr[k][3]):.1f}")


if __name__ == "__main__":
    main()
