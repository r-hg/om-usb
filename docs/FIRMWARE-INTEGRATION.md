# Add om-usb to your own E-P7 firmware

You've changed your E-P7's firmware, or you use someone else's mod, and you want USB control as well. For a **stock** camera you don't need this page: follow the [User Guide](GUIDE.md). For **another camera model**, see [PORTING.md](PORTING.md).

Your firmware must be based on **E-P7 version 1.1**. Everything here runs on your PC. Nothing is sent to a camera or a card.

## 1. Try the merge

~~~powershell
python -B firmware\merge.py C:\private\MY_FIRMWARE.BIN C:\private\OLY_E_142_1100_0000_0000.BIN
~~~

The first file is yours: an update file, a package or a decoded main program. The second is the maker's complete download. The tool compares all three programs and tells you whether om-usb fits beside your changes. If it fits, build it into a new folder:

~~~powershell
python -B firmware\merge.py C:\private\MY_FIRMWARE.BIN C:\private\OLY_E_142_1100_0000_0000.BIN --out C:\private\merged
~~~

| Exit | Meaning | Next |
|---|---|---|
| 0 | It fits. With `--out`, the folder holds `merged-package.pkg` and `merge-report.json` | Sections 3 and 4, then test in the order of section 5 |
| 3 | Some changes collide. Each is listed with its address, kind and a suggested fix | Section 2 |
| 2 | Not based on E-P7 1.1, or it already has an older om-usb | Use a firmware without om-usb in it |
| 1 | A file can't be read | Check the paths and files |

The last line is always JSON, for scripts and AI helpers.

**What it guarantees:** your changes stay byte for byte, including a custom menu graphics part. Every om-usb change is either in place or reported. Every jump is checked again after a move. Taking om-usb out again gives your original file exactly. **What it can't know:** whether your code and ours use the same memory or the same Olympus routine at the same time. Section 3 covers that.

**Tried on two real custom firmwares** with more than 3,000 changed places, both containing Caduceus. Both merged with one automatic move. The merged build then passed the same 38 simulator cases as om-usb alone. It has **not yet been run on a camera**.

## 2. When something collides

| Kind | Meaning | Usual fix |
|---|---|---|
| `code space` | Your code sits where ours goes | Move one of them. See below |
| `hook` | Both change the same Olympus instruction | See "Two changes at one place" |
| `pointer` | Both change the same table entry | Decide who handles it, then pass on to the other |
| `memory` | Your code mentions memory we use | Use other memory in your code |

### Moving a piece

Any om-usb piece that sits in empty space can be moved. The tool corrects and re-checks every jump to it:

~~~powershell
python -B firmware\merge.py MY.BIN OFFICIAL.BIN --move 60210EA0:60210FE0 --out C:\private\merged
~~~

The new place must be empty in your firmware **and** loaded at start-up. Two small pieces, the 28-byte start-up guard (60210EA0) and the 25-byte picture memory rule (60210EC0), move by themselves when their place is taken. They have to stay in the first section, because it's loaded before the rest.

The large block in the old developer commands can't be moved this way. If your mod uses that space too, move your own code, or rebuild ours from the [listing](../firmware/listing.txt).

### Two changes at one place

Both mods replaced the same instruction with a jump. Chain them:

1. Keep one jump at the Olympus address, to the first piece of code.
2. Where that code goes back to Olympus, send it to the second piece instead.
3. The second piece does the original instruction once and returns. **The original instruction must run exactly once.**
4. Check what each piece expects in the registers and the flags.

Easiest order: take your hook out, merge, then add your hook back so it runs first and hands over to ours.

## 3. What om-usb uses

Leave these free and merging stays easy:

