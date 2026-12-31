"""Open the real window, use it as a person would, and keep a picture of every page.

    python tests/window_check.py <documental program> <documental-cli program> <folder for the pictures>

It runs on a data folder of its own, and only where CI is set: it opens windows. The window is driven through its
control channel (documental --control), so nothing else on the screen is touched. Standard Python is enough.
"""
import base64
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
bad = []


def check(name, ok, why=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {str(why)[:600]}"), flush=True)
    if not ok:
        bad.append(name)
    return ok


class Window:
    def __init__(self, control, pictures):
        told = json.loads(control.read_text(encoding="utf-8"))
        self.pictures = pictures
        self.line = socket.create_connection(("127.0.0.1", told["port"]), timeout=60)
        self.read = self.line.makefile("r", encoding="utf-8")
        self.n = 0
        self.ask("auth", token=told["token"])

    def ask(self, method, **params):
        self.n += 1
        self.line.sendall((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n").encode())
        said = json.loads(self.read.readline())
        if "error" in said:
            raise RuntimeError(f"{method} {params}: {said['error'].get('message')}")
        return said["result"]

    def state(self):
        return self.ask("ui.state")

    def labels(self, query=None):
        found = self.ask("ui.inspect", **({"query": query} if query else {}), limit=400)
        return found.get("widgets", found) if isinstance(found, dict) else found

    def has(self, text):
        return bool(self.labels(text))

    def press(self, text):
        """Click the first widget whose label begins with `text`."""
        for w in self.labels(text):
            if str(w.get("label") or "").startswith(text) and w.get("role") not in ("Label", "TextRun") and not w.get("disabled"):
                self.ask("ui.click", id=w["id"])
                return True
        for w in self.labels(text):
            r = w.get("rect")
            if r:
                self.ask("ui.click", x=(r[0] + r[2]) / 2, y=(r[1] + r[3]) / 2)
                return True
        return False

    def until(self, test, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if test():
                    return True
            except RuntimeError as e:
                print("   ", e)
            time.sleep(0.5)
        return False

    def picture(self, name):
        time.sleep(0.8)
        shot = self.ask("ui.screenshot")
        (self.pictures / f"{name}.png").write_bytes(base64.b64decode(shot["png_base64"]))


def main():
    if not os.environ.get("CI"):
        raise SystemExit("this check opens windows, so it runs only on a machine of the cloud build (CI is not set)")
    program, cli, pictures = (Path(a).resolve() for a in sys.argv[1:4])
    pictures.mkdir(parents=True, exist_ok=True)
    room = Path(tempfile.mkdtemp(prefix="documental-window-"))
    files, control = room / "files", room / "control.json"
    env = {**os.environ, "DOCUMENTAL_DATA": str(room / "data"), "PYTHONUTF8": "1"}
    made = subprocess.run([cli, "engine", "script", json.dumps({"path": str(HERE / "demo_files.py"), "argv": [str(files)]})], env=env, capture_output=True, text=True, encoding="utf-8")
    if not check("the engines make the papers", (files / "Letter.docx").exists(), made.stdout + made.stderr):
        return 1
    log = open(room / "window.log", "w", encoding="utf-8")
    t = time.time()
    app = subprocess.Popen([program, "--control", str(control), "--language", "en"], env=env, stdout=log, stderr=log)
    try:
        while not (control.exists() and control.stat().st_size) and app.poll() is None and time.time() - t < 90:
            time.sleep(0.1)
        if not check("the window opens", control.exists() and app.poll() is None, (room / "window.log").read_text(encoding="utf-8")):
            return 1
        print(f"     {time.time() - t:.1f} s")
        w = Window(control, pictures)
        w.ask("ui.resize", width=1400, height=880)
        if check("the first page shows its tasks", w.until(lambda: w.has("PDF tools") and w.has("My signature"), 40), [x.get("label") for x in w.labels()][:60]):
            w.picture("01-home")
        report = files / "Harbour Garden report.pdf"

        w.ask("ui.open", path=str(report))
        check("a PDF opens", w.until(lambda: len(w.state()["documents"]) == 1 and w.state()["active"] and not w.state()["active"]["page_errors"]), w.state())
        w.picture("02-pdf")
        w.ask("ui.set", key="mode", value="edit")
        check("editing makes its own copy", w.until(lambda: any("editable" in (d["name"] or "") for d in w.state()["documents"]), 90), w.state()["documents"])
        check("and says how close it is", w.until(lambda: any(re.match(r"Match \d", str(x.get("label") or "")) for x in w.labels("Match")), 60))
        w.picture("03-edit")
        check("the original stays as it was", report.exists() and (files / "Harbour Garden report - editable.pdf").exists(), list(files.iterdir()))

        before = len(w.state()["documents"])
        w.ask("ui.open", path=str(files / "Letter.docx"))
        check("a Word document opens", w.until(lambda: len(w.state()["documents"]) > before and "Letter" in str(w.state()["documents"][-1]["name"]), 90), w.state())
        w.picture("04-word")
        w.ask("ui.open", path=str(files / "Harbour.png"))
        w.until(lambda: len(w.state()["documents"]) > before + 1, 60)
        w.picture("05-picture")

        w.ask("ui.set", key="home", value="on")
        for name, card, holds in (("06-pdf-tools", "PDF tools", "Merge"), ("07-picture-tools", "Picture tools", "Crop"), ("08-translate-file", "Translate a file", "Choose files")):
            ok = w.press(card) and w.until(lambda: w.has(holds), 20)
            check(f"“{card}” opens", ok, [x.get("label") for x in w.labels()][:80])
            w.picture(name)
            w.ask("ui.key", key="Escape")
            time.sleep(0.5)
            w.ask("ui.set", key="home", value="on")
        # on a file: from Home these two would ask Windows or macOS for one, in a window of the system's own
        w.ask("ui.open", path=str(report))
        w.until(lambda: w.has("My signature…"), 20)
        check("the signature opens on a file", w.press("My signature…") and w.until(lambda: w.has("Add a signature") or w.has("signature picture"), 20), [x.get("label") for x in w.labels()][-60:])
        w.picture("08-signature")
        w.ask("ui.key", key="Escape")
        time.sleep(0.5)
        check("a task that needs a model offers it", w.press("Translate…") and w.until(lambda: w.has("Into"), 20) and w.press("Start") and w.until(lambda: w.has("Download"), 60),
              [x.get("label") for x in w.labels()][-60:])
        w.picture("09-translate")
        w.ask("ui.key", key="Escape")
        time.sleep(0.5)
        w.ask("ui.set", key="home", value="on")
        w.ask("ui.set", key="language", value="ar")
        check("Arabic, from right to left", w.until(lambda: w.has("أدوات PDF"), 20), [x.get("label") for x in w.labels()][:60])
        w.picture("10-home-arabic")
        w.ask("ui.open", path=str(files / "تقرير الحديقة.pdf"))
        check("an Arabic file with an Arabic name opens", w.until(lambda: "تقرير" in str(w.state()["documents"][-1]["name"]), 60), {k: w.state()[k] for k in ("documents", "pending_opens")})
        w.picture("11-pdf-arabic")
        w.ask("ui.set", key="theme", value="dark")
        w.picture("12-dark")
        w.ask("ui.quit")
        check("it closes when told", w_closed(app), f"exit code {app.poll()}")
    except Exception as e:      # the pictures and what passed are still worth having
        check("the window answers to the end", False, f"{type(e).__name__}: {e}\n" + (room / "window.log").read_text(encoding="utf-8", errors="replace")[-1500:])
    finally:
        if app.poll() is None:
            app.kill()
    print("\n" + ("OK the window" if not bad else "FAIL " + ", ".join(bad)))
    return 1 if bad else 0


def w_closed(app):
    try:
        return app.wait(20) == 0        # a crash while it closes is not closing
    except subprocess.TimeoutExpired:
        return False


if __name__ == "__main__":
    sys.exit(main())
