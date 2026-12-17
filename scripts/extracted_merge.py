#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Слить результаты распознавания по фото в один work/extracted.json и проверить его.

Использование:
  python3 -I scripts/extracted_merge.py work/items-*.json [-o work/extracted.json] [--created YYYY-MM-DD]
      [--photos-dir raw-input] [--fixups work/fixups.json] [--coverage-note "…"]
  python3 -I scripts/extracted_merge.py work/extracted.json --check-only      # только проверка, без записи

Вход — файлы сабагентов сопоставления (references/shelf-association.md):
  {"photo": "IMG_0289.JPG", "items": [ …позиции в формате extracted.json… ]}   (или просто массив items)

Что делает:
- нормализует позиции: недостающие поля — значениями по умолчанию (price_raw "", currency EUR, code null,
  code_confidence low, category null, abv null, issues [], evidence []);
- объём из конца названия → volume (если поле пусто) или убирается (если продублирован полем):
  «Mozart Chocolate 0.5 л» + volume «0.5 л» → «Mozart Chocolate»; набор читается целиком:
  «Набор водки Danzka 40% 2x1 л» → volume «2x1 л» (2 × 1000 мл, не равно бутылке 1 л);
- склеивает одинаковые товары с разных фото: сначала по артикулу (code — одинаковые 7 цифр → одна
  позиция: свидетельства складываются; разные цены → duplicate_price_conflict, цена null,
  confidence low), затем по названию + объёму, как catalog_match.py (cm._dedup); крепость (abv) из строки
  ценника при слиянии заполняет пустую, а расхождение превращается в abv_conflict (cm._merge_items);
- край кадра: рамка товара у края кадра (ближе 25 промилле) — свидетельство partial: true, полный вид
  товара в записи становится первым кадром. Запись, у которой название, объём, цена или артикул не
  читались (срезанный товар, ценник за кадром), при слиянии не тянет за собой замечания, если на другом
  фото это поле прочитано (cm.FIELD_ISSUES). Срезанный боковым краем товар без цены, артикула, объёма и
  прочитанного названия — не позиция: он уходит в список edge_unidentified (для сведения владельцу) и в
  сопоставлении с каталогом не участвует, иначе его «похоже на…» превращается в спор по товару базы;
- created — дата СЪЁМКИ из EXIF (DateTimeOriginal) самого позднего фото, если не задано --created;
  дата запуска здесь была бы ошибкой: по created ставится «проверено по фото»;
- проверяет результат: ошибки (ОШИБКА, код выхода 1) и предупреждения (ПРЕДУПРЕЖДЕНИЕ).

Проверка (--check-only и после слияния): ошибки — нет name; price null без price_unknown (или другого
разрешающего замечания); цена не число; code не 7 цифр; confidence не из набора; evidence вне списка фото
или без bbox; price_unclear без alternatives; price_conflict без двух alternatives; price_conflict и
price_ocr_uncertain при confidence high; дубль «название+объём»; created — не дата или позже самой
поздней даты съёмки. Предупреждения — high при замечаниях (кроме мягких SOFT_ISSUES); code без
code_confidence high; объём в названии; ценник далеко от товара и др.

Покрытие (coverage) не ставит — его определяют по ответу пользователя (--coverage-note).
EXIF читается без сторонних пакетов (photo_exif.py): обычный python3 -I подходит.
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc  # noqa: E402
import catalog_match as cm  # noqa: E402
import photo_exif  # noqa: E402

VOL_TAIL = re.compile(r'\s*(?:\d+\s*[x×х]\s*)?\d+(?:[.,]\d+)?\s*(мл|л|ml|cl|l)\s*$', re.I)
CODE_RE = re.compile(r'^\d{7}$')
KINDS = {'price_unclear', 'price_unknown', 'price_invalid', 'name_unclear', 'name_unknown',
         'volume_unclear', 'volume_unknown', 'tag_ambiguous', 'tag_date_unreadable',
         'code_unclear', 'code_unreadable', 'edge_partial', 'duplicate_suspect',
         'duplicate_price_conflict', 'abv_conflict', 'low_resolution', 'glare', 'occlusion', 'currency',
         'price_conflict', 'price_ocr_uncertain'}
