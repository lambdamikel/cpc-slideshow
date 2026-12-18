#!/usr/bin/env python3
"""Convert pictures into Amstrad PCW screens.  GPL-3.

    pic2pcw.py IN.jpg OUT.SPC [--fit] [--dither fs|atkinson|bayer|none]
                              [--invert] [--preview OUT.png] ...
    pic2pcw.py IN_DIR OUT_DIR [same options]

Given a directory, every picture in it is converted, in file-name order, to
OUT_DIR/NAME.SPC (an 8.3 name made from the file name), each with a preview
OUT_DIR/name.png of what the PCW will show.

The PCW 8256/8512 (and the Schneider Joyce) has one screen: 720 x 256 dots,
each lit or dark.  An .SPC file is that screen's 23040 bytes in the order
the PCW keeps them: 32 character rows of 720 bytes; in a row, 90 columns of
8 bytes, one for each of the row's lines; bit 7 the leftmost dot.  (The
pictures on the PCW's "Demo Slideshow" disc are the same, and such a file
-- 23040 bytes -- is taken as it is.)

Geometry.  A PCW dot is about twice as tall as it is wide: the screen shows
as 720 x 512 square dots would, 1.41 times as wide as tall.  Pictures are
cropped (default) or letterboxed (--fit) to that, in grey, then squeezed to
720 x 256 and dithered to two levels.  A lit dot is light: --invert for a
picture that reads better the other way round.  A picture that is already
PCW dots -- 720 x 256, or 720 x 512 line-doubled, in two colours -- is
taken dot for dot.

Dithering: fs (Floyd-Steinberg, the default), atkinson (lighter, more
contrast, as early Macintosh pictures), bayer (a regular pattern), none (a
plain threshold: line art, text).
"""
import argparse, os, sys
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pic2cpc import list_pictures, disc_name           # noqa: E402

W, H = 720, 256
ROWS = H // 8
SIZE = W * H // 8                   # 23040
AREA_ASPECT = W / (2 * H)           # 1.40625: width / height, as seen
LIT = (96, 255, 128)                # the previews' green
DARK = (0, 0, 0)

