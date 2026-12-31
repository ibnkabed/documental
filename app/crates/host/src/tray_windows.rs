//! Documental beside the clock: its icon (a page around the app's mark), its colour and its menu.
//!
//! White is normal, green a file being made, blue something being fetched. The menu's last item ends
//! the app at once. The icon has its own thread and its own hidden window.

use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::{Mutex, OnceLock, PoisonError};

use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Registry::{
    HKEY, HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_DWORD, REG_SZ, RegCloseKey, RegEnumKeyExW, RegOpenKeyExW, RegQueryValueExW, RegSetValueExW,
};
use windows::Win32::UI::Shell::{
    NIF_GUID, NIF_ICON, NIF_MESSAGE, NIF_SHOWTIP, NIF_TIP, NIM_ADD, NIM_DELETE, NIM_MODIFY, NIM_SETVERSION, NOTIFYICON_VERSION_4, NOTIFYICONDATAW,
    Shell_NotifyIconW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    AppendMenuW, CreateIconFromResourceEx, CreatePopupMenu, CreateWindowExW, DefWindowProcW, DestroyMenu, DispatchMessageW, GetCursorPos,
    GetMessageW, HICON, LR_DEFAULTCOLOR, MF_SEPARATOR, MF_STRING, MSG, PostMessageW, RegisterClassW, RegisterWindowMessageW, SetForegroundWindow,
    SetTimer, TPM_BOTTOMALIGN, TPM_LAYOUTRTL, TPM_RETURNCMD, TPM_RIGHTBUTTON, TrackPopupMenu, TranslateMessage, WINDOW_EX_STYLE, WM_APP,
    WM_CONTEXTMENU, WM_DESTROY, WM_LBUTTONUP, WM_NULL, WM_TIMER, WNDCLASSW, WS_OVERLAPPED,
};
use windows::core::{GUID, PCWSTR, PWSTR, w};

use crate::shell::wide;

pub use super::Ask;

/// This icon's own identity among all icons (never reused by another app).
const IDENTITY: GUID = GUID::from_u128(0xe0d5_9dfd_c21a_4f86_843e_e023_7661_d762);
const CLICK: u32 = WM_APP + 1;

// Carried only for the day a file of `app\assets\tray` is missing or broken: the files are read first.
const WHITE: &[u8] = include_bytes!("../../../assets/tray/white.ico");
const GREEN: &[u8] = include_bytes!("../../../assets/tray/green.ico");
const BLUE: &[u8] = include_bytes!("../../../assets/tray/blue.ico");

const MENU: [(Ask, &str, &str); 7] = [
    (Ask::Show, "Open Documental", "افتح Documental"),
    (Ask::Open, "Open a file…", "افتح ملفًا…"),
    (Ask::Convert, "Choose files to convert…", "اختر ملفات للتحويل…"),
    (Ask::Rebuild, "Rebuild a paper…", "إعادة بناء ورقة…"),
    (Ask::Tools, "PDF tools…", "أدوات PDF…"),
    (Ask::Dictate, "Dictation", "إملاء"),
    (Ask::LastFolder, "Open the last file's folder", "افتح مجلد آخر ملف"),
];
const QUIT: usize = 99;

/// 0 nothing, 1 making a file, 2 fetching.
static WORK: AtomicU8 = AtomicU8::new(0);
static ASKED: OnceLock<Box<dyn Fn(Ask) + Send + Sync>> = OnceLock::new();
static ICON: Mutex<Icon> = Mutex::new(Icon::new());

/// Which colour shows, given what is being done.
fn colour(work: u8) -> &'static str {
    match work {
        1 => "green",
        2 => "blue",
        _ => "white",
    }
}

struct Icon {
    window: isize,
    added: bool,
    by_name: bool,
    shown: String,
    images: Vec<(&'static str, isize)>,
}

impl Icon {
    const fn new() -> Self {
        Self {
            window: 0,
            added: false,
            by_name: true,
            shown: String::new(),
            images: Vec::new(),
        }
    }

    fn image(&mut self, name: &'static str) -> isize {
        if let Some((_, i)) = self.images.iter().find(|(n, _)| *n == name) {
            return *i;
        }
        let ico = match name {
            "green" => GREEN,
            "blue" => BLUE,
            _ => WHITE,
        };
        let file = crate::asset(&format!("tray\\{name}.ico"));
        let made = file.as_deref().and_then(|f| frame(f, 48)).filter(|i| *i != 0).or_else(|| frame(ico, 48)).unwrap_or(0);
        self.images.push((name, made));
        made
    }

    fn data(&self) -> NOTIFYICONDATAW {
        let mut d = NOTIFYICONDATAW { cbSize: size_of::<NOTIFYICONDATAW>() as u32, hWnd: HWND(self.window as *mut _), uID: 1, ..Default::default() };
        if self.by_name {
            d.uFlags = NIF_GUID;
            d.guidItem = IDENTITY;
        }
        d
    }

