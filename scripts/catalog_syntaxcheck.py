#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка data.js (или source.json) без запуска в браузере.

Использование:
  python3 -I scripts/catalog_syntaxcheck.py <dir> [source.json]

Разбирает CATEGORIES/PRODUCTS (литералы JS читаются парсером, код не
выполняется), проверяет структуру, уникальность id, наличие файлов фото.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc


def main():
    ap = argparse.ArgumentParser(description='Синтаксическая проверка данных каталога')
    ap.add_argument('dir', help='папка приложения')
    ap.add_argument('source', nargs='?', default=None, help='source.json (иначе data.js)')
    args = ap.parse_args()

    try:
        obj = cc.load_source(args.dir, args.source)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('%s: %s' % ('источник' if args.source else 'data.js', e))
    warn = cc.validate_catalog(obj)

    for p in obj['products']:
        img = p.get('img')
        if img and img.startswith('img/'):
            if not os.path.exists(os.path.join(args.dir, img)):
                warn.append('%s: файл фото не найден: %s' % (p.get('id'), img))

    print('OK: %d позиций, %d категорий' % (len(obj['products']), len(obj['categories'])))
    if warn:
        print('Предупреждения (%d):' % len(warn))
        for w in warn:
            print('  - %s' % w)
        sys.exit(2)


if __name__ == '__main__':
    main()
