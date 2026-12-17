# -*- coding: utf-8 -*-
"""Крепость из прочитанных строк ценников (abv_backfill)."""
import json

import abv_backfill as ab


# --- разбор строки -----------------------------------------------------------------

def test_parse_line_abv_volume_name():
    p = ab.parse_line('Коньяк Martell XO 40% 0.7л')
    assert (p['abv'], p['abv_raw'], p['volume'], p['volume_ml'], p['name']) == (40, '40%', '0.7 л', 700, 'martell xo')
    p = ab.parse_line('Текила Sierra Lime 1л 15%')                       # объём впереди крепости
    assert (p['abv'], p['volume'], p['name']) == (15, '1 л', 'sierra lime')
    assert ab.parse_line("Виски Jack Daniel's Single Barrel 50 % 0,7 л")['abv'] == 50      # пробел перед %
    assert ab.parse_line('Коньяк Meukow VS 1л,40%')['abv'] == 40                           # запятая сразу после «л»
    assert ab.parse_line('Коньяк Martell VS Single Distillery 40% 1л.')['volume'] == '1 л'
    assert ab.parse_line('Ром Havana Club Especial 37.5% 1л')['abv'] == 37.5                # точка как разделитель
    assert ab.parse_line('Шампанское Moet & Chandon Brut Imperial 0,75л. 12,5%')['volume'] == '0.75 л'


def test_parse_line_tolerates_ocr_noise():
    p = ab.parse_line("Виски Jack Daniel's Bold &amp; Spicy 0.5л 53.5%")   # html-сущность из JSON читателя
    assert (p['abv'], p['volume'], p['name']) == (53.5, '0.5 л', 'jack daniels bold spicy')
    assert ab.parse_line('Водка Three Sixty Black 42 42% 1л')['name'] == 'three sixty black 42'   # «42» в названии — не крепость
    assert ab.parse_line('Виски Glenfiddich 12Y Rum Cask 43% 1л')['name'] == 'glenfiddich 12 rum cask'
    assert ab.parse_line('Виски Lagavulin 16y 43% 0,7л')['name'] == 'lagavulin 16'
    assert ab.parse_line('Игристое вино Mondoro Asti 0,75л 7,5% сладкое')['name'] == 'mondoro asti'
    assert ab.parse_line('Виски Jameson 0,5л (пэт) 40%')['name'] == 'jameson'
    assert ab.parse_line('1л 40%')['name'] == ''                                       # только объём и крепость


def test_parse_line_packs_and_missing():
    assert ab.parse_line('Набор виски Jack Daniels Black 2х1л 40%')['volume'] == '2 × 1 л'
    assert ab.parse_line('Набор коньяка Camus Borderies 0,5л+0,5л 40%')['volume'] == '2 × 0.5 л'
    assert ab.parse_line('Набор коньяка CAMUS VSOP 40% 1л+0,5л')['volume'] == '1 л + 0.5 л'
    assert ab.parse_line('Ликер Minttu 50мл 35%')['volume'] == '50 мл'
    p = ab.parse_line('Ром ... The ... Spiced 37...')                    # обрезанное число — не крепость
    assert (p['abv'], p['volume']) == (None, None)
    assert ab.parse_line('Виски ...')['abv'] is None
    assert ab.parse_line('Напиток 100% натуральный 1л')['abv'] is None   # вне возможного — не крепость
    assert ab.parse_line(None)['abv'] is None and ab.parse_line('')['name'] == ''


def test_line_category():
    assert ab.line_category('Виски Jack Daniels Black 1л 40%') == 'whiskey'
    assert ab.line_category('Набор рома Zacapa Edicion Negra 43% 0,7л') == 'rum'
    assert ab.line_category('Вино игристое Martini Rose 0,75л, 11,5%') == 'sparkling'
    assert ab.line_category('Игрист.вино J.P.Chenet Ice 0,75л 10,5 %') == 'sparkling'
    assert ab.line_category('Бренди Ararat 5* 40% 0.7л') == 'cognac'
    assert ab.line_category('Ликер Jack Daniels Honey 35% 0.5л') == 'liqueurs'
    assert ab.line_category('Спиртной напиток Metaxa 5* 1л 38%') is None
    assert ab.line_category('1л 40%') is None


