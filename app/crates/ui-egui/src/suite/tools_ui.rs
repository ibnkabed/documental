//! The tools' window: a list of tools (`engines\tools.json`), the files they take, and their options.

use std::collections::HashMap;

use egui::{Color32, vec2};
use serde_json::{Value, json};

use super::home::{BLUE, icon_of};
use super::view::{head, large, row};
use super::{Kind, Window, file_name, text};
use crate::theme::{self, Tokens};
use crate::{DocumentalApp, icons, widgets};

/// The list of tools, one file shared with the engines' own checks.
const LIST: &str = include_str!("../../../../../engines/tools.json");

fn list() -> &'static Value {
    static TOOLS: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    TOOLS.get_or_init(|| serde_json::from_str(LIST).unwrap_or_default())
}

pub(crate) struct ToolWindow {
    /// "pdf", "pictures" or "documents".
    family: &'static str,
    tool: Option<&'static Value>,
    files: Vec<String>,
    /// What each option holds: a choice's number, or a text.
    chosen: HashMap<String, usize>,
    written: HashMap<String, String>,
    wrong: String,
}

fn items(v: &'static Value, key: &str) -> impl Iterator<Item = &'static Value> {
    v.get(key).and_then(Value::as_array).into_iter().flatten()
}

fn find(family: &str, key: &str) -> Option<&'static Value> {
    items(list(), family).flat_map(|g| items(g, "tools")).find(|t| text(t, "key") == key)
}

