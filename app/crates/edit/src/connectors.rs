//! Connectors, as in LibreOffice Draw: a line drawn from one object to
//! another that stays attached to both. It is an ordinary line on the page (selected, restyled and
//! deleted like the others), drawn inside marked content `/PCConnector` whose properties keep the
//! boxes of the two objects it joins (`/A`, `/B`), its colour (`/C`), width (`/W`) and whether it
//! ends in an arrow head (`/Head`). When an edit moves, resizes or restyles objects on the page,
//! [`connected`] finds each connector whose box is an object's box from before the edit and draws
//! it again between the boxes those objects have now. Any reader shows it as a plain line.

use documental_content::{Op, Pieces, num};
use documental_cos::{Dict, Document, Object};

use crate::{EditError, EditableObject, ObjectKind, Rgb};

/// The tag of a connector's marked content.
const TAG: &[u8] = b"PCConnector";

/// How far an object's box may be from a connector's record of it and still be the same object.
const SAME_BOX: f64 = 0.05;

/// Draw a connector from the object under `from` to the object under `to` (user space): the
/// smallest object (text, picture, shape) containing each point, which must differ. The line runs
/// between their boxes' edges, along the line joining their centres.
pub fn add_connector(doc: &mut Document, page: usize, from: [f64; 2], to: [f64; 2], stroke: Rgb, width: f64, head: bool) -> Result<(), EditError> {
    if !from.iter().chain(to.iter()).all(|v| v.is_finite()) || !(0.0..=1000.0).contains(&width) {
        return Err(EditError::Invalid("the connector is not valid".into()));
    }
    let objects = crate::editable_objects(doc, page)?;
    let under = |p: [f64; 2]| {
        objects
            .iter()
            .filter(|o| joinable(o))
            .filter(|o| o.rect[0] <= p[0] && p[0] <= o.rect[2] && o.rect[1] <= p[1] && p[1] <= o.rect[3])
            .min_by(|a, b| area(a.rect).total_cmp(&area(b.rect)))
            .map(|o| o.rect)
    };
    let (Some(a), Some(b)) = (under(from), under(to)) else {
        return Err(EditError::Invalid("start and end the connector on two objects".into()));
    };
    if a == b {
        return Err(EditError::Invalid("a connector joins two different objects".into()));
    }
    crate::transfer::append_to_shapes(doc, page, &connector_bytes(a, b, stroke, width, head))
}

/// An object a connector can join: not an added note, nor a thin line (another connector, a rule);
/// a frame drawn as a stroked box is one.
fn joinable(o: &EditableObject) -> bool {
    o.target.kind != ObjectKind::Added && (o.content_type != "line" || (o.rect[2] - o.rect[0]).min(o.rect[3] - o.rect[1]) >= 4.0)
}

fn area(r: [f64; 4]) -> f64 {
    (r[2] - r[0]) * (r[3] - r[1])
}

