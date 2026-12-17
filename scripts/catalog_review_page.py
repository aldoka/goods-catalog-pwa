#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Страница проверки глазами: карточки «товар + ценник» по полкам для предложения.

Использование:
  uv run --with pillow python -I scripts/catalog_review_page.py \
      [--proposal work/update-proposal.json] [--snapshot work/catalog-snapshot.json] \
      [--photos raw-input] [--tags work/tags] [--items work] [-o work/review]

Владелец согласовывает прогон по картинкам, а не по текстовой сводке: для каждой операции
предложения с координатами (evidence.bbox — товар, evidence.price_bbox — ценник; доли
0–1000 от кадра) скрипт вырезает из исходного фото контекст (товар, ценник и соседи),
этикетку и увеличенный ценник, рисует рамки, собирает обзор каждого фото с рамками
позиций и пишет <out>/index.html и папку <out>/crops/ (открывается прямо с диска или
с любого локального сервера; сеть не нужна). Порядок карточек — фото за фото, внутри
фото — полка за полкой слева направо.

На странице владелец отмечает «верно / ошибка / поправить» и выгружает
update-proposal.reviewed.json (обновлённые галочки и правки) — его применяют как обычное
предложение ровно по галочкам. Решения хранятся в браузере под контрольной суммой
предложения: после пересборки предложения страницу собирают заново.