def test_abv_range_and_numbers():
    assert ab.in_range('vodka', 40) and ab.in_range('vodka', 37.5) and not ab.in_range('vodka', 30)
    assert ab.in_range('rum', 80) and not ab.in_range('rum', 82)          # Stroh 80 — в пределе
    assert ab.in_range('sparkling', 7.5) and not ab.in_range('sparkling', 20)
    assert ab.in_range('liqueurs', 32.5) and ab.in_range('unknown-cat', 40) and not ab.in_range('unknown-cat', 0.1)
    assert not ab.in_range('vodka', '40') and not ab.in_range('vodka', True)
    assert (ab.abv_num(40.0), ab.abv_num(37.5), ab.abv_num('43.2')) == (40, 37.5, 43.2)
    assert (ab.abv_text(40), ab.abv_text(37.5), ab.abv_text(None)) == ('40%', '37,5%', '—')


# --- связь ценника с позицией -------------------------------------------------------

def prods():
    return [
        {'id': 'v1', 'name': 'Absolut Vodka', 'category': 'vodka', 'volume': '1 л', 'price': 18.9},
        {'id': 'v2', 'name': 'Absolut Vodka', 'category': 'vodka', 'volume': '0.5 л', 'price': 7.6},
        {'id': 'v3', 'name': 'Danzka Forty', 'category': 'vodka', 'volume': '1 л', 'price': 9.4, 'code': '9000003'},
        {'id': 'v4', 'name': 'Jameson', 'category': 'whiskey', 'volume': '1 л', 'price': 19.6},
        {'id': 'v5', 'name': 'Jameson (набор 2 × 1 л)', 'category': 'whiskey', 'volume': '2 × 1 л', 'price': 44.6},
        {'id': 'v6', 'name': 'Courvoisier VSOP', 'category': 'cognac', 'volume': '1 л', 'price': 42.3},
        {'id': 'v7', 'name': 'Vodka Divine (подарочная коробка)', 'category': 'vodka', 'volume': '', 'price': 10.4},
        {'id': 'v8', 'name': 'Glen Grant 12 (набор с 2 стаканами)', 'category': 'whiskey', 'volume': '0.7 л', 'price': 34.6},
    ]


def tag(line, price=None, code=None, bbox=None):
    return {'line': line, 'price': price, 'code': code, 'bbox': bbox, **ab.parse_line(line)}


def test_link_by_code_is_authoritative():
    prod, how, reason, note = ab.link_tag(tag('Водка Danzka Red 1л,40%', 9.4, '9000003'), prods())
    assert prod['id'] == 'v3' and how == 'code' and not reason and not note         # название другое — артикул главнее
    prod, how, _, _ = ab.link_tag(tag('Водка Danzka Red 1л,40%', 12.0, '9000003'), prods())
    assert prod['id'] == 'v3' and how == 'code'                                      # цену не сверяем: артикул — ключ
    prod, _, reason, _ = ab.link_tag(tag('Виски X 1л 40%', 20.0, '9999999'), prods())
    assert prod is None and 'нет похожего' in reason                                 # чужого артикула нет в базе — не помеха


