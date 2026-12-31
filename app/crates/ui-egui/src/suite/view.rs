//! Shared drawing of this part: cards, rows, pictures read from files, and the running work.

use egui::{Align2, Color32, ColorImage, CornerRadius, Rect, Sense, Stroke, TextureHandle, vec2};

use crate::theme::{self, Tokens};
use crate::{DocumentalApp, icons, widgets};

/// A clickable card: an icon, a name, and what it does. Mirrors with the interface.
pub(super) fn card(ui: &mut egui::Ui, icon: &str, hue: Color32, title: &str, hint: &str, size: egui::Vec2) -> egui::Response {
    let t = Tokens::get(ui.ctx());
    let (rect, resp) = ui.allocate_exact_size(size, Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), title));
    let press = theme::Press::track(ui, &resp);
    crate::home::card_lift(ui, &t, rect, press);
    let stroke = Stroke::new(1.0, t.divider);
    ui.painter().rect(rect, CornerRadius::same(10), press.fill(t.card, t.hover, t.pressed), stroke, egui::StrokeKind::Inside);
    let body = rect.translate(press.offset()).shrink2(vec2(14.0, 12.0));
    let rtl = crate::i18n::current().rtl();
    let at = if rtl { body.right_top() - vec2(22.0, 0.0) } else { body.left_top() };
    icons::paint(ui, Rect::from_min_size(at, vec2(22.0, 22.0)), icon, 21.0, hue);
    let line = |text: &str, font, colour, y: f32, indent: f32, rows| {
        let mut job = egui::text::LayoutJob::simple(text.to_owned(), font, colour, (body.width() - indent).max(20.0));
        job.wrap.max_rows = rows;
        if rtl {
            job.halign = egui::Align::RIGHT;
        }
        let galley = ui.fonts_mut(|f| f.layout_job(job));
        let x = if rtl { body.right() - indent } else { body.left() + indent };
        ui.painter().galley(egui::pos2(x, body.top() + y), galley, colour);
    };
    line(title, theme::semibold(14.0), t.text, 2.0, 32.0, 1);
    line(hint, theme::regular(12.0), t.text_muted, 30.0, 0.0, 2);
    theme::hand(resp)
}

/// A clickable row: an icon, a name, and a quiet word at its far end.
pub(super) fn row(ui: &mut egui::Ui, icon: &str, hue: Color32, title: &str, detail: &str, height: f32) -> egui::Response {
    let t = Tokens::get(ui.ctx());
    let (rect, resp) = ui.allocate_exact_size(vec2(ui.available_width(), height), Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, ui.is_enabled(), title));
    let press = theme::Press::track(ui, &resp);
    press.wash(ui, rect, 6, false);
    let body = rect.translate(press.offset()).shrink2(vec2(8.0, 0.0));
    let rtl = crate::i18n::current().rtl();
    let start = |w: f32| if rtl { body.right() - w } else { body.left() + w };
    icons::paint(ui, Rect::from_center_size(egui::pos2(start(10.0), body.center().y), vec2(20.0, 20.0)), icon, 18.0, hue);
    let mut used = 0.0;
    if !detail.is_empty() {
        let (at, align) = if rtl { (body.left_center(), Align2::LEFT_CENTER) } else { (body.right_center(), Align2::RIGHT_CENTER) };
        used = ui.painter().text(at, align, detail, theme::regular(12.0), t.text_faint).width() + 12.0;
    }
    let mut job = egui::text::LayoutJob::simple_singleline(title.to_owned(), theme::regular(13.5), t.text);
    job.wrap =
        egui::text::TextWrapping { max_width: (body.width() - 32.0 - used).max(20.0), max_rows: 1, break_anywhere: true, ..Default::default() };
    let galley = ui.fonts_mut(|f| f.layout_job(job));
    let elided = galley.elided;
    let x = if rtl { start(30.0) - galley.size().x } else { start(30.0) };
    ui.painter().galley(egui::pos2(x, body.center().y - galley.size().y / 2.0), galley, t.text);
    let resp = theme::hand(resp);
    if elided { resp.on_hover_text(title) } else { resp }
}

/// A picture file as a texture, no larger than the screen needs.
pub(super) fn texture(ctx: &egui::Context, path: &std::path::Path) -> Result<TextureHandle, String> {
    let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
    let image = image::load_from_memory(&bytes).map_err(|e| e.to_string())?;
    let side = ctx.input(|i| i.max_texture_side).clamp(1024, 4096) as u32;
    let image = if image.width().max(image.height()) > side { image.resize(side, side, image::imageops::FilterType::Triangle) } else { image };
    let image = image.to_rgba8();
    let size = [image.width() as usize, image.height() as usize];
    let pixels = ColorImage::from_rgba_unmultiplied(size, image.as_raw());
    Ok(ctx.load_texture(path.to_string_lossy(), pixels, egui::TextureOptions::LINEAR))
}

/// The largest rectangle of `size`'s shape inside `room`, centred.
pub(super) fn fit(room: Rect, size: egui::Vec2) -> Rect {
    if size.x <= 0.0 || size.y <= 0.0 {
        return Rect::from_center_size(room.center(), vec2(0.0, 0.0));
    }
    Rect::from_center_size(room.center(), size * (room.width() / size.x).min(room.height() / size.y).max(0.0))
}