ABV_MIN, ABV_MAX = 0.5, 96             # крепость (% об.) — число в этих пределах или null
CATS = {'vodka', 'vodka_premium', 'gin', 'rum', 'liqueurs', 'vermouth', 'whiskey', 'cognac', 'brandy',
        'tequila', 'sparkling', 'wine', 'other'}
CAT_FIX = {'liqueur': 'liqueurs'}      # опечатки, которые чиним молча
CONF = {'high', 'medium', 'low'}
# цена null допустима только с одним из этих замечаний; price_conflict — OCR и читатель прочитали цену по-разному,
# price_ocr_uncertain — цену дал читатель по строке, которую OCR не собрал: оба несовместимы с confidence high
NO_PRICE_OK = {'price_unknown', 'price_invalid', 'duplicate_price_conflict', 'price_unclear', 'tag_ambiguous',
               'price_conflict'}
OCR_ISSUES = {'price_conflict', 'price_ocr_uncertain'}
CODE_SIM_MIN = 0.3                     # артикул склеивает только совместимые названия
EDGE = 25                              # рамка ближе чем EDGE промилле к краю кадра — товар срезан
SIDE = {'L', 'R', '?'}                 # боковой край кадра (или сторона не указана) — этикетка и ценник обрезаны


def norm(s):
    s = str(s or '').lower().replace('ё', 'е')
    return re.sub(r'[^a-zа-я0-9]+', ' ', s).strip()


def bbox_ok(b):
    return (isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)
            and 0 <= b[0] < b[2] <= 1000 and 0 <= b[1] < b[3] <= 1000)


def code7(v):
    """7-значный артикул строкой или None (иначе — не артикул)."""
    return v if isinstance(v, str) and CODE_RE.match(v) else None


def edge_sides(e):
    """Стороны кадра, которых касается рамка товара: L, R, T, B."""
    b = e.get('bbox')
    if not bbox_ok(b):
        return set()
    s = set()
    if b[0] <= EDGE:
        s.add('L')
    if b[2] >= 1000 - EDGE:
        s.add('R')
    if b[1] <= EDGE:
        s.add('T')
    if b[3] >= 1000 - EDGE:
        s.add('B')
    return s


def ev_sides(e):
    """Стороны среза кадра-свидетельства: по рамке; рамка не у края, но агент поставил partial — сторона
    неизвестна ('?')."""
    s = edge_sides(e)
    return s or ({'?'} if e.get('partial') else set())


def mark_edges(it):
    """Рамка у края кадра — partial: true: страница проверки подпишет кадр, слияние узнает край."""
    for e in it['evidence']:
        if edge_sides(e):
            e['partial'] = True


def side_cut(it):
    """Товар срезан боковым краем кадра хотя бы на одном свидетельстве."""
    return any(ev_sides(e) & SIDE for e in it.get('evidence') or [])


def has_full_view(it):
    """Хотя бы один кадр показывает товар целиком."""
    return any(not ev_sides(e) for e in it.get('evidence') or [])


def unidentified(it):
    """Срезанный боковым краем товар, который не опознать: нет цены, артикула и объёма, а название —
    одно слово либо с замечанием name_unclear / name_unknown."""
    if it.get('price') is not None or code7(it.get('code')) or it.get('volume'):
        return False
    kinds = {i.get('kind') for i in it.get('issues') or [] if isinstance(i, dict)}
    return bool(kinds & {'name_unclear', 'name_unknown'}) or len(norm(it.get('name')).split()) <= 1


