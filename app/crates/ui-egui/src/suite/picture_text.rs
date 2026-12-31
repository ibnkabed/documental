//! Change words written in a picture: choose a line, write the new words, see them in place, save.

use egui::{Color32, Pos2, Rect, Sense, Stroke, StrokeKind, TextureHandle, vec2};
use serde_json::{Value, json};

use super::erase::load;
use super::view::{fit, head, large, texture};
use super::{Window, text};
use crate::theme::{self, Tokens};
use crate::{DocumentalApp, widgets};

struct Line {
    text: String,
    area: [f64; 4],
}

/// The line being changed.
struct Change {
    line: usize,
    new: String,
    faces: Vec<Value>,
    face: usize,
    colour: Color32,
    size: f64,
    /// The typeface is the print's own, not only near it.
    same: bool,
    ready: bool,
    preview: Option<TextureHandle>,
    waiting: bool,
    /// What the preview was made from; made again when it no longer holds.
    made_of: String,
    wrong: String,
}

pub(crate) struct TextWindow {
    file: String,
    shown: Option<TextureHandle>,
    size: egui::Vec2,
    lines: Option<Vec<Line>>,
    change: Option<Change>,
    wrong: String,
}

impl Change {
    fn face(&self) -> Value {
        let mut face = self.faces.get(self.face).cloned().unwrap_or(Value::Null);
        if let Some(f) = face.as_object_mut() {
            f.insert("size".into(), json!(self.size));
        }
        face
    }

    fn args(&self, w: &TextWindow) -> Option<Value> {
        let line = w.lines.as_ref()?.get(self.line)?;
        let [r, g, b, _] = self.colour.to_array();
        Some(json!({ "file": w.file, "box": line.area, "text": line.text, "new": self.new, "face": self.face(),
            "colour": format!("#{r:02x}{g:02x}{b:02x}"), "size": self.size }))
    }
}

