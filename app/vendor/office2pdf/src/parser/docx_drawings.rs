//! Word's own drawings (`wps:wsp`, `wpg:wgp`, `wpc:wpc`) and chart frames.
//!
//! docx-rs keeps one shape of a drawing at most and none of its geometry
//! beyond a few presets. Each shape is therefore rewritten as the `p:sp` it is
//! equivalent to and read by the DrawingML reader the slides use, which knows
//! every preset, theme colour, gradient, shadow, dash and nested group. A
//! shape's text stays Word's: one probe run placed in the `p:sp` tells where
//! the text lies, how it is turned and what colour the shape's style gives it,
//! and the paragraphs themselves are converted with the rest of the document.
//!
//! One record is kept per `w:drawing` the paragraph conversion reaches, in
//! document order, as the SmartArt and picture scans keep theirs.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::io::{Read, Seek};
use std::ops::Range;

use quick_xml::Reader;
use quick_xml::events::{BytesStart, Event};

use super::contexts::PictureCropContext;
use crate::error::ConvertWarning;
use crate::ir::{
    Chart, Color, DrawingFrame, DrawingGroup, DrawingGroupAnchor, FixedElement, FixedElementKind,
    FloatingImage, FloatingTextBox, FrameAnchor, Insets, TextBoxData, WrapMode,
};
use crate::parser::pptx::ShapeFragments;
use crate::parser::units::emu_to_pt;
use crate::parser::xml_util::OOXML_XML_VERSION;

const PROBE: &str = "<a:p><a:r><a:t>x</a:t></a:r></a:p>";

/// The text of one shape: where it lies, and the paragraphs still to convert.
#[derive(Clone)]
pub(super) struct ShapeText {
    pub(super) after: usize,
    pub(super) frame: FloatingTextBox,
    /// The colour the shape's style gives text that states none.
    pub(super) color: Option<Color>,
    /// The inside of the shape's `w:txbxContent`.
    pub(super) content_xml: String,
}

#[derive(Clone)]
pub(super) struct WordDrawing {
    /// The drawing's elements, with neither texts nor anchor yet.
    pub(super) group: DrawingGroup,
    pub(super) texts: Vec<ShapeText>,
}

#[derive(Default)]
struct Record {
    drawing: Option<WordDrawing>,
    subtree_end: usize,
}

#[derive(Default)]
pub(super) struct DrawingsContext {
    records: Vec<Record>,
    cursor: Cell<usize>,
    /// A shape was met that could not be read, so its drawing has no record.
    incomplete: bool,
    pub(super) warnings: RefCell<Vec<ConvertWarning>>,
}

impl DrawingsContext {
    /// The next `w:drawing`'s record. `skip_nested` steps past the drawings
    /// inside its text, for a caller that converts that text on its own.
    pub(super) fn consume_next(&self, skip_nested: bool) -> Option<WordDrawing> {
        let index: usize = self.cursor.get();
        let record: &Record = self.records.get(index)?;
        self.cursor.set(if skip_nested {
            record.subtree_end
        } else {
            index + 1
        });
        record.drawing.clone()
    }

