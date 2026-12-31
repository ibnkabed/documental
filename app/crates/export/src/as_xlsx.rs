//! Excel workbook (.xlsx, Office Open XML SpreadsheetML), one sheet
//! per page. A detected table becomes cells (a cell spanning grid columns is merged), and every
//! other paragraph a row of its own in column A, in reading order from the top of the page, with
//! an empty row between items. A number stays a number. A page whose text is mostly Arabic or
//! Hebrew gets a right-to-left sheet, as Excel shows Arabic sheets.

use crate::{Page, Table, Zip, esc};

/// Excel's own limits: rows, columns and characters in a cell.
const MAX_ROWS: usize = 1_048_576;
const MAX_COLS: usize = 16_384;
const MAX_CELL_CHARS: usize = 32_767;

/// A row of the sheet: cells (text, bold, columns spanned) from column A.
struct Row {
    cells: Vec<(String, bool, usize)>,
}

/// Column letters: 0 → A, 25 → Z, 26 → AA.
fn column(mut i: usize) -> String {
    let mut out = Vec::new();
    loop {
        out.push(b'A' + (i % 26) as u8);
        if i < 26 {
            break;
        }
        i = i / 26 - 1;
    }
    out.reverse();
    String::from_utf8(out).unwrap_or_default()
}

/// Whether `s` is a plain number Excel would read as one (no leading zeros, which are codes).
fn number(s: &str) -> Option<f64> {
    let t = s.trim();
    let digits = t.trim_start_matches('-');
    if t.is_empty() || t.len() > 15 || (digits.len() > 1 && digits.starts_with('0') && !digits.starts_with("0.")) {
        return None;
    }
    if !t.chars().all(|c| c.is_ascii_digit() || c == '.' || c == '-') || t.matches('.').count() > 1 || t.rfind('-').is_some_and(|i| i > 0) {
        return None;
    }
    t.parse::<f64>().ok().filter(|v| v.is_finite())
}

/// Whether a page's letters are mostly right-to-left (Arabic, Hebrew).
fn right_to_left(page: &Page) -> bool {
    let (mut rtl, mut ltr) = (0usize, 0usize);
    for c in page.blocks.iter().flat_map(|b| b.text.chars()) {
        if matches!(c as u32, 0x0590..=0x08FF | 0xFB1D..=0xFDFF | 0xFE70..=0xFEFF) {
            rtl += 1;
        } else if c.is_alphabetic() {
            ltr += 1;
        }
    }
    rtl > ltr
}

fn table_rows(t: &Table) -> Vec<Row> {
    t.rows.iter().map(|cells| Row { cells: cells.iter().map(|c| (c.text.clone(), c.bold, c.span.max(1))).collect() }).collect()
}

/// The rows of one page, top to bottom: tables and paragraphs by the top of their box.
fn page_rows(page: &Page) -> Vec<Row> {
    let (tables, consumed) = crate::tables(&page.blocks);
    let mut items: Vec<(f64, Vec<Row>)> = Vec::new();
    for t in &tables {
        items.push((t.rect[3], table_rows(t)));
    }
    for runs in crate::paragraphs(&page.blocks, &consumed) {
        let top = runs.iter().map(|r| r.block.rect[3]).fold(f64::MIN, f64::max);
        let text: String = runs.iter().map(|r| r.text.as_str()).collect::<Vec<_>>().join(" ");
        let bold = runs.iter().all(|r| r.block.bold);
        if !text.trim().is_empty() {
            items.push((top, vec![Row { cells: vec![(text, bold, 1)] }]));
        }
    }
    // Top first (y up); a table after a paragraph at the same height.
    items.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut rows = Vec::new();
    let mut last_table = false;
    for (_, item) in items {
        let table = item.len() > 1 || item.first().is_some_and(|r| r.cells.len() > 1);
        if !rows.is_empty() && (table || last_table) {
            rows.push(Row { cells: Vec::new() });
        }
        last_table = table;
        rows.extend(item);
    }
    rows.truncate(MAX_ROWS);
    rows
}

