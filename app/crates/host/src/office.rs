//! Word, Excel and PowerPoint files into PDF, and page descriptions of our own into PDF.

use office2pdf::config::{ConvertOptions, Format, PdfStandard, XlsxUiScript};
use std::path::{Path, PathBuf};

/// The fonts a document is set in besides the installed ones: Documental's own library.
fn font_folders() -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> = crate::home().map(|h| h.join("fonts")).into_iter().filter(|p| p.is_dir()).collect();
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        out.push(PathBuf::from(local).join("Microsoft").join("Windows").join("Fonts"));
    }
    out
}

/// Convert `data` (a .docx, .xlsx or .pptx file, named by `extension`); returns the PDF and what the
/// converter could not do.
///
/// # Errors
/// The converter's message when the file cannot be read.
pub fn convert(data: &[u8], extension: &str, archival: bool) -> Result<(Vec<u8>, Vec<String>), String> {
    let format = Format::from_extension(extension).ok_or_else(|| format!("not a document this reads: {extension}"))?;
    let options = ConvertOptions {
        font_paths: font_folders(),
        pdf_standard: archival.then_some(PdfStandard::PdfA2b),
        xlsx_ui_script: XlsxUiScript::Latin,
        ..Default::default()
    };
    let made = office2pdf::convert_bytes(data, format, &options).map_err(|e| e.to_string())?;
    Ok((made.pdf, made.warnings.iter().map(ToString::to_string).collect()))
}

/// Set a page description (Typst markup) whose pictures lie in `folder`.
///
/// # Errors
/// The layout engine's message, or a picture that cannot be read.
pub fn typeset(source: &str, folder: Option<&Path>, fonts: &[PathBuf]) -> Result<Vec<u8>, String> {
    let mut files = Vec::new();
    if let Some(folder) = folder {
        for entry in std::fs::read_dir(folder).map_err(|e| e.to_string())?.flatten() {
            if entry.path().is_file() {
                files.push((entry.file_name().to_string_lossy().into_owned(), std::fs::read(entry.path()).map_err(|e| e.to_string())?));
            }
        }
    }
    let mut paths = fonts.to_vec();
    paths.extend(font_folders());
    office2pdf::typeset(source, files, &paths).map_err(|e| e.to_string())
}