def test_link_by_name_and_volume():
    prod, how, reason, _ = ab.link_tag(tag('Водка Absolut Vodka 0,5л,40%', 7.6), prods())
    assert prod['id'] == 'v2' and how == 'line'                                      # объём различает 0,5 и 1 л
    prod, _, reason, _ = ab.link_tag(tag('Водка Absolut Vodka 40%', 7.6), prods())
    assert prod is None and 'близки и другие' in reason                              # без объёма — не угадываем
    prod, _, reason, _ = ab.link_tag(tag('Водка Absolut Blue 0,5л,40%', 7.6), prods())
    assert prod is None and 'нет похожего' in reason                                 # «Blue» в названии базы нет
    items = [{'name': 'Absolut Vodka', 'volume': '0.5 л', 'price': 7.6, 'boxes': [[10, 10, 60, 40]]}]
    prod, how, reason, _ = ab.link_tag(tag('Водка Absolut Blue 0,5л,40%', 7.6, bbox=[10, 10, 60, 40]), prods(), items)
    assert prod['id'] == 'v2' and how == 'item' and not reason                       # нашлось по позиции сопоставления
    prod, how, _, _ = ab.link_tag(tag('Водка Absolut Blue 0,5л,40%', 7.6, bbox=[10, 12, 60, 42]), prods(), items)
    assert prod['id'] == 'v2'                                                        # рамка с небольшим сдвигом — та же
    prod, _, reason, _ = ab.link_tag(tag('Водка Absolut Blue 0,5л,40%', 7.6, bbox=[10, 200, 60, 240]), prods(), items)
    assert prod is None                                                               # рамка другая — ценник ничей


def test_link_rejected_when_price_or_category_disagrees():
    prod, _, reason, _ = ab.link_tag(tag('Виски Jameson 1л 40%', 22.0), prods())
    assert prod is None and 'цена другая' in reason and '22,00' in reason and '19,60' in reason
    box = [5, 5, 50, 30]
    items = [{'name': 'Danzka Forty', 'volume': '1 л', 'price': 9.4, 'boxes': [box]}]
    prod, _, reason, _ = ab.link_tag(tag('Вино ... 1.0л 12%', 9.4, bbox=box), prods(), items)
    assert prod is None and 'другой категории' in reason                             # строка соседнего ценника под водкой
    prod, how, _, _ = ab.link_tag(tag('Водка ... 1.0л 40%', 9.4, bbox=box), prods(), items)
    assert prod['id'] == 'v3' and how == 'item'                                      # родное слово сходится — связь есть


def test_link_line_vs_item_resolved_by_price():
    """Строка «Набор виски Jameson 2х1л» по объёму расходится с обычным Jameson 1 л: связь по строке
    не возникает, набор связывает позиция сопоставления — при цене набора и на ценнике."""
    box = [100, 100, 160, 130]
    items = [{'name': 'Jameson (набор 2 × 1 л)', 'volume': '2 × 1 л', 'price': 44.6, 'boxes': [box]}]
    prod, how, reason, _ = ab.link_tag(tag('Набор виски Jameson 2х1л 40%', 44.6, bbox=box), prods(), items)
    assert prod['id'] == 'v5' and how == 'item' and not reason
    same = [dict(p) for p in prods()]
    next(p for p in same if p['id'] == 'v5')['price'] = 19.6
    prod, _, reason, _ = ab.link_tag(tag('Набор виски Jameson 2х1л 40%', 44.6, bbox=box), same, items)
    assert prod is None and 'цена другая' in reason                                  # у набора 19,6, на ценнике 44,6
    prod, how, reason, _ = ab.link_tag(tag('Набор виски Jameson 2х1л 40%', 19.6, bbox=box), same, items)
    assert prod['id'] == 'v5' and how == 'item' and not reason


def test_link_item_path_needs_compatible_line_and_reports_age():
    box = [1, 1, 20, 20]
    items = [{'name': 'Courvoisier VSOP', 'volume': '1 л', 'price': 42.3, 'boxes': [box]}]
    prod, _, reason, _ = ab.link_tag(tag('Tosolini C... VVIP 40% 1.0л', 42.3, bbox=box), prods(), items)
    assert prod is None and 'не похожа' in reason
    prod, how, reason, _ = ab.link_tag(tag('Коньяк ... VSOP 40% 1л', 42.3, bbox=box), prods(), items)
    assert prod['id'] == 'v6' and how == 'item' and not reason                       # строка обрезана — верим сопоставлению
    items = [{'name': 'Glen Grant 12 (набор с 2 стаканами)', 'volume': '0.7 л', 'price': 34.6, 'boxes': [box]}]
    prod, how, _, note = ab.link_tag(tag('Набор виски Glen Grant 10 Years с 2 стаканами 40% 0,7л', 34.6, bbox=box), prods(), items)
    assert prod['id'] == 'v8' and how == 'item' and 'Glen Grant 10 Years' in note and 'Glen Grant 12' in note
    prod, how, _, note = ab.link_tag(tag('Набор: виски Glen Grant 12 Years с 2 стаканами 40% 0,7л', 34.6, bbox=box), prods(), items)
    assert prod['id'] == 'v8' and how == 'line+item' and not note                    # 2 стакана — не возраст


