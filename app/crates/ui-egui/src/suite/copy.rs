//! A file opens as it is; the copy that is edited is made only when editing is asked for.
//!
//! What a tab holds is told by its path alone, so it is right after a restart, a recovery or a file handed
//! in from anywhere: one of Documental's own files, the user's original, or a document looked at through a
//! PDF kept under the app's data. Three things follow, each in one place: every way into editing passes
//! [`DocumentalApp::copy_first`], every save passes [`DocumentalApp::safe_destination`], and
//! [`DocumentalApp::suite_guard_edit`] catches each frame whatever reached editing by another way.

use std::path::{Path, PathBuf};
use std::sync::Arc;

use documental_engine::{DocId, Edit};
use serde_json::{Value, json};

use super::{Made, file_name, free_name, text};
use crate::{DocumentalApp, LeftPanel, Mode, QuickTool};

/// The ends of the names Documental gives what it makes (`OURS` in `engines/suite.py`; a test compares them).
const OURS: [&str; 7] = [" - editable", " - text", " - rebuilt", " - clean", " - pictures", " - converted", " - edited"];

/// What a tab shows.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Stand {
    /// Documental's own file, or a new one: edited and saved where it is.
    Own,
    /// The user's PDF: never written over.
    Original,
    /// A document (Word and the like) seen through a PDF made of it; the path is the document's.
    Document(PathBuf),
}

/// Whether a file's name says Documental made it, also when it was numbered: "x - edited (2).pdf".
pub(crate) fn is_ours(path: &Path) -> bool {
    let Some(stem) = path.file_stem().map(|s| s.to_string_lossy().into_owned()) else { return false };
    let bare = match stem.strip_suffix(')').and_then(|s| s.rsplit_once(" (")) {
        Some((name, n)) if !n.is_empty() && n.chars().all(|c| c.is_ascii_digit()) => name,
        _ => stem.as_str(),
    };
    OURS.iter().any(|end| bare.ends_with(end))
}

/// The edits that change what is printed on a page: they are made on a copy that holds its text whole.
/// `Some(true)`: placed by the page alone, so the same edit is right on the copy too.
fn content(edit: &Edit) -> Option<bool> {
    match edit {
        Edit::AddText { .. }
        | Edit::AddImage { .. }
        | Edit::AddShape { .. }
        | Edit::AddHeaderFooter { .. }
        | Edit::AddWatermark { .. }
        | Edit::AddBackground { .. }
        | Edit::AddLink { .. }
        | Edit::PasteContent { .. } => Some(true),
        Edit::EditTextLine { .. }
        | Edit::EditTextBlock { .. }
        | Edit::EditPageImage { .. }
        | Edit::EditPaths { .. }
        | Edit::MoveObjects { .. }
        | Edit::MoveObjectsEach { .. }
        | Edit::MoveObjectsToPage { .. }
        | Edit::ArrangeObjects { .. }
        | Edit::PutOnLayer { .. }
        | Edit::UpdateContent { .. }
        | Edit::DeleteContent { .. }
        | Edit::ReplaceImage { .. } => Some(false),
        Edit::Batch { edits, .. } => {
            let kinds: Vec<bool> = edits.iter().filter_map(content).collect();
            (!kinds.is_empty()).then(|| kinds.iter().all(|again| *again))
        }
        _ => None,
    }
}

/// The commands that change a page's content: everything under `edit.` but the few that do not, so a new
/// one is asked about until it is named here.
pub(crate) fn changes_content(command: &str) -> bool {
    const LOOKS: [&str; 8] =
        ["edit.undo", "edit.redo", "edit.find", "edit.advanced_search", "edit.copy", "edit.column_select", "edit.snapshot", "edit.attach"];
    (command.starts_with("edit.") && !LOOKS.contains(&command)) || matches!(command, "ocr.recognize" | "ocr.enhance_camera")
}

/// Whether two paths name one file, as Windows sees it: in any case of letters, and through links and
/// short names when both are there.
pub(crate) fn same_file(a: &str, b: &str) -> bool {
    let whole = |p: &str| std::path::absolute(p).map_or_else(|_| p.to_lowercase(), |p| p.to_string_lossy().to_lowercase());
    whole(a) == whole(b) || matches!((std::fs::canonicalize(a), std::fs::canonicalize(b)), (Ok(x), Ok(y)) if x == y)
}

type Next = Box<dyn FnOnce(&mut DocumentalApp) + Send>;

impl DocumentalApp {
    /// The document a PDF under the app's data was made of.
    pub(crate) fn source_of(&self, path: &str) -> Option<PathBuf> {
        let kept = self.suite.data()?.join("view").join("docs");
        let path = Path::new(path);
        if !path.starts_with(&kept) {
            return None;
        }
        std::fs::read_to_string(path.with_file_name("source.txt")).ok().map(|s| PathBuf::from(s.trim()))
    }