    /// Read the drawings of `xml`, the part named `part`. `charts` holds the
    /// part's charts by relationship.
    pub(super) fn from_part<R: Read + Seek>(
        xml: Option<&str>,
        part: &str,
        theme_xml: Option<&str>,
        charts: &HashMap<String, Chart>,
        archive: &mut zip::ZipArchive<R>,
    ) -> Self {
        let mut context = Self::default();
        let placements = PictureCropContext::from_xml(xml);
        let Some(xml) = xml.filter(|xml| xml.contains("drawing>")) else {
            return context;
        };
        // Only a picture inside a group or a canvas, or one that fills a
        // shape, is read here.
        let has_pictures: bool = (xml.contains("wgp>") || xml.contains("wpc>"))
            && xml.contains(":pic")
            || xml.contains("blipFill") && xml.contains("wsp>");
        let shapes = ShapeReader {
            fragments: ShapeFragments::new(archive, has_pictures.then_some(part), theme_xml),
            namespaces: namespaces(xml),
            charts,
        };
        let mut reader = Reader::from_str(xml);
        let mut depth: usize = 0;
        let mut skipped_depth: Option<usize> = None;
        let mut open: Vec<(usize, usize, usize)> = Vec::new();
        loop {
            let start: usize = reader.buffer_position() as usize;
            match reader.read_event() {
                Ok(Event::Start(element)) => {
                    let name = element.local_name();
                    let name: &[u8] = name.as_ref();
                    if skipped_depth.is_none() {
                        if super::contexts::is_skipped_subtree(name)
                            || matches!(name, b"del" | b"moveFrom" | b"hyperlink")
                        {
                            skipped_depth = Some(depth);
                        } else if name == b"drawing" {
                            let index: usize = context.records.len();
                            context.records.push(Record {
                                drawing: None,
                                subtree_end: index + 1,
                            });
                            open.push((index, depth, start));
                        }
                    }
                    depth += 1;
                }
                Ok(Event::Empty(element))
                    if skipped_depth.is_none() && element.local_name().as_ref() == b"drawing" =>
                {
                    let index: usize = context.records.len();
                    context.records.push(Record {
                        drawing: None,
                        subtree_end: index + 1,
                    });
                }
                Ok(Event::End(_)) => {
                    depth = depth.saturating_sub(1);
                    if skipped_depth == Some(depth) {
                        skipped_depth = None;
                    }
                    if open.last().is_some_and(|(_, level, _)| *level == depth)
                        && let Some((index, _, from)) = open.pop()
                    {
                        let end: usize = reader.buffer_position() as usize;
                        context.records[index].subtree_end = context.records.len();
                        let raw: &str = &xml[from..end];
                        let mut drawing: Option<WordDrawing> =
                            shapes.read(raw, &mut context.warnings.borrow_mut());
                        context.incomplete |=
                            drawing.is_none() && (raw.contains("wsp>") || raw.contains("wgp>"));
                        if let Some(drawing) = drawing.as_mut() {
                            drawing.group.anchor =
                                placements.anchor_of(index).map(|anchor| anchor.group_anchor());
                        }
                        context.records[index].drawing =
                            drawing.filter(|_| !placements.is_hidden(index));
                    }
                }
                Ok(Event::Eof) | Err(_) => break,
                _ => {}
            }
        }
        context
    }
}

impl DrawingsContext {
    /// Whether every shape of the part has a record here.
    pub(super) fn is_complete(&self) -> bool {
        !self.incomplete
    }

    /// Take the diagrams of the same part, scanned drawing by drawing.
    pub(super) fn adopt_diagrams(&mut self, diagrams: &super::smartart::SmartArtContext) {
        for record in &mut self.records {
            if let Some(group) = diagrams.consume_next() {
                record.drawing = Some(WordDrawing {
                    group,
                    texts: Vec::new(),
                });
            }
        }
    }

    /// Convert every drawing's texts now, for a story whose paragraphs are
    /// not converted with the cursors those texts need.
    pub(super) fn settle_texts(&mut self, convert: impl Fn(WordDrawing) -> DrawingGroup) {
        for record in &mut self.records {
            record.drawing = record.drawing.take().map(|drawing| WordDrawing {
                group: if drawing.texts.is_empty() {
                    drawing.group
                } else {
                    convert(drawing)
                },
                texts: Vec::new(),
            });
        }
    }
}

/// Every `xmlns:` declaration of a part, so that a piece cut out of it can be
/// read by itself.
fn namespaces(xml: &str) -> String {
    let mut declared: Vec<(String, String)> = Vec::new();
    let mut reader = Reader::from_str(xml);
    loop {
        match reader.read_event() {
            Ok(Event::Start(element) | Event::Empty(element)) => {
                for attribute in element.attributes().flatten() {
                    let key: String = String::from_utf8_lossy(attribute.key.as_ref()).into_owned();
                    if key.starts_with("xmlns:") && !declared.iter().any(|(name, _)| *name == key) {
                        declared.push((
                            key,
                            String::from_utf8_lossy(attribute.value.as_ref()).into_owned(),
                        ));
                    }
                }
            }
            Ok(Event::Eof) | Err(_) => break,
            _ => {}
        }
    }
    for (key, uri) in [
        (
            "xmlns:a",
            "http://schemas.openxmlformats.org/drawingml/2006/main",
        ),
        (
            "xmlns:p",
            "http://schemas.openxmlformats.org/presentationml/2006/main",
        ),
    ] {
        if !declared.iter().any(|(name, _)| name == key) {
            declared.push((key.to_string(), uri.to_string()));
        }
    }
    declared
        .iter()
        .map(|(key, uri)| format!(" {key}=\"{uri}\""))
        .collect()
}

