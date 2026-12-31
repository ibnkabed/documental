//! Documental's first page: opening, the user's tasks, their templates and what was made lately.

use egui::{Color32, vec2};

use super::view::{card, row};
use super::{Kind, file_name, templates, templates_dir};
use crate::theme::{self, Tokens};
use crate::{DocumentalApp, widgets};

pub(super) const RED: Color32 = Color32::from_rgb(0xE0, 0x3E, 0x3E);
pub(super) const BLUE: Color32 = Color32::from_rgb(0x2F, 0x7D, 0xE1);
pub(super) const GREEN: Color32 = Color32::from_rgb(0x2E, 0x9E, 0x5B);
pub(super) const ORANGE: Color32 = Color32::from_rgb(0xE0, 0x86, 0x1F);
pub(super) const PURPLE: Color32 = Color32::from_rgb(0x8A, 0x55, 0xD7);
pub(super) const TEAL: Color32 = Color32::from_rgb(0x1E, 0x9A, 0xA0);

/// What a card of the page does.
#[derive(Clone, Copy)]
enum Do {
    Open,
    Blank,
    Convert,
    Rebuild,
    Tools,
    PictureTools,
    DocTools,
    Crop,
    Hide,
    Ask,
    Speak,
    Search,
    Scan,
    Translate,
    Summarize,
    Sign,
    PictureText,
    Erase,
    Dictate,
}

const START: [(Do, &str, Color32, &str, &str); 3] = [
    (Do::Open, "folder-open", ORANGE, "Open a file", "PDF, picture, Word, Excel or PowerPoint"),
    (Do::Blank, "file-plus-2", BLUE, "New document", "A blank page to write on and add to"),
    (Do::Dictate, "mic", RED, "Dictation", "Speak and it is written, then corrected for you to review"),
];

const TASKS: [(Do, &str, Color32, &str, &str); 16] = [
    (Do::Convert, "wand-sparkles", GREEN, "Convert files", "An editable copy, a clean paper or a PDF"),
    (Do::Tools, "wrench", BLUE, "PDF tools", "Merge, split, compress, number, lock and convert"),
    (Do::PictureTools, "image", TEAL, "Picture tools", "Size, format, crop, adjust, join, codes and background"),
    (Do::DocTools, "files", ORANGE, "Convert documents", "To PDF, current Word or Excel, or text"),
    (Do::Scan, "scan", RED, "Scan paper", "From your scanner to an editable PDF"),
    (Do::Crop, "crop", TEAL, "Crop a picture", "Drag a frame around what stays"),
    (Do::Hide, "eye-off", PURPLE, "Hide part of a picture", "Blur or black out a face or a number"),
    (Do::PictureText, "type", PURPLE, "Edit text in a picture", "The new text takes the picture's font and colour"),
    (Do::Erase, "eraser", ORANGE, "Erase something from a picture", "Brush over what you want gone and the place is filled"),
    (Do::Rebuild, "file-scan", RED, "Rebuild a paper", "A photographed paper becomes text and drawn lines"),
    (Do::Sign, "signature", BLUE, "My signature", "Place your signature, or a mark on every page"),
    (Do::Translate, "languages", GREEN, "Translate a file", "The whole file with its tables, by a model on this computer"),
    (Do::Summarize, "list", PURPLE, "Summarize a file", "In as many pages as you choose, offline"),
    (Do::Ask, "circle-help", BLUE, "Ask a file", "An answer from the file alone, with page numbers"),
    (Do::Speak, "message-square-text", ORANGE, "Read a file aloud", "With your system's voice, into a sound file beside it"),
    (Do::Search, "file-search", TEAL, "Search several files", "Where the words are, file by file and page by page"),
];

fn heading(ui: &mut egui::Ui, title: &str) {
    ui.add_space(22.0);
    ui.label(egui::RichText::new(title).font(theme::semibold(17.0)));
    ui.add_space(8.0);
}

