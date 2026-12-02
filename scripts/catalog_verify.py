#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка catalog.enc: расшифровка паролем и валидация структуры.

Использование:
  uv run --with cryptography scripts/catalog_verify.py <dir> <пароль|@файл>
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc


def main():
    ap = argparse.ArgumentParser(description='Проверить catalog.enc')
    ap.add_argument('dir', help='папка приложения (где catalog.enc)')
    ap.add_argument('password', help='пароль каталога или @файл с паролем')
    args = ap.parse_args()
    args.password = cc.resolve_password(args.password)

    path = os.path.join(args.dir, 'catalog.enc')
    if not os.path.exists(path):
        cc.die('%s не найден' % path)
    with open(path, encoding='utf-8') as f:
        env = json.load(f)
    for k in ('v', 'it', 'salt', 'iv', 'ct'):
        if k not in env:
            cc.die('в envelope нет ключа %r' % k)
    try:
        obj = cc.decrypt_catalog(env, args.password)
    except cc.JsParseError as e:
        cc.die(str(e))
    warn = cc.validate_catalog(obj)
    print('OK: %s расшифрован — %d позиций, %d категорий (v=%s, it=%s)' %
          (path, len(obj.get('products', [])), len(obj.get('categories', [])),
           env['v'], env['it']))
    for w in warn:
        print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)


if __name__ == '__main__':
    main()
