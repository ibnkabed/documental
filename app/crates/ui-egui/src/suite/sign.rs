//! My signature: the user's own signature pictures, put where they drag, or as a mark on every page.

use egui::{Color32, Pos2, Rect, Sense, Stroke, StrokeKind, TextureHandle, vec2};
use serde_json::{Value, json};

use super::Window;
use super::view::{fit, head, large, texture};
use crate::theme;
use crate::{DocumentalApp, widgets};

pub(crate) struct SignWindow {
    file: String,
    signatures: Option<Vec<(String, TextureHandle)>>,
    chosen: usize,
    /// A mark on all pages rather than a signature in one place.
    mark: bool,
    page: usize,
    pages: usize,
    shown: Option<(TextureHandle, egui::Vec2)>,
    /// Where the signature goes, as shares of the page.
    area: Option<Rect>,
    from: Pos2,
    width: f32,
    opacity: f32,
    which: String,
    wrong: String,
}

fn window(app: &mut DocumentalApp) -> Option<&mut SignWindow> {
    match &mut app.suite.window {
        Some(Window::Sign(w)) => Some(w),
        _ => None,
    }
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: SignWindow) -> Option<SignWindow> {
    let (mut closed, mut go, mut add, mut turn) = (false, false, false, None);
    let modal = super::view::window(ctx, "suite-sign", |ui| {
        let room = large(ctx);
        ui.set_width(room.x);
        closed = head(ui, crate::tl!("My signature"));
        ui.horizontal_top(|ui| {
            let side = 330.0;
            let (area, resp) = ui.allocate_exact_size(vec2(room.x - side - 16.0, room.y - 60.0), Sense::click_and_drag());
            ui.painter().rect_filled(area, 6.0, Color32::from_gray(70));
            if let Some((shown, size)) = &w.shown {
                let whole = Rect::from_min_max(Pos2::ZERO, egui::pos2(1.0, 1.0));
                let at = fit(area.shrink(10.0), *size);
                ui.painter().image(shown.id(), at, whole, Color32::WHITE);
                let share = |p: Pos2| egui::pos2(((p.x - at.left()) / at.width()).clamp(0.0, 1.0), ((p.y - at.top()) / at.height()).clamp(0.0, 1.0));
                if !w.mark
                    && let Some(p) = resp.interact_pointer_pos()
                {
                    if resp.drag_started() {
                        w.from = share(p);
                    }
                    if resp.dragged() {
                        w.area = Some(Rect::from_two_pos(w.from, share(p)));
                    }
                }
                let signature = w.signatures.iter().flatten().nth(w.chosen);
                let place = if w.mark {
                    signature.map(|(_, s)| {
                        let s = s.size_vec2();
                        let mut wide = vec2(at.width() * w.width / 100.0, at.width() * w.width / 100.0 * s.y / s.x.max(1.0));
                        if wide.y > at.height() * 0.9 {
                            wide *= at.height() * 0.9 / wide.y;
                        }
                        Rect::from_center_size(at.center(), wide)
                    })
                } else {
                    w.area.map(|a| {
                        let r = Rect::from_min_max(at.lerp_inside(a.min.to_vec2()), at.lerp_inside(a.max.to_vec2()));
                        ui.painter().rect_stroke(r, 0.0, Stroke::new(1.0, Color32::from_rgb(229, 72, 63)), StrokeKind::Outside);
                        signature.map_or(r, |(_, s)| fit(r, s.size_vec2()))
                    })
                };
                if let (Some(place), Some((_, s))) = (place, signature) {
                    let seen = if w.mark { w.opacity / 100.0 } else { 1.0 };
                    ui.painter().with_clip_rect(at).image(s.id(), place, whole, Color32::WHITE.gamma_multiply(seen));
                }
            } else {
                ui.put(area, egui::Spinner::new());
            }
            ui.vertical(|ui| {
                super::view::reading(ui, |ui| {
                    ui.set_width(side);
                    ui.label(egui::RichText::new(crate::tl!("1. Choose a signature")).font(theme::semibold(13.5)));
                    match &w.signatures {
                        None => {
                            ui.add(egui::Spinner::new());
                        }
                        Some(list) if list.is_empty() => {
                            ui.label(crate::tl!("No signature yet. Add a picture of yours: ink on white paper, or a PNG with no background"));
                        }
                        Some(list) => {
                            egui::ScrollArea::vertical().max_height((room.y - 400.0).max(110.0)).show(ui, |ui| {
                                ui.horizontal_wrapped(|ui| {
                                    for (i, (path, s)) in list.iter().enumerate() {
                                        let (r, resp) = ui.allocate_exact_size(vec2(96.0, 66.0), Sense::click());
                                        let stroke = if w.chosen == i {
                                            Stroke::new(2.0, Color32::from_rgb(229, 72, 63))
                                        } else {
                                            Stroke::new(1.0, Color32::GRAY)
                                        };
                                        ui.painter().rect(r, 4.0, Color32::WHITE, stroke, StrokeKind::Inside);
                                        let whole = Rect::from_min_max(Pos2::ZERO, egui::pos2(1.0, 1.0));
                                        ui.painter().image(s.id(), fit(r.shrink(5.0), s.size_vec2()), whole, Color32::WHITE);
                                        if resp.on_hover_text(super::file_name(path)).clicked() {
                                            w.chosen = i;
                                        }
                                    }
                                });
                            });
                        }
                    }
                    add = widgets::pill_button(ui, crate::tl!("Add a signature picture…"), false).clicked();
                    ui.add_space(8.0);
                    ui.label(egui::RichText::new(crate::tl!("2. How to place it")).font(theme::semibold(13.5)));
                    crate::widgets::radio_value(ui, &mut w.mark, false, crate::tl!("A signature where I choose"));
                    crate::widgets::radio_value(ui, &mut w.mark, true, crate::tl!("A mark on every page"));
                    ui.add_space(6.0);
                    if w.mark {
                        ui.label(crate::tl!("Mark size, of the page width"));
                        ui.add(egui::Slider::new(&mut w.width, 10.0..=100.0).suffix("%").max_decimals(0));
                        ui.label(crate::tl!("Mark strength"));
                        ui.add(egui::Slider::new(&mut w.opacity, 5.0..=100.0).suffix("%").max_decimals(0));
                        ui.label(crate::tl!("Its pages (empty = all, e.g. 1-3,5)"));
                        ui.add(widgets::line(&mut w.which));
                    } else {
                        let mut page = w.page;
                        ui.horizontal(|ui| {
                            ui.label(crate::tl!("Page"));
                            ui.add(egui::DragValue::new(&mut page).range(1..=w.pages.max(1)));
                            ui.label(crate::say!("of {value}", value = w.pages));
                        });
                        if page != w.page {
                            turn = Some(page);
                        }
                        ui.label(crate::tl!("Drag a rectangle on the page where the signature goes."));
                    }
                    ui.add_space(12.0);
                    go = widgets::pill_button(ui, if w.mark { crate::tl!("Place the mark") } else { crate::tl!("Sign") }, true).clicked();
                    ui.label(&w.wrong);
                })
            });
        });
    });
    if closed || modal.should_close() {
        return None;
    }
    if add {
        let kinds = ["png", "jpg", "jpeg", "webp"];
        app.ask(crate::pickers::Ask::Files(rfd::AsyncFileDialog::new().add_filter(crate::tl!("Pictures"), &kinds)), None, |app, files| {
            for f in files {
                app.suite_ask("add_signature", json!({ "file": f.to_string_lossy() }), |app, answer| match answer {
                    Ok(_) => load_signatures(app),
                    Err(e) => app.notify(e),
                });
            }
        });
    }
    if let Some(page) = turn {
        w.page = page;
        w.area = None;
        let file = w.file.clone();
        load_page(app, &file, page);
    }
    if go {
        match start(app, &w) {
            Ok(()) => return None,
            Err(e) => w.wrong = e,
        }
    }
    Some(w)
}

