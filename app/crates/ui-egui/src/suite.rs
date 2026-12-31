//! Documental's own work around the editor: the user's tasks (converting,
//! rebuilding, translating, dictation, pictures, signatures, templates), the queue they wait in, and
//! what was made lately. The work itself is done by [`Engines`], which the desktop app hands in, so
//! this crate needs none of them to build or to be tested.

use std::collections::{HashMap, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, Sender};
use std::sync::{Arc, Mutex, PoisonError};

use documental_engine::DocId;
use serde_json::{Value, json};

use crate::DocumentalApp;

mod closeness;
mod copy;
mod crop;
mod erase;
pub mod home;
mod models_ui;
mod own_format;
mod panel;
mod picture_text;
mod sign;
mod tools_ui;
mod view;
mod writing_ui;

pub(crate) use closeness::show as show_closeness;
pub(crate) use copy::{Stand, changes_content};
pub(crate) use panel::section as panel_section;

/// Gets each line an engine reports while it works.
pub type Tell = Arc<dyn Fn(&str) + Send + Sync>;

/// What the desktop app gives this part: the engines, the microphone and the shell.
pub trait Engines: Send + Sync {
    /// Do `task` with `args` and wait for its answer (called on a thread of its own).
    ///
    /// # Errors
    /// What to tell the user, in the window's language.
    fn call(&self, task: &str, args: &Value, tell: Tell) -> Result<Value, String>;
    /// Start recording the microphone.
    ///
    /// # Errors
    /// Why the microphone did not start.
    fn record(&self) -> Result<(), String>;
    /// Stop recording; the sound file.
    ///
    /// # Errors
    /// Why there is nothing to hear.
    fn recorded(&self) -> Result<PathBuf, String>;
    /// Where this part keeps its own notes.
    fn data(&self) -> PathBuf;
    /// Show a file in its folder.
    fn reveal(&self, path: &Path);
    /// Move a file to the recycle bin.
    ///
    /// # Errors
    /// Why it stayed.
    fn recycle(&self, path: &Path) -> Result<(), String>;
    /// The window's language now: what the engines and the icon's menu say follows it.
    fn language(&self, _code: &str) {}
    /// What the icon beside the clock should show from now on.
    fn show(&self, state: State);
}

/// What the app is doing, for the icon beside the clock.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum State {
    #[default]
    Ready,
    Working,
    /// A model is being downloaded.
    Fetching,
}

pub(crate) type Then = Box<dyn FnOnce(&mut DocumentalApp, Result<Value, String>) + Send>;

/// Work waiting its turn.
struct Job {
    title: String,
    source: String,
    task: &'static str,
    args: Value,
    then: Then,
}

/// The work being done now.
struct Running {
    title: String,
    source: String,
    stage: Arc<Mutex<String>>,
    since: web_time::Instant,
    stopping: bool,
}

struct Reply {
    /// It was the running job (not a question asked beside it).
    job: bool,
    result: Result<Value, String>,
    then: Then,
}

/// Something made lately.
#[derive(Clone, Debug, Default, serde::Serialize, serde::Deserialize)]
pub struct Made {
    pub source: String,
    pub output: String,
    pub title: String,
    pub note: String,
    pub failed: bool,
}

/// A picture open in a tab: a page that holds it, and the file it came from.
#[derive(Clone, Debug)]
pub struct PictureTab {
    pub file: PathBuf,
    /// The page's resolution: at it, the page has the picture's own pixels.
    pub dpi: f64,
}

/// This part's settings and lists, kept in `suite.json`.
#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Kept {
    /// Open what a task made.
    pub open_result: bool,
    pub made: Vec<Made>,
    /// The files the user opened, latest first (theirs, not the copies made of them).
    pub opened: Vec<String>,
    /// How far a dictated text is changed: "fix" or "polish".
    pub level: String,
}

impl Default for Kept {
    fn default() -> Self {
        Self { open_result: true, made: Vec::new(), opened: Vec::new(), level: "fix".into() }
    }
}