fn window(app: &mut DocumentalApp) -> Option<&mut TextWindow> {
    match &mut app.suite.window {
        Some(Window::PictureText(w)) => Some(w),
        _ => None,
    }
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: TextWindow) -> Option<TextWindow> {
    let t = Tokens::get(ctx);
    let (mut closed, mut preview, mut save, mut picked) = (false, false, false, None);
    let modal = super::view::window(ctx, "suite-picture-text", |ui| {
        let room = large(ctx);
        ui.set_width(room.x);
        closed = head(ui, crate::tl!("Edit text in a picture"));
        let said = match (&w.lines, &w.change) {
            _ if !w.wrong.is_empty() => w.wrong.as_str(),
            (None, _) => crate::tl!("Reading the text in the picture…"),
            (Some(l), _) if l.is_empty() => crate::tl!("No readable text was found in the picture"),
            (Some(_), None) => crate::tl!("Click the line you want to change"),
            (Some(_), Some(c)) if !c.ready => crate::tl!("Looking for the font nearest to the picture's…"),
            (Some(_), Some(c)) if c.same => crate::tl!("Found the picture's own font"),
            (Some(_), Some(_)) => crate::tl!("The exact font was not found; these are the nearest. Choose one, then preview"),
        };
        ui.label(egui::RichText::new(said).color(t.text_muted));
        ui.add_space(6.0);
        let side = 330.0;
        ui.horizontal_top(|ui| {
            let (area, resp) = ui.allocate_exact_size(vec2(room.x - side - 16.0, room.y - 90.0), Sense::click());
            let at = fit(area, w.size);
            let whole = Rect::from_min_max(Pos2::ZERO, egui::pos2(1.0, 1.0));
            let Some(shown) = &w.shown else {
                ui.put(area, egui::Spinner::new());
                return;
            };
            let seen = w.change.as_ref().and_then(|c| c.preview.as_ref()).unwrap_or(shown);
            ui.painter().image(seen.id(), at, whole, Color32::WHITE);
            let k = at.width() / w.size.x.max(1.0);
            for (i, line) in w.lines.iter().flatten().enumerate() {
                let [x0, y0, x1, y1] = line.area.map(|v| v as f32 * k);
                let r = Rect::from_min_max(at.min + vec2(x0, y0), at.min + vec2(x1, y1)).expand(2.0);
                let over = resp.hover_pos().is_some_and(|p| r.contains(p));
                let chosen = w.change.as_ref().is_some_and(|c| c.line == i);
                let colour = if chosen { t.accent } else { Color32::from_rgb(0x2F, 0x7D, 0xE1) };
                if chosen || over || w.change.is_none() {
                    ui.painter().rect_stroke(r, 2.0, Stroke::new(if chosen || over { 2.0 } else { 1.0 }, colour), StrokeKind::Outside);
                }
                if over {
                    ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
                    if resp.clicked() {
                        picked = Some(i);
                    }
                }
            }
            ui.vertical(|ui| {
                super::view::reading(ui, |ui| {
                    ui.set_width(side);
                    let lines = w.lines.as_deref().unwrap_or_default();
                    let Some(c) = &mut w.change else { return };
                    ui.label(egui::RichText::new(crate::tl!("Current text")).font(theme::semibold(13.0)));
                    ui.label(lines.get(c.line).map_or("", |l| l.text.as_str()));
                    ui.add_space(8.0);
                    ui.label(egui::RichText::new(crate::tl!("New text")).font(theme::semibold(13.0)));
                    ui.add(widgets::block(&mut c.new).desired_rows(2).desired_width(side));
                    if !c.ready {
                        if c.wrong.is_empty() {
                            ui.add(egui::Spinner::new());
                        } else {
                            ui.label(&c.wrong);
                        }
                        return;
                    }
                    ui.add_space(8.0);
                    ui.label(egui::RichText::new(crate::tl!("Font")).font(theme::semibold(13.0)));
                    for (i, f) in c.faces.iter().enumerate() {
                        let like = f.get("likeness").and_then(Value::as_f64).unwrap_or(0.0);
                        let bold = if f.get("bold").and_then(Value::as_bool) == Some(true) { crate::tl!(" bold") } else { "" };
                        let name = format!("{}{bold}  ({:.0}%)", text(f, "family"), like * 100.0);
                        if ui.add(crate::widgets::radio(c.face == i, name)).clicked() {
                            c.face = i;
                            c.size = f.get("size").and_then(Value::as_f64).unwrap_or(c.size);
                        }
                    }
                    ui.add_space(6.0);
                    ui.horizontal(|ui| {
                        ui.label(crate::tl!("Size"));
                        ui.add(egui::DragValue::new(&mut c.size).speed(0.2).range(3.0..=2000.0).max_decimals(1));
                        ui.label(crate::tl!("Colour"));
                        egui::color_picker::color_edit_button_srgba(ui, &mut c.colour, egui::color_picker::Alpha::Opaque);
                    });
                    ui.add_space(10.0);
                    ui.horizontal(|ui| {
                        if c.waiting {
                            ui.add(egui::Spinner::new());
                        } else {
                            preview = widgets::pill_button(ui, crate::tl!("Preview"), c.preview.is_none()).clicked();
                            save = widgets::pill_button(ui, crate::tl!("Save a new picture"), c.preview.is_some()).clicked();
                        }
                    });
                    if c.preview.is_some() && widgets::ghost_button(ui, "eye", crate::tl!("Original")).clicked() {
                        c.preview = None;
                    }
                    if !c.wrong.is_empty() {
                        ui.label(egui::RichText::new(&c.wrong).color(Color32::from_rgb(0xD0, 0x30, 0x30)));
                    }
                })
            });
        });
    });
    if closed || modal.should_close() {
        return None;
    }
    if let Some(i) = picked.filter(|i| w.change.as_ref().is_none_or(|c| c.line != *i)) {
        choose(app, &mut w, i);
    }
    if preview || save {
        let args = w.change.as_ref().and_then(|c| c.args(&w));
        if let (Some(args), Some(c)) = (args, &mut w.change) {
            c.wrong.clear();
            if save {
                app.suite_make(crate::tl!("Edit text in a picture"), &w.file, "picture_change", args);
                return None;
            }
            c.waiting = true;
            c.made_of = args.to_string();
            see(app, args);
        }
    }
    Some(w)
}

