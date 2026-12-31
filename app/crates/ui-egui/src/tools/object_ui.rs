//! Same-page mixed selection in Edit a PDF. Source references belong to one document
//! generation; a drag previews geometry and commits one engine edit on release.

use std::collections::HashMap;

use documental_engine::{Document, Edit, EditableObject, MAX_MOVE_OBJECTS, ObjectKind, ObjectTarget};
use documental_render::DocInfo;
use egui::{Color32, Pos2, Rect, Stroke};

use crate::canvas::{DocView, PageToolContext, PageXform};
use crate::page_cursor::Layer;
use crate::page_router::{Hit, ObjectsPart, Owner};

const BLUE: Color32 = Color32::from_rgb(0x14, 0x73, 0xE6);

#[derive(Default)]
pub(crate) struct ObjectSelection {
    generation: Option<u64>,
    cache: HashMap<usize, Result<Vec<EditableObject>, String>>,
    page: Option<usize>,
    selected: Vec<EditableObject>,
    gesture: Option<Gesture>,
    /// Expected geometry after our own edit, for remapping indexes that grouping can change.
    pending: Option<Vec<EditableObject>>,
    pub notice: Option<String>,
    pub hold_editor: bool,
    blocked_page: Option<usize>,
    input_blocked: bool,
    /// A drawing tool is chosen (Edit a PDF ▸ Shapes): the next drag on a page draws that shape.
    pub(crate) draw: Option<documental_engine::ShapeKind>,
    /// A paragraph (page, block) to select once the document is at hand: Esc in the inline
    /// editor asks for it, and the next `prepare` selects it.
    select_paragraph: Option<(usize, usize)>,
}

#[derive(Clone, Copy)]
struct Gesture {
    start: Pos2,
    now: Pos2,
    marquee: bool,
    additive: bool,
    /// Resizing vector paths by a handle: the user-space edges it moves (-1 the low edge, 1 the
    /// high one, 0 neither), and the box the release would give, in user space.
    handle: Option<[i8; 2]>,
    preview: Option<[f64; 4]>,
    /// Drawing a new shape of this kind from `start` to `now`.
    draw: Option<documental_engine::ShapeKind>,
}

impl Gesture {
    fn new(start: Pos2, marquee: bool, additive: bool) -> Self {
        Gesture { start, now: start, marquee, additive, handle: None, preview: None, draw: None }
    }
}

impl ObjectSelection {
    /// Clear any object-selection gesture and the page it was blocking.
    pub(crate) fn cancel_pointer_gesture(&mut self) {
        self.gesture = None;
        self.blocked_page = None;
    }

    pub fn count(&self) -> usize {
        self.selected.len()
    }

    /// A preview belongs to the active, focused document. Returning from another tab or a
    /// modal must not turn a release that happened elsewhere into a document edit.
    pub fn set_input_blocked(&mut self, blocked: bool) {
        self.input_blocked = blocked;
        if blocked {
            self.gesture = None;
            self.blocked_page = None;
        }
    }

    fn clear(&mut self) {
        self.page = None;
        self.selected.clear();
        self.gesture = None;
        self.pending = None;
        self.blocked_page = None;
        self.select_paragraph = None;
    }

    /// Select paragraph `block` of `page` as an object at the next `prepare`, as Acrobat does
    /// when Esc leaves a text box: the box is then selected, so Delete removes it, the arrow keys
    /// move it and its frame drags it, without aiming for the frame.
    pub(crate) fn select_paragraph_next(&mut self, page: usize, block: usize) {
        self.select_paragraph = Some((page, block));
    }