const KEPT_MADE: usize = 30;
const KEPT_OPENED: usize = 14;

pub(crate) enum Window {
    Tool(tools_ui::ToolWindow),
    Crop(crop::CropWindow),
    Erase(erase::EraseWindow),
    PictureText(picture_text::TextWindow),
    Sign(sign::SignWindow),
    Dictation(writing_ui::DictationWindow),
    Marks(writing_ui::MarksWindow),
    Models(models_ui::ModelsWindow),
}

pub struct Suite {
    pub(crate) engines: Option<Arc<dyn Engines>>,
    answers: (Sender<Reply>, Receiver<Reply>),
    queue: VecDeque<Job>,
    running: Option<Running>,
    /// The model being downloaded.
    fetching: Option<models_ui::Fetching>,
    pub(crate) window: Option<Window>,
    pub(crate) pictures: HashMap<DocId, PictureTab>,
    pub kept: Kept,
    /// The microphone is on since.
    pub(crate) recording: Option<web_time::Instant>,
    pictures_kinds: Vec<String>,
    documents_kinds: Vec<String>,
    /// The ending an edited document is saved with, by its own.
    saves: HashMap<String, String>,
    /// The document file each tab was last saved to.
    saved_as: HashMap<DocId, String>,
    /// Files Documental wrote since it started, whatever they are called: not the user's originals.
    own: Vec<String>,
    /// The tabs whose editable copy is being made.
    copying: Vec<DocId>,
    /// How close each editing copy is to its original; `None` while it is measured.
    closeness: HashMap<DocId, Option<closeness::Closeness>>,
    /// The tab in front at the last frame.
    front: Option<DocId>,
    /// Files handed in before the engines said which kinds they open.
    early: Vec<String>,
    /// Set by the tray's last item: the next close ends the app instead of hiding it.
    pub(crate) leaving: bool,
    /// The window is hidden and only the icon beside the clock shows.
    pub(crate) hidden: bool,
    /// The text box last typed in, for dictated words.
    pub(crate) last_box: Option<egui::Id>,
    /// Words to put in that box once it has the keyboard again.
    pub(crate) typing: Option<(egui::Id, String)>,
}

impl Default for Suite {
    fn default() -> Self {
        Self {
            engines: None,
            answers: std::sync::mpsc::channel(),
            queue: VecDeque::new(),
            running: None,
            fetching: None,
            window: None,
            pictures: HashMap::new(),
            kept: Kept::default(),
            recording: None,
            pictures_kinds: Vec::new(),
            documents_kinds: Vec::new(),
            saves: HashMap::new(),
            saved_as: HashMap::new(),
            own: Vec::new(),
            copying: Vec::new(),
            closeness: HashMap::new(),
            front: None,
            early: Vec::new(),
            leaving: false,
            hidden: false,
            last_box: None,
            typing: None,
        }
    }
}

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v.get(key).and_then(Value::as_str).unwrap_or_default()
}

fn file_name(path: &str) -> String {
    Path::new(path).file_name().map_or_else(|| path.to_string(), |n| n.to_string_lossy().into_owned())
}

fn extension(path: &str) -> String {
    Path::new(path).extension().map(|e| format!(".{}", e.to_string_lossy().to_lowercase())).unwrap_or_default()
}

/// What a file is to Documental.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    Pdf,
    Picture,
    Document,
    Other,
}

impl Suite {
    pub fn on(&self) -> bool {
        self.engines.is_some()
    }

    /// Something is being made, or waits to be.
    pub fn busy(&self) -> bool {
        self.running.is_some() || !self.queue.is_empty()
    }

    pub(crate) fn kind(&self, path: &str) -> Kind {
        let ext = extension(path);
        if ext == ".pdf" {
            Kind::Pdf
        } else if self.pictures_kinds.contains(&ext) {
            Kind::Picture
        } else if self.documents_kinds.contains(&ext) {
            Kind::Document
        } else {
            Kind::Other
        }
    }

