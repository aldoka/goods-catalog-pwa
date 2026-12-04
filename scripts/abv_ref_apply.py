#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Справочник крепости и страны (ответы субагентов по веб-источникам) → каталог и список на решение владельца.

Использование:
  python3 -I scripts/abv_ref_apply.py collect 'work/abv-ref/raw/*.jsonl' [--catalog JSON] [-o work/abv-ref.json] [--md]
  python3 -I scripts/abv_ref_apply.py plan [--catalog JSON] [--ref work/abv-ref.json] [-o work/abv-ref-pending.json] [--md]
  python3 -I scripts/abv_ref_apply.py plan … --apply          # записать каталог (прежний файл — .bak)

collect — собрать JSON-строки субагентов {id, abv, country, source_url, confidence, note} в один
work/abv-ref.json: id сверяются с каталогом, крепость — число, страна — слово из словаря; строка без
source_url не принимается (значения из памяти не записываются), остальное сохраняется с источниками.

plan — применить правила доверия к каталогу (крепость из ценника, abv_src "tag", справочник не перезаписывает):
  крепость: high — записывается (abv_src: "ref"); medium и low — не записывается; вне разумного предела
            для категории — не записывается; всё это и расхождения «справочник против ценника» — в pending;
  страна:   high и medium — записывается в пустое country; слово вне словаря, low и пусто — в pending.
Позиции, помеченные удалёнными, пропускаются (в приложении их не видно).
Результат plan — work/abv-ref-pending.json (что осталось на решение владельца) и отчёт; без --apply
каталог не меняется. Перешифровка catalog.enc — отдельный шаг (catalog_encrypt.py → catalog_verify.py).
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc  # noqa: E402
from abv_backfill import ABV_RANGE, abv_num, abv_text, in_range, write_catalog  # noqa: E402

CONF = ('high', 'medium', 'low')
# страна производства — по-русски, только из этого словаря
COUNTRIES = ['Шотландия', 'Ирландия', 'Великобритания', 'США', 'Франция', 'Италия', 'Испания', 'Португалия', 'Германия',
             'Нидерланды', 'Бельгия', 'Австрия', 'Греция', 'Армения', 'Украина', 'Россия', 'Польша', 'Финляндия', 'Швеция',
             'Дания', 'Эстония', 'Латвия', 'Литва', 'Чехия', 'Словакия', 'Венгрия', 'Мексика', 'Куба', 'Ямайка', 'Панама',
             'Барбадос', 'Гватемала', 'Никарагуа', 'Филиппины', 'Маврикий', 'Фиджи', 'Япония', 'Индия']
URL_RE = re.compile(r'https?://\S+', re.I)
ROW_KEYS = ('id', 'abv', 'country', 'source_url', 'confidence', 'note')


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _as_abv(v):
    """Крепость числом: 40, «40», «37,5», «40 %» → 40.0 / 37.5; не число или вне 0,5–96 → None."""
    if _num(v):
        x = float(v)
    elif isinstance(v, str):
        m = re.match(r'\s*(\d+(?:[.,]\d+)?)\s*%?\s*$', v)
        if not m:
            return None
        x = float(m.group(1).replace(',', '.'))
    else:
        return None
    return round(x, 1) if 0.5 <= x <= 96 else None


def parse_rows(text):
    """Текст ответа субагента → список словарей: JSON-строки, массив, markdown-ограждение — всё терпимо."""
    text = str(text or '').replace('```json', '```')
    rows = []
    for line in text.split('```'):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            for m in re.finditer(r'\{[^{}]*\}', line):            # JSON вперемешку с текстом
                try:
                    rows.append(json.loads(m.group(0)))
                except ValueError:
                    pass
            continue
        rows.extend(obj if isinstance(obj, list) else [obj])
    return [r for r in rows if isinstance(r, dict)]


def collect(paths, catalog):
    """Файлы ответов + каталог → (строки по id, отклонённые, замечания)."""
    ids = {p.get('id') for p in catalog.get('products', []) if p.get('id')}
    rows, rejected, notes = {}, [], []
    for path in paths:
        with open(path, encoding='utf-8') as f:
            raw = [r for r in parse_rows(f.read()) if r.get('id') is not None or r.get('abv') is not None or r.get('country')]
        if not raw:
            notes.append('%s: нет ни одной JSON-строки' % path)
        for r in raw:
            pid = str(r.get('id') or '').strip()
            country = str(r.get('country') or '')
            row = {'id': pid, 'abv': _as_abv(r.get('abv')), 'country': URL_RE.sub('', country).strip(' .;,'),
                   'source_url': ' '.join(URL_RE.findall(str(r.get('source_url') or '') + ' ' + country)),
                   'confidence': r.get('confidence') if r.get('confidence') in CONF else 'low',
                   'note': str(r.get('note') or '').strip(), 'batch': os.path.basename(path)}
            where = '%s: %s' % (os.path.basename(path), pid or '(без id)')
            if pid not in ids:
                notes.append('%s — id нет в каталоге, строка пропущена' % where)
                continue
            if (row['abv'] is not None or row['country']) and not row['source_url']:
                rejected.append(dict(row, reason='нет source_url: значение из памяти не принимается'))
                notes.append('%s — без источника, не принято (abv %r, country %r)' % (where, row['abv'], row['country']))
                row['abv'], row['country'] = None, ''
            if pid in rows and (rows[pid]['abv'] is not None or rows[pid]['country']):
                notes.append('%s — повторная строка, оставлена первая' % where)
                continue
            if row['country'] and row['country'] not in COUNTRIES:
                notes.append('%s — страна вне словаря: «%s»' % (where, row['country']))
            rows[pid] = row
    missing = sorted(ids - set(rows), key=lambda x: int(re.sub(r'\D', '', x) or 0))
    if missing:
        notes.append('нет строки для %d позиций: %s' % (len(missing), ', '.join(missing[:20]) + (' …' if len(missing) > 20 else '')))
    return rows, rejected, notes


