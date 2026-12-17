# -*- coding: utf-8 -*-
"""Слияние результатов фото в extracted.json и его проверка (extracted_merge)."""
import datetime
import json

import pytest
from PIL import Image

import catalog_match as cm
import extracted_merge as em


def item(name, price, photo, code=None, conf='high', volume='0.7 л', **extra):
    o = {'name': name, 'volume': volume, 'price': price, 'price_raw': ('%s' % price).replace('.', ',') if price else '',
         'currency': 'EUR', 'code': code, 'code_confidence': 'high' if code else 'low', 'category': 'tequila',
         'confidence': conf, 'issues': [],
         'evidence': [{'photo': photo, 'bbox': [100, 100, 200, 300], 'price_bbox': [210, 310, 300, 340]}]}
    o.update(extra)
    return o


def photo_with_exif(path, taken='2026:11:17 12:57:48'):
    ex = Image.Exif()
    if taken:
        ex.get_ifd(0x8769)[0x9003] = taken
    Image.new('RGB', (40, 30), (90, 60, 30)).save(path, 'JPEG', exif=ex)


def write_items(root, photo, items, taken='2026:11:17 12:57:48'):
    raw = root / 'raw'
    raw.mkdir(exist_ok=True)
    if taken:
        photo_with_exif(str(raw / photo), taken)
    path = root / ('items-%s.json' % photo.rsplit('.', 1)[0])
    path.write_text(json.dumps({'photo': photo, 'items': items}, ensure_ascii=False), encoding='utf-8')
    return str(path)


def run(root, files, **flags):
    out = root / 'extracted.json'
    args = list(files) + ['-o', str(out), '--photos-dir', str(root / 'raw')]
    for k, v in flags.items():
        args += ['--' + k.replace('_', '-')] + ([] if v is True else [str(v)])
    code = em.main(args)
    return code, json.load(open(out))


A, B = 'IMG_0289.JPG', 'IMG_0290.JPG'


# --- слияние по артикулу ----------------------------------------------------------------------

def test_same_code_merges_photos(tmp_path):
    f1 = write_items(tmp_path, A, [item('Jose Cuervo Especial', 39.0, A, code='2133356')])
    f2 = write_items(tmp_path, B, [item('Jose Cuervo Especial Reposado', 39.0, B, code='2133356')])
    code, out = run(tmp_path, [f1, f2])
    assert code == 0 and len(out['items']) == 1
    it = out['items'][0]
    assert it['price'] == 39.0 and it['confidence'] == 'high' and it['code'] == '2133356'
    assert sorted(e['photo'] for e in it['evidence']) == [A, B]        # свидетельства и фото сложились
    assert [p['file'] for p in out['photos']] == [A, B] and not it['issues']
    assert '_batch' not in it


def test_same_code_different_prices_conflict(tmp_path):
    f1 = write_items(tmp_path, A, [item('Jose Cuervo Especial', 39.0, A, code='2133356')])
    f2 = write_items(tmp_path, B, [item('Jose Cuervo Especial', 37.0, B, code='2133356', conf='high')])
    _, out = run(tmp_path, [f1, f2])
    assert len(out['items']) == 1
    it = out['items'][0]
    assert it['price'] is None and it['confidence'] == 'low'
    conflict = [i for i in it['issues'] if i['kind'] == 'duplicate_price_conflict'][0]
    assert conflict['alternatives'] == [39.0, 37.0] and len(it['evidence']) == 2


def test_same_code_incompatible_names_not_merged(tmp_path):
    """Один артикул у двух разных названий — скорее всего ошибка чтения: позиции остаются, проверка ругается."""
    f1 = write_items(tmp_path, A, [item('Jose Cuervo Especial', 39.0, A, code='2133356')])
    f2 = write_items(tmp_path, B, [item('Fernet Branca', 25.0, B, code='2133356')])
    code, out = run(tmp_path, [f1, f2])
    assert code == 1 and len(out['items']) == 2
    assert sorted(i['name'] for i in out['items']) == ['Fernet Branca', 'Jose Cuervo Especial']