    pub(crate) fn data(&self) -> Option<PathBuf> {
        self.engines.as_ref().map(|e| e.data())
    }

    fn keep(&self) {
        let Some(dir) = self.data() else { return };
        let write = || -> std::io::Result<()> {
            std::fs::create_dir_all(&dir)?;
            let new = dir.join("suite.json.new");
            std::fs::write(&new, serde_json::to_vec_pretty(&self.kept)?)?;
            std::fs::rename(new, dir.join("suite.json"))
        };
        if let Err(e) = write() {
            log::warn!("the lists of what was made were not kept: {e}");
        }
    }

    pub(crate) fn remember_opened(&mut self, path: &str) {
        self.kept.opened.retain(|p| !p.eq_ignore_ascii_case(path));
        self.kept.opened.insert(0, path.to_string());
        self.kept.opened.truncate(KEPT_OPENED);
        self.keep();
    }

    fn remember_made(&mut self, made: Made) {
        self.kept.made.retain(|m| m.failed || m.output != made.output);
        self.kept.made.insert(0, made);
        self.kept.made.truncate(KEPT_MADE);
        self.keep();
    }
}

/// The folder of the user's templates; made when first needed.
pub(crate) fn templates_dir() -> Option<PathBuf> {
    std::env::home_dir().map(|h| h.join("Documents").join("Documental Templates"))
}

pub(crate) fn templates() -> Vec<PathBuf> {
    let Some(dir) = templates_dir() else { return Vec::new() };
    let mut found: Vec<PathBuf> =
        std::fs::read_dir(dir).into_iter().flatten().flatten().map(|e| e.path()).filter(|p| p.is_file()).take(200).collect();
    found.sort();
    found
}

/// `name` in `dir`, numbered when it is taken.
pub(crate) fn free_name(dir: &Path, stem: &str, ext: &str) -> PathBuf {
    let first = dir.join(format!("{stem}.{ext}"));
    if !first.exists() {
        return first;
    }
    (2..10_000).map(|n| dir.join(format!("{stem} ({n}).{ext}"))).find(|p| !p.exists()).unwrap_or(first)
}

impl DocumentalApp {
    /// Hand in the engines: from here on the user's tasks show and work.
    pub fn set_engines(&mut self, engines: Arc<dyn Engines>) {
        let kept = std::fs::read(engines.data().join("suite.json")).ok().and_then(|b| serde_json::from_slice::<Kept>(&b).ok());
        let first = kept.is_none();
        self.suite.kept = kept.unwrap_or_default();
        self.suite.engines = Some(engines);
        if first {
            // English to begin with, whatever the system's language; Settings changes it.
            if self.language == crate::i18n::AUTO {
                self.language = "en".into();
            }
            self.suite.keep();
        }
        self.suite_ask("kinds", json!({}), |app, answer| {
            let list = |v: &Value, key: &str| -> Vec<String> {
                v.get(key).and_then(Value::as_array).into_iter().flatten().filter_map(|e| e.as_str().map(str::to_string)).collect()
            };
            match answer {
                Ok(v) => {
                    app.suite.pictures_kinds = list(&v, "pictures");
                    app.suite.documents_kinds = list(&v, "documents");
                    app.suite.saves = v.get("saves").and_then(|s| serde_json::from_value(s.clone()).ok()).unwrap_or_default();
                    app.suite_ask("warm", json!({}), |_, _| {});
                    for path in std::mem::take(&mut app.suite.early) {
                        app.open_file(&path);
                    }
                }
                Err(e) => app.notify(crate::say!("Documental's engines did not start: {e}", e = e)),
            }
        });
    }

