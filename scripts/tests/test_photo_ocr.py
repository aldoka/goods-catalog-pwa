# -*- coding: utf-8 -*-
"""Шаг OCR ценников (photo_ocr): разбор строки, рамки только-OCR, таблица ценников, проверка позиций."""
import json
import os

import pytest

from conftest import make_photo

cv2 = pytest.importorskip('cv2')
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import photo_ocr as po  # noqa: E402
import photo_tags as pt  # noqa: E402

SIZE = (1600, 1200)


class _Res(object):
    """Ответ движка в виде rapidocr: txts, scores, boxes (или всё None, если текста нет)."""

    def __init__(self, txts, scores, boxes):
        self.txts, self.scores, self.boxes = txts, scores, boxes


def fake_engine(lines, size=SIZE):
    """Движок без модели: lines — [(текст, рамка [[x, y]×4] в px исходника size)]; рамки пересчитываются в px копии."""
    def engine(img):
        k = img.shape[1] / float(size[0])
        return _Res([t for t, _ in lines] or None, [0.98] * len(lines) or None,
                    [[[x * k, y * k] for x, y in b] for _, b in lines] or None)
    return engine


def synth_shelf(path, size=SIZE):
    """Полка с пятью ценниками, которые находит детектор, и шестым с крупной ценой: высота его глифов выше порога
    детектора, поэтому рамку ему даёт только OCR. Возвращает строки цены [(текст, рамка в px исходника)]."""
    img = np.full((size[1], size[0], 3), 60, np.uint8)
    lines = []
    for i in range(5):
        x, y = 100 + i * 130, 300
        cv2.rectangle(img, (x, y), (x + 110, y + 40), (255, 255, 255), -1)
        cv2.putText(img, '15,00 EUR', (x + 12, y + 28), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (20, 20, 20), 1, cv2.LINE_AA)
        cv2.putText(img, '2120569 40564534 ot 02.12.2026', (x + 8, y + 11), cv2.FONT_HERSHEY_SIMPLEX, 0.22, (60, 60, 60), 1,
                    cv2.LINE_AA)
        lines.append(('15,00 EUR', [[x + 12, y + 12], [x + 105, y + 12], [x + 105, y + 30], [x + 12, y + 30]]))
    x, y = 200, 800
    cv2.rectangle(img, (x, y), (x + 260, y + 110), (255, 255, 255), -1)
    cv2.putText(img, '9,90 EUR', (x + 20, y + 75), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2, cv2.LINE_AA)
    lines.append(('9,90 EUR', [[x + 20, y + 30], [x + 230, y + 30], [x + 230, y + 80], [x + 20, y + 80]]))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    assert cv2.imwrite(path, img)
    return lines


def prepare(tmp_path):
    """Синтетическое фото после шага детектора → (путь к фото, папка рамок, tags.json детектора, строки цены)."""
    src = str(tmp_path / 'in' / 'IMG_0001.png')
    lines = synth_shelf(src)
    folder = str(tmp_path / 'tags' / 'IMG_0001')
    det = pt.process_photo(src, folder, scale=2.0, tile_max=1400)
    return src, folder, det, lines


def count_color(path, rgb, tol):
    a = np.asarray(Image.open(path).convert('RGB')).astype(int)
    return int(np.all(np.abs(a - np.array(rgb)) < tol, axis=2).sum())


# --- разбор строки --------------------------------------------------------------------------

@pytest.mark.parametrize('text, status, price', [
    ('27,00 EUR', 'ok', 27.0), ('16.50 EUR', 'ok', 16.5), (' 13,50 EUR ', 'ok', 13.5), ('| 15,00 EUR', 'ok', 15.0),
    ('49,50 E', 'ok', 49.5), ('10,00 EU', 'ok', 10.0), ('12,00 EL', 'ok', 12.0), ('10,00 FUR', 'ok', 10.0),
    ('15,00 EUR.', 'ok', 15.0),
    ('0 EUR', 'partial', None), ('EUR', 'partial', None), (',00 EUR', 'partial', None), ('5,.60 EUR', 'partial', None),
    ('12,00', 'partial', None), ('209.0 EUR', 'partial', None), ('0,00 EUR', 'partial', None), ('1 250,00 EUR', 'partial', None),
    ('JIM BEAM 1.00 L', 'partial', None), ('17,50%', 'partial', None),
    ("Maker's", 'no_price', None), ('IN 10,000 CASKS', 'no_price', None), ('151. 1872', 'no_price', None),
    ('401 or 06.11.2020', 'no_price', None), ('2120509 3001449 or 29.00 2026', 'no_price', None), ('0.7L', 'no_price', None),
])
def test_parse_price(text, status, price):
    r = po.parse_price(text)
    assert (r['status'], r['price']) == (status, price)
    assert r['price_raw'] == (text.strip() if status != 'no_price' else '')