/// One element of a drawing, with where it stands in the source.
struct Node {
    name: String,
    attributes: Vec<(String, String)>,
    whole: Range<usize>,
    inside: Range<usize>,
    children: Vec<Node>,
}

impl Node {
    fn new(element: &BytesStart<'_>, start: usize, end: usize) -> Self {
        Self {
            name: String::from_utf8_lossy(element.local_name().as_ref()).into_owned(),
            attributes: element
                .attributes()
                .flatten()
                .filter_map(|attribute| {
                    Some((
                        String::from_utf8_lossy(attribute.key.local_name().as_ref()).into_owned(),
                        attribute
                            .normalized_value(OOXML_XML_VERSION)
                            .ok()?
                            .into_owned(),
                    ))
                })
                .collect(),
            whole: start..end,
            inside: end..end,
            children: Vec::new(),
        }
    }

    fn attribute(&self, name: &str) -> Option<&str> {
        self.attributes
            .iter()
            .find(|(key, _)| key == name)
            .map(|(_, value)| value.as_str())
    }

    fn number(&self, name: &str) -> f64 {
        self.attribute(name)
            .and_then(|value| value.parse::<f64>().ok())
            .unwrap_or_default()
    }

    /// The first child of this name, one chosen by `mc:Choice` included.
    fn child(&self, name: &str) -> Option<&Node> {
        self.children.iter().find_map(|child| {
            if child.name == name {
                Some(child)
            } else if matches!(child.name.as_str(), "AlternateContent" | "Choice") {
                child.child(name)
            } else {
                None
            }
        })
    }

    fn descendant(&self, name: &str) -> Option<&Node> {
        self.children.iter().find_map(|child| {
            if child.name == name {
                Some(child)
            } else {
                child.descendant(name)
            }
        })
    }

    /// Its children, an `mc:AlternateContent` replaced by its first choice.
    fn drawn_children(&self) -> Vec<&Node> {
        let mut result: Vec<&Node> = Vec::new();
        for child in &self.children {
            if child.name == "AlternateContent" {
                if let Some(choice) = child.child("Choice") {
                    result.extend(choice.drawn_children());
                }
            } else {
                result.push(child);
            }
        }
        result
    }
}

/// The tree of a drawing. What a text box holds is left out of it: its
/// drawings have records of their own.
fn tree(raw: &str) -> Option<Node> {
    let mut reader = Reader::from_str(raw);
    let mut stack: Vec<Node> = Vec::new();
    let mut in_text: usize = 0;
    loop {
        let start: usize = reader.buffer_position() as usize;
        let event = reader.read_event();
        let end: usize = reader.buffer_position() as usize;
        match event {
            Ok(Event::Start(element)) => {
                let is_text: bool = element.local_name().as_ref() == b"txbxContent";
                if in_text > 0 {
                    in_text += usize::from(is_text);
                    continue;
                }
                in_text = usize::from(is_text);
                stack.push(Node::new(&element, start, end));
            }
            Ok(Event::Empty(element)) if in_text == 0 => {
                stack
                    .last_mut()?
                    .children
                    .push(Node::new(&element, start, end));
            }
            Ok(Event::End(element)) => {
                if in_text > 0 {
                    in_text -= usize::from(element.local_name().as_ref() == b"txbxContent");
                    if in_text > 0 {
                        continue;
                    }
                }
                // The ends of the elements inside the text were never opened.
                if stack
                    .last()
                    .is_none_or(|node| node.name.as_bytes() != element.local_name().as_ref())
                {
                    continue;
                }
                let mut node: Node = stack.pop()?;
                node.inside.end = start;
                node.whole.end = end;
                match stack.last_mut() {
                    Some(parent) => parent.children.push(node),
                    None => return Some(node),
                }
            }
            Ok(Event::Eof) | Err(_) => return None,
            _ => {}
        }
    }
}

struct ShapeReader<'a> {
    fragments: ShapeFragments,
    namespaces: String,
    charts: &'a HashMap<String, Chart>,
}

/// What the walk of one drawing gathers.
#[derive(Default)]
struct Gathered {
    elements: Vec<FixedElement>,
    texts: Vec<ShapeText>,
    failed: bool,
}

