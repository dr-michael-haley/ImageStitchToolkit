"""Microscopy display LUTs. All assignments use full-intensity RGB components."""

import re
import unicodedata

RED, GREEN, BLUE = "#ff0000", "#00ff00", "#0000ff"
MAGENTA, CYAN, YELLOW, WHITE = "#ff00ff", "#00ffff", "#ffff00", "#ffffff"
PALETTE = (GREEN, RED, BLUE, MAGENTA, CYAN, YELLOW, WHITE)

# Common dye aliases also used by ImageAlignToolkit. Orange-emitting dyes use
# pure red; far-red is displayed in magenta so the two labels remain distinct.
DYES = {
    BLUE: r"\b(?:dapi|hoechst\s*\d*|bfp|ebfp2?|uv|blue)\b",
    GREEN: r"\b(?:fitc|e?gfp|cy\s*2|fluorescein|green)\b",
    RED: r"\b(?:tritc|cy\s*3(?:\.5)?|rhodamine|texas\s*red|tx\s*red|mcherry|tdtomato|rfp|dsred|red)\b",
    MAGENTA: r"\b(?:cy\s*5(?:\.5)?|draq\s*5|apc|far\s*red|magenta)\b",
    CYAN: r"\b(?:cy\s*7(?:\.5)?|cfp|ecfp|cyan)\b",
    YELLOW: r"\b(?:yfp|eyfp|yellow)\b",
    WHITE: r"\b(?:brightfield|transmitted light|white)\b",
}
BANDS = {
    BLUE: (350, 405),
    CYAN: (430, 700, 750, 755, 770, 790),
    GREEN: (488, 514),
    YELLOW: (532,),
    RED: (546, 555, 568, 594, 610),
    MAGENTA: (633, 635, 647, 650, 660, 680),
}


def named_color(label):
    text = re.sub(
        r"[_/–-]+", " ", unicodedata.normalize("NFKC", label or "").casefold()
    )
    # Match the more specific "far red" before its final word can match "red".
    text = re.sub(r"\bfar\s+red\b", "magenta", text)
    hits = {color for color, pattern in DYES.items() if re.search(pattern, text)}
    for band in re.findall(
        r"\b(?:alexa\s*(?:fluor\s*)?|af\s*|dylight\s*|atto\s*)(\d{3})\b", text
    ):
        hits.update(color for color, bands in BANDS.items() if int(band) in bands)
    return hits.pop() if len(hits) == 1 else None


def pure_recorded_color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return None
    rgb = bytes.fromhex(value[1:])
    peak = max(rgb)
    if not peak:
        return None
    return "#" + "".join("ff" if 2 * component >= peak else "00" for component in rgb)


def channel_colors(names, fluors, recorded, *, rgb=False):
    if rgb:
        return [RED, GREEN, BLUE]
    # Resolve known channels first, so an unnamed channel can use a free colour.
    colors = []
    for i, name in enumerate(names):
        color = named_color(name) or named_color(fluors[i] if fluors else "")
        if color is None and recorded:
            source = pure_recorded_color(recorded[i])
            if source != WHITE or len(names) == 1:
                color = source
        colors.append(color)
    for i, color in enumerate(colors):
        if color is None:
            colors[i] = (
                WHITE
                if len(names) == 1
                else next(
                    (c for c in PALETTE if c not in colors), PALETTE[i % len(PALETTE)]
                )
            )
    return colors
