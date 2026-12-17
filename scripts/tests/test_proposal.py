# -*- coding: utf-8 -*-
"""Проверка и применение предложения (catalog_proposal) + общие утилиты."""
import json
import os
import sys
from argparse import Namespace

import pytest

import catalog_common as cc
import catalog_proposal as cp
from conftest import FIX, ROOT, load, ops


def sel(**kw):
    base = dict(all=False, include_remove=False, min_conf='high', ops=None, ids=None, skip_ids=set(), seen=True)
    base.update(kw)
    return Namespace(**base)


def by_id(cat, pid):
    return next(p for p in cat['products'] if p['id'] == pid)


# --- validate -------------------------------------------------------------------

def test_validate_ok_for_generated_proposal(proposal, catalog):
    errors, warnings = cp.validate(proposal, catalog)
    assert errors == [] and warnings == []


def test_validate_detects_errors(catalog):
    bad = {'version': 2, 'items': [
        {'op': 'price', 'id': 'nope', 'price': 10},
        {'op': 'new', 'id': 'v1', 'name': 'X', 'price': 5},
        {'op': 'price', 'id': 'v2', 'price': 0},
        {'op': 'price', 'id': 'v2', 'price': 40},
        {'op': 'update', 'id': 'v3', 'price': 'abc'},
        {'op': 'restore', 'id': 'v1', 'accept': 'yes'},
        {'op': 'teleport', 'id': 'v1'},
        {'op': 'update', 'id': 'v3', 'evidence': [{'photo': 'a.jpg', 'image': 'https://evil/x.jpg'}]},
        'not a dict',
    ]}
    errors, _ = cp.validate(bad, catalog)
    joined = '\n'.join(errors)
    assert 'nope' in joined and 'уже есть' in joined and 'повтор операции' in joined
    assert 'не число' in joined and 'положительным числом' in joined and 'accept' in joined
    assert 'teleport' in joined and 'data-URI' in joined and 'не объект' in joined
    assert len(errors) >= 10


def test_validate_version_and_seen(catalog):
    errors, warnings = cp.validate({'version': 7, 'items': []}, catalog)
    assert errors == ['неподдерживаемая версия предложения: 7']
    errors, warnings = cp.validate({'version': 2, 'items': [], 'seen': {'date': '2026-12-02', 'ids': ['v1', 'zzz', 'v7']}}, catalog)
    assert any('zzz' in e for e in errors) and errors == ['seen: id \'zzz\' не найден в каталоге']
    assert any('помечен удалённым' in w for w in warnings)


def test_validate_new_without_price_only_when_unchecked(catalog):
    errors, warnings = cp.validate({'version': 2, 'items': [{'op': 'new', 'name': 'X', 'confidence': 'low', 'accept': False}]}, catalog)
    assert errors == [] and any('галочка снята' in w for w in warnings)
    errors, _ = cp.validate({'version': 2, 'items': [{'op': 'new', 'name': 'X', 'accept': True}]}, catalog)
    assert any('применить нельзя' in e for e in errors)


def test_validate_v1_by_name(catalog):
    errors, warnings = cp.validate(load('proposal-v1.json'), catalog)
    assert errors == []
    assert sum('сопоставлено по названию' in w for w in warnings) == 1


def test_validate_bad_data_uri_size(catalog):
    big = 'data:image/jpeg;base64,' + 'A' * (cp.MAX_IMG + 10)
    errors, warnings = cp.validate({'version': 2, 'items': [{'op': 'update', 'id': 'v1', 'evidence': [{'photo': 'a.jpg', 'image': big}]}]}, catalog)
    assert errors == [] and any('больше' in w for w in warnings)


# --- apply ------------------------------------------------------------------------

def test_apply_default_only_accepted(proposal, catalog):
    new, log, stat = cp.apply_proposal(proposal, catalog, sel())
    assert (stat['price'], stat['restore'], stat['new'], stat['update'], stat['remove'], stat['seen']) == (1, 1, 0, 0, 0, 1)
    assert by_id(new, 'v1')['price'] == 33.5 and by_id(new, 'v1')['seen_at'] == '2026-12-02'
    assert 'deleted' not in by_id(new, 'v7') and by_id(new, 'v7')['price'] == 17.9 and by_id(new, 'v7')['seen_at'] == '2026-12-02'
    assert by_id(new, 'v3')['seen_at'] == '2026-12-02'
    assert 'deleted' not in by_id(new, 'v2') and len(new['products']) == len(catalog['products'])
    assert by_id(catalog, 'v1')['price'] == 31.5                 # исходник не тронут


