# -*- coding: utf-8 -*-
"""Сопоставление распознанного с каталогом (catalog_match)."""
from argparse import Namespace

import catalog_match as cm
from conftest import item, ops


# --- нормализация ---------------------------------------------------------------

def test_normalize_name_drops_volume_case_and_diacritics():
    assert cm.normalize_name("Jack Daniel's 0.7 л") == cm.normalize_name('jack daniels 700ml') == 'jack daniels'
    assert cm.normalize_name('Rémy Martin VSOP') == 'remy martin vsop'
    assert cm.normalize_name('Chivas Regal 12 лет') == 'chivas regal 12'
    assert cm.normalize_name('Havana Club Añejo 7 Años') == 'havana club anejo 7'   # «Años» — как «лет»
    assert cm.normalize_name('The Glenlivet 12 Year Old') == 'glenlivet 12'
    assert cm.normalize_name('') == ''


def test_normalize_name_set_volume_leaves_no_tail():
    """«2x1 л» уходит из названия целиком — без огрызка «2x», слово «набор» остаётся признаком набора."""
    assert cm.normalize_name('Набор водки Danzka 40% 2x1 л') == 'набор водки danzka 40'
    assert cm.normalize_name("Jack Daniel's Old No. 7 (набор 2×1 л)") == 'jack daniels no 7 набор'


def test_volume_ml_units():
    assert cm.volume_ml('0,7 л') == 700
    assert cm.volume_ml('70cl') == 700
    assert cm.volume_ml('700 ml') == 700
    assert cm.volume_ml('0.7L') == 700
    assert cm.volume_ml('1 л') == 1000
    assert cm.volume_ml('50мл') == 50
    assert cm.volume_ml('200 шт') is None
    assert cm.volume_ml('') is None
    assert cm.volume_ml(None) is None


def test_volume_key_counts_every_bottle():
    """Объём набора — не бутылка: в ключе объёма число бутылок, volume_ml считается по одной бутылке."""
    assert cm.volume_ml('2x1 л') == 1000
    assert cm.volume_key('2x1 л') == (1000, 2)
    assert cm.volume_key('2×1 л') == cm.volume_key('2 х 1 л') == (1000, 2)
    assert cm.volume_key('2x0,5 л') == (500, 2) and cm.volume_key('10x50 мл') == (50, 10)
    assert cm.volume_key('Набор 2x0.7л') == (700, 2)
    assert cm.volume_key('1 л') == (1000, 1) and cm.volume_key('0.7L') == (700, 1)
    assert cm.volume_key('') is None and cm.volume_key(None) is None


def test_ages_and_digits():
    assert cm.ages('chivas regal 12') == {12}
    assert cm.ages('absolut') == set()
    assert cm.digits('12-34 56') == '123456'
    assert cm.digits(None) is None


def test_suggest_id_unique_and_translit():
    assert cm.suggest_id('Jameson Irish Whiskey', {'v1'}) == 'jameson-irish-whiskey'
    assert cm.suggest_id('Jameson Irish Whiskey', {'jameson-irish-whiskey'}) == 'jameson-irish-whiskey-2'
    assert cm.suggest_id('Русский стандарт', set()) == 'russkii-standart'
    assert cm.suggest_id('!!!', set()) == 'item'


def test_name_similarity_containment():
    a, b = cm.normalize_name("Jack Daniel's Tennessee Whiskey"), cm.normalize_name('Jack Daniels 0.7')
    assert cm.name_similarity(a, b) >= 0.86
    assert cm.name_similarity('', b) == 0.0
    assert cm.name_similarity(a, a) == 1.0


def test_score_penalties():
    prod = {'name': 'Absolut Vodka', 'volume': '1 л', 'category': 'vodka'}
    assert cm.score_item(item('Absolut Vodka', '1 л'), prod)[0] == 1.0
    s_vol, notes = cm.score_item(item('Absolut Vodka', '0.7 л'), prod)
    assert s_vol < 0.8 and 'volume_mismatch' in notes
    s_cat, notes = cm.score_item(item('Absolut Vodka', '1 л', category='rum'), prod)
    assert 'category_mismatch' in notes and s_cat < 1.0
    aged = {'name': 'Chivas Regal 12 лет', 'volume': '0.7 л'}
    assert 'age_mismatch' in cm.score_item(item('Chivas Regal 18 лет', '0.7 л'), aged)[1]


