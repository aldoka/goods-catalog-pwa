#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Соседние кадры по общим артикулам ценников: кто с кем перекрывается и где искать целый вид срезанного товара.

Использование:
  python3 -I scripts/photo_groups.py work/tags [--extracted work/extracted.json] [-o work/photo-groups.json]
      [--min-shared 2]

Один и тот же 7-значный артикул на двух кадрах означает, что снят один участок полки. По центрам общих
ценников (tags.json — рамки, read*.json — артикулы читателя) для пары кадров подгоняется соответствие
по горизонтали x_B ≈ a·x_A + c (сдвиг и масштаб) — и видно, какую часть кадра A покрывает кадр B.
С --extracted для каждого товара, у которого нет ни одного целого кадра, печатается подсказка: какой
соседний кадр видит срезанный край и что там стоит (та же позиция, тоже срезанная, или ничего).
Токенов не стоит; ничего не меняет. Доли 0–1000 от кадра, как везде в конвейере.
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_match as cm  # noqa: E402

EDGE = 25            # рамка ближе чем EDGE промилле к краю — товар срезан (как в extracted_merge.py)
COVER = 80           # край кадра A покрыт кадром B, если лежит глубже COVER промилле от края B (ширина бутылки)
ROW_TOL = 150        # позиции одной полки: центры по вертикали после сдвига различаются не больше чем на столько
SCALE = (0.6, 1.6)   # допустимый масштаб между кадрами (шаг вдоль полки меняет его мало)
RESID = 40           # средний остаток подгонки больше — кадры не лежат на одной оси (общие артикулы на разных полках)


code7 = cm.code7


def frame_codes(d):
    """{артикул: [(x, y)]} — центры рамок ценников (доли 0–1000), артикулы — из чтений (read*.json, ocr.json)."""
    p = os.path.join(d, 'tags.json')
    if not os.path.isfile(p):
        return {}
    tj = json.load(open(p, encoding='utf-8'))
    box = {t['id']: t['bbox'] for t in tj.get('tags') or [] if isinstance(t, dict) and isinstance(t.get('bbox'), list)
           and len(t['bbox']) == 4}
    out = {}

    def add(i, c):
        c = code7(c)
        if c and i in box:
            x0, y0, x1, y1 = box[i]
            pt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
            if pt not in out.setdefault(c, []):        # одно чтение из двух файлов (читатель двумя агентами)
                out[c].append(pt)

    files = [p for p in sorted(glob.glob(os.path.join(d, 'read*.json')))
             if re.match(r'^read(?:[-_.]?[a-z0-9]+)?\.json$', os.path.basename(p)) and '.raw' not in p and '.orig' not in p]
    files.append(os.path.join(d, 'ocr.json'))
    for p in files:
        if not os.path.isfile(p):
            continue
        try:
            o = json.load(open(p, encoding='utf-8'))
        except (OSError, ValueError):
            continue
        rows = o if isinstance(o, list) else (o.get('tags') or [])
        for r in rows:
            if isinstance(r, dict) and r.get('code') is not None:
                add(r.get('id'), r.get('code'))
    return out


def load_frames(tags_dir):
    """{кадр: {артикул: [(x, y)]}} по подпапкам с tags.json; кадр — имя подпапки (IMG_0584)."""
    out = {}
    for d in sorted(glob.glob(os.path.join(tags_dir, '*'))):
        if os.path.isdir(d) and os.path.isfile(os.path.join(d, 'tags.json')):
            out[os.path.basename(d)] = frame_codes(d)
    return out


def fit_x(pts):
    """[(x_A, x_B)] → (a, c, остаток): x_B ≈ a·x_A + c методом наименьших квадратов; масштаб в пределах SCALE.
    Большой остаток при четырёх и более якорях — пробуем без одного якоря (артикул той же полки, но другой рейки)."""
    def one(q):
        n = len(q)
        sx = sum(p[0] for p in q) / n
        sy = sum(p[1] for p in q) / n
        sxx = sum((p[0] - sx) ** 2 for p in q)
        a = sum((p[0] - sx) * (p[1] - sy) for p in q) / sxx if sxx > 1e-6 else 1.0
        a = min(SCALE[1], max(SCALE[0], a))
        c = sy - a * sx
        return a, c, sum(abs(p[1] - (a * p[0] + c)) for p in q) / n

    if len(pts) < 2:
        return None
    best = one(pts)
    if best[2] > RESID and len(pts) >= 4:
        for k in range(len(pts)):
            cand = one(pts[:k] + pts[k + 1:])
            if cand[2] < best[2]:
                best = cand
    return best


