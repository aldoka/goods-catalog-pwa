# -*- coding: utf-8 -*-
"""Общие утилиты для скриптов сопровождения каталога goods-catalog.

Формат catalog.enc (совместим с index.html): JSON {v, it, salt, iv, ct},
salt/iv/ct — base64 (стандартный или URL-safe); ключ PBKDF2-HMAC-SHA256,
it итераций (по умолчанию 250000), 256 бит; AES-256-GCM (ct включает тег).
Плейнтекст — JSON {"categories": [...], "products": [...]}.
"""
import base64
import datetime
import json
import os
import re
import sys

DEFAULT_IT = 250000

# необязательные поля товара (см. скилл catalog-photo-update):
#   deleted/deleted_at/deleted_reason — мягкое удаление, товар скрыт, но остаётся в файле
#   seen_at   — дата последнего подтверждения товара по фото витрины
#   code      — артикул с ценника, только если прочитан надёжно
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


class JsParseError(Exception):
    pass


def _skip_ws(s, i):
    while i < len(s):
        c = s[i]
        if c in ' \t\r\n':
            i += 1
        elif s.startswith('//', i):
            j = s.find('\n', i)
            i = len(s) if j < 0 else j + 1
        elif s.startswith('/*', i):
            j = s.find('*/', i + 2)
            if j < 0:
                raise JsParseError('незакрытый блочный комментарий')
            i = j + 2
        else:
            break
    return i


def _match_string(s, i):
    """s[i] — открывающая кавычка; вернуть (значение, индекс после закрывающей)."""
    quote = s[i]
    i += 1
    out = []
    while i < len(s):
        c = s[i]
        if c == '\\':
            if i + 1 >= len(s):
                raise JsParseError('незавершённая escape-последовательность')
            n = s[i + 1]
            mapping = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f',
                       'v': '\v', '0': '\0'}
            if n in mapping:
                out.append(mapping[n])
                i += 2
            elif n == 'u':
                out.append(chr(int(s[i + 2:i + 6], 16)))
                i += 6
            elif n == 'x':
                out.append(chr(int(s[i + 2:i + 4], 16)))
                i += 4
            else:  # \' \" \\ / и прочие — символ как есть
                out.append(n)
                i += 2
        elif c == quote:
            return ''.join(out), i + 1
        else:
            out.append(c)
            i += 1
    raise JsParseError('незакрытая строка')


def _parse_js_value(s, i):
    """Разобрать JS-литерал (объект/массив/строка/число/true/false/null) с позиции i."""
    i = _skip_ws(s, i)
    if i >= len(s):
        raise JsParseError('неожиданный конец ввода')
    c = s[i]
    if c in '\'"':
        val, i = _match_string(s, i)
        return val, i
    if c == '{':
        obj, i = {}, i + 1
        i = _skip_ws(s, i)
        if s.startswith('}', i):
            return obj, i + 1
        while True:
            i = _skip_ws(s, i)
            if s[i] in '\'"':
                key, i = _match_string(s, i)
            else:
                m = re.match(r'[A-Za-z_$][\w$]*', s[i:])
                if not m:
                    raise JsParseError('неверный ключ объекта на позиции %d' % i)
                key = m.group(0)
                i += len(key)
            i = _skip_ws(s, i)
            if s[i] != ':':
                raise JsParseError('ожидалось ":" на позиции %d' % i)
            val, i = _parse_js_value(s, i + 1)
            obj[key] = val
            i = _skip_ws(s, i)
            if s[i] == ',':
                i += 1
                i = _skip_ws(s, i)
                if s.startswith('}', i):  # висячая запятая
                    return obj, i + 1
            elif s[i] == '}':
                return obj, i + 1
            else:
                raise JsParseError('ожидался "," или "}" на позиции %d' % i)
    if c == '[':
        arr, i = [], i + 1
        i = _skip_ws(s, i)
        if s.startswith(']', i):
            return arr, i + 1
        while True:
            val, i = _parse_js_value(s, i)
            arr.append(val)
            i = _skip_ws(s, i)
            if s[i] == ',':
                i += 1
                i = _skip_ws(s, i)
                if s.startswith(']', i):  # висячая запятая
                    return arr, i + 1
            elif s[i] == ']':
                return arr, i + 1
            else:
                raise JsParseError('ожидался "," или "]" на позиции %d' % i)
    m = re.match(r'-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', s[i:])
    if m:
        num = m.group(0)
        return (float(num) if any(x in num for x in '.eE') else int(num)), i + len(num)
    for lit, val in (('true', True), ('false', False), ('null', None)):
        if s.startswith(lit, i):
            return val, i + len(lit)
    raise JsParseError('неразобранный литерал на позиции %d: %r' % (i, s[i:i + 20]))


def _extract_const(source, name):
    """Найти `const NAME = <литерал>;` и вернуть разобранный литерал."""
    m = re.search(r'\bconst\s+%s\s*=' % re.escape(name), source)
    if not m:
        raise JsParseError('не найден const %s' % name)
    val, i = _parse_js_value(source, m.end())
    return val


def load_data_js(path):
    """Прочитать data.js → dict {categories, products} (без выполнения кода)."""
    with open(path, encoding='utf-8') as f:
        src = f.read()
    categories = _extract_const(src, 'CATEGORIES')
    products = _extract_const(src, 'PRODUCTS')
    return {'categories': categories, 'products': products}


