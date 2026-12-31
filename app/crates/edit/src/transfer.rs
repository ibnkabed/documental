//! Moving lines, shapes, pictures and paragraphs to another page,
//! as LibreOffice Draw moves objects between pages. The selected paths and images of the source
//! page are drawn into one Form XObject, with the source page's resources and the transform and
//! painting state each had there, and that Form is placed on the destination page. Paragraphs are
//! drawn into the destination page's own content, glyph for glyph with the fonts, colours and
//! state they had (the fonts and other resources they name are carried over, renamed when the
//! destination already uses the name), so they stay editable text there. The originals are
//! removed; a paragraph leaves an empty advance, so the text after it on its line stays.

use std::collections::HashMap;

use documental_content::{Matrix, Op, num};
use documental_cos::{Dict, Document, Object, Stream};

use crate::{EditError, ObjectKind, ObjectTarget};

/// Move `targets` (from `editable_objects(doc, from)`) to page `to`, shifted by `offset`: a
/// source user-space point `p` lands at `p + offset` in the destination's user space. One
/// operation: a refusal leaves the document untouched.
pub fn move_objects_to_page(doc: &mut Document, from: usize, targets: &[ObjectTarget], to: usize, offset: [f64; 2]) -> Result<(), EditError> {
    if targets.is_empty() || targets.len() > crate::objects::MAX_MOVE_OBJECTS {
        return Err(EditError::Invalid("select between 1 and 1000 objects to move".into()));
    }
    if from == to {
        return crate::move_objects(doc, from, targets, offset);
    }
    if !offset.iter().all(|v| v.is_finite() && v.abs() <= 1e9) {
        return Err(EditError::Invalid("the move must be finite".into()));
    }
    let pages = documental_model::pages(doc);
    let source = pages.get(from).ok_or(EditError::NoSuchPage(from))?;
    let dest = pages.get(to).ok_or(EditError::NoSuchPage(to))?;
    let mut paths = Vec::new();
    let mut images = Vec::new();
    let mut texts = Vec::new();
    for t in targets {
        match t.kind {
            ObjectKind::Path => paths.push(t.index),
            ObjectKind::Image => images.push(t.index),
            ObjectKind::Text => texts.push(t.index),
            ObjectKind::Added => return Err(EditError::Invalid("added notes move with their own tool".into())),
        }
    }
    for list in [&mut paths, &mut images, &mut texts] {
        list.sort_unstable();
        list.dedup();
    }
    if paths.len() + images.len() + texts.len() != targets.len() {
        return Err(EditError::Invalid("an object was selected more than once".into()));
    }

    // What the Form draws: the paths with their state, then the pictures with their placement.
    // Its box is theirs together, so on the destination it is selected by what it shows.
    let mut bounds = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
    let mut grow = |r: [f64; 4]| bounds = [bounds[0].min(r[0]), bounds[1].min(r[1]), bounds[2].max(r[2]), bounds[3].max(r[3])];
    let page_paths = crate::page_paths(doc, from)?;
    for i in &paths {
        grow(page_paths.get(*i).ok_or_else(|| EditError::Invalid("a selected path no longer exists; select it again".into()))?.rect);
    }
    let mut body = Vec::new();
    if !paths.is_empty() {
        body.extend(crate::paths::path_blocks(doc, from, &paths)?.0);
    }
    let page_images = crate::page_images(doc, from)?;
    for i in &images {
        let image = page_images.get(*i).ok_or_else(|| EditError::Invalid("a selected picture no longer exists; select it again".into()))?;
        if image.clip_rect.is_some_and(|c| !documental_content::contains(c, image.rect, 0.5)) {
            return Err(EditError::Invalid("a cropped picture cannot move to another page; remove its crop first".into()));
        }
        grow(image.visible_rect.unwrap_or(image.rect));
        let m = image.draw_matrix();
        body.extend_from_slice(b"q ");
        body.extend(documental_content::serialize_ops(&[Op::new("cm", m.iter().map(|v| num(*v)).collect())]));
        body.extend_from_slice(format!("/{} Do\nQ\n", image.name).as_bytes());
    }
    let (text_patches, text_redraw) = crate::text::arrange_block_parts(doc, from, &texts)?;

    let mut work = doc.clone();
    // The source page's resources, as the Form's own: names in the moved bytes resolve as before.
    let resources = match source.dict.get(b"Resources").map(|r| work.resolve(r)) {
        Some(r) => r.as_dict().cloned().unwrap_or_default(),
        None => Dict::new(),
    };
    let form = if paths.is_empty() && images.is_empty() {
        None
    } else {
        if !bounds.iter().all(|v| v.is_finite()) || bounds[2] <= bounds[0] || bounds[3] <= bounds[1] {
            return Err(EditError::Invalid("the selected objects have no area".into()));
        }
        let mut form = Dict::new();
        form.set(b"Type".to_vec(), Object::name("XObject"));
        form.set(b"Subtype".to_vec(), Object::name("Form"));
        form.set(b"BBox".to_vec(), Object::Array(bounds.map(num).to_vec()));
        form.set(b"Resources".to_vec(), Object::Dict(resources.clone()));
        form.set(b"PCMoved".to_vec(), Object::Bool(true));
        Some(work.add(Object::Stream(Stream::flate(form, &body))))
    };

    // Remove the originals: the paragraphs first (their show operators, by the indexes read
    // above, before anything else changes the page), the paths in one edit, then the pictures
    // from the last to the first.
    crate::text::apply_text_patches(&mut work, from, text_patches)?;
    if !paths.is_empty() {
        crate::change_paths(&mut work, from, &paths, &crate::PathChange::Delete)?;
    }
    for i in images.iter().rev() {
        crate::change_image(&mut work, from, *i, &crate::ImageChange::Delete)?;
    }

    // Place them on the destination after its content wrapped in q … Q (so state it leaves
    // behind cannot shift them): the Form under a name the page does not use, the paragraphs with
    // the resources they name carried over.
    let mut dest_resources = match dest.dict.get(b"Resources").map(|r| work.resolve(r)) {
        Some(r) => r.as_dict().cloned().unwrap_or_default(),
        None => Dict::new(),
    };
    let place = Matrix::translate(offset[0], offset[1]);
    let cm = documental_content::serialize_ops(&[Op::new("cm", place.0.iter().map(|v| num(*v)).collect())]);
    let mut tail = b"\nQ\n".to_vec();
    if let Some(form) = form {
        let name = carry(&mut work, &mut dest_resources, b"XObject", b"PCMoved", Object::Ref(form))?;
        tail.extend_from_slice(b"q ");
        tail.extend_from_slice(&cm);
        tail.extend_from_slice(format!(" /{} Do\nQ\n", String::from_utf8_lossy(&name)).as_bytes());
    }
    if !text_redraw.is_empty() {
        let redraw = carry_names(&mut work, &resources, &mut dest_resources, text_redraw)?;
        tail.extend_from_slice(b"q ");
        tail.extend_from_slice(&cm);
        tail.push(b'\n');
        tail.extend(documental_content::serialize_ops(&redraw));
        tail.extend_from_slice(b"\nQ\n");
    }
    let open = work.add(Object::Stream(Stream::flate(Dict::new(), b"q\n")));
    let close = work.add(Object::Stream(Stream::flate(Dict::new(), &tail)));
    let mut contents = vec![Object::Ref(open)];
    match dest.dict.get(b"Contents").map(|c| (*work.resolve(c)).clone()) {
        Some(Object::Array(a)) => contents.extend(a),
        Some(_) => contents.extend(dest.dict.get(b"Contents").cloned()),
        None => {}
    }
    contents.push(Object::Ref(close));
    work.update_dict(dest.obj, |d| {
        d.set(b"Resources".to_vec(), Object::Dict(dest_resources));
        d.set(b"Contents".to_vec(), Object::Array(contents));
    })?;
    crate::editable_objects(&work, from)?;
    crate::editable_objects(&work, to)?;
    *doc = work;
    Ok(())
}

