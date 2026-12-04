#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Крепость (% об.) и объём из уже прочитанных строк ценников — в каталог, без нового прогона по фото.

Использование:
  python3 -I scripts/abv_backfill.py [work/tags] [--items 'work/items-*.json'] [--catalog JSON] [-o work/abv-backfill.json] [--md]
  python3 -I scripts/abv_backfill.py --apply [--catalog JSON] [-o work/abv-backfill.json]

Источник — work/tags/<фото>/read.json (шаг чтения ценников, references/reading-tags.md): мелкая строка
ценника вида «Коньяк Martell XO 40% 0.7л». Из строки берутся крепость (первое число с %), объём и
название. Ценник связывается с позицией каталога только при однозначном совпадении:
  1. по артикулу — 7 цифр из read.json совпадают с code ровно одной позиции каталога;
  2. по названию и объёму строки — catalog_match.score_item / decide, как в сопоставлении с каталогом;
  3. по названию и объёму позиции из work/items-<фото>.json, связанной с этим ценником рамкой price_bbox
     (когда строка не читается: «Виски ... 1л, 40%»); пути 2 и 3 указали на разные позиции — связи нет.
Цена ценника должна совпадать с ценой позиции — иначе связи нет (похожее название, другой товар).
По позиции собираются все чтения со всех фото: сходятся — крепость подтверждена; расходятся, в каталоге
уже стоит другая или значение вне разумного предела для категории — не заполняется, а идёт в отчёт.

