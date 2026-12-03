#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг OCR ценников: крупные строки цен читаются с кадра локальным OCR (RapidOCR + onnxruntime,
процессор, 0 токенов) — после photo_tags.py и перед дешёвым читателем. Тот же скрипт собирает таблицу
ценников для задания сопоставления (--table) и проверяет файл позиций сабагента (--check).

Использование:
  uv run --python 3.12 --with rapidocr --with onnxruntime --with pillow python -I scripts/photo_ocr.py \
      raw-input [фото… | папка] [-o work/tags] [--scale 0.5] [--crop-scale 3]
  python3 -I scripts/photo_ocr.py --table work/tags/IMG_0289 [work/tags/IMG_0290 …]
  python3 -I scripts/photo_ocr.py --check work/items-IMG_0289.json [-o work/tags]

Шаг OCR (фото и папка work/tags/<фото>/ после photo_tags.py) пишет в ту же папку:
  ocr.json        по каждой рамке: id, source (detector+ocr | ocr), status (ok | partial | no_price),
                  price, price_raw, score, bbox строки цены в долях 0–1000; сводка по фото;
  tags.json       добавлены рамки ценников, найденных только OCR: source "ocr", id после рамок детектора,
                  те же поля, что у рамок детектора (id, bbox, quad, angle, score, source, cx); повторный
                  запуск заменяет их, а не дублирует;
  tag-NN.jpg      кропы рамок только-OCR из исходника — с теми же полями, что у рамок детектора;
  strip-r*.jpg,   перерисованы: рамка с ценой — номер и цена («9 · 27,00»), рамка с ценой, которую OCR
  overview.jpg    не собрал, — «6 · ?», рамка без цены — бледная, без номера.
В read.json скрипт не пишет.

Статус рамки:
  ok        число прочитано целиком (1–3 цифры, разделитель, две цифры) и за ним идёт обозначение валюты
            (EUR целиком, его обрезок или искажение: «27,00 EUR», «16.50 EUR», «49,50 E»), цена больше нуля;
  partial   есть число или «EUR», но строка не сошлась: «0 EUR» и «EUR» (срезан краем), «,00 EUR»,
            «5,.60 EUR», «12,00» — цену даёт читатель;
  no_price  ничего похожего на цену (обычно надпись на этикетке) — читателю не передаётся.

Как: весь кадр в масштабе --scale уходит в OCR один раз; строка цены относится к рамке детектора, если её
центр попадает внутрь рамки (из вложенных рамок — самая маленькая). Строка без рамки становится новой рамкой
source "ocr": строка цены расширяется до рамки, похожей на рамку детектора (FRAME_PAD — отступы рамок детектора
от строки цены, пошире медианных: у пропущенных ценников цена обычно мельче). Ориентация фото — как в photo_tags.py (EXIF).