    pub fn prepare(&mut self, doc: &Document, enabled: bool, ctx: &egui::Context) {
        self.hold_editor = false;
        if !enabled {
            self.clear();
            return;
        }
        let generation = doc.edit_generation();
        if self.generation != Some(generation) {
            self.cache.clear();
            self.gesture = None;
            let expected = self.pending.take();
            let remapped = self.page.zip(expected).and_then(|(page, expected)| {
                let inventory = doc.editable_objects(page).ok()?;
                let mut out = Vec::new();
                for old in expected {
                    let mut matches = inventory.iter().filter(|o| {
                        // A path keeps its place in the drawing order when it is moved, resized
                        // or restyled, while its box (stroke included) is not exactly predictable.
                        if old.target.kind == ObjectKind::Path {
                            return o.target == old.target;
                        }
                        o.target.kind == old.target.kind
                            && o.content_type == old.content_type
                            && o.text == old.text
                            && o.rect.iter().zip(old.rect).all(|(a, b)| (a - b).abs() < 0.01)
                    });
                    let object = matches.next()?;
                    if matches.next().is_some() || out.iter().any(|o: &EditableObject| o.target == object.target) {
                        return None;
                    }
                    out.push(object.clone());
                }
                Some(out)
            });
            if let Some(objects) = remapped {
                self.selected = objects;
            } else {
                self.clear();
            }
            self.generation = Some(generation);
        } else {
            // A refused edit keeps the generation and the original selection.
            self.pending = None;
        }
        if self.draw.is_some() && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape)) {
            self.draw = None;
            self.gesture = None;
        }
        if self.page.is_some() && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape)) {
            self.clear();
        }
        // After the Escape check: the Esc that closed the editor must not clear what it selected.
        if let Some((page, block)) = self.select_paragraph.take()
            && let Ok(objects) = self.inventory(doc, page)
            && let Some(object) = objects.into_iter().find(|o| o.target == ObjectTarget { kind: ObjectKind::Text, index: block })
        {
            self.clear();
            self.page = Some(page);
            self.selected.push(object);
        }
    }

    /// The move of the whole selection by `offset` (user space). The selection follows it.
    fn move_by(&mut self, page: usize, offset: [f64; 2]) -> Edit {
        let mut expected = self.selected.clone();
        for object in &mut expected {
            object.rect = [object.rect[0] + offset[0], object.rect[1] + offset[1], object.rect[2] + offset[0], object.rect[3] + offset[1]];
        }
        self.pending = Some(expected);
        Edit::MoveObjects { page, objects: self.selected.iter().map(|o| o.target).collect(), offset }
    }

    /// Resize the selected paths by a user-space transform. They stay selected.
    fn transform_paths(&mut self, page: usize, t: [f64; 6]) -> Edit {
        self.pending = Some(self.selected.clone());
        Edit::EditPaths { page, paths: path_indexes(self), change: documental_engine::PathChange::Transform(t) }
    }

    /// Give the selected paths another colour or line width. They stay selected.
    fn restyle_paths(&mut self, page: usize, style: documental_engine::PathStyle) -> Edit {
        self.pending = Some(self.selected.clone());
        Edit::EditPaths { page, paths: path_indexes(self), change: documental_engine::PathChange::Style(style) }
    }

    /// Align or distribute the selection (see `documental_engine::align_moves`), in displayed space so
    /// left is left on a rotated page. The objects stay selected where they land.
    fn align(&mut self, page: usize, how: &str, xf: &PageXform, info: &DocInfo, doc: &Document) -> Option<Edit> {
        let rects: Vec<[f64; 4]> = self
            .selected
            .iter()
            .map(|o| {
                let r = screen(xf, info, page, o);
                let (a, b) = (xf.screen_to_view(r.min), xf.screen_to_view(r.max));
                [f64::from(a.0.min(b.0)), f64::from(a.1.min(b.1)), f64::from(a.0.max(b.0)), f64::from(a.1.max(b.1))]
            })
            .collect();
        let moves = documental_engine::align_moves(&rects, how).ok()?;
        let mut each = Vec::with_capacity(moves.len());
        let mut expected = self.selected.clone();
        for (object, m) in expected.iter_mut().zip(moves) {
            let offset = doc.object_move_offset(page, m).ok()?;
            object.rect = [object.rect[0] + offset[0], object.rect[1] + offset[1], object.rect[2] + offset[0], object.rect[3] + offset[1]];
            each.push((object.target, offset));
        }
        self.pending = Some(expected);
        Some(Edit::MoveObjectsEach { page, moves: each })
    }

    fn inventory(&mut self, doc: &Document, page: usize) -> Result<Vec<EditableObject>, String> {
        if self.cache.len() >= 8 && !self.cache.contains_key(&page) {
            self.cache.clear();
        }
        self.cache.entry(page).or_insert_with(|| doc.editable_objects(page)).clone()
    }
}

fn screen(xf: &PageXform, info: &DocInfo, page: usize, object: &EditableObject) -> Rect {
    xf.user_rect(info, page, object.rect.map(|v| v as f32))
}

/// Whether `p` is on `object` for a click: a line (a stroked path that is not filled) only near
/// its outline, so a press inside a table cell's frame still selects an area or the cell's text.
fn on_object(xf: &PageXform, info: &DocInfo, page: usize, object: &EditableObject, p: Pos2) -> bool {
    let r = screen(xf, info, page, object);
    if !r.expand(if object.content_type == "line" { 4.0 } else { 2.0 }).contains(p) {
        return false;
    }
    let inner = r.shrink(5.0);
    object.content_type != "line" || !inner.is_positive() || !inner.contains(p)
}

/// The selection is vector paths only: it then has resize handles.
fn paths_only(s: &ObjectSelection) -> bool {
    !s.selected.is_empty() && s.selected.iter().all(|o| o.target.kind == ObjectKind::Path)
}

/// The selected paths' indexes (into `Document::page_paths`).
fn path_indexes(s: &ObjectSelection) -> Vec<usize> {
    s.selected.iter().filter(|o| o.target.kind == ObjectKind::Path).map(|o| o.target.index).collect()
}

/// The box around the selection, in user space.
fn user_union(s: &ObjectSelection) -> [f64; 4] {
    s.selected
        .iter()
        .fold([f64::MAX, f64::MAX, f64::MIN, f64::MIN], |r, o| [r[0].min(o.rect[0]), r[1].min(o.rect[1]), r[2].max(o.rect[2]), r[3].max(o.rect[3])])
}

/// The eight handles of box `r` (user space) on screen, each with the user-space edges it moves
/// (-1 the low edge, 1 the high one, 0 neither), so a rotated page or view gets them right.
fn handles(xf: &PageXform, info: &DocInfo, page: usize, r: [f64; 4]) -> Vec<(Pos2, [i8; 2])> {
    let at = |side: i8, lo: f64, hi: f64| match side {
        -1 => lo,
        1 => hi,
        _ => f64::midpoint(lo, hi),
    };
    let mut out = Vec::with_capacity(8);
    for xs in [-1i8, 0, 1] {
        for ys in [-1i8, 0, 1] {
            if xs == 0 && ys == 0 {
                continue;
            }
            let (x, y) = (at(xs, r[0], r[2]) as f32, at(ys, r[1], r[3]) as f32);
            out.push((xf.user_rect(info, page, [x, y, x, y]).center(), [xs, ys]));
        }
    }
    out
}

