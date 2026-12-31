"""The engines' sentences in the language of the window.

A sentence is written here in English, with {0} {1} for what is put in it, and `words_ar.tsv` holds its
Arabic. The window names its language with each task; a sentence with no translation is shown in English.
"""
import re
from pathlib import Path

HOLE = re.compile(r"\{(\d+)\}")
language = "en"
_held = {}


def catalog(lang):
    if lang not in _held:
        file = Path(__file__).resolve().parent / f"words_{lang}.tsv"
        rows = {}
        if file.is_file():
            for line in file.read_text(encoding="utf-8").splitlines():
                if line and not line.startswith("#"):
                    source, _, said = line.partition("\t")
                    rows[_plain(source)] = _plain(said)
        _held[lang] = rows
    return _held[lang]


def _plain(text):
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)


def _filled(text, values):
    return HOLE.sub(lambda m: str(values[int(m[1])]), text) if values else text


def say(text, *values):
    """The sentence in the window's language, with its values put in."""
    return _filled(catalog(language).get(text, text), values)


def arabic(text, *values):
    """The sentence in Arabic whatever the window's language: for what is written in an Arabic document."""
    return _filled(catalog("ar").get(text, text), values)


def comma():
    """What stands between the items of a list."""
    return "، " if language == "ar" else ", "
