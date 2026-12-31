//! documental-spell — misspelled words in text being edited, found by
//! the operating system's own spell checker: on Windows its Spell Checking API, with the
//! dictionaries of the languages installed (English and Arabic on the user's machine). Arabic
//! script runs are checked in Arabic, the rest in English. When a language is not
//! installed ([`speaks`]) nothing is reported here, and the checker the program carries spells it too. Grammar ([`grammar`]) comes from the checker the program carries.
//! Nothing leaves the machine.

#![deny(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::ops::Range;

pub mod grammar;
pub mod personal;

/// Whether a character belongs to the Arabic script (letters, marks, presentation forms).
fn arabic(c: char) -> bool {
    matches!(c as u32, 0x0600..=0x06FF | 0x0750..=0x077F | 0x08A0..=0x08FF | 0xFB50..=0xFDFF | 0xFE70..=0xFEFF)
}

/// The text cut into runs of one script (`true` for Arabic), byte ranges. Spaces and marks
/// that belong to neither join the run they are in.
fn runs(text: &str) -> Vec<(Range<usize>, bool)> {
    let mut out: Vec<(Range<usize>, bool)> = Vec::new();
    for (i, c) in text.char_indices() {
        let end = i + c.len_utf8();
        let kind = if arabic(c) {
            Some(true)
        } else if c.is_alphabetic() {
            Some(false)
        } else {
            None
        };
        match (out.last_mut(), kind) {
            (Some((r, k)), Some(kind)) if *k == kind => r.end = end,
            (Some((r, _)), None) => r.end = end,
            (_, Some(kind)) => out.push((i..end, kind)),
            (None, None) => {}
        }
    }
    out
}

/// Whether this computer has a speller for the language (`ar` or `en`).
#[must_use]
pub fn speaks(language: &str) -> bool {
    imp::speaks(if language.starts_with("ar") { "ar-SA" } else { "en-US" })
}

/// The byte ranges of `text` the spell checker marks as misspelled, in order.
pub fn misspelled(text: &str) -> Vec<Range<usize>> {
    if text.trim().is_empty() || text.len() > 20_000 {
        return Vec::new();
    }
    let mut out = Vec::new();
    for (range, is_arabic) in runs(text) {
        let Some(run) = text.get(range.clone()) else { continue };
        for r in imp::check(run, if is_arabic { "ar-SA" } else { "en-US" }) {
            if run.get(r.clone()).is_some_and(personal::knows) {
                continue;
            }
            out.push(range.start + r.start..range.start + r.end);
        }
    }
    out
}

/// What the spell checker offers instead of `word` (one word, Arabic or not), best first, at
/// most `limit`; nothing when it has no dictionary for the language or no idea.
pub fn suggestions(word: &str, limit: usize) -> Vec<String> {
    let word = word.trim();
    if word.is_empty() || word.len() > 200 || word.chars().any(char::is_whitespace) {
        return Vec::new();
    }
    let language = if word.chars().any(arabic) { "ar-SA" } else { "en-US" };
    let mut out = imp::suggest(word, language);
    out.retain(|s| s != word && !s.trim().is_empty());
    out.dedup();
    out.truncate(limit);
    out
}

/// UTF-16 offsets (what Windows and Java count) to byte offsets of `text`.
#[must_use]
pub fn utf16_range(text: &str, start: usize, len: usize) -> Option<Range<usize>> {
    utf16_to_bytes(text, start, len)
}

fn utf16_to_bytes(text: &str, start: usize, len: usize) -> Option<Range<usize>> {
    let mut units = 0;
    let (mut a, mut b) = (None, None);
    for (i, c) in text.char_indices() {
        if units == start {
            a = Some(i);
        }
        if units == start + len {
            b = Some(i);
        }
        units += c.len_utf16();
    }
    if units == start + len {
        b = Some(text.len());
    }
    Some(a?..b?)
}

#[cfg(windows)]
mod imp {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::ops::Range;

