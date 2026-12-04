# -*- coding: utf-8 -*-
"""Справочник крепости и страны → каталог (abv_ref_apply)."""
import json

import abv_ref_apply as ar


def catalog():
    return {'categories': [{'id': 'vodka', 'name': 'Водка'}, {'id': 'whiskey', 'name': 'Виски'}, {'id': 'rum', 'name': 'Ром'}],
            'products': [
                {'id': 'v1', 'name': 'Absolut Vodka', 'category': 'vodka', 'volume': '1 л', 'country': '', 'price': 13.7, 'abv': 40, 'abv_src': 'tag'},
                {'id': 'v2', 'name': 'Danzka Forty', 'category': 'vodka', 'volume': '1 л', 'country': '', 'price': 9.7},
                {'id': 'v3', 'name': 'Canadian Club', 'category': 'whiskey', 'volume': '1 л', 'country': '', 'price': 13.6},
                {'id': 'v4', 'name': 'Stroh 80', 'category': 'rum', 'volume': '1 л', 'country': '', 'price': 11.5},
                {'id': 'v5', 'name': 'Old One', 'category': 'whiskey', 'volume': '1 л', 'country': 'США', 'price': 20, 'abv': 43, 'abv_src': 'ref'},
                {'id': 'v6', 'name': 'No Source', 'category': 'whiskey', 'volume': '1 л', 'country': '', 'price': 20},
                {'id': 'v7', 'name': 'Deleted One', 'category': 'rum', 'volume': '1 л', 'country': '', 'price': 5, 'deleted': True},
            ]}


def line(pid, abv=None, country='', url='https://shop.example/x', conf='medium', note=''):
    return json.dumps({'id': pid, 'abv': abv, 'country': country, 'source_url': url, 'confidence': conf, 'note': note},
                      ensure_ascii=False)


def row(pid, abv=None, country='', conf='medium', url=None):
    return {'id': pid, 'abv': abv, 'country': country, 'source_url': url or 'https://a/%s' % pid, 'confidence': conf,
            'note': '', 'batch': 'b'}


# --- collect ----------------------------------------------------------------------

def test_parse_rows_is_tolerant():
    text = ('```json\n' + line('v2', 40, 'Дания') + '\n```\nПояснение: сделано.\n' + line('v3', None, 'Канада') + '\n'
            + '[{"id": "v4", "abv": 80, "country": "Австрия", "source_url": "https://a.b/c", "confidence": "high", "note": ""}]')
    rows = ar.parse_rows(text)
    assert [r['id'] for r in rows] == ['v2', 'v3', 'v4'] and rows[2]['abv'] == 80
    assert ar.parse_rows('нет JSON') == [] and ar.parse_rows('') == []


def test_collect_rejects_memory_values_and_unknown_ids(tmp_path):
    raw = tmp_path / '01.jsonl'
    raw.write_text('\n'.join([
        line('v2', 40, 'Дания', conf='high'), line('v3', None, 'Канада'),
        line('v6', 43, 'США', url='', conf='high'), line('zz', 40, 'США'), line('v4', '80 %', 'Австрия https://a.b/c'),
        '{"id": "v1", "abv": "37,5", "country": "", "source_url": "https://d.e/f", "confidence": "sure", "note": "x"}',
        line('v4', 60, 'Австрия')]) + '\n', encoding='utf-8')
    rows, rejected, notes = ar.collect([str(raw)], catalog())
    assert (rows['v2']['abv'], rows['v2']['country'], rows['v2']['confidence']) == (40, 'Дания', 'high')
    assert (rows['v4']['abv'], rows['v4']['country']) == (80, 'Австрия') and rows['v4']['source_url'].endswith('https://a.b/c')
    assert rows['v4']['batch'] == '01.jsonl' and rows['v1']['abv'] == 37.5 and rows['v1']['confidence'] == 'low'   # незнакомая уверенность → low
    assert [r['id'] for r in rejected] == ['v6'] and 'нет source_url' in rejected[0]['reason'] and rejected[0]['abv'] == 43
    assert rows['v6']['abv'] is None and rows['v6']['country'] == ''
    assert any('id нет в каталоге' in n for n in notes) and any('страна вне словаря: «Канада»' in n for n in notes)
    assert any('нет строки для 2 позиций: v5, v7' in n for n in notes) and any('повторная строка' in n for n in notes)


# --- plan ---------------------------------------------------------------------------