/// Where the ray from the centre of `r` towards `toward` leaves `r`.
fn edge(r: [f64; 4], toward: [f64; 2]) -> [f64; 2] {
    let c = [(r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0];
    let d = [toward[0] - c[0], toward[1] - c[1]];
    let (hw, hh) = ((r[2] - r[0]) / 2.0, (r[3] - r[1]) / 2.0);
    let tx = if d[0].abs() > 1e-9 { hw / d[0].abs() } else { f64::INFINITY };
    let ty = if d[1].abs() > 1e-9 { hh / d[1].abs() } else { f64::INFINITY };
    let t = tx.min(ty).min(1.0);
    if !t.is_finite() {
        return c;
    }
    [c[0] + d[0] * t, c[1] + d[1] * t]
}

/// The connector's marked content: its record and the line (with its head) between the boxes.
fn connector_bytes(a: [f64; 4], b: [f64; 4], stroke: Rgb, width: f64, head: bool) -> Vec<u8> {
    let centre = |r: [f64; 4]| [(r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0];
    let (mut p0, mut p1) = (edge(a, centre(b)), edge(b, centre(a)));
    // Boxes that overlap: from centre to centre.
    if (p1[0] - p0[0]).hypot(p1[1] - p0[1]) < 1.0 {
        (p0, p1) = (centre(a), centre(b));
    }
    let shape = crate::transfer::NewShape {
        kind: if head { crate::ShapeKind::Arrow } else { crate::ShapeKind::Line },
        from: p0,
        to: p1,
        stroke,
        fill: None,
        width,
    };
    let mut props = Dict::new();
    props.set(b"A".to_vec(), Object::Array(a.map(num).to_vec()));
    props.set(b"B".to_vec(), Object::Array(b.map(num).to_vec()));
    props.set(b"C".to_vec(), Object::Array(stroke.map(num).to_vec()));
    props.set(b"W".to_vec(), num(width));
    props.set(b"Head".to_vec(), Object::Bool(head));
    let mut out = documental_content::serialize_ops(&[Op::new("BDC", vec![Object::name("PCConnector"), Object::Dict(props)])]);
    out.push(b'\n');
    // A line too short to draw (its objects touch) keeps its record, with nothing drawn.
    if (p1[0] - p0[0]).abs() >= 0.5 || (p1[1] - p0[1]).abs() >= 0.5 {
        out.extend_from_slice(crate::transfer::shape_ops(&shape).as_bytes());
    }
    out.extend_from_slice(b"EMC\n");
    out
}

/// One connector found in the page's content: its record and where its marked content is.
struct Found {
    a: [f64; 4],
    b: [f64; 4],
    stroke: Rgb,
    width: f64,
    head: bool,
    span: std::ops::Range<usize>,
}

fn rect_of(o: Option<&Object>) -> Option<[f64; 4]> {
    let a = o?.as_array()?;
    let v: Vec<f64> = a.iter().filter_map(Object::as_f64).collect();
    <[f64; 4]>::try_from(v.as_slice()).ok()
}

/// The connectors in the page's joined content.
fn find(ops: &[Op]) -> Vec<Found> {
    let mut out = Vec::new();
    for (i, op) in ops.iter().enumerate() {
        if !(op.is("BDC") && op.name(0) == Some(TAG)) {
            continue;
        }
        let Some(props) = op.operands.get(1).and_then(Object::as_dict) else { continue };
        let (Some(a), Some(b)) = (rect_of(props.get(b"A")), rect_of(props.get(b"B"))) else { continue };
        let stroke = props
            .get(b"C")
            .and_then(Object::as_array)
            .map(|c| c.iter().filter_map(Object::as_f64).collect::<Vec<_>>())
            .and_then(|c| <[f64; 3]>::try_from(c.as_slice()).ok())
            .unwrap_or([0.0; 3]);
        let width = props.get(b"W").and_then(Object::as_f64).unwrap_or(1.5);
        let head = matches!(props.get(b"Head"), Some(Object::Bool(true)));
        // Its EMC: the one that closes this marked content.
        let mut depth = 0usize;
        let end = ops.iter().enumerate().skip(i + 1).find_map(|(j, o)| {
            if o.is("BDC") || o.is("BMC") {
                depth += 1;
            } else if o.is("EMC") {
                if depth == 0 {
                    return Some(j);
                }
                depth -= 1;
            }
            None
        });
        let Some(end) = end.and_then(|j| ops.get(j)) else { continue };
        out.push(Found { a, b, stroke, width, head, span: op.span.start..end.span.end });
    }
    out
}

/// Run `edit` (one that moves, resizes or restyles objects on `page`), then draw again every
/// connector joined to an object it changed. Objects are matched by their place in the page's
/// inventory, which such an edit keeps; when the inventory changes size, connectors stay as drawn.
pub fn connected(doc: &mut Document, page: usize, edit: impl FnOnce(&mut Document) -> Result<(), EditError>) -> Result<(), EditError> {
    let before = crate::editable_objects(doc, page).ok();
    edit(doc)?;
    let Some(before) = before else { return Ok(()) };
    keep_connected(doc, page, &before)
}

fn keep_connected(doc: &mut Document, page: usize, before: &[EditableObject]) -> Result<(), EditError> {
    let streams = crate::objects::checked_streams(doc, page)?;
    let pieces = Pieces::join(&streams.iter().map(|(_, b)| b.as_slice()).collect::<Vec<_>>());
    let ops = pieces.parse().ops;
    let found = find(&ops);
    if found.is_empty() {
        return Ok(());
    }
    let after = crate::editable_objects(doc, page)?;
    if after.len() != before.len() {
        return Ok(());
    }
    let near = |a: [f64; 4], b: [f64; 4]| a.iter().zip(b).all(|(x, y)| (x - y).abs() <= SAME_BOX);
    let now = |r: [f64; 4]| -> [f64; 4] {
        before
            .iter()
            .zip(&after)
            .filter(|(old, new)| old.target == new.target && joinable(old))
            .find(|(old, _)| near(old.rect, r))
            .map_or(r, |(_, new)| new.rect)
    };
    let mut edits = Vec::new();
    for c in found {
        let (a, b) = (now(c.a), now(c.b));
        if near(a, c.a) && near(b, c.b) {
            continue;
        }
        edits.push((c.span, connector_bytes(a, b, c.stroke, c.width, c.head)));
    }
    if edits.is_empty() {
        return Ok(());
    }
    let new = pieces.splice(edits);
    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let contents = crate::text::rewritten_contents(doc, &streams, new);
    doc.update_dict(p.obj, |d| d.set(b"Contents".to_vec(), contents))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

    use super::*;

    #[test]
    fn the_edge_point_leaves_the_box_toward_the_other_centre() {
        assert_eq!(edge([0.0, 0.0, 10.0, 10.0], [20.0, 5.0]), [10.0, 5.0]);
        assert_eq!(edge([0.0, 0.0, 10.0, 10.0], [5.0, -20.0]), [5.0, 0.0]);
    }
}
