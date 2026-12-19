# Automate the camera

Three ways to drive om-usb. All three work on the simulator and on the real camera.

| Way | Best for |
|---|---|
| **Client** (`automation/client.py`, or the web interface behind it) | AI assistants, other programs, tests that react to what happens |
| **Scripts** (`.ep7` files) | Repeatable tests with a pass or fail report |
| **Terminal commands** (`run.py helper`) | One-off commands on the camera without the app |

Commands are shown for PowerShell, from the folder that contains `PC`. The lists below are also in [commands.json](commands.json).

**To watch while it works,** run scripts through the app (`client.py run ...`). The page then shows the camera's menus and screens about once a second. Live view rests until the script ends. A `runner` script without the app is faster but shows nothing.

## Check the installation

~~~powershell
python -B automation\check_mock.py
~~~

About 10 seconds, no camera. It tests the script runner and the web interface on the simulator (its logs go in a new folder in your Temp folder, named in `root`), then prints one [JSON line](check.schema.json). `"ok": true` and exit 0 mean all is well.

## 1. The client

Start the simulator **or** the app, and leave it running:

~~~powershell
python -B PC\run.py mock serve --port 8790     # simulator
python -B PC\run.py twin                       # real camera
~~~

| Command | Result |
|---|---|
| `client.py state` | Screen, menu row, `connected`, `saving`, `new_photos`, `last_refusal`, `simulated` |
| `client.py cmd NAME ARGS` | One command and its reply |
| `client.py run SCRIPT --repeat 3` | Runs a script from the app's list and waits for the result |
| `client.py wait screen=0108 --seconds 20` | Waits until a `state` value matches |
| `client.py frame now.jpg` | Saves the picture now on screen |

**On a real camera, `cmd` and `run` need `--camera`.** Without it they're refused and nothing is sent, so a test meant for the simulator can't press the shutter by accident.

Each prints one JSON line. Exit 0 = worked, 1 = refused or failed, 2 = nothing is running.

In a reply to `cmd`: `ok` = it worked. `refused` = nothing was pressed or changed, and `reason` says why. `sent` = it got as far as the camera. `value` = the answer, for example to `get` (as text: `"400"`). `text` = details for people. `ms` = how long it took.

| Client command | Meaning |
|---|---|
| `connect`, `handback` | Start and end a session |
| `status` | Fresh status from the camera |
| `key NAME [MS]` | Press a button: OK, UP, DOWN, LEFT, RIGHT, MENU, INFO, S1 (half press), AEL, FN. In a menu, UP and DOWN change the tab. RIGHT goes into the page, then UP and DOWN change the row |
| `down NAME`, `up NAME` | Hold a button, let go. To focus: `down S1`, wait, `up S1`. The PC lets go by itself after 10 seconds |
| `dial front 1`, `dial rear -2` | Turn a dial |
| `get SID`, `set SID VALUE` | Read or change a setting (table below) |
| `shoot` | Take one photo |
| `get_photos` | Copy the photos taken since you connected, and check them. It hands back to do that, then connects again if you were connected. **Do it before your next `connect`**, which starts a new count |
| `recover` | Try to free a stuck session. Never during a save |

From Python:

~~~python
import sys; sys.path.insert(0, 'automation')
from client import Client
cam = Client()                                   # simulator. Real camera: Client(camera=True)
cam.cmd('connect')
reply = cam.cmd('shoot')
if not reply['ok']: print(reply['reason'])
cam.wait(lambda s: not s['saving'], 60)
cam.cmd('get_photos')
cam.cmd('handback')
~~~

**Any language:** the client is a thin layer over HTTP on 127.0.0.1. GET `/api/state`, `/api/scripts`, `/api/frame.jpg`, `/api/photo.jpg`, `/api/events`. POST JSON with the header `X-Twin: 1` to `/api/cmd` `{"cmd":"key","args":["MENU"]}` or `/api/run` `{"script":"hold.ep7","repeat":1}`. Without that header you get 403.

## 2. Scripts

A script is a text file with one step per line. `#` starts a comment.

~~~text
# my_test.ep7
connect
expect screen shooting
key MENU
expect screen menu
snap menu_open
key MENU
expect screen shooting
handback
~~~

~~~powershell
python -B PC\run.py mock check my_test.ep7                       # spelling only
python -B PC\run.py mock run my_test.ep7 --repeat 3 --fast       # simulator
python -B PC\run.py runner my_test.ep7 --repeat 10 --no-learn     # real camera, app closed
~~~

