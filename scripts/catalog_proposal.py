#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка и применение update-proposal.json к каталогу (на компьютере).

Использование:
  python3 -I scripts/catalog_proposal.py validate <proposal.json> <каталог>
  python3 -I scripts/catalog_proposal.py apply <proposal.json> <каталог> [отбор] [-o out.json]
  python3 -I scripts/catalog_proposal.py report <proposal.json> <каталог> [--md]
  uv run --with pillow --with cryptography scripts/catalog_proposal.py embed <proposal.json> <каталог> <папка с фото> [-o out.json]

<каталог> — JSON каталога / data.js / catalog.enc / папка приложения (для enc нужен
--password <пароль|@файл>, для папки с enc — ещё --from-enc). catalog обязателен для всех
команд, включая embed, где он не используется.

Отбор в apply (без флагов применяются только операции с accept:true; удаления — никогда):
  --all              не смотреть на accept, брать всё, кроме удалений
  --include-remove   включить и удаления (мягкие: товар помечается deleted)
  --min-confidence X high (по умолчанию) | medium | low
  --ops new,price    только эти типы операций
  --ids a,b          только эти id (для new — id из предложения)
  --skip-ids a,b     исключить эти id
  --no-seen          не обновлять дату проверки (блок seen)
Без -o apply только показывает результат (dry-run). Если файл -o существует —
сначала сохраняется .bak. «Новый» товар, который уже есть в каталоге (тот же 7-значный артикул,
либо то же название — кириллицей или латиницей — при том же объёме), не вносится: validate предупреждает,
apply пропускает и пишет об этом в журнале; похожий по цене и названию — только предупреждение. Никаких коммитов и push скрипт не делает.
Крепость (abv, % об.) — отдельное поле операции new/restore/update: число от 0,5 до 96;
при применении записывается числом и получает abv_src: "tag" (она приходит с ценника).
"""
import argparse
import base64
import datetime
import io
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc
from catalog_match import (HIGH as DUP_SIM, LOOK_SIM, code7, issue_text, name_key, name_similarity, normalize_name,
                           suggest_id, valid_bbox, volume_key, volume_ml)

OPS = ('new', 'restore', 'price', 'update', 'remove')
OP_TITLE = {'new': 'Новые', 'restore': 'Восстановить из удалённых', 'price': 'Изменения цены',
            'update': 'Другие правки', 'remove': 'Предлагается убрать'}
CONF_RANK = {'high': 2, 'medium': 1, 'low': 0}
CONF_MARK = {'high': 'надёжно', 'medium': 'проверьте', 'low': 'нечитаемо'}
EDIT_FIELDS = ('name', 'volume', 'country', 'code')
ABV_MIN, ABV_MAX = 0.5, 96             # крепость (% об.) в предложении
DATA_URI_RE = re.compile(r'^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$', re.S)
MAX_IMG = 600 * 1024
MAX_ITEMS = 400


def norm_conf(c):
    return c if c in CONF_RANK else 'high'


def default_accept(it):
    return it.get('op') != 'remove' and norm_conf(it.get('confidence')) == 'high'


def is_accepted(it):
    a = it.get('accept')
    return default_accept(it) if not isinstance(a, bool) else a


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def money(v):
    return ('%.2f' % float(v)).replace('.', ',') + ' €' if _num(v) else '—'


def valid_abv(v):
    return _num(v) and ABV_MIN <= v <= ABV_MAX


def abv_value(v):
    """Крепость числом в формате каталога: целая — целым (40), дробная — с одним знаком (37.5)."""
    v = float(v)
    return int(v) if v.is_integer() else round(v, 1)


def pct(v):
    return ('%g%%' % float(v)).replace('.', ',') if _num(v) else '—'


def index_of(catalog):
    return {p.get('id'): p for p in catalog.get('products', []) if p.get('id')}


def resolve_target(it, catalog):
    """Товар каталога для операции: по id, иначе по названию (латиницей) и объёму, если совпадение единственное."""
    idx = index_of(catalog)
    pid = it.get('id')
    if isinstance(pid, str) and pid in idx:
        return idx[pid]
    if not it.get('name'):
        return None
    name, vol = name_key(it.get('name')), volume_key(it.get('volume'))
    hits = [p for p in catalog.get('products', []) if p.get('id') and name_key(p.get('name')) == name
            and (vol is None or volume_key(p.get('volume')) in (None, vol))]
    return hits[0] if len(hits) == 1 else None


def duplicate_of(it, products):
    """Товар каталога, которым является «новый» товар, и почему (или None): совпадает 7-значный артикул, либо
    название (кириллица и латиница — одно и то же) при том же объёме, либо название похоже не меньше чем на DUP_SIM.
    Разные артикулы — разные товары, названия дальше не сравниваются."""
    vi, ci = volume_key(it.get('volume')), code7(it.get('code'))
    best = None
    for p in products:
        if not isinstance(p, dict) or not p.get('id'):
            continue
        cp = code7(p.get('code'))
        if ci and cp:
            if ci == cp:
                return p, 'артикул %s' % ci
            continue
        a, b = name_key(it.get('name')), name_key(p.get('name'))
        vp = volume_key(p.get('volume'))
        if not (vi is None or vp is None or vi == vp):
            continue
        if a and a == b:
            return p, 'название и объём'
        s = name_similarity(normalize_name(it.get('name')), normalize_name(p.get('name')))
        if s >= DUP_SIM and (best is None or s > best[2]):
            best = (p, 'название (сходство %.2f)' % s, s)
    return (best[0], best[1]) if best else None


def lookalikes_of(it, products):
    """Возможные дубли «нового» товара: та же цена и то же первое слово названия либо сходство от LOOK_SIM."""
    if not _num(it.get('price')):
        return []
    out, na = [], name_key(it.get('name')).split()
    for p in products:
        if not isinstance(p, dict) or not p.get('id') or not _num(p.get('price')) or abs(p['price'] - it['price']) > 0.004:
            continue
        nb = name_key(p.get('name')).split()
        s = name_similarity(normalize_name(it.get('name')), normalize_name(p.get('name')))
        if (na and nb and na[0] == nb[0]) or s >= LOOK_SIM:
            out.append((p, s))
    return sorted(out, key=lambda x: (-x[1], x[0]['id']))[:3]


def duplicate_warnings(news, products):
    """Предупреждения о дублях среди отмеченных «новых»: уже есть в каталоге (при применении не добавляется),
    похож на товар базы, один товар дважды среди новых."""
    out = []
    for it in news:
        label = str(it.get('name') or '?')
        dup = duplicate_of(it, products)
        if dup:
            p, why = dup
            out.append('%s: тот же товар, что «%s» (%s) — совпадают %s%s; при применении добавлен не будет' % (
                label, p.get('name'), p.get('id'), why,
                ' (в каталоге помечен удалённым — восстановите его, а не добавляйте заново)' if p.get('deleted') else ''))
            continue
        for p, s in lookalikes_of(it, products):
            out.append('%s: похож на «%s» (%s) — та же цена %s, сходство названий %.2f; проверьте, не дубль ли' % (
                label, p.get('name'), p.get('id'), money(p.get('price')), s))
    for i, a in enumerate(news):
        for b in news[i + 1:]:
            dup = duplicate_of(a, [dict(b, id='—')])
            if dup:
                out.append('два новых товара — один и тот же: «%s» и «%s» — совпадают %s; второй при применении добавлен не будет' % (
                    a.get('name'), b.get('name'), dup[1]))
    return out


def plural(n, one, few, many):
    a, b = n % 10, n % 100
    return one if a == 1 and b != 11 else few if 2 <= a <= 4 and (b < 12 or b > 14) else many


# --- validate -----------------------------------------------------------------

def validate(prop, catalog):
    """Структурная и смысловая проверка предложения → (ошибки, предупреждения)."""
    errors, warnings = [], []
    if not isinstance(prop, dict):
        return ['предложение — не JSON-объект'], warnings
    ver = prop.get('version', 1)
    if ver not in (1, 2):
        errors.append('неподдерживаемая версия предложения: %r' % (ver,))
    items = prop.get('items')
    if items is None and isinstance(prop.get('seen'), dict):
        items = []
    if not isinstance(items, list):
        return errors + ['в предложении нет массива items'], warnings
    if len(items) > MAX_ITEMS:
        errors.append('слишком много операций: %d (максимум %d)' % (len(items), MAX_ITEMS))
    idx = index_of(catalog)
    cats = {c.get('id') for c in catalog.get('categories', [])}
    if 'created' in prop and prop['created'] is not None and not cc.is_date(prop['created']):
        warnings.append('created — не дата вида YYYY-MM-DD: %r' % (prop['created'],))
    keys, total_img = set(), 0

    for n, it in enumerate(items):
        tag = 'items[%d]' % n
        if not isinstance(it, dict):
            errors.append('%s: не объект' % tag)
            continue
        op = it.get('op')
        pid = it.get('id')
        cur = idx.get(pid) if isinstance(pid, str) else None
        label = '%s (items[%d])' % (it.get('name') or (cur or {}).get('name') or '?', n)
        if op not in OPS:
            errors.append('%s: неизвестная op %r' % (label, op))
            continue
        by_name = None
        if op != 'new' and not (isinstance(pid, str) and pid in idx):
            by_name = resolve_target(it, catalog)
        if 'confidence' in it and it['confidence'] not in CONF_RANK:
            errors.append('%s: confidence %r (нужно high/medium/low)' % (label, it['confidence']))
        if 'accept' in it and not isinstance(it['accept'], bool):
            errors.append('%s: accept должен быть true/false' % label)
        key = None
        if op == 'new':
            if not str(it.get('name') or '').strip():
                errors.append('%s: у new нет названия' % label)
            if pid and not isinstance(pid, str):
                errors.append('%s: id должен быть строкой' % label)
            elif pid and pid in idx:
                errors.append('%s: id %r уже есть в каталоге' % (label, pid))
            if it.get('category') and it['category'] not in cats:
                warnings.append('%s: неизвестная категория %r — попадёт в «Другое»' % (label, it['category']))
            key = ('new', str(pid or it.get('name')).lower())
        else:
            if by_name is not None:
                key = (op, by_name['id'])
                warnings.append('%s: id не указан — сопоставлено по названию' % label)
                if op == 'remove' and by_name.get('deleted'):
                    warnings.append('%s: уже помечен удалённым' % label)
            elif not pid or not isinstance(pid, str):
                errors.append('%s: нет id, а по названию товар не найден или подходит несколько' % label)
            elif pid not in idx:
                errors.append('%s: id %r не найден в каталоге%s' % (
                    label, pid, ' — возможно, снимок устарел' if prop.get('snapshot_taken_at') else ''))
            else:
                key = (op, pid)
                if op == 'remove' and idx[pid].get('deleted'):
                    warnings.append('%s: уже помечен удалённым' % label)
                if op == 'restore' and not idx[pid].get('deleted'):
                    warnings.append('%s: не был удалён — применится как обычная правка' % label)
        if key:
            if key in keys:
                errors.append('%s: повтор операции %s' % (label, key[0]))
            keys.add(key)
        price = it.get('price')
        if op in ('new', 'price'):
            if not _num(price) or price <= 0:
                msg = '%s: цена не указана или не число (%r)' % (label, price)
                if is_accepted(it):
                    errors.append(msg + ' — применить нельзя')
                else:
                    warnings.append(msg + ' — галочка снята')
        elif price is not None and (not _num(price) or price <= 0):
            errors.append('%s: цена должна быть положительным числом (%r)' % (label, price))
        for k in EDIT_FIELDS:
            if it.get(k) is not None and not isinstance(it[k], (str, int)):
                errors.append('%s: поле %s — не строка (%r)' % (label, k, it[k]))
        if it.get('abv') is not None and not valid_abv(it['abv']):
            msg = '%s: крепость должна быть числом от %s до %s (%r)' % (label, ABV_MIN, ABV_MAX, it['abv'])
            (errors if is_accepted(it) else warnings).append(msg + (' — применить нельзя' if is_accepted(it) else ' — галочка снята'))
        for i in (it.get('issues') if isinstance(it.get('issues'), list) else []):
            if not isinstance(i, dict) or not i.get('kind'):
                errors.append('%s: issues должен быть списком объектов с kind' % label)
                break
        for ev in (it.get('evidence') if isinstance(it.get('evidence'), list) else []):
            if not isinstance(ev, dict) or not ev.get('photo'):
                errors.append('%s: evidence должен быть списком объектов с photo' % label)
                break
            if ev.get('bbox') is not None and not valid_bbox(ev['bbox']):
                warnings.append('%s: bbox должен быть [x0,y0,x1,y1] в долях 0–1000 — проигнорирован' % label)
            img = ev.get('image')
            if img is not None:
                if not isinstance(img, str) or not DATA_URI_RE.match(img):
                    errors.append('%s: evidence.image — не data-URI картинки (image/jpeg|png|webp;base64)' % label)
                else:
                    total_img += len(img)
                    if len(img) > MAX_IMG:
                        warnings.append('%s: картинка-пояснение больше %d КБ' % (label, MAX_IMG // 1024))
    news = [it for it in items if isinstance(it, dict) and it.get('op') == 'new' and is_accepted(it)]
    warnings.extend(duplicate_warnings(news, [p for p in catalog.get('products', []) if isinstance(p, dict)]))
    seen = prop.get('seen')
    if seen is not None:
        if not isinstance(seen, dict) or not isinstance(seen.get('ids'), list):
            errors.append('seen должен быть объектом {date, ids[]}')
        else:
            if seen.get('date') and not cc.is_date(seen['date']):
                warnings.append('seen.date — не дата YYYY-MM-DD: %r' % (seen['date'],))
            for pid in seen['ids']:
                if pid not in idx:
                    errors.append('seen: id %r не найден в каталоге' % (pid,))
                elif idx[pid].get('deleted'):
                    warnings.append('seen: %s помечен удалённым — дата не обновится' % (idx[pid].get('name'),))
    if total_img > 12 * 1024 * 1024:
        warnings.append('картинки-пояснения в сумме занимают %.1f МБ — файл может не вставиться в приложение' % (total_img / 1048576))
    return errors, warnings


# --- apply --------------------------------------------------------------------

def select_items(prop, sel):
    """Какие операции применять по правилам отбора sel (см. --help)."""
    chosen = []
    for it in prop.get('items') or []:
        if not isinstance(it, dict) or it.get('op') not in OPS:
            continue
        op = it['op']
        if sel.ops and op not in sel.ops:
            continue
        if op == 'remove' and not sel.include_remove:
            continue
        if sel.ids is not None and it.get('id') not in sel.ids:
            continue
        if sel.skip_ids and it.get('id') in sel.skip_ids:
            continue
        if CONF_RANK[norm_conf(it.get('confidence'))] < CONF_RANK[sel.min_conf]:
            continue
        if not sel.all and not is_accepted(it):
            continue
        chosen.append(it)
    return chosen


def _date_of(prop, override=None):
    d = override or prop.get('created')
    return d if cc.is_date(d) else datetime.date.today().isoformat()


def apply_proposal(prop, catalog, sel, date=None):
    """Применить отобранные операции к копии каталога → (новый каталог, журнал, счётчик)."""
    cat = json.loads(json.dumps(catalog))            # глубокая копия
    idx = index_of(cat)
    cats = {c.get('id') for c in cat.get('categories', [])}
    used = set(idx)
    date = _date_of(prop, date)
    log, stat = [], {op: 0 for op in OPS}
    stat['seen'] = 0

    def edit_fields(p, it):
        for k in EDIT_FIELDS:
            if isinstance(it.get(k), (str, int)) and str(it[k]).strip():
                p[k] = str(it[k]).strip()
        if it.get('category') in cats:
            p['category'] = it['category']
        if valid_abv(it.get('abv')):                 # число, не строка: EDIT_FIELDS пишет строки
            p['abv'], p['abv_src'] = abv_value(it['abv']), 'tag'
        if it.get('img'):
            p['img'] = it['img']
        if _num(it.get('price')) and it['price'] > 0:
            p['price'] = round(float(it['price']), 2)

    for it in select_items(prop, sel):
        op = it['op']
        if op == 'new':
            dup = duplicate_of(it, cat.setdefault('products', []))
            if dup:                                 # уже есть в каталоге — дубль не создаём
                log.append('! не добавлен — тот же товар, что «%s» (%s): совпадают %s' % (
                    dup[0].get('name'), dup[0].get('id'), dup[1]))
                stat['dup'] = stat.get('dup', 0) + 1
                continue
            pid = it['id'] if it.get('id') else suggest_id(it['name'], used)
            p = {'id': pid, 'name': str(it['name']).strip(),
                 'category': it['category'] if it.get('category') in cats else 'other',
                 'volume': str(it.get('volume') or ''), 'country': str(it.get('country') or ''),
                 'price': round(float(it['price']), 2), 'seen_at': date}
            if it.get('img'):
                p['img'] = it['img']
            edit_fields(p, it)
            cat.setdefault('products', []).append(p)
            used.add(pid)
            log.append('+ новый %s — %s' % (p['name'], money(p['price'])))
        else:
            p = idx.get(it['id']) if isinstance(it.get('id'), str) else None
            if p is None:
                p = resolve_target(it, cat)
            if p is None:
                log.append('! пропущено, id не найден: %r' % (it.get('id'),))
                continue
            if op == 'remove':
                p.update({'deleted': True, 'deleted_at': date,
                          'deleted_reason': str(it.get('reason') or 'нет на витрине')})
                log.append('− удалён (помечен) %s' % p.get('name'))
            elif op == 'restore':
                for k in ('deleted', 'deleted_at', 'deleted_reason'):
                    p.pop(k, None)
                edit_fields(p, it)
                p['seen_at'] = date
                log.append('↺ восстановлен %s — %s' % (p.get('name'), money(p.get('price'))))
            elif op == 'price':
                old = p.get('price')
                p['price'], p['seen_at'] = round(float(it['price']), 2), date
                log.append('~ цена %s: %s → %s' % (p.get('name'), money(old), money(p['price'])))
            else:
                changed = [k for k in EDIT_FIELDS + ('category', 'price', 'abv') if it.get(k) not in (None, '') and str(it.get(k)) != str(p.get(k))]
                edit_fields(p, it)
                p['seen_at'] = date
                log.append('✎ правка %s: %s' % (p.get('name'), ', '.join(changed) or 'дата проверки'))
        stat[op] += 1

    seen = prop.get('seen')
    if isinstance(seen, dict) and sel.seen and not sel.ids and not sel.skip_ids \
            and (sel.all or seen.get('accept', True) is not False):
        sdate = seen.get('date') if cc.is_date(seen.get('date')) else date
        touched = 0
        for pid in seen.get('ids') or []:
            p = idx.get(pid)
            if p is not None and not p.get('deleted'):
                p['seen_at'] = sdate
                touched += 1
        stat['seen'] = touched
        if touched:
            log.append('✓ проверено без изменений: %d' % touched)
    return cat, log, stat


def write_json(path, obj):
    """Записать JSON; существующий файл сохраняется как .bak."""
    path = os.path.expanduser(path)
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    if os.path.exists(path):
        shutil.copy2(path, path + '.bak')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write('\n')
    return path


# --- report -------------------------------------------------------------------

def describe(it, catalog):
    """Строка описания операции для отчёта."""
    idx = index_of(catalog)
    t = resolve_target(it, catalog) or {}
    op, parts = it.get('op'), []
    if op == 'new':
        parts.append(money(it.get('price')))
        parts += [str(it.get(k)) for k in ('volume', 'country') if it.get(k)]
        if valid_abv(it.get('abv')):
            parts.append('крепость: %s' % pct(it['abv']))
    elif op == 'price':
        parts.append('%s → %s' % (money(it.get('old_price', t.get('price'))), money(it.get('price'))))
    elif op == 'remove':
        parts.append(str(it.get('reason') or 'нет на витрине'))
    else:
        if _num(it.get('price')) and str(it.get('price')) != str(t.get('price')):
            parts.append('%s → %s' % (money(t.get('price')), money(it['price'])))
        parts += ['%s: %s → %s' % (k, t.get(k) or '—', it[k]) for k in EDIT_FIELDS if it.get(k) and str(it[k]) != str(t.get(k))]
        if valid_abv(it.get('abv')) and (not _num(t.get('abv')) or abs(t['abv'] - it['abv']) > 0.05):
            parts.append('крепость: %s → %s' % (pct(t.get('abv')), pct(it['abv'])))
        if it.get('category') and it['category'] != t.get('category'):
            parts.append('категория: %s' % it['category'])
        if not parts and op == 'update':
            parts.append('без изменений — обновить дату проверки')
    name = it.get('name') or t.get('name') or it.get('id') or '?'
    marks = [CONF_MARK[norm_conf(it.get('confidence'))]]
    if not is_accepted(it):
        marks.append('галочка снята')
    return name, '; '.join(parts), ' · '.join(marks)


def build_report(prop, catalog, md=False):
    idx = index_of(catalog)
    b = (lambda s: '**%s**' % s) if md else (lambda s: s)
    out = []
    title = 'Предложение обновления'
    if prop.get('created'):
        title += ' от ' + str(prop['created'])
    out.append(b(title))
    if prop.get('source'):
        out.append('Источник: %s' % prop['source'])
    cov = prop.get('coverage')
    if isinstance(cov, dict):
        names = {c.get('id'): c.get('name') for c in catalog.get('categories', [])}
        out.append('Покрытие: %s%s' % ('все категории' if cov.get('complete') else
                                      ', '.join(names.get(c, c) for c in cov.get('categories') or []) or 'не указано',
                                      ' — %s' % cov['note'] if cov.get('note') else ''))
    s = prop.get('summary') or {}
    items = [it for it in prop.get('items') or [] if isinstance(it, dict)]
    out.append('Итог: новых %d · восстановить %d · цены %d · правки %d · удалить %d · проверено без изменений %d' % (
        *(s.get(k, sum(1 for it in items if it.get('op') == k)) for k in ('new', 'restore', 'price', 'update', 'remove')),
        s.get('seen', len((prop.get('seen') or {}).get('ids') or []))))
    for op in OPS:
        rows = [it for it in items if it.get('op') == op]
        if not rows:
            continue
        out.append('')
        out.append(b('%s (%d)%s' % (OP_TITLE[op], len(rows), ' — галочки сняты' if op == 'remove' else '')))
        for it in rows:
            name, parts, marks = describe(it, catalog)
            sign = {'new': '+', 'restore': '↺', 'price': '~', 'update': '✎', 'remove': '−'}[op]
            out.append('  %s %s%s%s   [%s]' % (sign, name, ' — ' if parts else '', parts, marks))
    disputes = [it for it in items if it.get('issues') or norm_conf(it.get('confidence')) != 'high']
    if disputes:
        out.append('')
        out.append(b('Спорные места (%d) — проверить перед применением' % len(disputes)))
        for n, it in enumerate(disputes, 1):
            name, parts, marks = describe(it, catalog)
            out.append('  %d. %s — %s [%s]' % (n, name, parts, marks))
            for i in it.get('issues') or []:
                if isinstance(i, dict):
                    out.append('     • %s' % issue_text(i))
            for ev in (it.get('evidence') or [])[:3]:
                if isinstance(ev, dict) and ev.get('photo'):
                    out.append('     фото: %s%s' % (ev['photo'], ' (краем, частично)' if ev.get('partial') else ''))
    seen = prop.get('seen') or {}
    if seen.get('ids'):
        out.append('')
        out.append('Проверено без изменений: %d %s, дата %s%s' % (
            len(seen['ids']), plural(len(seen['ids']), 'позиция', 'позиции', 'позиций'),
            seen.get('date') or prop.get('created') or '', '' if seen.get('accept', True) else ' (галочка снята)'))
    if prop.get('note'):
        out.append('')
        out.append('Примечание: %s' % prop['note'])
    return '\n'.join(out)


# --- embed --------------------------------------------------------------------

def embed_images(prop, photos_dir, out, max_side=720):
    """Вставить картинки-пояснения (data-URI) в спорные операции → новое предложение."""
    import catalog_annotate as ca
    prop = json.loads(json.dumps(prop))
    count = 0
    for it in prop.get('items') or []:
        if not isinstance(it, dict) or not (it.get('issues') or norm_conf(it.get('confidence')) != 'high'):
            continue
        ev = next((e for e in it.get('evidence') or [] if isinstance(e, dict) and e.get('photo')), None)
        if ev is None or ev.get('image'):
            continue
        path = ca.find_photo(ev['photo'], photos_dir)
        if not path:
            continue
        quality, data = 78, None
        for side in (max_side, int(max_side * 0.75), int(max_side * 0.55)):
            img = ca.render_card(path, it, max_side=side)
            for quality in (quality, 60, 45):
                buf = io.BytesIO()
                img.save(buf, 'JPEG', quality=quality)
                data = buf.getvalue()
                if len(data) <= 350 * 1024:
                    break
            if len(data) <= 350 * 1024:
                break
        ev['image'] = 'data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')
        count += 1
    write_json(out, prop)
    return prop, count


def load_inputs(prop_path, cat_path, password=None, from_enc=False):
    with open(prop_path, encoding='utf-8') as f:
        prop = json.load(f)
    catalog = cc.load_catalog(cat_path, password, prefer='enc' if from_enc else None)
    return prop, catalog


def main():
    ap = argparse.ArgumentParser(description='Проверка и применение update-proposal.json')
    sub = ap.add_subparsers(dest='cmd', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('proposal', help='update-proposal.json')
    common.add_argument('catalog', help='каталог: JSON / data.js / catalog.enc / папка приложения')
    common.add_argument('--password', default=None, help='пароль catalog.enc или @файл с паролем')
    common.add_argument('--from-enc', action='store_true', help='в папке брать catalog.enc, а не data.js')
    sub.add_parser('validate', parents=[common], help='проверить предложение')
    p_a = sub.add_parser('apply', parents=[common], help='применить предложение к каталогу')
    p_a.add_argument('-o', '--out', default=None, help='куда писать новый каталог (без -o — только показать)')
    p_a.add_argument('--all', action='store_true', help='не смотреть на accept')
    p_a.add_argument('--include-remove', action='store_true', help='включить удаления')
    p_a.add_argument('--min-confidence', default='high', choices=CONF_RANK)
    p_a.add_argument('--ops', default=None, help='только эти операции через запятую')
    p_a.add_argument('--ids', default=None, help='только эти id через запятую')
    p_a.add_argument('--skip-ids', default=None, help='исключить эти id через запятую')
    p_a.add_argument('--no-seen', action='store_true', help='не обновлять дату проверки')
    p_a.add_argument('--date', default=None, help='дата проверки YYYY-MM-DD (иначе created из предложения)')
    p_a.add_argument('--encrypt', default=None, metavar='DIR', help='после записи зашифровать в DIR/catalog.enc')
    p_r = sub.add_parser('report', parents=[common], help='текстовый отчёт по предложению')
    p_r.add_argument('--md', action='store_true', help='вывести в Markdown')
    p_e = sub.add_parser('embed', parents=[common], help='вставить картинки-пояснения в предложение')
    p_e.add_argument('photos', help='папка с исходными фото')
    p_e.add_argument('-o', '--out', default='work/update-proposal.embed.json', help='куда писать предложение с картинками')
    p_e.add_argument('--max-side', type=int, default=720, help='большая сторона картинки-пояснения')
    args = ap.parse_args()

    def ids(s):
        return {x.strip() for x in s.split(',') if x.strip()} if s else None

    try:
        prop, catalog = load_inputs(args.proposal, args.catalog, args.password, args.from_enc)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось прочитать вход: %s' % e)

    if args.cmd == 'validate':
        errors, warnings = validate(prop, catalog)
        for w in warnings:
            print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)
        if errors:
            for e in errors:
                print('ОШИБКА: %s' % e)
            cc.die('предложение не прошло проверку: %d ошибок' % len(errors))
        n = sum(1 for it in prop.get('items') or [] if isinstance(it, dict) and is_accepted(it))
        print('OK: предложение корректно — операций %d (отмечено к применению %d), предупреждений %d' % (
            len(prop.get('items') or []), n, len(warnings)))

    elif args.cmd == 'apply':
        errors, _ = validate(prop, catalog)
        if errors:
            for e in errors:
                print('ОШИБКА: %s' % e)
            cc.die('сначала исправьте предложение (validate)')
        sel = argparse.Namespace(all=args.all, include_remove=args.include_remove, min_conf=args.min_confidence,
                                 ops=set(ids(args.ops) or ()) or None, ids=ids(args.ids), skip_ids=ids(args.skip_ids) or set(),
                                 seen=not args.no_seen)
        new_cat, log, stat = apply_proposal(prop, catalog, sel, args.date)
        print('Режим: %s' % ('запись' if args.out else 'просмотр (dry-run)'))
        print('\n'.join(log) or 'Отобрано 0 операций — измените отбор (--all, --min-confidence, --include-remove …).')
        if stat.get('dup'):
            print('Новые товары, не добавленные как дубли товаров каталога: %d' % stat['dup'])
        for w in cc.validate_catalog(new_cat):
            print('ПРЕДУПРЕЖДЕНИЕ (каталог): %s' % w)
        if args.out:
            path = write_json(args.out, new_cat)
            print('OK: записано %s (старый файл — %s.bak)' % (path, path))
            if args.encrypt:
                pwd = cc.resolve_password(args.password)
                if not pwd:
                    cc.die('--encrypt требует --password')
                enc = cc.encrypt_catalog(new_cat, pwd)
                enc_path = os.path.join(os.path.expanduser(args.encrypt), 'catalog.enc')
                with open(enc_path, 'w', encoding='utf-8') as f:
                    f.write(enc)
                if cc.decrypt_catalog(json.loads(enc), pwd) != new_cat:
                    cc.die('roundtrip-проверка не сошлась: %s' % enc_path)
                print('OK: зашифровано %s (%d байт)' % (enc_path, len(enc)))

    elif args.cmd == 'report':
        print(build_report(prop, catalog, args.md))

    elif args.cmd == 'embed':
        prop2, count = embed_images(prop, args.photos, args.out, args.max_side)
        size = os.path.getsize(os.path.expanduser(args.out))
        print('OK: %s — вставлено картинок %d, %d КБ' % (args.out, count, size // 1024))
        if size > 12 * 1024 * 1024:
            print('ПРЕДУПРЕЖДЕНИЕ: файл больше 12 МБ — приложение может не принять его')


if __name__ == '__main__':
    main()
