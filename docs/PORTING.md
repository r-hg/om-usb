# Bring om-usb to another camera

**Today om-usb runs on one camera: the PEN E-P7 with firmware 1.1.** This guide takes you from "I have another Olympus or OM System camera" to a working port, one stage at a time. Each stage ends with something you can test.

Adding om-usb to your own *E-P7* firmware is a different and much smaller job. See [FIRMWARE-INTEGRATION.md](FIRMWARE-INTEGRATION.md).

**How sure we are.** "Camera" = seen working on a real camera. "Code" = read in the firmware or found by our tools, never run. "Reported" = from another project's notes. Everything here about cameras other than the E-P7 is code or reported. **We haven't tested any of it on those cameras.**

## The short version

| Part | Reuse as it is | Make for your camera |
|---|---|---|
| USB commands ([PROTOCOL.md](PROTOCOL.md)) | Yes | Only your own marker number |
| PC app, scripts, web interface, simulator | Yes | One folder of camera facts, made by `new_body.py` |
| PC bridge (`live1-wpd.exe`) | Source, unchanged | Rebuild it for your camera's USB ID and buttons |
| Camera code | The design and the annotated [listing](../firmware/listing.txt) | New addresses, a new place to put it, new tests |
| Opening and closing firmware files | [pack.py](../firmware/pack.py) | Nothing |

The PC half is mostly filling in facts. **The camera half is real reverse engineering**: our tools find many of the places and hand you every instruction we use, but someone (or an AI with a disassembler) has to read your camera's code at each one.

**The order:** find our spots (0), run the simulator (1), choose a place for the code and learn to build a file, then add one stage at a time (2 to 6). **Automation needs stages 2 to 4 only.** Screen copies and live view are extras.

## How it works, in one page

1. In MTP mode these cameras show a "connected" screen and can't shoot. om-usb's **Connect** closes that screen and starts the ordinary shooting app **while the USB link stays open**. **Hand back** does the reverse. This swap is the heart of the port (stage 3).
2. Two extra USB commands do everything: **94BC** reads (status, screen memory, live view frames) and **94BD** acts (connect, shoot, press a key, hand back).
3. A spare task in the camera does the slow work. USB handlers only check the request and leave a note for it.
4. Key presses from the PC go in through the same routine the real buttons use, so menus and focus behave normally.
5. Live view uses the camera's own "rear screen and external output" mode. om-usb gives the encoder a buffer and marks finished frames.
6. Every command carries a session number and a sequence number, so an old or repeated command is refused.

## Before you start

