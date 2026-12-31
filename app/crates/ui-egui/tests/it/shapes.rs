//! Lines and shapes in Edit text & images through the real shell.
use documental_engine::{EditableObject, ObjectKind};
use documental_ui_egui::DocumentalApp;
use egui::{Key, Modifiers, Pos2};
use egui_kittest::Harness;
use egui_kittest::kittest::Queryable;

/// A 400×500 page: a blue filled box (50–150 × 300–360) and a red frame (220–320 × 300–360).
fn fixture() -> Vec<u8> {
    let body = "0.1 0.4 0.9 rg 50 300 100 60 re f 0.8 0 0 RG 3 w 220 300 100 60 re S";
    let objects = [
        "<< /Type /Catalog /Pages 2 0 R >>".to_string(),
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>".into(),
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 500] /Contents 4 0 R >>".into(),
        format!("<< /Length {} >>\nstream\n{body}\nendstream", body.len()),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offsets = Vec::new();
    for (i, object) in objects.iter().enumerate() {
        offsets.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n{object}\nendobj\n", i + 1).as_bytes());
    }
    let xref = out.len();
    out.extend_from_slice(format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).as_bytes());
    for offset in offsets {
        out.extend_from_slice(format!("{offset:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(format!("trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n", objects.len() + 1).as_bytes());
    out
}

fn harness() -> Harness<'static, DocumentalApp> {
    let mut h = Harness::builder().with_size(egui::vec2(1400.0, 900.0)).build_eframe(move |_cc| {
        let mut app = DocumentalApp::new();
        app.session = documental_engine::Session::new().with_clock(|| 1_700_000_000);
        app.set_option("language", "en").unwrap();
        app.open_bytes("shapes.pdf", None, fixture()).unwrap();
        app.set_option("zoom", "100").unwrap();
        assert!(app.execute("edit.edit_text"));
        app
    });
    crate::support::settle(&mut h);
    h
}

/// A point given in page points from the top-left corner.
fn at(h: &Harness<'static, DocumentalApp>, x: f32, y: f32) -> Pos2 {
    let r = h.state().views[0].page_screen_rect(0).unwrap();
    r.min + egui::vec2(x, y) * (r.width() / 400.0)
}
fn paths(h: &Harness<'static, DocumentalApp>) -> Vec<EditableObject> {
    let app = h.state();
    app.session.get(app.views[0].id).unwrap().editable_objects(0).unwrap().into_iter().filter(|o| o.target.kind == ObjectKind::Path).collect()
}
fn undo_label(h: &Harness<'static, DocumentalApp>) -> Option<String> {
    let app = h.state();
    app.session.get(app.views[0].id).unwrap().can_undo().map(str::to_string)
}
fn click(h: &mut Harness<'static, DocumentalApp>, p: Pos2) {
    h.hover_at(p);
    h.run_steps(2);
    for pressed in [true, false] {
        h.event(egui::Event::PointerButton { pos: p, button: egui::PointerButton::Primary, pressed, modifiers: Modifiers::NONE });
    }
    h.run_steps(4);
}
fn drag(h: &mut Harness<'static, DocumentalApp>, a: Pos2, b: Pos2) {
    h.hover_at(a);
    h.run_steps(2);
    h.drag_at(a);
    h.run_steps(2);
    h.hover_at(b);
    h.run_steps(2);
    h.drop_at(b);
    h.run_steps(4);
}

#[test]
fn a_shape_is_selected_by_a_click_and_moved_by_a_drag() {
    let mut h = harness();
    let before = paths(&h);
    assert_eq!(before.len(), 2);
    let p = at(&h, 100.0, 170.0);
    click(&mut h, p);
    let (a, b) = (at(&h, 100.0, 170.0), at(&h, 130.0, 190.0));
    drag(&mut h, a, b);
    let after = paths(&h);
    assert!((after[0].rect[0] - before[0].rect[0] - 30.0).abs() < 0.01, "{:?} -> {:?}", before[0], after[0]);
    assert!((after[0].rect[1] - before[0].rect[1] + 20.0).abs() < 0.01);
    assert_eq!(after[1].rect, before[1].rect, "the frame stays");
    assert_eq!(undo_label(&h).as_deref(), Some("Move object"));
}

#[test]
fn a_frame_is_taken_by_its_outline_not_its_inside() {
    let mut h = harness();
    let before = paths(&h);
    // Inside the frame: an area press, nothing moves.
    let (a, b) = (at(&h, 270.0, 170.0), at(&h, 280.0, 175.0));
    drag(&mut h, a, b);
    assert_eq!(paths(&h), before);
    assert_eq!(undo_label(&h), None);
    // On its top edge, away from the handles: it is selected, and the drag moves it.
    let edge = at(&h, 245.0, 140.0);
    click(&mut h, edge);
    let (a, b) = (at(&h, 245.0, 140.0), at(&h, 265.0, 140.0));
    drag(&mut h, a, b);
    let after = paths(&h);
    assert!((after[1].rect[0] - before[1].rect[0] - 20.0).abs() < 0.01, "{:?}", after[1]);
    assert!((after[1].rect[2] - before[1].rect[2] - 20.0).abs() < 0.01, "moved, not resized: {:?}", after[1]);
}

#[test]
fn a_corner_handle_resizes_a_selected_shape() {
    let mut h = harness();
    let before = paths(&h)[0].rect;
    let p = at(&h, 100.0, 170.0);
    click(&mut h, p);
    // Bottom-right handle (user x max, y min) → right and down by 40 and 30 points.
    let corner = at(&h, before[2] as f32, 500.0 - before[1] as f32);
    let to = corner + (at(&h, 40.0, 30.0) - at(&h, 0.0, 0.0));
    drag(&mut h, corner, to);
    let after = paths(&h)[0].rect;
    assert_eq!(undo_label(&h).as_deref(), Some("Resize shape"));
    assert!((after[2] - before[2] - 40.0).abs() < 0.6, "{before:?} -> {after:?}");
    assert!((after[1] - before[1] + 30.0).abs() < 0.6, "{before:?} -> {after:?}");
    assert!((after[0] - before[0]).abs() < 0.6 && (after[3] - before[3]).abs() < 0.6, "the opposite corner stays: {after:?}");
}

#[test]
fn delete_removes_a_selected_shape() {
    let mut h = harness();
    let p = at(&h, 100.0, 170.0);
    click(&mut h, p);
    h.key_press(Key::Delete);
    h.run_steps(4);
    assert_eq!(paths(&h).len(), 1);
    assert_eq!(undo_label(&h).as_deref(), Some("Delete shape"));
}

#[test]
fn the_bar_aligns_two_shapes_to_the_left() {
    let mut h = harness();
    // Select both with Shift-clicks: the box by its inside, the frame by its top edge.
    let (a, b) = (at(&h, 100.0, 170.0), at(&h, 245.0, 140.0));
    click(&mut h, a);
    h.hover_at(b);
    h.run_steps(2);
    for pressed in [true, false] {
        h.event_modifiers(
            egui::Event::PointerButton { pos: b, button: egui::PointerButton::Primary, pressed, modifiers: Modifiers::SHIFT },
            Modifiers::SHIFT,
        );
    }
    h.run_steps(4);
    h.get_by_label("2 objects selected");
    h.get_by_label("Align left").click();
    h.run_steps(6);
    let after = paths(&h);
    assert!((after[0].rect[0] - after[1].rect[0]).abs() < 0.01, "{after:?}");
    assert_eq!(undo_label(&h).as_deref(), Some("Align objects"));
}

#[test]
fn a_rectangle_is_drawn_by_dragging_after_choosing_it() {
    let mut h = harness();
    assert!(h.state_mut().execute("edit.draw_rect"));
    h.run_steps(2);
    let (a, b) = (at(&h, 60.0, 400.0), at(&h, 160.0, 460.0));
    drag(&mut h, a, b);
    let after = paths(&h);
    assert_eq!(after.len(), 3, "{after:?}");
    let r = after[2].rect;
    // Displayed 60–160 × 400–460 from the top of a 500-point page: user 60–160 × 40–100.
    assert!((r[0] - 59.25).abs() < 0.6 && (r[2] - 160.75).abs() < 0.6, "{r:?}");
    assert!((r[1] - 39.25).abs() < 0.6 && (r[3] - 100.75).abs() < 0.6, "{r:?}");
    assert_eq!(undo_label(&h).as_deref(), Some("Draw shape"));
}

/// Shapes ▸ Connector joins two objects with a line that follows
/// them, as in LibreOffice Draw.
#[test]
fn a_connector_is_drawn_between_two_shapes_and_follows_a_moved_one() {
    let mut h = harness();
    assert!(h.state_mut().execute("edit.draw_connector"));
    h.run_steps(2);
    // From inside the blue box to inside the red frame (displayed 140–200 from the top).
    let (a, b) = (at(&h, 100.0, 170.0), at(&h, 270.0, 170.0));
    drag(&mut h, a, b);
    let after = paths(&h);
    assert_eq!(after.len(), 4, "the two shapes, the connector line and its head: {after:?}");
    assert_eq!(undo_label(&h).as_deref(), Some("Draw shape"));
    let line = |h: &Harness<'static, DocumentalApp>| {
        let all = paths(h);
        all.iter()
            .find(|p| p.content_type == "line" && p.rect[0] > 140.0 && p.rect[2] < 230.0)
            .unwrap_or_else(|| panic!("the connector line: {all:?}"))
            .rect
    };
    let before = line(&h);
    assert!(before[0] >= 149.0 && before[2] <= 221.0, "between the two boxes: {before:?}");
    // Drag the blue box down 80 points: the connector now slopes to it.
    let p = at(&h, 100.0, 170.0);
    click(&mut h, p);
    let (a, b) = (at(&h, 100.0, 170.0), at(&h, 100.0, 250.0));
    drag(&mut h, a, b);
    let moved = line(&h);
    assert!(moved[1] < before[1] - 20.0, "the line reaches down to the moved box: {before:?} → {moved:?}");
}
