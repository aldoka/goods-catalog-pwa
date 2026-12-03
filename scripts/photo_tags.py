#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Подготовка фото витрин к чтению ценников: детектор ценников (OpenCV), кропы ценников,
обзор и полосы полок. Шаг подготовки конвейера v2 скилла catalog-photo-update.

Использование:
  uv run --with opencv-python-headless --with numpy --with pillow python -I scripts/photo_tags.py \
      raw-input/IMG_0289.JPG [raw-input/IMG_0296.JPG … | папка] [-o work/tags] [--scale 3] [--min-score 0.5] [--tile-max 1400]

На каждое фото — папка <out>/<имя без расширения>/:
  tags.json       рамки: {photo, size:[w,h], tags:[{id, bbox:[x0,y0,x1,y1], quad:[[x,y]×4], angle, score, cx, source}]}
                  координаты — в долях 0–1000 от фото после EXIF-поворота; id — сверху вниз, слева направо;
                  source "detector" — рамка детектора (шаг OCR photo_ocr.py допишет рамки source "ocr");
  tag-NN.jpg      кроп ценника NN из исходника, выпрямленный, ×--scale. Поля — от ШИРИНЫ рамки ценника
                  (сверху 0,45, по бокам и снизу 0,12): рамка охватывает только строку цены, а строка
                  «артикул штрихкод от DD.MM.2026» и мелкая строка названия лежат выше неё;
  overview.jpg    превью ≤ --tile-max px с пронумерованными рамками (золотыми);
  strip-rRcC.jpg  полосы полок: сетка 2 колонки × 4 ряда с перекрытием 15 %, каждая ≤ --tile-max px
                  (этикетки читаются), с рамками ценников и их номерами, линейка координат 0–1000
                  всего фото по краям — по ней задаётся bbox бутылки (после шага OCR полосы
                  перерисовываются: у рамки с ценой — номер и цена, рамка без цены — бледная);
  tiles.json      рамки полос в долях 0–1000 (пересчёт координат — та же формула, что в photo_tiles.py).

Детектор — классический CV (схема и все пороги — DEFAULTS ниже): якорь — строка крупной
тёмной цены («15,00 EUR»), от неё рамка растёт до границ ценника по профилю яркости; скор 0–1
по числу глифов, доле белого и тёмного, штраф за «этикетку». Подход «светлый прямоугольник →
minAreaRect» не подходит: фон стеллажа, белые этикетки и прозрачные бутылки слипаются с рейкой
в одну светлую массу.
Известные ограничения: крупные надписи на белых этикетках дают ложные рамки (при пороге по
умолчанию 0,5 примерно 40 % находок — не ценники; шаг OCR помечает их no_price, читателю они
не уходят); ценники, перекрытые бутылками или срезанные краем кадра (~19 %), не находятся —
строку цены на них часто видит шаг OCR по всему кадру, полностью нечитаемые добирает шаг
сопоставления по полосам. Рамки неточные (строгий IoU ≥ 0,5 — 0,42 полноты): по горизонтали
хороши, по вертикали охватывают только строку цены — как координату ценника используйте bbox,
как картинку для чтения — кроп с полями.

Нет OpenCV или Pillow — спокойное сообщение и код 2: скилл идёт по пути v1 (тайлы + сабагент).
HEIC (iPhone) требует --with pillow-heif. Файлы читаются только по путям-аргументам, ничего не
исполняется из папки с фото.
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import photo_exif  # noqa: E402

try:
    import cv2
    import numpy as np
except ImportError:  # спокойное сообщение и код 2 — в main()
    cv2 = np = None

BASE = 2000.0  # система координат линейных параметров: длинная сторона 2000 px
PADS = (0.45, 0.12, 0.12)                    # поля кропа в долях ШИРИНЫ рамки: сверху, по бокам, снизу
GRID_COLS, GRID_ROWS, OVERLAP = 2, 4, 0.15   # полосы полок
IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.heic', '.tif', '.tiff')
GOLD = (240, 194, 104)                       # RGB, как в catalog_annotate.py
MUTED = (112, 120, 134)                      # рамка без цены (после шага OCR)
RULER_TB, RULER_LR = 20, 34                  # поля под линейку: сверху/снизу, слева/справа, px

PX_PARAMS = ('g_h_lo', 'g_h_hi', 'g_w_hi', 'g_area', 'g_local_win', 'line_max_w', 'tag_h_min', 'tag_h_max',
             'tag_w_min', 'tag_w_max')
INT_PARAMS = ('g_h_lo', 'g_h_hi', 'g_w_hi', 'g_area', 'g_local_win', 'tag_h_min', 'tag_h_max', 'tag_w_min', 'tag_w_max')

