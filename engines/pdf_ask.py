"""Ask a PDF, hear it, and scan paper; all on this machine, no network.

    pdf_ask ask   --question=... [--range=1-40] <file.pdf>   -> "<name> - answer.pdf"
    pdf_ask speak [--range=..] <file.pdf>                    -> "<name> - spoken.wav"
    pdf_ask scan  [--source=auto|flatbed|feeder]             -> "Scan <date>.pdf" in Documents

ask: the parts of the file nearest the question are found by its words (no model), then Gemma 4 E4B
answers from those parts alone and names their pages; the parts it read are printed under the answer,
so every sentence can be checked against the file. A number the answer states and the file does not
is said. speak: Windows' own voices, an Arabic one for Arabic paragraphs. scan: Windows' own scanning.
"""
import html
import math
import re
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pdf_ai  # noqa: E402
import pdf_tools  # noqa: E402
from pdf_more import folded  # noqa: E402
from pdf_tools import Refuse, out_path, stage, warn  # noqa: E402
from words import arabic as arabic_of, comma, say  # noqa: E402

READ = 7_000      # tokens of the file the answer reads
PASSAGE = 900     # letters of one part, about
SMALL = {"في", "من", "على", "عن", "الى", "ما", "هل", "هو", "هي", "هذا", "هذه", "ان", "او", "كم", "متى", "اين", "ماذا", "لماذا", "كيف",
         "the", "a", "an", "of", "in", "on", "is", "are", "was", "what", "which", "who", "when", "where", "how", "why", "does", "do", "and", "or", "to", "for"}


def passages(pages):
    """[(page, text)]: the file in parts of about PASSAGE letters, a table whole, each knowing its page."""
    out = []
    for p in pages:
        cur = ""
        for kind, value in p.items:
            said = "\n".join(" | ".join(r) for r in value) if kind == "table" else value
            if cur and len(cur) + len(said) > PASSAGE:
                out.append((p.number, cur))
                cur = ""
            cur = f"{cur}\n{said}" if cur else said
        if cur:
            out.append((p.number, cur))
    return out


def stems(text):
    """A text's words as they are compared: folded, the Arabic article and the commonest endings off."""
    out = []
    for w in re.findall(r"[^\W_]+", folded(text)):
        if w in SMALL or len(w) < 2:
            continue
        w = re.sub(r"^(?:وال|بال|كال|فال|لل|ال)(?=.{3})", "", w)
        w = re.sub(r"(?<=.{3})(?:ات|ون|ين|ها|هم|ية|ه|ي|s|es|ing|ed)$", "", w)
        out.append(w)
    return out


def nearest(parts, question):
    """The parts in the order of how much they say of the question's words (BM25)."""
    asked = set(stems(question))
    if not asked:
        raise Refuse(say("Write a question with words to search for"))
    docs = [stems(t) for _p, t in parts]
    mean = sum(len(d) for d in docs) / max(1, len(docs))
    seen = {w: sum(1 for d in docs if w in d) for w in asked}
    scored = []
    for i, d in enumerate(docs):
        score = 0.0
        for w in asked:
            n = d.count(w)
            if n:
                idf = math.log(1 + (len(docs) - seen[w] + 0.5) / (seen[w] + 0.5))
                score += idf * n * 2.5 / (n + 1.5 * (0.25 + 0.75 * len(d) / max(1.0, mean)))
        scored.append((score, i))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [i for score, i in scored if score > 0]


def ask(src, opt):
    import llm
    question = opt.get("question", "").strip()
    if len(question) < 3:
        raise Refuse(say("Write your question"))
    doc = pdf_tools.open_pdf(src)
    pages = pdf_ai.read(doc, pdf_tools.pages_of(opt.get("range", ""), doc.page_count))
    parts = passages(pages)
    order = nearest(parts, question)
    arabic = pdf_ai._language_of(question) == "ar"
    stage(say("Loading the local model"))
    with llm.Model("write") as model:
        whole = sum(model.count(t) for _p, t in parts) <= READ
        if whole:
            chosen = list(range(len(parts)))
        else:
            if not order:
                raise Refuse(say("Nothing in the file matches the question's words; try other words that are in the file"))
            chosen, size = [], 0
            for i in order:
                n = model.count(parts[i][1]) + 8
                if size + n > READ:
                    break
                chosen.append(i)
                size += n
                # the part after it often finishes its sentence
                if i + 1 < len(parts) and i + 1 not in chosen and i + 1 not in order[:40] and size + model.count(parts[i + 1][1]) < READ:
                    chosen.append(i + 1)
                    size += model.count(parts[i + 1][1]) + 8
            chosen.sort()
        read = "\n\n".join(f"[page {parts[i][0]}]\n{parts[i][1]}" for i in chosen)
        stage(say("Writing the answer"))
        answer = model.write(
            f"These are parts of a document, each under its page mark.\n\n{read}\n\n---\nQuestion: {question}\n\n"
            f"Answer in {'Arabic' if arabic else 'the language of the question'}, from these parts alone. Give the answer first, plainly, then "
            "what supports it. Keep every number, date, name and amount exactly as written. After each statement put its page in brackets, "
            f"like {'(ص 12)' if arabic else '(p. 12)'}, from the [page N] marks. If the parts do not answer the question, say so in one "
            "sentence and add nothing from outside them. " + pdf_ai.FORMAT, 1800)
    if arabic:
        answer = re.sub(r"\((?:pp?|page)\.?\s*(?=\d)", "(ص ", answer)
    strange = pdf_ai._numbers_left_out(read + " " + question, answer)
    if strange:
        warn(say("Numbers in the answer that were not found in the file; check them: {0}", comma().join(strange[:8])))
    quoted = "".join(f"<p><b>{'ص' if arabic else 'p.'} {parts[i][0]}</b>: {html.escape(parts[i][1]).replace(chr(10), '<br/>')}</p>" for i in chosen[:40])
    lang = "ar" if arabic else "en"
    title = (arabic_of("Question about: {0}", Path(src).stem) if arabic else f"Asked of: {Path(src).stem}")
    sections = [(None, f"<h2>{'السؤال' if arabic else 'Question'}</h2><p>{html.escape(question)}</p><h2>{'الجواب' if arabic else 'Answer'}</h2>"
                 + pdf_ai._html_of(answer)),
                (arabic_of("What the model read from the file to answer (check the answer against it)") if arabic else "What the model read of the file to answer (check the answer against it)",
                 quoted if not whole or len(chosen) <= 40 else quoted + "<p>…</p>")]
    dst = out_path(src, "answer")
    pdf_ai.write_pdf(dst, title, sections, lang)
    return dst


