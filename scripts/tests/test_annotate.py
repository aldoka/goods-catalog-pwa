# -*- coding: utf-8 -*-
"""Картинки-пояснения (catalog_annotate) и встраивание их в предложение."""
import os

import pytest
from PIL import Image

import catalog_annotate as ca
import catalog_proposal as cp
from catalog_match import issue_text
from conftest import make_photo


def photos(tmp_path):
    for n in ('shelf1.jpg', 'shelf2.jpg'):
        make_photo(str(tmp_path / n), (2400, 1800))


def test_find_photo(tmp_path):
    p = make_photo(str(tmp_path / 'photos' / 'IMG_0001.JPG'))
    assert ca.find_photo('IMG_0001.jpg', str(tmp_path / 'photos')) == p
    assert ca.find_photo('img_0001', str(tmp_path)) == p            # без расширения, другой регистр
    assert ca.find_photo('nope.jpg', str(tmp_path)) is None
    assert ca.find_photo('', str(tmp_path)) is None


def test_issue_text_formats():
    assert issue_text({'kind': 'price_unclear'}) == 'цена читается неуверенно'
    assert issue_text({'kind': 'price_unclear', 'note': 'первая цифра размыта', 'alternatives': [39.9, 89.9]}) == \
        'цена читается неуверенно: первая цифра размыта (варианты: 39,90 € / 89,90 €)'
    assert issue_text({'kind': 'price_unknown', 'note': 'цена не читается: ценник загорожен'}) == \
        'цена не читается: ценник загорожен'                          # пояснение уже самодостаточное
    assert issue_text({'kind': 'match_ambiguous', 'candidates': ['v3', 'v4']}) == \
        'похожи несколько товаров из базы (варианты: v3 / v4)'
    assert issue_text('строка') == 'строка'


def test_wrap_breaks_long_lines():
    from PIL import ImageDraw
    probe = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    f = ca.font(20)
    lines = ca.wrap(probe, 'слово ' * 40, f, 300)
    assert len(lines) > 3 and all(probe.textlength(x, font=f) <= 300 for x in lines)
    long_word = 'x' * 200
    assert all(probe.textlength(x, font=f) <= 300 for x in ca.wrap(probe, long_word, f, 300))


def test_render_cards(proposal, tmp_path):
    photos(tmp_path)
    paths = ca.render_all(proposal, str(tmp_path), str(tmp_path / 'out'), max_side=900)
    assert len(paths) == 2                                            # Glenfiddich (medium) и Grey Goose (low)
    im = Image.open(paths[0])
    assert im.size[0] == 900 and im.size[1] > 500 and os.path.getsize(paths[0]) > 15000
    assert os.path.basename(paths[0]).startswith('dispute-01-glenfiddich-12')
    assert Image.open(paths[1]).size[0] == 900


def test_render_only_and_all(proposal, tmp_path):
    photos(tmp_path)
    # порядок операций: 1 new (спор), 2 restore, 3 price, 4 update (спор), 5–6 remove
    assert len(ca.render_all(proposal, str(tmp_path), str(tmp_path / 'o1'), only={2, 3})) == 0      # без замечаний — не спор
    assert len(ca.render_all(proposal, str(tmp_path), str(tmp_path / 'o2'), only={4})) == 1
    assert len(ca.render_all(proposal, str(tmp_path), str(tmp_path / 'o3'), everything=True, only={2, 3})) == 2


def test_render_without_photo(proposal, tmp_path):
    paths = ca.render_all(proposal, str(tmp_path / 'nothing-here'), str(tmp_path / 'out'))
    assert len(paths) == 2 and all(Image.open(p).size[0] == 1100 for p in paths)


def test_render_card_without_boxes(tmp_path):
    photos(tmp_path)
    card = ca.render_card(str(tmp_path / 'shelf1.jpg'), {'name': 'X', 'confidence': 'low', 'issues': [{'kind': 'glare', 'note': 'блик'}]}, 700)
    assert card.size[0] == 700 and card.size[1] > 300


def test_embed_images(proposal, catalog, tmp_path):
    photos(tmp_path)
    out = str(tmp_path / 'embed.json')
    prop2, n = cp.embed_images(proposal, str(tmp_path), out, max_side=600)
    assert n == 2
    images = [e['image'] for o in prop2['items'] for e in o.get('evidence', []) if e.get('image')]
    assert len(images) == 2 and all(i.startswith('data:image/jpeg;base64,') for i in images)
    assert all(len(i) < 350 * 1024 for i in images)
    assert os.path.exists(out)
    assert cp.validate(prop2, catalog) == ([], [])                   # приложение такой файл примет
    assert all(not e.get('image') for o in proposal['items'] for e in o.get('evidence', []))   # исходник не изменён
