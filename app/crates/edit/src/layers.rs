//! Making layers and putting objects on them, as LibreOffice Draw's
//! layers. A layer is a PDF optional content group (`/OCG`) listed in the catalog's
//! `/OCProperties`, so every reader can show or hide it (Documental's Layers panel among them). An
//! object goes on a layer by being drawn inside marked content `/OC /name BDC … EMC`, with `/name`
//! the page's `/Properties` entry for the group: a line or shape whole, a picture's `Do`, each
//! show operator of a paragraph (a hidden one still advances the text after it, ISO 32000-2
//! §8.11.3.3).

use documental_content::{Op, Pieces};
use documental_cos::{Dict, Document, ObjRef, Object, PdfString};

use crate::{EditError, ObjectKind, ObjectTarget};

fn root(doc: &Document) -> Result<(ObjRef, Dict), EditError> {
    let r = doc.trailer().get(b"Root").and_then(Object::as_ref).ok_or_else(|| EditError::Invalid("the document has no catalog".into()))?;
    let d = doc.get(r).as_dict().cloned().ok_or_else(|| EditError::Invalid("the document's catalog is not a dictionary".into()))?;
    Ok((r, d))
}

fn layer_name(name: &str) -> Result<String, EditError> {
    let name = name.trim();
    if name.is_empty() || name.chars().count() > 200 {
        return Err(EditError::Invalid("a layer needs a name of 1 to 200 characters".into()));
    }
    Ok(name.to_string())
}

/// Add a layer named `name`, shown, at the end of the layer list; returns its group.
pub fn add_layer(doc: &mut Document, name: &str) -> Result<ObjRef, EditError> {
    let name = layer_name(name)?;
    let (root_ref, mut root) = root(doc)?;
    let (props_ref, mut props) = match root.get(b"OCProperties") {
        Some(Object::Ref(r)) => (Some(*r), doc.get(*r).as_dict().cloned().unwrap_or_default()),
        Some(o) => (None, doc.resolve(o).as_dict().cloned().unwrap_or_default()),
        None => (None, Dict::new()),
    };
    let mut group = Dict::new();
    group.set(b"Type".to_vec(), Object::name("OCG"));
    group.set(b"Name".to_vec(), Object::String(PdfString::text(&name)));
    let layer = doc.add(Object::Dict(group));
    let array = |props: &Dict, key: &[u8], doc: &Document| -> Vec<Object> {
        props.get(key).map(|o| doc.resolve(o)).and_then(|o| o.as_array().cloned()).unwrap_or_default()
    };
    let mut groups = array(&props, b"OCGs", doc);
    groups.push(Object::Ref(layer));
    props.set(b"OCGs".to_vec(), Object::Array(groups));
    let mut config = props.get(b"D").map(|d| doc.resolve(d)).and_then(|d| d.as_dict().cloned()).unwrap_or_default();
    let mut order = array(&config, b"Order", doc);
    order.push(Object::Ref(layer));
    config.set(b"Order".to_vec(), Object::Array(order));
    if config.name(b"BaseState") == Some(b"OFF") {
        let mut on = array(&config, b"ON", doc);
        on.push(Object::Ref(layer));
        config.set(b"ON".to_vec(), Object::Array(on));
    }
    props.set(b"D".to_vec(), Object::Dict(config));
    match props_ref {
        Some(r) => doc.set(r, Object::Dict(props)),
        None => root.set(b"OCProperties".to_vec(), Object::Dict(props)),
    }
    doc.set(root_ref, Object::Dict(root));
    Ok(layer)
}

/// Give layer `layer` the name `name`.
pub fn rename_layer(doc: &mut Document, layer: ObjRef, name: &str) -> Result<(), EditError> {
    let name = layer_name(name)?;
    let mut group = doc
        .get(layer)
        .as_dict()
        .cloned()
        .filter(|d| d.name(b"Type") == Some(b"OCG"))
        .ok_or_else(|| EditError::Invalid("that layer no longer exists".into()))?;
    group.set(b"Name".to_vec(), Object::String(PdfString::text(&name)));
    doc.set(layer, Object::Dict(group));
    Ok(())
}

