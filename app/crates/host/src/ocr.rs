//! The system's own text reader, on this machine: Windows' or the Mac's.

use serde_json::{Value, json};

/// The text of a picture file with each word's place in its pixels:
/// `{"angle", "lines": [{"text", "words": [{"text","x","y","w","h"}]}]}`.
///
/// # Errors
/// The reader's own message, or that the language is not installed.
#[cfg(windows)]
pub fn read(path: &str, language: &str) -> Result<Value, String> {
    use windows::Globalization::Language;
    use windows::Graphics::Imaging::BitmapDecoder;
    use windows::Media::Ocr::OcrEngine;
    use windows::Storage::{FileAccessMode, StorageFile};
    use windows::core::HSTRING;

    let say = |e: windows::core::Error| e.to_string();
    let path = std::path::absolute(path).map_err(|e| e.to_string())?;
    let mut tag = Language::CreateLanguage(&HSTRING::from(language)).map_err(say)?;
    if !OcrEngine::IsLanguageSupported(&tag).map_err(say)? {
        // Another country's form of the language reads it as well: en-GB for en-US.
        let primary = language.split('-').next().unwrap_or(language);
        let near = OcrEngine::AvailableRecognizerLanguages()
            .map_err(say)?
            .into_iter()
            .find(|l| l.LanguageTag().is_ok_and(|t| t.to_string().split('-').next() == Some(primary)));
        tag = near.ok_or_else(|| format!("OCR language not installed: {language}"))?;
    }
    let engine = OcrEngine::TryCreateFromLanguage(&tag).map_err(say)?;
    let file = StorageFile::GetFileFromPathAsync(&HSTRING::from(path.as_path())).and_then(|o| o.join()).map_err(say)?;
    let stream = file.OpenAsync(FileAccessMode::Read).and_then(|o| o.join()).map_err(say)?;
    let decoder = BitmapDecoder::CreateAsync(&stream).and_then(|o| o.join()).map_err(say)?;
    let bitmap = decoder.GetSoftwareBitmapAsync().and_then(|o| o.join()).map_err(say)?;
    let largest = i32::try_from(OcrEngine::MaxImageDimension().map_err(say)?).unwrap_or(i32::MAX);
    if bitmap.PixelWidth().map_err(say)? > largest || bitmap.PixelHeight().map_err(say)? > largest {
        return Err(format!("image larger than {largest} px"));
    }
    let found = engine.RecognizeAsync(&bitmap).and_then(|o| o.join()).map_err(say)?;
    let mut lines = Vec::new();
    for line in found.Lines().map_err(say)? {
        let mut words = Vec::new();
        for word in line.Words().map_err(say)? {
            let r = word.BoundingRect().map_err(say)?;
            words.push(json!({ "text": word.Text().map_err(say)?.to_string(), "x": r.X, "y": r.Y, "w": r.Width, "h": r.Height }));
        }
        lines.push(json!({ "text": line.Text().map_err(say)?.to_string(), "words": words }));
    }
    let angle = found.TextAngle().and_then(|a| a.Value()).ok();
    Ok(json!({ "angle": angle, "lines": lines }))
}

/// The same from the Mac's own reader, whose places are shares of the picture.
///
/// # Errors
/// The reader's own message, or that this macOS does not read the language.
#[cfg(target_os = "macos")]
pub fn read(path: &str, language: &str) -> Result<Value, String> {
    let path = std::path::Path::new(path);
    let (wide, high) = image::image_dimensions(path).map(|(w, h)| (f64::from(w), f64::from(h))).map_err(|e| e.to_string())?;
    let lines = documental_mac::read(path, language)?.into_iter().map(|(line, words)| {
        let words: Vec<Value> =
            words.into_iter().map(|w| json!({ "text": w.text, "x": w.x * wide, "y": w.y * high, "w": w.w * wide, "h": w.h * high })).collect();
        json!({ "text": line, "words": words })
    });
    Ok(json!({ "angle": Value::Null, "lines": lines.collect::<Vec<_>>() }))
}

/// Only Windows and macOS have a reader.
///
/// # Errors
/// Always.
#[cfg(not(any(windows, target_os = "macos")))]
pub fn read(_path: &str, _language: &str) -> Result<Value, String> {
    Err("no text reader on this system".to_string())
}
