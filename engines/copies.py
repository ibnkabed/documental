"""What Documental remembers of the editing copies it made: the fingerprint of each as it was made, so one the
owner worked on is told from one nobody touched, and how close it was to its original (likeness.py)."""
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

MOST = 300
_one = threading.Lock()


def _file():
    import suite
    return suite.data_dir() / "copies.json"


def _read():
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(all_):
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    new = f.with_name(f.name + ".new")
    new.write_text(json.dumps(dict(list(all_.items())[-MOST:]), ensure_ascii=False), encoding="utf-8")
    os.replace(new, f)


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _apart():
    import suite
    return suite.data_dir() / "view" / "originals"


def remember(copy, source, original, words=None, document=False):
    """`original`: the file the copy was made of. One that will not stay (a tab's unsaved state, a
    document's PDF) is kept until the likeness is measured, and a document's for its save (save_back.py)."""
    of, kept = fingerprint(original), str(original)
    if Path(original) != Path(source):
        _apart().mkdir(parents=True, exist_ok=True)
        for old in sorted(_apart().iterdir(), key=lambda f: f.stat().st_mtime)[:-30]:
            old.unlink(missing_ok=True)
        kept = str(_apart() / f"{of[:24]}.pdf")
        shutil.copyfile(original, kept)
    with _one:
        all_ = _read()
        all_.pop(_key(copy), None)
        all_[_key(copy)] = {"made": fingerprint(copy), "source": str(source), "from": fingerprint(source), "of": of, "original": kept, "words": words, "document": document}
        _write(all_)


def kept_original(one):
    """The file a copy was made of, while it is still that file."""
    f = Path(one.get("original", ""))
    try:
        return f if fingerprint(f) == one["of"] else None
    except OSError:
        return None


def as_made(copy):
    """Nobody changed the copy since it was made."""
    held = _read().get(_key(copy))
    try:
        return bool(held) and held["made"] == fingerprint(copy)
    except OSError:
        return False


def held(copy):
    return _read().get(_key(copy))


def keep(copy, made, likeness):
    """The likeness measured for the copy made with this fingerprint."""
    with _one:
        all_ = _read()
        if (one := all_.get(_key(copy))) and one["made"] == made:
            one["likeness"] = likeness
            _write(all_)
            if Path(one["original"]).parent == _apart() and not one.get("document"):   # a document's is compared again when it is saved
                Path(one["original"]).unlink(missing_ok=True)
