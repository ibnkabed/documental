//! The user's own dictionary: words neither spelling nor grammar marks again. One plain file, a word
//! on each line, that the user can read and correct by hand.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::{PoisonError, RwLock};

#[derive(Default)]
struct Words {
    file: Option<PathBuf>,
    known: BTreeSet<String>,
}

static WORDS: RwLock<Words> = RwLock::new(Words { file: None, known: BTreeSet::new() });

/// A word as it is compared: without vowel marks, stretching or letter case.
fn plain(word: &str) -> String {
    word.trim().chars().filter(|c| !matches!(*c as u32, 0x064B..=0x0652 | 0x0670 | 0x0640)).flat_map(char::to_lowercase).collect()
}

/// Read the dictionary kept in `file`; words learned from now on are written there.
pub fn open(file: &Path) {
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let known = text.trim_start_matches('\u{feff}').lines().map(plain).filter(|w| !w.is_empty()).collect();
    *WORDS.write().unwrap_or_else(PoisonError::into_inner) = Words { file: Some(file.to_path_buf()), known };
}

/// Whether the user has added `word`.
#[must_use]
pub fn knows(word: &str) -> bool {
    WORDS.read().unwrap_or_else(PoisonError::into_inner).known.contains(&plain(word))
}

/// Add `word` to the dictionary.
///
/// # Errors
/// Why the file could not be written; the word is known until the program ends all the same.
pub fn learn(word: &str) -> Result<(), String> {
    let mut words = WORDS.write().unwrap_or_else(PoisonError::into_inner);
    let shown = word.trim();
    if shown.is_empty() || !words.known.insert(plain(shown)) {
        return Ok(());
    }
    let Some(file) = &words.file else { return Ok(()) };
    let mut text = std::fs::read_to_string(file).unwrap_or_default();
    if !text.is_empty() && !text.ends_with('\n') {
        text.push('\n');
    }
    text.push_str(shown);
    text.push('\n');
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    std::fs::write(file, text).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_learned_word_is_known_with_or_without_its_marks_and_is_kept() {
        let file = std::env::temp_dir().join(format!("doc-words-{}.txt", std::process::id()));
        std::fs::write(&file, "الرزني").unwrap();
        open(&file);
        assert!(knows("الرزني"));
        assert!(!knows("Zzxqv"));
        learn("Zzxqv").unwrap();
        learn("zzxqv").unwrap();
        assert!(knows("ZZXQV"));
        learn("كُتيّب").unwrap();
        assert!(knows("كتيب"));
        assert_eq!(std::fs::read_to_string(&file).unwrap(), "الرزني\nZzxqv\nكُتيّب\n");
        assert!(crate::misspelled("Zzxqv").is_empty());
        std::fs::remove_file(&file).unwrap();
    }
}
