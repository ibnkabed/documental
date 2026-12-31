//! What Documental asks of macOS: its text reader (Vision), spell checker, voices, microphone, Finder and
//! Trash. Everything stays on this Mac. Empty on every other system.
#![cfg(target_os = "macos")]

use std::io::Write as _;
use std::ops::Range;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

use objc2::AnyThread as _;
use objc2::rc::{Retained, autoreleasepool};
use objc2::runtime::AnyObject;
use objc2_app_kit::NSSpellChecker;
use objc2_av_foundation::{AVAuthorizationStatus, AVCaptureDevice, AVMediaTypeAudio};
use objc2_avf_audio::{
    AVAudioRecorder, AVFormatIDKey, AVLinearPCMBitDepthKey, AVLinearPCMIsBigEndianKey, AVLinearPCMIsFloatKey, AVNumberOfChannelsKey, AVSampleRateKey,
};
use objc2_foundation::{NSArray, NSDictionary, NSFileManager, NSNumber, NSRange, NSString, NSURL};
use objc2_vision::{VNImageRequestHandler, VNRecognizeTextRequest, VNRequest, VNRequestTextRecognitionLevel};

fn url(path: &Path) -> Retained<NSURL> {
    NSURL::fileURLWithPath(&NSString::from_str(&path.to_string_lossy()))
}

