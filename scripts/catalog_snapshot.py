#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Снимок каталога для агента (catalog-snapshot.json, версия 2).

Использование:
  uv run --with cryptography scripts/catalog_snapshot.py <источник> [-o work/catalog-snapshot.json]
      [--password <пароль|@файл>] [--from-enc]

<источник> — JSON каталога, файл data.js, файл catalog.enc либо папка приложения
(по умолчанию из папки берётся data.js; с --from-enc — catalog.enc, нужен пароль).

Снимок компактный: без фото и служебных полей, но с id, удалёнными товарами
(deleted), датой проверки (seen_at) и крепостью (abv, если заполнена) — по нему агент
сопоставляет товары с фото и видит, у каких позиций крепость уже известна.
Такой же файл отдаёт само приложение (☰ → «Снимок для ассистента») — в него
входят и локальные правки с телефона.
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc

SNAPSHOT_VERSION = 2


def build_snapshot(catalog, taken_at=None):
    """{categories, products} → снимок версии 2 (пустые поля опускаются)."""
    taken_at = taken_at or datetime.date.today().isoformat()
    cats = [{'id': c.get('id'), 'name': c.get('name')}
            for c in catalog.get('categories', []) if c.get('id')]
    prods = []
    for p in catalog.get('products', []):
        o = {'id': p.get('id'), 'name': p.get('name'), 'category': p.get('category')}
        for k in ('volume', 'country'):
            if p.get(k):
                o[k] = p[k]
        if isinstance(p.get('abv'), (int, float)) and not isinstance(p.get('abv'), bool):
            o['abv'] = p['abv']
        price = p.get('price')
        if isinstance(price, (int, float)) and not isinstance(price, bool):
            o['price'] = price
        if p.get('code'):
            o['code'] = str(p['code'])
        if p.get('deleted'):
            o['deleted'] = True
            if p.get('deleted_at'):
                o['deleted_at'] = p['deleted_at']
        if p.get('seen_at'):
            o['seen_at'] = p['seen_at']
        prods.append(o)
    return {'version': SNAPSHOT_VERSION, 'taken_at': taken_at, 'currency': 'EUR',
            'categories': cats, 'products': prods}


def summary_line(snap):
    """Короткая строка сводки без цен (для консоли и чата)."""
    active = sum(1 for p in snap['products'] if not p.get('deleted'))
    deleted = len(snap['products']) - active
    return '%d позиций (из них удалённых: %d), %d категорий, снято %s' % (
        len(snap['products']), deleted, len(snap['categories']), snap['taken_at'])


def main():
    ap = argparse.ArgumentParser(description='Снимок каталога для агента')
    ap.add_argument('src', help='JSON каталога, data.js, catalog.enc или папка приложения')
    ap.add_argument('-o', '--out', default=None, help='куда писать (по умолчанию work/catalog-snapshot.json)')
    ap.add_argument('--password', default=None, help='пароль catalog.enc или @файл с паролем')
    ap.add_argument('--from-enc', action='store_true', help='в папке брать catalog.enc, а не data.js')
    ap.add_argument('--stdout', action='store_true', help='вывести снимок в stdout (для конвейера)')
    args = ap.parse_args()

    try:
        obj = cc.load_catalog(args.src, args.password, prefer='enc' if args.from_enc else None)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось прочитать каталог: %s' % e)
    warn = cc.validate_catalog(obj)
    for w in warn:
        print('ПРЕДУПРЕЖДЕНИЕ: %s' % w, file=sys.stderr)

    snap = build_snapshot(obj)
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    if args.stdout:
        sys.stdout.write(text + '\n')
        return
    out = os.path.expanduser(args.out or 'work/catalog-snapshot.json')
    d = os.path.dirname(out)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    print('OK: %s — %s, %d байт' % (out, summary_line(snap), len(text.encode('utf-8'))))


if __name__ == '__main__':
    main()
