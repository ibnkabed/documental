//! The free models some tasks run on: what each is for, its size, and its download, which goes on beside
//! everything else and is used offline from then on.

use std::sync::{Arc, Mutex, PoisonError};

use serde_json::{Value, json};

use super::view::{head, line};
use super::{State, Window, text};
use crate::theme::{self, Tokens};
use crate::{DocumentalApp, icons, widgets};

/// How an engine says which model a task lacks (`engines/models.py`).
const NEEDS: &str = "needs-model:";

/// What each model is for, by its key there.
const USES: [(&str, &str); 5] = [
    ("translate", "Translating files"),
    ("write", "Summaries, questions about a file and correcting dictation"),
    ("speech", "Dictation"),
    ("background", "Removing a picture's background"),
    ("erase", "Erasing things from pictures"),
];

#[derive(Default)]
pub(crate) struct ModelsWindow {
    list: Option<Vec<Value>>,
    /// The one a task has just asked for.
    wanted: Option<String>,
    wrong: String,
}

/// A download going on.
pub(crate) struct Fetching {
    key: String,
    stage: Arc<Mutex<String>>,
    stopping: bool,
}

/// The model an engine's refusal asks for, and what to tell the user.
pub(super) fn lacking(error: &str) -> Option<(String, String)> {
    let rest = error.get(error.find(NEEDS)? + NEEDS.len()..)?;
    let (key, said) = rest.split_once('|')?;
    USES.iter().any(|(k, _)| *k == key).then(|| (key.to_string(), said.to_string()))
}

/// Bytes as people say them: "224 MB", "5.1 GB".
#[allow(clippy::cast_precision_loss)]
fn size(bytes: u64) -> String {
    let b = bytes as f64;
    if b >= 1e9 { format!("{:.1} GB", b / 1e9) } else { format!("{:.0} MB", (b / 1e6).max(1.0)) }
}

fn window(app: &mut DocumentalApp) -> Option<&mut ModelsWindow> {
    match &mut app.suite.window {
        Some(Window::Models(w)) => Some(w),
        _ => None,
    }
}

impl DocumentalApp {
    /// Show the models; `wanted` is the one a task lacks.
    pub(crate) fn open_models(&mut self, wanted: Option<String>) {
        self.suite.window = Some(Window::Models(ModelsWindow { wanted, ..Default::default() }));
        self.read_models();
    }

    fn read_models(&mut self) {
        self.suite_ask("models_list", json!({}), |app, answer| {
            if let Some(w) = window(app) {
                match answer {
                    Ok(v) => w.list = Some(v.as_array().cloned().unwrap_or_default()),
                    Err(e) => w.wrong = e,
                }
            }
        });
    }

    fn fetch_model(&mut self, key: &str, name: &str) {
        let stage = Arc::new(Mutex::new(String::new()));
        self.suite.fetching = Some(Fetching { key: key.to_string(), stage: Arc::clone(&stage), stopping: false });
        self.suite_state();
        let name = name.to_string();
        self.suite_start(
            false,
            "model_download",
            json!({ "key": key }),
            Some(stage),
            Box::new(move |app, answer| {
                app.suite.fetching = None;
                app.suite_state();
                app.read_models();
                match answer {
                    Ok(_) => app.notify(crate::say!("{name} is ready; it works offline from now on", name = name)),
                    Err(e) if e == "stopped" => {}
                    Err(e) => match window(app) {
                        Some(w) => w.wrong = e,
                        None => app.notify(e),
                    },
                }
            }),
        );
    }

    /// What the icon beside the clock shows: work first, then a download.
    pub(super) fn suite_state(&self) {
        let state = if self.suite.busy() {
            State::Working
        } else if self.suite.fetching.is_some() {
            State::Fetching
        } else {
            State::Ready
        };
        if let Some(engines) = &self.suite.engines {
            engines.show(state);
        }
    }
}

enum Press {
    Get(String, String),
    Stop,
    Remove(String),
    Page(String),
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, w: ModelsWindow) -> Option<ModelsWindow> {
    let (mut closed, mut press) = (false, None);
    let fetching = app.suite.fetching.as_ref().map(|f| (f.key.clone(), f.stage.lock().unwrap_or_else(PoisonError::into_inner).clone(), f.stopping));
    let modal = super::view::window(ctx, "suite-models", |ui| {
        let t = Tokens::get(ui.ctx());
        ui.set_width((ctx.content_rect().width() - 80.0).clamp(360.0, 640.0));
        closed = head(ui, crate::tl!("Models on this computer"));
        ui.label(
            egui::RichText::new(crate::tl!("A few tasks run on free models. Download one once and it works offline; your files never leave this computer. Everything else works without them."))
                .color(t.text_muted),
        );
        ui.add_space(8.0);
        match &w.list {
            None => {
                ui.add(egui::Spinner::new());
            }
            Some(list) => {
                // The window is first measured with no list in it: the list asks for its own height, not for what was left.
                let height = (ctx.content_rect().height() - 260.0).max(160.0);
                egui::ScrollArea::vertical().max_height(height).min_scrolled_height(height).show(ui, |ui| {
                    for model in list {
                        one(ui, &t, model, w.wanted.as_deref(), fetching.as_ref(), &mut press);
                    }
                });
            }
        }
        if !w.wrong.is_empty() {
            ui.label(egui::RichText::new(&w.wrong).color(super::home::RED));
        }
    });
    if fetching.is_some() {
        ctx.request_repaint_after(std::time::Duration::from_millis(500));
    }
    let mut w = w;
    match press {
        None => {}
        Some(Press::Get(key, name)) => {
            w.wrong.clear();
            app.fetch_model(&key, &name);
        }
        Some(Press::Stop) => {
            if let Some(f) = &mut app.suite.fetching {
                f.stopping = true;
            }
            app.suite_ask("model_stop", json!({}), |_, _| {});
        }
        Some(Press::Remove(key)) => app.suite_ask("model_remove", json!({ "key": key }), |app, _| app.read_models()),
        Some(Press::Page(url)) => app.open_url(&url),
    }
    if closed || modal.should_close() { None } else { Some(w) }
}