# ---------- speaking ----------

def pieces(text, most=1800):
    """A text in pieces a voice takes at once, cut at the ends of sentences."""
    out, cur = [], ""
    for sentence in re.findall(r"[^.!?؟…\n]+[.!?؟…\n]*", text):
        if cur and len(cur) + len(sentence) > most:
            out.append(cur)
            cur = ""
        cur += sentence
    if cur.strip():
        out.append(cur)
    return [p.strip() for p in out if p.strip()]


def spoken(texts, dst):
    """[(text, "ar"|"en")] said one after another into one WAV file; the voices used."""
    import documental
    have = {lang.lower() for _name, lang in documental.voices()}
    missing = sorted({lang for _t, lang in texts if not any(h.startswith(lang) for h in have)})
    if missing:
        names = {"ar": say("Arabic"), "en": say("English")}
        raise Refuse(say("This computer has no voice for ") + say(" and ").join(names.get(m, m) for m in missing)
                     + say(": add one in your system's speech settings, then try again"))
    voices, out = [], None
    with tempfile.TemporaryDirectory(prefix="docspeak-") as tmp:
        for n, (text, lang) in enumerate(texts):
            if n % 5 == 0:
                stage(say("Speaking: {0} of {1}", n + 1, len(texts)))
            part = Path(tmp) / f"{n}.wav"
            voices.append(documental.speak(text, lang, part))
            with wave.open(str(part), "rb") as w:
                if out is None:
                    out = wave.open(str(dst), "wb")
                    out.setparams(w.getparams())
                    form = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != form:
                    raise Refuse(say("The voices of the two languages have different formats and cannot be joined in one file; choose pages in one language"))
                out.writeframes(w.readframes(w.getnframes()))
                out.writeframes(b"\0" * (form[0] * form[1] * (form[2] // 4)))   # a breath between pieces
    if out is None:
        raise Refuse(say("There is no text to read"))
    out.close()
    return list(dict.fromkeys(voices))


def speak(src, opt):
    doc = pdf_tools.open_pdf(src)
    pages = pdf_ai.read(doc, pdf_tools.pages_of(opt.get("range", ""), doc.page_count))
    texts = []
    for p in pages:
        for kind, value in p.items:
            said = ". ".join(comma().join(c for c in r if c) for r in value) if kind == "table" else value
            lang = pdf_ai._language_of(said)
            for piece in pieces(said):
                if texts and texts[-1][1] == lang and len(texts[-1][0]) + len(piece) < 1800:
                    texts[-1] = (texts[-1][0] + "\n" + piece, lang)
                else:
                    texts.append((piece, lang))
    if not texts:
        raise Refuse(say("There is no text to read in the chosen pages"))
    letters = sum(len(t) for t, _l in texts)
    if letters > 120_000:
        raise Refuse(say("The text is long ({0} thousand letters): choose fewer pages, as the sound file grows large", letters // 1000))
    dst = out_path(src, "spoken", ".wav")
    voices = spoken(texts, dst)
    warn(say("Voice: ") + comma().join(voices))
    return dst


# ---------- scanning ----------

def scan(src, opt):
    import datetime

    import documental
    folder = Path.home() / "Documents"
    with tempfile.TemporaryDirectory(prefix="docscan-") as tmp:
        stage(say("Scanning"))
        try:
            files = documental.scan(tmp, opt.get("source", "auto"))
        except RuntimeError as e:
            if "no scanner" in str(e):
                raise Refuse(say("The system sees no scanner connected to this computer")) from None
            raise Refuse(say("Could not scan: {0}", e)) from None
        if not files:
            raise Refuse(say("The scanner gave no page"))
        doc = pdf_tools.picture_doc(sorted(files), "image")
        stem = "Scan " + datetime.datetime.now().strftime("%Y-%m-%d %H%M")
        dst = out_path(folder / f"{stem}.pdf", "")
        dst = folder / f"{stem}.pdf" if not (folder / f"{stem}.pdf").exists() else dst
        pdf_tools.save(doc, dst)
        doc.close()
    return dst


def main():
    tools = {"ask": ask, "speak": speak, "scan": scan}
    if len(sys.argv) < 2 or sys.argv[1] not in tools:
        sys.exit(__doc__)
    import llm
    opt, files = pdf_tools.parse(sys.argv[2:])
    if sys.argv[1] == "scan":
        files = [""]
    elif not files or not Path(files[0]).is_file():
        sys.exit(say("The file was not found"))
    try:
        made = [tools[sys.argv[1]](f, opt) for f in files]
    except (Refuse, llm.Unavailable) as e:
        sys.exit(str(e))
    for m in made:
        print(f"-> {m}", flush=True)


if __name__ == "__main__":
    main()
