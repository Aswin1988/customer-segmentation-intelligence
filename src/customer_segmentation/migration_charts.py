"""Dependency-free static SVG summaries for offline inspection."""
from collections import Counter, defaultdict
from html import escape

from customer_segmentation.migration_models import ABSENT, UNASSIGNED

COLORS = ("#005a85", "#b64420", "#337044", "#783e85", "#946200", "#257573")
SPECIAL_COLORS = {ABSENT: "#8494a5", UNASSIGNED: "#414650"}
INK = "#182733"


def label(x, y, value, size=13, anchor="start"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
            f'fill="{INK}">{escape(str(value))}</text>')


def svg(path, width, height, title, detail, elements):
    payload = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="heading description" '
        f'font-family="system-ui, sans-serif">',
        f'<title id="heading">{escape(title)}</title>',
        f'<desc id="description">{escape(detail)}</desc>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        label(22, 31, title, 20), label(22, 53, detail), *elements, "</svg>",
    ]
    path.write_bytes(("\n".join(payload) + "\n").encode("utf-8"))


def color_map(segments):
    return {segment: SPECIAL_COLORS.get(segment, COLORS[index % len(COLORS)])
            for index, segment in enumerate(segments)}


def legend(segments, colors, y):
    return [part for i, segment in enumerate(segments)
            for part in (f'<rect x="{24 + (i % 3) * 290}" y="{y + (i // 3) * 22 - 11}" '
                         f'width="12" height="12" fill="{colors[segment]}"/>',
                         label(44 + (i % 3) * 290, y + (i // 3) * 22, segment))]


def trends(path, profiles, segments, *, revenue):
    dates = sorted({row["cutoff_utc"] for row in profiles})
    key = "cumulative_recognized_paise" if revenue else "customers"
    data = {(row["cutoff_utc"], row["segment_id"]): row[key] for row in profiles}
    colors = color_map(segments)
    totals = {date: sum(data[date, seg] for seg in segments) for date in dates}
    maximum = (max(totals.values(), default=0) if revenue else max(data.values(), default=0)) or 1
    scale = 260 / maximum
    width = 940
    step = 810 / max(1, len(dates))
    xs = {date: 100 + step * (i + .5) for i, date in enumerate(dates)}
    elements = legend(segments, colors, 417)
    for level in range(5):
        value = maximum * level / 4
        y = 340 - value * scale
        amount = f"{value / 100:,.0f}" if revenue else f"{value:,.0f}"
        elements.extend([label(92, y + 4, amount, 11, "end"),
                         f'<path d="M 100 {y:.2f} H 910" stroke="#e0e8ed"/>'])
    for index, date in enumerate(dates):
        x = xs[date]
        if index % max(1, (len(dates) + 9) // 10) == 0 or index == len(dates) - 1:
            elements.append(label(f"{x:.2f}", 362, date[:10], 10, "middle"))
        if revenue:
            lower = 340
            for seg in segments:
                amount = data[date, seg]
                height = amount * scale
                lower -= height
                elements.append(f'<rect x="{x - step * .31:.2f}" y="{lower:.2f}" '
                                f'width="{step * .62:.2f}" height="{height:.2f}" '
                                f'fill="{colors[seg]}"><title>{escape(seg)} {date[:10]} '
                                f'{amount:,} paise</title></rect>')
    if not revenue:
        for seg in segments:
            points = [(xs[date], 340 - data[date, seg] * scale) for date in dates]
            coordinates = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
            elements.append(f'<polyline points="{coordinates}" fill="none" '
                            f'stroke="{colors[seg]}" stroke-width="2.5"/>')
            for date, (x, y) in zip(dates, points, strict=True):
                elements.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="{colors[seg]}">'
                                f'<title>{escape(seg)} {date[:10]} {data[date, seg]:,}</title></circle>')
    svg(path, width, 475, "Recognized revenue by segment" if revenue else "Segment population",
        "Cumulative balance, shown in INR" if revenue else "Customers at each monthly cutoff",
        elements)


def heatmaps(path, pairs, segments):
    axes = (*segments, ABSENT)
    height = 285
    width = 990
    elements = []
    for panel, (period, counts) in enumerate(pairs):
        y_top = 90 + panel * height
        origins = Counter()
        for (left, _), value in counts.items():
            origins[left] += value
        elements.append(label(22, y_top, f"{period[0][:10]} to {period[1][:10]}", 15))
        for j, tag in enumerate(axes):
            elements.append(label(234 + j * 92, y_top + 23, f"{j + 1}. {tag}"[:15], 10))
        for i, left in enumerate(axes):
            y = y_top + 33 + i * 24
            elements.append(label(224, y + 16, f"{i + 1}. {left}", 12, "end"))
            for j, right in enumerate(axes):
                x = 234 + j * 92
                count = counts[left, right]
                probability = count / origins[left] if origins[left] else 0
                r, g, b = (round(245 - 197 * probability), round(249 - 142 * probability),
                           round(252 - 110 * probability))
                elements.append(f'<rect x="{x}" y="{y}" width="90" height="22" '
                                f'fill="rgb({r},{g},{b})"><title>{escape(left)} to '
                                f'{escape(right)}: {count:,}'
                                f'{" (" + format(probability, ".1%") + ")" if origins[left] else ""}'
                                f'</title></rect>')
                if origins[left]:
                    ink = "white" if probability > .6 else INK
                    elements.append(f'<text x="{x + 45}" y="{y + 15}" text-anchor="middle" '
                                    f'font-size="11" fill="{ink}">{count:,}</text>')
    svg(path, width, 85 + max(1, len(pairs)) * height, "Monthly transition heatmaps",
        "Counts in cells. Shading shows the share of each origin row. Blank rows have no customers.",
        elements)


def sankey(path, period, counts, segments):
    axes = (*segments, ABSENT)
    colors = color_map(axes)
    left_totals, right_totals = Counter(), Counter()
    for (left, right), count in counts.items():
        left_totals[left] += count
        right_totals[right] += count
    scale = 300 / max(1, sum(left_totals.values()))

    def positions(totals):
        y = 95
        positions = {}
        for item in axes:
            if totals[item]:
                positions[item] = y
                y += totals[item] * scale + 12
        return positions

    left_positions, right_positions = positions(left_totals), positions(right_totals)
    xs = (258, 706)
    cursors = (left_positions.copy(), right_positions.copy())
    elements = []
    for left in axes:
        for right in axes:
            count = counts[left, right]
            if not count:
                continue
            y, z = cursors[0][left], cursors[1][right]
            arc = count * scale
            cursors[0][left] += arc
            cursors[1][right] += arc
            elements.append(
                f'<path d="M {xs[0]} {y:.2f} C 415 {y:.2f} 550 {z:.2f} {xs[1]} {z:.2f} '
                f'L {xs[1]} {z + arc:.2f} C 550 {z + arc:.2f} 415 {y + arc:.2f} '
                f'{xs[0]} {y + arc:.2f} Z" fill="{colors[left]}" fill-opacity=".44">'
                f'<title>{escape(left)} to {escape(right)}: {count:,}</title></path>'
            )
    for index, (positions_by_tag, totals) in enumerate(
            ((left_positions, left_totals), (right_positions, right_totals))):
        left_side = index == 0
        x = xs[index] - 10 if left_side else xs[index]
        for tag, y in positions_by_tag.items():
            height = totals[tag] * scale
            elements.append(f'<rect x="{x}" y="{y:.2f}" width="10" height="{height:.2f}" '
                            f'fill="{colors[tag]}"/>')
            elements.append(label(x - 7 if left_side else x + 17, f"{y + height / 2 + 4:.2f}",
                                  f"{tag} ({totals[tag]:,})", 11, "end" if left_side else "start"))
    if period is None or not counts:
        elements.append(label(22, 103, "No populated transition pair"))
    svg(path, 990, 530, "Segment migration",
        f"{period[0][:10]} to {period[1][:10]} UTC. Band widths represent customers."
        if period else "Consecutive snapshots are needed for a customer flow.", elements)


def render(directory, profiles, migrations, schemes):
    grouped = defaultdict(list)
    for row in profiles:
        grouped[row["model_version"]].append(row)
    paths = []
    for model, segments in schemes.items():
        if model not in grouped:
            continue
        slug = model.split("@", 1)[0]
        pairs = migrations[model]
        latest, cells = pairs[-1] if pairs else (None, Counter())
        for suffix, plot in (
            ("transition-heatmaps", lambda path: heatmaps(path, pairs, segments)),
            ("population-trend", lambda path: trends(path, grouped[model], segments, revenue=False)),
            ("migration-sankey", lambda path: sankey(path, latest, cells, segments)),
            ("revenue-distribution", lambda path: trends(path, grouped[model], segments, revenue=True)),
        ):
            path = directory / f"{slug}-{suffix}.svg"
            plot(path)
            paths.append(path)
    return paths