def test_apply_all_with_removals(proposal, catalog):
    new, log, stat = cp.apply_proposal(proposal, catalog, sel(all=True, include_remove=True, min_conf='low'))
    assert (stat['new'], stat['update'], stat['remove']) == (1, 1, 2)
    g = next(p for p in new['products'] if p['id'] == 'glenfiddich-12')
    assert g['price'] == 89.9 and g['category'] == 'whiskey' and g['seen_at'] == '2026-12-02' and g['volume'] == '0.7 л'
    assert by_id(new, 'v2')['deleted'] is True and by_id(new, 'v2')['deleted_at'] == '2026-12-02'
    assert 'нет на витрине' in by_id(new, 'v2')['deleted_reason']
    assert by_id(new, 'v6')['seen_at'] == '2026-12-02' and by_id(new, 'v6')['price'] == 32.9
    assert len(new['products']) == len(catalog['products']) + 1
    assert cc.validate_catalog(new) == []


def test_apply_selection_filters(proposal, catalog):
    new, log, stat = cp.apply_proposal(proposal, catalog, sel(ids={'v1'}))
    assert stat['price'] == 1 and stat['restore'] == 0 and stat['seen'] == 0 and by_id(new, 'v7')['deleted'] is True
    new, log, stat = cp.apply_proposal(proposal, catalog, sel(all=True, ops={'remove'}, include_remove=True, min_conf='medium'))
    assert stat['remove'] == 2 and stat['price'] == 0 and by_id(new, 'v1')['price'] == 31.5
    new, log, stat = cp.apply_proposal(proposal, catalog, sel(skip_ids={'v1'}))
    assert stat['price'] == 0 and stat['restore'] == 1
    new, log, stat = cp.apply_proposal(proposal, catalog, sel(seen=False))
    assert stat['seen'] == 0 and by_id(new, 'v3')['seen_at'] == '2026-11-01'


def test_apply_removals_never_without_flag(proposal, catalog):
    _, _, stat = cp.apply_proposal(proposal, catalog, sel(all=True))
    assert stat['remove'] == 0
    _, _, stat = cp.apply_proposal(proposal, catalog, sel(include_remove=True))
    assert stat['remove'] == 0                                   # у удалений accept:false


def test_apply_v1_and_update_fields(catalog):
    prop = load('proposal-v1.json')
    new, log, stat = cp.apply_proposal(prop, catalog, sel(all=True, include_remove=True))
    assert stat == {'new': 1, 'restore': 0, 'price': 2, 'update': 1, 'remove': 1, 'seen': 0}
    assert by_id(new, 'v1')['price'] == 33.5 and by_id(new, 'v5')['price'] == 16.9     # v5 — по имени
    assert by_id(new, 'v8')['deleted'] is True
    jameson = next(p for p in new['products'] if p['name'] == 'Jameson Irish Whiskey')
    assert jameson['id'] == 'jameson-irish-whiskey' and jameson['category'] == 'whiskey'
    assert by_id(new, 'v2')['country'] == 'Шотландия' and by_id(new, 'v2')['seen_at']


def test_apply_update_and_restore_fields(catalog):
    prop = {'version': 2, 'created': '2026-12-05', 'items': [
        {'op': 'update', 'id': 'v1', 'volume': '1 л', 'code': '5555555', 'category': 'rum', 'confidence': 'high'},
        {'op': 'restore', 'id': 'v7', 'volume': '0.7 л', 'price': 19.9, 'confidence': 'high'},
        {'op': 'update', 'id': 'v2', 'confidence': 'high'},          # без полей — только дата
    ]}
    new, _, stat = cp.apply_proposal(prop, catalog, sel())
    v1, v7, v2 = by_id(new, 'v1'), by_id(new, 'v7'), by_id(new, 'v2')
    assert (v1['volume'], v1['code'], v1['category'], v1['seen_at']) == ('1 л', '5555555', 'rum', '2026-12-05')
    assert 'deleted' not in v7 and 'deleted_at' not in v7 and v7['volume'] == '0.7 л' and v7['price'] == 19.9
    assert v2['volume'] == '0.7 л' and v2['seen_at'] == '2026-12-05'
    assert stat['seen'] == 0


