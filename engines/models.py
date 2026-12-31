"""The free models some tasks run on, each downloaded when the user asks for it and used offline from then on.

A model comes from its maker's own page at one fixed revision, goes on from where it stopped, and is put in
its place only when its SHA-256 is the one written here.
"""
import hashlib
import os
import shutil
import ssl
import threading
import urllib.error
import urllib.request

import places
from words import say

HUB = "https://huggingface.co/{0}/resolve/{1}/{2}"
WHISPER = ("OpenVINO/whisper-large-v3-turbo-fp16-ov", "0250c28d68c7c10d6b5cb39707e876c0c66ab6f8")
WHISPER_FILES = (
    ("added_tokens.json", 34648, "3c51f66c4c21f9e126970078f11ae77a78c74aee8df606ee9daba86e467108e0"),
    ("config.json", 1192, "bfd92c097547ab12cb42abae8008be5a59a91fdc5ab39acce24489eb8a3e8a86"),
    ("generation_config.json", 3767, "4617fcca458af3b91a103143aaac919c1ab6680b552d7abd10811b7248bd77b4"),
    ("merges.txt", 493869, "2df2990a395e35e8dfbc7511e08c12d56018d8d04691e0133e5d63b21e154dc6"),
    ("normalizer.json", 52666, "bf1c507dc8724ca9cf9903640dacfb69dae2f00edee4f21ceba106a7392f26dd"),
    ("openvino_decoder_model.bin", 343818396, "58fbe879d2e028fc7792036ba660fde0e6c8dd85b71d596cd1a144672a807b73"),
    ("openvino_decoder_model.xml", 344388, "926f88e8439e6850264ff14cb57f2737a0d87a8c5b7211870f985a78c69d68f4"),
    ("openvino_detokenizer.bin", 736198, "f2b3c47825a1089525ff65c0c8e49271e1dee69a401a04fc827ac2de5b7766e4"),
    ("openvino_detokenizer.xml", 9779, "cd4c080beed5a2db5b96aa7a50cf98b9e13695f99ffabeb57962893d9459fcc4"),
    ("openvino_encoder_model.bin", 1273938026, "d36aff56fa2215fd93ffe4e4eb17be8a97fbad16f97f6c96126d79161b5e9b83"),
    ("openvino_encoder_model.xml", 1239274, "7bd76d5bd60795243ef4aa06b111ea58936d2df59885022b72415d6038d36e28"),
    ("openvino_tokenizer.bin", 1898973, "adfa3d9a2920d0f314121270a960ab331ec0f05838544bb8ecaaa422282a6fd4"),
    ("openvino_tokenizer.xml", 27091, "79b781222585b8e45dc88791204c9b4bef84cfbce71c96ad505fc3870bd148b7"),
    ("preprocessor_config.json", 357, "654cf18d3e163b948ceaf9766da56ce0b52de265d58673cf61c9376f126bd499"),
    ("special_tokens_map.json", 2186, "baea4ea09372eb4fca86b4e4346139fd73cb807d5087e9de0948e971739c3e74"),
    ("tokenizer.json", 3930645, "5c1bf30c9e716e1477bedef846b01be0013daecb89e9e3ef7ab89b23c178df1b"),
    ("tokenizer_config.json", 282873, "3c75940dfce3a294fca7041a5faff011677f1b68fa85e47511bb8cf6dccaded6"),
    ("vocab.json", 835528, "6788c80b082e9b0d1393147d3a3e62ba19285ac0c82ace8e5ef00f37ead58971"),
)
# key: (its file or folder, its name, its licence, its page, [(file, where from, bytes, SHA-256)])
MODELS = {
    "translate": ("Hy-MT3-7B-Q4_K_M.gguf", "Hy-MT3 7B", "Apache-2.0", "tencent/Hy-MT3-7B-GGUF", [
        ("Hy-MT3-7B-Q4_K_M.gguf", HUB.format("tencent/Hy-MT3-7B-GGUF", "4447cb3fa166b0a9b7219fe942a7fa979ac46423", "Hy-MT3-7B-Q4_K_M.gguf"),
         5145531232, "e08a5098918c6615e1a84fbe714637237bfdc832e17761bdde4bb65878eb17c9")]),
    "write": ("gemma-4-E4B_q4_0-it.gguf", "Gemma 4 E4B", "Apache-2.0", "google/gemma-4-E4B-it-qat-q4_0-gguf", [
        ("gemma-4-E4B_q4_0-it.gguf", HUB.format("google/gemma-4-E4B-it-qat-q4_0-gguf", "4b4a2c1d584be7264f87aac328a1bc739ce81b6c", "gemma-4-E4B_q4_0-it.gguf"),
         5154941280, "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee")]),
    "speech": ("whisper-turbo", "Whisper large-v3-turbo", "MIT", WHISPER[0], [
        ("whisper-turbo/" + name, HUB.format(*WHISPER, name), size, sha) for name, size, sha in WHISPER_FILES]),
    "background": ("birefnet-lite.onnx", "BiRefNet lite", "MIT", "onnx-community/BiRefNet_lite-ONNX", [
        ("birefnet-lite.onnx", HUB.format("onnx-community/BiRefNet_lite-ONNX", "de15b22ba131738a16dff04aab8bdf8dc32e3ac1", "onnx/model.onnx"),
         224005088, "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333")]),
    "erase": ("lama.onnx", "LaMa", "Apache-2.0", "Carve/LaMa-ONNX", [
        ("lama.onnx", HUB.format("Carve/LaMa-ONNX", "c3c0c9e468934d62e79c329e35d82dd09ff8c444", "lama_fp32.onnx"),
         208044816, "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6")]),
}
NEEDS = "needs-model:"           # how a task says which model it lacks; the window then offers it
_stop = threading.Event()
_one = threading.Lock()