fn cards(ui: &mut egui::Ui, list: &[(Do, &str, Color32, &str, &str)], at_most: usize) -> Option<Do> {
    let gap = 12.0;
    let room = ui.available_width();
    let across = ((room + gap) / (230.0 + gap)).floor().clamp(1.0, at_most as f32);
    let width = (room - gap * (across - 1.0)) / across;
    let mut chosen = None;
    for line in list.chunks(across as usize) {
        ui.horizontal(|ui| {
            ui.spacing_mut().item_spacing.x = gap;
            for (what, icon, hue, title, hint) in line {
                if card(ui, icon, *hue, crate::tl!(title), crate::tl!(hint), vec2(width, 84.0)).clicked() {
                    chosen = Some(*what);
                }
            }
        });
        ui.add_space(gap - ui.spacing().item_spacing.y);
    }
    chosen
}

pub(super) fn icon_of(kind: Kind) -> (&'static str, Color32) {
    match kind {
        Kind::Pdf => ("file-text", RED),
        Kind::Picture => ("image", TEAL),
        Kind::Document => ("file-pen-line", BLUE),
        Kind::Other => ("file-output", ORANGE),
    }
}

pub fn show(app: &mut DocumentalApp, ui: &mut egui::Ui) {
    let t = Tokens::get(ui.ctx());
    let mut act = None;
    egui::ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| {
        let side = ((ui.available_width() - 1180.0) / 2.0).clamp(30.0, 400.0) as i8;
        egui::Frame::NONE.inner_margin(egui::Margin { left: side, right: side, top: 24, bottom: 32 }).show(ui, |ui| {
            super::view::reading(ui, |ui| {
                ui.horizontal(|ui| {
                    widgets::app_mark(ui, 34.0);
                    ui.label(egui::RichText::new("Documental").font(theme::semibold(24.0)));
                });
                heading(ui, crate::tl!("Start"));
                act = cards(ui, &START, 3);
                heading(ui, crate::tl!("Tasks"));
                act = cards(ui, &TASKS, 3).or(act);
                my_templates(app, ui, &t);
                lately(app, ui, &t);
                heading(ui, crate::tl!("Settings"));
                if ui.add(crate::widgets::checkbox(&mut app.suite.kept.open_result, crate::tl!("Open what a task makes when it ends"))).changed()
                {
                    app.suite.keep();
                }
                if ui.add(crate::widgets::checkbox(&mut app.reopen_last_session, crate::tl!("Start with the files that were open last time"))).changed()
                {
                    ui.ctx().request_repaint();
                }
                settings_rows(app, ui);
            })
        });
    });
    match act {
        None => {}
        Some(Do::Open) => app.open_any_dialog(),
        Some(Do::Blank) => app.new_page(),
        Some(Do::Convert) => app.convert_dialog(false),
        Some(Do::Rebuild) => app.convert_dialog(true),
        Some(Do::Tools) => app.open_tools("pdf", None, Vec::new()),
        Some(Do::PictureTools) => app.open_tools("pictures", None, Vec::new()),
        Some(Do::DocTools) => app.open_tools("documents", None, Vec::new()),
        Some(Do::Scan) => app.open_tools("pdf", Some("scan"), Vec::new()),
        Some(Do::Ask) => app.open_tools("pdf", Some("ask"), Vec::new()),
        Some(Do::Speak) => app.open_tools("pdf", Some("speak"), Vec::new()),
        Some(Do::Search) => app.open_tools("pdf", Some("search"), Vec::new()),
        Some(Do::Crop) => app.pick_one(crate::tl!("Pictures"), DocumentalApp::picture_endings, DocumentalApp::open_crop),
        Some(Do::Hide) => app.pick_one(crate::tl!("Pictures"), DocumentalApp::picture_endings, DocumentalApp::open_hide),
        Some(Do::Translate) => app.open_tools("pdf", Some("translate"), Vec::new()),
        Some(Do::Summarize) => app.open_tools("pdf", Some("summarize"), Vec::new()),
        Some(Do::Dictate) => app.toggle_dictation(),
        Some(Do::Sign) => app.pick_one("PDF", |_| vec!["pdf".into()], DocumentalApp::open_sign),
        Some(Do::PictureText) => app.pick_one(crate::tl!("Pictures"), DocumentalApp::picture_endings, DocumentalApp::open_picture_text),
        Some(Do::Erase) => app.pick_one(crate::tl!("Pictures"), DocumentalApp::picture_endings, DocumentalApp::open_erase),
    }
}