def test_write_json_backup(tmp_path):
    p = tmp_path / 'c.json'
    cp.write_json(str(p), {'a': 1})
    cp.write_json(str(p), {'a': 2})
    assert json.load(open(p)) == {'a': 2} and json.load(open(str(p) + '.bak')) == {'a': 1}


def test_encrypt_roundtrip_with_new_fields(catalog):
    new, _, _ = cp.apply_proposal({'version': 2, 'created': '2026-12-02', 'items': [
        {'op': 'remove', 'id': 'v2', 'confidence': 'high'}]}, catalog, sel(include_remove=True))
    env = json.loads(cc.encrypt_catalog(new, 'пароль'))
    assert cc.decrypt_catalog(env, 'пароль') == new
    with pytest.raises(cc.JsParseError):
        cc.decrypt_catalog(env, 'не тот')


def test_validate_catalog_new_fields():
    warn = cc.validate_catalog({'categories': [{'id': 'a', 'name': 'A'}], 'products': [
        {'id': 'x', 'name': 'X', 'category': 'a', 'price': 1, 'deleted': 'yes', 'seen_at': '02.12.2026', 'code': 7}]})
    assert any('deleted' in w for w in warn) and any('seen_at' in w for w in warn)
    assert cc.validate_catalog({'categories': [{'id': 'a', 'name': 'A'}], 'products': [
        {'id': 'x', 'name': 'X', 'category': 'a', 'price': 1, 'deleted': True, 'deleted_at': '2026-12-02'}]}) == []


# --- CLI -----------------------------------------------------------------------------

def run_cli(argv, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['catalog_proposal.py'] + argv)
    cp.main()
    return capsys.readouterr().out


def test_cli_validate_apply_report(proposal, catalog, tmp_path, monkeypatch, capsys):
    pp, cat = tmp_path / 'p.json', tmp_path / 'catalog.json'
    pp.write_text(json.dumps(proposal, ensure_ascii=False), encoding='utf-8')
    cat.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    out = run_cli(['validate', str(pp), str(cat)], monkeypatch, capsys)
    assert 'OK: предложение корректно' in out
    out = run_cli(['apply', str(pp), str(cat)], monkeypatch, capsys)
    assert 'dry-run' in out and 'Jack Daniel' in out and 'Glenfiddich' not in out
    out = run_cli(['apply', str(pp), str(cat), '--all', '--min-confidence', 'low', '-o', str(tmp_path / 'new.json')], monkeypatch, capsys)
    assert 'Glenfiddich' in out and (tmp_path / 'new.json').exists() and 'записано' in out
    assert json.load(open(tmp_path / 'new.json'))['products'][-1]['id'] == 'glenfiddich-12'
    out = run_cli(['report', str(pp), str(cat), '--md'], monkeypatch, capsys)
    assert '**Новые (1)**' in out and 'Спорные места (4)' in out and 'Водка' not in out.split('Примечание')[0]
    assert '↺ Bacardi' in out and 'возможно, витрина снята не полностью' in out


def test_cli_apply_refuses_invalid(tmp_path, monkeypatch, capsys):
    pp, cat = tmp_path / 'p.json', tmp_path / 'catalog.json'
    pp.write_text(json.dumps({'items': [{'op': 'price', 'id': 'nope', 'price': 1}]}), encoding='utf-8')
    cat.write_text(json.dumps(load('catalog.json'), ensure_ascii=False), encoding='utf-8')
    with pytest.raises(SystemExit):
        run_cli(['apply', str(pp), str(cat)], monkeypatch, capsys)
    assert 'ОШИБКА' in capsys.readouterr().err