def split_edge(items):
    """После слияния: срезанные боковым краем товары без цены, артикула, объёма и прочитанного названия
    убрать из позиций → (позиции, список edge_unidentified)."""
    keep, edge = [], []
    for it in items:
        if side_cut(it) and unidentified(it):
            e = (it.get('evidence') or [{}])[0]
            edge.append({'name': it.get('name'), 'volume': it.get('volume'), 'confidence': it.get('confidence'),
                         'photo': e.get('photo'), 'bbox': e.get('bbox'), 'sides': sorted(ev_sides(e)),
                         'note': ' '.join(str(i.get('note') or '') for i in it.get('issues') or [] if isinstance(i, dict)),
                         'evidence': [{'photo': x.get('photo'), 'bbox': x.get('bbox')} for x in it.get('evidence') or []]})
        else:
            keep.append(it)
    return keep, edge


def edge_report(items, edge):
    """Строка сводки и список товаров, у которых нет ни одного целого кадра."""
    cut = [it for it in items if side_cut(it)]
    linked = [it for it in cut if has_full_view(it)]
    only = [it for it in cut if not has_full_view(it)]
    summary = ('Край кадра: срезаны боковым краем %d · есть целый кадр на другом фото %d · только срезанные кадры %d '
               '(с ценой %d) · не опознаны, отложены %d' % (
                   len(cut), len(linked), len(only), sum(1 for it in only if it.get('price') is not None), len(edge)))
    lines = []
    for it in only:
        frames = []
        for e in it.get('evidence') or []:
            s = sorted(ev_sides(e) & SIDE, key=lambda x: (x == '?', x))
            frames.append('%s (%s)' % (e.get('photo'), ', '.join({'L': 'слева', 'R': 'справа', '?': 'край'}[x] for x in s)))
        lines.append('  «%s» %s %s — %s' % (it.get('name'), it.get('volume') or '—', money(it.get('price')), '; '.join(frames)))
    return summary, lines


def money(v):
    return ('%.2f €' % float(v)).replace('.', ',') if isinstance(v, (int, float)) and not isinstance(v, bool) else '—'


def norm_item(it, photo=None):
    """Позиция со всеми полями формата extracted.json (недостающие — по умолчанию)."""
    it = dict(it)
    it.setdefault('volume', None)
    it.setdefault('abv', None)
    it.setdefault('price_raw', '')
    it.setdefault('currency', 'EUR')
    it['code'] = it.get('code') or None
    if it.get('code_confidence') not in CONF:
        it['code_confidence'] = 'low' if it.get('code') else None
    if it.get('category') in CAT_FIX:
        it['category'] = CAT_FIX[it['category']]
    it.setdefault('category', None)
    it.setdefault('confidence', None)
    it['issues'] = list(it.get('issues') or [])
    ev = []
    for e in (it.get('evidence') or []):
        if isinstance(e, dict):
            e = dict(e)
            if not e.get('photo') and photo:
                e['photo'] = photo          # evidence без фото — значит, с фото файла
            ev.append(e)
    it['evidence'] = ev
    return it


def strip_volume_tail(it):
    """Объём из конца названия → volume; если volume уже заполнен — просто убрать из названия."""
    name = str(it.get('name') or '').strip()
    m = VOL_TAIL.search(name)
    if m and it.get('volume'):
        it['name'] = VOL_TAIL.sub('', name).strip() or name
    elif m:
        it['volume'] = m.group(0).strip().replace(',', '.')
        it['name'] = VOL_TAIL.sub('', name).strip() or name
    else:
        it['name'] = name
    return it


def _ev_key(e):
    return (e.get('photo'), tuple(e['bbox']) if isinstance(e.get('bbox'), list) else None,
            tuple(e['price_bbox']) if isinstance(e.get('price_bbox'), list) else None)


def merge_items(first, it):
    """it — тот же товар с другого фото: собрать свидетельства и замечания, свести цены (cm._merge_items)."""
    have = {_ev_key(e) for e in first.get('evidence') or []}
    it = dict(it)
    it['evidence'] = [e for e in it.get('evidence') or [] if _ev_key(e) not in have]
    cm._merge_items(first, it)