* The **complete official firmware download** for your camera, from the maker. Keep it private. Never publish it, or a patched copy of it. Share edit lists instead (see [licence](../README.md#licence)).
* Windows and Python for our tools. For the camera code: an MN10300 disassembler, and Ghidra with an MN10300 plugin. A firmware emulator such as [om-emu](https://github.com/flatpanda/om-emu) saves real risk.
* A spare camera if you can, a full battery and a test card.
* **Know how you'd recover a camera that won't start before you flash anything.** On many of these bodies the updater is part of the main program, so a build that fails early can't be updated again.
* Read the [Olympus firmware notes](https://github.com/nsud-dev/olympus-firmware-notes) for your model first.

## Stage 0 · Find our spots in your firmware

~~~powershell
python -B checks\firmware_fit.py C:\private\YOUR_DOWNLOAD.BIN
python -B checks\find_anchors.py C:\private\OLY_E_142_1100_0000_0000.BIN C:\private\YOUR_DOWNLOAD.BIN --out C:\private\map.json
~~~

Both files are the makers' complete downloads: the E-P7's first, then your camera's. The first command identifies a file. The second unpacks both, works out your camera's load address and looks for the 42 places om-usb changes, the 100 Olympus routines it calls or returns to, and the 71 pieces of camera memory it reads or writes. It takes two to six minutes, needs no disassembler, and only reads files.

| Grade | Meaning | What to do |
|---|---|---|
| `strong` | The surrounding code is the same, instruction by instruction, and occurs once | Confirm by reading it |
| `good` | A shorter or slightly different match | Read it and its callers |
| `lead` | Something similar is here | A starting point only |
| `several` | The same code is in 2 to 12 places. The map lists them under `others` | Read each one, and pick by its callers |
| `none` | No match. **This does not mean the feature is missing** | Find it by its callers, data and event numbers |

Memory rows (kind `memory`) work differently: the tool finds E-P7 code that uses the address, finds that same code in your camera, and reads the address there. `agree` says how many places gave the same answer. `near` means it was worked out from a neighbour. What each address is for is in the [listing](../firmware/listing.txt), under CAMERA MEMORY.

A match says the code looks the same. It doesn't say that the data it uses has the same layout, or that nothing else uses it.

**Already running a mod?** The map shows spots in the official firmware. It doesn't show free space, and another mod may have changed some of the same spots. Start from the official firmware and get that working first. `firmware/merge.py` checks for clashes on the E-P7 only. On other cameras, compare the two edit lists by hand.

Results for five cameras are included in [port-maps](../port-maps), so you can skip this command for those versions:

| Camera | Hooks found, of 42 | strong | Olympus routines found, of 100 | strong | Memory found, of 71 | strong |
|---|---|---|---|---|---|---|
| E-M5 III 1.7 | 32 | 22 | 85 | 58 | 61 | 31 |
| OM-5 1.2 | 22 | 14 | 52 | 36 | 33 | 14 |
| E-M1 III 1.6 | 22 | 15 | 51 | 35 | 37 | 15 |
| E-M1 II 3.7 | 25 | 13 | 70 | 34 | 61 | 25 |
| E-M1X 2.4 | 27 | 17 | 76 | 45 | 56 | 24 |

On the E-M5 III, for hooks and routines, the tool agreed with all 81 matches an earlier hand study had made. On the E-M1 II it agreed with 49 of 50.

## Stage 1 · A simulator for your camera

**Goal:** your camera has its own folder, and scripts run against it with no camera. This shows you how the PC side fits together before you touch any firmware.

~~~powershell
python -B PC\new_body.py create om3-11 --name "OM SYSTEM OM-3" --firmware 1.1 --vid 33a2 --pid 012f --marker 0x6101
python -B PC\new_body.py status om3-11
$env:USB_BODY = 'om3-11'
python -B PC\run.py mock run menu_walk.ep7 --fast
~~~

This copies the E-P7 folder to `PC\bodies\om3-11`, gives it its own identity and reserves six marker numbers (0x6101 to 0x6106; your firmware reports the last one). It runs in the simulator at once and **refuses real cameras** until stage 2. Don't know the USB ID yet? Put `--vid 33a2` and leave `--pid` out. You'll correct both in stage 2. An ID that exists already is refused, so nothing gets overwritten.

The simulator still shows the E-P7's menus and screens. You replace those with your camera's in stages 3 and 5.

* **Test:** `menu_walk.ep7` ends with `RUN COMPLETE`, and `python -B PC\run.py check` finds nothing missing except the camera bridge.

`status` lists, as JSON, every part that still holds E-P7 data, with the stage it belongs to. Run it as you go. After each edit run `python -B PC\new_body.py seal om3-11`, which refreshes the file hashes.

## Before stage 2 · Where our code goes

Our camera code is 15,575 changed bytes in 207 pieces. Every instruction is in [listing.txt](../firmware/listing.txt) with its address, purpose and the Olympus routines it uses. Regenerate it for your camera from that logic. **Never shift all addresses by a fixed amount.**

**Where to put it.** On the E-P7 most of it replaces a block of unused developer commands (the `sdk api` table), which we also switch off. We found that table on the E-M5 III and the E-M1 II. The text we look for was **not found** on the OM-5 1.2 or the E-M1 III 1.6, so plan for another place there. Candidates, safest first:

1. The unused end of a section that's loaded at start-up. Blank bytes *between* sections are never loaded. `load_order.py show` (below) prints where each section starts and ends.
2. Code you can prove nothing reaches: no calls, no table entries, no task.
3. Code loaded from the card, if your camera has a loader (see OM-5 II).

**Memory.** The E-P7 build uses 608 bytes at A360FCA0-A360FEFF and 4 at A360EE6C. Find your own free memory and watch it through start-up, Wi-Fi, movies and playback before trusting it. Never keep variables inside the program image.

### Rules that prevent crashes

* **Base MN10300 instructions only.** Avoid opcodes starting F9, FB, FE or FF. Our simulator stopped at one of them (`clr a0`, which starts F9). We haven't tried them on an E-P7, so what the camera does is unknown. The OM-3 project reports that FB opcodes misbehave on its camera. Some assemblers emit these without asking, so check the output bytes.
* **The firmware loads in pieces.** A hook in an early piece can run before our code in a later piece exists. One of our builds restarted at every switch-on because of this. Test the "loaded" word first, as `60210EA0` does in the listing. [Check this before every flash](#check-the-loading-order).
* A jump needs whole instructions under it. Check that nothing else jumps into the bytes you replaced.
* USB handlers must be quick. Hand the work to the worker task.
* If you take a lock, every way out must release it.
* Anything that waits needs a time limit, and saving a photo can take much longer than you expect.

### Check the loading order

Your camera copies its program into memory section by section **while it is already running**. An emulator normally has everything in memory from the start, so it won't show this fault. This tool does, from the files alone:

~~~powershell
python -B checks\load_order.py show  C:\private\YOUR_DOWNLOAD.BIN
python -B checks\load_order.py check C:\private\changed.bin C:\private\YOUR_DOWNLOAD.BIN
~~~

`show` prints the sections, their order and the "loaded" word. In that word, bit 1 is set once section 1 is in memory, bit 2 for section 2, then 4, 8, 10 and so on (hexadecimal). `check` follows every change you made and prints each jump into a section that may not be there yet.

* **Each line is a question.** Many hooks only ever run long after start-up. Add a test of the loaded word, or be able to say why the code can't run early. The safe test is a small piece of code in section 1 that does the maker's original step when the bit isn't set.
* **Once a build starts cleanly every time**, add `--good THAT_BUILD.bin`. You're then asked only about what's new.
* `--json` gives the same result for scripts. Exit 0 = nothing to look at, 1 = something to look at, 2 = the tool couldn't do its job.
* It doesn't follow the maker's own routines, or addresses worked out while the camera runs. A clean result is not a camera test.

On our own builds it stops exactly the jump that restarted the camera, and finds nothing new in the versions that started cleanly. What it reads from each official program:

| Camera | Sections | "Loaded" word | Good to know |
|---|---|---|---|
| E-P7 1.1 | 9 | A272E420 | Section 8 is empty |
| E-M5 III 1.7 | 10 | A26565C4 | |
| OM-5 1.2 | 10 | A2693FA0 | Sections 6 and 7 are compressed: a simple edit can't change code there |
| E-M1 III 1.6 | 10 | A26D69D8 | The same |
| E-M1 II 3.7 | 9 | A2767AFC | Section 8 is empty |
| E-M1X 2.4 | 10 | A28BD8F8 | A second routine can also load section 6, so test its own bit |

They load in number order on all six. **In the program, the call for section 7 (8 on the OM-5 and E-M1 III) comes second, but it first waits for the section before it**, so don't read the order from the calls. All of this is read from the code. Only the E-P7's word has also been used on a camera: our start-up guard tests it.

### Build a file you can flash

~~~powershell
python -B firmware\pack.py show   C:\private\YOUR_DOWNLOAD.BIN
python -B firmware\pack.py unpack C:\private\YOUR_DOWNLOAD.BIN C:\private\main.bin
python -B firmware\pack.py pack   C:\private\YOUR_DOWNLOAD.BIN C:\private\changed.bin C:\private\update.pkg
~~~

`unpack` gives you the decoded main program. Address = load address (in your map as `base`) + position in that file. Change a copy of it, never its length. `pack` closes it again and works out the maker's checksum.

* Packing an unchanged main program gives the maker's own bytes back, on the E-P7 and the E-M1 II. Do that test on yours first.
* `pack` writes the main program only. Our E-P7 build carries the screen graphics too (`--parts 2`).
* **On the card:** `DCOLYMP\E1429999.BIN` is camera-proven for the E-P7. The number is the model code that `show` prints, then 9999. [caduceus-om5](https://github.com/xulfr/caduceus-om5) reports the same pattern for the OM-5 (`E1449999.BIN`) and the OM-5 Mark II (`E1489999.BIN`). On other cameras it's a guess until someone has tried it.
* Make the card that puts the **official** firmware back before you flash your own build.

### First switch-on

1. Check the built file by reading it back. Reverse every edit and compare with the official file. Then run `load_order.py check` and settle every line.
2. Run the emulator cases, including bad requests, old sequence numbers, cable loss and card loss.
3. Flash with a full battery. Switch on and off five times **without USB**. Use the camera normally first.
4. Then take the stages in order: status, connect, one key, hand back, one photo, live view.
5. Write down what you saw, including failures. Two failures with the same problem: stop and go back to the code.

## Stage 2 · The camera answers "who are you?"

**Goal:** `helper status` returns your marker. Nothing else works yet, and nothing on the camera changes state.

* **Camera:** the stage 2 hooks in the table below, the worker task and the 224-byte status reply. Turn your marker on last, so half-built firmware is never mistaken for a working one.
* **PC:** set the USB ID in `profile.json` (`device`), then build the bridge from `PC\bodies\YOUR_ID\pc` in an *x64 Native Tools Command Prompt* with `rebuild.cmd`. Put `live1-wpd.exe` in that folder and run `seal`. The launcher compares the bridge with your profile and refuses a mismatch.
* Check the USB ID with the camera in MTP mode: `Get-PnpDevice -PresentOnly | Where-Object InstanceId -match '^USB\\VID_'`.
* **Test:** status ten times, unplug, replug, status again. Ordinary MTP copying must still work. Then leave the camera on for ten minutes and use it normally.

## Stage 3 · Connect, hand back and buttons

**Goal:** Connect shows the ordinary shooting screen with USB still open. INFO works from the PC. Hand back returns to MTP.

* **Camera:** stage 3 hooks. Follow the parent app's events on your camera. Don't copy event numbers without reading them.
* **PC:** `keys`, `screens`, `blocked_screen_ids`, `shooting`, `mtp`, `menu`, `playback`, `panels` and `dials` in `profile.json`, and the lists in `pc\buttons.py`.
* **Build the safe list from nothing.** Allow only screens you've seen and named. Format, reset, firmware update, erase, pairing and service screens stay blocked on **both** sides. The camera must refuse too, not just the PC.
* **Test:** connect and hand back ten times. Pull the cable while connected (the E-P7 restarts by design; decide what yours does). Use the camera's own buttons while connected. Leave the PC silent for four minutes and check that the camera ends the session by itself.

## Stage 4 · Settings and photos

**Goal:** one photo from the PC, saved, counted and copied with a matching hash.

* **Camera:** stage 4 hooks. **A photo counts only when its file closed properly**, not when the shutter fired.
* **PC:** `exposure`, `sids` and `photo_folder` in `profile.json`, the tables in `twin\twin_common.py`, and `EXPOSURE` in `pc\ep7live1.py`.
* **Test:** one photo, then ten. Then mix camera and PC photos. Try a nearly full card and a slow card. Never send a second shot until a fresh status says the first one finished.

## Stage 5 · The camera's screen on the PC

**Goal:** the PC shows the camera's menus exactly.

* There's nothing to hook. You need the screen memory layout: display contexts, buffer addresses, row width, colour tables.
* **PC:** `osd`, `tabs` and `pages` in `profile.json`, `menus\*.json`, and the layers in `pc\ep7twin.py`.
* On the E-P7 rows are always 896 bytes apart, even when the camera's record says 720 x 480. If your picture leans or streaks, suspect the row width first.

* **Now map the menus.** With buttons, the cursor (page, level, row) and the screen picture working, `walk look` goes through every tab and writes down each row's number, so you don't have to find them by hand. Put the pages and rows you have checked in your body's `pc/buttons.py`. Mark anything that formats, resets, erases, updates or pairs as `RISK` **before** you try `walk open`. An AI can read the row names from the saved pictures. See [the steps](../automation/README.md#map-the-menus).
* **Screens the PC can't close:** on the E-P7, Slideshow opens a screen of its own (1202) that our key list doesn't cover, and hand back can't finish until the camera is back on its shooting screen. Find these early. Block the row, or add the screen to the list on both sides.

## Stage 6 · Live view

**Goal:** steady frames while the rear screen keeps working. Do this last. It's the hardest part, and automation doesn't need it.

* **Camera:** stage 6 hooks. Choose the output **once, when the camera builds a frame's settings**, and never edit a frame that's already in progress. Breaking that rule can leave the camera stuck while it saves a photo.
* "No new frame yet" is a normal answer, not an error.
* Step aside for Wi-Fi live view, movie playback and photo saving. They use the same memory.
* **Test at a fixed low ISO as well as AUTO.** Each time live view starts, the E-P7 picks one of three memory layouts. With a fixed ISO at or below a limit it picks the one without the memory our USB pictures come from, and every picture fails with no error. Our hook at 603ECFE8 keeps that memory while a PC session is on. On AUTO you won't see the problem.
* **Test:** 30 seconds, 5 minutes, then live view while taking photos, opening menus and recording video.

## Notes for each camera

### OM-5 Mark II (model E148) · untested

* **You may not need to flash our code at all.** [OMKit](https://github.com/necrostaz/omkit) has a one-time loader that runs modules from the SD card, plus a debug build with USB commands and a hands-free test loop. Building om-usb as an OMKit module would avoid both the space problem and most of the flashing risk. Start there.
* Reported in OMKit: main program loads at 60021020. Its loader hook is at 601B1362 and its free area at 605AF4C0-605AF800 is only 832 bytes. Modules load at A345A000. Sections are ready when the word at A26E2698 is 3FF. Two sections are compressed, so a search can't see inside them.
* Reported in the [Olympus firmware notes](https://github.com/nsud-dev/olympus-firmware-notes): its drivers and image pipeline come from the OM-5, and its menus and app from the OM-1 line. So use our **OM-5** column for USB, Wi-Fi and live view, and expect stage 3 (app swap and menus) to be new work.
* OMKit's debug build uses commands 9E00-9E02. Ours are 94BC and 94BD, so they don't clash.
* Still needed: its official download run through stage 0, its USB ID, and a free worker task.

### OM-3 · untested

* Start with [caduceus-om3](https://github.com/androidfanman/caduceus-om3). It has a firmware builder, memory notes, and a guide to the camera's own factory USB commands (9034, 902A, 902B), which can read memory on an unmodified camera. That makes finding screen numbers and memory layouts much faster. Follow its safety rules.
* Reported there: USB ID 33A2:012F, main program at 60021020, ten sections, all ready when the word at A32DE590 is 3FF. Its notes list the free section ends. Space *between* sections isn't loaded.
* Reported there: in MTP mode the camera shows a black "connected" screen and can't shoot or open menus. That's the same starting point as the E-P7, so stage 3 is the key step.
* Reported there: loading code from the card automatically at start-up was removed after rare freezes. Prefer a flashed build or a manual load.
* The OM-3 is an OM-1 Mark II relative with a newer chip and a fourth control processor. Expect few `strong` matches in stages 3 to 6. None of our five maps is a close relative.
* Still needed: its official download run through stage 0.

### OM-5 (model E144, firmware 1.2)

Our map has strong matches for the USB core: reset, disconnect, dispatch, unsupported reply, response and cancel. It also has the key path, the Wi-Fi hooks and two of the live view hooks. No match yet for the app swap or for photo counting. [caduceus-om5](https://github.com/xulfr/caduceus-om5) is an example of a code change on this body.

### E-M5 Mark III (model E137, firmware 1.7)

**The easiest next camera.** 32 of 42 spots found, including all eleven for stage 2, every one a strong match. The task entry matching ours is at 60039118, with the same 8192-byte stack. The developer command block we reuse for space is there too. Check that both are unused.

### E-M1 Mark II (E125, 3.7), E-M1X (E134, 2.4) and E-M1 Mark III (E139, 1.6)

Good matches for USB and live view pacing. On the E-M1 II the spare task with the 8192-byte stack we need is at 6003929C (the one at 60039280 has only 2048). The E-M1 II also has real USB tethering of its own (OM Capture), which is the best reference for how live view should behave.

On every camera here except the E-M5 III, the line that registers our commands (`register_live`) appears in several places, all listed in the maps.

### Any other model

Run stage 0. If it finds about 20 spots or more, follow the stages. If it finds only a few, your camera's firmware is from another family. The protocol and the PC side still apply, but the camera code has to be written from scratch.

## Every hook, with what we found

No mark = strong match, `~` = good, `?` = lead, `several` = in more than one place (see the map), `-` = no match found by the tool. Addresses are for exactly the firmware versions shown. Everything outside the E-P7 column is unproven on a camera.

| Stage | E-P7 | Name | What we use it for | How to recognise it | E-M5 III 1.7 | OM-5 1.2 | E-M1 III 1.6 | E-M1 II 3.7 | E-M1X 2.4 |
|---|---|---|---|---|---|---|---|---|---|
| 2 | 60CC6C83 | app_init | Starts our controller when the shooting app is built | Parent app constructor, just after its prologue | 60C4E1C2 | - | - | ?60D31367 | 60CE9431 |
| 2 | 60C409D0 | register_live | Registers 94BC and 94BD | The line that registers GetDeviceInfo | 6129E608 | several | several | several | several |
| 2 | 60C45D43 | dispatch | Sees every USB command first | The command switch, before the handler is looked up | 612A3976 | 614BE20D | 614681CC | 60CA04AD | 614AD38A |
| 2 | 60C45DAF | vendor | Lets our two commands through | Second lookup branch, for maker commands | 612A39E2 | - | - | 60CA051A | - |
| 2 | 60C45DDB | unknown | Unsupported command reply | Right after the maker command check | 612A3A0E | 614BE2A5 | 61468264 | ~60CA0550 | 614AD422 |
| 2 | 60C45E32 | response | Knows when a reply has really gone out | Where the response is sent | 612A3A65 | 614BE2FC | 614682BB | 60CA05B5 | 614AD479 |
| 2 | 60C45E60 | session | Session opened or closed | End of the command dispatcher | 612A3A93 | - | - | 60CA05E3 | - |
| 2 | 60C45CB0 | reset | USB reset ends the session | Reset case, next to the disconnect case | 612A38E3 | 614BE170 | 6146812F | 60CA041A | 614AD2ED |
| 2 | 60C45CC7 | disconnect | Cable pulled ends the session | Store to the link state halfword | 612A38FA | 614BE187 | 61468146 | 60CA0431 | 614AD304 |
| 2 | 60C46366 | cancel | A cancelled transfer ends the action | Cancel path that clears the session state | 612A3F94 | 614BE84F | 6146880E | 60CA0AD5 | 614AD9CC |
| 2 | 60C4B1A2 | db_open | Remembers the file list arguments, so Get photos can refresh the list | OpenSession, before the stock file database is opened | 612A8DB0 | 614C3A3E | ?6146D94D | ?60CA5B7B | ?614B2AEB |
| 3 | 60CC6DA6 | parent | Swaps MTP screen and shooting app | Event switch of the parent app | ~60C4E2E5 | - | - | ~60D314A5 | ~60CE9577 |
| 3 | 60CD049B | connect | Counts MTP starts the PC did not ask for | Where the MTP app reports success or failure | ~60C56D78 | - | - | ?60D3AF3A | 60CF0EF3 |
| 3 | 60CF5412 | resume | Starts MTP again after the shooting app has ended | End of the shooting app, where its display is released | - | - | - | - | - |
| 3 | 60C95E4A | unmount | Notices the card going away | Just before the media notification text | 60C3A452 | - | - | 60CFA1A3 | 60CD527E |
| 3 | 601169ED | key_guard | Keeps PC and camera buttons from colliding | Just after a key event is posted | - | 60130982 | 60131A6D | - | - |
| 3 | 60116C95 | deliver | Knows which camera buttons are down | Where key events are passed to the screen code | - | 60130C2A | 60131D4F | - | - |
| 3 | 60DE2134 | cursor | Which menu page and row is selected | Menu focus reset; page at object +64, column at +88 on the E-P7 | ?60D61C29 | - | - | ?60E48CBF | - |
| 3 | 60E0EE2E | rebind | Same, after coming back from a sub-page | Menu return path | ?60D90BE3 | - | - | ?60E7935C | ?60E66297 |
| 3 | 60CF3893 | lever shutdown | Power lever works normally during a session | Lever shutdown path | - | - | - | - | - |
| 3 | 60E0F23A | tab default | Which menu tab is open | Where a menu is first built | 60D90FEF | ?60DD4AD9 | ?60D7D348 | 60E79768 | 60E66B97 |
| 3 | 60E0F2CB | tab selected | Which menu tab is open | Where a tab is chosen | 60D91080 | - | - | 60E797F9 | ?60E66C28 |
| 4 | 6091E285 | done313 | Counts finished photos | Recorder event 313 | ?60962974 | - | - | - | - |
| 4 | 6091E41D | err341 | Counts recording errors | Recorder event 341 | ?60962CE5 | - | - | ?6095A7EB | - |
| 4 | 6091EDDA | record | Counts finished recordings | RecordDone, before the event number is loaded | 609639E3 | - | - | 6095B1E2 | 609E68CF |
| 4 | 603EC880 | qualified JPEG close | Counts a JPEG only when the file closed properly | Result check after the file close; file type at +78 on the E-P7 | - | - | - | - | - |
| 6 | 6054D365 | live view choice | Sends live view to the rear screen and USB together | The only caller of the live output choice | ~60558D9C | ?6058FCD6 | ?6055F9E7 | ~6056D21E | ?6057705B |
| 6 | 603ECFE8 | keep picture memory | Keeps the memory USB pictures come from, also at a fixed ISO | Layout choice (0, 1 or 2) made at every live view start | ~60409B09 | - | - | - | ?60436C64 |
| 6 | 6030BC67 | live view size | Full VGA during a session | Size code while a live view settings record is built | 60327AFC | ?60339EF9 | 60336E44 | ~603438D7 | 603522DC |
| 6 | 6032A1E5 | adopt | Notes each live view job | Before the rate is chosen | - | 60359D17 | 6035618C | - | 603710A5 |
| 6 | 60324F72 | get_slot | Gives the encoder our buffer | Encoder output buffer getter | 60343FF7 | - | - | - | - |
| 6 | 60324FA9 | publish | Marks a finished frame as ready | Encoder result check | 6034402E | - | - | - | - |
| 6 | 60332FC9 | joined | Frees the job | Worker join after a frame | 60352BA1 | 603641F5 | 6035FF37 | 6036F669 | 6037AC79 |
| 6 | 6030A15F | picker force | Frame rate change takes effect | Size and forced recalculation | - | ?6033831F | ?60335269 | - | ?603507AE |
| 6 | 60307A8C | picker limit | Frame rate limit | Combined output rate limit | - | - | - | - | - |
| 6 | 60307ACA | picker decide | Final frame rate | After the rate is clamped | - | - | - | - | - |
| 6 | 6030B7F9 | picker pace | Frame pacing | Through-view divider | 60327639 | ?60339A83 | 603369D3 | 6034335E | 60351F17 |
| 6 | 60C7F4B1 | movp | Steps aside for movie playback | Playback state getter | ~612C3BB2 | ~614E17D9 | ~614901CD | - | ~614D52C2 |
| 6 | 60C7F4E3 | movp_set | Same | Playback state setter | ~612C3BE4 | ~614E180B | ~614901FF | - | ~614D52F4 |
| 6 | 60BD806D | wifi | Steps aside for Wi-Fi live view | Wi-Fi live view admission | - | 61435E2B | 613E325B | - | - |
| 6 | 60BD80B4 | wifi_set | Same | Wi-Fi state change | 6122B47E | 61435E72 | 613E32A2 | ~60C1C51C | 61426E35 |
| 6 | 60BD809E | wifi_error | Same | Wi-Fi refusal path | 6122B468 | 61435E5C | 613E328C | - | 61426E1F |

**A few more changes the tool can't match, so find these by hand:**

| Stage | E-P7 | What it is | How to find it | Found by hand |
|---|---|---|---|---|
| 2 | 60038F8C | Our worker task, in the task table | An entry whose code is only a return. Check that nothing starts it, and that the stack is big enough | E-M5 III 60039118, E-M1 II 6003929C |
| 3 | 60CC9692 | Event filter of the parent app. Drops PLAY on the camera body during a session | Where the parent app logs an incoming event | - |
| 3 | 61198D3C | Event table entry: what a half press does in playback | The playback screen's event table, event 69 | - |
| all | 60A9A918, 60A9A920, 60A9A928 | Switches off the developer commands whose space we reuse | The `api`, `starttimer`, `stoptimer` name table | E-M5 III 60AD3328, E-M1 II 60AD22E8 |

The remaining 11 of our 59 hooks are inside our own code. They're at the top of [listing.txt](../firmware/listing.txt), with the Olympus routines we use and where we call each one.

## When your port works

Please share the edit list, the port map and your test notes, never firmware files. Add your camera to the README only with the tests you actually ran. [Credits](../README.md#credits)