def load_source(dirpath, source_json=None):
    """Источник данных: source.json (если задан) либо data.js из dirpath."""
    if source_json:
        with open(source_json, encoding='utf-8') as f:
            obj = json.load(f)
    else:
        obj = load_data_js(os.path.join(dirpath, 'data.js'))
    if not isinstance(obj.get('products'), list) or not obj['products']:
        raise JsParseError('в источнике нет непустого массива products')
    if not isinstance(obj.get('categories'), list) or not obj['categories']:
        raise JsParseError('в источнике нет непустого массива categories')
    return obj


def is_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def resolve_password(spec):
    """Пароль: строка либо '@<файл>' (содержимое читается и обрезается по пробелам)."""
    if not spec:
        return None
    if spec.startswith('@'):
        with open(os.path.expanduser(spec[1:]), encoding='utf-8') as f:
            return f.read().strip()
    return spec


def load_catalog(path, password=None, prefer=None):
    """Каталог из любого источника → dict {categories, products}.

    path — JSON-файл каталога, файл data.js, файл catalog.enc либо папка
    приложения (data.js или catalog.enc внутри; prefer='enc' выбирает catalog.enc).
    Для catalog.enc нужен password (строка или '@файл').
    """
    path = os.path.expanduser(path)
    if os.path.isdir(path):
        has_enc = os.path.exists(os.path.join(path, 'catalog.enc'))
        has_js = os.path.exists(os.path.join(path, 'data.js'))
        if has_enc and (prefer == 'enc' or not has_js):
            return load_catalog(os.path.join(path, 'catalog.enc'), password)
        if has_js:
            return load_source(path)
        raise JsParseError('в %s нет ни data.js, ни catalog.enc' % path)
    if not os.path.isfile(path):
        raise JsParseError('не найден: %s' % path)
    if path.lower().endswith('.enc'):
        with open(path, encoding='utf-8') as f:
            env = json.load(f)
        if not isinstance(env, dict) or not all(k in env for k in ('salt', 'iv', 'ct')):
            raise JsParseError('%s — не catalog.enc ожидаемого вида {v, it, salt, iv, ct}' % path)
        if not password:
            raise JsParseError('нужен пароль (--password <пароль|@файл>)')
        return decrypt_catalog(env, resolve_password(password))
    if os.path.basename(path) == 'data.js':
        return load_data_js(path)
    return load_source(os.path.dirname(path) or '.', path)


def validate_catalog(obj):
    """Проверка структуры каталога; вернуть список предупреждений."""
    warn = []
    cat_ids = set()
    for c in obj['categories']:
        if not c.get('id') or not c.get('name'):
            warn.append('категория без id/name: %r' % (c,))
        else:
            cat_ids.add(c['id'])
    ids = set()
    for p in obj['products']:
        pid = p.get('id')
        if not pid:
            warn.append('позиция без id: %r' % (p.get('name'),))
        elif pid in ids:
            warn.append('дубликат id: %s' % pid)
        ids.add(pid)
        if p.get('category') not in cat_ids:
            warn.append('%s: неизвестная категория %r' % (pid, p.get('category')))
        if not isinstance(p.get('price'), (int, float)) or isinstance(p.get('price'), bool):
            warn.append('%s: цена не число (%r)' % (pid, p.get('price')))
        if 'deleted' in p and not isinstance(p['deleted'], bool):
            warn.append('%s: deleted должен быть true или false (%r)' % (pid, p['deleted']))
        for k in ('deleted_at', 'seen_at'):
            if p.get(k) is not None and not is_date(p[k]):
                warn.append('%s: %s — не дата вида YYYY-MM-DD (%r)' % (pid, k, p[k]))
        if p.get('code') is not None and not isinstance(p['code'], (str, int)):
            warn.append('%s: code — не строка и не число (%r)' % (pid, p['code']))
    return warn


# --- шифрование -------------------------------------------------------------

def _b64e(b):
    return base64.b64encode(b).decode('ascii')


def _b64d(s):
    s = s.replace('-', '+').replace('_', '/')
    s += '=' * (-len(s) % 4)
    return base64.b64decode(s)


def derive_key(password, salt, iterations):
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode('utf-8'))


def encrypt_catalog(obj, password, iterations=DEFAULT_IT):
    """Зашифровать каталог → строка-содержимое catalog.enc."""
    import os as _os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = _os.urandom(16)
    iv = _os.urandom(12)
    key = derive_key(password, salt, iterations)
    pt = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ct = AESGCM(key).encrypt(iv, pt, None)
    return json.dumps({'v': 1, 'it': iterations, 'salt': _b64e(salt),
                       'iv': _b64e(iv), 'ct': _b64e(ct)},
                      ensure_ascii=False, separators=(',', ':'))


def decrypt_catalog(env, password):
    """Расшифровать envelope catalog.enc → dict каталога (или исключение)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        key = derive_key(password, _b64d(env['salt']), int(env.get('it', DEFAULT_IT)))
        pt = AESGCM(key).decrypt(_b64d(env['iv']), _b64d(env['ct']), None)
    except (InvalidTag, KeyError, ValueError):
        raise JsParseError('неверный пароль или повреждённый файл')
    return json.loads(pt.decode('utf-8'))


def die(msg, code=1):
    print('ОШИБКА: %s' % msg, file=sys.stderr)
    sys.exit(code)