/// The language, the models, support and what this app is, in that order.
pub(crate) fn settings_rows(app: &mut DocumentalApp, ui: &mut egui::Ui) {
    if row(ui, "languages", BLUE, crate::tl!("Language, appearance and all settings"), "", 36.0).clicked() {
        app.dialog = Some(crate::Dialog::Preferences);
    }
    if row(ui, "file-down", GREEN, crate::tl!("Models on this computer"), crate::tl!("Optional"), 36.0).clicked() {
        app.open_models(None);
    }
    support_rows(app, ui);
}

/// Support, then About: the last rows of the settings.
pub(crate) fn support_rows(app: &mut DocumentalApp, ui: &mut egui::Ui) {
    if row(ui, "message-square", TEAL, crate::tl!("Support"), crate::tl!("Report a problem or ask a question"), 36.0).clicked() {
        app.open_url(&support_url());
    }
    if row(ui, "info", PURPLE, crate::tl!("About Documental"), "", 36.0).clicked() {
        app.dialog = Some(crate::Dialog::About);
    }
}

/// The support page, told the app, its version, the system and the language, nothing else.
fn support_url() -> String {
    let system = if cfg!(target_os = "macos") { "mac" } else { "windows" };
    let lang = if crate::i18n::current().code() == "ar" { "ar" } else { "en" };
    format!("https://ibnkabed-support.pages.dev/?app=documental&v={}&os={system}&lang={lang}", documental_engine::build_info::version())
}

fn my_templates(app: &mut DocumentalApp, ui: &mut egui::Ui, t: &Tokens) {
    // Read again once in a while, not each frame.
    let now = ui.input(|i| i.time);
    let key = egui::Id::unique("suite-templates");
    let held = ui.data(|d| d.get_temp::<(f64, Vec<std::path::PathBuf>)>(key));
    let list = match held {
        Some((at, list)) if now - at < 3.0 => list,
        _ => {
            let list = templates();
            ui.data_mut(|d| d.insert_temp(key, (now, list.clone())));
            list
        }
    };
    heading(ui, crate::tl!("My templates"));
    if list.is_empty() {
        ui.label(egui::RichText::new(crate::tl!("No templates yet. Open a file and choose “Keep as a template” in the tasks panel; you can then start new files from it.")).color(t.text_muted));
        return;
    }
    for path in list {
        let name = path.file_stem().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let (icon, hue) = icon_of(app.suite.kind(&path.to_string_lossy()));
        let resp = row(ui, icon, hue, &name, crate::tl!("New file from it"), 36.0);
        if resp.clicked() {
            app.new_from_template(&path);
        }
        resp.context_menu(|ui| {
            if ui.button(crate::tl!("New file from it")).clicked() {
                app.new_from_template(&path);
                ui.close();
            }
            if ui.button(crate::tl!("Edit the template itself")).clicked() {
                let path = path.to_string_lossy();
                if app.suite.kind(&path) == Kind::Pdf {
                    app.open_made(&path);
                } else {
                    app.open_file(&path);
                }
                ui.close();
            }
            if ui.button(crate::tl!("Open the templates folder")).clicked() {
                if let (Some(e), Some(_)) = (&app.suite.engines, templates_dir()) {
                    e.reveal(&path);
                }
                ui.close();
            }
            if ui.button(crate::tl!("Move to the recycle bin")).clicked() {
                let done = app.suite.engines.as_ref().map(|e| e.recycle(&path));
                if let Some(Err(e)) = done {
                    app.notify(crate::say!("Could not delete: {e}", e = e));
                }
                ui.data_mut(|d| d.remove::<(f64, Vec<std::path::PathBuf>)>(key));
                ui.close();
            }
        });
    }
}