class Stopped(Exception):
    """The user stopped the download; what came of it is kept."""


def folder():
    """Where downloaded models are kept."""
    return places.data_dir() / "models"


def path_of(key):
    """The model's file or folder, or a refusal that names what to download."""
    where = places.models(MODELS[key][0])
    if not ready(key):
        raise SystemExit(needed(key))
    return where


def needed(key):
    return f"{NEEDS}{key}|" + say("This task runs on the model {0}, which is not on this computer yet. Download it once, then it works offline", MODELS[key][1])


def ready(key):
    """Whole and in its place: every file has its size (its SHA-256 was read when it came)."""
    base = places.models(MODELS[key][0])
    root = base.parent
    return all((root / name).is_file() and (root / name).stat().st_size == size for name, _u, size, _s in MODELS[key][4])


def listed():
    out = []
    for key, (name, title, licence, page, files) in MODELS.items():
        own = (places.HOME / "models" / name).exists()
        here = ready(key)
        out.append({"key": key, "name": title, "licence": licence, "page": f"https://huggingface.co/{page}", "ready": here,
                    "bytes": sum(f[2] for f in files), "came": 0 if here else came(key), "removable": here and not own})
    return out


def came(key):
    """The bytes of an unfinished download."""
    total = 0
    for name, _u, _size, _s in MODELS[key][4]:
        for f in (folder() / name, folder() / (name + ".part")):
            if f.is_file():
                total += f.stat().st_size
    return total


def _context():
    context = ssl.create_default_context()
    if not context.cert_store_stats().get("x509_ca"):   # a Python that brings no list of its own
        import certifi
        context.load_verify_locations(certifi.where())
    return context


def _hash(path, told):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while piece := f.read(4 << 20):
            if _stop.is_set():
                raise Stopped
            h.update(piece)
            told(len(piece))
    return h.hexdigest()


def _bring(url, part, size, told, opener=urllib.request.urlopen):
    """The rest of a file into `part`."""
    have = part.stat().st_size if part.is_file() else 0
    if have > size:
        part.unlink()
        have = 0
    if have == size:
        return
    asked = urllib.request.Request(url, headers={"User-Agent": "Documental", **({"Range": f"bytes={have}-"} if have else {})})
    with opener(asked, timeout=60, context=_context()) as answer:
        if have and answer.status != 206:   # the whole file again: the server does not go on from the middle
            told(-have)
            have = 0
        with open(part, "ab" if have else "wb") as out:
            while piece := answer.read(1 << 20):
                if _stop.is_set():
                    raise Stopped
                out.write(piece)
                told(len(piece))


def stop():
    _stop.set()


def download(key, opener=urllib.request.urlopen):
    """Bring a model, whole and checked. Raises SystemExit with what to tell the user."""
    if not _one.acquire(blocking=False):
        raise SystemExit(say("Another model is being downloaded; wait until it ends"))
    try:
        _stop.clear()
        title, files = MODELS[key][1], MODELS[key][4]
        total = sum(f[2] for f in files)
        root = folder()
        root.mkdir(parents=True, exist_ok=True)
        lacks = total - came(key)
        if shutil.disk_usage(root).free < lacks + (1 << 30):
            raise SystemExit(say("There is not enough room on the disk: {0} needs {1} GB more", title, format((lacks + (1 << 30)) / 1e9, ".1f")))
        done, last = [came(key)], [-1]

        def told(n):
            done[0] += n
            share = min(99, int(done[0] * 100 / total))
            if share != last[0]:
                last[0] = share
                print(f"STAGE: {share}", flush=True)
        for name, url, size, sha in files:
            dst, part = root / name, root / (name + ".part")
            if dst.is_file() and dst.stat().st_size == size:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            for go in range(5):
                try:
                    _bring(url, part, size, told, opener)
                    if part.stat().st_size >= size:
                        break
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                    if go == 4:
                        raise SystemExit(say("The download stopped: {0}. Try again and it goes on from where it stopped", getattr(e, "reason", None) or e)) from e
                    if _stop.wait(2 * (go + 1)):
                        raise Stopped from None
            print("STAGE: check", flush=True)
            if _hash(part, lambda _n: None) != sha:
                part.unlink()
                raise SystemExit(say("What arrived is not the model's own file, so it was deleted; try again"))
            os.replace(part, dst)
        return {"key": key, "ready": ready(key)}
    except Stopped:
        raise SystemExit("stopped") from None
    finally:
        _one.release()


def remove(key):
    """Delete a downloaded model, or what came of it; never one that came with the program."""
    base = folder()
    for name, _u, _size, _s in MODELS[key][4]:
        for f in (base / name, base / (name + ".part")):
            f.unlink(missing_ok=True)
    where = base / MODELS[key][0]
    if where.is_dir() and not any(where.iterdir()):
        where.rmdir()
    return {"key": key, "ready": ready(key)}