    fn suite_start(&mut self, job: bool, task: &'static str, args: Value, stage: Option<Arc<Mutex<String>>>, then: Then) {
        let Some(engines) = self.suite.engines.clone() else { return };
        let (tx, ctx) = (self.suite.answers.0.clone(), self.ctx.clone());
        let work = move || {
            let woken = ctx.clone();
            let tell: Tell = Arc::new(move |line: &str| {
                if let (Some(stage), Some(said)) = (&stage, line.strip_prefix("STAGE:")) {
                    *stage.lock().unwrap_or_else(PoisonError::into_inner) = said.trim().to_string();
                    if let Some(ctx) = &woken {
                        ctx.request_repaint();
                    }
                }
            });
            let result = engines.call(task, &args, tell);
            let _ = tx.send(Reply { job, result, then });
            if let Some(ctx) = &ctx {
                ctx.request_repaint();
            }
        };
        if self.run_inline {
            work();
        } else if let Err(e) = std::thread::Builder::new().name(format!("suite-{task}")).spawn(work) {
            self.notify_error(e);
        }
    }

    /// Ask an engine something small, beside whatever is being made.
    pub(crate) fn suite_ask(
        &mut self,
        task: &'static str,
        args: Value,
        then: impl FnOnce(&mut DocumentalApp, Result<Value, String>) + Send + 'static,
    ) {
        self.suite_start(false, task, args, None, Box::new(then));
    }

    /// Put work in the queue: one thing is made at a time.
    pub(crate) fn suite_work(
        &mut self,
        title: impl Into<String>,
        source: impl Into<String>,
        task: &'static str,
        args: Value,
        then: impl FnOnce(&mut DocumentalApp, Result<Value, String>) + Send + 'static,
    ) {
        self.suite.queue.push_back(Job { title: title.into(), source: source.into(), task, args, then: Box::new(then) });
        self.suite_next();
    }

    fn suite_next(&mut self) {
        if self.suite.running.is_some() {
            return;
        }
        self.suite_state();
        let Some(job) = self.suite.queue.pop_front() else { return };
        let stage = Arc::new(Mutex::new(String::new()));
        self.suite.running =
            Some(Running { title: job.title, source: job.source, stage: stage.clone(), since: web_time::Instant::now(), stopping: false });
        self.suite_start(true, job.task, job.args, Some(stage), job.then);
    }

    /// Ask the running work to stop; it does at its next step.
    fn suite_stop(&mut self) {
        if let Some(r) = &mut self.suite.running {
            r.stopping = true;
        }
        self.suite_ask("stop", json!({}), |_, _| {});
    }

    /// Each frame: the answers that came.
    pub(crate) fn suite_poll(&mut self) {
        while let Ok(reply) = self.suite.answers.1.try_recv() {
            if reply.job {
                self.suite.running = None;
            }
            // A task that lacks its model says which: the models are shown with it in front.
            let lacks = reply.result.as_ref().err().and_then(|e| models_ui::lacking(e));
            (reply.then)(self, match &lacks {
                Some((_, said)) => Err(said.clone()),
                None => reply.result,
            });
            if let Some((key, _)) = lacks {
                self.open_models(Some(key));
            }
            if reply.job {
                self.suite_next();
            }
        }
        if self.suite.recording.is_some_and(|since| since.elapsed().as_secs() >= writing_ui::LONGEST_RECORDING) {
            self.stop_dictation();
        }
        let open: Vec<DocId> = self.views.iter().map(|v| v.id).collect();
        self.suite.pictures.retain(|id, _| open.contains(id));
        self.suite.closeness.retain(|id, _| open.contains(id));
    }

