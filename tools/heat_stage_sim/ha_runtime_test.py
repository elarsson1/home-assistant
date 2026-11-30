"""Runtime test of the heat stage controller package in a real Home Assistant.

Boots Home Assistant in-process with packages/heat_stage_controller.yaml and
stand-in entities under the same entity IDs (generic thermostats for the
Mitsubishi heads and the tekmar air and floor entities, template sensors for
the room and outdoor readings), then drives the actual automation through the
revision 6 cases and checks the stage, heat pump and floor minimum after each
run. Time-based rules are exercised by back-dating the helper timestamps.

The simulator checks the logic; this checks that the YAML and its templates
do what the simulator does, in the Home Assistant version installed.

Needs a Home Assistant install, which is large; use a separate venv:
  python3 -m venv /tmp/havenv && /tmp/havenv/bin/pip install homeassistant
  /tmp/havenv/bin/python -I tools/heat_stage_sim/ha_runtime_test.py
It takes about four minutes (the heat pump script waits 5 s after each mode
change) and prints PASS/FAIL per check. Exit status 1 if anything fails.
"""
import asyncio
import logging
import os
import shutil
import sys
import tempfile
from datetime import timedelta

from homeassistant import bootstrap
from homeassistant.runner import RuntimeConfig
import homeassistant.util.dt as dt_util

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = os.path.join(HERE, "..", "..", "packages", "heat_stage_controller.yaml")
PROBLEMS = []

# The pip release of Home Assistant has no frontend, and without it bootstrap
# starts in recovery mode. Nothing here needs it.
bootstrap.CRITICAL_INTEGRATIONS = set()
_get_domains = bootstrap._get_domains
bootstrap._get_domains = lambda hass, config: {
    d for d in _get_domains(hass, config) if d not in ("frontend", "recovery_mode", "cloud")}

CONFIGURATION = """homeassistant:
  name: hsc-test
  unit_system: us_customary
  time_zone: America/Los_Angeles
  latitude: 47.6
  longitude: -122.3
  elevation: 0
  packages: !include_dir_named packages
logger:
  default: warning
"""


def rig_yaml():
    """Stand-in entities with the controller's entity IDs."""
    booleans, numbers, sensors, climates = [], [], [], []
    for zone in ("living_room", "den"):
        for suffix in ("", "_radiant", "_radiant_floor"):
            booleans.append(f"  heater_{zone}{suffix}:\n    name: heater {zone}{suffix}")
        for key, value in (("room", 64), ("hp", 63), ("floor", 78)):
            numbers.append(f"  t_{zone}_{key}:\n    name: t {zone} {key}\n    min: 0\n    max: 120\n"
                           f"    step: 0.5\n    initial: {value}\n    mode: box")
        for name, key in ((f"{zone}_radiant_temperature", "room"), (f"{zone}_hp_temp", "hp"),
                          (f"{zone}_floor_temp", "floor")):
            sensors.append(f"      - name: {name}\n        state: \"{{{{ states('input_number.t_{zone}_{key}') | float }}}}\"")
        for name, sensor, low, target, mode in ((zone, f"{zone}_hp_temp", 45, 62, "off"),
                                                (f"{zone}_radiant", f"{zone}_radiant_temperature", 45, 65, "heat"),
                                                (f"{zone}_radiant_floor", f"{zone}_floor_temp", 0, 0, "heat")):
            heater = "heater_" + name
            climates.append(f"  - platform: generic_thermostat\n    name: {name}\n    unique_id: {name}\n"
                            f"    heater: input_boolean.{heater}\n    target_sensor: sensor.{sensor}\n"
                            f"    min_temp: {low}\n    max_temp: 85\n    target_temp: {target}\n"
                            f"    initial_hvac_mode: \"{mode}\"\n    precision: 1.0\n    target_temp_step: 1")
    numbers.append("  t_outdoor:\n    name: t outdoor\n    min: -40\n    max: 120\n    step: 0.5\n"
                   "    initial: 32\n    mode: box")
    sensors.append("      - name: outside_gw3000b_outdoor_temp_24h_average\n"
                   "        state: \"{{ states('input_number.t_outdoor') | float }}\"")
    return ("input_boolean:\n" + "\n".join(booleans) + "\n\ninput_number:\n" + "\n".join(numbers)
            + "\n\ntemplate:\n  - sensor:\n" + "\n".join(sensors) + "\n\nclimate:\n" + "\n".join(climates) + "\n")


