//! What Documental carries inside its own process: one program, nothing
//! beside it. So the engines written in Python, Windows' text reader and the grammar
//! checker written in Java all run here, on threads of this program, never as programs of their own.
//!
//! - [`suite`]: the Python engines (`engines\`), on the private Python in `runtime\python`
//! - [`java`]: LanguageTool, on the private Java in `LanguageTool\jre`
//! - [`ocr`]: Windows' text reader
//! - [`tray`] and [`shell`]: the icon beside the clock, the microphone, folders and the recycle bin
//! - [`office`]: Word, Excel and PowerPoint files, and page descriptions, into PDF
//! - [`speech`] and [`scan`]: Windows' voices and a connected paper scanner

pub mod java;
pub mod ocr;
pub mod office;
pub mod scan;
pub mod script;
pub mod shell;
pub mod speech;
pub mod suite;
pub mod tray;

use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock, PoisonError};

/// Documental's own folder: the one holding `engines\` and `runtime\`, found from where this program
/// lies: beside it once installed, in the bundle's `Resources` on a Mac, above `app/target` while it is developed. `DOCUMENTAL_HOME` names another.
#[must_use]
pub fn home() -> Option<&'static Path> {
    static HOME: OnceLock<Option<PathBuf>> = OnceLock::new();
    HOME.get_or_init(|| {
        if let Some(named) = std::env::var_os("DOCUMENTAL_HOME").map(PathBuf::from).filter(|p| p.join("engines").is_dir()) {
            return Some(named);
        }
        let exe = std::env::current_exe().ok()?;
        exe.ancestors().skip(1).flat_map(|d| [d.to_path_buf(), d.join("Resources")]).find(|d| d.join("engines").join("suite.py").is_file())
    })
    .as_deref()
}

/// An icon file as it is now (`app\assets\<name>`), read when the program starts: changing one needs no
/// build. `None` when it is missing; the caller then uses the copy it carries.
#[must_use]
pub fn asset(name: &str) -> Option<Vec<u8>> {
    std::fs::read(home()?.join("app").join("assets").join(name.replace('\\', std::path::MAIN_SEPARATOR_STR))).ok()
}

/// Where Documental keeps its own things ([`documental_platform::folders::data`]).
#[must_use]
pub fn data() -> PathBuf {
    documental_platform::folders::data().unwrap_or_else(std::env::temp_dir)
}

/// The window's language, which the engines, the icon's menu and the messages here follow.
static LANGUAGE: Mutex<&'static str> = Mutex::new("en");

/// Follow the window's language: `"ar"`, or English for any other.
pub fn set_language(code: &str) {
    *LANGUAGE.lock().unwrap_or_else(PoisonError::into_inner) = if code == "ar" { "ar" } else { "en" };
}

#[must_use]
pub(crate) fn language() -> &'static str {
    *LANGUAGE.lock().unwrap_or_else(PoisonError::into_inner)
}

/// A sentence of this crate in the window's language.
pub(crate) fn say(english: &'static str, arabic: &'static str) -> &'static str {
    if language() == "ar" { arabic } else { english }
}

/// Connect the grammar checker and the user's dictionary to the editor's text, and the engine that
/// keeps a saved file small. Nothing starts until a first text is checked or saved.
pub fn install() {
    documental_spell::personal::open(&data().join("dictionary.txt"));
    documental_spell::grammar::set_checker(java::check);
    documental_platform::shrink::set_tool(suite::shrink);
}

/// End the process now, without each loaded library's own shutdown code: MuPDF's, inside Python, faults
/// when Python was not closed first, and closing Python waits for its threads. Files are written by then.
pub fn leave(code: u32) {
    use std::io::Write;
    let _ = std::io::stdout().flush();
    let _ = std::io::stderr().flush();
    #[cfg(windows)]
    // SAFETY: ends this process alone; nothing runs after it.
    unsafe {
        let _ = windows::Win32::System::Threading::TerminateProcess(windows::Win32::System::Threading::GetCurrentProcess(), code);
    }
    #[cfg(not(windows))]
    // SAFETY: ends this process alone; nothing runs after it.
    unsafe {
        _exit(i32::try_from(code).unwrap_or(1));
    }
}

#[cfg(not(windows))]
unsafe extern "C" {
    fn _exit(code: i32) -> !;
    fn atexit(run: extern "C" fn()) -> i32;
}

/// macOS closes an app through `exit`, which runs the libraries' shutdown code that `leave` avoids. What is
/// registered last runs first, so this is asked for after each task of the engines: they may have loaded more.
pub(crate) fn leave_at_exit() {
    #[cfg(not(windows))]
    {
        extern "C" fn end() {
            leave(0);
        }
        // SAFETY: `end` is a plain function that lives as long as the program.
        let _ = unsafe { atexit(end) };
    }
}
