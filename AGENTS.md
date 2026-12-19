# om-usb: start here if you are an AI assistant

om-usb controls an Olympus PEN E-P7 (firmware 1.1 + om-usb U5f) over USB from a Windows PC: buttons, menus, settings, photos, screen copies and live view. It includes a **simulator** that behaves like the camera.

## First two minutes

~~~powershell
python -B automation\check_mock.py
~~~

It needs no camera and takes 10 to 20 seconds. Expect one JSON line with `"ok": true`. If it fails, read `stage` and `error`, then [Windows setup](PC/README.md).

~~~powershell
python -B PC\run.py mock serve --port 8790      # leave running, in its own process
python -B automation\client.py state            # JSON: screen, connected, menu row ...
python -B automation\client.py cmd connect
python -B automation\client.py cmd key MENU       # opens the menu
python -B automation\client.py state              # "screen" is now "1102", with the menu row
python -B automation\client.py cmd key MENU       # closes it
python -B automation\client.py cmd handback
python -B automation\client.py run menu_walk.ep7   # a script connects and hands back by itself
~~~

Four words used everywhere: **twin** = the app, **body** = the folder of facts about one camera, **SID** = a setting's number, **gate** = the number of the check that refused a command.

The same client commands work on the real camera when `python -B PC\run.py twin` is running instead. `state` tells you which one you have: `"simulated": true` or `false`. **On a real camera, `cmd` and `run` are refused unless you add `--camera`.** Add it only when rule 1 is met.

## Rules

1. **Use the simulator unless the user has told you, in this conversation, to use the camera.** These commands open the real camera: `run.py twin`, `run.py helper ...` (even `helper status`), `run.py runner ...`. `setup --pair` and `bind` record which camera to use.
2. **Never send the shutter twice without reading `state` in between.** If you don't know whether a photo was taken, look. Don't retry. A `shoot` that fails with `no new photo was recorded` means the camera couldn't focus.
3. **`"refused": true` means nothing was pressed or changed.** Read `reason`. (`sent` tells you who refused: `false` = the PC, `true` = the camera.) Don't look for a way round it: format, reset, erase, update and pairing are blocked on purpose.
4. Wait while `saving` is true. Never recover, unplug or stop a program during a save.
5. One program at a time may use the camera. While the app runs, use `client.py`. `run.py helper` then fails with `Permission denied`, which is expected.
6. Finish with `handback`, then stop the app. The session ends by itself after about three minutes without contact.
7. Never flash, write to a card, or publish firmware. Ask the user. Never put the maker's firmware, photos, camera serials or run folders in a repository.
8. Say what you tested and where: simulator or camera. A simulator pass isn't a camera pass.
9. Some Windows apps give the AI a private copy of `%LOCALAPPDATA%`. Then pairing and the photo folder you set don't reach the user's own windows, and the two can't share a session: you get `Another om-usb helper owns the camera`. Use **one** place for everything, best the user's own terminal, and compare `setup --status` there.
10. Map the menus (`walk look`) only when you need to: custom firmware, menus that don't match, or a port. Never add a row to `custom-menus.json` until the user has agreed to it.

## Find the right page

| You want to | Read |
|---|---|
| Find your way by **looking at the screen**, or work with menus the kit doesn't know | [automation/README.md, part 4](automation/README.md#4-an-ai-that-looks-at-the-screen) |
| Write or run tests, use commands, read results | [automation/README.md](automation/README.md), machine-readable: [commands.json](automation/commands.json) |
| Set up a PC and pair the camera | [PC/README.md](PC/README.md): `run.py setup` |
| Put om-usb into a custom E-P7 firmware | [FIRMWARE-INTEGRATION.md](docs/FIRMWARE-INTEGRATION.md): `firmware/merge.py` |
| Support another camera | [PORTING.md](docs/PORTING.md): `checks/find_anchors.py`, `PC/new_body.py`, `firmware/pack.py`. Tell the user early that this is a long job with flashing risk |
| Check a changed firmware **before anyone flashes it** | `python -B checks/load_order.py check BUILD OFFICIAL --json`: can our code run before it's loaded? [How to read it](docs/PORTING.md#check-the-loading-order) |
| Identify a firmware file | `python -B checks/firmware_fit.py FILE` |
| Build the E-P7 firmware | [GUIDE.md](docs/GUIDE.md), `firmware/build.py` |
| Write your own client | [PROTOCOL.md](docs/PROTOCOL.md) |
| Read the camera code | [firmware/listing.txt](firmware/listing.txt): every instruction, the hooks, the camera memory we use and our own fields (large: read the top, then search) |
| Know what's proven | [CAMERA-ACCEPTANCE.md](docs/CAMERA-ACCEPTANCE.md) |

## If you change the kit

Run `python -B PC\bodies\ep7-11\tests\run_tests.py` and the [checks](checks/README.md). Files are pinned by hash: an edited file makes `run.py check` say "File changed or damaged". For your own body folder, run `PC\new_body.py seal ID`. Don't edit pins just to silence an error you can't explain.