/// A word and its place, as shares of the picture from its top left corner.
#[derive(Clone, Debug)]
pub struct Word {
    pub text: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// The lines of text of a picture file, read in `language` ("ar-SA", "en-US").
///
/// # Errors
/// The reader's own message, or that this macOS does not read the language.
pub fn read(path: &Path, language: &str) -> Result<Vec<(String, Vec<Word>)>, String> {
    autoreleasepool(|_| {
        // SAFETY: plain calls on objects owned here; the request is performed and read on this thread.
        unsafe {
            let request = VNRecognizeTextRequest::new();
            request.setRecognitionLevel(VNRequestTextRecognitionLevel::Accurate);
            let known = request.supportedRecognitionLanguagesAndReturnError().map_err(|e| e.localizedDescription().to_string())?;
            let primary = language.split('-').next().unwrap_or(language);
            // "ar-SA" on one macOS is "ar" or "ars-SA" on another.
            let tag = known
                .iter()
                .map(|l| l.to_string())
                .find(|l| l == language)
                .or_else(|| known.iter().map(|l| l.to_string()).find(|l| l.split('-').next() == Some(primary)))
                .ok_or_else(|| format!("OCR language not installed: {language}"))?;
            request.setRecognitionLanguages(&NSArray::from_retained_slice(&[NSString::from_str(&tag)]));
            request.setUsesLanguageCorrection(true);
            let handler = VNImageRequestHandler::initWithURL_options(VNImageRequestHandler::alloc(), &url(path), &NSDictionary::new());
            let asked: Retained<VNRequest> = Retained::into_super(Retained::into_super(request.clone()));
            handler.performRequests_error(&NSArray::from_retained_slice(&[asked])).map_err(|e| e.localizedDescription().to_string())?;
            let mut lines = Vec::new();
            for found in request.results().iter().flatten() {
                let Some(best) = found.topCandidates(1).firstObject() else { continue };
                let line = best.string().to_string();
                let mut words = Vec::new();
                for (start, word) in words_of(&line) {
                    let range = NSRange::new(start, word.encode_utf16().count());
                    // A word whose own place is not told takes its share of the line's.
                    let b = best.boundingBoxForRange_error(range).map_or_else(|_| found.boundingBox(), |b| b.boundingBox());
                    // Vision counts from the bottom left.
                    words.push(Word {
                        text: word.to_string(),
                        x: b.origin.x,
                        y: 1.0 - b.origin.y - b.size.height,
                        w: b.size.width,
                        h: b.size.height,
                    });
                }
                if !words.is_empty() {
                    lines.push((line, words));
                }
            }
            Ok(lines)
        }
    })
}

/// The words of a line, each with its place in UTF-16 units.
fn words_of(line: &str) -> Vec<(usize, &str)> {
    let mut out = Vec::new();
    let (mut units, mut from) = (0, None);
    for (i, c) in line.char_indices() {
        match (c.is_whitespace(), from) {
            (false, None) => from = Some((i, units)),
            (true, Some((start, at))) => {
                out.extend(line.get(start..i).map(|w| (at, w)));
                from = None;
            }
            _ => {}
        }
        units += c.len_utf16();
    }
    if let Some((start, at)) = from {
        out.extend(line.get(start..).map(|w| (at, w)));
    }
    out
}

/// The dictionary the system has for "ar-SA" or "en-US", by its own name for it.
fn dictionary(checker: &NSSpellChecker, language: &str) -> Option<Retained<NSString>> {
    let known: Vec<String> = checker.availableLanguages().iter().map(|l| l.to_string()).collect();
    let (primary, whole) = (language.split('-').next().unwrap_or(language), language.replace('-', "_"));
    let name = [whole.as_str(), primary].into_iter().find(|w| known.iter().any(|k| k == w)).map(str::to_string);
    name.or_else(|| known.into_iter().find(|k| k.split('_').next() == Some(primary))).map(|n| NSString::from_str(&n))
}

/// Whether the system spells the language. A Mac lists languages whose dictionary it does not have (Arabic on a
/// fresh one), and then finds nothing wrong in them, so it is asked about a word that is wrong.
#[must_use]
pub fn speaks(language: &str) -> bool {
    !misspelled(if language.starts_with("ar") { "المدرسسة" } else { "sentense" }, language).is_empty()
}

/// The misspelled words of `text`, as places in UTF-16 units; nothing when the language has no dictionary.
#[must_use]
pub fn misspelled(text: &str, language: &str) -> Vec<Range<usize>> {
    autoreleasepool(|_| {
        // SAFETY: the shared checker is asked with owned strings; it answers with a range alone.
        unsafe {
            let checker = NSSpellChecker::sharedSpellChecker();
            let Some(tag) = dictionary(&checker, language) else { return Vec::new() };
            let (given, length) = (NSString::from_str(text), text.encode_utf16().count());
            let (mut out, mut from) = (Vec::new(), 0);
            while from < length {
                let found = checker.checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount(
                    &given,
                    from as isize,
                    Some(&tag),
                    false,
                    0,
                    std::ptr::null_mut(),
                );
                if found.length == 0 || found.location >= length || found.location < from {
                    break;
                }
                out.push(found.location..found.location + found.length);
                from = found.location + found.length;
            }
            out
        }
    })
}

/// What the system would write for `word`, best first.
#[must_use]
pub fn suggestions(word: &str, language: &str) -> Vec<String> {
    autoreleasepool(|_| {
        let checker = NSSpellChecker::sharedSpellChecker();
        let Some(tag) = dictionary(&checker, language) else { return Vec::new() };
        let range = NSRange::new(0, word.encode_utf16().count());
        let offers = checker.guessesForWordRange_inString_language_inSpellDocumentWithTag(range, &NSString::from_str(word), Some(&tag), 0);
        offers.map(|l| l.iter().map(|s| s.to_string()).collect()).unwrap_or_default()
    })
}

/// The voices of this Mac, as `(name, language)`, e.g. `("Majed", "ar-SA")`: `say -v ?` writes one a line,
/// `Majed (Enhanced)    ar_001    # مرحبًا`.
///
/// # Errors
/// Why the system's own speaker did not answer.
pub fn voices() -> Result<Vec<(String, String)>, String> {
    let told = Command::new("/usr/bin/say").args(["-v", "?"]).stdin(Stdio::null()).output().map_err(|e| e.to_string())?;
    Ok(String::from_utf8_lossy(&told.stdout).lines().filter_map(voice).collect())
}

fn voice(line: &str) -> Option<(String, String)> {
    let before = line.split('#').next()?.trim_end();
    let (name, tag) = before.rsplit_once(char::is_whitespace)?;
    let shaped = tag.split('_').next().is_some_and(|p| (2..=3).contains(&p.len()) && p.chars().all(|c| c.is_ascii_lowercase()));
    (shaped && !name.trim().is_empty()).then(|| (name.trim().to_string(), tag.replace('_', "-")))
}

/// Speak `text` with a voice of `language` into the WAV file `out`; the voice's name.
///
/// # Errors
/// That no voice of the language is installed, or the speaker's own message.
pub fn speak(text: &str, language: &str, out: &Path) -> Result<String, String> {
    let wanted = language.to_lowercase();
    let mut fitting: Vec<_> = voices()?.into_iter().filter(|(_, l)| l.to_lowercase().starts_with(&wanted)).collect();
    // The plain voices of a language before the novelty ones: Samantha for English, a better recording first.
    fitting.sort_by_key(|(n, _)| (!n.contains("(Premium)"), !n.contains("(Enhanced)"), n != "Samantha" && n != "Majed"));
    let (name, _) = fitting.into_iter().next().ok_or_else(|| format!("no voice installed: {language}"))?;
    let mut said = Command::new("/usr/bin/say")
        .args(["-v", &name, "--file-format=WAVE", "--data-format=LEI16@22050", "-f", "-", "-o"])
        .arg(out)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    if let Some(mut door) = said.stdin.take() {
        door.write_all(text.as_bytes()).map_err(|e| e.to_string())?;
    }
    let ended = said.wait_with_output().map_err(|e| e.to_string())?;
    if ended.status.success() { Ok(name) } else { Err(String::from_utf8_lossy(&ended.stderr).trim().to_string()) }
}

/// Put a text on the clipboard.
#[must_use]
pub fn clipboard(text: &str) -> bool {
    let copied = Command::new("/usr/bin/pbcopy").env("LC_CTYPE", "UTF-8").stdin(Stdio::piped()).spawn().and_then(|mut p| {
        if let Some(mut door) = p.stdin.take() {
            door.write_all(text.as_bytes())?;
        }
        p.wait()
    });
    copied.is_ok_and(|s| s.success())
}

/// Show `path` in its folder.
pub fn reveal(path: &Path) {
    let _ = Command::new("/usr/bin/open").arg("-R").arg(path).stdin(Stdio::null()).spawn().map(|mut p| p.wait());
}

/// Move `path` to the Trash.
///
/// # Errors
/// The system's own message.
pub fn recycle(path: &Path) -> Result<(), String> {
    autoreleasepool(|_| {
        NSFileManager::defaultManager().trashItemAtURL_resultingItemURL_error(&url(path), None).map_err(|e| e.localizedDescription().to_string())
    })
}

type Taped = Receiver<Result<PathBuf, String>>;

/// The recording going on: a word to end it, and where its file comes back. One thread holds the recorder.
static TAPE: Mutex<Option<(Sender<()>, Taped)>> = Mutex::new(None);

/// Why the microphone gave nothing.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Silent {
    Already,
    NotAllowed,
    NoMicrophone,
    Nothing,
    Empty,
}