def test_plan_rules():
    rows = {r['id']: r for r in [
        row('v1', 43, 'Швеция', 'high'),      # расходится с ценником — только показать; страна пишется
        row('v2', 40, 'Дания', 'medium'),     # medium: крепость на решение, страна пишется
        row('v3', 40, 'Канада', 'high'),      # крепость пишется, страна вне словаря — на решение
        row('v4', 30, '', 'high'),            # 30 для рома — вне предела
        row('v5', 45, 'Куба', 'high'),        # обновляет прежнее справочное; страна уже стоит — не трогается
        row('v6', 43, 'США', 'low'),          # low — ничего
        row('v7', 45, 'Куба', 'high'),        # удалённая позиция — не заполняется и не перечисляется
    ]}
    cat = catalog()
    new, pending, stat = ar.plan(cat, rows)
    by = {p['id']: p for p in new['products']}
    assert (by['v1']['abv'], by['v1']['abv_src'], by['v1']['country']) == (40, 'tag', 'Швеция')
    assert 'abv' not in by['v2'] and by['v2']['country'] == 'Дания'
    assert (by['v3']['abv'], by['v3']['abv_src'], by['v3']['country']) == (40, 'ref', '')
    assert 'abv' not in by['v4'] and by['v4']['country'] == ''
    assert (by['v5']['abv'], by['v5']['abv_src'], by['v5']['country']) == (45, 'ref', 'США')
    assert 'abv' not in by['v6'] and by['v6']['country'] == ''
    assert 'abv' not in by['v7'] and by['v7']['country'] == '' and not any(c['id'] == 'v7' for c in pending['country'] + pending['abv'])
    assert [c['id'] for c in pending['conflicts']] == ['v1'] and (pending['conflicts'][0]['tag'], pending['conflicts'][0]['ref']) == (40, 43)
    assert [(a['id'], a['kind']) for a in pending['abv']] == [('v2', 'abv_medium'), ('v4', 'out_of_range'), ('v6', 'abv_low')]
    assert 'вне предела' in pending['abv'][1]['detail'] and pending['abv'][1]['source_url'] == 'https://a/v4'
    assert {c['id']: c['kind'] for c in pending['country']} == {'v3': 'not_in_dict', 'v4': 'none', 'v6': 'low'}
    assert (stat['abv_tag'], stat['abv_ref'], stat['country_ref'], stat['abv_pending'], stat['country_pending'], stat['no_row'], stat['deleted']) == (1, 2, 2, 3, 3, 0, 1)
    assert 'Удалённые позиции (1) пропущены' in ar.report_md(pending, stat)
    assert cat == catalog()                                                   # исходник не тронут
    md = ar.report_md(pending, stat)
    assert 'по ценнику 1 · по справочнику (high) записано 2' in md and '`v3` Canadian Club (1 л) — «Канада»' in md


def test_plan_without_rows_changes_nothing():
    new, pending, stat = ar.plan(catalog(), {})
    assert new == catalog() and pending['conflicts'] == [] and pending['abv'] == []
    assert stat['no_row'] == 6 and stat['abv_ref'] == 0 and stat['country_ref'] == 0 and stat['deleted'] == 1
    assert len(pending['country']) == 5 and {c['kind'] for c in pending['country']} == {'none'}


# --- CLI -----------------------------------------------------------------------------

def test_cli_collect_then_plan(tmp_path, capsys):
    (tmp_path / 'raw').mkdir()
    (tmp_path / 'raw' / '01.jsonl').write_text(line('v2', 40, 'Дания', conf='high') + '\n' + line('v3', 40, 'Канада', conf='high') + '\n', encoding='utf-8')
    cat_path, ref_path, pend_path = tmp_path / 'c.json', tmp_path / 'ref.json', tmp_path / 'pending.json'
    cat_path.write_text(json.dumps(catalog(), ensure_ascii=False, indent=2), encoding='utf-8')
    base = ['--catalog', str(cat_path)]
    assert ar.main(['collect', str(tmp_path / 'raw' / '*.jsonl'), '-o', str(ref_path)] + base) == 0
    out = capsys.readouterr().out
    assert 'позиций со строкой 2 (с крепостью 2, со страной 2)' in out
    assert 'ЗАМЕЧАНИЕ' in out and 'страна вне словаря: «Канада»' in out
    assert ar.main(['plan', '--ref', str(ref_path), '-o', str(pend_path)] + base + ['--md']) == 0
    out = capsys.readouterr().out
    assert 'просмотр (без записи)' in out and 'Крепость: по ценнику 1 · по справочнику (high) 2 · на решение 0' in out
    assert json.load(open(cat_path, encoding='utf-8')) == catalog()          # без --apply каталог не меняется
    assert ar.main(['plan', '--ref', str(ref_path), '-o', str(pend_path)] + base + ['--apply']) == 0
    assert 'записан' in capsys.readouterr().out
    saved = json.load(open(cat_path, encoding='utf-8'))
    by = {p['id']: p for p in saved['products']}
    assert (by['v2']['abv'], by['v2']['abv_src'], by['v2']['country']) == (40, 'ref', 'Дания')
    assert (by['v3']['abv'], by['v3']['country']) == (40, '')
    assert open(cat_path, 'rb').read() == json.dumps(saved, ensure_ascii=False, indent=2).encode('utf-8')
    assert (tmp_path / 'c.json.bak').exists()
    assert [c['kind'] for c in json.load(open(pend_path, encoding='utf-8'))['country'] if c['id'] == 'v3'] == ['not_in_dict']
