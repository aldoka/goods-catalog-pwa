#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Иллюстрации товаров из кропов фото витрин.

Берёт рамки товаров (evidence[0].bbox, доли 0–1000) из предложений прогонов
(work/update-proposal.json, work/update-proposal-real.json,
work/run1-promo/update-proposal.json) и вырезает из raw-input миниатюру
img/p-<id>.jpg для каждой позиции каталога без фото. Позиции с уже заполненным
img не трогает (там фото из image-search, они качественнее полочных кропов).

Использование:
  uv run --with pillow python -I scripts/make_item_images.py [--dry-run]
"""
import argparse
import json
import os
import sys

from PIL import Image, ImageOps

try:  # HEIC с iPhone — только если установлен pillow-heif
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

PROPOSALS = [
    'work/update-proposal.json',
    'work/update-proposal-real.json',
    'work/run1-promo/update-proposal.json',
]
CATALOG = 'scripts/catalog-data/catalog-real.json'
OUT_DIR = 'img'
MAX_SIDE = 320      # миниатюра для карточки 46px, запас для retina
QUALITY = 72
PAD = 0.02          # поля вокруг рамки, доли самой рамки


def load_evidence():
    ev = {}
    for path in PROPOSALS:
        if not os.path.exists(path):
            continue
        with open(path) as f:
            prop = json.load(f)
        for it in prop.get('items', []):
            iid = it.get('id')
            e = (it.get('evidence') or [None])[0]
            if iid and e and e.get('photo') and e.get('bbox') and iid not in ev:
                ev[iid] = e
    return ev


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    with open(CATALOG) as f:
        data = json.load(f)
    ev = load_evidence()

    todo = [p for p in data['products']
            if not p.get('deleted') and not p.get('img')]
    print(f'позиций без фото: {len(todo)}; рамок найдено: '
          f'{sum(1 for p in todo if p["id"] in ev)}')

    missing = [p['id'] for p in todo if p['id'] not in ev]
    if missing:
        print('без рамок:', ', '.join(missing))

    cache = {}
    made = 0
    for p in todo:
        e = ev.get(p['id'])
        if not e:
            continue
        photo = os.path.join('raw-input', e['photo'])
        if not os.path.exists(photo):
            photo = os.path.join('raw-input', e['photo'].upper())
        if photo not in cache:
            cache[photo] = ImageOps.exif_transpose(Image.open(photo)).convert('RGB')
        im = cache[photo]
        iw, ih = im.size
        x0, y0, x1, y1 = [float(v) for v in e['bbox']]
        dx, dy = (x1 - x0) * PAD, (y1 - y0) * PAD
        box = (max(0, int((x0 - dx) * iw / 1000)), max(0, int((y0 - dy) * ih / 1000)),
               min(iw, int((x1 + dx) * iw / 1000)), min(ih, int((y1 + dy) * ih / 1000)))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            print(f'  {p["id"]}: рамка вырождена, пропущен', file=sys.stderr)
            continue
        c = im.crop(box)
        s = min(1.0, MAX_SIDE / float(max(c.size)))  # кропы крупнее фото — только уменьшаем
        if s < 1.0:
            c = c.resize((max(1, int(c.size[0] * s)), max(1, int(c.size[1] * s))), Image.LANCZOS)
        out = os.path.join(OUT_DIR, f'p-{p["id"]}.jpg')
        if not args.dry_run:
            c.save(out, 'JPEG', quality=QUALITY, optimize=True)
            p['img'] = out
        made += 1

    print(f'подготовлено: {made}')
    if not args.dry_run:
        with open(CATALOG, 'w') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        total = sum(os.path.getsize(os.path.join(OUT_DIR, f'p-{p["id"]}.jpg'))
                    for p in todo if p.get('img') and 'p-' == os.path.basename(p.get('img', ''))[:2])
        print(f'итоговый объём новых миниатюр: {total / 1e6:.1f} МБ')


if __name__ == '__main__':
    main()
