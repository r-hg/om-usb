# Questions and answers

**Is this official?** No. It's an independent [open-source project](../LICENSE) with no warranty.

**Which cameras work?** Only the PEN E-P7 with firmware 1.1 today. There's a detailed [porting guide](PORTING.md), with extra notes for the OM-3, OM-5, OM-5 II, E-M5 III, E-M1 II and E-M1 III. None of those has been built yet.

**Will it always need a firmware flash?** One flash, yes. For 1.1 we plan a small loader in the firmware and om-usb itself in a file on the SD card, so later versions are just a new file. The idea is proven by other projects on other models, not by us yet.

**Can I keep my custom firmware?** Yes, if it's based on E-P7 1.1. [One command](FIRMWARE-INTEGRATION.md) checks whether both fit and builds the combined update. It worked on two real mods on the PC, but a combined build hasn't been run on a camera yet.

**Can I use the camera's own buttons while it's connected?** Yes, all the time.

**Can I change the shooting mode from the PC?** Not in 1.0. Turn the dial on the camera. It's planned for 1.1.

**Does live view take photos?** No. Only **Take photo** or the camera's shutter button does.

**Where do my photos go?** To the folder you chose in `run.py setup`, in a subfolder for each day. They stay on the card too.

**Can I use it as a webcam?** Not directly. The picture is in your browser. There's no webcam driver.

**Can I use OM Workspace or OM Capture at the same time?** No. Close them first.

**Can an AI assistant use it?** Yes. Point it at [AGENTS.md](../AGENTS.md). It starts with the simulator and needs your say-so before it uses the real camera. It can read the camera's screens too, so it can [find its way through menus](../automation/README.md#4-an-ai-that-looks-at-the-screen) the kit doesn't know.

**Why does the camera still say 1.1?** We leave the version text alone. The app shows the om-usb version when it connects.

**Why does Windows warn about `live1-wpd.exe`?** It isn't signed. Compare its SHA-256 with [SHA256SUMS](../SHA256SUMS) or [build it yourself](../PC/README.md).

**Does anything go over the internet?** No. The app runs on your PC only. The one exception is `build.py --fetch`, which downloads firmware from the maker if you ask it to.

**Why did the camera restart when I pulled the cable?** It always does that during a session. Press **Hand back** first.

**How do I go back?** See [Go back to stock](GUIDE.md#6-go-back-to-stock).
