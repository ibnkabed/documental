//! Where Documental keeps its own things.

use std::path::PathBuf;

/// The app's data folder: `DOCUMENTAL_DATA` when it is set, else `%APPDATA%\IbnKabed\Documental` on
/// Windows, `~/Library/Application Support/IbnKabed/Documental` on a Mac, and
/// `$XDG_DATA_HOME/ibnkabed/documental` (`~/.local/share/...`) elsewhere. `None` when the system names none.
#[must_use]
pub fn data() -> Option<PathBuf> {
    let env = |k: &str| std::env::var_os(k).filter(|v| !v.is_empty()).map(PathBuf::from);
    if let Some(named) = env("DOCUMENTAL_DATA") {
        return Some(named);
    }
    if cfg!(target_os = "macos") {
        env("HOME").map(|h| h.join("Library/Application Support/IbnKabed/Documental"))
    } else if cfg!(windows) {
        env("APPDATA").map(|d| d.join("IbnKabed").join("Documental"))
    } else {
        env("XDG_DATA_HOME").or_else(|| env("HOME").map(|h| h.join(".local/share"))).map(|d| d.join("ibnkabed/documental"))
    }
}
