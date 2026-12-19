"""Offline check for a person or an AI: the script runner and the web interface, both on the simulator. No camera, no choices to make."""
import json
import os
import shutil
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
REPEAT = 3
TARGET = "Mock camera through the U5 helper"
LINES = ("connect", "expect screen shooting", "key INFO", "expect screen shooting", "handback")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def grade(report):
    """Apply stricter evidence checks than the generic runner's exit status."""
    summary = json.loads(report.read_text(encoding="utf-8"))
    require(isinstance(summary["caps"], list) and {"connect", "key", "handback"} <= set(summary["caps"]),
            "Missing control capabilities")
    require(summary["script"] == "hold.ep7" and summary["target"] == TARGET,
            "Unexpected script or target")
    require(Path(summary["folder"]).resolve() == report.parent.resolve(), "Wrong run directory")
    require(summary["stopped"] is None and summary["notes"] == [], "Stop or notes need review")
    for field in ("repeat", "ran", "passed"):
        require(type(summary[field]) is int and summary[field] == REPEAT, "Unexpected " + field)
    require(summary["tally"] == {str(i): "PASS" for i in range(1, REPEAT + 1)}, "Bad tally")
    rows = (report.parent / "steps.jsonl").read_text(encoding="utf-8").splitlines()
    require(len(rows) == REPEAT * len(LINES), "Incomplete or extra steps")
    for pos, raw in enumerate(rows):
        row = json.loads(raw)
        iteration, index = divmod(pos, len(LINES))
        require(type(row["iteration"]) is int and type(row["index"]) is int and
                (row["iteration"], row["index"], row["line"]) ==
                (iteration + 1, index + 1, LINES[index]), "Wrong step at row %d" % (pos + 1))
        require(row["ok"] is True and row["result"] == "ok", "Failed step at row %d" % (pos + 1))
        require(isinstance(row["screen"], str) and isinstance(row["detail"], str) and
                row["files"] == [] and type(row["time"]) in (int, float) and
                type(row["ms"]) in (int, float) and row["ms"] >= 0,
                "Incomplete step evidence at row %d" % (pos + 1))
        if LINES[index] == "handback":
            require(row["screen"].startswith("0105 "), "Missing return to simulated MTP")
    return {"passed": REPEAT, "steps": len(rows), "summary": str(report)}


def web(env, log):
    """Connect, press a key, take a photo, copy it and hand back through the local web interface."""
    sys.path.insert(0, str(ROOT / "automation"))
    from client import Client
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-B", "PC/run.py", "mock", "serve", "--port", str(port)], cwd=ROOT, env=env,
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    try:
        c = Client("http://127.0.0.1:%d" % port, 60)
        for _ in range(120):
            try:
                state = c.state()
                break
            except OSError:
                require(server.poll() is None, "The simulator did not start")
                time.sleep(.25)
        require(state["simulated"] is True and state["connected"] is False, "Not the simulator")
        done = []
        for name, *args in (["connect"], ["key", "INFO"], ["get", "6"], ["shoot"], ["get_photos"], ["handback"]):
            reply = c.cmd(name, *args)
            require(reply["ok"] is True, "%s: %s" % (name, reply["reason"]))
            done.append(name)
        blocked = c.cmd("key", "PLAY")
        require(blocked["ok"] is False and not blocked["sent"], "PLAY was not refused")
        c.wait(lambda s: not s["connected"], 10)
        return done
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(server.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    result = {"ok": False, "mode": "mock", "stage": "setup"}
    try:
        require(len(sys.argv) == 1, "This offline example takes no arguments")
        folder = Path(tempfile.mkdtemp(prefix="om-usb-mock-")).resolve()
        result["root"] = str(folder)
        env = dict(os.environ, LOCALAPPDATA=str(folder), PYTHONUTF8="1")
        runs = folder / "results"
        for stage, args in (
            ("check", ["check"]),
            ("parse", ["mock", "check", "hold.ep7"]),
            ("run", ["mock", "run", "hold.ep7", "--repeat", str(REPEAT),
                     "--fast", "--no-learn", "--out", str(runs)]),
        ):
            result["stage"] = stage
            with (folder / (stage + ".log")).open("xb") as log:
                proc = subprocess.run([sys.executable, "-B", "PC/run.py", *args],
                                      cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=subprocess.STDOUT)
            require(proc.returncode == 0, "%s exited %d" % (stage, proc.returncode))
        result["stage"] = "grade"
        reports = list(runs.glob("*/summary.json"))
        require(len(reports) == 1, "Expected one fresh summary")
        result.update(grade(reports[0]))
        result["stage"] = "web"
        with (folder / "web.log").open("xb") as log:
            result["web"] = web(env, log)
        result.update(ok=True, stage="complete")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    if result["ok"]:
        shutil.rmtree(str(folder), ignore_errors=True)      # kept after a failure, for its logs
        result.pop("root"); result.pop("summary", None)
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
