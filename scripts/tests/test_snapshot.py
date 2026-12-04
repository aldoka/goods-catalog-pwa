# -*- coding: utf-8 -*-
"""Снимок каталога для агента и загрузка каталога из разных источников."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import catalog_common as cc
import catalog_snapshot as cs
from conftest import ROOT, SCRIPTS, load


def test_build_snapshot(catalog):
    snap = cs.build_snapshot(catalog, '2026-12-02')
    assert (snap['version'], snap['taken_at'], snap['currency']) == (2, '2026-12-02', 'EUR')
    assert [c['id'] for c in snap['categories']] == ['whiskey', 'vodka', 'rum']
    v1 = next(p for p in snap['products'] if p['id'] == 'v1')
    assert v1 == {'id': 'v1', 'name': "Jack Daniel's Tennessee Whiskey", 'category': 'whiskey',
                  'volume': '0.7 л', 'country': 'США', 'price': 31.5}      # без img и пустых полей
    v7 = next(p for p in snap['products'] if p['id'] == 'v7')
    assert v7['deleted'] is True and v7['deleted_at'] == '2026-10-01' and 'deleted_reason' not in v7
    assert next(p for p in snap['products'] if p['id'] == 'v6')['code'] == '7654321'
    assert next(p for p in snap['products'] if p['id'] == 'v3')['seen_at'] == '2026-11-01'
    text = json.dumps(snap, ensure_ascii=False)
    assert 'img/' not in text and len(text) < 2500                       # компактный


def test_snapshot_default_date(catalog):
    import datetime
    assert cs.build_snapshot(catalog)['taken_at'] == datetime.date.today().isoformat()
    assert '8 позиций (из них удалённых: 1), 3 категорий' in cs.summary_line(cs.build_snapshot(catalog, '2026-12-02'))


def test_snapshot_matches_matcher_input(catalog):
    """Снимок — готовый вход для сопоставления: сборка предложения проходит без ошибок."""
    import catalog_match as cm
    prop, report = cm.build_proposal(load('extracted.json'), cs.build_snapshot(catalog, '2026-12-02'))
    assert report['coverage'] and prop['summary']['remove'] == 2


def test_load_catalog_variants(tmp_path, catalog):
    j = tmp_path / 'c.json'
    j.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    assert cc.load_catalog(str(j)) == catalog
    assert len(cc.load_catalog(ROOT)['products']) == 20                   # папка с data.js (демо)
    assert len(cc.load_catalog(os.path.join(ROOT, 'data.js'))['products']) == 20

    enc = tmp_path / 'catalog.enc'
    enc.write_text(cc.encrypt_catalog(catalog, 's3cret'), encoding='utf-8')
    assert cc.load_catalog(str(enc), 's3cret') == catalog
    with pytest.raises(cc.JsParseError):
        cc.load_catalog(str(enc))                                         # без пароля
    with pytest.raises(cc.JsParseError):
        cc.load_catalog(str(enc), 'wrong')

    site = tmp_path / 'site'
    site.mkdir()
    (site / 'catalog.enc').write_text(enc.read_text(), encoding='utf-8')
    (site / 'data.js').write_text(Path(ROOT, 'data.js').read_text(encoding='utf-8'), encoding='utf-8')
    assert len(cc.load_catalog(str(site))['products']) == 20              # по умолчанию data.js
    assert cc.load_catalog(str(site), 's3cret', prefer='enc') == catalog
    pw = tmp_path / 'pw.txt'
    pw.write_text(' s3cret\n', encoding='utf-8')
    assert cc.load_catalog(str(enc), '@%s' % pw) == catalog               # пароль из файла
    with pytest.raises(cc.JsParseError):
        cc.load_catalog(str(tmp_path / 'nope.json'))
    with pytest.raises(cc.JsParseError):
        cc.load_catalog(str(tmp_path))


def run(script, *args):
    return subprocess.run([sys.executable, '-I', os.path.join(SCRIPTS, script)] + list(args),
                          capture_output=True, text=True)


def test_cli_decrypt(tmp_path, catalog):
    site = tmp_path / 'site'
    site.mkdir()
    (site / 'catalog.enc').write_text(cc.encrypt_catalog(catalog, 's3cret'), encoding='utf-8')
    r = run('catalog_decrypt.py', str(site), 's3cret', str(tmp_path / 'out.json'))
    assert r.returncode == 0, r.stderr
    assert json.load(open(tmp_path / 'out.json')) == catalog
    assert '31.5' not in r.stdout                                         # цены в консоль не печатаются
    r = run('catalog_decrypt.py', str(site), 'wrong', str(tmp_path / 'x.json'))
    assert r.returncode == 1 and 'ОШИБКА' in r.stderr


def test_cli_snapshot(tmp_path, catalog):
    site = tmp_path / 'site'
    site.mkdir()
    (site / 'catalog.enc').write_text(cc.encrypt_catalog(catalog, 's3cret'), encoding='utf-8')
    r = run('catalog_snapshot.py', str(site), '--from-enc', '--password', 's3cret', '-o', str(tmp_path / 'snap.json'))
    assert r.returncode == 0, r.stderr
    assert json.load(open(tmp_path / 'snap.json'))['version'] == 2
    r = run('catalog_snapshot.py', os.path.join(ROOT, 'data.js'), '--stdout')
    assert r.returncode == 0 and '"version": 2' in r.stdout and '"img"' not in r.stdout


def test_snapshot_abv_only_when_numeric(catalog):
    catalog['products'][4]['abv'] = 40
    catalog['products'][5]['abv'] = '43%'
    snap = cs.build_snapshot(catalog, '2026-12-02')
    assert next(p for p in snap['products'] if p['id'] == 'v5')['abv'] == 40
    assert 'abv' not in next(p for p in snap['products'] if p['id'] == 'v6')
