#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Расшифровка catalog.enc в JSON-файл (источник для правок и обратного шифрования).

Использование:
  uv run --with cryptography scripts/catalog_decrypt.py <catalog.enc|папка> <пароль|@файл> <out.json>

Пароль можно передать как '@scripts/catalog-password.txt'. Плейнтекст реальных
цен пишется только в out.json — держите его вне публичного репозитория
(scripts/catalog-data/ и work/ внесены в .gitignore). В консоль цены не выводятся.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc


def main():
    ap = argparse.ArgumentParser(description='Расшифровать catalog.enc в JSON')
    ap.add_argument('src', help='файл catalog.enc или папка приложения')
    ap.add_argument('password', help='пароль каталога или @файл с паролем')
    ap.add_argument('out', help='куда написать JSON каталога')
    args = ap.parse_args()

    try:
        obj = cc.load_catalog(args.src, args.password, prefer='enc')
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось расшифровать: %s' % e)

    warn = cc.validate_catalog(obj)
    out = os.path.expanduser(args.out)
    d = os.path.dirname(out)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('OK: %s — %d позиций (из них удалённых: %d), %d категорий. Файл с открытыми ценами не публиковать.' %
          (out, len(obj.get('products', [])),
           sum(1 for p in obj.get('products', []) if p.get('deleted')),
           len(obj.get('categories', []))))
    for w in warn:
        print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)


if __name__ == '__main__':
    main()
