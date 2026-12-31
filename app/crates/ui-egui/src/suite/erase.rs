//! Erase from a picture: brush over what should go, and its place is filled from around it.

use egui::{Color32, Pos2, Rect, Sense, Stroke, TextureHandle, vec2};
use serde_json::{Value, json};

use super::view::{fit, head, large, texture};
use super::{Window, text};
use crate::{DocumentalApp, widgets};

pub(crate) struct EraseWindow {
    file: String,
    shown: Option<TextureHandle>,
    /// The picture's own size in pixels.
    size: egui::Vec2,
    /// Each stroke's width and points, in the picture's pixels.
    strokes: Vec<(f32, Vec<Pos2>)>,
    /// The brush, as a share of the picture's longer side (in thousandths).
    brush: f32,
    /// Hide instead of filling: which of [`HIDE`] covers what is brushed.
    hide: Option<usize>,
    /// The faces found in the picture, in its pixels; a click on one takes it out.
    faces: Vec<Rect>,
    /// The search for faces is running.
    finding: bool,
    /// What the search found, in a line.
    said: String,
    wrong: String,
}

/// The ways to hide a part: their names and the engine's words.
const HIDE: [(&str, &str); 3] = [("Blur", "blur"), ("Mosaic", "pixel"), ("Black", "black")];