class Collect(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            PROBLEMS.append(f"{record.levelname} {record.name}: {record.getMessage()[:400]}")


async def main(config_dir):
    rc = RuntimeConfig(config_dir=config_dir, skip_pip=True, safe_mode=False, recovery_mode=False)
    hass = await bootstrap.async_setup_hass(rc)
    logging.getLogger().addHandler(Collect())
    await hass.async_start()
    await hass.async_block_till_done()

    async def call(domain, service, data, blocking=True):
        await hass.services.async_call(domain, service, data, blocking=blocking)

    async def settle():
        for _ in range(60):
            await hass.async_block_till_done()
            await asyncio.sleep(0.2)
            if not any(hass.states.get(e).state == "on" for e in
                       ("automation.heat_stage_controller", "script.hsc_set_heat_pump")):
                break
        await hass.async_block_till_done()

    async def setn(entity, value):
        await call("input_number", "set_value", {"entity_id": entity, "value": value})
        await settle()

    async def set_ago(entity, minutes):
        await call("input_datetime", "set_datetime",
                   {"entity_id": entity, "timestamp": (dt_util.now() - timedelta(minutes=minutes)).timestamp()})

    async def run():
        await call("automation", "trigger", {"entity_id": "automation.heat_stage_controller", "skip_condition": True})
        for _ in range(30):  # the heat pump script waits 5 s after a mode change
            await hass.async_block_till_done()
            await asyncio.sleep(0.2)
            if not any(hass.states.get(e).state == "on" for e in
                       ("automation.heat_stage_controller", "script.hsc_set_heat_pump")):
                break
        await asyncio.sleep(6)
        await hass.async_block_till_done()

    def st(zone="living_room"):
        hp = hass.states.get(f"climate.{zone}")
        fl = hass.states.get(f"climate.{zone}_radiant_floor")
        return dict(stage=hass.states.get(f"input_select.hsc_{zone}_stage").state,
                    hp_mode=hp.state, hp_sp=hp.attributes.get("temperature"),
                    floor_min=fl.attributes.get("temperature"),
                    trim=float(hass.states.get(f"input_number.hsc_{zone}_hp_trim").state),
                    integral=float(hass.states.get(f"input_number.hsc_{zone}_integral").state),
                    offset=float(hass.states.get(f"input_number.hsc_{zone}_hp_offset").state),
                    last_change=hass.states.get(f"input_datetime.hsc_{zone}_hp_last_change").state)

    results = []

    def check(name, cond, detail):
        results.append((name, bool(cond), detail))
        print(("PASS " if cond else "FAIL ") + name + " :: " + str(detail))

    async def stage(name, zone="living_room", minutes_ago=0):
        await call("input_select", "select_option", {"entity_id": f"input_select.hsc_{zone}_stage", "option": name})
        await set_ago(f"input_datetime.hsc_{zone}_stage_since", minutes_ago)

    lr = "living_room"
    # Common setup: enabled, setpoint 65, room 64 (1 F short), heat pump reads 63, floor 78, outdoor 32
    await call("input_boolean", "turn_on", {"entity_id": "input_boolean.hsc_living_room_enabled"})
    await setn(f"input_number.hsc_{lr}_hp_offset", -1.0)
    await setn(f"input_number.hsc_{lr}_floor_level", 79)
    await setn(f"input_number.hsc_{lr}_hp_trim", 0)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 600)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 1)

    # 1. boost -> assist: integrator at 60, room short. The stand-in heat pump
    # has just booted, so it cannot pass the 15-minute off time; start it in
    # heat mode (as when resting in freeze-risk weather).
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await call("climate", "set_temperature", {"entity_id": "climate.living_room", "temperature": 61})
    await stage("boost", minutes_ago=120)
    await setn(f"input_number.hsc_{lr}_integral", 60)
    await setn(f"input_number.hsc_{lr}_hp_trim", -2.5)
    await run()
    s = st()
    # setpoint 65 + offset (-1, frozen? not yet: learned this run in boost) + trim 0 + nudge 0.5
    check("boost->assist, heat pump at setpoint + offset + trim + nudge (65 - 1 + 0 + 0.5)", s["stage"] == "assist"
          and s["hp_mode"] == "heat" and s["hp_sp"] in (64, 65) and s["trim"] == 0 and s["floor_min"] == 79, s)
    check("boost->assist: change stamped", s["last_change"][:10] == dt_util.now().strftime("%Y-%m-%d"), s)

    # 2. In assist, room still short: rate limit holds the setpoint for 10 minutes
    first_sp = s["hp_sp"]
    await setn(f"input_number.hsc_{lr}_hp_trim", 1.6)   # would ask for 65 + (-1) + 1.6 + 0.5 = 66
    await run()
    s = st()
    check("assist: change within 10 minutes is held back", s["hp_sp"] == first_sp and s["stage"] == "assist", s)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("assist: change allowed after 10 minutes", s["hp_sp"] == 66 and s["trim"] > 1.6, s)

    # 3. Offset frozen in assist: heat pump reading far from offset does not move it
    off_before = s["offset"]
    await setn("input_number.t_living_room_hp", 65)  # reading - room = +1, vs offset -1
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("assist: offset frozen", s["offset"] == off_before, s)
    await setn("input_number.t_living_room_hp", 63)

    # 4. Room at setpoint 20+ minutes, trim still high: stays in assist (no taper)
    await setn("input_number.t_living_room_room", 65)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 30)
    await setn(f"input_number.hsc_{lr}_hp_trim", 0.5)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("assist: trim above taper_start_trim, no taper", s["stage"] == "assist" and s["hp_mode"] == "heat", s)

    # 4b. Trim at -1.2, still above taper_start_trim (-1.5): no taper
    await setn(f"input_number.hsc_{lr}_hp_trim", -1.2)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("assist: trim -1.2 is above taper_start_trim, no taper", s["stage"] == "assist" and s["hp_mode"] == "heat", s)

    # 5. Trim has fallen to -1.5: assist -> taper, first step on entry
    await setn(f"input_number.hsc_{lr}_hp_trim", -1.5)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    # taper_from = round(65 - 1 - 1.5) = 63, taper_to = round(65 - 1 - 2.5) = 62: first step on entry -> 62
    check("assist->taper, first step on entry", s["stage"] == "taper" and s["hp_sp"] == 62 and s["floor_min"] == 79, s)

    # 6. Room reads short in taper -> back to assist, trim kept
    await setn("input_number.t_living_room_room", 64)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("taper->assist on a short reading, trim kept", s["stage"] == "assist" and abs(s["trim"] - (-1.5)) < 0.2, s)

    # 7. Taper complete -> boost, heat pump off, integrator carry 30, level raised to floor
    await setn("input_number.t_living_room_room", 65)
    await setn(f"input_number.hsc_{lr}_hp_trim", -1.5)
    await stage("taper", minutes_ago=16)
    await run()
    s = st()
    check("taper->boost after its steps, heat pump off, carry 30", s["stage"] == "boost" and s["hp_mode"] == "off"
          and s["integral"] == 30, s)

    # 8. Recovery -> assist seeds the trim; 2 F short in taper goes to recovery
    await stage("taper", minutes_ago=1)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await setn("input_number.t_living_room_room", 63)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("taper->recovery on a 2 F gap", s["stage"] == "recovery" and s["hp_mode"] == "heat" and s["hp_sp"] == 63, s)
    await setn(f"input_number.hsc_{lr}_hp_trim", 1.7)
    await setn("input_number.t_living_room_room", 64)
    await stage("recovery", minutes_ago=20)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("recovery->assist, trim reset to assist_start_trim", s["stage"] == "assist" and s["trim"] == 0, s)

    # 9. Radiant off in taper turns the heat pump off
    await stage("taper", minutes_ago=1)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room_radiant", "hvac_mode": "off"})
    await run()
    s = st()
    check("radiant off in taper: heat pump off, stage radiant_only", s["stage"] == "radiant_only" and s["hp_mode"] == "off"
          and s["floor_min"] == 0, s)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room_radiant", "hvac_mode": "heat"})

    # 10. Freeze rest is rate limited too, turn-on is not
    await setn("input_number.t_outdoor", 10)
    await stage("radiant_only", minutes_ago=600)
    await setn(f"input_number.hsc_{lr}_integral", 0)
    await setn("input_number.t_living_room_room", 66)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "off"})
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 1)
    await run()
    s = st()
    check("freeze rest: heat pump turned on at setpoint - 3 + offset, not delayed", s["hp_mode"] == "heat"
          and s["hp_sp"] == 61 and s["stage"] == "radiant_only", s)
    await call("climate", "set_temperature", {"entity_id": "climate.living_room_radiant", "temperature": 67})
    await run()
    s = st()
    check("freeze rest: setpoint raise held back by the rate limit", s["hp_sp"] == 61, s)
    await set_ago(f"input_datetime.hsc_{lr}_hp_last_change", 11)
    await run()
    s = st()
    check("freeze rest: follows after 10 minutes", s["hp_sp"] == 63, s)

    # 10b. A last-change stamp in the future does not block changes
    await call("input_datetime", "set_datetime", {"entity_id": f"input_datetime.hsc_{lr}_hp_last_change",
               "timestamp": (dt_util.now() + timedelta(hours=6)).timestamp()})
    await call("climate", "set_temperature", {"entity_id": "climate.living_room_radiant", "temperature": 68})
    await settle()
    await run()
    s = st()
    check("future last-change stamp does not block a change (63 -> recovery 66)", s["hp_sp"] == 66, s)

    # 11. Den disabled throughout: untouched
    d = st("den")
    check("den disabled: untouched", d["hp_mode"] == "off" and d["floor_min"] == 0, d)

    await hass.async_stop()
    print("\nWarnings/errors logged:")
    for p in PROBLEMS:
        print("  ", p)
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    return all(r[1] for r in results)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as config_dir:
        os.makedirs(os.path.join(config_dir, "packages"))
        shutil.copy(PACKAGE, os.path.join(config_dir, "packages", "heat_stage_controller.yaml"))
        with open(os.path.join(config_dir, "packages", "rig.yaml"), "w") as handle:
            handle.write(rig_yaml())
        with open(os.path.join(config_dir, "configuration.yaml"), "w") as handle:
            handle.write(CONFIGURATION)
        sys.exit(0 if asyncio.run(main(config_dir)) else 1)
