"""Leitura do vmware-analyzer.conf e senha protegida com Windows DPAPI."""

import base64
import configparser
import ctypes
import getpass
import sys
import warnings
from ctypes import wintypes

from .log import debug_print
from .paths import CONFIG_PATH


def _safe_int(value, default):
    try:
        return int(str(value).strip())
    except Exception:
        return default


def carregar_config():
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        if CONFIG_PATH.exists():
            cfg.read(CONFIG_PATH, encoding='utf-8')
    except Exception:
        pass
    return cfg


_CONFIG = carregar_config()


def _cfg_get(section, option, default=None):
    try:
        if _CONFIG.has_option(section, option):
            return _CONFIG.get(section, option)
    except Exception:
        pass
    return default


def _cfg_bool(section, option, default):
    raw = _cfg_get(section, option, None)
    if raw is None or str(raw).strip() == '':
        return default
    return str(raw).strip().lower() in ('1', 'true', 'yes', 'sim', 'on')


# Suprimir avisos de certificado auto-assinado
warnings.filterwarnings('ignore', message='Unverified HTTPS request')


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD),
                ('pbData', ctypes.POINTER(ctypes.c_char))]


def _dpapi_encrypt(plaintext):
    data = plaintext.encode('utf-8')
    buf_in = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), ctypes.cast(buf_in, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    )
    if not ok:
        raise OSError('CryptProtectData falhou')
    try:
        enc = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return base64.b64encode(enc).decode('ascii')


def _dpapi_decrypt(b64_value):
    enc = base64.b64decode(b64_value)
    buf_in = ctypes.create_string_buffer(enc, len(enc))
    blob_in = _DATA_BLOB(len(enc), ctypes.cast(buf_in, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    )
    if not ok:
        raise OSError('CryptUnprotectData falhou')
    try:
        dec = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return dec.decode('utf-8')


def _salvar_senha_cifrada(enc_b64):
    cfg = configparser.ConfigParser(interpolation=None)
    if CONFIG_PATH.exists():
        cfg.read(CONFIG_PATH, encoding='utf-8')
    if not cfg.has_section('vcenter'):
        cfg.add_section('vcenter')
    cfg.set('vcenter', 'password_enc', enc_b64)
    cfg.set('vcenter', 'password', '')
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        cfg.write(f)
    _CONFIG.read(CONFIG_PATH, encoding='utf-8')


def _resolver_senha():
    enc = (_cfg_get('vcenter', 'password_enc', '') or '').strip()
    if enc:
        try:
            return _dpapi_decrypt(enc)
        except Exception as e:
            debug_print(f" Erro ao decifrar a senha (DPAPI): {e}", 1)
            return None
    plain = (_cfg_get('vcenter', 'password', '') or '').strip()
    if not plain and sys.stdin and sys.stdin.isatty():
        try:
            plain = getpass.getpass(' Senha do vCenter: ')
        except Exception:
            plain = ''
    if not plain:
        return None
    try:
        _salvar_senha_cifrada(_dpapi_encrypt(plain))
        debug_print(" Senha cifrada (DPAPI) e salva em vmware-analyzer.conf", 1)
    except Exception as e:
        debug_print(f" Aviso: nao foi possivel cifrar a senha: {e}", 1)
    return plain


def obter_credenciais_vcenter():
    host = (_cfg_get('vcenter', 'host', '') or '').strip()
    user = (_cfg_get('vcenter', 'user', '') or '').strip()
    port = _safe_int(_cfg_get('vcenter', 'port', 443), 443)
    senha = _resolver_senha()
    return host, user, senha, port