BAYER8 = np.array([[0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
                   [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
                   [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
                   [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]],
                  dtype=np.float32) / 64.0 - 0.5 + 1 / 128


def is_pcw_dots(im):
    """Already PCW dots: 720 wide, 256 (or 512 line-doubled) tall, two colours."""
    if im.size not in ((W, H), (W, 2 * H)):
        return False
    return len(im.convert('L').getcolors(256) or range(3)) <= 2


def prepare(im, fit, args):
    """Crop or letterbox to the PCW's screen, in grey -> float array H x W
    (0 dark .. 255 light), and a mask of the letterbox or None."""
    im = ImageOps.exif_transpose(im).convert('RGB')
    if args.contrast != 1.0:
        im = ImageEnhance.Contrast(im).enhance(args.contrast)
    im = im.convert('L')
    if args.autocontrast:
        im = ImageOps.autocontrast(im, cutoff=args.autocontrast)
    w, h = im.size
    mask = None
    if not fit:                                   # crop to fill
        if w / h > AREA_ASPECT:
            nw = round(h * AREA_ASPECT)
            x0 = round((w - nw) * args.xalign)
            im = im.crop((x0, 0, x0 + nw, h))
        else:
            nh = round(w / AREA_ASPECT)
            y0 = round((h - nh) * args.yalign)
            im = im.crop((0, y0, w, y0 + nh))
        im = im.resize((W, H), Image.LANCZOS)
    else:                                         # letterbox in black
        if w / h > AREA_ASPECT:
            fw, fh = 1.0, (h / w) * AREA_ASPECT
        else:
            fw, fh = (w / h) / AREA_ASPECT, 1.0
        pw, ph = max(1, round(W * fw)), max(1, round(H * fh))
        pic = im.resize((pw, ph), Image.LANCZOS)
        canvas = Image.new('L', (W, H), 255 if args.invert else 0)
        ox, oy = (W - pw) // 2, (H - ph) // 2
        canvas.paste(pic, (ox, oy))
        im = canvas
        mask = np.ones((H, W), dtype=bool)
        mask[oy:oy + ph, ox:ox + pw] = False
    if args.sharpen:
        im = im.filter(ImageFilter.UnsharpMask(radius=1, percent=int(args.sharpen * 100),
                                               threshold=2))
    return np.asarray(im, dtype=np.float32), mask


def dither(img, method, strength):
    """Grey (0..255) -> dots (H x W bool, True = lit)."""
    h, w = img.shape
    if method == 'none':
        return img >= 128
    if method == 'bayer':
        t = np.tile(BAYER8, (h // 8 + 1, w // 8 + 1))[:h, :w]
        return img + t * 255.0 * strength >= 128
    work = img.astype(np.float64).tolist()      # (lists: far quicker here)
    out = [[False] * w for _ in range(h)]
    if method == 'atkinson':                      # 6/8 of the error, to six
        for y in range(h):                        # neighbours
            row, o = work[y], out[y]
            n1 = work[y + 1] if y + 1 < h else None
            n2 = work[y + 2] if y + 2 < h else None
            for x in range(w):
                old = row[x]
                lit = old >= 128
                o[x] = lit
                e = (old - 255.0 if lit else old) * strength / 8
                if x + 1 < w:
                    row[x + 1] += e
                    if x + 2 < w:
                        row[x + 2] += e
                if n1 is not None:
                    if x > 0:
                        n1[x - 1] += e
                    n1[x] += e
                    if x + 1 < w:
                        n1[x + 1] += e
                if n2 is not None:
                    n2[x] += e
        return np.array(out, dtype=bool)
    for y in range(h):                            # Floyd-Steinberg, serpentine
        row, o = work[y], out[y]
        nxt = work[y + 1] if y + 1 < h else None
        xs = range(w) if y % 2 == 0 else range(w - 1, -1, -1)
        step = 1 if y % 2 == 0 else -1
        for x in xs:
            old = row[x]
            lit = old >= 128
            o[x] = lit
            err = (old - 255.0 if lit else old) * strength
            xn = x + step
            if 0 <= xn < w:
                row[xn] += err * 0.4375
            if nxt is not None:
                xp = x - step
                if 0 <= xp < w:
                    nxt[xp] += err * 0.1875
                nxt[x] += err * 0.3125
                if 0 <= xn < w:
                    nxt[xn] += err * 0.0625
    return np.array(out, dtype=bool)


def encode_screen(dots):
    """H x W bool -> the 23040 bytes, in the PCW's order."""
    packed = np.packbits(dots.astype(np.uint8), axis=1)          # 256 x 90
    # line y = 8 * row + l, column c  ->  row * 720 + c * 8 + l
    return packed.reshape(ROWS, 8, W // 8).transpose(0, 2, 1).tobytes()


def decode_screen(scr):
    """The 23040 bytes -> H x W bool."""
    a = np.frombuffer(scr, dtype=np.uint8).reshape(ROWS, W // 8, 8).transpose(0, 2, 1)
    return np.unpackbits(a.reshape(H, W // 8), axis=1).astype(bool)


def render_screen(scr):
    """What the PCW shows, as a 720 x 512 picture (each line twice)."""
    dots = decode_screen(scr)
    rgb = np.where(dots[..., None], np.array(LIT, np.uint8), np.array(DARK, np.uint8))
    return Image.fromarray(rgb.astype(np.uint8)).resize((W, 2 * H), Image.NEAREST)


def convert(src, args):
    """A picture file -> the screen's 23040 bytes."""
    if os.path.getsize(src) == SIZE and not src.lower().endswith(
            ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff')):
        return open(src, 'rb').read()                           # an .SPC already
    im = Image.open(src)
    if is_pcw_dots(im):
        g = np.asarray(ImageOps.exif_transpose(im).convert('L').resize((W, H), Image.NEAREST))
        dots = g >= 128
        if args.invert:
            dots = ~dots
        return encode_screen(dots)
    img, mask = prepare(im, args.fit, args)
    if args.invert:
        img = 255.0 - img
    dots = dither(img, args.dither, args.strength)
    if mask is not None:
        dots[mask] = False                        # the letterbox stays dark
    return encode_screen(dots)


def parser():
    p = argparse.ArgumentParser(description='Convert pictures into Amstrad PCW screens.')
    p.add_argument('src')
    p.add_argument('out')
    p.add_argument('--fit', action='store_true', help='letterbox instead of crop')
    p.add_argument('--dither', default='fs', choices=('fs', 'atkinson', 'bayer', 'none'))
    p.add_argument('--strength', type=float, default=0.85, help='dither strength, 0..1')
    p.add_argument('--contrast', type=float, default=1.0)
    p.add_argument('--autocontrast', type=float, default=0.5,
                   help='percent of the darkest and lightest dots clipped, 0 = off')
    p.add_argument('--sharpen', type=float, default=0.6, help='unsharp mask amount, 0 = off')
    p.add_argument('--xalign', type=float, default=0.5, help='crop position, 0 left .. 1 right')
    p.add_argument('--yalign', type=float, default=0.5, help='crop position, 0 top .. 1 bottom')
    p.add_argument('--invert', action='store_true', help='light parts dark, dark parts lit')
    # the CPC's options, so that one playlist serves both: no use here
    p.add_argument('--saturation', type=float, default=1.0, help=argparse.SUPPRESS)
    p.add_argument('--no-black', dest='black', action='store_false', help=argparse.SUPPRESS)
    p.add_argument('--preview', help='also write what the PCW will show, as PNG')
    return p


def main():
    args = parser().parse_args()
    if os.path.isdir(args.src):
        os.makedirs(args.out, exist_ok=True)
        taken = set()
        for src in list_pictures(args.src):
            name = disc_name(os.path.splitext(os.path.basename(src))[0], taken)
            scr = convert(src, args)
            open(os.path.join(args.out, name + '.SPC'), 'wb').write(scr)
            render_screen(scr).save(os.path.join(args.out, name.lower() + '.png'))
            print(f'  {name}.SPC  {os.path.basename(src)}')
        return
    scr = convert(args.src, args)
    open(args.out, 'wb').write(scr)
    if args.preview:
        render_screen(scr).save(args.preview)


if __name__ == '__main__':
    main()
