//! Charts whose points stand on two value axes (scatter, bubble), stock
//! charts, and the pie that opens a slice into a second plot.
//!
//! These families had no plot and were printed as tables of their values.

use super::*;
use crate::ir::ChartSeries;

/// Points per unit of bubble: the largest is a quarter of the plot's smaller
/// side across, as `<c:bubbleScale val="100"/>` draws it.
const LARGEST_BUBBLE_SHARE: f64 = 0.25;
const LEGEND_ROW_PT: f64 = 16.0;
const DEFAULT_FRAME: (f64, f64) = (360.0, 216.0);

pub(super) fn is_pie_of_pie(chart: &Chart) -> bool {
    matches!(&chart.chart_type, ChartType::Other(kind)
        if kind == "Pie of Pie Chart" || kind == "Bar of Pie Chart")
        && chart
            .series
            .first()
            .is_some_and(|series| series.present_values().any(|value| value > 0.0))
}

fn is_stock(chart: &Chart) -> bool {
    matches!(&chart.chart_type, ChartType::Other(kind) if kind == "Stock Chart")
        && chart.series.len() >= 3
        && !chart.categories.is_empty()
}

fn is_bubble(chart: &Chart) -> bool {
    matches!(&chart.chart_type, ChartType::Other(kind) if kind == "Bubble Chart")
}

pub(super) fn is_point_plot(chart: &Chart) -> bool {
    is_stock(chart)
        || (matches!(chart.chart_type, ChartType::Scatter) || is_bubble(chart))
            && chart.series.iter().any(|series| !points(series).is_empty())
}

/// A series' points. One that states no x counts its points from one, as
/// Office does.
fn points(series: &ChartSeries) -> Vec<(usize, f64, f64)> {
    (0..series.values.len())
        .filter_map(|index| {
            let x: f64 = if series.x_values.is_empty() {
                index as f64 + 1.0
            } else {
                *series.x_values.get(index)?
            };
            Some((index, x, series.value_at_point(index)?)).filter(|(_, x, _)| x.is_finite())
        })
        .collect()
}

/// The interval an automatic axis spans, and its step. It starts at zero
/// unless the values all lie in the top sixth of their range.
fn axis(low: f64, high: f64, stated: (Option<f64>, Option<f64>, Option<f64>)) -> (f64, f64, f64) {
    let high: f64 = if high > low { high } else { low + 1.0 };
    let floor: f64 = if low >= 0.0 && high - low > high / 6.0 {
        0.0
    } else {
        low
    };
    let raw: f64 = (high - floor) / 6.0;
    let magnitude: f64 = 10f64.powf(raw.log10().floor());
    let step: f64 = stated.2.filter(|step| *step > 0.0).unwrap_or_else(|| {
        [1.0, 2.0, 5.0, 10.0]
            .into_iter()
            .map(|unit| unit * magnitude)
            .find(|step| *step >= raw)
            .unwrap_or(10.0 * magnitude)
    });
    let least: f64 = stated.0.unwrap_or((floor / step).floor() * step);
    let most: f64 = stated.1.unwrap_or_else(|| {
        let most: f64 = (high / step).ceil() * step;
        // A point on the top edge gets one more step above it.
        if most - high < step * 0.05 { most + step } else { most }
    });
    (least, if most > least { most } else { least + step }, step)
}

fn ticks((least, most, step): (f64, f64, f64)) -> Vec<f64> {
    let count: usize = (((most - least) / step + 1e-9).floor().max(0.0) as usize).min(100);
    (0..=count).map(|index| least + index as f64 * step).collect()
}

struct Opened {
    wraps_title: bool,
    title_h: f64,
    area: (f64, f64),
    /// The box left for the plot: x, y, width, height.
    plot: (f64, f64, f64, f64),
}

