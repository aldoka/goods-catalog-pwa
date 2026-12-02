#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка скилла catalog-photo-update: копия в репозитории и zip для chat.z.ai.

Использование:
  python3 -I scripts/skill_pack.py              # синхронизировать .zcode/skills → skill/ и собрать dist/*.zip
  python3 -I scripts/skill_pack.py --check      # только проверить, что копии совпадают (код 1, если нет)
  python3 -I scripts/skill_pack.py --no-zip     # только синхронизировать копию в репозитории

Рабочая копия скилла — .zcode/skills/catalog-photo-update/ (её читает ZCode),
копия в репозитории — skill/catalog-photo-update/ (для git). В zip кладутся
SKILL.md, references/, скрипты из scripts/ и UPLOAD.md с инструкцией; два
варианта: с папкой в корне архива и «плоский» (файлы в корне) — какой примет
chat.z.ai, заранее неизвестно.
"""
import argparse
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = 'catalog-photo-update'
SRC = os.path.join(ROOT, '.zcode', 'skills', NAME)
DST = os.path.join(ROOT, 'skill', NAME)
DIST = os.path.join(ROOT, 'dist')
SCRIPTS = ('catalog_common.py', 'catalog_snapshot.py', 'catalog_match.py', 'catalog_proposal.py',
           'catalog_annotate.py', 'photo_tiles.py', 'photo_crop.py', 'photo_exif.py', 'extracted_merge.py',
           'photo_tags.py')
UPLOAD_MD = u'''# Скилл «Обновление каталога по фото» — инструкция

1. Этот архив — скилл в формате Agent Skills: папка с SKILL.md и вложенными файлами.
   Если интерфейс принимает папку/zip скилла — загрузите целиком (в плоском варианте
   SKILL.md лежит в корне архива). Если скиллы загружать нельзя — откройте SKILL.md
   и вставьте его текст первым сообщением в новый чат.
2. Для каждого обновления нужен свежий снимок каталога: в приложении каталога
   ☰ → «Снимок для ассистента» → сохранить/поделиться файлом catalog-snapshot.json.
   Прикрепите его к первому сообщению вместе с фото витрин (пачками по 4–6 фото).
3. Первое сообщение: «Обнови каталог по этим фото. Дата съёмки — ДД.ММ.ГГГГ.
   Снято полностью: <перечислите витрины/категории>».
4. В ответ придут: список изменений по группам, спорные места с пояснениями и файл
   update-proposal.json. Скажите, какие группы применять, — агент пересоберёт файл.
5. Готовый файл: приложение каталога → ☰ → «Импорт предложения» → «Вставить из буфера»
   (скопируйте JSON из чата) или «Загрузить файл» → проверить галочки → «Применить».
'''


def list_files(d):
    out = []
    for dirpath, dirs, files in os.walk(d):
        dirs[:] = sorted(x for x in dirs if x != '__pycache__')
        for f in sorted(files):
            if f.endswith(('.pyc',)):
                continue
            out.append(os.path.relpath(os.path.join(dirpath, f), d))
    return out


def sync(src=SRC, dst=DST):
    """Копировать src → dst (только внутри dst; лишние файлы в dst удаляются)."""
    if not os.path.isdir(src):
        raise SystemExit('ОШИБКА: нет скилла %s' % src)
    changed = []
    for rel in list_files(src):
        s, t = os.path.join(src, rel), os.path.join(dst, rel)
        need = not os.path.exists(t)
        if not need:
            with open(s, 'rb') as a, open(t, 'rb') as b:
                need = a.read() != b.read()
        if need:
            d = os.path.dirname(t)
            if not os.path.isdir(d):
                os.makedirs(d)
            with open(s, 'rb') as a, open(t, 'wb') as b:
                b.write(a.read())
            changed.append(rel)
    for rel in list_files(dst):
        if not os.path.exists(os.path.join(src, rel)):
            os.remove(os.path.join(dst, rel))
            changed.append('−' + rel)
    return changed


def check():
    a, b = set(list_files(SRC)), set(list_files(DST))
    diffs = sorted(a.symmetric_difference(b))
    for rel in sorted(a & b):
        with open(os.path.join(SRC, rel), 'rb') as fa, open(os.path.join(DST, rel), 'rb') as fb:
            if fa.read() != fb.read():
                diffs.append(rel + ' (отличается)')
    return diffs


def build_zip():
    """Два архива в dist/: с папкой скилла в корне и плоский (файлы в корне)."""
    if not os.path.isdir(DIST):
        os.makedirs(DIST)
    entries = [(os.path.join(DST, rel), rel) for rel in list_files(DST)]
    entries += [(os.path.join(ROOT, 'scripts', s), 'scripts/' + s)
                for s in SCRIPTS if os.path.exists(os.path.join(ROOT, 'scripts', s))]
    made = []
    for flat in (False, True):
        path = os.path.join(DIST, NAME + ('-flat' if flat else '') + '.zip')
        prefix = '' if flat else NAME + '/'
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for src, rel in entries:
                z.write(src, prefix + rel)
            z.writestr(prefix + 'UPLOAD.md', UPLOAD_MD)
        made.append(path)
    return made


def main():
    ap = argparse.ArgumentParser(description='Синхронизация копии скилла и сборка zip')
    ap.add_argument('--check', action='store_true', help='только сравнить копии')
    ap.add_argument('--no-zip', action='store_true', help='не собирать zip')
    args = ap.parse_args()
    if args.check:
        diffs = check()
        if diffs:
            print('Копии скилла различаются:\n  ' + '\n  '.join(diffs))
            sys.exit(1)
        print('OK: skill/%s совпадает с .zcode/skills/%s' % (NAME, NAME))
        return
    changed = sync()
    print('Копия в репозитории: %s' % ('без изменений' if not changed else 'обновлено ' + ', '.join(changed)))
    if not args.no_zip:
        for p in build_zip():
            print('OK: %s (%d КБ)' % (p, os.path.getsize(p) // 1024))


if __name__ == '__main__':
    main()