def test_same_code_different_volume_not_merged(tmp_path):
    f1 = write_items(tmp_path, A, [item('Sierra Lime', 17.8, A, code='9000004', volume='0.5 л')])
    f2 = write_items(tmp_path, B, [item('Sierra Lime', 17.8, B, code='9000004', volume='1 л')])
    code, out = run(tmp_path, [f1, f2])
    assert code == 1 and len(out['items']) == 2


def test_merge_by_name_and_volume_without_code(tmp_path):
    f1 = write_items(tmp_path, A, [item('Absolut Vodka', 15.9, A)])
    f2 = write_items(tmp_path, B, [item('ABSOLUT VODKA', 16.9, B)])
    code, out = run(tmp_path, [f1, f2])                                # разные цены без артикула — как раньше
    assert code == 0 and len(out['items']) == 1 and out['items'][0]['price'] is None
    assert out['items'][0]['confidence'] == 'low'


def test_set_is_not_merged_with_bottle_of_same_name(tmp_path):
    """Набор «2x1 л» — не бутылка «1 л», хотя названия одинаковы: цены 61,00 и 28,00 остаются у своих позиций."""
    f1 = write_items(tmp_path, A, [item("Jack Daniel's Old No. 7", 61.0, A, code='9000001', volume='2x1 л')])
    f2 = write_items(tmp_path, B, [item("Jack Daniel's Old No. 7", 28.0, B, code='9000002', volume='1 л')])
    code, out = run(tmp_path, [f1, f2])
    assert code == 0 and len(out['items']) == 2
    assert sorted(i['price'] for i in out['items']) == [28.0, 61.0]
    assert not any(i['kind'] == 'duplicate_price_conflict' for it in out['items'] for i in it['issues'])


def test_code_and_name_chains_merge_into_one(tmp_path):
    f1 = write_items(tmp_path, A, [item('Sierra Lime', 17.8, A, code='9000004')])
    f2 = write_items(tmp_path, B, [item('Sierra Lime Tequila', 17.8, B, code='9000004')])
    f3 = write_items(tmp_path, 'IMG_0291.JPG', [item('Sierra Lime', 17.8, 'IMG_0291.JPG')])
    _, out = run(tmp_path, [f1, f2, f3])
    assert len(out['items']) == 1 and len(out['items'][0]['evidence']) == 3 and out['items'][0]['code'] == '9000004'


# --- объём в названии -----------------------------------------------------------------------------

def test_volume_tail_moved_to_volume_or_stripped(tmp_path):
    f1 = write_items(tmp_path, A, [item('Mozart Chocolate 0.5 л', 13.1, A, volume=None),
                                   item('Mozart Cream 1 л', 14.3, A, volume='1 л'),
                                   item('Minttu 50мл', 3.9, A, volume=None)])
    code, out = run(tmp_path, [f1])
    by = {i['name']: i for i in out['items']}
    assert by['Mozart Chocolate']['volume'] == '0.5 л' and 'Mozart Chocolate 0.5 л' not in by
    assert by['Mozart Cream']['volume'] == '1 л'
    assert by['Minttu']['volume'] == '50мл'
    assert code == 0


def test_volume_tail_of_set_moves_whole_tail(tmp_path):
    """Хвост «2x1 л» уходит в volume целиком: объём несёт число бутылок, в названии огрызка «2x» не остаётся."""
    f1 = write_items(tmp_path, A, [item('Набор водки Danzka 40% 2x1 л', 23.5, A, volume=None)])
    code, out = run(tmp_path, [f1])
    it = out['items'][0]
    assert code == 0 and it['name'] == 'Набор водки Danzka 40%' and it['volume'] == '2x1 л'


# --- created из EXIF --------------------------------------------------------------------------------

