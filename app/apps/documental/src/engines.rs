//! Joins the window to what Documental carries inside (`documental-host`): its engines, the icon beside
//! the clock and Windows' services.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, PoisonError};

use documental_ui_egui::suite::{Engines, State, Tell};
use documental_ui_egui::{OsEvent, OsEventsFn, TrayAsk};
use serde_json::Value;

struct Host;

impl Engines for Host {
    fn call(&self, task: &str, args: &Value, tell: Tell) -> Result<Value, String> {
        documental_host::suite::call(task, args, tell)
    }

    fn record(&self) -> Result<(), String> {
        documental_host::shell::record(&self.data().join("view"))
    }

    fn recorded(&self) -> Result<PathBuf, String> {
        documental_host::shell::recorded()
    }

    fn data(&self) -> PathBuf {
        documental_host::data()
    }

    fn reveal(&self, path: &Path) {
        documental_host::shell::reveal(path);
    }

    fn recycle(&self, path: &Path) -> Result<(), String> {
        documental_host::shell::recycle(path)
    }

    fn language(&self, code: &str) {
        documental_host::set_language(code);
    }

    fn show(&self, state: State) {
        documental_host::tray::working(match state {
            State::Ready => 0,
            State::Working => 1,
            State::Fetching => 2,
        });
    }
}

/// The engines, when this copy has them beside it.
pub fn engines() -> Option<Arc<dyn Engines>> {
    documental_host::home()?;
    documental_host::install();
    Some(Arc::new(Host))
}

/// Show the icon beside the clock, and add what is chosen from it to the events the window hears.
pub fn tray(ctx: &egui::Context, others: Option<OsEventsFn>) -> OsEventsFn {
    let asked: Arc<Mutex<Vec<OsEvent>>> = Arc::default();
    let (heard, wake) = (Arc::clone(&asked), ctx.clone());
    documental_host::tray::start(move |what| {
        use documental_host::tray::Ask;
        let event = match what {
            Ask::Show => OsEvent::Do(TrayAsk::Show),
            Ask::Open => OsEvent::Do(TrayAsk::Open),
            Ask::Convert => OsEvent::Do(TrayAsk::Convert),
            Ask::Rebuild => OsEvent::Do(TrayAsk::Rebuild),
            Ask::Tools => OsEvent::Do(TrayAsk::Tools),
            Ask::Dictate => OsEvent::Do(TrayAsk::Dictate),
            Ask::LastFolder => OsEvent::Do(TrayAsk::LastFolder),
            Ask::Quit => OsEvent::Quit,
        };
        heard.lock().unwrap_or_else(PoisonError::into_inner).push(event);
        wake.request_repaint();
    });
    let mut others = others;
    Box::new(move || {
        let mut all = std::mem::take(&mut *asked.lock().unwrap_or_else(PoisonError::into_inner));
        all.extend(others.as_mut().map(|poll| poll()).unwrap_or_default());
        all
    })
}
