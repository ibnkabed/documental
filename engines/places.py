"""Where Documental's own things are, on Windows and on a Mac."""
import os
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"
WINDOWS = os.name == "nt"


def data_dir():
    """The app's data: `DOCUMENTAL_DATA` when it is set, else the system's folder for it."""
    if named := os.environ.get("DOCUMENTAL_DATA"):
        return Path(named)
    if MAC:
        return Path.home() / "Library" / "Application Support" / "IbnKabed" / "Documental"
    return Path(os.environ.get("APPDATA", str(HOME))) / "IbnKabed" / "Documental"


def models(name):
    """A model's file or folder: beside the program when it came with it, else where the app downloads it."""
    own = HOME / "models" / name
    return own if own.exists() else data_dir() / "models" / name


def font_folders():
    """The folders of the fonts installed on this machine, the system's first."""
    if MAC:
        return [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts"]
    out = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
    if local := os.environ.get("LOCALAPPDATA"):
        out.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    return out


# the names Windows gives its font files, by the names a Mac gives the same faces
_MAC_NAMES = {
    "arial.ttf": "Arial.ttf", "arialbd.ttf": "Arial Bold.ttf", "arialn.ttf": "Arial Narrow.ttf", "arialnb.ttf": "Arial Narrow Bold.ttf",
    "times.ttf": "Times New Roman.ttf", "timesbd.ttf": "Times New Roman Bold.ttf", "tahoma.ttf": "Tahoma.ttf", "tahomabd.ttf": "Tahoma Bold.ttf",
    "verdana.ttf": "Verdana.ttf", "verdanab.ttf": "Verdana Bold.ttf", "georgia.ttf": "Georgia.ttf", "georgiab.ttf": "Georgia Bold.ttf",
    "cour.ttf": "Courier New.ttf", "courbd.ttf": "Courier New Bold.ttf",
}
# the open faces with the same widths, from the program's own library, where the system lacks the face
_TWINS = {"arial.ttf": "Arimo/Arimo-400.ttf", "arialbd.ttf": "Arimo/Arimo-700.ttf"}


def font(name):
    """The file of a face Windows calls `name` (arial.ttf), wherever this system keeps it. A face the system
    lacks gives a path that does not exist, except Arial, whose open twin comes with the program."""
    file = _MAC_NAMES.get(name.lower(), name) if MAC else name
    for folder in font_folders():
        if (folder / file).is_file():
            return folder / file
    twin = HOME / "fonts" / _TWINS.get(name.lower(), "")
    return twin if twin.is_file() else font_folders()[0] / file
