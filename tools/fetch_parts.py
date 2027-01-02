"""Bring the parts Documental is built with and carries, each from its maker's own page at one fixed version:

    python tools/fetch_parts.py            everything this system still lacks
    python tools/fetch_parts.py --check    is every part of every system on the web, for Python packages too

    runtime/python       Python 3.12 and requirements.txt
    runtime/llama        llama.cpp, and its door built from app/native/llm/shim.c
    runtime/tesseract    Tesseract and its English and Arabic data (Windows; a Mac reads with Apple's own reader)
    LanguageTool         LanguageTool 6.6 on its own Java, with the rules of grammar/
    fonts                the open font families, from this repository's branch `fonts`
    app/build-inputs     craft-fonts, whose faces the window is built with

A download is used only when its SHA-256 is the one written here.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"
SYSTEM = "mac" if MAC else "windows"
LLAMA = "b13689"
JAVA = "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jre_"
GGML = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA}/llama-{LLAMA}-bin-"
CRAFT_FONTS = ("https://github.com/storytold/craft-fonts.git", "b076417b5880bd4154bd22f00695b1d28c6bea83")
PARTS = {
    "windows": {
        "python": ("https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip", "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"),
        "llama": (GGML + "win-vulkan-x64.zip", "3511cbf8e60bcaa85bc11d5ad52ac5f1524992f76ff96f260975c1d8215c00f5"),
        "java": (JAVA + "x64_windows_hotspot_21.0.13.1_2.zip", "e15ee1e54a5a3b38027a09cedfa87bc3348d7dd3ce50866dd3d9671d7fffc6c1"),
        "tesseract": ("https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe",
                      "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"),
    },
    "mac": {
        "python": ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
                   "cpython-3.12.16%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz",
                   "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"),
        "llama": (GGML + "macos-arm64.tar.gz", "f32c2a356a543af62a5b0ac607fed704271279d1dba05ce4650268f40adb0a19"),
        "java": (JAVA + "aarch64_mac_hotspot_21.0.13.1_2.tar.gz", "848feb1906c7de79de4f8391636042193fbd46eff86e26299506c4656f62c260"),
    },
}
ARABIC_READER = ("https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/ara.traineddata", "ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896")
LANGUAGETOOL = ("https://languagetool.org/download/LanguageTool-6.6.zip", "53600506b399bb5ffe1e4c8dec794fd378212f14aaf38ccef9b6f89314d11631")
KEPT_LANGUAGES = ("ar", "en")
OTHER_LANGUAGES = ("asturian-pos-dict", "catalan-pos-dict", "dutch-pos-dict", "french-pos-dict", "german-pos-dict", "hanlp", "languagetool-ga-dicts",
                   "lucene-gosen-ipadic", "morfologik-crh-lt", "morfologik-ukrainian-lt", "morphology-el", "portuguese-pos-dict", "spanish-pos-dict")
# what each part must hold to count as here
MARKS = {
    "python": ("runtime/python/lib/libpython3.12.dylib" if MAC else "runtime/python/python312.dll", ("runtime/python/lib/python3.12" if MAC else "runtime/python/Lib") + "/site-packages/pymupdf"),
    "llama": ("runtime/llama/libdocumental-llm.dylib" if MAC else "runtime/llama/documental-llm.dll",),
    "tesseract": () if MAC else ("runtime/tesseract/libtesseract-5.dll", "runtime/tesseract/eng.traineddata", "runtime/tesseract/ara.traineddata"),
    "languagetool": ("LanguageTool/languagetool-server.jar", "LanguageTool/jre/release" if not MAC else "LanguageTool/jre/Contents/Home/release"),
    "fonts": ("fonts/fonts.json", "fonts/Amiri"),
    "craft-fonts": ("app/build-inputs/craft-fonts/fonts/manifest.txt",),
}


def fetched(url, sha, folder):
    """The file at `url`, whole and checked."""
    dst = Path(folder) / url.rsplit("/", 1)[1].replace("%2B", "+")
    for go in range(3):
        h = hashlib.sha256()
        try:
            asked = urllib.request.Request(url, headers={"User-Agent": "documental-build"})
            with urllib.request.urlopen(asked, timeout=60) as r, open(dst, "wb") as f:
                while piece := r.read(1 << 20):
                    h.update(piece)
                    f.write(piece)
        except OSError as e:
            print(f"  again ({e})", flush=True)
            continue
        if h.hexdigest() == sha:
            return dst
        raise SystemExit(f"{url}: SHA-256 {h.hexdigest()}, not {sha}")
    raise SystemExit(f"{url}: could not be downloaded")


def unpacked(file, into):
    into = Path(into)
    into.mkdir(parents=True, exist_ok=True)
    if file.suffix == ".zip":
        with zipfile.ZipFile(file) as z:
            z.extractall(into)
    else:
        with tarfile.open(file) as t:
            t.extractall(into, filter="tar")
    return into


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def python(tmp):
    to = HOME / "runtime" / "python"
    where = unpacked(fetched(*PARTS[SYSTEM]["python"], tmp), Path(tmp) / "python-parts")
    shutil.rmtree(to, ignore_errors=True)
    to.parent.mkdir(exist_ok=True)
    shutil.move(where / "python" if MAC else where, to)
    packages = to / ("lib/python3.12/site-packages" if MAC else "Lib/site-packages")
    packages.mkdir(parents=True, exist_ok=True)
    own = to / "bin" / "python3.12" if MAC else sys.executable
    subprocess.run([own, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps", "--only-binary=:all:", "--no-compile",
                    *([] if MAC else ["--python-version", "3.12", "--platform", "win_amd64"]),
                    "--target", packages, "-r", HOME / "requirements.txt"], check=True)
    if MAC:     # what an app never uses, and what would have to be signed for nothing
        for gone in ("lib/python3.12/test", "lib/python3.12/idlelib", "lib/python3.12/ensurepip", "lib/python3.12/tkinter", "lib/tcl8.6", "lib/tk8.6",
                     "lib/tcl9.0", "lib/tk9.0", "share", "include"):
            shutil.rmtree(to / gone, ignore_errors=True)
        # the programs find it beside them (their rpath), wherever the app is put
        library = to / "lib" / "libpython3.12.dylib"
        subprocess.run(["install_name_tool", "-id", "@rpath/libpython3.12.dylib", library], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", library], check=True)


def compiler():
    """Visual Studio's own settings, put in this process."""
    finder = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    where = subprocess.run([finder, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
                           capture_output=True, text=True, check=True).stdout.strip()
    setup = Path(where) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    told = subprocess.run(f'"{setup}" >nul 2>&1 && set', shell=True, capture_output=True, text=True, check=True).stdout
    os.environ.update(line.split("=", 1) for line in told.splitlines() if "=" in line and not line.startswith("="))


def llama(tmp):
    where = unpacked(fetched(*PARTS[SYSTEM]["llama"], tmp), Path(tmp) / "llama-parts")
    to = fresh(HOME / "runtime" / "llama")
    if MAC:
        for f in where.rglob("*.dylib"):
            if re.match(r"lib(llama|ggml)(-(base|cpu|metal|blas))?(\.\d+)*\.dylib$", f.name):
                shutil.copy2(f, to / f.name, follow_symlinks=True)
    else:
        keep = ("llama.dll", "ggml.dll", "ggml-base.dll", "ggml-vulkan.dll", "ggml-cpu-x64.dll", "ggml-cpu-haswell.dll", "ggml-cpu-alderlake.dll", "libomp.dll", "libomp140.x86_64.dll")
        for f in where.rglob("*"):
            if f.name in keep or f.name.startswith("LICENSE"):
                shutil.copy2(f, to / f.name)
    headers = Path(tmp) / "llama-headers"
    headers.mkdir()
    for name in ("include/llama.h", *(f"ggml/include/{h}" for h in ("ggml.h", "ggml-cpu.h", "ggml-backend.h", "ggml-alloc.h", "ggml-opt.h", "gguf.h"))):
        with urllib.request.urlopen(f"https://raw.githubusercontent.com/ggml-org/llama.cpp/{LLAMA}/{name}", timeout=60) as r:
            (headers / Path(name).name).write_bytes(r.read())
    shim, work = HOME / "app" / "native" / "llm" / "shim.c", Path(tmp) / "shim"
    work.mkdir()
    if MAC:
        subprocess.run(["clang", "-O2", "-dynamiclib", "-arch", "arm64", "-mmacosx-version-min=13.0", f"-I{headers}", shim, f"-L{to}", "-lllama", "-lggml", "-lggml-base",
                        "-Wl,-rpath,@loader_path", "-install_name", "@rpath/libdocumental-llm.dylib", "-o", to / "libdocumental-llm.dylib"], check=True)
        return
    compiler()
    for d in ("llama", "ggml", "ggml-base"):
        told = subprocess.run(["dumpbin", "/exports", to / f"{d}.dll"], capture_output=True, text=True, check=True, shell=True).stdout
        names = re.findall(r"^\s+\d+\s+[0-9A-F]+\s+[0-9A-F]{8}\s+((?:llama|ggml)_\w+)", told, re.M)
        (work / f"{d}.def").write_text("\n".join([f"LIBRARY {d}.dll", "EXPORTS", *names]) + "\n")
        subprocess.run(["lib", "/nologo", f"/def:{d}.def", "/machine:x64", f"/out:{d}.lib"], cwd=work, check=True, shell=True, stdout=subprocess.DEVNULL)
    subprocess.run(["cl", "/nologo", "/O2", "/LD", "/MD", "/wd4996", "/DLLAMA_SHARED", "/DGGML_SHARED", "/DGGML_BACKEND_SHARED", f"/I{headers}", shim,
                    "llama.lib", "ggml.lib", "ggml-base.lib", "/Fe:documental-llm.dll"], cwd=work, check=True, shell=True)
    shutil.copy2(work / "documental-llm.dll", to)


def tesseract(tmp):
    if MAC:
        return
    seven = shutil.which("7z") or str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe")
    where = Path(tmp) / "tesseract-parts"
    subprocess.run([seven, "x", "-y", f"-o{where}", fetched(*PARTS["windows"]["tesseract"], tmp)], check=True, stdout=subprocess.DEVNULL)
    to = fresh(HOME / "runtime" / "tesseract")
    # the libraries the reader itself needs: what only its training tools use (Pango, Cairo, ICU) stays out
    for name in TESSERACT_FILES:
        shutil.copy2(next(where.rglob(name)), to / name)
    shutil.copy2(next(where.rglob("LICENSE*")), to / "LICENSE")
    shutil.copy2(fetched(*ARABIC_READER, tmp), to / "ara.traineddata")     # for a Windows with no Arabic language pack


TESSERACT_FILES = (
    "libLerc.dll", "libarchive-13.dll", "libb2-1.dll", "libbz2-1.dll", "libcrypto-3-x64.dll", "libdeflate.dll", "libexpat-1.dll", "libgcc_s_seh-1.dll",
    "libgif-7.dll", "libiconv-2.dll", "libjbig-0.dll", "libjpeg-8.dll", "libleptonica-6.dll", "liblz4.dll", "liblzma-5.dll", "libopenjp2-7.dll",
    "libpng16-16.dll", "libsharpyuv-0.dll", "libstdc++-6.dll", "libtesseract-5.dll", "libtiff-6.dll", "libwebp-7.dll",
    "libwebpmux-3.dll", "libwinpthread-1.dll", "libzstd.dll", "zlib1.dll", "eng.traineddata")


def only_kept_languages(tool):
    """LanguageTool knows some thirty languages; the two Documental checks stay, and the others' data goes."""
    named = tool / "META-INF" / "org" / "languagetool" / "language-module.properties"
    lines = [line for line in named.read_text(encoding="utf-8").splitlines() if line.startswith("languageClasses=") and re.search(r"language\.(Arabic|English)\b", line)]
    if len(lines) != len(KEPT_LANGUAGES):
        raise SystemExit("LanguageTool's list of languages is not as expected")
    named.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    for kind in ("resource", "rules"):
        for d in (tool / "org" / "languagetool" / kind).iterdir():
            if d.is_dir() and re.fullmatch(r"[a-z]{2,3}(-.*)?", d.name) and d.name not in KEPT_LANGUAGES:
                shutil.rmtree(d)
    for name in OTHER_LANGUAGES:
        (tool / "libs" / f"{name}.jar").unlink()


def languagetool(tmp):
    where = unpacked(fetched(*LANGUAGETOOL, tmp), Path(tmp) / "lt-parts")
    java = unpacked(fetched(*PARTS[SYSTEM]["java"], tmp), Path(tmp) / "java-parts")
    to = HOME / "LanguageTool"
    shutil.rmtree(to, ignore_errors=True)
    shutil.move(next(where.glob("LanguageTool-*")), to)
    shutil.move(next(java.glob("jdk-*")), to / "jre")
    only_kept_languages(to)
    for language in KEPT_LANGUAGES:       # our own rules, where LanguageTool reads a language's additions
        shutil.copy2(HOME / "grammar" / f"{language}.xml", to / "org" / "languagetool" / "rules" / language / "grammar_custom.xml")


def fonts(tmp):
    where = Path(tmp) / "fonts-branch"
    origin = subprocess.run(["git", "-C", HOME, "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip() or "https://github.com/ibnkabed/documental-desktop.git"
    subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", "fonts", origin, where], check=True)
    shutil.rmtree(HOME / "fonts", ignore_errors=True)
    shutil.copytree(where, HOME / "fonts", ignore=shutil.ignore_patterns(".git"))


def craft_fonts(_tmp):
    to = fresh(HOME / "app" / "build-inputs" / "craft-fonts")
    url, commit = CRAFT_FONTS
    for args in (["init", "--quiet"], ["fetch", "--quiet", "--depth", "1", url, commit], ["checkout", "--quiet", "FETCH_HEAD"]):
        subprocess.run(["git", "-C", to, *args], check=True)


STEPS = {"python": python, "llama": llama, "tesseract": tesseract, "languagetool": languagetool, "fonts": fonts, "craft-fonts": craft_fonts}


def check():
    bad = 0
    for system, parts in PARTS.items():
        for url, _sha in [*parts.values(), LANGUAGETOOL]:
            with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "documental-build"}), timeout=60) as r:
                print(system, r.status, r.headers.get("Content-Length"), url.rsplit("/", 1)[1])
    for name, platform in (("windows", "win_amd64"), ("mac", "macosx_14_0_arm64")):
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run([sys.executable, "-m", "pip", "install", "--dry-run", "--quiet", "--no-deps", "--only-binary=:all:", "--python-version", "3.12",
                                "--platform", platform, "--platform", "macosx_11_0_arm64" if name == "mac" else platform, "--target", tmp, "-r", HOME / "requirements.txt"], capture_output=True, text=True)
        print(name, "packages", "OK" if p.returncode == 0 else p.stderr.strip()[-600:])
        bad += p.returncode != 0
    return bad


def main():
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--check", action="store_true")
    ask.add_argument("only", nargs="*", metavar="part", help=", ".join(STEPS))
    given = ask.parse_args()
    if given.check:
        return check()
    for name, step in STEPS.items():
        if given.only and name not in given.only or all((HOME / m).exists() for m in MARKS[name]):
            continue
        print(f"{name} ...", flush=True)
        with tempfile.TemporaryDirectory(prefix="documental-parts-") as tmp:
            step(tmp)
        lacks = [m for m in MARKS[name] if not (HOME / m).exists()]
        if lacks:
            raise SystemExit(f"{name}: still missing {', '.join(lacks)}")
    print("every part is here")
    return 0


if __name__ == "__main__":
    sys.exit(main())
