//! The system's own voices, on this machine: a text spoken into a sound file.

#[cfg(not(target_os = "macos"))]
use std::path::Path;

/// The voices Windows has, as `(name, language)`, e.g. `("Microsoft Naayf", "ar-SA")`.
///
/// # Errors
/// Windows' own message.
#[cfg(windows)]
pub fn voices() -> Result<Vec<(String, String)>, String> {
    use windows::Media::SpeechSynthesis::SpeechSynthesizer;
    let say = |e: windows::core::Error| e.to_string();
    let mut out = Vec::new();
    for voice in SpeechSynthesizer::AllVoices().map_err(say)? {
        out.push((voice.DisplayName().map_err(say)?.to_string(), voice.Language().map_err(say)?.to_string()));
    }
    Ok(out)
}

/// Speak `text` with the first voice of `language` ("ar", "en-US", ...) into the WAV file `out`; the
/// voice's name.
///
/// # Errors
/// That no voice of the language is installed, or Windows' own message.
#[cfg(windows)]
pub fn speak(text: &str, language: &str, out: &Path) -> Result<String, String> {
    use windows::Media::SpeechSynthesis::SpeechSynthesizer;
    use windows::Storage::Streams::{Buffer, DataReader, InputStreamOptions};
    use windows::core::HSTRING;

    let say = |e: windows::core::Error| e.to_string();
    let wanted = language.to_lowercase();
    let mut chosen = None;
    for voice in SpeechSynthesizer::AllVoices().map_err(say)? {
        if voice.Language().map_err(say)?.to_string().to_lowercase().starts_with(&wanted) {
            chosen = Some(voice);
            break;
        }
    }
    let voice = chosen.ok_or_else(|| format!("no voice installed: {language}"))?;
    let speaker = SpeechSynthesizer::new().map_err(say)?;
    speaker.SetVoice(&voice).map_err(say)?;
    let stream = speaker.SynthesizeTextToStreamAsync(&HSTRING::from(text)).and_then(|o| o.join()).map_err(say)?;
    let size = u32::try_from(stream.Size().map_err(say)?).map_err(|e| e.to_string())?;
    let mut bytes = Vec::with_capacity(size as usize);
    // The stream gives what it has at each asking; the sound is whole when it gives nothing more.
    while bytes.len() < size as usize {
        let room = Buffer::Create(size).map_err(say)?;
        let got = stream.ReadAsync(&room, size, InputStreamOptions::None).and_then(|o| o.join()).map_err(say)?;
        let length = got.Length().map_err(say)? as usize;
        if length == 0 {
            break;
        }
        let mut part = vec![0u8; length];
        DataReader::FromBuffer(&got).and_then(|r| r.ReadBytes(&mut part)).map_err(say)?;
        bytes.extend_from_slice(&part);
    }
    std::fs::write(out, bytes).map_err(|e| e.to_string())?;
    voice.DisplayName().map(|n| n.to_string()).map_err(say)
}

#[cfg(target_os = "macos")]
pub use documental_mac::{speak, voices};

/// Only Windows and macOS have voices.
///
/// # Errors
/// Always.
#[cfg(not(any(windows, target_os = "macos")))]
pub fn voices() -> Result<Vec<(String, String)>, String> {
    Err("no voices on this system".to_string())
}

/// Only Windows and macOS have voices.
///
/// # Errors
/// Always.
#[cfg(not(any(windows, target_os = "macos")))]
pub fn speak(_text: &str, _language: &str, _out: &Path) -> Result<String, String> {
    Err("no voices on this system".to_string())
}