# --- рамки ----------------------------------------------------------------------------------

def test_point_inside_uses_quad_and_falls_back_to_bbox():
    tag = {'bbox': [100, 100, 200, 200], 'quad': [[120, 120], [220, 120], [220, 220], [120, 220]]}
    assert not po.point_inside(tag, 110, 110)            # внутри bbox, но вне четырёхугольника
    assert po.point_inside(tag, 150, 150)
    assert po.point_inside({'bbox': [100, 100, 200, 200]}, 110, 110)
    assert not po.point_inside({'bbox': [100, 100, 200, 200]}, 90, 150)


def test_assign_by_center_smallest_frame_and_orphans():
    big = {'id': 0, 'bbox': [0, 400, 400, 500], 'quad': [[0, 400], [400, 400], [400, 500], [0, 500]]}
    small = {'id': 1, 'bbox': [100, 410, 200, 490], 'quad': [[100, 410], [200, 410], [200, 490], [100, 490]]}
    lone = {'id': 2, 'bbox': [700, 900, 760, 930], 'quad': [[700, 900], [760, 900], [760, 930], [700, 930]]}

    def line(cx, cy, score=0.9):
        return {'status': 'ok', 'price': 5.0, 'price_raw': '5,00 EUR', 'score': score, 'cx': cx, 'cy': cy,
                'length': 30.0, 'height': 10.0, 'box': [[cx - 15, cy - 5], [cx + 15, cy - 5], [cx + 15, cy + 5], [cx - 15, cy + 5]]}
    recs, lost, dup = po.assign([line(150, 450), line(300, 450), line(600, 915), line(160, 450, 0.5)], [big, small, lone],
                                (1000, 1000))              # px копии = доли 0–1000
    assert recs[1]['status'] == 'ok' and recs[1]['source'] == 'detector+ocr' and recs[1]['bbox'] == [135, 445, 165, 455]
    assert recs[0]['bbox'] == [285, 445, 315, 455]       # центр только в большой рамке
    assert recs[2] is None and [l['cx'] for l in lost] == [600] and dup == 1   # строка вне рамок; вторая строка в занятой рамке — повтор


def test_ocr_tag_frame_around_price_line_and_clamped_to_photo():
    def line(box, status='ok'):
        return {'status': status, 'price': 9.0, 'price_raw': '9,00 EUR', 'score': 0.95, 'box': box}
    left, right = po.FRAME_PAD[0] * 100, po.FRAME_PAD[1] * 100
    tag = po.ocr_tag(line([[500, 500], [600, 500], [600, 520], [500, 520]]), 7, (1000, 1000), 5.0)
    assert tag == {'id': 7, 'source': 'ocr', 'angle': 0.0, 'score': 0.95, 'cx': int(round((int(round(500 - left)) + int(round(600 + right))) / 2.0)),
                   'bbox': [int(round(500 - left)), int(round(500 - po.FRAME_PAD[2] * 20)), int(round(600 + right)),
                            int(round(520 + po.FRAME_PAD[3] * 20))],
                   'quad': [[int(round(500 - left)), int(round(500 - po.FRAME_PAD[2] * 20))],
                            [int(round(600 + right)), int(round(500 - po.FRAME_PAD[2] * 20))],
                            [int(round(600 + right)), int(round(520 + po.FRAME_PAD[3] * 20))],
                            [int(round(500 - left)), int(round(520 + po.FRAME_PAD[3] * 20))]]}
    edge = po.ocr_tag(line([[0, 500], [20, 500], [20, 520], [0, 520]], 'partial'), 8, (1000, 1000), 4.3)     # «EUR» у края
    assert edge['bbox'][0] == 0 and edge['bbox'][2] == int(round(20 + po.FRAME_PAD[1] * 4.3 * 20))          # рамка полной длины
    assert all(0 <= x <= 1000 and 0 <= y <= 1000 for x, y in edge['quad'])
    rot = po.ocr_tag(line([[300, 100], [310, 200], [290, 202], [280, 102]]), 9, (1000, 1000), 4.3)         # строка повёрнута на ~84°
    assert 80 < rot['angle'] < 95 and all(0 <= v <= 1000 for v in rot['bbox']) and rot['bbox'][3] - rot['bbox'][1] > 100
    assert po.ocr_tag({'status': 'ok', 'price': 1.0, 'price_raw': '1,00 EUR', 'score': 1.0,
                       'box': [[5, 5], [5, 5], [5, 5], [5, 5]]}, 3, (10, 10), 4.3) is None                    # вырожденная рамка