def merge_by_code(items):
    """Одинаковый 7-значный артикул на разных фото → одна позиция. Несовместимые названия или объёмы не
    склеивает (скорее всего артикул прочитан неверно) — о такой паре сообщает validate. Возвращает новый список."""
    out, by_code = [], {}
    for it in items:
        code = code7(it.get('code'))
        first = by_code.get(code) if code else None
        if first is None:
            if code:
                by_code[code] = it
            out.append(it)
            continue
        a, b = cm.normalize_name(first.get('name')), cm.normalize_name(it.get('name'))
        va, vb = cm.volume_key(first.get('volume')), cm.volume_key(it.get('volume'))
        same_name = a == b or (a and b and cm.name_similarity(a, b) >= CODE_SIM_MIN)
        same_vol = va is None or vb is None or va == vb
        if not same_name or not same_vol:
            out.append(it)                    # останется отдельной позицией — validate покажет конфликт артикула
            continue
        merge_items(first, it)
    return out


def merge_files(files, fixups=None):
    """Прочитать файлы сабагентов → (items после склейки, photos, sources, заголовки photo, число позиций до склейки)."""
    items, photos, sources, heads, seen_photos, n_input = [], [], [], [], set(), 0
    for path in files:
        d = load_json(path)
        batch = os.path.splitext(os.path.basename(path))[0]
        if isinstance(d, list):
            d = {'items': d}
        if not isinstance(d, dict) or not isinstance(d.get('items'), list):
            raise ValueError('%s: ожидался объект {"photo", "items": [...]} или массив items' % path)
        photo = d.get('photo')
        heads.append(photo)
        if photo and photo not in seen_photos:
            seen_photos.add(photo)
            photos.append({'file': photo, 'regions': list(d.get('regions') or [])})
        for p in d.get('photos') or []:
            if isinstance(p, dict) and p.get('file') and p['file'] not in seen_photos:
                seen_photos.add(p['file'])
                photos.append(dict(p))
        sources.append(d.get('source') or batch)
        for it in d['items']:
            if not isinstance(it, dict):
                continue
            n_input += 1
            it = strip_volume_tail(norm_item(it, photo))
            mark_edges(it)
            it['_batch'] = batch
            if fixups:
                apply_fixups_item(it, fixups, batch)
            items.append(it)
    if fixups:
        items = apply_manual_merge(items, fixups)
    merged = cm._dedup(merge_by_code(items))
    for it in merged:
        it.pop('_batch', None)
    return merged, photos, sources, heads, n_input


def apply_fixups_item(it, fixups, batch):
    """Ручные правки вида {"batch": "items-IMG_0289", "name": "…", "set": {...}, "issues_add": [...], "issues_drop": [kind]}."""
    for f in fixups:
        if f.get('merge_into'):
            continue
        if f.get('batch') and f['batch'] != batch:
            continue
        if it.get('name') != f.get('name') or (f.get('volume') and it.get('volume') != f.get('volume')):
            continue
        it.update(f.get('set') or {})
        drop = set(f.get('issues_drop') or [])
        it['issues'] = [i for i in it.get('issues') or [] if i.get('kind') not in drop] + list(f.get('issues_add') or [])
        print('правка применена: %s / %s — %s' % (batch, f.get('name'), f.get('why') or 'ручная правка'))