def plan(catalog, rows):
    """Каталог + строки справочника → (новый каталог, список на решение, сводка)."""
    cat = json.loads(json.dumps(catalog))
    pending = {'conflicts': [], 'abv': [], 'country': []}
    stat = {'abv_ref': 0, 'abv_tag': 0, 'country_ref': 0, 'abv_pending': 0, 'country_pending': 0, 'no_row': 0, 'deleted': 0}
    for p in cat.get('products', []):
        if p.get('deleted'):                       # удалённые в приложении не видны — не заполняем и не перечисляем
            stat['deleted'] += 1
            continue
        row = rows.get(p.get('id'))
        name = '%s (%s)' % (p.get('name'), p.get('volume') or 'объём не указан')
        tag_abv = p.get('abv') if p.get('abv_src') == 'tag' else None
        if row is None:
            stat['no_row'] += 1
        ref_abv = row['abv'] if row else None
        if _num(tag_abv):
            stat['abv_tag'] += 1
            if _num(ref_abv) and abs(ref_abv - tag_abv) > 0.05:      # ценник — истина, расхождение — только показать
                pending['conflicts'].append({'id': p['id'], 'name': name, 'tag': tag_abv, 'ref': ref_abv, 'confidence': row['confidence'],
                                             'source_url': row['source_url'], 'note': row['note']})
        elif _num(ref_abv):
            lo, hi = ABV_RANGE.get(p.get('category'), (0.5, 96))
            if not in_range(p.get('category'), ref_abv):
                pending['abv'].append({'id': p['id'], 'name': name, 'abv': ref_abv, 'kind': 'out_of_range',
                                       'detail': '%s вне предела для категории «%s» (%s–%s)' % (abv_text(ref_abv), p.get('category'), lo, hi),
                                       'source_url': row['source_url'], 'note': row['note']})
            elif row['confidence'] == 'high':
                p['abv'], p['abv_src'] = abv_num(ref_abv), 'ref'       # high обновляет и прежнее справочное значение
                stat['abv_ref'] += 1
            elif not _num(p.get('abv')):                               # записано справочником раньше — не поднимаем заново
                pending['abv'].append({'id': p['id'], 'name': name, 'abv': ref_abv, 'kind': 'abv_' + row['confidence'],
                                       'detail': 'уверенность %s' % row['confidence'], 'source_url': row['source_url'], 'note': row['note']})
        if p.get('country'):
            continue
        ref_country = row['country'] if row else ''
        if ref_country and ref_country in COUNTRIES and row['confidence'] in ('high', 'medium'):
            p['country'] = ref_country
            stat['country_ref'] += 1
        else:                                                          # не найдена / вне словаря / уверенность low
            kind = 'none' if not ref_country else 'not_in_dict' if ref_country not in COUNTRIES else 'low'
            pending['country'].append({'id': p['id'], 'name': name, 'country': ref_country, 'kind': kind,
                                       'source_url': row['source_url'] if row else '', 'note': row['note'] if row else ''})
    stat['abv_pending'], stat['country_pending'] = len(pending['abv']), len(pending['country'])
    return cat, pending, stat


