use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use documental_engine::commands::COMMANDS;
use documental_engine::{DocId, Edit};
use serde_json::{Value, json};

use super::{Stand, changes_content, is_ours, same_file};
use crate::editing::SaveTarget;
use crate::suite::{Engines, State, Tell};
use crate::{DocumentalApp, LeftPanel, Mode, OpenOutcome, QuickTool};

const PDF: &[u8] = include_bytes!("../../../tests/data/form.pdf");

/// Engines that copy files instead of rebuilding them, and remember what they were asked.
struct Pretend {
    data: PathBuf,
    asked: Arc<Mutex<Vec<(String, Value)>>>,
    fails: Option<&'static str>,
}

impl Engines for Pretend {
    fn call(&self, task: &str, args: &Value, _: Tell) -> Result<Value, String> {
        self.asked.lock().unwrap().push((task.into(), args.clone()));
        let file = PathBuf::from(args.get("file").and_then(Value::as_str).unwrap_or_default());
        let stem = file.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let given = |key: &str| args.get(key).and_then(Value::as_str).map(PathBuf::from);
        match task {
            "kinds" => Ok(json!({ "pictures": [".png"], "documents": [".docx", ".doc"], "saves": { ".docx": ".docx", ".doc": ".docx" } })),
            "save_document" => {
                if let Some(e) = self.fails {
                    return Err(e.into());
                }
                let out = given("dest").unwrap();
                std::fs::write(&out, b"the document, edited").unwrap();
                Ok(json!({ "output": out, "way": "own", "notes": [] }))
            }
            "view_document" => {
                let dir = self.data.join("view").join("docs").join("k");
                std::fs::create_dir_all(&dir).unwrap();
                std::fs::write(dir.join("source.txt"), file.to_str().unwrap()).unwrap();
                let out = dir.join(format!("{stem}.pdf"));
                std::fs::write(&out, PDF).unwrap();
                Ok(json!({ "output": out, "notes": [], "made": true }))
            }
            "editable" => {
                if let Some(e) = self.fails {
                    return Err(e.into());
                }
                let end = if args.get("view").is_some_and(|v| !v.is_null()) { "converted" } else { "editable" };
                let out = file.with_file_name(format!("{stem} - {end}.pdf"));
                std::fs::copy(given("state").or_else(|| given("view")).unwrap_or(file.clone()), &out).unwrap();
                std::fs::write(
                    self.data.join("copies.json"),
                    json!({ out.to_str().unwrap(): { "source": file, "document": end == "converted" } }).to_string(),
                )
                .unwrap();
                Ok(json!({ "output": out, "notes": [], "made": true }))
            }
            _ => Ok(Value::Null),
        }
    }
    fn record(&self) -> Result<(), String> {
        Err(String::new())
    }
    fn recorded(&self) -> Result<PathBuf, String> {
        Err(String::new())
    }
    fn data(&self) -> PathBuf {
        self.data.clone()
    }
    fn reveal(&self, _: &Path) {}
    fn recycle(&self, _: &Path) -> Result<(), String> {
        Ok(())
    }
    fn show(&self, _: State) {}
}

struct Desk {
    app: DocumentalApp,
    dir: PathBuf,
    asked: Arc<Mutex<Vec<(String, Value)>>>,
}