    use windows::Win32::Globalization::{ISpellChecker, ISpellCheckerFactory, ISpellingError, SpellCheckerFactory};
    use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED, CoCreateInstance, CoInitializeEx, CoTaskMemFree};
    use windows::core::{HSTRING, PWSTR};

    /// The misspelled byte ranges found in one text.
    type Found = Vec<Range<usize>>;

    thread_local! {
        /// One checker per language for the thread (COM objects stay on their apartment), `None`
        /// for a language Windows has no dictionary for.
        static CHECKERS: RefCell<HashMap<&'static str, Option<ISpellChecker>>> = RefCell::new(HashMap::new());
        /// Results by text: the editor asks every frame, the checker is asked once.
        static CACHE: RefCell<HashMap<(String, &'static str), Found>> = RefCell::new(HashMap::new());
    }

    fn checker(language: &'static str) -> Option<ISpellChecker> {
        CHECKERS.with(|c| {
            c.borrow_mut()
                .entry(language)
                .or_insert_with(|| {
                    // SAFETY: plain COM calls with owned arguments; the interfaces are released on drop.
                    #[allow(unsafe_code)]
                    unsafe {
                        // Already initialised on the UI thread (S_FALSE) or in another mode: either way usable.
                        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
                        let factory: ISpellCheckerFactory = CoCreateInstance(&SpellCheckerFactory, None, CLSCTX_INPROC_SERVER).ok()?;
                        let tag = HSTRING::from(language);
                        if !factory.IsSupported(&tag).ok()?.as_bool() {
                            return None;
                        }
                        factory.CreateSpellChecker(&tag).ok()
                    }
                })
                .clone()
        })
    }

    pub(super) fn speaks(language: &'static str) -> bool {
        checker(language).is_some()
    }

    pub(super) fn suggest(word: &str, language: &'static str) -> Vec<String> {
        let Some(checker) = checker(language) else { return Vec::new() };
        let mut out = Vec::new();
        // SAFETY: as above; `Next` writes one string or none, which is ours to free.
        #[allow(unsafe_code)]
        unsafe {
            let Ok(list) = checker.Suggest(&HSTRING::from(word)) else { return out };
            for _ in 0..20 {
                let mut item = [PWSTR::null()];
                let mut fetched = 0u32;
                if list.Next(&mut item, Some(&mut fetched)).is_err() || fetched == 0 {
                    break;
                }
                let [s] = item;
                if s.is_null() {
                    break;
                }
                if let Ok(text) = s.to_string() {
                    out.push(text);
                }
                CoTaskMemFree(Some(s.0 as *const _));
            }
        }
        out
    }

    pub(super) fn check(text: &str, language: &'static str) -> Vec<Range<usize>> {
        let key = (text.to_string(), language);
        if let Some(hit) = CACHE.with(|c| c.borrow().get(&key).cloned()) {
            return hit;
        }
        let mut out = Vec::new();
        if let Some(checker) = checker(language) {
            // SAFETY: as above; `Next` writes one interface or none into `error`.
            #[allow(unsafe_code)]
            unsafe {
                if let Ok(errors) = checker.Check(&HSTRING::from(text)) {
                    for _ in 0..1000 {
                        let mut error: Option<ISpellingError> = None;
                        if errors.Next(&mut error).is_err() {
                            break;
                        }
                        let Some(error) = error else { break };
                        let (Ok(start), Ok(len)) = (error.StartIndex(), error.Length()) else { continue };
                        if let Some(r) = super::utf16_to_bytes(text, start as usize, len as usize) {
                            out.push(r);
                        }
                    }
                }
            }
        }
        CACHE.with(|c| {
            let mut c = c.borrow_mut();
            if c.len() > 256 {
                c.clear();
            }
            c.insert(key, out.clone());
        });
        out
    }
}

#[cfg(target_os = "macos")]
mod imp {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::ops::Range;

    type Found = Vec<Range<usize>>;

