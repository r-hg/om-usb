# om-usb protocol 2

How the PC and the camera talk. Used by firmware U5 and later. You only need this page to write another client, or to port the camera side. To automate the camera, use the [scripts or the web interface](../automation/README.md) instead.

All numbers are 32-bit little-endian unless noted. Codes are hexadecimal, action numbers decimal.

## Rules

* One program owns the USB link and sends one command at a time.
* The PC uses seven USB commands and no others: 1004, 1005, 1007, 1008, 1009 (list and read files), **94BC** (read status or screen) and **94BD** (act). Never send FormatStore, deletes, uploads or maintenance commands.
* Read status before every action. A reply to an action only means "received". Read status until it shows the result.
* **Never repeat an action whose result you don't know.** Read status first. This matters most for action 3, the shutter.
* Check the magic, generation and marker on every status. A matching marker shows that the firmware is compatible. It doesn't prove which camera it is.

## A session

| Step | PC sends | Camera |
|---|---|---|
| 1 | Status | Phase 0 or 7, word 9 = 0, no fault |
| 2 | Action 1, connect | Closes its MTP screen, opens the ordinary shooting screen. Phase 1, then 2 |
| 3 | Live view, screen reads, keys, settings, photos, in any order | Its own buttons work throughout |
| 4 | Action 4, hand back | Phase 5, 6, then 7. File copying works again |

Files can only be listed and copied **outside** a session. *Get photos* therefore hands back, copies, checks and connects again.

A session ends after a hand back, a cable pull (the E-P7 then restarts, which is normal), or about three minutes without any contact from the PC. After that silence, unplug and replug before connecting again. A photo taken on the camera, an open menu, a missing frame or a slow save never ends a session.

## 94BC · read

**Status:** one parameter, 314C5045. Reply 2001 and 224 bytes: the 56 words listed under Status below.

**Everything else:** five parameters [314C5045, 53430000 + selector, generation, offset, length].

| Selector | Length | Content |
|---|---:|---|
| 0 | 8 | Plane now shown, changed flag, hidden (u16), GUI state |
| 1 | 492 | Three 164-byte display records |
| 2 | 24 | Six screen memory record numbers |
| 3 | 96 | Six 16-byte records: address and plane (u32), then row width, rows, x, y (u16) |
| 4, 5, 6 | 128, 1024, 128 | Colour tables, RGBA, alpha 0-32 |
| 7 | 984 | Focus boxes chosen by the camera. Byte 0 = kind. From byte 12, up to 121 boxes of centre x, centre y, width, height (u16) in a 640 x 480 picture. Count at byte 980 |
| 8-13 | up to 262144 | One screen plane. Offset and length divisible by 4, offset + length at most 537600. **Rows are always 896 bytes apart**, even when record 3 says 720 |
| 14 | 153616 | Next live view picture. The offset is the rate code (below) |
| 15 | 4 | Rate asked for, rate in use, frames per second decided, watchdog: one byte each |
| 16 | 128 | Session block (below) |
| 17 | 256 | Reserved for photo records. Not implemented: word 20 of the session block is 0 |

Reply 2019 means "busy, ask again later", for example while a photo is being taken or saved. Read records 0-3 before and after a screen copy and throw the copy away if they changed.

**Live view pictures** start with four words: 314A564C, generation, picture number, JPEG length. **Length 0 means no new picture yet.** It's a normal answer, for example while a menu is open. Otherwise the JPEG follows.

**Rate code** = 2 x frames per second, plus 1 to show live view on the PC only. Use 0 (automatic), 30 or 60, or 1, 31 or 61 for PC only. Firmware refuses 10, 20 and 25.

**Session block, selector 16.** Readable on any screen, during saves and recordings. Reading it also tells the camera the PC is still there, so read it at least once a minute. FFFFFFFF = not available.

| Word | Content |
|---|---|
| 0, 1 | 324C5045, generation |
| 2 | Flags: bit 0 session on, 1 camera shutter keys live, 2 live view running, 3 saving, 4 half press down, 5 full press down, 6 recording, 7 exposing, 8 picture memory used elsewhere |
| 3 | Low half: screen number. High half: release state |
| 4 | Bytes: rate asked for, rate in use, frames per second, 0 |
| 5, 6, 7 | Pictures published, times there was none, last reason |
| 8, 9 | Time of the last picture, time now (30-bit microsecond counter) |
| 10 | **Photos saved in this session, from either side** |
| 11, 12 | When the current save started (0 = none), recording errors |
| 13-19 | Memory diagnostics |
| 20-31 | 0 |

## 94BD · act

Five parameters: [314C5045, action + argument x 256, nonce, generation, sequence]. No data. Use the sequence in word 2 of the status you just read. Make a new random nonce (not 0) for each connect and keep it until the hand back.