def report_md(pending, stat, rejected=(), notes=()):
    b = lambda s: '**%s**' % s
    out = [b('Справочник крепости и страны'),
           'Крепость: по ценнику %d · по справочнику (high) записано %d · на решение %d · конфликтов с ценником %d · без строки справочника %d' % (
               stat['abv_tag'], stat['abv_ref'], stat['abv_pending'], len(pending['conflicts']), stat['no_row']),
           'Страна: записано %d · на решение %d' % (stat['country_ref'], stat['country_pending'])]
    if stat['deleted']:
        out.append('Удалённые позиции (%d) пропущены' % stat['deleted'])
    out += ['', b('Строки без источника — не приняты (%d)' % len(rejected))]
    out += ['- `%s` %s: abv %s, country «%s»' % (r['id'], r['note'][:80], abv_text(r['abv']), r['country']) for r in rejected]
    out += ['', b('Расхождение с ценником (%d) — в каталоге остаётся крепость с ценника' % len(pending['conflicts']))]
    out += ['- `%s` %s — ценник %s, справочник %s (%s) %s' % (c['id'], c['name'], abv_text(c['tag']), abv_text(c['ref']), c['confidence'], c['source_url'])
            for c in pending['conflicts']]
    out += ['', b('Крепость на решение (%d)' % len(pending['abv']))]
    out += ['- `%s` %s — %s: %s %s' % (a['id'], a['name'], abv_text(a['abv']), a['detail'], a['source_url']) for a in pending['abv']]
    out += ['', b('Страна на решение (%d)' % len(pending['country']))]
    kinds = {}
    for c in pending['country']:
        kinds.setdefault(c['kind'], []).append(c)
    for kind, items in sorted(kinds.items()):
        title = {'not_in_dict': 'вне словаря — владелец решает', 'low': 'уверенность low', 'none': 'не найдена'}[kind]
        out.append('- %s (%d)' % (title, len(items)))
        for c in items:                               # без страны — с пояснением субагента (часто: страна есть, но не в словаре)
            why = ' — «%s»' % c['country'] if c['country'] else (' — %s' % c['note'][:140] if kind == 'none' and c['note'] else '')
            out.append('  - `%s` %s%s' % (c['id'], c['name'], why))
    if notes:
        out += ['', b('Замечания сборки')] + ['- %s' % n for n in notes]
    return '\n'.join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--catalog', default='scripts/catalog-data/catalog-real.json', help='каталог (JSON)')
    common.add_argument('--md', action='store_true', help='отчёт в Markdown на экран')
    c = sub.add_parser('collect', parents=[common], help='собрать ответы субагентов в work/abv-ref.json')
    c.add_argument('raw', nargs='+', help='файлы ответов (*.jsonl; маска в кавычках)')
    c.add_argument('-o', '--out', default='work/abv-ref.json')
    p = sub.add_parser('plan', parents=[common], help='применить правила доверия; с --apply — записать каталог')
    p.add_argument('--ref', default='work/abv-ref.json', help='собранный справочник')
    p.add_argument('-o', '--out', default='work/abv-ref-pending.json', help='список на решение')
    p.add_argument('--apply', action='store_true', help='записать каталог (прежний файл — .bak)')
    a = ap.parse_args(argv)
    try:
        with open(a.catalog, encoding='utf-8') as f:
            catalog = json.load(f)
    except (OSError, ValueError) as e:
        cc.die('не удалось прочитать каталог: %s' % e)
    if a.cmd == 'collect':
        paths = []
        for pat in a.raw:
            paths.extend(sorted(glob.glob(pat)) or [pat])
        try:
            rows, rejected, notes = collect(paths, catalog)
        except (OSError, ValueError) as e:
            cc.die('не удалось прочитать ответы: %s' % e)
        res = {'rows': [rows[k] for k in sorted(rows, key=lambda x: int(re.sub(r'\D', '', x) or 0))], 'rejected': rejected,
               'summary': {'rows': len(rows), 'with_abv': sum(1 for r in rows.values() if r['abv'] is not None),
                           'with_country': sum(1 for r in rows.values() if r['country']),
                           'rejected': len(rejected)}}
        d = os.path.dirname(os.path.expanduser(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(a.out, 'w', encoding='utf-8') as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
            f.write('\n')
        s = res['summary']
        print('OK: %s — файлов %d, позиций со строкой %d (с крепостью %d, со страной %d), без источника отклонено %d' % (
            a.out, len(paths), s['rows'], s['with_abv'], s['with_country'], s['rejected']))
        for n in notes:
            print('ЗАМЕЧАНИЕ: %s' % n)
        return 0
    try:
        with open(a.ref, encoding='utf-8') as f:
            ref = json.load(f)
    except (OSError, ValueError) as e:
        cc.die('не удалось прочитать %s (сначала collect): %s' % (a.ref, e))
    new_cat, pending, stat = plan(catalog, {r['id']: r for r in ref.get('rows') or []})
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(pending, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('Режим: %s' % ('запись' if a.apply else 'просмотр (без записи)'))
    print('Крепость: по ценнику %d · по справочнику (high) %d · на решение %d · конфликтов с ценником %d' % (
        stat['abv_tag'], stat['abv_ref'], stat['abv_pending'], len(pending['conflicts'])))
    print('Страна: записано %d · на решение %d · без строки справочника %d · удалённых пропущено %d' % (
        stat['country_ref'], stat['country_pending'], stat['no_row'], stat['deleted']))
    print('Список на решение: %s' % a.out)
    if a.md:
        print(report_md(pending, stat, ref.get('rejected') or []))
    if a.apply:
        for w in cc.validate_catalog(new_cat):
            print('ПРЕДУПРЕЖДЕНИЕ (каталог): %s' % w)
        write_catalog(a.catalog, new_cat)
        print('OK: %s записан (прежний файл — %s.bak)' % (a.catalog, a.catalog))
    return 0


if __name__ == '__main__':
    sys.exit(main())