/// The box a handle drag gives: the handle's edges moved by `delta` (user space), at least two
/// points wide and high; with Shift on a corner, the same scale both ways.
fn resized(r: [f64; 4], handle: [i8; 2], delta: [f64; 2], keep_ratio: bool) -> [f64; 4] {
    let mut out = r;
    let min = 2.0;
    match handle[0] {
        -1 => out[0] = (r[0] + delta[0]).min(r[2] - min),
        1 => out[2] = (r[2] + delta[0]).max(r[0] + min),
        _ => {}
    }
    match handle[1] {
        -1 => out[1] = (r[1] + delta[1]).min(r[3] - min),
        1 => out[3] = (r[3] + delta[1]).max(r[1] + min),
        _ => {}
    }
    if keep_ratio && handle[0] != 0 && handle[1] != 0 {
        let (sx, sy) = ((out[2] - out[0]) / (r[2] - r[0]).max(1e-6), (out[3] - out[1]) / (r[3] - r[1]).max(1e-6));
        let k = sx.max(sy);
        let (w, h) = ((r[2] - r[0]) * k, (r[3] - r[1]) * k);
        if handle[0] == -1 {
            out[0] = out[2] - w;
        } else {
            out[2] = out[0] + w;
        }
        if handle[1] == -1 {
            out[1] = out[3] - h;
        } else {
            out[3] = out[1] + h;
        }
    }
    out
}

/// The user-space transform taking box `from` onto box `to`.
fn box_transform(from: [f64; 4], to: [f64; 4]) -> [f64; 6] {
    let sx = (to[2] - to[0]) / (from[2] - from[0]).max(1e-6);
    let sy = (to[3] - to[1]) / (from[3] - from[1]).max(1e-6);
    [sx, 0.0, 0.0, sy, to[0] - sx * from[0], to[1] - sy * from[1]]
}

fn modified(ui: &egui::Ui) -> bool {
    ui.input(|i| {
        let modifiers = i
            .events
            .iter()
            .find_map(|e| match e {
                egui::Event::PointerButton { button: egui::PointerButton::Primary, pressed: true, modifiers, .. } => Some(*modifiers),
                _ => None,
            })
            .unwrap_or(i.modifiers);
        modifiers.shift || modifiers.ctrl || modifiers.command
    })
}

fn single(view: &DocView, page: usize) -> Option<ObjectTarget> {
    if let Some((_, index)) = view.content.selected.filter(|(p, _)| *p == page) {
        Some(ObjectTarget { kind: ObjectKind::Added, index })
    } else if let Some(s) = view.image_selection.as_ref().filter(|s| s.page == page) {
        Some(ObjectTarget { kind: ObjectKind::Image, index: s.index })
    } else {
        view.line_editor.as_ref().filter(|e| e.page == page).map(|e| ObjectTarget { kind: ObjectKind::Text, index: e.block })
    }
}

fn leave_single(view: &mut DocView) {
    view.content.selected = None;
    view.image_selection = None;
    view.line_editor = None;
    view.block_drag = None;
}

/// What of the objects lies under `p` on `page`: the objects selected together (a drag moves
/// them), or the frame around the paragraph open for typing (`open`: its box on screen), which
/// takes hold of the box as in Acrobat: a click selects it, a drag moves it, its text keeps the
/// caret.
pub(crate) fn hit(view: &DocView, xf: &PageXform, info: &DocInfo, page: usize, open: Option<Rect>, p: Pos2) -> Option<Hit> {
    let s = &view.objects;
    if s.page == Some(page) && paths_only(s) && handles(xf, info, page, user_union(s)).iter().any(|(h, _)| h.distance(p) <= 6.0) {
        return Some(Hit::new(Owner::Objects { part: ObjectsPart::Selection }, Layer::Handle, egui::CursorIcon::Crosshair));
    }
    if s.page == Some(page) && !s.selected.is_empty() && s.selected.iter().fold(Rect::NOTHING, |r, o| r.union(screen(xf, info, page, o))).contains(p)
    {
        return Some(Hit::new(Owner::Objects { part: ObjectsPart::Selection }, Layer::Placed, egui::CursorIcon::Move));
    }
    open.filter(|r| on_frame(r.shrink(2.0), p)).map(|_| Hit::new(Owner::Objects { part: ObjectsPart::Frame }, Layer::Handle, egui::CursorIcon::Move))
}

/// Returns true while group selection owns the interaction. Ordinary clicks still reach the
/// single-object text/resize tools. A text draft is finished or discarded through its editor.
pub(crate) fn page_input(cx: PageToolContext<'_>, view: &mut DocView) -> bool {
    let PageToolContext { ui, xf, ptr, page, .. } = cx;
    if view.objects.input_blocked {
        return true;
    }
    if view.content.draft.is_some() || view.line_editor.as_ref().is_some_and(|e| e.has_changes()) {
        let blocked = view.objects.blocked_page == Some(page);
        let modifier_press = ptr.pressed().is_some() && modified(ui) && ptr.pos.is_some_and(|p| xf.rect.contains(p) && ui.clip_rect().contains(p));
        if blocked || modifier_press {
            view.objects.hold_editor = true;
            view.objects.blocked_page = ptr.primary_down.then_some(page);
            if modifier_press {
                view.objects.notice = Some(tl!("Finish or discard the text being edited before selecting several objects.").into());
            }
            return true;
        }
        return false;
    }
    let mut selection = std::mem::take(&mut view.objects);
    let result = input(&mut selection, cx, view);
    view.objects = selection;
    result
}