fn one(ui: &mut egui::Ui, t: &Tokens, model: &Value, wanted: Option<&str>, fetching: Option<&(String, String, bool)>, press: &mut Option<Press>) {
    let key = text(model, "key");
    let bytes = |k: &str| model.get(k).and_then(Value::as_u64).unwrap_or(0);
    let is = |k: &str| model.get(k).and_then(Value::as_bool) == Some(true);
    let mine = fetching.filter(|f| f.0 == key);
    let frame = egui::Frame::NONE
        .fill(if wanted == Some(key) { t.hover } else { t.card })
        .stroke(egui::Stroke::new(1.0, if wanted == Some(key) { t.accent } else { t.divider }))
        .corner_radius(egui::CornerRadius::same(10))
        .inner_margin(egui::Margin::symmetric(14, 10));
    frame.show(ui, |ui| {
        ui.set_width(ui.available_width());
        let used = USES.iter().find(|(k, _)| *k == key).map_or("", |(_, u)| *u);
        ui.label(egui::RichText::new(crate::tl!(used)).font(theme::semibold(14.0)));
        // Each line is given its own height: a centred line takes the middle of all the room it is offered.
        ui.allocate_ui_with_layout(egui::vec2(ui.available_width(), 20.0), line(false).with_main_wrap(true), |ui| {
            ui.label(
                egui::RichText::new(format!("{} · {} · {}", text(model, "name"), size(bytes("bytes")), text(model, "licence")))
                    .color(t.text_muted)
                    .small(),
            );
            if ui.link(egui::RichText::new(crate::tl!("Its page")).small()).clicked() {
                *press = Some(Press::Page(text(model, "page").to_string()));
            }
        });
        if let Some((_, stage, stopping)) = mine {
            let share = stage.parse::<f32>().ok();
            let said = match share {
                _ if *stopping => crate::tl!("Stopping…").to_string(),
                Some(n) => format!("{n:.0}%"),
                None if stage == "check" => crate::tl!("Checking what arrived…").to_string(),
                None => crate::tl!("Connecting…").to_string(),
            };
            ui.add(egui::ProgressBar::new(share.unwrap_or(if stage == "check" { 100.0 } else { 0.0 }) / 100.0).text(said));
            if !*stopping && widgets::pill_button(ui, crate::tl!("Stop"), false).clicked() {
                *press = Some(Press::Stop);
            }
            return;
        }
        ui.allocate_ui_with_layout(egui::vec2(ui.available_width(), 34.0), line(false), |ui| {
            if is("ready") {
                let (at, _) = ui.allocate_exact_size(egui::vec2(20.0, 20.0), egui::Sense::hover());
                icons::paint(ui, at, "circle-check", 18.0, super::home::GREEN);
                ui.label(crate::tl!("Ready"));
                if is("removable") && widgets::ghost_button(ui, "trash-2", crate::tl!("Delete it")).clicked() {
                    *press = Some(Press::Remove(key.to_string()));
                }
            } else {
                let name = if bytes("came") > 0 { crate::tl!("Go on downloading") } else { crate::tl!("Download") };
                if ui.add_enabled_ui(fetching.is_none(), |ui| widgets::pill_button(ui, name, wanted == Some(key))).inner.clicked() {
                    *press = Some(Press::Get(key.to_string(), text(model, "name").to_string()));
                }
            }
        });
    });
    ui.add_space(8.0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_refusal_names_the_model_it_lacks_and_what_to_tell() {
        assert_eq!(lacking("needs-model:write|Download it once"), Some(("write".into(), "Download it once".into())));
        assert_eq!(lacking("needs-model:other|x"), None);
        assert_eq!(lacking("The file is empty"), None);
    }

    #[test]
    fn a_model_takes_only_the_room_its_lines_need() {
        let ctx = egui::Context::default();
        theme::install_fonts(&ctx);
        theme::apply(&ctx, theme::ThemeKind::Light);
        let model = json!({ "key": "translate", "name": "Hy-MT3 7B", "bytes": 5_145_531_232_u64, "licence": "Apache-2.0", "page": "" });
        for room in [160.0, 700.0] {
            let mut tall = 0.0;
            for _ in 0..3 {
                let input =
                    egui::RawInput { screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(700.0, 900.0))), ..Default::default() };
                let output = ctx.run_ui(input, |ui| {
                    let t = Tokens::get(ui.ctx());
                    ui.set_max_height(room);
                    let top = ui.cursor().top();
                    one(ui, &t, &model, Some("translate"), None, &mut None);
                    tall = ui.cursor().top() - top;
                });
                output.drop_without_applying_deltas();
            }
            assert!((80.0..140.0).contains(&tall), "{tall} points tall in a room of {room}");
        }
    }

    #[test]
    fn sizes_read_as_people_say_them() {
        assert_eq!([size(224_005_088), size(5_145_531_232), size(10)], ["224 MB", "5.1 GB", "1 MB"]);
    }
}
