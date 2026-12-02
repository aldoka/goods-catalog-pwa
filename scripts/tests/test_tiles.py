# -*- coding: utf-8 -*-
"""Превью и тайлы для фото витрин (photo_tiles)."""
import json
import os

import pytest
from PIL import Image

import photo_tiles as pt
from conftest import make_photo


def test_prepare_grids_and_tiles(tmp_path):
    make_photo(str(tmp_path / 'in' / 'a.jpg'), (3200, 2400))
    make_photo(str(tmp_path / 'in' / 'b.png'), (1200, 900))
    out = tmp_path / 'out'
    idx = pt.prepare(str(tmp_path / 'in'), str(out))
    a, b = idx['photos']
    assert (a['file'], a['grid'], len(a['tiles'])) == ('a.jpg', 3, 9)     # крупное фото → 3×3
    assert (b['file'], b['grid'], len(b['tiles'])) == ('b.png', 2, 4)     # мелкое → 2×2
    for t in a['tiles']:
        assert os.path.exists(out / t['path'])
        assert max(Image.open(out / t['path']).size) <= 1400
    assert max(Image.open(out / a['preview']).size) == 1600
    assert json.load(open(out / 'index.json'))['photos'][0]['size'] == [3200, 2400]


def test_tiles_cover_whole_photo(tmp_path):
    make_photo(str(tmp_path / 'in' / 'a.jpg'), (2000, 1000))
    idx = pt.prepare(str(tmp_path / 'in'), str(tmp_path / 'out'), grid=2)
    tiles = idx['photos'][0]['tiles']
    assert min(t['bbox'][0] for t in tiles) == 0 and min(t['bbox'][1] for t in tiles) == 0
    assert max(t['bbox'][2] for t in tiles) == 1000 and max(t['bbox'][3] for t in tiles) == 1000
    assert tiles[0]['bbox'][2] > 500 and tiles[1]['bbox'][0] < 500        # перекрытие есть
    for t in tiles:
        x0, y0, x1, y1 = t['bbox']
        assert 0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000


def test_same_stem_names_and_errors(tmp_path):
    make_photo(str(tmp_path / 'in' / 'photo.jpg'), (800, 600))
    make_photo(str(tmp_path / 'in' / 'photo.png'), (800, 600))
    idx = pt.prepare(str(tmp_path / 'in'), str(tmp_path / 'out'), grid=1)
    assert [p['preview'].split('/')[0] for p in idx['photos']] == ['photo', 'photo_2']
    with pytest.raises(SystemExit):
        pt.prepare(str(tmp_path / 'empty'), str(tmp_path / 'out2'))
