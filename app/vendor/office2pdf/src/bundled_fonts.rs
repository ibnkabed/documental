//! Documental: the converter ships no font files. The fallback families below
//! are taken from the app's own `fonts` folder or the machine's fonts when the
//! caller passes them (`ConvertOptions::font_paths`); nothing is added here.

use typst::text::Font;

pub(crate) const NOTO_SERIF_FAMILY: &str = "Noto Serif";
pub(crate) const NOTO_SANS_FAMILY: &str = "Noto Sans";
pub(crate) const SELAWIK_FAMILY: &str = "Selawik";

pub(crate) fn noto_serif_fonts() -> &'static [Font] {
    &[]
}

pub(crate) fn noto_sans_fonts() -> &'static [Font] {
    &[]
}

pub(crate) fn selawik_fonts() -> &'static [Font] {
    &[]
}