fn sheet_xml(page: &Page) -> String {
    let rows = page_rows(page);
    let mut widths: Vec<usize> = Vec::new();
    let mut merges = Vec::new();
    let mut data = String::new();
    for (r, row) in rows.iter().enumerate() {
        let n = r + 1;
        if row.cells.is_empty() {
            continue;
        }
        data.push_str(&format!("<row r=\"{n}\">"));
        let mut col = 0usize;
        for (text, bold, span) in &row.cells {
            if col >= MAX_COLS {
                break;
            }
            let at = format!("{}{n}", column(col));
            let style = if *bold { " s=\"1\"" } else { "" };
            let text: String = text.chars().take(MAX_CELL_CHARS).collect();
            if let Some(v) = number(&text) {
                data.push_str(&format!("<c r=\"{at}\"{style}><v>{v}</v></c>"));
            } else if !text.is_empty() {
                data.push_str(&format!("<c r=\"{at}\"{style} t=\"inlineStr\"><is><t xml:space=\"preserve\">{}</t></is></c>", esc(&text)));
            }
            if *span > 1 {
                let end = (col + span - 1).min(MAX_COLS - 1);
                merges.push(format!("{at}:{}{n}", column(end)));
            }
            // A long paragraph alone in its row does not widen column A for the tables.
            if row.cells.len() > 1 || text.chars().count() <= 40 {
                if widths.len() <= col {
                    widths.resize(col + 1, 0);
                }
                widths[col] = widths[col].max(text.chars().count());
            }
            col += span;
        }
        data.push_str("</row>");
    }
    let mut x = String::from("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n");
    x.push_str("<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">");
    x.push_str(&format!("<sheetViews><sheetView workbookViewId=\"0\"{}/></sheetViews>", if right_to_left(page) { " rightToLeft=\"1\"" } else { "" }));
    if !widths.is_empty() {
        x.push_str("<cols>");
        for (i, w) in widths.iter().enumerate() {
            let w = (*w as f64 * 1.1 + 2.0).clamp(8.0, 60.0);
            x.push_str(&format!("<col min=\"{0}\" max=\"{0}\" width=\"{w:.1}\" customWidth=\"1\"/>", i + 1));
        }
        x.push_str("</cols>");
    }
    x.push_str("<sheetData>");
    x.push_str(&data);
    x.push_str("</sheetData>");
    if !merges.is_empty() {
        x.push_str(&format!("<mergeCells count=\"{}\">", merges.len()));
        for m in merges {
            x.push_str(&format!("<mergeCell ref=\"{m}\"/>"));
        }
        x.push_str("</mergeCells>");
    }
    x.push_str("</worksheet>");
    x
}

/// The workbook: a sheet per page ("Page 1", "Page 2"…), `title` in its properties.
pub fn xlsx(pages: &[Page], title: &str) -> Vec<u8> {
    let count = pages.len().max(1);
    let mut z = Zip::default();
    let mut types = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">\
         <Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>\
         <Default Extension=\"xml\" ContentType=\"application/xml\"/>\
         <Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>\
         <Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>\
         <Override PartName=\"/docProps/core.xml\" ContentType=\"application/vnd.openxmlformats-package.core-properties+xml\"/>",
    );
    for i in 1..=count {
        types.push_str(&format!(
            "<Override PartName=\"/xl/worksheets/sheet{i}.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
        ));
    }
    types.push_str("</Types>");
    z.add("[Content_Types].xml", types.as_bytes(), true);
    z.add(
        "_rels/.rels",
        b"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">\
          <Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>\
          <Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/>\
          </Relationships>",
        true,
    );
    z.add(
        "docProps/core.xml",
        format!(
            "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\"><dc:title>{}</dc:title></cp:coreProperties>",
            esc(title)
        )
        .as_bytes(),
        true,
    );
    let mut sheets = String::new();
    let mut rels = String::new();
    for i in 1..=count {
        sheets.push_str(&format!("<sheet name=\"Page {i}\" sheetId=\"{i}\" r:id=\"rId{i}\"/>"));
        rels.push_str(&format!(
            "<Relationship Id=\"rId{i}\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet{i}.xml\"/>"
        ));
    }
    rels.push_str(&format!(
        "<Relationship Id=\"rId{}\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>",
        count + 1
    ));
    z.add(
        "xl/workbook.xml",
        format!(
            "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"><sheets>{sheets}</sheets></workbook>"
        )
        .as_bytes(),
        true,
    );
    z.add(
        "xl/_rels/workbook.xml.rels",
        format!("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">{rels}</Relationships>").as_bytes(),
        true,
    );
    z.add(
        "xl/styles.xml",
        b"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<styleSheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">\
          <fonts count=\"2\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font><font><b/><sz val=\"11\"/><name val=\"Calibri\"/></font></fonts>\
          <fills count=\"2\"><fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill></fills>\
          <borders count=\"1\"><border><left/><right/><top/><bottom/><diagonal/></border></borders>\
          <cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs>\
          <cellXfs count=\"2\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\"/><xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyFont=\"1\"/></cellXfs>\
          <cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles>\
          </styleSheet>",
        true,
    );
    for i in 0..count {
        let xml = pages
            .get(i)
            .map(sheet_xml)
            .unwrap_or_else(|| sheet_xml(&Page { width: 612.0, height: 792.0, blocks: Vec::new(), images: Vec::new(), background: None }));
        z.add(&format!("xl/worksheets/sheet{}.xml", i + 1), xml.as_bytes(), true);
    }
    z.finish()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Block;

    fn block(text: &str, rect: [f64; 4], bold: bool) -> Block {
        Block { text: text.into(), rect, size: 11.0, bold, italic: false, color: [0.0; 3], rotation: 0.0, space_around: [false; 2] }
    }

    fn unzip(bytes: &[u8], name: &str) -> String {
        // The parts are deflated: find the local header and inflate its data.
        let pos = bytes.windows(name.len()).position(|w| w == name.as_bytes()).expect("part present");
        let header = pos - 30;
        let size = u32::from_le_bytes(bytes[header + 18..header + 22].try_into().unwrap()) as usize;
        let extra = u16::from_le_bytes(bytes[header + 28..header + 30].try_into().unwrap()) as usize;
        let start = pos + name.len() + extra;
        let mut out = String::new();
        use std::io::Read;
        flate2::read::DeflateDecoder::new(&bytes[start..start + size]).read_to_string(&mut out).unwrap();
        out
    }

    #[test]
    fn columns_are_lettered_like_excel() {
        assert_eq!(column(0), "A");
        assert_eq!(column(25), "Z");
        assert_eq!(column(26), "AA");
        assert_eq!(column(701), "ZZ");
        assert_eq!(column(702), "AAA");
    }

    #[test]
    fn numbers_stay_numbers_and_codes_stay_text() {
        assert_eq!(number("42"), Some(42.0));
        assert_eq!(number("-3.5"), Some(-3.5));
        assert_eq!(number("0.25"), Some(0.25));
        assert_eq!(number("007"), None);
        assert_eq!(number("12-3"), None);
        assert_eq!(number("١٢"), None);
        assert_eq!(number("1234567890123456"), None);
    }

    #[test]
    fn a_page_becomes_a_sheet_with_its_paragraphs_and_an_arabic_sheet_reads_right_to_left() {
        let page = Page {
            width: 600.0,
            height: 800.0,
            blocks: vec![block("تقرير المختبر", [100.0, 750.0, 300.0, 765.0], true), block("Total & sum: 42", [100.0, 700.0, 300.0, 712.0], false)],
            images: Vec::new(),
            background: None,
        };
        let bytes = xlsx(&[page], "Report <1>");
        assert_eq!(&bytes[..2], b"PK");
        let sheet = unzip(&bytes, "xl/worksheets/sheet1.xml");
        assert!(sheet.contains("rightToLeft=\"1\""), "{sheet}");
        let first = sheet.find("تقرير المختبر").unwrap();
        let second = sheet.find("Total &amp; sum: 42").unwrap();
        assert!(first < second, "top of the page first");
        assert!(sheet.contains("s=\"1\" t=\"inlineStr\""), "the bold title keeps bold");
        let workbook = unzip(&bytes, "xl/workbook.xml");
        assert!(workbook.contains("name=\"Page 1\""));
        assert!(unzip(&bytes, "docProps/core.xml").contains("Report &lt;1&gt;"));
    }
}
