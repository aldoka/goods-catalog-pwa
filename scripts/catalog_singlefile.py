#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Автономная копия каталога одним HTML-файлом (данные и фото внутри).

Использование:
  uv run --with cryptography scripts/catalog_singlefile.py <dir> <out.html> [source.json]

Данные берутся из source.json (или data.js); фото img/… встраиваются как
data-URI. ВАЖНО: копия НЕ зашифрована (plaintext цен) — только лично,
в публичный репозиторий не публиковать. Формат повторяет сборку самого
приложения: inline-<script> заменяет <script src="data.js"></script>.
"""
import argparse
import base64
import mimetypes
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc


def to_data_uri(path):
    mime, _ = mimetypes.guess_type(path)
    if not mime:
        mime = 'application/octet-stream'
    with open(path, 'rb') as f:
        return 'data:%s;base64,%s' % (mime, base64.b64encode(f.read()).decode('ascii'))


def embed_img(img, dirpath):
    """img → data-URI (локальный img/… или https://…); иначе вернуть как есть."""
    import re
    if not img:
        return img
    if img.startswith('img/'):
        p = os.path.join(dirpath, img)
        return to_data_uri(p) if os.path.exists(p) else img
    if re.match(r'^https?://', img):
        try:
            with urllib.request.urlopen(img, timeout=20) as r:
                mime = r.headers.get_content_type()
                blob = r.read()
            return 'data:%s;base64,%s' % (mime, base64.b64encode(blob).decode('ascii'))
        except Exception as e:
            print('ПРЕДУПРЕЖДЕНИЕ: %s не скачан (%s) — останется ссылкой' % (img[:60], e))
    return img


def main():
    ap = argparse.ArgumentParser(description='Собрать автономный HTML одним файлом')
    ap.add_argument('dir', help='папка приложения (где index.html)')
    ap.add_argument('out', help='куда писать готовый .html')
    ap.add_argument('source', nargs='?', default=None, help='source.json (иначе data.js)')
    args = ap.parse_args()

    html_path = os.path.join(args.dir, 'index.html')
    with open(html_path, encoding='utf-8') as f:
        html = f.read()
    try:
        obj = cc.load_source(args.dir, args.source)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось прочитать источник: %s' % e)

    items = []
    for p in obj['products']:
        q = dict(p)
        q['img'] = embed_img(p.get('img'), args.dir)
        items.append(q)

    import datetime
    inline = ('<script>\n// Автономная сборка каталога %s — данные и фото внутри одного файла.\n'
              'const CATEGORIES = %s;\n\nconst PRODUCTS = %s;\n</script>') % (
        datetime.date.today().isoformat(),
        __import__('json').dumps(obj['categories'], ensure_ascii=False, indent=2),
        __import__('json').dumps(items, ensure_ascii=False, indent=2))
    tag = '<script src="data.js"></script>'
    if tag not in html:
        cc.die('в index.html не найден тег %r' % tag)
    html = html.replace(tag, inline)
    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(html)
    print('OK: %s (%d позиций, %d байт). Копия не зашифрована — не публиковать.' %
          (args.out, len(items), len(html)))


if __name__ == '__main__':
    main()