#[allow(clippy::cognitive_complexity)]
fn input(s: &mut ObjectSelection, cx: PageToolContext<'_>, view: &mut DocView) -> bool {
    let PageToolContext { ui, resp, xf, ptr, page, doc, .. } = cx;
    let pointer = ptr.pos;
    let (pressed, down) = (ptr.pressed().is_some(), ptr.primary_down);
    let info = &doc.info;
    if s.page == Some(page)
        && let Some(mut gesture) = s.gesture
    {
        if let Some(p) = pointer {
            gesture.now = p;
        }
        // The box a handle drag gives, also on the frame of a release that came right after
        // the press (a quick drag has had no frame in between).
        if let Some(handle) = gesture.handle {
            let (a, b) = (xf.screen_to_view(gesture.start), xf.screen_to_view(gesture.now));
            let shift = ui.input(|i| i.modifiers.shift);
            gesture.preview = doc
                .object_move_offset(page, [f64::from(b.0 - a.0), f64::from(b.1 - a.1)])
                .ok()
                .map(|delta| resized(user_union(s), handle, delta, shift));
        }
        if !down && let Some(kind) = gesture.draw {
            // A drawn shape: from the press to the release, in the page's user space.
            s.gesture = None;
            s.draw = None;
            let (a, b) = (xf.screen_to_view(gesture.start), xf.screen_to_view(gesture.now));
            let from = doc.view_to_user(page, [f64::from(a.0), f64::from(a.1)]);
            let to = doc.view_to_user(page, [f64::from(b.0), f64::from(b.1)]);
            if let (Ok(from), Ok(to)) = (from, to)
                && gesture.start.distance(gesture.now) > 3.0
                && view.pending_edit.is_none()
            {
                let shape = documental_engine::NewShape { kind, from, to, stroke: [0.0, 0.0, 0.0], fill: None, width: 1.5 };
                view.pending_edit = Some(Edit::AddShape { page, shape });
            }
            return true;
        }
        if !down {
            if !gesture.marquee && gesture.start.distance(gesture.now) <= 3.0 && resp.double_clicked() {
                s.clear();
                return false;
            }
            s.gesture = None;
            if gesture.marquee {
                let area = Rect::from_two_pos(gesture.start, gesture.now).intersect(xf.rect);
                if !gesture.additive {
                    s.selected.clear();
                }
                if area.width() > 3.0
                    && area.height() > 3.0
                    && let Ok(objects) = s.inventory(doc, page)
                {
                    let candidates: Vec<_> = objects.into_iter().filter(|o| area.intersects(screen(xf, info, page, o))).collect();
                    let mut selected = s.selected.clone();
                    for object in candidates {
                        if !selected.iter().any(|o| o.target == object.target) {
                            selected.push(object);
                        }
                    }
                    if selected.len() <= MAX_MOVE_OBJECTS {
                        s.selected = selected;
                    } else {
                        s.notice = Some(tl!("Select at most 1000 objects at a time.").into());
                    }
                }
                if s.selected.is_empty() {
                    s.clear();
                }
            } else if gesture.handle.is_some() {
                // A resize by a handle: the box shown while dragging becomes the paths' box.
                let from = user_union(s);
                if let Some(to) = gesture.preview.filter(|to| view.pending_edit.is_none() && from.iter().zip(to).any(|(a, b)| (a - b).abs() > 0.01)) {
                    view.pending_edit = Some(s.transform_paths(page, box_transform(from, to)));
                }
            } else if let Some((dest, dxf)) = view
                .visible_page_rects()
                .into_iter()
                .find(|(p, r)| *p != page && r.contains(gesture.now))
                .and_then(|(p, _)| Some((p, view.page_xform(p)?)))
                .filter(|_| gesture.start.distance(gesture.now) > 3.0 && view.pending_edit.is_none())
            {
                // Dropped on another page: lines, shapes, pictures and paragraphs go there, as Draw does.
                let (a, b) = (xf.screen_to_view(gesture.start), dxf.screen_to_view(gesture.now));
                let from = doc.view_to_user(page, [f64::from(a.0), f64::from(a.1)]);
                let to = doc.view_to_user(dest, [f64::from(b.0), f64::from(b.1)]);
                match (from, to) {
                    (Ok(from), Ok(to)) if s.selected.iter().all(|o| o.target.kind != ObjectKind::Added) => {
                        view.pending_edit = Some(Edit::MoveObjectsToPage {
                            from: page,
                            objects: s.selected.iter().map(|o| o.target).collect(),
                            to: dest,
                            offset: [to[0] - from[0], to[1] - from[1]],
                        });
                        s.clear();
                    }
                    _ => s.notice = Some(tl!("Added notes move to another page with Copy and Paste.").into()),
                }
            } else if gesture.start.distance(gesture.now) > 3.0 && view.pending_edit.is_none() {
                let (a, b) = (xf.screen_to_view(gesture.start), xf.screen_to_view(gesture.now));
                match doc.object_move_offset(page, [f64::from(b.0 - a.0), f64::from(b.1 - a.1)]) {
                    Ok(offset) => view.pending_edit = Some(s.move_by(page, offset)),
                    Err(_) => s.notice = Some(tl!("These objects could not be moved. Select them again and try a smaller move.").into()),
                }
            }
        } else {
            s.gesture = Some(gesture);
        }
        view.cursor
            .claim(Layer::Drag, if gesture.marquee || gesture.handle.is_some() { egui::CursorIcon::Crosshair } else { egui::CursorIcon::Move });
        return true;
    }
    let Some(p) = pointer.filter(|p| xf.rect.contains(*p) && ui.clip_rect().contains(*p) && resp.rect.contains(*p)) else {
        return s.page == Some(page) && !s.selected.is_empty();
    };
    if !pressed {
        return s.page == Some(page) && !s.selected.is_empty();
    }
    let objects = match s.inventory(doc, page) {
        Ok(objects) => objects,
        Err(_) => {
            if modified(ui) {
                s.notice = Some(tl!("This page contains objects that cannot be selected together.").into());
                return true;
            }
            return false;
        }
    };
    // A drawing tool takes the press, wherever it is: the drag draws the shape.
    if let Some(kind) = s.draw {
        let draw = s.draw;
        s.clear();
        s.draw = draw;
        let mut gesture = Gesture::new(p, false, false);
        gesture.draw = Some(kind);
        s.page = Some(page);
        s.gesture = Some(gesture);
        leave_single(view);
        view.current = page;
        return true;
    }
    let additive = modified(ui);
    // A page-sized background image must not hide editable labels or added notes.
    // Within each kind, prefer the last object as the ordinary single-item tools do.
    // Lines and shapes come last, so the text and pictures drawn over a frame are found first.
    let hit = [ObjectKind::Added, ObjectKind::Text, ObjectKind::Image, ObjectKind::Path]
        .into_iter()
        .find_map(|kind| objects.iter().rev().find(|o| o.target.kind == kind && on_object(xf, info, page, o, p)));
    if additive {
        if s.page != Some(page) {
            s.clear();
            s.page = Some(page);
            if let Some(target) = single(view, page)
                && let Some(object) = objects.iter().find(|o| o.target == target)
            {
                s.selected.push(object.clone());
            }
        }
        if let Some(object) = hit {
            if let Some(index) = s.selected.iter().position(|o| o.target == object.target) {
                s.selected.remove(index);
            } else if s.selected.len() < MAX_MOVE_OBJECTS {
                s.selected.push(object.clone());
            } else {
                s.notice = Some(tl!("Select at most 1000 objects at a time.").into());
            }
        } else {
            s.gesture = Some(Gesture::new(p, true, true));
        }
        leave_single(view);
        view.current = page;
        return true;
    }
    // What the press was on ([`hit`]): the selection moves; the frame of the paragraph open for
    // typing selects its box (for the arrow keys) and moves it.
    let owner = view.router.owner(page);
    if owner == Some(Owner::Objects { part: ObjectsPart::Selection }) && !resp.double_clicked() {
        let mut gesture = Gesture::new(p, false, false);
        if paths_only(s) {
            gesture.handle = handles(xf, info, page, user_union(s)).into_iter().find(|(h, _)| h.distance(p) <= 6.0).map(|(_, side)| side);
        }
        s.gesture = Some(gesture);
        return true;
    }
    if owner == Some(Owner::Objects { part: ObjectsPart::Frame })
        && let Some(block) = view.line_editor.as_ref().filter(|e| e.page == page && !e.has_changes()).map(|e| e.block)
        && let Some(object) = objects.iter().find(|o| o.target == ObjectTarget { kind: ObjectKind::Text, index: block })
    {
        s.clear();
        s.page = Some(page);
        s.selected.push(object.clone());
        s.gesture = Some(Gesture::new(p, false, false));
        leave_single(view);
        view.current = page;
        return true;
    }
    // A line or shape has no single-object tool of its own: a press selects it here, and a drag
    // from that press moves it, as in LibreOffice Draw.
    if let Some(object) = hit.filter(|o| o.target.kind == ObjectKind::Path && view.router.owner(page).is_none()) {
        s.clear();
        s.page = Some(page);
        s.selected.push(object.clone());
        s.gesture = Some(Gesture::new(p, false, false));
        leave_single(view);
        view.current = page;
        return true;
    }
    s.clear();
    // A press on something (a paragraph, its edge reaching past its box #2276, a picture, added
    // content) is its own; only one on the empty page starts an area selection.
    if hit.is_some() || view.router.owner(page).is_some() {
        return false;
    }
    leave_single(view);
    s.page = Some(page);
    s.gesture = Some(Gesture::new(p, true, false));
    view.current = page;
    true
}

