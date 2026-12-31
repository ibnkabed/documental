//! The Python engines (`engines\`), run inside this program on its private Python (`runtime\python`).
//!
//! Python starts with the first request and stays. A request names a function of `engines\suite.py`
//! and carries its arguments as JSON; what the engine reports on the way comes back line by line.

use pyo3::exceptions::PyRuntimeError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyModule};
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock};

/// How deep an engine may go: as in a program of its own, and a little more.
const STACK: usize = 64 << 20;

fn wrong(e: impl std::fmt::Display) -> PyErr {
    PyRuntimeError::new_err(e.to_string())
}

/// Windows' reader: JSON of the words of a picture file and their places.
#[pyfunction]
fn ocr(py: Python<'_>, path: String, language: String) -> PyResult<String> {
    py.detach(|| crate::ocr::read(&path, &language)).map(|v| v.to_string()).map_err(wrong)
}

/// The editor's commands on documents under `root`: JSON steps in, JSON report out.
#[pyfunction]
fn craft(py: Python<'_>, steps: String, root: PathBuf) -> PyResult<String> {
    py.detach(|| {
        let steps: Vec<Value> = serde_json::from_str(&steps).map_err(|e| e.to_string())?;
        crate::script::run(&steps, &root)
    })
    .map(|v| v.to_string())
    .map_err(wrong)
}

/// A Word, Excel or PowerPoint file's bytes into PDF bytes, with what could not be carried over.
#[pyfunction]
#[pyo3(signature = (data, extension, archival=false))]
fn office<'py>(py: Python<'py>, data: Vec<u8>, extension: String, archival: bool) -> PyResult<(Bound<'py, PyBytes>, Vec<String>)> {
    let (pdf, notes) = py.detach(|| crate::office::convert(&data, &extension, archival)).map_err(wrong)?;
    Ok((PyBytes::new(py, &pdf), notes))
}

/// A page description (Typst markup) into PDF bytes; its pictures lie in `folder`.
#[pyfunction]
#[pyo3(signature = (source, folder=None, fonts=Vec::new()))]
fn typeset<'py>(py: Python<'py>, source: String, folder: Option<PathBuf>, fonts: Vec<PathBuf>) -> PyResult<Bound<'py, PyBytes>> {
    let pdf = py.detach(|| crate::office::typeset(&source, folder.as_deref(), &fonts)).map_err(wrong)?;
    Ok(PyBytes::new(py, &pdf))
}

/// The grammar marks of a text: JSON `[{"rule","offset","length","message","replacements"}]`, places in characters.
#[pyfunction]
fn grammar(py: Python<'_>, text: String, language: String) -> PyResult<String> {
    let found = py.detach(|| crate::java::find(&text, &language)).ok_or_else(|| wrong("the grammar checker did not answer"))?;
    let list: Vec<Value> = found
        .into_iter()
        .filter_map(|f| {
            let start = text.get(..f.mark.range.start)?.chars().count();
            let length = text.get(f.mark.range)?.chars().count();
            Some(serde_json::json!({ "rule": f.rule, "offset": start, "length": length, "message": f.mark.message, "replacements": f.mark.offers }))
        })
        .collect();
    Ok(Value::from(list).to_string())
}

/// The misspelled words of a text by Windows' speller: `[(offset, length)]` in characters.
#[pyfunction]
fn misspelled(py: Python<'_>, text: String) -> Vec<(usize, usize)> {
    py.detach(|| {
        documental_spell::misspelled(&text)
            .into_iter()
            .filter_map(|r| Some((text.get(..r.start)?.chars().count(), text.get(r)?.chars().count())))
            .collect()
    })
}

/// What Windows' speller would write for a word.
#[pyfunction]
fn suggestions(py: Python<'_>, word: String) -> Vec<String> {
    py.detach(|| documental_spell::suggestions(&word, 6))
}

/// Windows' voices: `[(name, language)]`.
#[pyfunction]
fn voices(py: Python<'_>) -> PyResult<Vec<(String, String)>> {
    py.detach(crate::speech::voices).map_err(wrong)
}

/// A text spoken by a voice of `language` into the WAV file `out`; the voice's name.
#[pyfunction]
fn speak(py: Python<'_>, text: String, language: String, out: PathBuf) -> PyResult<String> {
    py.detach(|| crate::speech::speak(&text, &language, &out)).map_err(wrong)
}

/// A text put on the clipboard (the engines do it themselves on Windows).
#[pyfunction]
fn clipboard(py: Python<'_>, text: String) -> bool {
    #[cfg(target_os = "macos")]
    return py.detach(|| documental_mac::clipboard(&text));
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (py, text);
        false
    }
}

/// What lies in the connected scanner, as picture files in `folder`.
#[pyfunction]
#[pyo3(signature = (folder, source="auto".to_string()))]
fn scan(py: Python<'_>, folder: PathBuf, source: String) -> PyResult<Vec<String>> {
    py.detach(|| crate::scan::scan(&folder, &source)).map_err(wrong)
}

#[pymodule]
fn documental(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(voices, m)?)?;
    m.add_function(wrap_pyfunction!(speak, m)?)?;
    m.add_function(wrap_pyfunction!(scan, m)?)?;
    m.add_function(wrap_pyfunction!(clipboard, m)?)?;
    m.add_function(wrap_pyfunction!(ocr, m)?)?;
    m.add_function(wrap_pyfunction!(craft, m)?)?;
    m.add_function(wrap_pyfunction!(office, m)?)?;
    m.add_function(wrap_pyfunction!(typeset, m)?)?;
    m.add_function(wrap_pyfunction!(grammar, m)?)?;
    m.add_function(wrap_pyfunction!(misspelled, m)?)?;
    m.add_function(wrap_pyfunction!(suggestions, m)?)?;
    Ok(())
}