    /// Remember the text box in use, and give it the dictated words waiting for it.
    pub(crate) fn suite_type(&mut self, ctx: &egui::Context) {
        if !self.suite.on() {
            return;
        }
        let focused = ctx.memory(|m| m.focused());
        if let Some(id) = focused
            && egui::TextEdit::load_state(ctx, id).is_some()
            && self.suite.window.is_none()
        {
            self.suite.last_box = Some(id);
        }
        if let Some((id, words)) = self.suite.typing.take() {
            if focused == Some(id) {
                ctx.input_mut(|i| i.events.push(egui::Event::Paste(words)));
            } else {
                self.notify(crate::tl!("Text copied; paste it where you want (Ctrl+V)"));
            }
        }
        if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::F9)) {
            self.toggle_dictation();
        }
    }

    /// Closing the window: its files are closed and it hides beside the clock. False when the app is
    /// to end, or when unsaved work must be asked about first.
    pub(crate) fn suite_hides(&mut self, ctx: &egui::Context) -> bool {
        if !self.suite.on() || self.suite.leaving || self.control.is_some() || (!self.allow_quit && self.first_dirty().is_some()) {
            return false;
        }
        ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
        self.allow_quit = false;
        for index in (0..self.views.len()).rev() {
            self.close_tab(index);
        }
        self.suite.window = None;
        self.suite.hidden = true;
        ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        true
    }

    /// Bring the window back and to the front.
    pub(crate) fn suite_show_window(&mut self, ctx: &egui::Context) {
        if std::mem::take(&mut self.suite.hidden) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
        }
        ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(false));
        ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
        ctx.request_repaint();
    }

    /// What the menu beside the clock asked for.
    pub(crate) fn suite_do(&mut self, ctx: &egui::Context, what: crate::TrayAsk) {
        use crate::TrayAsk;
        if what == TrayAsk::LastFolder {
            let last = self.suite.kept.made.iter().find(|m| !m.failed).map(|m| m.output.clone());
            match (last, &self.suite.engines) {
                (Some(file), Some(e)) => return e.reveal(Path::new(&file)),
                _ => self.notify(crate::tl!("No file has been made yet")),
            }
        }
        self.suite_show_window(ctx);
        match what {
            TrayAsk::Open => self.open_any_dialog(),
            TrayAsk::Convert => self.convert_dialog(false),
            TrayAsk::Rebuild => self.convert_dialog(true),
            TrayAsk::Tools => self.open_tools("pdf", None, Vec::new()),
            TrayAsk::Dictate => self.toggle_dictation(),
            TrayAsk::Show | TrayAsk::LastFolder => {}
        }
    }

    /// The work that makes a file from a file: it is remembered, shown, or its fault told.
    pub(crate) fn suite_make(&mut self, title: &str, source: &str, task: &'static str, args: Value) {
        let (title_, source_) = (title.to_string(), source.to_string());
        self.suite_work(title, source, task, args, move |app, answer| app.suite_made(&title_, &source_, answer, None));
    }

    /// `open`: whether to show it whatever the setting says.
    pub(crate) fn suite_made(&mut self, title: &str, source: &str, answer: Result<Value, String>, open: Option<bool>) {
        // A hidden window comes back for a result to look at, a note or a fault.
        let shows = match &answer {
            Ok(v) => open.unwrap_or(self.suite.kept.open_result) || v.get("notes").and_then(Value::as_array).is_some_and(|n| !n.is_empty()),
            Err(e) => e != "stopped",
        };
        if shows
            && self.suite.hidden
            && let Some(ctx) = self.ctx.clone()
        {
            self.suite_show_window(&ctx);
        }
        let name = file_name(source);
        match answer {
            Ok(v) => {
                let output = text(&v, "output").to_string();
                let note = notes_of(&v);
                if output.is_empty() {
                    self.notify(crate::say!("{title}: no file was made", title = title));
                    return;
                }
                self.suite.remember_made(Made {
                    source: source.into(),
                    output: output.clone(),
                    title: title.into(),
                    note: note.clone(),
                    failed: false,
                });
                let said = if note.is_empty() { crate::say!("Done: {name}", name = file_name(&output)) } else { crate::say!("Done: {name}. {note}", name = file_name(&output), note = note) };
                self.notify(said);
                if open.unwrap_or(self.suite.kept.open_result) {
                    self.open_made(&output);
                }
            }
            Err(e) if e == "stopped" => self.notify(crate::say!("Stopped: {title}", title = title)),
            Err(e) => {
                self.suite.remember_made(Made { source: source.into(), title: title.into(), note: e.clone(), failed: true, ..Default::default() });
                self.notify(if name.is_empty() {
                    crate::say!("“{title}” failed: {e}", title = title, e = e)
                } else {
                    crate::say!("“{title}” failed on {name}: {e}", title = title, name = name, e = e)
                });
            }
        }
    }

    /// Show what a task made: a PDF or a picture in a tab, anything else in its folder.
    pub(crate) fn open_made(&mut self, output: &str) {
        match self.suite.kind(output) {
            Kind::Pdf => {
                self.own_file(output);
                self.open_path(output);
            }
            Kind::Picture => self.open_picture(output),
            _ => {
                if let Some(engines) = &self.suite.engines {
                    engines.reveal(Path::new(output));
                }
            }
        }
    }

    /// Open a file the user chose, as its kind asks: a PDF as it is, a document through a PDF made of it
    /// under the app's data, a picture in a tab of its own. Nothing is written beside the file: the copy
    /// that is edited is made when editing is asked for (`copy.rs`).
    pub fn open_file(&mut self, path: &str) {
        if !self.suite.on() || !Path::new(path).is_absolute() {
            self.open_path(path);
            return;
        }
        let shown =
            self.views.iter().position(|v| matches!(self.stand(v.id), Stand::Document(source) if copy::same_file(&source.to_string_lossy(), path)));
        if let Some(i) = shown.or_else(|| self.tab_showing(path)) {
            self.active = Some(i);
            return;
        }
        // The kinds come from the engines; before they have answered, the three every start knows.
        let kind = match self.suite.kind(path) {
            Kind::Other if self.suite.pictures_kinds.is_empty() => match extension(path).as_str() {
                ".docx" | ".xlsx" | ".pptx" => Kind::Document,
                ".png" | ".jpg" | ".jpeg" => Kind::Picture,
                "" => Kind::Other,
                _ => return self.suite.early.push(path.to_string()),
            },
            k => k,
        };
        match kind {
            Kind::Other => {
                self.open_path(path);
            }
            Kind::Picture => {
                self.suite.remember_opened(path);
                self.open_picture(path);
            }
            Kind::Pdf => {
                self.suite.remember_opened(path);
                self.open_path(path);
            }
            Kind::Document => {
                self.suite.remember_opened(path);
                let (title, source) = (crate::tl!("Open the document"), path.to_string());
                self.suite_work(title, path, "view_document", json!({ "file": path }), move |app, answer| match answer {
                    Ok(v) => {
                        app.open_path(text(&v, "output"));
                        let note = notes_of(&v);
                        if !note.is_empty() {
                            app.notify(note);
                        }
                    }
                    Err(e) => app.suite_made(title, &source, Err(e), None),
                });
            }
        }
    }

    /// Files sent to be converted at once ("Send to", or dropped on the converter).
    pub fn convert_files(&mut self, files: &[String], rebuild: bool) {
        let (title, mode) = if rebuild { (crate::tl!("Rebuild the paper"), "rebuild") } else { (crate::tl!("Convert"), "auto") };
        for f in files {
            self.suite.remember_opened(f);
            self.suite_make(title, f, "convert", json!({ "file": f, "mode": mode }));
        }
    }

    /// A picture in a tab of its own: a page that holds it, to draw and write on.
    pub(crate) fn open_picture(&mut self, path: &str) {
        let file = PathBuf::from(path);
        if let Some(id) = self.suite.pictures.iter().find(|(_, p)| p.file == file).map(|(id, _)| *id) {
            self.active = self.views.iter().position(|v| v.id == id);
            return;
        }
        let name = file.file_stem().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        self.suite_ask("picture_page", json!({ "file": path }), move |app, answer| {
            let opened = answer.and_then(|v| {
                let page = PathBuf::from(text(&v, "path"));
                let bytes = std::fs::read(&page).map_err(|e| e.to_string())?;
                let _ = std::fs::remove_file(&page);
                let bytes = Arc::new(bytes);
                app.open_created_bytes(&format!("{name}.pdf"), Ok(Arc::clone(&bytes)))?;
                // Only looked at so far: closing it has nothing to ask about until it is changed.
                if let Some((_, id)) = app.active_ids() {
                    app.session.mark_saved(id, bytes, None).map_err(|e| e.to_string())?;
                }
                Ok(v.get("dpi").and_then(Value::as_f64).unwrap_or(72.0))
            });
            match (opened, app.active_ids()) {
                (Ok(dpi), Some((_, id))) => {
                    app.suite.pictures.insert(id, PictureTab { file, dpi });
                }
                (Err(e), _) => app.notify(crate::say!("Could not open the picture {name}: {e}", name = name, e = e)),
                _ => {}
            }
        });
    }

    /// The file behind the tab in front: the picture, or the document's own file when saved.
    pub(crate) fn current_file(&self) -> Option<PathBuf> {
        let (_, id) = self.active_ids()?;
        if let Some(p) = self.suite.pictures.get(&id) {
            return Some(p.file.clone());
        }
        self.session.get(id)?.path.as_deref().map(|p| PathBuf::from(self.known_as(p)))
    }

    /// The tab's file for a task, which reads files: what was edited is saved to it first when the
    /// owner says so. `None` when there is nothing on the disk to read.
    pub(crate) fn file_for_task(&mut self) -> Option<String> {
        let (index, id) = self.active_ids()?;
        if self.suite.pictures.contains_key(&id) {
            return self.current_file().map(|p| p.to_string_lossy().into_owned());
        }
        if self.has_unsaved_work(index) || self.current_file().is_none() {
            self.notify(crate::tl!("Save the file first (Ctrl+S): the task works on the saved file"));
            return None;
        }
        // The tasks work on PDFs and write beside them: a document's PDF is put beside it first.
        if let Stand::Document(source) = self.stand(id) {
            let shown = self.session.get(id).and_then(|d| d.path.clone())?;
            return match copy::beside(Path::new(&shown), &source) {
                Ok(p) => {
                    let p = p.to_string_lossy().into_owned();
                    self.own_file(&p);
                    Some(p)
                }
                Err(e) => {
                    self.notify(crate::say!("Could not save the document's PDF beside it: {e}", e = e));
                    None
                }
            };
        }
        self.current_file().map(|p| p.to_string_lossy().into_owned())
    }

    /// The page in front written as a picture beside its file.
    pub(crate) fn save_as_picture(&mut self) {
        let Some((index, id)) = self.active_ids() else { return };
        let page = self.views.get(index).map_or(0, |v| v.current);
        let (dir, stem, dpi) = match (self.suite.pictures.get(&id), self.current_file()) {
            (Some(p), _) => (p.file.parent().map(Path::to_path_buf), p.file.file_stem().map(|s| format!("{} - edited", s.to_string_lossy())), p.dpi),
            (None, Some(f)) => {
                (f.parent().map(Path::to_path_buf), f.file_stem().map(|s| format!("{} - page {}", s.to_string_lossy(), page + 1)), 200.0)
            }
            _ => (std::env::home_dir().map(|h| h.join("Documents")), Some(format!("page {}", page + 1)), 200.0),
        };
        let (Some(dir), Some(stem), Some(doc)) = (dir, stem, self.session.get(id)) else { return };
        let source = doc.export_source();
        let out = free_name(&dir, &stem, "png");
        let made =
            documental_engine::export::Exporter::from_source(source).png(page, dpi).and_then(|b| std::fs::write(&out, b).map_err(|e| e.to_string()));
        let answer = made.map(|()| json!({ "output": out.to_string_lossy() }));
        self.suite_made(crate::tl!("Save the picture"), &out.to_string_lossy(), answer, Some(false));
    }

    /// Keep a copy of the tab's file among the user's templates.
    pub(crate) fn save_as_template(&mut self) {
        let Some((index, _)) = self.active_ids() else { return };
        let Some(file) = self.current_file().filter(|_| !self.has_unsaved_work(index)) else {
            return self.notify(crate::tl!("Save the file first (Ctrl+S): the template is taken from the saved file"));
        };
        let Some(dir) = templates_dir() else { return };
        let stem = file.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let ext = file.extension().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let done = std::fs::create_dir_all(&dir).and_then(|()| std::fs::copy(&file, free_name(&dir, &stem, &ext)));
        match done {
            Ok(_) => self.notify(crate::say!("Kept among your templates: {stem}", stem = stem)),
            Err(e) => self.notify(crate::say!("Could not keep the template: {e}", e = e)),
        }
    }

    /// A new file from a template, in Documents; the template stays as it is.
    pub(crate) fn new_from_template(&mut self, template: &Path) {
        let Some(dir) = std::env::home_dir().map(|h| h.join("Documents")) else { return };
        let stem = template.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let ext = template.extension().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        let new = free_name(&dir, &stem, &ext);
        match std::fs::copy(template, &new) {
            Ok(_) => self.open_file(&new.to_string_lossy()),
            Err(e) => self.notify(crate::say!("Could not create a file from the template: {e}", e = e)),
        }
    }

    /// The Open picker of Documental: every kind it opens.
    pub(crate) fn open_any_dialog(&mut self) {
        let bare = |l: &[String]| -> Vec<String> { l.iter().map(|e| e.trim_start_matches('.').to_string()).collect() };
        let (pictures, documents) = (bare(&self.suite.pictures_kinds), bare(&self.suite.documents_kinds));
        let mut all = vec!["pdf".to_string()];
        all.extend(pictures.iter().cloned());
        all.extend(documents.iter().cloned());
        let dialog = rfd::AsyncFileDialog::new()
            .add_filter(crate::tl!("Everything Documental opens"), &all)
            .add_filter("PDF", &["pdf"])
            .add_filter(crate::tl!("Pictures"), &pictures)
            .add_filter(crate::tl!("Documents"), &documents);
        self.ask(crate::pickers::Ask::Files(dialog), None, |app, files| {
            for f in files {
                app.open_file(&f.to_string_lossy());
            }
        });
    }

    /// Choose files, then convert them.
    pub(crate) fn convert_dialog(&mut self, rebuild: bool) {
        self.ask(crate::pickers::Ask::Files(rfd::AsyncFileDialog::new()), None, move |app, files| {
            let files: Vec<String> = files.iter().map(|f| f.to_string_lossy().into_owned()).collect();
            app.convert_files(&files, rebuild);
        });
    }

    /// Draw this part's window, and the card of the running work.
    pub(crate) fn suite_show(&mut self, ctx: &egui::Context) {
        if !self.suite.on() {
            return;
        }
        if let Some(window) = self.suite.window.take() {
            let kept = match window {
                Window::Tool(w) => tools_ui::show(self, ctx, w).map(Window::Tool),
                Window::Crop(w) => crop::show(self, ctx, w).map(Window::Crop),
                Window::Erase(w) => erase::show(self, ctx, w).map(Window::Erase),
                Window::PictureText(w) => picture_text::show(self, ctx, w).map(Window::PictureText),
                Window::Sign(w) => sign::show(self, ctx, w).map(Window::Sign),
                Window::Dictation(w) => writing_ui::show(self, ctx, w).map(Window::Dictation),
                Window::Marks(w) => writing_ui::show_marks(self, ctx, w).map(Window::Marks),
                Window::Models(w) => models_ui::show(self, ctx, w).map(Window::Models),
            };
            // Its own answer may have opened another window meanwhile.
            if self.suite.window.is_none() {
                self.suite.window = kept;
            }
        }
        view::work_card(self, ctx);
    }
}

/// What an answer has to say to the user.
fn notes_of(v: &Value) -> String {
    let notes = v.get("notes").and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_str);
    notes.collect::<Vec<_>>().join(comma())
}

/// What stands between the items of a list.
fn comma() -> &'static str {
    if crate::i18n::current().code() == "ar" { "، " } else { ", " }
}