    thread_local! {
        /// Results by text: the editor asks every frame, the checker is asked once.
        static CACHE: RefCell<HashMap<(String, &'static str), Found>> = RefCell::new(HashMap::new());
    }

    pub(super) fn check(text: &str, language: &'static str) -> Found {
        let key = (text.to_string(), language);
        if let Some(hit) = CACHE.with(|c| c.borrow().get(&key).cloned()) {
            return hit;
        }
        let units = documental_mac::misspelled(text, language);
        let out: Found = units.into_iter().filter_map(|r| super::utf16_to_bytes(text, r.start, r.len())).collect();
        CACHE.with(|c| {
            let mut c = c.borrow_mut();
            if c.len() > 256 {
                c.clear();
            }
            c.insert(key, out.clone());
        });
        out
    }

    pub(super) fn speaks(language: &'static str) -> bool {
        documental_mac::speaks(language)
    }

    pub(super) fn suggest(word: &str, language: &'static str) -> Vec<String> {
        documental_mac::suggestions(word, language)
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
mod imp {
    pub(super) fn check(_text: &str, _language: &'static str) -> Vec<std::ops::Range<usize>> {
        Vec::new()
    }

    pub(super) fn speaks(_language: &'static str) -> bool {
        false
    }

    pub(super) fn suggest(_word: &str, _language: &'static str) -> Vec<String> {
        Vec::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_is_cut_into_arabic_and_other_runs() {
        let t = "Hello مرحبا world";
        let r: Vec<_> = runs(t).into_iter().map(|(r, a)| (&t[r], a)).collect();
        assert_eq!(r, vec![("Hello ", false), ("مرحبا ", true), ("world", false)]);
    }

    #[test]
    fn utf16_offsets_become_byte_offsets() {
        let t = "aé😀b";
        assert_eq!(utf16_to_bytes(t, 1, 1), Some(1..3));
        assert_eq!(utf16_to_bytes(t, 2, 2), Some(3..7));
        assert_eq!(utf16_to_bytes(t, 4, 1), Some(7..8));
    }

    /// The real checker, where Windows has the English dictionary (every Windows has).
    #[cfg(windows)]
    #[test]
    fn windows_finds_a_misspelled_english_word() {
        let t = "This sentense is fine";
        let found: Vec<_> = misspelled(t).into_iter().map(|r| &t[r]).collect();
        assert_eq!(found, vec!["sentense"]);
    }

    #[cfg(windows)]
    #[test]
    fn windows_offers_the_right_spelling() {
        assert!(suggestions("sentense", 5).iter().any(|s| s == "sentence"), "{:?}", suggestions("sentense", 5));
        assert!(suggestions("two words", 5).is_empty());
    }

    /// Arabic, where its dictionary is installed (the user's machine has ar-SA).
    #[cfg(windows)]
    #[test]
    fn windows_finds_a_misspelled_arabic_word_when_arabic_is_installed() {
        if imp::check("كتاب", "ar-SA").is_empty() && imp::check("كتابببب", "ar-SA").is_empty() {
            return; // no Arabic dictionary on this machine
        }
        let t = "هذا كتاب جمييييل";
        let found: Vec<_> = misspelled(t).into_iter().map(|r| &t[r]).collect();
        assert_eq!(found, vec!["جمييييل"]);
    }

    /// Arabic suggestions, where its dictionary is installed.
    #[cfg(windows)]
    #[test]
    fn windows_offers_arabic_spelling_when_arabic_is_installed() {
        if imp::check("كتابببب", "ar-SA").is_empty() {
            return; // no Arabic dictionary on this machine
        }
        let offers = suggestions("مدرصة", 6);
        assert!(offers.iter().any(|s| s == "مدرسة"), "{offers:?}");
        let t = "This documnet مدرصة جديدة";
        let found: Vec<_> = misspelled(t).into_iter().map(|r| &t[r]).collect();
        assert_eq!(found, vec!["documnet", "مدرصة"]);
    }
}