def test_created_from_latest_exif_date(tmp_path):
    f1 = write_items(tmp_path, A, [item('X', 1.0, A)], taken='2026:11:16 09:15:00')
    f2 = write_items(tmp_path, B, [item('Y', 2.0, B)], taken='2026:11:17 12:57:48')
    _, out = run(tmp_path, [f1, f2])
    assert out['created'] == '2026-11-17'                              # дата съёмки, а не дата запуска


def test_created_flag_overrides_exif(tmp_path):
    f1 = write_items(tmp_path, A, [item('X', 1.0, A)])
    _, out = run(tmp_path, [f1], created='2026-11-10')
    assert out['created'] == '2026-11-10'


def test_created_after_shooting_is_error(tmp_path):
    f1 = write_items(tmp_path, A, [item('X', 1.0, A)])
    code, out = run(tmp_path, [f1], created='2026-12-01')
    assert code == 1 and out['created'] == '2026-12-01'                # файл записан, но проверка не прошла


def test_created_bad_flag_is_rejected(tmp_path):
    f1 = write_items(tmp_path, A, [item('X', 1.0, A)])
    with pytest.raises(SystemExit):
        run(tmp_path, [f1], created='17.11.2026')


def test_created_without_exif_warns_and_uses_today(tmp_path, capsys):
    f1 = write_items(tmp_path, A, [item('X', 1.0, A)], taken=None)
    code, out = run(tmp_path, [f1])
    assert code == 0 and out['created'] == datetime.date.today().isoformat()
    assert 'дата съёмки не найдена в EXIF' in capsys.readouterr().out


# --- валидатор ----------------------------------------------------------------------------------------

def good(**extra):
    o = item('Grey Goose', 32.9, A)
    o.update(extra)
    return o


def check(items, taken=None, allowed=None, created='2026-11-17'):
    obj = {'created': created, 'source': 'test', 'photos': [{'file': A}], 'items': items}
    return em.validate(obj, allowed if allowed is not None else {A}, {A: '2026-11-17'} if taken is None else taken)


def errs(*items, **kw):
    e, w, s = check(list(items), **kw)
    return ' | '.join(e)



def test_validate_long_names_are_not_confused():
    """Разные позиции, названия которых одинаковы в первых сорока знаках («…рецепт» и «…рецепт (декор. кожей)»),
    с разными артикулами — проверка не требует их склеивать; один артикул у разных названий — по-прежнему ошибка."""
    a = good(name='Водка «Брест-Литовск» Классический рецепт', volume='1 л', code='1100558', code_confidence='high')
    b = good(name='Водка «Брест-Литовск» Классический рецепт (декор. кожей)', volume='1 л', code='9000006', code_confidence='high')
    assert 'артикул' not in errs(a, b)
    assert 'уже использован' in errs(a, good(name='Другая водка', volume='1 л', code='1100558', code_confidence='high'))


def test_validate_errors():
    assert 'нет name' in errs({'name': '  ', 'confidence': 'low', 'issues': [{'kind': 'name_unknown'}], 'evidence': []})
    assert 'цена null' in errs(good(price=None, issues=[]))
    assert 'цена должна быть положительным' in errs(good(price='abc'), good(price=0), good(price=True))
    assert '7 цифр' in errs(good(code='12345'), good(code=2133356), good(code='12345678'))
    assert 'confidence должен быть' in errs(good(confidence='sure'), good(confidence=None))
    assert 'вне списка фото' in errs(good(evidence=[{'photo': 'IMG_9999.JPG', 'bbox': [1, 1, 2, 2]}]))
    assert 'bbox товара неверный' in errs(good(evidence=[{'photo': A}]), good(evidence=[{'photo': A, 'bbox': [5, 5, 2, 9]}]))
    assert 'price_unclear без alternatives' in errs(
        good(price=None, confidence='low', issues=[{'kind': 'price_unclear', 'alternatives': [], 'note': 'размыто'}]))
    assert 'повторяется' in errs(good(), good())
    assert 'артикул 2133356 уже использован' in errs(good(code='2133356'), good(name='Другой товар', code='2133356'))
    assert 'price_unclear несовместимо' in errs(good(confidence='high', issues=[{'kind': 'price_unclear', 'alternatives': [1, 2]}]))
    assert 'low без единого замечания' in errs(good(confidence='low'))


