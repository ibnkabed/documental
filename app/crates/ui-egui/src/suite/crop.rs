//! Crop a picture by hand: drag a frame over what should stay.

use egui::{Color32, Pos2, Rect, Sense, Stroke, TextureHandle, vec2};
use serde_json::json;

use super::view::{fit, head, large};
use super::{Window, erase};
use crate::{DocumentalApp, widgets};

pub(crate) struct CropWindow {
    file: String,
    shown: Option<TextureHandle>,
    /// The picture's own size in pixels.
    size: egui::Vec2,
    /// The frame's two corners, as shares of the picture.
    frame: Option<(Pos2, Pos2)>,
    /// Width over height the frame keeps; 0 for any.
    shape: usize,
    wrong: String,
}

const SHAPES: [(&str, f32); 6] = [("Free", 0.0), ("1:1", 1.0), ("4:3", 4.0 / 3.0), ("3:4", 0.75), ("16:9", 16.0 / 9.0), ("9:16", 9.0 / 16.0)];

/// The frame from where the drag began to where it is, kept to `ratio` (width over height, in the
/// picture's own pixels) when it is not 0, and inside the picture. All in shares of the picture.
fn framed(from: Pos2, to: Pos2, ratio: f32, size: egui::Vec2) -> (Pos2, Pos2) {
    let inside = |p: Pos2| egui::pos2(p.x.clamp(0.0, 1.0), p.y.clamp(0.0, 1.0));
    let (from, mut to) = (inside(from), inside(to));
    if ratio > 0.0 && size.x > 0.0 && size.y > 0.0 {
        // In pixels the frame is w by w / ratio; in shares its height is that over the picture's.
        let mut w = (to.x - from.x).abs();
        let mut h = w * size.x / ratio / size.y;
        let room_x = if to.x >= from.x { 1.0 - from.x } else { from.x };
        let room_y = if to.y >= from.y { 1.0 - from.y } else { from.y };
        let k = (room_x / w.max(1e-6)).min(room_y / h.max(1e-6)).min(1.0);
        w *= k;
        h *= k;
        to = egui::pos2(from.x + w.copysign(to.x - from.x), from.y + h.copysign(to.y - from.y));
    }
    (from, to)
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: CropWindow) -> Option<CropWindow> {
    let (mut closed, mut go) = (false, false);
    let modal = super::view::window(ctx, "suite-crop", |ui| {
        let room = large(ctx);
        ui.set_width(room.x);
        closed = head(ui, crate::tl!("Crop a picture"));
        ui.horizontal(|ui| {
            ui.label(crate::tl!("Drag a frame around what stays. Shape:"));
            for (i, (name, _)) in SHAPES.iter().enumerate() {
                if ui.selectable_label(w.shape == i, *name).clicked() {
                    w.shape = i;
                    w.frame = None;
                }
            }
        });
        ui.add_space(6.0);
        let (area, resp) = ui.allocate_exact_size(vec2(room.x, room.y - 130.0), Sense::click_and_drag());
        let at = fit(area, w.size);
        match &w.shown {
            None => {
                ui.put(area, egui::Spinner::new());
            }
            Some(shown) => {
                ui.painter().image(shown.id(), at, Rect::from_min_max(Pos2::ZERO, egui::pos2(1.0, 1.0)), Color32::WHITE);
                let share = |p: Pos2| egui::pos2((p.x - at.left()) / at.width().max(1.0), (p.y - at.top()) / at.height().max(1.0));
                if let Some(p) = resp.interact_pointer_pos() {
                    if resp.drag_started() {
                        w.frame = Some((share(p), share(p)));
                    } else if resp.dragged()
                        && let Some((from, _)) = w.frame
                    {
                        w.frame = Some(framed(from, share(p), SHAPES.get(w.shape).map_or(0.0, |s| s.1), w.size));
                    }
                }
                if let Some((a, b)) = w.frame {
                    let seen = |p: Pos2| egui::pos2(at.left() + p.x * at.width(), at.top() + p.y * at.height());
                    let kept = Rect::from_two_pos(seen(a), seen(b));
                    let painter = ui.painter().with_clip_rect(at);
                    let shade = Color32::from_black_alpha(140);
                    // What goes is darkened: the four bands around the frame.
                    painter.rect_filled(Rect::from_min_max(at.min, egui::pos2(at.right(), kept.top())), 0.0, shade);
                    painter.rect_filled(Rect::from_min_max(egui::pos2(at.left(), kept.bottom()), at.max), 0.0, shade);
                    painter.rect_filled(Rect::from_min_max(egui::pos2(at.left(), kept.top()), egui::pos2(kept.left(), kept.bottom())), 0.0, shade);
                    painter.rect_filled(Rect::from_min_max(egui::pos2(kept.right(), kept.top()), egui::pos2(at.right(), kept.bottom())), 0.0, shade);
                    painter.rect_stroke(kept, 0.0, Stroke::new(1.5, Color32::WHITE), egui::StrokeKind::Inside);
                }
            }
        }
        ui.add_space(8.0);
        ui.horizontal(|ui| {
            go = widgets::pill_button(ui, crate::tl!("Crop"), true).clicked();
            let size = w.frame.map(|(a, b)| ((a.x - b.x).abs() * w.size.x, (a.y - b.y).abs() * w.size.y));
            let said = match (&w.wrong, size) {
                (wrong, _) if !wrong.is_empty() => wrong.clone(),
                (_, Some((x, y))) => crate::say!("{value} × {value2} pixels. A new file is saved beside the picture", value = x.round(), value2 = y.round()),
                _ => crate::tl!("A new file is saved beside the picture; the original stays as it is").to_string(),
            };
            ui.label(egui::RichText::new(said).weak());
        });
    });
    if closed || modal.should_close() {
        return None;
    }
    if go {
        let Some((a, b)) = w.frame.filter(|(a, b)| (a.x - b.x).abs() * w.size.x >= 4.0 && (a.y - b.y).abs() * w.size.y >= 4.0) else {
            w.wrong = crate::tl!("Drag a frame around what stays first").into();
            return Some(w);
        };
        let argv = ["crop".to_string(), format!("--box={:.5},{:.5},{:.5},{:.5}", a.x, a.y, b.x, b.y), w.file.clone()];
        app.suite_make(crate::tl!("Crop picture"), &w.file, "run", json!({ "module": "image_tools", "argv": argv }));
        return None;
    }
    Some(w)
}