def apply_manual_merge(items, fixups):
    """Ручное сведение: {"merge_into": ["items-IMG_0290", "Grand Marnier Cordon Rouge"]} у позиции-источника."""
    for n, f in enumerate(fixups):
        if not f.get('merge_into'):
            continue
        tb, tname = f['merge_into']
        src = [it for it in items if it.get('_batch') == f.get('batch') and it.get('name') == f.get('name')
               and (not f.get('volume') or it.get('volume') == f.get('volume'))]
        dst = [it for it in items if it.get('_batch') == tb and it.get('name') == tname] or \
              [it for it in items if it.get('_batch') == f.get('batch') and it.get('name') == tname and
               (not f.get('volume') or it.get('volume') == f.get('volume'))]
        if len(src) != 1 or len(dst) != 1 or src[0] is dst[0]:
            print('ПРЕДУПРЕЖДЕНИЕ: сведение №%d (%s/%s → %s/%s) — найдено источников %d, приёмников %d, пропущено' % (
                n + 1, f.get('batch'), f.get('name'), tb, tname, len(src), len(dst)))
            continue
        s, t = src[0], dst[0]
        merge_items(t, s)
        items.remove(s)
        print('сведение: %s/%s → %s/%s' % (f.get('batch'), f.get('name'), tb, tname))
    return items


def resolve_created(arg, photos, photos_dirs, warn):
    """Дата для created: аргумент → самая поздняя дата съёмки из EXIF → сегодня (с предупреждением).
    Возвращает (created или None, {фото: дата съёмки})."""
    taken = {}
    for p in photos:
        name = p.get('file') if isinstance(p, dict) else p
        path = photo_exif.find_photo(name, photos_dirs) if name else None
        d = photo_exif.taken_date(path) if path else None
        if d:
            taken[name] = d
    if arg:
        return arg, taken
    if taken:
        dates = sorted(set(taken.values()))
        if len(dates) > 1:
            warn.append('фото сняты в разные дни (%s … %s) — created = самая поздняя; если нужна другая, укажите --created' % (
                dates[0], dates[-1]))
        return dates[-1], taken
    warn.append('дата съёмки не найдена в EXIF (нет папки с фото? --photos-dir) — created = сегодня; '
                'укажите --created YYYY-MM-DD')
    return datetime.date.today().isoformat(), taken


