# -*- coding: utf-8 -*-
"""Общие фикстуры тестов скриптов каталога.

Запуск: uv run --with pytest --with pillow --with cryptography python -m pytest scripts/tests -q
"""
import json
import os
import sys

import pytest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(SCRIPTS)
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import catalog_common as cc        # noqa: E402,F401
import catalog_match as cm         # noqa: E402,F401
import catalog_snapshot as cs      # noqa: E402,F401


def load(name):
    with open(os.path.join(FIX, name), encoding='utf-8') as f:
        return json.load(f)


@pytest.fixture
def catalog():
    return load('catalog.json')


@pytest.fixture
def snap(catalog):
    return cs.build_snapshot(catalog, '2026-12-02')


@pytest.fixture
def extracted():
    return load('extracted.json')


@pytest.fixture
def proposal(extracted, snap):
    """Черновик предложения v2, собранный сопоставлением из фикстур."""
    return cm.build_proposal(extracted, snap)[0]


def ops(prop, op):
    return [o for o in prop['items'] if o['op'] == op]


def item(name, volume=None, price=None, conf='high', **extra):
    o = {'name': name, 'volume': volume, 'price': price, 'confidence': conf}
    o.update(extra)
    return o


def make_photo(path, size=(1200, 900)):
    """Синтетическое «фото витрины»: светлый фон, тёмные «бутылки», белые «ценники»."""
    from PIL import Image, ImageDraw
    im = Image.new('RGB', size, (235, 232, 226))
    d = ImageDraw.Draw(im)
    w, h = size
    for i in range(4):
        x = int(w * (0.12 + i * 0.21))
        d.rectangle([x, int(h * 0.3), x + int(w * 0.09), int(h * 0.65)], fill=(120, 70, 40))
        d.rectangle([x + int(w * 0.10), int(h * 0.36), x + int(w * 0.19), int(h * 0.44)], fill=(255, 255, 255), outline=(60, 60, 60))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im.save(path, 'JPEG', quality=88)
    return path
