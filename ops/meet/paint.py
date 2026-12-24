"""720p plain-text presentation cards for the isolated Meet appliance.

Shape text through the pinned image's Pango/Cairo, including bidirectional
scripts. No font names, layout markup, external URLs or paths from the call.
"""
from cffi import FFI
import numpy as np


ffi = FFI()
ffi.cdef("""
void *cairo_image_surface_create_for_data(unsigned char *, int, int, int, int);
void *cairo_create(void *);
void cairo_set_source_rgb(void *, double, double, double);
void cairo_move_to(void *, double, double);
void cairo_surface_flush(void *);
int cairo_status(void *);
void cairo_destroy(void *);
void cairo_surface_destroy(void *);
void *pango_cairo_create_layout(void *);
void pango_layout_set_text(void *, const char *, int);
void pango_layout_set_width(void *, int);
void pango_layout_set_wrap(void *, int);
void pango_layout_get_pixel_size(void *, int *, int *);
int pango_layout_get_unknown_glyphs_count(void *);
void *pango_font_description_from_string(const char *);
void pango_font_description_set_absolute_size(void *, double);
void pango_layout_set_font_description(void *, const void *);
void pango_cairo_show_layout(void *, void *);
void pango_font_description_free(void *);
void g_object_unref(void *);
""")
lib = ffi.dlopen("libpangocairo-1.0.so.0")
INK = "f3f6ee"
MINT = "a5edc7"
GOLD = "ffc46b"
SLATE = "132027"
WIDTH, HEIGHT = 1280, 720


def color(code):
    # cairo RGB24 uses little-endian B, G, R, X in this amd64 image.
    return (*bytes.fromhex(code)[::-1], 255)


def canvas(width=WIDTH, height=HEIGHT, fill=SLATE):
    raw = np.empty((height, width, 4), np.uint8)
    raw[:] = color(fill)
    return raw


def label(image, text, x, y, width, height, size, ink=INK, style="Sans", *, centered=False):
    """Fit a label into a bounded box. Refuse unreadable substitutions."""
    h, w = image.shape[:2]
    buf = ffi.from_buffer("unsigned char[]", image)
    surface = lib.cairo_image_surface_create_for_data(buf, 1, w, h, image.strides[0])
    ctx = lib.cairo_create(surface)
    layout = lib.pango_cairo_create_layout(ctx)
    font = lib.pango_font_description_from_string(style.encode())
    try:
        measure = ffi.new("int[2]")
        lib.pango_layout_set_width(layout, 1024 * width)
        lib.pango_layout_set_wrap(layout, 2)  # PANGO_WRAP_WORD_CHAR
        lib.pango_layout_set_text(layout, " ".join(text.split()).encode(), -1)
        for px in range(size, 11, -2):
            lib.pango_font_description_set_absolute_size(font, px * 1024)
            lib.pango_layout_set_font_description(layout, font)
            lib.pango_layout_get_pixel_size(layout, measure, measure + 1)
            if measure[0] <= width and measure[1] <= height:
                break
        else:
            raise ValueError("Text does not fit")
        if lib.pango_layout_get_unknown_glyphs_count(layout):
            raise ValueError("Missing typeface")
        lib.cairo_move_to(ctx, x, y + ((height-measure[1]) // 2 if centered else 0))
        lib.cairo_set_source_rgb(ctx, *(v/255 for v in bytes.fromhex(ink)))
        lib.pango_cairo_show_layout(ctx, layout)
        lib.cairo_surface_flush(surface)
        if lib.cairo_status(ctx):
            raise ValueError("Text drawing failed")
        return measure[1]
    finally:
        lib.pango_font_description_free(font)
        lib.g_object_unref(layout)
        lib.cairo_destroy(ctx)
        lib.cairo_surface_destroy(surface)


def _text(s, maximum):
    return isinstance(s,str) and 0 < len(s) <= maximum and s.strip() and "\x00" not in s


def validate(deck):
    if (not isinstance(deck, dict) or set(deck) != {"title","steps"} or not _text(deck["title"],80)
            or not isinstance(deck["steps"], list) or not 1 <= len(deck["steps"]) <= 10):
        raise ValueError()
    for step in deck["steps"]:
        if (not isinstance(step, dict) or set(step)-{"title","text","visual","items"}
                or not _text(step.get("title"),64) or not _text(step.get("text"),240)
                or step.get("visual","steps") not in ("steps","flow","code")
                or not isinstance(step.get("items",[]),list) or len(step.get("items",[])) > 4
                or any(not _text(item,36) for item in step.get("items",[]))):
            raise ValueError()


def slide(deck, index, active):
    """Redraw only when advancing to another item. Room for a separate presenter."""
    out = canvas(fill="0e211e")
    total = len(deck["steps"])
    step = deck["steps"][index]
    items = step.get("items", [])
    out[48:80,54:66] = color(GOLD)
    label(out, deck["title"], 84, 30, 885, 67, 28, MINT, "Sans Bold", centered=True)
    label(out, f"STEP {index+1:02} / {total:02}", 1010, 34, 216, 62, 24, INK, "Monospace Bold", centered=True)
    out[114:116,54:1226] = color("416354")
    width = 550 if items else 1160
    heading = label(out, step["title"], 54, 149, width, 166, 52 if items else 64, INK, "Sans Bold")
    label(out, step["text"], 54, 181+heading, width, 423-heading, 34 if items else 42, "c8dcd3")
    code = step.get("visual") == "code"
    if step.get("visual") == "flow" and items:
        out[362-(len(items)-1)*56:362+(len(items)-1)*56,688:692] = color("597f72")
    for i,item in enumerate(items):
        top = 316-(len(items)-1)*56+i*112
        on = active == i
        out[top:top+92,645:1227] = color(("214734" if on else "091813") if code else MINT if on else "224038")
        out[top+20:top+72,661:719] = color("0a231d")
        label(out, str(i+1), 682, top, 36, 92, 24, GOLD if on else MINT, "Monospace Bold", centered=True)
        label(out, item, 737, top+6, 470, 80, 26, (GOLD if on else MINT) if code else "112b21" if on else INK,
              "Monospace" if code else "Sans Bold", centered=True)
    for i in range(total):
        left = 54 + (i*1184//total)
        out[641:653,left:42+(i+1)*1184//total] = color(MINT if i < index else "39574c")
    return out


def caption(name, width, *, portrait=False):
    if not _text(name, 128):
        raise ValueError()
    out = canvas(width, 76, "0b181a")
    label(out, name, 14, 2, width-28, 50 if portrait else 72, 24, INK, "Sans Bold", centered=True)
    if portrait:
        label(out, "Portrait · audio only", 14, 52, width-28, 22, 14, MINT, centered=True)
    return out
