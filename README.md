# om-usb

## What it does

Normally, when you plug an Olympus camera into a PC, it stops being a camera. It shows a "connected" screen, and all you can do is copy files.

With om-usb the camera keeps working while it's plugged in, and the PC can control it:

- press its buttons, turn its dials and go through its menus
- show its live view, screens and focus boxes on the PC
- change aperture, shutter speed and ISO
- take photos and copy them to the PC
- do all of that by itself, from a script or an AI assistant

You can still use the camera by hand at the same time.

It has two parts: a small change to the camera's firmware, and a program for Windows. You build the changed firmware yourself from the maker's own download. There is no Olympus firmware here.

The other half of this project is the method. The guides explain how it works and how to bring it to other cameras.

## Limitations

- **One camera so far.** It works on the Olympus PEN E-P7 with firmware 1.1. Any other camera needs someone to port it first, and nobody has yet.
- **Lightly tested.** One E-P7 and one Windows 11 PC. [What was tested](docs/CAMERA-ACCEPTANCE.md)
- **It changes the camera's firmware.** That can permanently damage a camera, and you do it at your own risk. Going back to the official firmware worked the one time we tried it.
- **Windows only**, with Python 3.8 or later.
- **The PC can't** change the shooting mode (P, A, S, M), open playback or start a video. Use the camera for those.
- **The PC won't** format, reset, erase, pair or update the camera. That's on purpose.
- **Scripts know the menus of firmware 1.1.** If your own firmware adds menu rows, you need to tell om-usb about them before it will open them.
- **Custom firmware:** there's a tool to add om-usb to an existing E-P7 mod, but the result hasn't run on a camera yet.
- **Pulling the cable while connected restarts the camera.** Press Hand back first.

## Try it now, no camera needed

You need Windows and Python 3.8 or later.

~~~powershell
python -m pip install -r PC\requirements.txt
python -B PC\run.py check
python -B PC\run.py mock
~~~

Your browser opens the app with a simulated camera. Press **Connect**.

## Where to go next

| I want to | Go to |
|---|---|
| Use it with my E-P7 | [User guide](docs/GUIDE.md) |
| Automate tests, or let an AI do it | [Automation](automation/README.md), [AI entry point](AGENTS.md) |
| Bring it to another camera | [Porting](docs/PORTING.md) |
| Add it to my own custom firmware | [Custom firmware](docs/FIRMWARE-INTEGRATION.md) |
| Set up the PC | [PC setup](PC/README.md) |
| Write my own client | [Protocol](docs/PROTOCOL.md) |
| Get an answer | [FAQ](docs/FAQ.md) |

## How it works

1. **Swap the app.** Two extra USB commands are added to the firmware, one that reads and one that acts. "Connect" closes the connected screen and starts the normal shooting app while USB stays open. "Hand back" does the reverse.
2. **Press real buttons.** Key presses from the PC go in where the camera's own buttons do, so menus and focus behave as usual.
3. **Always know where you are.** The camera reports its screen, menu page and row, and whether it's saving. The PC checks that before every press.
4. **Refuse what's dangerous.** The PC never opens format, reset, erase, pairing or update rows, and the camera itself refuses pages and screens it doesn't know.
5. **Copy safely.** A photo counts as finished only when the camera has closed its file. Then it's copied and checked.

The [porting guide](docs/PORTING.md) explains each step in detail: the places to change, how to find them in your firmware, and a test for every stage.

## Cameras

| Camera | State |
|---|---|
| PEN E-P7, firmware 1.1 | Working, with firmware build U5f |
| OM-5, E-M5 III, E-M1 II, E-M1 III, E-M1X | Maps of where the pieces we could find go. Nobody has built one yet |
| Any other model | The same tools and stages. Start with the [porting guide](docs/PORTING.md) |

**Planned for 1.1:** changing the shooting mode from the PC, and a small loader in the firmware with om-usb itself in a file on the SD card. Updates then won't need a flash, and a port will be easier to test.

## Licence

om-usb is under the [Apache License 2.0](LICENSE): the code, the patches, the guides and the tests. Keep the licence and the [notice](NOTICE) with any copy, and mark the files you change.

The licence doesn't cover the maker's firmware or trademarks. Never publish the maker's firmware or a camera package you built from it. Share edit lists instead. Python, Pillow and NumPy are installed separately, under their own licences. The Windows bridge includes the Microsoft C++ runtime, under Microsoft's terms.

This is an independent project, not connected with Olympus or OM Digital Solutions. [Changes](CHANGELOG.md) · [Checks](checks/README.md)

## Credits

om-usb builds on work that other people shared. Thank you to:

- **cakelesscoder and [Caduceus contributors](https://github.com/cakelesscoder/caduceus-ep7):** E-P7 firmware and screen research. Four of their edits (15 bytes) are in our build, and their atlas names some of the camera's own routines in our [listing](firmware/listing.txt)
- **necrostaz, [OMKit](https://github.com/necrostaz/omkit):** the OM-5 II USB test loop and camera adapter design
- **nsud, [Firmware notes](https://github.com/nsud-dev/olympus-firmware-notes):** camera comparisons and recovery research
- **flatpanda, [om-emu](https://github.com/flatpanda/om-emu):** testing firmware without a camera
- **xulfr, [OM firmware atlas](https://github.com/xulfr/om-firmware-atlas)** and [OM-5 work](https://github.com/xulfr/caduceus-om5): porting references
- **androidfanman, [Caduceus for OM-3](https://github.com/androidfanman/caduceus-om3):** the OM-3 notes in our porting guide
- **kred, [OM-3 tethering](https://www.mu-43.com/threads/modified-firmware-looking-for-users.99804/page-34#post-1886195):** how live view pictures travel over USB