def frame_pairs(frames, min_shared=2):
    """Пары кадров с общими артикулами: якоря — артикулы, которые в каждом кадре встречаются один раз."""
    names = sorted(frames)
    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            common = sorted(set(frames[a]) & set(frames[b]))
            if len(common) < min_shared:
                continue
            anchors = [(frames[a][c][0][0], frames[b][c][0][0], frames[a][c][0][1], frames[b][c][0][1])
                       for c in common if len(frames[a][c]) == 1 and len(frames[b][c]) == 1]
            fit = fit_x([(x, xb) for x, xb, _, _ in anchors])
            if not fit:
                continue
            dys = sorted(yb - y for _, _, y, yb in anchors)
            pairs.append({'a': a, 'b': b, 'shared': len(common), 'anchors': len(anchors), 'scale': round(fit[0], 3),
                          'shift': round(fit[1]), 'resid': round(fit[2]), 'dy': round(dys[len(dys) // 2]),
                          'ok': fit[2] <= RESID and dys[-1] - dys[0] <= ROW_TOL,   # сдвиг по вертикали у всех якорей один
                          'covers': [round(min(fit[1], fit[0] * 1000 + fit[1])), round(max(fit[1], fit[0] * 1000 + fit[1]))]})
    return pairs


def side(b):
    """Сторона бокового среза рамки: 'L', 'R' или None."""
    if not (isinstance(b, list) and len(b) == 4):
        return None
    if b[0] <= EDGE:
        return 'L'
    return 'R' if b[2] >= 1000 - EDGE else None


def is_cut(e):
    """Кадр-свидетельство срезано краем: partial от слияния или рамка у края кадра."""
    b = e.get('bbox')
    return bool(e.get('partial')) or (isinstance(b, list) and len(b) == 4 and (side(b) or b[1] <= EDGE or b[3] >= 1000 - EDGE))


def frame_items(extracted, only_cut=False):
    """{кадр: [(позиция, evidence)]} из extracted.json; only_cut — только товары без целого кадра."""
    out = {}
    for it in extracted.get('items') or []:
        ev = [e for e in it.get('evidence') or [] if isinstance(e, dict) and isinstance(e.get('bbox'), list)]
        if not ev or (only_cut and any(not is_cut(e) for e in (it.get('evidence') or []))):
            continue
        for e in ev:
            out.setdefault(os.path.splitext(str(e.get('photo', '')))[0].upper(), []).append((it, e))
    return out


def is_same(a, b):
    """Одна и та же позиция на двух кадрах: одинаковое название и объём (если оба указаны), артикул или цена совпадают
    (если оба указаны)."""
    if cm.normalize_name(a.get('name')) != cm.normalize_name(b.get('name')):
        return False
    va, vb = cm.volume_ml(a.get('volume')), cm.volume_ml(b.get('volume'))
    if va is not None and vb is not None and va != vb:
        return False
    pa, pb = a.get('price'), b.get('price')
    if pa is not None and pb is not None and abs(pa - pb) > 0.004:
        return False
    return True


def hints(item, e, pairs_by, items_by):
    """Подсказки по одному срезанному свидетельству: чем покрыт срезанный край и что там стоит."""
    a = os.path.splitext(str(e.get('photo', '')))[0].upper()
    b = e['bbox']
    s = side(b)
    if not s:
        return []
    yc = (b[1] + b[3]) / 2.0
    out = []
    for p in pairs_by.get(a, []):
        other, fwd = (p['b'], True) if p['a'] == a else (p['a'], False)
        if not p.get('ok', True):
            out.append('%s: общие артикулы есть, но кадры не ложатся на одну ось (общих %d, остаток %d)' % (
                other, p['shared'], p['resid']))
            continue
        scale, shift, dy = (p['scale'], p['shift'], p['dy']) if fwd else (1.0 / p['scale'], -p['shift'] / p['scale'], -p['dy'])
        edge_x = scale * 1000 + shift if s == 'R' else shift                    # край кадра A в координатах соседа
        depth = 1000 - edge_x if s == 'R' else edge_x                            # насколько край A вдаёт в кадр соседа
        if depth < EDGE:
            out.append('%s этот край не покрывает (общих артикулов %d)' % (other, p['shared']))
            continue
        if depth < COVER:
            out.append('%s захватывает этот край только частично — на %d промилле от своего края (общих артикулов %d)' % (
                other, depth, p['shared']))
            continue
        lo = scale * (b[0] if s == 'R' else b[2]) + shift
        hi = scale * (1050 if s == 'R' else -50) + shift
        lo, hi = min(lo, hi), max(lo, hi)
        found = []
        for it2, e2 in items_by.get(other, []):
            b2 = e2['bbox']
            if abs((b2[1] + b2[3]) / 2.0 - (yc + dy)) > ROW_TOL:
                continue
            if min(b2[2], hi) - max(b2[0], lo) < 0.3 * min(b2[2] - b2[0], hi - lo):
                continue
            same = is_same(it2, item)
            state = 'целый вид' if not is_cut(e2) else 'тоже срезан (%s)' % {'L': 'слева', 'R': 'справа'}.get(side(b2), 'край')
            found.append('%s%s%s' % ('та же позиция, ' if same else '', state,
                                     '' if same else ' — «%s»' % (it2.get('name') or '—')))
        out.append('%s видит этот край (общих артикулов %d): %s' % (other, p['shared'], '; '.join(found) or 'позиций нет'))
    if not out:
        out.append('кадров с общими ценниками нет')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='Соседние кадры по общим артикулам ценников', formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tags_dir', help='папка вывода photo_tags.py / photo_ocr.py (work/tags/<фото>/)')
    ap.add_argument('--extracted', default=None, help='work/extracted.json — подсказки по срезанным товарам без целого кадра')
    ap.add_argument('-o', '--out', default=None, help='куда писать соответствия кадров (JSON)')
    ap.add_argument('--min-shared', type=int, default=2, help='минимум общих артикулов у пары кадров')
    a = ap.parse_args(argv)
    frames = load_frames(a.tags_dir)
    if not frames:
        raise SystemExit('ОШИБКА: в %s нет папок с tags.json' % a.tags_dir)
    pairs = frame_pairs(frames, a.min_shared)
    n_codes = sum(len(v) for v in frames.values())
    print('Кадров %d · артикулов на кадрах %d · пар с общими артикулами %d' % (len(frames), n_codes, len(pairs)))
    by = {}
    for p in pairs:
        by.setdefault(p['a'], []).append(p)
        by.setdefault(p['b'], []).append(p)
    lonely = [f for f in frames if f not in by]
    for p in sorted(pairs, key=lambda p: (p['a'], p['b'])):
        tail = 'кадр %s покрывает в %s x %d…%d' % (p['a'][4:], p['b'][4:], p['covers'][0], p['covers'][1]) \
            if p['ok'] else 'не на одной оси — общие артикулы на разных полках'
        print('  %s ↔ %s — общих %2d (якорей %2d): масштаб %.2f, сдвиг %+d, остаток %d; %s' % (
            p['a'][4:], p['b'][4:], p['shared'], p['anchors'], p['scale'], p['shift'], p['resid'], tail))
    if lonely:
        print('  без общих ценников с другими кадрами: %s' % ', '.join(f[4:] for f in lonely))
    if a.extracted:
        extracted = json.load(open(a.extracted, encoding='utf-8'))
        all_by, cut_by = frame_items(extracted), frame_items(extracted, only_cut=True)
        shown = 0
        print('\nСрезанные краем товары без целого кадра — что на соседнем кадре:')
        for frame in sorted(cut_by):
            for it, e in cut_by[frame]:
                if not side(e['bbox']):
                    continue
                shown += 1
                print('  «%s» — срезан %s на %s' % (it.get('name'), 'справа' if side(e['bbox']) == 'R' else 'слева', frame[4:]))
                for h in hints(it, e, by, all_by):
                    print('      · %s' % h)
        if not shown:
            print('  таких нет')
    if a.out:
        d = os.path.dirname(os.path.expanduser(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(a.out, 'w', encoding='utf-8') as fh:
            json.dump({'frames': {k: len(v) for k, v in frames.items()}, 'pairs': pairs}, fh, ensure_ascii=False, indent=1)
            fh.write('\n')
        print('OK: %s' % a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
