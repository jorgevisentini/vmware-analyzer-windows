"""Funcoes compartilhadas pelos coletores das paginas por host (rede e storage)."""

from pyVmomi import vim

from ..inventory import _resolve_dc_name, nome_objeto
from ..util import safe_get_value


def _texto(valor):
    return str(valor) if valor not in (None, '') else ''


def _erro_curto(e):
    privilegio = getattr(e, 'privilegeId', None)
    if privilegio:
        return f'sem permissao (privilegio exigido: {privilegio})'
    return _texto(getattr(e, 'msg', None)) or type(e).__name__


def _identificar_host(item, host):
    """Preenche nome, cluster e datacenter do host no item."""
    item['nome'] = _texto(safe_get_value(host.name, 'string'))
    pai = getattr(host, 'parent', None)
    if isinstance(pai, vim.ClusterComputeResource):
        item['cluster'] = _texto(nome_objeto(pai))
    item['dc'] = _resolve_dc_name(host)
