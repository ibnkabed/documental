//! Dictation and its correction, and the spelling and grammar of a whole file.

use egui::Color32;
use serde_json::{Value, json};

use super::view::{head, large};
use super::{Kind, Window, text};
use crate::theme::{self, Tokens};
use crate::{DocumentalApp, widgets};

/// The recording stops by itself after this many seconds (90 minutes).
pub(super) const LONGEST_RECORDING: u64 = 90 * 60;

struct Edit {
    at: usize,
    old: String,
    new: String,
    /// Why the user must see it first; empty when it is safe.
    ask: String,
    taken: bool,
}

pub(crate) struct DictationWindow {
    /// What was heard; corrections are always measured from it.
    first: String,
    now: String,
    edits: Vec<Edit>,
    /// Corrections were made of `first` (and `now` follows the ticks).
    corrected: bool,
    working: bool,
    wrong: String,
    /// The text box the user was typing in when they began to speak.
    into: Option<egui::Id>,
}

impl DictationWindow {
    pub(crate) fn new(first: String, into: Option<egui::Id>) -> Self {
        Self { now: first.clone(), first, edits: Vec::new(), corrected: false, working: false, wrong: String::new(), into }
    }

    /// The first text with the ticked changes made (places are in letters, not bytes).
    fn applied(&self) -> String {
        let mut letters: Vec<char> = self.first.chars().collect();
        let mut taken: Vec<&Edit> = self.edits.iter().filter(|e| e.taken).collect();
        taken.sort_by_key(|e| std::cmp::Reverse(e.at));
        for e in taken {
            let mut end = (e.at + e.old.chars().count()).min(letters.len());
            let mut new: Vec<char> = e.new.chars().collect();
            if e.old.is_empty() && !new.is_empty() {
                new.push(' ');
            } else if new.is_empty() && !e.old.is_empty() && letters.get(end) == Some(&' ') {
                end += 1;
            }
            letters.splice(e.at.min(end)..end, new);
        }
        letters.into_iter().collect()
    }
}

fn window(app: &mut DocumentalApp) -> Option<&mut DictationWindow> {
    match &mut app.suite.window {
        Some(Window::Dictation(w)) => Some(w),
        _ => None,
    }
}

pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: DictationWindow) -> Option<DictationWindow> {
    let t = Tokens::get(ctx);
    let (mut closed, mut correct, mut insert, mut copy, mut page) = (false, false, false, false, false);
    let mut level = app.suite.kept.level.clone();
    let modal = super::view::window(ctx, "suite-dictation", |ui| {
        let room = large(ctx).min(egui::vec2(900.0, 720.0));
        ui.set_width(room.x);
        closed = head(ui, crate::tl!("Dictated text"));
        let rows = if w.edits.is_empty() { room.y - 150.0 } else { (room.y - 150.0) * 0.55 };
        egui::ScrollArea::vertical().id_salt("dictated").max_height(rows).show(ui, |ui| {
            ui.add_enabled(!w.working, widgets::block(&mut w.now).desired_width(room.x - 12.0).desired_rows(8).font(theme::regular(15.0)));
        });
        if !w.edits.is_empty() {
            ui.add_space(8.0);
            let waiting = w.edits.iter().filter(|e| !e.ask.is_empty()).count();
            ui.label(egui::RichText::new(crate::say!("Changes: {count}, of which {waiting} wait for you", count = w.edits.len(), waiting = waiting)).font(theme::semibold(13.0)));
            let mut changed = false;
            egui::ScrollArea::vertical().id_salt("edits").max_height(rows * 0.6).show(ui, |ui| {
                // Those that need a decision come first.
                for asked in [true, false] {
                    for e in w.edits.iter_mut().filter(|e| e.ask.is_empty() != asked) {
                        ui.horizontal_wrapped(|ui| {
                            changed |= ui.add(widgets::checkbox_without_text(&mut e.taken)).changed();
                            let shown = |s: &str| if s.trim().is_empty() { crate::tl!("(nothing)").to_string() } else { s.to_string() };
                            ui.label(egui::RichText::new(shown(&e.old)).strikethrough().color(t.text_muted));
                            ui.label(egui::RichText::new(format!("← {}", shown(&e.new))).color(t.text));
                            if asked {
                                ui.label(egui::RichText::new(&e.ask).color(Color32::from_rgb(0xE0, 0x86, 0x1F)));
                            }
                        });
                    }
                }
            });
            if changed {
                w.now = w.applied();
            }
        }
        if !w.wrong.is_empty() {
            ui.label(egui::RichText::new(&w.wrong).color(Color32::from_rgb(0xD0, 0x30, 0x30)));
        }
        ui.add_space(10.0);
        ui.horizontal_wrapped(|ui| {
            if w.working {
                ui.add(egui::Spinner::new());
                ui.label(crate::tl!("Correcting the text…"));
                return;
            }
            insert = w.into.is_some() && widgets::pill_button(ui, crate::tl!("Insert where I was typing"), true).clicked();
            copy = widgets::pill_button(ui, crate::tl!("Copy"), w.into.is_none()).clicked();
            page = widgets::pill_button(ui, crate::tl!("New document from it"), false).clicked();
            ui.separator();
            craft_ui::ComboBox::from_id_salt("suite-level").selected_text(if level == "polish" { crate::tl!("Improve wording") } else { crate::tl!("Correct only") }).show_ui(
                ui,
                |ui| {
                    ui.selectable_value(&mut level, "fix".to_string(), crate::tl!("Correct only"));
                    ui.selectable_value(&mut level, "polish".to_string(), crate::tl!("Improve wording"));
                },
            );
            correct = widgets::pill_button(ui, crate::tl!("Correct it"), false).clicked();
            if w.corrected && widgets::pill_button(ui, crate::tl!("Back to the first text"), false).clicked() {
                w.now.clone_from(&w.first);
                w.edits.clear();
                w.corrected = false;
            }
        });
    });
    if level != app.suite.kept.level {
        app.suite.kept.level.clone_from(&level);
        app.suite.keep();
    }
    if closed || modal.should_close() {
        return None;
    }
    if correct {
        w.first.clone_from(&w.now);
        w.edits.clear();
        w.wrong.clear();
        w.working = true;
        let args = json!({ "text": w.first, "level": level });
        app.suite_work(crate::tl!("Correct the text"), "", "improve", args, |app, answer| {
            let Some(w) = window(app) else { return };
            w.working = false;
            match answer {
                Ok(v) => {
                    w.edits = v
                        .get("changes")
                        .and_then(Value::as_array)
                        .into_iter()
                        .flatten()
                        .map(|c| Edit {
                            at: c.get("at").and_then(Value::as_u64).unwrap_or(0) as usize,
                            old: text(c, "old").into(),
                            new: text(c, "new").into(),
                            ask: text(c, "ask").into(),
                            taken: text(c, "ask").is_empty(),
                        })
                        .collect();
                    w.corrected = true;
                    w.now = w.applied();
                    if w.edits.is_empty() {
                        w.wrong = crate::tl!("Nothing to correct was found").into();
                    }
                }
                Err(e) if e == "stopped" => {}
                Err(e) => w.wrong = e,
            }
        });
    }
    if insert && let Some(id) = w.into {
        ctx.memory_mut(|m| m.request_focus(id));
        ctx.copy_text(w.now.clone());
        app.suite.typing = Some((id, w.now.clone()));
        ctx.request_repaint();
        return None;
    }
    if copy {
        ctx.copy_text(w.now.clone());
        app.notify(crate::tl!("Text copied; paste it where you want (Ctrl+V)"));
        return None;
    }
    if page {
        app.page_from_text(&w.now);
        return None;
    }
    Some(w)
}

/// The spelling and grammar marks of a whole file.
pub(crate) struct MarksWindow {
    file: String,
    marks: Vec<Value>,
}

pub(super) fn show_marks(app: &mut DocumentalApp, ctx: &egui::Context, w: MarksWindow) -> Option<MarksWindow> {
    let t = Tokens::get(ctx);
    let mut closed = false;
    let mut go = None;
    let modal = super::view::window(ctx, "suite-marks", |ui| {
        let room = large(ctx).min(egui::vec2(820.0, 700.0));
        ui.set_width(room.x);
        closed = head(ui, crate::tl!("Proofread the file"));
        ui.label(egui::RichText::new(super::file_name(&w.file)).color(t.text_muted));
        ui.label(if w.marks.is_empty() {
            crate::tl!("No spelling or grammar mistake was found").to_string()
        } else {
            crate::say!("Remarks: {count}. Click one to go to its page", count = w.marks.len())
        });
        ui.add_space(8.0);
        egui::ScrollArea::vertical().auto_shrink([false, true]).max_height(room.y - 110.0).show_rows(ui, 52.0, w.marks.len(), |ui, rows| {
            for m in w.marks.get(rows).into_iter().flatten() {
                let page = m.get("page").and_then(Value::as_u64).unwrap_or(1) as usize;
                let grammar = text(m, "kind") == "grammar";
                let offers: Vec<&str> = m.get("offers").and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_str).take(4).collect();
                let title = if offers.is_empty() { text(m, "word").to_string() } else { format!("{}  {}  {}", text(m, "word"), if crate::i18n::current().rtl() { "←" } else { "→" }, offers.join(super::comma())) };
                let colour = if grammar { Color32::from_rgb(0x2F, 0x7B, 0xE8) } else { Color32::from_rgb(0xE0, 0x3A, 0x3A) };
                if super::view::row(ui, if grammar { "case-sensitive" } else { "type" }, colour, &title, &crate::say!("Page {page}", page = page), 28.0).clicked()
                {
                    go = Some(page);
                }
                ui.add_sized(
                    [ui.available_width(), 18.0],
                    egui::Label::new(egui::RichText::new(if grammar { text(m, "message") } else { crate::tl!("Spelling") }).color(t.text_muted).small()).truncate(),
                );
            }
        });
    });
    if let Some(page) = go
        && let Some(i) = app.tab_showing(&w.file)
    {
        app.active = Some(i);
        if let Some(v) = app.views.get_mut(i) {
            v.go_to_page(page.saturating_sub(1));
        }
        return None;
    }
    (!closed && !modal.should_close()).then_some(w)
}

