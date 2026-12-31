//! The user's tasks for the file in front, at the top of the tools pane.

use egui::Color32;

use super::home::{BLUE, GREEN, ORANGE, PURPLE, RED, TEAL};
use super::view::row;
use crate::DocumentalApp;
use crate::theme::{self, Tokens};

#[derive(Clone, Copy)]
enum Do {
    Rebuild,
    Translate,
    Summarize,
    Ask,
    Speak,
    Crop,
    Hide,
    Tools,
    PictureTools,
    Sign,
    Check,
    Dictate,
    SavePicture,
    PictureText,
    Erase,
    Background,
    Clean,
    ToPdf,
    Folder,
    Template,
}

type Row = (Do, &'static str, Color32, &'static str);

const DOCUMENT: [Row; 11] = [
    (Do::Tools, "wrench", BLUE, "PDF tools…"),
    (Do::Translate, "languages", GREEN, "Translate…"),
    (Do::Summarize, "list", PURPLE, "Summarize…"),
    (Do::Ask, "circle-help", BLUE, "Ask the file…"),
    (Do::Speak, "message-square-text", ORANGE, "Read it aloud…"),
    (Do::Sign, "signature", BLUE, "My signature…"),
    (Do::Check, "check-circle-2", GREEN, "Proofread the whole file"),
    (Do::Rebuild, "file-scan", RED, "Rebuild the paper"),
    (Do::SavePicture, "image", TEAL, "Save the page as a picture"),
    (Do::Folder, "folder-open", ORANGE, "Show in its folder"),
    (Do::Template, "star", ORANGE, "Keep as a template"),
];

const PICTURE: [Row; 11] = [
    (Do::SavePicture, "save", TEAL, "Save as a picture"),
    (Do::PictureText, "type", PURPLE, "Edit text in it…"),
    (Do::Erase, "eraser", ORANGE, "Erase something from it…"),
    (Do::Crop, "crop", TEAL, "Crop it…"),
    (Do::Hide, "eye-off", PURPLE, "Hide part of it…"),
    (Do::Background, "squares-subtract", TEAL, "Remove the background"),
    (Do::PictureTools, "sliders-horizontal", BLUE, "Picture tools…"),
    (Do::Clean, "brush-cleaning", GREEN, "Clean the photo of a paper"),
    (Do::Rebuild, "file-scan", RED, "Rebuild the paper"),
    (Do::ToPdf, "file-output", RED, "Turn it into a PDF"),
    (Do::Folder, "folder-open", ORANGE, "Show it in its folder"),
];

pub(crate) fn section(app: &mut DocumentalApp, ui: &mut egui::Ui) {
    if !app.suite.on() || app.active.is_none() {
        return;
    }
    let t = Tokens::get(ui.ctx());
    let picture = app.active_ids().is_some_and(|(_, id)| app.suite.pictures.contains_key(&id));
    let mut act = None;
    ui.label(egui::RichText::new(if picture { crate::tl!("Picture tasks") } else { crate::tl!("File tasks") }).font(theme::semibold(13.0)).color(t.text_muted));
    let dictate = if app.suite.recording.is_some() { crate::tl!("End dictation and write it") } else { crate::tl!("Dictation") };
    for (what, icon, hue, title) in (if picture { &PICTURE } else { &DOCUMENT }).iter().copied().chain([(Do::Dictate, "mic", RED, dictate)]) {
        if row(ui, icon, hue, crate::tl!(title), "", 32.0).clicked() {
            act = Some(what);
        }
    }
    ui.add_space(6.0);
    ui.separator();
    ui.add_space(4.0);
    let Some(act) = act else { return };
    match act {
        Do::Dictate => return app.toggle_dictation(),
        Do::SavePicture => return app.save_as_picture(),
        Do::Template => return app.save_as_template(),
        Do::Folder => {
            match (app.current_file(), &app.suite.engines) {
                (Some(f), Some(e)) => e.reveal(&f),
                _ => app.notify(crate::tl!("The file is not saved yet")),
            }
            return;
        }
        _ => {}
    }
    let Some(file) = app.file_for_task() else { return };
    let make = |app: &mut DocumentalApp, title: &str, module: &str, argv: &[&str]| {
        app.suite_make(title, &file, "run", serde_json::json!({ "module": module, "argv": argv }));
    };
    match act {
        Do::Rebuild => app.convert_files(std::slice::from_ref(&file), true),
        Do::Translate => app.open_tools("pdf", Some("translate"), vec![file]),
        Do::Summarize => app.open_tools("pdf", Some("summarize"), vec![file]),
        Do::Ask => app.open_tools("pdf", Some("ask"), vec![file]),
        Do::Speak => app.open_tools("pdf", Some("speak"), vec![file]),
        Do::Crop => app.open_crop(&file),
        Do::Hide => app.open_hide(&file),
        Do::Tools => app.open_tools("pdf", None, vec![file]),
        Do::PictureTools => app.open_tools("pictures", None, vec![file]),
        Do::Sign => app.open_sign(&file),
        Do::Check => app.check_file(&file),
        Do::PictureText => app.open_picture_text(&file),
        Do::Erase => app.open_erase(&file),
        Do::Background => make(app, crate::tl!("Remove background"), "image_tools", &["nobg", &file]),
        Do::Clean => make(app, crate::tl!("Clean the paper photo"), "photo_to_table", &[&file]),
        Do::ToPdf => make(app, crate::tl!("Turn the picture into a PDF"), "pdf_tools", &["frompics", "--size=image", &file]),
        Do::Dictate | Do::SavePicture | Do::Template | Do::Folder => {}
    }
}
