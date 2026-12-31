"""Build Documental from this folder:

    python tools/build.py              the program, into build/Documental (Windows) or build/Documental.app (Mac)
    python tools/build.py --package    and the file people download, into dist/
    python tools/build.py --skip-cargo use the programs cargo built already

The parts it carries come first, with tools/fetch_parts.py. Windows needs Rust, Visual Studio's C++ tools and
Inno Setup 6; a Mac needs Rust and Xcode.
"""
import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"
APP, OUT, DIST = HOME / "app", HOME / "build", HOME / "dist"
PYTHON = HOME / "runtime" / "python" / ("bin/python3.12" if MAC else "python.exe")
VERSION = re.search(r'\[workspace\.package\]\s+version = "([^"]+)"', (APP / "Cargo.toml").read_text(encoding="utf-8"))[1]
# beside documental.exe: what Windows needs to find before the program's first line
WITH_PROGRAM = ("python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll")
# what no part of the app uses
UNUSED = ("__pycache__", "*.pyc", "*.pyi", "tests", "opencv_videoio_ffmpeg*.dll")


def cargo():
    env = {**os.environ, "DOCUMENTAL_REQUIRE_WINRES": "1", "MACOSX_DEPLOYMENT_TARGET": "13.0"}
    if MAC:
        env["PYO3_PYTHON"] = str(PYTHON)
    subprocess.run(["cargo", "build", "--release", "--locked", "-p", "documental", "-p", "documental-cli"], cwd=APP, env=env, check=True)


def copied(name, to, ignore=None):
    src = HOME / name
    if src.is_dir():
        shutil.copytree(src, to / name, ignore=ignore, symlinks=True, dirs_exist_ok=True)
    else:
        (to / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, to / name)


def parts(to):
    """Everything the program reads from its own folder, laid as it is in this one."""
    for name in ("engines", "grammar", "fonts", "models"):
        copied(name, to, shutil.ignore_patterns("__pycache__"))
    copied("LanguageTool", to)
    copied("runtime", to, shutil.ignore_patterns(*UNUSED))
    for name in ("app/assets/app-icon", "app/assets/tray"):
        copied(name, to)
    for language in ("ar", "en"):       # laid before the app is signed: it writes nothing in its own folder
        shutil.copy2(HOME / "grammar" / f"{language}.xml", to / "LanguageTool" / "org" / "languagetool" / "rules" / language / "grammar_custom.xml")
    # compiled once here: the first opening is as quick as the others, and nothing is written later
    subprocess.run([PYTHON, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", to / "engines",
                    to / "runtime/python/lib/python3.12" if MAC else to / "runtime/python/Lib"], check=False)
    licences = to / "licenses"
    licences.mkdir(exist_ok=True)
    for f in ("LICENSE", "NOTICE", "THIRD-PARTY.md", "app/LICENSE-MIT", "app/LICENSE-APACHE", "app/NOTICE", "app/ATTRIBUTION.md"):
        shutil.copy2(HOME / f, licences / Path(f).name)
    for f in (APP / "build-inputs/craft-fonts/fonts").rglob("OFL.txt"):
        shutil.copy2(f, licences / f"OFL-{f.parent.name}.txt")


def described(cli):
    """The built program describes its own fonts, so no computer of a user spends a minute on it."""
    subprocess.run([cli, "engine", "script", json.dumps({"path": str(HOME / "tools/describe_fonts.py"), "argv": []})],
                   env={**os.environ, "DOCUMENTAL_DATA": str(OUT / "describe-data")}, check=True)
    shutil.rmtree(OUT / "describe-data", ignore_errors=True)


def windows():
    to = OUT / "Documental"
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    parts(to)
    for exe in ("documental.exe", "documental-cli.exe"):
        shutil.copy2(APP / "target/release" / exe, to / exe)
    for dll in WITH_PROGRAM:
        shutil.copy2(HOME / "runtime/python" / dll, to / dll)
    described(to / "documental-cli.exe")
    return to