def validate(obj, allowed_photos, taken, processed=(), partial=False):
    """Проверка → (ошибки, предупреждения, статистика).
    allowed_photos — фото, на которые можно ссылаться в evidence (пусто — не проверяется);
    processed — фото этой партии (по ним — «нет ни одной позиции»);
    taken — {фото: дата съёмки}; partial — файл одного сабагента: created/source/photos ещё не заполнены."""
    err, warn = [], []
    stats = {'items': 0, 'high': 0, 'medium': 0, 'low': 0, 'no_price': 0, 'with_code': 0, 'with_abv': 0}
    if not isinstance(obj, dict):
        return ['файл — не объект JSON'], warn, stats
    for k in (() if partial else ('created', 'source', 'photos', 'items')):
        if k not in obj:
            err.append('нет поля %s' % k)
    created = obj.get('created')
    if not partial:
        if not cc.is_date(created):
            err.append('created %r — не дата вида YYYY-MM-DD' % (created,))
        elif taken and created > max(taken.values()):
            err.append('created %s позже самой поздней даты съёмки %s — укажите дату съёмки (--created)' % (
                created, max(taken.values())))
    items = obj.get('items')
    if not isinstance(items, list):
        return err + ['items — не список'], warn, stats
    keys, codes = {}, {}
    per_photo = {}
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            err.append('позиция %d: не объект' % n)
            continue
        name = it.get('name') if isinstance(it.get('name'), str) else ''
        tag = '«%s»' % (name[:50] or 'без имени')
        stats['items'] += 1
        if not name.strip():
            err.append('%s: нет name (если название не прочитано — всё равно нужны name_unknown и confidence low)' % tag)
        conf = it.get('confidence')
        if conf not in CONF:
            err.append('%s: confidence должен быть high/medium/low, а не %r' % (tag, conf))
        else:
            stats[conf] += 1
        price = it.get('price')
        if price is not None and (isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0):
            err.append('%s: цена должна быть положительным числом или null, а не %r' % (tag, price))
        abv = it.get('abv')
        if abv is not None and (isinstance(abv, bool) or not isinstance(abv, (int, float)) or not ABV_MIN <= abv <= ABV_MAX):
            err.append('%s: крепость abv должна быть числом от %s до %s или null, а не %r' % (tag, ABV_MIN, ABV_MAX, abv))
        elif abv is not None:
            stats['with_abv'] += 1
        issues = it.get('issues') if isinstance(it.get('issues'), list) else []
        if not isinstance(it.get('issues'), list):
            err.append('%s: issues должен быть списком' % tag)
        kinds = {i.get('kind') for i in issues if isinstance(i, dict)}
        if price is None:
            stats['no_price'] += 1
            if not kinds & NO_PRICE_OK:
                err.append('%s: цена null, но нет замечания price_unknown / price_invalid / tag_ambiguous' % tag)
        if it.get('currency') != 'EUR' and 'currency' not in kinds:
            err.append('%s: валюта %r — нужно замечание currency' % (tag, it.get('currency')))
        code = it.get('code')
        if code is not None and not (isinstance(code, str) and CODE_RE.match(code)):
            err.append('%s: code должен быть строкой из 7 цифр или null, а не %r' % (tag, code))
        if it.get('code_confidence') not in CONF and it.get('code_confidence') is not None:
            err.append('%s: code_confidence должен быть high/medium/low' % tag)
        if code:
            stats['with_code'] += 1
            if it.get('code_confidence') != 'high':
                warn.append('%s: артикул %s записан с code_confidence=%s — в базу не попадёт' % (tag, code, it.get('code_confidence')))
            other = codes.setdefault(code, '%s %s' % (name, it.get('volume') or ''))
            if code in codes and other != '%s %s' % (name, it.get('volume') or ''):
                err.append('%s: артикул %s уже использован для другой позиции («%s») — проверьте чтение артикула' % (
                    tag, code, other))
            elif sum(1 for x in codes.values() if x == other) > 1:
                err.append('%s: артикул %s повторяется у двух позиций с одинаковым названием — слияние должно было их склеить' % (
                    tag, code))
        if it.get('category') is not None and it['category'] not in CATS:
            warn.append('%s: незнакомая категория %r (в каталоге её может не быть)' % (tag, it['category']))
        for i in issues:
            if not isinstance(i, dict) or not isinstance(i.get('kind'), str):
                err.append('%s: замечание без kind' % tag)
                continue
            if i['kind'] not in KINDS:
                warn.append('%s: неизвестный вид замечания %r' % (tag, i['kind']))
            if not str(i.get('note') or '').strip():
                warn.append('%s: замечание %s без пояснения note' % (tag, i['kind']))
            if i['kind'] == 'price_unclear' and not (isinstance(i.get('alternatives'), list) and i['alternatives']):
                err.append('%s: price_unclear без alternatives' % tag)
            if i['kind'] == 'price_conflict' and not (isinstance(i.get('alternatives'), list) and len(i['alternatives']) >= 2):
                err.append('%s: price_conflict без alternatives [цена OCR, цена читателя]' % tag)
            if i.get('bbox') is not None and not bbox_ok(i['bbox']):
                err.append('%s: bbox замечания %s неверный %r' % (tag, i['kind'], i.get('bbox')))
        if conf == 'low' and not kinds:
            err.append('%s: confidence low без единого замечания' % tag)
        if conf == 'high' and kinds - cm.SOFT_ISSUES:
            warn.append('%s: confidence high, но есть замечания %s — уверенность обязана быть не выше medium' % (
                tag, ', '.join(sorted(k for k in kinds if k not in cm.SOFT_ISSUES))))
        if 'price_unclear' in kinds and conf == 'high':
            err.append('%s: price_unclear несовместимо с confidence high' % tag)
        if kinds & OCR_ISSUES and conf == 'high':
            err.append('%s: %s несовместимо с confidence high — уверенность не выше medium' % (
                tag, ', '.join(sorted(kinds & OCR_ISSUES))))
        ev = it.get('evidence')
        if not isinstance(ev, list) or not ev:
            err.append('%s: evidence пуст — нужно хотя бы одно фото' % tag)
            ev = []
        for e in ev:
            if not isinstance(e, dict) or not e.get('photo'):
                err.append('%s: evidence без photo' % tag)
                continue
            if allowed_photos and e['photo'] not in allowed_photos:
                err.append('%s: фото %s вне списка фото этой партии' % (tag, e['photo']))
            per_photo[e['photo']] = per_photo.get(e['photo'], 0) + 1
            if not bbox_ok(e.get('bbox')):
                err.append('%s: bbox товара неверный или отсутствует %r (%s)' % (tag, e.get('bbox'), e['photo']))
            pb = e.get('price_bbox')
            if pb is None:
                if price is not None:
                    warn.append('%s: цена %s, но price_bbox не указан (%s)' % (tag, price, e['photo']))
            elif not bbox_ok(pb):
                err.append('%s: price_bbox неверный %r (%s)' % (tag, pb, e['photo']))
            elif bbox_ok(e.get('bbox')):
                b = e['bbox']
                if pb[2] < b[0] - 60 or pb[0] > b[2] + 60:
                    warn.append('%s: ценник x%i-%i далеко по горизонтали от товара x%i-%i (%s) — точно этот ценник?' % (
                        tag, pb[0], pb[2], b[0], b[2], e['photo']))
                if pb[3] < b[1] or pb[1] > b[3] + 250:
                    warn.append('%s: ценник y%i-%i не под товаром y%i-%i (%s) — проверь рамки' % (
                        tag, pb[1], pb[3], b[1], b[3], e['photo']))
                elif pb[1] + pb[3] < b[1] + b[3] - 2 * EDGE:      # ценник лежит на рейке под своей бутылкой
                    warn.append('%s: ценник y%i-%i выше середины товара y%i-%i (%s) — бутылка, влезшая в кадр '
                                'с соседнего ряда, под чужой рейкой? Проверь рамки' % (
                                    tag, pb[1], pb[3], b[1], b[3], e['photo']))
        k = (norm(name), norm(it.get('volume')))
        if k in keys:
            err.append('%s: повторяется (та же запись — «%s»)' % (tag, keys[k][:40]))
        keys[k] = name
        if it.get('volume') and re.search(r'\d+[.,]?\d*\s*(мл|л|ml|cl)\s*$', name.strip(), re.I):
            warn.append('%s: в названии есть объём, а поле volume тоже заполнено (%s)' % (tag, it.get('volume')))
    for p in sorted(set(processed)):
        if p not in per_photo:
            warn.append('на фото %s нет ни одной позиции — проверь, действительно ли там ничего нет' % p)
    return err, warn, stats