DEFAULTS = [
    ('g_dark', 120, 'V ниже этого — тёмный текст глифов (глобальный порог)'),
    ('g_local_win', 31, 'окно локального фона для адаптивного порога текста, px'),
    ('g_local_c', 35, 'текст темнее локального фона минимум на это (V)'),
    ('g_local_bg', 150, 'адаптивный порог текста работает только на фоне ярче этого (V)'),
    ('g_h_lo', 5, 'минимальная высота глифа цены, px'),
    ('g_h_hi', 18, 'максимальная высота глифа цены, px'),
    ('g_w_hi', 24, 'максимальная ширина глифа, px'),
    ('g_area', 6, 'минимальная площадь глифа, px'),
    ('g_ar', 1.4, 'максимальное w/h глифа (отсекает горизонтальные линии)'),
    ('g_grow', 0.35, 'расширение глифа при группировке, в долях его высоты'),
    ('line_min_glyphs', 3, 'минимальное число глифов в строке'),
    ('line_min_wr', 2.2, 'минимальное отношение длины строки к высоте глифа'),
    ('line_max_w', 300, 'максимальная длина строки, px'),
    ('line_h_tol', 0.3, 'допуск высоты глифов строки, доли высоты'),
    ('line_v_tol', 0.45, 'допуск отклонения центров глифов от прямой строки, доли высоты глифа'),
    ('band_v_tol', 1.5, 'допуск «высоты» строк одной полосы рейки, доли высоты глифа'),
    ('v_min', 150, 'V (0–255): нижняя граница светлого'),
    ('s_max', 60, 'S (0–255): верхняя граница насыщенности светлого'),
    ('white_delta', 12, '«белый» = ярче яркости ценника (85-й перцентиль V в полосе цены) минимум на это'),
    ('line_up', 12.0, 'насколько выше строки можно искать верх ценника, в высотах глифа'),
    ('line_down', 6.0, 'насколько ниже строки можно искать низ ценника, в высотах глифа'),
    ('line_bot_g', 1.6, 'низ рамки не дальше этой доли высоты глифа под ценой, если белое поле тянется дальше'),
    ('line_bot_f', 0.45, '…или этой доли высоты поля над ценой'),
    ('light_row', 0.5, 'доля светлого в ряду/столбце, ниже которой считается тёмная граница'),
    ('white_row', 0.5, 'доля белого в ряду, начиная с которой ряд считается белым'),
    ('grey_row', 0.25, 'доля белого в ряду, ниже которой светлый ряд считается серой полосой (планка, прут), а не строкой текста'),
    ('hop_min', 0.8, 'перепрыгивать серую полосу над ценой, только если белого поля над ценой меньше этого числа высот глифа'),
    ('skirt_fac', 0.12, 'насколько расширить рамку вниз на тёмную кромку под белым полем, в долях высоты белого поля'),
    ('w_fac', 1.75, 'номинальная ширина ценника, в долях длины строки цены'),
    ('left_max_fac', 0.15, 'отступ слева от строки цены (насколько позволяет светлое поле), в долях ширины ценника'),
    ('sat_max', 45, 'максимальная средняя насыщенность S внутри рамки (больше — цветная этикетка)'),
    ('label_pen', 0.4, 'во сколько раз уменьшить скор рамки, похожей на этикетку'),
    ('right_text_fac', 0.85, 'правый край = эта доля ширины ценника от начала строки цены'),
    ('text_col', 0.12, 'доля тёмного в столбце полосы строки, выше которой столбец считается крупным текстом соседа'),
    ('step_lo', 1.3, 'минимальный шаг между строками соседних ценников, в долях длины строки (иначе это не соседний ценник)'),
    ('step_hi', 2.2, 'максимальный шаг между строками соседних ценников, в долях длины строки'),
    ('min_w_fac', 1.2, 'минимальная ширина ценника, в долях длины строки'),
    ('tag_h_min', 22, 'минимальная высота ценника, px'),
    ('tag_h_max', 125, 'максимальная высота ценника, px'),
    ('tag_w_min', 55, 'минимальная ширина ценника, px'),
    ('tag_w_max', 290, 'максимальная ширина ценника, px'),
    ('dark_lo', 0.02, 'минимальная доля тёмного внутри ценника'),
    ('dark_hi', 0.30, 'максимальная доля тёмного внутри ценника'),
    ('min_score', 0.50, 'порог скора'),
    ('nms_iou', 0.5, 'IoU, выше которого рамки считаются дубликатами'),
]


# ----------------------------------------------------------------------------- детектор

def poly_iou(a, b):
    a = cv2.convexHull(np.asarray(a, np.float32))
    b = cv2.convexHull(np.asarray(b, np.float32))
    area_a = cv2.contourArea(a)
    area_b = cv2.contourArea(b)
    if area_a <= 0 or area_b <= 0:
        return 0.0
    inter, _ = cv2.intersectConvexConvex(a, b)
    return float(inter) / float(area_a + area_b - inter)


def quad_axis_bbox(quad):
    return [float(quad[:, 0].min()), float(quad[:, 1].min()), float(quad[:, 0].max()), float(quad[:, 1].max())]


