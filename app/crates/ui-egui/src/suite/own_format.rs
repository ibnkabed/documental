//! An edited document saved in its own format beside it (`engines/save_back.py`).
//!
//! The tab keeps showing the PDF the document is edited on, and that PDF is written first, so the work is on
//! disk whatever becomes of the document's own file.

use std::path::{Path, PathBuf};

use documental_engine::DocId;
use serde_json::{Value, json};

use super::copy::{edited_name, same_file};
use super::{notes_of, extension, file_name, text};
use crate::DocumentalApp;
use crate::editing::SaveTarget;

type After = Box<dyn FnOnce(&mut DocumentalApp) + Send>;

impl DocumentalApp {
    /// The document whose editing copy the tab shows, and the format it is saved in.
    pub(crate) fn document_behind(&self, id: DocId) -> Option<(PathBuf, String)> {
        let path = self.session.get(id)?.path.as_deref()?;
        let kept: Value = serde_json::from_slice(&std::fs::read(self.suite.data()?.join("copies.json")).ok()?).ok()?;
        let one = kept.as_object()?.iter().find(|(copy, one)| one["document"] == true && same_file(copy, path))?.1;
        let source = PathBuf::from(text(one, "source"));
        let format = self.suite.saves.get(&extension(&source.to_string_lossy()))?.clone();
        source.is_file().then_some((source, format))
    }

    /// Save for a tab that shows a document's editing copy: into the file of its last save, else asked for,
    /// the document's own format first. `Err` gives `after` back when the tab is not one.
    pub(crate) fn save_document(&mut self, id: DocId, target: SaveTarget, after: After) -> Result<bool, After> {
        let Some((source, format)) = self.document_behind(id) else { return Err(after) };
        if target == SaveTarget::InPlace
            && let Some(dest) = self.suite.saved_as.get(&id).cloned()
        {
            return Ok(self.save_as_document(id, &source, &dest, false, after));
        }
        let bare = format.trim_start_matches('.').to_string();
        let name = edited_name(&source, &bare);
        let dialog = rfd::AsyncFileDialog::new()
            .add_filter(crate::say!("{bare} document", bare = bare), &[&bare])
            .add_filter("PDF", &["pdf"])
            .set_file_name(name.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default());
        let dialog = crate::editing::in_document_folder(dialog, source.to_str());
        self.ask_one(crate::pickers::Ask::Save(dialog), None, move |app, dest| {
            app.save_document_to(id, &source, &format, &dest, target, after);
        });
        Ok(false)
    }

    /// The place the user chose: its ending says which of the two formats.
    pub(crate) fn save_document_to(&mut self, id: DocId, source: &Path, format: &str, dest: &Path, target: SaveTarget, after: After) -> bool {
        if extension(&dest.to_string_lossy()) == ".pdf" {
            return self.save_doc_to_then(id, &dest.to_string_lossy(), target, after);
        }
        let mut dest = dest.to_path_buf();
        if extension(&dest.to_string_lossy()) != format {
            let name = dest.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            dest.set_file_name(format!("{name}{format}"));
        }
        if same_file(&dest.to_string_lossy(), &source.to_string_lossy()) {
            dest = edited_name(source, format.trim_start_matches('.'));
        }
        self.save_as_document(id, source, &dest.to_string_lossy(), true, after)
    }

    fn save_as_document(&mut self, id: DocId, source: &Path, dest: &str, chosen: bool, after: After) -> bool {
        let Some(copy) = self.session.get(id).and_then(|d| d.path.clone()) else { return false };
        if !self.save_doc_to(id, &copy, SaveTarget::InPlace) {
            return false;
        }
        self.suite.saved_as.insert(id, dest.to_string());
        let args = json!({ "copy": copy, "source": source, "dest": dest, "chosen": chosen });
        self.suite_work(crate::tl!("Save the document in its own format"), dest, "save_document", args, move |app, answer| match answer {
            Ok(v) => {
                let output = text(&v, "output").to_string();
                app.own_file(&output);
                let notes = notes_of(&v);
                let said = crate::say!("Document saved: {name}", name = file_name(&output));
                app.notify(if notes.is_empty() { said } else { format!("{said}. {notes}") });
                app.suite.saved_as.insert(id, output);
            }
            Err(e) => {
                app.suite.saved_as.remove(&id);
                app.notify(crate::say!("The document was not saved in its own format: {e}. Your work is saved in {name}", e = e, name = file_name(&copy)));
            }
        });
        after(self);
        true
    }
}
