//! The system's services the window asks for: a file shown in its folder, a file sent to the recycle bin
//! (the Trash on a Mac), and the microphone.

#[cfg(windows)]
#[path = "shell_windows.rs"]
mod imp;

#[cfg(target_os = "macos")]
mod imp {
    use documental_mac::Silent;
    use std::path::{Path, PathBuf};

    pub use documental_mac::{recycle, reveal};

    fn why(silent: Silent) -> String {
        match silent {
            Silent::Already => crate::say("Already recording", "التسجيل جارٍ"),
            Silent::NotAllowed => crate::say(
                "macOS did not allow the microphone. Allow it in System Settings, Privacy & Security, Microphone",
                "لم يسمح macOS بالميكروفون. اسمح به من إعدادات النظام، الخصوصية والأمن، الميكروفون",
            ),
            Silent::NoMicrophone => crate::say("No microphone is available", "لا ميكروفون متاح"),
            Silent::Nothing => crate::say("Nothing was recorded", "لا تسجيل"),
            Silent::Empty => crate::say("The recording is empty", "التسجيل فارغ"),
        }
        .to_string()
    }

    /// Start recording the microphone.
    ///
    /// # Errors
    /// Why the microphone did not start.
    pub fn record(folder: &Path) -> Result<(), String> {
        documental_mac::record(folder).map_err(why)
    }

    /// End the recording; its file.
    ///
    /// # Errors
    /// Why there is nothing recorded.
    pub fn recorded() -> Result<PathBuf, String> {
        documental_mac::recorded().map_err(why)
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
mod imp {
    use std::path::{Path, PathBuf};

    const NONE: &str = "not available on this system";

    pub fn reveal(_path: &Path) {}

    /// # Errors
    /// Always.
    pub fn recycle(_path: &Path) -> Result<(), String> {
        Err(NONE.into())
    }

    /// # Errors
    /// Always.
    pub fn record(_folder: &Path) -> Result<(), String> {
        Err(NONE.into())
    }

    /// # Errors
    /// Always.
    pub fn recorded() -> Result<PathBuf, String> {
        Err(NONE.into())
    }
}

pub use imp::*;
