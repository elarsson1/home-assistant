"""Winter scenarios for revision 6.1: a cold spell the radiant cannot carry, a
return from away into it, and returns from away in weather where the heat
pump should not be needed (mild) or should hand back to boost (boost).

For each scenario and revision it prints the stage timeline, per-day stage
hours, floor and heat pump behavior, and whether the controller left assist
when it should have, and writes a chart per scenario (one column per
revision: 5.2, 6.1, 6.2) to docs/images/heat_stage_controller/. The head is the
realistic one (hass-kumo's F/C table, and an MHK2 that reads up to 1 F
relatively colder while the head heats); --ideal uses the plain model.

Usage, from the repo root (matplotlib needed for the charts):
  python3 tools/heat_stage_sim/winter_report.py
  python3 tools/heat_stage_sim/winter_report.py --no-figures
  python3 tools/heat_stage_sim/winter_report.py --ideal
"""
import argparse
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from simulator import simulate, FLOOR_SENSOR_CAP  # noqa: E402
from scenarios import WINTER_SCENARIOS, HOUR  # noqa: E402
from heat_pump_eval import heat_pump_metrics  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
FIGURE_DIR = os.path.join(REPO, "docs", "images", "heat_stage_controller")
REVISIONS = ("5.2", "6.1", "6.2")
REALISTIC = dict(MITSUBISHI_TABLE=True, HEATING_SENSOR_SHIFT=-1.0)
STAGES = ("radiant_only", "release", "boost", "assist", "taper", "recovery")
STAGE_COLORS = {"radiant_only": "#c9c8c2", "release": "#9b6bd3", "boost": "#2a78d6", "assist": "#e8743b",
                "taper": "#f2b134", "recovery": "#1fa67a"}
INK, QUIET, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"


def clock(scenario, minute):
    total = int(scenario.start_hour * HOUR + minute)
    return f"d{total // (24 * HOUR)} {(total // 60) % 24:02d}:{total % 60:02d}"


def stage_hours_by_day(rows):
    days = {}
    for r in rows:
        d = r["minute"] // (24 * HOUR)
        days.setdefault(d, {s: 0 for s in STAGES})[r["stage"]] += 1 / 60
    return days


def last_minute_in(rows, stages):
    found = [r["minute"] for r in rows if r["stage"] in stages]
    return found[-1] if found else None


