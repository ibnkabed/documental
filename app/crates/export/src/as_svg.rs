//! SVG drawing, as LibreOffice Draw saves one: the page's lines and
//! shapes as SVG paths, its pictures embedded, and its text as SVG text (editable in a vector
//! editor, in a generic face of the same kind). Pages are stacked from top to bottom. Vector
//! artwork inside grouped Form XObjects is not drawn yet; their text and pictures are.

use crate::{Page, esc};

/// A line or shape of a page, in its user space (see [`svg`] for the placement).
#[derive(Clone, Debug, PartialEq)]
pub struct VectorPath {
    /// SVG path data: M, L, C, Z.
    pub d: String,
    pub stroke: Option<[f64; 3]>,
    pub fill: Option<[f64; 3]>,
    pub width: f64,
    pub even_odd: bool,
}

/// The vectors of one page and the transform from its user space to the displayed page with
/// y up (the space of [`crate::Block`] rectangles): `[a b c d e f]`.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct PageVectors {
    pub to_display: [f64; 6],
    pub paths: Vec<VectorPath>,
}

const GAP: f64 = 20.0;

fn n(v: f64) -> String {
    // `+ 0.0` turns -0 into 0, which would otherwise print as "-0".
    let v = if v.is_finite() { v + 0.0 } else { 0.0 };
    format!("{v:.3}").trim_end_matches('0').trim_end_matches('.').to_string()
}

fn rgb(c: [f64; 3]) -> String {
    let b = |v: f64| (v.clamp(0.0, 1.0) * 255.0).round() as u8;
    format!("#{:02x}{:02x}{:02x}", b(c[0]), b(c[1]), b(c[2]))
}

fn rtl(s: &str) -> bool {
    let (mut r, mut l) = (0, 0);
    for c in s.chars() {
        if matches!(c as u32, 0x0590..=0x08FF | 0xFB1D..=0xFDFF | 0xFE70..=0xFEFF) {
            r += 1;
        } else if c.is_alphabetic() {
            l += 1;
        }
    }
    r > l
}

/// Words wrapped into `rows` lines of about the same length (the rows the block's box held).
fn wrap(text: &str, rows: usize) -> Vec<String> {
    let total = text.chars().count();
    let per_line = total.div_ceil(rows.max(1)).max(1);
    // A line ends once it has its share, so there are never more lines than rows.
    let mut lines = Vec::new();
    let mut line = String::new();
    for word in text.split_whitespace() {
        if !line.is_empty() {
            line.push(' ');
        }
        line.push_str(word);
        if line.chars().count() >= per_line {
            lines.push(std::mem::take(&mut line));
        }
    }
    if !line.is_empty() {
        lines.push(line);
    }
    lines
}

