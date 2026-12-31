"""Help with writing: a text corrected by the local model, and a whole file's spelling and grammar.

`improve` never decides alone: it returns each change it made with its place, and those that touch a
number, a name or put another word for a right one are marked, so the window leaves them unapplied until
the user says yes. The first text is always returned with it.
"""
import difflib
import re

import llm
from words import say

ARABIC = re.compile("[؀-ۿ]")
FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه", "ء": "", "ـ": ""})
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
RULES = {
    "fix": {
        "ar": "صحّح في النص الآتي الأخطاء الإملائية والنحوية وعلامات الترقيم فقط. لا تغيّر الأسلوب ولا ترتيب الكلام، ولا تستبدل كلمة "
              "صحيحة بغيرها، ولا تحذف ولا تضف معنى، ولا تمسّ الأرقام ولا الأسماء. اكتب النص المصحَّح وحده بلا أي تعليق.",
        "en": "Correct only the spelling, grammar and punctuation of the text below. Do not change its style or word order, do not "
              "replace a correct word, do not add or drop anything, and leave numbers and names as they are. Write the corrected "
              "text alone, with no comment.",
    },
    "polish": {
        "ar": "حسّن صياغة النص الآتي ليصير سليمًا سلسًا واضحًا، مع تصحيح إملائه ونحوه وترقيمه، وحذف التكرار وحشو الكلام الشفهي. احفظ "
              "كل المعاني والأرقام والأسماء كما هي ولا تضف معلومة. اكتب النص الجديد وحده بلا أي تعليق.",
        "en": "Improve the wording of the text below so that it reads clearly and smoothly, correcting its spelling, grammar and "
              "punctuation and dropping the repetition of spoken words. Keep every meaning, number and name as it is and add "
              "nothing. Write the new text alone, with no comment.",
    },
}


def bare(word):
    """A word without its marks and spelling variants: two spellings of one word are equal here."""
    return re.sub(r"[\u064b-\u0652\u0670\W_]+", "", word).translate(FOLD).casefold()


def near(a, b):
    """The same word written otherwise (a wrong ending, a letter too many), not another word."""
    a, b = bare(a), bare(b)
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= (0.6 if min(len(a), len(b)) > 3 else 0.5)