    /// Put the icon as it should be now.
    fn refresh(&mut self) {
        let work = WORK.load(Ordering::Relaxed);
        let name = colour(work);
        let tip = match work {
            1 => crate::say("Documental: working on a file", "Documental: يعمل على ملف"),
            2 => crate::say("Documental: downloading", "Documental: يُنزّل"),
            _ => "Documental",
        };
        let now = format!("{name}|{tip}");
        if self.added && self.shown == now {
            return;
        }
        let image = self.image(name);
        let mut d = self.data();
        d.uFlags |= NIF_ICON | NIF_MESSAGE | NIF_TIP | NIF_SHOWTIP;
        d.uCallbackMessage = CLICK;
        d.hIcon = HICON(image as *mut _);
        for (to, from) in d.szTip.iter_mut().zip(tip.encode_utf16().take(127)) {
            *to = from;
        }
        // SAFETY: `d` is whole and lives through each call.
        unsafe {
            if self.added {
                if Shell_NotifyIconW(NIM_MODIFY, &raw const d).as_bool() {
                    self.shown = now;
                }
                return;
            }
            // One left by a run that ended suddenly would keep the identity taken.
            let _ = Shell_NotifyIconW(NIM_DELETE, &raw const d);
            let mut ok = Shell_NotifyIconW(NIM_ADD, &raw const d).as_bool();
            if !ok && self.by_name {
                // Windows ties an identity to the first program that used it (a test build's path).
                self.by_name = false;
                d.uFlags &= !NIF_GUID;
                ok = Shell_NotifyIconW(NIM_ADD, &raw const d).as_bool();
            }
            if ok {
                self.added = true;
                self.shown = now;
                let mut v = self.data();
                v.Anonymous.uVersion = NOTIFYICON_VERSION_4;
                let _ = Shell_NotifyIconW(NIM_SETVERSION, &raw const v);
            }
        }
    }
}

/// The frame of `ico` nearest `size` pixels, as Windows draws it.
fn frame(ico: &[u8], size: i32) -> Option<isize> {
    let count = usize::from(u16::from_le_bytes([*ico.get(4)?, *ico.get(5)?]));
    let entry =
        (0..count).filter_map(|i| ico.get(6 + 16 * i..22 + 16 * i)).min_by_key(|e| (i32::from(e.first().copied().unwrap_or(0)) - size).abs())?;
    let word = |at: usize| Some(u32::from_le_bytes(entry.get(at..at + 4)?.try_into().ok()?) as usize);
    let (long, at) = (word(8)?, word(12)?);
    // SAFETY: the bytes are one frame of an icon file, checked when the file was drawn.
    unsafe { CreateIconFromResourceEx(ico.get(at..at + long)?, true, 0x0003_0000, size, size, LR_DEFAULTCOLOR) }.ok().map(|i| i.0 as isize)
}

fn menu(window: HWND) {
    // SAFETY: the menu is made, shown and destroyed here; the texts live through `AppendMenuW`.
    let chosen = unsafe {
        let Ok(menu) = CreatePopupMenu() else { return };
        for (i, (_, english, arabic)) in MENU.iter().enumerate() {
            let _ = AppendMenuW(menu, MF_STRING, i + 1, PCWSTR(wide(crate::say(english, arabic)).as_ptr()));
        }
        let _ = AppendMenuW(menu, MF_SEPARATOR, 0, PCWSTR::null());
        let _ = AppendMenuW(menu, MF_STRING, QUIT, PCWSTR(wide(crate::say("Close Documental", "إغلاق Documental")).as_ptr()));
        let mut at = POINT::default();
        let _ = GetCursorPos(&raw mut at);
        // Without the foreground the menu would stay open when the user clicks elsewhere.
        let _ = SetForegroundWindow(window);
        let side = if crate::language() == "ar" { TPM_LAYOUTRTL } else { TPM_RETURNCMD };
        let chosen = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | side, at.x, at.y, None, window, None);
        let _ = PostMessageW(Some(window), WM_NULL, WPARAM(0), LPARAM(0));
        let _ = DestroyMenu(menu);
        usize::try_from(chosen.0).unwrap_or(0)
    };
    match chosen {
        0 => {}
        QUIT => ask(Ask::Quit),
        n => {
            if let Some((what, ..)) = MENU.get(n - 1) {
                ask(*what);
            }
        }
    }
}

fn ask(what: Ask) {
    if let Some(asked) = ASKED.get() {
        asked(what);
    }
}

fn again() -> u32 {
    static MESSAGE: OnceLock<u32> = OnceLock::new();
    // SAFETY: a fixed name.
    *MESSAGE.get_or_init(|| unsafe { RegisterWindowMessageW(w!("TaskbarCreated")) })
}

unsafe extern "system" fn heard(window: HWND, message: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match message {
        CLICK => match (lp.0 & 0xffff) as u32 {
            WM_LBUTTONUP => ask(Ask::Show),
            WM_CONTEXTMENU => menu(window),
            _ => {}
        },
        WM_TIMER => ICON.lock().unwrap_or_else(PoisonError::into_inner).refresh(),
        m if m == again() => {
            // Explorer started again: its icons are gone.
            let mut icon = ICON.lock().unwrap_or_else(PoisonError::into_inner);
            icon.added = false;
            icon.refresh();
        }
        WM_DESTROY => {}
        // SAFETY: the message as it came.
        _ => return unsafe { DefWindowProcW(window, message, wp, lp) },
    }
    LRESULT(0)
}

