//! How close the editing copy in front is to its original, in the free part of the top bar . It is painted, not laid out: with it or without it, nothing in the bar or the page moves.

use documental_engine::DocId;
use egui::{Align2, Response, Sense, vec2};
use serde_json::{Value, json};

use crate::DocumentalApp;
use crate::theme::{self, Tokens};

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Closeness {
    figure: String,
    /// One line for each property.
    lines: Vec<String>,
    /// The pages that differ, or could not be measured.
    pages: String,
}

/// The properties in the order they are told, as `engines/likeness.py` names them.
const PROPERTIES: [(&str, &str); 8] = [
    ("letters", "Letters"),
    ("size", "Font size"),
    ("typeface", "Typeface"),
    ("colour", "Colours"),
    ("place", "Positions"),
    ("pictures", "Pictures"),
    ("lines", "Icons, lines and shapes"),
    ("page", "Overall look of the page"),
];

/// "1, 3-6, 9", at most forty pieces.
fn page_list(pages: &[u64]) -> String {
    let mut runs: Vec<(u64, u64)> = Vec::new();
    for &p in pages {
        match runs.last_mut() {
            Some((_, end)) if *end + 1 == p => *end = p,
            _ => runs.push((p, p)),
        }
    }
    let more = if runs.len() > 40 { "…" } else { "" };
    let said: Vec<String> = runs.iter().take(40).map(|(a, b)| if a == b { a.to_string() } else { format!("{a}-{b}") }).collect();
    said.join(super::comma()) + more
}

impl Closeness {
    fn read(v: &Value) -> Option<Self> {
        let list = |key: &str| -> Vec<u64> { v.get(key).and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_u64).collect() };
        let (differ, unmeasured, count) = (list("pages"), list("unmeasured"), v.get("count").and_then(Value::as_u64)?);
        let figure = v.get("figure").and_then(Value::as_str).unwrap_or(crate::tl!("Not measured")).to_string();
        let mut lines = Vec::new();
        if v.get("document").and_then(Value::as_bool) == Some(true) {
            lines.push(crate::tl!("Compared with the PDF the document was converted to, not with how Office shows it").to_string());
        }
        let scans = v.get("scans").and_then(Value::as_u64).unwrap_or(0);
        if scans > 0 {
            lines.push(crate::say!("{scans} scanned page(s) with no original text: there the figure is for looks alone", scans = scans));
            if let Some([read, all]) = v.get("words").and_then(Value::as_array).map(Vec::as_slice)
                && let (Some(read), Some(all)) = (read.as_u64(), all.as_u64())
                && all > 0
            {
                lines.push(crate::say!("Became editable text: {value}% of the words", value = read * 100 / all));
            }
        }
        if scans < count {
            for (key, name) in PROPERTIES {
                let found = v.get("properties").and_then(|p| p.get(key)).and_then(Value::as_str).unwrap_or("100%");
                lines.push(format!("{}: {found}", crate::tl!(name)));
            }
        }
        let mut pages = Vec::new();
        if !differ.is_empty() {
            pages.push(crate::say!("Pages that differ: {value}", value = page_list(&differ)));
        }
        if !unmeasured.is_empty() {
            pages.push(crate::say!("Pages that could not be measured and are not counted: {value}", value = page_list(&unmeasured)));
        }
        let pages = if pages.is_empty() { crate::say!("No page differs ({count})", count = count) } else { pages.join("\n") };
        Some(Self { figure, lines, pages })
    }

    fn title(&self) -> String {
        if self.figure.ends_with('%') { crate::say!("Match {value}", value = self.figure) } else { crate::say!("Match: {value}", value = self.figure) }
    }

    fn details(&self) -> String {
        crate::say!("{value} to the original as the copy was made, before your edits\n{value2}", value = self.title(), value2 = self.lines.join("\n"))
    }
}

impl DocumentalApp {
    /// Measure the copy just shown, beside whatever is being made: editing does not wait for it.
    pub(super) fn measure_closeness(&mut self, id: DocId, copy: &str) {
        self.suite.closeness.insert(id, None);
        self.suite_ask("closeness", json!({ "copy": copy }), move |app, answer| {
            let found = match answer {
                Ok(v) => Closeness::read(&v),
                Err(e) => {
                    log::warn!("the copy's likeness was not measured: {e}");
                    None
                }
            };
            match found {
                Some(found) => app.suite.closeness.insert(id, Some(found)),
                None => app.suite.closeness.remove(&id),
            };
        });
    }

    /// The figure on the Edit tab too, for a window too narrow to show it.
    pub(crate) fn closeness_tip(&self, tab: Response) -> Response {
        match self.active_ids().and_then(|(_, id)| self.suite.closeness.get(&id)) {
            Some(Some(c)) => tab.on_hover_text(c.details()),
            _ => tab,
        }
    }
}

/// The figure in the room left between the workspace tabs and the search box; hidden when it is too little.
pub(crate) fn show(app: &DocumentalApp, ui: &mut egui::Ui) {
    let Some(held) = app.active_ids().and_then(|(_, id)| app.suite.closeness.get(&id)) else { return };
    let t = Tokens::get(ui.ctx());
    let title = held.as_ref().map_or_else(|| crate::tl!("Match …").to_string(), Closeness::title);
    let galley = ui.fonts_mut(|f| f.layout_no_wrap(title.clone(), theme::medium(12.5), t.text_muted));
    let room = ui.available_rect_before_wrap();
    if room.width() < galley.size().x + 28.0 {
        return;
    }
    let at = Align2::RIGHT_CENTER.align_size_within_rect(galley.size(), room.shrink2(vec2(14.0, 0.0)));
    let resp = ui.interact(at.expand2(vec2(6.0, 6.0)), egui::Id::unique("closeness"), Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, true, &title));
    let colour = if resp.hovered() { t.text } else { t.text_muted };
    ui.painter().galley_with_override_text_color(at.min, galley, colour);
    let Some(held) = held else {
        resp.on_hover_text(crate::tl!("The copy is being compared with the original; you can edit meanwhile"));
        return;
    };
    let resp = theme::hand(resp.on_hover_text(held.details()));
    egui::Popup::menu(&resp).show(|ui| {
        ui.set_max_width(320.0);
        super::view::reading(ui, |ui| ui.label(&held.pages));
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_measure_is_told_in_the_owners_words() {
        let v =
            json!({ "figure": "99.4%", "properties": { "typeface": "99.4%" }, "pages": [1, 2, 3, 7], "unmeasured": [9], "count": 12, "scans": 0 });
        let c = Closeness::read(&v).unwrap();
        assert_eq!(c.title(), "مطابق 99.4%");
        assert_eq!(c.lines.len(), PROPERTIES.len());
        assert!(c.lines.contains(&"شكل الخط: 99.4%".to_string()) && c.lines.contains(&"الصور: 100%".to_string()));
        assert!(c.pages.contains("1-3، 7") && c.pages.contains("9"));
        assert_eq!(Closeness::read(&Value::Null), None);
    }

    #[test]
    fn a_scan_is_told_by_its_look_and_its_words() {
        let v = json!({ "figure": "97%", "properties": {}, "pages": [], "unmeasured": [], "count": 2, "scans": 2, "words": [90, 120], "document": false });
        let c = Closeness::read(&v).unwrap();
        assert_eq!(c.lines.len(), 2);
        assert!(c.lines[1].contains("75%"));
    }
}
