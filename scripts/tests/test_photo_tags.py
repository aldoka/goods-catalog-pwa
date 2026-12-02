# -*- coding: utf-8 -*-
"""Подготовка фото: детектор ценников, кропы, полосы (photo_tags)."""
import json
import os

import pytest

from conftest import make_photo

cv2 = pytest.importorskip('cv2')
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import photo_tags as pt  # noqa: E402
import photo_tiles as pti  # noqa: E402


def synth_tags(path, size=(1600, 1200), scale=0.45, n=5):
    """Синтетическая «полка»: тёмный фон, n белых ценников с крупной тёмной ценой и мелкой строкой сверху."""
    img = np.full((size[1], size[0], 3), 60, np.uint8)
    for i in range(n):
        x, y = 100 + i * 130, 300
        cv2.rectangle(img, (x, y), (x + 110, y + 40), (255, 255, 255), -1)
        cv2.putText(img, '15,00 EUR', (x + 12, y + 28), cv2.FONT_HERSHEY_SIMPLEX, scale, (20, 20, 20), 1, cv2.LINE_AA)
        cv2.putText(img, '2120569 40564534 ot 02.12.2026', (x + 8, y + 11), cv2.FONT_HERSHEY_SIMPLEX, 0.22, (60, 60, 60), 1,
                    cv2.LINE_AA)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    assert cv2.imwrite(path, img)
    return path


# --- поля кропа: математика -------------------------------------------------------------

def test_crop_frame_margins_from_width():
    side, top, bot, w, h = pt.crop_frame(200.0, 80.0)
    assert (side, top, bot) == (24.0, 90.0, 24.0)          # 0.12 / 0.45 / 0.12 от ШИРИНЫ рамки, не высоты
    assert (w, h) == (248, 194)
    side_tall, top_tall, _, w_tall, h_tall = pt.crop_frame(200.0, 300.0)   # высокая рамка — поля те же
    assert (side_tall, top_tall, w_tall) == (24.0, 90.0, 248)


def test_crop_tag_includes_line_above_frame():
    """Над рамкой — тёмная полоса («строка артикула»): в кропе с полями она есть, без полей — нет."""
    img = np.full((300, 400, 3), 255, np.uint8)
    x0, y0, x1, y1 = 100, 130, 300, 210                   # рамка 200×80
    cv2.rectangle(img, (x0, y0 - 70), (x1, y0 - 60), (0, 0, 0), -1)
    quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)
    plain = pt.crop_tag(img, quad, 1.0, (0, 0, 0))
    padded = pt.crop_tag(img, quad, 1.0)
    assert plain.shape[:2] == (80, 200) and padded.shape[:2] == (194, 248)
    assert plain[:50].min() == 255                        # без полей рамка — только белый ценник
    col = padded[:, 124]                                  # средний столбец: рамка на y 90…170
    dark_rows = np.where(col.max(axis=1) < 60)[0]
    assert dark_rows.min() >= 90 - 70 - 2 and dark_rows.max() <= 90 - 60 + 2
    assert col[95:165].min() == 255                       # сама рамка осталась на месте (не растянулась на кроп)


def test_order_quad_keeps_long_side_first():
    q = np.array([[0, 0], [10, 0], [10, 40], [0, 40]], np.float32)     # первая сторона короткая → повернуть
    assert [tuple(p) for p in pt.order_quad(q)] == [(10, 0), (10, 40), (0, 40), (0, 0)]
    with pytest.raises(ValueError):
        pt.order_quad([[0, 0], [1, 1], [2, 2]])


# --- сетка полос — та же формула, что photo_tiles --------------------------------------------

def test_strips_grid_matches_photo_tiles(tmp_path):
    make_photo(str(tmp_path / 'in' / 'a.jpg'), (2000, 1000))
    tiles = pti.prepare(str(tmp_path / 'in'), str(tmp_path / 'out'), grid=2)['photos'][0]['tiles']
    assert [t['bbox'] for t in pt.strips_grid(2000, 1000, 2, 2)] == [t['bbox'] for t in tiles]
    strips = pt.strips_grid(4032, 3024)
    assert [s['tile'] for s in strips[:2]] == ['strip-r0c0.jpg', 'strip-r0c1.jpg'] and len(strips) == 8
    assert strips[0]['bbox'] == [0, 0, 537, 269] and strips[-1]['bbox'] == [462, 731, 1000, 1000]
    assert strips[0]['bbox'][2] > 500 and strips[1]['bbox'][0] < 500      # перекрытие 15 % есть


# --- детектор на синтетике -------------------------------------------------------------------

def test_detect_on_synthetic_shelf(tmp_path):
    img = cv2.imread(synth_tags(str(tmp_path / 'shelf.png')))
    params = {k: v for k, v, _ in pt.DEFAULTS}
    tags, info, _ = pt.detect(img, params)
    assert len(tags) == 5 and info['n_candidates'] == 5
    assert all(t['score'] >= 0.5 for t in tags)                             # выше порога по умолчанию
    assert [round(t['bbox'][0]) for t in tags] == [100, 230, 360, 490, 620]  # слева направо
    assert params['min_score'] == 0.5


def test_min_score_filters_weak_frames(tmp_path):
    img = cv2.imread(synth_tags(str(tmp_path / 'shelf.png')))
    params = dict({k: v for k, v, _ in pt.DEFAULTS}, min_score=0.99)
    assert pt.detect(img, params)[0] == []


