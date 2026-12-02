#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Картинки-пояснения спорных мест: фрагмент фото с рамками и подписями.

Использование:
  uv run --with pillow scripts/catalog_annotate.py <update-proposal.json|extracted.json> <папка с фото>
      [-o work/disputes] [--all] [--max-side 1100] [--only 3,5]

Для каждой спорной операции (есть issues или уверенность ниже высокой) рисуется
карточка: целое фото с отмеченной зоной, увеличенный фрагмент с рамками
(зелёная — товар, синяя — ценник, красная — проблемное место) и подпись: что
прочитано, в чём сомнение, что предлагается. Рамки в файле задаются в долях
0–1000 от ширины и высоты фото — приблизительные координаты допустимы, фрагмент
берётся с запасом. Если Pillow нет — запускается через uv run --with pillow.
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from catalog_match import SOFT_ISSUES, issue_text, valid_bbox  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:  # pragma: no cover
    Image = None
try:  # HEIC с iPhone — только если установлен pillow-heif
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

BG, PANEL, TEXT, MUTED = (18, 26, 43), (26, 36, 56), (233, 231, 226), (154, 164, 184)
GREEN, BLUE, RED, YELLOW, GOLD = (76, 195, 138), (88, 166, 255), (255, 92, 92), (255, 213, 74), (240, 194, 104)
CONF_TEXT = {'high': 'высокая', 'medium': 'средняя — проверьте', 'low': 'низкая — нечитаемо'}
CONF_COLOR = {'high': GREEN, 'medium': GOLD, 'low': RED}
IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.heic', '.tif', '.tiff', '.bmp')


# --- шрифты (кириллица) ---------------------------------------------------------