/// Whether the user lets the program hear the microphone; asks once, and waits for the answer.
fn allowed() -> bool {
    // SAFETY: the block is copied by the system and only sends a word back.
    unsafe {
        let Some(kind) = AVMediaTypeAudio else { return false };
        match AVCaptureDevice::authorizationStatusForMediaType(kind) {
            AVAuthorizationStatus::Authorized => true,
            AVAuthorizationStatus::NotDetermined => {
                let (answer, wait) = channel();
                let told = block2::RcBlock::new(move |yes: objc2::runtime::Bool| {
                    let _ = answer.send(yes.as_bool());
                });
                AVCaptureDevice::requestAccessForMediaType_completionHandler(kind, &told);
                wait.recv_timeout(Duration::from_secs(120)).unwrap_or(false)
            }
            _ => false,
        }
    }
}

fn recorder(file: &Path) -> Option<Retained<AVAudioRecorder>> {
    // SAFETY: the settings are the numbers each key asks for; the recorder is owned here.
    unsafe {
        let number = |n: Retained<NSNumber>| -> Retained<AnyObject> { Retained::into_super(Retained::into_super(Retained::into_super(n))) };
        let keys = [AVFormatIDKey?, AVSampleRateKey?, AVNumberOfChannelsKey?, AVLinearPCMBitDepthKey?, AVLinearPCMIsFloatKey?, AVLinearPCMIsBigEndianKey?];
        let values = [
            number(NSNumber::new_u32(u32::from_be_bytes(*b"lpcm"))),
            number(NSNumber::new_f64(16_000.0)),
            number(NSNumber::new_i32(1)),
            number(NSNumber::new_i32(16)),
            number(NSNumber::new_bool(false)),
            number(NSNumber::new_bool(false)),
        ];
        let settings = NSDictionary::from_retained_objects(&keys, &values);
        let made = AVAudioRecorder::initWithURL_settings_error(AVAudioRecorder::alloc(), &url(file), &settings).ok()?;
        made.record().then_some(made)
    }
}