impl ShapeReader<'_> {
    fn read(&self, raw: &str, warnings: &mut Vec<ConvertWarning>) -> Option<WordDrawing> {
        let root: Node = tree(raw)?;
        let frame: &Node = root.child("anchor").or_else(|| root.child("inline"))?;
        let extent: &Node = frame.child("extent")?;
        let (width_emu, height_emu) = (extent.number("cx"), extent.number("cy"));
        let (width, height) = (emu(width_emu), emu(height_emu));
        let effect_extent: Insets =
            frame
                .child("effectExtent")
                .map_or_else(Insets::default, |effect| Insets {
                    left: emu(effect.number("l")),
                    top: emu(effect.number("t")),
                    right: emu(effect.number("r")),
                    bottom: emu(effect.number("b")),
                });
        let data: &Node = frame.descendant("graphicData")?;
        let mut gathered = Gathered::default();
        for content in data.drawn_children() {
            match content.name.as_str() {
                "wsp" => {
                    let shift: String = root_shift(content.child("spPr"), width_emu, height_emu);
                    self.shape(raw, content, &shift, &mut gathered, warnings);
                }
                "wgp" => {
                    let mapping: String = group_open(
                        raw,
                        content.child("grpSpPr"),
                        Some((width_emu, height_emu)),
                    );
                    self.walk(raw, content, &mapping, &mut gathered, warnings);
                }
                "wpc" => self.walk(raw, content, "", &mut gathered, warnings),
                "chart" => {
                    let Some(chart) = content
                        .attribute("id")
                        .and_then(|id| self.charts.get(id))
                        .cloned()
                    else {
                        warnings.push(ConvertWarning::UnsupportedElement {
                            format: "DOCX".into(),
                            element: "chart".into(),
                        });
                        return None;
                    };
                    if crate::render::typst_gen::chart_uses_data_table(&chart) {
                        warnings.push(ConvertWarning::FallbackUsed {
                            format: "DOCX".into(),
                            from: format!("chart ({})", chart.title.as_deref().unwrap_or_default()),
                            to: "data table".into(),
                        });
                    }
                    gathered.elements.push(FixedElement {
                        x: 0.0,
                        y: 0.0,
                        width,
                        height,
                        kind: FixedElementKind::Chart(Box::new(chart)),
                    });
                }
                _ => {}
            }
        }
        if gathered.failed || (gathered.elements.is_empty() && gathered.texts.is_empty()) {
            return None;
        }
        Some(WordDrawing {
            group: DrawingGroup {
                width,
                height,
                effect_extent,
                elements: gathered.elements,
                texts: Vec::new(),
                anchor: None,
            },
            texts: gathered.texts,
        })
    }

    fn walk(
        &self,
        raw: &str,
        group: &Node,
        open: &str,
        gathered: &mut Gathered,
        warnings: &mut Vec<ConvertWarning>,
    ) {
        for child in group.drawn_children() {
            match child.name.as_str() {
                "wsp" => self.shape(raw, child, open, gathered, warnings),
                "pic" => {
                    let body: String = format!("<p:pic>{}</p:pic>", &raw[child.inside.clone()]);
                    if let Some(elements) = self.elements(open, &body, warnings) {
                        gathered.elements.extend(elements);
                    }
                }
                "grpSp" | "wgp" => {
                    let inner: String =
                        format!("{open}{}", group_open(raw, child.child("grpSpPr"), None));
                    self.walk(raw, child, &inner, gathered, warnings);
                }
                "graphicFrame" | "contentPart" => warnings.push(ConvertWarning::UnsupportedElement {
                    format: "DOCX".into(),
                    element: "chart, diagram or ink inside a drawing group".into(),
                }),
                _ => {}
            }
        }
    }

    fn elements(
        &self,
        open: &str,
        body: &str,
        warnings: &mut Vec<ConvertWarning>,
    ) -> Option<Vec<FixedElement>> {
        let close: String = "</p:grpSp>".repeat(open.matches("<p:grpSp>").count());
        let xml: String = format!(
            "<p:spTree{}>{open}{body}{close}</p:spTree>",
            self.namespaces
        );
        let (elements, found) = self.fragments.parse(&xml).ok()?;
        for mut warning in found {
            match &mut warning {
                ConvertWarning::UnsupportedElement { format, .. }
                | ConvertWarning::PartialElement { format, .. }
                | ConvertWarning::FallbackUsed { format, .. }
                | ConvertWarning::ParseSkipped { format, .. } => *format = "DOCX".into(),
            }
            warnings.push(warning);
        }
        Some(elements)
    }

    fn shape(
        &self,
        raw: &str,
        shape: &Node,
        open: &str,
        gathered: &mut Gathered,
        warnings: &mut Vec<ConvertWarning>,
    ) {
        let Some(properties) = shape.child("spPr") else {
            gathered.failed = true;
            return;
        };
        let style: &str = shape
            .child("style")
            .map_or("", |style| &raw[style.whole.clone()]);
        let content: Option<&Node> = shape
            .child("txbx")
            .and_then(|text| text.child("txbxContent"));
        let text_body: String = if content.is_some() {
            let body: &str = shape
                .child("bodyPr")
                .map_or("<a:bodyPr/>", |body| &raw[body.whole.clone()]);
            format!("<p:txBody>{body}{PROBE}</p:txBody>")
        } else {
            String::new()
        };
        let xml: String = format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"1\" name=\"s\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>{}{style}{text_body}</p:sp>",
            &raw[properties.whole.clone()]
        );
        let Some(elements) = self.elements(open, &xml, warnings) else {
            gathered.failed = true;
            return;
        };
        let preset: Option<&str> = properties
            .child("prstGeom")
            .and_then(|geometry| geometry.attribute("prst"));
        let mut placed: bool = content.is_none();
        for mut element in elements {
            let mut text: Option<ShapeText> = None;
            if let FixedElementKind::TextBox(text_box) = &mut element.kind
                && let Some(content) = content
                && !placed
            {
                placed = true;
                let color: Option<Color> = probe_color(text_box);
                text_box.content.clear();
                text = Some(ShapeText {
                    after: 0,
                    frame: text_frame(
                        text_box,
                        preset,
                        [element.x, element.y, element.width, element.height],
                    ),
                    color,
                    content_xml: raw[content.inside.clone()].to_string(),
                });
                if text_box.fill.is_none() && text_box.stroke.is_none() {
                    gathered.texts.extend(text.take().map(|text| ShapeText {
                        after: gathered.elements.len(),
                        ..text
                    }));
                    continue;
                }
            }
            gathered.elements.push(element);
            gathered.texts.extend(text.map(|text| ShapeText {
                after: gathered.elements.len(),
                ..text
            }));
        }
        // Text the reader placed nowhere would be lost.
        gathered.failed |= !placed;
    }
}