/// Start Python once, on the private runtime alone: nothing of an installed Python is read.
fn start() -> Result<(), String> {
    static STARTED: OnceLock<Result<(), String>> = OnceLock::new();
    STARTED
        .get_or_init(|| {
            let home = crate::home().ok_or("Documental's own folder was not found")?;
            let python = home.join("runtime").join("python");
            let (paths, library) = if cfg!(windows) {
                let paths = vec![python.join("python312.zip"), python.clone(), python.join("Lib").join("site-packages"), home.join("engines")];
                (paths, python.join("python312.dll"))
            } else {
                let lib = python.join("lib").join("python3.12");
                let paths = vec![lib.clone(), lib.join("lib-dynload"), lib.join("site-packages"), home.join("engines")];
                (paths, python.join("lib").join("libpython3.12.dylib"))
            };
            if !library.is_file() {
                return Err(format!("missing: {}", library.display()));
            }
            pyo3::append_to_inittab!(documental);
            initialize(&python, &paths)
        })
        .clone()
}

/// A path as Python takes it, in the system's wide letters.
fn wide(path: &Path) -> Vec<libc_wchar> {
    #[cfg(windows)]
    return path.to_string_lossy().encode_utf16().chain([0]).collect();
    #[cfg(not(windows))]
    path.to_string_lossy().chars().map(|c| c as libc_wchar).chain([0]).collect()
}

#[cfg(windows)]
#[allow(non_camel_case_types)]
type libc_wchar = u16;
#[cfg(not(windows))]
#[allow(non_camel_case_types)]
type libc_wchar = i32;

fn initialize(python: &Path, paths: &[PathBuf]) -> Result<(), String> {
    // SAFETY: called once, before anything else touches Python (`start` guards it); every pointer
    // outlives the call it is given to, and the lock Python leaves held is let go at the end.
    unsafe {
        let failed = |s: ffi::PyStatus| ffi::PyStatus_Exception(s) != 0;
        let mut pre = std::mem::zeroed::<ffi::PyPreConfig>();
        ffi::PyPreConfig_InitIsolatedConfig(&raw mut pre);
        pre.utf8_mode = 1;
        if failed(ffi::Py_PreInitialize(&raw const pre)) {
            return Err("Python did not start (its first settings)".to_string());
        }
        let mut config = std::mem::zeroed::<ffi::PyConfig>();
        ffi::PyConfig_InitIsolatedConfig(&raw mut config);
        config.write_bytecode = 0;
        config.site_import = 0;
        config.module_search_paths_set = 1;
        let mut status = ffi::PyConfig_SetString(&raw mut config, &raw mut config.home, wide(python).as_ptr());
        for path in paths {
            if !failed(status) {
                status = ffi::PyWideStringList_Append(&raw mut config.module_search_paths, wide(path).as_ptr());
            }
        }
        if !failed(status) {
            status = ffi::Py_InitializeFromConfig(&raw const config);
        }
        ffi::PyConfig_Clear(&raw mut config);
        if failed(status) {
            return Err("Python did not start".to_string());
        }
        ffi::PyEval_SaveThread();
    }
    Ok(())
}

/// Takes the lines an engine writes.
#[pyclass]
struct Teller(Arc<dyn Fn(&str) + Send + Sync>);

#[pymethods]
impl Teller {
    fn __call__(&self, py: Python<'_>, line: String) {
        let tell = Arc::clone(&self.0);
        py.detach(|| tell(&line));
    }
}

/// Call `function` of `engines\suite.py` with `args`, on a thread of its own, and wait for its answer.
/// `tell` gets each line it reports. Many may run at once; the engines that must not are kept one at a
/// time by `suite.py`.
///
/// # Errors
/// The engine's message, in the window's language.
pub fn call(function: &str, args: &Value, tell: Arc<dyn Fn(&str) + Send + Sync>) -> Result<Value, String> {
    let (function, args) = (function.to_string(), args.to_string());
    let answer = std::thread::Builder::new()
        .name(format!("engine-{function}"))
        .stack_size(STACK)
        .spawn(move || {
            start()?;
            Python::attach(|py| -> PyResult<String> {
                let suite = py.import("suite")?;
                suite.call_method1("call", (function, args, Py::new(py, Teller(tell))?, crate::language()))?.extract()
            })
            .map_err(|e| e.to_string())
        })
        .map_err(|e| e.to_string())?
        .join()
        .map_err(|_| "the engine stopped".to_string());
    crate::leave_at_exit();
    answer?
        .and_then(|answer| serde_json::from_str::<Value>(&answer).map_err(|e| e.to_string()))
        .and_then(|answer| match answer.get("error").and_then(Value::as_str) {
            Some(message) => Err(message.to_string()),
            None => Ok(answer.get("value").cloned().unwrap_or(Value::Null)),
        })
}

/// A PDF at the size its pages need (`engines\pdf_shrink.py`), for a file about to be saved.
#[must_use]
pub fn shrink(bytes: &[u8]) -> Option<Vec<u8>> {
    static COUNT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let count = COUNT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("documental-shrink-{}-{count}", std::process::id()));
    std::fs::create_dir(&dir).ok()?;
    let file = dir.join("saved.pdf");
    let made = std::fs::write(&file, bytes).ok().and_then(|()| call("shrink", &serde_json::json!({ "file": file }), Arc::new(|_: &str| {})).ok());
    let small = made.filter(|v| v.as_bool() == Some(true)).and_then(|_| std::fs::read(&file).ok());
    let _ = std::fs::remove_dir_all(&dir);
    small
}
