#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Подготовка фото витрин к распознаванию: превью и увеличенные тайлы.

Использование:
  uv run --with pillow [--with pillow-heif] scripts/photo_tiles.py <папка с фото>
      [-o work/photos] [--max 1600] [--grid N] [--tile-max 1400] [--overlap 0.15]

Для каждого фото: EXIF-поворот, превью (длинная сторона --max) и сетка тайлов
N×N с перекрытием, каждый до --tile-max по длинной стороне. Мелкий текст ценников на превью обычно не читается — его читают на тайлах.
В index.json для каждого тайла записана его рамка в долях 0–1000 от всего фото:
чтобы перевести рамку, найденную на тайле, в координаты целого фото, агент
использует формулу x = tile.x0 + x_tile / 1000 * (tile.x1 - tile.x0) (для y так же).
grid по умолчанию: 3 для фото от 3000 px по длинной стороне, иначе 2.
HEIC с iPhone требует --with pillow-heif.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageOps  # noqa: E402

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.heic', '.tif', '.tiff')


def prepare(src_dir, out_dir, max_side=1600, grid=None, tile_max=1400, overlap=0.15):
    """Сделать превью и тайлы для всех фото в src_dir → содержимое index.json."""
    src_dir, out_dir = os.path.expanduser(src_dir), os.path.expanduser(out_dir)
    if not os.path.isdir(src_dir):
        raise SystemExit('ОШИБКА: папка с фото не найдена: %s' % src_dir)
    files = sorted(f for f in os.listdir(src_dir) if f.lower().endswith(IMAGE_EXT) and not f.startswith('.'))
    if not files:
        raise SystemExit('ОШИБКА: в %s нет фото (%s)' % (src_dir, ', '.join(IMAGE_EXT)))
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    photos, used = [], set()
    for f in files:
        im = ImageOps.exif_transpose(Image.open(os.path.join(src_dir, f))).convert('RGB')
        iw, ih = im.size
        g = grid or (3 if max(iw, ih) >= 3000 else 2)
        stem = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.splitext(f)[0]).strip('_') or 'photo'
        base, k = stem, 1
        while base in used:
            k += 1
            base = '%s_%d' % (stem, k)
        used.add(base)
        pdir = os.path.join(out_dir, base)
        tdir = os.path.join(pdir, 'tiles')
        if not os.path.isdir(tdir):
            os.makedirs(tdir)

        def fit(img, limit):
            s = min(1.0, limit / max(img.size))
            return img.resize((max(1, int(img.size[0] * s)), max(1, int(img.size[1] * s))), Image.LANCZOS) if s < 1 else img

        preview = os.path.join(pdir, 'preview.jpg')
        fit(im, max_side).save(preview, 'JPEG', quality=86)
        tiles = []
        for r in range(g):
            for c in range(g):
                x0 = max(0, int(c * iw / g - overlap * iw / g / 2))
                y0 = max(0, int(r * ih / g - overlap * ih / g / 2))
                x1 = min(iw, int((c + 1) * iw / g + overlap * iw / g / 2))
                y1 = min(ih, int((r + 1) * ih / g + overlap * ih / g / 2))
                name = 'r%dc%d.jpg' % (r, c)
                fit(im.crop((x0, y0, x1, y1)), tile_max).save(os.path.join(tdir, name), 'JPEG', quality=86)
                tiles.append({'tile': name, 'path': os.path.join(base, 'tiles', name),
                              'bbox': [round(x0 * 1000 / iw), round(y0 * 1000 / ih), round(x1 * 1000 / iw), round(y1 * 1000 / ih)]})
        photos.append({'file': f, 'size': [iw, ih], 'grid': g,
                       'preview': os.path.join(base, 'preview.jpg'), 'tiles': tiles})
    index = {'note': 'bbox тайла — [x0,y0,x1,y1] в долях 0–1000 от всего фото (после EXIF-поворота)',
             'photos': photos}
    with open(os.path.join(out_dir, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump(index, fh, ensure_ascii=False, indent=1)
    return index


def main():
    ap = argparse.ArgumentParser(description='Превью и увеличенные тайлы для фото витрин')
    ap.add_argument('src', help='папка с исходными фото')
    ap.add_argument('-o', '--out', default='work/photos', help='куда писать (по умолчанию work/photos)')
    ap.add_argument('--max', type=int, default=1600, help='длинная сторона превью (по умолчанию 1600)')
    ap.add_argument('--grid', type=int, default=None, help='сетка тайлов N×N (по умолчанию 2 или 3 автоматически)')
    ap.add_argument('--tile-max', type=int, default=1400, help='длинная сторона тайла (по умолчанию 1400)')
    ap.add_argument('--overlap', type=float, default=0.15, help='перекрытие тайлов, доля стороны ячейки')
    args = ap.parse_args()
    if args.grid is not None and not 1 <= args.grid <= 5:
        raise SystemExit('ОШИБКА: --grid от 1 до 5')
    index = prepare(args.src, args.out, args.max, args.grid, args.tile_max, args.overlap)
    print('OK: фото %d → %s' % (len(index['photos']), args.out))
    for p in index['photos']:
        print('  %s %dx%d: превью %s · тайлов %d (%d×%d)' % (
            p['file'], p['size'][0], p['size'][1], os.path.join(args.out, p['preview']), len(p['tiles']), p['grid'], p['grid']))


if __name__ == '__main__':
    main()