Your own files can be anywhere. Put them in `PC\bodies\ep7-11\twin\scripts` if the app and `client.py run` should find them too. Examples there: `hold` (shortest), `all_buttons`, `menu_walk`, `menu_rows` (opens every allowed row), `first_photo` (takes a photo), `controls` (simulator only).

| Step | Meaning |
|---|---|
| `connect`, `handback` | Start and end. Always use both |
| `status` | Read status |
| `key NAME [MS] [xN]` | Press, 100 ms unless you say otherwise, up to 50 times |
| `keys "MENU 300 DOWN DOWN OK"` | Several keys. Numbers are pauses in ms |
| `down NAME`, `up NAME`, `half` | Hold and release, half press |
| `dial front +1` | Up to 20 clicks either way |
| `wait 250`, `wait 1.5s` | Pause |
| `expect screen NAME [SECONDS]`, `expect page N [SECONDS]` | Wait for a screen (`shooting`, `menu`, `mtp` or a number) or a menu page. 3 seconds unless you say otherwise. **Use this instead of `wait`** |
| `tab N` | Go to a menu tab, whichever one the camera opened on: 80 and 81 Shooting, 82 Video, 83 Playback, 84 Custom, 86 Setup |
| `walk [look\|open\|deep] [TAB ...]` | Go through the menu rows ([below](#map-the-menus)) |
| `get SID`, `get SID == VALUE` | Read a setting, or fail if it differs |
| `set SID VALUE` | Change a setting and check it |
| `snap NAME` | Save the camera's screen as a picture |
| `expect same NAME [TOLERANCE]` | Compare the screen with a saved reference. Default 0.02 = 2% of the picture |
| `shot` | Take one photo. A real one on a real camera |
| `get_photos` | Copy the photos taken since `connect`, then reconnect |
| `release`, `recover` | Let go without checks, or free a stuck session |

`enter` and `leave` are the old names of `connect` and `handback`. `mode` is refused: see [Testing in several shooting modes](#testing-in-several-shooting-modes).

References for `expect same` live in `refs\mock` or `refs\camera` beside the script. The first run **saves** a missing reference and passes, so look at it. `--no-learn` makes a missing reference fail instead. Use it in unattended tests.

### Results

The last lines say `ITERATION n PASSED` or which step failed. Exit 0 means every repeat passed. Each run also makes a folder. Its name ends in `mock` or `camera`. For simulator runs you can choose where, with `--out DIR`:

| File | Content |
|---|---|
| `summary.json` | Pass count, stop reason, folder. [Schema](summary.schema.json). Passed means `repeat = ran = passed` and `stopped` is null |
| `steps.jsonl` | One line per step. [Schema](step.schema.json) |
| `report.html`, `log.txt`, `snaps`, `diffs` | For people |

## 3. Terminal commands

These open the **real camera**. Close the app first: only one program can use it.

~~~powershell
python -B PC\run.py helper status
python -B PC\run.py helper connect
python -B PC\run.py helper shoot --fast
python -B PC\run.py helper get-photos
python -B PC\run.py helper handback
~~~

| Command | What it does |
|---|---|
| `status`, `session` | Full status, or the live session numbers |
| `connect`, `handback [--copy]` | Start, end. `--copy` also copies new photos |
| `shoot [--fast] [--verify-reread]` | One photo. `--verify-reread` reads the file twice and compares |
| `get-photos [--no-reconnect] [--verify-reread]`, `photos` | Copy new photos, or list them |
| `key NAME [ms]`, `down NAME`, `up NAME`, `dial WHEEL N` | Buttons and dials |
| `get SID`, `set SID VALUE` | Settings |
| `snap`, `screen_id`, `wait_change SECONDS` | Save the camera's screen, name it, wait for it to change |
| `frame OUT.jpg`, `stream [SECONDS]`, `cancel` | One live view picture, or a timed stream, or stop it |
| `recover`, `release`, `stop` | Free a stuck session, let go without checks, end the background service |
| `ask osd` or `ask SID` | Read the screen or a setting while a stream is running |
| `session-table RUN_FOLDER` | Make a table from a finished run's log. No camera |

Live view commands also take `--display both|pc --fps auto|15|30`.

## 4. An AI that looks at the screen

Scripts only know what you wrote in them. An AI can also **look**, which is how to handle menus the kit has never seen. Repeat these steps:

1. **Look.** `client.py frame now.jpg`, or `run.py helper snap` without the app. In a menu you get the camera's own screen, sharp enough to read every word. Read the title, the rows, the highlighted row and the hints at the bottom (`Back MENU`, `Set OK`).
2. **Check.** `client.py state` gives `screen`, `menu_page` and `cursor` (`level` 0 = tabs, 1 = rows, 2 and 3 = values; `item` = the row's number). The picture tells you what a row **is**. The numbers tell you for certain **where** you are. If the two disagree, look again before pressing anything.
3. **Press one button**, then go back to 1. Give the page about a second to catch up before the next picture. When the screen itself changes, use `client.py wait screen=0108` and the like.

A real example, run on our E-P7 with the app open. Goal: see the Noise Filter choices without changing anything. (The simulator's menus are simpler, so you can't follow this one there.)

| The AI saw | So it pressed | Position reported |
|---|---|---|
| Setup Menu, wrench lit, gear one above it | UP, RIGHT | Page 84, section A |
| "A. AF/MF", sections A to F down the side | DOWN four times, then OK | Page 93, row 273 |
| "D1. Exp/ISO/BULB", Exposure Shift lit, Noise Filter two below | DOWN twice, then OK | Page 93, a value list |
| Off, Low, **Standard**, High | MENU, then S1 | Shooting screen, still Standard |

Useful facts about the E-P7, all seen on the camera:

* The menu reopens where it was last, sometimes deep in a Custom section. Use `tab N` in a script, or look first.
* At the tabs, UP and DOWN change the tab and RIGHT goes into its rows. Past the last row, the cursor goes on to the next tab (or the next Custom section).
* On the Custom tab, RIGHT goes to the sections A to H, and OK goes into one.
* OK opens a row. MENU goes back one level without changing anything, and closes the menu from a tab's own rows. A short half press (`key S1`) closes any menu. It's a 0.1 second tap, too short to focus: use `half 1500` (1.5 seconds) in a script, or `down S1` and `up S1`. In a dark scene the live picture can brighten while the camera focuses, then go dark again.
* **In a list of values, OK chooses.** To look without changing, leave with MENU.
* For about a tenth of a second after a press, the row can read 0 while the highlight moves. Our commands wait for that. If you write your own client, do the same.
* `"refused": true` means nothing was pressed. Don't hunt for another way in: ask the user.

### Map the menus

Do this **only if you need it**: the camera has custom firmware, the menus don't match what the kit reports, or you're porting. On an official E-P7 1.1, skip it.

| Step | What it does | Time on an E-P7 |
|---|---|---|
| `walk look` | Moves through all six tabs and notes every row. Opens nothing | 45 seconds |
| `walk open` | Also opens each allowed row and leaves it with MENU. Compares a picture of each tab before and after | 2 minutes, all 31 allowed rows |
| `walk deep` | Also opens the rows inside sub-pages. **Not tested on a camera** | - |

Put it in a script between `connect` and `handback`, as [menu_rows.ep7](../PC/bodies/ep7-11/twin/scripts/menu_rows.ep7) does. The run folder then has `walk-*.json` (every row, what it opened, what was skipped) and the pictures.

* **Blocked rows** (format, reset, erase, pairing and so on) are passed over, never opened.
* **A row the kit doesn't know** isn't opened. Its picture is saved, and `for_custom_menus_json` has the numbers. Read the name in the picture and tell the user what the row seems to do. **Only after they agree**, add it to [custom-menus.json](../docs/FIRMWARE-INTEGRATION.md).
* **A page the PC can't close:** the log asks the user to half press the shutter button on the camera, then carries on.

## Settings

| SID | Setting | Change from PC |
|---|---|---|
| 2 | Exposure compensation | No |
| 3 | Aperture | Yes, four values: 240 = f/2.5 (or your lens's widest), 430 = f/4.5, 500 = f/7.1, 900 = f/13 |
| 4 | Shutter speed | Yes, in ten-thousandths of a second: `set 4 10` is 1/1000 s, `set 4 100` is 1/100 s, `set 4 10000` is 1 s |
| 6 | ISO | Yes: `set 6 400`. `get 6` = 0 means AUTO |
| 9 | White balance | No |
| 24 | Shooting mode | No (3 = P, 4 = A, 5 = S, 6 = M) |
| 111, 290, 3281 | Picture mode, stills AF, drive | No |
| 658, 865 | Focus stacking on or off, focus bracketing step | No |

**What you `set` lasts until you hand back.** Then the camera gets its old values back. That includes the hand back inside `get_photos`, so `set` again after either one.

`get` returns the camera's own number, which isn't always what you typed. Example: after `set 6 400`, `get 6` gives 400, but after `set 3 430`, `get 3` gives 1113. The exact values allowed, each with the number the camera reports, are under `exposure` in the [profile](../PC/bodies/ep7-11/profile.json). Anything else is refused.

## Testing in several shooting modes

**A script can't change the shooting mode in 1.0.** The camera refuses it, whoever asks. Changing mode from the PC is planned for 1.1. Until then:

1. Start each script with a check, so it stops when the dial is in the wrong place: `get 24 == 4` passes only in A.
2. Write one script per mode, and end each with `handback`.
3. Ask the user to turn the dial between scripts, after the hand back. Then run the next one.

Within a mode, scripts can change the aperture, the shutter speed and the ISO with `set`. For example, three photos at three ISOs: `set 6 200`, `shot`, `set 6 400`, `shot`, `set 6 800`, `shot`, then `get_photos` once at the end. That's tested on the camera, and the photos had the ISO, shutter speed and aperture that were asked for.

**In the dark, or on a plain wall, the camera may find nothing to focus on and take no photo.** `shot` then fails with `no new photo was recorded`. Nothing is retried. For unattended tests, light the scene or ask the user to set manual focus.

## Limits to plan around

* **The PC can't press** PLAY, the movie record button or the mode dial, and it can't use the touch screen. A person does those.
* **After `set`, buttons and dials are refused until you hand back** (gate 116), and hand back undoes the `set`. So a test can't `set` a value and then open the menu to look at it. Use `set` for photos. To change a setting **and** go through menus, use the buttons and dials for both: those changes stay.
* Rows, pages and numbers here are for the E-P7's official 1.1 menus. A script doesn't adapt by itself if a firmware adds a row. An AI that [looks at the screen](#4-an-ai-that-looks-at-the-screen) can.

## When something goes wrong

| You see | Meaning and next step |
|---|---|
| `Nothing answers at ...` | Start the simulator or the app |
| `"refused": true` | Nothing was pressed or changed. Read `reason` |
| Every button is refused with gate 116 after a `set` | Normal. Hand back and connect first |
| `shot` fails with `no new photo was recorded` | The shutter was pressed but the camera couldn't focus. Fix the light, the distance or the focus mode, read `state`, then try once more |
| `get_photos` copies 0 photos | There was a `connect` after the photo. It's safe on the card: copy it in File Explorer after `handback` |
| `Permission denied` from `helper` | The app is using the camera. Use the client, or hand back and close the app |
| `No camera is paired yet` | The user runs `run.py setup` |
| Refusal 129 | Someone is holding a camera button. Wait, then try a navigation key again |
| `saving` stays true | Keep waiting. Don't recover or unplug. Over two minutes: tell the user |
| `stopped` true or a `fault` | Stop the test. Keep the run folder. Read status once. `recover` only if nothing is saving |
| Connect fails after a quiet spell | The session timed out. The user unplugs and replugs the cable |
| Camera restarted | Normal after a cable pull. At any other time, stop and report it |
| `An older helper service owns the PC session` | You changed or updated the kit while its background helper was running. `python -B PC\run.py helper stop`, then try again |
| `Another om-usb helper owns the camera` | Another window, or an AI app with its own private folder, has the session. Use the same place for everything |
| A blocked or unknown screen (for example 1202) stays open | The PC can't close it. The user half presses the shutter button on the camera. If Connect is then refused, unplug, replug and choose MTP |
| `File changed or damaged` | A kit file was edited. Restore it from a clean copy |
| A test passes here but not on the camera | The simulator doesn't know your lens, card or light. Use longer `expect` times and compare snaps with a tolerance |

Run folders: `%LOCALAPPDATA%\CameraUSB\ep7-11\U5`. They can hold photos and the camera's serial, so check before sharing. The kit never removes them, so move or delete old ones when they take up space. Detailed notes (every live view picture and screen read) are off by default: `run.py notes on`.

[AI entry point](../AGENTS.md) · [User guide](../docs/GUIDE.md) · [Protocol](../docs/PROTOCOL.md)