/// Whether `p` is on the frame drawn around a paragraph open for typing (`r`, screen): just
/// outside the text, where a press would otherwise close the paragraph.
fn on_frame(r: Rect, p: Pos2) -> bool {
    r.expand(2.0 + crate::edit_text_ui::FRAME_REACH).contains(p) && !r.expand(2.0).contains(p)
}

/// The arrow keys move the selected image or objects a point, Shift and an arrow ten points,
/// as in Acrobat. They are taken before the view turns the page with them.
pub(crate) fn nudge_keys(ctx: &egui::Context, view: &mut DocView, doc: &Document) {
    if ctx.egui_wants_keyboard_input() || view.pending_edit.is_some() {
        return;
    }
    let image = view.image_selection.as_ref().filter(|s| !s.dragging()).map(|s| (s.page, s.index));
    let objects = view.objects.page.filter(|_| !view.objects.selected.is_empty() && view.objects.gesture.is_none());
    let Some(page) = objects.or(image.map(|(page, _)| page)) else { return };
    let Some(xf) = view.page_xform(page) else { return };
    use egui::Key;
    let mut step = egui::Vec2::ZERO;
    ctx.input_mut(|i| {
        // Only an arrow pressed alone or with Shift, judged by each press's own modifiers (the
        // frame's can differ when a key is let go in the same frame). Alt+← / Alt+→ go back and
        // forward through the view history (#3632) and Ctrl/⌘+← / → turn the page, both in
        // `canvas::shortcuts`.
        i.events.retain(|e| {
            let egui::Event::Key { key, pressed: true, modifiers, .. } = e else { return true };
            if modifiers.alt || modifiers.ctrl || modifiers.command || modifiers.mac_cmd {
                return true;
            }
            let direction = match key {
                Key::ArrowLeft => egui::vec2(-1.0, 0.0),
                Key::ArrowRight => egui::vec2(1.0, 0.0),
                Key::ArrowUp => egui::vec2(0.0, -1.0),
                Key::ArrowDown => egui::vec2(0.0, 1.0),
                _ => return true,
            };
            step += direction * if modifiers.shift { 10.0 } else { 1.0 };
            false
        });
    });
    if step == egui::Vec2::ZERO {
        return;
    }
    // A point on screen, whatever the zoom and the view's rotation: one screen pixel's step in
    // view space, at unit length.
    let c = xf.rect.center();
    let unit = |d: egui::Vec2| {
        let (a, b) = (xf.screen_to_view(c), xf.screen_to_view(c + d));
        let v = egui::vec2(b.0 - a.0, b.1 - a.1);
        if v.length() > 0.0 { v / v.length() } else { egui::Vec2::ZERO }
    };
    let delta = unit(egui::vec2(1.0, 0.0)) * step.x + unit(egui::vec2(0.0, 1.0)) * step.y;
    let Ok(offset) = doc.object_move_offset(page, [f64::from(delta.x), f64::from(delta.y)]) else { return };
    if objects.is_some() {
        view.pending_edit = Some(view.objects.move_by(page, offset));
    } else if let Some((page, index)) = image
        && let Some(r) = doc.page_images(page).get(index).map(|im| im.rect)
    {
        let rect = [r[0] + offset[0], r[1] + offset[1], r[2] + offset[0], r[3] + offset[1]];
        view.pending_edit = Some(Edit::EditPageImage { page, index, change: documental_engine::ImageEdit::Move(rect) });
    }
}

