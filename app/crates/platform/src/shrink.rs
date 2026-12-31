//! a saved file goes back to the size its content needs.
//!
//! Every face typed in is embedded whole, so more letters can be typed in it: four short edits
//! took a 268 KB paper to 3.4 MB. The program's own engine keeps only the letters on the pages, and
//! gives nothing back unless every page still draws and reads the same. Only what goes to disk is
//! shrunk: the open document keeps its whole faces, so editing and undo go on as before.

use std::sync::OnceLock;
use std::sync::mpsc::channel;
use std::time::Duration;

/// The save goes on with the file as it is when the engine takes longer.
const LIMIT: Duration = Duration::from_secs(20);

/// The smaller file for one, or `None` to keep it as it is.
pub type Tool = fn(&[u8]) -> Option<Vec<u8>>;

static TOOL: OnceLock<Tool> = OnceLock::new();

/// Hand in the engine; without one, files are written as they are.
pub fn set_tool(tool: Tool) {
    let _ = TOOL.set(tool);
}

/// Whether `bytes` carries a face this program embedded whole, and no signature.
fn has_whole_face(bytes: &[u8]) -> bool {
    let holds = |what: &[u8]| bytes.windows(what.len()).any(|w| w == what);
    holds(b"/PCFullFont") && !holds(b"/ByteRange")
}

/// The smaller file to write for `bytes`, or `None` to write them as they are: no whole face in
/// them, a signed file, no engine, or any failure of it.
#[must_use]
pub fn shrunk(bytes: &[u8]) -> Option<Vec<u8>> {
    if !has_whole_face(bytes) {
        return None;
    }
    shrunk_with(*TOOL.get()?, bytes, LIMIT)
}

fn shrunk_with(tool: Tool, bytes: &[u8], limit: Duration) -> Option<Vec<u8>> {
    let (tx, rx) = channel();
    let given = bytes.to_vec();
    std::thread::Builder::new()
        .name("shrink".into())
        .spawn(move || {
            let _ = tx.send(tool(&given));
        })
        .ok()?;
    rx.recv_timeout(limit).ok().flatten().filter(|small| small.len() < bytes.len() && small.starts_with(b"%PDF-"))
}

#[cfg(test)]
mod tests {
    use super::{has_whole_face, shrunk, shrunk_with};
    use std::time::Duration;

    #[test]
    fn only_an_unsigned_file_with_a_whole_face_is_shrunk() {
        assert!(has_whole_face(b"<</Length1 9/PCFullFont true>>"));
        assert!(!has_whole_face(b"<</Length1 9>>"));
        assert!(!has_whole_face(b"<</PCFullFont true>> <</ByteRange[0 1 2 3]>>"));
        assert!(shrunk(b"%PDF-1.7 nothing whole").is_none());
    }

    #[test]
    fn a_failing_slow_or_larger_answer_leaves_the_file_as_it_is() {
        let file = b"%PDF-1.7 /PCFullFont";
        let second = Duration::from_secs(1);
        assert!(shrunk_with(|_| None, file, second).is_none());
        assert!(shrunk_with(|b| Some([b, b"more"].concat()), file, second).is_none());
        assert!(shrunk_with(|_| Some(b"not a pdf".to_vec()), file, second).is_none());
        assert!(
            shrunk_with(
                |_| {
                    std::thread::sleep(Duration::from_millis(500));
                    Some(b"%PDF-".to_vec())
                },
                file,
                Duration::from_millis(20)
            )
            .is_none()
        );
        assert_eq!(shrunk_with(|_| Some(b"%PDF-1.7".to_vec()), file, second).as_deref(), Some(&b"%PDF-1.7"[..]));
    }
}