Результат — work/abv-backfill.json (по каждой позиции: крепость, список чтений с фото и id ценника,
статус; по каждому ценнику — строка, разбор, связь); --md — отчёт текстом. --apply вносит
подтверждённое в каталог: abv (число), abv_src: "tag" и объём там, где он был пуст; прежний файл —
рядом как .bak. Перешифровка catalog.enc — отдельным шагом (catalog_encrypt.py → catalog_verify.py,
скилл goods-catalog).
"""
import argparse
import glob
import html
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc  # noqa: E402
import catalog_match as cm  # noqa: E402
import photo_ocr as po  # noqa: E402

ABV_MIN, ABV_MAX = 0.5, 96
# разумные пределы крепости по категориям (% об.); вне предела значение не записывается
ABV_RANGE = {'vodka': (35, 60), 'gin': (35, 50), 'rum': (35, 81), 'tequila': (33, 55), 'whiskey': (35, 65),
             'cognac': (35, 60), 'brandy': (35, 60), 'liqueurs': (10, 65), 'sparkling': (5, 15),
             'wine': (9, 22), 'vermouth': (9, 22)}
ABV_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*%')    # первое число с % — крепость: «40%», «37,5%», «50 %», «1л.,40%»
PACK_RE = re.compile(r'(\d+)\s*[xх×*]\s*(\d+(?:[.,]\d+)?)\s*(мл|ml|cl|кл|л|l|лт|lt)\b', re.I)
AGE_Y_RE = re.compile(r'(?<=\d)\s*(?:yo|y)\b', re.I)         # «12y», «10yo», «7 Y» — возраст выдержки, как «12 лет»
# родовое слово строки ценника → категория каталога: строка другой категории под товаром — строка соседнего ценника
# (дешёвый читатель путает id соседних кропов)
TAG_CATEGORY = {'виски': 'whiskey', 'водка': 'vodka', 'водки': 'vodka', 'ром': 'rum', 'рома': 'rum', 'джин': 'gin',
                'джина': 'gin', 'текила': 'tequila', 'текилы': 'tequila', 'коньяк': 'cognac', 'коньяка': 'cognac',
                'бренди': 'cognac', 'ликер': 'liqueurs', 'ликёр': 'liqueurs', 'ликера': 'liqueurs',
                'шампанское': 'sparkling', 'шампанского': 'sparkling', 'игристое': 'sparkling', 'игрист': 'sparkling',
                'вино': 'wine', 'вина': 'wine'}
# родовые слова мелкой строки ценника («Виски», «Игристое вино», «набор», «сладкое»): в названии позиции их нет
TAG_STOP = {'виски', 'водка', 'ром', 'джин', 'текила', 'коньяк', 'бренди', 'ликер', 'ликёр', 'шампанское',
            'игристое', 'игрист', 'вино', 'напиток', 'спиртной', 'набор', 'набора', 'сладкое', 'сладкий',
            'сухое', 'полусух', 'белое', 'розовое', 'красное', 'брют', 'пэт', 'pet', 'подарочн', 'подарочная',
            'подарочной', 'упак', 'коробка', 'коробке'}
MIN_NAME_LEN = 3                                    # название из строки короче — строка нечитаемая, не связываем


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def abv_num(x):
    """Крепость числом в формате каталога: целая — целым (40), дробная — с одним знаком (37.5)."""
    x = float(x)
    return int(x) if x.is_integer() else round(x, 1)


def abv_text(x):
    return ('%g' % float(x)).replace('.', ',') + '%' if _num(x) else '—'


def in_range(category, abv):
    lo, hi = ABV_RANGE.get(category, (ABV_MIN, ABV_MAX))
    return _num(abv) and lo <= abv <= hi


# --- разбор строки ценника -------------------------------------------------------

def fmt_volume(ml):
    """Объём в формате каталога: 700 → «0.7 л», 1000 → «1 л», 50 → «50 мл»."""
    if ml is None:
        return None
    if ml >= 100:
        return ('%g' % (ml / 1000.0)) + ' л'
    return ('%g' % ml) + ' мл'


def volume_text(s):
    """Объём из строки ценника в формате каталога: «0,7л» → «0.7 л», «2х1л» → «2 × 1 л», «1л+0,5л» → «1 л + 0.5 л»."""
    s = str(s or '').lower().replace(',', '.')
    m = PACK_RE.search(s)
    if m:
        return '%s × %s' % (m.group(1), fmt_volume(cm.volume_ml(m.group(0))))
    vols = [fmt_volume(cm.volume_ml(n + ' ' + u)) for n, u in cm.VOL_RE.findall(s)]
    if not vols:
        return None
    return '%d × %s' % (len(vols), vols[0]) if len(vols) > 1 and len(set(vols)) == 1 else ' + '.join(vols)


def tag_name(line):
    """Название из строки ценника в сравнимом виде (cm.normalize_name): без крепости, объёма и родовых слов."""
    s = html.unescape(str(line or ''))
    s = AGE_Y_RE.sub(' yo', ABV_RE.sub(' ', cm.VOL_RE.sub(' ', s)))
    return ' '.join(t for t in cm.normalize_name(s).split() if t not in TAG_STOP)


def line_category(line):
    """Категория по родовому слову начала строки («Виски …», «Набор рома …», «Вино игристое …») или None."""
    words = cm.normalize_name(ABV_RE.sub(' ', cm.VOL_RE.sub(' ', html.unescape(str(line or ''))))).split()[:4]
    if 'игрист' in words or 'игристое' in words:
        return 'sparkling'
    return next((TAG_CATEGORY[w] for w in words if w in TAG_CATEGORY), None)


def parse_line(line):
    """Мелкая строка ценника → {'abv', 'abv_raw', 'volume', 'volume_ml', 'name'}; не прочитано — None.
    Строка бывает с опечатками распознавания и в любом порядке («… 40% 0.7л», «… 1л 15%»)."""
    s = str(line or '').strip()
    m = ABV_RE.search(html.unescape(s))
    abv = round(float(m.group(1).replace(',', '.')), 1) if m else None
    if abv is not None and not ABV_MIN <= abv <= ABV_MAX:      # «100% натуральный» — не крепость
        abv = None
    return {'abv': abv,
            'abv_raw': m.group(0) if m and abv is not None else '',
            'volume': volume_text(s), 'volume_ml': cm.volume_ml(s), 'name': tag_name(s)}


# --- связь ценника с позицией ----------------------------------------------------

def tag_items(tag, items):
    """Позиции сопоставления этого фото, опирающиеся на ценник tag (по рамке price_bbox)."""
    if not tag.get('bbox'):
        return []
    return [it for it in items if any(po.same_bbox(b, tag['bbox']) for b in it['boxes'])]


def best_match(item, prods):
    """Лучший кандидат по catalog_match → (позиция или None, вердикт, замечания score_item)."""
    scored = sorted(((cm.score_item(item, p)[0], p) for p in prods), key=lambda x: -x[0])
    if not scored:
        return None, 'none', []
    best_s, best_p = scored[0]
    second_s = next((s for s, p in scored[1:] if p['id'] != best_p['id']), 0.0)
    tied = abs(second_s - best_s) < 1e-9      # два товара с тем же названием (0,5 и 1 л) при неизвестном объёме — не выбираем
    return best_p, 'ambiguous' if tied else cm.decide(best_s, second_s), cm.score_item(item, best_p)[1]


def same_price(a, b):
    return not (_num(a) and _num(b)) or abs(a - b) <= 0.005


def name_compatible(line_name, prod):
    """Название из строки ценника не противоречит позиции: есть общее слово либо заметное сходство
    («Jack Daniels Black» ~ «Jack Daniel's Tennessee Whiskey», но «Tosolini C… VVIP» ≠ «Courvoisier VSOP»)."""
    if not any(len(t) >= MIN_NAME_LEN and t.isalpha() for t in line_name.split()):   # в строке нет названых слов
        return True
    b = cm.normalize_name(prod.get('name'))
    return bool(set(line_name.split()) & set(b.split())) or cm.name_similarity(line_name, b) >= 0.5


def age_note(line_item, prod, line):
    """Расхождение возраста выдержки в строке ценника и в названии базы («Glen Grant 10 Years» против «Glen Grant 12»).
    Числа до 4 не в счёт — это количество бутылок и стаканов в наборе."""
    if not line_item:
        return ''
    real = lambda norm: {int(t) for t in norm.split() if t.isdigit() and 5 <= int(t) <= 70}
    a, b = real(line_item['name']), real(cm.normalize_name(prod.get('name')))
    return 'возраст выдержки в строке «%s» не совпадает с названием в базе «%s»' % (line, prod.get('name')) if a and b and a != b else ''


def link_tag(tag, prods, items=()):
    """Ценник → позиция каталога: (позиция или None, как найдено, почему нет, расхождение названий для отчёта).
    items — позиции шага сопоставления этого фото; используется та, что опирается на рамку ценника."""
    code = cm.code7(tag.get('code'))
    if code:
        hits = [p for p in prods if cm.code7(p.get('code')) == code]
        if len(hits) == 1:
            return hits[0], 'code', '', ''
        if len(hits) > 1:
            return None, '', 'артикул %s у нескольких позиций каталога' % code, ''
    items = tag_items(tag, items)                    # позиции сопоставления, опирающиеся на этот ценник (по рамке)
    price = tag.get('price')
    if not _num(price):
        price = next((it.get('price') for it in items if _num(it.get('price'))), None)
    lc = line_category(tag.get('line'))
    truncated = '...' in str(tag.get('line') or '').replace('…', '...')   # часть названия не читается
    name = tag.get('name') or ''
    found, near, line_item = [], None, None
    # по строке ищем только целиком прочитанную: «Finlandia …» — это может быть любой ароматизированный вариант
    if not truncated and any(len(t) >= MIN_NAME_LEN and t.isalpha() for t in name.split()):
        line_item = {'name': name, 'volume': tag.get('volume')}
        if cm.digits(tag.get('code')):
            line_item['code'] = cm.digits(tag['code'])
        prod, verdict, _ = best_match(line_item, prods)
        if verdict == 'certain':
            found.append(('line', prod))
        else:
            near = (prod, verdict)
    targets = {}
    for it in items:
        prod, verdict, _ = best_match({'name': it.get('name'), 'volume': it.get('volume')}, prods)
        if verdict == 'certain':
            targets.setdefault(prod['id'], prod)
    if len(targets) == 1:
        found.append(('item', next(iter(targets.values()))))
    elif len(targets) > 1:
        near = (None, 'ambiguous')
    # цена ценника и родное слово строки отсекают неверную связь (другой объём, соседний товар)
    ok = [(how, p) for how, p in found if same_price(price, p.get('price')) and (lc is None or p.get('category') == lc)]
    ids = {p['id'] for _, p in ok}
    if len(ids) == 1:
        hows = [how for how, _ in ok]
        prod = ok[0][1]
        if 'item' in hows and not name_compatible(name, prod):
            return None, '', 'строка ценника не похожа на «%s»: вероятно, это строка соседнего ценника' % prod.get('name'), ''
        return prod, '+'.join(dict.fromkeys(hows)), '', age_note(line_item, prod, tag.get('line'))
    if len(ids) > 1:
        return None, '', 'строка ценника и позиция сопоставления указывают на разные товары: ' + '; '.join(
            '%s (%s)' % (p.get('name'), how) for how, p in ok), ''
    wrong = next(((how, p) for how, p in found if not same_price(price, p.get('price'))), None)
    if wrong:
        return None, '', 'похоже на «%s», но цена другая: на ценнике %s, в базе %s' % (
            wrong[1].get('name'), ('%.2f' % price).replace('.', ',') if _num(price) else '—',
            ('%.2f' % wrong[1].get('price')).replace('.', ',') if _num(wrong[1].get('price')) else '—'), ''
    if found:
        return None, '', 'строка ценника — другой категории, чем «%s»: вероятно, это строка соседнего ценника' % found[0][1].get('name'), ''
    if near and near[1] == 'ambiguous':
        return None, '', 'похоже на «%s», но близки и другие позиции каталога' % near[0].get('name'), ''
    if near and near[1] != 'none':
        return None, '', 'похоже на «%s», но совпадение не однозначное' % near[0].get('name'), ''
    return None, '', 'в каталоге нет похожего товара', ''


# --- сбор чтений -----------------------------------------------------------------

def photo_rows(folder):
    """Строки ценников папки фото (id, рамка, цена, строка названия, артикул, is_tag) — как в таблице
    шага сопоставления; без шага распознавателя (нет ocr.json) — сам read.json, без рамок."""
    try:
        return po.tag_rows(folder)[0]
    except (OSError, ValueError, KeyError):
        with open(os.path.join(folder, 'read.json'), encoding='utf-8') as f:
            return [dict(r, bbox=None) for r in json.load(f) if isinstance(r, dict)]


def load_items(pattern):
    """Позиции шага сопоставления (work/items-<фото>.json) по имени фото → [{name, volume, price, boxes}]."""
    out = {}
    for path in sorted(glob.glob(pattern)) if pattern else []:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        photo = str(d.get('photo') or re.sub(r'^items-|\.json$', '', os.path.basename(path)))
        rows = out.setdefault(os.path.splitext(photo)[0], [])
        for it in d.get('items') or []:
            if isinstance(it, dict):
                rows.append({'name': it.get('name'), 'volume': it.get('volume'), 'price': it.get('price'),
                             'boxes': [e['price_bbox'] for e in it.get('evidence') or []
                                       if isinstance(e, dict) and isinstance(e.get('price_bbox'), list)]})
    return out


def position_status(pos):
    """Статус позиции по её чтениям; крепость — единственная, с которой сходятся все чтения."""
    abvs = sorted({r['abv'] for r in pos['readings'] if _num(r.get('abv'))})
    cur = pos.get('abv_in_catalog')
    if not abvs:
        pos['status'], pos['abv'], pos['reason'] = 'none', None, ''
    elif len(abvs) > 1:
        pos['status'], pos['abv'], pos['reason'] = 'conflict', None, 'чтения расходятся: ' + ' / '.join(map(abv_text, abvs))
    elif not in_range(pos.get('category'), abvs[0]):
        pos['status'], pos['abv'] = 'out_of_range', abvs[0]
        lo, hi = ABV_RANGE.get(pos.get('category'), (ABV_MIN, ABV_MAX))
        pos['reason'] = '%s вне предела для категории «%s» (%s–%s)' % (abv_text(abvs[0]), pos.get('category'), lo, hi)
    elif _num(cur) and abs(cur - abvs[0]) > 0.05:
        pos['status'], pos['abv'], pos['reason'] = 'conflict', None, 'в каталоге уже стоит %s' % abv_text(cur)
    else:
        pos['status'], pos['abv'], pos['reason'] = 'confirmed', abvs[0], ''
    vols = {r['volume'] for r in pos['readings'] if r.get('volume')}
    pos['volume_proposed'] = vols.pop() if not pos.get('volume') and len(vols) == 1 else None
    return pos


def collect(tags_root, catalog, items):
    """Все read.json + каталог → результат {summary, positions[], tags[]}."""
    prods = [p for p in catalog.get('products', []) if p.get('id')]
    positions = {p['id']: {'id': p['id'], 'name': p.get('name'), 'category': p.get('category'),
                           'volume': p.get('volume') or '', 'price': p.get('price'),
                           'abv_in_catalog': p.get('abv'), 'readings': []} for p in prods}
    tags = []
    for path in sorted(glob.glob(os.path.join(tags_root, '*', 'read.json'))):
        folder, photo = os.path.dirname(path), os.path.basename(os.path.dirname(path))
        for r in photo_rows(folder):
            if not r.get('is_tag'):
                continue
            parsed = parse_line(r.get('line'))
            tag = {'photo': photo, 'id': r['id'], 'bbox': r.get('bbox'), 'line': r.get('line') or '', 'price': r.get('price'),
                   'code': r.get('code'), **parsed}
            if parsed['abv'] is None and parsed['volume'] is None:
                tag['status'], tag['reason'] = 'unread', 'в строке нет ни крепости, ни объёма' if tag['line'] else 'строка названия не прочитана'
                tags.append(tag)
                continue
            prod, how, reason, note = link_tag(tag, prods, items.get(photo) or [])
            if prod:
                tag['status'], tag['how'], tag['target'], tag['note'] = 'linked', how, prod['id'], note
                positions[prod['id']]['readings'].append({
                    'photo': photo, 'tag': r['id'], 'how': how, 'abv': parsed['abv'], 'abv_raw': parsed['abv_raw'],
                    'volume': parsed['volume'], 'price': r.get('price'), 'line': tag['line']})
            else:
                tag['status'], tag['reason'] = 'unmatched', reason
            tags.append(tag)
    rows = [position_status(p) for p in positions.values()]
    st = [t['status'] for t in tags]
    ps = [p['status'] for p in rows]
    return {'positions': rows, 'tags': tags, 'summary': {
        'photos': len({t['photo'] for t in tags}), 'tags': len(tags),
        'tags_with_line': sum(1 for t in tags if t['line']), 'tags_with_abv': sum(1 for t in tags if _num(t.get('abv'))),
        'tags_linked': st.count('linked'), 'tags_unmatched': st.count('unmatched'), 'tags_unread': st.count('unread'),
        'positions_with_readings': sum(1 for p in rows if p['readings']),
        'confirmed': ps.count('confirmed'), 'conflict': ps.count('conflict'), 'out_of_range': ps.count('out_of_range'),
        'volume_proposed': sum(1 for p in rows if p['volume_proposed']),
        'name_mismatch': sum(1 for t in tags if t.get('note'))}}


# --- отчёт -----------------------------------------------------------------------

def position_key(p, order=None):
    """Порядок позиций в отчёте: по порядку категорий каталога, внутри категории — по номеру в id."""
    return ((order or {}).get(p.get('category'), 99), int(re.sub(r'\D', '', str(p.get('id'))) or 0), str(p.get('id')))


def report_md(res):
    s = res['summary']
    cat_name = {c.get('id'): c.get('name') for c in res.get('categories', [])}
    order = {c.get('id'): i for i, c in enumerate(res.get('categories', []))}
    out = ['**Крепость из прочитанных ценников** — %d фото, ценников %d' % (s['photos'], s['tags']),
           'Ценников со строкой названия: %d · с крепостью в строке: %d · связано с позицией: %d · не связано: %d · без крепости и объёма в строке: %d' % (
               s['tags_with_line'], s['tags_with_abv'], s['tags_linked'], s['tags_unmatched'], s['tags_unread']),
           'Позиций с чтением: %d — подтверждено %d · конфликт %d · вне предела %d; объём предложен взамен пустого: %d' % (
               s['positions_with_readings'], s['confirmed'], s['conflict'], s['out_of_range'], s['volume_proposed'])]
    by = {p['id']: p for p in res['positions']}
    how_text = {'code': 'артикул', 'line': 'строка', 'item': 'сопоставление', 'line+item': 'строка+сопоставление'}

    def readings(p):
        return '; '.join('%s №%d%s' % (r['photo'], r['tag'], ' (%s)' % how_text.get(r['how'], r['how']) if r['how'] != 'code' else '') for r in p['readings'])

    out += ['', '## Подтверждено (%d)' % s['confirmed']]
    last = None
    for p in sorted((p for p in res['positions'] if p['status'] == 'confirmed'), key=lambda p: position_key(p, order)):
        if p['category'] != last:
            out.append('- **%s**' % cat_name.get(p['category'], p['category']))
            last = p['category']
        out.append('  - `%s` %s (%s) — **%s** ← %s%s' % (
            p['id'], p['name'], p['volume'] or p['volume_proposed'] or '—', abv_text(p['abv']), readings(p),
            ' · объём был пуст' if p['volume_proposed'] else ''))
    out += ['', '## Конфликты и значения вне предела (%d) — не записаны' % (s['conflict'] + s['out_of_range'])]
    for p in res['positions']:
        if p['status'] in ('conflict', 'out_of_range'):
            out.append('- `%s` %s (%s) — %s ← %s' % (p['id'], p['name'], p['volume'] or '—', p['reason'], readings(p)))
    un = [t for t in res['tags'] if t['status'] == 'unmatched']
    out += ['', '## Ценники с крепостью, не связанные с позицией (%d)' % len(un)]
    out += ['- %s №%d %s%s ← «%s»' % (t['photo'], t['id'], '%s ' % abv_text(t['abv']) if _num(t.get('abv')) else '', t['reason'], t['line'])
            for t in un]
    notes = [t for t in res['tags'] if t.get('note')]
    if notes:
        out += ['', '## Расхождения названий (%d) — крепость записана, название сверьте' % len(notes)]
        out += ['- %s №%d → `%s` %s' % (t['photo'], t['id'], t['target'], t['note']) for t in notes]
    unread = [t for t in res['tags'] if t['status'] == 'unread' and t['line']]
    out += ['', '## Строка без крепости (%d; примеры)' % len(unread)]
    out += ['- %s №%d «%s»' % (t['photo'], t['id'], t['line']) for t in unread[:15]]
    return '\n'.join(out)


# --- применение ------------------------------------------------------------------

def apply_result(res, catalog):
    """Подтверждённые крепости (и объёмы взамен пустых) → (новый каталог, журнал, счётчики)."""
    cat = json.loads(json.dumps(catalog))
    idx = {p.get('id'): p for p in cat.get('products', []) if p.get('id')}
    log, stat = [], {'abv': 0, 'volume': 0, 'skipped': 0}
    for pos in res.get('positions') or []:
        if pos.get('status') != 'confirmed' or not _num(pos.get('abv')):
            continue
        p = idx.get(pos.get('id'))
        cur = p.get('abv') if p else None
        if p is None or not in_range(p.get('category'), pos['abv']) or (_num(cur) and abs(cur - pos['abv']) > 0.05):
            stat['skipped'] += 1
            log.append('! пропущено %s: %s' % (pos.get('id'), 'нет в каталоге' if p is None else (
                'крепость вне предела' if not in_range(p.get('category'), pos['abv']) else 'в каталоге уже другая крепость')))
            continue
        p['abv'], p['abv_src'] = abv_num(pos['abv']), 'tag'
        stat['abv'] += 1
        line = '✎ %s — крепость %s' % (p.get('name'), abv_text(p['abv']))
        if pos.get('volume_proposed') and not p.get('volume'):
            p['volume'], stat['volume'] = pos['volume_proposed'], stat['volume'] + 1
            line += ', объём %s' % p['volume']
        log.append(line)
    return cat, log, stat


def write_catalog(path, obj):
    """Записать каталог в виде файла-источника (indent=2, без завершающего перевода строки); прежний — .bak."""
    if os.path.exists(path):
        shutil.copy2(path, path + '.bak')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2))
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tags', nargs='?', default='work/tags', help='папка с read.json по фото (по умолчанию work/tags)')
    ap.add_argument('--items', default='work/items-*.json', help='маска файлов шага сопоставления (пусто — не использовать)')
    ap.add_argument('--catalog', default='scripts/catalog-data/catalog-real.json', help='каталог (JSON)')
    ap.add_argument('-o', '--out', default='work/abv-backfill.json', help='файл результата')
    ap.add_argument('--md', action='store_true', help='отчёт в Markdown на экран (без --apply — отчёт по чтениям, с ним — журнал записи)')
    ap.add_argument('--apply', action='store_true', help='внести подтверждённое из файла результата в каталог')
    a = ap.parse_args(argv)
    try:
        with open(a.catalog, encoding='utf-8') as f:
            catalog = json.load(f)
    except (OSError, ValueError) as e:
        cc.die('не удалось прочитать каталог: %s' % e)
    if a.apply:
        try:
            with open(a.out, encoding='utf-8') as f:
                res = json.load(f)
        except (OSError, ValueError) as e:
            cc.die('не удалось прочитать %s (сначала запуск без --apply): %s' % (a.out, e))
        new_cat, log, stat = apply_result(res, catalog)
        if a.md:
            print('\n'.join(log) or 'Подтверждённых значений нет')
        path = write_catalog(a.catalog, new_cat)
        print('OK: %s — крепость записана %d, объём взамен пустого %d, пропущено %d (прежний файл — %s.bak)' % (
            a.catalog, stat['abv'], stat['volume'], stat['skipped'], a.catalog))
        return 0
    res = collect(a.tags, catalog, load_items(a.items))
    res['categories'] = [{'id': c.get('id'), 'name': c.get('name')} for c in catalog.get('categories', [])]
    d = os.path.dirname(os.path.expanduser(a.out))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
        f.write('\n')
    s = res['summary']
    print('OK: %s — фото %d, ценников %d (с крепостью %d), связано %d, не связано %d' % (
        a.out, s['photos'], s['tags'], s['tags_with_abv'], s['tags_linked'], s['tags_unmatched']))
    print('Позиций: подтверждено %d · конфликт %d · вне предела %d · объём взамен пустого %d' % (
        s['confirmed'], s['conflict'], s['out_of_range'], s['volume_proposed']))
    if a.md:
        print(report_md(res))
    return 0


if __name__ == '__main__':
    sys.exit(main())