/// Open the chart area, write its legend and give what is left for the plot.
fn open(
    out: &mut String,
    chart: &Chart,
    frame: Option<(f64, f64)>,
    names: &[(String, String)],
) -> Opened {
    let area: (f64, f64) = frame.unwrap_or(DEFAULT_FRAME);
    let title_h: f64 = if chart.title.is_some() {
        chart_area_title_h(chart)
    } else {
        0.0
    };
    let (width, height): (f64, f64) = (area.0, (area.1 - title_h).max(MIN_PLOT_PT));
    let wraps_title: bool = write_chart_area_start(
        out,
        chart,
        chart.title.as_deref(),
        Some(area),
        (width, height),
        ChartTitleBand {
            height: title_h,
            fixed: false,
        },
    );
    let mut plot: (f64, f64, f64, f64) = (6.0, 6.0, width - 12.0, height - 12.0);
    if chart.has_legend && !names.is_empty() {
        let labels: Vec<String> = names.iter().map(|(name, _)| name.clone()).collect();
        let widths: Vec<f64> = legend_entry_widths(chart, 9.0, 4.0, &labels);
        let widest: f64 = widths.iter().copied().fold(0.0, f64::max).min(width / 3.0) + 4.0;
        let total: f64 = widths.iter().map(|entry| entry + 8.0).sum();
        let horizontal: bool = matches!(
            chart.legend_position,
            crate::ir::LegendPosition::Top | crate::ir::LegendPosition::Bottom
        );
        let (mut x, mut y): (f64, f64) = match chart.legend_position {
            crate::ir::LegendPosition::Top => {
                plot.1 += LEGEND_ROW_PT;
                ((width - total).max(0.0) / 2.0, 2.0)
            }
            crate::ir::LegendPosition::Bottom => (
                (width - total).max(0.0) / 2.0,
                height - LEGEND_ROW_PT - 2.0,
            ),
            position => {
                let rows: f64 = names.len() as f64 * LEGEND_ROW_PT;
                plot.2 -= widest;
                let y: f64 = if position == crate::ir::LegendPosition::TopRight {
                    4.0
                } else {
                    (height - rows).max(0.0) / 2.0
                };
                if position == crate::ir::LegendPosition::Left {
                    plot.0 += widest;
                    (4.0, y)
                } else {
                    (width - widest, y)
                }
            }
        };
        if horizontal {
            plot.3 -= LEGEND_ROW_PT;
        }
        for ((name, color), entry) in names.iter().zip(&widths) {
            let _ = writeln!(
                out,
                "#place(top + left, dx: {}pt, dy: {}pt, box[#box(width: 7pt, height: 7pt, fill: {color})#h(4pt)#text(size: {}pt{})[{}]])",
                format_f64(x),
                format_f64(y),
                format_f64(chart_legend_text_pt(chart)),
                chart_legend_text_attrs(chart),
                escape_typst(name)
            );
            if horizontal {
                x += entry + 8.0;
            } else {
                y += LEGEND_ROW_PT;
            }
        }
    }
    Opened {
        wraps_title,
        title_h,
        area,
        plot,
    }
}

fn close(out: &mut String, chart: &Chart, opened: &Opened) {
    write_chart_user_shapes(out, chart, opened.area, opened.title_h);
    write_chart_area_end(out, opened.wraps_title);
}

fn line(out: &mut String, from: (f64, f64), to: (f64, f64), stroke: &str) {
    let _ = writeln!(
        out,
        "#place(top + left, line(start: ({}pt, {}pt), end: ({}pt, {}pt), stroke: {stroke}))",
        format_f64(from.0),
        format_f64(from.1),
        format_f64(to.0),
        format_f64(to.1)
    );
}

/// A label `width` wide whose box is centred on `centre`.
fn label(
    out: &mut String,
    centre: (f64, f64),
    width: f64,
    align: &str,
    size: f64,
    attrs: &str,
    text: &str,
) {
    let height: f64 = chart_label_box_h(size);
    let _ = writeln!(
        out,
        "#place(top + left, dx: {}pt, dy: {}pt, box(width: {}pt, height: {}pt)[#align({align} + horizon)[#text(size: {}pt{attrs})[{}]]])",
        format_f64(centre.0 - width / 2.0),
        format_f64(centre.1 - height / 2.0),
        format_f64(width),
        format_f64(height),
        format_f64(size),
        escape_typst(text)
    );
}