# --- полный прогон на синтетическом фото ----------------------------------------------------

def test_process_photo_outputs(tmp_path):
    src = synth_tags(str(tmp_path / 'in' / 'IMG_0001.png'))
    out = tmp_path / 'tags' / 'IMG_0001'
    res = pt.process_photo(src, str(out), scale=2.0, tile_max=1400)
    assert res['photo'] == 'IMG_0001.png' and res['size'] == [1600, 1200] and len(res['tags']) == 5
    for i, t in enumerate(res['tags']):
        assert t['id'] == i and len(t['bbox']) == 4 and len(t['quad']) == 4
        assert 0 <= t['bbox'][0] < t['bbox'][2] <= 1000 and 0 <= t['bbox'][1] < t['bbox'][3] <= 1000
        assert t['bbox'][0] <= t['cx'] <= t['bbox'][2] and t['score'] >= 0.5
        crop = Image.open(out / ('tag-%02d.jpg' % i))
        assert max(crop.size) <= 1400 and crop.size[0] > crop.size[1]
    assert json.load(open(out / 'tags.json'))['tags'] == res['tags']
    ov = Image.open(out / 'overview.jpg')
    assert max(ov.size) <= 1400 and ov.size[0] == 1400
    tiles = json.load(open(out / 'tiles.json'))
    assert tiles['photo'] == 'IMG_0001.png' and len(tiles['strips']) == 8
    for s in tiles['strips']:
        im = Image.open(out / s['tile'])
        assert max(im.size) <= 1400 and s['bbox'][0] < s['bbox'][2]
    assert sorted(f for f in os.listdir(str(out)) if f.startswith('tag-')) == ['tag-%02d.jpg' % i for i in range(5)]


def test_process_photo_folder_and_dedup_names(tmp_path, capsys):
    synth_tags(str(tmp_path / 'in' / 'a.png'))
    make_photo(str(tmp_path / 'in' / 'b.png'), (400, 300))
    make_photo(str(tmp_path / 'in' / 'notes.txt'), (10, 10))
    out = tmp_path / 'tags'
    assert pt.main([str(tmp_path / 'in'), '-o', str(out)]) == 0
    assert sorted(os.listdir(str(out))) == ['a', 'b']                 # notes.txt — не фото
    again = tmp_path / 'tags2'
    make_photo(str(tmp_path / 'one' / 'same.png'), (300, 200))
    make_photo(str(tmp_path / 'one' / 'same.jpg'), (300, 200))
    pt.main([str(tmp_path / 'one'), '-o', str(again)])
    assert sorted(os.listdir(str(again))) == ['same', 'same_2']


def test_missing_photo_and_unreadable_exit_nonzero(tmp_path, capsys):
    assert pt.main([str(tmp_path / 'nope.jpg'), '-o', str(tmp_path / 'o')]) == 1
    assert 'не найдено' in capsys.readouterr().err
    bad = tmp_path / 'broken.jpg'
    bad.write_bytes(b'\xff\xd8\xff\xe0 not really a jpeg')
    assert pt.main([str(bad), '-o', str(tmp_path / 'o2')]) == 1        # ни одно фото не обработано
    assert 'не удалось открыть' in capsys.readouterr().err


def test_without_opencv_exits_with_code_2(tmp_path, monkeypatch, capsys):
    src = make_photo(str(tmp_path / 'p.jpg'), (200, 150))
    monkeypatch.setattr(pt, 'cv2', None)
    monkeypatch.setattr(pt, 'np', None)
    assert pt.main([src, '-o', str(tmp_path / 'o')]) == 2                 # __main__ делает sys.exit(main())
    assert 'OpenCV' in capsys.readouterr().err and not (tmp_path / 'o').exists()


# --- EXIF-поворот ------------------------------------------------------------------------------

def _jpeg_with_exif(path, size, orientation=None, taken=None):
    ex = Image.Exif()
    if orientation:
        ex[0x0112] = orientation
    if taken:
        ex.get_ifd(0x8769)[0x9003] = taken
    Image.new('RGB', size, (200, 40, 40)).save(path, 'JPEG', exif=ex)
    return path


def test_exif_orientation_is_applied_like_photo_tiles(tmp_path):
    src = _jpeg_with_exif(str(tmp_path / 'r.jpg'), (80, 40), orientation=6)       # снято «портретом»
    full = pt.load_full(src, pt.photo_exif.orientation(src))
    assert full.shape[:2] == (80, 40)                                              # после поворота 40×80
    assert pt.photo_exif.orientation(str(make_photo(str(tmp_path / 'plain.jpg'), (50, 40)))) == 1
    res = pt.process_photo(src, str(tmp_path / 'o'), tile_max=200)
    assert res['size'] == [40, 80]
    im = Image.open(tmp_path / 'o' / 'overview.jpg')
    assert im.size[1] > im.size[0] and max(im.size) <= 200                         # превью повёрнуто так же
    tiles = json.load(open(tmp_path / 'o' / 'tiles.json'))
    assert tiles['size'] == [40, 80] and [s['bbox'] for s in tiles['strips']] == \
        [s['bbox'] for s in pt.strips_grid(40, 80)]                        # сетка — от повернутого размера
