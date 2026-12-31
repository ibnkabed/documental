//! Per-paragraph `w:bidi`, the right-to-left paragraph direction, recovered
//! from the raw document XML.
//!
//! The scan counts the paragraph sequence of [`super::paragraph_cursor`], so
//! neither a text box's `mc:Fallback` copy nor an empty `<w:p/>` can shift the
//! direction onto another paragraph (issue #1689).

use std::collections::HashMap;

use quick_xml::Reader;
use quick_xml::events::{BytesStart, Event};

use super::paragraph_cursor::{
    ParagraphCursor, ScannedParagraph, attribute_value, scan_body_paragraphs,
};

/// Documental: the paragraph direction `word/styles.xml` states. Arabic
/// documents usually state `w:bidi` once, in `w:pPrDefault` or in Normal, and
/// never on the paragraphs themselves.
#[derive(Clone, Default)]
pub(in super::super) struct StyleDirections {
    default: bool,
    default_style: Option<String>,
    styles: HashMap<String, (Option<String>, Option<bool>)>,
}

impl StyleDirections {
    pub(in super::super) fn from_styles_xml(xml: Option<&str>) -> Self {
        let mut found = Self::default();
        let Some(xml) = xml else { return found };
        let mut reader = Reader::from_str(xml);
        let (mut in_defaults, mut in_properties) = (false, false);
        let mut style: Option<String> = None;
        loop {
            let (element, is_empty) = match reader.read_event() {
                Ok(Event::Start(element)) => (element, false),
                Ok(Event::Empty(element)) => (element, true),
                Ok(Event::End(element)) => {
                    match element.local_name().as_ref() {
                        b"pPrDefault" => in_defaults = false,
                        b"pPr" => in_properties = false,
                        b"style" => style = None,
                        _ => {}
                    }
                    continue;
                }
                Ok(Event::Eof) | Err(_) => break,
                _ => continue,
            };
            match element.local_name().as_ref() {
                b"pPrDefault" if !is_empty => in_defaults = true,
                b"pPr" if !is_empty => in_properties = true,
                b"style" if !is_empty => {
                    let value = |name| attribute_value(&reader, &element, name);
                    style = value(b"styleId").filter(|_| value(b"type").as_deref() == Some("paragraph"));
                    if let Some(id) = &style {
                        if value(b"default").is_some_and(|v| is_on(Some(&v))) {
                            found.default_style = Some(id.clone());
                        }
                        found.styles.entry(id.clone()).or_default();
                    }
                }
                b"basedOn" => {
                    if let Some(entry) = style.as_ref().and_then(|id| found.styles.get_mut(id)) {
                        entry.0 = attribute_value(&reader, &element, b"val");
                    }
                }
                b"bidi" if in_properties => {
                    let on = toggle(&reader, &element);
                    if in_defaults {
                        found.default = on;
                    } else if let Some(entry) =
                        style.as_ref().and_then(|id| found.styles.get_mut(id))
                    {
                        entry.1 = Some(on);
                    }
                }
                _ => {}
            }
        }
        found
    }

    /// The direction a paragraph of this style takes when it states none.
    pub(in super::super) fn of(&self, style_id: Option<&str>) -> bool {
        let mut current = style_id
            .filter(|id| self.styles.contains_key(*id))
            .or(self.default_style.as_deref());
        for _ in 0..32 {
            let Some((parent, stated)) = current.and_then(|id| self.styles.get(id)) else { break };
            if let Some(on) = stated {
                return *on;
            }
            current = parent.as_deref();
        }
        self.default
    }
}

fn is_on(value: Option<&str>) -> bool {
    !matches!(value, Some("0" | "false" | "off"))
}

fn toggle(reader: &Reader<&[u8]>, element: &BytesStart<'_>) -> bool {
    is_on(attribute_value(reader, element, b"val").as_deref())
}

pub(in super::super) struct BidiContext {
    directions: ParagraphCursor<Option<bool>>,
    styles: StyleDirections,
}