fn legend_names(chart: &Chart) -> Vec<(String, String)> {
    chart
        .series
        .iter()
        .enumerate()
        .map(|(index, series)| {
            (
                series
                    .name
                    .clone()
                    .unwrap_or_else(|| format!("Series {}", index + 1)),
                series_color(series, index, 0, &chart.theme_accent_colors),
            )
        })
        .collect()
}

pub(super) fn generate_point_plot(out: &mut String, chart: &Chart, frame: Option<(f64, f64)>) {
    let stock: bool = is_stock(chart);
    let bubble: bool = is_bubble(chart);
    let opened: Opened = open(out, chart, frame, &legend_names(chart));
    let all: Vec<(f64, f64)> = chart
        .series
        .iter()
        .flat_map(|series| points(series).into_iter().map(|(_, x, y)| (x, y)))
        .collect();
    let span = |value: fn(&(f64, f64)) -> f64| -> (f64, f64) {
        let values = || all.iter().map(value);
        (
            values().fold(f64::INFINITY, f64::min),
            values().fold(f64::NEG_INFINITY, f64::max),
        )
    };
    let ((x_low, x_high), (y_low, y_high)) = (span(|point| point.0), span(|point| point.1));
    let y_axis = axis(
        y_low,
        y_high,
        (
            chart.value_axis_min,
            chart.value_axis_max,
            chart.value_axis_major_unit,
        ),
    );
    let x_axis = axis(x_low, x_high, (None, None, None));
    let value_pt: f64 = chart_axis_text_pt(chart, chart.value_axis_text_style);
    let category_pt: f64 = chart_axis_text_pt(chart, chart.category_axis_text_style);
    let value_labels: Vec<(f64, String)> = ticks(y_axis)
        .into_iter()
        .map(|tick| {
            (
                tick,
                chart_value_label_formatted(tick, chart_value_number_format(chart)),
            )
        })
        .collect();
    let gutter: f64 = if chart.value_axis_deleted {
        0.0
    } else {
        value_labels
            .iter()
            .map(|(_, text)| text.chars().count())
            .max()
            .unwrap_or(0) as f64
            * value_pt
            * 0.56
            + 6.0
    };
    let band: f64 = if chart.category_axis_deleted {
        0.0
    } else {
        chart_label_box_h(category_pt) + 3.0
    };
    let (x, y, width, height) = opened.plot;
    let (left, top, width, height): (f64, f64, f64, f64) = (
        x + gutter,
        y + value_pt / 2.0,
        (width - gutter - 6.0).max(MIN_PLOT_PT),
        (height - band - value_pt / 2.0).max(MIN_PLOT_PT),
    );
    let bottom: f64 = top + height;
    let to_y = |value: f64| bottom - (value - y_axis.0) / (y_axis.1 - y_axis.0) * height;
    let to_x = |value: f64| left + (value - x_axis.0) / (x_axis.1 - x_axis.0) * width;

    let grid: Option<String> = chart_chrome_stroke(chart.major_gridline_line);
    for (tick, text) in &value_labels {
        let y: f64 = to_y(*tick);
        if let Some(stroke) = grid.as_deref() {
            line(out, (left, y), (left + width, y), stroke);
        }
        if !chart.value_axis_deleted {
            label(
                out,
                (left - 3.0 - gutter / 2.0, y),
                gutter,
                "right",
                value_pt,
                &chart_value_text_attrs(chart),
                text,
            );
        }
    }
    let zero: f64 = to_y(0f64.clamp(y_axis.0, y_axis.1));
    if let (false, Some(stroke)) = (
        chart.category_axis_deleted,
        chart_chrome_stroke(chart.category_axis_line),
    ) {
        line(out, (left, zero), (left + width, zero), &stroke);
    }
    if let (false, Some(stroke)) = (
        chart.value_axis_deleted,
        chart_chrome_stroke(chart.value_axis_line),
    ) {
        line(out, (left, top), (left, bottom), &stroke);
    }
    if !chart.category_axis_deleted {
        let attrs: String = chart_category_text_attrs(chart);
        let y: f64 = bottom + band / 2.0 + 1.0;
        if stock {
            let step: f64 = width / chart.categories.len() as f64;
            for (index, category) in chart.categories.iter().enumerate() {
                let text: String = formatted_category_axis_label(chart, category);
                let x: f64 = left + (index as f64 + 0.5) * step;
                label(out, (x, y), step, "center", category_pt, &attrs, &text);
            }
        } else {
            for tick in ticks(x_axis) {
                let text: String = chart_value_label(tick);
                label(out, (to_x(tick), y), 60.0, "center", category_pt, &attrs, &text);
            }
        }
    }

    if stock {
        write_stock_marks(out, chart, (left, width), to_y);
        close(out, chart, &opened);
        return;
    }
    let largest: f64 = chart
        .series
        .iter()
        .flat_map(|series| &series.bubble_sizes)
        .copied()
        .fold(0.0, f64::max);
    for (index, series) in chart.series.iter().enumerate() {
        let color: String = series_color(series, index, 0, &chart.theme_accent_colors);
        let places: Vec<(usize, f64, f64)> = points(series)
            .into_iter()
            .map(|(point, x, y)| (point, to_x(x), to_y(y)))
            .collect();
        if bubble {
            for (point, x, y) in &places {
                // The area says the size.
                let share: f64 = series
                    .bubble_sizes
                    .get(*point)
                    .filter(|size| size.is_finite() && largest > 0.0)
                    .map_or(0.1, |size| (size.max(0.0) / largest).sqrt());
                let radius: f64 = share * LARGEST_BUBBLE_SHARE * width.min(height) / 2.0;
                let _ = writeln!(
                    out,
                    "#place(top + left, dx: {}pt, dy: {}pt, circle(radius: {}pt, fill: {color}))",
                    format_f64(x - radius),
                    format_f64(y - radius),
                    format_f64(radius)
                );
            }
            continue;
        }
        if !series.line_hidden && places.len() > 1 {
            let path: Vec<(f64, f64)> = places.iter().map(|(_, x, y)| (*x, *y)).collect();
            let _ = writeln!(
                out,
                "#place(top + left, curve(stroke: {}, {}))",
                series_stroke(series, &color),
                polyline_curve_segments(&path)
            );
        }
        for (_, x, y) in &places {
            write_series_marker(out, index, series, *x, *y, &color, None);
        }
    }
    close(out, chart, &opened);
}

