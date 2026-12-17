#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сопоставление распознанного на фото с каталогом → черновик предложения v2.

Использование:
  python3 -I scripts/catalog_match.py <extracted.json> <снимок|каталог> [-o work/update-proposal.json]
      [--report work/match-report.json] [--date YYYY-MM-DD]

extracted.json — что агент прочитал на фото (формат описан в скилле
catalog-photo-update, references/extraction.md). Второй аргумент — снимок
каталога (catalog-snapshot.json) или сам каталог (JSON / data.js / catalog.enc).

Сопоставление детерминированное: нормализованные название и объём, возраст,
артикул, проверка правдоподобия цены. Крепость (abv) из строки ценника проходит
в предложение: для совпавшего товара — дополнить пустую или предложить с ценника
при расхождении (abv_mismatch), для нового — полем операции. Неоднозначное не угадывается, а помечается
для разбора агентом (issues + кандидаты в отчёте). Черновик ничего не меняет:
применение — catalog_proposal.py apply либо импорт файла в приложении.
"""
import argparse
import datetime
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog_common as cc
import catalog_snapshot as cs

CONF_ORDER = {'low': 0, 'medium': 1, 'high': 2}
HIGH, MIN_SCORE, MARGIN = 0.86, 0.60, 0.10      # порог сходства и отрыв от 2-го кандидата
CODE_NAME_SIM = 0.60                             # совпал 7-значный артикул, но название похоже слабее — правка имени
PRICE_RATIO = (0.4, 1.6)                        # цена вне этого диапазона к базовой — спор
REMOVE_SHARE = 0.30                             # больше 30% удалений в категории — спор
COVER_MATCH = 0.70                              # авто-покрытие: найдено ≥70% товаров категории
LOOK_SIM = 0.50                                 # новый товар с таким сходством и той же ценой — возможный дубль товара базы

STOP = {'the', 'of', 'and', 'de', 'la', 'le', 'di', 'da', 'a', 'an', 'y', 'и', 'в', 'во', 'с', 'со', 'к', 'на'}
AGE_UNITS = {'лет', 'года', 'год', 'yo', 'years', 'year', 'old', 'ans', 'anos'}
VOL_RE = re.compile(r'(\d+(?:[.,]\d+)?)\s*(мл|ml|cl|кл|л|l|лт|lt)\b', re.I)
PACK_RE = re.compile(r'(\d+)\s*[x×х]\s*(\d+(?:[.,]\d+)?)\s*(мл|ml|cl|кл|л|l|лт|lt)\b', re.I)   # набор «2x1 л»
TRANSLIT = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
                    ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'i', 'k', 'l', 'm', 'n', 'o', 'p',
                     'r', 's', 't', 'u', 'f', 'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya']))

# замечания агента, которые не мешают считать позицию подтверждённой без изменений
SOFT_ISSUES = {'tag_date_unreadable', 'code_unreadable', 'edge_partial'}
# человеческие названия видов замечаний — общий словарь для предложения, отчётов и картинок
KIND_TEXT = {
    'price_unclear': 'цена читается неуверенно', 'price_unknown': 'цена не читается',
    'price_invalid': 'цена в нераспознаваемом виде', 'price_outlier': 'цена сильно отличается от базы',
    'duplicate_price_conflict': 'на разных фото разные цены',
    'price_conflict': 'распознаватель и читатель прочитали цену по-разному',
    'price_ocr_uncertain': 'строку цены собрал только читатель', 'name_unclear': 'название читается неуверенно',
    'name_unknown': 'название не прочитано', 'volume_unclear': 'объём разобран неуверенно',
    'volume_unknown': 'объём не виден', 'volume_mismatch': 'другой объём, чем в базе',
    'age_mismatch': 'другой возраст выдержки', 'tag_ambiguous': 'неясно, какой ценник к какому товару',
    'tag_date_unreadable': 'дата на ценнике не читается', 'code_unclear': 'артикул читается неуверенно',
    'code_unreadable': 'артикул не читается', 'code_conflict': 'артикул не совпадает с базой',
    'abv_conflict': 'крепость на разных фото разная', 'abv_mismatch': 'крепость на ценнике отличается от базы',
    'code_name_conflict': 'артикул совпадает, а название нет', 'match_ambiguous': 'похожи несколько товаров из базы',
    'no_match': 'в базе нет такого товара', 'edge_partial': 'товар попал в кадр частично',
    'duplicate_suspect': 'возможный дубль', 'low_resolution': 'мелко или размыто',
    'glare': 'блик', 'occlusion': 'закрыт другим товаром', 'currency': 'валюта не евро',
    'coverage_doubt': 'возможно, витрина снята не полностью', 'coverage_inferred': 'покрытие оценено автоматически',
    'confidence_missing': 'уверенность не указана', 'unclear': 'нечитаемо',
}


def money(v):
    return ('%.2f €' % float(v)).replace('.', ',') if _num(v) else '—'


def pct(v):
    """Крепость одной строкой: 40 → «40%», 37.5 → «37,5%»."""
    return ('%g%%' % float(v)).replace('.', ',') if _num(v) else '—'


def issue_text(issue):
    """Замечание одной строкой: пояснение, если оно уже самодостаточное, иначе «вид: пояснение»."""
    if not isinstance(issue, dict):
        return str(issue)
    kind = str(issue.get('kind') or 'unclear')
    label, note = KIND_TEXT.get(kind, kind), str(issue.get('note') or '').strip()
    if not note:
        text = label
    elif note.startswith(label):
        text = note
    else:
        text = '%s: %s' % (label, note)
    alts = [v for key in ('alternatives', 'candidates') for v in (issue.get(key) or [])]
    if alts:
        vals = [money(v) if kind.startswith('price') and _num(v) else pct(v) if kind.startswith('abv') and _num(v) else str(v)
                for v in alts]
        text += ' (варианты: %s)' % ' / '.join(vals)
    return text


# --- нормализация -------------------------------------------------------------

def normalize_name(s):
    """Название к сравнимому виду: нижний регистр, без диакритики, объёма и стоп-слов."""
    s = unicodedata.normalize('NFKD', str(s or '').lower())
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r'[\u2019\'`]', '', s)                     # jack daniel's → jack daniels
    s = re.sub(r'(?:\d+\s*[x×х]\s*)?\d+(?:[.,]\d+)?\s*(мл|ml|cl|кл|л|l|лт|lt)\b', ' ', s)   # объём внутри названия: 0.7l, 700 ml, «2x1 л» целиком
    s = re.sub(r'\b\d+[.,]\d+\b', ' ', s)                 # десятичное число без единицы: 0,7
    s = re.sub(r'[^a-zа-я0-9]+', ' ', s)
    return ' '.join(t for t in s.split() if t not in STOP and t not in AGE_UNITS)


def volume_ml(s):
    """Объём одной бутылки в миллилитрах: '0,7 л' / '70cl' / '700 ml' → 700; не распознан → None.
    У набора («2x1 л») — объём одной бутылки; число бутылок различает volume_key."""
    m = VOL_RE.search(str(s or '').lower().replace(',', '.'))
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2).lower()
    if unit in ('л', 'l', 'лт', 'lt'):
        return round(n * 1000)
    if unit in ('cl', 'кл'):
        return round(n * 10)
    return round(n)


def volume_key(s):
    """Объём к сравнению: (миллилитры одной бутылки, бутылок в наборе) — «0,7 л» → (700, 1), «2x1 л» → (1000, 2).
    Набор и одиночная бутылка того же объёма дают разные ключи; не распознан → None."""
    s = str(s or '').lower().replace(',', '.')
    pack = PACK_RE.search(s)
    m = pack or VOL_RE.search(s)
    if not m:
        return None
    n, unit = float(m.group(2 if pack else 1)), m.group(3 if pack else 2).lower()
    if unit in ('л', 'l', 'лт', 'lt'):
        ml = n * 1000
    elif unit in ('cl', 'кл'):
        ml = n * 10
    else:
        ml = n
    return round(ml), int(pack.group(1)) if pack else 1


def ages(norm_name):
    """Числа 1–70 в названии (возраст выдержки и подобные различающие признаки)."""
    return {int(t) for t in norm_name.split() if t.isdigit() and 1 <= int(t) <= 70}


def digits(v):
    s = re.sub(r'\D', '', str(v)) if v is not None else ''
    return s or None


def code7(v):
    """7-значный артикул (только цифры) или None — такие артикулы читает шаг v2 и хранит каталог."""
    s = digits(v)
    return s if s and len(s) == 7 else None


def slugify(name):
    s = ''.join(TRANSLIT.get(ch, ch) for ch in str(name or '').lower())
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-')[:48].strip('-') or 'item'


# варианты латинской записи одного звука: кириллица переводится буква в букву («Хавана» → khavana),
# а на этикетке пишут иначе (Havana); после подстановки ключ с обеих сторон одинаков
LATIN_FIX = (('kh', 'h'), ('ph', 'f'), ('ts', 'c'), ('kl', 'cl'), ('yu', 'u'), ('ju', 'u'), ('yo', 'o'), ('ij', 'y'),
             ('w', 'v'))


def name_key(s):
    """Название к сравнимому виду латиницей: «Класична» и «Klasichna», «Хавана Клуб» и «Havana Club» дают один ключ
    или почти один; стоп-слова и возраст снимаются и после перевода."""
    t = slugify(normalize_name(s))
    for a, b in LATIN_FIX:
        t = t.replace(a, b)
    return normalize_name(t.replace('-', ' '))


def suggest_id(name, used):
    """Свободный id из названия: jameson-irish-whiskey, jameson-irish-whiskey-2, …"""
    base, i = slugify(name), 1
    cand = base
    while cand in used:
        i += 1
        cand = '%s-%d' % (base, i)
    return cand


def valid_bbox(b):
    """Рамка [x0,y0,x1,y1] в долях 0–1000 или None."""
    if not (isinstance(b, (list, tuple)) and len(b) == 4):
        return None
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in b):
        return None
    x0, y0, x1, y1 = [int(round(x)) for x in b]
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        return None
    return [x0, y0, x1, y1]


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def sanitize_issues(raw):
    out = []
    for it in (raw if isinstance(raw, list) else [])[:12]:
        if not isinstance(it, dict):
            continue
        o = {'kind': str(it.get('kind') or 'unclear')[:40]}
        if it.get('note'):
            o['note'] = str(it['note'])[:400]
        b = valid_bbox(it.get('bbox'))
        if b:
            o['bbox'] = b
        for key in ('alternatives', 'candidates'):
            vals = it.get(key)
            if isinstance(vals, list) and vals:
                o[key] = [v for v in vals[:6] if isinstance(v, (int, float, str)) and not isinstance(v, bool)]
        out.append(o)
    return out


def sanitize_evidence(raw):
    out = []
    for ev in (raw if isinstance(raw, list) else [])[:12]:
        if not isinstance(ev, dict) or not ev.get('photo'):
            continue
        o = {'photo': str(ev['photo'])[:120]}
        for k in ('bbox', 'price_bbox'):
            b = valid_bbox(ev.get(k))
            if b:
                o[k] = b
        if ev.get('partial'):
            o['partial'] = True
        out.append(o)
    return out


def clean_conf(c):
    return c if c in CONF_ORDER else None


def min_conf(a, b):
    return a if CONF_ORDER[a] <= CONF_ORDER[b] else b


# --- оценка сходства ----------------------------------------------------------

def _sim(a, b):
    """Посимвольное сходство и перекрытие слов, с бонусом за вложенность короткого названия в полное."""
    ta, tb = set(a.split()), set(b.split())
    inter = len(ta & tb)
    s = 0.55 * SequenceMatcher(None, a, b).ratio() + 0.45 * inter / len(ta | tb)
    if ta <= tb or tb <= ta:                       # короткое название на ценнике — часть полного
        s = max(s, 0.78 + 0.22 * inter / max(len(ta), len(tb)))
    return s


def name_similarity(a, b):
    """0..1: комбинация SequenceMatcher и перекрытия токенов, с бонусом за вложенность. Название, записанное
    кириллицей и латиницей («Класична» / «Klasichna»), — то же название."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    s = _sim(a, b)
    ka, kb = name_key(a), name_key(b)
    if ka and kb and (ka != a or kb != b):
        s = max(s, 1.0 if ka == kb else _sim(ka, kb))
    return s