/// Show the icon; `asked` hears each choice, on the icon's own thread.
pub fn start(asked: impl Fn(Ask) + Send + Sync + 'static) {
    if ASKED.set(Box::new(asked)).is_err() {
        return;
    }
    let started = std::thread::Builder::new().name("tray".into()).spawn(|| {
        // SAFETY: an ordinary hidden window with its own message loop, on this thread alone.
        unsafe {
            let module = GetModuleHandleW(None).unwrap_or_default();
            let class = WNDCLASSW { lpfnWndProc: Some(heard), hInstance: module.into(), lpszClassName: w!("IbnKabedDocumentalAppTray"), ..Default::default() };
            RegisterClassW(&raw const class);
            let _ = again();
            let Ok(window) = CreateWindowExW(
                WINDOW_EX_STYLE(0),
                w!("IbnKabedDocumentalAppTray"),
                w!("Documental"),
                WS_OVERLAPPED,
                0,
                0,
                0,
                0,
                None,
                None,
                Some(module.into()),
                None,
            ) else {
                return;
            };
            {
                let mut icon = ICON.lock().unwrap_or_else(PoisonError::into_inner);
                icon.window = window.0 as isize;
                icon.refresh();
            }
            promote();
            SetTimer(Some(window), 1, 400, None);
            let mut m = MSG::default();
            while GetMessageW(&raw mut m, None, 0, 0).as_bool() {
                let _ = TranslateMessage(&raw const m);
                DispatchMessageW(&raw const m);
            }
        }
    });
    drop(started);
}

/// What the app is doing: 0 nothing, 1 making a file, 2 fetching.
pub fn working(what: u8) {
    WORK.store(what, Ordering::Relaxed);
}

/// Take the icon away; the app is ending.
pub fn end() {
    let mut icon = ICON.lock().unwrap_or_else(PoisonError::into_inner);
    if std::mem::take(&mut icon.added) {
        let d = icon.data();
        // SAFETY: `d` is whole.
        let _ = unsafe { Shell_NotifyIconW(NIM_DELETE, &raw const d) };
    }
}

/// Keep the icon beside the clock rather than behind the arrow, unless the user has chosen.
fn promote() {
    let Some(exe) = std::env::current_exe().ok().and_then(|e| e.file_name().map(|n| format!("\\{}", n.to_string_lossy().to_lowercase()))) else {
        return;
    };
    // SAFETY: each key opened is closed, each buffer is given with its size.
    unsafe {
        let mut all = HKEY::default();
        if RegOpenKeyExW(HKEY_CURRENT_USER, w!("Control Panel\\NotifyIconSettings"), None, KEY_READ, &raw mut all).is_err() {
            return;
        }
        for i in 0.. {
            let mut name = [0u16; 256];
            let mut long = 256;
            if RegEnumKeyExW(all, i, Some(PWSTR(name.as_mut_ptr())), &raw mut long, None, None, None, None).is_err() {
                break;
            }
            let mut one = HKEY::default();
            if RegOpenKeyExW(all, PCWSTR(name.as_ptr()), None, KEY_READ | KEY_SET_VALUE, &raw mut one).is_err() {
                continue;
            }
            let mut path = [0u16; 1024];
            let mut bytes = 2048u32;
            let mut kind = REG_SZ;
            let read =
                RegQueryValueExW(one, w!("ExecutablePath"), None, Some(&raw mut kind), Some(path.as_mut_ptr().cast()), Some(&raw mut bytes)).is_ok();
            let path = String::from_utf16_lossy(path.get(..bytes as usize / 2).unwrap_or_default());
            if read
                && path.trim_end_matches('\0').to_lowercase().ends_with(&exe)
                && RegQueryValueExW(one, w!("IsPromoted"), None, None, None, None).is_err()
            {
                let _ = RegSetValueExW(one, w!("IsPromoted"), None, REG_DWORD, Some(&1u32.to_le_bytes()));
            }
            let _ = RegCloseKey(one);
        }
        let _ = RegCloseKey(all);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_colour_tells_what_is_being_done() {
        assert_eq!([colour(0), colour(1), colour(2)], ["white", "green", "blue"]);
    }

    #[test]
    fn a_broken_icon_file_is_no_icon() {
        for broken in [&b""[..], b"not an icon", WHITE.get(..200).unwrap_or_default()] {
            assert!(frame(broken, 48).is_none_or(|i| i == 0));
        }
    }

    #[test]
    fn every_colour_has_its_48_pixel_frame() {
        for ico in [WHITE, GREEN, BLUE] {
            assert!(frame(ico, 48).is_some_and(|i| i != 0));
        }
    }

    #[test]
    fn quitting_is_no_item_among_the_others_and_none_repeats() {
        assert!(MENU.iter().all(|(a, ..)| *a != Ask::Quit));
        assert!(MENU.len() < QUIT);
    }
}