# --- сборка по позициям --------------------------------------------------------------

def pos(pid, category='vodka', volume='1 л', abv_in_catalog=None, readings=()):
    return {'id': pid, 'name': pid, 'category': category, 'volume': volume, 'price': 10.0,
            'abv_in_catalog': abv_in_catalog, 'readings': list(readings)}


def reading(abv, photo='IMG_1', volume='1 л'):
    return {'photo': photo, 'tag': 0, 'how': 'line', 'abv': abv, 'abv_raw': '', 'volume': volume, 'price': 10.0, 'line': ''}


def test_position_status():
    assert ab.position_status(pos('a', readings=[reading(40), reading(40, 'IMG_2')]))['status'] == 'confirmed'
    p = ab.position_status(pos('a', readings=[reading(40), reading(43, 'IMG_2')]))
    assert (p['status'], p['abv'], p['reason']) == ('conflict', None, 'чтения расходятся: 40% / 43%')
    p = ab.position_status(pos('a', abv_in_catalog=43, readings=[reading(40)]))
    assert (p['status'], p['abv'], p['reason']) == ('conflict', None, 'в каталоге уже стоит 43%')
    assert ab.position_status(pos('a', abv_in_catalog=40, readings=[reading(40)]))['status'] == 'confirmed'
    p = ab.position_status(pos('a', readings=[reading(30)]))
    assert (p['status'], p['abv']) == ('out_of_range', 30) and 'vodka' in p['reason']
    assert ab.position_status(pos('b', category='rum', readings=[reading(80)]))['status'] == 'confirmed'
    assert ab.position_status(pos('c', readings=[]))['status'] == 'none'


def test_position_volume_proposal():
    p = ab.position_status(pos('a', volume='', readings=[reading(37.5, volume='3 л'), reading(None, 'IMG_2', '3 л')]))
    assert (p['status'], p['abv'], p['volume_proposed']) == ('confirmed', 37.5, '3 л')
    p = ab.position_status(pos('a', volume='', readings=[reading(40, volume='1 л'), reading(40, 'IMG_2', '0.5 л')]))
    assert p['volume_proposed'] is None                                             # объёмы расходятся — не предлагаем
    assert ab.position_status(pos('a', readings=[reading(40, volume='1 л')]))['volume_proposed'] is None   # объём уже был


BOXES = {0: [10, 10, 60, 40], 1: [100, 100, 160, 130], 2: [200, 200, 260, 240], 3: [300, 300, 360, 340], 4: [400, 400, 460, 440],
         5: [500, 900, 560, 940]}
READS = [
    {'id': 0, 'is_tag': True, 'price': 18.9, 'price_raw': '18,90 EUR', 'code': None, 'line': 'Водка Absolut Vodka 1л,40%', 'note': ''},
    {'id': 1, 'is_tag': True, 'price': 7.6, 'price_raw': '7,60 EUR', 'code': None, 'line': 'Водка ... 0,5л,40%', 'note': ''},
    {'id': 2, 'is_tag': True, 'price': 9.4, 'price_raw': '9,40 EUR', 'code': '9000003', 'line': 'Водка Danzka Red 1л,40%', 'note': ''},
    {'id': 3, 'is_tag': True, 'price': 50.0, 'price_raw': '50,00 EUR', 'code': None, 'line': 'Виски ...', 'note': ''},
    {'id': 4, 'is_tag': False, 'price': None, 'price_raw': '', 'code': None, 'line': '', 'note': 'этикетка'},
    {'id': 5, 'is_tag': True, 'price': 10.4, 'price_raw': '10,40 EUR', 'code': None, 'line': 'Водка ... 3л, 37,5%', 'note': ''},
]
ITEMS = {'IMG_0001': [
    {'name': 'Absolut Vodka', 'volume': '0.5 л', 'price': 7.6, 'boxes': [BOXES[1]]},
    {'name': 'Vodka Divine (подарочная коробка)', 'volume': None, 'price': 10.4, 'boxes': [BOXES[5]]},
]}