| What | Where |
|---|---|
| Code, in the retired developer commands | 607DA1F4-607DB964, 607E10B8-607E1AEF, 607E2610-607E3E91, 607E5410-607E67EF |
| Smaller pieces | 6004BA00-6004BFED, 60CC9692-60CC96CF, 60210EA0-60210ED8 |
| Developer command table (`api`, `starttimer`, `stoptimer`), switched off | 60A9A918-60A9A92B |
| Memory | A360FCA0-A360FEFF, A360EE6C-A360EE6F |
| USB commands | 94BC and 94BD |
| Task | Number 52 in the task table |

The exact list is in [edits.json](../firmware/edits.json), and every hook is explained at the top of [listing.txt](../firmware/listing.txt). **If your mod still uses the `sdk api` commands, it can't share a build with om-usb**, because that's where our code lives.

Also think about sharing in time. om-usb uses live view buffers, the USB link and the recorder's events. If your mod shoots by itself (bracketing, stacking), take its photos from the camera first and check that the PC counts them. Then try from the PC.

## 4. The PC app

**The normal PC app works with a merged build, with no changes.** The camera reports the same om-usb version.

**Your own menu items** need one small step. om-usb only opens menu rows it knows, so nobody formats a card by accident:

* **A new row on a known page** can be scrolled past but not opened. To allow it, make `PC\custom-menus.json`:

  ~~~json
  {"rows": {"80": [12001, 12002]}, "danger": [12002], "note": "My firmware 1.0"}
  ~~~

  `80` is the page number and `12001` the row's ID. The script step `walk look` lists every new row for you ([how](../automation/README.md#map-the-menus)). To see one by hand, start the app, press Connect, open the menu on the camera and move onto your row. Then run `python -B automation\client.py state` and read `page` and `item` under `cursor`. (On a tab, before you go into the page, `item` is 0.) Rows under `danger` can be passed but never opened. List anything that formats, resets, erases or updates. The file can't unlock rows om-usb already refuses. Check it with `python -B PC\run.py check`, which lists your rows or says what's wrong. Then restart the app.
* **A whole new page** is refused by the camera as well as the PC. You can use it on the camera, but the PC can't press keys there. To allow it, also change the page bits at 607DB3E0 (see "button policy data" in the listing).
* **New full-screen displays** are refused until their number is in `SAFE` in `pc\buttons.py` and in the camera's own list.

## 5. Test in this order

1. `python -B firmware\test_merge.py C:\private\OLY_E_142_1100_0000_0000.BIN` checks the merge tool itself.
2. Check that nothing can run before it's loaded at start-up ([why](PORTING.md#check-the-loading-order)). The last file is your own firmware, the one that already starts cleanly:

   ~~~powershell
   python -B checks\load_order.py check C:\private\merged\merged-package.pkg C:\private\OLY_E_142_1100_0000_0000.BIN --good C:\private\MY_FIRMWARE.BIN
   ~~~

   It should end with `0 to look at`. If `merge.py` made a `merged-MAIN.bin`, use that name.
3. Keep your last good update file on a spare card. Then follow the card steps in the [User Guide](GUIDE.md#sd-card-update) with two differences: copy `merged-package.pkg` to the card as `DCOLYMP\E1429999.BIN`, and compare its SHA-256 with `merged_file_sha256` in **your** `merge-report.json`, not with the number in that guide.
4. Without USB: switch on and off five times, then try **your own** features.
5. With USB: status, connect, INFO key, hand back.
6. One photo from the PC, then Get photos. Live view for five minutes. Your own shooting features while connected.
7. Stop at the first restart or stuck save, and note what you did.

## Publishing a firmware with om-usb

Share your **edit list** and a build script, never the built file: it contains the maker's code. Keep the [licence and notices](../README.md#licence) with our part. Say which om-usb version you merged and what you tested on a camera.

**Planning a new mod?** Put your code in other space, avoid the table in section 3, and run `merge.py` as part of your build. Then your users get both.

## If your firmware already has its own USB control

Keep it. Either make it speak our [protocol](PROTOCOL.md), so the app and scripts work as they are, or write a small adapter on the PC. Don't run two USB controllers in one firmware.