def test_make_labels():
    recs = {0: {'status': 'ok', 'price': 27.0}, 1: {'status': 'partial', 'price': None}, 2: {'status': 'no_price', 'price': None}}
    label_of = po.make_labels(recs)
    assert label_of({'id': 0}) == '0 · 27,00' and label_of({'id': 1}) == '1 · ?' and label_of({'id': 2}) is None
    assert label_of({'id': 40}) is None and po.fmt_price(13.5) == '13,50'


# --- полный шаг на синтетическом фото --------------------------------------------------------

def test_process_photo_adds_ocr_only_tags_crops_and_keeps_detector_tags(tmp_path, capsys):
    src, folder, det, lines = prepare(tmp_path)
    res = po.process_photo(src, folder, fake_engine(lines))
    s = res['summary']
    assert len(det['tags']) == 5 and s['detector'] == 5 and s['ocr_only'] == 1
    assert (s['ok'], s['partial'], s['no_price']) == (6, 0, 0) and s['reader_ids'] == [0, 1, 2, 3, 4, 5] and s['dup_lines'] == 0
    doc = json.load(open(os.path.join(folder, 'tags.json')))
    assert doc['tags'][:5] == det['tags'] and doc['meta']['ocr_only'] == 1
    new = doc['tags'][5]
    assert new['id'] == 5 and new['source'] == 'ocr' and set(new) == set(det['tags'][0])     # те же поля, id после детекторных
    assert 90 < new['bbox'][0] < 138 < 269 < new['bbox'][2] < 470 and 660 < new['bbox'][1] < 692 < 733 < new['bbox'][3] < 790
    recs = {r['id']: r for r in res['tags']}
    assert recs[5]['source'] == 'ocr' and recs[5]['price'] == 9.9 and recs[5]['bbox'] == [138, 692, 269, 733]
    assert [recs[i]['price'] for i in range(5)] == [15.0] * 5 and all(recs[i]['source'] == 'detector+ocr' for i in range(5))
    crops = sorted(f for f in os.listdir(folder) if f.startswith('tag-'))
    assert crops == ['tag-%02d.jpg' % i for i in range(6)]
    assert max(Image.open(os.path.join(folder, 'tag-05.jpg')).size) <= 1400                     # кроп ×2, как у детекторных
    assert json.load(open(os.path.join(folder, 'ocr.json'))) == res
    assert count_color(os.path.join(folder, 'strip-r1c0.jpg'), pt.GOLD, 20) > 100               # рамки с ценой — золотые
    out = capsys.readouterr().out
    assert 'читателю (ok 6, partial 0): id 0, 1, 2, 3, 4, 5' in out and 'ПРЕДУПРЕЖДЕНИЕ' not in out


def test_second_run_replaces_ocr_tags_instead_of_duplicating(tmp_path):
    src, folder, det, lines = prepare(tmp_path)
    res = po.process_photo(src, folder, fake_engine(lines))
    again = po.process_photo(src, folder, fake_engine(lines))
    assert [r for r in again['tags']] == res['tags'] and again['summary']['ocr_only'] == 1
    assert [t['id'] for t in json.load(open(os.path.join(folder, 'tags.json')))['tags']] == list(range(6))
    third = po.process_photo(src, folder, fake_engine(lines[:1]))                # крупный ценник OCR больше не видит
    doc = json.load(open(os.path.join(folder, 'tags.json')))
    assert doc['tags'] == det['tags'] and (third['summary']['ocr_only'], third['summary']['ok'], third['summary']['no_price']) == (0, 1, 4)
    assert not os.path.exists(os.path.join(folder, 'tag-05.jpg'))                 # её кроп тоже убран
    assert sorted(f for f in os.listdir(folder) if f.startswith('tag-')) == ['tag-%02d.jpg' % i for i in range(5)]


