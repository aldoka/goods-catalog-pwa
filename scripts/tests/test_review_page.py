# -*- coding: utf-8 -*-
"""Страница проверки глазами (catalog_review_page)."""
import json
import os
import re

import pytest

pytest.importorskip('PIL')

import catalog_review_page as rp
from conftest import make_photo


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
    return str(path)


def data_of(out):
    html = (out / 'index.html').read_text(encoding='utf-8')
    assert '__DATA__' not in html
    return json.loads(re.search(r'<script type="application/json" id="d">(.*?)</script>', html, re.S).group(1))


def test_page_groups_items_by_photo_and_shelf(tmp_path):
    make_photo(str(tmp_path / 'photos' / 'IMG_0002.JPG'))
    make_photo(str(tmp_path / 'photos' / 'IMG_0001.JPG'), (2400, 1800))
    prop = {'version': 2, 'created': '2026-12-03', 'items': [
        {'op': 'new', 'id': 'b', 'name': 'Нижняя полка', 'volume': '0,5 л', 'price': 10, 'confidence': 'high', 'accept': True,
         'evidence': [{'photo': 'IMG_0001.JPG', 'bbox': [500, 600, 700, 860], 'price_bbox': [520, 870, 680, 920]}]},
        {'op': 'new', 'id': 'a', 'name': 'Верхняя <полка>', 'volume': '0,7 л', 'price': 20.5, 'confidence': 'medium', 'accept': False,
         'issues': [{'kind': 'name_unclear', 'note': 'этикетка в тени', 'bbox': [150, 220, 290, 400]}],
         'evidence': [{'photo': 'IMG_0001.JPG', 'bbox': [100, 200, 300, 600], 'price_bbox': [120, 610, 280, 660]}]},
        {'op': 'update', 'id': 'v1', 'name': 'Новое имя', 'price': 7, 'confidence': 'high',
         'evidence': [{'photo': 'IMG_0002.JPG', 'bbox': [100, 300, 300, 650], 'price_bbox': [120, 660, 280, 700]}]},
        {'op': 'remove', 'id': 'v2', 'name': 'Старый', 'reason': 'нет на витрине', 'confidence': 'high', 'accept': False},
    ]}
    snap = {'products': [{'id': 'v1', 'name': 'Старое имя', 'price': 9, 'volume': '1 л', 'code': '1000001'},
                         {'id': 'v2', 'name': 'Старый', 'price': 5, 'category': 'c'}],
            'categories': [{'id': 'c', 'name': 'Категория'}]}
    out = tmp_path / 'review'
    rp.main(['--proposal', write(tmp_path / 'p.json', prop), '--snapshot', write(tmp_path / 's.json', snap),
             '--photos', str(tmp_path / 'photos'), '--tags', str(tmp_path / 'no-tags'), '--items', str(tmp_path), '-o', str(out)])
    d = data_of(out)
    assert [p['base'] for p in d['photos']] == ['IMG_0001', 'IMG_0002']            # по имени файла
    assert [sh['items'] for sh in d['photos'][0]['shelves']] == [[2], [1]]           # полка за полкой: верх, низ
    assert d['order'] == [2, 1, 3, 4] and [len(p['hot']) for p in d['photos']] == [2, 1]
    ev = d['items'][1]['ev'][0]                                                     # №2: товар с ценником
    assert (ev['ctx'], ev['prod'], ev['tag']) == ('crops/ctx-2-0.jpg', 'crops/prod-2-0.jpg', 'crops/tag-2-0.jpg')
    assert re.fullmatch(r'(\d+% 50%|50% \d+%)', ev['pos']) and ev['line'] is None and ev['partial'] is False
    assert all((out / name).is_file() for name in (ev['ctx'], ev['prod'], ev['tag'], d['photos'][0]['overview'], d['photos'][0]['mini']))
    assert d['items'][1]['issues'][0]['bbox'] == [150, 220, 290, 400]
    assert d['items'][2]['old'] == {'name': 'Старое имя', 'price': 9, 'volume': '1 л', 'code': '1000001', 'img': None}
    assert d['items'][3]['ev'] == [] and d['cats']['c'] == 'Категория' and len(d['key']) == 12
    assert d['proposal']['items'][1]['name'] == 'Верхняя <полка>'                    # исходник — для экспорта
    assert not [f for f in os.listdir(out / 'crops') if not f.endswith('.jpg')]