def score_item(item, prod):
    """Сходство распознанной позиции с товаром каталога → (0..1, список замечаний kind)."""
    a, b = normalize_name(item.get('name')), normalize_name(prod.get('name'))
    sim = name_similarity(a, b)
    notes = []
    code_i, code_p = digits(item.get('code')), digits(prod.get('code'))
    if code_i and code_p and code_i == code_p:
        if code7(code_i):
            # одинаковый 7-значный артикул — товар тот же независимо от названий (мелкая строка ценника
            # и название в базе расходятся); заметное расхождение → правка имени, а не другой товар
            return 1.0, ([] if sim >= CODE_NAME_SIM else ['code_name_conflict'])
        return (1.0, notes) if sim >= 0.3 else (sim, ['code_name_conflict'])
    s = sim
    if code_i and code_p and code_i != code_p:
        s *= 0.85
        notes.append('code_conflict')
    ai, ap = ages(a), ages(b)
    if ai and ap and ai != ap:
        s *= 0.6
        notes.append('age_mismatch')
    elif bool(ai) != bool(ap):
        s *= 0.93
    vi, vp = volume_key(item.get('volume')), volume_key(prod.get('volume'))
    if vi is not None and vp is not None and vi != vp:
        s *= 0.72
        notes.append('volume_mismatch')
    if item.get('category') and prod.get('category') and item['category'] != prod['category']:
        s *= 0.92
        notes.append('category_mismatch')
    return s, notes