Нет rapidocr или onnxruntime — спокойное сообщение и код 2: конвейер идёт без шага OCR (читатель получает
все кропы, цену даёт read.json, сопоставление — по полосам без цен).
Файлы читаются только по путям-аргументам, ничего не исполняется из папки с фото.
"""
import argparse
import json
import logging
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import photo_exif  # noqa: E402
import photo_tags as pt  # noqa: E402

OK, PARTIAL, NO_PRICE = 'ok', 'partial', 'no_price'
SRC_DET, SRC_OCR = 'detector', 'ocr'
PRICE_NUM = re.compile(r'(?<![\d.,:;])(\d{1,3})\s*[.,;:]\s*(\d{2})(?![.,:;]?\d|\s+\d{4}\b)')  # не дата и не часть числа
CURRENCY = re.compile(r'^\s*[|]?\s*[EF][A-Z]{0,2}[.,]?\s*$')
EUR = re.compile(r'(?<![A-Za-z])EUR(?![A-Za-z])')
LETTER = re.compile(r'[^\W\d_]', re.UNICODE)
FRAME_PAD = (0.30, 0.45, 0.38, 1.0)   # рамка только-OCR вокруг строки цены: влево и вправо в долях её длины, вверх и вниз (от краёв строки) — высоты
NOMINAL_AR = 4.3                      # длина строки «NN,NN EUR» в высотах её цифр, если на фото нет ни одной строки ok
MATCH_TOL = 8                         # допуск совпадения price_bbox с рамкой ценника, доли 0–1000
ISSUE_CONFLICT, ISSUE_UNCERTAIN = 'price_conflict', 'price_ocr_uncertain'


# ----------------------------------------------------------------------------- разбор строки OCR

def parse_price(text):
    """Строка OCR → {'status', 'price', 'price_raw'}."""
    text = str(text).strip()
    m = PRICE_NUM.search(text)
    if m:
        head = text[:m.start()]
        value = float(m.group(1) + '.' + m.group(2))
        whole = not LETTER.search(head) and not re.search(r'\d\s*$', head)    # не «… 1 250,00»: число целиком
        if value > 0 and whole and CURRENCY.match(text[m.end():]):
            return {'status': OK, 'price': value, 'price_raw': text}
        return {'status': PARTIAL, 'price': None, 'price_raw': text}
    if EUR.search(text):
        return {'status': PARTIAL, 'price': None, 'price_raw': text}
    return {'status': NO_PRICE, 'price': None, 'price_raw': ''}


def make_engine():
    """Движок OCR по умолчанию (PP-OCRv6 small). Журнал INFO движка в вывод скрипта не нужен."""
    logging.disable(logging.CRITICAL)
    from rapidocr import RapidOCR
    return RapidOCR()


def ocr_lines(engine, img):
    """Ответ движка по изображению (BGR) → [{'t', 's', 'box'=[[x, y]×4] в px этого изображения}]."""
    r = engine(img)
    if isinstance(r, tuple):                      # старый интерфейс: (список [[box, text, score]], время)
        r = r[0]
        if r is None:
            return []
        return [{'t': str(t), 's': float(s), 'box': [[float(q[0]), float(q[1])] for q in b]} for b, t, s in r]
    txts, scores, boxes = getattr(r, 'txts', None), getattr(r, 'scores', None), getattr(r, 'boxes', None)
    if txts is None or boxes is None:
        return []
    return [{'t': str(t), 's': float(s), 'box': [[float(q[0]), float(q[1])] for q in b]}
            for t, s, b in zip(txts, scores if scores is not None else [1.0] * len(txts), boxes)]


def frame_axes(q):
    """Точки четырёхугольника строки → (центр, орт вдоль строки, орт поперёк — вниз, длина, высота) или None."""
    q = list(q)
    ux, uy = q[1][0] - q[0][0], q[1][1] - q[0][1]
    ln = math.hypot(ux, uy)
    if ln == 0:
        return None
    ux, uy = ux / ln, uy / ln
    if ux < 0:                                   # точки идут не слева направо — сдвиг на две вершины
        q = [q[2], q[3], q[0], q[1]]
        ux, uy = -ux, -uy
    vx, vy = q[3][0] - q[0][0], q[3][1] - q[0][1]
    ht = math.hypot(vx, vy)
    if ht == 0 or abs(ux * vx + uy * vy) / ht > 0.35:   # второй стороны нет или она не перпендикулярна строке
        vx, vy, ht = -uy, ux, ln / NOMINAL_AR
    c = [sum(p[0] for p in q) / 4.0, sum(p[1] for p in q) / 4.0]
    return c, (ux, uy), (vx / ht, vy / ht), ln, ht


def price_lines(lines):
    """Строки OCR со статусом ok/partial, с осями четырёхугольника (px копии)."""
    out = []
    for ln in lines:
        rec = parse_price(ln['t'])
        if rec['status'] == NO_PRICE:
            continue
        ax = frame_axes(ln['box'])
        if ax is None:
            continue
        c, u, v, length, height = ax
        out.append(dict(rec, score=ln['s'], box=ln['box'], cx=c[0], cy=c[1], length=length, height=height))
    return out


def nominal_ar(plines):
    """Длина строки «NN,NN EUR» в высотах её цифр — медиана строк ok этого фото."""
    ratios = sorted(l['length'] / l['height'] for l in plines if l['status'] == OK)
    return ratios[len(ratios) // 2] if ratios else NOMINAL_AR


# ----------------------------------------------------------------------------- рамки

def point_inside(tag, x, y):
    """Точка (доли 0–1000) внутри рамки: по четырёхугольнику (считается выпуклым), без него — по bbox."""
    q = tag.get('quad')
    if isinstance(q, list) and len(q) == 4:
        cr = []
        for i in range(4):
            (ax, ay), (bx, by) = q[i], q[(i + 1) % 4]
            cr.append((bx - ax) * (y - ay) - (by - ay) * (x - ax))
        if any(cr):
            return all(c >= 0 for c in cr) or all(c <= 0 for c in cr)
    b = tag['bbox']
    return b[0] <= x <= b[2] and b[1] <= y <= b[3]


def record(tid, source, line, size):
    """Запись ocr.json по рамке; bbox — строка цены в долях 0–1000 (или None)."""
    w, h = size
    xs = [p[0] for p in line['box']]
    ys = [p[1] for p in line['box']]
    return {'id': tid, 'source': source, 'status': line['status'], 'price': line['price'],
            'price_raw': line['price_raw'], 'score': round(float(line['score']), 3),
            'bbox': [int(round(max(0.0, min(1000.0, v)))) for v in
                     (min(xs) / w * 1000.0, min(ys) / h * 1000.0, max(xs) / w * 1000.0, max(ys) / h * 1000.0)]}


def assign(plines, det_tags, size):
    """Разнести строки цены по рамкам детектора: строка относится к рамке, внутри которой лежит её центр
    (из вложенных — самая маленькая). plines — px копии, det_tags — доли 0–1000, size — (w, h) копии.
    → ({id рамки: запись или None}, строки без рамки, число повторных строк одной рамки)."""
    recs = {t['id']: None for t in det_tags}
    orphans, dup = [], 0
    for ln in sorted(plines, key=lambda l: -l['score']):
        cx = ln['cx'] / size[0] * 1000.0
        cy = ln['cy'] / size[1] * 1000.0
        hit = [t for t in det_tags if point_inside(t, cx, cy)]
        if not hit:
            orphans.append(ln)
            continue
        t = min(hit, key=lambda t: (t['bbox'][2] - t['bbox'][0]) * (t['bbox'][3] - t['bbox'][1]))
        if recs[t['id']] is not None:
            dup += 1
            continue
        recs[t['id']] = record(t['id'], 'detector+ocr', ln, size)
    return recs, orphans, dup


def _frame_quad(c, u, v, pad):
    def p(a, b):
        return [c[0] + a * u[0] + b * v[0], c[1] + a * u[1] + b * v[1]]
    left, right, top, bottom = pad
    return [p(-left, -top), p(right, -top), p(right, bottom), p(-left, bottom)]


def ray_len(c, d, size):
    """Расстояние от точки c до границы кадра size = (w, h) по направлению d (px)."""
    best = float('inf')
    for cc, dd, hi in ((c[0], d[0], float(size[0])), (c[1], d[1], float(size[1]))):
        if dd > 1e-9:
            best = min(best, (hi - cc) / dd)
        elif dd < -1e-9:
            best = min(best, -cc / dd)
    return best


def ocr_tag(line, tid, size, ar):
    """Рамка ценника (запись tags.json, доли 0–1000) вокруг строки цены, найденной только OCR: строка
    расширяется отступами FRAME_PAD; для строки partial длина берётся как у строки ok этого фото (OCR мог
    увидеть только обрезок). Каждая сторона рамки обрезается краем кадра. size — (w, h) копии в px."""
    w, h = size
    ax = frame_axes(line['box'])
    if ax is None:
        return None
    c, u, v, length, height = ax
    base = length if line['status'] == OK else height * ar
    pad = [length / 2.0 + FRAME_PAD[0] * base, length / 2.0 + FRAME_PAD[1] * base,
           (0.5 + FRAME_PAD[2]) * height, (0.5 + FRAME_PAD[3]) * height]
    for i, d in enumerate(((-u[0], -u[1]), u, (-v[0], -v[1]), v)):      # сторона рамки не дальше края кадра
        pad[i] = min(pad[i], ray_len(c, d, size))
    quad = _frame_quad(c, u, v, pad)
    while (not all(0 <= x <= w and 0 <= y <= h for x, y in quad)) and min(pad[2], pad[3]) > 0.5 * height:
        pad[2] *= 0.8                                                     # наклонная рамка у края: режем сверху и снизу
        pad[3] *= 0.8
        quad = _frame_quad(c, u, v, pad)
    quad = [[int(round(x * 1000.0 / w)), int(round(y * 1000.0 / h))] for x, y in quad]
    bbox = [max(0, min(1000, min(p[0] for p in quad))), max(0, min(1000, min(p[1] for p in quad))),
            max(0, min(1000, max(p[0] for p in quad))), max(0, min(1000, max(p[1] for p in quad)))]
    return {'id': tid, 'bbox': bbox, 'quad': quad, 'angle': round(math.degrees(math.atan2(u[1], u[0])), 1),
            'score': round(float(line['score']), 3), 'source': SRC_OCR,
            'cx': int(round((bbox[0] + bbox[2]) / 2.0))}


def make_labels(recs):
    """label_of для photo_tags.make_strip / make_overview: рамка с ценой — «id · цена», partial — «id · ?»,
    без цены — None (бледная рамка без подписи)."""
    def label_of(tag):
        r = recs.get(tag['id'])
        if not r or r['status'] == NO_PRICE:
            return None
        return '%d · %s' % (tag['id'], fmt_price(r['price']) if r['status'] == OK else '?')
    return label_of


def fmt_price(p):
    """15.0 → «15,00» — как напечатано на ценнике."""
    return ('%.2f' % p).replace('.', ',')


def load_json(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def process_photo(path, folder, engine, scale=0.5, crop_scale=3.0):
    """Шаг OCR для одного фото → содержимое ocr.json. folder — папка photo_tags.py этого фото: tags.json
    перечитывается (рамки только-OCR от прошлого запуска заменяются), рамкам только-OCR режутся кропы,
    полосы и обзор перерисовываются с ценами."""
    t0 = time.perf_counter()
    doc = load_json(os.path.join(folder, 'tags.json'))
    name = os.path.basename(path)
    orient = photo_exif.orientation(path)
    full = pt.load_full(path, orient)
    ih, iw = full.shape[:2]
    if doc.get('photo') != name or [int(v) for v in doc.get('size') or []] != [iw, ih]:
        raise ValueError('tags.json в %s от другого фото (там %r %r, здесь %s [%d, %d]) — запустите photo_tags.py заново' % (
            folder, doc.get('photo'), doc.get('size'), name, iw, ih))
    old_tags = doc.get('tags') or []
    det = [t for t in old_tags if t.get('source', SRC_DET) != SRC_OCR]
    old_ocr = {t['id'] for t in old_tags if t.get('source') == SRC_OCR}
    small = pt.cv2.resize(full, (max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))),
                          interpolation=pt.cv2.INTER_AREA)
    size = (small.shape[1], small.shape[0])
    t1 = time.perf_counter()
    plines = price_lines(ocr_lines(engine, small))
    t2 = time.perf_counter()
    recs, orphans, dup = assign(plines, det, size)
    ar = nominal_ar(plines)
    tags, new_ids = list(det), set()
    next_id = max([t['id'] for t in det] or [-1]) + 1
    for ln in sorted(orphans, key=lambda l: (l['cy'], l['cx'])):      # сверху вниз, слева направо
        tag = ocr_tag(ln, next_id, size, ar)
        if tag is None:
            continue
        recs[next_id] = record(next_id, SRC_OCR, ln, size)
        tags.append(tag)
        new_ids.add(next_id)
        k = pt.np.array([iw / 1000.0, ih / 1000.0], dtype=pt.np.float32)
        crop = pt.crop_tag(full, pt.np.array(tag['quad'], dtype=pt.np.float32) * k, crop_scale, pt.PADS)
        pt.cv2.imwrite(os.path.join(folder, 'tag-%02d.jpg' % next_id), crop, [pt.cv2.IMWRITE_JPEG_QUALITY, 92])
        next_id += 1
    for tid in sorted(old_ocr - new_ids):                            # кропы рамок, которых больше нет
        stale = os.path.join(folder, 'tag-%02d.jpg' % tid)
        if os.path.isfile(stale):
            os.remove(stale)
    t3 = time.perf_counter()
    tile_max = max((doc.get('meta') or {}).get('strips_px') or [1400])
    font, font_small = pt.load_font(15), pt.load_font(11)
    label_of = make_labels(recs)
    for s in pt.strips_grid(iw, ih):
        pt.make_strip(full, s, tags, tile_max, os.path.join(folder, s['tile']), iw, ih, font, font_small, label_of)
    pt.make_overview(full, tags, tile_max, os.path.join(folder, 'overview.jpg'), iw, ih, label_of)
    t4 = time.perf_counter()
    rows = [recs[t['id']] or {'id': t['id'], 'source': 'detector+ocr', 'status': NO_PRICE, 'price': None,
                              'price_raw': '', 'score': None, 'bbox': None} for t in tags]
    counts = {s: sum(1 for r in rows if r['status'] == s) for s in (OK, PARTIAL, NO_PRICE)}
    res = {'photo': name, 'size': [iw, ih], 'scale': scale,
           'summary': {'frames': len(tags), 'detector': len(det), 'ocr_only': len(new_ids),
                       'ok': counts[OK], 'partial': counts[PARTIAL], 'no_price': counts[NO_PRICE],
                       'dup_lines': dup, 'reader_ids': [r['id'] for r in rows if r['status'] != NO_PRICE],
                       'ocr_ms': round((t2 - t1) * 1000), 'total_ms': round((t4 - t0) * 1000)},
           'tags': rows}
    doc['tags'] = tags
    meta = doc.setdefault('meta', {})
    meta['ocr_only'], meta['ocr_ms'] = len(new_ids), res['summary']['ocr_ms']
    for fname, obj in (('tags.json', doc), ('ocr.json', res)):
        with open(os.path.join(folder, fname), 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)
            fh.write('\n')
    print('%-14s рамок %3d (детектор %3d, только OCR %2d)  ok %2d · partial %d · no_price %3d  OCR=%dмс кропы=%dмс полосы=%dмс всего=%dмс → %s' % (
        name, len(tags), len(det), len(new_ids), counts[OK], counts[PARTIAL], counts[NO_PRICE], res['summary']['ocr_ms'],
        round((t3 - t2) * 1000), round((t4 - t3) * 1000), res['summary']['total_ms'], folder))
    print('   ' + reader_list(res))
    if os.path.isfile(os.path.join(folder, 'read.json')):
        print('ПРЕДУПРЕЖДЕНИЕ: в %s есть read.json — после шага OCR запусти читателя заново (состав кропов мог измениться)' % folder)
    return res


# ----------------------------------------------------------------------------- таблица ценников и проверка

def reader_list(ocr):
    """Строка для промпта читателя: какие id (кропы) открывать."""
    rows = [r for r in ocr['tags'] if r['status'] != NO_PRICE]
    ids = ', '.join(str(r['id']) for r in rows) or '—'
    text = 'читателю (ok %d, partial %d): id %s' % (
        sum(1 for r in rows if r['status'] == OK), sum(1 for r in rows if r['status'] == PARTIAL), ids)
    parts = ['%d «%s»' % (r['id'], r['price_raw']) for r in rows if r['status'] == PARTIAL]
    return text + ('; partial: ' + '; '.join(parts) if parts else '')


def clamp_bbox(b):
    return [max(0, min(1000, int(round(v)))) for v in b]


def tag_rows(folder):
    """Строки таблицы ценников — рамки ok/partial из ocr.json, рамка из tags.json, чтение из read.json:
    [{id, bbox, status, price, price_raw, score, line, code, note, is_tag, conflict:[OCR, читатель] | None}].
    → (строки, замечания о несогласованности файлов)."""
    ocr = load_json(os.path.join(folder, 'ocr.json'))
    tags = {t['id']: t for t in load_json(os.path.join(folder, 'tags.json')).get('tags') or []}
    rp = os.path.join(folder, 'read.json')
    reads = {r['id']: r for r in load_json(rp)} if os.path.isfile(rp) else None
    rows, notes = [], []
    for r in ocr['tags']:
        if r['status'] == NO_PRICE:
            continue
        tag = tags.get(r['id'])
        if tag is None:
            notes.append('в tags.json нет рамки id %d из ocr.json — запусти шаг OCR заново' % r['id'])
            continue
        e = reads.get(r['id']) if reads is not None else None
        row = {'id': r['id'], 'bbox': clamp_bbox(tag['bbox']), 'status': r['status'], 'price': r['price'],
               'price_raw': r['price_raw'], 'score': r['score'],
               'line': (e or {}).get('line') or '', 'code': (e or {}).get('code'), 'note': (e or {}).get('note') or '',
               'raw_read': (e or {}).get('price_raw') or '', 'is_tag': e.get('is_tag') if e else None, 'conflict': None}
        if reads is not None and e is None:
            notes.append('в read.json нет id %d — список кропов изменился после шага OCR, запусти читателя заново' % r['id'])
        if r['status'] == PARTIAL:
            row['price'] = e.get('price') if e and e.get('is_tag') else None
        elif e and e.get('is_tag') and isinstance(e.get('price'), (int, float)) and abs(e['price'] - r['price']) > 0.005:
            row['conflict'], row['price'] = [r['price'], e['price']], None       # цена спорная — в позицию не переносится
        if e and not e.get('is_tag'):
            row['price'] = None                                                  # не ценник — цены нет
        rows.append(row)
    return rows, notes, ocr


def status_text(row):
    if row['is_tag'] is False:
        return 'не ценник' + (' (%s)' % row['note'] if row['note'] else '')
    if row['conflict']:
        return '%s: OCR %s EUR, читатель %s' % (ISSUE_CONFLICT, fmt_price(row['conflict'][0]),
                                               row['raw_read'] or fmt_price(row['conflict'][1]) + ' EUR')
    if row['status'] == PARTIAL:
        return 'partial: OCR «%s» строку не собрал, %s' % (
            row['price_raw'], ('читатель «%s»' % row['raw_read']) if row['price'] is not None else 'читатель цены не видит')
    return OK


def table_text(folder):
    """Таблица ценников (id · рамка · цена · строка названия · артикул · статус) текстом — для промпта сопоставления."""
    rows, notes, ocr = tag_rows(folder)
    n_ok = sum(1 for r in rows if r['status'] == OK)
    out = ['Ценники %s · с ценой или на прочтении %d (ok %d, partial %d) · рамок без цены %d — бледные, без номеров' % (
        ocr['photo'], len(rows), n_ok, len(rows) - n_ok, ocr['summary']['no_price'])]
    out += ['ПРЕДУПРЕЖДЕНИЕ: ' + n for n in notes]
    if not os.path.isfile(os.path.join(folder, 'read.json')):
        out.append('read.json нет — таблица без чтения; сначала шаг чтения. ' + reader_list(ocr))
    out.append('id · рамка ценника [x0,y0,x1,y1] · цена · строка названия с ценника · артикул · статус')
    for r in sorted(rows, key=lambda r: r['id']):
        out.append('%d · %s · %s · %s · %s · %s' % (
            r['id'], r['bbox'], fmt_price(r['price']) if r['price'] is not None else '—', r['line'] or '—',
            r['code'] or '—', status_text(r)))
    counts = {}
    for r in rows:
        if r['note'] and r['is_tag'] is not False:
            counts[r['note']] = counts.get(r['note'], 0) + 1
    if counts:
        out.append('Примечания читателя по кропам: ' + '; '.join('%s ×%d' % (n, k) for n, k in sorted(counts.items(), key=lambda kv: -kv[1])))
    return '\n'.join(out)


def same_bbox(a, b, tol=MATCH_TOL):
    return (isinstance(a, list) and len(a) == 4 and all(isinstance(v, (int, float)) and abs(v - c) <= tol for v, c in zip(a, b)))


def photo_rows(photo, tags_root, warn):
    """Таблица ценников фото (шаг OCR) или None, если для него нет ocr.json; несогласованность файлов — в warn."""
    folder = os.path.join(tags_root, pt.out_stems([str(photo)])[0])
    if not os.path.isfile(os.path.join(folder, 'ocr.json')):
        if os.path.isdir(folder):
            warn.append('для %s нет ocr.json — шаг OCR не выполнялся, цена и рамки ценников не сверяются' % photo)
        return None
    rows, notes, _ = tag_rows(folder)
    warn.extend(notes)
    return rows


def check_items(path, tags_root='work/tags'):
    """Сверить файл позиций сабагента с таблицей ценников → (ошибки, предупреждения). Проверяет цену и её
    происхождение по каждому price_bbox и то, что каждый ценник с ценой занят позицией; формат файла
    проверяет extracted_merge.py --check-only."""
    obj = load_json(path)
    items = obj if isinstance(obj, list) else obj.get('items') or []
    photo = None if isinstance(obj, list) else obj.get('photo')
    err, warn = [], []
    roots = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        label = '«%s»' % (str(it.get('name') or 'без имени')[:40])
        issues = [i for i in it.get('issues') or [] if isinstance(i, dict)]
        kinds = {i.get('kind') for i in issues}
        alts = [v for i in issues if i.get('kind') == ISSUE_CONFLICT for v in (i.get('alternatives') or [])]
        price, conf = it.get('price'), it.get('confidence')
        for e in it.get('evidence') or []:
            if not isinstance(e, dict):
                continue
            ph = e.get('photo') or photo
            if ph not in roots:
                roots[ph] = photo_rows(ph, tags_root, warn)
            rows = roots[ph]
            pb = e.get('price_bbox')
            if rows is None or pb is None:
                continue
            hit = [r for r in rows if same_bbox(pb, r['bbox'])]
            if not hit:
                warn.append('%s: price_bbox %s не совпадает ни с одной рамкой с ценой — ценник без рамки (нормально, '
                            'если его нет в таблице) или координаты списаны неверно' % (label, pb))
                continue
            r = hit[0]
            r['used'] = True
            what = '%s: ценник id %d' % (label, r['id'])
            if r['is_tag'] is False:
                err.append('%s читатель признал не ценником (%s) — позиция не может на него опираться' % (
                    what, r['note'] or 'не ценник'))
            elif r['conflict']:
                ocr_p, reader_p = (fmt_price(v) for v in r['conflict'])
                if ISSUE_CONFLICT not in kinds:
                    err.append('%s — %s (OCR %s, читатель %s): нужны цена null, alternatives [%s, %s], confidence low' % (
                        what, ISSUE_CONFLICT, ocr_p, reader_p, ocr_p, reader_p))
                else:
                    if price is not None and not any(abs(price - v) <= 0.005 for v in r['conflict']):
                        err.append('%s: цена %s не совпадает ни с OCR (%s), ни с читателем (%s)' % (what, price, ocr_p, reader_p))
                    if not alts or not all(any(abs(a - v) <= 0.005 for a in alts) for v in r['conflict']):
                        err.append('%s: у замечания %s нет alternatives [%s, %s]' % (what, ISSUE_CONFLICT, ocr_p, reader_p))
                    if conf not in ('medium', 'low'):
                        err.append('%s: при %s confidence должна быть не выше medium, а не %r' % (what, ISSUE_CONFLICT, conf))
            elif r['status'] == PARTIAL:
                reader_p = fmt_price(r['price']) if r['price'] is not None else 'нечитаемую'
                if price is not None and (r['price'] is None or abs(price - r['price']) > 0.005):
                    err.append('%s: цена %s не из чтения — строку OCR «%s» читатель прочитал как %s' % (
                        what, price, r['price_raw'], reader_p))
                if 'price_unknown' not in kinds and ISSUE_UNCERTAIN not in kinds:
                    err.append('%s: строку OCR «%s» движок не собрал — нужно замечание %s (цена от читателя, confidence '
                               'не выше medium) или price_unknown' % (what, r['price_raw'], ISSUE_UNCERTAIN))
                elif ISSUE_UNCERTAIN in kinds and conf not in ('medium', 'low'):
                    err.append('%s: при %s confidence должна быть не выше medium, а не %r' % (what, ISSUE_UNCERTAIN, conf))
            elif price is None or abs(price - r['price']) > 0.005:
                err.append('%s: цена %s, а OCR читает %s — перепиши из таблицы' % (what, price, fmt_price(r['price'])))
    for ph, rows in roots.items():
        for r in rows or []:
            if not r.get('used') and r['is_tag'] is not False:
                what = ('цена спорная: OCR %s / читатель %s' % tuple(fmt_price(v) for v in r['conflict']) if r['conflict']
                        else (fmt_price(r['price']) if r['price'] is not None else 'цена нечитаема'))
                warn.append('ценник id %d (%s) на %s не занят ни одной позицией — объясни (tag_ambiguous, ценник товара с '
                            'соседней полки за краем) или добавь позицию' % (r['id'], what, ph))
    return err, warn


# ----------------------------------------------------------------------------- CLI

def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('photos', nargs='*', help='фото (JPG/PNG/HEIC…) или папка с ними — шаг OCR; для --table и --check не нужны')
    ap.add_argument('-o', '--out', default='work/tags', help='папка с рамками photo_tags.py (по умолчанию work/tags)')
    ap.add_argument('--scale', type=float, default=0.5, help='масштаб кадра для OCR (по умолчанию 0.5)')
    ap.add_argument('--crop-scale', type=float, default=3.0, dest='crop_scale',
                    help='во сколько раз увеличить кропы рамок только-OCR (по умолчанию 3, как в photo_tags.py)')
    ap.add_argument('--table', nargs='+', metavar='DIR', help='напечатать таблицу ценников папки (ocr.json + read.json)')
    ap.add_argument('--check', metavar='ITEMS_JSON', help='сверить файл позиций сабагента с таблицей ценников и проверить формат')
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.table:
        for folder in a.table:
            try:
                print(table_text(folder))
            except (OSError, ValueError, KeyError) as e:
                print('ОШИБКА: %s — %s' % (folder, e), file=sys.stderr)
                return 1
        return 0
    if a.check:
        try:
            import extracted_merge as em
            code = em.run_check(a.check, em.default_photo_dirs())          # формат файла
            err, warn = check_items(a.check, a.out)                        # цена и рамки ценников
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
            print('ОШИБКА: не удалось проверить %s — %s' % (a.check, e), file=sys.stderr)
            return 1
        print('== %s: цена и рамки ценников (шаг OCR)' % a.check)
        for w in warn:
            print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)
        for e in err:
            print('ОШИБКА: %s' % e)
        print('Ошибок: %d · предупреждений: %d' % (len(err), len(warn)))
        return 1 if err else code
    if pt.cv2 is None or pt.np is None:
        print('OpenCV (opencv-python-headless) с numpy недоступны — шаг OCR пропущен.\n'
              'Запустите через: uv run --python 3.12 --with rapidocr --with onnxruntime --with pillow python -I scripts/photo_ocr.py …',
              file=sys.stderr)
        return 2
    try:
        engine = make_engine()
    except ImportError as e:
        print('rapidocr или onnxruntime недоступны (%s) — шаг OCR пропущен.\n'
              'Запустите через: uv run --python 3.12 --with rapidocr --with onnxruntime --with pillow python -I scripts/photo_ocr.py …\n'
              'Без шага OCR конвейер идёт дальше: читатель получает все кропы, цену даёт read.json.' % e,
              file=sys.stderr)
        return 2
    photos, errors = [], []
    for p in a.photos:
        if not os.path.exists(p):
            errors.append('не найдено: %s' % p)
        else:
            photos.extend(pt.list_photos(p))
    for e in errors:
        print('ОШИБКА: %s' % e, file=sys.stderr)
    if errors or not photos:
        if not errors:
            print('ОШИБКА: нет фото для обработки (подходят %s)' % ', '.join(pt.IMAGE_EXT), file=sys.stderr)
        return 1
    done = 0
    for path, base in zip(photos, pt.out_stems(photos)):
        folder = os.path.join(a.out, base)
        tp = os.path.join(folder, 'tags.json')
        if not os.path.isfile(tp):
            print('ОШИБКА: %s не найден — сначала photo_tags.py' % tp, file=sys.stderr)
            continue
        try:
            process_photo(path, folder, engine, a.scale, a.crop_scale)
            done += 1
        except (IOError, OSError, ValueError) as e:
            print('ОШИБКА: %s — %s' % (os.path.basename(path), e), file=sys.stderr)
    return 0 if done else 1


if __name__ == '__main__':
    sys.exit(main())