/// Delete (or Backspace) removes the selected objects, as in Acrobat: a paragraph selected by its
/// frame, or everything an area selection took, goes at once instead of one typed character at a
/// time.
pub(crate) fn delete_keys(ctx: &egui::Context, view: &mut DocView) {
    if ctx.egui_wants_keyboard_input() || view.pending_edit.is_some() || view.objects.gesture.is_some() {
        return;
    }
    let Some(page) = view.objects.page.filter(|_| !view.objects.selected.is_empty()) else { return };
    use egui::{Key, Modifiers};
    if !ctx.input_mut(|i| i.consume_key(Modifiers::NONE, Key::Delete) || i.consume_key(Modifiers::NONE, Key::Backspace)) {
        return;
    }
    // The selection stays until the edit applies: `prepare` clears it when the document changes,
    // and a refused delete (text used as a clipping path) leaves it selected.
    view.pending_edit = delete_edit(page, view.objects.selected.iter().map(|o| o.target).collect());
}

/// The edit that deletes `targets` (indexes into one inventory of `page`) as one undo step.
/// Each deletion renumbers only what follows it in its own inventory, so paragraphs and images
/// go from the last to the first, and added content, which the source inventories leave out,
/// after them.
fn delete_edit(page: usize, mut targets: Vec<ObjectTarget>) -> Option<Edit> {
    targets.sort_by_key(|t| (t.kind == ObjectKind::Added, std::cmp::Reverse(t.index)));
    targets.dedup();
    // Paths first, together in one edit (it resolves them all before removing any); removing
    // them leaves the text and image inventories as they are.
    let paths: Vec<usize> = targets.iter().filter(|t| t.kind == ObjectKind::Path).map(|t| t.index).collect();
    let mut edits: Vec<Edit> = Vec::new();
    if !paths.is_empty() {
        edits.push(Edit::EditPaths { page, paths, change: documental_engine::PathChange::Delete });
    }
    edits.extend(targets.into_iter().filter_map(|t| match t.kind {
        ObjectKind::Text => Some(Edit::EditTextBlock { page, block: t.index, text: String::new(), style: documental_engine::BlockStyle::default() }),
        ObjectKind::Image => Some(Edit::EditPageImage { page, index: t.index, change: documental_engine::ImageEdit::Delete }),
        ObjectKind::Added => Some(Edit::DeleteContent { page, index: t.index }),
        ObjectKind::Path => None,
    }));
    if edits.len() > 1 {
        // "Delete content" is an edit label already, so the history reads the same in every language.
        Some(Edit::Batch { label: "Delete content".into(), edits })
    } else {
        edits.pop()
    }
}

pub(crate) fn paint(painter: &egui::Painter, xf: &PageXform, page: usize, info: &DocInfo, selection: &ObjectSelection) {
    if selection.page != Some(page) {
        return;
    }
    let delta = selection.gesture.filter(|g| !g.marquee && g.handle.is_none()).map_or(egui::Vec2::ZERO, |g| g.now - g.start);
    let mut union = Rect::NOTHING;
    for object in &selection.selected {
        let rect = screen(xf, info, page, object).translate(delta);
        painter.rect_filled(rect, 0.0, BLUE.gamma_multiply(0.05));
        painter.rect_stroke(rect, 0.0, Stroke::new(1.5, BLUE), egui::StrokeKind::Outside);
        union = union.union(rect);
    }
    if selection.selected.len() > 1 {
        painter.rect_stroke(union.expand(4.0), 0.0, Stroke::new(1.0, BLUE.gamma_multiply(0.7)), egui::StrokeKind::Outside);
    }
    if paths_only(selection) {
        let preview = selection.gesture.and_then(|g| g.preview.filter(|_| g.handle.is_some()));
        let r = preview.unwrap_or_else(|| user_union(selection));
        if preview.is_some() {
            painter.rect_stroke(xf.user_rect(info, page, r.map(|v| v as f32)), 0.0, Stroke::new(1.5, BLUE), egui::StrokeKind::Middle);
        }
        for (h, _) in handles(xf, info, page, r) {
            painter.rect(Rect::from_center_size(h, egui::vec2(8.0, 8.0)), 0.0, Color32::WHITE, Stroke::new(1.0, BLUE), egui::StrokeKind::Middle);
        }
    }
    if let Some((g, kind)) = selection.gesture.and_then(|g| Some((g, g.draw?))) {
        let stroke = Stroke::new(1.5, BLUE);
        let r = Rect::from_two_pos(g.start, g.now);
        match kind {
            documental_engine::ShapeKind::Rectangle => {
                painter.rect_stroke(r, 0.0, stroke, egui::StrokeKind::Middle);
            }
            documental_engine::ShapeKind::Ellipse => {
                let points: Vec<Pos2> = (0..64)
                    .map(|i| {
                        let t = i as f32 / 64.0 * std::f32::consts::TAU;
                        r.center() + egui::vec2(t.cos() * r.width() / 2.0, t.sin() * r.height() / 2.0)
                    })
                    .collect();
                painter.add(egui::Shape::closed_line(points, stroke));
            }
            documental_engine::ShapeKind::Line | documental_engine::ShapeKind::Arrow | documental_engine::ShapeKind::Connector => {
                painter.line_segment([g.start, g.now], stroke);
                if kind != documental_engine::ShapeKind::Line {
                    painter.circle_filled(g.now, 3.5, BLUE);
                }
            }
        }
    }
    if let Some(g) = selection.gesture.filter(|g| g.marquee) {
        let area = Rect::from_two_pos(g.start, g.now).intersect(xf.rect);
        painter.rect_filled(area, 0.0, BLUE.gamma_multiply(0.08));
        painter.rect_stroke(area, 0.0, Stroke::new(1.0, BLUE), egui::StrokeKind::Outside);
    }
}