fn lately(app: &mut DocumentalApp, ui: &mut egui::Ui, t: &Tokens) {
    let made: Vec<super::Made> = app.suite.kept.made.iter().take(6).cloned().collect();
    let opened = app.suite.kept.opened.clone();
    heading(ui, crate::tl!("Recent files"));
    if made.is_empty() && opened.is_empty() {
        ui.label(egui::RichText::new(crate::tl!("What you open and what Documental makes shows here. You can also drop any file anywhere in the window.")).color(t.text_muted));
        return;
    }
    let mut forget = None;
    for m in &made {
        let (icon, hue) = if m.failed { ("triangle-alert", RED) } else { icon_of(app.suite.kind(&m.output)) };
        let name = file_name(if m.failed { &m.source } else { &m.output });
        let resp = row(ui, icon, hue, &name, &if m.failed { crate::say!("Failed: {value}", value = m.title) } else { m.title.clone() }, 34.0);
        let resp = if m.note.is_empty() { resp } else { resp.on_hover_text(&m.note) };
        if resp.clicked() {
            if m.failed {
                app.notify(m.note.clone());
            } else if std::path::Path::new(&m.output).exists() {
                app.open_made(&m.output);
            } else {
                forget = Some(m.output.clone());
            }
        }
        if !m.failed {
            resp.context_menu(|ui| {
                if ui.button(crate::tl!("Show in its folder")).clicked() {
                    if let Some(e) = &app.suite.engines {
                        e.reveal(std::path::Path::new(&m.output));
                    }
                    ui.close();
                }
            });
        }
    }
    for path in &opened {
        let (icon, hue) = icon_of(app.suite.kind(path));
        let folder = std::path::Path::new(path).parent().map(|p| file_name(&p.to_string_lossy())).unwrap_or_default();
        let resp = row(ui, icon, hue, &file_name(path), &folder, 34.0).on_hover_text(path);
        if resp.clicked() {
            if std::path::Path::new(path).exists() {
                app.open_file(path);
            } else {
                forget = Some(path.clone());
            }
        }
    }
    if let Some(gone) = forget {
        app.suite.kept.made.retain(|m| m.output != gone);
        app.suite.kept.opened.retain(|p| *p != gone);
        app.suite.keep();
        app.notify(crate::say!("The file is no longer there: {name}", name = file_name(&gone)));
    }
    ui.horizontal(|ui| {
        if widgets::ghost_button(ui, "trash-2", crate::tl!("Clear the list")).clicked() {
            app.suite.kept.made.clear();
            app.suite.kept.opened.clear();
            app.suite.keep();
        }
    });
}

impl DocumentalApp {
    pub(crate) fn picture_endings(app: &DocumentalApp) -> Vec<String> {
        app.suite.pictures_kinds.iter().map(|e| e.trim_start_matches('.').to_string()).collect()
    }

    /// Choose one file of a kind, then go on with it.
    pub(crate) fn pick_one(&mut self, name: &str, endings: impl Fn(&DocumentalApp) -> Vec<String>, then: fn(&mut DocumentalApp, &str)) {
        let dialog = rfd::AsyncFileDialog::new().add_filter(name, &endings(self));
        self.ask(crate::pickers::Ask::File(dialog), None, move |app, files| {
            if let Some(f) = files.first() {
                then(app, &f.to_string_lossy());
            }
        });
    }

    /// A blank A4 page.
    pub(crate) fn new_page(&mut self) {
        let created = self.session.create_blank(595.276, 841.89, 1).map_err(|e| e.to_string());
        if let Err(e) = self.open_created_bytes(crate::tl!("New document.pdf"), created) {
            self.notify(crate::say!("Could not create the document: {e}", e = e));
        }
    }
}