def test_without_ocr_lines_frames_are_muted_and_not_sent_to_the_reader(tmp_path, capsys):
    src, folder, det, lines = prepare(tmp_path)
    res = po.process_photo(src, folder, fake_engine([]))
    s = res['summary']
    assert (s['ok'], s['partial'], s['ocr_only'], s['no_price']) == (0, 0, 0, 5)
    assert json.load(open(os.path.join(folder, 'tags.json')))['tags'] == det['tags']
    strip = os.path.join(folder, 'strip-r1c0.jpg')
    assert count_color(strip, pt.MUTED, 20) > 100 and count_color(strip, pt.GOLD, 20) == 0     # рамки без цены — бледные
    assert 'читателю (ok 0, partial 0): id —' in capsys.readouterr().out


def test_partial_line_at_edge_and_read_json_untouched(tmp_path, capsys):
    src, folder, det, lines = prepare(tmp_path)
    rp = os.path.join(folder, 'read.json')
    with open(rp, 'w', encoding='utf-8') as fh:
        fh.write('[{"id":0,"is_tag":true,"price":15.0}]')
    res = po.process_photo(src, folder, fake_engine([lines[0], ('EUR', [[0, 700], [14, 700], [14, 712], [0, 712]])]))
    recs = {r['id']: r for r in res['tags']}
    assert recs[5]['status'] == 'partial' and recs[5]['price_raw'] == 'EUR' and recs[5]['price'] is None
    new = json.load(open(os.path.join(folder, 'tags.json')))['tags'][5]
    nominal = 12.0 * 93.0 / 18.0                                                                  # длина строки в px: высота «EUR» × длина/высота строки ok
    assert new['bbox'][0] == 0 and new['bbox'][2] == int(round((14 + po.FRAME_PAD[1] * nominal) * 1000.0 / SIZE[0]))
    assert open(rp, encoding='utf-8').read() == '[{"id":0,"is_tag":true,"price":15.0}]'
    assert 'после шага OCR запусти читателя заново' in capsys.readouterr().out
    assert 'partial: 5 «EUR»' in po.reader_list(res)


def test_exif_orientation_is_applied_like_photo_tags(tmp_path):
    src = str(tmp_path / 'r.jpg')
    ex = Image.Exif()
    ex[0x0112] = 6                                                                   # снято «портретом»: после поворота 40×80
    Image.new('RGB', (80, 40), (200, 40, 40)).save(src, 'JPEG', exif=ex)
    folder = str(tmp_path / 'tags' / 'r')
    det = pt.process_photo(src, folder, tile_max=200)
    assert det['size'] == [40, 80] and det['tags'] == []
    res = po.process_photo(src, folder, fake_engine([('5,00 EUR', [[10, 30], [30, 30], [30, 36], [10, 36]])], (40, 80)))
    new = json.load(open(os.path.join(folder, 'tags.json')))['tags'][-1]
    assert res['summary']['ocr_only'] == 1 and res['tags'][-1]['bbox'] == [250, 375, 750, 450]     # доли от повёрнутого фото
    assert 0 <= new['bbox'][0] < new['bbox'][2] <= 1000 and os.path.exists(os.path.join(folder, 'tag-00.jpg'))


def test_cli_rejects_mismatched_tags_and_missing_folder(tmp_path, monkeypatch, capsys):
    src, folder, _, lines = prepare(tmp_path)
    doc_path = os.path.join(folder, 'tags.json')
    doc = json.load(open(doc_path))
    doc['photo'] = 'OTHER.JPG'
    json.dump(doc, open(doc_path, 'w'))
    with pytest.raises(ValueError):
        po.process_photo(src, folder, fake_engine(lines))
    monkeypatch.setattr(po, 'make_engine', lambda: fake_engine(lines))
    assert po.main([src, '-o', str(tmp_path / 'empty')]) == 1                            # нет tags.json — ошибка
    assert 'сначала photo_tags.py' in capsys.readouterr().err
    assert po.main(['-o', str(tmp_path)]) == 1
    assert po.main([str(tmp_path / 'no.jpg'), '-o', str(tmp_path)]) == 1
    assert 'не найдено' in capsys.readouterr().err