/// Start recording the microphone (16 kHz, one channel, 16 bits: what Whisper hears).
///
/// # Errors
/// Why it did not start.
pub fn record(folder: &Path) -> Result<(), Silent> {
    let mut tape = TAPE.lock().unwrap_or_else(PoisonError::into_inner);
    if tape.is_some() {
        return Err(Silent::Already);
    }
    if !allowed() {
        return Err(Silent::NotAllowed);
    }
    let _ = std::fs::create_dir_all(folder);
    let file = folder.join("dictation.wav");
    let _ = std::fs::remove_file(&file);
    let (stop, stopped) = channel::<()>();
    let (done, taped) = channel();
    let (began, begun) = channel();
    let started = std::thread::Builder::new().name("microphone".into()).spawn(move || {
        autoreleasepool(|_| {
            let Some(tape) = recorder(&file) else {
                let _ = began.send(false);
                return;
            };
            let _ = began.send(true);
            let _ = stopped.recv();
            // SAFETY: the recorder made on this thread; its file is whole once it stops.
            unsafe { tape.stop() };
            let long = std::fs::metadata(&file).map_or(0, |m| m.len());
            let _ = done.send(if long > 4_200 { Ok(file) } else { Err(String::new()) });
        });
    });
    if started.is_err() || !begun.recv().unwrap_or(false) {
        return Err(Silent::NoMicrophone);
    }
    *tape = Some((stop, taped));
    Ok(())
}

/// End the recording; its file.
///
/// # Errors
/// Why there is nothing recorded.
pub fn recorded() -> Result<PathBuf, Silent> {
    let (stop, taped) = TAPE.lock().unwrap_or_else(PoisonError::into_inner).take().ok_or(Silent::Nothing)?;
    drop(stop);
    taped.recv().map_err(|_| Silent::Empty)?.map_err(|_| Silent::Empty)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_keep_their_place_in_utf16() {
        assert_eq!(words_of("a 😀b  c"), vec![(0, "a"), (2, "😀b"), (7, "c")]);
        assert!(words_of("  ").is_empty());
    }

    #[test]
    fn a_voice_is_read_from_its_line() {
        assert_eq!(voice("Majed               ar_001    # مرحبًا"), Some(("Majed".into(), "ar-001".into())));
        assert_eq!(voice("Bad News            en_US    # hello"), Some(("Bad News".into(), "en-US".into())));
        assert_eq!(voice("nothing here"), None);
    }

    #[test]
    fn the_system_finds_a_misspelled_word_and_offers_the_right_one() {
        assert_eq!(misspelled("This sentense is fine", "en-US"), vec![5..13]);
        assert!(suggestions("sentense", "en-US").iter().any(|s| s == "sentence"));
    }

    #[test]
    fn the_system_speaks_into_a_file() {
        let out = std::env::temp_dir().join(format!("documental-mac-{}.wav", std::process::id()));
        speak("Hello from Documental", "en", &out).unwrap();
        let bytes = std::fs::read(&out).unwrap();
        let _ = std::fs::remove_file(&out);
        assert!(bytes.starts_with(b"RIFF") && bytes.len() > 10_000);
    }
}
