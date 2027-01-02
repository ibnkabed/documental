# What Documental carries

Documental itself is under the [GNU AGPL 3.0 or later](LICENSE). It carries the works below, each under its own licence. The exact versions and sources are in [requirements.txt](requirements.txt), [tools/fetch_parts.py](tools/fetch_parts.py) and [engines/models.py](engines/models.py); the full licence texts come inside each part.

## Programs and libraries

| Part | What it does | Licence |
|---|---|---|
| [PdfCraft](https://github.com/storytold/pdfcraft) (modified, in `app/`) | the window and the PDF editor | MIT or Apache-2.0 |
| Rust libraries ([app/Cargo.lock](app/Cargo.lock)) | drawing, PDF, layout | permissive licences, checked with `cargo deny` ([app/deny.toml](app/deny.toml)) |
| [PyMuPDF and MuPDF](https://github.com/pymupdf/PyMuPDF) | reading and writing PDF | AGPL-3.0 |
| [Python 3.12](https://www.python.org) | runs the engines | PSF-2.0 |
| [LanguageTool 6.6](https://languagetool.org) | grammar | LGPL-2.1 or later |
| [Eclipse Temurin 21](https://adoptium.net) | runs LanguageTool | GPL-2.0 with the Classpath Exception |
| [Tesseract 5.4](https://github.com/tesseract-ocr/tesseract) (Windows), with its English data and the Arabic data of [tessdata_best](https://github.com/tesseract-ocr/tessdata_best) | reads printed text | Apache-2.0 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | runs the language models | MIT |
| [OpenVINO](https://github.com/openvinotoolkit/openvino) and GenAI | runs the speech model | Apache-2.0 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | runs the picture models | MIT |
| [OpenCV](https://opencv.org) | picture work | Apache-2.0 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | reads text in pictures | Apache-2.0 |
| [Pillow](https://python-pillow.org), [pillow-heif](https://github.com/bigcat88/pillow_heif) with libheif and x265 | pictures, HEIC | MIT-CMU; BSD-3-Clause, LGPL-3.0, GPL-2.0 |
| [rawpy](https://github.com/letmaik/rawpy) with LibRaw | camera pictures | MIT; LGPL-2.1 or CDDL-1.0 |
| [zxing-cpp](https://github.com/zxing-cpp/zxing-cpp) | QR and bar codes | Apache-2.0 |
| [pdf2docx](https://github.com/ArtifexSoftware/pdf2docx), [python-docx](https://github.com/python-openxml/python-docx), [python-pptx](https://github.com/scanny/python-pptx), [openpyxl](https://openpyxl.readthedocs.io), [XlsxWriter](https://github.com/jmcnamara/XlsxWriter), [xlrd](https://github.com/python-excel/xlrd), [olefile](https://github.com/decalage2/olefile), [striprtf](https://github.com/joshy/striprtf) | Office files | MIT, BSD |
| [fontTools](https://github.com/fonttools/fonttools), [uharfbuzz](https://github.com/harfbuzz/uharfbuzz), [lxml](https://lxml.de), [NumPy](https://numpy.org), [Shapely](https://github.com/shapely/shapely), [resvg](https://github.com/linebender/resvg), [pypdf](https://github.com/py-pdf/pypdf), [soundfile](https://github.com/bastibe/python-soundfile) with libsndfile, and the small libraries in `requirements.txt` | fonts, tables, drawings, sound | MIT, BSD, Apache-2.0, MPL-2.0; libsndfile LGPL-2.1 |

## Fonts

365 families from [Google Fonts](https://fonts.google.com), kept in this repository's [`fonts` branch](https://github.com/ibnkabed/documental-desktop/tree/fonts) under the SIL Open Font License 1.1, the Apache License 2.0 or the Ubuntu Font Licence 1.0, and the interface faces of [craft-fonts](https://github.com/storytold/craft-fonts) under the SIL Open Font License 1.1. Each font's own copyright and licence are written inside its file.

## Models that come with the app

| Model | What it does | Licence |
|---|---|---|
| [ocrs text detection and recognition](https://github.com/robertknight/ocrs) | reads scanned pages in the editor | CC-BY-SA-4.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | finds speech in a recording | MIT |
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | finds faces so you can hide them | MIT |

## Models you can download from inside the app

| Model | What it does | Licence |
|---|---|---|
| [Hy-MT3 7B](https://huggingface.co/tencent/Hy-MT3-7B-GGUF) | translation | Apache-2.0 |
| [Gemma 4 E4B](https://huggingface.co/google/gemma-4-E4B-it-qat-q4_0-gguf) | summaries, answers, dictation corrections | Apache-2.0 |
| [Whisper large-v3-turbo](https://huggingface.co/OpenVINO/whisper-large-v3-turbo-fp16-ov) | dictation | MIT |
| [BiRefNet lite](https://huggingface.co/onnx-community/BiRefNet_lite-ONNX) | removes a picture's background | MIT |
| [LaMa](https://huggingface.co/Carve/LaMa-ONNX) | fills what you erase from a picture | Apache-2.0 |
