# Checks

None of these needs a camera. Run them from the folder that contains `PC`.

## Is my copy complete?

~~~powershell
Get-Content SHA256SUMS | ForEach-Object { $h,$f = $_ -split '  ',2; if ((Get-FileHash -LiteralPath $f).Hash -ne $h) { "Changed: $f" } }
python -B PC\run.py check
~~~

The first prints nothing when all files match.

## After changing something

| You changed | Run |
|---|---|
| Anything in `PC` | `python -B PC\bodies\ep7-11\tests\run_tests.py`, `python -B automation\check_mock.py` |
| Commands, scripts or guides | `python -B checks\test_guides.py` |
| `firmware` | `python -B firmware\test_build.py OFFICIAL.BIN`, `python -B firmware\test_merge.py OFFICIAL.BIN`, `python -B firmware\test_pack.py OFFICIAL.BIN` |
| `checks` | `python -B checks\test_anchors.py`, `python -B checks\test_load_order.py` (add `OFFICIAL.BIN` to test our own build too), `python -B checks\test_client.py`, `python -B checks\test_fetch.py`, `python -B checks\test_release.py` |

`OFFICIAL.BIN` is the maker's complete E-P7 1.1 download.

## Tools

| Tool | What it does |
|---|---|
| `firmware_fit.py FILE` | Says what a firmware file is and what to do with it |
| `find_anchors.py EP7 OTHER` | Finds our places in another camera's firmware. See [Porting](../docs/PORTING.md) |
| `load_order.py check BUILD OFFICIAL` | Finds jumps into code the camera hasn't loaded yet, which make it restart at switch-on. Run it on every changed firmware. `show OFFICIAL` prints a camera's sections. See [Porting](../docs/PORTING.md#check-the-loading-order) |
| `load-order-reviewed.json` | The places in our own E-P7 build that tool asks about, already settled on a camera |
| `../firmware/pack.py` | Opens a maker's firmware file and closes it again, for ports |
| `results.json` | Versions and hashes of this release |
