//! Windows' own services the window asks for: a file shown in its folder, a file sent to the recycle
//! bin, and the microphone. All of it happens inside this process.

use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Mutex, PoisonError};

use windows::Win32::Media::Multimedia::mciSendStringW;
use windows::Win32::System::Com::{COINIT_APARTMENTTHREADED, CoInitializeEx, CoUninitialize};
use windows::Win32::UI::Shell::{
    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, ILCreateFromPathW, ILFree, SHFILEOPSTRUCTW, SHFileOperationW,
    SHOpenFolderAndSelectItems,
};
use windows::core::PCWSTR;

pub(crate) fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

/// Show `path` in its folder: a file selected there, a folder opened in its parent.
pub fn reveal(path: &Path) {
    let name = wide(&path.to_string_lossy());
    let shown = std::thread::Builder::new().name("reveal".into()).spawn(move || {
        // SAFETY: the name outlives the calls, the item list is freed once, and COM is balanced.
        unsafe {
            let com = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            let item = ILCreateFromPathW(PCWSTR(name.as_ptr()));
            if !item.is_null() {
                let _ = SHOpenFolderAndSelectItems(item, None, 0);
                ILFree(Some(item));
            }
            if com.is_ok() {
                CoUninitialize();
            }
        }
    });
    drop(shown);
}

/// Move `path` to the recycle bin.
///
/// # Errors
/// Windows' number for what went wrong.
pub fn recycle(path: &Path) -> Result<(), String> {
    let mut from = wide(&path.to_string_lossy());
    from.push(0); // the list of names ends with an empty one
    let mut what = SHFILEOPSTRUCTW {
        wFunc: FO_DELETE,
        pFrom: PCWSTR(from.as_ptr()),
        fFlags: (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT).0 as u16,
        ..Default::default()
    };
    // SAFETY: `from` is a double-ended list that outlives the call.
    match unsafe { SHFileOperationW(&raw mut what) } {
        0 => Ok(()),
        n => Err(format!("Windows {n}")),
    }
}

fn mci(command: &str) -> Result<(), String> {
    let command = wide(command);
    // SAFETY: a zero-ended command, no answer asked for.
    match unsafe { mciSendStringW(PCWSTR(command.as_ptr()), None, None) } {
        0 => Ok(()),
        n => Err(format!("MCI {n}")),
    }
}

type Taped = Receiver<Result<PathBuf, String>>;

/// The recording going on: a word to end it, and where its file comes back. MCI ties a device to the
/// thread that opened it, so one thread holds it from beginning to end.
static TAPE: Mutex<Option<(Sender<()>, Taped)>> = Mutex::new(None);

/// Start recording the microphone (16 kHz, one channel, 16 bits: what Whisper hears).
///
/// # Errors
/// Why the microphone did not start.
pub fn record(folder: &Path) -> Result<(), String> {
    let mut tape = TAPE.lock().unwrap_or_else(PoisonError::into_inner);
    if tape.is_some() {
        return Err(crate::say("Already recording", "التسجيل جارٍ").into());
    }
    std::fs::create_dir_all(folder).map_err(|e| e.to_string())?;
    let file = folder.join("dictation.wav");
    let _ = std::fs::remove_file(&file);
    let (stop, stopped) = channel::<()>();
    let (done, taped) = channel();
    let (began, begun) = channel();
    std::thread::Builder::new()
        .name("microphone".into())
        .spawn(move || {
            let start = || {
                let _ = mci("close documentaltape");
                mci("open new type waveaudio alias documentaltape").map_err(|_| crate::say("No microphone is available", "لا ميكروفون متاح").to_string())?;
                // All the fields in one command, or the file's header does not match its samples.
                mci("set documentaltape time format ms bitspersample 16 channels 1 samplespersec 16000 bytespersec 32000 alignment 2")?;
                mci("record documentaltape").map_err(|_| crate::say("Windows did not allow the microphone", "Windows لم يسمح بالميكروفون").to_string())
            };
            let started = start();
            let failed = started.is_err();
            let _ = began.send(started);
            if failed {
                let _ = mci("close documentaltape");
                return;
            }
            let _ = stopped.recv();
            let _ = mci("stop documentaltape");
            let saved = mci(&format!("save documentaltape \"{}\" wait", file.display()));
            let _ = mci("close documentaltape");
            let long = std::fs::metadata(&file).map_or(0, |m| m.len());
            let _ = done.send(saved.and_then(|()| if long > 44 { Ok(file) } else { Err(crate::say("The recording is empty", "التسجيل فارغ").into()) }));
        })
        .map_err(|e| e.to_string())?;
    begun.recv().map_err(|e| e.to_string())??;
    *tape = Some((stop, taped));
    Ok(())
}

/// End the recording; its file.
///
/// # Errors
/// Why there is nothing recorded.
pub fn recorded() -> Result<PathBuf, String> {
    let (stop, taped) = TAPE.lock().unwrap_or_else(PoisonError::into_inner).take().ok_or(crate::say("Nothing was recorded", "لا تسجيل"))?;
    drop(stop);
    taped.recv().map_err(|e| e.to_string())?
}