/// The head of one of this part's windows; true when it was closed.
pub(super) fn head(ui: &mut egui::Ui, title: &str) -> bool {
    let mut close = false;
    ui.horizontal(|ui| {
        ui.label(egui::RichText::new(title).font(theme::semibold(17.0)));
        ui.with_layout(line(true), |ui| {
            close = icons::button(ui, "x", 28.0, false, crate::tl!("Close")).clicked();
        });
    });
    ui.add_space(8.0);
    close
}

/// The room a large window takes.
pub(super) fn large(ctx: &egui::Context) -> egui::Vec2 {
    let s = ctx.content_rect().size();
    vec2((s.x - 120.0).clamp(500.0, 1500.0), (s.y - 130.0).clamp(320.0, 1100.0))
}

/// What is being made now: its name, its step, how many wait, and a way to stop it.
pub(super) fn work_card(app: &mut DocumentalApp, ctx: &egui::Context) {
    let waiting = app.suite.queue.len();
    let recording = app.suite.recording.map(|s| s.elapsed().as_secs());
    let working = app.suite.running.as_ref().map(|r| {
        let stage = r.stage.lock().unwrap_or_else(std::sync::PoisonError::into_inner).clone();
        (r.title.clone(), super::file_name(&r.source), stage, r.since.elapsed().as_secs(), r.stopping)
    });
    if recording.is_none() && working.as_ref().is_none_or(|w| w.3 < 1) {
        if working.is_some() {
            ctx.request_repaint_after(std::time::Duration::from_millis(500));
        }
        return;
    }
    let t = Tokens::get(ctx);
    let screen = ctx.content_rect();
    let (mut stop, mut finish) = (false, false);
    egui::Area::new(egui::Id::unique("suite-work"))
        .order(egui::Order::Foreground)
        .pivot(Align2::LEFT_BOTTOM)
        .fixed_pos(screen.left_bottom() + vec2(18.0, -18.0))
        .show(ctx, |ui| {
            egui::Frame::NONE
                .fill(t.card)
                .stroke(Stroke::new(1.0, t.border))
                .corner_radius(CornerRadius::same(12))
                .shadow(ctx.global_style().visuals.window_shadow)
                .inner_margin(egui::Margin::symmetric(16, 12))
                .show(ui, |ui| {
                    ui.set_width(300.0);
                    if let Some(s) = recording {
                        ui.horizontal(|ui| {
                            ui.label(egui::RichText::new(crate::say!("Recording dictation {value}:{value2}", value = s / 60, value2 = format!("{:02}", s % 60))).font(theme::semibold(13.5)));
                        });
                        ui.label(egui::RichText::new(crate::tl!("Speak, then press “Finish and write”.")).color(t.text_muted));
                        finish = widgets::pill_button(ui, crate::tl!("Finish and write"), true).clicked();
                    }
                    if let Some((title, name, stage, secs, stopping)) = working {
                        ui.horizontal(|ui| {
                            ui.add(egui::Spinner::new().size(16.0).color(t.accent));
                            ui.label(egui::RichText::new(title).font(theme::semibold(13.5)));
                            ui.label(egui::RichText::new(format!("{}:{:02}", secs / 60, secs % 60)).color(t.text_faint));
                        });
                        if !name.is_empty() {
                            ui.add(egui::Label::new(egui::RichText::new(name).color(t.text_muted)).truncate());
                        }
                        if !stage.is_empty() {
                            ui.add(egui::Label::new(egui::RichText::new(stage).color(t.text_muted)).truncate());
                        }
                        ui.horizontal(|ui| {
                            if stopping {
                                ui.label(egui::RichText::new(crate::tl!("Stopping at the next step…")).color(t.text_muted));
                            } else {
                                stop = widgets::pill_button(ui, crate::tl!("Stop"), false).clicked();
                            }
                            if waiting > 0 {
                                ui.label(egui::RichText::new(crate::say!("{waiting} waiting", waiting = waiting)).color(t.text_muted));
                            }
                        });
                    }
                });
        });
    ctx.request_repaint_after(std::time::Duration::from_millis(500));
    if stop {
        app.suite_stop();
    }
    if finish {
        app.stop_dictation();
    }
}

/// Lay out `add` as the interface reads: from the right in Arabic, from the left otherwise.
pub(super) fn reading<R>(ui: &mut egui::Ui, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    if crate::i18n::current().rtl() { ui.with_layout(egui::Layout::top_down(egui::Align::Max), add).inner } else { add(ui) }
}

/// A window of this part, laid out as the interface reads.
pub(super) fn window<R>(ctx: &egui::Context, id: &str, add: impl FnOnce(&mut egui::Ui) -> R) -> egui::ModalResponse<R> {
    widgets::show_modal(ctx, id, |ui| reading(ui, add))
}

/// Things in a line: from where reading starts, or (`end`) from the far end.
pub(super) fn line(end: bool) -> egui::Layout {
    if crate::i18n::current().rtl() == end {
        egui::Layout::left_to_right(egui::Align::Center)
    } else {
        egui::Layout::right_to_left(egui::Align::Center)
    }
}