def local_patch(stack, cx, cy, th, half_u, up, down):
    """Выпрямленный патч вокруг точки (cx, cy): u — вдоль строки (наклон th), v — поперёк.
    Размер (2*half_u) × (up + down); точка (cx, cy) — (half_u, up). Возвращает (патч, M), M —
    аффинная матрица «патч → фото»."""
    cos, sin = float(np.cos(th)), float(np.sin(th))
    M = np.array([[cos, -sin, cx - half_u * cos + up * sin],
                  [sin, cos, cy - half_u * sin - up * cos]], dtype=np.float32)
    patch = cv2.warpAffine(stack, M, (max(4, int(2 * half_u)), max(4, int(up + down))),
                           flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    return patch, M


def smooth1d(a, k):
    if len(a) < k:
        return a
    return cv2.blur(a.astype(np.float32).reshape(1, -1), (k, 1)).ravel()


def dark_mask(v, P):
    """Маска тёмного текста: глобальный порог g-dark ИЛИ локально темнее фона на g-local (текст цены
    в тени бывает серым, V≈165 на белом 245 — глобальный порог его не видит)."""
    dark = v < P['g_dark']
    k = int(P['g_local_win']) | 1
    mean = cv2.blur(v, (k, k))
    local = (v.astype(np.int16) < mean.astype(np.int16) - P['g_local_c']) & (mean >= P['g_local_bg'])
    return (dark | local).astype(np.uint8)


def find_glyphs(dark, P):
    n, lab, stats, cent = cv2.connectedComponentsWithStats(dark, connectivity=8)
    gl = []
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if (P['g_h_lo'] <= h <= P['g_h_hi'] and w <= P['g_w_hi'] and a >= P['g_area']
                and w <= P['g_ar'] * h and h <= 6.0 * w):
            gl.append([float(x), float(y), float(w), float(h)])
    return np.array(gl, dtype=np.float64).reshape(-1, 4)


def group_glyphs(shape, gl, P):
    """Группы глифов: расширенные прямоугольники глифов, пересекающиеся → одна группа."""
    mask = np.zeros(shape, np.uint8)
    grow = P['g_grow']
    xi = gl[:, 0].astype(int)
    yi = gl[:, 1].astype(int)
    wi = gl[:, 2].astype(int)
    hi = gl[:, 3].astype(int)
    r = np.maximum(1, np.round(grow * hi)).astype(int)
    for k in range(len(gl)):
        cv2.rectangle(mask, (xi[k] - r[k], yi[k] - r[k]), (xi[k] + wi[k] + r[k], yi[k] + hi[k] + r[k]), 1, -1)
    n, lab = cv2.connectedComponents(mask, connectivity=8)
    gid = lab[yi + hi // 2, xi + wi // 2]
    groups = defaultdict(list)
    for i, g in enumerate(gid):
        if g > 0:
            groups[int(g)].append(i)
    return list(groups.values())


def extract_lines(gl, idx, P):
    """Извлекает из группы глифов строки одинаковой высоты на одной прямой (до 3 строк).
    idx — идентификаторы глифов (строки gl)."""
    out = []
    rest = list(idx)
    for _ in range(3):
        if len(rest) < P['line_min_glyphs']:
            break
        pts = gl[rest]
        cx = pts[:, 0] + pts[:, 2] / 2
        cy = pts[:, 1] + pts[:, 3] / 2
        hh = pts[:, 3]
        # наклон: медиана dy/dx по парам соседей (dx < 3 высот)
        slopes = []
        for i in range(len(rest)):
            for j in range(len(rest)):
                if i == j:
                    continue
                dx = cx[j] - cx[i]
                if 0.6 * hh[i] < dx < 3.0 * hh[i] and abs(hh[j] - hh[i]) <= P['line_h_tol'] * hh[i]:
                    slopes.append((cy[j] - cy[i]) / dx)
        th = float(np.median(slopes)) if slopes else 0.0
        th = float(np.clip(th, -0.6, 0.6))
        vv = cy - th * cx  # «высота» вдоль наклона
        best = None
        for i in range(len(rest)):
            h0 = hh[i]
            sel = [j for j in range(len(rest))
                   if abs(hh[j] - h0) <= P['line_h_tol'] * h0 and abs(vv[j] - vv[i]) <= P['line_v_tol'] * h0]
            if len(sel) < P['line_min_glyphs']:
                continue
            xs0 = min(pts[j, 0] for j in sel)
            xs1 = max(pts[j, 0] + pts[j, 2] for j in sel)
            wl = (xs1 - xs0) / float(np.cos(np.arctan(th)))
            if best is None or len(sel) > len(best[1]) or (len(sel) == len(best[1]) and wl > best[0]):
                best = (wl, sel, h0)
        if best is None:
            break
        wl, sel, h0 = best
        chosen = set(rest[j] for j in sel)
        rest = [r for r in rest if r not in chosen]
        sel_pts = pts[sel]
        mx = float(np.mean(sel_pts[:, 0] + sel_pts[:, 2] / 2))
        my = float(np.mean(sel_pts[:, 1] + sel_pts[:, 3] / 2))
        hl = float(np.median(sel_pts[:, 3]))
        th_a = float(np.arctan(th))
        # концы строки вдоль её оси — по фактическим краям глифов (центр ± ширина/2)
        cu = (sel_pts[:, 0] + sel_pts[:, 2] / 2 - mx) * np.cos(th_a) + (sel_pts[:, 1] + sel_pts[:, 3] / 2 - my) * np.sin(th_a)
        hw = sel_pts[:, 2] / 2.0
        u_lo, u_hi = float(np.min(cu - hw)), float(np.max(cu + hw))
        wl = u_hi - u_lo
        if wl < P['line_min_wr'] * hl or wl > P['line_max_w']:
            continue
        # u0 — x-координата левого края строки (для шага между соседями)
        x_lo = mx + u_lo * np.cos(th_a)
        out.append({'cx': mx + 0.5 * (u_lo + u_hi) * np.cos(th_a), 'cy': my + 0.5 * (u_lo + u_hi) * np.sin(th_a),
                    'wl': wl, 'hl': hl, 'th': th_a, 'n': len(sel), 'vpos': float(my - th * mx),
                    'glyphs': sorted(chosen), 'u0': float(x_lo)})
    return out


def group_bands(lines, P):
    """Полосы рейки: строки с близким наклоном и «высотой» (vpos) в пределах band_v_tol высот глифа."""
    lines = sorted(lines, key=lambda l: l['vpos'])
    bands = []
    for ln in lines:
        best, bi = None, -1
        for i, b in enumerate(bands):
            if abs(b['th'] - ln['th']) < 0.12 and abs(b['vpos'] - ln['vpos']) < P['band_v_tol'] * max(b['hl'], ln['hl']):
                best, bi = b, i
                break
        if best is None:
            bands.append({'th': ln['th'], 'vpos': ln['vpos'], 'hl': ln['hl'], 'lines': [ln]})
        else:
            best['lines'].append(ln)
            best['vpos'] = float(np.mean([l['vpos'] for l in best['lines']]))
            best['hl'] = float(np.median([l['hl'] for l in best['lines']]))
    for b in bands:
        b['lines'].sort(key=lambda l: l['u0'])
    return bands


def tag_from_line(stack, line, P, prev_line=None, next_line=None, trace=None):
    """Рамка ценника вокруг строки цены. Возвращает (quad 4×2 в px, features) или (None, features)."""
    cx, cy, wl, hl, th, n = line['cx'], line['cy'], line['wl'], line['hl'], line['th'], line['n']
    up_lim = min(P['tag_h_max'], P['line_up'] * hl)
    dn_lim = min(P['tag_h_max'] * 0.8, P['line_down'] * hl)
    # ширина: шаг до строки соседа (median по доступным), иначе w_fac длин строки
    w_est = P['w_fac'] * wl
    steps = []
    for nb in (next_line, prev_line):
        if nb is not None:
            step = abs(nb['u0'] - line['u0'])
            if P['step_lo'] * wl <= step <= P['step_hi'] * wl:
                steps.append(step)
    src = ('step+' if len(steps) == 2 else 'step') if steps else 'nominal'
    if steps:
        w_est = float(np.median(steps))
    w_est = float(np.clip(w_est, max(P['tag_w_min'], P['min_w_fac'] * wl), P['tag_w_max']))
    half_u = wl / 2 + 1.25 * w_est
    up = up_lim + hl / 2 + 2
    down = dn_lim + hl / 2 + 2
    patch, M = local_patch(stack, cx, cy, th, half_u, up, down)
    pv = patch[:, :, 0]
    pl = patch[:, :, 1] / 255.0
    pw = patch[:, :, 2] / 255.0
    pd = patch[:, :, 3] / 255.0 if patch.shape[2] > 3 else (pv < P['g_dark']).astype(np.float32)
    Hh, Ww = pv.shape
    vc = int(up)
    ua = int(half_u - wl / 2)
    ub = int(half_u + wl / 2)
    # --- горизонтально: профили по полосе строки цены
    ra, rb = max(0, int(vc - 0.7 * hl)), min(Hh, int(vc + 0.7 * hl))
    col_light = smooth1d(pl[ra:rb, :].mean(axis=0), 3)
    col_dark = pd[ra:rb, :].mean(axis=0)
    # адаптивная белизна: фон ценника бывает чисто белым (V≈245) и серым (V≈178); «белый» = ярче
    # яркости ценника минус white-delta. Яркость ценника — верхний перцентиль V в полосе строки
    band = pv[ra:rb, max(0, ua):min(Ww, ub)].ravel()
    ref = float(np.percentile(band, 85)) if band.size else 255.0
    pw = (pv >= ref - P['white_delta']).astype(np.float32)
    ps = patch[:, :, 4].astype(np.float32) if patch.shape[2] > 4 else np.zeros_like(pv)
    # влево: насколько позволяет светлое поле, не дальше left_max_fac ширины и правого края соседа слева
    left = int(ua - P['left_max_fac'] * w_est)
    if prev_line is not None and steps:
        left = max(left, int(prev_line['u0'] + P['right_text_fac'] * (line['u0'] - prev_line['u0']) + (ua - line['u0'])))
    l_stop = 'nominal'
    for u in range(ua - 1, left - 1, -1):
        if u < 0:
            break
        if col_light[u] < P['light_row']:
            left, l_stop = u + 1, 'dark'
            break
    # вправо: до right_text_fac ширины; стоп на тёмном столбце или крупном тексте
    right = int(ua + P['right_text_fac'] * w_est)
    r_stop = 'nominal'
    u = ub + 2
    while u < right and u < Ww - 2:
        if col_light[u] < P['light_row']:
            right, r_stop = u, 'dark'
            break
        if col_dark[u] >= P['text_col'] and col_dark[u + 1] >= P['text_col']:
            right, r_stop = int(ua + P['right_text_fac'] * (u - ua)), 'text'
            break
        u += 1
    if right < ub + 0.15 * wl:  # правое поле не меньше 15 % длины строки
        right, r_stop = int(ub + 0.15 * wl), 'min'
    left = max(0, left)
    right = min(Ww - 1, right)
    # --- вертикально: по столбцам внутри рамки (с отступом 10 %)
    ca, cb = left + int(0.1 * (right - left)), right - int(0.1 * (right - left))
    row_white = smooth1d(pw[:, ca:cb].mean(axis=1), 3)
    row_light = smooth1d(pl[:, ca:cb].mean(axis=1), 3)
    row_text = int(0.8 * hl)  # в полосе самой цены белый не проверяем — только «не тёмное»
    top = int(up - up_lim)
    t_stop = 'limit'
    r = vc - int(0.5 * hl) - 2
    while r > int(up - up_lim):
        r -= 1
        if r < 0:
            break
        if row_light[r] < P['light_row']:
            top, t_stop = r + 1, 'dark'
            break
        # ряд с текстом (артикул, название) — всё ещё светлый и в нём есть белый: проходим
        if row_white[r] >= P['grey_row'] or vc - r < row_text:
            continue
        # серый ряд без белого: если белого поля над ценой почти нет — это прут/планка, выше снова белый
        if (vc - r) < P['hop_min'] * hl:
            k = max(3, int(3.5 * hl))
            ahead = row_white[max(0, r - k):r]
            if (ahead >= P['white_row']).sum() >= 3:
                r2 = r
                while r2 > 0 and row_white[r2 - 1] >= 0.8 * P['white_row'] and row_light[r2 - 1] >= P['light_row'] \
                        and (vc - r2) < P['tag_h_max']:
                    r2 -= 1
                top, t_stop = r2 + 1, 'hop'
                break
        top, t_stop = r + 1, 'grey'
        break
    bot = int(up + dn_lim)
    b_stop = 'limit'
    for r in range(vc + int(0.5 * hl) + 2, int(up + dn_lim) + 1):
        if r >= Hh:
            break
        if row_light[r] < P['light_row']:
            bot, b_stop = r, 'dark'
            break
        if row_white[r] < P['grey_row'] and r - vc > row_text:
            bot, b_stop = r, 'grey'
            break
    # компактная рамка: под ценой не дальше max(line_bot_g × высоты глифа, line_bot_f высоты поля над ценой)
    lim = int(vc + 0.5 * hl + max(P['line_bot_g'] * hl, P['line_bot_f'] * (vc - top)))
    if bot > lim and b_stop != 'dark':
        bot, b_stop = lim, 'compact'
    skirt = 0
    if b_stop == 'dark':
        lim = int(bot + P['skirt_fac'] * (bot - top))
        for r in range(bot, min(Hh, lim)):
            if row_light[r] >= P['light_row']:
                break
            skirt += 1
    bot += skirt
    h_tag = bot - top
    w_tag = right - left
    f0 = {'n': n, 'hl': round(hl, 1), 'wl': round(wl, 1), 'H': int(h_tag), 'W': int(w_tag), 'skirt': skirt,
          'stops': '%s/%s/%s/%s' % (l_stop, t_stop, b_stop, r_stop), 'w_src': src}
    if trace is not None:
        trace.update(f0)
    if h_tag < P['tag_h_min'] * 0.7 or right <= left:
        return None, dict(f0, reason='thin')
    # --- чистота зоны над/под ценой (без юбки): у ценника там только мелкий текст и кружок-маркер,
    # у этикетки — другие крупные надписи той же высоты, что и строка
    core = bot - skirt
    inner = pv[top:core, left:right]
    idark = pd[top:core, left:right]
    band_lo, band_hi = max(0, int(vc - 0.9 * hl) - top), min(core - top, int(vc + 0.9 * hl) - top)
    outside = np.ones(idark.shape, np.float32)
    outside[max(0, band_lo):max(0, band_hi), :] = 0
    n_cc, lab, st, _ = cv2.connectedComponentsWithStats((idark > 0.5).astype(np.uint8), connectivity=8)
    big_out = 0
    big_pixels = 0
    for i in range(1, n_cc):
        x, y, bw, bh, area = st[i]
        glyph_like = 0.8 * hl <= bh <= 1.8 * hl and bw <= 1.6 * bh and area >= 0.35 * bw * bh
        if (y + bh <= band_lo + 1 or y >= band_hi - 1) and glyph_like:
            big_out += 1
            big_pixels += area
    dark_out = float(big_pixels / max(1.0, outside.sum()))
    sat = float(ps[top:bot, left:right].mean())
    f = dict(f0, white=round(float(pw[top:bot, left:right].mean()), 3), light=round(float(pl[top:bot, left:right].mean()), 3),
             sat=round(sat, 1), dark=round(float(idark.mean()), 3),
             dark_out=round(dark_out, 3), big_out=int(big_out), ar=round(w_tag / float(h_tag), 2))
    quad_local = np.array([[left, top], [right, top], [right, bot], [left, bot]], dtype=np.float32)
    quad = cv2.transform(quad_local.reshape(1, -1, 2), M).reshape(-1, 2)
    return quad, f


def score_of(f, P):
    g = min(1.0, f['n'] / 4.0)
    w = min(1.0, max(0.0, (f['white'] - 0.5) / 0.4))
    d = f['dark']
    if d < P['dark_lo']:
        ds = 0.5 * d / P['dark_lo']
    elif d <= P['dark_hi']:
        ds = 1.0
    else:
        ds = max(0.0, 1.0 - (d - P['dark_hi']) / P['dark_hi'])
    a = f['ar']
    asr = 1.0 if 1.3 <= a <= 4.5 else (0.7 if 1.0 <= a < 1.3 or 4.5 < a <= 6.5 else 0.3)
    closed = 1.0 if 'limit' not in f['stops'] else 0.8
    s = (0.35 * g + 0.30 * w + 0.15 * ds + 0.10 * asr) * closed
    # этикетка, а не ценник: над/под строкой другие крупные тёмные надписи
    clean = f['big_out'] <= 1
    s *= 1.0 if clean else P['label_pen']
    if f.get('sat', 0) > P['sat_max']:  # цветная этикетка, а не белый ценник
        s *= P['label_pen']
    return float(s)


def detect(img, params):
    """Рамки ценников на копии фото → (tags в px копии, служебная информация, параметры в px)."""
    t0 = time.perf_counter()
    H, W = img.shape[:2]
    sc = max(H, W) / BASE
    P = dict(params)
    for k in PX_PARAMS:
        P[k] = P[k] * sc
    for k in INT_PARAMS:
        P[k] = max(1, int(round(P[k])))
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2]
    s = hsv[:, :, 1]
    light = ((v >= P['v_min'] - 20) & (s <= P['s_max'] + 20)).astype(np.uint8)
    white = ((v >= P['v_min']) & (s <= P['s_max'])).astype(np.uint8)
    dark = dark_mask(v, P)
    stack = np.dstack([v, light * 255, white * 255, dark * 255, s])
    t1 = time.perf_counter()

    gl = find_glyphs(dark, P)
    groups = group_glyphs(v.shape, gl, P)
    t2 = time.perf_counter()

    lines = []
    for idx in groups:
        lines.extend(extract_lines(gl, idx, P))
    bands = group_bands(lines, P)
    t3 = time.perf_counter()

    cands = []
    for b in bands:
        for i, ln in enumerate(b['lines']):
            prev_line = b['lines'][i - 1] if i > 0 else None
            next_line = b['lines'][i + 1] if i + 1 < len(b['lines']) else None
            quad, f = tag_from_line(stack, ln, P, prev_line, next_line)
            if quad is None:
                continue
            f['score'] = score_of(f, P)
            cands.append({'quad': quad, 'features': f})
    t4 = time.perf_counter()

    cands.sort(key=lambda c: -c['features']['score'])
    kept = []
    for c in cands:
        if c['features']['score'] < P['min_score']:
            continue
        if any(poly_iou(c['quad'], k['quad']) >= P['nms_iou'] for k in kept):
            continue
        kept.append(c)
    kept.sort(key=lambda c: (round((quad_axis_bbox(c['quad'])[1] + quad_axis_bbox(c['quad'])[3]) / 2 / (P['tag_h_min'] * 2.5)),
                             quad_axis_bbox(c['quad'])[0]))
    tags = []
    for i, c in enumerate(kept):
        q = c['quad']
        tags.append({'id': i, 'bbox': quad_axis_bbox(q), 'quad': q,
                     'w': float(np.hypot(*(q[1] - q[0]))), 'h': float(np.hypot(*(q[3] - q[0]))),
                     'angle': float(np.degrees(np.arctan2(q[1][1] - q[0][1], q[1][0] - q[0][0]))),
                     'score': c['features']['score'], 'features': c['features']})
    info = {'time_ms': {'hsv': (t1 - t0) * 1000, 'glyphs': (t2 - t1) * 1000, 'lines': (t3 - t2) * 1000,
                        'frames': (t4 - t3) * 1000, 'detect_total': (time.perf_counter() - t0) * 1000},
            'work_size': [W, H], 'n_glyphs': int(len(gl)), 'n_groups': len(groups), 'n_lines': len(lines),
            'n_bands': len(bands), 'n_candidates': len(cands), 'n_kept': len(kept)}
    return tags, info, P


# ----------------------------------------------------------------------------- загрузка фото

def apply_orientation(img, orient):
    """Повернуть матрицу BGR по EXIF-ориентации (как ImageOps.exif_transpose в photo_tiles.py)."""
    rot = {'3': cv2.ROTATE_180, '6': cv2.ROTATE_90_CLOCKWISE, '8': cv2.ROTATE_90_COUNTERCLOCKWISE}
    if orient in (2,):
        return cv2.flip(img, 1)
    if orient in (4,):
        return cv2.flip(img, 0)
    if orient in (5,):
        return cv2.transpose(img)
    if orient in (7,):
        return cv2.rotate(cv2.transpose(img), cv2.ROTATE_180)
    return cv2.rotate(img, rot[str(orient)]) if orient in (3, 6, 8) else img


def _imread(path, flag):
    """cv2.imread без применения EXIF-ориентации (поворачиваем сами и одинаково для копии и исходника)."""
    if hasattr(cv2, 'IMREAD_IGNORE_ORIENTATION'):
        return cv2.imread(path, flag | cv2.IMREAD_IGNORE_ORIENTATION)
    buf = np.fromfile(path, dtype=np.uint8)          # старый OpenCV: imdecode ориентацию не применяет
    return cv2.imdecode(buf, flag)


def _from_pil(path, half=False):
    """Запасной путь (HEIC и всё, что не декодирует OpenCV): Pillow, при наличии pillow-heif."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    try:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:  # pragma: no cover
            pass
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert('RGB')
            img = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    except Exception:
        return None
    if half:
        img = cv2.resize(img, (img.shape[1] // 2, img.shape[0] // 2), interpolation=cv2.INTER_AREA)
    return img


def load_reduced(path, long_side, orient):
    """Копия с длинной стороной ~long_side для детекции; JPEG декодируется сразу с уменьшением в 1/2."""
    img = _imread(path, cv2.IMREAD_REDUCED_COLOR_2)
    if img is not None and max(img.shape[:2]) < long_side * 0.75:
        img = _imread(path, cv2.IMREAD_COLOR)
    if img is None:
        img = _from_pil(path, half=True)
    if img is None:
        raise IOError('не удалось открыть ' + path)
    h, w = img.shape[:2]
    if max(h, w) > long_side * 1.25:
        k = max(h, w) / float(long_side)
        img = cv2.resize(img, (int(round(w / k)), int(round(h / k))), interpolation=cv2.INTER_AREA)
    return apply_orientation(img, orient)


def load_full(path, orient):
    """Исходник целиком (для кропов и полос)."""
    img = _imread(path, cv2.IMREAD_COLOR)
    if img is None:
        img = _from_pil(path)
    if img is None:
        raise IOError('не удалось открыть ' + path)
    return apply_orientation(img, orient)


# ----------------------------------------------------------------------------- кропы

def order_quad(pts):
    """Вершины рамки из JSON идут в порядке tl, tr, br, bl; следим, чтобы первая сторона была длинной
    (иначе кроп получится повёрнутым на 90°)."""
    q = [np.asarray(p, np.float64) for p in pts]
    if len(q) != 4:
        raise ValueError('quad должен содержать 4 точки')
    if np.hypot(*(q[1] - q[0])) < np.hypot(*(q[3] - q[0])):
        q = [q[1], q[2], q[3], q[0]]
    return np.array(q, dtype=np.float32)


def crop_frame(w, h, pads=PADS):
    """Размер кропа для рамки w×h: поля (top, side, bottom) — доли ШИРИНЫ рамки.
    Возвращает (боковое поле, верхнее поле, нижнее поле, ширина кропа, высота кропа)."""
    side, top, bot = pads[1] * w, pads[0] * w, pads[2] * w
    return side, top, bot, int(round(w + 2 * side)), int(round(top + h + bot))


def crop_tag(img, quad_px, scale, pads=PADS):
    """Выпрямленный кроп четырёхугольника (px исходника) с полями от ширины рамки; ×scale LANCZOS + unsharp.
    Рамка попадает в [side … side+w] × [top … top+h] кропа, поля вокруг неё — из исходника."""
    q = order_quad(quad_px)
    w = float(np.hypot(*(q[1] - q[0])) + np.hypot(*(q[2] - q[3]))) / 2
    h = float(np.hypot(*(q[3] - q[0])) + np.hypot(*(q[2] - q[1]))) / 2
    side, top, bot, W, H = crop_frame(w, h, pads)
    dst = np.array([[side, top], [side + w, top], [side + w, top + h], [side, top + h]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(q, dst)
    crop = cv2.warpPerspective(img, M, (max(4, W), max(4, H)), flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4)
    blur = cv2.GaussianBlur(crop, (0, 0), 1.2)
    return cv2.addWeighted(crop, 1.6, blur, -0.6, 0)


# ----------------------------------------------------------------------------- полосы и рисунок

def strips_grid(iw, ih, cols=GRID_COLS, rows=GRID_ROWS, overlap=OVERLAP):
    """Сетка полок: та же формула, что photo_tiles.py (перекрытие — доля стороны ячейки, по половине с каждой
    стороны). Возвращает [{'tile', 'bbox' в долях 0–1000}] по рядам слева направо."""
    out = []
    for r in range(rows):
        for c in range(cols):
            x0 = max(0, int(c * iw / cols - overlap * iw / cols / 2))
            y0 = max(0, int(r * ih / rows - overlap * ih / rows / 2))
            x1 = min(iw, int((c + 1) * iw / cols + overlap * iw / cols / 2))
            y1 = min(ih, int((r + 1) * ih / rows + overlap * ih / rows / 2))
            out.append({'tile': 'strip-r%dc%d.jpg' % (r, c),
                        'bbox': [round(x0 * 1000 / iw), round(y0 * 1000 / ih), round(x1 * 1000 / iw), round(y1 * 1000 / ih)]})
    return out


def load_font(size, bold=True):
    from PIL import ImageFont
    names = (['DejaVuSans-Bold.ttf', 'LiberationSans-Bold.ttf'] if bold else ['DejaVuSans.ttf', 'LiberationSans-Regular.ttf'])
    for root in ('/usr/share/fonts', '/usr/local/share/fonts', os.path.expanduser('~/.fonts')):
        for dp, dirs, files in os.walk(root):
            for n in names:
                if n in files:
                    return ImageFont.truetype(os.path.join(dp, n), size)
    return ImageFont.load_default(size=size)


def _bgr_to_pil(img):
    from PIL import Image
    return Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))


def _fit(img, max_side):
    """Уменьшить матрицу BGR до ≤ max_side по длинной стороне (INTER_AREA)."""
    h, w = img.shape[:2]
    k = min(1.0, max_side / float(max(h, w)))
    if k < 1.0:
        img = cv2.resize(img, (max(1, int(round(w * k))), max(1, int(round(h * k)))), interpolation=cv2.INTER_AREA)
    return img


def draw_tags(im, tags, to_px, font, label_of=None):
    """Рамки ценников золотым с номерами (id) на изображении PIL; to_px(u, v) → (x, y) на нём.
    label_of(tag) → подпись рамки (по умолчанию номер id); None — рамка без цены: бледная, без подписи."""
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for t in tags:
        pts = [to_px(p[0], p[1]) for p in t['quad']]
        label = str(t['id']) if label_of is None else label_of(t)
        if label is None:
            d.line(pts + pts[:1], fill=MUTED, width=1)
            continue
        d.line(pts + pts[:1], fill=GOLD, width=2)
        x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
        tw, th = d.textbbox((0, 0), label, font=font)[2:]
        bw, bh = tw + 8, th + 4
        x, y = int(x0), int(y0 - bh - 3)
        x = max(0, min(im.size[0] - bw, x))
        y = max(0, min(im.size[1] - bh, y))
        d.rectangle([x, y, x + bw, y + bh], fill=(20, 24, 32), outline=GOLD, width=1)
        d.text((x + 4, y + 2), label, fill=GOLD, font=font)
    return im


def make_overview(img, tags, max_side, out_path, iw, ih, label_of=None):
    """overview.jpg: превью ≤ max_side с пронумерованными рамками."""
    small = _fit(img, max_side)
    im = _bgr_to_pil(small)
    sx, sy = small.shape[1] / float(iw), small.shape[0] / float(ih)
    draw_tags(im, tags, lambda u, v: (u / 1000.0 * iw * sx, v / 1000.0 * ih * sy), load_font(14), label_of)
    im.save(out_path, 'JPEG', quality=88)


def make_strip(img, tile, tags, max_side, out_path, iw, ih, font, font_small, label_of=None):
    """strip-rRcC.jpg: полка ≤ max_side с рамками, номерами и линейкой 0–1000 всего фото по краям."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = tile['bbox']
    px = (int(x0 * iw / 1000), int(y0 * ih / 1000), int(x1 * iw / 1000), int(y1 * ih / 1000))
    part = img[px[1]:px[3], px[0]:px[2]]
    ph, pw = part.shape[:2]
    k = min(1.0, (max_side - RULER_LR * 2) / float(pw), (max_side - RULER_TB * 2) / float(ph))
    part = cv2.resize(part, (max(1, int(round(pw * k))), max(1, int(round(ph * k)))), interpolation=cv2.INTER_AREA)
    ph, pw = part.shape[:2]
    canvas = Image.new('RGB', (pw + RULER_LR * 2, ph + RULER_TB * 2), (20, 24, 32))
    # слабые линии каждые 100 долей — чтобы координата читалась и внутри полосы
    overlay = Image.new('RGBA', (pw, ph), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    W, H = pw, ph

    def to_px(u, v):
        return ((u - x0) / float(x1 - x0) * W, (v - y0) / float(y1 - y0) * H)

    for u in range(((x0 + 99) // 100) * 100, x1 + 1, 100):
        od.line([(to_px(u, y0)[0], 0), (to_px(u, y0)[0], H)], fill=(255, 255, 255, 46), width=1)
    for v in range(((y0 + 99) // 100) * 100, y1 + 1, 100):
        od.line([(0, to_px(x0, v)[1]), (W, to_px(x0, v)[1])], fill=(255, 255, 255, 46), width=1)
    canvas.paste(Image.alpha_composite(_bgr_to_pil(part).convert('RGBA'), overlay).convert('RGB'), (RULER_LR, RULER_TB))
    d = ImageDraw.Draw(canvas)
    white, grey = (236, 236, 236), (150, 158, 172)

    def axis(horizontal):
        """Линейка вдоль одной оси: тики каждые 25 долей, подписи каждые 100 — по обеим сторонам полосы."""
        a, b = (x0, x1) if horizontal else (y0, y1)
        span = W if horizontal else H
        for u in range(((a + 24) // 25) * 25, b + 1, 25):
            p = (u - a) / float(b - a) * span
            major = u % 100 == 0
            if horizontal:
                xt = RULER_LR + p
                d.line([(xt, RULER_TB - (9 if major else 5)), (xt, RULER_TB)], fill=white if major else grey, width=1)
                d.line([(xt, RULER_TB + H), (xt, RULER_TB + H + (9 if major else 5))], fill=white if major else grey, width=1)
                if major:
                    s = str(u)
                    d.text((xt, 2), s, fill=white, font=font_small, anchor='mt')
                    d.text((xt, RULER_TB + H + 10), s, fill=white, font=font_small, anchor='mt')
            else:
                yt = RULER_TB + p
                d.line([(RULER_LR - (9 if major else 5), yt), (RULER_LR, yt)], fill=white if major else grey, width=1)
                d.line([(RULER_LR + W, yt), (RULER_LR + W + (9 if major else 5), yt)], fill=white if major else grey, width=1)
                if major:
                    s = str(u)
                    d.text((RULER_LR - 11, yt), s, fill=white, font=font_small, anchor='rm')
                    d.text((RULER_LR + W + 11, yt), s, fill=white, font=font_small, anchor='lm')
    axis(True)
    axis(False)
    inside = [t for t in tags if not (t['bbox'][2] < x0 or t['bbox'][0] > x1 or t['bbox'][3] < y0 or t['bbox'][1] > y1)]

    def to_canvas(u, v):
        p = to_px(u, v)
        return (p[0] + RULER_LR, p[1] + RULER_TB)

    draw_tags(canvas, inside, to_canvas, font, label_of)
    canvas.save(out_path, 'JPEG', quality=88)
    return canvas.size


def to_units(v, size):
    """[x, y, x, y, ...] в пикселях -> доли 0–1000 (x от ширины, y от высоты); size = (W, H)."""
    W, H = size
    return [int(round(float(a) / (W if i % 2 == 0 else H) * 1000.0)) for i, a in enumerate(v)]


# ----------------------------------------------------------------------------- CLI

def list_photos(path):
    """Один файл или папка → список путей (без скрытых, по алфавиту)."""
    if os.path.isdir(path):
        return [os.path.join(path, f) for f in sorted(os.listdir(path))
                if f.lower().endswith(IMAGE_EXT) and not f.startswith('.')]
    return [path]


def out_stems(photos):
    """Имена выходных папок по списку фото: имя файла без расширения (служебные символы → «_»), при
    совпадении — суффикс _2, _3… photo_tags.py и photo_ocr.py зовут папки одинаково."""
    used, names = set(), []
    for path in photos:
        stem = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.splitext(os.path.basename(path))[0]).strip('_') or 'photo'
        base, n = stem, 1
        while base in used:
            n += 1
            base = '%s_%d' % (stem, n)
        used.add(base)
        names.append(base)
    return names


def process_photo(path, out_dir, min_score=0.5, scale=3.0, tile_max=1400, long_side=2000, pads=PADS):
    """Всё для одного фото в out_dir → содержимое tags.json (и печатает строку с временем)."""
    t0 = time.perf_counter()
    orient = photo_exif.orientation(path)
    small = load_reduced(path, long_side, orient)
    t_dec = time.perf_counter()
    params = {name: val for name, val, _ in DEFAULTS}
    params['min_score'] = min_score
    found, info, _ = detect(small, params)
    t_det = time.perf_counter()
    size_small = (small.shape[1], small.shape[0])   # доли 0–1000 считаются от размеров копии — они пропорциональны исходнику
    W, H = size_small
    tags = []
    for t in found:
        bbox = to_units(t['bbox'], size_small)
        tags.append({'id': t['id'], 'bbox': bbox, 'quad': [to_units(q, size_small) for q in t['quad']],
                     'angle': round(t['angle'], 1), 'score': round(t['score'], 3), 'source': 'detector',
                     'cx': int(round((bbox[0] + bbox[2]) / 2.0))})
    full = load_full(path, orient)
    t_full = time.perf_counter()
    ih, iw = full.shape[:2]
    os.makedirs(out_dir, exist_ok=True)
    kx, ky = iw / float(W), ih / float(H)    # px копии → px исходника
    for t, f in zip(tags, found):
        quad_px = f['quad'] * np.array([kx, ky], dtype=np.float32)
        cv2.imwrite(os.path.join(out_dir, 'tag-%02d.jpg' % t['id']), crop_tag(full, quad_px, scale, pads),
                    [cv2.IMWRITE_JPEG_QUALITY, 92])
    t_crop = time.perf_counter()
    make_overview(full, tags, tile_max, os.path.join(out_dir, 'overview.jpg'), iw, ih)
    font, font_small = load_font(15), load_font(11)
    strips = strips_grid(iw, ih)
    sizes = [make_strip(full, s, tags, tile_max, os.path.join(out_dir, s['tile']), iw, ih, font, font_small) for s in strips]
    t_end = time.perf_counter()
    name = os.path.basename(path)
    res = {'photo': name, 'size': [iw, ih], 'min_score': min_score, 'tags': tags,
           'meta': {'work_size': size_small, 'n_candidates': info['n_candidates'], 'detect_ms': round(info['time_ms']['detect_total']),
                    'decode_ms': round((t_dec - t0) * 1000), 'full_load_ms': round((t_full - t_det) * 1000),
                    'crops_ms': round((t_crop - t_full) * 1000), 'strips_ms': round((t_end - t_crop) * 1000),
                    'total_ms': round((t_end - t0) * 1000), 'strips_px': list(sizes[0])}}
    with open(os.path.join(out_dir, 'tags.json'), 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
        fh.write('\n')
    tiles = {'photo': name, 'size': [iw, ih],
             'note': 'bbox полосы — [x0,y0,x1,y1] в долях 0–1000 от всего фото (после EXIF-поворота); '
                     'рамка, найденная на полосе: x = strip.bbox[0] + x_strip / 1000 * (strip.bbox[2] - strip.bbox[0]) '
                     '(для y так же); на самих полосах по краям линейка с координатами всего фото',
             'strips': strips}
    with open(os.path.join(out_dir, 'tiles.json'), 'w', encoding='utf-8') as fh:
        json.dump(tiles, fh, ensure_ascii=False, indent=1)
        fh.write('\n')
    m = res['meta']
    print('%-14s %dx%d  рамок %3d (кандидатов %3d, порог %.2f)  decode=%dмс detect=%dмс кропы=%dмс полосы=%dмс всего=%dмс → %s' % (
        name, iw, ih, len(tags), info['n_candidates'], min_score, m['decode_ms'], m['detect_ms'], m['crops_ms'],
        m['strips_ms'], m['total_ms'], out_dir))
    return res


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('photos', nargs='+', help='фото (JPG/PNG/HEIC…) или папка с ними')
    ap.add_argument('-o', '--out', default='work/tags', help='куда писать (по умолчанию work/tags)')
    ap.add_argument('--scale', type=float, default=3.0, help='во сколько раз увеличить кропы ценников (по умолчанию 3)')
    ap.add_argument('--min-score', type=float, default=0.5, dest='min_score',
                    help='порог скора рамки 0–1 (по умолчанию 0.5). Чем выше порог, тем меньше мусора (крупных '
                         'надписей на этикетках), но часть настоящих ценников теряется: при 0.5 примерно 40 %% '
                         'находок — не ценники (читатель отбрасывает), пропущенные добирает шаг сопоставления '
                         'по полосам. Если рамок мало или нет — снизьте до 0.4')
    ap.add_argument('--tile-max', type=int, default=1400, help='длинная сторона превью и полос в px (по умолчанию 1400)')
    ap.add_argument('--long', type=int, default=2000, help='длинная сторона рабочей копии для детекции (по умолчанию 2000)')
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if cv2 is None or np is None:
        print('OpenCV (opencv-python-headless) с numpy недоступны — photo_tags.py пропущен.\n'
              'Запустите через: uv run --with opencv-python-headless --with numpy --with pillow python -I scripts/photo_tags.py …\n'
              'Без OpenCV идите по пути v1: scripts/photo_tiles.py и один сабагент на 3–4 фото целиком.',
              file=sys.stderr)
        return 2
    try:
        from PIL import Image, ImageDraw, ImageFont  # noqa: F401
    except ImportError:
        print('Pillow недоступна — photo_tags.py пропущен (нужна для подписей на превью и полосах).\n'
              'Запустите через: uv run --with opencv-python-headless --with numpy --with pillow python -I scripts/photo_tags.py …',
              file=sys.stderr)
        return 2
    photos, errors = [], []
    for p in args.photos:
        if not os.path.exists(p):
            errors.append('не найдено: %s' % p)
        else:
            photos.extend(list_photos(p))
    if errors:
        for e in errors:
            print('ОШИБКА: %s' % e, file=sys.stderr)
    if not photos:
        print('ОШИБКА: нет фото для обработки (подходят %s)' % ', '.join(IMAGE_EXT), file=sys.stderr)
        return 1
    if not os.path.isdir(args.out):
        os.makedirs(args.out)
    done, failed = 0, 0
    for path, base in zip(photos, out_stems(photos)):
        try:
            process_photo(path, os.path.join(args.out, base), args.min_score, args.scale, args.tile_max, args.long)
            done += 1
        except (IOError, OSError, ValueError) as e:
            failed += 1
            print('ОШИБКА: %s — %s' % (os.path.basename(path), e), file=sys.stderr)
    return 0 if done else 1


if __name__ == '__main__':
    sys.exit(main())
