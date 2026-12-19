# User guide

For a **PEN E-P7 with firmware 1.1** and a Windows PC. To look around first without a camera, run `python -B PC\run.py mock` after [PC setup](../PC/README.md).

## 1. Build the camera update

**Is there custom firmware on your camera already?** Don't use this section, it would remove your mods. Use [FIRMWARE-INTEGRATION.md](FIRMWARE-INTEGRATION.md).

1. Download the complete E-P7 1.1 firmware from the [maker's support page](https://support.jp.omsystem.com/en/support/imsg/digicamera/download/software/firm/e1/). The file is `OLY_E_142_1100_0000_0000.BIN`, 111,017,984 bytes.
2. Make a new empty folder outside the kit, open PowerShell there and run this, with your own paths:

   ~~~powershell
   python -B C:\om-usb\firmware\build.py C:\private\OLY_E_142_1100_0000_0000.BIN --write
   ~~~

It checks the download, makes `U5f-main.pkg` and reads it back. It never writes to a card. Stop if it reports an error.

Can't find the download? `python -B C:\om-usb\firmware\build.py --fetch --write` asks the maker's update server for the same file and checks it the same way. This has been tested with a simulated server only.

## 2. Put it on the camera

<a id="sd-card-update"></a>

**An interrupted update can permanently damage the camera.** Use a full battery. During the update don't switch off, open a door or press anything.

1. Back up the card. On the card, make a folder called `DCOLYMP` and copy the file there as `E1429999.BIN`. If an update file is already there, stop and find out what it is.
2. Eject the card, put it back in the reader and check the copy. Replace `X:` with your card's letter:

   ~~~powershell
   Get-FileHash -LiteralPath 'X:\DCOLYMP\E1429999.BIN' -Algorithm SHA256
   ~~~

   It must show `6f993ae44366cbcb145e733733fd2c5497a8b3b55c4ece54ac3edac316fd6f7b` (52,428,800 bytes).
3. With the camera off and no USB cable, put the card in. Hold **OK** and switch on. Let go when the light comes on. The screen can stay black.
4. Wait while the light is solid. It's done when the light changes to a steady blink, about twice a second. If you see anything else, leave the camera alone and ask for help.
5. Switch off, then on normally. Check that the camera works. Delete the update file from the card using your PC, so it can't run again by accident.

The camera still says 1.1. The app shows `U5f` when it connects.

## 3. Connect

1. On the PC, run `python -B PC\run.py setup` once. It asks where to save photos and pairs the camera. The card needs at least one photo on it.
2. Plug in the cable and choose **MTP** on the camera.
3. Run `python -B PC\run.py twin`. Your browser opens the app.
4. Press **Connect**. Live view starts, and the camera goes on working as usual.

**When you finish, press Hand back, then close the window.** While the cable is in, the camera shows its USB (MTP) screen. Unplug it to use it as normal. If you pull the cable while connected, the camera restarts. That's normal.

## 4. Use it

| I want to | Do this |
|---|---|
| Take a photo | Press **Take photo** in the app, or use the camera. Both count |
| Copy the photos | **Get photos**. It copies only new ones, checks each, and reconnects |
| Use the menus | From either side. The PC shows the camera's screen while a menu is open |
| Press a camera button from the PC | Use the control panel beside the picture, or the key shown on each button. The arrows do what they do on the camera: up is ISO, right is flash, down is drive, left is the focus points. Live view keeps running behind them. OK keeps a choice, and a half press goes back to shooting |
| Focus | Hold **Half press** in the app (or the H key), or half press on the camera. The app shows the same focus boxes |
| Record video | Use the camera's record button. Live view continues |
| Change shooting mode | Turn the dial on the camera |
| Show live view on the PC only | Display: **PC only**. The rear screen slows down |
| Keep a copy of the screen | **Save screen** |

Some things are blocked from the PC on purpose: format, reset, erase, firmware update, pairing, PLAY and mode changes. They still work on the camera.

## 5. If something goes wrong

| What you see | What to do |
|---|---|
| "Still saving" | Wait. Don't unplug |
| The picture stops for a moment | Normal while a menu is open or a photo is being saved |
| The app stopped, but the camera is fine | Start the app again and press Connect |
| It won't reconnect after a break | After three minutes without the app, the camera ends the session. Unplug, plug in, choose MTP, Connect |
| The picture stays stuck or streaky | Hand back, unplug, switch the camera off and on |
| **Live mode not on or status unavailable** | Is the camera on MTP? If it is, om-usb isn't on the camera. That's what you see on the official firmware |
| The camera doesn't respond at all | If the card light is off: unplug and switch off. As a last resort take the battery out |

Don't repeat a shot until you've checked whether the last one was saved.

## 6. Go back to stock

This puts the official 1.1 firmware back. Every byte in the package is the maker's own. It worked on our E-P7, 1 of 1. The maker's own updater may refuse to install the same version again.

~~~powershell
python -B C:\om-usb\firmware\build.py C:\private\OLY_E_142_1100_0000_0000.BIN --restore --write
~~~

This makes `stock-1.1.pkg`, SHA-256 `963f4dfe560e29216862c96284c92225f49977fd831a2ed60fa3ebbddf6d2327`. Put it on the card as `DCOLYMP\E1429999.BIN` and follow section 2, checking against this number. If the om-usb file is still there, move it off the card first.

To check it worked: live view, a photo and the menu are normal, and om-usb says **Live mode not on or status unavailable**.

To remove the PC side, delete the kit folder and `%LOCALAPPDATA%\CameraUSB\ep7-11`. Your photos are in the folder you chose.

[FAQ](FAQ.md) · [PC setup](../PC/README.md) · [What has been tested](CAMERA-ACCEPTANCE.md)