def find_font(bold=False):
    names = (['DejaVuSans-Bold.ttf', 'LiberationSans-Bold.ttf', 'ArialBold.ttf', 'arialbd.ttf'] if bold else
             ['DejaVuSans.ttf', 'LiberationSans-Regular.ttf', 'Arial.ttf', 'arial.ttf'])
    for root in ('/usr/share/fonts', '/usr/local/share/fonts', os.path.expanduser('~/.fonts'),
                 os.path.expanduser('~/.local/share/fonts'), '/Library/Fonts', '/System/Library/Fonts',
                 os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')):
        for name in names:
            hits = sorted(glob.glob(os.path.join(root, '**', name), recursive=True))
            if hits:
                return hits[0]
    return None


def font(size, bold=False):
    path = find_font(bold)
    return ImageFont.truetype(path, max(11, int(size))) if path else ImageFont.load_default(size=max(11, int(size)))


def find_photo(name, root):
    """Найти файл фото по имени (без учёта регистра, без расширения или с ним)."""
    low = str(name or '').strip().lower()
    if not low:
        return None
    stem = os.path.splitext(low)[0]
    hits = []
    for dirpath, dirs, files in os.walk(os.path.expanduser(root)):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        for f in sorted(files):
            fl = f.lower()
            if fl == low or os.path.splitext(fl)[0] == stem or fl.startswith(stem + '.'):
                hits.append(os.path.join(dirpath, f))
    if not hits:
        return None
    return next((h for h in hits if h.lower().endswith(IMAGE_EXT)), hits[0])


def load_image(path):
    im = ImageOps.exif_transpose(Image.open(path))
    return im.convert('RGB')


# --- текст карточки --------------------------------------------------------------

def money(v):
    return ('%.2f €' % float(v)).replace('.', ',') if isinstance(v, (int, float)) and not isinstance(v, bool) else '—'


def describe_op(it):
    op = it.get('op')
    if op == 'price':
        return 'изменить цену %s → %s' % (money(it.get('old_price', it.get('price'))), money(it.get('price')))
    if op == 'new':
        return 'добавить товар в каталог (%s)' % money(it.get('price'))
    if op == 'restore':
        extra = ''
        if isinstance(it.get('price'), (int, float)) and it.get('price') != it.get('old_price'):
            extra = ', цена %s → %s' % (money(it.get('old_price')), money(it.get('price')))
        return 'восстановить товар из удалённых' + extra
    if op == 'remove':
        return 'пометить товар удалённым (%s)' % (it.get('reason') or 'нет на витрине')
    if op == 'update':
        changed = [k for k in ('name', 'volume', 'country', 'code', 'category') if it.get(k)]
        if isinstance(it.get('price'), (int, float)) and it.get('price') != it.get('old_price'):
            changed.insert(0, 'цена → %s' % money(it.get('price')))
        return 'правка: ' + ', '.join(changed) if changed else 'подтвердить товар и обновить дату проверки'
    return ''


def caption_lines(item, number, photo_found):
    """Строки подписи: (текст, роль шрифта, цвет)."""
    name = item.get('name') or (item.get('id') or 'Без названия')
    conf = item.get('confidence') if item.get('confidence') in CONF_TEXT else 'high'
    lines = [('#%d · %s' % (number, name) if number else name, 'title', TEXT)]
    if item.get('op'):
        lines.append(('предлагается: ' + describe_op(item), 'body', GOLD))
    lines.append(('уверенность: ' + CONF_TEXT[conf], 'small', CONF_COLOR[conf]))
    read = ['цена ' + (str(item['price_raw']) if item.get('price_raw') else money(item.get('price')))]
    for k, label in (('volume', 'объём'), ('code', 'артикул')):
        if item.get(k):
            read.append(label + ' ' + str(item[k]))
    if not item.get('op') or item.get('op') in ('new', 'price', 'restore', 'update'):
        lines.append(('Прочитано на фото: ' + ' · '.join(read), 'body', TEXT))
    for i in item.get('issues') or []:
        if not isinstance(i, dict):
            continue
        text = '• ' + issue_text(i)
        lines.append((text, 'body', RED if i.get('kind') not in SOFT_ISSUES else GOLD))
    ev = [e for e in item.get('evidence') or [] if isinstance(e, dict) and e.get('photo')]
    where = ', '.join(str(e['photo']) + (' — с края кадра' if e.get('partial') else '') for e in ev)
    if where:
        lines.append(('Где: ' + where, 'small', MUTED))
    elif not photo_found:
        lines.append(('Фотография не указана или не найдена', 'body', RED))
    return lines


def wrap(draw, text, f, max_w):
    """Перенос строк по пиксельной ширине (длинные слова режутся)."""
    lines, cur = [], ''
    for word in str(text).split():
        piece = (cur + ' ' + word).strip()
        if draw.textlength(piece, font=f) <= max_w:
            cur = piece
            continue
        if cur:
            lines.append(cur)
        while draw.textlength(word, font=f) > max_w and len(word) > 1:   # очень длинное слово
            k = len(word)
            while k > 1 and draw.textlength(word[:k], font=f) > max_w:
                k -= 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    if cur:
        lines.append(cur)
    return lines


# --- отрисовка -------------------------------------------------------------------

def _box(draw, rect, color, width, label=None, f=None):
    x0, y0, x1, y1 = rect
    draw.rectangle([x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)], outline=color, width=width)
    if label and f:
        tw, th = draw.textlength(label, font=f), f.size + 8
        lx, ly = x0, max(0, y0 - th)
        draw.rounded_rectangle([lx, ly, lx + tw + 12, ly + th], radius=5, fill=color)
        draw.text((lx + 6, ly + 4), label, fill=(20, 20, 20), font=f)