/// What `key` of a tool or an option says, in the interface's language.
fn said(v: &'static Value, key: &str) -> &'static str {
    crate::tl!(text(v, key))
}

impl ToolWindow {
    fn choose(&mut self, tool: &'static Value) {
        self.tool = Some(tool);
        self.wrong.clear();
        self.chosen.clear();
        self.written.clear();
        for o in items(tool, "options") {
            if let Some(start) = o.get("text").and_then(Value::as_str) {
                self.written.insert(text(o, "key").to_string(), crate::tl!(start).to_string());
            }
        }
    }

    /// The engine's arguments and the password, or what is missing.
    fn command(&self, tool: &'static Value) -> Result<(Vec<String>, Option<String>), String> {
        let value = |o: &Value| -> String {
            let key = text(o, "key");
            match o.get("values").and_then(Value::as_array) {
                Some(values) => values.get(self.chosen.get(key).copied().unwrap_or(0)).and_then(Value::as_str).map(|v| crate::tl!(v)).unwrap_or_default().to_string(),
                None => self.written.get(key).map(|s| s.trim().to_string()).unwrap_or_default(),
            }
        };
        let options: Vec<(&str, String, &Value)> = items(tool, "options").map(|o| (text(o, "key"), value(o), o)).collect();
        let mut argv = vec![text(tool, "key").to_string()];
        let mut password = None;
        for (key, value, o) in &options {
            let needed = text(o, "needed");
            if !needed.is_empty() && value.is_empty() {
                return Err(crate::tl!(needed).to_string());
            }
            if *key == "_password" {
                password = Some(value.clone()).filter(|v| !v.is_empty());
            } else if key.starts_with('@') {
                // A whole argument, its {name} filled from the option "_name".
                let mut whole = value.clone();
                for (name, given, other) in &options {
                    if let Some(bare) = name.strip_prefix('_') {
                        let hole = format!("{{{bare}}}");
                        if whole.contains(&hole) {
                            if given.is_empty() {
                                return Err(crate::say!("Fill in: {value}", value = crate::tl!(text(other, "label"))));
                            }
                            whole = whole.replace(&hole, given);
                        }
                    }
                }
                // A choice that adds nothing is written as an empty value.
                if !whole.is_empty() {
                    argv.push(whole);
                }
            } else if !key.starts_with('_') && !value.is_empty() {
                argv.push(format!("--{key}={value}"));
            }
        }
        if text(tool, "key") == "protect" {
            let again = options.iter().find(|o| o.0 == "_confirm").map(|o| o.1.as_str()).unwrap_or_default();
            match &password {
                Some(p) if p.chars().count() < 4 => return Err(crate::tl!("The password needs at least four characters").into()),
                Some(p) if p == again => {}
                Some(_) => return Err(crate::tl!("The two passwords differ").into()),
                None => return Err(crate::tl!("Type the password").into()),
            }
        }
        Ok((argv, password))
    }
}

fn number(tool: &Value, key: &str) -> usize {
    tool.get(key).and_then(Value::as_u64).and_then(|n| usize::try_from(n).ok()).unwrap_or(0)
}

fn takes(app: &DocumentalApp, tool: Option<&Value>, family: &str, path: &str) -> bool {
    let wanted = tool.map_or(family, |t| text(t, "takes"));
    match app.suite.kind(path) {
        Kind::Pdf => wanted.starts_with("pdf"),
        Kind::Picture => wanted.contains("pictures"),
        Kind::Document => wanted.contains("documents"),
        Kind::Other => false,
    }
}

/// The window; `None` once it is closed or its work is in the queue.
pub(super) fn show(app: &mut DocumentalApp, ctx: &egui::Context, mut w: ToolWindow) -> Option<ToolWindow> {
    let t = Tokens::get(ctx);
    let mut closed = false;
    let mut go = false;
    let mut add = false;
    let modal = super::view::window(ctx, "suite-tools", |ui| {
        let room = large(ctx).min(vec2(860.0, 640.0));
        ui.set_width(room.x);
        let title = match w.tool {
            Some(tool) => said(tool, "name"),
            None if w.family == "pdf" => crate::tl!("PDF tools"),
            None if w.family == "documents" => crate::tl!("Convert documents"),
            None => crate::tl!("Picture tools"),
        };
        closed = head(ui, title);
        let Some(tool) = w.tool else {
            egui::ScrollArea::vertical().max_height(room.y).show(ui, |ui| {
                for group in items(list(), w.family) {
                    ui.label(egui::RichText::new(said(group, "group")).font(theme::semibold(13.0)).color(t.text_muted));
                    for tool in items(group, "tools") {
                        let resp =
                            row(ui, if crate::i18n::current().rtl() { "chevron-left" } else { "chevron-right" }, BLUE, said(tool, "name"), "", 32.0);
                        let hint = said(tool, "hint");
                        if (if hint.is_empty() { resp } else { resp.on_hover_text(hint) }).clicked() {
                            w.choose(tool);
                        }
                    }
                    ui.add_space(8.0);
                }
            });
            return;
        };
        let hint = said(tool, "hint");
        if !hint.is_empty() {
            ui.label(egui::RichText::new(hint).color(t.text_muted));
            ui.add_space(8.0);
        }
        egui::ScrollArea::vertical().max_height(room.y - 110.0).show(ui, |ui| {
            if text(tool, "takes") != "none" {
                files(ui, &t, app, &mut w, &mut add);
                ui.add_space(10.0);
            }
            for o in items(tool, "options") {
                option(ui, &mut w, o);
            }
        });
        if !w.wrong.is_empty() {
            ui.label(egui::RichText::new(&w.wrong).color(Color32::from_rgb(0xD0, 0x30, 0x30)));
        }
        ui.add_space(10.0);
        ui.horizontal(|ui| {
            go = widgets::pill_button(ui, crate::tl!("Start"), true).clicked();
            if widgets::pill_button(ui, crate::tl!("All tools"), false).clicked() {
                w.tool = None;
            }
        });
    });
    if closed || modal.should_close() {
        return None;
    }
    if add {
        let wanted = w.tool.map_or(w.family, |t| text(t, "takes"));
        let endings = if wanted == "pictures" {
            DocumentalApp::picture_endings(app)
        } else if wanted == "documents" {
            app.suite.documents_kinds.iter().map(|e| e.trim_start_matches('.').to_string()).collect()
        } else {
            let mut e = vec!["pdf".to_string()];
            if w.tool.is_some_and(|t| text(t, "takes").contains("pictures")) {
                e.extend(DocumentalApp::picture_endings(app));
            }
            e
        };
        app.ask(crate::pickers::Ask::Files(rfd::AsyncFileDialog::new().add_filter(crate::tl!("Files"), &endings)), None, |app, files| {
            if let Some(Window::Tool(w)) = &mut app.suite.window {
                w.files.extend(files.iter().map(|f| f.to_string_lossy().into_owned()));
                w.wrong.clear();
            }
        });
    }
    if go && let Some(tool) = w.tool {
        match start(app, &w, tool) {
            Ok(()) => return None,
            Err(e) => w.wrong = e,
        }
    }
    Some(w)
}

fn files(ui: &mut egui::Ui, t: &Tokens, app: &DocumentalApp, w: &mut ToolWindow, add: &mut bool) {
    let (mut gone, mut swap) = (None, None);
    let count = w.files.len();
    for (i, f) in w.files.iter().enumerate() {
        ui.horizontal(|ui| {
            let (icon, hue) = icon_of(app.suite.kind(f));
            ui.add(icons::image(icon, 18.0, hue));
            ui.with_layout(super::view::line(true), |ui| {
                if icons::button(ui, "x", 24.0, false, crate::tl!("Take it off the list")).clicked() {
                    gone = Some(i);
                }
                if count > 1 {
                    if i + 1 < count && icons::button(ui, "chevron-down", 24.0, false, crate::tl!("Move down")).clicked() {
                        swap = Some((i, i + 1));
                    }
                    if i > 0 && icons::button(ui, "chevron-up", 24.0, false, crate::tl!("Move up")).clicked() {
                        swap = Some((i, i - 1));
                    }
                }
                ui.with_layout(super::view::line(false), |ui| {
                    ui.add(egui::Label::new(file_name(f)).truncate()).on_hover_text(f);
                });
            });
        });
    }
    if let Some(i) = gone {
        w.files.remove(i);
    }
    if let Some((a, b)) = swap {
        w.files.swap(a, b);
    }
    if count == 0 {
        ui.label(egui::RichText::new(crate::tl!("No file chosen yet")).color(t.text_muted));
    }
    *add |= widgets::ghost_button(ui, "file-plus", if count == 0 { crate::tl!("Choose files") } else { crate::tl!("Add files") }).clicked();
}

fn option(ui: &mut egui::Ui, w: &mut ToolWindow, o: &'static Value) {
    let key = text(o, "key");
    // An option that fills another's {hole} shows only while that choice is made.
    if let (Some(bare), Some(tool)) = (key.strip_prefix('_'), w.tool) {
        let hole = format!("{{{bare}}}");
        let mut asked = false;
        let mut used = false;
        for other in items(tool, "options").filter(|x| text(x, "key").starts_with('@')) {
            let values: Vec<&str> = items(other, "values").filter_map(Value::as_str).collect();
            asked |= values.iter().any(|v| v.contains(&hole));
            used |= values.get(w.chosen.get(text(other, "key")).copied().unwrap_or(0)).is_some_and(|v| v.contains(&hole));
        }
        if asked && !used {
            return;
        }
    }
    ui.horizontal(|ui| {
        ui.add_sized([260.0, 30.0], egui::Label::new(said(o, "label")).wrap().halign(ui.layout().horizontal_align()));
        let names: Vec<&str> = items(o, "names").filter_map(Value::as_str).map(|n| crate::tl!(n)).collect();
        if names.is_empty() {
            let field = w.written.entry(key.to_string()).or_default();
            ui.add(widgets::line(field).password(o.get("password").is_some()).desired_width(280.0));
        } else {
            let now = w.chosen.entry(key.to_string()).or_insert(0);
            craft_ui::ComboBox::from_id_salt(("suite-option", key)).width(280.0).selected_text(names.get(*now).copied().unwrap_or_default()).show_ui(
                ui,
                |ui| {
                    for (i, name) in names.iter().enumerate() {
                        ui.selectable_value(now, i, *name);
                    }
                },
            );
        }
    });
}

fn start(app: &mut DocumentalApp, w: &ToolWindow, tool: &'static Value) -> Result<(), String> {
    let (least, most) = (number(tool, "min").max(1), number(tool, "max"));
    if text(tool, "takes") == "none" {
        // A tool that makes its file from nothing but its options (a code, a scan).
        let (argv, _) = w.command(tool)?;
        app.suite_make(said(tool, "name"), "", "run", json!({ "module": text(tool, "module"), "argv": argv }));
        return Ok(());
    }
    if w.files.is_empty() {
        return Err(crate::tl!("Choose the files first").into());
    }
    if let Some(odd) = w.files.iter().find(|f| !takes(app, Some(tool), w.family, f)) {
        return Err(crate::say!("This tool does not take {name}", name = file_name(odd)));
    }
    if w.files.len() < least || (most > 0 && w.files.len() > most) {
        return Err(if most > 0 {
            crate::say!("Choose {most} file(s)", most = most)
        } else {
            crate::say!("Choose at least {least} file(s)", least = least)
        });
    }
    let (argv, password) = w.command(tool)?;
    let together = least > 1 || tool.get("together").and_then(Value::as_bool) == Some(true);
    let groups: Vec<Vec<String>> = if together { vec![w.files.clone()] } else { w.files.iter().map(|f| vec![f.clone()]).collect() };
    for files in groups {
        let mut all = argv.clone();
        let source = files.first().cloned().unwrap_or_default();
        all.extend(files);
        app.suite_make(said(tool, "name"), &source, "run", json!({ "module": text(tool, "module"), "argv": all, "password": password }));
    }
    Ok(())
}

impl DocumentalApp {
    /// Open the tools' window, on one tool when `key` names it, with `files` in it.
    pub(crate) fn open_tools(&mut self, family: &'static str, key: Option<&str>, files: Vec<String>) {
        let mut w = ToolWindow { family, tool: None, files, chosen: HashMap::new(), written: HashMap::new(), wrong: String::new() };
        if let Some(tool) = key.and_then(|k| find(family, k)) {
            w.choose(tool);
        }
        self.suite.window = Some(Window::Tool(w));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_tools_options_become_its_arguments() {
        let mut w =
            ToolWindow { family: "pdf", tool: None, files: Vec::new(), chosen: HashMap::new(), written: HashMap::new(), wrong: String::new() };
        let split = find("pdf", "split").expect("split is listed");
        w.choose(split);
        assert_eq!(w.command(split).unwrap().0, ["split", "--each"]);
        w.chosen.insert("@mode".into(), 1);
        assert_eq!(w.command(split).unwrap().0, ["split", "--every=2"]);
        w.chosen.insert("@mode".into(), 2);
        assert!(w.command(split).is_err(), "the groups are not written yet");
        w.written.insert("_groups".into(), "1-3,4-".into());
        assert_eq!(w.command(split).unwrap().0, ["split", "--pages=1-3,4-"]);
    }

    #[test]
    fn a_password_never_becomes_an_argument() {
        let mut w =
            ToolWindow { family: "pdf", tool: None, files: Vec::new(), chosen: HashMap::new(), written: HashMap::new(), wrong: String::new() };
        let protect = find("pdf", "protect").expect("protect is listed");
        w.choose(protect);
        assert!(w.command(protect).is_err());
        w.written.insert("_password".into(), "abcd".into());
        assert!(w.command(protect).is_err(), "it is asked for twice");
        w.written.insert("_confirm".into(), "abcd".into());
        let (argv, password) = w.command(protect).unwrap();
        assert_eq!((argv, password.as_deref()), (vec!["protect".to_string()], Some("abcd")));
    }

    #[test]
    fn a_choice_that_adds_nothing_is_no_argument() {
        let mut w =
            ToolWindow { family: "pictures", tool: None, files: Vec::new(), chosen: HashMap::new(), written: HashMap::new(), wrong: String::new() };
        let adjust = find("pictures", "adjust").expect("adjust is listed");
        w.choose(adjust);
        assert!(w.command(adjust).unwrap().0.iter().all(|a| !a.is_empty()));
        let qr = find("pictures", "qr").expect("qr is listed");
        w.choose(qr);
        assert!(w.command(qr).is_err(), "a code needs its text");
        w.written.insert("text".into(), "INV-1".into());
        assert_eq!(w.command(qr).unwrap().0, ["qr", "--text=INV-1"]);
    }

    #[test]
    fn every_tool_names_its_engine_and_a_value_for_each_name() {
        for tool in ["pdf", "pictures", "documents"].into_iter().flat_map(|f| items(list(), f)).flat_map(|g| items(g, "tools")) {
            assert!(!text(tool, "module").is_empty() && !text(tool, "name").is_empty(), "{tool}");
            for o in items(tool, "options") {
                assert_eq!(items(o, "names").count(), items(o, "values").count(), "{o}");
            }
        }
    }
}
