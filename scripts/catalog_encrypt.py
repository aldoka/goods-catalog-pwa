#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шифрование каталога в catalog.enc (пароль-гейт PWA).

Использование:
  uv run --with cryptography scripts/catalog_encrypt.py <dir> <пароль|@файл> [source.json]

Читает данные из source.json (или из <dir>/data.js) и пишет <dir>/catalog.enc.
Пароль можно передать как '@scripts/catalog-password.txt'.
Плейнтекст реальных цен в публичный репозиторий не попадает — только шифрованный
файл. Формат совместим с index.html: AES-256-GCM, PBKDF2-SHA256 (250000 итераций).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc


def main():
    ap = argparse.ArgumentParser(description='Зашифровать каталог в catalog.enc')
    ap.add_argument('dir', help='папка приложения (где data.js и catalog.enc)')
    ap.add_argument('password', help='пароль каталога или @файл с паролем (хранить отдельно от репозитория)')
    ap.add_argument('source', nargs='?', default=None,
                    help='JSON-источник {categories, products}; по умолчанию data.js')
    args = ap.parse_args()

    try:
        obj = cc.load_source(args.dir, args.source)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось прочитать источник: %s' % e)

    warn = cc.validate_catalog(obj)
    for w in warn:
        print('ПРЕДУПРЕЖДЕНИЕ: %s' % w)

    out = os.path.join(args.dir, 'catalog.enc')
    args.password = cc.resolve_password(args.password)
    enc = cc.encrypt_catalog(obj, args.password)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(enc)
    print('OK: %s (%d позиций, %d категорий, %d байт)' %
          (out, len(obj['products']), len(obj['categories']), len(enc)))

    # самопроверка: расшифровать тем же паролем
    with open(out, encoding='utf-8') as f:
        roundtrip = cc.decrypt_catalog(__import__('json').load(f), args.password)
    if roundtrip != obj:
        cc.die('roundtrip-проверка не сошлась')


if __name__ == '__main__':
    main()