/// Colours offered for lines and fills: black, grey, white, red, orange, green, blue.
const SWATCHES: [[u8; 3]; 7] =
    [[0, 0, 0], [128, 128, 128], [255, 255, 255], [0xE5, 0x48, 0x3F], [0xFF, 0x8D, 0x28], [0x2E, 0x9E, 0x44], [0x14, 0x73, 0xE6]];
/// Line widths offered, in points.
const WIDTHS: [f64; 5] = [0.5, 1.0, 2.0, 3.0, 5.0];

/// The bar under the selection, as LibreOffice Draw's toolbars: with two objects or more, align
/// them (left, centre, right, top, middle, bottom) and, with three or more, distribute them; with
/// lines or shapes in it, their line colour, fill colour and line width, bring to front, send to
/// back; and delete. Styles apply to the paths in the selection; front and back to every
/// object in it but added notes, which are always drawn over the page.
pub(crate) fn shape_bar(ui: &egui::Ui, xf: &PageXform, page: usize, info: &DocInfo, doc: &Document, view: &mut DocView) {
    let s = &view.objects;
    let paths = !path_indexes(s).is_empty();
    if s.page != Some(page) || s.gesture.is_some() || view.pending_edit.is_some() || s.selected.is_empty() {
        return;
    }
    let union = s.selected.iter().fold(Rect::NOTHING, |r, o| r.union(screen(xf, info, page, o)));
    let viewport = ui.clip_rect();
    if !viewport.intersects(union) {
        return;
    }
    let rows = if s.selected.len() >= 2 { 2.0 } else { 1.0 };
    let x = union.left().clamp(viewport.left() + 8.0, (viewport.right() - 640.0).max(viewport.left() + 8.0));
    let height = 40.0 * rows + 12.0;
    let y = if union.bottom() + height < viewport.bottom() { union.bottom() + 10.0 } else { (union.top() - height).max(viewport.top() + 6.0) };
    let count = s.selected.len();
    let mut style: Option<documental_engine::PathStyle> = None;
    let mut order: Option<bool> = None;
    let mut align: Option<&'static str> = None;
    let mut delete = false;
    let mut to_layer: Option<(u32, u16)> = None;
    egui::Area::new(egui::Id::unique(("shape-bar", view.id.0))).order(egui::Order::Foreground).fixed_pos(egui::pos2(x, y)).show(ui.ctx(), |ui| {
        egui::Frame::popup(ui.style()).show(ui, |ui| {
            ui.spacing_mut().item_spacing.x = 3.0;
            if count >= 2 {
                ui.horizontal(|ui| {
                    for (how, icon, tip) in [
                        ("left", "pf-align-left", tl!("Align left")),
                        ("center", "pf-align-center", tl!("Align centre")),
                        ("right", "pf-align-right", tl!("Align right")),
                        ("top", "pf-align-top", tl!("Align top")),
                        ("middle", "pf-align-middle", tl!("Align middle")),
                        ("bottom", "pf-align-bottom", tl!("Align bottom")),
                    ] {
                        if crate::icons::button(ui, icon, 28.0, false, tip).clicked() {
                            align = Some(how);
                        }
                    }
                    if count >= 3 {
                        ui.separator();
                        for (how, icon, tip) in [
                            ("distribute_horizontally", "pf-distribute-horizontal", tl!("Distribute horizontally")),
                            ("distribute_vertically", "pf-distribute-vertical", tl!("Distribute vertically")),
                        ] {
                            if crate::icons::button(ui, icon, 28.0, false, tip).clicked() {
                                align = Some(how);
                            }
                        }
                    }
                });
            }
            if !paths {
                ui.horizontal(|ui| {
                    if crate::icons::button(ui, "pf-bring-to-front", 28.0, false, tl!("Bring to front")).clicked() {
                        order = Some(true);
                    }
                    if crate::icons::button(ui, "pf-send-to-back", 28.0, false, tl!("Send to back")).clicked() {
                        order = Some(false);
                    }
                    layer_menu(ui, info, &mut to_layer);
                    ui.separator();
                    if ui.button(tl!("Delete")).clicked() {
                        delete = true;
                    }
                });
            }
            if paths {
                ui.horizontal(|ui| {
                    for (label, stroke) in [(tl!("Line"), true), (tl!("Fill"), false)] {
                        ui.label(label);
                        for c in SWATCHES {
                            // A thin frame, so white shows on a light bar and black on a dark one.
                            let button = egui::Button::new("")
                                .fill(Color32::from_rgb(c[0], c[1], c[2]))
                                .stroke(Stroke::new(1.0, ui.visuals().widgets.noninteractive.bg_stroke.color))
                                .min_size(egui::vec2(14.0, 14.0));
                            if ui.add(button).clicked() {
                                let rgb = Some(c.map(|v| f64::from(v) / 255.0));
                                style = Some(if stroke {
                                    documental_engine::PathStyle { stroke: rgb, ..Default::default() }
                                } else {
                                    documental_engine::PathStyle { fill: rgb, ..Default::default() }
                                });
                            }
                        }
                        ui.separator();
                    }
                    ui.label(tl!("Line width"));
                    for w in WIDTHS {
                        if ui.button(format!("{w}")).clicked() {
                            style = Some(documental_engine::PathStyle { width: Some(w), ..Default::default() });
                        }
                    }
                    ui.separator();
                    if crate::icons::button(ui, "pf-bring-to-front", 28.0, false, tl!("Bring to front")).clicked() {
                        order = Some(true);
                    }
                    if crate::icons::button(ui, "pf-send-to-back", 28.0, false, tl!("Send to back")).clicked() {
                        order = Some(false);
                    }
                    layer_menu(ui, info, &mut to_layer);
                    ui.separator();
                    if ui.button(tl!("Delete")).clicked() {
                        delete = true;
                    }
                });
            }
        });
    });
    if let Some(layer) = to_layer {
        let objects: Vec<ObjectTarget> = view.objects.selected.iter().map(|o| o.target).filter(|t| t.kind != ObjectKind::Added).collect();
        if !objects.is_empty() {
            view.pending_edit = Some(Edit::PutOnLayer { page, objects, layer });
        }
    } else if delete {
        view.pending_edit = delete_edit(page, view.objects.selected.iter().map(|o| o.target).collect());
    } else if let Some(style) = style {
        view.pending_edit = Some(view.objects.restyle_paths(page, style));
    } else if let Some(front) = order {
        // The objects take other places in the drawing order: the selection is chosen again.
        let objects: Vec<ObjectTarget> = view.objects.selected.iter().map(|o| o.target).filter(|t| t.kind != ObjectKind::Added).collect();
        if objects.is_empty() {
            view.objects.notice = Some(tl!("Added notes are always drawn over the page.").into());
        } else {
            view.pending_edit = Some(Edit::ArrangeObjects { page, objects, front });
            view.objects.clear();
        }
    } else if let Some(how) = align {
        view.pending_edit = view.objects.align(page, how, xf, info, doc);
        if view.pending_edit.is_none() {
            view.objects.notice = Some(tl!("These objects could not be aligned.").into());
        }
    }
}