def decide(best, second):
    """certain — надёжное совпадение; ambiguous — есть близкие варианты; none — не этот товар."""
    if best >= 0.999 or (best >= HIGH and best - second >= MARGIN):
        return 'certain'
    return 'ambiguous' if best >= MIN_SCORE else 'none'


def _variant_apart(same, new):
    """Две записи претендуют на один товар базы, но это разные варианты товара: объёмы разные, или название
    одной — только часть названия другой («Jim Beam» против «Jim Beam Honey»). Слитая с соседом запись
    исчезает из предложения. Возвращает запись, которую отделить (в новый товар со спором), или None.
    Товару базы принадлежит надёжная запись; если обе ненадёжные — первая."""
    sure_same = same['verdict'] == 'certain' and new['verdict'] != 'certain'
    sure_new = new['verdict'] == 'certain' and same['verdict'] != 'certain'
    if not (sure_same or sure_new):
        if same['verdict'] == 'certain' or new['verdict'] == 'certain':
            return None                                    # обе надёжные — тот же товар, читанный дважды
        sure_same, sure_new, other = False, False, new
    else:
        other = new if sure_same else same
    ta, tb = (set(name_key(r['it'].get('name')).split()) for r in (same, new))
    va, vb = (volume_key(r['it'].get('volume')) for r in (same, new))
    diff_name = bool(ta) and bool(tb) and ta != tb and (ta < tb or tb < ta)
    diff_vol = va is not None and vb is not None and va != vb
    if (diff_name and (sure_same or sure_new)) or diff_vol:
        return other
    return None


# --- сборка предложения -------------------------------------------------------

def _dedup(items):
    """Одна и та же позиция на нескольких фото → одна запись (сравнение по названию латиницей и объёму)."""
    out, index = [], {}
    for it in items:
        if not isinstance(it, dict):
            continue
        key = (name_key(it.get('name')), volume_key(it.get('volume')))
        first = index.get(key) if key[0] else None
        if first is None:
            out.append(dict(it))
            if key[0]:
                index[key] = out[-1]
            continue
        _merge_items(first, it)
    return out


def _kinds(it):
    return {i.get('kind') for i in it.get('issues') or [] if isinstance(i, dict)}


# каких полей касается каждое замечание распознавателя. Надёжное чтение поля на одном фото снимает
# замечания другого фото об этом поле: там товар срезан краем кадра или ценник за кадром — поле
# просто не читалось, а не прочиталось иначе
FIELD_ISSUES = {
    'name': ('name_unclear', 'name_unknown'),
    'volume': ('volume_unknown', 'volume_unclear'),
    'price': ('price_unknown', 'price_invalid', 'price_unclear', 'price_conflict', 'price_ocr_uncertain',
              'tag_ambiguous'),
    'code': ('code_unclear', 'code_unreadable', 'code_conflict', 'code_name_conflict'),
}
VIEW_ISSUES = ('glare', 'low_resolution', 'occlusion', 'edge_partial')   # условия съёмки, не результат чтения
FIELD_KINDS = set(k for ks in FIELD_ISSUES.values() for k in ks)