def mac():
    to = OUT / "Documental.app"
    shutil.rmtree(to, ignore_errors=True)
    inside = to / "Contents"
    (inside / "MacOS").mkdir(parents=True)
    (inside / "Resources").mkdir()
    parts(inside / "Resources")
    for name, exe in (("documental", "Documental"), ("documental-cli", "documental-cli")):
        shutil.copy2(APP / "target/release" / name, inside / "MacOS" / exe)
    described(inside / "MacOS/documental-cli")
    text = (APP / "packaging/macos/Info.plist.in").read_text(encoding="utf-8")
    sha = subprocess.run(["git", "-C", HOME, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    (inside / "Info.plist").write_text(text.replace("@SHORT_VERSION@", VERSION.split("-")[0]).replace("@VERSION@", VERSION).replace("@BUILD_SHA@", sha), encoding="utf-8")
    icons = OUT / "Documental.iconset"
    shutil.rmtree(icons, ignore_errors=True)
    icons.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            subprocess.run(["sips", "-z", str(size * scale), str(size * scale), APP / "assets/app-icon/ibnkabed/documental-2048.png", "--out",
                            icons / f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["iconutil", "-c", "icns", icons, "-o", inside / "Resources/Documental.icns"], check=True)
    return to


def signed(app):
    """Ad hoc: every library first, then the app. Without a paid Apple account macOS asks once, in Privacy & Security."""
    subprocess.run([sys.executable, HOME / "ci/version_guard.py", "number", app / "Contents/Info.plist"], cwd=HOME, check=True)
    code = []
    for f in app.rglob("*"):
        if f.is_file() and not f.is_symlink() and f.parent.name != "MacOS" and f.suffix != ".class":
            with open(f, "rb") as opened:
                if opened.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                    code.append(f)
    subprocess.run(["xattr", "-cr", app], check=True)
    subprocess.run(["chmod", "-R", "u+w", app], check=True)
    sign, unsigned = ["codesign", "--force", "--sign", "-", "--timestamp=none"], []
    for i in range(0, len(code), 60):
        if subprocess.run([*sign, *code[i:i + 60]], capture_output=True).returncode:
            for f in code[i:i + 60]:        # one by one, to name what it refuses
                one = subprocess.run([*sign, f], capture_output=True, text=True)
                if one.returncode and subprocess.run(["codesign", "--verify", "--strict", f], capture_output=True).returncode == 0:
                    print("kept its maker's signature:", f.name)      # OpenVINO's own libraries: valid, and codesign will not replace it
                    continue
                if one.returncode:      # a signature that no longer holds: off, then a new one
                    subprocess.run(["codesign", "--remove-signature", f], capture_output=True)
                    one = subprocess.run([*sign, f], capture_output=True, text=True)
                if one.returncode:
                    unsigned.append(f"{f.relative_to(app)}: {one.stderr.strip()}")
    if unsigned:
        raise SystemExit("not signed:\n" + "\n".join(unsigned))
    for f in (app / "Contents/MacOS/documental-cli", app):
        subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", f], check=True)
    subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    print("build", plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleVersion"], "signed", len(code) + 2, "programs")


def package(app):
    DIST.mkdir(exist_ok=True)
    if MAC:
        room = OUT / "dmg"
        shutil.rmtree(room, ignore_errors=True)
        room.mkdir()
        subprocess.run(["ditto", app, room / app.name], check=True)
        (room / "Applications").symlink_to("/Applications")
        file = DIST / "Documental-Mac.dmg"
        subprocess.run(["hdiutil", "create", "-volname", "Documental", "-srcfolder", room, "-ov", "-format", "ULMO", file], check=True)
        subprocess.run(["hdiutil", "verify", file], check=True)
        return file
    places = [Path(os.environ.get(v, "")) / tail for v, tail in (("ProgramFiles(x86)", "Inno Setup 6"), ("ProgramFiles", "Inno Setup 6"), ("LOCALAPPDATA", "Programs/Inno Setup 6"))]
    maker = next((p / "ISCC.exe" for p in places if (p / "ISCC.exe").exists()), None)
    if not maker:
        raise SystemExit("Inno Setup 6 is not installed")
    subprocess.run([maker, "/Qp", f"/DAppVersion={VERSION}", f"/DSourceDir={app}", f"/DOutputDir={DIST}", HOME / "packaging/Documental.iss"], check=True)
    return DIST / "Documental-Setup.exe"


def main():
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--package", action="store_true")
    ask.add_argument("--skip-cargo", action="store_true")
    given = ask.parse_args()
    if not given.skip_cargo:
        cargo()
    app = mac() if MAC else windows()
    if MAC:
        signed(app)
    if given.package:
        app = package(app)
    size = app.stat().st_size if app.is_file() else sum(f.stat().st_size for f in app.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"{app}  {VERSION}  {size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