    /// The file the user knows a path by.
    pub(crate) fn known_as(&self, path: &str) -> String {
        self.source_of(path).map_or_else(|| path.to_string(), |p| p.to_string_lossy().into_owned())
    }

    pub(crate) fn stand(&self, id: DocId) -> Stand {
        let Some(path) = self.session.get(id).and_then(|d| d.path.as_deref()).filter(|_| self.suite.on()) else { return Stand::Own };
        if let Some(source) = self.source_of(path) {
            return Stand::Document(source);
        }
        let own = is_ours(Path::new(path))
            || self.suite.own.iter().any(|p| same_file(p, path))
            || self.suite.kept.made.iter().any(|m| !m.failed && same_file(&m.output, path));
        if own { Stand::Own } else { Stand::Original }
    }

    /// A file written here is Documental's from now on.
    pub(crate) fn own_file(&mut self, path: &str) {
        if self.suite.on() && !self.suite.own.iter().any(|p| same_file(p, path)) {
            self.suite.own.push(path.to_string());
        }
    }

    /// Whether editing the tab's pages needs a copy made first. A locked file cannot be copied: it is
    /// edited in memory, and its save goes to a new file like any original's.
    pub(crate) fn needs_copy(&self, id: DocId) -> bool {
        match self.stand(id) {
            Stand::Own => false,
            Stand::Document(_) => true,
            Stand::Original => self.session.get(id).is_some_and(|d| !d.info.encrypted && d.read_only_reason.is_none()),
        }
    }

    /// Where a save of `id` asked to go to `dest` is written: an original's own path becomes a new file
    /// beside it.
    pub(crate) fn safe_destination(&self, id: DocId, dest: &str) -> String {
        // Its own name, not the letters it was typed in.
        let own = self.session.get(id).and_then(|d| d.path.clone()).filter(|p| same_file(p, dest));
        let source = match (self.stand(id), own) {
            (Stand::Own, _) => return dest.to_string(),
            (Stand::Original, Some(path)) => PathBuf::from(path),
            (Stand::Document(source), Some(_)) => source,
            (Stand::Document(source), None) if same_file(&source.to_string_lossy(), dest) => source,
            _ => return dest.to_string(),
        };
        edited_name(&source, "pdf").to_string_lossy().into_owned()
    }

    /// The new file Save As offers for a tab that shows an original.
    pub(crate) fn save_as_name(&self, id: DocId) -> Option<PathBuf> {
        match self.stand(id) {
            Stand::Own => None,
            Stand::Original => self.session.get(id)?.path.as_deref().map(|p| edited_name(Path::new(p), "pdf")),
            Stand::Document(source) => Some(edited_name(&source, "pdf")),
        }
    }

    /// The one way into editing. True when the tab in front needs its copy first: the copy is being made,
    /// and `then` runs once it shows. False when there is nothing to wait for (`then` is dropped: go on).
    pub(crate) fn copy_first(&mut self, then: impl FnOnce(&mut Self) + Send + 'static) -> bool {
        let Some((_, id)) = self.active_ids() else { return false };
        if !self.needs_copy(id) {
            return false;
        }
        if self.suite.copying.contains(&id) {
            self.notify(crate::tl!("The editing copy is being made now"));
        } else if self.commit_typing_in(id) {
            self.make_copy(id, Box::new(then));
        }
        true
    }

    /// An edit of a page's content asked of an original: held until the copy shows, then made on it.
    pub(crate) fn hold_edit(&mut self, edit: &Edit) -> bool {
        let Some(again) = content(edit) else { return false };
        let edit = again.then(|| edit.clone());
        self.copy_first(move |app| match edit {
            Some(edit) => {
                app.apply_edit(edit);
            }
            None => app.notify(crate::tl!("This is the editing copy; make your change again on it")),
        })
    }

    fn make_copy(&mut self, id: DocId, then: Next) {
        let Some(doc) = self.session.get(id) else { return };
        let (Some(path), signed, generation, dirty) = (doc.path.clone(), doc.is_signed(), doc.edit_generation(), doc.dirty) else { return };
        let (file, view) = match self.stand(id) {
            Stand::Document(source) => (source.to_string_lossy().into_owned(), Some(path)),
            _ => (path, None),
        };
        // What was done on the original before now goes into the copy: it is made of the tab, not the file.
        let mut state = None;
        if dirty {
            let kept = self.suite.data().map(|d| d.join("view").join(format!("state-{}-{}.pdf", std::process::id(), id.0)));
            let written = self.session.save_bytes(id).map_err(|e| e.to_string()).and_then(|b| {
                let kept = kept.ok_or("no data folder")?;
                std::fs::create_dir_all(kept.parent().unwrap_or(&kept))
                    .and_then(|()| std::fs::write(&kept, b.as_slice()))
                    .map_err(|e| e.to_string())?;
                Ok(kept)
            });
            match written {
                Ok(p) => state = Some(p.to_string_lossy().into_owned()),
                Err(e) => return self.notify(crate::say!("Could not make an editing copy: {e}", e = e)),
            }
        }
        if signed {
            self.notify(crate::tl!("This file is signed: the original keeps its signature, but the editing copy cannot"));
        }
        self.suite.copying.push(id);
        let args = json!({ "file": file, "view": view, "state": state });
        self.suite_work(crate::tl!("Making an editing copy"), file.clone(), "editable", args, move |app, answer| {
            app.suite.copying.retain(|d| *d != id);
            app.copy_made(id, &file, generation, answer, then);
        });
    }