impl EraseWindow {
    /// Mark the faces the engine found, each with the hair and chin around it.
    fn found(&mut self, answer: Result<Value, String>) {
        self.finding = false;
        match answer {
            Ok(found) => {
                self.faces = found
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|face| {
                        let at = |i: usize| face.get(i).and_then(Value::as_f64).map(|v| v as f32);
                        let face = Rect::from_min_size(egui::pos2(at(0)?, at(1)?), vec2(at(2)?, at(3)?));
                        Some(face.expand2(face.size() * 0.2))
                    })
                    .collect();
                self.said = match self.faces.len() {
                    0 => crate::tl!("No face was found; brush over what you want to hide").into(),
                    n => crate::say!("Faces found: {n}. Click a mark to remove it, and brush over what was missed. Nothing is hidden until you press Hide", n = n),
                };
            }
            Err(e) => self.wrong = e,
        }
    }

    fn mask(&self) -> image::GrayImage {
        let (w, h) = (self.size.x.max(1.0) as u32, self.size.y.max(1.0) as u32);
        let mut mask = image::GrayImage::new(w, h);
        for face in &self.faces {
            let (c, r) = (face.center(), face.size() / 2.0);
            for y in face.top().max(0.0) as u32..(face.bottom().max(0.0).ceil() as u32).min(h) {
                for x in face.left().max(0.0) as u32..(face.right().max(0.0).ceil() as u32).min(w) {
                    let (dx, dy) = ((x as f32 + 0.5 - c.x) / r.x.max(0.5), (y as f32 + 0.5 - c.y) / r.y.max(0.5));
                    if dx * dx + dy * dy <= 1.0 {
                        mask.put_pixel(x, y, image::Luma([255]));
                    }
                }
            }
        }
        for (width, points) in &self.strokes {
            let r = width / 2.0;
            let mut dot = |c: Pos2| {
                let (x0, x1) = ((c.x - r).max(0.0) as u32, ((c.x + r).max(0.0) as u32).min(w - 1));
                let (y0, y1) = ((c.y - r).max(0.0) as u32, ((c.y + r).max(0.0) as u32).min(h - 1));
                for y in y0..=y1 {
                    for x in x0..=x1 {
                        if egui::pos2(x as f32 + 0.5, y as f32 + 0.5).distance(c) <= r {
                            mask.put_pixel(x, y, image::Luma([255]));
                        }
                    }
                }
            };
            if let [only] = points[..] {
                dot(only);
            }
            for pair in points.windows(2) {
                let &[a, b] = pair else { continue };
                let steps = (a.distance(b) / (r * 0.3).max(1.0)).ceil().clamp(1.0, 4000.0);
                for i in 0..=steps as u32 {
                    dot(a.lerp(b, i as f32 / steps));
                }
            }
        }
        mask
    }
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: EraseWindow) -> Option<EraseWindow> {
    let (mut closed, mut go, mut find) = (false, false, false);
    let modal = super::view::window(ctx, "suite-erase", |ui| {
        let room = large(ctx);
        ui.set_width(room.x);
        closed = head(ui, if w.hide.is_some() { crate::tl!("Hide part of a picture") } else { crate::tl!("Erase something from a picture") });
        ui.horizontal(|ui| {
            if let Some(how) = &mut w.hide {
                for (i, (name, _)) in HIDE.iter().enumerate() {
                    ui.selectable_value(how, i, *name);
                }
                let ready = w.shown.is_some() && !w.finding;
                find = ui
                    .add_enabled(ready, egui::Button::new(if w.finding { crate::tl!("Searching…") } else { crate::tl!("Find faces") }))
                    .on_hover_text(crate::tl!("Marks each face it finds without hiding it. Click a mark to remove it, and brush over what was missed"))
                    .clicked();
            }
            ui.label(if w.hide.is_some() {
                crate::tl!("Brush over what you want to hide. Brush size:")
            } else {
                crate::tl!("Brush over what you want to remove. Brush size:")
            });
            ui.add(egui::Slider::new(&mut w.brush, 4.0..=150.0).show_value(false));
            if ui.add_enabled(!w.strokes.is_empty(), egui::Button::new(crate::tl!("Undo"))).clicked()
                || ui.input_mut(|i| i.consume_key(egui::Modifiers::COMMAND, egui::Key::Z))
            {
                w.strokes.pop();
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
                let k = at.width() / w.size.x.max(1.0);
                let width = w.size.max_elem() * w.brush / 1000.0;
                let inside = |p: Pos2| egui::pos2((p.x - at.left()) / k, (p.y - at.top()) / k);
                let on_face = resp.interact_pointer_pos().filter(|_| resp.clicked()).and_then(|p| w.faces.iter().position(|f| f.contains(inside(p))));
                if let Some(at) = on_face {
                    w.faces.remove(at);
                } else if let Some(p) = resp.interact_pointer_pos() {
                    if resp.drag_started() || resp.clicked() {
                        w.strokes.push((width, vec![inside(p)]));
                    } else if resp.dragged()
                        && let Some((_, points)) = w.strokes.last_mut()
                        && points.last().is_none_or(|l| l.distance(inside(p)) * k > 1.5)
                    {
                        points.push(inside(p));
                    }
                }
                let painter = ui.painter().with_clip_rect(at);
                let paint = Color32::from_rgba_unmultiplied(229, 72, 63, 130);
                for face in &w.faces {
                    painter.add(egui::Shape::ellipse_filled(at.min + face.center().to_vec2() * k, face.size() / 2.0 * k, paint));
                }
                for (width, points) in &w.strokes {
                    let seen: Vec<Pos2> = points.iter().map(|p| at.min + p.to_vec2() * k).collect();
                    for p in [seen.first(), seen.last()].into_iter().flatten() {
                        painter.circle_filled(*p, width * k / 2.0, paint);
                    }
                    painter.add(egui::Shape::line(seen, Stroke::new(width * k, paint)));
                }
                if let Some(p) = resp.hover_pos() {
                    painter.circle_stroke(p, width * k / 2.0, Stroke::new(1.5, Color32::WHITE));
                    painter.circle_stroke(p, width * k / 2.0 + 1.5, Stroke::new(1.0, Color32::BLACK));
                }
            }
        }
        ui.add_space(8.0);
        ui.horizontal(|ui| {
            go = widgets::pill_button(ui, if w.hide.is_some() { crate::tl!("Hide") } else { crate::tl!("Erase and fill") }, true).clicked();
            ui.label(
                egui::RichText::new(if w.wrong.is_empty() && !w.said.is_empty() {
                    &w.said
                } else if w.wrong.is_empty() {
                    crate::tl!("A new file is saved beside the picture; the original stays as it is")
                } else {
                    &w.wrong
                })
                .weak(),
            );
        });
    });
    if closed || modal.should_close() {
        return None;
    }
    if find {
        w.finding = true;
        w.wrong.clear();
        let file = w.file.clone();
        app.suite_ask("faces", json!({ "file": file }), move |app, answer| {
            if let Some(Window::Erase(w)) = &mut app.suite.window
                && w.file == file
            {
                w.found(answer);
            }
        });
    }
    if go {
        if w.strokes.is_empty() && w.faces.is_empty() {
            w.wrong = crate::tl!("Brush over something first").into();
            return Some(w);
        }
        let dir = app.suite.data()?;
        let mask = dir.join("view").join(format!("mask-{}.png", std::process::id()));
        let saved =
            std::fs::create_dir_all(dir.join("view")).map_err(|e| e.to_string()).and_then(|()| w.mask().save(&mask).map_err(|e| e.to_string()));
        if let Err(e) = saved {
            w.wrong = e;
            return Some(w);
        }
        let masked = format!("--mask={}", mask.display());
        let (title, argv) = match w.hide.and_then(|i| HIDE.get(i)) {
            Some((_, how)) => (crate::tl!("Hide part of the picture"), vec!["blur".to_string(), masked, format!("--how={how}"), w.file.clone()]),
            None => (crate::tl!("Erase and fill in"), vec!["erase".to_string(), masked, w.file.clone()]),
        };
        app.suite_make(title, &w.file, "run", json!({ "module": "image_tools", "argv": argv }));
        return None;
    }
    Some(w)
}

/// A picture made ready to be drawn: its texture and its own size in pixels.
pub(super) fn load(app: &mut DocumentalApp, file: &str, then: fn(&mut DocumentalApp, Result<(TextureHandle, egui::Vec2), String>)) {
    let Some(dir) = app.suite.data() else { return };
    let out = dir.join("view").join(format!("picture-{}.png", std::process::id()));
    app.suite_ask("picture", json!({ "file": file, "out": out.to_string_lossy() }), move |app, answer| {
        let got = answer.and_then(|v| {
            let ctx = app.ctx.clone().ok_or("no window")?;
            let shown = texture(&ctx, std::path::Path::new(text(&v, "path")))?;
            let side = |k: &str| v.get(k).and_then(Value::as_f64).unwrap_or(1.0) as f32;
            Ok((shown, vec2(side("width"), side("height"))))
        });
        let _ = std::fs::remove_file(&out);
        then(app, got);
    });
}

impl DocumentalApp {
    /// Brush over a part to hide it (a face, a number): blurred, in squares or black.
    pub(crate) fn open_hide(&mut self, file: &str) {
        self.open_erase(file);
        if let Some(Window::Erase(w)) = &mut self.suite.window {
            w.hide = Some(0);
        }
    }

    pub(crate) fn open_erase(&mut self, file: &str) {
        self.suite.window = Some(Window::Erase(EraseWindow {
            file: file.into(),
            shown: None,
            size: vec2(1.0, 1.0),
            strokes: Vec::new(),
            brush: 30.0,
            hide: None,
            faces: Vec::new(),
            finding: false,
            said: String::new(),
            wrong: String::new(),
        }));
        load(self, file, |app, got| match (got, &mut app.suite.window) {
            (Ok((shown, size)), Some(Window::Erase(w))) => {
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
    fn a_stroke_covers_its_width_along_its_whole_path() {
        let w = EraseWindow {
            file: String::new(),
            shown: None,
            size: vec2(100.0, 60.0),
            strokes: vec![(10.0, vec![egui::pos2(20.0, 30.0), egui::pos2(80.0, 30.0)])],
            brush: 10.0,
            hide: None,
            faces: Vec::new(),
            finding: false,
            said: String::new(),
            wrong: String::new(),
        };
        let mask = w.mask();
        assert!((20..80).all(|x| mask.get_pixel(x, 30).0[0] == 255 && mask.get_pixel(x, 26).0[0] == 255));
        let mut faced = EraseWindow { strokes: Vec::new(), ..w };
        faced.found(Ok(json!([[40.0, 20.0, 20.0, 20.0]])));
        let marked = faced.mask();
        assert_eq!(faced.faces.len(), 1);
        assert_eq!((marked.get_pixel(50, 30).0[0], marked.get_pixel(50, 17).0[0]), (255, 255), "the face, with a margin");
        assert_eq!(marked.get_pixel(37, 17).0[0], 0, "not the corners of its box");
        assert_eq!((mask.get_pixel(50, 40).0[0], mask.get_pixel(5, 30).0[0]), (0, 0));
    }
}