The action is done when status shows the sequence one higher, the same generation and nonce, words 14 and 16 clear, and no fault or refusal.

| Action | Argument | What it does |
|---|---|---|
| 1 | bit 0: camera shutter keys stay live (normally 1) | Connect |
| 2 | - | Retired, always refused |
| 3 | 0 | Take one photo. Only on the shooting screen with nothing pending. Phase 3, then 2 |
| 4 | 0 | Hand back |
| 5 | 0 | Recover a stuck session. Never during a save |
| 6, 7 | key code | Key down, key up. Always send the up |
| 8, 9 | steps + 5 | Front and rear dial, -5 to +5 |
| 10 | setting ID | Read a setting. The value arrives in word 43 |
| 11 | setting ID + (value number x 65536) | Change a setting, from the profile's list only. Check word 43 |
| 12 | - | Change shooting mode: switched off |
| 13 | 0 | Release a key the PC still holds |

Refusal 129 means a camera button is being held. A navigation key may be tried again after a moment. The shutter may not.

Key codes, setting IDs and allowed values are in the [profile](../PC/bodies/ep7-11/profile.json). PLAY and mode changes from the PC are refused on both sides. So are keys on unknown, format, reset, erase, update, pairing and service screens.

## Status

The table names logical words. Use the profile's wire order before interpreting them.

| Code and meaning | Code and meaning | Code and meaning | Code and meaning |
|---|---|---|---|
| **0** signature | **1** generation | **2** sequence | **3** nonce |
| **4** phase | **5** fault | **6** observed | **7** stage |
| **8** leg | **9** held | **10** parent | **11** pc |
| **12** subapp | **13** pinned_generation | **14** pending | **15** transaction |
| **16** go | **17** ticket | **18** acknowledged | **19** keys |
| **20** jpeg | **21** event313 | **22** record_done | **23** record_error |
| **24** count_before | **25** count_after | **26** connects | **27** unmounts |
| **28** blocked_count | **29** blocked_op | **30** task | **31** wait_gate |
| **32** cursor | **33** history_phase | **34** history_stage | **35** history_gate |
| **36** history_value | **37** screen | **38** release | **39** selector_marker |
| **40** recoveries | **41** prior_nonce | **42** refusal | **43** refusal_value |
| **44** parent_event | **45** progress | **46** media | **47** display |
| **48** state28 | **49** application | **50** manager_enable | **51** manager_mode |
| **52** manager_phase | **53** plan | **54** prior_fault | **55** prior_value |

* 0–9 identify the protocol, owner and current progress. Word 5 is the active fault, 6 its observation, 7 the last stage. Word 8 is always 3 while connected. Word 9 must be 1 for controls.
* 10–18 track parent, PC, application, generation lock and action / return handshake. Treat opaque values as diagnostics only. Verify 14 and 16 are clear and no unresolved ticket remains. Word 19 combines key debt and the manual key in the upper half.
* 20–25 count JPEG closes, finished photos, RecordDone, recording errors and database objects, for the whole session. 26–27 count unexpected USB connects and card unmounts. 28–30 record blocked transfers, opcode and worker.
* 31–36 carry wait reason, value and retained phase / stage / fault / observation. Only while held on the recognized menu, interpret 31 as cursor reason, 32 as page in bits 0–7, level in 8–15 and item in 16–31, 33–34 as column diagnostics. Zero means unknown. Cache at 45 high byte can lag. A displayed cursor alone never grants permission.
* The button assignment overlay uses word 36 only while connected in phase 2, with word 35 zero, word 36 bit 31 set, and either the menu active or word 33 zero. Bits 16–30 carry Fn and bits 0–15 AEL. Otherwise report Unavailable and preserve the diagnostic interpretation.
* 37–45 cover GUI, release, selector low half and build marker high half (`553B` in U5f), recovery count, prior nonce, refusal and observed value, parent event and progress bits. Refusals and latched faults differ. A write result uses 43. During return, progress bits 19 and 20 indicate transition wait and recovery post.
* 46–52 report worker samples of media, display, state, application and manager. Word 53 low byte is half-press flags (bit 0 seen, bit 1 backstop), bits 8–15 source, high half expected files. Sources 1–7 denote single, focus bracket, pending stack, AE bracket, unverified plan, confirmed stack and failed stack. Reserve unsupported sources. Reject unverified plans and require the current profile's proof. Words 54–55 are prior fault history.

### Phases

| Number | Meaning | Number | Meaning |
|---|---|---|---|
| **0** | Idle in MTP | **5** | Handing back |
| **1** | Connecting | **6** | Checking MTP |
| **2** | Connected | **7** | Returned |
| **3** | Saving a photo | 4, 8 | Never used in protocol 2 |

### Stages

