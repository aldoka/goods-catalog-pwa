# -*- coding: utf-8 -*-
"""Синхронизация копий скиллов (skill_pack.py)."""
import os

import skill_pack as sp


def test_sync_copies_updates_and_removes_extra(tmp_path):
    src, dst = tmp_path / 'src', tmp_path / 'dst'
    (src / 'references').mkdir(parents=True)
    (src / 'SKILL.md').write_text('новая редакция', encoding='utf-8')
    (src / 'references' / 'a.md').write_text('справочник', encoding='utf-8')
    (dst / 'references').mkdir(parents=True)
    (dst / 'SKILL.md').write_text('старая', encoding='utf-8')
    (dst / 'references' / 'old.md').write_text('лишний', encoding='utf-8')

    assert sp.sync(src, dst) == ['SKILL.md', 'references/a.md', '−references/old.md']
    assert sp.check(src, dst) == []
    assert not (dst / 'references' / 'old.md').exists()
    assert sp.sync(src, dst) == []


def test_check_reports_drift_between_copies(tmp_path):
    src, dst = tmp_path / 'src', tmp_path / 'dst'
    src.mkdir()
    dst.mkdir()
    (src / 'SKILL.md').write_text('a', encoding='utf-8')
    (dst / 'SKILL.md').write_text('b', encoding='utf-8')
    (dst / 'extra.md').write_text('только в копии', encoding='utf-8')

    assert sp.check(src, dst) == ['extra.md', 'SKILL.md (отличается)']
    assert sp.sync(src, dst) == ['SKILL.md', '−extra.md']
    assert sp.check(src, dst) == []


def test_both_skills_are_synced_from_working_copies():
    assert sp.SKILLS == ('catalog-photo-update', 'goods-catalog')
    assert sp.ZIP_SKILL in sp.SKILLS
    for name in sp.SKILLS:
        assert os.path.isfile(os.path.join(sp.skill_src(name), 'SKILL.md'))
    assert sp.check(sp.skill_src('goods-catalog'), sp.skill_dst('goods-catalog')) == []


def test_zip_contains_every_pipeline_script(tmp_path, monkeypatch):
    """В zip скилла лежат все скрипты списка SCRIPTS — и все они существуют в scripts/ (потерять photo_ocr.py
    или photo_tags.py значит отдать в чат неполный конвейер)."""
    assert {'photo_tags.py', 'photo_ocr.py', 'photo_crop.py', 'photo_exif.py', 'extracted_merge.py'} <= set(sp.SCRIPTS)
    for name in sp.SCRIPTS:
        assert os.path.isfile(os.path.join(sp.ROOT, 'scripts', name)), name
    dist = tmp_path / 'dist'
    monkeypatch.setattr(sp, 'DIST', str(dist))
    made = sp.build_zip(sp.ZIP_SKILL)
    import zipfile
    names = set(zipfile.ZipFile(made[0]).namelist())
    assert {'catalog-photo-update/scripts/' + s for s in sp.SCRIPTS} <= names
    assert 'catalog-photo-update/SKILL.md' in names and 'catalog-photo-update/UPLOAD.md' in names
    assert set(zipfile.ZipFile(made[1]).namelist()) == {n.split('/', 1)[1] for n in names}      # плоский архив — те же файлы