impl DocumentalApp {
    /// Start or end the recording.
    pub(crate) fn toggle_dictation(&mut self) {
        if self.suite.recording.is_some() {
            return self.stop_dictation();
        }
        let Some(engines) = self.suite.engines.clone() else { return };
        match engines.record() {
            Ok(()) => self.suite.recording = Some(web_time::Instant::now()),
            Err(e) => self.notify(crate::say!("The microphone did not work: {e}", e = e)),
        }
    }

    pub(crate) fn stop_dictation(&mut self) {
        if self.suite.recording.take().is_none() {
            return;
        }
        let Some(engines) = self.suite.engines.clone() else { return };
        let into = self.suite.last_box;
        match engines.recorded() {
            Err(e) => self.notify(crate::say!("The recording was not saved: {e}", e = e)),
            Ok(file) => self.suite_work(crate::tl!("Writing the dictation"), "", "dictate", json!({ "file": file }), move |app, answer| match answer {
                Ok(v) => match v.as_str().map(str::trim).filter(|s| !s.is_empty()) {
                    Some(said) => app.suite.window = Some(Window::Dictation(DictationWindow::new(said.into(), into))),
                    None => app.notify(crate::tl!("No speech was heard in the recording")),
                },
                Err(e) => app.notify(crate::say!("Could not write the dictation: {e}", e = e)),
            }),
        }
    }

    /// A new document holding `words`.
    pub(crate) fn page_from_text(&mut self, words: &str) {
        self.suite_ask("text_page", json!({ "text": words }), |app, answer| {
            let opened = answer.and_then(|v| {
                let page = std::path::PathBuf::from(text(&v, "path"));
                let bytes = std::fs::read(&page).map_err(|e| e.to_string())?;
                let _ = std::fs::remove_file(&page);
                app.open_created_bytes(crate::tl!("Dictation.pdf"), Ok(std::sync::Arc::new(bytes)))
            });
            if let Err(e) = opened {
                app.notify(crate::say!("Could not create the document: {e}", e = e));
            }
        });
    }

    /// The spelling and grammar of a whole file.
    pub(crate) fn check_file(&mut self, file: &str) {
        if self.suite.kind(file) != Kind::Pdf {
            return;
        }
        let file = file.to_string();
        let source = file.clone();
        self.suite_work(crate::tl!("Proofread the file"), source, "check_file", json!({ "file": file.clone() }), move |app, answer| match answer {
            Ok(v) => app.suite.window = Some(Window::Marks(MarksWindow { file, marks: v.as_array().cloned().unwrap_or_default() })),
            Err(e) if e == "stopped" => {}
            Err(e) => app.notify(crate::say!("Could not proofread: {e}", e = e)),
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn edit(at: usize, old: &str, new: &str, taken: bool) -> Edit {
        Edit { at, old: old.into(), new: new.into(), ask: String::new(), taken }
    }

    #[test]
    fn only_the_ticked_changes_are_made_and_each_in_its_place() {
        let mut w = DictationWindow::new("ذهبت الى المدرسه في 5 مايو".into(), None);
        w.edits = vec![edit(5, "الى", "إلى", true), edit(9, "المدرسه", "المدرسة", true), edit(20, "5", "6", false)];
        assert_eq!(w.applied(), "ذهبت إلى المدرسة في 5 مايو");
        w.edits = vec![edit(17, "في", "", true), edit(5, "", "أمس", true)];
        assert_eq!(w.applied(), "ذهبت أمس الى المدرسه 5 مايو");
    }
}