def test_score_code_wins_and_conflicts():
    with_code = {'name': 'Grey Goose', 'volume': '1 л', 'code': '7654321'}
    assert cm.score_item(item('Grey Goose VX', '1 л', code='7654321'), with_code) == (1.0, [])
    s, notes = cm.score_item(item('Grey Goose', '1 л', code='1111111'), with_code)
    assert 'code_conflict' in notes and s < 1.0
    # одинаковый 7-значный артикул достоверен и при непохожем названии — расхождение только помечается
    assert cm.score_item(item('Totally Different Thing', '1 л', code='7654321'), with_code) == (1.0, ['code_name_conflict'])
    # код не из 7 цифр — прежнее правило: непохожее название совпадением не считается
    s, notes = cm.score_item(item('Totally Different Thing', '1 л', code='12-34'), {'name': 'Grey Goose', 'code': '1234'})
    assert 'code_name_conflict' in notes and s < 0.5


def test_code7_helper():
    assert cm.code7('7654321') == '7654321' and cm.code7(' 76-54 321 ') == '7654321'
    assert cm.code7('123456') is None and cm.code7('12345678') is None and cm.code7(None) is None


def test_decide_thresholds():
    assert cm.decide(1.0, 0.3) == 'certain'
    assert cm.decide(0.9, 0.5) == 'certain'
    assert cm.decide(0.9, 0.85) == 'ambiguous'
    assert cm.decide(0.7, 0.1) == 'ambiguous'
    assert cm.decide(0.5, 0.1) == 'none'


# --- полный прогон на фикстурах --------------------------------------------------

def test_fixture_run_groups(snap, proposal):
    s = proposal['summary']
    assert (s['price'], s['restore'], s['new'], s['update'], s['remove'], s['seen']) == (1, 1, 1, 1, 2, 1)
    assert proposal['version'] == 2 and proposal['created'] == '2026-12-02'
    assert proposal['snapshot_taken_at'] == '2026-12-02'
    assert [o['id'] for o in ops(proposal, 'price')] == ['v1']
    assert ops(proposal, 'restore')[0]['id'] == 'v7'
    assert ops(proposal, 'new')[0]['name'] == 'Glenfiddich 12'


def test_fixture_price_change_and_merged_evidence(snap, proposal):
    p = ops(proposal, 'price')[0]
    assert (p['price'], p['old_price'], p['confidence'], p['accept']) == (33.5, 31.5, 'high', True)
    assert len(p['evidence']) == 2            # одна позиция на двух фото — одна операция
    assert {e['photo'] for e in p['evidence']} == {'shelf1.jpg', 'shelf2.jpg'}
    assert not p.get('issues')


def test_fixture_seen_only_for_clean_matches(snap, proposal):
    assert proposal['seen'] == {'date': '2026-12-02', 'ids': ['v3'], 'accept': True}


def test_fixture_restore_from_deleted(snap, proposal):
    r = ops(proposal, 'restore')[0]
    assert r['name'] == 'Bacardi Carta Blanca' and r['accept'] and r['confidence'] == 'high'
    assert (r['price'], r['old_price']) == (17.9, 16.9)


def test_fixture_medium_low_are_unchecked(snap, proposal):
    new = ops(proposal, 'new')[0]
    assert new['confidence'] == 'medium' and new['accept'] is False
    assert new['issues'][0]['kind'] == 'price_unclear' and new['price'] == 89.9
    upd = ops(proposal, 'update')[0]
    assert upd['id'] == 'v6' and upd['confidence'] == 'low' and upd['accept'] is False
    assert [i['kind'] for i in upd['issues']] == ['price_unknown']    # дубль замечания убран


def test_fixture_removals_scoped_and_never_accepted(snap, proposal):
    rem = ops(proposal, 'remove')
    assert sorted(o['id'] for o in rem) == ['v2', 'v4']       # только снятая категория whiskey
    assert all(o['accept'] is False for o in rem)
    assert all(i['kind'] == 'coverage_doubt' for o in rem for i in o['issues'])   # 2 из 4 — слишком много
    assert all(o['confidence'] == 'medium' for o in rem)
    assert 'Водка' in proposal['note'] and 'Ром' in proposal['note']


