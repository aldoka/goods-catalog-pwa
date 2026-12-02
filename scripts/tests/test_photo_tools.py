# -*- coding: utf-8 -*-
"""Увеличение фрагмента фото (photo_crop) и чтение EXIF без пакетов (photo_exif)."""
import pytest
from PIL import Image

import photo_crop as pc
import photo_exif as pe


def _jpeg(path, size=(400, 300), orientation=None, taken=None, color=(200, 40, 40)):
    ex = Image.Exif()
    if orientation:
        ex[0x0112] = orientation
    if taken:
        ex.get_ifd(0x8769)[0x9003] = taken
    Image.new('RGB', size, color).save(path, 'JPEG', exif=ex)
    return str(path)


def test_exif_taken_date_and_orientation(tmp_path):
    a = _jpeg(str(tmp_path / 'a.jpg'), orientation=6, taken='2026:11:17 12:57:48')
    assert pe.taken_date(a) == '2026-11-17' and pe.orientation(a) == 6
    assert pe.read_exif(a)[0x9003] == '2026:11:17 12:57:48'
    b = _jpeg(str(tmp_path / 'b.jpg'))
    assert pe.taken_date(b) is None and pe.orientation(b) == 1 and 0x0110 not in pe.read_exif(b)
    txt = tmp_path / 'notes.txt'
    txt.write_text('not an image', encoding='utf-8')
    assert pe.taken_date(str(txt)) is None and pe.orientation(str(txt)) == 1
    assert pe.read_exif(str(tmp_path / 'missing.jpg')) == {}


def test_find_photo_case_insensitive(tmp_path):
    _jpeg(str(tmp_path / 'IMG_0289.JPG'))
    assert pe.find_photo('img_0289.jpg', [str(tmp_path)]).endswith('IMG_0289.JPG')
    assert pe.find_photo('IMG_0289', [str(tmp_path)]).endswith('IMG_0289.JPG')
    assert pe.find_photo('nope.jpg', [str(tmp_path), None]) is None


def test_crop_zoom_and_limit(tmp_path):
    src = _jpeg(str(tmp_path / 'p.jpg'), size=(4000, 3000), color=(255, 255, 255))
    out = str(tmp_path / 'sub' / 'crop.jpg')
    size, s = pc.crop(src, [100, 100, 200, 200], out, zoom=3, max_side=1400)       # 400×300 px исходника → ×3
    assert size == (1200, 900) and s == 3 and Image.open(out).size == (1200, 900)
    size, s = pc.crop(src, [0, 0, 1000, 1000], out, zoom=3, max_side=1400)         # крупный фрагмент — не длиннее max
    assert max(size) == 1400 and s < 1
    size, _ = pc.crop(src, [400, 400, 410, 410], out, zoom=3)                       # мелкий — ровно ×3, без «дорастяжки»
    assert size == (120, 90)


def test_crop_uses_exif_orientation_and_grid(tmp_path):
    src = _jpeg(str(tmp_path / 'r.jpg'), size=(80, 40), orientation=6)
    out = str(tmp_path / 'crop.jpg')
    size, _ = pc.crop(src, [0, 0, 1000, 1000], out, zoom=2)
    assert size == (80, 160) and Image.open(out).getpixel((40, 80)) == (200, 40, 40)   # bbox — от повёрнутого фото
    plain = Image.open(out).tobytes()
    assert pc.crop(src, [0, 0, 1000, 1000], out, zoom=2, grid=True)[0] == (80, 160)
    assert Image.open(out).tobytes() != plain                                       # сетка нарисована


def test_crop_rejects_bad_bbox(tmp_path, capsys):
    src = _jpeg(str(tmp_path / 'p.jpg'))
    with pytest.raises(SystemExit):
        pc.main([src, '--bbox', '10', '10', '5', '20', '-o', str(tmp_path / 'c.jpg')])
    with pytest.raises(SystemExit):
        pc.main([str(tmp_path / 'no.jpg'), '--bbox', '0', '0', '10', '10', '-o', str(tmp_path / 'c.jpg')])
    assert 'OK:' not in capsys.readouterr().out
    assert pc.main([src, '--bbox', '0', '0', '500', '500', '--zoom', '2', '-o', str(tmp_path / 'c.jpg')]) == 0
    assert 'OK:' in capsys.readouterr().out