/// Put `targets` (from `editable_objects(doc, page)`) on layer `layer`, as one operation.
pub fn put_on_layer(doc: &mut Document, page: usize, targets: &[ObjectTarget], layer: ObjRef) -> Result<(), EditError> {
    if targets.is_empty() || targets.len() > crate::objects::MAX_MOVE_OBJECTS {
        return Err(EditError::Invalid("select between 1 and 1000 objects to put on a layer".into()));
    }
    if doc.get(layer).as_dict().is_none_or(|d| d.name(b"Type") != Some(b"OCG")) {
        return Err(EditError::Invalid("that layer no longer exists".into()));
    }
    let indexes = |kind| targets.iter().filter(|t| t.kind == kind).map(|t| t.index).collect::<Vec<_>>();
    if !indexes(ObjectKind::Added).is_empty() {
        return Err(EditError::Invalid("added notes have their own layer above the page".into()));
    }
    // The operator ranges to wrap: whole lines and shapes, pictures' Do, paragraphs' shows.
    let mut ranges = crate::paths::path_op_ranges(doc, page, &indexes(ObjectKind::Path))?;
    let images = crate::page_images(doc, page)?;
    let starts = crate::images::image_starts(doc, page)?;
    for i in indexes(ObjectKind::Image) {
        let op = starts
            .get(i)
            .copied()
            .filter(|_| images.get(i).is_some())
            .ok_or_else(|| EditError::Invalid("a selected picture no longer exists".into()))?;
        ranges.push((op, op));
    }
    ranges.extend(crate::text::block_show_ops(doc, page, &indexes(ObjectKind::Text))?.into_iter().map(|op| (op, op)));
    ranges.sort_unstable();
    ranges.dedup();

    let p = documental_model::pages(doc).into_iter().nth(page).ok_or(EditError::NoSuchPage(page))?;
    let mut work = doc.clone();
    // The group under a /Properties name of the page: the one it has, or a new PCLayerN.
    let mut resources = p.dict.get(b"Resources").map(|r| work.resolve(r)).and_then(|r| r.as_dict().cloned()).unwrap_or_default();
    let mut properties = resources.get(b"Properties").map(|r| work.resolve(r)).and_then(|r| r.as_dict().cloned()).unwrap_or_default();
    let existing = properties.iter().find(|(_, v)| v.as_ref() == Some(layer)).map(|(k, _)| k.to_vec());
    let name = match existing {
        Some(n) => n,
        None => {
            let n = (1..10_000)
                .map(|i| format!("PCLayer{i}").into_bytes())
                .find(|n| properties.get(n).is_none())
                .ok_or_else(|| EditError::Invalid("no free resource name".into()))?;
            properties.set(n.clone(), Object::Ref(layer));
            n
        }
    };
    resources.set(b"Properties".to_vec(), Object::Dict(properties));

    let streams = crate::objects::checked_streams(&work, page)?;
    let pieces = Pieces::join(&streams.iter().map(|(_, b)| b.as_slice()).collect::<Vec<_>>());
    let ops = pieces.parse().ops;
    let open = {
        let mut b = b"\n".to_vec();
        b.extend(documental_content::serialize_ops(&[Op::new("BDC", vec![Object::name("OC"), Object::Name(name)])]));
        b.push(b'\n');
        b
    };
    let mut edits = Vec::new();
    for (first, last) in ranges {
        let (Some(a), Some(b)) = (ops.get(first), ops.get(last)) else {
            return Err(EditError::Invalid("a selected object no longer exists".into()));
        };
        edits.push((a.span.start..a.span.start, open.clone()));
        edits.push((b.span.end..b.span.end, b"\nEMC\n".to_vec()));
    }
    edits.sort_by_key(|(r, _)| r.start);
    let new = pieces.splice(edits);
    let contents = crate::text::rewritten_contents(&mut work, &streams, new);
    work.update_dict(p.obj, |d| {
        d.set(b"Contents".to_vec(), contents);
        d.set(b"Resources".to_vec(), Object::Dict(resources));
    })?;
    crate::editable_objects(&work, page)?;
    *doc = work;
    Ok(())
}
