# Heat stage controller simulator

Runs the heat stage controller from [`packages/heat_stage_controller.yaml`](../../packages/heat_stage_controller.yaml) against a simple model of the Living Room, so changes to the logic or the tunables can be tried before they are deployed. The results are written up in [`docs/heat_stage_controller_scenarios.md`](../../docs/heat_stage_controller_scenarios.md).

## Files

| File | What it holds |
| --- | --- |
| `simulator.py` | `HeatStageController` (steps 3 to 8 of the automation, revision 6.1, ported line by line; `revision="5.2"`, `"5.1"`, `"5"` and `"4.1"` run earlier logic, and `"6"` a simulated candidate that was never deployed), `RoomModel` (floor, room, tekmar 561, boiler supply, heat pump) and `simulate()` |
| `scenarios.py` | The ten scenarios in the doc (weather, setpoint schedule, internal gains), `this_week` (the forecast for the week of 2026-11-30), the four winter scenarios (`WINTER_SCENARIOS`) and `steady()` for constant conditions |
| `make_report.py` | Runs scenarios 1 to 10, writes the doc's charts to `docs/images/heat_stage_controller/` and per-minute CSVs to `output/`, and prints the tables quoted in the doc, including each revision against the one before, from 4.1 to 5.2. It runs revision 5.2, which those charts describe. |
| `heat_pump_eval.py` | Revision 5.2 against 6.1 for every scenario and a steady sweep, leading with what the controller sends the heat pump (setpoint changes, reversals, turn-ons), under four guesses at the head's own thermostat |
| `winter_report.py` | The four winter scenarios, 5.2 against 6.1 with the realistic head (`--ideal` for the plain one): stage timelines, steady-state numbers and the `rev61_*.png` charts |
| `realism_eval.py` | Revisions 5.2, 6.1 and the never-deployed 6 against a more realistic head (hass-kumo's °F/°C tables, a sensor offset that shifts while the head heats, MHK2 dropouts). Prints the comfort band first, the headline measure: the share of controlled time the room's true temperature is within ±1, ±1.5 and ±2 °F of setpoint (leaving out the fireplace and party scenarios and the settling after each setpoint change), then operating totals and dropouts |
| `ha_runtime_test.py` | Runs the package itself in a real Home Assistant with stand-in entities and checks stage changes, setpoints and the rate limit. Needs a Home Assistant install in its own venv (Python 3.14 for current releases); see the file's docstring |
| `control_structure.html`, `stage_machine.html` | Sources of the two diagrams in `docs/images/heat_stage_controller/`. Edit one, then take a 2× screenshot at its page size (1000 × 630 and 1120 × 690), for example `google-chrome --headless=new --force-device-scale-factor=2 --window-size=1120,690 --screenshot=stage_machine.png stage_machine.html` |

## Running it

From the repo root, with Python 3.9+ and matplotlib:

    python3 tools/heat_stage_sim/make_report.py              # charts, CSVs and tables
    python3 tools/heat_stage_sim/make_report.py --no-figures # CSVs and tables only

A full run takes under a minute. `output/` is ignored by git.

## Trying a change

Tunables and the revision are arguments to `simulate()`:

```python
import sys; sys.path.insert(0, "tools/heat_stage_sim")
from simulator import simulate
from scenarios import SCENARIOS

cold_front = SCENARIOS[0]
rows, stage_changes = simulate(
    cold_front.schedule, cold_front.minutes,
    tunables={"assist_start_degree_minutes": 45},   # any key in DEFAULT_TUNABLES
    revision="6.1",                                  # or "5.2", "5.1", "5", "4.1" ("6": never deployed)
)
for minute, old, new in stage_changes:
    print(cold_front.clock(minute), old, "->", new)
```

`heat_pump_model={"HEAT_PUMP_START_ERROR": 1.0, ...}` changes the room model's guess at the head's own thermostat, and turns on the optional realism (`MITSUBISHI_TABLE`, `HEATING_SENSOR_SHIFT`, `DROPOUTS`, `DROPOUT_BIAS`; all off by default); the Kumo entity does not report the head's real run state, so treat modeled compressor starts as a guess and setpoint changes as fact.

`mode="nudge_only"` drops the stored floor level (the floor minimum is built on the floor reading), and `mode="off"` disables the controller so the tekmar runs alone.

When the package logic changes, change `HeatStageController.run()` to match; it follows the automation's step numbers so the two can be read side by side. To keep an older revision runnable for comparison, guard the changed rules with `self.revision` and add its tunables to `REVISION_TUNABLES`.

## What the model is and is not

The controller part is exact. The room part is a three-node model with:
- floor, room air and building mass
- the tekmar's proportional air loop and its floor loop as observed
- the Navien outdoor reset and boost
- a heat pump on its own thermostat

On 2026-12-05 it was calibrated against a week of field data: `SUPPLY_TO_FLOOR` went from 0.7 to 0.95, and the mass node was added (see `docs/heat_stage_sim_calibration_2026-12-05.md`). The calibration is based on mild weather and a single heat-pump event, so timings are still approximate. It does not model the extra swing seen at the tekmar's own sensor, and it does not simulate the Den.

It was recalibrated on 2026-12-11 and again on 2026-12-18, when it was fitted to 19 days of field data as one continuous run (see `docs/heat_stage_sim_calibration_2026-12-18.md`). It now has:
- floor water that rises much less than the boiler supply (`FLOOR_WATER_*`);
- steady gains while the house is in use (`OCCUPIED_GAINS`, from a setpoint of 66 up);
- a fast mass (furnishings, about 0.7 h) and a very slow one (about 11 days), whose starting point matters;
- an integrating tekmar air loop.

Comfort, floor temperature and assist hours are close to the field. Assist runs are too few and too long, with too few setpoint changes.

Older models, passed as `heat_pump_model` (from `simulator`), each run row for row as before:
- `CALIBRATION_2026_12_11` runs the second calibration.
- `CALIBRATION_2026_12_05` runs the first calibration.
- `UNCALIBRATED_MODEL` runs the original two-node model.

`field_eval.py` summarizes pulled HA history. `field_episodes.py` lists its assist runs, audits each heat pump command against the controller's rule, and prints traces. `field_replay.py` runs the simulator on the field's weather and setpoints and compares the two. `calibrate_room.py` fits the room model to it, over the windows in `calibration_segments.txt`. `calibrate_weeks.py` replaces it: it fits whole weeks, or all of them joined, as one run. The retrieval itself is described in `docs/heat_stage_data_sources.md`. The model's assumptions are listed in the scenarios doc under "How the simulation works".
