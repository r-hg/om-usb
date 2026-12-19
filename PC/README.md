# Set up the PC

For the camera side, see the [User guide](../docs/GUIDE.md).

## 1. Python

Windows x64, 64-bit Python 3.8 or later. In PowerShell, from the folder that contains `PC`:

~~~powershell
python -m pip install -r PC\requirements.txt
python -B PC\run.py check
~~~

`check` should end with `Offline check passed`. It doesn't touch a camera. To keep the two packages apart from your other Python work, make a virtual environment first.

Windows may warn about `live1-wpd.exe`, because it isn't signed. Compare its SHA-256 with [SHA256SUMS](../SHA256SUMS), or build it yourself with `PC\bodies\ep7-11\pc\rebuild.cmd`.

## 2. Set up

Plug in the camera, choose **MTP** on its screen, then:

~~~powershell
python -B PC\run.py setup
~~~

It asks where to save your photos (Enter = `Pictures\om-usb`) and offers to pair the camera. Pairing means om-usb will only ever talk to that one camera. Run it again any time to change your mind.

| Command | Meaning |
|---|---|
| `run.py setup --status` | Show the choices, change nothing |
| `run.py setup --photos "D:\Photos"` | Set the folder. `default` goes back to `Pictures\om-usb` |
| `run.py setup --pair` | Pair the connected camera |
| `run.py notes on` or `off` | Detailed notes for fault finding. Off by default: they fill about 2 MB a second. Pictures are kept in `%LOCALAPPDATA%\CameraUSB\ep7-11\U5\twin\mirror-osd` and stay there after you switch notes off |

## 3. Start

~~~powershell
python -B PC\run.py twin
~~~

Your browser opens <http://127.0.0.1:8790>. Only this PC can reach it. Press **Connect**. When you've finished, press **Hand back** before closing the window.

Options: `--display both|pc` and `--fps auto|15|30`. Without them you get both screens at up to 30 frames a second.

## Where things are kept

| What | Where |
|---|---|
| Photos | Your folder, one subfolder a day, like `2026-12-18` |
| Pairing, choices, logs | `%LOCALAPPDATA%\CameraUSB\ep7-11\U5` |

Logs can contain the camera's serial and small pictures. Look before you share them.

## If it doesn't work

| Message | Do this |
|---|---|
| `No camera is paired yet` | `run.py setup` |
| `Permission denied` | Another om-usb window is using the camera. Hand back there and close it |
| Camera not found | Choose MTP on the camera. Close OM Workspace, OM Capture and photo importers. Try another cable or port |
| `not running compatible` firmware | The camera needs om-usb U5: see the [User guide](../docs/GUIDE.md) |
| `File changed or damaged` | Unpack a fresh copy of the kit |

[Automation](../automation/README.md) · [FAQ](../docs/FAQ.md)