# --- отдельные сценарии ----------------------------------------------------------

def run(snap, items, coverage=None):
    ex = {'created': '2026-12-02', 'items': items}
    if coverage is not None:
        ex['coverage'] = coverage
    return cm.build_proposal(ex, snap)


def test_same_brand_other_volume_is_flagged_not_guessed(snap):
    prop, rep = run(snap, [item('Absolut Vodka', '0.7 л', 15.9)], {'complete': True})   # цена та же — править нечего
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v5' and upd['confidence'] == 'medium' and upd['accept'] is False
    assert 'volume_mismatch' in [i['kind'] for i in upd['issues']]
    assert not ops(prop, 'new')


def test_ambiguous_match_lists_candidates_and_holds_removal(snap):
    prop, rep = run(snap, [item('Chivas Regal', '0.7 л', 30.5)], {'complete': True})
    upd = ops(prop, 'update')[0]
    amb = [i for i in upd['issues'] if i['kind'] == 'match_ambiguous'][0]
    assert upd['id'] == 'v3' and 'v4' in amb['candidates'] and 'v3' not in amb['candidates']
    assert upd['confidence'] == 'medium' and upd['accept'] is False
    assert rep['hold_ids'] == ['v4']
    removed = [o['id'] for o in ops(prop, 'remove')]
    assert 'v3' not in removed and 'v4' not in removed and 'v1' in removed


def test_code_match_is_exact(snap):
    prop, _ = run(snap, [item('Grey Goose VX', '1 л', 32.9, code='7654321')], {'complete': True})
    assert prop['seen']['ids'] == ['v6'] and not ops(prop, 'new')


def test_code_match_with_very_different_name_updates_name(snap):
    """Артикул совпал, название совсем другое: товар тот же (не new), предлагаем правку имени."""
    prop, rep = run(snap, [item('Гусь Серый Флагман 1л', '1 л', 32.9, code='7654321', code_confidence='high')], {'complete': True})
    assert not ops(prop, 'new')
    upd = ops(prop, 'update')
    assert len(upd) == 1 and upd[0]['id'] == 'v6' and upd[0]['op'] == 'update'
    assert upd[0]['name'] == 'Гусь Серый Флагман 1л'          # операция несёт новое имя — его применит apply
    assert [i['kind'] for i in upd[0]['issues']] == ['code_name_conflict']
    assert upd[0]['confidence'] == 'medium' and upd[0]['accept'] is False   # правку имени проверяет пользователь
    assert rep['items'][0]['verdict'] == 'certain' and rep['items'][0]['candidates'][0]['score'] == 1.0


def test_code_match_beats_second_candidate_by_name(snap):
    """Артикул точнее похожего названия: позиция с кодом v6 не уходит к похожему по имени другому товару."""
    prop, rep = run(snap, [item('Absolut Vodka Grey Goose', '1 л', 40.0, code='7654321')], {'complete': True})
    assert [o['id'] for o in prop['items'] if o['op'] != 'remove'] == ['v6']
    cands = rep['items'][0]['candidates']
    assert cands[0]['id'] == 'v6' and cands[0]['score'] == 1.0 and cands[1]['score'] < 0.9
    assert rep['items'][0]['verdict'] == 'certain'


def test_code_match_keeps_price_change_and_merge(snap):
    """По артикулу тот же товар на двух фото с одной ценой — одна операция; цена отличается от базы — price."""
    prop, _ = run(snap, [item('Grey Goose', '1 л', 40.0, code='7654321'), item('Grey Goose', '1 л', 40.0, code='7654321')],
                  {'complete': True})
    assert [o['id'] for o in prop['items'] if o['op'] != 'remove'] == ['v6']
    p = ops(prop, 'price')[0]
    assert (p['price'], p['old_price']) == (40.0, 32.9)
    assert p['name'] == 'Grey Goose'                                       # названия совпали — имя из базы, без правки