def test_detector_refines_tag_and_fine_line_needs_matching_price(tmp_path):
    make_photo(str(tmp_path / 'photos' / 'IMG_0001.JPG'))
    tag_dir = tmp_path / 'tags' / 'img_0001'
    tag_dir.mkdir(parents=True)
    write(tag_dir / 'tags.json', {'tags': [{'id': 3, 'bbox': [125, 612, 275, 658]}, {'id': 4, 'bbox': [125, 800, 275, 850]}]})
    write(tag_dir / 'read.json', [{'id': 3, 'is_tag': True, 'price': 20.5, 'line': 'Виски тест 0,7л 40%'},
                                  {'id': 4, 'is_tag': True, 'price': 99, 'line': 'Чужой ценник'}])
    write(tag_dir / 'ocr.json', {'tags': [{'id': 3, 'status': 'ok', 'price': 20.5, 'price_raw': '20,50 EUR'},
                                          {'id': 4, 'status': 'partial', 'price': None, 'price_raw': '99'}]})
    src = rp.Source(str(tmp_path / 'no-photos'), str(tmp_path / 'tags'))
    assert src.snap('img_0001', [120, 610, 280, 660]) == (3, [125, 612, 275, 658])
    assert src.snap('img_0001', [120, 700, 280, 760]) is None                 # рамки детектора там нет
    assert src.line('img_0001', 3, 20.5) == 'Виски тест 0,7л 40%'
    assert src.line('img_0001', 3, 21) is None                                # цена не совпала — строка не показывается
    assert src.path('img_0001.jpg') is None                                    # папки с фото нет — позиция без фрагмента
    assert src.ocr['img_0001'] == {'3': ('ok', 20.5, '20,50 EUR'), '4': ('partial', None, '99')}
    tag = {'photo': 'IMG_0001.JPG', 'bbox': [100, 200, 300, 600], 'price_bbox': [120, 610, 280, 660]}
    prop = {'version': 2, 'items': [
        {'op': 'new', 'id': 'a', 'name': 'Тест', 'price': 20.5, 'evidence': [tag]},
        {'op': 'new', 'id': 'b', 'name': 'Без цены', 'price': None, 'evidence': [dict(tag, price_bbox=[125, 800, 275, 850])]},
        {'op': 'new', 'id': 'c', 'name': 'Мимо рамки', 'price': 5, 'evidence': [dict(tag, price_bbox=[330, 610, 390, 660])]},
    ]}
    out = tmp_path / 'review'
    rp.main(['--proposal', write(tmp_path / 'p.json', prop), '--snapshot', str(tmp_path / 'no-snapshot.json'),
             '--photos', str(tmp_path / 'photos'), '--tags', str(tmp_path / 'tags'), '-o', str(out)])
    ev = [it['ev'][0] for it in data_of(out)['items']]
    assert ev[0]['line'] == 'Виски тест 0,7л 40%' and ev[0]['ocr'] == {'status': 'ok', 'price': 20.5, 'raw': '20,50 EUR'}
    assert ev[1]['ocr']['status'] == 'partial' and ev[1]['line'] is None       # OCR не собрал цену — читателю её не дали
    assert ev[2]['ocr'] is None and ev[2]['tag']                                # рамки детектора рядом нет — ценник из предложения