/// Put `value` in the destination resources' `category` (Font, ExtGState, …) and return its name
/// there: the name it already has when the same object is there, else a new one from `prefix`.
fn carry(doc: &mut Document, resources: &mut Dict, category: &[u8], prefix: &[u8], value: Object) -> Result<Vec<u8>, EditError> {
    let mut entries = match resources.get(category).map(|x| doc.resolve(x)) {
        Some(x) => x.as_dict().cloned().unwrap_or_default(),
        None => Dict::new(),
    };
    if value.as_ref().is_some()
        && let Some(name) = entries.iter().find(|(_, v)| **v == value).map(|(k, _)| k.to_vec())
    {
        return Ok(name);
    }
    let name = (1..10_000)
        .map(|n| [prefix, n.to_string().as_bytes()].concat())
        .find(|n| entries.get(n).is_none())
        .ok_or_else(|| EditError::Invalid("no free resource name".into()))?;
    entries.set(name.clone(), value);
    resources.set(category.to_vec(), Object::Dict(entries));
    Ok(name)
}

/// The resources the moved paragraphs name (fonts, graphics states, colour spaces, patterns,
/// marked-content properties), carried from the source page's resources into the destination's,
/// and the operators with the names they have there.
fn carry_names(doc: &mut Document, source: &Dict, dest: &mut Dict, ops: Vec<Op>) -> Result<Vec<Op>, EditError> {
    let mut renamed: HashMap<(Vec<u8>, Vec<u8>), Vec<u8>> = HashMap::new();
    let mut out = Vec::with_capacity(ops.len());
    for mut op in ops {
        let (category, slot): (&[u8], usize) = match op.op.as_slice() {
            b"Tf" => (b"Font", 0),
            b"gs" => (b"ExtGState", 0),
            b"cs" | b"CS" => (b"ColorSpace", 0),
            b"scn" | b"SCN" => (b"Pattern", op.operands.len().saturating_sub(1)),
            b"BDC" => (b"Properties", 1),
            _ => {
                out.push(op);
                continue;
            }
        };
        let Some(Object::Name(name)) = op.operands.get(slot).cloned() else {
            out.push(op);
            continue;
        };
        let key = (category.to_vec(), name.clone());
        let new = match renamed.get(&key) {
            Some(n) => n.clone(),
            None => {
                let value = source.get(category).map(|c| doc.resolve(c)).and_then(|c| c.as_dict().and_then(|d| d.get(&name).cloned()));
                match value {
                    // A device colour space (`/DeviceRGB cs`) is not a resource: it stays.
                    None => name.clone(),
                    Some(value) => {
                        let prefix: &[u8] = match category {
                            b"Font" => b"PCF",
                            b"ExtGState" => b"PCGS",
                            b"ColorSpace" => b"PCCS",
                            b"Pattern" => b"PCP",
                            _ => b"PCMC",
                        };
                        let value = match value {
                            Object::Ref(_) => value,
                            direct => Object::Ref(doc.add(direct)),
                        };
                        carry(doc, dest, category, prefix, value)?
                    }
                }
            }
        };
        renamed.insert(key, new.clone());
        if let Some(slot) = op.operands.get_mut(slot) {
            *slot = Object::Name(new);
        }
        out.push(op);
    }
    Ok(out)
}