Рамка ценника уточняется по детектору (work/tags/<фото>/tags.json), если центр найденной
рамки лежит в price_bbox; поля ценника — доли ширины рамки цены, как в photo_tags.py.
Мелкая строка ценника берётся из read.json и показывается, только если прочитанная
читателем цена совпала с ценой позиции; цена локального распознавателя (photo_ocr.py,
ocr.json) показывается у ценника как второе машинное чтение — совпало с ценой позиции
или нет. Шаблон страницы — catalog_review_page.html рядом со скриптом. Если Pillow
нет — запускается через uv run --with pillow.
"""
import argparse
import functools
import hashlib
import json
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

GREEN, BLUE, RED, INK = (76, 195, 138), (88, 166, 255), (255, 92, 92), (16, 22, 34)
PAD = (0.45, 0.12, 0.12)   # поля ценника: сверху, по бокам, снизу — доли ширины рамки цены
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.heif', '.tif', '.tiff')
BAND_GAP = 70              # ценники одной рейки: центры различаются меньше чем на столько долей
TEMPLATE = 'catalog_review_page.html'


def font(size):
    try:
        return ImageFont.truetype(FONT, max(10, int(size)))
    except Exception:  # pragma: no cover
        return ImageFont.load_default(size=max(10, int(size)))


@functools.lru_cache(maxsize=3)
def load_photo(path):
    return ImageOps.exif_transpose(Image.open(path)).convert('RGB')


class Crops:
    """Картинки страницы — файлы в <out>/crops/, в данных только относительные пути."""

    def __init__(self, root):
        self.dir = os.path.join(root, 'crops')
        self.n = 0

    def add(self, img, name, quality):
        if not os.path.isdir(self.dir):
            os.makedirs(self.dir)
        self.n += 1
        img.save(os.path.join(self.dir, name + '.jpg'), 'JPEG', quality=quality, optimize=True)
        return 'crops/%s.jpg' % name


def base_name(photo):
    return os.path.splitext(os.path.basename(photo))[0].lower()


def to_px(bbox, size):
    w, h = size
    return (bbox[0] * w / 1000.0, bbox[1] * h / 1000.0, bbox[2] * w / 1000.0, bbox[3] * h / 1000.0)


def to_units(rect, size):
    w, h = size
    return [round(rect[0] * 1000.0 / w, 1), round(rect[1] * 1000.0 / h, 1),
            round(rect[2] * 1000.0 / w, 1), round(rect[3] * 1000.0 / h, 1)]


def valid(bbox):
    return (isinstance(bbox, (list, tuple)) and len(bbox) == 4
            and all(isinstance(v, (int, float)) for v in bbox) and bbox[2] > bbox[0] and bbox[3] > bbox[1])


def center(bbox):
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def iou(a, b):
    ix, iy = max(0.0, min(a[2], b[2]) - max(a[0], b[0])), max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / area if area > 0 else 0.0


def union(*rects):
    r = [x for x in rects if x]
    return (min(x[0] for x in r), min(x[1] for x in r), max(x[2] for x in r), max(x[3] for x in r))


class Source:
    """Исходные фото и то, что нашли по ним photo_tags.py (рамки ценников), photo_ocr.py (цены OCR)
    и дешёвый читатель (read.json — мелкая строка)."""

    def __init__(self, photos_dir, tags_dir):
        self.paths = {}
        if photos_dir and os.path.isdir(photos_dir):
            for f in sorted(os.listdir(photos_dir)):
                b, ext = os.path.splitext(f)
                if ext.lower() in IMG_EXT:
                    self.paths[b.lower()] = os.path.join(photos_dir, f)
        self.tags, self.reads, self.ocr = {}, {}, {}
        if tags_dir and os.path.isdir(tags_dir):
            for base in sorted(os.listdir(tags_dir)):
                d = os.path.join(tags_dir, base)
                tj, rj, oj = os.path.join(d, 'tags.json'), os.path.join(d, 'read.json'), os.path.join(d, 'ocr.json')
                if not os.path.isfile(tj):
                    continue
                try:
                    tags = json.load(open(tj, encoding='utf-8')).get('tags') or []
                    self.tags[base.lower()] = [(t.get('id'), t.get('bbox')) for t in tags if valid(t.get('bbox'))]
                    if os.path.isfile(rj):
                        rows = json.load(open(rj, encoding='utf-8'))
                        self.reads[base.lower()] = {str(x.get('id')): (x.get('price'), x.get('line')) for x in rows if isinstance(x, dict)}
                    if os.path.isfile(oj):
                        rows = json.load(open(oj, encoding='utf-8')).get('tags') or []
                        self.ocr[base.lower()] = {str(x.get('id')): (x.get('status'), x.get('price'), x.get('price_raw'))
                                                  for x in rows if isinstance(x, dict)}
                except (OSError, ValueError, AttributeError):
                    continue

    def path(self, photo):
        return self.paths.get(base_name(photo))

    def snap(self, base, price_bbox):
        """(id, рамка) ценника детектора с центром внутри price_bbox (запас 25 %), иначе None."""
        x0, y0, x1, y1 = price_bbox
        w, h = x1 - x0, y1 - y0
        lo_x, hi_x, lo_y, hi_y = x0 - 0.25 * w, x1 + 0.25 * w, y0 - 0.25 * h, y1 + 0.25 * h
        best, best_score = None, 0.0
        for tag_id, b in self.tags.get(base, []):
            cx, cy = center(b)
            if lo_x <= cx <= hi_x and lo_y <= cy <= hi_y:
                score = iou(b, price_bbox)
                if score > best_score:
                    best, best_score = (tag_id, b), score
        return best

    def line(self, base, tag_id, price):
        """Мелкая строка ценника из чтения — только если прочитанная цена совпала с ценой позиции."""
        read = self.reads.get(base, {}).get(str(tag_id))
        if read and read[1] and price is not None and read[0] == price:
            return read[1]
        return None


def full_tag(rect):
    """Рамка цены → весь ценник (строка артикула сверху, мелкая строка, цена)."""
    w = rect[2] - rect[0]
    return (rect[0] - PAD[1] * w, rect[1] - PAD[0] * w, rect[2] + PAD[1] * w, rect[3] + PAD[2] * w)


def inside(rect, size):
    """Сдвинуть прямоугольник внутрь кадра, сохранив размер (шире кадра — обрезать)."""
    W, H = size
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w >= W:
        x0, x1 = 0.0, float(W)
    else:
        if x0 < 0:
            x1 -= x0
            x0 = 0.0
        if x1 > W:
            x0 -= x1 - W
            x1 = float(W)
    if h >= H:
        y0, y1 = 0.0, float(H)
    else:
        if y0 < 0:
            y1 -= y0
            y0 = 0.0
        if y1 > H:
            y0 -= y1 - H
            y1 = float(H)
    return (x0, y0, x1, y1)


def px_box(rect):
    return tuple(int(round(v)) for v in rect)


def scale_rect(rect, s, dx=0.0, dy=0.0):
    return (rect[0] * s - dx, rect[1] * s - dy, rect[2] * s - dx, rect[3] * s - dy)


def label_box(draw, size, rect, text, color, f):
    """Плашка с подписью у левого верхнего угла рамки (или под рамкой, если сверху нет места)."""
    tw, th = draw.textbbox((0, 0), text, font=f)[2:]
    w, h = tw + 10, th + 8
    x, y = rect[0], rect[1] - h
    if y < 0:
        y = rect[1] + 2
    x = max(0.0, min(x, size[0] - w))
    draw.rectangle([x, y, x + w, y + h], fill=color)
    draw.text((x + 5, y + 3), text, fill=INK, font=f)


def context_crop(img, prod, tag, issues, out_w=560):
    """Товар, ценник и соседи; рамки: зелёная — товар, синяя — ценник, красная — проблемное место."""
    size = img.size
    base = union(prod, tag)
    bw, bh = base[2] - base[0], base[3] - base[1]
    region = inside((base[0] - 0.9 * bw, base[1] - 0.12 * bh, base[2] + 0.9 * bw, base[3] + 0.25 * bh), size)
    crop = img.crop(px_box(region))
    s = min(1.5, out_w / float(crop.size[0]))
    if abs(s - 1.0) <= 0.01:
        s = 1.0
    else:
        crop = crop.resize((max(1, int(crop.size[0] * s)), max(1, int(crop.size[1] * s))), Image.LANCZOS)
    draw, f, lw = ImageDraw.Draw(crop), font(max(12, crop.size[0] * 0.027)), max(2, int(crop.size[0] / 220))
    dx, dy = region[0] * s, region[1] * s
    for b in issues:
        r = scale_rect(b, s, dx, dy)
        draw.rectangle(r, outline=RED, width=lw)
        label_box(draw, crop.size, r, '?', RED, f)
    for rect, color, text in ((tag, BLUE, 'ценник'), (prod, GREEN, 'товар')):
        if not rect:
            continue
        r = scale_rect(rect, s, dx, dy)
        draw.rectangle(r, outline=color, width=lw)
        label_box(draw, crop.size, r, text, color, f)
    return crop, region, s


def thumb_pos(crop_size, region, s, *rects):
    """object-position для квадратного превью (object-fit: cover): окно центрируется на товаре с ценником."""
    cw, ch = crop_size
    base = union(*rects)
    cx = ((base[0] + base[2]) / 2.0 - region[0]) * s
    cy = ((base[1] + base[3]) / 2.0 - region[1]) * s
    if cw >= ch:          # широкая картинка: обрезаются бока
        return '%d%% 50%%' % round(100.0 * min(max(cx - ch / 2.0, 0.0), cw - ch) / max(1.0, cw - ch))
    return '50%% %d%%' % round(100.0 * min(max(cy - cw / 2.0, 0.0), ch - cw) / max(1.0, ch - cw))


def product_crop(img, prod, max_side=420):
    w, h = prod[2] - prod[0], prod[3] - prod[1]
    crop = img.crop(px_box(inside((prod[0] - 0.08 * w, prod[1] - 0.08 * h, prod[2] + 0.08 * w, prod[3] + 0.08 * h), img.size)))
    s = min(2.0, max_side / float(max(crop.size)))
    if abs(s - 1.0) > 0.01:
        crop = crop.resize((max(1, int(crop.size[0] * s)), max(1, int(crop.size[1] * s))), Image.LANCZOS)
    return crop


def tag_crop(img, tag, max_w=640):
    """Весь ценник с полями, увеличенный и с подчёркиванием контраста."""
    w = tag[2] - tag[0]
    crop = img.crop(px_box(inside((tag[0] - 0.15 * w, tag[1] - 0.15 * w, tag[2] + 0.15 * w, tag[3] + 0.15 * w), img.size)))
    s = min(3.0, max_w / float(crop.size[0]))
    crop = crop.resize((max(1, int(crop.size[0] * s)), max(1, int(crop.size[1] * s))), Image.LANCZOS)
    return crop.filter(ImageFilter.UnsharpMask(radius=2, percent=70, threshold=2))


def overview(img, boxes, width=1500):
    """Всё фото с рамками товаров (номера позиций накладывает страница — они же кнопки)."""
    W, H = img.size
    out = img.resize((width, max(1, int(width * H / float(W)))), Image.LANCZOS)
    draw = ImageDraw.Draw(out)
    for n, rect in boxes:
        draw.rectangle(scale_rect(rect, width / float(W)), outline=GREEN, width=2)
    return out


def short_title(note):
    """«стеллаж WHISKEY (стена): верхняя полка — …» → «стеллаж WHISKEY (стена)»."""
    text = (note or '').strip()
    for sep in (';', ' — ', ':', '. '):
        k = text.find(sep)
        if k >= 12:
            text = text[:k]
    return text[:80]


def shelf_split(rows):
    """rows: [(n, y, x)] → {n: № полки} сверху вниз; полка — ценники одной рейки."""
    bands, cur = [], None
    for n, y, x in sorted(rows, key=lambda t: (t[1], t[2])):
        if cur is None or y - cur[0] > BAND_GAP:
            cur = [y, []]
            bands.append(cur)
        cur[1].append(n)
    out = {}
    for k, band in enumerate(bands, 1):
        for n in band[1]:
            out[n] = k
    return out


def item_row(n, it, old):
    row = {
        'n': n, 'op': it.get('op'), 'id': it.get('id'), 'name': it.get('name'), 'volume': it.get('volume'),
        'category': it.get('category'), 'price': it.get('price'), 'old_price': it.get('old_price'),
        'code': it.get('code'), 'confidence': it.get('confidence', 'high'), 'accept': it.get('accept'),
        'note': it.get('note'), 'reason': it.get('reason'),
        'issues': [{'kind': x.get('kind'), 'note': x.get('note'), 'alternatives': x.get('alternatives') or [],
                    'bbox': list(x['bbox']) if valid(x.get('bbox')) else None}
                   for x in (it.get('issues') or []) if isinstance(x, dict)],
        'ev': [],
    }
    o = old.get(it.get('id'))
    if o:
        row['old'] = {k: o.get(k) for k in ('name', 'price', 'volume', 'code', 'img')}
    return row


EDGE = 25              # рамка ближе чем EDGE промилле к краю кадра — товар срезан (как в extracted_merge.py)


def near_edge(bbox):
    """Рамка товара у края кадра — товар срезан (partial), даже если флаг не выставлен."""
    return valid(bbox) and (bbox[0] <= EDGE or bbox[2] >= 1000 - EDGE or bbox[1] <= EDGE or bbox[3] >= 1000 - EDGE)


def best_first(evidence):
    """Кадры позиции в порядке «лучший первым»: целый вид с ценником, затем целые, срезанные краем — в конце."""
    ev = [e for e in (evidence or []) if isinstance(e, dict)]
    ev.sort(key=lambda e: (bool(e.get('partial')) or near_edge(e.get('bbox')), not valid(e.get('price_bbox'))))
    return ev


def build(args):
    with open(args.proposal, 'rb') as fh:
        raw = fh.read()
    prop = json.loads(raw.decode('utf-8'))
    snap = {}
    if args.snapshot and os.path.isfile(args.snapshot):
        with open(args.snapshot, encoding='utf-8') as fh:
            snap = json.load(fh)
    old = {p['id']: p for p in snap.get('products', []) if isinstance(p, dict)}
    cats = {c['id']: c.get('name', c['id']) for c in snap.get('categories', []) if isinstance(c, dict)}
    src = Source(args.photos, args.tags)
    items = [it for it in (prop.get('items') or []) if isinstance(it, dict)]
    out_dir = os.path.abspath(args.out)
    crops = Crops(out_dir)
    if os.path.isdir(crops.dir):          # страница пересобирается целиком — прежние фрагменты не нужны
        for f in os.listdir(crops.dir):
            if f.endswith('.jpg'):
                os.remove(os.path.join(crops.dir, f))

    photos, rows, stat = {}, [], {'ev': 0, 'tag': 0, 'snapped': 0, 'line': 0, 'ocr': 0, 'ocr_same': 0, 'nophoto': 0}
    for n, it in enumerate(items, 1):
        row = item_row(n, it, old)
        for e in best_first(it.get('evidence')):
            if not e.get('photo'):
                continue
            base, path = base_name(e['photo']), src.path(e['photo'])
            if not path:
                stat['nophoto'] += 1
                continue
            img = load_photo(path)
            size = img.size
            ph = photos.setdefault(base, {'base': base, 'path': path, 'boxes': [], 'rows': []})
            prod = to_px(e['bbox'], size) if valid(e.get('bbox')) else None
            tag, line, ocr = None, None, None
            if valid(e.get('price_bbox')):
                rect = to_px(e['price_bbox'], size)
                hit = src.snap(base, e['price_bbox'])
                if hit:
                    rect, stat['snapped'] = to_px(hit[1], size), stat['snapped'] + 1
                    line = src.line(base, hit[0], it.get('price'))
                    stat['line'] += bool(line)
                    o = src.ocr.get(base, {}).get(str(hit[0]))       # цена локального распознавателя по этой же рамке
                    if o and o[0] in ('ok', 'partial'):
                        ocr = {'status': o[0], 'price': o[1], 'raw': o[2]}
                        if o[0] == 'ok':                              # у правки без поля price сверяемся с ценой каталога
                            eff = it.get('price') if it.get('price') not in (None, '') else row.get('old', {}).get('price')
                            stat['ocr'] += 1
                            stat['ocr_same'] += eff is not None and o[1] == eff
                tag, stat['tag'] = full_tag(rect), stat['tag'] + 1
            ctx, region, s = context_crop(img, prod, tag, [to_px(x['bbox'], size) for x in row['issues'] if x['bbox']])
            k = len(row['ev'])
            row['ev'].append({'photo': base, 'partial': bool(e.get('partial')) or near_edge(e.get('bbox')), 'ctx': crops.add(ctx, 'ctx-%d-%d' % (n, k), 70),
                              'pos': thumb_pos(ctx.size, region, s, prod, tag), 'region': to_units(region, size),
                              'prod': crops.add(product_crop(img, prod), 'prod-%d-%d' % (n, k), 76) if prod else None,
                              'tag': crops.add(tag_crop(img, tag), 'tag-%d-%d' % (n, k), 80) if tag else None,
                              'line': line, 'ocr': ocr})
            anchor = prod or tag
            ph['boxes'].append((n, anchor))
            cx, cy = center(anchor)
            key_y = center(tag)[1] if tag else anchor[3]
            ph['rows'].append((n, key_y * 1000.0 / size[1], cx * 1000.0 / size[0]))
            stat['ev'] += 1
        rows.append(row)

    photos_out = []
    for i, base in enumerate(sorted(photos)):
        ph = photos[base]
        img = load_photo(ph['path'])
        W, H = img.size
        over = overview(img, ph['boxes'])
        mini = img.resize((200, max(1, int(200 * H / float(W)))), Image.LANCZOS)
        sx, sy = over.size[0] / float(W), over.size[1] / float(H)
        x_of = {n: x for n, y, x in ph['rows']}
        shelves = shelf_split(ph['rows'])
        photo_rows = sorted((r for r in rows if r['ev'] and r['ev'][0]['photo'] == base),
                            key=lambda r: (shelves.get(r['n'], 99), x_of.get(r['n'], 0.0)))
        shelf_list = []
        for r in photo_rows:
            k = shelves.get(r['n'], 1)
            if not shelf_list or shelf_list[-1]['k'] != k:
                shelf_list.append({'k': k, 'items': []})
            shelf_list[-1]['items'].append(r['n'])
        note = ''
        note_file = os.path.join(args.items, 'items-' + base.upper() + '.json')
        if os.path.isfile(note_file):
            try:
                with open(note_file, encoding='utf-8') as fh:
                    regions = json.load(fh).get('regions') or []
                note = next((x.get('note', '') for x in regions if x.get('kind') == 'main'),
                            regions[0].get('note', '') if regions else '')
            except (OSError, ValueError, AttributeError):
                note = ''
        photos_out.append({
            'i': i, 'base': base.upper(), 'title': short_title(note), 'note': note,
            'overview': crops.add(over, 'ov-%s' % base, 70), 'mini': crops.add(mini, 'mini-%s' % base, 72),
            'hot': [{'n': n, 'x': r[0] * sx / over.size[0] * 100.0, 'y': r[1] * sy / over.size[1] * 100.0,
                     'w': (r[2] - r[0]) * sx / over.size[0] * 100.0, 'h': (r[3] - r[1]) * sy / over.size[1] * 100.0}
                    for n, r in ph['boxes']],
            'shelves': shelf_list, 'all': [n for sh in shelf_list for n in sh['items']],
        })

    order = [n for ph in photos_out for sh in ph['shelves'] for n in sh['items']]
    placed = set(order)
    order += [r['n'] for r in rows if r['n'] not in placed]
    data = {
        'key': hashlib.sha1(raw).hexdigest()[:12], 'created': prop.get('created'), 'note': prop.get('note'),
        'source': prop.get('source'), 'coverage': prop.get('coverage'), 'summary': prop.get('summary'),
        'cats': cats, 'photos': photos_out, 'items': rows, 'order': order, 'proposal': prop,
    }
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), TEMPLATE), encoding='utf-8') as fh:
        tpl = fh.read()
    blob = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    out_path = os.path.join(out_dir, 'index.html')
    with open(out_path, 'w', encoding='utf-8') as fh:
        fh.write(tpl.replace('__DATA__', blob))
    files = os.listdir(crops.dir) if os.path.isdir(crops.dir) else []
    total = sum(os.path.getsize(os.path.join(crops.dir, f)) for f in files) / 1048576.0
    print('позиций %d, фрагментов %d (с ценником %d, рамка уточнена детектором %d, мелкая строка подтверждена ценой %d; OCR ok %d — совпадает с ценой позиции %d), фото %d, без файла фото %d' %
          (len(rows), stat['ev'], stat['tag'], stat['snapped'], stat['line'], stat['ocr'], stat['ocr_same'], len(photos_out), stat['nophoto']))
    print('%s (%.0f КБ) + %s (%d файлов, %.1f МБ)' % (out_path, os.path.getsize(out_path) / 1024.0, crops.dir, crops.n, total))


def main(argv=None):
    ap = argparse.ArgumentParser(description='Страница проверки глазами для update-proposal.json')
    ap.add_argument('--proposal', default='work/update-proposal.json', help='предложение (evidence.bbox, evidence.price_bbox — доли 0–1000)')
    ap.add_argument('--snapshot', default='work/catalog-snapshot.json', help='снимок каталога: прежние значения в правках')
    ap.add_argument('--photos', default='raw-input', help='папка с исходными фото')
    ap.add_argument('--tags', default='work/tags', help='вывод photo_tags.py: рамки ценников (tags.json) и чтение (read.json)')
    ap.add_argument('--items', default='work', help='папка с items-<фото>.json (описание стеллажа в заголовке раздела)')
    ap.add_argument('-o', '--out', default='work/review', help='куда писать index.html и crops/')
    build(ap.parse_args(argv))


if __name__ == '__main__':
    main()
