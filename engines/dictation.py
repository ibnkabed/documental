"""Speech into text on this machine: Documental's own copy of Whisper turbo (models\\whisper-turbo,
OpenVINO) on the graphics card, else on the processor. No network, no key.

The recording is cut at its silences into stretches of at most 28 seconds, so nothing is heard twice or
missed at a cut, and silence is never given to the model, which writes words into it.
"""
import re
import wave

import numpy as np

import models
import places
import suite
from words import say

RATE = 16000
STEP = 512           # samples the voice detector hears at a time
LONGEST = 28 * RATE


def samples(path):
    with wave.open(str(path), "rb") as w:
        rate, wide, ways = w.getframerate(), w.getsampwidth(), w.getnchannels()
        if wide != 2:
            raise SystemExit(say("A recording in an unknown format"))
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    if ways > 1:
        a = a.reshape(-1, ways).mean(1)
    if rate != RATE:
        a = np.interp(np.arange(int(len(a) * RATE / rate)) * rate / RATE, np.arange(len(a)), a).astype(np.float32)
    return a


def voiced(audio):
    """How likely each step of the recording is speech (Silero VAD, MIT)."""
    import onnxruntime
    opts = onnxruntime.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    vad = onnxruntime.InferenceSession(str(places.models("silero-vad.onnx")), opts, providers=["CPUExecutionProvider"])
    a = np.pad(audio, (0, -len(audio) % STEP)).reshape(-1, STEP)
    before = np.roll(a[:, -64:], 1, 0)
    before[0] = 0
    a = np.concatenate([before, a], 1).astype(np.float32)
    h = c = np.zeros((1, 1, 128), np.float32)
    out = []
    for i in range(0, len(a), 10000):
        p, h, c = vad.run(None, {"input": a[i:i + 10000], "h": h, "c": c})
        out.append(np.asarray(p).reshape(-1))
    return np.concatenate(out)


def stretches(audio, prob):
    """[(first sample, last sample)] holding all the speech, cut where the voice rests."""
    out, start, quiet = [], None, 0
    for i, p in enumerate(prob):
        if p >= 0.5:
            if start is None:
                start = i
            quiet = 0
        elif start is not None and p < 0.35:
            quiet += 1
            if quiet * STEP >= 0.7 * RATE:
                out.append([start * STEP, (i - quiet + 1) * STEP])
                start, quiet = None, 0
    if start is not None:
        out.append([start * STEP, len(audio)])
    pad = int(0.25 * RATE)
    cut = []
    for a, b in out:
        a, b = max(0, a - pad), min(len(audio), b + pad)
        while b - a > LONGEST:   # talk with no rest: cut at its faintest step
            lo, hi = (a + LONGEST // 2) // STEP, (a + LONGEST) // STEP
            at = (lo + int(np.argmin(prob[lo:hi]))) * STEP
            cut.append([a, at])
            a = at
        cut.append([a, b])
    joined = []
    for a, b in cut:
        if joined and b - joined[-1][0] <= LONGEST and a - joined[-1][1] < 1.5 * RATE:
            joined[-1][1] = b
        else:
            joined.append([a, b])
    return joined


def write(path, language="ar"):
    """The recording's words, one paragraph for each long rest."""
    import openvino_genai
    heard = models.path_of("speech")   # asked first: without it there is nothing to do
    audio = samples(path)
    if len(audio) < RATE // 3:
        return ""
    parts = stretches(audio, voiced(audio))
    if not parts:
        return ""
    model, cache = str(heard), suite.data_dir() / "whisper-cache"
    print("STAGE: " + say("Loading the speech model"), flush=True)
    try:
        cache.mkdir(parents=True, exist_ok=True)
        pipe = openvino_genai.WhisperPipeline(model, "GPU", CACHE_DIR=str(cache))
    except Exception:   # noqa: BLE001 - no graphics card to use: the processor does it, slower
        pipe = openvino_genai.WhisperPipeline(model, "CPU", INFERENCE_NUM_THREADS=4)
    try:
        cfg = pipe.get_generation_config()
        cfg.task, cfg.num_beams, cfg.return_timestamps, cfg.max_new_tokens = "transcribe", 1, False, 440
        if language:
            cfg.language = f"<|{language}|>"
        said, last = [], None
        for k, (a, b) in enumerate(parts):
            print("STAGE: " + say("Writing what was said ({0} of {1})", k + 1, len(parts)), flush=True)
            text = clean(str(pipe.generate(audio[a:b].tolist(), cfg)))
            if text:
                said.append(("\n" if last is not None and a - last > 2.5 * RATE else " ") + text)
            last = b
    finally:
        del pipe   # the graphics memory is given back at once
    return "".join(said).strip()


def clean(text):
    text = re.sub(r"\s+", " ", text).strip()
    # words the model writes into noise, never said by a dictating man
    if re.fullmatch(r"(?:اشتركوا في القناة|ترجمة نانسي قنقر|شكرا(?:ً)? على المشاهدة|Thank you\.?|موسيقى)[.!\s]*", text):
        return ""
    return re.sub(r"\b(.{2,40}?)(?:\s+\1\b){4,}", r"\1", text)   # a loop is said once