def test_cli_apply_encrypt(tmp_path, monkeypatch, capsys):
    pp, cat, enc_dir = tmp_path / 'p.json', tmp_path / 'catalog.json', tmp_path / 'site'
    enc_dir.mkdir()
    pp.write_text(json.dumps({'version': 2, 'created': '2026-12-02', 'items': [
        {'op': 'price', 'id': 'v1', 'price': 33.5, 'confidence': 'high'}]}), encoding='utf-8')
    cat.write_text(json.dumps(load('catalog.json'), ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'pw.txt').write_text(' секрет \n', encoding='utf-8')
    out = run_cli(['apply', str(pp), str(cat), '-o', str(tmp_path / 'new.json'), '--encrypt', str(enc_dir),
                   '--password', '@%s' % (tmp_path / 'pw.txt')], monkeypatch, capsys)
    assert 'зашифровано' in out
    env = json.load(open(enc_dir / 'catalog.enc'))
    assert cc.decrypt_catalog(env, 'секрет')['products'][0]['price'] == 33.5
    assert cc.resolve_password('@%s' % (tmp_path / 'pw.txt')) == 'секрет'


# --- крепость (abv) -----------------------------------------------------------------

def test_validate_abv(catalog):
    errors, warnings = cp.validate({'version': 2, 'items': [
        {'op': 'update', 'id': 'v1', 'abv': '40%'},
        {'op': 'new', 'name': 'X', 'price': 5, 'abv': 0},
        {'op': 'update', 'id': 'v2', 'abv': 97, 'confidence': 'low', 'accept': False},
        {'op': 'update', 'id': 'v3', 'abv': True}]}, catalog)
    bad = [e for e in errors if 'крепость должна быть числом' in e]
    assert len(bad) == 3 and all('применить нельзя' in e for e in bad)
    assert [w for w in warnings if 'крепость должна быть числом' in w] == ['Johnnie Walker Black Label (items[2]): крепость должна быть числом от 0.5 до 96 (97) — галочка снята']
    assert cp.validate({'version': 2, 'items': [{'op': 'update', 'id': 'v1', 'abv': 37.5}, {'op': 'new', 'name': 'X', 'price': 5, 'abv': 0.5}]}, catalog) == ([], [])


def test_apply_abv_for_update_restore_new(catalog):
    prop = {'version': 2, 'created': '2026-12-05', 'items': [
        {'op': 'update', 'id': 'v1', 'abv': 43, 'confidence': 'high'},
        {'op': 'update', 'id': 'v2', 'abv': 40.0, 'confidence': 'high'},
        {'op': 'restore', 'id': 'v7', 'price': 17.9, 'abv': 37.5, 'confidence': 'high'},
        {'op': 'new', 'name': 'Jameson Irish Whiskey', 'category': 'whiskey', 'volume': '0.7 л', 'price': 21.9, 'abv': 40, 'confidence': 'high'},
        {'op': 'price', 'id': 'v3', 'price': 31.5, 'confidence': 'high'},
    ]}
    new, log, stat = cp.apply_proposal(prop, catalog, sel())
    v1, v2, v7, v3 = (by_id(new, i) for i in ('v1', 'v2', 'v7', 'v3'))
    assert (v1['abv'], v1['abv_src'], isinstance(v1['abv'], int)) == (43, 'tag', True)
    assert (v2['abv'], v2['abv_src'], isinstance(v2['abv'], int)) == (40, 'tag', True)      # 40.0 → целое число
    assert (v7['abv'], v7['abv_src']) == (37.5, 'tag')
    jameson = next(p for p in new['products'] if p['name'] == 'Jameson Irish Whiskey')
    assert (jameson['abv'], jameson['abv_src']) == (40, 'tag')
    assert 'abv' not in v3 and 'abv' not in by_id(catalog, 'v1')
    assert any('Jack Daniel' in l and 'abv' in l for l in log) and cc.validate_catalog(new) == []


def test_report_shows_abv(catalog):
    catalog['products'][0]['abv'] = 40
    catalog['products'][2]['abv'] = 40
    prop = {'version': 2, 'items': [
        {'op': 'update', 'id': 'v1', 'abv': 43, 'confidence': 'high'},
        {'op': 'update', 'id': 'v2', 'abv': 40, 'confidence': 'high'},            # в базе не было — «— → 40%»
        {'op': 'update', 'id': 'v3', 'abv': 40, 'confidence': 'high'},            # поле без изменения не показывается
        {'op': 'new', 'name': 'Jameson Irish Whiskey', 'price': 21.9, 'abv': 37.5, 'confidence': 'high'}]}
    text = cp.build_report(prop, catalog)
    assert 'крепость: 40% → 43%' in text and 'крепость: — → 40%' in text and 'крепость: 37,5%' in text
    assert text.count('крепость:') == 3


# --- дубли новых товаров ----------------------------------------------------------------------------

def test_new_item_that_exists_is_not_added_silently(catalog):
    """«Новый» товар, который уже есть в каталоге (то же название и объём, тот же артикул), не вносится:
    validate предупреждает, apply пропускает и пишет об этом; похожий по цене и названию — только предупреждение."""
    prop = {'version': 2, 'created': '2026-12-15', 'items': [
        {'op': 'new', 'name': "Jack Daniel's Tennessee Whiskey", 'volume': '0.7 л', 'price': 31.5, 'confidence': 'high'},
        {'op': 'new', 'name': 'Серый гусь', 'volume': '1 л', 'price': 30.0, 'code': '7654321', 'confidence': 'high'},
        {'op': 'new', 'name': "Jack Daniel's Fire", 'volume': '0.7 л', 'price': 31.5, 'confidence': 'high'},
    ]}
    errors, warnings = cp.validate(prop, catalog)
    assert not errors
    assert any('тот же товар, что «Jack Daniel\'s Tennessee Whiskey» (v1) — совпадают название и объём' in w for w in warnings)
    assert any('тот же товар, что «Grey Goose» (v6) — совпадают артикул 7654321' in w for w in warnings)
    assert sum('похож на «Jack Daniel\'s Tennessee Whiskey» (v1)' in w for w in warnings) == 1     # только Fire
    new, log, stat = cp.apply_proposal(prop, catalog, sel())
    names = [p['name'] for p in new['products'] if p['id'] not in {x['id'] for x in catalog['products']}]
    assert names == ["Jack Daniel's Fire"] and stat['new'] == 1 and stat['dup'] == 2
    assert sum('! не добавлен — тот же товар' in line for line in log) == 2


def test_new_item_same_name_other_volume_is_only_a_warning(catalog):
    """Тот же бренд, другой объём — другой товар: вносится, но с предупреждением «проверьте»."""
    prop = {'version': 2, 'created': '2026-12-15', 'items': [
        {'op': 'new', 'name': "Jack Daniel's Tennessee Whiskey", 'volume': '1 л', 'price': 31.5, 'confidence': 'high'}]}
    errors, warnings = cp.validate(prop, catalog)
    assert not errors and sum('похож на «Jack Daniel\'s Tennessee Whiskey» (v1)' in w for w in warnings) == 1
    assert not any('тот же товар' in w for w in warnings)
    new, log, _ = cp.apply_proposal(prop, catalog, sel())
    assert sum('+ новый' in line for line in log) == 1


def test_same_product_twice_among_new_items(catalog):
    prop = {'version': 2, 'created': '2026-12-15', 'items': [
        {'op': 'new', 'id': 'a', 'name': 'Новый товар', 'volume': '0.5 л', 'price': 5, 'confidence': 'high'},
        {'op': 'new', 'id': 'b', 'name': 'Новый товар', 'volume': '0.5 л', 'price': 5, 'confidence': 'high'},
    ]}
    errors, warnings = cp.validate(prop, catalog)
    assert not errors and any('два новых товара — один и тот же: «Новый товар» и «Новый товар»' in w for w in warnings)
    new, log, stat = cp.apply_proposal(prop, catalog, sel())
    assert stat['new'] == 1 and stat['dup'] == 1


def test_new_item_matching_deleted_product_is_flagged(catalog):
    """«Новый», совпавший с удалённым товаром, — восстановление, а не вторая запись."""
    prop = {'version': 2, 'created': '2026-12-15', 'items': [
        {'op': 'new', 'name': 'Bacardi Carta Blanca', 'volume': '1 л', 'price': 16.9, 'confidence': 'high'}]}
    errors, warnings = cp.validate(prop, catalog)
    assert any('(v7)' in w and 'помечен удалённым' in w for w in warnings)
    assert cp.apply_proposal(prop, catalog, sel())[2]['new'] == 0
