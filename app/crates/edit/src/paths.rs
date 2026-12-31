//! Vector paths in Edit a PDF (`edit.vector-edit`): lines, rules, frames and shapes drawn in the
//! page's own content stream can be selected, moved, scaled, recoloured, given another line width
//! and deleted, as LibreOffice Draw does with an imported PDF.
//!
//! A path is the construction operators (`m l c v y h re`) and the painting operator after them.
//! Clipping paths (`W`, `n`) and paths inside text objects or Form XObjects are not listed; a
//! page-sized fill is the page's background and is left alone. An edit wraps the path in its own
//! `q … Q` with a `cm` and the new colour or width, keeping its original bytes; a path already
//! alone in such a wrapper has that wrapper rewritten, so repeated edits do not nest. Deleting
//! removes the path (and its wrapper). A refusal leaves the document untouched.

use std::collections::BTreeMap;

use documental_content::{Matrix, Op, num};
use documental_cos::{Document, Object};

use crate::{EditError, Rgb};

/// Paths listed per page at most; a page with more lists none (other objects stay selectable).
pub const MAX_PAGE_PATHS: usize = 5_000;
/// A path covering this share of the page or more is its background.
const BACKGROUND_SHARE: f64 = 0.8;
const MAX_VALUE: f64 = 1e9;

/// A selectable path, in the page's user space.
#[derive(Clone, Debug, PartialEq)]
pub struct PagePath {
    pub rect: [f64; 4],
    /// The stroke colour when the path is stroked and its colour is known as RGB.
    pub stroke: Option<Rgb>,
    /// The fill colour when the path is filled and its colour is known as RGB.
    pub fill: Option<Rgb>,
    pub stroked: bool,
    pub filled: bool,
    /// The stroke width in user space (approximate under a skewed transform).
    pub line_width: f64,
    /// Operator indexes in the page's joined content: first construction, painting.
    first: usize,
    paint: usize,
    /// `q` and `Q` of a wrapper holding this path alone, and its `cm`/colour/width operators.
    wrapper: Option<(usize, usize)>,
    /// The transform in force at the wrapper's `q` (or at the path when there is none).
    outer: Matrix,
    /// The wrapper's own transform (identity without one).
    inner: Matrix,
    /// The transform in force at the painting operator.
    ctm: Matrix,
    /// The operators that set the graphics state the path is painted with (width, caps, dash,
    /// colour spaces and colours, ExtGState), in order: replayed when the path changes place.
    state_ops: Vec<usize>,
    /// The path is painted inside a clipping area: it cannot change place in the drawing order.
    clipped: bool,
}

/// What to do to the selected paths.
#[derive(Clone, Debug, PartialEq)]
pub enum PathChange {
    Delete,
    /// An affine transform `[a b c d e f]` in user space (a move, a scale about a point...).
    Transform([f64; 6]),
    Style(PathStyle),
    /// Draw the paths last (over everything) or first (under everything), keeping their order.
    Front,
    Back,
}

/// A new look; `None` keeps what the path has.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct PathStyle {
    pub stroke: Option<Rgb>,
    pub fill: Option<Rgb>,
    /// Stroke width in user-space points.
    pub width: Option<f64>,
}

