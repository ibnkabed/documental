//! The same face installed on this machine, found by PostScript name, to complete a document's
//! subset of it. Only a standalone TrueType/OpenType file whose OS/2 fsType allows editable
//! embedding is used (`embedding::validate`), and only when its glyphs are the subset's own
//! (`same_glyphs`). Collections (.ttc) are skipped. `DOCUMENTAL_INSTALLED_FONTS=0` turns it off.

use std::collections::HashMap;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use skrifa::{
    FontRef, GlyphId, MetadataProvider,
    instance::{LocationRef, Size},
};

use crate::embedding::face_key;

/// Documental's own font library, `fonts` in the folder
/// that holds `engines`, above this program (`app\bin\documental.exe`). Its faces are not
/// installed into Windows; Documental reads them from there. `None` when the folder is not there.
#[must_use]
pub fn app_font_dir() -> Option<PathBuf> {
    static DIR: std::sync::OnceLock<Option<PathBuf>> = std::sync::OnceLock::new();
    DIR.get_or_init(|| {
        let named = std::env::var_os("DOCUMENTAL_HOME").map(PathBuf::from);
        let exe = std::env::current_exe().ok()?;
        let home = named.or_else(|| exe.ancestors().skip(1).find(|d| d.join("engines").join("suite.py").is_file()).map(Path::to_path_buf))?;
        Some(home.join("fonts")).filter(|d| d.is_dir())
    })
    .clone()
}

/// The library's faces, one folder per family (`fonts\<family>\<face>.ttf`).
fn app_font_files() -> Vec<PathBuf> {
    let Some(root) = app_font_dir() else { return Vec::new() };
    let Ok(families) = std::fs::read_dir(root) else { return Vec::new() };
    families
        .flatten()
        .filter(|e| e.path().is_dir())
        .take(4096)
        .filter_map(|e| std::fs::read_dir(e.path()).ok())
        .flat_map(|faces| faces.flatten().take(64).map(|f| f.path()))
        .collect()
}

fn font_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if cfg!(target_os = "macos") {
        dirs.extend(["/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts"].map(PathBuf::from));
        dirs.extend(std::env::var_os("HOME").map(|h| PathBuf::from(h).join("Library/Fonts")));
    }
    if let Some(windir) = std::env::var_os("WINDIR") {
        dirs.push(PathBuf::from(windir).join("Fonts"));
    }
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        let user = PathBuf::from(local).join("Microsoft").join("Windows").join("Fonts");
        dirs.push(user);
    }
    dirs
}

/// The full (ID 4) and PostScript (ID 6) names in an sfnt's name table, read without loading
/// the whole file.
fn file_names(path: &Path) -> Option<Vec<String>> {
    let mut file = std::fs::File::open(path).ok()?;
    let mut head = [0u8; 12];
    file.read_exact(&mut head).ok()?;
    if !matches!(&head[..4], [0, 1, 0, 0] | b"OTTO" | b"true") {
        return None;
    }
    let tables = usize::from(u16::from_be_bytes([head[4], head[5]]));
    if tables > 128 {
        return None;
    }
    let mut dir = vec![0u8; tables * 16];
    file.read_exact(&mut dir).ok()?;
    let be32 = |b: &[u8]| u32::from_be_bytes([b[0], b[1], b[2], b[3]]);
    let (offset, length) = dir.as_chunks::<16>().0.iter().find(|r| &r[..4] == b"name").map(|r| (be32(&r[8..12]), be32(&r[12..16])))?;
    if length > 1 << 20 {
        return None;
    }
    file.seek(SeekFrom::Start(u64::from(offset))).ok()?;
    let mut name = vec![0u8; length as usize];
    file.read_exact(&mut name).ok()?;
    let be16 = |at: usize| name.get(at..at + 2).map(|b| u16::from_be_bytes([b[0], b[1]]));
    let count = usize::from(be16(2)?);
    let strings = usize::from(be16(4)?);
    let mut out = Vec::new();
    for i in 0..count.min(512) {
        let at = 6 + i * 12;
        let (platform, encoding, id, len, off) = (be16(at)?, be16(at + 2)?, be16(at + 6)?, be16(at + 8)?, be16(at + 10)?);
        if !matches!(id, 4 | 6) {
            continue;
        }
        let start = strings + usize::from(off);
        let Some(raw) = name.get(start..start + usize::from(len)) else { continue };
        let text = match (platform, encoding) {
            (3, 0 | 1) | (0, _) => String::from_utf16_lossy(&raw.as_chunks::<2>().0.iter().map(|c| u16::from_be_bytes(*c)).collect::<Vec<_>>()),
            (1, 0) => raw.iter().map(|b| char::from(*b)).collect(),
            _ => continue,
        };
        out.push(text);
    }
    Some(out)
}

