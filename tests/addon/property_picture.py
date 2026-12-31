# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""A made-up property from above, drawn here: no real place and no photo. photo(browser) gives it as a file, SPOTS where the lamps of map_home.py are on it."""
from map_home import GARAGE, GARDEN, HOUSE

SIZE = 1200, 900
TREES = [(90, 90, 60), (210, 60, 45), (1090, 120, 70), (980, 60, 45), (1120, 330, 50), (80, 420, 55), (120, 800, 70), (300, 850, 45), (1100, 820, 60), (820, 110, 40)]
DRAWING = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE[0]}" height="{SIZE[1]}" viewBox="0 0 {SIZE[0]} {SIZE[1]}">
<rect width="1200" height="900" fill="#55713f"/><path d="M0 560C300 520 500 640 1200 580V900H0Z" fill="#5f7d46"/>
<rect x="0" y="700" width="1200" height="90" fill="#6d6d70"/><path d="M0 745H1200" stroke="#cfcfc6" stroke-width="4" stroke-dasharray="36 26"/>
<path d="M880 700V520H1010V700Z" fill="#8d8a84"/><path d="M520 700V560H560V700Z" fill="#a79c88"/>
<path d="M330 280H640V560H330Z" fill="#7c4b3c"/><path d="M330 280L485 420L330 560Z" fill="#6a3f33"/><path d="M640 280L485 420L640 560Z" fill="#8c5746"/>
<path d="M330 280L485 420L640 280Z" fill="#94604e"/><rect x="640" y="330" width="120" height="180" fill="#b8a68c"/>
<rect x="860" y="380" width="170" height="140" fill="#575f68"/><path d="M860 450H1030" stroke="#454c54" stroke-width="5"/>
<rect x="560" y="60" width="120" height="90" fill="#7b6a4f"/><rect x="230" y="120" width="130" height="80" fill="#bcd3cf"/><ellipse cx="800" cy="220" rx="85" ry="55" fill="#3f6c86"/>
{"".join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#35512c"/><circle cx="{x - r // 5}" cy="{y - r // 5}" r="{r * 2 // 3}" fill="#42633a"/>' for x, y, r in TREES)}
</svg>"""
SPOTS = {(HOUSE, None): (.42, .44), (GARDEN, None): (.52, .11), (GARAGE, None): (.79, .49), (HOUSE, 1): (.45, .64), (HOUSE, 2): (.33, .55), (HOUSE, 3): (.36, .40), (HOUSE, 4): (.50, .55),
         (HOUSE, 5): (.31, .33), (HOUSE, 6): (.50, .33), (HOUSE, 7): (.09, .12), (GARDEN, 8): (.67, .25), (HOUSE, 9): (.59, .47), (GARDEN, 10): (.92, .15), (GARDEN, 11): (.24, .18),
         (GARAGE, 12): (.86, .43), (GARAGE, 13): (.79, .72), (GARAGE, 14): (.72, .60)}


def photo(browser, kind="jpeg"):
    """The file: "jpeg", "png" or "webp"."""
    page = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]})
    page.set_content(f"<style>body {{ margin: 0 }} svg {{ display: block }}</style>{DRAWING}")
    data = page.screenshot(type="png" if kind == "webp" else kind)
    if kind == "webp":
        data = bytes(page.evaluate("""async png => {
          const bitmap = await createImageBitmap(new Blob([new Uint8Array(png)])), c = document.createElement('canvas');
          [c.width, c.height] = [bitmap.width, bitmap.height];
          c.getContext('2d').drawImage(bitmap, 0, 0);
          return [...new Uint8Array(await (await new Promise(done => c.toBlob(done, 'image/webp'))).arrayBuffer())];
        }""", list(data)))
    page.close()
    return data


def with_place(jpeg, marker, turned=False):
    """The JPEG as a camera would write it: with the place (here just a text) in its EXIF part, and turned by 90 degrees if asked for."""
    tags = b"\x01\x12\x00\x03\x00\x00\x00\x01\x00" + (b"\x06" if turned else b"\x01") + b"\x00\x00"
    exif = b"Exif\x00\x00MM\x00\x2a\x00\x00\x00\x08\x00\x01" + tags + b"\x00\x00\x00\x00" + marker
    return jpeg[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2) + exif + jpeg[2:] + marker
