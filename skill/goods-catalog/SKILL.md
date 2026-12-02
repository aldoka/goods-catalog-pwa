---
name: duty-free-catalog
metadata:
  author: Z.AI
  version: "1.1"
description: >
  Сопровождение личного каталога товаров (PWA-приложение, переименовано из
  duty free): обновление каталога по фото витрин (распознавание цен →
  update-proposal.json), правка данных, шифрование catalog.enc, публикация
  GitHub Pages, поиск и проверка товарных фото, пересборка ZIP.
  Триггеры: duty free, каталог, витрина, update-proposal, data.js, цены, товары.
---

# Каталог товаров (goods-catalog) — методика сопровождения

> История: приложение раньше называлось «Duty Free Каталог» (репо
> `duty-free-catalog`, кэш `dfc-v*`, ключи `dfc_*`). 2026-12-02 переименовано
> в универсальный «Каталог товаров»: репо `goods-catalog-pwa` (публичный),
> кэш `gcp-v1`, ключи `gcp_*`, папка `download/goods-catalog/`. Старые имена
> могут встречаться в истории git и старых скриншотах — это не баг.

## Что это и где живёт

Статическое PWA-приложение (iPhone + любой браузер), без сборки и зависимостей.

- Приложение: `download/goods-catalog/` — `index.html` (весь UI и логика),
  `data.js` (ДЕМО-база), `sw.js` (офлайн-кэш), `manifest.webmanifest`,
  `catalog.enc` (зашифрованные РЕАЛЬНЫЕ данные), `img/` (демо-фото), `icons/`,
  `update-proposal.example.json`, `README.md`.
- ZIP для пользователя: `download/goods-catalog.zip` (пересобирать после правок).
- Автономная копия одним файлом: `download/goods-catalog-offline.html`
  (реальные данные в plaintext — только лично, не в репо).
- Канонический репозиторий: `https://github.com/aldoka/goods-catalog-pwa`
  (публичный; GitHub Pages в корне; копия скилла в ветке — `skill/goods-catalog/`).
- Сайт: `https://aldoka.github.io/goods-catalog-pwa/` (пароль-гейт).
- Скрипты: `/home/z/my-project/scripts/` — `catalog_encrypt.js <dir> <пароль> [source.json]`,
  `catalog_verify.js`, `catalog_singlefile.js <dir> <out> [source.json]`,
  `catalog_syntaxcheck.js`, `csv2catalog.py` (CSV витрины → JSON), а также
  fetch_images.py, vlm_check.py — переиспользовать, не писать заново.
- Пароль каталога хранится отдельно, не в репозитории.
- Реальные данные (источник для шифрования): `scripts/catalog-data/catalog-real.json`
  — 103 позиции (id `v1`–`v103`, 5 категорий: sparkling/cognac/vodka_premium/vodka/liqueurs).
  Позиции без распознанных цен: `scripts/catalog-data/unpriced.json`.
- Токен GitHub не публикуется.

## Правила (нарушать нельзя)

1. Приложение — один самодостаточный статический файл `index.html` + `data.js`.
   Никаких build-шагов, npm, фреймворков. Язык интерфейса — русский, цены в евро.
2. Правки логики — только в `index.html`; правки данных — только в
   `scripts/catalog-data/catalog-real.json` → шифрование в `catalog.enc`.
   `data.js` в репо всегда ДЕМО (plaintext реальных цен в публичном репо быть не должно).
3. Если менялись файлы оболочки (index.html, sw.js, manifest) — поднять
   `const VERSION` в начале `sw.js` (сейчас `gcp-v1` → `gcp-v2`), иначе iPhone
   продолжит работать со старым кэшем. Замена только `catalog.enc`/фото
   версии не требует (networkFirst).
4. `id` существующих позиций не менять (на них завязаны proposal-операции
   и локальные правки на телефоне).
5. После любых правок: пересобрать ZIP и offline-файл, запушить в GitHub
   (stage: `scripts/github-stage`), проверить приложение в браузере (375px).
6. В текстах приложения, README, manifest — никаких упоминаний duty free
   (с 2026-12-02 приложение универсальное: «Каталог товаров»).

## Обновление каталога по фото витрин (главный сценарий)

1. Пользователь присылает фото витрин (в чат, пачками по 5–8 шт).
2. Распознать позиции и цены (VLM через `z-ai` CLI / scripts/vlm_check.py).
   Нераспознанная цена → не выдумывать: позиция идёт в unpriced.json / note.
3. Найти товарные фото (image-search через `z-ai` CLI), проверить соответствие
   (VLM), сохранить в `img/<slug>.jpg` и добавить в SHELL в `sw.js`.
4. Обновить `scripts/catalog-data/catalog-real.json` (или выдать
   `update-proposal.json` для импорта в приложении), затем:
   `node scripts/catalog_encrypt.js download/goods-catalog "$(cat scripts/catalog-password.txt)" scripts/catalog-data/catalog-real.json`
   → `catalog_verify.js` → пересборка offline/ZIP → push.

## Быстрая ориентация в новом чате

Прочитать только: этот SKILL.md → `download/goods-catalog/README.md` (хостинг,
форматы) → первые 25 строк `data.js`. Не пересоздавать скрипты и фото заново —
всё уже в `scripts/` и `img/`. Демо-цены в data.js — ориентиры, не реальные.
Для синхронизации в новом проекте: `git clone https://github.com/aldoka/goods-catalog-pwa.git`
и скопировать файлы в `download/`.