/// Layer ▸ the document's layers, to put the selection on one. Shown
/// when the document has layers; Layers ▸ New layer makes one.
fn layer_menu(ui: &mut egui::Ui, info: &DocInfo, chosen: &mut Option<(u32, u16)>) {
    if info.layers.is_empty() {
        return;
    }
    let button = crate::icons::button(ui, "layers", 28.0, false, tl!("Move to layer"));
    egui::Popup::menu(&button).show(|ui| {
        ui.set_min_width(180.0);
        for l in &info.layers {
            if ui.button(&l.name).clicked() {
                *chosen = Some(l.id);
                ui.close();
            }
        }
    });
}

/// Keep the UI refusal actionable and translated; headless callers retain the detailed error.
pub(crate) fn move_error(error: &documental_engine::EditError) -> String {
    let detail = error.to_string();
    match detail.as_str() {
        "vertical text cannot be moved in a group" => tl!("Vertical text cannot be moved with this selection.").into(),
        "text used as a clipping path cannot be moved in a group" => tl!("Text used as a clipping path cannot be moved with this selection.").into(),
        _ => tl!("These objects could not be moved. Select them again and try a smaller move.").into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(kind: ObjectKind, index: usize) -> ObjectTarget {
        ObjectTarget { kind, index }
    }

    /// Deleting renumbers what follows in the same inventory, so the batch takes each inventory
    /// from its last item to its first, and added content (outside the source inventories) last.
    #[test]
    fn several_objects_delete_last_first_in_one_step() {
        let targets = vec![t(ObjectKind::Added, 0), t(ObjectKind::Text, 1), t(ObjectKind::Image, 0), t(ObjectKind::Text, 3), t(ObjectKind::Added, 2)];
        let Some(Edit::Batch { label, edits }) = delete_edit(0, targets) else { panic!("several objects make one batch") };
        assert_eq!(label, "Delete content");
        let order: Vec<(char, usize)> = edits
            .iter()
            .map(|e| match e {
                Edit::EditTextBlock { block, text, .. } => {
                    assert!(text.is_empty());
                    ('t', *block)
                }
                Edit::EditPageImage { index, change: documental_engine::ImageEdit::Delete, .. } => ('i', *index),
                Edit::DeleteContent { index, .. } => ('a', *index),
                other => panic!("unexpected {}", other.label().wording),
            })
            .collect();
        assert_eq!(order, [('t', 3), ('t', 1), ('i', 0), ('a', 2), ('a', 0)]);
    }

    #[test]
    fn one_object_deletes_with_its_own_edit_and_none_with_nothing() {
        assert!(matches!(delete_edit(2, vec![t(ObjectKind::Image, 4)]), Some(Edit::EditPageImage { page: 2, index: 4, .. })));
        assert!(delete_edit(0, Vec::new()).is_none());
    }
}