| Code and meaning | Code and meaning | Code and meaning |
|---|---|---|
| **0** idle | **1** admitted | **2** draining transfers |
| **3** STILL queued | **4** shooting ready | **5** armed |
| **6** half down | **7** full down | **8** keys up |
| **9** save drained | **10** return checks | **11** PC queued |
| **12** camera end acknowledged | **13** ticket consumed | **14** display requested |
| **15** MTP ready | **16** refreshing DB | **17** DB reopened |
| **18** receipt complete |  |  |

### Faults and refusal gates

Numbers never change meaning, even when a build no longer uses them. Word 5 holds a fault (the session has a problem), word 42 a refusal (this request was turned down, nothing happened).

| Code and meaning | Code and meaning | Code and meaning |
|---|---|---|
| **0** none | **1** protocol signature | **2** status parameter count |
| **3** operation or parameter count | **4** session generation | **5** sequence |
| **6** action outstanding | **7** earlier stop | **8** nonce |
| **9** action out of order | **10** wrong leg | **11** loop task |
| **12** loop reboot | **13** link transition | **14** runner key held |
| **15** runner active | **16** runner job | **17** foreign loop state |
| **18** loop job | **19** parent missing | **20** PC missing |
| **21** sub-app missing | **22** database inactive | **23** second database active |
| **24** database buffer | **25** database ID | **26** previous fault |
| **27** generation changed | **28** unexpected connect | **29** unexpected unmount |
| **30** lever route | **31** USB Auto setting | **32** TPC mode or link |
| **33** MTP selector | **34** session closed | **35** MTP not open |
| **36** cable flag | **37** connected predicate | **38** pending request |
| **39** follow-up request | **40** transport reset or cancel | **41** early close |
| **42** session changed | **43** TPC reset | **44** disconnect |
| **45** reply lost | **46** response code | **47** transaction mismatch |
| **48** task start | **49** unplug or service stop | **50** release disable failed |
| **51** release still enabled | **52** return phase | **53** PC start event |
| **54** return selector event | **55** sub-app changed | **56** stale ticket |
| **57** missing camera end | **58** return request | **59** return event |
| **60** transfer active | **61** opcode active | **62** owner |
| **63** transition | **64** PC changed | **65** active object |
| **66** PC start state | **67** retained sub-app | **68** sub-app backlink |
| **69** PC row | **70** PC vtable | **71** PC queue |
| **72** release in MTP | **73** release in shooting | **74** display 1 |
| **75** display 2 | **76** GUI | **77** mount |
| **78** SD work | **79** selected slot | **80** card presence |
| **81** card status | **82** media access | **83** media writing |
| **84** capture busy | **85** host deadline | **86** action guard |
| **87** half down | **88** full down | **89** sleep failure |
| **90** record error | **91** resume timeout | **92** database rebuild |
| **93** object count | **94** full up | **95** half up |
| **96** unexpected JPEG | **97** unexpected 313 | **98** unexpected RecordDone |
| **99** JPEG close count | **100** 313 / retirement count | **101** RecordDone count |
| **102** database count query | **103** TPC lock | **104** TPC unlock |
| **105** unsupported physical dial (before claim) | **106** AP picker OK did not complete | **107** hand-back waiting for media writes |
| **108** hand-back waiting for display change | **109** hand-back waiting for state 0x28 | **110** half-press still set after the retry |
| **111** shooting app unavailable or in transition | **112** live key still held | **113** uncertain return ticket or database state |
| **114** invalid key, dial, setting or operation | **115** different key held | **116** blocked or unknown screen or key context |
| **117** blocked or ambiguous menu cursor | **118** key post failed | **119** setting mismatch, no retry |
| **120** remote entry and dial restoration unverified | **121** remote write unverified or SID not writable | **122** setting value refused |
| **123** waiting for stable recording counts | **124** stack job not terminal or wrong attempt | **125** restore incomplete, keep current owner |
| **126** return dial to its original position | **127** retired stack missing composite | **128** no verified fixed output plan | **129** a camera button is being held, try again |

### Menu cursor reasons

| Code and meaning | Code and meaning |
|---|---|
| **0** accepted | **1** remote settings lease |
| **2** display changed | **3** invalid column |
| **4** column class | **5** unsupported page or cache mismatch |
| **6** main viewer | **7** child viewer |
| **8** column binding | **9** focus or index bounds |
| **10** row list | **11** picker or parent |
| **12** picker setting ID | **13** column changed |
| **14** picker count | **15** picker index |

Use a positive screen and page allowlist. Block erase, pairing, reset, format, update, service, unsupported pickers and unknown contexts. Use only the profile's navigation rules, including allowed rows, directions and playback restrictions. A supported menu escape is a short half-press tap of at most 150 ms, never an indefinite down. A blocked screen may require physical intervention. Never automate an attempt to clear a warning or force leave. Snapshot originals before the first remote write and confirm their exact restoration before declaring success.
