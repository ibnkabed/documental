//! Grammar in text being edited: the checker is LanguageTool, carried
//! inside the program by `documental-host` and connected here with [`set_checker`]. The window never
//! waits for it: a text is handed to one background thread and its marks are there on a later frame.
//! Without a checker no grammar is marked and nothing else changes.

use std::collections::HashMap;
use std::ops::Range;
use std::sync::{Arc, Condvar, Mutex, OnceLock, PoisonError};
use std::time::{Duration, Instant};

/// Typing is left to settle this long before a text is checked.
const SETTLE: Duration = Duration::from_millis(400);
/// After a checker that did not answer, how long before another try.
const REST: Duration = Duration::from_secs(30);

/// One place in a text the grammar checker marks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Mark {
    /// Bytes of the text.
    pub range: Range<usize>,
    /// Why, in the text's own language.
    pub message: String,
    /// What to write there instead, best first.
    pub offers: Vec<String>,
}

/// Finds the marks of a text in a language (`ar` or `en-US`); `None` when it cannot.
pub type Checker = fn(&str, &str) -> Option<Vec<Mark>>;

static CHECKER: OnceLock<Checker> = OnceLock::new();

/// Connect the checker the program carries. The first one stays.
pub fn set_checker(checker: Checker) {
    let _ = CHECKER.set(checker);
}

/// The marks of `text` now, on this thread: for checking a whole document.
#[must_use]
pub fn check_now(text: &str) -> Option<Vec<Mark>> {
    CHECKER.get().and_then(|check| check(text, language(text)))
}

#[derive(Default)]
struct State {
    /// The marks of texts already checked.
    done: HashMap<String, Arc<Vec<Mark>>>,
    /// The newest text to check; an older one nobody waits for any more is dropped.
    wanted: Option<String>,
    /// Nothing answers until then.
    down: Option<Instant>,
}

struct Shared {
    state: Mutex<State>,
    wake: Condvar,
}

fn shared() -> Option<&'static Shared> {
    static SHARED: OnceLock<Option<Shared>> = OnceLock::new();
    static WORKER: OnceLock<bool> = OnceLock::new();
    let shared = SHARED.get_or_init(|| Some(Shared { state: Mutex::default(), wake: Condvar::new() })).as_ref()?;
    let runs = *WORKER.get_or_init(|| std::thread::Builder::new().name("grammar".into()).spawn(move || work(shared)).is_ok());
    runs.then_some(shared)
}

/// The grammar marks of `text`, or `None` while they are being found: ask again on a later frame.
pub fn marks(text: &str) -> Option<Arc<Vec<Mark>>> {
    let none = || Some(Arc::new(Vec::new()));
    // A lone word has no grammar; a very long text is left to the spell checker.
    if CHECKER.get().is_none() || text.len() > 20_000 || text.split_whitespace().nth(1).is_none() {
        return none();
    }
    let Some(shared) = shared() else { return none() };
    let mut state = shared.state.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some(found) = state.done.get(text) {
        return Some(Arc::clone(found));
    }
    if state.down.is_some_and(|until| Instant::now() < until) {
        return none();
    }
    if state.wanted.as_deref() != Some(text) {
        state.wanted = Some(text.to_string());
        shared.wake.notify_one();
    }
    None
}

fn work(shared: &'static Shared) {
    loop {
        let mut state = shared.state.lock().unwrap_or_else(PoisonError::into_inner);
        let text = loop {
            match state.wanted.clone() {
                None => state = shared.wake.wait(state).unwrap_or_else(PoisonError::into_inner),
                Some(text) => {
                    // Settled when nothing newer came in the meantime.
                    state = shared.wake.wait_timeout(state, SETTLE).unwrap_or_else(PoisonError::into_inner).0;
                    if state.wanted.as_deref() == Some(text.as_str()) {
                        break text;
                    }
                }
            }
        };
        drop(state);
        let answer = check_now(&text);
        let mut state = shared.state.lock().unwrap_or_else(PoisonError::into_inner);
        match answer {
            Some(found) => {
                state.down = None;
                if state.done.len() > 256 {
                    state.done.clear();
                }
                state.done.insert(text.clone(), Arc::new(found));
            }
            None => state.down = Some(Instant::now() + REST),
        }
        if state.wanted.as_deref() == Some(text.as_str()) {
            state.wanted = None;
        }
    }
}

/// The language a text is checked in: Arabic when most of its letters are.
fn language(text: &str) -> &'static str {
    let (arabic, other) =
        text.chars().filter(|c| c.is_alphabetic()).fold((0usize, 0usize), |(a, o), c| if super::arabic(c) { (a + 1, o) } else { (a, o + 1) });
    if arabic > other { "ar" } else { "en-US" }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_language_is_the_one_most_letters_are_in() {
        assert_eq!(language("ملف PDF جديد في المجلد"), "ar");
        assert_eq!(language("The word كتاب means book"), "en-US");
    }

    /// The checker answers on another thread; the window asks again on a later frame.
    #[test]
    fn a_text_is_checked_in_the_background_and_its_marks_kept() {
        fn checker(text: &str, language: &str) -> Option<Vec<Mark>> {
            Some(vec![Mark { range: 0..text.len(), message: language.to_string(), offers: Vec::new() }])
        }
        set_checker(checker);
        let text = "حضر المهندسين الاجتماع";
        let found = (0..100).find_map(|_| {
            let found = marks(text);
            if found.is_none() {
                std::thread::sleep(Duration::from_millis(50));
            }
            found
        });
        assert_eq!(found.map(|m| m.iter().map(|m| m.message.clone()).collect::<Vec<_>>()), Some(vec!["ar".to_string()]));
    }

    #[test]
    fn a_lone_word_is_not_asked_about() {
        assert_eq!(marks("كلمة").map(|m| m.len()), Some(0));
        assert_eq!(marks("  ").map(|m| m.len()), Some(0));
    }
}