def make_tree(root):
    """Папка одного фото (read.json + tags.json + ocr.json шага распознавателя)."""
    folder = root / 'tags' / 'IMG_0001'
    folder.mkdir(parents=True)
    (folder / 'read.json').write_text(json.dumps(READS, ensure_ascii=False), encoding='utf-8')
    (folder / 'tags.json').write_text(json.dumps({'photo': 'IMG_0001.JPG', 'tags': [
        {'id': i, 'bbox': b} for i, b in BOXES.items()]}), encoding='utf-8')
    (folder / 'ocr.json').write_text(json.dumps({'photo': 'IMG_0001.JPG', 'summary': {'no_price': 1}, 'tags': [
        {'id': i, 'source': 'detector+ocr', 'status': 'ok' if r['is_tag'] else 'no_price', 'price': r['price'],
         'price_raw': r['price_raw'], 'score': 0.9, 'bbox': BOXES[i]} for i, r in enumerate(READS)]}), encoding='utf-8')
    return folder


def catalog():
    return {'categories': [{'id': 'vodka', 'name': 'Водка'}, {'id': 'whiskey', 'name': 'Виски'}],
            'products': prods() + [{'id': 'v9', 'name': 'Something Else', 'category': 'whiskey', 'volume': '', 'price': 50.0}]}


def test_collect_with_items(tmp_path):
    make_tree(tmp_path)
    res = ab.collect(str(tmp_path / 'tags'), catalog(), ITEMS)
    by = {p['id']: p for p in res['positions']}
    assert (by['v1']['status'], by['v1']['abv']) == ('confirmed', 40)
    assert (by['v1']['readings'][0]['photo'], by['v1']['readings'][0]['tag'], by['v1']['readings'][0]['how']) == ('IMG_0001', 0, 'line')
    assert (by['v2']['status'], by['v2']['readings'][0]['how']) == ('confirmed', 'item')
    assert (by['v3']['status'], by['v3']['readings'][0]['how']) == ('confirmed', 'code')
    assert (by['v7']['status'], by['v7']['abv'], by['v7']['volume_proposed']) == ('confirmed', 37.5, '3 л')
    assert by['v9']['status'] == 'none'                                             # строка без крепости и объёма
    s = res['summary']
    assert (s['photos'], s['tags'], s['tags_with_abv'], s['tags_linked'], s['tags_unmatched'], s['tags_unread']) == (1, 5, 4, 4, 0, 1)
    assert (s['confirmed'], s['conflict'], s['out_of_range'], s['volume_proposed']) == (4, 0, 0, 1)
    md = ab.report_md(dict(res, categories=catalog()['categories']))
    assert 'подтверждено 4' in md and '`v3` Danzka Forty (1 л) — **40%** ← IMG_0001 №2' in md
    assert '`v7` Vodka Divine (подарочная коробка) (3 л) — **37,5%**' in md and 'объём был пуст' in md
    assert '## Строка без крепости (1; примеры)' in md and 'IMG_0001 №3 «Виски ...»' in md