/// High to low as a line, with the opening price ticked to its left and the
/// closing one to its right.
fn write_stock_marks(
    out: &mut String,
    chart: &Chart,
    (left, width): (f64, f64),
    to_y: impl Fn(f64) -> f64,
) {
    const INK: &str = "1pt + rgb(64, 64, 64)";
    let step: f64 = width / chart.categories.len() as f64;
    let reach: f64 = (step / 5.0).min(8.0);
    let has_open: bool = chart.series.len() >= 4;
    for index in 0..chart.categories.len() {
        let x: f64 = left + (index as f64 + 0.5) * step;
        let values: Vec<f64> = chart
            .series
            .iter()
            .filter_map(|series| series.value_at_point(index))
            .collect();
        let high: f64 = values.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let low: f64 = values.iter().copied().fold(f64::INFINITY, f64::min);
        if values.is_empty() {
            continue;
        }
        line(out, (x, to_y(high)), (x, to_y(low)), INK);
        if has_open && let Some(open) = values.first() {
            line(out, (x - reach, to_y(*open)), (x, to_y(*open)), INK);
        }
        if let Some(end) = values.last() {
            line(out, (x, to_y(*end)), (x + reach, to_y(*end)), INK);
        }
    }
}

/// A pie whose last slice opens into a second pie, or a bar, of its own.
pub(super) fn generate_pie_of_pie(out: &mut String, chart: &Chart, frame: Option<(f64, f64)>) {
    let Some(series) = chart.series.first() else {
        return;
    };
    let value = |index: usize| series.value_at_point(index).unwrap_or(0.0).max(0.0);
    let color = |index: usize| {
        category_color(
            series,
            index,
            &CHART_CATEGORY_COLORS,
            &chart.theme_accent_colors,
        )
    };
    let names: Vec<(String, String)> = chart
        .categories
        .iter()
        .enumerate()
        .map(|(index, name)| (name.clone(), color(index)))
        .collect();
    let opened: Opened = open(out, chart, frame, &names);
    let (second, first): (Vec<usize>, Vec<usize>) =
        (0..series.values.len()).partition(|index| series.second_plot_points.contains(index));
    let total: f64 = series.present_values().filter(|value| *value > 0.0).sum();
    let other: f64 = second.iter().map(|index| value(*index)).sum();
    let (x, y, width, height) = opened.plot;
    let radius: f64 = (height / 2.0).min(width / 4.2).max(MIN_PLOT_PT / 2.0);
    let small: f64 = radius * 0.75;
    let spare: f64 = (width - 2.0 * (radius + small)).max(0.0);
    let middle: f64 = y + height / 2.0;
    let centre: f64 = x + spare / 3.0 + radius;
    let second_centre: f64 = x + width - spare / 3.0 - small;
    let other_sweep: f64 = other / total * std::f64::consts::TAU;
    let is_bar: bool =
        matches!(&chart.chart_type, ChartType::Other(kind) if kind == "Bar of Pie Chart");

    // The lines from the opened slice to the plot it opens into.
    for side in [-1.0, 1.0] {
        let angle: f64 = side * other_sweep / 2.0;
        let target: f64 = if is_bar {
            second_centre - small / 2.0
        } else {
            second_centre
        };
        line(
            out,
            (centre + radius * angle.cos(), middle + radius * angle.sin()),
            (target, middle + side * small),
            CHART_AUTOMATIC_LINE,
        );
    }
    let mut start: f64 = other_sweep / 2.0;
    for index in first {
        let sweep: f64 = value(index) / total * std::f64::consts::TAU;
        if sweep > 0.0 {
            write_pie_wedge(out, centre, middle, radius, start, sweep, &color(index));
        }
        start += sweep;
    }
    if other <= 0.0 {
        close(out, chart, &opened);
        return;
    }
    let next: usize = series.values.len();
    write_pie_wedge(
        out,
        centre,
        middle,
        radius,
        -other_sweep / 2.0,
        other_sweep,
        &color(next),
    );
    let mut start: f64 = -std::f64::consts::FRAC_PI_2;
    let mut top: f64 = middle - small;
    for index in second {
        let share: f64 = value(index) / other;
        if share <= 0.0 {
            continue;
        }
        if is_bar {
            let _ = writeln!(
                out,
                "#place(top + left, dx: {}pt, dy: {}pt, rect(width: {}pt, height: {}pt, fill: {}))",
                format_f64(second_centre - small / 2.0),
                format_f64(top),
                format_f64(small),
                format_f64(share * 2.0 * small),
                color(index)
            );
            top += share * 2.0 * small;
        } else {
            let sweep: f64 = share * std::f64::consts::TAU;
            write_pie_wedge(out, second_centre, middle, small, start, sweep, &color(index));
            start += sweep;
        }
    }
    close(out, chart, &opened);
}

/// The two edges of an area series: the values it stands on and its own, both
/// after stacking.
pub(super) fn stacked_edges(chart: &Chart, series_index: usize, point: usize) -> Option<(f64, f64)> {
    let series: &ChartSeries = chart.series.get(series_index)?;
    let own: f64 = series.value_at_point(point)?;
    if chart.grouping == crate::ir::ChartGrouping::Clustered {
        return Some((0.0, own));
    }
    let same = |other: &&ChartSeries| {
        other.plot_type == series.plot_type && other.value_axis == series.value_axis
    };
    let below: f64 = chart.series[..series_index]
        .iter()
        .filter(same)
        .filter_map(|other| other.value_at_point(point))
        .sum();
    let scale: f64 = if chart.grouping == crate::ir::ChartGrouping::PercentStacked {
        let total: f64 = chart
            .series
            .iter()
            .filter(same)
            .filter_map(|other| other.value_at_point(point))
            .map(f64::abs)
            .sum();
        if total > 0.0 { 100.0 / total } else { 0.0 }
    } else {
        1.0
    };
    Some((below * scale, (below + own) * scale))
}