def _reliable(it, field):
    """Запись прочитала поле надёжно: значение есть и замечаний об этом поле нет."""
    if _kinds(it) & set(FIELD_ISSUES[field]):
        return False
    if field == 'name':
        return bool(str(it.get('name') or '').strip())
    if field == 'volume':
        return volume_ml(it.get('volume')) is not None
    if field == 'price':
        return _num(it.get('price')) and it['price'] > 0
    return code7(it.get('code')) is not None and it.get('code_confidence') == 'high'


def _merged_issues(a, b, rel):
    """Замечания двух записей одного товара: где поле прочитано надёжно (rel) — замечания об этом поле
    не переносятся; замечания о съёмке уходят вместе с последним замечанием о поле своей записи.
    Повторы (вид, пояснение, рамка, варианты) схлопываются."""
    out, seen = [], set()
    for issues in (a, b):
        had = any(isinstance(i, dict) and i.get('kind') in FIELD_KINDS for i in issues)
        kept = []
        for i in issues:
            if isinstance(i, dict) and any(i.get('kind') in kinds and rel[f] for f, kinds in FIELD_ISSUES.items()):
                continue
            kept.append(i)
        if had and not any(isinstance(i, dict) and i.get('kind') in FIELD_KINDS for i in kept):
            kept = [i for i in kept if not (isinstance(i, dict) and i.get('kind') in VIEW_ISSUES)]
        for i in kept:
            key = (i.get('kind'), str(i.get('note') or ''), tuple(i.get('bbox') or ()),
                   tuple(i.get('alternatives') or ()), tuple(i.get('candidates') or ())) if isinstance(i, dict) \
                else repr(i)
            if key not in seen:
                seen.add(key)
                out.append(i)
    return out


def _whole(it):
    """Хотя бы один кадр записи показывает товар целиком (не partial)."""
    return any(isinstance(e, dict) and not e.get('partial') for e in it.get('evidence') or [])


def _source(first, it, field):
    """Чьё значение поля взять: у записи, прочитавшей его надёжно; обе прочитали — у записи с целым кадром;
    иначе — у первой."""
    if _reliable(it, field) and (not _reliable(first, field) or (_whole(it) and not _whole(first))):
        return it
    return first


def _merge_items(first, it):
    """it — то же самое, что first, на другом фото: собрать свидетельства вместе.

    Полный вид товара главный: его кадры стоят первыми, его название, объём и артикул — в записи,
    когда у другого кадра они не читались. Замечания записи, у которой поле не читалось, в общую
    запись не переходят (FIELD_ISSUES); разные цены или крепость — не выбираем, а помечаем
    (duplicate_price_conflict, abv_conflict)."""
    src = {f: _source(first, it, f) for f in ('name', 'volume', 'code')}
    rel = {f: (_reliable(first, f) or _reliable(it, f)) for f in FIELD_ISSUES}
    first['evidence'] = sorted((first.get('evidence') or []) + (it.get('evidence') or []),
                               key=lambda e: bool(e.get('partial')))      # полный вид первым
    first['issues'] = _merged_issues(first.get('issues') or [], it.get('issues') or [], rel)
    c1, c2 = clean_conf(first.get('confidence')), clean_conf(it.get('confidence'))
    if c2 and (c1 is None or CONF_ORDER[c2] > CONF_ORDER[c1]):
        first['confidence'] = c2
    for field, s in src.items():
        if s.get(field) and (s is it or not first.get(field)):
            first[field] = s[field]
            if field == 'code':
                first['code_confidence'] = s.get('code_confidence')
    for k in ('category', 'country'):
        if not first.get(k) and it.get(k):
            first[k] = it[k]
    a1, a2 = first.get('abv'), it.get('abv')
    if _num(a2) and not any(isinstance(i, dict) and i.get('kind') == 'abv_conflict' for i in first.get('issues') or []):
        if not _num(a1):                              # крепость с другого фото: пустую заполняем
            first['abv'] = a2
        elif abs(a1 - a2) > 0.05:                     # разошлась — не выбираем, а помечаем; ценник и цена при этом не затронуты
            first.setdefault('issues', []).append({
                'kind': 'abv_conflict', 'alternatives': [a1, a2],
                'note': 'крепость этой позиции прочитана по-разному: %s и %s' % (pct(a1), pct(a2))})
            first['abv'], first['confidence'] = None, min_conf(clean_conf(first.get('confidence')) or 'medium', 'medium')
    p1, p2 = first.get('price'), it.get('price')
    if _num(p2):
        if _num(p1) and abs(p1 - p2) > 0.004:
            first.setdefault('issues', []).append({
                'kind': 'duplicate_price_conflict', 'alternatives': [p1, p2],
                'note': 'эта позиция прочитана дважды с разными ценами: %s и %s' % (money(p1), money(p2))})
            first['price'], first['confidence'] = None, 'low'    # конфликт цен надёжным не бывает
        elif not _num(p1):
            first['price'] = p2