def test_validate_ocr_issue_kinds():
    """Цена из шага OCR: конфликт двух чтений и строка, собранная только читателем, — известные замечания,
    которые не бывают confidence high; конфликт требует двух alternatives и разрешает цену null."""
    conflict = {'kind': 'price_conflict', 'alternatives': [15.0, 16.0], 'note': 'распознаватель 15, читатель 16'}
    e, w, _ = check([good(name='A', price=None, confidence='low', issues=[conflict]),
                     good(name='B', price=5.6, confidence='medium', issues=[{'kind': 'price_ocr_uncertain', 'note': '5,.60'}])])
    assert not e and not any('неизвестный вид замечания' in x for x in w)
    assert 'цена null' in errs(good(price=None, confidence='low', issues=[]))
    assert 'price_conflict без alternatives' in errs(good(price=None, confidence='low', issues=[
        dict(conflict, alternatives=[15.0]), dict(conflict, alternatives=None)]))
    assert 'price_conflict несовместимо с confidence high' in errs(good(confidence='high', issues=[conflict]))
    assert 'price_ocr_uncertain несовместимо с confidence high' in errs(
        good(price=5.6, confidence='high', issues=[{'kind': 'price_ocr_uncertain', 'note': 'x'}]))
    assert 'price_conflict' in cm.KIND_TEXT and 'price_ocr_uncertain' in cm.KIND_TEXT


def test_validate_created_rules():
    assert 'не дата' in errs(good(), created='17.11.2026') and 'не дата' in errs(good(), created=None)
    assert 'позже самой поздней даты съёмки' in errs(good(), created='2026-11-18')
    assert not errs(good(), created='2026-11-17')
    assert not errs(good(), created='2026-12-02', taken={})                 # EXIF недоступен — сверить не с чем


def test_validate_warnings():
    e, w, s = check([good(issues=[{'kind': 'glare', 'note': 'блик'}]),                      # high + замечание
                     good(name='Второй', issues=[{'kind': 'code_unreadable', 'note': 'мелко'}]),   # мягкое — молчит
                     good(name='Третий', code='2133356', code_confidence='medium'),         # артикул не high
                     good(name='Четвёртый 0.7 л')])                                        # объём в названии
    assert not e
    assert sum('confidence high, но есть замечания glare' in x for x in w) == 1
    assert any('code_confidence=medium' in x for x in w) and any('в названии есть объём' in x for x in w)
    assert (s['items'], s['high'], s['with_code']) == (4, 4, 1)


def test_validate_partial_file_does_not_require_created():
    e, w, _ = em.validate({'photo': A, 'items': [good()]}, {A}, {A: '2026-11-17'}, partial=True)
    assert not e
    e, _, _ = em.validate({'photo': A, 'items': [good()]}, {A}, {A: '2026-11-17'})
    assert any('created' in x for x in e)


def test_check_only_mode(tmp_path, capsys):
    f1 = write_items(tmp_path, A, [item('Grey Goose', 32.9, A)])
    code, out = run(tmp_path, [f1])
    assert code == 0
    out_path = tmp_path / 'extracted.json'
    assert em.main([str(out_path), '--check-only', '--photos-dir', str(tmp_path / 'raw')]) == 0
    capsys.readouterr()
    assert em.main([str(f1), '--check-only', '--photos-dir', str(tmp_path / 'raw')]) == 0     # файл сабагента
    assert 'файл сабагента' in capsys.readouterr().out
    bad = tmp_path / 'items-bad.json'
    bad.write_text(json.dumps({'photo': 'IMG_7777.JPG', 'items': [item('X', 1.0, 'IMG_7777.JPG',
                                                                        evidence=[{'photo': 'IMG_0000.JPG'}])]}), encoding='utf-8')
    assert em.main([str(bad), '--check-only', '--photos-dir', str(tmp_path / 'raw')]) == 1    # evidence без bbox
    assert not (tmp_path / 'extracted2.json').exists()


