---
name: goods-catalog
metadata:
  author: Z.AI
  version: "1.3"
description: >
  Сопровождение личного каталога товаров (PWA-приложение): правка данных, шифрование
  catalog.enc, публикация GitHub Pages, поиск и проверка товарных фото, пересборка
  offline-копии и ZIP. Само обновление по фото витрин — отдельный скилл
  catalog-photo-update (запускать в отдельном чате). Триггеры: каталог, витрина,
  data.js, catalog.enc, цены, товары, публикация.
---

# Каталог товаров (goods-catalog) — методика сопровождения

> История: приложение раньше называлось «Duty Free Каталог» (репо
> `duty-free-catalog`, кэш `dfc-v*`, ключи `dfc_*`). 2026-12-02 переименовано
> в универсальный «Каталог товаров»: репо `goods-catalog-pwa` (публичный),
> кэш `gcp-v1`, ключи `gcp_*`. Старые имена могут встречаться в истории git
> и старых скриншотах — это не баг.

## Что это и где живёт (в ЭТОМ workspace)

Статическое PWA-приложение (iPhone + любой браузер), без сборки и зависимостей.
Проект инициализирован из репозитория клонированием (2026-12-02), app-файлы —
в корне workspace.

- Приложение (корень workspace = корень Pages-сайта): `index.html` (весь UI и
  логика), `data.js` (ДЕМО-база), `sw.js` (офлайн-кэш), `manifest.webmanifest`,
  `catalog.enc` (зашифрованные РЕАЛЬНЫЕ данные), `img/` (демо-фото), `icons/`,
  `update-proposal.example.json`, `README.md`.
- Канонический репозиторий: `https://github.com/aldoka/goods-catalog-pwa`
  (публичный; GitHub Pages в корне; копия скилла — `skill/goods-catalog/`).
  Рабочая копия скилла — `.zcode/skills/goods-catalog/SKILL.md` (эта).
- Сайт: `https://aldoka.github.io/goods-catalog-pwa/` (пароль-гейт).
- Скрипты сопровождения: `scripts/` (Python, запуск через
  `uv run --with cryptography scripts/<имя>.py …`; системного node в WSL нет,
  есть только Windows node.exe — не использовать):
  - `catalog_encrypt.py <dir> <пароль> [source.json]` — читает `data.js`
    (или `source.json`) из `<dir>`, пишет `<dir>/catalog.enc`;
  - `catalog_verify.py <dir> <пароль>` — расшифровывает и проверяет структуру;
  - `catalog_decrypt.py <catalog.enc|папка> <пароль|@файл> <out.json>` — обратно в JSON;
  - `catalog_syntaxcheck.py <dir>` — проверка data.js/source.json на парсинг;
  - `catalog_singlefile.py <dir> <out.html>` — автономная копия одним файлом
    (данные + фото data-URI внутри; plaintext, только лично);
  - для обновления по фото — `photo_tiles.py`, `photo_tags.py`, `photo_ocr.py` (локальный OCR
    ценников, нужен Python 3.12: `uv run --python 3.12 --with rapidocr --with onnxruntime --with pillow
    python -I scripts/photo_ocr.py …`), `photo_crop.py`,
    `photo_exif.py`, `extracted_merge.py`, `catalog_snapshot.py`, `catalog_match.py`,
    `catalog_proposal.py` (validate/apply/report/embed), `catalog_annotate.py`
    (см. скилл catalog-photo-update), `make_item_images.py` — миниатюры
    `img/p-<id>.jpg` для позиций без фото из рамок предложений прогонов
    (заполненный `img` не трогает; 2026-12-03 им заполнены 319 позиций).
    Тесты:
    `uv run --with pytest --with pillow --with cryptography --with opencv-python-headless --with numpy python -m pytest scripts/tests -q`.
  Отдельных скриптов поиска фото и распознавания нет: фото ищутся инструментом
  image-search, распознавание — видением самой модели.
- Пароль каталога хранится отдельно, не в репозитории
  (`scripts/catalog-password.txt`, в git не добавлять).