def _coverage(extracted, prods, matched_ids, cat_ids):
    """Какие категории сняты полностью: из extracted.coverage или автоматически (≥70% найдено)."""
    cov = extracted.get('coverage')
    if isinstance(cov, dict):
        if cov.get('complete'):
            return set(cat_ids), {'complete': True, 'categories': list(cat_ids), 'note': cov.get('note', '')}, False
        cats = {c for c in (cov.get('categories') or []) if c in cat_ids}
        return cats, {'complete': False, 'categories': sorted(cats), 'note': cov.get('note', '')}, False
    per = defaultdict(lambda: [0, 0])
    for p in prods:
        if not p.get('deleted'):
            per[p['category']][0] += 1
            if p['id'] in matched_ids:
                per[p['category']][1] += 1
    cats = {c for c, (n, m) in per.items() if m / n >= COVER_MATCH}
    return cats, {'complete': False, 'categories': sorted(cats),
                  'note': 'покрытие определено автоматически: категории, где найдено ≥%d%% товаров'
                          % int(COVER_MATCH * 100)}, True


def build_proposal(extracted, snap, date=None):
    """extracted (что на фото) + снимок каталога → (предложение v2, отчёт сопоставления)."""
    date = date or extracted.get('created') or datetime.date.today().isoformat()
    cat_ids = [c['id'] for c in snap.get('categories', []) if c.get('id')]
    cat_name = {c['id']: c.get('name', c['id']) for c in snap.get('categories', []) if c.get('id')}

    def cat_key(c):     # порядок категорий как в каталоге; категории, которой в каталоге нет, — в конец
        return (cat_ids.index(c), '') if c in cat_ids else (len(cat_ids), c)

    prods = [p for p in snap.get('products', []) if p.get('id')]
    items = _dedup(extracted.get('items') or [])
    report = {'date': date, 'items': [], 'hold_ids': [], 'notes': []}

    # 1) для каждой распознанной позиции — лучший и второй кандидаты
    assessed = []
    for it in items:
        scored = sorted(((score_item(it, p)[0], p) for p in prods), key=lambda x: -x[0])
        best_s, best_p = scored[0] if scored else (0.0, None)
        second_s = next((s for s, p in scored[1:] if p['id'] != best_p['id']), 0.0) if best_p else 0.0
        verdict = decide(best_s, second_s) if best_p else 'none'
        assessed.append({'it': it, 'best': best_p, 'verdict': verdict,
                         'notes': score_item(it, best_p)[1] if best_p else []})
        report['items'].append({
            'name': it.get('name'), 'volume': it.get('volume'), 'price': it.get('price'), 'abv': it.get('abv'),
            'verdict': verdict,
            'candidates': [{'id': p['id'], 'name': p.get('name'), 'volume': p.get('volume'),
                            'price': p.get('price'), 'deleted': bool(p.get('deleted')), 'score': round(s, 3)}
                           for s, p in scored[:3] if s > 0]})

    # 2) несколько записей к одному товару — объединить; запись — другой вариант товара (другой объём
    #    или название — только часть названия надёжной записи) отделить: слитая, она исчезает из предложения,
    #    а её цена даёт соседу ложный спор («Jim Beam» против «Jim Beam Honey»)
    by_target, unmatched, apart = {}, [], []
    for a in assessed:
        if a['verdict'] == 'none':
            unmatched.append(a)
        elif a['best']['id'] in by_target:
            same = by_target[a['best']['id']]
            other = _variant_apart(same, a)
            if other is not None:
                other['apart'] = True
                apart.append(other)
                by_target[a['best']['id']] = a if other is same else same
                continue
            _merge_items(same['it'], a['it'])
            same['notes'] = sorted(set(same['notes']) | set(a['notes']))
        else:
            by_target[a['best']['id']] = a

    ops, seen_ids, disputed = [], [], 0

    def emit(it, op, conf, gen=None, verdict='certain', prod=None):
        """Каркас операции; gen — замечания сопоставителя (понижают уверенность)."""
        nonlocal disputed
        conf = clean_conf(conf) or 'medium'
        gen = list(gen or [])
        if verdict != 'certain':
            conf = min_conf(conf, 'medium')
        if verdict == 'ambiguous' and prod is not None:     # не угадываем: перечисляем близкие варианты
            others = [p for p in prods if p['id'] != prod['id'] and score_item(it, p)[0] >= MIN_SCORE]
            gen.insert(0, {'kind': 'match_ambiguous', 'candidates': [p['id'] for p in others],
                           'note': 'похоже на «%s», но близки также: %s' % (
                               prod.get('name'), '; '.join('«%s» (%s)' % (p.get('name'), p.get('volume') or '—') for p in others))})
        for g in gen:
            g.setdefault('note', KIND_TEXT.get(g['kind'], g['kind']))
        if gen:                                             # замечание сопоставителя — не «надёжно»
            conf = min_conf(conf, 'medium')
        o = {'op': op}
        if it.get('reason'):
            o['reason'] = str(it['reason'])[:300]
        if it.get('note'):
            o['note'] = str(it['note'])[:400]
        own = sanitize_issues(it.get('issues'))
        gen = [g for g in gen if g['kind'] not in {i['kind'] for i in own}]
        if gen or own:
            o['issues'] = sanitize_issues(gen) + own
        ev = sanitize_evidence(it.get('evidence'))
        if ev:
            o['evidence'] = ev
        o['confidence'], o['accept'] = conf, conf == 'high' and op != 'remove'
        if o.get('issues') or conf != 'high':
            disputed += 1
        ops.append(o)
        return o

    # 3) совпавшие товары
    for tid, a in by_target.items():
        it, prod = a['it'], a['best']
        conf_it = clean_conf(it.get('confidence')) or 'medium'
        price = it.get('price') if _num(it.get('price')) and it.get('price') > 0 else None
        base_price = prod.get('price')
        gen = [{'kind': n} for n in a['notes'] if n != 'category_mismatch']
        if clean_conf(it.get('confidence')) is None:
            gen.append({'kind': 'confidence_missing'})
        if it.get('currency') and str(it['currency']).upper() not in ('EUR', '€', 'ЕВРО'):
            gen.append({'kind': 'currency', 'note': 'на ценнике цена в %s' % it['currency']})
        changes = {}
        if price is not None:
            if _num(base_price) and base_price > 0:
                if price / base_price < PRICE_RATIO[0] or price / base_price > PRICE_RATIO[1]:
                    gen.append({'kind': 'price_outlier', 'note': '%s: на фото %s, в базе %s (%+d%%) — проверьте, тот ли это товар и объём' % (
                        KIND_TEXT['price_outlier'], money(price), money(base_price), round((price / base_price - 1) * 100))})
            if not _num(base_price) or abs(price - base_price) > 0.004:
                changes['price'] = price
        elif it.get('price') is not None:
            gen.append({'kind': 'price_invalid'})
        elif not any(isinstance(i, dict) and i.get('kind') == 'duplicate_price_conflict' for i in it.get('issues') or []):
            gen.append({'kind': 'price_unknown'})
        code_i = digits(it.get('code'))
        code_ok = code_i and (it.get('code_confidence') or conf_it) == 'high' and \
            not any(i.get('kind') in ('code_unclear', 'code_conflict') for i in it.get('issues') or [] if isinstance(i, dict))
        if code_ok and not prod.get('code'):
            changes['code'] = code_i
        fix = it.get('fix') if isinstance(it.get('fix'), dict) else {}
        for k in ('name', 'volume', 'country', 'abv'):
            if fix.get(k) and fix[k] != prod.get(k):
                changes[k] = fix[k]
        # в базе объём не указан, а с ценника прочитан надёжно — правка его несёт (как артикул выше)
        if not fix.get('volume') and not prod.get('volume') and _reliable(it, 'volume'):
            changes['volume'] = str(it['volume']).strip()
        # крепость из строки ценника: в базе её нет — дополнить; стоит другая — предложить с ценника,
        # но с замечанием (уверенность не выше medium, галочка снята): ценник — истина, которую сверяют
        abv_i = it.get('abv')
        if _num(abv_i) and not fix.get('abv'):
            base_abv = prod.get('abv')
            if _num(base_abv) and abs(abv_i - base_abv) > 0.05:
                gen.append({'kind': 'abv_mismatch', 'alternatives': [base_abv, abv_i],
                            'note': '%s: на ценнике %s, в базе %s — сверьте по фото; галочка ставит крепость с ценника' % (
                                KIND_TEXT['abv_mismatch'], pct(base_abv), pct(abv_i))})
                changes['abv'] = abv_i
            elif not _num(base_abv):                 # та же крепость — изменения нет, позиция уходит в «проверено»
                changes['abv'] = abv_i
        # артикул совпал, а название заметно отличается — предложить имя с ценника/этикетки
        if 'code_name_conflict' in a['notes'] and str(it.get('name') or '').strip() and \
                str(it['name']).strip() != str(prod.get('name') or '').strip():
            changes['name'] = str(it['name']).strip()
            for g in gen:
                if g.get('kind') == 'code_name_conflict':
                    g['note'] = 'артикул %s совпадает, а название отличается: в базе «%s», на фото «%s» — предлагаем правку имени' % (
                        code_i, prod.get('name'), it['name'])
        if fix.get('category') and fix['category'] != prod.get('category') and fix['category'] in cat_ids:
            changes['category'] = fix['category']
        o = emit(it, 'restore' if prod.get('deleted') else 'update', conf_it, gen, a['verdict'], prod)
        o.update(changes)
        o['id'] = tid
        if 'name' not in changes:                          # с правкой имени операция несёт новое имя
            o['name'] = prod.get('name')
        if _num(base_price):
            o['old_price'] = base_price
        if not prod.get('deleted'):
            if 'price' in changes and len(changes) == 1:
                o['op'] = 'price'
            elif not changes and conf_it == 'high' and a['verdict'] == 'certain' and not gen \
                    and all(i['kind'] in SOFT_ISSUES for i in o.get('issues', [])):
                ops.pop()                                   # всё сошлось — только дата проверки
                seen_ids.append(tid)
            elif not changes:
                o['note'] = o.get('note') or 'найден на витрине без изменений — подтвердить и обновить дату проверки'

    # 4) новые товары
    used = set(p['id'] for p in prods)
    # новый товар, похожий на товар базы без надёжного совпадения (спорная правка, удаление, удержан): та же
    # цена и первое слово названия или заметное сходство. Чаще всего это один товар под двумя названиями —
    # на ценнике строка магазина, в базе название с этикетки, а целый кадр на фото прочитан иначе, чем срезанный.
    # Скрипт не склеивает и молча дубль не создаёт: операция получает duplicate_suspect, уверенность не выше
    # medium и снятую галочку; кандидаты — и в отчёте (new_lookalikes). Решает владелец по карточке
    sure = {tid for tid, a in by_target.items() if a['verdict'] == 'certain'}

    def lookalikes(it):
        if not _num(it.get('price')) or it['price'] <= 0:
            return []
        na = name_key(it.get('name')).split()
        out = []
        for p in prods:
            if p['id'] in sure or p.get('deleted') or not _num(p.get('price')) or abs(p['price'] - it['price']) > 0.004:
                continue
            nb = name_key(p.get('name')).split()
            s = name_similarity(' '.join(na), ' '.join(nb))
            if (na and nb and na[0] == nb[0]) or s >= LOOK_SIM:
                out.append((s, p))
        return sorted(out, key=lambda x: (-x[0], x[1]['id']))[:3]

    look = []
    for a in unmatched + apart:
        it = a['it']
        conf_it = clean_conf(it.get('confidence')) or 'medium'
        gen = [] if clean_conf(it.get('confidence')) else [{'kind': 'confidence_missing'}]
        if a.get('apart'):                                 # другой вариант под близким названием — не сливается молча
            tgt = by_target[a['best']['id']]['best']
            others = [p for p in prods if p['id'] != tgt['id'] and score_item(it, p)[0] >= MIN_SCORE][:2]
            gen.append({'kind': 'match_ambiguous', 'candidates': [tgt['id']] + [p['id'] for p in others],
                        'note': 'другой вариант товара «%s» (%s): %s — проверьте, тот ли это товар под другим '
                                'названием или отдельная позиция' % (
                                    tgt.get('name'), tgt['id'],
                                    'название короче' if set(name_key(it.get('name')).split()) < set(name_key(tgt.get('name')).split())
                                    else 'объём %s против %s в базе' % (it.get('volume') or '—', tgt.get('volume') or '—'))})
        if it.get('currency') and str(it['currency']).upper() not in ('EUR', '€', 'ЕВРО'):
            gen.append({'kind': 'currency', 'note': 'на ценнике цена в %s' % it['currency']})
        name = str(it.get('name') or '').strip()
        if not name:
            gen.append({'kind': 'name_unknown'})
        if not _num(it.get('price')) or it['price'] <= 0:
            gen.append({'kind': 'price_unknown' if it.get('price') is None else 'price_invalid'})
        near = lookalikes(it)
        if near:
            top = near[0][1]
            vi, vp = volume_key(it.get('volume')), volume_key(top.get('volume'))
            same_vol = vi is None or vp is None or vi == vp
            gen.append({'kind': 'duplicate_suspect', 'candidates': [p['id'] for _, p in near],
                        'note': 'похож на товар базы без надёжного совпадения «%s» (%s): та же цена %s, %s — '
                                'проверьте, не тот ли это товар под другим названием' % (
                                    top.get('name'), top['id'], money(it['price']),
                                    'объём тот же' if same_vol else 'объём другой (%s против %s в базе)' % (
                                        it.get('volume') or '—', top.get('volume') or '—'))})
            look.append({'name': name, 'volume': it.get('volume'), 'price': it['price'],
                         'evidence': sanitize_evidence(it.get('evidence'))[:1],
                         'candidates': [[p['id'], p.get('name'), p.get('volume'), round(s, 3)] for s, p in near]})
        o = emit(it, 'new', conf_it, gen)
        o['name'] = name or 'Без названия'
        if not name:
            o['confidence'], o['accept'] = 'low', False
        for k in ('volume', 'country'):
            if it.get(k):
                o[k] = str(it[k])[:80]
        if it.get('category') in cat_ids:
            o['category'] = it['category']
        if _num(it.get('abv')):
            o['abv'] = it['abv']
        if _num(it.get('price')) and it['price'] > 0:
            o['price'] = it['price']
        if digits(it.get('code')) and (it.get('code_confidence') or conf_it) == 'high':
            o['code'] = digits(it['code'])
        o['id'] = suggest_id(name, used)
        used.add(o['id'])
    report['new_lookalikes'] = look
    report['variants_apart'] = [{'name': a['it'].get('name'), 'volume': a['it'].get('volume'), 'price': a['it'].get('price'),
                                 'like': by_target[a['best']['id']]['best'].get('name')} for a in apart]

    # 5) чего нет на фото — только в снятых полностью категориях
    matched_ids = set(by_target)
    covered, cov, inferred = _coverage(extracted, prods, matched_ids, cat_ids)
    hold = set()
    for a in by_target.values():
        if a['verdict'] == 'ambiguous':
            for p in prods:
                if p['id'] != a['best']['id'] and score_item(a['it'], p)[0] >= MIN_SCORE:
                    hold.add(p['id'])
    # срезанные краем кадра товары, которые не опознать (extracted_merge: edge_unidentified): «похоже на…»
    # от них — не повод ни для правки товара базы, ни для его удаления; похожие товары базы — на удержании
    edge = []
    for e in extracted.get('edge_unidentified') or []:
        if not isinstance(e, dict) or not str(e.get('name') or '').strip():
            continue
        probe = {'name': e['name'], 'volume': e.get('volume'), 'code': e.get('code')}
        scored = sorted(((score_item(probe, p)[0], p) for p in prods), key=lambda x: -x[0])
        near = [(p['id'], p.get('name'), round(s, 3)) for s, p in scored[:3] if s >= MIN_SCORE]
        hold.update(x[0] for x in near)
        edge.append({'name': e['name'], 'photo': e.get('photo'), 'note': e.get('note'), 'candidates': near})
    report['edge_unidentified'] = edge
    report['hold_ids'] = sorted(hold)
    active = [p for p in prods if not p.get('deleted')]
    per_cat = defaultdict(list)
    for p in active:
        if p['id'] not in matched_ids and p['id'] not in hold and p['category'] in covered:
            per_cat[p['category']].append(p)
    order = ['new', 'restore', 'price', 'update', 'remove']
    for cat, ps in sorted(per_cat.items(), key=lambda kv: cat_key(kv[0])):
        n_active = sum(1 for p in active if p['category'] == cat)
        doubt = len(ps) >= 2 and len(ps) / n_active > REMOVE_SHARE
        gen = []
        if doubt:
            gen.append({'kind': 'coverage_doubt', 'note': '%s: из %d товаров предлагается убрать %d' % (
                cat_name.get(cat, cat), n_active, len(ps))})
        elif inferred:
            gen.append({'kind': 'coverage_inferred'})
        for p in sorted(ps, key=lambda p: p.get('name') or ''):
            it = {'reason': 'нет на витрине'}
            o = emit(it, 'remove', 'medium' if gen else 'high', gen)
            o['id'], o['name'] = p['id'], p.get('name')
    ops.sort(key=lambda o: order.index(o['op']) if o['op'] in order else 99)

    def count(op):
        return sum(1 for o in ops if o['op'] == op)

    out = {'version': 2, 'created': date, 'snapshot_taken_at': snap.get('taken_at'),
           'source': str(extracted.get('source') or '')[:300], 'coverage': cov, 'items': ops}
    if seen_ids:
        out['seen'] = {'date': date, 'ids': seen_ids, 'accept': True}
    out['summary'] = {'new': count('new'), 'restore': count('restore'), 'price': count('price'),
                      'update': count('update'), 'remove': count('remove'), 'seen': len(seen_ids),
                      'disputes': disputed, 'hold': len(hold)}
    not_covered = sorted({p['category'] for p in active if p['category'] not in covered}, key=cat_key)
    notes = []
    if extracted.get('note'):
        notes.append(str(extracted['note']))
    if not_covered:
        shown = [cat_name.get(c, c) for c in not_covered[:6]]
        notes.append('Не предлагаются к удалению товары категорий, снятых не полностью: %s%s.' % (
            ', '.join(shown), (' и ещё %d' % (len(not_covered) - 6)) if len(not_covered) > 6 else ''))
    if hold:
        notes.append('Не предлагаются к удалению %d товар(ов) — возможное совпадение с неоднозначными позициями (см. match-report).' % len(hold))
    if notes:
        out['note'] = ' '.join(notes)
    report.update({'coverage': cov, 'coverage_inferred': inferred, 'seen_ids': seen_ids,
                   'not_covered_categories': not_covered,
                   'removals': [{'id': o['id'], 'name': o.get('name')} for o in ops if o['op'] == 'remove']})
    return out, report


