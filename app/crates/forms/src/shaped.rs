//! Arabic, Hebrew and Thai in a form field's appearance.
//!
//! The standard fonts can't draw these scripts, so a value in them used to be drawn as `?` and
//! marked `PCUndrawn`. Here such a line is laid out in display order (unicode-bidi), each
//! Arabic, Hebrew or Thai run is shaped with the craft-fonts face (as added page text is), and
//! its glyphs are painted as filled outlines in the appearance stream; the rest stays Helvetica
//! text. No font object is added, so the appearance stays one stream; the field's value (`/V`)
//! keeps the typed text for search, copy and other viewers.

use documental_fonts::{
    ShapedCluster, ShapedScript, arabic_has, hebrew_has, helvetica_width, literal, shape_arabic, shape_hebrew, shape_thai, shaped_glyph, thai_has,
    win_ansi, win_ansi_encodable,
};
use unicode_bidi::{Level, ParagraphBidiInfo};

/// One piece of a line in drawing order: Helvetica text, or shaped clusters.
pub(crate) enum Piece {
    Latin(String),
    Shaped(Vec<ShapedCluster>),
}

fn is_arabic(c: char) -> bool {
    matches!(c, '\u{0600}'..='\u{06FF}' | '\u{0750}'..='\u{077F}' | '\u{08A0}'..='\u{08FF}' | '\u{FB50}'..='\u{FDFF}' | '\u{FE70}'..='\u{FEFF}')
}

fn is_hebrew(c: char) -> bool {
    matches!(c, '\u{0590}'..='\u{05FF}' | '\u{FB1D}'..='\u{FB4F}')
}

fn is_thai(c: char) -> bool {
    matches!(c, '\u{0E00}'..='\u{0E7F}')
}