def test_full_tag_and_inside_keep_the_frame(tmp_path):
    assert rp.full_tag((100, 200, 300, 250)) == (76.0, 110.0, 324.0, 274.0)       # поля — доли ширины рамки цены
    assert rp.inside((-50, -20, 150, 180), (400, 300)) == (0, 0, 200, 200)          # сдвиг внутрь, размер сохранён
    assert rp.inside((300, 250, 500, 290), (400, 300)) == (200, 250, 400.0, 290)
    assert rp.inside((-10, -10, 450, 350), (400, 300)) == (0, 0, 400.0, 300.0)      # шире кадра — обрезается
    assert rp.thumb_pos((200, 100), (0, 0, 400, 200), 0.5, (100, 50, 300, 150)) == '50% 50%'
    assert rp.thumb_pos((200, 100), (0, 0, 400, 200), 0.5, (0, 50, 100, 150)) == '0% 50%'
    assert rp.thumb_pos((100, 200), (0, 0, 200, 400), 0.5, (50, 0, 150, 100)) == '50% 0%'
    assert rp.shelf_split([(1, 500, 300), (2, 520, 100), (3, 830, 200)]) == {2: 1, 1: 1, 3: 2}
    assert rp.short_title('стеллаж WHISKEY (стена): верхняя полка — японский виски') == 'стеллаж WHISKEY (стена)'
    assert rp.short_title('') == ''


def test_best_frame_first_and_cut_frames_marked(tmp_path):
    """Позиция, снятая и срезанной, и целиком: карточка стоит под целым кадром, он первый во вкладках;
    рамка у края кадра помечается как срезанная, даже если флага в предложении нет."""
    make_photo(str(tmp_path / 'photos' / 'IMG_0602.JPG'))
    make_photo(str(tmp_path / 'photos' / 'IMG_0584.JPG'), (2400, 1800))
    make_photo(str(tmp_path / 'photos' / 'IMG_0599.JPG'), (2400, 1800))
    prop = {'version': 2, 'created': '2026-12-15', 'items': [
        {'op': 'update', 'id': 'v192', 'name': 'Nikka Miyagikyo The Barrel', 'confidence': 'high',
         'evidence': [{'photo': 'IMG_0584.JPG', 'bbox': [0, 300, 76, 645]},
                      {'photo': 'IMG_0602.JPG', 'bbox': [251, 698, 289, 825], 'price_bbox': [242, 853, 281, 875]},
                      {'photo': 'IMG_0599.JPG', 'bbox': [530, 415, 1000, 785], 'price_bbox': [564, 805, 617, 827]}]},
        {'op': 'new', 'id': 'x', 'name': 'Целый', 'price': 5, 'confidence': 'high',
         'evidence': [{'photo': 'IMG_0602.JPG', 'bbox': [400, 300, 460, 600]}]},
    ]}
    out = tmp_path / 'review'
    rp.main(['--proposal', write(tmp_path / 'p.json', prop), '--snapshot', write(tmp_path / 's.json', {'products': [{'id': 'v192', 'name': 'Nikka'}]}),
             '--photos', str(tmp_path / 'photos'), '--tags', str(tmp_path / 'no-tags'), '--items', str(tmp_path), '-o', str(out)])
    d = data_of(out)
    ev = d['items'][0]['ev']
    assert [(e['photo'], e['partial'], bool(e['tag'])) for e in ev] == [
        ('img_0602', False, True), ('img_0599', True, True), ('img_0584', True, False)]   # целый с ценником, срезанные с ценником, без
    assert [p['base'] for p in d['photos'] if 1 in p['all']] == ['IMG_0602']           # карточка — под целым кадром
    assert d['order'][:2] == [2, 1]                                                    # внутри фото — полка за полкой
    tpl = (out / 'index.html').read_text(encoding='utf-8')
    assert 'срезан краем кадра на всех кадрах' in tpl and 'лучший кадр первым' in tpl and "${x.partial ? ' · срезан' : ''}" in tpl