def main():
    ap = argparse.ArgumentParser(description='Сопоставить распознанное с каталогом (черновик предложения v2)')
    ap.add_argument('extracted', help='extracted.json — что агент прочитал на фото')
    ap.add_argument('catalog', help='снимок каталога (catalog-snapshot.json) или каталог (JSON / data.js / enc)')
    ap.add_argument('-o', '--out', default='work/update-proposal.json', help='куда писать предложение')
    ap.add_argument('--report', default='work/match-report.json', help='куда писать отчёт сопоставления')
    ap.add_argument('--date', default=None, help='дата съёмки YYYY-MM-DD (по умолчанию — created из extracted или сегодня)')
    ap.add_argument('--password', default=None, help='пароль catalog.enc или @файл с паролем')
    ap.add_argument('--from-enc', action='store_true', help='в папке брать catalog.enc, а не data.js')
    args = ap.parse_args()

    try:
        with open(args.extracted, encoding='utf-8') as f:
            extracted = json.load(f)
        if not isinstance(extracted, dict):
            raise ValueError('extracted.json должен быть объектом')
        catalog = cc.load_catalog(args.catalog, args.password, prefer='enc' if args.from_enc else None)
    except (cc.JsParseError, OSError, ValueError) as e:
        cc.die('не удалось прочитать вход: %s' % e)
    snap = catalog if catalog.get('version') == 2 else cs.build_snapshot(catalog)
    if args.date and not cc.is_date(args.date):
        cc.die('--date должен быть вида YYYY-MM-DD')

    proposal, report = build_proposal(extracted, snap, args.date)
    for path, obj in ((args.out, proposal), (args.report, report)):
        d = os.path.dirname(os.path.expanduser(path))
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write('\n')
    s = proposal['summary']
    print('Черновик: %s' % args.out)
    print('новых %d · восстановить %d · цены %d · правки %d · удалить %d · проверено без изменений %d · спорных %d' % (
        s['new'], s['restore'], s['price'], s['update'], s['remove'], s['seen'], s['disputes']))
    print('Отчёт сопоставления: %s' % args.report)
    if report.get('new_lookalikes'):
        print('Новые товары, похожие на товар базы без надёжного совпадения (та же цена): %d — у них замечание '
              'duplicate_suspect и снятая галочка; сверь по карточкам, не тот ли это товар под другим названием '
              '(match-report: new_lookalikes).' % len(report['new_lookalikes']))
    if report.get('variants_apart'):
        print('Другой вариант под близким названием (с товаром базы не слит): %d — новый товар с замечанием '
              'match_ambiguous и снятой галочкой; сверь по карточкам, не тот ли это товар под другим названием '
              '(match-report: variants_apart).' % len(report['variants_apart']))
    if report.get('edge_unidentified'):
        print('Срезаны краем кадра и не опознаны: %d — в сопоставлении не участвовали; похожие товары базы '
              'не предлагаются к удалению (match-report: edge_unidentified).' % len(report['edge_unidentified']))
    if proposal.get('note'):
        print(proposal['note'])


if __name__ == '__main__':
    main()