fn emu(value: f64) -> f64 {
    emu_to_pt(value.round() as i64)
}

fn transform(off: (f64, f64), ext: (f64, f64), child_off: (f64, f64), child_ext: (f64, f64)) -> String {
    format!(
        "<a:xfrm><a:off x=\"{}\" y=\"{}\"/><a:ext cx=\"{}\" cy=\"{}\"/><a:chOff x=\"{}\" y=\"{}\"/><a:chExt cx=\"{}\" cy=\"{}\"/></a:xfrm>",
        off.0 as i64,
        off.1 as i64,
        ext.0 as i64,
        ext.1 as i64,
        child_off.0 as i64,
        child_off.1 as i64,
        child_ext.0 as i64,
        child_ext.1 as i64,
    )
}

/// The group that brings a lone shape, which may state an offset of its own,
/// to the drawing's top left corner. Empty when it is there already.
fn root_shift(properties: Option<&Node>, width: f64, height: f64) -> String {
    let Some(off) = properties
        .and_then(|properties| properties.child("xfrm"))
        .and_then(|xfrm| xfrm.child("off"))
    else {
        return String::new();
    };
    let off: (f64, f64) = (off.number("x"), off.number("y"));
    if off == (0.0, 0.0) {
        return String::new();
    }
    format!(
        "<p:grpSp><p:grpSpPr>{}</p:grpSpPr>",
        transform((0.0, 0.0), (width, height), off, (width, height))
    )
}

/// Open the `p:grpSp` that stands for a Word group. `frame` is the drawing's
/// extent when the group is the drawing itself, which Word lays out over it
/// whatever offset the group states.
fn group_open(raw: &str, properties: Option<&Node>, frame: Option<(f64, f64)>) -> String {
    let Some(properties) = properties else {
        return "<p:grpSp><p:grpSpPr/>".to_string();
    };
    let Some(frame) = frame else {
        return format!("<p:grpSp>{}", &raw[properties.whole.clone()]);
    };
    let pair = |name: &str, first: &str, second: &str| -> Option<(f64, f64)> {
        let node: &Node = properties.child("xfrm")?.child(name)?;
        Some((node.number(first), node.number(second)))
    };
    let mut inside: String = transform(
        (0.0, 0.0),
        frame,
        pair("chOff", "x", "y").unwrap_or_default(),
        pair("chExt", "cx", "cy").unwrap_or(frame),
    );
    for child in &properties.children {
        if child.name != "xfrm" {
            inside.push_str(&raw[child.whole.clone()]);
        }
    }
    format!("<p:grpSp><p:grpSpPr>{inside}</p:grpSpPr>")
}