impl BidiContext {
    pub(in super::super) fn from_xml(xml: Option<&str>, styles: StyleDirections) -> Self {
        Self {
            directions: ParagraphCursor::new("w:bidi", xml.map(Self::scan).unwrap_or_default()),
            styles,
        }
    }

    /// The directions the style sheet states, for the headers and footers.
    pub(in super::super) fn styles(&self) -> &StyleDirections {
        &self.styles
    }

    /// Whether the next paragraph is right-to-left. Must be called exactly
    /// once per converted `w:p`, with that paragraph's `w:pStyle`.
    pub(in super::super) fn next_is_bidi(&self, style_id: Option<&str>) -> bool {
        self.directions
            .next(style_id)
            .and_then(|(_, stated)| *stated)
            .unwrap_or_else(|| self.styles.of(style_id))
    }

    fn scan(xml: &str) -> Vec<ScannedParagraph<Option<bool>>> {
        scan_body_paragraphs(xml, |reader, element, stated| {
            if element.local_name().as_ref() == b"bidi" {
                *stated = Some(toggle(reader, element));
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_direction_of_each_paragraph_in_order() {
        let xml = r#"<w:document xmlns:w="urn:w"><w:body>
          <w:p/>
          <w:p><w:pPr><w:bidi/></w:pPr></w:p>
          <w:p><w:pPr/></w:p>
        </w:body></w:document>"#;
        let context = BidiContext::from_xml(Some(xml), StyleDirections::default());

        assert!(!context.next_is_bidi(None), "the empty paragraph");
        assert!(context.next_is_bidi(None), "the bidi paragraph");
        assert!(!context.next_is_bidi(None), "the plain paragraph");
    }

    /// A text box's own paragraph converts, so it takes a slot; the VML copy
    /// of it under `mc:Fallback` does not (issue #1689).
    #[test]
    fn skips_the_fallback_copy_of_a_text_box() {
        let xml = r#"<w:document xmlns:w="urn:w" xmlns:mc="urn:mc" xmlns:v="urn:v"><w:body>
          <w:p><w:r><mc:AlternateContent>
            <mc:Choice Requires="wps"><w:txbxContent><w:p/></w:txbxContent></mc:Choice>
            <mc:Fallback><w:pict><v:textbox><w:txbxContent><w:p/></w:txbxContent></v:textbox></w:pict></mc:Fallback>
          </mc:AlternateContent></w:r></w:p>
          <w:p><w:pPr><w:bidi/></w:pPr></w:p>
        </w:body></w:document>"#;
        let context = BidiContext::from_xml(Some(xml), StyleDirections::default());

        assert!(!context.next_is_bidi(None), "the anchor paragraph");
        assert!(!context.next_is_bidi(None), "the text box's own");
        assert!(context.next_is_bidi(None), "the bidi paragraph itself");
    }

    #[test]
    fn a_direction_stated_by_the_style_sheet_reaches_bare_paragraphs() {
        let styles = r#"<w:styles xmlns:w="urn:w">
          <w:docDefaults><w:pPrDefault><w:pPr><w:bidi/></w:pPr></w:pPrDefault></w:docDefaults>
          <w:style w:type="paragraph" w:default="1" w:styleId="Normal"/>
          <w:style w:type="paragraph" w:styleId="Latin"><w:basedOn w:val="Normal"/><w:pPr><w:bidi w:val="0"/></w:pPr></w:style>
          <w:style w:type="paragraph" w:styleId="Quote"><w:basedOn w:val="Latin"/></w:style>
        </w:styles>"#;
        let xml = r#"<w:document xmlns:w="urn:w"><w:body>
          <w:p/>
          <w:p><w:pPr><w:pStyle w:val="Quote"/></w:pPr></w:p>
          <w:p><w:pPr><w:bidi w:val="0"/></w:pPr></w:p>
        </w:body></w:document>"#;
        let context = BidiContext::from_xml(Some(xml), StyleDirections::from_styles_xml(Some(styles)));
        assert!(context.next_is_bidi(None));
        assert!(!context.next_is_bidi(Some("Quote")));
        assert!(!context.next_is_bidi(None));
    }
}