fn start(app: &mut DocumentalApp, w: &SignWindow) -> Result<(), String> {
    let (signature, _) = w.signatures.iter().flatten().nth(w.chosen).ok_or(crate::tl!("Choose a signature"))?;
    let mut argv = vec![if w.mark { "mark" } else { "place" }.to_string(), format!("--sig={signature}")];
    if w.mark {
        argv.push(format!("--width={:.2}", w.width / 100.0));
        argv.push(format!("--opacity={:.2}", w.opacity / 100.0));
        if !w.which.trim().is_empty() {
            argv.push(format!("--pages={}", w.which.trim()));
        }
    } else {
        let a = w.area.filter(|a| a.width() >= 0.01 && a.height() >= 0.01).ok_or(crate::tl!("Drag a rectangle on the page where the signature goes"))?;
        argv.push(format!("--page={}", w.page));
        argv.push(format!("--at={:.4},{:.4},{:.4},{:.4}", a.left(), a.top(), a.right(), a.bottom()));
    }
    argv.push(w.file.clone());
    app.suite_make(crate::tl!("My signature"), &w.file, "run", json!({ "module": "sign", "argv": argv }));
    Ok(())
}

fn load_page(app: &mut DocumentalApp, file: &str, page: usize) {
    let Some(dir) = app.suite.data() else { return };
    let out = dir.join("view").join(format!("sign-{}.png", std::process::id()));
    app.suite_ask("page_picture", json!({ "file": file, "page": page, "out": out.to_string_lossy() }), move |app, answer| {
        let got = answer.and_then(|v| {
            let ctx = app.ctx.clone().ok_or("no window")?;
            let shown = texture(&ctx, &out)?;
            Ok((shown, v.get("pages").and_then(Value::as_u64).unwrap_or(1) as usize))
        });
        let _ = std::fs::remove_file(&out);
        let Some(w) = window(app).filter(|w| w.page == page) else { return };
        match got {
            Ok((shown, pages)) => {
                let size = shown.size_vec2();
                w.shown = Some((shown, size));
                w.pages = pages;
            }
            Err(e) => w.wrong = e,
        }
    });
}

fn load_signatures(app: &mut DocumentalApp) {
    app.suite_ask("signatures", json!({}), |app, answer| {
        let Some(ctx) = app.ctx.clone() else { return };
        let list = answer.map(|v| {
            v.as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .filter_map(|p| texture(&ctx, std::path::Path::new(p)).ok().map(|t| (p.to_string(), t)))
                .collect()
        });
        let Some(w) = window(app) else { return };
        match list {
            Ok(list) => w.signatures = Some(list),
            Err(e) => w.wrong = e,
        }
    });
}

impl DocumentalApp {
    pub(crate) fn open_sign(&mut self, file: &str) {
        self.suite.window = Some(Window::Sign(SignWindow {
            file: file.into(),
            signatures: None,
            chosen: 0,
            mark: false,
            page: 1,
            pages: 1,
            shown: None,
            area: None,
            from: Pos2::ZERO,
            width: 80.0,
            opacity: 100.0,
            which: String::new(),
            wrong: String::new(),
        }));
        load_page(self, file, 1);
        load_signatures(self);
    }
}
