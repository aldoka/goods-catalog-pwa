#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Увеличенный фрагмент фото по рамке — для чтения ценника, который детектор не обвёл.

Использование:
  uv run --with pillow [--with pillow-heif] python -I scripts/photo_crop.py raw-input/IMG_0289.JPG \
      --bbox 735 690 800 740 --zoom 3 -o work/tags/IMG_0289/extra-07.jpg [--grid] [--max 1400]

bbox — [x0, y0, x1, y1] в долях 0–1000 от ширины и высоты всего фото (после EXIF-поворота) —
те же координаты, что на полосах strip-r*.jpg из photo_tags.py. Рамку берите с запасом, чтобы
вошли строка артикула сверху и цена. Длинная сторона результата не больше --max, чтобы
инструмент Read её не уменьшал. --grid — координатная сетка (линии каждые 25 долей, подписи
каждые 100), если нужно уточнить координаты; для чтения текста сетка не нужна.
Порт work/tools/crop.py.
"""
import argparse
import os
import sys

from PIL import Image, ImageDraw, ImageOps, ImageFont

try:  # HEIC с iPhone — только если установлен pillow-heif
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass


def load_font(size):
    for p in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
              '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def crop(src, bbox, out, zoom=3.0, max_side=1400, grid=False):
    """Вырезать bbox (доли 0–1000) из фото, увеличить до ×zoom (не длиннее max_side), сохранить."""
    im = ImageOps.exif_transpose(Image.open(src)).convert('RGB')
    iw, ih = im.size
    x0, y0, x1, y1 = [float(v) for v in bbox]
    box = (int(x0 * iw / 1000), int(y0 * ih / 1000), int(x1 * iw / 1000), int(y1 * ih / 1000))
    c = im.crop(box)
    s = min(zoom, max_side / float(max(c.size)))
    if abs(s - 1.0) > 1e-6:
        c = c.resize((max(1, int(c.size[0] * s)), max(1, int(c.size[1] * s))), Image.LANCZOS)
    if grid:
        d = ImageDraw.Draw(c)
        font = load_font(16)
        cw, ch = c.size
        step = 25
        for gx in range(((int(x0) + step - 1) // step) * step, int(x1) + 1, step):
            px = (gx - x0) / (x1 - x0) * cw
            major = gx % 100 == 0
            col = (255, 0, 255) if major else (0, 200, 255)
            d.line([(px, 0), (px, ch)], fill=col, width=2 if major else 1)
            if major:
                d.text((px + 3, 2), str(gx), fill=(255, 0, 255), font=font, stroke_width=2, stroke_fill=(255, 255, 255))
        for gy in range(((int(y0) + step - 1) // step) * step, int(y1) + 1, step):
            py = (gy - y0) / (y1 - y0) * ch
            major = gy % 100 == 0
            col = (255, 0, 255) if major else (0, 200, 255)
            d.line([(0, py), (cw, py)], fill=col, width=2 if major else 1)
            if major:
                d.text((3, py + 3), str(gy), fill=(255, 0, 255), font=font, stroke_width=2, stroke_fill=(255, 255, 255))
    d = os.path.dirname(os.path.abspath(out))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    c.save(out, 'JPEG', quality=90)
    return c.size, s


def main(argv=None):
    ap = argparse.ArgumentParser(description='Увеличенный фрагмент фото по рамке 0–1000')
    ap.add_argument('src', help='фото (оригинал)')
    ap.add_argument('--bbox', nargs=4, type=float, required=True, metavar=('X0', 'Y0', 'X1', 'Y1'),
                    help='рамка в долях 0–1000 от всего фото')
    ap.add_argument('-o', '--out', default='work/crops/crop.jpg')
    ap.add_argument('--zoom', type=float, default=3.0, help='во сколько раз увеличить (по умолчанию 3)')
    ap.add_argument('--max', type=int, default=1400, help='длинная сторона результата (по умолчанию 1400)')
    ap.add_argument('--grid', action='store_true', help='с координатной сеткой (для уточнения рамки, не для чтения)')
    a = ap.parse_args(argv)
    x0, y0, x1, y1 = a.bbox
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        raise SystemExit('ОШИБКА: нужно 0 <= x0 < x1 <= 1000 и 0 <= y0 < y1 <= 1000')
    try:
        size, s = crop(a.src, a.bbox, a.out, a.zoom, a.max, a.grid)
    except (OSError, ValueError) as e:
        raise SystemExit('ОШИБКА: не удалось открыть %s: %s' % (a.src, e))
    print('OK: %s %dx%d (увеличение %.2f, сетка: %s)' % (a.out, size[0], size[1], s, 'вкл' if a.grid else 'выкл'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