def test_defaults_and_bad_input(tmp_path):
    f1 = write_items(tmp_path, A, [{'name': 'Bare Position', 'price': 5, 'confidence': 'medium',
                                    'evidence': [{'bbox': [1, 1, 50, 50]}], 'category': 'liqueur'}])
    _, out = run(tmp_path, [f1])
    it = out['items'][0]
    assert (it['currency'], it['price_raw'], it['code'], it['code_confidence'], it['category']) == ('EUR', '', None, None, 'liqueurs')
    assert it['evidence'][0]['photo'] == A                                   # evidence без фото — с фото файла
    bad = tmp_path / 'items-bad.json'
    bad.write_text('{"photo": "A.JPG", "nope": 1}', encoding='utf-8')
    with pytest.raises(SystemExit):
        em.main([str(bad), '-o', str(tmp_path / 'x.json')])
    with pytest.raises(SystemExit):
        em.main([str(tmp_path / 'nothing-here-*.json'), '-o', str(tmp_path / 'x.json')])
    assert not (tmp_path / 'x.json').exists()


def test_merged_output_feeds_catalog_match(tmp_path):
    """Результат слияния — обычный extracted.json: catalog_match его принимает и склеивает по артикулу."""
    f1 = write_items(tmp_path, A, [item('Grey Goose', 32.9, A, code='7654321', category='vodka', volume='1 л')])
    f2 = write_items(tmp_path, B, [item('Grey Goose', 32.9, B, code='7654321', category='vodka', volume='1 л')])
    code, out = run(tmp_path, [f1, f2])
    assert code == 0 and cm._dedup(out['items'])[0]['code'] == '7654321'


# --- крепость из строки ценника ------------------------------------------------------

def test_abv_default_fill_and_conflict(tmp_path):
    f1 = write_items(tmp_path, A, [item('Jose Cuervo Especial', 39.0, A, code='2133356')])
    code, out = run(tmp_path, [f1])
    assert code == 0 and out['items'][0]['abv'] is None                        # значения по умолчанию
    f2 = write_items(tmp_path, B, [item('Jose Cuervo Especial', 39.0, B, code='2133356', abv=38)])
    f3 = write_items(tmp_path, 'IMG_0291.JPG', [item('Jose Cuervo Especial', 39.0, 'IMG_0291.JPG', code='2133356', abv=40)])
    _, out = run(tmp_path, [f1, f2])
    assert out['items'][0]['abv'] == 38 and not out['items'][0]['issues']     # пустая крепость заполняется чтением с другого фото
    code, out = run(tmp_path, [f1, f2, f3])
    assert code == 0 and out['items'][0]['abv'] is None and out['items'][0]['confidence'] == 'medium'
    conflict = [i for i in out['items'][0]['issues'] if i['kind'] == 'abv_conflict'][0]
    assert conflict['alternatives'] == [38, 40] and 'abv_conflict' in em.KINDS and '38%' in conflict['note']
    err, _, stats = em.validate(out, {A, B, 'IMG_0291.JPG'}, {A: '2026-11-17'})
    assert not err and stats['with_abv'] == 0                                   # конфликтная крепость в позиции не остаётся


def test_validate_abv():
    assert sum('крепость abv должна быть числом' in e for e in errs(good(abv='40%'), good(name='B', abv=0),
                                                                  good(name='C', abv=97), good(name='D', abv=True)).split(' | ')) == 4
    e, w, s = check([good(abv=37.5)])
    assert not e and s['with_abv'] == 1


# --- край кадра и слабая запись ----------------------------------------------------------------------

