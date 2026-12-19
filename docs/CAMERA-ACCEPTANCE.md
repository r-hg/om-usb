# What has been tested on a camera

One PEN E-P7 (firmware 1.1) on one Windows 11 PC, 18 and 19 December 2026. **This release is build U5f.** Some rows were run on the test builds just before it, U5a to U5e, which differ from each other by a few bytes. The last column says which.

| Test | Result | Build |
|---|---|---|
| Switch on, no USB | Clean, 2 of 2 (also 2 of 2 on U5e, 5 of 5 on U5a) | U5f |
| Connect, live view, hand back | Pass | U5e |
| Photos from the PC | 2 of 2 (10 of 10 on U5b, 5 of 5 on U5c) | U5e |
| Half press on the camera while connected, focus boxes on the PC | Pass | U5e |
| Half press from the PC, held 3 seconds | 2 of 2. Live view kept running, the camera sent its focus boxes, let go in 0.1 s | U5e |
| Half press from the PC that nobody lets go of | 6 of 6. The PC let go after 9.8 to 10.0 s and live view carried on | U5f |
| Menu opened and closed from the PC, the camera's graphics back on the page | 24 of 24, about 0.3 s after the shooting screen | U5e |
| Shooting screen for 1 minute with a half press | The graphics never dropped out, 593 looks at the page's picture | U5e |
| Menu arrows, one photo, get photos, all from the PC | 1 of 1 | U5e |
| Arrows from the PC on the shooting screen, ISO on AUTO: each screen opens, live view runs on at 20 to 29 pictures a second, half press closes it | 4 of 4 | U5e |
| The page follows each step in the ISO screen, 0.6 to 0.9 s | 10 of 10 | U5e |
| Live view with a fixed ISO | Pass. 24.6 pictures a second at ISO 200, 28 to 30 during a half press at 200 and LOW | U5f |
| Menu opened and closed from the PC at a fixed ISO | 5 of 5 | U5f |
| Photo at ISO 200, then get photos | 1 of 1, saved in 3.0 s | U5f |
| Hand back, then connect again with ISO 200 already set | 2 of 2 | U5f |
| Detailed notes on for 4 seconds, then off | The run's pictures were kept, later runs kept none | U5e |
| Live view for 5 minutes | 29.8 frames a second | U5c |
| Live view with focus boxes and the camera's display shown on the PC | 23 to 28 frames a second | U5e |
| Camera buttons and PC together, menus opened from either side | Pass | U5b, U5c |
| Video recorded while connected | Pass, live view about 15 frames a second | U5c |
| Get photos, then reconnect by itself | Pass | U5c |
| Cable pulled while connected | The camera restarts (normal), buttons fine afterwards | U5c |
| PC program crashed while connected | Recovers | U5d |
| Back to the official firmware with our `--restore` package | 1 of 1. Live view, a photo and the menu normal, Windows copies the photo as usual, om-usb gets no answer | U5f to official 1.1 |
| From the official firmware to om-usb again, then every button, all menu tabs, a photo and its copy | 1 of 1 | Official 1.1 to U5f |

### Automation, with nobody touching the camera

| Test | Result | Build |
|---|---|---|
| Every button om-usb offers, both dials both ways, and all six menu tabs (`all_buttons`) | 17 of 18. The one miss was a button sent straight after a half press, which the camera can ignore. The PC waits for the half press to finish, and 4 of 4 passed that way | U5f |
| One photo, copied and checked, hand back (`first_photo`) | 5 of 5 | U5f |
| The whole menu (`menu_rows`): 43 rows on six tabs, 31 opened and closed, 12 blocked ones passed over, 40 rows seen inside the Custom sections | All 31 rows in 6 of 6 walks | U5f |
| The same walk through the app: the page shows the camera's menus while it runs | 1 of 1. The button script the same way, 4 of 4 | U5f |
| An AI finds a setting by looking at the pictures, and leaves it unchanged | 1 of 1 | U5f |
| `set 6` (ISO) from the PC, read back | 3 of 3. Buttons and dials are then refused until hand back, as designed | U5e |
| ISO set from the PC, then a photo straight away. ISO 200 and 400 in turn | 6 of 6 photos saved with the right ISO. The old value came back after each hand back, 3 of 3 | U5f |
| Shutter speed and aperture set from the PC, then a photo: 1/1000, 1/100, 1/10 s, all four apertures | 5 of 5 photos matched (240 gave f/3.5, the widest of the lens we used). Old values back 1 of 1 | U5f |
| `shot` when the camera can't focus (a dark room) | Seen once. No photo, no repeat. `shot` now reports this as a failure (that change is tested on the simulator) | U5f |
| A script that fails with a menu open closes the menu and recovers by itself | 4 of 4 | U5f |

**Blocked on purpose:** Slideshow. It opens a screen (1202) that the PC can't close.

**Not tested on a camera:** `walk deep`, unattended runs longer than 10 minutes, choosing a flash mode, drive mode or focus point with the arrows from the PC, RAW files copied over USB, firmware merged with other mods, any other camera, any other PC.

**Known gaps:** one 15.7 second pause on the PC at a first half press, seen once, cause unknown. Face and movie tracking boxes aren't shown.

## Check your own camera

Use a test card with one photo on it, single drive, JPEG, a full battery.

1. Switch on and off five times without USB.
2. Plug in, choose MTP, start the app, press **Connect**. Live view appears and the camera's buttons still work.
3. Half press on the camera, then hold **Half press** in the app. Open and close a menu on the camera.
4. Take one photo from the PC and one on the camera. Press **Get photos**. Both arrive.
5. Watch live view for five minutes.
6. Press **Hand back**, close the app, unplug.

Any restart, stuck save or missing photo is a fail. Keep the run folder from `%LOCALAPPDATA%\CameraUSB\ep7-11\U5` and don't repeat a shot.