- Реальные данные (источник для шифрования): `scripts/catalog-data/catalog-real.json`
  (формат `{categories, products}`). id исходных позиций — `v` + номер строки CSV
  владельца (пропуски — строки без цены). На 2026-12-03, после двух прогонов по фото:
  337 позиций (329 действующих, 8 помечены удалёнными), id `v2`–`v346`, 12 категорий.
  Строки CSV без цены, не внесённые в каталог, — `scripts/catalog-data/unpriced.json`.

## Правила (нарушать нельзя)

1. Приложение — один самодостаточный статический файл `index.html` + `data.js`.
   Никаких build-шагов, npm, фреймворков. Язык интерфейса — русский, цены в евро.
2. Правки логики — только в `index.html`; правки данных — только в
   `scripts/catalog-data/catalog-real.json` → шифрование в `catalog.enc`.
   `data.js` в репо всегда ДЕМО (plaintext реальных цен в публичном репо
   быть не должно).
3. Если менялись файлы оболочки (index.html, sw.js, manifest) — поднять
   `const VERSION` в начале `sw.js` (сейчас `gcp-v4` → `gcp-v5`), иначе iPhone
   продолжит работать со старым кэшем. Замена только `catalog.enc`/фото
   версии не требует (networkFirst).
4. `id` существующих позиций не менять (на них завязаны proposal-операции
   и локальные правки на телефоне).
5. После любых правок: пересобрать offline-файл и ZIP, запушить в GitHub,
   проверить приложение в браузере (375px).
6. Никаких упоминаний duty free в текстах приложения, README, manifest
   (с 2026-12-02 приложение универсальное: «Каталог товаров»).
7. Секреты (пароль каталога, GitHub-токен) в репозиторий не попадают.
8. Удаление позиции — только мягкое (`deleted: true`, товар остаётся в файле):
   по помеченным удалённым ассистент предлагает восстановление, когда товар
   возвращается на витрину. Поля `seen_at` (дата «проверено по фото») и `code`
   (артикул) — необязательные; при экспорте/шифровании их сохранять.

## Обновление каталога по фото витрин (главный сценарий)

Выполняется отдельным скиллом **`catalog-photo-update`** — запускай его в новом чате
(он читает только снимок каталога и фото, а не весь репозиторий, и не ест контекст
этого чата). Кратко, что он делает: читает фото → `work/extracted.json` →
`catalog_match.py` (черновик `work/update-proposal.json` v2 + карточки-пояснения
спорных мест) → после согласования `catalog_proposal.py apply` к источнику данных.

Роль этого скилла — только зафиксировать результат, когда пользователь просит
обновить сайт:
`uv run --with cryptography scripts/catalog_encrypt.py . @scripts/catalog-password.txt scripts/catalog-data/catalog-real.json`
→ `catalog_verify.py` → пересборка offline/ZIP → push (push — только по прямой просьбе).
Пользователь может применить то же предложение на телефоне (☰ → «Импорт предложения»):
правки останутся в localStorage устройства, пока он не сделает «Экспорт data.js».

## Быстрая ориентация в новом чате

Прочитать только: этот SKILL.md → `README.md` в корне (хостинг, форматы) →
первые 25 строк `data.js`. Не пересоздавать скрипты и фото заново — всё уже
в `scripts/` и `img/`. Демо-цены в data.js — ориентиры, не реальные.
Пересинхронизация с каноном: `git -C . pull` (workspace = клон репозитория).
Копии скиллов для git — в `skill/`; синхронизация обеих копий и zip для chat.z.ai
(собирается только catalog-photo-update): `python3 -I scripts/skill_pack.py`,
`--check` — сверить копии, не записывая.

## Локальная проверка

`python3 -m http.server 8080` в корне workspace → http://127.0.0.1:8080/
(нужен http, не file:// — иначе crypto.subtle недоступен и пароль-гейт
не заработает). Пароль — `@scripts/catalog-password.txt`; для тестов шифруйте демо-данные
в /tmp с тестовым паролем, реальный `catalog.enc` не трогайте.
