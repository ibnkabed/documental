"""The language models of Documental, on this machine alone : one model at a time is
loaded on the graphics card when a task needs it and let go the moment the task ends.

    with llm.Model("translate") as m:  m.write(prompt)      Hy-MT3 7B
    with llm.Model("write") as m:      m.write(prompt)      Gemma 4 E4B (summary, dictation's correction)

llama.cpp runs inside this process (runtime\\llama, its door app\\native\\llm\\shim.c). No network.
"""
import ctypes
import os
import re
import threading
from pathlib import Path

import models
import places
from words import say

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / "runtime" / "llama"
KINDS = {
    # file, context, (temperature, top_p, top_k, repetition), memory it needs beside its file (GB)
    "translate": ("Hy-MT3-7B-Q4_K_M.gguf", 8192, (0.7, 0.6, 20, 1.05), 1.0),
    "write": ("gemma-4-E4B_q4_0-it.gguf", 16384, (0.3, 0.95, 64, 1.0), 1.5),
}
LANES = {"translate": 6, "write": 1}   # requests answered side by side
_one = threading.Lock()
_lib = None


class Unavailable(Exception):
    """A message for the user: the model cannot work now."""


def _door():
    global _lib
    if _lib is None:
        door = RUNTIME / ("libdocumental-llm.dylib" if places.MAC else "documental-llm.dll")
        if not door.is_file():
            raise Unavailable(say("The files that run the local models are missing from the program's folder"))
        if places.WINDOWS:
            os.add_dll_directory(str(RUNTIME))
        lib = ctypes.CDLL(str(door))
        lib.dl_open.restype = ctypes.c_void_p
        lib.dl_open.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.dl_many.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p), ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int,
                                ctypes.c_float, ctypes.c_float, ctypes.c_int, ctypes.c_float, ctypes.c_uint, SAY_WHICH]
        lib.dl_error.restype = ctypes.c_char_p
        lib.dl_device.restype, lib.dl_device.argtypes = ctypes.c_char_p, [ctypes.c_void_p]
        lib.dl_count.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.dl_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_float, ctypes.c_float, ctypes.c_int,
                                 ctypes.c_float, ctypes.c_uint, ctypes.c_int, SAY]
        lib.dl_close.argtypes = [ctypes.c_void_p]
        _lib = lib
    return _lib


SAY_WHICH = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_char), ctypes.c_int)
SAY = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_char), ctypes.c_int)


def free_gb():
    import psutil
    return psutil.virtual_memory().available / 1e9


class Model:
    def __init__(self, kind):
        self.kind = kind
        self.file, self.context, self.taste, self.room = KINDS[kind]
        self.handle = None

    def __enter__(self):
        path = models.path_of(self.kind)
        need = path.stat().st_size / 1e9 + self.room
        have = free_gb()
        if have < need:
            raise Unavailable(say("This task needs about {0} GB of memory and {1} is free now; close some programs and try again", format(need, ".0f"), format(have, ".1f")))
        _one.acquire()
        try:
            lib = _door()
            for layers in (999, 0):   # the graphics card, else the processor
                self.handle = lib.dl_open(str(RUNTIME).encode(), str(path).encode(), layers, self.context, LANES[self.kind])
                if self.handle:
                    break
            if not self.handle:
                raise Unavailable(say("Could not load the local model: ") + (lib.dl_error() or b"").decode("utf-8", "replace").strip())
        except BaseException:
            _one.release()
            raise
        return self

    def __exit__(self, *_):
        if self.handle:
            _lib.dl_close(self.handle)
            self.handle = None
        _one.release()

    @property
    def device(self):
        return _lib.dl_device(self.handle).decode("utf-8", "replace")

    def framed(self, prompt):
        if self.kind == "translate":
            return f"<|startoftext|>{prompt}<|extra_0|>"
        return f"<bos><|turn>user\n{prompt}<turn|>\n<|turn>model\n"

    def count(self, text):
        return _lib.dl_count(self.handle, text.encode("utf-8"))

    def write(self, prompt, most=2048, temperature=None, seed=1):
        """The model's whole answer to one request, as text."""
        t, top_p, top_k, rep = self.taste
        if temperature is not None:
            t = temperature
        pieces = []

        def keep(at, n):
            pieces.append(at[:n])
            return 0
        n = _lib.dl_write(self.handle, self.framed(prompt).encode("utf-8"), t, top_p, top_k, rep, seed, most, SAY(keep))
        if n == -1:
            raise ValueError("the request is longer than the model reads at once")
        if n < 0:
            raise Unavailable(say("The local model stopped while writing"))
        self.cut = n >= most
        return self._clean(pieces)

    def write_many(self, prompts, most, temperature=None, seed=1, done=lambda _n: None):
        """The answers to many requests, several written at once: [(text, whether it was cut)]."""
        t, top_p, top_k, rep = self.taste
        pieces, over, wrong = [[] for _ in prompts], [0], []

        def keep(which, at, n):
            try:   # an exception here is the user stopping the work: end the writing, then raise it
                if n:
                    pieces[which].append(at[:n])
                else:
                    over[0] += 1
                    done(over[0])
                return 0
            except BaseException as e:   # noqa: BLE001
                wrong.append(e)
                return 1
        count = len(prompts)
        limits = (ctypes.c_int * count)(*most)
        asked = (ctypes.c_char_p * count)(*(self.framed(p).encode("utf-8") for p in prompts))
        n = _lib.dl_many(self.handle, asked, limits, count, LANES[self.kind], t if temperature is None else temperature,
                         top_p, top_k, rep, seed, SAY_WHICH(keep))
        if wrong:
            raise wrong[0]
        if n < 0:
            raise Unavailable(say("The local model stopped while writing"))
        return [(self._clean(p), limits[i] < 0 or limits[i] >= most[i]) for i, p in enumerate(pieces)]

    @staticmethod
    def _clean(pieces):
        text = b"".join(pieces).decode("utf-8", "replace")
        # a thinking model's own notes are not its answer
        text = re.sub(r"<\|channel>.*?<channel\|>", "", text, flags=re.S)
        return re.sub(r"^```\w*\s*|\s*```$", "", text.strip()).strip()
