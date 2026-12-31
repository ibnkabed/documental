#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::sync::Arc;

use documental_cos::{Document, SaveOptions, write_incremental};

use super::*;
use crate::{ObjectKind, ObjectTarget, editable_objects, move_objects};

/// One 600×800 page drawing `content`, with a Courier font as /F1.
fn doc_with(content: &str) -> Document {
    let objs: Vec<String> = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".into(),
        "<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 600 800] >>".into(),
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>".into(),
        format!("<< /Length {} >>\nstream\n{content}\nendstream", content.len() + 1),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>".into(),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offs = Vec::new();
    for (i, o) in objs.iter().enumerate() {
        offs.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n{o}\nendobj\n", i + 1).as_bytes());
    }
    let x = out.len();
    out.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objs.len() + 1).as_bytes());
    for o in offs {
        out.extend_from_slice(format!("{o:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(format!("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n", objs.len() + 1).as_bytes());
    Document::open(Arc::new(out)).unwrap()
}

fn reopen(doc: &Document) -> Document {
    Document::open(Arc::new(write_incremental(doc, &SaveOptions::default()).unwrap())).unwrap()
}

fn content(doc: &Document) -> String {
    let streams = crate::objects::checked_streams(doc, 0).unwrap();
    streams.iter().map(|(_, b)| String::from_utf8_lossy(b).into_owned()).collect::<Vec<_>>().join("\n")
}

fn near(a: [f64; 4], b: [f64; 4]) -> bool {
    a.iter().zip(b).all(|(x, y)| (x - y).abs() < 0.01)
}

const TABLE: &str = "0 0 1 RG 2 w 100 700 m 300 700 l S\n\
    q 2 0 0 2 0 0 cm 1 0 0 rg 50 50 20 10 re f Q\n\
    0 0 600 800 re W n\n\
    1 1 1 rg 0 0 600 800 re f\n\
    BT /F1 12 Tf 100 600 Td (Hi) Tj ET\n\
    10 10 m 20 20 l S";

#[test]
fn paths_are_listed_with_their_box_colour_and_width_but_not_clips_or_the_background() {
    let doc = doc_with(TABLE);
    let paths = page_paths(&doc, 0).unwrap();
    assert_eq!(paths.len(), 3, "the rule, the scaled box and the last line; not the clip nor the page fill");
    assert!(near(paths[0].rect, [99.0, 699.0, 301.0, 701.0]));
    assert_eq!(paths[0].stroke, Some([0.0, 0.0, 1.0]));
    assert!(paths[0].stroked && !paths[0].filled);
    assert!((paths[0].line_width - 2.0).abs() < 1e-9);
    assert!(near(paths[1].rect, [99.5, 99.5, 140.5, 120.5]), "{:?}", paths[1].rect);
    assert_eq!(paths[1].fill, Some([1.0, 0.0, 0.0]));
    let objects = editable_objects(&doc, 0).unwrap();
    let kinds: Vec<_> = objects.iter().filter(|o| o.target.kind == ObjectKind::Path).map(|o| o.content_type).collect();
    assert_eq!(kinds, ["line", "shape", "line"]);
}

#[test]
fn a_moved_path_keeps_its_bytes_and_moves_again_without_nesting() {
    let mut doc = doc_with(TABLE);
    let target = ObjectTarget { kind: ObjectKind::Path, index: 0 };
    move_objects(&mut doc, 0, &[target], [10.0, -5.0]).unwrap();
    let after = page_paths(&doc, 0).unwrap();
    assert!(near(after[0].rect, [109.0, 694.0, 311.0, 696.0]), "{:?}", after[0].rect);
    assert!(content(&doc).contains("100 700 m 300 700 l S"), "the path's own bytes stay");
    move_objects(&mut doc, 0, &[target], [-10.0, 5.0]).unwrap();
    let back = page_paths(&doc, 0).unwrap();
    assert!(near(back[0].rect, [99.0, 699.0, 301.0, 701.0]));
    assert_eq!(content(&doc).matches("q").count(), 2, "one wrapper, rewritten: {}", content(&doc));
    // The other paths and the text did not move.
    assert!(near(back[1].rect, page_paths(&doc_with(TABLE), 0).unwrap()[1].rect));
    let doc = reopen(&doc);
    assert_eq!(page_paths(&doc, 0).unwrap().len(), 3);
}

#[test]
fn a_path_inside_its_own_scaled_wrapper_moves_by_page_points() {
    let mut doc = doc_with(TABLE);
    change_paths(&mut doc, 0, &[1], &PathChange::Transform([1.0, 0.0, 0.0, 1.0, 30.0, 40.0])).unwrap();
    let r = page_paths(&doc, 0).unwrap()[1].rect;
    assert!(near(r, [129.5, 139.5, 170.5, 160.5]), "{r:?}");
}

#[test]
fn scaling_about_a_corner_doubles_the_box() {
    let mut doc = doc_with(TABLE);
    // Double about (100, 100): x → 2x − 100.
    change_paths(&mut doc, 0, &[1], &PathChange::Transform([2.0, 0.0, 0.0, 2.0, -100.0, -100.0])).unwrap();
    let r = page_paths(&doc, 0).unwrap()[1].rect;
    assert!(near(r, [99.5, 99.5, 180.5, 140.5]), "{r:?}");
}

#[test]
fn restyling_sets_colour_and_width_in_page_points() {
    let mut doc = doc_with(TABLE);
    let style = PathStyle { stroke: Some([0.0, 0.5, 0.0]), fill: None, width: Some(4.0) };
    change_paths(&mut doc, 0, &[0], &PathChange::Style(style)).unwrap();
    let p = &page_paths(&doc, 0).unwrap()[0];
    assert_eq!(p.stroke, Some([0.0, 0.5, 0.0]));
    assert!((p.line_width - 4.0).abs() < 1e-9);
    // Inside the ×2 wrapper the width is written as half.
    change_paths(&mut doc, 0, &[1], &PathChange::Style(PathStyle { stroke: None, fill: Some([0.0, 0.0, 0.0]), width: Some(3.0) })).unwrap();
    let p = &page_paths(&doc, 0).unwrap()[1];
    assert_eq!(p.fill, Some([0.0, 0.0, 0.0]));
    assert!(content(&doc).contains("1.5 w"), "{}", content(&doc));
    assert!(!content(&doc).contains("1 0 0 rg"), "the old fill in the wrapper is replaced");
}

#[test]
fn deleting_removes_the_path_and_its_wrapper_only() {
    let mut doc = doc_with(TABLE);
    change_paths(&mut doc, 0, &[1, 2], &PathChange::Delete).unwrap();
    let paths = page_paths(&doc, 0).unwrap();
    assert_eq!(paths.len(), 1);
    let c = content(&doc);
    assert!(!c.contains("re f Q") && !c.contains("10 10 m"), "{c}");
    assert!(c.contains("(Hi) Tj") && c.contains("0 0 600 800 re W n"));
}

#[test]
fn bad_requests_change_nothing() {
    let mut doc = doc_with(TABLE);
    let before = content(&doc);
    assert!(change_paths(&mut doc, 0, &[9], &PathChange::Delete).is_err());
    assert!(change_paths(&mut doc, 0, &[0, 0], &PathChange::Delete).is_err());
    assert!(change_paths(&mut doc, 0, &[0], &PathChange::Transform([0.0; 6])).is_err());
    assert!(change_paths(&mut doc, 0, &[0], &PathChange::Transform([1.0, 0.0, 0.0, 1.0, f64::NAN, 0.0])).is_err());
    assert!(change_paths(&mut doc, 0, &[0], &PathChange::Style(PathStyle { width: Some(-1.0), ..Default::default() })).is_err());
    assert!(change_paths(&mut doc, 0, &[], &PathChange::Delete).is_err());
    assert_eq!(content(&doc), before);
}

#[test]
fn a_path_clipping_what_follows_is_not_offered() {
    let doc = doc_with("10 10 100 100 re W f BT /F1 12 Tf 20 20 Td (x) Tj ET");
    assert!(page_paths(&doc, 0).unwrap().is_empty());
}

#[test]
fn front_and_back_move_a_path_in_the_drawing_order_with_its_look() {
    // The blue box is drawn under a red one; bring it to the front, then send it back.
    let mut doc = doc_with("0 0 1 rg 2 0 0 2 0 0 cm 10 10 20 20 re f 1 0 0 rg 15 15 20 20 re f 0.5 g");
    let before: Vec<_> = page_paths(&doc, 0).unwrap().iter().map(|p| (p.rect, p.fill)).collect();
    change_paths(&mut doc, 0, &[0], &PathChange::Front).unwrap();
    let after = page_paths(&doc, 0).unwrap();
    assert_eq!(after.len(), 2);
    assert_eq!((after[1].rect, after[1].fill), before[0], "the blue box is drawn last, same place and colour");
    assert_eq!((after[0].rect, after[0].fill), before[1]);
    assert!(content(&doc).trim_end().ends_with("Q"), "{}", content(&doc));
    change_paths(&mut doc, 0, &[1], &PathChange::Back).unwrap();
    let back: Vec<_> = page_paths(&doc, 0).unwrap().iter().map(|p| (p.rect, p.fill)).collect();
    assert_eq!(back, before);
    let doc = reopen(&doc);
    assert_eq!(page_paths(&doc, 0).unwrap().len(), 2);
}

#[test]
fn a_clipped_path_keeps_its_place() {
    let mut doc = doc_with("q 0 0 100 100 re W n 10 10 20 20 re f Q 50 50 m 60 60 l S");
    let before = content(&doc);
    assert!(change_paths(&mut doc, 0, &[0], &PathChange::Front).is_err());
    assert_eq!(content(&doc), before);
    change_paths(&mut doc, 0, &[1], &PathChange::Back).unwrap();
}

#[test]
fn objects_move_each_by_their_own_offset_for_align() {
    // Two boxes and a text line: align their left edges at 100.
    let mut doc = doc_with("10 10 20 20 re f 50 100 30 10 re f BT /F1 12 Tf 200 300 Td (Hi) Tj ET");
    let objects = editable_objects(&doc, 0).unwrap();
    let moves: Vec<_> = objects.iter().map(|o| (o.target, [100.0 - o.rect[0], 0.0])).collect();
    crate::move_objects_each(&mut doc, 0, &moves).unwrap();
    for o in editable_objects(&doc, 0).unwrap() {
        assert!((o.rect[0] - 100.0).abs() < 0.01, "{o:?}");
    }
}

/// Two 600×800 pages: page 1 draws `first`, page 2 draws a line.
fn two_pages(first: &str) -> Document {
    let second = "0 0 1 RG 100 100 m 200 100 l S";
    let objs: Vec<String> = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".into(),
        "<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 /MediaBox [0 0 600 800] >>".into(),
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /ExtGState << /G1 << /CA 0.5 >> >> >> >>".into(),
        format!("<< /Length {} >>\nstream\n{first}\nendstream", first.len() + 1),
        "<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>".into(),
        format!("<< /Length {} >>\nstream\n{second}\nendstream", second.len() + 1),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offs = Vec::new();
    for (i, o) in objs.iter().enumerate() {
        offs.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n{o}\nendobj\n", i + 1).as_bytes());
    }
    let x = out.len();
    out.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objs.len() + 1).as_bytes());
    for o in offs {
        out.extend_from_slice(format!("{o:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(format!("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n", objs.len() + 1).as_bytes());
    Document::open(Arc::new(out)).unwrap()
}

#[test]
fn a_shape_moves_to_another_page_with_its_look() {
    let mut doc = two_pages("/G1 gs 1 0 0 rg 2 0 0 2 0 0 cm 50 50 20 10 re f 10 10 m 20 20 l S");
    let before = page_paths(&doc, 0).unwrap()[0].rect;
    crate::move_objects_to_page(&mut doc, 0, &[ObjectTarget { kind: ObjectKind::Path, index: 0 }], 1, [10.0, 300.0]).unwrap();
    assert_eq!(page_paths(&doc, 0).unwrap().len(), 1, "the line stays on page 1");
    let objects = editable_objects(&doc, 1).unwrap();
    let form = objects.iter().find(|o| o.content_type == "form").expect("the moved box is a grouped artwork on page 2");
    // Its box is where the shape was, shifted.
    for (i, shift) in [(0, 10.0), (1, 300.0), (2, 10.0), (3, 300.0)] {
        assert!((form.rect[i] - (before[i] + shift)).abs() < 1.0, "{form:?} vs {before:?}");
    }
    let doc = reopen(&doc);
    assert_eq!(page_paths(&doc, 1).unwrap().len(), 1, "page 2 keeps its own line");
}

/// Two pages that both name a font /F1: Courier on page 1, Helvetica on page 2.
fn two_pages_with_fonts(first: &str, second: &str) -> Document {
    let objs: Vec<String> = vec![
        "<< /Type /Catalog /Pages 2 0 R >>".into(),
        "<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 /MediaBox [0 0 600 800] >>".into(),
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 7 0 R >> >> >>".into(),
        format!("<< /Length {} >>\nstream\n{first}\nendstream", first.len() + 1),
        "<< /Type /Page /Parent 2 0 R /Contents 6 0 R /Resources << /Font << /F1 8 0 R >> >> >>".into(),
        format!("<< /Length {} >>\nstream\n{second}\nendstream", second.len() + 1),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>".into(),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".into(),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offs = Vec::new();
    for (i, o) in objs.iter().enumerate() {
        offs.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n{o}\nendobj\n", i + 1).as_bytes());
    }
    let x = out.len();
    out.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objs.len() + 1).as_bytes());
    for o in offs {
        out.extend_from_slice(format!("{o:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(format!("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n", objs.len() + 1).as_bytes());
    Document::open(Arc::new(out)).unwrap()
}

#[test]
fn a_paragraph_moves_to_another_page_as_text_in_its_own_font() {
    let mut doc = two_pages_with_fonts("BT /F1 12 Tf 100 600 Td (Hi) Tj 0 -100 Td (Low) Tj ET", "BT /F1 10 Tf 50 50 Td (Mine) Tj ET");
    let hi = editable_objects(&doc, 0).unwrap().into_iter().find(|o| o.text.as_deref() == Some("Hi")).unwrap();
    let low = editable_objects(&doc, 0).unwrap().into_iter().find(|o| o.text.as_deref() == Some("Low")).unwrap();
    crate::move_objects_to_page(&mut doc, 0, &[hi.target], 1, [10.0, -200.0]).unwrap();
    let doc = reopen(&doc);
    let first: Vec<_> = editable_objects(&doc, 0).unwrap().into_iter().filter_map(|o| o.text.map(|t| (t, o.rect))).collect();
    assert_eq!(first.len(), 1, "only Low stays: {first:?}");
    assert!(near(first[0].1, low.rect), "Low keeps its place: {first:?}");
    let second: Vec<_> = editable_objects(&doc, 1).unwrap().into_iter().filter(|o| o.target.kind == ObjectKind::Text).collect();
    let moved = second.iter().find(|o| o.text.as_deref() == Some("Hi")).expect("Hi is text on page 2");
    let want = [hi.rect[0] + 10.0, hi.rect[1] - 200.0, hi.rect[2] + 10.0, hi.rect[3] - 200.0];
    assert!(near(moved.rect, want), "{:?} vs {want:?}", moved.rect);
    assert!(second.iter().any(|o| o.text.as_deref() == Some("Mine")), "page 2 keeps its own text");
    // It is still in Courier there, under a new name beside page 2's own /F1.
    let lines = crate::text_lines(&doc, 1).unwrap();
    let hi_line = lines.iter().find(|l| l.text == "Hi").unwrap();
    assert_eq!(hi_line.base_font, "Courier");
    assert_eq!(lines.iter().find(|l| l.text == "Mine").unwrap().base_font, "Helvetica");
}

#[test]
fn drawn_shapes_are_ordinary_paths() {
    use crate::{NewShape, ShapeKind};
    let mut doc = doc_with("BT /F1 12 Tf 100 600 Td (Hi) Tj ET 2 0 0 2 0 0 cm");
    let base = NewShape {
        kind: ShapeKind::Rectangle,
        from: [100.0, 100.0],
        to: [200.0, 150.0],
        stroke: [1.0, 0.0, 0.0],
        fill: Some([0.0, 0.0, 1.0]),
        width: 2.0,
    };
    crate::add_shape(&mut doc, 0, &base).unwrap();
    for kind in [ShapeKind::Line, ShapeKind::Arrow, ShapeKind::Ellipse] {
        crate::add_shape(&mut doc, 0, &NewShape { kind, fill: None, from: [300.0, 300.0], to: [400.0, 380.0], ..base }).unwrap();
    }
    let paths = page_paths(&doc, 0).unwrap();
    assert_eq!(paths.len(), 5, "rectangle, line, arrow shaft and head, ellipse");
    // The unbalanced cm before them does not reach them: the rectangle is where it was drawn.
    assert!(near(paths[0].rect, [99.0, 99.0, 201.0, 151.0]), "{:?}", paths[0].rect);
    assert_eq!(paths[0].fill, Some([0.0, 0.0, 1.0]));
    assert_eq!(paths[0].stroke, Some([1.0, 0.0, 0.0]));
    assert!(near(paths[4].rect, [299.0, 299.0, 401.0, 381.0]), "the ellipse box: {:?}", paths[4].rect);
    // One opening stream, one shapes stream, whatever the count.
    let streams = crate::objects::checked_streams(&doc, 0).unwrap();
    assert_eq!(streams.len(), 3);
    let doc = reopen(&doc);
    assert_eq!(page_paths(&doc, 0).unwrap().len(), 5);
}

#[test]
fn turned_text_is_rewritten_along_its_slant() {
    // A line turned 30°, as on a stamp.
    let mut doc = doc_with("BT /F1 12 Tf 0.866 0.5 -0.5 0.866 200 300 Tm (Hello) Tj ET");
    let blocks = crate::text_blocks(&doc, 0).unwrap();
    assert_eq!(blocks.len(), 1);
    crate::rewrite_block(&mut doc, 0, 0, Some("World"), &crate::BlockStyle::default()).unwrap();
    let lines = crate::text_lines(&doc, 0).unwrap();
    assert_eq!(lines.iter().map(|l| l.text.as_str()).collect::<String>(), "World");
    assert!((lines[0].rotation() - 30.0).abs() < 0.5, "{}", lines[0].rotation());
}

#[test]
fn arabic_presentation_forms_become_letters_before_a_rewrite() {
    // ﺹﺡﺓ (presentation forms) is صحة; a shadda and Latin stay as they are.
    assert_eq!(crate::text::arabic_letters("ﺹﺡﺓّ Sihha"), "صحةّ Sihha");
    // The lam-alef ligature is two letters.
    assert_eq!(crate::text::arabic_letters("ﻻ"), "لا");
}

#[test]
fn text_and_shapes_change_their_order_and_stay_in_place() {
    // A box drawn over the first paragraph; a second paragraph in the same BT after it.
    let mut doc = doc_with("BT /F1 12 Tf 1 0 0 rg 100 600 Td (Hi) Tj 0 -100 Td (Low) Tj ET 0 0 1 rg 90 590 100 30 re f");
    let texts = |d: &Document| {
        editable_objects(d, 0).unwrap().into_iter().filter(|o| o.target.kind == ObjectKind::Text).map(|o| (o.text, o.rect)).collect::<Vec<_>>()
    };
    let before = texts(&doc);
    assert_eq!(before.len(), 2, "{before:?}");
    let hi = editable_objects(&doc, 0).unwrap().into_iter().find(|o| o.text.as_deref() == Some("Hi")).unwrap().target;
    crate::arrange_objects(&mut doc, 0, &[hi], true).unwrap();
    let after = texts(&doc);
    assert_eq!(after.len(), 2, "{after:?}");
    for (text, rect) in &before {
        let moved = after.iter().find(|(t, _)| t == text).unwrap_or_else(|| panic!("{text:?} missing: {after:?}"));
        assert!(near(moved.1, *rect), "{text:?}: {:?} vs {rect:?}", moved.1);
    }
    let c = content(&doc);
    assert!(c.rfind("(Hi)").unwrap() > c.find(" re").unwrap(), "Hi is drawn after the box: {c}");
    assert!(c.contains("1 0 0 rg"), "it keeps its colour: {c}");
    // Now the box to the front again, and back.
    let boxed = editable_objects(&doc, 0).unwrap().into_iter().find(|o| o.target.kind == ObjectKind::Path).unwrap().target;
    crate::arrange_objects(&mut doc, 0, &[boxed], true).unwrap();
    let c = content(&doc);
    assert!(c.rfind(" re").unwrap() > c.rfind("(Hi)").unwrap(), "{c}");
    let doc = reopen(&doc);
    assert_eq!(texts(&doc).len(), 2);
    let added = ObjectTarget { kind: ObjectKind::Added, index: 0 };
    let mut copy = doc.clone();
    assert!(crate::arrange_objects(&mut copy, 0, &[added], false).is_err());
}

#[test]
fn a_wrapped_list_item_hangs_under_its_text() {
    let mut doc = doc_with("BT /F1 12 Tf 100 600 Td (Hi) Tj ET");
    let style = crate::BlockStyle { width: Some(130.0), ..Default::default() };
    crate::rewrite_block(&mut doc, 0, 0, Some("1. aaaa bbbb cccc dddd eeee"), &style).unwrap();
    let lines = crate::text_lines(&doc, 0).unwrap();
    assert!(lines.len() >= 2, "{:?}", lines.iter().map(|l| &l.text).collect::<Vec<_>>());
    // Courier 12: three characters ("1. ") are 21.6 points.
    let (first, second) = (lines[0].rect[0], lines[1].rect[0]);
    assert!((second - first - 21.6).abs() < 0.5, "first at {first}, second at {second}: {:?}", lines.iter().map(|l| &l.text).collect::<Vec<_>>());
    assert!(lines.iter().all(|l| l.rect[2] <= 100.0 + 130.0 + 0.5), "every line stays in the box");
    // A paragraph that is not a list wraps flush.
    let mut doc = doc_with("BT /F1 12 Tf 100 600 Td (Hi) Tj ET");
    crate::rewrite_block(&mut doc, 0, 0, Some("aaaa bbbb cccc dddd eeee ffff"), &style).unwrap();
    let lines = crate::text_lines(&doc, 0).unwrap();
    assert!((lines[1].rect[0] - lines[0].rect[0]).abs() < 0.5);
    assert_eq!(crate::text::list_mark("١. بند"), Some("١. ".len()));
    assert_eq!(crate::text::list_mark("-5 degrees"), None);
}

#[test]
fn a_wrapped_list_item_with_two_colours_hangs_too() {
    let mut doc = doc_with("BT /F1 12 Tf 100 600 Td (Hi) Tj ET");
    let style = crate::BlockStyle {
        width: Some(130.0),
        ranges: vec![crate::RangeStyle {
            range: 3..7,
            family: None,
            resource: None,
            size: None,
            color: Some([1.0, 0.0, 0.0]),
            underline: None,
            char_spacing: None,
            scale: None,
        }],
        ..Default::default()
    };
    crate::rewrite_block(&mut doc, 0, 0, Some("1. aaaa bbbb cccc dddd eeee"), &style).unwrap();
    let mut rows: Vec<[f64; 4]> = crate::text_lines(&doc, 0).unwrap().iter().map(|l| l.rect).collect();
    rows.sort_by(|a, b| b[1].total_cmp(&a[1]).then(a[0].total_cmp(&b[0])));
    let top = rows[0][1];
    let first = rows.iter().filter(|r| (r[1] - top).abs() < 1.0).map(|r| r[0]).fold(f64::MAX, f64::min);
    let next = rows.iter().filter(|r| r[1] < top - 1.0).map(|r| r[0]).fold(f64::MAX, f64::min);
    assert!((next - first - 21.6).abs() < 0.5, "first row at {first}, next at {next}: {rows:?}");
}

#[test]
fn part_of_turned_text_takes_its_own_colour_and_stays_on_the_slant() {
    let mut doc = doc_with("BT /F1 12 Tf 0.866 0.5 -0.5 0.866 200 300 Tm (Hello World) Tj ET");
    let before = crate::text_lines(&doc, 0).unwrap();
    let start = before[0].frame_origin();
    let style = crate::BlockStyle {
        ranges: vec![crate::RangeStyle {
            range: 6..11,
            family: None,
            resource: None,
            size: None,
            color: Some([1.0, 0.0, 0.0]),
            underline: None,
            char_spacing: None,
            scale: None,
        }],
        ..Default::default()
    };
    crate::rewrite_block(&mut doc, 0, 0, Some("Hello World"), &style).unwrap();
    let lines = crate::text_lines(&doc, 0).unwrap();
    assert_eq!(lines.iter().map(|l| l.text.trim()).filter(|t| !t.is_empty()).collect::<Vec<_>>().join(" "), "Hello World");
    for l in &lines {
        assert!((l.rotation() - 30.0).abs() < 0.5, "{} at {}", l.text, l.rotation());
        // On the same baseline as before, along the slant.
        assert!((l.frame_origin().1 - start.1).abs() < 0.5, "{} across {} vs {}", l.text, l.frame_origin().1, start.1);
    }
    let world = lines.iter().find(|l| l.text.contains("World")).unwrap();
    assert_eq!(world.color, [1.0, 0.0, 0.0]);
    assert!(world.frame_origin().0 > start.0 + 30.0, "World follows Hello along the slant");
    let hello = lines.iter().find(|l| l.text.contains("Hello")).unwrap();
    assert!((hello.frame_origin().0 - start.0).abs() < 0.5, "Hello starts where it did");
}

#[test]
fn a_connector_stays_joined_when_its_box_moves() {
    // Two boxes on one row: 100–150 and 300–350, both 100–150 high.
    let mut doc = doc_with("0 0 1 rg 100 100 50 50 re f 1 0 0 rg 300 100 50 50 re f");
    crate::add_connector(&mut doc, 0, [125.0, 125.0], [325.0, 125.0], [0.0, 0.0, 0.0], 1.0, true).unwrap();
    let line = |d: &Document| page_paths(d, 0).unwrap().into_iter().filter(|p| p.stroked && !p.filled).map(|p| p.rect).collect::<Vec<_>>();
    let first = line(&doc);
    assert_eq!(first.len(), 1, "one connector line: {first:?}");
    assert!(
        (first[0][0] - 150.0).abs() < 1.5 && (first[0][2] > 285.0 && first[0][2] <= 300.5),
        "from the first box's edge to the second's: {first:?}"
    );
    // Move the second box up by 100: the connector follows.
    let target =
        editable_objects(&doc, 0).unwrap().into_iter().find(|o| o.target.kind == ObjectKind::Path && (o.rect[0] - 300.0).abs() < 1.0).unwrap().target;
    crate::connected(&mut doc, 0, |d| move_objects(d, 0, &[target], [0.0, 100.0])).unwrap();
    let moved = line(&doc);
    assert_eq!(moved.len(), 1, "{moved:?}");
    assert!(moved[0][3] > 190.0, "the line now rises to the moved box: {moved:?}");
    let doc = reopen(&doc);
    assert_eq!(line(&doc).len(), 1);
    // Starting off any object is refused.
    let mut copy = doc.clone();
    assert!(crate::add_connector(&mut copy, 0, [10.0, 10.0], [325.0, 225.0], [0.0; 3], 1.0, false).is_err());
}

#[test]
fn rows_that_were_their_own_lines_take_a_small_growth_without_wrapping() {
    // Two rows, each its own line (a caption over a row of icons, say).
    let two = "BT /F1 12 Tf 14 TL 100 600 Td (Sun 8 rays) Tj T* (icons) Tj ET";
    let rows = |d: &Document| crate::text_blocks(d, 0).unwrap()[0].rows.len();
    let mut doc = doc_with(two);
    assert_eq!(rows(&doc), 2);
    crate::rewrite_block(&mut doc, 0, 0, Some("Sun 10 rays\nicons"), &crate::BlockStyle::default()).unwrap();
    assert_eq!(rows(&doc), 2, "one more digit fits: {:?}", crate::text_blocks(&doc, 0).unwrap()[0].editor_text);
    let mut doc = doc_with(two);
    crate::rewrite_block(&mut doc, 0, 0, Some("Sun 8 rays and a great many more\nicons"), &crate::BlockStyle::default()).unwrap();
    assert!(rows(&doc) > 2, "a real growth still wraps: {:?}", crate::text_blocks(&doc, 0).unwrap()[0].editor_text);
}

#[test]
fn objects_are_put_on_a_new_layer() {
    let mut doc = doc_with("BT /F1 12 Tf 100 600 Td (Hi) Tj 0 -100 Td (Low) Tj ET 0 0 1 rg 90 590 100 30 re f");
    let before = editable_objects(&doc, 0).unwrap();
    let layer = crate::add_layer(&mut doc, "ملاحظات").unwrap();
    let hi = before.iter().find(|o| o.text.as_deref() == Some("Hi")).unwrap().target;
    let boxed = before.iter().find(|o| o.target.kind == ObjectKind::Path).unwrap().target;
    crate::put_on_layer(&mut doc, 0, &[hi, boxed], layer).unwrap();
    let c = content(&doc);
    assert_eq!(c.matches("/OC /PCLayer1 BDC").count(), 2, "{c}");
    assert_eq!(c.matches("EMC").count(), 2, "{c}");
    let after = editable_objects(&doc, 0).unwrap();
    assert_eq!(after.len(), before.len());
    for (a, b) in before.iter().zip(&after) {
        assert!(near(a.rect, b.rect), "{a:?} vs {b:?}");
    }
    crate::rename_layer(&mut doc, layer, "Notes").unwrap();
    let doc = reopen(&doc);
    let root = doc.trailer().get(b"Root").and_then(documental_cos::Object::as_ref).unwrap();
    let props = doc.get(root).as_dict().unwrap().get(b"OCProperties").cloned().unwrap();
    let props = doc.resolve(&props).as_dict().cloned().unwrap();
    let groups = doc.resolve(props.get(b"OCGs").unwrap()).as_array().cloned().unwrap();
    assert_eq!(groups.len(), 1);
    let group = doc.resolve(&groups[0]).as_dict().cloned().unwrap();
    assert_eq!(group.get(b"Name").and_then(|n| n.as_string()).map(|s| s.to_text()).as_deref(), Some("Notes"));
}
