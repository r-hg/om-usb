# Changes

## 1.0 · first release

For the Olympus PEN E-P7 with firmware 1.1. The firmware build in this release is called **U5f**. The app shows that name when it connects.

- **One session:** press Connect, then use the camera and the PC together. Hand back ends it.
- **Automation:** press buttons and dials, go through menus, read and change settings, take photos, copy them, and save the camera's screens. From scripts, a command line or a local web interface, with a simulator for trying everything without a camera.
- **Live view** on both screens with the camera's focus boxes and menus.
- **Safe by design:** format, reset, erase, pairing and firmware update can't be opened from the PC. A script that fails lets go, closes the menu and recovers.
- **Firmware builder** that works from the maker's own download, and a way back to the official firmware.
- **Custom firmware:** a tool that adds om-usb to an existing E-P7 mod.
- **Other cameras:** a porting guide, a tool that finds the places in another camera's firmware, and maps for five cameras.
- **Start-up check:** `checks/load_order.py` finds code that could run before the camera has loaded it, which makes a camera restart at switch-on. For E-P7 mods and for ports.

**Not in 1.0:** changing the shooting mode (P, A, S, M) from the PC, opening playback, and recording video from the PC. Use the camera for those.

**Planned for 1.1:** shooting mode changes from the PC, and a small loader in the firmware with om-usb itself in a file on the SD card.

[What has been tested on a camera](docs/CAMERA-ACCEPTANCE.md)