/// The pages as one SVG document. `vectors` holds each page's lines and shapes (missing pages
/// draw none).
pub fn svg(pages: &[Page], vectors: &[PageVectors]) -> String {
    let width = pages.iter().map(|p| p.width).fold(1.0, f64::max);
    let height: f64 = pages.iter().map(|p| p.height).sum::<f64>() + GAP * pages.len().saturating_sub(1) as f64;
    let mut s = format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" width=\"{w}pt\" height=\"{h}pt\" viewBox=\"0 0 {w} {h}\">\n",
        w = n(width),
        h = n(height.max(1.0))
    );
    let mut top = 0.0;
    for (i, page) in pages.iter().enumerate() {
        let h = page.height;
        s += &format!("<g id=\"page{}\" transform=\"translate(0 {})\">\n", i + 1, n(top));
        s += &format!("<rect width=\"{}\" height=\"{}\" fill=\"{}\"/>\n", n(page.width), n(h), rgb(page.background.unwrap_or([1.0; 3])));
        // Lines and shapes: user space → displayed (y up) → SVG (y down).
        if let Some(v) = vectors.get(i).filter(|v| !v.paths.is_empty()) {
            let [a, b, c, d, e, f] = v.to_display;
            s += &format!("<g transform=\"matrix({} {} {} {} {} {})\">\n", n(a), n(-b), n(c), n(-d), n(e), n(h - f));
            for p in &v.paths {
                if p.d.is_empty() {
                    continue;
                }
                let fill = p.fill.map_or("none".to_string(), rgb);
                let stroke = p.stroke.map_or(String::new(), |c| format!(" stroke=\"{}\" stroke-width=\"{}\"", rgb(c), n(p.width.max(0.1))));
                let rule = if p.even_odd { " fill-rule=\"evenodd\"" } else { "" };
                s += &format!("<path d=\"{}\" fill=\"{fill}\"{rule}{stroke}/>\n", esc(&p.d));
            }
            s += "</g>\n";
        }
        for im in &page.images {
            let r = im.rect;
            let mime = if im.ext == "jpg" { "jpeg" } else { "png" };
            let (x, y, w, hh) = (r[0], h - r[3], r[2] - r[0], r[3] - r[1]);
            s += &format!(
                "<image x=\"{}\" y=\"{}\" width=\"{}\" height=\"{}\" preserveAspectRatio=\"none\" xlink:href=\"data:image/{mime};base64,{}\"/>\n",
                n(x),
                n(y),
                n(w),
                n(hh),
                crate::as_html::base64(&im.bytes)
            );
        }
        for b in &page.blocks {
            if b.text.trim().is_empty() {
                continue;
            }
            let size = if b.size.is_finite() && b.size > 0.5 { b.size } else { 10.0 };
            let r = b.rect;
            let right = rtl(&b.text);
            // The rows the box holds; one row keeps its exact width (textLength), as in the PDF.
            let rows = (((r[3] - r[1]) / (size * 1.15)).round() as usize).max(1);
            let lines = if rows == 1 { vec![b.text.trim().to_string()] } else { wrap(&b.text, rows) };
            let fit = if rows == 1 && r[2] > r[0] {
                format!(" textLength=\"{}\" lengthAdjust=\"spacingAndGlyphs\"", n(r[2] - r[0]))
            } else {
                String::new()
            };
            let x = if right { r[2] } else { r[0] };
            let weight = if b.bold { " font-weight=\"bold\"" } else { "" };
            let style = if b.italic { " font-style=\"italic\"" } else { "" };
            let anchor = if right { " direction=\"rtl\" text-anchor=\"end\"" } else { "" };
            let first = h - r[3] + size * 0.85;
            let turn =
                if b.rotation.abs() > 0.01 { format!(" transform=\"rotate({} {} {})\"", n(-b.rotation), n(x), n(first)) } else { String::new() };
            s += &format!("<text font-family=\"sans-serif\" font-size=\"{}\" fill=\"{}\"{weight}{style}{anchor}{turn}>", n(size), rgb(b.color));
            for (k, line) in lines.iter().enumerate() {
                s += &format!("<tspan x=\"{}\" y=\"{}\"{fit}>{}</tspan>", n(x), n(first + k as f64 * size * 1.2), esc(line));
            }
            s += "</text>\n";
        }
        s += "</g>\n";
        top += h + GAP;
    }
    s += "</svg>\n";
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Block;

    #[test]
    fn a_page_is_drawn_with_its_shapes_text_and_arabic_from_the_right() {
        let page = Page {
            width: 600.0,
            height: 800.0,
            blocks: vec![
                Block {
                    text: "Hello <world>".into(),
                    rect: [100.0, 700.0, 300.0, 712.0],
                    size: 12.0,
                    bold: true,
                    italic: false,
                    color: [0.0; 3],
                    rotation: 0.0,
                    space_around: [false; 2],
                },
                Block {
                    text: "مرحبا".into(),
                    rect: [300.0, 600.0, 500.0, 612.0],
                    size: 12.0,
                    bold: false,
                    italic: false,
                    color: [1.0, 0.0, 0.0],
                    rotation: 0.0,
                    space_around: [false; 2],
                },
            ],
            images: Vec::new(),
            background: None,
        };
        let vectors = PageVectors {
            to_display: [1.0, 0.0, 0.0, 1.0, 0.0, 0.0],
            paths: vec![VectorPath { d: "M10 10 L100 10".into(), stroke: Some([0.0, 0.0, 1.0]), fill: None, width: 2.0, even_odd: false }],
        };
        let s = svg(&[page], &[vectors]);
        assert!(s.starts_with("<?xml"));
        assert!(s.contains("<path d=\"M10 10 L100 10\" fill=\"none\" stroke=\"#0000ff\" stroke-width=\"2\""), "{s}");
        // y up in the PDF, y down in SVG: the flip is in the group's matrix.
        assert!(s.contains("matrix(1 0 0 -1 0 800)"), "{s}");
        assert!(s.contains("Hello &lt;world&gt;") && s.contains("font-weight=\"bold\""));
        assert!(s.contains("direction=\"rtl\" text-anchor=\"end\"") && s.contains("fill=\"#ff0000\""));
        assert!(s.contains("x=\"500\""), "Arabic is anchored at the right edge: {s}");
    }

    #[test]
    fn long_text_wraps_to_its_box() {
        assert_eq!(wrap("one two three four", 3), vec!["one two".to_string(), "three four".into()]);
        assert_eq!(wrap("alpha beta", 1), vec!["alpha beta".to_string()]);
    }
}