impl DocumentalApp {
    pub(crate) fn open_crop(&mut self, file: &str) {
        self.suite.window =
            Some(Window::Crop(CropWindow { file: file.into(), shown: None, size: vec2(1.0, 1.0), frame: None, shape: 0, wrong: String::new() }));
        erase::load(self, file, |app, got| match (got, &mut app.suite.window) {
            (Ok((shown, size)), Some(Window::Crop(w))) => {
                w.shown = Some(shown);
                w.size = size;
            }
            (Err(e), _) => {
                app.suite.window = None;
                app.notify(crate::say!("Could not open the picture: {e}", e = e));
            }
            _ => {}
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_frame_keeps_its_shape_and_stays_in_the_picture() {
        let size = vec2(400.0, 200.0);
        let (a, b) = framed(egui::pos2(0.1, 0.1), egui::pos2(0.4, 0.9), 1.0, size);
        // A square of 120 pixels: 0.3 of the width, 0.6 of the height.
        assert!((b.x - a.x - 0.3).abs() < 1e-4 && (b.y - a.y - 0.6).abs() < 1e-4, "{a:?} {b:?}");
        let (a, b) = framed(egui::pos2(0.5, 0.5), egui::pos2(1.4, 0.6), 1.0, size);
        assert!(b.x <= 1.0 && b.y <= 1.0 && ((b.x - a.x) * 400.0 - (b.y - a.y) * 200.0).abs() < 1e-2, "{a:?} {b:?}");
        let (a, b) = framed(egui::pos2(0.5, 0.5), egui::pos2(0.2, 0.1), 0.0, size);
        assert_eq!((a, b), (egui::pos2(0.5, 0.5), egui::pos2(0.2, 0.1)));
    }
}