def test_without_rapidocr_exits_with_code_2(tmp_path, monkeypatch, capsys):
    src = make_photo(str(tmp_path / 'p.jpg'))
    out = tmp_path / 'o'

    def no_engine():
        raise ImportError('No module named rapidocr')
    monkeypatch.setattr(po, 'make_engine', no_engine)
    assert po.main([src, '-o', str(out)]) == 2
    err = capsys.readouterr().err
    assert 'rapidocr' in err and '--python 3.12' in err and 'конвейер идёт дальше' in err and not out.exists()
    monkeypatch.setattr(po.pt, 'cv2', None)
    assert po.main([src, '-o', str(out)]) == 2 and 'OpenCV' in capsys.readouterr().err


# --- таблица ценников и проверка позиций ------------------------------------------------------

@pytest.fixture
def tags_dir(tmp_path):
    """Папка с ocr.json, tags.json и read.json: ok (совпало), ok (конфликт), partial (цена читателя), partial (без цены),
    не ценник, рамка без цены."""
    folder = tmp_path / 'tags' / 'IMG_0002'
    folder.mkdir(parents=True)
    frames = [[100, 300, 160, 340], [300, 300, 360, 340], [500, 300, 560, 340], [-4, 700, 60, 740], [800, 300, 860, 340], [700, 900, 760, 930]]
    tags = [{'id': i, 'bbox': b, 'quad': [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]], 'source': 'detector'}
            for i, b in enumerate(frames)]
    json.dump({'photo': 'IMG_0002.JPG', 'size': [1600, 1200], 'tags': tags}, open(folder / 'tags.json', 'w'))
    ocr = {'photo': 'IMG_0002.JPG', 'size': [1600, 1200], 'scale': 0.5, 'summary': {'no_price': 1}, 'tags': [
        {'id': 0, 'source': 'detector+ocr', 'status': 'ok', 'price': 15.0, 'price_raw': '15,00 EUR', 'score': 0.99, 'bbox': [105, 305, 155, 315]},
        {'id': 1, 'source': 'detector+ocr', 'status': 'ok', 'price': 15.0, 'price_raw': '15,00 EUR', 'score': 0.98, 'bbox': [305, 305, 355, 315]},
        {'id': 2, 'source': 'detector+ocr', 'status': 'partial', 'price': None, 'price_raw': '5,.60 EUR', 'score': 0.85, 'bbox': [505, 305, 555, 315]},
        {'id': 3, 'source': 'detector+ocr', 'status': 'partial', 'price': None, 'price_raw': '0 EUR', 'score': 0.97, 'bbox': [0, 705, 20, 715]},
        {'id': 4, 'source': 'detector+ocr', 'status': 'ok', 'price': 9.0, 'price_raw': '9,00 EUR', 'score': 0.99, 'bbox': [805, 305, 855, 315]},
        {'id': 5, 'source': 'detector+ocr', 'status': 'no_price', 'price': None, 'price_raw': '', 'score': None, 'bbox': None}]}
    json.dump(ocr, open(folder / 'ocr.json', 'w'), ensure_ascii=False)
    json.dump([
        {'id': 0, 'is_tag': True, 'price': 15.0, 'price_raw': '15,00 EUR', 'code': '2120569', 'line': 'Виски Тест 1л, 40%', 'note': 'размыт'},
        {'id': 1, 'is_tag': True, 'price': 16.0, 'price_raw': '16,00 EUR', 'code': None, 'line': '', 'note': 'размыт'},
        {'id': 2, 'is_tag': True, 'price': 5.6, 'price_raw': '5,60 EUR', 'code': None, 'line': 'Ликер Тест 0,5л', 'note': 'повёрнут'},
        {'id': 3, 'is_tag': True, 'price': None, 'price_raw': '0 EUR', 'code': None, 'line': '', 'note': 'обрезан слева'},
        {'id': 4, 'is_tag': False, 'price': None, 'price_raw': '', 'code': None, 'line': '', 'note': 'этикетка бутылки'}],
        open(folder / 'read.json', 'w'), ensure_ascii=False)
    return folder.parent


