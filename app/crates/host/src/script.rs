//! The editor's own commands, for the engines: a list of steps run on documents without a window.

use documental_automation::{Automation, Content};
use serde_json::{Value, json};
use std::path::Path;

/// Run `steps` (`[{"tool", "args", "out"?}]`) with files confined to `root`, and report on each. The
/// first step that fails ends the run.
///
/// # Errors
/// When `root` cannot be used.
pub fn run(steps: &[Value], root: &Path) -> Result<Value, String> {
    let mut auto = Automation::new().with_root(root).map_err(|e| e.to_string())?;
    let mut report = Vec::with_capacity(steps.len());
    let mut failed = false;
    for step in steps {
        let tool = step["tool"].as_str().unwrap_or_default();
        if failed {
            report.push(json!({ "tool": tool, "status": "skipped" }));
            continue;
        }
        let outcome = auto.call(tool, &step["args"]).map_err(|e| e.to_string()).and_then(|content| values(&auto, content, step["out"].as_str()));
        report.push(match outcome {
            Ok(result) => json!({ "tool": tool, "status": "ok", "result": result }),
            Err(message) => {
                failed = true;
                json!({ "tool": tool, "status": "error", "error": message })
            }
        });
    }
    Ok(json!({ "ok": !failed, "steps": report }))
}

fn values(auto: &Automation, content: Vec<Content>, out: Option<&str>) -> Result<Vec<Value>, String> {
    content
        .into_iter()
        .map(|c| match (c, out) {
            (Content::Json(v), _) => Ok(v),
            (Content::Png { data, width, height }, Some(path)) => {
                let written = auto.write_output(path, &data).map_err(|e| e.to_string())?;
                Ok(json!({ "image": written.to_string_lossy(), "width": width, "height": height }))
            }
            (Content::Png { width, height, .. }, None) => Ok(json!({ "width": width, "height": height })),
        })
        .collect()
}