/// A shape drawn on a page with Edit a PDF's drawing tools.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ShapeKind {
    Line,
    /// A line with a filled head at its end.
    Arrow,
    Rectangle,
    Ellipse,
    /// A line with a head from one object to another that stays joined to both ([`crate::connectors`]).
    Connector,
}

/// A new shape: from one corner (or end) to the other, in user space.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct NewShape {
    pub kind: ShapeKind,
    pub from: [f64; 2],
    pub to: [f64; 2],
    pub stroke: crate::Rgb,
    /// The fill of a rectangle or ellipse; `None` leaves it open.
    pub fill: Option<crate::Rgb>,
    /// Line width in points.
    pub width: f64,
}

/// A number as content-stream text (an integer when it is one).
fn text_num(v: f64) -> String {
    match num(v) {
        Object::Int(i) => i.to_string(),
        Object::Real(r) => format!("{r}"),
        _ => "0".into(),
    }
}

/// The operators that draw `shape`, in its own `q … Q`.
pub(crate) fn shape_ops(shape: &NewShape) -> String {
    let n = text_num;
    let rgb = |c: crate::Rgb| format!("{} {} {}", n(c[0].clamp(0.0, 1.0)), n(c[1].clamp(0.0, 1.0)), n(c[2].clamp(0.0, 1.0)));
    let [x0, y0] = shape.from;
    let [x1, y1] = shape.to;
    let mut s = format!("q {} RG {} w 1 J 1 j ", rgb(shape.stroke), n(shape.width));
    match shape.kind {
        ShapeKind::Line => s += &format!("{} {} m {} {} l S", n(x0), n(y0), n(x1), n(y1)),
        ShapeKind::Arrow | ShapeKind::Connector => {
            // The head: a triangle at the end, sized by the line width, filled in the line's colour.
            let (dx, dy) = (x1 - x0, y1 - y0);
            let len = (dx * dx + dy * dy).sqrt().max(1e-6);
            let (ux, uy) = (dx / len, dy / len);
            let head = (shape.width * 4.0).max(8.0).min(len * 0.6);
            let (bx, by) = (x1 - ux * head, y1 - uy * head);
            let (px, py) = (-uy * head * 0.45, ux * head * 0.45);
            s += &format!("{} rg {} {} m {} {} l S ", rgb(shape.stroke), n(x0), n(y0), n(bx), n(by));
            s += &format!("{} {} m {} {} l {} {} l h f", n(x1), n(y1), n(bx + px), n(by + py), n(bx - px), n(by - py));
        }
        ShapeKind::Rectangle | ShapeKind::Ellipse => {
            let (l, b, w, h) = (x0.min(x1), y0.min(y1), (x1 - x0).abs(), (y1 - y0).abs());
            if let Some(f) = shape.fill {
                s += &format!("{} rg ", rgb(f));
            }
            if shape.kind == ShapeKind::Rectangle {
                s += &format!("{} {} {} {} re", n(l), n(b), n(w), n(h));
            } else {
                // Four Bézier quarters with the usual 0.5523 handles.
                let (cx, cy, rx, ry) = (l + w / 2.0, b + h / 2.0, w / 2.0, h / 2.0);
                let (kx, ky) = (rx * 0.552_284_75, ry * 0.552_284_75);
                let p = |x: f64, y: f64| format!("{} {}", n(x), n(y));
                s += &format!("{} m ", p(cx + rx, cy));
                for (a, b, c) in [
                    ((cx + rx, cy + ky), (cx + kx, cy + ry), (cx, cy + ry)),
                    ((cx - kx, cy + ry), (cx - rx, cy + ky), (cx - rx, cy)),
                    ((cx - rx, cy - ky), (cx - kx, cy - ry), (cx, cy - ry)),
                    ((cx + kx, cy - ry), (cx + rx, cy - ky), (cx + rx, cy)),
                ] {
                    s += &format!("{} {} {} c ", p(a.0, a.1), p(b.0, b.1), p(c.0, c.1));
                }
                s += "h";
            }
            s += if shape.fill.is_some() { " B" } else { " S" };
        }
    }
    s += " Q\n";
    s
}