def render_card(photo_path, item, max_side=1100, number=None):
    """Карточка-пояснение для одной позиции → PIL.Image."""
    W = max(600, int(max_side))
    pad, gap = max(10, W // 70), max(8, W // 100)
    f_title, f_body, f_small = font(W * 0.031, True), font(W * 0.026), font(W * 0.023)
    img = load_image(photo_path) if photo_path and Image else None
    iw, ih = img.size if img else (0, 0)
    ev = [e for e in (item.get('evidence') or []) if isinstance(e, dict)]
    ev0 = next((e for e in ev if valid_bbox(e.get('bbox')) or valid_bbox(e.get('price_bbox'))), ev[0] if ev else {})
    issues = [i for i in (item.get('issues') or []) if isinstance(i, dict)]
    item_b, price_b = valid_bbox(ev0.get('bbox')), valid_bbox(ev0.get('price_bbox'))
    issue_bs = [valid_bbox(i.get('bbox')) for i in issues]
    issue_bs = [b for b in issue_bs if b]
    all_b = [b for b in [item_b, price_b] + issue_bs if b]

    inner = W - 2 * pad
    ctx_im = zoom_im = None
    ctx_scale = zoom_scale = 0.0
    crop = None
    if img:
        if all_b:   # зона интереса: объединение рамок с запасом
            px = [(b[0] * iw / 1000, b[1] * ih / 1000, b[2] * iw / 1000, b[3] * ih / 1000) for b in all_b]
            m = 0.22 * max(max(p[2] for p in px) - min(p[0] for p in px), max(p[3] for p in px) - min(p[1] for p in px)) + 24
            crop = (max(0, int(min(p[0] for p in px) - m)), max(0, int(min(p[1] for p in px) - m)),
                    min(iw, int(max(p[2] for p in px) + m)), min(ih, int(max(p[3] for p in px) + m)))
            cw, ch = max(1, crop[2] - crop[0]), max(1, crop[3] - crop[1])
            ctx_w = max(80, min(int(inner * 0.38), int(W * 0.34)))
            zoom_scale = min((inner - gap - ctx_w) / cw, W * 0.55 / ch, 4.0)
            zoom_w, zoom_h = max(1, int(cw * zoom_scale)), max(1, int(ch * zoom_scale))
            ctx_h = min(int(ih * ctx_w / iw), zoom_h)
            ctx_im = img.resize((ctx_w, ctx_h), Image.LANCZOS)
            ctx_scale = ctx_w / iw
            zoom_im = img.crop(crop).resize((zoom_w, zoom_h), Image.LANCZOS)
        else:       # рамок нет — только целое фото
            ctx_w = min(inner, int(W * 0.62))
            ctx_h = max(1, int(ih * ctx_w / iw))
            ctx_im = img.resize((ctx_w, ctx_h), Image.LANCZOS)
            ctx_scale = ctx_w / iw

    # подпись
    probe = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    fonts = {'title': f_title, 'body': f_body, 'small': f_small}
    text_w = inner - 12
    wrapped = []   # (строка, шрифт, цвет)
    for text, role, color in caption_lines(item, number, bool(img)):
        f = fonts[role]
        for k, line in enumerate(wrap(probe, text, f, text_w)):
            wrapped.append((line, f, color))
    line_h = lambda f: int(f.size * 1.45)
    caption_h = sum(line_h(f) for _, f, _ in wrapped) + 16
    panels_h = max(x.size[1] for x in (ctx_im, zoom_im) if x) if (ctx_im or zoom_im) else 0
    total_h = pad + panels_h + (gap if panels_h else 0) + caption_h + pad
    canvas = Image.new('RGB', (W, total_h), BG)
    draw = ImageDraw.Draw(canvas)

    y = pad
    if ctx_im:
        canvas.paste(ctx_im, (pad, y))
        for e in ev:      # все упоминания этой позиции на фото
            b = valid_bbox(e.get('bbox'))
            if b:
                _box(draw, [pad + b[0] * iw * ctx_scale / 1000, y + b[1] * ih * ctx_scale / 1000,
                            pad + b[2] * iw * ctx_scale / 1000, y + b[3] * ih * ctx_scale / 1000], YELLOW, 3)
        if crop:          # где взят увеличенный фрагмент
            _box(draw, [pad + crop[0] * ctx_scale, y + crop[1] * ctx_scale,
                        pad + crop[2] * ctx_scale, y + crop[3] * ctx_scale], (255, 255, 255), 2)
    if zoom_im:
        zx = pad + (ctx_im.size[0] if ctx_im else 0) + gap
        canvas.paste(zoom_im, (zx, y))
        overlay = Image.new('RGBA', zoom_im.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for b in issue_bs:   # проблемные места — красная заливка + рамка
            r = [(b[0] * iw / 1000 - crop[0]) * zoom_scale, (b[1] * ih / 1000 - crop[1]) * zoom_scale,
                 (b[2] * iw / 1000 - crop[0]) * zoom_scale, (b[3] * ih / 1000 - crop[1]) * zoom_scale]
            od.rectangle([zx + r[0], y + r[1], zx + r[2], y + r[3]], fill=RED + (70,))
        canvas.paste(Image.alpha_composite(canvas.crop((zx, y, zx + zoom_im.size[0], y + zoom_im.size[1])).convert('RGBA'), overlay).convert('RGB'), (zx, y))
        draw = ImageDraw.Draw(canvas)
        if price_b:
            _box(draw, [zx + (price_b[0] * iw / 1000 - crop[0]) * zoom_scale, y + (price_b[1] * ih / 1000 - crop[1]) * zoom_scale,
                        zx + (price_b[2] * iw / 1000 - crop[0]) * zoom_scale, y + (price_b[3] * ih / 1000 - crop[1]) * zoom_scale],
                 BLUE, 4, 'ценник', f_small)
        for b in issue_bs:
            _box(draw, [zx + (b[0] * iw / 1000 - crop[0]) * zoom_scale, y + (b[1] * ih / 1000 - crop[1]) * zoom_scale,
                        zx + (b[2] * iw / 1000 - crop[0]) * zoom_scale, y + (b[3] * ih / 1000 - crop[1]) * zoom_scale],
                 RED, 5, '?', f_small)
        if item_b:
            _box(draw, [zx + (item_b[0] * iw / 1000 - crop[0]) * zoom_scale, y + (item_b[1] * ih / 1000 - crop[1]) * zoom_scale,
                        zx + (item_b[2] * iw / 1000 - crop[0]) * zoom_scale, y + (item_b[3] * ih / 1000 - crop[1]) * zoom_scale],
                 GREEN, 4, 'товар', f_small)
    if panels_h:
        y += panels_h + gap
    draw = ImageDraw.Draw(canvas)
    # легенда
    lx = pad
    for color, label in ((GREEN, 'товар'), (BLUE, 'ценник'), (RED, 'проблемное место'), (YELLOW, 'все упоминания')):
        if (label == 'ценник' and not price_b) or (label == 'товар' and not item_b) or (label == 'проблемное место' and not issue_bs):
            continue
        draw.rectangle([lx, y + 5, lx + 14, y + 19], outline=color, width=3)
        draw.text((lx + 20, y + 2), label, fill=MUTED, font=f_small)
        lx += int(draw.textlength(label, font=f_small)) + 44
    y += line_h(f_small) + 4
    for line, f, color in wrapped:
        draw.text((pad + 4, y), line, fill=color, font=f)
        y += line_h(f)
    return canvas


def is_disputed(it):
    return isinstance(it, dict) and (bool(it.get('issues')) or it.get('confidence', 'high') != 'high')


def render_all(data, photos_dir, out_dir, everything=False, max_side=1100, only=None):
    """Все спорные операции → карточки в out_dir; вернуть список путей."""
    if Image is None:
        raise SystemExit('нужен Pillow: uv run --with pillow scripts/catalog_annotate.py …')
    items = [it for it in (data.get('items') or []) if isinstance(it, dict)]
    picked = [(n, it) for n, it in enumerate(items, 1)
              if (everything or (is_disputed(it) and it.get('op') != 'remove')) and (not only or n in only)]
    d = os.path.expanduser(out_dir)
    if not os.path.isdir(d):
        os.makedirs(d)
    out = []
    for k, (n, it) in enumerate(picked, 1):
        ev = next((e for e in it.get('evidence') or [] if isinstance(e, dict) and e.get('photo')), {})
        path = find_photo(ev.get('photo'), photos_dir) if ev.get('photo') else None
        slug = ''.join(ch if ch.isalnum() else '-' for ch in str(it.get('name') or it.get('id') or 'item').lower())[:40].strip('-') or 'item'
        out_path = os.path.join(d, 'dispute-%02d-%s.jpg' % (k, slug))
        render_card(path, it, max_side, number=n).save(out_path, 'JPEG', quality=86)
        out.append(out_path)
    return out


def main():
    ap = argparse.ArgumentParser(description='Картинки-пояснения спорных мест')
    ap.add_argument('data', help='update-proposal.json или extracted.json')
    ap.add_argument('photos', help='папка с исходными фото')
    ap.add_argument('-o', '--out', default='work/disputes', help='куда писать карточки')
    ap.add_argument('--all', action='store_true', help='рисовать все операции, не только спорные')
    ap.add_argument('--max-side', type=int, default=1100, help='ширина карточки в пикселях')
    ap.add_argument('--only', default=None, help='только эти номера операций (через запятую)')
    args = ap.parse_args()
    try:
        with open(args.data, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit('ОШИБКА: не удалось прочитать %s: %s' % (args.data, e))
    only = {int(x) for x in args.only.split(',') if x.strip().isdigit()} if args.only else None
    paths = render_all(data, args.photos, args.out, args.all, args.max_side, only)
    print('Карточек: %d → %s' % (len(paths), args.out))
    for p in paths:
        print('  ' + p)


if __name__ == '__main__':
    main()
