//! Documental beside the clock, on Windows. A Mac has its Dock and menu bar instead: nothing is shown there.

/// What was chosen from the icon.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ask {
    Show,
    Open,
    Convert,
    Rebuild,
    Tools,
    Dictate,
    LastFolder,
    Quit,
}

#[cfg(windows)]
#[path = "tray_windows.rs"]
mod imp;

#[cfg(not(windows))]
mod imp {
    pub fn start(_asked: impl Fn(super::Ask) + Send + Sync + 'static) {}

    pub fn working(_what: u8) {}

    pub fn end() {}
}

pub use imp::{end, start, working};