impl Drop for Desk {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn desk(name: &str, fails: Option<&'static str>) -> Desk {
    let dir = std::env::temp_dir().join(format!("documental-copy-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(dir.join("papers")).unwrap();
    std::fs::write(dir.join("papers").join("paper.pdf"), PDF).unwrap();
    std::fs::write(dir.join("papers").join("letter.docx"), b"a document").unwrap();
    let asked = Arc::new(Mutex::new(Vec::new()));
    let mut app = DocumentalApp::new();
    app.run_inline = true;
    app.set_engines(Arc::new(Pretend { data: dir.join("data"), asked: Arc::clone(&asked), fails }));
    let mut desk = Desk { app, dir, asked };
    desk.settle();
    desk
}

impl Desk {
    fn file(&self, name: &str) -> String {
        self.dir.join("papers").join(name).to_string_lossy().into_owned()
    }
    /// What a few frames do.
    fn settle(&mut self) {
        for _ in 0..4 {
            self.app.suite_poll();
            self.app.suite_guard_edit();
        }
    }
    fn open(&mut self, name: &str) -> DocId {
        let file = self.file(name);
        self.app.open_file(&file);
        self.settle();
        self.app.active_ids().expect("a tab").1
    }
    fn path(&self) -> String {
        let (_, id) = self.app.active_ids().unwrap();
        self.app.session.get(id).unwrap().path.clone().unwrap()
    }
    fn folder(&self) -> Vec<String> {
        let mut names: Vec<String> =
            std::fs::read_dir(self.dir.join("papers")).unwrap().flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect();
        names.sort();
        names
    }
    fn copies_asked(&self) -> usize {
        self.asked.lock().unwrap().iter().filter(|(t, _)| t == "editable").count()
    }
    fn original_is_whole(&self) {
        assert_eq!(std::fs::read(self.file("paper.pdf")).unwrap(), PDF, "the original was written over");
        assert_eq!(std::fs::read(self.file("letter.docx")).unwrap(), b"a document");
    }
    fn change(&mut self) {
        assert!(self.app.apply_edit(Edit::InsertBlankPage { at: 0, width: 300.0, height: 400.0 }));
    }
}

#[test]
fn names_documental_gives_are_known_numbered_too() {
    for ours in ["a - editable.pdf", "a - edited.pdf", "تقرير - edited (12).pdf", "a - text.pdf", "a - converted (2).pdf"] {
        assert!(is_ours(Path::new(ours)), "{ours}");
    }
    for theirs in ["a.pdf", "a (2).pdf", "edited.pdf", "a - editable copy.pdf", "a - edited (x).pdf", "a - edited ().pdf"] {
        assert!(!is_ours(Path::new(theirs)), "{theirs}");
    }
}

#[test]
fn opening_and_closing_leaves_the_folder_as_it_was() {
    let mut d = desk("look", None);
    let before = d.folder();
    for name in ["paper.pdf", "letter.docx"] {
        d.open(name);
        assert_ne!(d.app.mode, Mode::Edit);
        d.app.close_tab(0);
        d.settle();
    }
    assert_eq!((d.folder(), d.copies_asked()), (before, 0));
    d.original_is_whole();
}

/// Each way into editing makes the copy, shows it in the same tab and ends in editing.
#[test]
fn every_way_into_editing_makes_the_copy_first() {
    type Way = (&'static str, fn(&mut DocumentalApp));
    let ways: [Way; 11] = [
        ("the Edit tab", |a| a.switch_mode(Mode::Edit, true)),
        ("the workspace", |a| a.select_mode(Mode::Edit)),
        ("the mode alone", |a| a.enter_mode(Mode::Edit)),
        ("All tools", |a| a.select_tool("edit")),
        ("the palette", |a| a.run_command("edit.edit_text")),
        ("a shortcut", |a| {
            a.execute("edit.text");
        }),
        ("control: mode", |a| a.set_option("mode", "edit").unwrap()),
        ("control: tool", |a| a.set_option("tool", "edit").unwrap()),
        ("control: quick edit", |a| a.set_option("quick", "edit-text").unwrap()),
        ("control: quick add", |a| a.set_option("quick", "add-text").unwrap()),
        ("a picked tool", |a| a.quick_tool = QuickTool::EditText),
    ];
    for (n, (way, go)) in ways.into_iter().enumerate() {
        let mut d = desk(&format!("way{n}"), None);
        let id = d.open("paper.pdf");
        go(&mut d.app);
        d.settle();
        assert_eq!(d.copies_asked(), 1, "{way}");
        assert_eq!(d.app.active_ids().unwrap().1, id, "{way}: another tab");
        assert!(d.path().ends_with("paper - editable.pdf"), "{way}: {}", d.path());
        let editing =
            d.app.mode == Mode::Edit || matches!(d.app.quick_tool, QuickTool::EditText | QuickTool::AddText) || d.app.left == LeftPanel::Tool("edit");
        assert!(editing, "{way}: not editing after the copy came");
        d.original_is_whole();
    }
}

/// Every command of the catalogue: one that changes a page's content waits for the copy, the rest leave
/// the file alone.
#[test]
fn every_command_is_sorted() {
    for spec in COMMANDS.iter().filter(|c| c.id.starts_with("edit.")) {
        let looks = matches!(
            spec.id,
            "edit.undo" | "edit.redo" | "edit.find" | "edit.advanced_search" | "edit.copy" | "edit.column_select" | "edit.snapshot" | "edit.attach"
        );
        assert_eq!(changes_content(spec.id), !looks, "{}", spec.id);
    }
    let mut d = desk("commands", None);
    d.open("paper.pdf");
    d.app.execute("edit.watermark");
    d.settle();
    assert_eq!(d.copies_asked(), 1);
}

#[test]
fn an_edit_from_elsewhere_lands_on_the_copy() {
    let mut d = desk("held", None);
    let id = d.open("paper.pdf");
    let shape = a_shape();
    assert!(!d.app.apply_edit(Edit::AddShape { page: 0, shape }));
    d.settle();
    assert!(d.path().ends_with(" - editable.pdf"));
    assert!(d.app.session.get(id).unwrap().dirty, "the edit was made on the copy");
    d.original_is_whole();
}

fn a_shape() -> documental_engine::NewShape {
    documental_engine::NewShape {
        kind: documental_engine::ShapeKind::Rectangle,
        from: [100.0, 100.0],
        to: [200.0, 150.0],
        stroke: [1.0, 0.0, 0.0],
        fill: None,
        width: 2.0,
    }
}

#[test]
fn a_document_is_edited_on_a_pdf_beside_it() {
    let mut d = desk("doc", None);
    let id = d.open("letter.docx");
    assert_eq!(d.app.stand(id), Stand::Document(PathBuf::from(d.file("letter.docx"))));
    assert_eq!(d.app.current_file(), Some(PathBuf::from(d.file("letter.docx"))));
    assert_eq!(d.app.recent[0].path, d.file("letter.docx"), "the lists name the user's file");
    d.app.switch_mode(Mode::Edit, true);
    d.settle();
    assert!(d.path().ends_with("letter - converted.pdf"));
    assert_eq!(d.app.mode, Mode::Edit);
    d.original_is_whole();
}

#[test]
fn a_failed_or_stopped_copy_leaves_the_file_open_for_reading() {
    for why in ["stopped", "الملف تالف"] {
        let mut d = desk("fails", Some(why));
        d.open("paper.pdf");
        d.app.switch_mode(Mode::Edit, true);
        d.settle();
        assert_ne!(d.app.mode, Mode::Edit);
        assert_eq!(d.app.quick_tool, QuickTool::Select);
        assert!(same_file(&d.path(), &d.file("paper.pdf")));
        assert_eq!(d.copies_asked(), 1, "asked once, not each frame");
        assert!(d.app.toast.is_some());
    }
}

#[test]
fn work_done_before_edit_reaches_the_copy() {
    let mut d = desk("state", None);
    let id = d.open("paper.pdf");
    d.change();
    let pages = d.app.session.get(id).unwrap().info.pages.len();
    d.app.switch_mode(Mode::Edit, true);
    d.settle();
    assert_eq!(d.app.session.get(id).unwrap().info.pages.len(), pages);
    assert!(d.asked.lock().unwrap().iter().any(|(t, a)| t == "editable" && a["state"].is_string()));
    d.original_is_whole();
}

#[test]
fn another_tab_does_not_inherit_editing() {
    let mut d = desk("tabs", None);
    d.open("paper.pdf");
    d.app.switch_mode(Mode::Edit, true);
    d.settle();
    std::fs::write(d.file("second.pdf"), PDF).unwrap();
    d.app.default_mode = Mode::Edit;
    d.open("second.pdf");
    assert_eq!((d.copies_asked(), d.app.mode), (1, Mode::AllTools));
}

/// Each way a tab is saved: an original's first save is a new file, and the tab moves to it.
#[test]
fn no_save_writes_over_an_original() {
    type Save = (&'static str, fn(&mut Desk));
    let saves: [Save; 6] = [
        ("Ctrl+S", |d| {
            d.app.execute("file.save");
        }),
        ("Save As to its own name", |d| {
            d.app.save_override = Some(d.file("paper.pdf"));
            d.app.save_active(SaveTarget::As);
        }),
        ("Save As to its own name in other letters", |d| {
            d.app.save_override = Some(d.file("PAPER.PDF"));
            d.app.save_active(SaveTarget::As);
        }),
        ("closing the tab", |d| {
            let i = d.app.active.unwrap();
            d.app.request_close_tab(i);
            d.app.resolve_close(&egui::Context::default(), Some(true));
        }),
        ("after the file changed on disk", |d| {
            // Another program wrote it since: still not ours to write over.
            d.app.watch.known_as(d.app.views[0].id, None);
            d.app.save_active(SaveTarget::InPlace);
        }),
        ("after a crash", |d| {
            let id = d.app.views[0].id;
            let path = d.app.session.get(id).unwrap().path.clone();
            d.app.session.mark_recovered(id, path);
            d.app.save_active(SaveTarget::InPlace);
        }),
    ];
    for (n, (how, save)) in saves.into_iter().enumerate() {
        let mut d = desk(&format!("save{n}"), None);
        d.open("paper.pdf");
        d.change();
        save(&mut d);
        d.original_is_whole();
        assert!(d.folder().contains(&"paper - edited.pdf".to_string()), "{how}: {:?}", d.folder());
        if !d.app.views.is_empty() {
            assert!(d.path().ends_with("paper - edited.pdf"), "{how}");
            // From here on it is Documental's own file, saved where it is.
            d.app.save_override = None;
            d.change();
            d.app.save_active(SaveTarget::InPlace);
            assert_eq!(d.folder().len(), 3, "{how}: {:?}", d.folder());
        }
    }
}

#[test]
fn a_document_looked_at_is_saved_beside_it() {
    let mut d = desk("docsave", None);
    d.open("letter.docx");
    d.change();
    assert!(d.app.save_active(SaveTarget::InPlace));
    assert!(d.path().ends_with("letter - edited.pdf"));
    assert_eq!(d.folder(), ["letter - edited.pdf", "letter.docx", "paper.pdf"]);
    d.original_is_whole();
}

#[test]
fn an_earlier_edited_file_is_not_written_over() {
    let mut d = desk("taken", None);
    std::fs::write(d.file("paper - edited.pdf"), b"earlier work").unwrap();
    d.open("paper.pdf");
    d.change();
    assert!(d.app.save_active(SaveTarget::InPlace));
    assert!(d.path().ends_with("paper - edited (2).pdf"));
    assert_eq!(std::fs::read(d.file("paper - edited.pdf")).unwrap(), b"earlier work");
}

#[test]
fn a_result_and_a_template_are_edited_where_they_are() {
    let mut d = desk("own", None);
    let file = d.file("paper.pdf");
    d.app.open_made(&file);
    d.settle();
    d.app.switch_mode(Mode::Edit, true);
    d.settle();
    assert_eq!((d.copies_asked(), d.app.mode), (0, Mode::Edit));
}

#[test]
fn a_file_handed_in_before_the_kinds_are_known_opens_after() {
    let mut d = desk("early", None);
    std::fs::write(d.file("old.doc"), b"x").unwrap();
    d.app.suite.pictures_kinds.clear();
    d.app.suite.documents_kinds.clear();
    let file = d.file("old.doc");
    d.app.open_file(&file);
    assert!(d.app.views.is_empty());
    let data = d.dir.join("data");
    d.app.set_engines(Arc::new(Pretend { data, asked: Arc::clone(&d.asked), fails: None }));
    d.settle();
    assert_eq!(d.app.current_file(), Some(PathBuf::from(&file)));
}

#[test]
fn the_plain_editor_is_as_it_was() {
    let mut app = DocumentalApp::new();
    let file = std::env::temp_dir().join(format!("documental-plain-{}.pdf", std::process::id()));
    std::fs::write(&file, PDF).unwrap();
    assert_eq!(app.open_path(file.to_str().unwrap()), OpenOutcome::Opened);
    let id = app.active_ids().unwrap().1;
    assert_eq!((app.stand(id), app.needs_copy(id)), (Stand::Own, false));
    let _ = std::fs::remove_file(file);
}

/// An edited document goes into its own format, beside it; its next saves go to the same file, and the PDF it
/// is edited on is written with each.
#[test]
fn an_edited_document_is_saved_in_its_own_format() {
    let mut d = desk("own-format", None);
    let id = d.open("letter.docx");
    assert_eq!(d.app.document_behind(id), None, "only looked at");
    d.app.execute("edit.edit_text");
    d.settle();
    assert!(d.path().ends_with("letter - converted.pdf"), "{}", d.path());
    let (source, format) = d.app.document_behind(id).expect("the document behind the copy");
    assert_eq!((source.to_string_lossy().into_owned(), format.as_str()), (d.file("letter.docx"), ".docx"));
    d.change();
    // Asked for the original's own name: a new file beside it.
    let original = PathBuf::from(d.file("letter.docx"));
    assert!(d.app.save_document_to(id, &source, &format, &original, SaveTarget::InPlace, Box::new(|_| {})));
    d.settle();
    d.original_is_whole();
    assert!(d.folder().contains(&"letter - edited.docx".to_string()), "{:?}", d.folder());
    assert!(!d.app.session.get(id).unwrap().dirty, "the copy is written too");
    let before = d.folder().len();
    d.change();
    assert!(d.app.save_active(SaveTarget::InPlace), "asked again where to save");
    d.settle();
    assert_eq!(d.folder().len(), before, "{:?}", d.folder());
    let asked: Vec<Value> = d.asked.lock().unwrap().iter().filter(|(t, _)| t == "save_document").map(|(_, a)| a.clone()).collect();
    assert_eq!(asked.len(), 2);
    assert_eq!((asked[0]["chosen"].as_bool(), asked[1]["chosen"].as_bool()), (Some(true), Some(false)));
    // As PDF: an ordinary file from then on.
    let pdf = PathBuf::from(d.file("letter out.pdf"));
    assert!(d.app.save_document_to(id, &source, &format, &pdf, SaveTarget::As, Box::new(|_| {})));
    assert!(d.path().ends_with("letter out.pdf"));
    assert_eq!(d.app.document_behind(id), None);
}

#[test]
fn a_name_without_the_ending_takes_it() {
    let mut d = desk("own-ending", None);
    let id = d.open("letter.docx");
    d.app.execute("edit.edit_text");
    d.settle();
    let (source, format) = d.app.document_behind(id).unwrap();
    let dest = PathBuf::from(d.file("v1.2"));
    assert!(d.app.save_document_to(id, &source, &format, &dest, SaveTarget::As, Box::new(|_| {})));
    d.settle();
    assert!(d.folder().contains(&"v1.2.docx".to_string()), "{:?}", d.folder());
}