def test_table_text_from_ocr_and_read(tags_dir, capsys):
    assert po.main(['--table', str(tags_dir / 'IMG_0002')]) == 0
    out = capsys.readouterr().out
    assert 'id · рамка ценника [x0,y0,x1,y1] · цена · строка названия с ценника · артикул · статус' in out
    assert '0 · [100, 300, 160, 340] · 15,00 · Виски Тест 1л, 40% · 2120569 · ok' in out
    assert '1 · [300, 300, 360, 340] · — · — · — · price_conflict: OCR 15,00 EUR, читатель 16,00 EUR' in out
    assert '2 · [500, 300, 560, 340] · 5,60 · Ликер Тест 0,5л · — · partial: OCR «5,.60 EUR» строку не собрал, читатель «5,60 EUR»' in out
    assert '3 · [0, 700, 60, 740] · — · — · — · partial: OCR «0 EUR» строку не собрал, читатель цены не видит' in out
    assert '4 · [800, 300, 860, 340] · — · — · — · не ценник (этикетка бутылки)' in out
    assert '5 · ' not in out and 'ПРЕДУПРЕЖДЕНИЕ' not in out
    assert 'Примечания читателя по кропам: размыт ×2; повёрнут ×1; обрезан слева ×1' in out
    os.remove(str(tags_dir / 'IMG_0002' / 'read.json'))
    assert po.main(['--table', str(tags_dir / 'IMG_0002')]) == 0
    out = capsys.readouterr().out
    assert 'read.json нет' in out and 'читателю (ok 3, partial 2): id 0, 1, 2, 3, 4' in out
    assert '1 · [300, 300, 360, 340] · 15,00 · — · — · ok' in out
    assert po.main(['--table', str(tags_dir / 'nope')]) == 1


def item(name, price_bbox, price=None, conf='high', issues=None, **extra):
    it = {'name': name, 'volume': '1 л', 'price': price, 'price_raw': '', 'currency': 'EUR', 'code': None,
          'code_confidence': 'low', 'category': 'whiskey', 'confidence': conf, 'issues': issues or [],
          'evidence': [{'photo': 'IMG_0002.JPG', 'bbox': [100, 200, 160, 300], 'price_bbox': price_bbox}]}
    it.update(extra)
    return it


def check(tmp_path, tags_dir, items):
    path = tmp_path / 'items-IMG_0002.json'
    path.write_text(json.dumps({'photo': 'IMG_0002.JPG', 'items': items}, ensure_ascii=False), encoding='utf-8')
    return po.check_items(str(path), str(tags_dir)), path


def test_check_accepts_prices_taken_from_the_table(tmp_path, tags_dir):
    (err, warn), _ = check(tmp_path, tags_dir, [
        item('A', [100, 300, 160, 340], 15.0),
        item('C', [500, 300, 560, 340], 5.6, 'medium', [{'kind': 'price_ocr_uncertain', 'note': 'строку не собрал: «5,.60 EUR»'}]),
        item('D', [0, 700, 60, 740], None, 'low', [{'kind': 'price_unknown', 'note': 'срезан краем'}]),
        item('B', [300, 300, 360, 340], 15.0, 'low', [{'kind': 'price_conflict', 'note': '15 или 16', 'alternatives': [15.0, 16.0]}])])
    assert err == [] and warn == []                     # каждый ценник с ценой занят; «не ценник» не спрашивается
    (err, warn), _ = check(tmp_path, tags_dir, [item('A', [100, 300, 160, 340], 15.0)])
    assert err == []
    assert [w.split(' на ')[0] for w in warn] == ['ценник id 1 (цена спорная: OCR 15,00 / читатель 16,00)', 'ценник id 2 (5,60)',
                                                 'ценник id 3 (цена нечитаема)']


