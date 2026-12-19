"""Runtime test of the heat stage controller package in a real Home Assistant.

Boots Home Assistant in-process with packages/heat_stage_controller.yaml and
stand-in entities under the same entity IDs (generic thermostats for the
Mitsubishi heads and the tekmar air and floor entities, template sensors for
the room and outdoor readings), then drives the actual automation through the
revision 6.1 to 6.3 cases and checks the stage, heat pump and floor minimum after each
run. Time-based rules are exercised by back-dating the helper timestamps.

The simulator checks the logic; this checks that the YAML and its templates
do what the simulator does, in the Home Assistant version installed.

Needs a Home Assistant install, which is large; use a separate venv:
  python3 -m venv /tmp/havenv && /tmp/havenv/bin/pip install homeassistant
  /tmp/havenv/bin/python -I tools/heat_stage_sim/ha_runtime_test.py
or run it in the official image (repo root as the current directory):
  docker run --rm -v "$PWD":/repo:ro --entrypoint python3 \\
      ghcr.io/home-assistant/home-assistant:2026.12.2 -I -u /repo/tools/heat_stage_sim/ha_runtime_test.py
The heat pump script's 5 s pause after a mode change is cut to 0.1 s in the
test's copy of the package; --real-delay keeps it. Prints PASS/FAIL per check.
Exit status 1 if anything fails.
"""
import asyncio
import logging
import os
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

    running = ("automation.heat_stage_controller", "script.hsc_set_stage",
               "script.hsc_set_heat_pump", "script.hsc_set_floor_minimum")

    async def settle(limit=60):
        """Wait until the controller and its scripts are idle, seen twice in a row.

        The count of running instances is the `current` attribute. An
        automation's state is no use here: `on` means enabled, not running.
        """
        end, quiet = asyncio.get_running_loop().time() + limit, 0
        while quiet < 2:
            if asyncio.get_running_loop().time() > end:
                raise TimeoutError("the controller is still running after %s s" % limit)
            await hass.async_block_till_done()
            quiet = 0 if any(hass.states.get(e).attributes.get("current", 0) for e in running) else quiet + 1
            await asyncio.sleep(0.05)

    async def setn(entity, value):
        await call("input_number", "set_value", {"entity_id": entity, "value": value})
        await settle()

    async def set_ago(entity, minutes):
        await call("input_datetime", "set_datetime",
                   {"entity_id": entity, "timestamp": (dt_util.now() - timedelta(minutes=minutes)).timestamp()})

    async def run():
        await call("automation", "trigger", {"entity_id": "automation.heat_stage_controller", "skip_condition": True})
        await settle()

    def st(zone="living_room"):
        hp = hass.states.get(f"climate.{zone}")
        fl = hass.states.get(f"climate.{zone}_radiant_floor")
        return dict(stage=hass.states.get(f"input_select.hsc_{zone}_stage").state,
                    hp_mode=hp.state, hp_sp=hp.attributes.get("temperature"),
                    floor_min=fl.attributes.get("temperature"),
                    level=float(hass.states.get(f"input_number.hsc_{zone}_hp_level").state),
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
    stamp = f"input_datetime.hsc_{lr}_hp_last_change"
    # Setup: zone enabled, setpoint 65, room 64 (1 F short), head reading 63,
    # floor 78, outdoor 32 (no freeze rest), learned offset -1 (= 63 - 64).
    await call("input_boolean", "turn_on", {"entity_id": "input_boolean.hsc_living_room_enabled"})
    await setn(f"input_number.hsc_{lr}_hp_offset", -1.0)
    await setn(f"input_number.hsc_{lr}_floor_level", 79)
    await setn(f"input_number.hsc_{lr}_hp_level", 60)
    await set_ago(stamp, 600)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 1)

    # 1. boost -> assist. The stand-in head has just booted, so it cannot pass
    # the 15-minute off time; start it in heat mode (as when resting).
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await call("climate", "set_temperature", {"entity_id": "climate.living_room", "temperature": 61})
    await stage("boost", minutes_ago=120)
    await setn(f"input_number.hsc_{lr}_integral", 60)
    await run()
    s = st()
    check("boost->assist: level seeded at head reading + gap - 0.5 (63 + 1 - 0.5)", s["stage"] == "assist"
          and s["level"] == 63.5 and s["floor_min"] == 79, s)
    check("boost->assist: setpoint level + nudge (63.5 + 0.5 = 64), change stamped", s["hp_mode"] == "heat"
          and s["hp_sp"] == 64 and s["last_change"][:10] == dt_util.now().strftime("%Y-%m-%d"), s)

    # 2. Rate limit and the window: a level of 66 asks for 66.5, clamped to the
    # head's reading + 2 = 65, and held back for 10 minutes.
    await setn(f"input_number.hsc_{lr}_hp_level", 66)
    await run()
    s = st()
    check("assist: change within 10 minutes is held back", s["hp_sp"] == 64 and s["stage"] == "assist", s)
    check("assist: level does not rise past the top of the window (anti-windup)", s["level"] == 66, s)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist: after 10 minutes, clamped to the head's reading + 2 (65)", s["hp_sp"] == 65, s)

    # 3. The window follows the head's reading
    await setn("input_number.t_living_room_hp", 64)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist: head reads 64, window top moves to 66", s["hp_sp"] == 66, s)
    await setn("input_number.t_living_room_hp", 63)

    # 4. Dropout: the head reports its internal sensor, 72 (expected 63 +/- 3:
    # untrusted). The level is re-seeded in that frame and nothing is learned.
    offset_before = st()["offset"]
    await setn("input_number.t_living_room_hp", 72)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("dropout: level re-seeded in the head's frame (72 + 1 - 0.5)", s["level"] == 72.5, s)
    check("dropout: setpoint 73, the head still heats on its internal sensor", s["hp_sp"] == 73, s)
    check("dropout: offset not learned from an untrusted reading", s["offset"] == offset_before, s)

    # 5. Reconnect: the head reads 63 again. The level is far outside the
    # window, so it is re-seeded (63.5) and the setpoint comes back to 64.
    await setn("input_number.t_living_room_hp", 63)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("reconnect: level re-seeded (63.5), setpoint back to 64", s["level"] == 63.5 and s["hp_sp"] == 64, s)

    # 5b. Room reads over: the setpoint steps down heat_pump_over_step (2 F)
    # from the level, within the window: 64 - 2 = 62
    await setn(f"input_number.hsc_{lr}_hp_level", 64)
    await setn("input_number.t_living_room_room", 66)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist, room over: setpoint level - 2 (62), the asymmetric P step", s["stage"] == "assist"
          and s["hp_sp"] == 62, s)
    await setn(f"input_number.hsc_{lr}_hp_level", 63.5)

    # 6. Room at setpoint for 30 minutes, level -0.5 from setpoint + offset (64):
    # not backed off enough, no taper
    await setn("input_number.t_living_room_room", 65)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 30)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist: level 63.5 is only 0.5 under setpoint + offset, no taper", s["stage"] == "assist", s)

    # 7. Level 62.4, 1.6 under setpoint + offset: assist -> taper, first step on
    # entry, from round(62.4) = 62 to the head's reading - 2 = 61
    await setn(f"input_number.hsc_{lr}_hp_level", 62.4)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist->taper, first step on entry (62 -> 61)", s["stage"] == "taper" and s["hp_sp"] == 61
          and s["floor_min"] == 79, s)

    # 8. Room reads short in taper: back to assist, level kept
    await setn("input_number.t_living_room_room", 64)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("taper->assist on a short reading, level kept", s["stage"] == "assist" and abs(s["level"] - 62.4) < 0.05, s)

    # 9. Taper complete: boost, heat pump off, integrator carry 30
    await setn("input_number.t_living_room_room", 65)
    await setn(f"input_number.hsc_{lr}_hp_level", 62.4)
    await stage("taper", minutes_ago=16)
    await run()
    s = st()
    check("taper->boost after its steps, heat pump off, carry 30", s["stage"] == "boost" and s["hp_mode"] == "off"
          and s["integral"] == 30, s)

    # 10. 2 F gap in taper: recovery, setpoint head reading + gap (63 + 2)
    await stage("taper", minutes_ago=1)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await setn("input_number.t_living_room_room", 63)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("taper->recovery: setpoint head reading + gap (65)", s["stage"] == "recovery" and s["hp_sp"] == 65, s)

    # 11. Recovery -> assist re-seeds the level
    await setn("input_number.t_living_room_room", 64)
    await stage("recovery", minutes_ago=20)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("recovery->assist: level re-seeded (63.5), setpoint 64", s["stage"] == "assist" and s["level"] == 63.5
          and s["hp_sp"] == 64, s)

    # 11b. Recovery with the room back at setpoint inside its 15 minutes: just
    # the gap (63 + 0), not reading + 2. The last change was 9.7 minutes ago:
    # with the half-minute slack it goes through.
    await stage("recovery", minutes_ago=5)
    await setn("input_number.t_living_room_room", 65)
    await set_ago(stamp, 9.7)
    await run()
    s = st()
    check("recovery, room at setpoint: head reading + gap (63 + 0); change allowed at 9.7 minutes",
          s["stage"] == "recovery" and s["hp_sp"] == 63, s)

    # 11c. The rate limit still holds at 9 minutes; at 11, reading short again
    # in recovery gets at least reading + 2 (65)
    await setn("input_number.t_living_room_room", 64)
    await set_ago(stamp, 9)
    await run()
    s = st()
    check("rate limit: change held back at 9 minutes", s["stage"] == "recovery" and s["hp_sp"] == 63, s)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("recovery, room 1 F short: at least head reading + 2 (65)", s["hp_sp"] == 65, s)

    # 11d. Taper with nothing left to step down (level at the bottom of the
    # window, 63 - 2 = 61): it still holds one step before boost
    await setn(f"input_number.hsc_{lr}_hp_level", 61)
    await setn("input_number.t_living_room_room", 65)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 30)
    await stage("taper", minutes_ago=5)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("taper with no step left: holds 61 for one step", s["stage"] == "taper" and s["hp_sp"] == 61, s)
    await stage("taper", minutes_ago=14.7)
    await run()
    s = st()
    check("taper->boost at 14.7 minutes in stage (half-minute slack)", s["stage"] == "boost"
          and s["hp_mode"] == "off", s)

    # 11e. Level at the bottom of the window with the head reading above
    # setpoint + offset. At setpoint the offset gate decides (63 - 64.05: no
    # taper); reading over, the bottom of the window is enough.
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await stage("assist", minutes_ago=60)
    await setn("input_number.t_living_room_hp", 65)
    await setn(f"input_number.hsc_{lr}_hp_level", 63)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist: level at the window bottom, room at setpoint: no taper", s["stage"] == "assist"
          and s["hp_sp"] == 63, s)
    await setn("input_number.t_living_room_hp", 66)
    await setn("input_number.t_living_room_room", 66)
    await setn(f"input_number.hsc_{lr}_hp_level", 64)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("assist: room reads over, level at the window bottom (64): taper", s["stage"] == "taper"
          and s["hp_sp"] == 64, s)
    await setn("input_number.t_living_room_hp", 63)
    await setn("input_number.t_living_room_room", 64)
    await setn(f"input_number.hsc_{lr}_hp_offset", -1.0)

    # 12. Recovery during a dropout: still relative to what the head reads (70 + 3)
    await stage("recovery", minutes_ago=1)
    await setn("input_number.t_living_room_room", 62)
    await setn("input_number.t_living_room_hp", 70)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("recovery in a dropout: setpoint head reading + gap (73)", s["stage"] == "recovery" and s["hp_sp"] == 73, s)
    await setn("input_number.t_living_room_hp", 63)
    await setn("input_number.t_living_room_room", 64)

    # 12b. A level left at 40 (a new helper on deploy) while already in assist
    # is far outside the window: re-seeded before the setpoint is built
    await stage("assist", minutes_ago=30)
    await setn(f"input_number.hsc_{lr}_hp_level", 40)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("deploy: level 40 in assist re-seeded (63.5), setpoint 64", s["level"] == 63.5 and s["hp_sp"] == 64, s)

    # 13. Radiant off in taper turns the heat pump off
    await stage("taper", minutes_ago=1)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room_radiant", "hvac_mode": "off"})
    await run()
    s = st()
    check("radiant off in taper: heat pump off, stage radiant_only", s["stage"] == "radiant_only" and s["hp_mode"] == "off"
          and s["floor_min"] == 0, s)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room_radiant", "hvac_mode": "heat"})

    # 14. Freeze rest at setpoint - 3, no offset; turning on is not delayed
    await setn("input_number.t_outdoor", 10)
    await stage("radiant_only", minutes_ago=600)
    await setn(f"input_number.hsc_{lr}_integral", 0)
    await setn("input_number.t_living_room_room", 66)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "off"})
    await set_ago(stamp, 1)
    await run()
    s = st()
    check("freeze rest: turned on at setpoint - 3 (62), not delayed", s["hp_mode"] == "heat" and s["hp_sp"] == 62
          and s["stage"] == "radiant_only", s)

    # 15. The rest setpoint does not move when the learned offset does
    await setn(f"input_number.hsc_{lr}_hp_offset", -2.5)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("freeze rest: constant when the offset moves", s["hp_sp"] == 62, s)
    await setn(f"input_number.hsc_{lr}_hp_offset", -1.0)

    # 16. A setpoint raise moves the rest, subject to the rate limit
    await set_ago(stamp, 1)
    await call("climate", "set_temperature", {"entity_id": "climate.living_room_radiant", "temperature": 67})
    await settle()
    await run()
    s = st()
    check("freeze rest: setpoint raise held back by the rate limit", s["hp_sp"] == 62, s)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("freeze rest: follows after 10 minutes (64)", s["hp_sp"] == 64, s)

    # 17. A last-change stamp in the future does not block a change
    await call("input_datetime", "set_datetime", {"entity_id": stamp,
               "timestamp": (dt_util.now() + timedelta(hours=6)).timestamp()})
    await call("climate", "set_temperature", {"entity_id": "climate.living_room_radiant", "temperature": 68})
    await settle()
    await run()
    s = st()
    check("future last-change stamp does not block a change (recovery 63 + 2 = 65)", s["stage"] == "recovery"
          and s["hp_sp"] == 65, s)

    # 18. Revision 6.3: the assist deadband is back at 0.5, plain rounding.
    # Head in heat at 64, room at setpoint (no nudge): a level of 64.4 holds
    # 64; 64.6 moves it to 65 (6.2's 0.75 would have held 64).
    await call("climate", "set_temperature", {"entity_id": "climate.living_room_radiant", "temperature": 65})
    await setn("input_number.t_outdoor", 32)
    await setn("input_number.t_living_room_room", 65)
    await setn("input_number.t_living_room_hp", 64)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "heat"})
    await call("climate", "set_temperature", {"entity_id": "climate.living_room", "temperature": 64})
    await stage("assist", minutes_ago=30)
    await set_ago(f"input_datetime.hsc_{lr}_last_short", 5)
    await setn(f"input_number.hsc_{lr}_hp_level", 64.4)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("plain rounding: level 64.4 holds the setpoint at 64", s["stage"] == "assist"
          and s["hp_sp"] == 64, s)
    await setn(f"input_number.hsc_{lr}_hp_level", 64.6)
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("plain rounding: level 64.6 moves it to 65", s["stage"] == "assist" and s["hp_sp"] == 65, s)

    # 18b. Runs about half a second apart with the room at setpoint: the level
    # change is then so small that Home Assistant once kept it as text
    # (-8.3e-05) and the run failed
    for _ in range(4):
        await asyncio.sleep(0.4)
        await run()
    s = st()
    errors = [p for p in PROBLEMS if "heat_stage_controller" in p]
    check("assist: runs half a second apart all complete", s["stage"] == "assist" and not errors, errors[:1] or s)

    # 19. Revision 6.2: outdoor reading missing. While the 24 h average is
    # missing the heat pump keeps its mode; after outdoor_missing_minutes it
    # rests. Radiant only, room at setpoint.
    outdoor = "sensor.outside_gw3000b_outdoor_temp_24h_average"
    await stage("radiant_only", minutes_ago=600)
    await setn(f"input_number.hsc_{lr}_integral", 0)
    await setn("input_number.t_living_room_room", 65)
    # 19a. Heat pump off (mild, 32 F), a blip: stays off
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "off"})
    await set_ago(stamp, 11)
    hass.states.async_set(outdoor, "unavailable")
    await run()
    s = st()
    check("outdoor blip, heat pump off: stays off", s["hp_mode"] == "off", s)
    # 19b. Freeze-risk weather (10 F): resting at 62; a blip: keeps resting
    await setn("input_number.t_outdoor", 10)
    await run()
    s = st()
    check("freeze rest before the blip (62)", s["hp_mode"] == "heat" and s["hp_sp"] == 62, s)
    hass.states.async_set(outdoor, "unavailable")
    await set_ago(stamp, 11)
    await run()
    s = st()
    check("outdoor blip, heat pump resting: keeps resting at 62", s["hp_mode"] == "heat" and s["hp_sp"] == 62, s)
    # 19c. Heat pump off, reading missing for 150 minutes: rests, as 6.1 did
    await setn("input_number.t_outdoor", 32)
    await run()
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "off"})
    await set_ago(stamp, 11)
    # (a changed state, so last_changed takes the back-dated timestamp)
    long_ago = dt_util.now() - timedelta(minutes=150)
    hass.states.async_set(outdoor, "unknown", timestamp=long_ago.timestamp())
    await hass.async_block_till_done()
    changed = hass.states.get(outdoor).last_changed
    await run()
    s = st()
    check("outdoor missing for 150 minutes, heat pump off: rests at 62 (last_changed %s)" % changed,
          s["hp_mode"] == "heat" and s["hp_sp"] == 62, s)
    await call("climate", "set_hvac_mode", {"entity_id": "climate.living_room", "hvac_mode": "off"})
    await setn("input_number.t_outdoor", 32)

    # 20. Den disabled throughout: untouched
    d = st("den")
    check("den disabled: untouched", d["hp_mode"] == "off" and d["floor_min"] == 0, d)

    errors = [p for p in PROBLEMS if "heat_stage_controller" in p]
    check("no controller errors logged", not errors, errors[:1])

    await hass.async_stop()
    print("\nWarnings/errors logged:")
    for p in PROBLEMS:
        print("  ", p)
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    return all(r[1] for r in results)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as config_dir:
        os.makedirs(os.path.join(config_dir, "packages"))
        with open(PACKAGE) as handle:
            package = handle.read()
        if "--real-delay" not in sys.argv:
            # The heat pump script's pause after a mode change; nothing here depends on its length
            assert package.count("- delay: 5\n") == 1
            package = package.replace("- delay: 5\n", "- delay: 0.1\n")
        with open(os.path.join(config_dir, "packages", "heat_stage_controller.yaml"), "w") as handle:
            handle.write(package)
        with open(os.path.join(config_dir, "packages", "rig.yaml"), "w") as handle:
            handle.write(rig_yaml())
        with open(os.path.join(config_dir, "configuration.yaml"), "w") as handle:
            handle.write(CONFIGURATION)
        sys.exit(0 if asyncio.run(main(config_dir)) else 1)