def test_price_outlier_is_flagged(snap):
    prop, _ = run(snap, [item('Johnnie Walker Black Label', '0.7 л', 60.0)], {'complete': True})
    p = ops(prop, 'price')[0]
    assert p['confidence'] == 'medium' and p['accept'] is False
    assert [i['kind'] for i in p['issues']] == ['price_outlier']
    assert '+77%' in p['issues'][0]['note']


def test_moderate_price_change_is_fine(snap):
    prop, _ = run(snap, [item('Johnnie Walker Black Label', '0.7 л', 39.9)], {'complete': True})
    p = ops(prop, 'price')[0]
    assert p['confidence'] == 'high' and p['accept'] is True and not p.get('issues')


def test_duplicate_with_conflicting_prices(snap):
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9), item('ABSOLUT VODKA 1L', price=16.9)])
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v5' and upd['confidence'] == 'low' and 'price' not in upd
    conflict = [i for i in upd['issues'] if i['kind'] == 'duplicate_price_conflict'][0]
    assert conflict['alternatives'] == [15.9, 16.9]
    assert 'price_unknown' not in [i['kind'] for i in upd['issues']]


def test_same_price_duplicates_are_merged(snap):
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9), item('Absolut Vodka', '1 л', 15.9, conf='high')])
    assert prop['seen']['ids'] == ['v5'] and len(prop['items']) == 0


def test_low_confidence_is_not_seen(snap):
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9, conf='low')])
    upd = ops(prop, 'update')[0]
    assert upd['confidence'] == 'low' and upd['accept'] is False and not prop.get('seen')


def test_missing_confidence_defaults_to_medium(snap):
    prop, _ = run(snap, [{'name': 'Absolut Vodka', 'volume': '1 л', 'price': 15.9}])
    upd = ops(prop, 'update')[0]
    assert upd['confidence'] == 'medium'
    assert 'confidence_missing' in [i['kind'] for i in upd['issues']]


def test_unreadable_price_keeps_alternatives(snap):
    prop, _ = run(snap, [item('Havana Club 7', '0.7 л', None, conf='low',
                              issues=[{'kind': 'price_unclear', 'alternatives': [22.5, 28.5], 'note': 'размыто'}])])
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v8' and upd['confidence'] == 'low'
    assert [i['kind'] for i in upd['issues']] == ['price_unknown', 'price_unclear']


def test_new_item_fields_and_id(snap):
    prop, _ = run(snap, [item('Jameson Irish Whiskey', '0.7 л', 21.9, country='Ирландия', category='whiskey',
                              code='1234567', code_confidence='high')])
    new = ops(prop, 'new')[0]
    assert new['id'] == 'jameson-irish-whiskey' and new['accept'] and new['confidence'] == 'high'
    assert (new['category'], new['country'], new['code']) == ('whiskey', 'Ирландия', '1234567')


def test_new_without_price_or_name_is_unchecked(snap):
    prop, _ = run(snap, [item('Mystery Bottle', '0.7 л', None), item('', '0.7 л', 10.0)])
    low = [o for o in ops(prop, 'new') if o['name'] == 'Mystery Bottle'][0]
    assert low['accept'] is False and 'price' not in low
    assert 'price_unknown' in [i['kind'] for i in low['issues']]
    nameless = [o for o in ops(prop, 'new') if o['name'] == 'Без названия'][0]
    assert nameless['confidence'] == 'low'


def test_currency_other_than_eur_is_flagged(snap):
    prop, _ = run(snap, [item('Jameson Irish Whiskey', '0.7 л', 21.9, currency='USD')])
    new = ops(prop, 'new')[0]
    assert new['accept'] is False and 'currency' in [i['kind'] for i in new['issues']]


def test_coverage_complete_proposes_all_unseen(snap):
    prop, _ = run(snap, [item('Jack Daniel\'s Tennessee Whiskey', '0.7 л', 31.5)], {'complete': True})
    rem = {o['id']: o for o in ops(prop, 'remove')}
    assert sorted(rem) == ['v2', 'v3', 'v4', 'v5', 'v6', 'v8']      # v7 уже удалён — не предлагается
    assert all(o['accept'] is False for o in rem.values())
    assert rem['v8']['confidence'] == 'high'                          # 1 из 1 в роме — без сомнения
    assert rem['v2']['confidence'] == 'medium'                        # 3 из 4 в виски — слишком много
    assert rem['v2']['issues'][0]['kind'] == 'coverage_doubt'