fn choose(app: &mut DocumentalApp, w: &mut TextWindow, i: usize) {
    let Some(line) = w.lines.as_ref().and_then(|l| l.get(i)) else { return };
    let args = json!({ "file": w.file, "box": line.area, "text": line.text });
    w.change = Some(Change {
        line: i,
        new: line.text.clone(),
        faces: Vec::new(),
        face: 0,
        colour: Color32::BLACK,
        size: 0.0,
        same: false,
        ready: false,
        preview: None,
        waiting: false,
        made_of: String::new(),
        wrong: String::new(),
    });
    app.suite_ask("picture_match", args, move |app, answer| {
        let Some(c) = window(app).and_then(|w| w.change.as_mut()).filter(|c| c.line == i) else { return };
        match answer {
            Ok(v) => {
                c.faces = v.get("faces").and_then(Value::as_array).cloned().unwrap_or_default();
                c.size = c.faces.first().and_then(|f| f.get("size")).and_then(Value::as_f64).unwrap_or(12.0);
                c.colour = Color32::from_hex(text(&v, "colour")).unwrap_or(Color32::BLACK);
                c.same = v.get("same").and_then(Value::as_bool).unwrap_or(false);
                c.ready = true;
            }
            Err(e) => c.wrong = e,
        }
    });
}

fn see(app: &mut DocumentalApp, mut args: Value) {
    let Some(dir) = app.suite.data() else { return };
    let out = dir.join("view").join(format!("change-{}.png", std::process::id()));
    let made_of = args.to_string();
    if let Some(a) = args.as_object_mut() {
        a.insert("out".into(), json!(out.to_string_lossy()));
    }
    app.suite_ask("picture_preview", args, move |app, answer| {
        let got = answer.and_then(|v| {
            let ctx = app.ctx.clone().ok_or("no window")?;
            let over = v.get("overflow").and_then(Value::as_bool).unwrap_or(false);
            Ok((texture(&ctx, std::path::Path::new(text(&v, "path")))?, over))
        });
        let _ = std::fs::remove_file(&out);
        let Some(c) = window(app).and_then(|w| w.change.as_mut()).filter(|c| c.made_of == made_of) else { return };
        c.waiting = false;
        match got {
            Ok((picture, over)) => {
                c.preview = Some(picture);
                if over {
                    c.wrong = crate::tl!("The new text is longer than its place and part of it leaves the picture; make it smaller or shorter").into();
                }
            }
            Err(e) => c.wrong = e,
        }
    });
}

impl DocumentalApp {
    pub(crate) fn open_picture_text(&mut self, file: &str) {
        self.suite.window = Some(Window::PictureText(TextWindow {
            file: file.into(),
            shown: None,
            size: vec2(1.0, 1.0),
            lines: None,
            change: None,
            wrong: String::new(),
        }));
        load(self, file, |app, got| match (got, window(app)) {
            (Ok((shown, size)), Some(w)) => {
                w.shown = Some(shown);
                w.size = size;
            }
            (Err(e), Some(w)) => w.wrong = e,
            _ => {}
        });
        self.suite_ask("picture_words", json!({ "file": file }), |app, answer| {
            let Some(w) = window(app) else { return };
            match answer {
                Ok(v) => {
                    w.lines = Some(
                        v.as_array()
                            .into_iter()
                            .flatten()
                            .filter_map(|l| {
                                let area: Vec<f64> = l.get("box")?.as_array()?.iter().filter_map(Value::as_f64).collect();
                                Some(Line { text: text(l, "text").to_string(), area: area.try_into().ok()? })
                            })
                            .collect(),
                    );
                }
                Err(e) => w.wrong = e,
            }
        });
    }
}