def test_check_flags_wrong_prices_and_missing_issues(tmp_path, tags_dir):
    (err, _), _ = check(tmp_path, tags_dir, [item('A', [100, 300, 160, 340], 16.0)])
    assert err == ['«A»: ценник id 0: цена 16.0, а OCR читает 15,00 — перепиши из таблицы']
    (err, _), _ = check(tmp_path, tags_dir, [item('C', [500, 300, 560, 340], 5.6)])
    assert err == ['«C»: ценник id 2: строку OCR «5,.60 EUR» движок не собрал — нужно замечание price_ocr_uncertain (цена от читателя, '
                   'confidence не выше medium) или price_unknown']
    (err, _), _ = check(tmp_path, tags_dir, [item('C', [500, 300, 560, 340], 5.6, 'high', [{'kind': 'price_ocr_uncertain', 'note': 'x'}])])
    assert err == ['«C»: ценник id 2: при price_ocr_uncertain confidence должна быть не выше medium, а не \'high\'']
    (err, _), _ = check(tmp_path, tags_dir, [item('C', [500, 300, 560, 340], 6.6, 'medium', [{'kind': 'price_ocr_uncertain', 'note': 'x'}])])
    assert err == ['«C»: ценник id 2: цена 6.6 не из чтения — строку OCR «5,.60 EUR» читатель прочитал как 5,60']
    (err, _), _ = check(tmp_path, tags_dir, [item('B', [300, 300, 360, 340], 15.0, 'medium')])
    assert len(err) == 1 and 'ценник id 1 — price_conflict (OCR 15,00, читатель 16,00): нужны цена null, alternatives [15,00, 16,00], confidence low' in err[0]
    (err, _), _ = check(tmp_path, tags_dir, [item('B', [300, 300, 360, 340], 17.0, 'low', [{'kind': 'price_conflict', 'note': 'x', 'alternatives': [15.0, 16.0]}])])
    assert err == ['«B»: ценник id 1: цена 17.0 не совпадает ни с OCR (15,00), ни с читателем (16,00)']
    (err, _), _ = check(tmp_path, tags_dir, [item('B', [300, 300, 360, 340], None, 'high', [{'kind': 'price_conflict', 'note': 'x'}])])
    assert len(err) == 2 and 'нет alternatives' in err[0] and 'должна быть не выше medium' in err[1]
    (err, _), _ = check(tmp_path, tags_dir, [item('E', [800, 300, 860, 340], 9.0)])
    assert err == ['«E»: ценник id 4 читатель признал не ценником (этикетка бутылки) — позиция не может на него опираться']


def test_check_warns_about_unknown_price_bbox_and_missing_ocr_step(tmp_path, tags_dir):
    (err, warn), _ = check(tmp_path, tags_dir, [
        item('A', [100, 300, 160, 340], 15.0),
        item('F', [600, 500, 650, 530], 12.0, 'medium', [{'kind': 'price_unclear', 'note': 'x', 'alternatives': [12.0]}])])
    assert err == []
    assert any('«F»: price_bbox [600, 500, 650, 530] не совпадает ни с одной рамкой с ценой' in w for w in warn)
    (err, warn), _ = check(tmp_path, tmp_path / 'elsewhere', [item('A', [100, 300, 160, 340], 15.0)])
    assert err == [] and warn == []                     # шага OCR не было — цена и рамки не сверяются
    (err, warn), _ = check(tmp_path, tags_dir, [item('A', [100, 300, 160, 340], 15.0, evidence=[{'photo': 'IMG_0002.JPG', 'bbox': [1, 2, 3, 4]}])])
    assert err == [] and all('не занят' in w for w in warn)


def test_check_mode_reports_format_and_tags(tmp_path, tags_dir, capsys):
    good = tmp_path / 'good.json'
    good.write_text(json.dumps({'photo': 'IMG_0002.JPG', 'items': [item('A', [100, 300, 160, 340], 15.0)]}), encoding='utf-8')
    assert po.main(['--check', str(good), '-o', str(tags_dir)]) == 0
    out = capsys.readouterr().out
    assert 'Позиций 1 · high 1' in out and out.count('Ошибок: 0') == 2 and 'не занят ни одной позицией' in out
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps({'photo': 'IMG_0002.JPG', 'items': [item('A', [100, 300, 160, 340], 16.0)]}), encoding='utf-8')
    assert po.main(['--check', str(bad), '-o', str(tags_dir)]) == 1
    out = capsys.readouterr().out
    assert 'ОШИБКА: «A»: ценник id 0: цена 16.0' in out and out.count('Ошибок: 0') == 1
    broken = tmp_path / 'broken.json'
    broken.write_text('{не json', encoding='utf-8')
    assert po.main(['--check', str(broken), '-o', str(tags_dir)]) == 1 and 'ОШИБКА' in capsys.readouterr().err