def test_coverage_inferred_when_missing(snap):
    whiskey = [item(n, '0.7 л', 30.5) for n in ("Jack Daniel's Tennessee Whiskey", 'Johnnie Walker Black Label',
                                                'Chivas Regal 12', 'Chivas Regal 18')]
    prop, rep = run(snap, whiskey)
    assert rep['coverage_inferred'] is True
    assert prop['coverage']['categories'] == ['whiskey']
    assert rep['not_covered_categories'] == ['vodka', 'rum']
    assert ops(prop, 'remove') == []            # виски сняты и все найдены; водка и ром не сняты — не трогаем


def test_coverage_inferred_removals_are_flagged(snap):
    prop, rep = run(snap, [item("Jack Daniel's Tennessee Whiskey", '0.7 л', 31.5)])
    # одна водка из двух найдена → 50% < 70%: водка не считается снятой полностью
    prop2, rep2 = run(snap, [item("Jack Daniel's Tennessee Whiskey", '0.7 л', 31.5), item('Absolut Vodka', '1 л', 15.9),
                             item('Grey Goose', '1 л', 32.9)])
    v6 = [o for o in ops(prop2, 'remove') if o['id'] == 'v6']
    assert prop['coverage']['categories'] == [] and not ops(prop, 'remove')
    assert not v6                                   # обе водки найдены — удалять нечего
    rum = [o for o in ops(prop2, 'remove') if o['id'] == 'v8']
    assert not rum and rep2['not_covered_categories'] == ['whiskey', 'rum']


def test_unknown_category_does_not_crash(snap):
    """Товар с категорией, которой нет в каталоге (опечатка, категорию удалили), не роняет сопоставление."""
    snap['products'].append({'id': 'v9', 'name': 'Странный товар', 'category': 'typo-cat', 'volume': '0.7 л', 'price': 9.9})
    prop, rep = run(snap, [item("Jack Daniel's Tennessee Whiskey", '0.7 л', 31.5)])
    assert rep['not_covered_categories'] == ['whiskey', 'vodka', 'rum', 'typo-cat']   # незнакомая — в конце списка
    assert ops(prop, 'remove') == []
    prop2, _ = run(snap, [item("Jack Daniel's Tennessee Whiskey", '0.7 л', 31.5)], {'complete': True})
    assert 'v9' not in [o['id'] for o in ops(prop2, 'remove')]               # по ней удаления не предлагаются


# --- крепость из строки ценника ------------------------------------------------------

def test_new_item_carries_abv(snap):
    new = ops(run(snap, [item('Jameson Irish Whiskey', '0.7 л', 21.9, abv=40)])[0], 'new')[0]
    assert new['abv'] == 40 and new['accept'] is True
    assert ops(run(snap, [item('Jameson Irish Whiskey', '0.7 л', 21.9, abv=37.5)])[0], 'new')[0]['abv'] == 37.5
    assert 'abv' not in ops(run(snap, [item('Jameson Irish Whiskey', '0.7 л', 21.9)])[0], 'new')[0]


def test_matched_item_fills_missing_abv(snap):
    """В базе крепости нет — операция update с abv, надёжная и отмеченная."""
    prop, rep = run(snap, [item('Chivas Regal 12', '0.7 л', 30.5, abv=40)], {'complete': True})
    upd = ops(prop, 'update')[0]
    assert (upd['id'], upd['abv'], upd['confidence'], upd['accept']) == ('v3', 40, 'high', True)
    assert not upd.get('issues') and not prop.get('seen')                    # есть изменение — в «проверено без изменений» не попадает
    assert rep['items'][0]['abv'] == 40
    assert ops(run(snap, [item('Bacardi Carta Blanca', '1 л', 17.9, abv=37.5)], {'complete': True})[0], 'restore')[0]['abv'] == 37.5