/// Draw `shape` into the page's own content, as an ordinary path: selected, moved, resized and
/// restyled like the page's other lines and shapes. Shapes go after the page's content, which is
/// wrapped in `q … Q` once (the closing stream, marked `/PCShapes`, takes every later shape).
pub fn add_shape(doc: &mut Document, page: usize, shape: &NewShape) -> Result<(), EditError> {
    let ok = |v: f64| v.is_finite() && v.abs() <= 1e9;
    if !shape.from.iter().chain(shape.to.iter()).all(|v| ok(*v)) || !(0.0..=1000.0).contains(&shape.width) {
        return Err(EditError::Invalid("the shape is not valid".into()));
    }
    if (shape.to[0] - shape.from[0]).abs() < 0.5 && (shape.to[1] - shape.from[1]).abs() < 0.5 {
        return Err(EditError::Invalid("the shape is too small".into()));
    }
    if shape.kind == ShapeKind::Connector {
        return crate::add_connector(doc, page, shape.from, shape.to, shape.stroke, shape.width, true);
    }
    append_to_shapes(doc, page, shape_ops(shape).as_bytes())
}

/// Append `s` to the page's shapes stream (`/PCShapes`, after the page's content wrapped in
/// `q … Q` once), as one operation.
pub(crate) fn append_to_shapes(doc: &mut Document, page: usize, s: &[u8]) -> Result<(), EditError> {
    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let mut work = doc.clone();
    let mut contents: Vec<Object> = match p.dict.get(b"Contents").map(|c| (*work.resolve(c)).clone()) {
        Some(Object::Array(a)) => a,
        Some(_) => p.dict.get(b"Contents").cloned().into_iter().collect(),
        None => Vec::new(),
    };
    let ours = contents.last().is_some_and(|o| matches!(&*work.resolve(o), Object::Stream(st) if st.dict.get(b"PCShapes").is_some()));
    let mut dict = Dict::new();
    dict.set(b"PCShapes".to_vec(), Object::Bool(true));
    if ours {
        let mut data = match contents.last().map(|o| work.resolve(o)).as_deref() {
            Some(Object::Stream(st)) => {
                st.decoded_within(64 * 1024 * 1024).map_err(|_| EditError::Invalid("the shapes stream cannot be read".into()))?
            }
            _ => Vec::new(),
        };
        data.extend_from_slice(s);
        let new = work.add(Object::Stream(Stream::flate(dict, &data)));
        if let Some(slot) = contents.last_mut() {
            *slot = Object::Ref(new);
        }
    } else {
        let open = work.add(Object::Stream(Stream::flate(Dict::new(), b"q\n")));
        let mut tail = b"\nQ\n".to_vec();
        tail.extend_from_slice(s);
        let close = work.add(Object::Stream(Stream::flate(dict, &tail)));
        contents.insert(0, Object::Ref(open));
        contents.push(Object::Ref(close));
    }
    work.update_dict(p.obj, |d| d.set(b"Contents".to_vec(), Object::Array(contents)))?;
    crate::editable_objects(&work, page)?;
    *doc = work;
    Ok(())
}