fn index() -> &'static HashMap<String, PathBuf> {
    static INDEX: OnceLock<HashMap<String, PathBuf>> = OnceLock::new();
    INDEX.get_or_init(|| {
        let mut map = HashMap::new();
        if std::env::var_os("DOCUMENTAL_INSTALLED_FONTS").is_some_and(|v| v == "0") {
            return map;
        }
        let installed = font_dirs().into_iter().filter_map(|dir| std::fs::read_dir(dir).ok()).flat_map(|e| e.flatten().take(8192).map(|e| e.path()));
        for path in installed.chain(app_font_files()) {
            let ext = path.extension().and_then(|e| e.to_str()).map(str::to_ascii_lowercase);
            if !matches!(ext.as_deref(), Some("ttf" | "otf")) {
                continue;
            }
            for name in file_names(&path).unwrap_or_default() {
                let key = face_key(&name);
                if !key.is_empty() {
                    map.entry(key).or_insert_with(|| path.clone());
                }
            }
        }
        map
    })
}

/// The key a PDF base font is looked up by: no subset tag, no CMap suffix.
fn lookup_key(base_font: &str) -> String {
    let name = base_font.rsplit('+').next().unwrap_or(base_font);
    let name = name.strip_suffix("-Identity-H").or_else(|| name.strip_suffix("-Identity-V")).unwrap_or(name);
    face_key(name)
}

/// The face Documental renamed a document font after (`PFSegoeUIa91ef479`: `PF`, the installed
/// face's name, an 8-digit hash). Its rescued program has no shaping tables, so the face itself
/// is looked up first.
fn rescued_face(base_font: &str) -> Option<String> {
    let name = base_font.rsplit('+').next().unwrap_or(base_font);
    let rest = name.strip_prefix("PF")?;
    let (face, hash) = rest.split_at_checked(rest.len().checked_sub(8)?)?;
    (!face.is_empty() && hash.bytes().all(|b| b.is_ascii_hexdigit())).then(|| face_key(face))
}

/// The key two fonts are the same face by: `embedding::face_key`, with a Documental rescued name
/// read as the face it was named after.
pub fn same_face_key(base_font: &str) -> String {
    rescued_face(base_font).unwrap_or_else(|| lookup_key(base_font))
}

/// Whether `candidate` is the whole face Documental loaded for the rescued font `rescued`
/// (`Amiri-Regular` or `Amiri-Bold` for `PFAmiri808729d3`), in the weight the rescued program
/// is drawn in (`bold`). The rescued program has no shaping tables, so Arabic typed into it is
/// shaped in this face (typed Arabic came out unjoined).
#[must_use]
pub fn is_whole_face_of_rescued(rescued: &str, candidate: &str, bold: bool) -> bool {
    rescued_face(rescued).is_some_and(|face| lookup_key(candidate) == format!("{face}{}", if bold { "bold" } else { "regular" }))
}

/// The whole face of the rescued font `rescued`, in the weight it is drawn in (`bold`), read from
/// Documental's font library or the installed fonts. A saved file keeps only the letters on its pages
/// (`pdf_shrink.py`), so the whole face [`is_whole_face_of_rescued`] looks for is no longer in it. `None` for any other font.
#[must_use]
pub fn whole_face_of_rescued(rescued: &str, bold: bool) -> Option<Vec<u8>> {
    let name = rescued_face(rescued)?;
    let regular = ["regular", ""];
    let weights: &[&str] = if bold { &["bold"] } else { &regular };
    weights.iter().find_map(|weight| {
        let bytes = std::fs::read(index().get(&format!("{name}{weight}"))?).ok()?;
        crate::embedding::validate(&bytes).is_ok().then_some(bytes)
    })
}

/// Whether a font program is drawn bold (OS/2 weight 600 or more).
#[must_use]
pub fn program_is_bold(bytes: &[u8]) -> bool {
    FontRef::new(bytes).is_ok_and(|f| f.attributes().weight.value() >= 600.0)
}

/// The installed program of `base_font`'s face, when one may be embedded for editing.
pub fn face(base_font: &str) -> Option<Vec<u8>> {
    rescued_face(base_font).into_iter().chain([lookup_key(base_font)]).find_map(|key| {
        let bytes = std::fs::read(index().get(&key)?).ok()?;
        crate::embedding::validate(&bytes).is_ok().then_some(bytes)
    })
}