def test_abv_mismatch_is_flagged_and_unchecked(snap):
    """В базе 40%, на ценнике 43%: операция несёт крепость с ценника, но уверенность не выше medium и галочка снята —
    так же, как у volume_mismatch и code_conflict."""
    snap['products'][4]['abv'] = 40                         # v5 Absolut Vodka 1 л
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9, abv=43)], {'complete': True})
    upd = ops(prop, 'update')[0]
    assert (upd['id'], upd['abv'], upd['confidence'], upd['accept']) == ('v5', 43, 'medium', False)
    m = [i for i in upd['issues'] if i['kind'] == 'abv_mismatch']
    assert len(m) == 1 and m[0]['alternatives'] == [40, 43] and '40%' in m[0]['note'] and '43%' in m[0]['note']
    assert cm.issue_text(m[0]).endswith('(варианты: 40% / 43%)')
    assert not prop.get('seen') and prop['summary']['update'] == 1
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9, abv=40)], {'complete': True})     # та же крепость — без изменений
    assert 'v5' in prop['seen']['ids'] and not ops(prop, 'update')
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9, abv=43, fix={'abv': 41})], {'complete': True})
    upd = ops(prop, 'update')[0]
    assert (upd['abv'], upd['accept']) == (41, True) and not upd.get('issues')                          # решил агент — без замечания


def test_merge_items_abv_fill_and_conflict():
    first = {'name': 'A', 'volume': '1 л', 'price': 15.9, 'confidence': 'high', 'issues': [], 'abv': None}
    cm._merge_items(first, {'name': 'A', 'volume': '1 л', 'price': 15.9, 'confidence': 'high', 'abv': 40})
    assert first['abv'] == 40 and first['confidence'] == 'high' and not first['issues']
    cm._merge_items(first, {'name': 'A', 'volume': '1 л', 'price': 15.9, 'confidence': 'high', 'abv': 43})
    assert first['abv'] is None and first['confidence'] == 'medium' and first['price'] == 15.9
    conflict = first['issues'][0]
    assert conflict['kind'] == 'abv_conflict' and conflict['alternatives'] == [40, 43]
    cm._merge_items(first, {'name': 'A', 'volume': '1 л', 'price': 15.9, 'confidence': 'low', 'abv': 43})
    assert first['abv'] is None and first['confidence'] == 'medium'            # уверенность не выше medium, ниже не падает
    assert sum(1 for i in first['issues'] if i['kind'] == 'abv_conflict') == 1    # третье чтение конфликта не удваивает
    for kind in ('abv_conflict', 'abv_mismatch'):
        assert kind in cm.KIND_TEXT


def test_abv_conflict_across_photos_reaches_proposal(snap):
    prop, _ = run(snap, [item('Chivas Regal 12', '0.7 л', 30.5, abv=40), item('Chivas Regal 12', '0.7 л', 30.5, abv=43)],
                  {'complete': True})
    upd = ops(prop, 'update')[0]
    assert (upd['id'], upd['confidence'], upd['accept']) == ('v3', 'medium', False) and 'abv' not in upd
    assert 'abv_conflict' in [i['kind'] for i in upd['issues']] and 'цена' not in upd['issues'][-1]['note']


def test_edge_unidentified_holds_similar_products(snap):
    """Срезанный краем товар, который не опознать, не даёт ни правки, ни удаления похожему товару базы:
    товар удерживается, кандидаты — в отчёте."""
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [],
          'edge_unidentified': [{'name': 'Barrel', 'volume': None, 'photo': 'IMG_0584.JPG', 'bbox': [0, 300, 60, 645],
                                 'note': 'видно только «…RREL»'}]}
    prop, report = cm.build_proposal(ex, snap)
    near = [p for p in snap['products'] if 'barrel' in p.get('name', '').lower() and not p.get('deleted')]
    if near:
        assert set(p['id'] for p in near) <= set(report['hold_ids'])
        assert report['edge_unidentified'][0]['candidates']
    assert not [o for o in prop['items'] if o.get('op') in ('update', 'price', 'restore')]