/// The colour the shape's style gave the probe; black is what text has
/// without one.
fn probe_color(text_box: &TextBoxData) -> Option<Color> {
    text_box
        .content
        .iter()
        .find_map(|block| match block {
            crate::ir::Block::Paragraph(paragraph) => paragraph.runs.first(),
            _ => None,
        })
        .and_then(|run| run.style.color)
        .filter(|color| (color.r, color.g, color.b) != (0, 0, 0))
}

/// How far a preset's text rectangle lies inside its box, as fractions of the
/// width at both sides and of the height above and below.
fn preset_text_fractions(preset: Option<&str>) -> (f64, f64, f64) {
    const CIRCLE: f64 = (1.0 - std::f64::consts::FRAC_1_SQRT_2) / 2.0;
    match preset {
        Some("ellipse" | "flowChartConnector") => (CIRCLE, CIRCLE, CIRCLE),
        Some("triangle") => (0.25, 0.5, 0.0),
        Some("diamond" | "flowChartDecision") => (0.25, 0.25, 0.25),
        _ => (0.0, 0.0, 0.0),
    }
}

fn text_frame(
    text_box: &TextBoxData,
    preset: Option<&str>,
    [mut x, mut y, mut width, mut height]: [f64; 4],
) -> FloatingTextBox {
    let (side, above, below) = preset_text_fractions(preset);
    let mut padding = Insets {
        left: text_box.padding.left + width * side,
        right: text_box.padding.right + width * side,
        top: text_box.padding.top + height * above,
        bottom: text_box.padding.bottom + height * below,
    };
    let mut rotation: f64 = text_box.shape_rotation_deg.unwrap_or_default();
    // Text written along the box's side is laid out in the box turned about
    // its centre.
    if let Some(turn) = text_box.text_rotation_deg {
        rotation += turn;
        let quarter: f64 = turn.rem_euclid(360.0);
        if quarter == 90.0 || quarter == 270.0 {
            (x, y) = (x + (width - height) / 2.0, y + (height - width) / 2.0);
            (width, height) = (height, width);
            padding = if quarter == 90.0 {
                Insets {
                    left: padding.top,
                    top: padding.right,
                    right: padding.bottom,
                    bottom: padding.left,
                }
            } else {
                Insets {
                    left: padding.bottom,
                    top: padding.left,
                    right: padding.top,
                    bottom: padding.right,
                }
            };
        }
    }
    let rotation: f64 = rotation.rem_euclid(360.0);
    FloatingTextBox {
        content: Vec::new(),
        wrap_mode: WrapMode::None,
        width,
        height,
        fill: None,
        stroke: None,
        shape_rotation_deg: (rotation != 0.0).then_some(rotation),
        padding,
        vertical_align: text_box.vertical_align,
        vertical_anchor: FrameAnchor::Text,
        vertical_position_align: None,
        horizontal_align: None,
        horizontal_anchor: FrameAnchor::Text,
        offset_x: x,
        offset_y: y,
    }
}

/// Whether a floating picture needs more of its anchor than a plain offset
/// from its paragraph: text around it, an alignment, or a frame of its own.
pub(super) fn placed_as_group(anchor: &super::contexts::AnchorPlacement) -> bool {
    matches!(
        anchor.wrap_mode(),
        WrapMode::Square | WrapMode::Tight | WrapMode::TopAndBottom
    ) || anchor.horizontal.align.is_some()
        || anchor.vertical.align.is_some()
        || anchor.horizontal.frame != DrawingFrame::Text
}

/// A floating picture as a drawing of one element, or the picture itself when
/// it states no size.
pub(super) fn picture_group(
    picture: FloatingImage,
    anchor: DrawingGroupAnchor,
) -> Result<DrawingGroup, Box<FloatingImage>> {
    let (Some(width), Some(height)) = (picture.image.width, picture.image.height) else {
        return Err(Box::new(picture));
    };
    Ok(DrawingGroup {
        width,
        height,
        effect_extent: Insets::default(),
        elements: vec![FixedElement {
            x: 0.0,
            y: 0.0,
            width,
            height,
            kind: FixedElementKind::Image(picture.image),
        }],
        texts: Vec::new(),
        anchor: Some(anchor),
    })
}
