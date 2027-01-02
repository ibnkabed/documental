<p align="center"><img src=".github/readme/icon.png" width="120" alt="Documental"></p>

<h1 align="center">Documental</h1>

<p align="center"><b>Open, edit and convert PDF, Word, Excel, PowerPoint and pictures, on your own computer.</b></p>

<p align="center"><a href="https://youtu.be/PH32DQrW7VA"><img src=".github/readme/demo.gif" width="760" alt="Documental in one minute (watch on YouTube)"></a></p>

<p align="center">
  <a href="https://github.com/ibnkabed/documental-desktop/releases/latest/download/Documental-Setup.exe"><img src="https://img.shields.io/badge/Download-Windows-1E5BD8?style=for-the-badge&logo=windows&logoColor=white" alt="Download Documental for Windows"></a>
  <a href="https://github.com/ibnkabed/documental-desktop/releases/latest/download/Documental-Mac.dmg"><img src="https://img.shields.io/badge/Download-Mac-111111?style=for-the-badge&logo=apple&logoColor=white" alt="Download Documental for Mac"></a>
</p>

<p align="center"><a href="https://documental-app.pages.dev">Website</a> · <a href="https://youtu.be/PH32DQrW7VA">Watch the video on YouTube</a></p>

Free and open source, in English and Arabic. No account, no ads, no upload: your files never leave your computer, and the original is never written over.

## What it does

- **Edit a PDF like a document.** Change its text, move its pictures and tables, add pages. Documental works on an editable copy and tells you how close it is to the original.
- **Open Word, Excel, PowerPoint and pictures** in the same window, edit them, and save them back in their own format.
- **PDF tools:** merge, split, compress, reorder, number, watermark, lock and unlock, repair, compare, booklet, PDF/A, and convert to Word, Excel, PowerPoint, pictures or text.
- **Scanned paper becomes text.** A photographed or scanned page is read and rebuilt as text and drawn lines.
- **Picture tools:** size, format, crop, adjust, join, QR and bar codes, hide a face or a number, and edit the text inside a picture in its own font and colour.
- **Sign:** place your signature, or a mark on every page. Fill forms.
- **Check writing** in English and Arabic: spelling and grammar.
- **Search several files at once,** page by page, and have a file read aloud.
- **Arabic done right:** joined letters, right-to-left pages and tables, and mixed lines stay as they should.

<p align="center"><img src=".github/readme/window.png" width="760" alt="A PDF being edited in Documental, matching its original 100%"></p>
<p align="center"><img src=".github/readme/window-ar.png" width="760" alt="The first page in Arabic"></p>

## Optional models, on your computer

Everything above works without them. Each of these needs one download, made from inside the app when you press **Download**, and then works offline.

| For | Model | Size |
|---|---|---|
| Translating a whole file | Hy-MT3 7B | 5.1 GB |
| Summaries and answers from a file | Gemma 4 E4B | 5.2 GB |
| Dictation | Whisper large-v3-turbo | 1.6 GB |
| Removing a picture's background | BiRefNet lite | 224 MB |
| Erasing something from a picture | LaMa | 208 MB |

## Install

**Windows 10 or 11 (64-bit).** Open `Documental-Setup.exe`. It installs for you alone and asks for no administrator. If Windows says it protected your PC, press **More info**, then **Run anyway**: the app is not signed with a paid certificate.

**Mac with Apple silicon, macOS 13 or later.** Open `Documental-Mac.dmg` and drag Documental to Applications. The first time, macOS says it cannot check the app: open **System Settings › Privacy & Security**, scroll down and press **Open Anyway**.

## Build it yourself

You need [Rust](https://rustup.rs) and Python 3.12. Windows also needs Visual Studio's C++ tools, 7-Zip and Inno Setup 6; a Mac needs Xcode.

```
python tools/fetch_parts.py
python tools/build.py --package
```

The first command brings the parts Documental carries, each from its maker and checked by SHA-256. The second puts the program in `build/` and the file people download in `dist/`. Then `python tests/run.py --lanes 3 all` runs the engines' checks. The window is in [`app/`](app) (Rust), the engines in [`engines/`](engines) (Python); [app/docs/architecture.md](app/docs/architecture.md) says how they meet.

## Privacy

Documental has no server and collects nothing. [PRIVACY.md](PRIVACY.md) says exactly what it keeps, where, and when it uses the internet.

## Help

[Support](https://ibnkabed-support.pages.dev/?app=documental&lang=en), or [open an issue](https://github.com/ibnkabed/documental-desktop/issues).

## License

Copyright (c) 2026 IbnKabed. [GNU AGPL 3.0 or later](LICENSE).

The window is built on [PdfCraft](https://github.com/storytold/pdfcraft), by the ArtCraft Team and its contributors. Everything else Documental carries is listed with its licence in [THIRD-PARTY.md](THIRD-PARTY.md).