const CONSTRUCT: [&[u8]; 7] = [b"m", b"l", b"c", b"v", b"y", b"h", b"re"];
const PAINT: [&[u8]; 9] = [b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"];
/// Operators a wrapper of ours (or the file's own) may hold before the path.
const WRAPPER: [&[u8]; 8] = [b"cm", b"w", b"RG", b"rg", b"G", b"g", b"K", b"k"];

#[derive(Clone)]
struct State {
    ctm: Matrix,
    width: f64,
    stroke: Option<Rgb>,
    fill: Option<Rgb>,
    /// A clipping path is in force.
    clip: bool,
    /// The last operator of each kind that sets the painting state (see `slot`), and `gs`s.
    slots: [Option<usize>; 11],
    gs: Vec<usize>,
}

impl State {
    fn new() -> Self {
        State { ctm: Matrix::IDENTITY, width: 1.0, stroke: Some([0.0; 3]), fill: Some([0.0; 3]), clip: false, slots: [None; 11], gs: Vec::new() }
    }

    /// The state-setting operators in force, in an order that recreates the state.
    fn ops(&self) -> Vec<usize> {
        self.slots.iter().flatten().copied().chain(self.gs.iter().copied()).collect()
    }
}

/// Where an operator's value is kept: width, cap, join, miter, dash, intent, flatness, stroke
/// colour space, stroke colour, fill colour space, fill colour. A device colour (`RG`...) also
/// sets its colour space, so it clears the space slot.
fn slot(name: &[u8]) -> Option<(usize, Option<usize>)> {
    Some(match name {
        b"w" => (0, None),
        b"J" => (1, None),
        b"j" => (2, None),
        b"M" => (3, None),
        b"d" => (4, None),
        b"ri" => (5, None),
        b"i" => (6, None),
        b"CS" => (7, Some(8)),
        b"SC" | b"SCN" => (8, None),
        b"RG" | b"G" | b"K" => (8, Some(7)),
        b"cs" => (9, Some(10)),
        b"sc" | b"scn" => (10, None),
        b"rg" | b"g" | b"k" => (10, Some(9)),
        _ => return None,
    })
}

fn colour(op: &Op) -> Option<Rgb> {
    let n: Vec<f64> = op.operands.iter().map(Object::as_f64).collect::<Option<_>>()?;
    let c = |v: f64| v.clamp(0.0, 1.0);
    match n.as_slice() {
        [g] => Some([c(*g); 3]),
        [r, g, b] => Some([c(*r), c(*g), c(*b)]),
        [cy, m, y, k] => Some([(1.0 - c(*cy)) * (1.0 - c(*k)), (1.0 - c(*m)) * (1.0 - c(*k)), (1.0 - c(*y)) * (1.0 - c(*k))]),
        _ => None,
    }
}

fn finite(m: &Matrix) -> bool {
    m.0.iter().all(|v| v.is_finite() && v.abs() <= 1e12)
}

/// The operators of the page's content, joined, with the streams they came from.
/// The page's content streams, joined, and their operators.
type PageOps = (Vec<(Object, Vec<u8>)>, documental_content::Pieces, Vec<Op>);

fn page_ops(doc: &Document, page: usize) -> Result<PageOps, EditError> {
    let streams = crate::objects::checked_streams(doc, page)?;
    let pieces = documental_content::Pieces::join(&streams.iter().map(|(_, b)| b.as_slice()).collect::<Vec<_>>());
    let ops = pieces.parse().ops;
    Ok((streams, pieces, ops))
}

/// The selectable paths of `page`, in drawing order. The index into this list is the path's
/// reference in [`change_paths`] and in `ObjectKind::Path`.
pub fn page_paths(doc: &Document, page: usize) -> Result<Vec<PagePath>, EditError> {
    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let crop = p.crop(doc);
    let page_area = ((crop[2] - crop[0]) * (crop[3] - crop[1])).max(1.0);
    let (_, pieces, ops) = page_ops(doc, page)?;
    let mut out = Vec::new();
    let mut state = State::new();
    let mut stack: Vec<State> = Vec::new();
    let mut in_text = false;
    let mut start: Option<usize> = None;
    let mut points: Vec<(f64, f64)> = Vec::new();
    let mut clipped = false;
    for (i, op) in ops.iter().enumerate() {
        let name = op.op.as_slice();
        if CONSTRUCT.contains(&name) {
            if start.is_none() {
                start = Some(i);
                points.clear();
                clipped = false;
            }
            let n: Vec<f64> = op.operands.iter().filter_map(Object::as_f64).collect();
            if name == b"re" {
                if let [x, y, w, h] = n.as_slice() {
                    points.extend([(*x, *y), (x + w, y + h)]);
                }
            } else {
                points.extend(n.as_chunks::<2>().0.iter().map(|[x, y]| (*x, *y)));
            }
            continue;
        }
        if name == b"W" || name == b"W*" {
            clipped = true;
            continue;
        }
        if let Some(first) = start.take() {
            let painted = PAINT.contains(&name);
            // A clipping path (`W n`, or `W` with a painting operator) stays in force until `Q`.
            // One that holds the whole page (PowerPoint clips each slide to itself) clips nothing.
            if clipped {
                let user: Vec<(f64, f64)> = points.iter().map(|(x, y)| state.ctm.apply(*x, *y)).collect();
                let (x0, x1) = user.iter().fold((f64::MAX, f64::MIN), |(a, b), p| (a.min(p.0), b.max(p.0)));
                let (y0, y1) = user.iter().fold((f64::MAX, f64::MIN), |(a, b), p| (a.min(p.1), b.max(p.1)));
                let whole = points.len() <= 5 && x0 <= crop[0] + 1.0 && y0 <= crop[1] + 1.0 && x1 >= crop[2] - 1.0 && y1 >= crop[3] - 1.0;
                if !whole {
                    state.clip = true;
                }
            }
            if painted
                && !clipped
                && !in_text
                && !points.is_empty()
                && let Some(path) = path_at(&ops, &pieces, first, i, &state, &stack, &points)
            {
                let r = path.rect;
                if (r[2] - r[0]) * (r[3] - r[1]) < BACKGROUND_SHARE * page_area {
                    out.push(path);
                }
            }
            if out.len() > MAX_PAGE_PATHS {
                return Ok(Vec::new());
            }
            if painted || name == b"n" {
                continue;
            }
        }
        match name {
            b"q" => {
                if stack.len() >= 1024 {
                    return Err(EditError::Invalid("the page graphics state is nested too deeply".into()));
                }
                stack.push(state.clone());
            }
            b"Q" => {
                if let Some(saved) = stack.pop() {
                    state = saved;
                }
            }
            b"cm" => {
                if let Some(m) = op.nums::<6>() {
                    state.ctm = Matrix(m).then(&state.ctm);
                }
            }
            b"w" => state.width = op.num(0).filter(|w| w.is_finite() && *w >= 0.0).unwrap_or(state.width),
            b"RG" | b"G" | b"K" => state.stroke = colour(op),
            b"rg" | b"g" | b"k" => state.fill = colour(op),
            b"SC" | b"SCN" => state.stroke = colour(op),
            b"sc" | b"scn" => state.fill = colour(op),
            b"CS" => state.stroke = Some([0.0; 3]),
            b"cs" => state.fill = Some([0.0; 3]),
            b"BT" => in_text = true,
            b"ET" => in_text = false,
            _ => {}
        }
        if name == b"gs" {
            state.gs.push(i);
        } else if let Some((at, clears)) = slot(name) {
            if let Some(v) = state.slots.get_mut(at) {
                *v = Some(i);
            }
            if let Some(v) = clears.and_then(|c| state.slots.get_mut(c)) {
                *v = None;
            }
        }
    }
    Ok(out)
}

fn path_at(
    ops: &[Op],
    pieces: &documental_content::Pieces,
    first: usize,
    paint: usize,
    state: &State,
    stack: &[State],
    points: &[(f64, f64)],
) -> Option<PagePath> {
    let (a, b) = (ops.get(first)?, ops.get(paint)?);
    if pieces.pieces_of(a).0 != pieces.pieces_of(b).1 {
        return None;
    }
    let name = b.op.as_slice();
    let stroked = matches!(name, b"S" | b"s" | b"B" | b"B*" | b"b" | b"b*");
    let filled = !matches!(name, b"S" | b"s");
    // A wrapper holding this path alone: `q`, then only cm/colour/width, the path, `Q`.
    let mut k = first;
    while k > 0 && ops.get(k - 1).is_some_and(|o| WRAPPER.contains(&o.op.as_slice())) {
        k -= 1;
    }
    let wrapper = (k > 0 && ops.get(k - 1).is_some_and(|o| o.is("q")) && ops.get(paint + 1).is_some_and(|o| o.is("Q")))
        .then(|| (k - 1, paint + 1))
        .filter(|(q, end)| {
            let (Some(q), Some(end)) = (ops.get(*q), ops.get(*end)) else { return false };
            pieces.pieces_of(q).0 == pieces.pieces_of(a).0 && pieces.pieces_of(end).1 == pieces.pieces_of(b).1
        });
    let (outer, inner) = match wrapper {
        Some((q, _)) => {
            let outer = stack.last().map_or(Matrix::IDENTITY, |s| s.ctm);
            let mut inner = Matrix::IDENTITY;
            for o in ops.get(q + 1..first)? {
                if o.is("cm") {
                    inner = Matrix(o.nums::<6>()?).then(&inner);
                }
            }
            (outer, inner)
        }
        None => (state.ctm, Matrix::IDENTITY),
    };
    let ctm = state.ctm;
    if !finite(&ctm) || !points.iter().all(|(x, y)| x.is_finite() && y.is_finite()) {
        return None;
    }
    let mut r = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
    for (x, y) in points {
        let (x, y) = ctm.apply(*x, *y);
        r = [r[0].min(x), r[1].min(y), r[2].max(x), r[3].max(y)];
    }
    let [ma, mb, mc, md, _, _] = ctm.0;
    let scale = (ma * md - mb * mc).abs().sqrt();
    let line_width = state.width * scale;
    let half = if stroked { (line_width / 2.0).max(0.5) } else { 0.5 };
    let rect = [r[0] - half, r[1] - half, r[2] + half, r[3] + half];
    if !rect.iter().all(|v| v.is_finite() && v.abs() <= MAX_VALUE) {
        return None;
    }
    Some(PagePath {
        rect,
        stroke: if stroked { state.stroke } else { None },
        fill: if filled { state.fill } else { None },
        stroked,
        filled,
        line_width,
        first,
        paint,
        wrapper,
        outer,
        inner,
        ctm,
        state_ops: state.ops(),
        clipped: state.clip,
    })
}

fn rgb_ops(c: Rgb, stroke: bool) -> Op {
    Op::new(if stroke { "RG" } else { "rg" }, c.iter().map(|v| num(v.clamp(0.0, 1.0))).collect())
}

/// Change the selected paths (indexes into [`page_paths`]) as one operation.
pub fn change_paths(doc: &mut Document, page: usize, indexes: &[usize], change: &PathChange) -> Result<(), EditError> {
    if indexes.is_empty() || indexes.len() > crate::objects::MAX_MOVE_OBJECTS {
        return Err(EditError::Invalid("select between 1 and 1000 paths".into()));
    }
    if matches!(change, PathChange::Front | PathChange::Back) {
        return arrange(doc, page, indexes, matches!(change, PathChange::Front));
    }
    let paths = page_paths(doc, page)?;
    let (streams, pieces, ops) = page_ops(doc, page)?;
    let data = pieces.data();
    let mut edits = BTreeMap::new();
    for index in indexes {
        let path = paths.get(*index).ok_or_else(|| EditError::Invalid("a selected path no longer exists; select it again".into()))?;
        let (from, to) = path.wrapper.unwrap_or((path.first, path.paint));
        let span = ops.get(from).map(|o| o.span.start).zip(ops.get(to).map(|o| o.span.end));
        let Some((start, end)) = span else { return Err(EditError::Invalid("a selected path no longer exists".into())) };
        if edits.contains_key(&start) {
            return Err(EditError::Invalid("a path was selected more than once".into()));
        }
        let bytes = match change {
            PathChange::Delete | PathChange::Front | PathChange::Back => Vec::new(),
            other => rewrap(path, &ops, data, other)?,
        };
        edits.insert(start, (start..end, bytes));
    }
    let new = pieces.splice(edits.into_values());
    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let mut work = doc.clone();
    let contents = crate::text::rewritten_contents(&mut work, &streams, new);
    work.update_dict(p.obj, |d| d.set(b"Contents".to_vec(), contents))?;
    // The result must still be readable as objects; refuse rather than leave a page that is not.
    crate::objects::editable_objects(&work, page)?;
    *doc = work;
    Ok(())
}

/// `q`, the new transform and look, the path's own bytes, `Q`.
fn rewrap(path: &PagePath, ops: &[Op], data: &[u8], change: &PathChange) -> Result<Vec<u8>, EditError> {
    let mut inner = path.inner;
    let mut style = PathStyle::default();
    match change {
        PathChange::Transform(t) => {
            let t = Matrix(*t);
            let back = path.outer.invert().ok_or_else(|| EditError::Invalid("a selected path has no area".into()))?;
            // In the wrapper's space: inner · outer · T · outer⁻¹.
            inner = inner.then(&path.outer).then(&t).then(&back);
            if !finite(&inner) || !t.0.iter().all(|v| v.is_finite()) || t.invert().is_none() {
                return Err(EditError::Invalid("the path change is too large".into()));
            }
            let r = t.bbox(path.rect);
            if !r.iter().all(|v| v.abs() <= MAX_VALUE) {
                return Err(EditError::Invalid("the path change is too large".into()));
            }
        }
        PathChange::Style(s) => {
            if s.stroke.into_iter().chain(s.fill).flatten().any(|v| !v.is_finite())
                || s.width.is_some_and(|w| !w.is_finite() || !(0.0..=1000.0).contains(&w))
            {
                return Err(EditError::Invalid("the path style is not valid".into()));
            }
            style = *s;
        }
        PathChange::Delete | PathChange::Front | PathChange::Back => {}
    }
    let mut kept: Vec<Op> = Vec::new();
    if let Some((q, _)) = path.wrapper {
        for o in ops.get(q + 1..path.first).unwrap_or_default() {
            let name = o.op.as_slice();
            let replaced = name == b"cm"
                || (style.width.is_some() && name == b"w")
                || (style.stroke.is_some() && matches!(name, b"RG" | b"G" | b"K"))
                || (style.fill.is_some() && matches!(name, b"rg" | b"g" | b"k"));
            if !replaced {
                kept.push(o.clone());
            }
        }
    }
    let mut head = vec![Op::new("q", Vec::new())];
    if inner != Matrix::IDENTITY {
        head.push(Op::new("cm", inner.0.iter().map(|v| num(*v)).collect()));
    }
    head.extend(kept);
    if let Some(c) = style.stroke {
        head.push(rgb_ops(c, true));
    }
    if let Some(c) = style.fill {
        head.push(rgb_ops(c, false));
    }
    if let Some(w) = style.width {
        // The width is set in the path's own space: user-space points over its scale.
        let m = inner.then(&path.outer);
        let [a, b, c, d, _, _] = m.0;
        let scale = (a * d - b * c).abs().sqrt();
        if scale <= 1e-9 {
            return Err(EditError::Invalid("a selected path has no area".into()));
        }
        head.push(Op::new("w", vec![num(w / scale)]));
    }
    let body = ops
        .get(path.first)
        .map(|o| o.span.start)
        .zip(ops.get(path.paint).map(|o| o.span.end))
        .and_then(|(a, b)| data.get(a..b))
        .ok_or_else(|| EditError::Invalid("a selected path no longer exists".into()))?;
    let mut out = documental_content::serialize_ops(&head);
    out.extend_from_slice(body);
    out.extend_from_slice(b"\nQ");
    Ok(out)
}

/// Bring paths to the front (drawn last) or send them to the back (drawn first). Each is taken
/// out of its place and drawn again in its own `q … Q` with the transform and the painting state
/// it had there (colours, width, dash, ExtGState). For the front the page's content is wrapped
/// in `q … Q` first, so whatever state it leaves cannot reach the moved paths.
fn arrange(doc: &mut Document, page: usize, indexes: &[usize], front: bool) -> Result<(), EditError> {
    let (blocks, removals) = path_blocks(doc, page, indexes)?;
    let (streams, pieces, _) = page_ops(doc, page)?;
    let data = pieces.data();
    let mut edits: Vec<(std::ops::Range<usize>, Vec<u8>)> = removals.into_iter().map(|r| (r, Vec::new())).collect();
    if front {
        edits.insert(0, (0..0, b"q\n".to_vec()));
        let mut tail = b"\nQ\n".to_vec();
        tail.extend(blocks);
        edits.push((data.len()..data.len(), tail));
    } else {
        edits.insert(0, (0..0, blocks));
    }
    let new = pieces.splice(edits);
    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let mut work = doc.clone();
    let contents = crate::text::rewritten_contents(&mut work, &streams, new);
    work.update_dict(p.obj, |d| d.set(b"Contents".to_vec(), contents))?;
    crate::objects::editable_objects(&work, page)?;
    *doc = work;
    Ok(())
}

/// The selected paths each drawn on their own (`q`, the transform and painting state they had,
/// their bytes, `Q`), in drawing order, and the joined-content ranges they take now (to remove).
/// A path inside a clipping area is refused: away from its place the clip would be lost.
pub(crate) fn path_blocks(doc: &Document, page: usize, indexes: &[usize]) -> Result<(Vec<u8>, Vec<std::ops::Range<usize>>), EditError> {
    let paths = page_paths(doc, page)?;
    let (_, pieces, ops) = page_ops(doc, page)?;
    let data = pieces.data();
    let mut chosen: Vec<&PagePath> = Vec::new();
    for index in indexes {
        let path = paths.get(*index).ok_or_else(|| EditError::Invalid("a selected path no longer exists; select it again".into()))?;
        if chosen.iter().any(|p| std::ptr::eq(*p, path)) {
            return Err(EditError::Invalid("a path was selected more than once".into()));
        }
        if path.clipped {
            return Err(EditError::Invalid("a path inside a clipping area cannot leave its place".into()));
        }
        chosen.push(path);
    }
    chosen.sort_by_key(|p| p.first);
    let span = |a: usize, b: usize| ops.get(a).map(|o| o.span.start).zip(ops.get(b).map(|o| o.span.end));
    let mut blocks = Vec::new();
    let mut edits: Vec<(std::ops::Range<usize>, Vec<u8>)> = Vec::new();
    for path in &chosen {
        let (from, to) = path.wrapper.unwrap_or((path.first, path.paint));
        let (start, end) = span(from, to).ok_or_else(|| EditError::Invalid("a selected path no longer exists".into()))?;
        edits.push((start..end, Vec::new()));
        let mut head = vec![Op::new("q", Vec::new())];
        if path.ctm != Matrix::IDENTITY {
            head.push(Op::new("cm", path.ctm.0.iter().map(|v| num(*v)).collect()));
        }
        let mut block = documental_content::serialize_ops(&head);
        for i in &path.state_ops {
            let (a, b) = span(*i, *i).ok_or_else(|| EditError::Invalid("a path's painting state cannot be read".into()))?;
            block.extend_from_slice(data.get(a..b).unwrap_or_default());
            block.push(b'\n');
        }
        let (a, b) = span(path.first, path.paint).ok_or_else(|| EditError::Invalid("a selected path no longer exists".into()))?;
        block.extend_from_slice(data.get(a..b).unwrap_or_default());
        block.extend_from_slice(b"\nQ\n");
        blocks.extend(block);
    }
    Ok((blocks, edits.into_iter().map(|(r, _)| r).collect()))
}

/// A selectable path as an outline for a vector export (SVG): its segments in user space.
#[derive(Clone, Debug, PartialEq)]
pub struct PathOutline {
    /// SVG path data in user space (y up): M, L, C and Z.
    pub d: String,
    pub stroke: Option<Rgb>,
    pub fill: Option<Rgb>,
    /// Stroke width in user space.
    pub width: f64,
    /// Filled by the even-odd rule (`f*`, `B*`, `b*`).
    pub even_odd: bool,
}

/// The page's lines and shapes as outlines, in drawing order (see [`page_paths`] for which).
pub fn page_path_outlines(doc: &Document, page: usize) -> Result<Vec<PathOutline>, EditError> {
    let paths = page_paths(doc, page)?;
    let (_, _, ops) = page_ops(doc, page)?;
    let f = |v: f64| format!("{:.3}", v).trim_end_matches('0').trim_end_matches('.').to_string();
    let mut out = Vec::with_capacity(paths.len());
    for path in &paths {
        let m = path.ctm;
        let pt = |x: f64, y: f64| {
            let (x, y) = m.apply(x, y);
            format!("{} {}", f(x), f(y))
        };
        let mut d = String::new();
        let mut current = (0.0, 0.0);
        for op in ops.get(path.first..path.paint).unwrap_or_default() {
            let n: Vec<f64> = op.operands.iter().filter_map(Object::as_f64).collect();
            match (op.op.as_slice(), n.as_slice()) {
                (b"m", [x, y]) => {
                    d += &format!("M{} ", pt(*x, *y));
                    current = (*x, *y);
                }
                (b"l", [x, y]) => {
                    d += &format!("L{} ", pt(*x, *y));
                    current = (*x, *y);
                }
                (b"c", [x1, y1, x2, y2, x, y]) => {
                    d += &format!("C{} {} {} ", pt(*x1, *y1), pt(*x2, *y2), pt(*x, *y));
                    current = (*x, *y);
                }
                (b"v", [x2, y2, x, y]) => {
                    d += &format!("C{} {} {} ", pt(current.0, current.1), pt(*x2, *y2), pt(*x, *y));
                    current = (*x, *y);
                }
                (b"y", [x1, y1, x, y]) => {
                    d += &format!("C{} {} {} ", pt(*x1, *y1), pt(*x, *y), pt(*x, *y));
                    current = (*x, *y);
                }
                (b"h", []) => d += "Z ",
                (b"re", [x, y, w, h]) => {
                    d += &format!("M{} L{} L{} L{} Z ", pt(*x, *y), pt(x + w, *y), pt(x + w, y + h), pt(*x, y + h));
                    current = (*x, *y);
                }
                _ => {}
            }
        }
        let paint = ops.get(path.paint).map(|o| o.op.clone()).unwrap_or_default();
        out.push(PathOutline {
            d: d.trim_end().to_string(),
            // A colour that is not RGB (a pattern, a named space) is drawn black, as most viewers fall back.
            stroke: path.stroked.then(|| path.stroke.unwrap_or([0.0; 3])),
            fill: path.filled.then(|| path.fill.unwrap_or([0.0; 3])),
            width: path.line_width,
            even_odd: matches!(paint.as_slice(), b"f*" | b"B*" | b"b*"),
        });
    }
    Ok(out)
}

/// The operators each of paths `indexes` takes (its wrapper when it has one, else its
/// construction to its painting), as first and last indexes among the page's joined operators.
pub(crate) fn path_op_ranges(doc: &Document, page: usize, indexes: &[usize]) -> Result<Vec<(usize, usize)>, EditError> {
    let paths = page_paths(doc, page)?;
    indexes
        .iter()
        .map(|i| {
            let p = paths.get(*i).ok_or_else(|| EditError::Invalid("a selected path no longer exists; select it again".into()))?;
            Ok(p.wrapper.unwrap_or((p.first, p.paint)))
        })
        .collect()
}

/// Where each selectable path starts among the page's joined operators.
pub(crate) fn path_starts(doc: &Document, page: usize) -> Result<Vec<usize>, EditError> {
    Ok(page_paths(doc, page)?.iter().map(|p| p.wrapper.map_or(p.first, |w| w.0)).collect())
}

/// Move paths by a user-space vector (part of a mixed-object move).
pub(crate) fn translate_paths(doc: &mut Document, page: usize, indexes: &[usize], offset: [f64; 2]) -> Result<(), EditError> {
    if indexes.is_empty() {
        return Ok(());
    }
    change_paths(doc, page, indexes, &PathChange::Transform([1.0, 0.0, 0.0, 1.0, offset[0], offset[1]]))
}

#[cfg(test)]
#[path = "paths_tests.rs"]
mod tests;