def test_collect_without_ocr_step_uses_read_json_alone(tmp_path):
    folder = make_tree(tmp_path)
    (folder / 'ocr.json').unlink()
    (folder / 'tags.json').unlink()
    res = ab.collect(str(tmp_path / 'tags'), catalog(), ITEMS)
    by = {p['id']: p for p in res['positions']}
    assert by['v1']['status'] == 'confirmed' and by['v3']['status'] == 'confirmed'
    assert by['v2']['status'] == 'none' and by['v7']['status'] == 'none'              # без рамок сопоставление не привязать
    assert (res['summary']['tags_linked'], res['summary']['tags_unmatched']) == (2, 2)


def test_apply_result_writes_only_confirmed(tmp_path):
    cat = catalog()
    before = json.dumps(cat, ensure_ascii=False)
    res = {'positions': [
        dict(pos('v1', readings=[reading(40)]), status='confirmed', abv=40.0, volume_proposed=None),
        dict(pos('v3', readings=[reading(40)]), status='confirmed', abv=40.0, volume_proposed=None),
        dict(pos('v2'), status='conflict', abv=None, reason='чтения расходятся'),
        dict(pos('v7', volume=''), status='confirmed', abv=37.5, volume_proposed='3 л'),
        dict(pos('v4', category='whiskey'), status='confirmed', abv=70, volume_proposed=None),   # вне предела
        dict(pos('zz'), status='confirmed', abv=40, volume_proposed=None),                        # нет в каталоге
    ]}
    new, log, stat = ab.apply_result(res, cat)
    by = {p['id']: p for p in new['products']}
    assert (by['v1']['abv'], by['v1']['abv_src'], isinstance(by['v1']['abv'], int)) == (40, 'tag', True)
    assert (by['v3']['abv'], by['v3']['abv_src']) == (40, 'tag')
    assert (by['v7']['abv'], by['v7']['volume'], by['v7']['abv_src']) == (37.5, '3 л', 'tag')
    assert 'abv' not in by['v2'] and 'abv' not in by['v4'] and by['v1']['volume'] == '1 л'
    assert stat == {'abv': 3, 'volume': 1, 'skipped': 2} and sum(1 for l in log if l.startswith('!')) == 2
    assert json.dumps(cat, ensure_ascii=False) == before                             # исходник не тронут
    path = str(tmp_path / 'c.json')
    ab.write_catalog(path, new)
    ab.write_catalog(path, new)
    raw = open(path, 'rb').read()
    assert raw == json.dumps(new, ensure_ascii=False, indent=2).encode('utf-8')      # формат файла-источника, без \n в конце
    assert open(path + '.bak', 'rb').read() == raw


def test_cli_collect_then_apply(tmp_path, capsys):
    make_tree(tmp_path)
    (tmp_path / 'items-IMG_0001.json').write_text(json.dumps({'photo': 'IMG_0001.JPG', 'items': []}), encoding='utf-8')
    cat_path, out_path = tmp_path / 'catalog.json', tmp_path / 'abv-backfill.json'
    cat_path.write_text(json.dumps(catalog(), ensure_ascii=False, indent=2), encoding='utf-8')
    argv = [str(tmp_path / 'tags'), '--items', str(tmp_path / 'items-*.json'), '--catalog', str(cat_path), '-o', str(out_path)]
    assert ab.main(argv) == 0
    out = capsys.readouterr().out
    assert 'связано 2, не связано 2' in out and 'подтверждено 2' in out              # файл сопоставления пуст — строка и артикул
    res = json.load(open(out_path, encoding='utf-8'))
    assert len(res['tags']) == 5 and res['positions'][0]['readings'] and not out_path.read_text().endswith('\n\n')
    assert ab.main(argv + ['--apply']) == 0
    out = capsys.readouterr().out
    assert 'крепость записана 2, объём взамен пустого 0' in out
    by = {p['id']: p for p in json.load(open(cat_path, encoding='utf-8'))['products']}
    assert (by['v1']['abv'], by['v3']['abv']) == (40, 40) and 'volume' in by['v7'] and by['v7']['volume'] == ''
    assert (tmp_path / 'catalog.json.bak').exists()
    assert ab.main(argv + ['--apply', '--md']) == 0                                 # повторно — те же значения
    assert 'крепость 40%' in capsys.readouterr().out
