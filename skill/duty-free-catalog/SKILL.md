---
name: duty-free-catalog
metadata:
  author: Z.AI
  version: "1.0"
description: >
  Сопровождение личного каталога Duty Free (PWA-приложение): обновление каталога
  по фото витрин (распознавание цен → update-proposal.json), правка data.js,
  поиск и проверка товарных фото, пересборка ZIP, подсказки по хостингу.
  Триггеры: duty free, каталог, витрина, update-proposal, data.js, цены duty free.
---

# Duty Free Каталог — методика сопровождения

## Что это и где живёт

Статическое PWA-приложение (iPhone + любой браузер), без сборки и зависимостей.

- Приложение: `download/duty-free-catalog/` — `index.html` (весь UI и логика),
  `data.js` (база), `sw.js` (офлайн-кэш), `manifest.webmanifest`,
  `img/` (фото позиций), `icons/`, `update-proposal.example.json`, `README.md`.
- ZIP для пользователя: `download/duty-free-catalog.zip` (пересобирать после правок).
- Канонический репозиторий: `https://github.com/aldoka/duty-free-catalog.git`
  (GitHub Pages в корне; в ветке репозитория скилл лежит в `skill/duty-free-catalog/`).
- Скрипты обработки фото: `/home/z/my-project/scripts/` (fetch_images.py, vlm_check.py
  и др.) — переиспользовать, не писать заново.

## Правила (нарушать нельзя)

1. Приложение — один самодостаточный статический файл `index.html` + `data.js`.
   Никаких build-шагов, npm, фреймворков. Язык интерфейса — русский, цены в евро.
2. Правки логики — только в `index.html`; правки данных — только в `data.js`.
3. Если менялись файлы оболочки (index.html, sw.js, manifest) — поднять
   `const VERSION` в начале `sw.js` (например `dfc-v1` → `dfc-v2`), иначе
   iPhone продолжит работать со старым кэшем. Замена только `data.js`/фото
   версии не требует.
4. `id` существующих позиций не менять (на них завязаны proposal-операции
   и локальные правки на телефоне).
5. После любых правок: пересобрать ZIP, запушить в GitHub и проверить
   приложение в браузере (мобильный вид 375px).

## Формат data.js (кратко; полные комментарии внутри файла)

```js
const CATEGORIES = [ { id: 'whiskey', name: 'Виски' }, ... ]; // 15 категорий
const PRODUCTS = [
  { id: 'jack-daniels-07', name: "Jack Daniel's ...", category: 'whiskey',
    volume: '0.7 л', country: 'США', price: 31.50, img: 'img/jack-daniels-07.jpg' },
];
```
`img` — путь `img/<id>.jpg`, https-ссылка или data-URI. Новая категория —
просто добавить в CATEGORIES, фильтр подхватит сам.

## Обновление каталога по фото витрин (главный сценарий)

1. Пользователь присылает фото витрин (в чат, пачками по 5–8 шт).
2. Распознать позиции и цены (VLM через `z-ai` CLI / scripts/vlm_check.py).
   Нераспознанная цена → пометить `?` в note, не выдумывать.
3. Найти товарные фото (image-search через `z-ai` CLI), проверить соответствие
   (VLM), сохранить в `img/<slug>.jpg`.
4. Сопоставить с текущим data.js (по названию, регистр не важен) и выдать
   `update-proposal.json` в `download/`:

```json
{ "version": 1, "created": "ГГГГ-ММ-ДД", "source": "Терминал C, фото 1–3",
  "note": "Распознано N позиций; 2 цены не читались",
  "items": [
    { "op": "new",    "name": "...", "category": "whiskey", "volume": "0.7 л",
      "country": "...", "price": 21.9, "img": "https://..." },
    { "op": "price",  "id": "jack-daniels-07", "price": 33.5, "old_price": 31.5 },
    { "op": "update", "id": "hennessy-vs-07", "volume": "0.7 л" },
    { "op": "remove", "id": "bacardi-1l", "reason": "нет на витрине" } ] }
```

5. Пользователь в приложении: ☰ → «Импорт предложения» → diff-обзор → «Применить».
   Локальные правки живут в localStorage; зафиксировать их в базу —
   ☰ → «Экспорт data.js» → заменить файл здесь и в репозитории.

## Быстрая ориентация в новом чате

Прочитать только: этот SKILL.md → `download/duty-free-catalog/README.md` (хостинг,
форматы) → первые 25 строк `data.js`. Не пересоздавать скрипты и фото заново —
всё уже в `scripts/` и `img/`. Демо-цены в data.js — ориентиры, не реальные.
Для синхронизации в новом проекте: `git clone https://github.com/aldoka/duty-free-catalog.git`
и скопировать файлы в `download/`.
