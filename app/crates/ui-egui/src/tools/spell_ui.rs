//! Spell check while text is typed: a red wavy line under each word
//! the operating system's spell checker marks (`documental_spell`: English and Arabic on Windows),
//! drawn from the editor's own layout, so it follows the words as the box wraps or scrolls. A blue
//! one marks grammar, from Documental's local checker (`documental_spell::grammar`).

use egui::{Color32, Pos2, Stroke};

const WAVE: Color32 = Color32::from_rgb(0xE0, 0x3A, 0x3A);
const GRAMMAR: Color32 = Color32::from_rgb(0x2F, 0x7B, 0xE8);

/// The grammar marks of `text`; while they are being found, the window looks again soon.
fn grammar(ctx: &egui::Context, text: &str) -> std::sync::Arc<Vec<documental_spell::grammar::Mark>> {
    documental_spell::grammar::marks(text).unwrap_or_else(|| {
        ctx.request_repaint_after(std::time::Duration::from_millis(300));
        std::sync::Arc::default()
    })
}

/// Underline the misspelled words and the grammar errors of `text`, laid out as `galley` at `pos` (screen).
pub(crate) fn underline(painter: &egui::Painter, galley: &egui::Galley, pos: Pos2, text: &str) {
    let misspelled = documental_spell::misspelled(text);
    let grammar = grammar(painter.ctx(), text);
    // A word that is misspelled as well shows its spelling mark alone.
    let free = |r: &std::ops::Range<usize>| !misspelled.iter().any(|m| m.start < r.end && r.start < m.end);
    let marks = misspelled.iter().map(|r| (r, WAVE)).chain(grammar.iter().map(|m| &m.range).filter(|r| free(r)).map(|r| (r, GRAMMAR)));
    for (r, color) in marks {
        let (Some(head), Some(tail)) = (text.get(..r.start), text.get(..r.end)) else { continue };
        let a = galley.pos_from_cursor(egui::text::CCursor::new(head.chars().count()));
        let b = galley.pos_from_cursor(egui::text::CCursor::new(tail.chars().count()));
        // A word is on one row; one the box wrapped in the middle is left unmarked.
        if (a.max.y - b.max.y).abs() > 1.0 {
            continue;
        }
        let (x0, x1) = (a.min.x.min(b.min.x), a.min.x.max(b.min.x));
        wave(painter, pos.x + x0, pos.x + x1, pos.y + a.max.y - 1.0, color);
    }
}

/// The marked place a right click was on; with its grammar error when it is one.
type Marked = (std::ops::Range<usize>, Option<documental_spell::grammar::Mark>);

/// A right click on a marked word offers the spell checker's suggestions, as word processors do;
/// picking one puts it in place of the word. On a grammar mark it also says what is wrong. Returns
/// whether `text` changed.
pub(crate) fn suggest_menu(response: &egui::Response, galley: &egui::Galley, pos: Pos2, text: &mut String) -> bool {
    let key = response.id.with("spell-word");
    if response.secondary_clicked()
        && let Some(pointer) = response.interact_pointer_pos()
    {
        let at = galley.cursor_from_pos(pointer - pos).index;
        let byte = text.char_indices().nth(at.into()).map_or(text.len(), |(b, _)| b);
        let at_pointer = |r: &std::ops::Range<usize>| r.start <= byte && byte <= r.end;
        let word = documental_spell::misspelled(text).into_iter().find(at_pointer).map(|r| (r, None));
        let word = word.or_else(|| grammar(&response.ctx, text).iter().find(|m| at_pointer(&m.range)).map(|m| (m.range.clone(), Some(m.clone()))));
        response.ctx.data_mut(|d| match word {
            Some(w) => {
                d.insert_temp(key, w);
            }
            None => d.remove::<Marked>(key),
        });
    }
    let Some((range, error)) = response.ctx.data(|d| d.get_temp::<Marked>(key)) else { return false };
    let Some(word) = text.get(range.clone()).map(str::to_string) else { return false };
    let mut changed = false;
    response.context_menu(|ui| {
        let offers = match &error {
            Some(error) => {
                ui.label(&error.message);
                ui.separator();
                error.offers.clone()
            }
            None => documental_spell::suggestions(&word, 6),
        };
        if offers.is_empty() {
            ui.label(tl!("No suggestions"));
        }
        for offer in offers {
            if ui.button(&offer).clicked() {
                text.replace_range(range.clone(), &offer);
                changed = true;
                ui.close();
            }
        }
        // A name or a term of the owner's is not marked again.
        if error.is_none() {
            ui.separator();
            if ui.button(tl!("Add to dictionary")).clicked() {
                if let Err(e) = documental_spell::personal::learn(&word) {
                    log::warn!("the personal dictionary was not written: {e}");
                }
                ui.close();
            }
        }
    });
    if changed {
        response.ctx.data_mut(|d| d.remove::<Marked>(key));
    }
    changed
}

/// A zigzag from `x0` to `x1` along `y`, as word processors mark spelling.
fn wave(painter: &egui::Painter, x0: f32, x1: f32, y: f32, color: Color32) {
    if !(x1 - x0).is_finite() || x1 - x0 < 2.0 {
        return;
    }
    let step = 2.0;
    let mut points = Vec::new();
    let mut x = x0;
    let mut up = false;
    while x <= x1 {
        points.push(egui::pos2(x, if up { y - 1.2 } else { y + 1.2 }));
        up = !up;
        x += step;
    }
    painter.add(egui::Shape::line(points, Stroke::new(1.0, color)));
}
