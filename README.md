# SwitchBot Vacuum for Home Assistant

Custom [HACS](https://hacs.xyz/) integration for SwitchBot robot vacuums (S10, K10+ and K10+ Pro Combo) in Home Assistant.

## Why this exists

The official [SwitchBot Cloud integration](https://www.home-assistant.io/integrations/switchbot_cloud/#vacuums) provides basic vacuum controls. This custom integration uses internal cloud APIs, reverse-engineered from the mobile app, to add room-specific cleaning and automatic room name discovery.

## Features

- **Vacuum entity** with full state reporting (cleaning, docked, paused, returning, idle)
- **Error detection (S10)** — an error sensor with specific error types and a problem binary sensor for automations. K10+ error reporting is not implemented; see the model support table below.
- **Room sensor entities** — one per room discovered from the vacuum's map
- **Room-aware cleaning** — clean specific rooms by name or ID. S10 supports mode, suction, water level, passes, and order; K10+ EU supports vacuum/mop mode, suction, passes, and order. The Combo also supports room selection using its private cloud connection. K10+ uses a disposable wipe with no water tank or pump.
- **Automatic room discovery** — room names are downloaded from the vacuum's cloud map every 24 hours
- **Multi-device support** — if your account has multiple SwitchBot vacuums, the config flow lets you pick which one to add
- **Force refresh service** — manually re-download room data and device status on demand

## Model support

Available features depend on the vacuum model and region.

| Capability | S10 | K10+ (EU) |
|------------|-----|-----------|
| Account email/password setup and device selection | Supported | Supported; no manual token capture required |
| Vacuum activity and battery | Supported | Supported |
| Specific error types and problem detection | Supported | Not implemented; do not rely on these sensors for K10+ fault automations |
| Room sensors with names from the map | Supported | Supported |
| `clean_rooms` by name or ID | Supported | Supported |
| Room command mode and suction overrides | Supported | Vacuum or mop; four suction levels |
| Water output | Supported | Not applicable: disposable wipe, no water tank or pump |
| Empty dustbin button | — | Supported while docked |
| Cleaning mode select | — | Vacuum/mop; selecting a mode does not start cleaning |
| Room command passes and order | Supported | One or two passes; optional room order |
| Automatic map refresh every 24 hours | Supported | Supported |
| Multiple vacuums on one account | Supported | Supported |
| `force_refresh` for status and rooms | Supported | Supported |

K10+ room cleaning is currently limited to the EU region. K10+ Pro room cleaning is not supported. Combo support is described below.

### Tested setup

K10+ support was tested with a **SwitchBot Mini Robot Vacuum K10+ (EU)** in **Home Assistant Container (Docker) 2026.10.1**. The installation included a separate battery compatibility patch required for Home Assistant 2026.8+.

Verified through Home Assistant: email/password login and reauthentication after a password change, room discovery, device status and battery, starting a selected room with one pass, pausing, changing suction from max to quiet, quiet room cleaning, and emptying the dustbin.

Mop mode, two passes, multi-room cleaning order, multiple physical vacuums, and long-running automatic refresh have not yet been verified on hardware. Other K10+ regions and K10+ Pro have not been tested.

## Installation

### HACS (recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu → **Custom repositories**
3. Add `https://github.com/jaco/switchbot-vacuum` with category **Integration**
4. Search for "SwitchBot Vacuum" and install
5. Restart Home Assistant

### Manual

Copy `custom_components/switchbot_vacuum/` to your Home Assistant `config/custom_components/` directory and restart.

## Configuration

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **SwitchBot Vacuum**
3. Enter your SwitchBot account email and password
4. If multiple vacuums are found, select the one to add

You can add the integration multiple times for multiple vacuums.

If you change your SwitchBot password, open the integration entry menu and select **Reconfigure** to enter the current password. Authentication failures also offer a reauthentication form. Both flows keep the existing device and entities, and check that the same vacuum is still present in the account.

## Screenshots

| Device & room entities | Clean rooms service | Room sensor detail |
|---|---|---|
| ![Device entities](screenshots/device-entities.png) | ![Clean rooms service](screenshots/clean-rooms-service.png) | ![Room sensor detail](screenshots/room-sensor-detail.png) |

## Entities

### Vacuum

The main entity (`vacuum.switchbot_vacuum`) provides:

| Feature | Description |
|---------|-------------|
| **State** | idle, cleaning, docked, paused, returning |
| **Battery** | Current battery percentage |
| **Fan speed** | quiet, standard, strong, max |
| **Start** | Start full cleaning |
| **Stop / Pause** | Stop or pause current cleaning |
| **Return to base** | Send vacuum to charging station |

#### Extra attributes

The vacuum entity exposes additional attributes you can use in automations and templates. Water and cleaning-summary attributes below describe S10. K10+ exposes the actual `clean_type` (`sweep` or `mop`), `mopping_pad_installed`, rooms and a default pass count, not the last room command's pass count:

| Attribute | Example | Description |
|-----------|---------|-------------|
| `water_level` | `1` | Current water output level (1–3) |
| `clean_type` | `sweep_mop` | Current mode: `sweep`, `mop`, or `sweep_mop` |
| `times` | `1` | Number of cleaning passes |
| `last_clean_area` | `45` | Area cleaned in last session (m²) |
| `last_clean_time` | `30` | Duration of last session (minutes) |
| `rooms` | `{"ROOM_013": "Kitchen", ...}` | All known rooms with IDs and names |

**Reading attributes in templates:**

```yaml
# Get battery level
{{ state_attr('vacuum.switchbot_vacuum', 'battery_level') }}

# Get current clean type
{{ state_attr('vacuum.switchbot_vacuum', 'clean_type') }}

# Get last cleaned area
{{ state_attr('vacuum.switchbot_vacuum', 'last_clean_area') }} m²

# List all room names
{% for id, name in state_attr('vacuum.switchbot_vacuum', 'rooms').items() %}
  {{ name }} ({{ id }})
{% endfor %}
```

### Error & problem detection

| Entity | Type | Description |
|--------|------|-------------|
| `binary_sensor.*.problem` | Problem | ON when any error is active — simplest automation trigger |
| `sensor.*.error` | Sensor | Current error type as a string (e.g. `stuck`, `clean_water_tank_empty`) or `none` |

The following mappings apply to S10. K10+ currently supplies a fixed zero error code, so its error/problem entities do not provide reliable fault detection.

The S10 error sensor state is one of:

| State | Error code | Description |
|-------|-----------|-------------|
| `none` | 0 | No error |
| `stuck` | 2000 | Robot is stuck |
| `wheel_stuck` | 2001 | Wheel stuck or suspended |
| `side_brush_stuck` | 2002 | Side brush tangled |
| `main_brush_stuck` | 2003 | Main brush/roller tangled |
| `bumper_stuck` | 2004 | Bumper stuck — check for debris |
| `dust_bin_missing` | 2005 | Dust bin not installed |
| `filter_clogged` | 2006 | Filter needs cleaning |
| `cliff_sensor_error` | 2007 | Cliff/drop sensor error |
| `low_battery` | 2008 | Battery too low to continue |
| `charging_error` | 2009 | Cannot charge — check dock contacts |
| `internal_error` | 2010 | Internal system error |
| `laser_sensor_error` | 2011 | LDS/laser sensor error |
| `path_blocked` | 2012 | Navigation error — cannot find path |
| `clean_water_tank_empty` | 2728 | Clean water tank empty |
| `dirty_water_tank_full` | 2739 | Dirty water tank full |
| `dirty_water_tank_removed` | 2740 | Dirty water tank removed |
| `fault` | — | Work status is fault but no specific error code |
| `error_XXXX` | XXXX | Unknown code (logged as warning for discovery) |

Both entities expose `error_code` (raw integer) and `error_type`/`error_description` as extra attributes.

### Room sensors

Each room discovered from the vacuum's map gets a sensor entity (e.g. `sensor.kitchen`, `sensor.bedroom`). The sensor value is the room name, and the `room_id` attribute contains the internal ID (S10: e.g. `ROOM_013`; K10+: e.g. `room1`).

```yaml
# Get room ID for use in clean_rooms service
{{ state_attr('sensor.kitchen', 'room_id') }}
```

## Services

### `switchbot_vacuum.clean_rooms`

Clean specific rooms by name or ID. The example and mode/suction/water defaults below apply to S10. For K10+ EU, the same service also accepts `mode` (`sweep` or `mop`) and `fan_level` (1–4), as shown in the K10+ section. Water settings and simultaneous sweep/mop do not apply to this hardware.

```yaml
service: switchbot_vacuum.clean_rooms
target:
  entity_id: vacuum.switchbot_vacuum
data:
  rooms:
    - "Kitchen"
    - "Bedroom"
    - "ROOM_003"
  mode: "mop"
  fan_level: 2
  water_level: 2
  times: 1
  force_order: true
```

| Parameter | Required | Default | Values |
|-----------|----------|---------|--------|
| `rooms` | yes | — | List of room names or IDs (can mix) |
| `mode` | no | S10: `sweep_mop`; K10+: current mode | `sweep`, `mop`; `sweep_mop` is S10 only |
| `fan_level` | no | S10: `1`; K10+: each room's app setting | 1 (quiet), 2 (standard), 3 (strong), 4 (max) |
| `water_level` | no | S10: `1` | S10 only: 1 (low), 2 (medium), 3 (high); omit for K10+ |
| `times` | no | `1` | 1 or 2 passes |
| `force_order` | no | `true` | Clean rooms in the specified order |

### `switchbot_vacuum.force_refresh`

Force an immediate refresh of device status and room data from the vacuum's cloud map.

```yaml
service: switchbot_vacuum.force_refresh
target:
  entity_id: vacuum.switchbot_vacuum
```

## Automation examples

### Mop the kitchen every day at 10:00

```yaml
automation:
  - alias: "Daily kitchen mop"
    trigger:
      - platform: time
        at: "10:00:00"
    action:
      - service: switchbot_vacuum.clean_rooms
        target:
          entity_id: vacuum.switchbot_vacuum
        data:
          rooms:
            - "Kitchen"
          mode: "mop"
          water_level: 2
```

### Notify when water tank is empty

```yaml
automation:
  - alias: "S10 water tank empty"
    trigger:
      - platform: state
        entity_id: sensor.floor_cleaning_robot_s10_error
        to: "clean_water_tank_empty"
    action:
      - service: notify.mobile_app
        data:
          title: "SwitchBot S10"
          message: "Clean water tank is empty — refill to continue cleaning"
```

### Notify on any problem

```yaml
automation:
  - alias: "S10 any problem"
    trigger:
      - platform: state
        entity_id: binary_sensor.floor_cleaning_robot_s10_problem
        to: "on"
    action:
      - service: notify.mobile_app
        data:
          title: "SwitchBot S10 problem"
          message: >
            Error: {{ state_attr('sensor.floor_cleaning_robot_s10_error', 'error_description') }}
            (code {{ state_attr('sensor.floor_cleaning_robot_s10_error', 'error_code') }})
```

### Full clean when everyone leaves

```yaml
automation:
  - alias: "Clean when away"
    trigger:
      - platform: state
        entity_id: group.family
        to: "not_home"
    action:
      - service: vacuum.start
        target:
          entity_id: vacuum.switchbot_vacuum
```

## K10+ rooms (EU region)

Room names and numeric IDs are read from the vacuum's current cloud map. Creating cleaning schedules is not required. Use `switchbot_vacuum.force_refresh` to refresh the map and room sensors.

Use the existing `switchbot_vacuum.clean_rooms` service for K10+ room cleaning:

```yaml
action: switchbot_vacuum.clean_rooms
target:
  entity_id: vacuum.switchbot_vacuum
data:
  rooms:
    - "Entry"
  mode: sweep
  fan_level: 1
  times: 1
  force_order: true
```

The action accepts room names, numeric IDs as strings, and legacy IDs such as `room1`. It supports one or two passes. Omit `fan_level` to keep each room's app settings, or supply 1–4 to override only the selected rooms for this request. Omit `mode` to keep the current device mode, or choose `sweep` / `mop`. Unknown rooms, `water_level`, and `sweep_mop` are rejected. A failed K10+ room command never falls back to whole-house cleaning.

### K10+ controls

The device also exposes a **Cleaning mode** select (`vacuum`, `mop`) and an **Empty dustbin** button. Entity IDs are generated by Home Assistant and can be found on the device page.

- Install the mop plate with its cleaning sheet before selecting `mop`; remove it before selecting `vacuum`. K10+ cannot vacuum and mop simultaneously. [SwitchBot's hardware guidance](https://support.switch-bot.com/hc/en-us/articles/14215810297879-Can-SwitchBot-Mini-Robot-Vacuum-K10-K10-Pro-K11-K11-Pro-Simultaneously-Vacuum-and-Mop).
- Changing the select sets the mode without starting cleaning. Pause an active task before changing modes. Room cleaning waits for the new mode to be confirmed before starting.
- Use the standard `vacuum.set_fan_speed` action with `quiet`, `standard`, `strong`, or `max` to set device suction. Room commands have their own `fan_level` override; when omitted, app room settings are retained.
- Press **Empty dustbin** while docked to collect dust into the base. The command is sent once and the robot's reply is checked.
- Mode and mop-plate state are refreshed with each status update. If that read fails, these extra controls become unavailable while basic vacuum status can continue through SwitchBot.

Start requests are never retried automatically. If confirmation times out, check the robot before retrying.

K10+ controls require an internet connection and use an unofficial cloud API, which may change.

### K10+ Pro Combo controls

The Combo works independently of Home Assistant's SwitchBot Cloud integration. Status, map discovery, room cleaning, pause and return to base use this integration's SwitchBot account connection. For public API controls, open **Settings → Devices & services → SwitchBot Vacuum → Configure** and enter the SwitchBot developer API token and secret from the SwitchBot app. The integration validates them against the selected Combo. Removing the credentials disables public API controls while leaving the private account connection available.

The standard Start/resume and fan-speed actions use the private account connection and preserve the current mode and pass count. The device page also exposes Suction and Cleaning passes selectors; these do not start cleaning. Use `switchbot_vacuum.set_combo_parameters` to change fan level and passes without starting a clean. Public status also exposes the reported task type and online status as vacuum attributes. Use `switchbot_vacuum.clean_combo` for an explicit `mode` (sweep or mop), `fan_level` (1–4) and `times`. Use `switchbot_vacuum.set_combo_volume` for volume (0–100).

Fit the appropriate cleaning attachment before starting. The developer-credential controls use the [SwitchBot public API](https://github.com/OpenWonderLabs/SwitchBotAPI/blob/main/devices/robot-vacuum/k10-pro-combo.md). All Combo controls require internet access. The private room and zone command paths have been verified on a K10+ Pro Combo. Public API features require separate developer credentials as described above.

## Technical notes

- The integration polls the device every 30 seconds
- Auth tokens are refreshed automatically every 1.5 hours
- Room names are refreshed from the cloud map every 24 hours (or on demand via `force_refresh`); room refresh runs as a background task so it never blocks setup
- For S10, error codes are read from device property 1019 and mapped to descriptive strings; unknown codes are logged as warnings so they can be reported and added
- Error code mappings were reverse-engineered from the SwitchBot APK's Flutter module (`feature_sweeper`, Qihoo 360 SDK)

## License

MIT


### Combo capability coverage

| Function | Availability |
| --- | --- |
| Sweep or mop, fan level, passes | Public API via `clean_combo` |
| Start/resume, pause, dock and fan speed | Standard vacuum actions using account connection |
| Global suction and cleaning passes | Device-page selectors using account connection |
| Change fan level and passes | `set_combo_parameters` via public API |
| Speaker volume | `set_combo_volume` via public API |
| Battery, working status, task type, online status | Status polling, with public credentials for public status |
| Problem binary sensor | Private error list, with public `InTrouble` fallback |
| Room selection and map room names | Private cloud map download and `clean_rooms` | 
| Saved map display | Camera entity with room outlines and names |
| Live position and cleaning trail | Private cloud monitor and completed cleaning reports |
| Zone cleaning | One rectangle via `clean_zone` |
| Light and Dark carpet rectangles | Add, resize, move, list and remove through actions |
| Station operations, scheduling, quiet hours, maintenance and history | No documented Combo public API controls; private support unverified |

The Combo API documents task types such as `cleanRoom` and `cleanArea` for reporting only. These values do not provide room IDs or map data. The Combo uses its own private map endpoints and reads room labels from the current map archive. The public API does not document a separate resume, stop, or locate command for this model.

### Combo device controls

The device page exposes **Suction** (Quiet, Standard, Strong, Max) and
**Cleaning passes** (1 or 2). These are global app settings, independent of
room and zone command overrides. Changing either selector does not start a
clean. The vacuum details also expose the standard fan-speed control.

Start, resume, suction, pause and return to dock use the integration's existing
SwitchBot account connection. No developer token or secret is needed for these
standard controls. Start reads current status and settings, preserves the
selected vacuum/mop mode, suction and pass count, and resumes an existing paused
job. It rejects an offline, busy or faulty robot, or unrecognised settings.
The integration checks the whole settings object after changing suction or
passes and never automatically resends a command after a failed confirmation.

The device-page selectors and revised Start path have automated regression
coverage. The deployed controls were confirmed working by the tester. A separately
observed whole-map Start/resume cycle is still pending.
Optional public API actions for explicit cleaning parameters, speaker volume
and manual scenes remain available with developer credentials.

### Combo error reporting

The Combo error sensor and problem binary sensor read the private status response's `errorList`. They work with the integration's account connection. An empty list clears the problem. A missing or malformed list makes the error sensor unavailable, and the problem sensor can use the public status if configured.

On one K10+ Pro Combo, the app's “Robot Stuck” warning coincided with code `2009`. The Combo reports this as `stuck`. Other codes remain visible as `error_<code>` until verified. The `error_codes` and `error_types` attributes retain all active errors. Code meanings are model-specific.

### Combo map camera

The Combo exposes a camera entity named **Map** on the vacuum device. Add it to a
dashboard using a Picture Entity card to view the saved floor plan, room outlines
and room names. The image is rendered in Home Assistant from the current map
archive and is held in memory. It refreshes with the room data every 24 hours.
Call `switchbot_vacuum.force_refresh` to reload it after editing the map.

While the Combo is cleaning, the camera adds a green trail and an orange marker
for the most recently reported robot position. It polls approximately every
15 seconds. The marker disappears when the robot pauses, docks or stops
reporting positions. After docking, the latest completed cleaning report is
displayed when its map matches the saved floor plan. The camera's `route`
attribute indicates whether it shows a live, current or last-clean route.
The monitor closes when cleaning stops or the integration unloads. This uses
private SwitchBot cloud endpoints and requires an internet connection.
Obstacle editing and a graphical map editor are not supported. The camera is unavailable if the
current archive does not contain a supported map format.

### Combo zone cleaning

Use `switchbot_vacuum.clean_zone` with the Combo vacuum. Copy the `map_id`
attribute from its Map camera. The rectangle edges are percentages of the
full camera image, measured from the top left. For example, this selects
the rectangle between 35% and 55% of the image width and 40% and 60% of its
height. Choose a clear area on your own map before running it.

```yaml
action: switchbot_vacuum.clean_zone
target:
  entity_id: vacuum.switchbot_vacuum
data:
  map_id: "REPLACE_WITH_MAP_ID"
  left: 35
  top: 40
  right: 55
  bottom: 60
  mode: sweep
  fan_level: 1
  times: 1
```

The integration checks the current map identity before sending the request.
One rectangle is supported. Mop mode requires the mop attachment. The Home Assistant zone command was verified on a Combo by cleaning the intended rectangle.

### Combo room cleaning

The current map is downloaded in memory and room names are discovered automatically. Five room labels were verified on a K10+ Pro Combo. Room sensors and the vacuum's `rooms` attribute expose the IDs and names. Refresh with `switchbot_vacuum.force_refresh` after changing the map in the app. No developer token or separate Home Assistant SwitchBot Cloud integration is needed for room cleaning.

```yaml
action: switchbot_vacuum.clean_rooms
target:
  entity_id: vacuum.switchbot_vacuum
data:
  rooms:
    - Bedroom
  mode: sweep
  fan_level: 4
  times: 2
  force_order: true
```

Replace the entity ID and room name with those shown in your installation. Combo requests support sweep or mop, fan levels 1–4 and one or two passes. The request uses low water level internally and does not accept a water override. Fit the mop attachment before requesting mop. Room cleaning, pause and return to base were verified on a Combo. Multi-room ordering and all mop cleaning combinations still need broader hardware coverage. The private API may change without notice.

### SwitchBot manual scenes

The SwitchBot app supports Combo automation and scene actions. Create a manual scene in the app, then use `switchbot_vacuum.list_combo_scenes` to retrieve its ID and `switchbot_vacuum.run_combo_scene` with `scene_id` to run it. These actions use the configured public API credentials. Running a scene executes **every action** in that scene, including actions for other devices. Available scene actions depend on the SwitchBot app and account. This does not expose map data or allow arbitrary room IDs to be sent.



### Combo carpet editing

The following actions edit persistent carpet rectangles on the current map while the vacuum is docked. They use the integration's account connection and do not require the separate Home Assistant SwitchBot Cloud integration.

| Action | Purpose |
| --- | --- |
| `switchbot_vacuum.list_carpet_areas` | Return carpet marker IDs and types for the selected map |
| `switchbot_vacuum.add_light_carpet` / `add_dark_carpet` | Create a rectangle |
| `switchbot_vacuum.update_light_carpet` / `update_dark_carpet` | Move or resize an existing rectangle using its marker ID |
| `switchbot_vacuum.remove_carpet` | Remove a marker by ID |

Use the Map camera's `map_id` attribute. Rectangle edges are percentages of the full camera image measured from the top left, as with `clean_zone`. Use the Actions developer tool to enter the target, map ID and bounds. For updates and removal, first list the areas to obtain the marker ID. Changes are saved to the SwitchBot map. Refresh the map after editing and check the result in the app. If a write fails or times out, check the map before retrying.

Light and Dark carpet creation and removal were checked on a K10+ Pro Combo. The private map API may change without notice.


### Planned room selection on the map

For the K10+ Pro Combo and S20, the intended next map feature is to click or tap
a room and send that vacuum to clean it. This is planned work. The current
carpet editor edits carpet rectangles and does not provide room selection.
Combo room-cleaning actions already exist. S20 room-start requests and the
shared map interaction still need model-specific implementation and testing.

### Planned work

- Investigate S20 support separately, starting with model-specific evidence for local BLE capabilities and assessing any additional cloud functionality.

### Combo carpet editor and room persistence

The optional [Combo carpet editor](COMBO-CARPET-EDITOR.md) provides a dashboard card for drawing, moving, resizing and removing carpet rectangles. The integration also retains discovered room names across Home Assistant restarts and refreshes them in the background.

### Running the test suite

Use Python 3.14 and an isolated virtual environment. From the repository root, install the test dependencies and run pytest.

```sh
python -m pip install -r requirements-test.txt
python -m pytest -q
```

The suite uses Home Assistant's Python runtime with mocked cloud requests. It does not require a SwitchBot account or a running Home Assistant instance.
