# Combo carpet editor

The optional Home Assistant dashboard card lets you draw, move, resize and
remove Light and Dark carpet rectangles on the K10+ Pro Combo map.

## Set up the card

After installing the integration and restarting Home Assistant, add the
following dashboard resource as a JavaScript module in **Settings → Dashboards
→ Resources**. If you update the card later, refresh the browser or reset the
Companion app frontend cache if it still shows the old version.

```text
/switchbot_vacuum_static/combo-carpet-editor.js
```

Add a manual card using your Combo vacuum entity ID.

```yaml
type: custom:combo-carpet-editor
entity: vacuum.switchbot_vacuum
```

The resource is optional. Existing numeric carpet actions remain available
without the card.

## Edit a carpet

1. Dock the robot and open the card. **Reload map** fetches the saved cloud map.
2. Select a rectangle from the map or list. Drag its centre to move it, drag
   a corner to resize it, or edit the percentage fields.
3. To add a rectangle, choose **Draw new**, select Light or Dark and drag on
   the map. To delete one, select it and choose **Mark for removal**.
4. Choose **Save** to apply the pending edit or **Cancel** to discard it.

Coordinates are percentages of the displayed map, measured from its top-left
corner. The card supports rectangles aligned with the map. Other shapes and
duplicate IDs are hidden and counted. Room boundaries, no-go areas and other
SwitchBot app settings are outside the editor's scope.

The integration checks the current map revision and docked state before a
write. It checks the requested marker after sending the update and may repeat
read-only checks after a short delay. If the save cannot be verified, inspect
the SwitchBot app and reload the map before attempting another write. The card
never automatically resends a write.

## Room data after restart

The integration caches discovered room IDs and names in the device's Home
Assistant config entry. It restores them on startup and refreshes them from
SwitchBot in the background. A failed or empty discovery does not erase the
last known rooms. Room changes become visible after a successful refresh.

## Verification

On a K10+ Pro Combo, creation and deletion of a Light carpet were confirmed
in both the SwitchBot app and Home Assistant. This does not establish support
for every map shape or other vacuum models. Map writes use private SwitchBot
cloud endpoints and may change without notice.

Run the regression tests from the repository root after installing
`requirements-test.txt`.

```sh
python -m pytest -q
node --test tests/test_combo_card.cjs
```

Tests use synthetic maps and mocked cloud responses. Keep account credentials,
device identifiers and household maps out of bug reports and source control.
