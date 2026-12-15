# Aqara FP2 Targets

A Home Assistant integration that gives you the **live x/y position of every person** the Aqara FP2 presence sensor tracks, as entities.

The FP2 sends its zones over HomeKit, but it sends the target positions only to the Aqara cloud. This integration reads those positions from the cloud, as the Aqara Home app does when its map is open. Your HomeKit zones stay local and do not change.

> **Unofficial.** This integration uses the private API of the Aqara Home app. Aqara does not document or support it, and it can change or stop at any time. The positions need the internet and the Aqara cloud.

## Requirements

- Home Assistant 2025.2 or later.
- Each FP2 paired in Home Assistant with the **HomeKit Device** integration. The integration finds the FP2s there (by their serial number).
- The Aqara Home account that owns the FP2s.

## Installation

### HACS
1. HACS → ⋮ → **Custom repositories** → add this repository's URL, category **Integration**.
2. Install **Aqara FP2 Targets** and restart Home Assistant.

### Manual
Copy `custom_components/aqara_fp2_targets` into your `config/custom_components/` folder and restart Home Assistant.

## Setup

Settings → Devices & services → **Add integration** → **Aqara FP2 Targets**. Enter:
- the account (email or phone) and password of Aqara Home,
- the country you chose in the Aqara Home app. It selects the Aqara server region.

The password is used once to sign in and is **not stored**. The integration keeps the session token (about 30 days) and refreshes it. When the session ends, Home Assistant asks you to sign in again.

## Entities (for each FP2)

A device "*FP2 name* Targets" is created, linked to the HomeKit FP2.

| Entity | What it shows |
|---|---|
| `sensor.<fp2>_targets_people` | Number of people tracked now (unknown while tracking is off). Attributes: `targets` (every target with `id`, `type` (`person` / `interference`), `x`, `y`, `zone`, `col`, `row`), `zones` (id, name, type, blocks as `[col, row]`), `status`. |
| `button.<fp2>_targets_clear_targets` | Hides the targets reported now (ghost detections). A cleared target shows again when it moves more than 2 map blocks (a real person); a ghost that stays in place stays hidden until the FP2 drops it. Also the action `aqara_fp2_targets.clear_targets` and the **Clear** button on the map card. |
| `switch.<fp2>_targets_live_tracking` | Live tracking on/off. Off = nothing is sent to the Aqara cloud for this FP2. |
| `sensor.<fp2>_targets_live_tracking_status` | `off`, `connecting`, `watching` (nobody tracked), `live`, `retrying`, `refused`, `auth_failed`. |
| `sensor.<fp2>_targets_target_N_x` / `_y` (N = 1…5) | Position of the Nth person. **Disabled by default**: enable them if you need them in automations. |

### Coordinates

- `x`, `y`: the raw values from the cloud. One map block is 50 units.
- `col`, `row`: the place on the Aqara app's 16 × 20 map grid, for a **wall mount**, as the app draws it: `col = 8 − x / 50`, `row = y / 50`. Row 0 is at the sensor.
- `zone`: the id of the FP2 zone the target is in.
- Ceiling mounts and the app's "reverse" setting use other transforms that are not checked yet.

### Updates and history

- While someone is tracked, the cloud sends new positions about every 0.75 s.
- While the room is empty, the cloud sends nothing. After 3 s without a position, the targets are cleared.
- The `targets` and `zones` attributes are **not recorded** in the history, so the database does not grow. The people count is recorded.
- The per-target x/y sensors are recorded when you enable them. Exclude them from the recorder if you do not need their history.

## Map card

The integration includes a map card. It loads by itself: you do not add a dashboard resource.

```yaml
type: custom:fp2-targets-card
entity: sensor.the_eye_targets_people   # the "People" sensor of one FP2
title: Lounge          # optional
crop: true             # optional: zoom to the room (inside the edge zone)
flip: false            # optional: mirror left/right
show_grid: true        # optional
show_interference: true  # optional
```

It shows the FP2's 16 × 20 map with the zones from the Aqara app (names and blocks, read every 30 minutes), the room's edge, the interference zone, and every person as a moving dot. A zone with a person in it is brighter. Tap the map to open the sensor's dialog.

## How it works

1. Sign in with the Aqara Home app's request signing.
2. Open the Aqara push websocket and subscribe the FP2's map view.
3. Write the FP2's map heartbeat (resource `4.22.85`) every 60 s. Without it the FP2 sends no positions.
4. Read the `4.22.700` pushes (20 target slots) and update the entities.

While live tracking is on, the FP2 sends positions to the cloud all the time, as when the Aqara app's map is open.

## Credits

The protocol (signing, sign-in, push socket, view subscription, heartbeat, target format) was found and documented by **[sfortis/fp2-companion](https://github.com/sfortis/fp2-companion)** (MIT). The region table is copied from that project. Thank you!

## Licence

MIT. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
