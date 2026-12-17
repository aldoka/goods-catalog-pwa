# -*- coding: utf-8 -*-
"""Соседние кадры по общим артикулам ценников (photo_groups)."""
import json

import photo_groups as pg

A, B, C = 'IMG_0001', 'IMG_0002', 'IMG_0003'


def frame(root, name, tags):
    """tags: [(id, код или None, [x0, y0, x1, y1])] → папка tags/<name>/ с tags.json и read.json."""
    d = root / 'tags' / name
    d.mkdir(parents=True)
    (d / 'tags.json').write_text(json.dumps({'tags': [{'id': i, 'bbox': b} for i, _, b in tags]}), encoding='utf-8')
    (d / 'read.json').write_text(json.dumps([{'id': i, 'code': c} for i, c, _ in tags if c]), encoding='utf-8')


def tag(i, code, cx, cy=500):
    return (i, code, [cx - 25, cy - 12, cx + 25, cy + 12])


def test_pairs_by_shared_codes_and_offset(tmp_path):
    """Два кадра одной полки со сдвигом и посторонний кадр: соответствие по общим артикулам, остаток мал."""
    frame(tmp_path, A, [tag(0, '1111111', 200), tag(1, '1111112', 300), tag(2, '1111113', 400), tag(3, '1111114', 500)])
    frame(tmp_path, B, [tag(0, '1111112', 100), tag(1, '1111113', 200), tag(2, '1111114', 300), tag(3, '1111119', 400)])
    frame(tmp_path, C, [tag(0, '2222222', 100), tag(1, '2222223', 200)])
    frames = pg.load_frames(str(tmp_path / 'tags'))
    pairs = pg.frame_pairs(frames, 2)
    assert [(p['a'], p['b'], p['shared'], p['ok']) for p in pairs] == [(A, B, 3, True)]
    p = pairs[0]
    assert abs(p['scale'] - 1.0) < 0.01 and p['shift'] == -200           # x_B = x_A − 200: кадр B правее, перекрытие 80 %
    assert p['covers'] == [-200, 800] and p['resid'] == 0 and p['dy'] == 0


def test_outlier_anchor_and_foreign_shelf(tmp_path):
    """Один якорь с чужой рейки — отбрасывается; кадры, где общие артикулы на разных полках, — не на одной оси."""
    assert pg.fit_x([(0, 0), (100, 110), (200, 220), (300, 330), (400, 900)])[2] <= pg.RESID
    assert pg.fit_x([(0, 900), (300, 100), (600, 400)])[2] > pg.RESID
    frame(tmp_path, A, [tag(0, '1111111', 200), tag(1, '1111112', 800), tag(2, '1111113', 600)])
    frame(tmp_path, B, [tag(0, '1111111', 100, 900), tag(1, '1111112', 700, 900), tag(2, '1111113', 500, 400)])
    pairs = pg.frame_pairs(pg.load_frames(str(tmp_path / 'tags')), 2)
    assert pairs[0]['ok'] is False                                   # по горизонтали ложится, по вертикали — нет
    assert pg.fit_x([(0, 0)]) is None


def test_hints_for_cut_items(tmp_path, capsys):
    """Срезанному товару без целого кадра — что на соседнем кадре: та же позиция целиком, тоже срезан, никого или край не покрыт."""
    frame(tmp_path, A, [tag(0, '1111111', 200), tag(1, '1111112', 300), tag(2, '1111113', 400), tag(3, '1111114', 500)])
    frame(tmp_path, B, [tag(0, '1111112', 100), tag(1, '1111113', 200), tag(2, '1111114', 300), tag(3, '1111119', 400)])
    frame(tmp_path, C, [tag(0, '2222222', 100), tag(1, '2222223', 200)])
    cut_left = {'name': 'Foo', 'evidence': [{'photo': A + '.JPG', 'bbox': [0, 300, 40, 700], 'partial': True}]}
    cut_right = {'name': 'Bar', 'evidence': [{'photo': A + '.JPG', 'bbox': [960, 300, 1000, 700], 'partial': True}]}
    whole = {'name': 'Bar', 'evidence': [{'photo': B + '.JPG', 'bbox': [750, 300, 840, 700]}]}
    again = {'name': 'Baz', 'evidence': [{'photo': A + '.JPG', 'bbox': [970, 800, 1000, 950], 'partial': True}]}
    again_b = {'name': 'Baz', 'evidence': [{'photo': B + '.JPG', 'bbox': [770, 800, 800, 950], 'partial': True}]}
    nobody = {'name': 'Qux', 'evidence': [{'photo': A + '.JPG', 'bbox': [960, 100, 1000, 250], 'partial': True}]}
    lonely = {'name': 'Solo', 'evidence': [{'photo': C + '.JPG', 'bbox': [970, 300, 1000, 700], 'partial': True}]}
    with_view = {'name': 'Both', 'evidence': [{'photo': A + '.JPG', 'bbox': [960, 300, 1000, 700], 'partial': True},
                                              {'photo': B + '.JPG', 'bbox': [100, 300, 200, 700]}]}
    ex = tmp_path / 'extracted.json'
    ex.write_text(json.dumps({'items': [cut_left, cut_right, whole, again, again_b, nobody, lonely, with_view]}), encoding='utf-8')
    out = tmp_path / 'groups.json'
    assert pg.main([str(tmp_path / 'tags'), '--extracted', str(ex), '-o', str(out)]) == 0
    text = capsys.readouterr().out
    assert '«Bar» — срезан справа на 0001' in text
    assert 'IMG_0002 видит этот край (общих артикулов 3): та же позиция, целый вид' in text
    assert '«Baz» — срезан справа на 0001' in text and 'та же позиция, тоже срезан (край)' in text
    assert '«Qux» — срезан справа на 0001' in text and 'видит этот край (общих артикулов 3): позиций нет' in text
    assert '«Foo» — срезан слева на 0001' in text and 'IMG_0002 этот край не покрывает' in text
    assert '«Solo» — срезан справа на 0003' in text and 'кадров с общими ценниками нет' in text
    assert '«Both»' not in text                                             # есть целый кадр — подсказка не нужна
    data = json.load(open(out, encoding='utf-8'))
    assert data['frames'] == {A: 4, B: 4, C: 2} and len(data['pairs']) == 1
