"""Conexao com o vCenter (contexto TLS e login)."""

import ssl

from .log import debug_print
from .paths import _resolver_caminho
from .vsphere_connect import SmartConnect


def _criar_contexto_ssl(verify_ssl=False, ca_file=None):
    """Contexto TLS da conexao com o vCenter.

    verify_ssl = True valida certificado e hostname usando as CAs confiaveis do
    Windows ou, se informado, o arquivo ca_file (PEM). Com False (padrao, para
    vCenters com certificado autoassinado) nada e validado.
    """
    if verify_ssl:
        cafile = str(_resolver_caminho(ca_file)) if ca_file else None
        return ssl.create_default_context(cafile=cafile)
    contexto = ssl.create_default_context()
    contexto.check_hostname = False
    contexto.verify_mode = ssl.CERT_NONE
    return contexto


def criar_conexao_vcenter(host, usuario, senha, porta=443, verify_ssl=False, ca_file=None):
    try:
        contexto_ssl = _criar_contexto_ssl(verify_ssl, ca_file)
        if verify_ssl:
            debug_print(f" Validacao TLS: habilitada (CA: {ca_file or 'repositorio do Windows'})", 1)
        else:
            debug_print(" Validacao TLS: desabilitada (verify_ssl = false no .conf)", 1)
        conexao = SmartConnect(
            host=host,
            user=usuario,
            pwd=senha,
            port=porta,
            sslContext=contexto_ssl
        )
        debug_print(f" Conectado ao vCenter: {host}", 1)
        return conexao
    except Exception as e:
        debug_print(f" Erro ao conectar ao vCenter: {e}", 1)
        return None