def changes(old, new, level):
    """[{"at", "old", "new", "ask"}]: word by word, `at` in letters of the old text."""
    a = [(m.start(), m.group()) for m in re.finditer(r"\S+|\n", old)]
    b = [m.group() for m in re.finditer(r"\S+|\n", new)]
    out = []
    for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(None, [w for _p, w in a], b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if i1 - i0 == j1 - j0:   # word for word: each is its own change
            pairs = [(i, i + 1, j, j + 1) for i, j in zip(range(i0, i1), range(j0, j1)) if a[i][1] != b[j]]
        else:
            pairs = [(i0, i1, j0, j1)]
        for p0, p1, q0, q1 in pairs:
            was = [w for _p, w in a[p0:p1]]
            now = b[q0:q1]
            at = a[p0][0] if p0 < len(a) else len(old)
            end = a[p1 - 1][0] + len(a[p1 - 1][1]) if p1 > p0 else at
            out.append({"at": at, "old": old[at:end], "new": " ".join(now).replace(" \n ", "\n"), "ask": risky(was, now, level)})
    return out


def risky(was, now, level):
    """Why a change must be seen first, or ""."""
    digits = [re.findall(r"\d+", " ".join(x).translate(DIGITS)) for x in (was, now)]
    if digits[0] != digits[1]:
        return say("a number changed")
    names = [w.strip(".,;:!?\"'()") for w in was[(0 if len(was) > 1 else 0):] if re.match(r"[\"'(]?[A-Z][a-z]", w)]
    if any(n not in " ".join(now) for n in names) and not all(near(x, y) for x, y in zip(was, now)):
        return say("a name changed")
    if level == "polish":
        return ""
    if bare("".join(was)) == bare("".join(now)):   # joined, split, or marks alone
        return ""
    if len(was) == len(now) and all(near(x, y) for x, y in zip(was, now)):
        return ""
    small = {"في", "من", "على", "ان", "الى", "و", "the", "a", "an", "to", "of", "is", "are", "was", "were", "have", "has", "had", "i", "and"}
    left = [w for w in map(bare, was) if w and w not in map(bare, now)]
    came = [w for w in map(bare, now) if w and w not in map(bare, was)]
    if all(w in small or any(near(w, o) for o in was + now if o != w) for w in left + came):
        return ""
    return say("a word was replaced, removed or added")


def blocks(text, room=1400):
    """The text in pieces the model takes whole, cut between paragraphs, else between sentences."""
    out, cur = [], ""
    for piece in re.findall(r"[^\n]*\n+|[^\n]+$", text):
        said = re.findall(r".+?(?:[.!?؟](?=\s)|$)\s*|\s+", piece, re.S) if len(piece) > room else [piece]
        # speech written without a full stop is cut between words
        for s in (p for one in said for p in (re.findall(rf"\S.{{0,{room - 1}}}(?=\s|$)\s*|\s+", one, re.S) if len(one) > room else [one])):
            if cur and len(cur) + len(s) > room:
                out.append(cur)
                cur = ""
            cur += s
    return [*out, cur] if cur else out


def improve(text, level="fix"):
    """{"original", "text" (every safe change made), "changes", "asked"}."""
    if level not in RULES:
        raise SystemExit(say("Unknown level"))
    new = []
    print("STAGE: " + say("Loading the local model"), flush=True)
    with llm.Model("write") as model:
        parts = blocks(text)
        for k, part in enumerate(parts):
            print("STAGE: " + say("Correcting the text ({0} of {1})", k + 1, len(parts)), flush=True)
            core = part.strip()
            if len(re.findall(r"\w", core)) < 3:
                new.append(part)
                continue
            lang = "ar" if len(ARABIC.findall(core)) * 2 > len(re.findall(r"[^\W\d_]", core)) else "en"
            got = model.write(f"{RULES[level][lang]}\n\n{core}", int(min(3500, model.count(core) * 1.6 + 120)), temperature=0.0)
            if not got or model.cut or not 0.5 * len(core) <= len(got) <= 1.6 * len(core) + 20:
                got = core   # an answer that is not the text corrected is no correction
            lead, tail = part[:len(part) - len(part.lstrip())], part[len(part.rstrip()):]
            new.append(lead + got.strip() + tail)
    found = changes(text, "".join(new), level)
    return {"original": text, "changes": found, "text": applied(text, [c for c in found if not c["ask"]])}


def applied(text, which):
    for c in sorted(which, key=lambda c: -c["at"]):
        end = c["at"] + len(c["old"])
        now = c["new"]
        if not c["old"] and now:   # words put between two others
            now = now + " "
        elif c["old"] and not now and text[end:end + 1] == " ":
            end += 1
        text = text[:c["at"]] + now + text[end:]
    return text


def _grammar(text):
    """LanguageTool's marks, each paragraph in its own language, `offset` in the letters of `text`."""
    import json

    import documental
    out = []
    for m in re.finditer(r"[^\n]+", text):
        part = m.group()
        if len(re.findall(r"\w", part)) < 3:
            continue
        lang = "ar" if len(ARABIC.findall(part)) * 2 > len(re.findall(r"[^\W\d_]", part)) else "en-US"
        for mark in json.loads(documental.grammar(part, lang)):
            out.append({**mark, "offset": m.start() + mark["offset"]})
    return out


def check_pages(pages):
    """The spelling and grammar marks of a file's pages: [{"page", "word", "kind", "message", "offers"}]."""
    import documental
    out, known = [], {}
    for number, text in pages:
        print("STAGE: " + say("Proofreading page {0}", number), flush=True)
        for at, n in documental.misspelled(text):
            word = text[at:at + n]
            if len(bare(word)) < 3:   # a syllable or an initial, not a word
                continue
            if word in known:
                if known[word] < 3:   # the same word is not said on every page
                    out.append({"page": number, "word": word, "kind": "spelling", "message": "", "offers": documental.suggestions(word)})
            known[word] = known.get(word, 0) + 1
            if known[word] == 1:
                out.append({"page": number, "word": word, "kind": "spelling", "message": "", "offers": documental.suggestions(word)})
        for m in _grammar(text):
            out.append({"page": number, "word": text[m["offset"]:m["offset"] + m["length"]], "kind": "grammar",
                        "message": m["message"], "offers": m["replacements"][:6]})
    return out