def window_stats(rows, start, end):
    """Steady-state numbers over minutes [start, end)."""
    w = [r for r in rows if start <= r["minute"] < end]
    hours = len(w) / 60
    changes = sum(1 for a, b in zip(w, w[1:]) if a["heat_pump_mode"] == "heat" and b["heat_pump_mode"] == "heat"
                  and a["heat_pump_setpoint"] != b["heat_pump_setpoint"])
    starts = sum(1 for a, b in zip(w, w[1:]) if b["heat_pump_running"] and not a["heat_pump_running"])
    outputs = [r["heat_pump_output_pct"] for r in w]
    return dict(
        stages={s: sum(r["stage"] == s for r in w) / len(w) for s in STAGES if any(r["stage"] == s for r in w)},
        floor_at_cap=sum(r["floor_true"] >= FLOOR_SENSOR_CAP - 1 for r in w) / len(w),
        floor_minimum=sorted({r["floor_minimum"] for r in w}),
        hp_output_mean=statistics.mean(outputs), hp_output_p10=sorted(outputs)[len(outputs) // 10],
        hp_output_p90=sorted(outputs)[len(outputs) * 9 // 10],
        hp_setpoint_changes_per_hour=changes / hours, compressor_starts_per_hour=starts / hours,
        turn_ons=sum(a["heat_pump_mode"] == "off" and b["heat_pump_mode"] == "heat" for a, b in zip(w, w[1:])),
        reads_short=sum(r["setpoint"] - r["room_reading"] >= 1 for r in w) / len(w),
        reads_over=sum(r["room_reading"] - r["setpoint"] >= 1 for r in w) / len(w),
        mean_error=statistics.mean(r["room_true"] - r["setpoint"] for r in w),
    )


def report(scenario, revision, rows, changes):
    m = heat_pump_metrics(rows, changes)
    print(f"\n--- {scenario.key}, revision {revision} ---")
    print(f"reads short {m['reads_short']:.0%}, over {m['reads_over']:.0%}, 2 F short {m['two_short']:.0%}, "
          f"mean {m['mean']:+.2f} F | heat pump: {m['turn_ons']} turn-ons, {m['changes_per_hour']:.1f} setpoint "
          f"changes/h (shortest gap {m['shortest_gap']} min), {m['reversals_per_hour']:.1f} reversals/h, "
          f"modeled {m['compressor_starts_per_hour']:.2f} starts/h (median run {m['median_run']:.0f} min), "
          f"{m['full_load_hours']:.1f} full-load h")
    timeline = " → ".join(f"{clock(scenario, t)} {new}" for t, _, new in changes)
    print(f"stage changes ({len(changes)}): {timeline if len(changes) <= 40 else timeline[:1500] + ' ...'}")
    for day, hours in stage_hours_by_day(rows).items():
        print(f"  day {day}: " + ", ".join(f"{s} {h:.1f} h" for s, h in hours.items() if h > 0))
    for stages in (("assist", "taper"), ("recovery",), ("boost",)):
        last = last_minute_in(rows, stages)
        print(f"  last in {'/'.join(stages)}: {clock(scenario, last) if last is not None else 'never'}")
    print(f"  final stage: {rows[-1]['stage']}")
    return m


def plot(plt, scenario, runs, path):
    fig, axes = plt.subplots(3, len(REVISIONS), figsize=(7.5 * len(REVISIONS), 8.2), sharex=True, sharey="row",
                             gridspec_kw=dict(height_ratios=[1.2, 1, 1]))
    for col, revision in enumerate(REVISIONS):
        rows, _ = runs[revision]
        hours = [r["minute"] / 60 for r in rows]
        room_ax, floor_ax, hp_ax = axes[:, col]
        for ax in axes[:, col]:
            start = 0
            for i in range(1, len(rows) + 1):
                if i == len(rows) or rows[i]["stage"] != rows[start]["stage"]:
                    ax.axvspan(start / 60, i / 60, color=STAGE_COLORS[rows[start]["stage"]], alpha=0.16, lw=0)
                    start = i
            ax.grid(color=GRID, lw=0.6)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
        room_ax.step(hours, [r["setpoint"] for r in rows], where="post", color=QUIET, lw=1, ls="--", label="setpoint")
        room_ax.step(hours, [r["room_reading"] for r in rows], where="post", color="#9aa0a6", lw=0.8, label="tekmar reading")
        room_ax.plot(hours, [r["room_true"] for r in rows], color=INK, lw=1.2, label="room (true)")
        outdoor_ax = room_ax.twinx()
        outdoor_ax.plot(hours, [r["outdoor"] for r in rows], color="#6aa7d8", lw=0.9, alpha=0.8)
        outdoor_ax.set_ylim(10, 70)
        outdoor_ax.tick_params(labelsize=7, colors="#6aa7d8")
        if col == 1:
            outdoor_ax.set_ylabel("outdoor °F", color="#6aa7d8", fontsize=8)
        else:
            outdoor_ax.set_yticklabels([])
        floor_ax.plot(hours, [r["floor_true"] for r in rows], color=INK, lw=1.2, label="floor")
        floor_ax.step(hours, [r["floor_minimum"] if r["floor_minimum"] > 0 else float("nan") for r in rows],
                      where="post", color=STAGE_COLORS["boost"], lw=1.2, label="floor minimum")
        floor_ax.axhline(FLOOR_SENSOR_CAP, color="#c0392b", lw=0.8, ls=":")
        hp_ax.fill_between(hours, [r["heat_pump_output_pct"] for r in rows], color=STAGE_COLORS["assist"],
                           alpha=0.55, lw=0, label="heat pump output %")
        sp_ax = hp_ax.twinx()
        sp_ax.step(hours, [(r["heat_pump_setpoint"] - r["setpoint"]) if r["heat_pump_mode"] == "heat" else float("nan")
                           for r in rows], where="post", color=INK, lw=0.9)
        sp_ax.set_ylim(-7, 4)
        sp_ax.tick_params(labelsize=7)
        if col == 1:
            sp_ax.set_ylabel("heat pump setpoint\n− room setpoint °F", fontsize=8)
        else:
            sp_ax.set_yticklabels([])
        m = heat_pump_metrics(*runs[revision])
        room_ax.set_title(f"Revision {revision}: {m['turn_ons']} turn-ons, {m['changes_per_hour']:.1f} setpoint "
                          f"changes/h, {m['compressor_starts_per_hour']:.2f} modeled starts/h, "
                          f"reads short {m['reads_short']:.0%}", fontsize=9.5, loc="left", color=INK)
        hp_ax.set_xlabel("hours from start", fontsize=8)
        for x, label in scenario.events:
            room_ax.axvline(x / 60, color=QUIET, lw=0.8)
            room_ax.text(x / 60 + 0.5, 70.6, label, fontsize=7.5, color=QUIET)
    axes[0, 0].set_ylim(57, 71.5)
    axes[1, 0].set_ylim(60, 88)
    axes[2, 0].set_ylim(0, 105)
    axes[0, 0].set_ylabel("room °F", fontsize=8)
    axes[1, 0].set_ylabel("floor °F", fontsize=8)
    axes[2, 0].set_ylabel("heat pump output %", fontsize=8)
    axes[0, 0].legend(fontsize=7, loc="lower right", frameon=False)
    axes[1, 0].legend(fontsize=7, loc="lower right", frameon=False)
    handles = [plt.Rectangle((0, 0), 1, 1, color=STAGE_COLORS[s], alpha=0.5) for s in STAGES]
    fig.legend(handles, [s.replace("_", " ") for s in STAGES], loc="upper right", ncol=6, fontsize=8, frameon=False)
    fig.suptitle(scenario.description, x=0.01, ha="left", fontsize=10.5, color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-figures", action="store_true")
    parser.add_argument("--ideal", action="store_true", help="plain head model instead of the realistic one")
    args = parser.parse_args()
    plt = None
    if not args.no_figures:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        os.makedirs(FIGURE_DIR, exist_ok=True)
    for scenario in WINTER_SCENARIOS:
        runs = {}
        for revision in REVISIONS:
            rows, changes = simulate(scenario.schedule, scenario.minutes, warmup_minutes=scenario.warmup_minutes,
                                     revision=revision, heat_pump_model=None if args.ideal else REALISTIC)
            runs[revision] = (rows, changes)
            report(scenario, revision, rows, changes)
            if scenario.key in ("cold_spell", "cold_return"):
                start = scenario.minutes - 48 * HOUR
                w = window_stats(rows, start, scenario.minutes)
                print(f"  last 48 h: stages {', '.join(f'{s} {v:.0%}' for s, v in w['stages'].items())}; floor "
                      f"within 1 F of the cap {w['floor_at_cap']:.0%}, floor minimum {w['floor_minimum']}; heat pump "
                      f"output mean {w['hp_output_mean']:.0f}% (10-90%: {w['hp_output_p10']}-{w['hp_output_p90']}%), "
                      f"{w['hp_setpoint_changes_per_hour']:.1f} setpoint changes/h, "
                      f"{w['compressor_starts_per_hour']:.2f} modeled starts/h, {w['turn_ons']} turn-ons; "
                      f"reads short {w['reads_short']:.0%}, over {w['reads_over']:.0%}, mean {w['mean_error']:+.2f} F")
        if plt:
            path = os.path.join(FIGURE_DIR, f"rev61_{scenario.key}.png")
            plot(plt, scenario, runs, path)
            print(f"  chart: {os.path.relpath(path, REPO)}")


if __name__ == "__main__":
    main()