fn is_bidi_control(c: char) -> bool {
    matches!(c, '\u{200E}' | '\u{200F}' | '\u{061C}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

fn mirrored(c: char) -> char {
    match c {
        '(' => ')',
        ')' => '(',
        '[' => ']',
        ']' => '[',
        '{' => '}',
        '}' => '{',
        '<' => '>',
        '>' => '<',
        '«' => '»',
        '»' => '«',
        other => other,
    }
}

/// Whether `text` needs shaping and every character can be drawn: by Helvetica (WinAnsi) or by
/// a craft-fonts face. False without the faces, and for text Helvetica alone can draw.
pub(crate) fn wanted(text: &str) -> bool {
    let mut needs = false;
    for c in text.chars().filter(|c| !matches!(c, '\n' | '\r' | '\t') && !is_bidi_control(*c)) {
        if win_ansi_encodable(c) {
            continue;
        }
        let face = (is_arabic(c) && arabic_has(c)) || (is_hebrew(c) && hebrew_has(c)) || (is_thai(c) && thai_has(c));
        if !face {
            return false;
        }
        needs = true;
    }
    needs && layout(text).is_some()
}

/// `line` in display order, split into Helvetica and shaped pieces. `None` when a run can't be
/// shaped (a character the face lacks), so the caller keeps the old drawing.
pub(crate) fn layout(line: &str) -> Option<Vec<Piece>> {
    let line: String = line.chars().map(|c| if matches!(c, '\n' | '\r' | '\t') { ' ' } else { c }).collect();
    // unicode-bidi indexes the first level of a line, so an empty one would panic.
    if line.is_empty() {
        return Some(Vec::new());
    }
    // The paragraph's direction follows its first strong letter, as viewers do for a field.
    let info = ParagraphBidiInfo::new(&line, None);
    let (levels, runs) = info.visual_runs(0..line.len());
    let mut pieces = Vec::new();
    for run in runs {
        let run_rtl = levels.get(run.start).is_some_and(Level::is_rtl);
        let text = line.get(run)?;
        let mut segments: Vec<(Option<ShapedScript>, String)> = Vec::new();
        for c in text.chars().filter(|c| !is_bidi_control(*c)) {
            let after_hebrew = segments.last().is_some_and(|(kind, _)| *kind == Some(ShapedScript::Hebrew));
            let script = if is_thai(c) {
                Some(ShapedScript::Thai)
            } else if is_hebrew(c) || (run_rtl && after_hebrew && !c.is_alphanumeric() && hebrew_has(c)) {
                Some(ShapedScript::Hebrew)
            } else if is_arabic(c) || (run_rtl && !c.is_alphanumeric() && !win_ansi_encodable(c) && arabic_has(c)) {
                Some(ShapedScript::Arabic)
            } else {
                None
            };
            match segments.last_mut() {
                Some((kind, s)) if *kind == script => s.push(c),
                _ => segments.push((script, c.to_string())),
            }
        }
        if run_rtl {
            segments.reverse();
        }
        for (script, s) in segments {
            pieces.push(match script {
                Some(ShapedScript::Arabic) => Piece::Shaped(shape_arabic(&s, run_rtl).ok()?),
                Some(ShapedScript::Hebrew) => Piece::Shaped(shape_hebrew(&s, run_rtl).ok()?),
                Some(ShapedScript::Thai) => Piece::Shaped(shape_thai(&s).ok()?),
                None if run_rtl => Piece::Latin(s.chars().rev().map(mirrored).collect()),
                None => Piece::Latin(s),
            });
        }
    }
    Some(pieces)
}

/// The width of `line` at `size` points: Helvetica for its Latin pieces, the face's advances for
/// the shaped ones. Text that can't be laid out is measured as Helvetica.
pub(crate) fn width(line: &str, size: f64) -> f64 {
    match layout(line) {
        Some(pieces) => pieces
            .iter()
            .map(|p| match p {
                Piece::Latin(s) => helvetica_width(s, size),
                Piece::Shaped(clusters) => clusters.iter().map(|c| c.advance * size).sum(),
            })
            .sum(),
        None => helvetica_width(line, size),
    }
}

fn n(v: f64) -> String {
    crate::appearance::fmt(v)
}

/// Content operators that draw `line` from (`x`, `y`) at `size` points, inside a text object
/// whose font is `/{font}` (Helvetica, WinAnsi): Latin pieces are shown as text, shaped glyphs
/// are filled outlines painted between `ET` and `BT` in the current fill colour. Returns `None`
/// when the line can't be laid out or a glyph has no outline.
pub(crate) fn draw(font: &str, line: &str, x: f64, y: f64, size: f64) -> Option<Vec<u8>> {
    let pieces = layout(line)?;
    let mut out = Vec::new();
    let mut pen = x;
    for piece in &pieces {
        match piece {
            Piece::Latin(s) => {
                out.extend(format!("/{font} {} Tf 1 0 0 1 {} {} Tm ", n(size), n(pen), n(y)).bytes());
                out.extend(literal(&win_ansi(s)));
                out.extend_from_slice(b" Tj\n");
                pen += helvetica_width(s, size);
            }
            Piece::Shaped(clusters) => {
                let mut paths = Vec::new();
                for c in clusters {
                    for (id, [dx, dy]) in &c.glyphs {
                        let g = shaped_glyph(c.script, *id).ok()?;
                        let (ox, oy) = (pen + dx * size, y + dy * size);
                        for contour in &g.contours {
                            for (j, p) in contour.iter().enumerate() {
                                paths.extend(format!("{} {} {}\n", n(ox + p[0] * size), n(oy + p[1] * size), if j == 0 { "m" } else { "l" }).bytes());
                            }
                            paths.extend_from_slice(b"h\n");
                        }
                    }
                    pen += c.advance * size;
                }
                if !paths.is_empty() {
                    out.extend_from_slice(b"ET\n");
                    out.extend(paths);
                    out.extend_from_slice(b"f\nBT\n");
                }
            }
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arabic_is_laid_out_right_to_left_and_drawn_as_outlines() {
        if documental_fonts::document_arabic_font().is_none() {
            eprintln!("skipping: built without a craft-fonts Arabic face (set CRAFT_FONTS_DIR)");
            assert!(!wanted("مرحبا"), "nothing to shape with");
            return;
        }
        assert!(wanted("محمد الأحمد"));
        assert!(wanted("Name: محمد 2026"));
        assert!(!wanted("Plain Latin é"), "Helvetica draws it as before");
        assert!(!wanted("漢字"), "a script without a face keeps the old path");
        // An Arabic paragraph puts the Latin word on the left of the Arabic one.
        let pieces = layout("مرحبا World").unwrap_or_default();
        assert!(matches!(pieces.first(), Some(Piece::Latin(s)) if s.contains("World")));
        assert!(matches!(pieces.last(), Some(Piece::Shaped(_))));
        let ops = String::from_utf8(draw("Helv", "مرحبا World", 2.0, 5.0, 12.0).unwrap_or_default()).unwrap_or_default();
        assert!(ops.contains("(World) Tj") && ops.contains("ET\n") && ops.contains(" m\n") && ops.contains("f\nBT\n"), "{ops}");
        assert!(width("مرحبا", 12.0) > 0.0);
    }
}