    fn copy_made(&mut self, id: DocId, source: &str, generation: u64, answer: Result<Value, String>, then: Next) {
        let v = match answer {
            Ok(v) => v,
            Err(e) if e == "stopped" => return self.notify(crate::tl!("Stopped making the editing copy; the file stays open for reading")),
            Err(e) => {
                log::warn!("no editable copy of {}: {e}", file_name(source));
                return self.notify(crate::say!("Could not make an editing copy: {e}. The file stays open for reading", e = e));
            }
        };
        let (output, made) = (text(&v, "output").to_string(), v.get("made").and_then(Value::as_bool) == Some(true));
        let Some(index) = self.views.iter().position(|view| view.id == id) else { return };
        // Changed while the copy was being made (a comment, a page turned): made again with the change.
        if self.session.get(id).is_some_and(|d| d.edit_generation() != generation) {
            if made {
                let _ = std::fs::remove_file(&output);
            }
            return self.make_copy(id, then);
        }
        let shown = std::fs::read(&output).map_err(|e| e.to_string()).and_then(|bytes| {
            let bytes = Arc::new(bytes);
            self.session.reload(id, Arc::clone(&bytes)).map_err(|e| e.to_string())?;
            self.session.mark_saved(id, bytes, Some(output.clone())).map_err(|e| e.to_string())
        });
        if let Err(e) = shown {
            return self.notify(crate::say!("Could not open the editing copy: {e}. The file stays open for reading", e = e));
        }
        self.measure_closeness(id, &output);
        self.own_file(&output);
        self.watch.known_now(id, &output);
        self.forget_recovery(id);
        if let (Some(view), Some(doc)) = (self.views.get_mut(index), self.session.get(id)) {
            view.document_replaced(&doc.info);
        }
        if made {
            self.suite
                .remember_made(Made { source: source.into(), output: output.clone(), title: crate::tl!("Editing copy").into(), ..Default::default() });
        } else if v.get("edited").and_then(Value::as_bool) != Some(false) {
            self.notify(crate::say!("Opened your earlier copy, with the edits you made in it: {name}", name = file_name(&output)));
        }
        if self.active_ids().is_some_and(|(_, front)| front == id) {
            then(self);
        }
    }

    /// Each frame: editing that began by a way nobody thought of. In the same tab it was asked for, so the
    /// copy is made and the same tool taken up on it; in another tab the workspace only stayed from the
    /// last one, and is left.
    pub(crate) fn suite_guard_edit(&mut self) {
        if !self.suite.on() {
            return;
        }
        let front = self.active_ids().map(|(_, id)| id);
        let same = std::mem::replace(&mut self.suite.front, front) == front;
        let (mode, tool, panel) = (self.mode, self.quick_tool, self.left);
        let picked = matches!(tool, QuickTool::EditText | QuickTool::AddText);
        if mode != Mode::Edit && !picked && panel != LeftPanel::Tool("edit") {
            return;
        }
        let Some(id) = front.filter(|id| self.needs_copy(*id)) else { return };
        if picked {
            self.quick_tool = QuickTool::Select;
        }
        if mode == Mode::Edit {
            self.mode = Mode::AllTools;
        }
        if panel == LeftPanel::Tool("edit") {
            self.left = LeftPanel::AllTools;
        }
        if same && !self.suite.copying.contains(&id) {
            self.copy_first(move |app| {
                if mode == Mode::Edit {
                    app.select_mode(Mode::Edit);
                }
                app.left = panel;
                if picked {
                    app.quick_tool = tool;
                }
            });
        }
    }
}

/// A document's PDF beside it, for a task that reads files: the one already there when it is not older.
pub(super) fn beside(shown: &Path, source: &Path) -> std::io::Result<PathBuf> {
    let stem = source.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let dir = source.parent().unwrap_or(Path::new(""));
    let there = dir.join(format!("{stem} - converted.pdf"));
    let when = |p: &Path| std::fs::metadata(p).and_then(|m| m.modified()).ok();
    if when(&there).is_some_and(|t| when(source).is_none_or(|s| t >= s)) {
        return Ok(there);
    }
    let new = free_name(dir, &format!("{stem} - converted"), "pdf");
    std::fs::copy(shown, &new).map(|_| new)
}

/// A free name for the first save of an original.
pub(super) fn edited_name(source: &Path, ending: &str) -> PathBuf {
    let stem = source.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    free_name(source.parent().unwrap_or(Path::new("")), &format!("{stem} - edited"), ending)
}

#[cfg(test)]
mod tests;