def test_new_item_looking_like_unresolved_catalog_product(snap):
    """Новый товар с той же ценой и первым словом названия, что у товара базы без надёжного совпадения
    (здесь — удержан из-за неопознанного срезанного кадра), попадает в отчёт как возможный дубль;
    скрипт его не склеивает — решает главный агент по карточкам."""
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [
        item('Absolut Blue', '1 л', 15.9), item('Absolut Mango', '1 л', 14.9), item('Grey Goose', '1 л', 32.9)],
        'edge_unidentified': [{'name': 'Absolut', 'volume': None, 'photo': 'IMG_0594.JPG'}]}
    prop, report = cm.build_proposal(ex, snap)
    look = report['new_lookalikes']
    assert [x['name'] for x in look] == ['Absolut Blue']                 # другая цена — не кандидат
    assert look[0]['candidates'][0][:2] == ['v5', 'Absolut Vodka'] and 'v5' in report['hold_ids']
    assert sorted(o['name'] for o in ops(prop, 'new')) == ['Absolut Blue', 'Absolut Mango']


def test_same_name_in_cyrillic_and_latin_is_one_product(snap):
    """«Класична» и «Klasichna» — одно название: совпадение с базой надёжное, правка, а не новый товар."""
    assert cm.name_key('Hlibny Dar Класична') == cm.name_key('hlibny dar klasichna')
    assert cm.name_similarity('hlibny dar класична', 'hlibny dar klasichna') == 1.0
    assert cm.name_similarity('absolut blue', 'absolut vodka') < 0.86
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [
        item('Хавана Клуб Аньехо 7 Аньос', '0.7 л', 22.5)]}
    prop, report = cm.build_proposal(ex, snap)
    assert [o['op'] for o in prop['items']] == ['update'] and prop['items'][0]['id'] == 'v8'   # не новый товар
    assert cm.name_similarity('хавана клуб аньехо 7 аньос', 'havana club anejo 7') >= cm.MIN_SCORE
    assert cm.name_key('Jack Daniel\'s 0.7 л') == cm.name_key('jack daniels 700ml') == 'jack daniels'


def test_new_item_looking_like_unresolved_product_gets_issue_and_clear_checkbox(snap):
    """Похожий на товар базы без надёжного совпадения новый товар не создаётся молча: замечание
    duplicate_suspect, уверенность не выше medium, галочка снята."""
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [
        item('Chivas Regal Special', '0.7 л', 30.5),
        item('Absolut Blue', '1 л', 15.9)]}
    prop, report = cm.build_proposal(ex, snap)
    new = {o['name']: o for o in ops(prop, 'new')}
    sus = new['Chivas Regal Special']                     # v3 «Chivas Regal 12 лет» остался без надёжного совпадения
    assert [i['kind'] for i in sus['issues']] == ['duplicate_suspect'] and sus['issues'][0]['candidates'] == ['v3']
    assert sus['confidence'] == 'medium' and sus['accept'] is False and '«Chivas Regal 12 лет» (v3)' in sus['issues'][0]['note']
    blue = new['Absolut Blue']                            # v5 «Absolut Vodka» — та же цена и первое слово
    assert blue['issues'][0]['kind'] == 'duplicate_suspect' and blue['accept'] is False
    assert [x['name'] for x in report['new_lookalikes']] == ['Chivas Regal Special', 'Absolut Blue']


def _apart(ex, snap):
    prop, report = cm.build_proposal(ex, snap)
    return prop, report, {(o.get('name'), o.get('volume')): o for o in ops(prop, 'new')}


def test_shorter_name_is_not_merged_into_reliable_match(snap):
    """«Chivas Regal» рядом с надёжно совпавшими «Chivas Regal 12 лет» и «18 лет»: скрипт не решает, кто это.
    Раньше запись сливалась в первый кандидат и товар исчезал, а у соседа возникал ложный спор о цене;
    теперь короткое название — отдельный новый товар с замечанием match_ambiguous и снятой галочкой."""
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [
        item('Chivas Regal 12 лет', '0.7 л', 30.5), item('Chivas Regal 18 лет', '0.7 л', 59.9),
        item('Chivas Regal', '0.7 л', 25.0)]}
    prop, report, new = _apart(ex, snap)
    plain = new[('Chivas Regal', '0.7 л')]
    assert plain['issues'][0]['kind'] == 'match_ambiguous' and plain['issues'][0]['candidates'][0] == 'v3'
    assert plain['accept'] is False and plain['confidence'] == 'medium' and plain['price'] == 25.0
    assert sorted(report['seen_ids']) == ['v3', 'v4']          # 12 и 18 лет сошлись без изменений и без споров
    assert [(x['name'], x['like']) for x in report['variants_apart']] == [('Chivas Regal', 'Chivas Regal 12 лет')]