def print_report(err, warn, stats):
    print('Позиций %d · high %d · medium %d · low %d · без цены %d · с артикулом %d · с крепостью %d' % (
        stats['items'], stats['high'], stats['medium'], stats['low'], stats['no_price'], stats['with_code'],
        stats.get('with_abv', 0)))
    for w in warn:
        print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)
    for e in err:
        print('ОШИБКА: %s' % e)
    print('Ошибок: %d · предупреждений: %d' % (len(err), len(warn)))


def load_json(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def default_photo_dirs():
    return [d for d in ('raw-input', 'work/photos-src', 'work/photos') if os.path.isdir(d)]


def run_check(path, photos_dirs):
    """Только проверка готового extracted.json или файла одного сабагента (без записи)."""
    obj = load_json(path)
    if not isinstance(obj, dict):
        print('== %s' % path)
        print_report(['файл — не объект JSON (или массив items без объекта с photo)'], [], {'items': 0})
        return 1
    partial = 'created' not in obj and 'photos' not in obj
    photos = [p['file'] for p in (obj.get('photos') or []) if isinstance(p, dict) and p.get('file')]
    if obj.get('photo'):
        photos.append(obj['photo'])
    warn = []
    _, taken = resolve_created(None, [{'file': f} for f in photos], photos_dirs, warn)
    err, w, stats = validate(obj, set(photos), taken, photos, partial)
    print('== %s%s' % (path, ' (файл сабагента: created/source/photos поставит слияние)' if partial else ''))
    print_report(err, warn + w, stats)
    return 1 if err else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+', help='work/items-*.json (файлы сабагентов) или готовый extracted.json с --check-only')
    ap.add_argument('-o', '--out', default='work/extracted.json')
    ap.add_argument('--created', default=None, help='дата съёмки YYYY-MM-DD (по умолчанию — из EXIF самого позднего фото)')
    ap.add_argument('--check-only', action='store_true', help='только проверить файлы, ничего не записывать')
    ap.add_argument('--photos-dir', action='append', dest='photos_dirs', metavar='DIR',
                    help='папка с исходными фото (дата съёмки из EXIF и список фото; по умолчанию raw-input, затем work/photos-src)')
    ap.add_argument('--fixups', default=None, help='ручные правки JSON (set / issues_add / issues_drop / merge_into)')
    ap.add_argument('--source', default=None, help='текст поля source')
    ap.add_argument('--coverage-note', default=None, help='покрытие неполное: никаких удалений, текст — в note')
    a = ap.parse_args(argv)
    photos_dirs = a.photos_dirs or default_photo_dirs()
    if a.created and not cc.is_date(a.created):
        raise SystemExit('ОШИБКА: --created должен быть вида YYYY-MM-DD')
    if a.check_only:
        code = 0
        for path in a.files:
            try:
                code |= run_check(path, photos_dirs)
            except (OSError, ValueError) as e:
                print('ОШИБКА: не удалось прочитать %s: %s' % (path, e))
                code = 1
        return code
    files = []
    for pat in a.files:
        files.extend(sorted(glob.glob(pat)) or [pat])
    fixups = load_json(a.fixups) if a.fixups and os.path.isfile(a.fixups) else None
    try:
        items, photos, sources, heads, n_input = merge_files(files, fixups)
    except (OSError, ValueError) as e:
        raise SystemExit('ОШИБКА: %s' % e)
    if not items and not photos:
        raise SystemExit('ОШИБКА: в %s нет позиций' % ', '.join(files))
    items, edge = split_edge(items)
    warn = []
    created, taken = resolve_created(a.created, photos, photos_dirs, warn)
    allowed = {p['file'] for p in photos} | {f for f in heads if f}
    for d in photos_dirs:
        allowed |= {f for f in os.listdir(d) if not f.startswith('.')}
    obj = {'created': created, 'source': a.source or '; '.join(sources), 'photos': photos, 'items': items}
    if edge:
        obj['edge_unidentified'] = edge
    if a.coverage_note:
        obj['coverage'] = {'complete': False, 'categories': [], 'note': a.coverage_note}
    n_conf = sum(1 for it in items if any(isinstance(i, dict) and i.get('kind') == 'duplicate_price_conflict'
                                          for i in it.get('issues') or []))
    print('Файлов: %d · позиций до слияния %d · после %d · конфликтов цен %d · created %s' % (
        len(files), n_input, len(items), n_conf, created))
    summary, only_cut = edge_report(items, edge)
    print(summary)
    for line in only_cut:
        print(line)
    for e in edge:
        print('  не опознан: %s «%s» — %s' % (e.get('photo'), e.get('name'), e.get('note') or 'название не прочитано'))
    err, w, stats = validate(obj, allowed, taken, {p['file'] for p in photos} | {f for f in heads if f})
    print_report(err, warn + w, stats)
    d = os.path.dirname(os.path.expanduser(a.out))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(a.out, 'w', encoding='utf-8') as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
        fh.write('\n')
    print('OK: %s — %d позиций, %d фото%s' % (a.out, len(items), len(photos),
                                             ' (есть ошибки — исправьте и перезапустите)' if err else ''))
    return 1 if err else 0


if __name__ == '__main__':
    sys.exit(main())