/// Whether every glyph the renumbered `subset` kept is in `full`, at any glyph id: the same advance
/// and outline bounds, within one font unit (LibreOffice numbers a
/// subset's glyphs from one, so Georgia was never completed from the installed face).
pub fn same_outlines(subset: &[u8], full: &[u8]) -> bool {
    let (Ok(s), Ok(f)) = (FontRef::new(subset), FontRef::new(full)) else { return false };
    let loc = LocationRef::default();
    let (ms, mf) = (s.metrics(Size::unscaled(), loc), f.metrics(Size::unscaled(), loc));
    if ms.units_per_em != mf.units_per_em {
        return false;
    }
    let boxes = |font: &FontRef<'_>, count: u16| -> Vec<[i64; 5]> {
        let g = font.glyph_metrics(Size::unscaled(), loc);
        (1..u32::from(count))
            .filter_map(|id| {
                let id = GlyphId::new(id);
                let b = g.bounds(id).filter(|b| b.x_max > b.x_min || b.y_max > b.y_min)?;
                let advance = g.advance_width(id).filter(|a| *a != 0.0)?;
                Some([advance, b.x_min, b.y_min, b.x_max, b.y_max].map(|v| v.round() as i64))
            })
            .collect()
    };
    let mut held = boxes(&f, mf.glyph_count);
    held.sort_unstable();
    let kept = boxes(&s, ms.glyph_count);
    !kept.is_empty()
        && kept.iter().take(400).all(|k| {
            let from = held.partition_point(|h| h[0] < k[0] - 1);
            held.iter().skip(from).take_while(|h| h[0] <= k[0] + 1).any(|h| h.iter().zip(k).all(|(a, b)| (a - b).abs() <= 1))
        })
}

/// Whether `full` holds `subset`'s glyphs at the same glyph ids: every glyph the subset kept has
/// the same advance and outline bounds there (within one font unit), in the same units per em.
/// Word and Chrome subsets keep the source glyph ids; a renumbered subset fails and is left alone.
pub fn same_glyphs(subset: &[u8], full: &[u8]) -> bool {
    let (Ok(s), Ok(f)) = (FontRef::new(subset), FontRef::new(full)) else { return false };
    let loc = LocationRef::default();
    let (ms, mf) = (s.metrics(Size::unscaled(), loc), f.metrics(Size::unscaled(), loc));
    if ms.units_per_em != mf.units_per_em {
        return false;
    }
    let (gs, gf) = (s.glyph_metrics(Size::unscaled(), loc), f.glyph_metrics(Size::unscaled(), loc));
    let close = |a: f32, b: f32| (a - b).abs() <= 1.0;
    let mut checked = 0;
    for g in 1..u32::from(ms.glyph_count) {
        let id = GlyphId::new(g);
        // A glyph the subsetter dropped has no outline (an empty box) and a zero or repeated
        // advance, so only kept glyphs, those with ink and an advance, are compared.
        let Some(bounds) = gs.bounds(id).filter(|b| b.x_max > b.x_min || b.y_max > b.y_min) else { continue };
        let advance = gs.advance_width(id).unwrap_or(0.0);
        if advance == 0.0 {
            continue;
        }
        if g >= u32::from(mf.glyph_count) {
            return false;
        }
        if !close(advance, gf.advance_width(id).unwrap_or(0.0)) {
            return false;
        }
        if !gf.bounds(id).is_some_and(|b| {
            close(bounds.x_min, b.x_min) && close(bounds.y_min, b.y_min) && close(bounds.x_max, b.x_max) && close(bounds.y_max, b.y_max)
        }) {
            return false;
        }
        checked += 1;
        if checked >= 400 {
            break;
        }
    }
    checked > 0
}

#[cfg(test)]
mod tests {
    use super::{lookup_key, same_glyphs, same_outlines};

    #[test]
    fn same_glyphs_needs_the_same_outlines_at_the_same_ids() {
        let regular = include_bytes!("../../../assets/fonts/Inter-Regular.ttf");
        let medium = include_bytes!("../../../assets/fonts/Inter-Medium.ttf");
        assert!(same_glyphs(regular, regular));
        assert!(!same_glyphs(regular, medium));
        assert!(!same_glyphs(b"not a font", regular));
        assert!(same_outlines(regular, regular));
        assert!(!same_outlines(regular, medium));
        assert!(!same_outlines(b"not a font", regular));
    }

    #[test]
    fn lookup_ignores_subset_tag_and_cmap_suffix() {
        assert_eq!(lookup_key("ABCDEF+Calibri-Bold"), "calibribold");
        assert_eq!(lookup_key("SakkalMajalla-Identity-H"), "sakkalmajalla");
        assert_eq!(lookup_key("Calibri,Bold"), "calibribold");
    }

    #[test]
    fn a_rescued_name_takes_its_whole_face_in_the_same_weight() {
        assert!(super::is_whole_face_of_rescued("PFAmiri808729d3", "Amiri-Regular", false));
        assert!(super::is_whole_face_of_rescued("PFAmiric4f1b390", "ABCDEF+Amiri-Bold", true));
        assert!(!super::is_whole_face_of_rescued("PFAmiric4f1b390", "Amiri-Regular", true));
        assert!(!super::is_whole_face_of_rescued("Amiri", "Amiri-Regular", false));
    }

    #[test]
    fn a_rescued_name_points_at_its_face() {
        assert_eq!(super::rescued_face("PFSegoeUIa91ef479").as_deref(), Some("segoeui"));
        assert_eq!(super::rescued_face("ABCDEF+PFCambria5e817645").as_deref(), Some("cambria"));
        assert_eq!(super::rescued_face("PFSegoeUI"), None);
        assert_eq!(super::rescued_face("Calibri"), None);
    }
}
