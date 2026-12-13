"""Generate the desktop display data from the same inputs as the firmware build."""
import json
import re
import sys
import zlib
from pathlib import Path


def clean(text):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)


def parse(keymap, geometry):
    src = clean(keymap)
    body = re.search(r"\bkeymap\s*\{\s*compatible\s*=\s*\"zmk,keymap\"\s*;", src)
    if not body:
        raise ValueError("Missing keymap node")
    tail = src[body.end():]
    layers = []
    encoders = []
    while tail.strip() and not tail.lstrip().startswith("};"):
        layer = re.match(r'\s*(?:\w+\s*:\s*)?([\w-]+)\s*\{([^{}]*)\}\s*;', tail, re.S)
        if not layer:
            raise ValueError("Unsupported layer declaration: " + tail.strip()[:60])
        contents = layer[2]
        bindings = re.search(r"(?:^|;)\s*bindings\s*=\s*(.*?)\s*;", contents, re.S)
        if not bindings:
            raise ValueError("Missing bindings: " + layer[1])
        raw = re.sub(r"[<>,]", " ", bindings[1])
        if raw.strip() and not raw.strip().startswith("&"):
            raise ValueError("Expected explicit ZMK bindings")
        keys = [" ".join(k.split()) for k in raw.split("&")[1:]]
        name = re.search(r'display-name\s*=\s*"([^"]+)"', contents)
        layers.append([name[1] if name else layer[1], keys])
        sensor = re.search(r"\bsensor-bindings\s*=\s*<&([^>]+)>", contents)
        encoders.append(sensor[1].split() if sensor else [])
        tail = tail[layer.end():]
    coords = [list(map(int, x.split())) for x in re.findall(
        r"<&key_physical_attrs\s+([\d\s-]+)>", clean(geometry))]
    if not coords or any(len(c) != 7 or c[4] for c in coords):
        raise ValueError("Expected unrotated LiNEA40 physical positions")
    if not layers or len(layers) > 32 or any(len(keys) != len(coords) for _, keys in layers):
        raise ValueError("Layer sizes and physical positions disagree")
    aliases = dict(re.findall(r"^\s*#define\s+(\w+)\s+(\d+)\s*$", src, re.M))
    combos = []
    for block in re.findall(r"\{([^{}]*\bkey-positions\s*=[^{}]*)\}", src):
        def cells(prop):
            match = re.search(r"\b" + prop + r"\s*=\s*<([^>]*)>", block)
            return match[1].split() if match else []
        positions = [int(v) for v in cells("key-positions")]
        limit = [int(aliases.get(v, v)) for v in cells("layers")]
        if any(i < 0 or i >= len(coords) for i in positions):
            raise ValueError("Invalid combo positions: " + str(positions))
        combos.append({"positions": positions, "layers": limit,
                       "key": " ".join(cells("bindings")).lstrip("&")})
    return {"action_stats": 1, "layers": layers, "positions": [c[:4] for c in coords],
            "combos": combos, "encoders": encoders}


def generate(data):
    payload = zlib.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"), 9)
    chunks = [payload[i:i+400] for i in range(0, len(payload), 400)]
    parts = []
    attrs = []
    for i, chunk in enumerate(chunks):
        packet = bytes([i, len(chunks)]) + chunk
        parts.append("static const uint8_t chunk_%d[] = {%s};" %
                     (i, ",".join(map(str, packet))))
        attrs.append("LAYOUT_CHUNK(%d)" % i)
    return "\n".join(parts) + "\n#define LAYOUT_ATTRS " + ", ".join(attrs) + "\n"


def trackball_modes(data, keymap, overlay, config):
    def cpi(name):
        return int(re.search(r"^CONFIG_PMW3610_" + name + r"=(\d+)$", config, re.M)[1])

    src = clean(keymap)
    aliases = dict(re.findall(r"^#define\s+(\w+)\s+(\d+)\s*$", src, re.M))
    modes = [f"移動\n{cpi('CPI')} CPI"] * len(data["layers"])
    def assign(block, prop, label):
        match = re.search(r"\b" + prop + r"\s*=\s*<([^>]*)>", block)
        if match:
            for token in match[1].split():
                modes[int(aliases.get(token, token))] = label

    sensor = clean(overlay)
    assign(sensor, "snipe-layers", f"精密\n{cpi('SNIPE_CPI')} CPI")
    assign(sensor, "scroll-layers", "スクロール\n↕ ↔")
    for listener in re.findall(r"&trackball_listener\s*\{(.*?)\n\};", src, re.S):
        for block in re.findall(r"\{([^{}]+)\}", listener):
            if "&zip_xy_to_scroll_mapper" in block:
                assign(block, "layers", "スクロール\n↕ ↔")
    return modes


if __name__ == "__main__":
    src, geom, out = map(Path, sys.argv[1:4])
    keymap = src.read_text("utf-8")
    data = parse(keymap, geom.read_text("utf-8"))
    if len(sys.argv) > 4:
        overlay, config = map(Path, sys.argv[4:])
        data["trackball"] = trackball_modes(data, keymap, overlay.read_text("utf-8"), config.read_text("utf-8"))
    out.write_text(json.dumps(data, ensure_ascii=False) if out.suffix == ".json" else generate(data),
                   encoding="utf-8")