def cut_item(name, photo, bbox=(0, 300, 60, 645), **extra):
    """Срезанная краем кадра запись без ценника."""
    o = item(name, None, photo, volume=None, conf='low', code=None,
             issues=[{'kind': 'price_unknown', 'note': 'ценник за краем кадра'}],
             evidence=[{'photo': photo, 'bbox': list(bbox)}])
    o.update(extra)
    return o


def test_cut_copy_does_not_spoil_full_view(tmp_path):
    """Срезанная запись без цены и названия — свидетельство полного вида, а не спор: данные берутся
    у полного вида, замечания срезанного не переходят, полный кадр стоит первым."""
    full = item('Nikka 41.4%', 33.1, B, code='9000007', volume='0.5 л', abv=41.4)
    cut = cut_item('Nikka', A, issues=[{'kind': 'price_unknown', 'note': 'ценник за краем кадра'},
                                       {'kind': 'volume_unknown', 'note': 'объём не виден'},
                                       {'kind': 'low_resolution', 'note': 'мелко'}])
    cut['code'], cut['code_confidence'] = '9000007', 'low'
    code, out = run(tmp_path, [write_items(tmp_path, A, [cut]), write_items(tmp_path, B, [full])])
    assert code == 0 and len(out['items']) == 1
    it = out['items'][0]
    assert (it['name'], it['volume'], it['price'], it['confidence']) == ('Nikka 41.4%', '0.5 л', 33.1, 'high')
    assert it['code_confidence'] == 'high'                              # артикул — с уверенностью записи, где он прочитан
    assert not it['issues'] and not out.get('edge_unidentified')
    assert [(e['photo'], bool(e.get('partial'))) for e in it['evidence']] == [(B, False), (A, True)]


def test_unpriced_copy_merges_as_evidence(tmp_path):
    """Нижний ряд без ценника (срезан нижним краем) + тот же товар с ценой — одна позиция без замечаний."""
    top = item('Тостов Оригинальная', 7.9, A, volume='3 л')
    bottom = cut_item('Тостов Оригинальная', B, bbox=(376, 700, 875, 998), volume='3 л')
    code, out = run(tmp_path, [write_items(tmp_path, A, [top]), write_items(tmp_path, B, [bottom])])
    assert code == 0 and len(out['items']) == 1
    it = out['items'][0]
    assert it['price'] == 7.9 and it['confidence'] == 'high' and not it['issues']
    assert [bool(e.get('partial')) for e in it['evidence']] == [False, True]


def test_merge_keeps_real_disputes(tmp_path):
    """Конфликт цен и крепости слияние не снимает; замечание одиночной записи — тоже."""
    f1 = write_items(tmp_path, A, [item('Sierra Lime', 17.8, A, code='9000004', abv=38)])
    f2 = write_items(tmp_path, B, [item('Sierra Lime', 16.0, B, code='9000004', abv=40)])
    _, out = run(tmp_path, [f1, f2])
    assert {i['kind'] for i in out['items'][0]['issues']} == {'duplicate_price_conflict', 'abv_conflict'}
    alone = item('Grey Goose', 32.9, A, issues=[{'kind': 'name_unclear', 'note': 'этикетка в тени'}])
    code, out = run(tmp_path, [write_items(tmp_path, A, [alone])])
    assert code == 0 and out['items'][0]['issues'][0]['kind'] == 'name_unclear'


def test_merge_takes_name_and_code_from_reliable_copy(tmp_path):
    """Название — у записи, прочитавшей его надёжно; артикул приходит вместе с её уверенностью."""
    short = cut_item('Nikka', A, issues=[{'kind': 'price_unknown', 'note': 'ценник за краем кадра'},
                                         {'kind': 'name_unclear', 'note': 'видно только «…KKA»'}])
    short['code'], short['code_confidence'] = '9000007', 'low'
    full = item('Nikka 41.4%', 33.1, B, code='9000007', volume='0.5 л')
    _, out = run(tmp_path, [write_items(tmp_path, A, [short]), write_items(tmp_path, B, [full])])
    it = out['items'][0]
    assert (it['name'], it['code'], it['code_confidence'], it['issues']) == ('Nikka 41.4%', '9000007', 'high', [])


