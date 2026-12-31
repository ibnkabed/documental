//! `engine`: a task of the program's own engines (`engines\suite.py`), as the window calls it.

use std::io::Write;
use std::sync::Arc;

use serde_json::Value;

use crate::CliError;

pub(crate) fn engine(args: &[String]) -> Result<(), CliError> {
    let task = args.first().ok_or("engine: name a task")?;
    let given = match args.get(1) {
        Some(a) => match a.strip_prefix('@') {
            Some(file) => std::fs::read_to_string(file).map_err(|e| format!("engine: {file}: {e}"))?,
            None => a.clone(),
        },
        None => "{}".to_string(),
    };
    let given: Value = serde_json::from_str(given.trim_start_matches('\u{feff}')).map_err(|e| format!("engine: the arguments are not JSON: {e}"))?;
    documental_host::install();
    let tell = Arc::new(|line: &str| {
        let mut out = std::io::stdout().lock();
        let _ = writeln!(out, "{line}");
        let _ = out.flush();
    });
    let value = documental_host::suite::call(task, &given, tell)?;
    if !value.is_null() {
        println!("{value}");
    }
    Ok(())
}
