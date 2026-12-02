#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Дата съёмки и ориентация из EXIF — без сторонних пакетов (нужен extracted_merge.py,
который запускают обычным python3 -I).

  taken_date(path)   -> 'YYYY-MM-DD' или None   (DateTimeOriginal → DateTimeDigitized → DateTime)
  orientation(path)  -> 1…8 (1 — без поворота)
  read_exif(path)    -> {номер тега: значение}  (IFD0 + Exif IFD, типы ASCII/SHORT/LONG)

Самостоятельно разбирается только JPEG (сегмент APP1 «Exif»); HEIC, PNG, WebP, TIFF —
через Pillow, если она установлена (для HEIC ещё нужен pillow-heif). Ни того, ни другого
нет — функции возвращают None / 1, а не падают: дата тогда задаётся флагом --created.
"""
import datetime
import os
import struct

TAG_ORIENTATION = 0x0112
TAG_DATETIME = 0x0132
TAG_EXIF_IFD = 0x8769
TAG_DATETIME_ORIGINAL = 0x9003
TAG_DATETIME_DIGITIZED = 0x9004
_HEAD = 1 << 20  # EXIF лежит в начале файла — больше не читаем
_TYPES = {1: ('B', 1), 2: ('s', 1), 3: ('H', 2), 4: ('I', 4), 9: ('i', 4), 10: ('A', 8)}


def _jpeg_app1(path):
    """Байты заголовка TIFF из первого APP1 «Exif\\0\\0» или None."""
    with open(path, 'rb') as fh:
        data = fh.read(_HEAD)
    if len(data) < 4 or data[:2] != b'\xff\xd8':
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xD8:                                   # повторный SOI (thumbnail и т. п.)
            i += 2
            continue
        if marker == 0xDA or marker == 0xD9:                 # SOS / EOI — таблицы кончились
            return None
        if marker in (0x01,) or 0xD0 <= marker <= 0xD7:      # без длины
            i += 2
            continue
        size = struct.unpack('>H', data[i + 2:i + 4])[0]
        seg = data[i + 4:i + 2 + size]
        if marker == 0xE1 and seg[:6] == b'Exif\x00\x00':
            return seg[6:]
        i += 2 + size
    return None


def _read_tiff(tiff):
    """{тег: значение} из IFD0, Exif IFD и следующего IFD; ошибки структуры — что успели."""
    out = {}
    try:
        if tiff[:2] == b'II':
            e = '<'
        elif tiff[:2] == b'MM':
            e = '>'
        else:
            return out
        ifd0 = struct.unpack(e + 'I', tiff[4:8])[0]

        def read_ifd(off, depth):
            """Разобрать IFD по смещению; вернуть смещение следующего IFD (или None)."""
            if depth > 2 or off + 2 > len(tiff):
                return None
            n = struct.unpack(e + 'H', tiff[off:off + 2])[0]
            sub = None
            for k in range(min(n, 512)):
                p = off + 2 + 12 * k
                if p + 12 > len(tiff):
                    return None
                tag, typ, cnt = struct.unpack(e + 'HHI', tiff[p:p + 8])
                if typ not in _TYPES or cnt > 4096:
                    continue
                fmt, unit = _TYPES[typ]
                size = unit * cnt
                if size <= 4:
                    raw = tiff[p + 8:p + 8 + size]
                else:
                    o = struct.unpack(e + 'I', tiff[p + 8:p + 12])[0]
                    raw = tiff[o:o + size]
                    if len(raw) < size:
                        continue
                if typ == 2:
                    val = raw.split(b'\x00')[0].decode('ascii', 'replace').strip()
                else:
                    vals = struct.unpack(e + str(cnt) + fmt, raw)
                    val = vals[0] if len(vals) == 1 else list(vals)
                out[tag] = val
                if tag == TAG_EXIF_IFD and isinstance(val, int):
                    sub = val
            if sub is not None:
                read_ifd(sub, depth + 1)
            p_next = off + 2 + 12 * n
            return struct.unpack(e + 'I', tiff[p_next:p_next + 4])[0] if p_next + 4 <= len(tiff) else None

        nxt = read_ifd(ifd0, 0)
        if nxt:
            read_ifd(nxt, 1)
    except (struct.error, ValueError, IndexError):
        pass
    return out


def read_exif(path):
    """{тег: значение} — JPEG разбирается сам, остальное через Pillow; нет файла/не читается — {}."""
    try:
        tiff = _jpeg_app1(path)
    except (OSError, ValueError):
        return {}
    if tiff is not None:
        return _read_tiff(tiff)
    try:
        from PIL import Image
        with Image.open(path) as im:
            ex = im.getexif()
            out = dict(ex)
            try:
                out.update(im.getexif().get_ifd(0x8769))
            except Exception:  # pragma: no cover
                pass
            return out
    except Exception:
        return {}


def _to_date(s):
    """'2026:11:17 12:57:48' -> '2026-11-17'; не похоже на дату — None."""
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s.strip()[:19], '%Y:%m:%d %H:%M:%S').date().isoformat()
    except ValueError:
        pass
    try:
        return datetime.date.fromisoformat(s.strip()[:10]).isoformat()
    except ValueError:
        return None


def taken_date(path):
    """Дата съёмки 'YYYY-MM-DD' из EXIF или None."""
    ex = read_exif(path)
    for tag in (TAG_DATETIME_ORIGINAL, TAG_DATETIME_DIGITIZED, TAG_DATETIME):
        d = _to_date(ex.get(tag))
        if d:
            return d
    return None


def orientation(path):
    """EXIF-ориентация 1–8 (1 — не повёрнуто; нет EXIF/не читается — тоже 1)."""
    try:
        return int(read_exif(path).get(TAG_ORIENTATION) or 1)
    except (TypeError, ValueError):
        return 1


def find_photo(name, dirs):
    """Найти файл фото по имени (как есть или без учёта регистра) в перечисленных папках."""
    low = str(name or '').strip().lower()
    for d in dirs or ():
        if not d or not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.lower() == low or os.path.splitext(f.lower())[0] == os.path.splitext(low)[0]:
                return os.path.join(d, f)
    return None