def test_other_volume_of_matched_product_is_separate_item(snap):
    """Тот же товар другого объёма («Absolut Vodka» 0,5 л рядом с 1 л) — отдельная позиция, а не вторая запись
    в операции по 1 л; порядок записей во входе не важен: товару базы принадлежит надёжная запись."""
    sure, half = item('Absolut Vodka', '1 л', 15.9), item('Absolut Vodka', '0.5 л', 8.5)
    for order in ([sure, half], [half, sure]):
        prop, report, new = _apart({'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': list(order)}, snap)
        small = new[('Absolut Vodka', '0.5 л')]
        assert small['issues'][0]['kind'] == 'match_ambiguous' and small['issues'][0]['candidates'] == ['v5']
        assert 'объём 0.5 л против 1 л' in small['issues'][0]['note'] and small['accept'] is False
        assert not ops(prop, 'update') and not ops(prop, 'price')          # 1 л без изменений — «проверено»
        assert report['seen_ids'] == ['v5'] and len(report['variants_apart']) == 1


def test_same_good_read_twice_is_still_merged(snap):
    """Одно и то же название и объём на двух кадрах — по-прежнему одна запись, без спора."""
    ex = {'created': '2026-12-15', 'source': 'test', 'photos': [], 'items': [
        item('Havana Club Añejo 7 Años', '0.7 л', 22.5, evidence=[{'photo': 'IMG_1.JPG', 'bbox': [0, 0, 1, 1]}]),
        item('Havana Club Añejo 7 Años', '0.7 л', 22.5, evidence=[{'photo': 'IMG_2.JPG', 'bbox': [0, 0, 1, 1]}])]}
    prop, report, new = _apart(ex, snap)
    assert not new and report['variants_apart'] == [] and not ops(prop, 'update')


def test_set_volume_is_not_a_bottle_volume():
    """Набор «2x1 л» — не бутылка «1 л»: при равных названиях записи слияния не склеиваются,
    а при сопоставлении с товаром базы 1 л расхождение объёма помечается."""
    a, b = item("Jack Daniel's Old No. 7", '2x1 л', 61.0), item("Jack Daniel's Old No. 7", '1 л', 28.0)
    assert len(cm._dedup([a, b])) == 2
    s, notes = cm.score_item(a, {'name': "Jack Daniel's Old No. 7", 'volume': '1 л'})
    assert 'volume_mismatch' in notes and s < 0.9


def test_empty_base_volume_is_filled_from_tag(snap):
    """Объём в базе не указан, с ценника прочитан надёжно — операция-правка несёт объём (как несёт артикул)."""
    next(p for p in snap['products'] if p['id'] == 'v5')['volume'] = None
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9)], {'complete': True})
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v5' and upd['volume'] == '1 л'
    assert upd['confidence'] == 'high' and upd['accept'] is True and not upd.get('issues')


def test_base_volume_is_not_overwritten_by_tag_volume(snap):
    """В базе объём есть — ценник его не переписывает, расхождение остаётся замечанием."""
    prop, _ = run(snap, [item('Absolut Vodka', '2 л', 15.9)], {'complete': True})
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v5' and 'volume' not in upd
    assert 'volume_mismatch' in [i['kind'] for i in upd['issues']]


def test_unsure_volume_is_not_written_into_empty_base(snap):
    """Объём разобран неуверенно (замечание volume_unclear) — пустой объём базы догадкой не заполняется."""
    next(p for p in snap['products'] if p['id'] == 'v5')['volume'] = None
    prop, _ = run(snap, [item('Absolut Vodka', '1 л', 15.9, conf='medium',
                              issues=[{'kind': 'volume_unclear', 'note': 'строка объёма смазана'}])],
                  {'complete': True})
    upd = ops(prop, 'update')[0]
    assert upd['id'] == 'v5' and 'volume' not in upd