def test_frame_edge_marks_partial(tmp_path):
    """Рамка у края кадра — свидетельство partial: true (страница проверки подпишет кадр)."""
    near = item('A', 1.0, A, evidence=[{'photo': A, 'bbox': [12, 100, 200, 300]}])
    bottom = item('B', 2.0, B, evidence=[{'photo': B, 'bbox': [100, 100, 200, 996]}])
    inside = item('C', 3.0, 'IMG_0291.JPG', evidence=[{'photo': 'IMG_0291.JPG', 'bbox': [60, 60, 900, 940]}])
    _, out = run(tmp_path, [write_items(tmp_path, A, [near]), write_items(tmp_path, B, [bottom]),
                            write_items(tmp_path, 'IMG_0291.JPG', [inside])])
    by = {i['name']: i['evidence'][0] for i in out['items']}
    assert by['A'].get('partial') is True and by['B'].get('partial') is True and 'partial' not in by['C']


def test_unidentified_cut_item_set_aside(tmp_path):
    """Срезанный товар без цены, артикула, объёма и прочитанного названия — не позиция: список
    edge_unidentified; такой же с объёмом остаётся позицией; без среза — тоже."""
    lost = cut_item('Barrel', A, issues=[{'kind': 'price_unknown', 'note': 'ценника нет в кадре'},
                                         {'kind': 'name_unclear', 'note': 'видно только «…RREL»'}])
    named = cut_item('Disaronno', B, bbox=(0, 500, 40, 800), volume='1 л',
                     issues=[{'kind': 'price_unknown', 'note': 'ценника нет в кадре'}])
    whole = cut_item('Sweet', 'IMG_0291.JPG', bbox=(300, 300, 400, 500),
                     issues=[{'kind': 'price_unknown', 'note': 'рейка пустая'}])
    code, out = run(tmp_path, [write_items(tmp_path, A, [lost]), write_items(tmp_path, B, [named]),
                               write_items(tmp_path, 'IMG_0291.JPG', [whole])])
    assert code == 0 and sorted(i['name'] for i in out['items']) == ['Disaronno', 'Sweet']
    edge = out['edge_unidentified']
    assert len(edge) == 1 and (edge[0]['name'], edge[0]['photo'], edge[0]['bbox']) == ('Barrel', A, [0, 300, 60, 645])
    assert '«…RREL»' in edge[0]['note'] and edge[0]['sides'] == ['L']


def test_agent_partial_flag_counts_as_cut(tmp_path):
    """Агент поставил partial: true, а рамка не у края, — сторона неизвестна, но товар срезан."""
    it = {'name': 'X', 'evidence': [{'photo': A, 'bbox': [100, 100, 200, 300], 'partial': True}]}
    assert em.side_cut(it) and not em.has_full_view(it)
    assert em.side_cut({'name': 'Y', 'evidence': [{'photo': A, 'bbox': [100, 100, 200, 300]}]}) is False


def test_validate_warns_when_tag_sits_above_bottle_middle():
    """Ценник лежит на рейке под своей бутылкой; ценник выше середины рамки товара — бутылка, влезшая
    в кадр с соседнего ряда, под чужой рейкой (например, верхи бутылок снизу под рейкой среднего ряда)."""
    e, w, _ = check([good(evidence=[{'photo': A, 'bbox': [100, 200, 200, 700], 'price_bbox': [110, 260, 190, 300]}])])
    assert not e and any('ценник y260-300 выше середины товара y200-700' in x for x in w)
    e, w, _ = check([good(evidence=[{'photo': A, 'bbox': [100, 200, 200, 700], 'price_bbox': [110, 690, 190, 720]}])])
    assert not any('середины' in x or 'не под товаром' in x for x in w)
