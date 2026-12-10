"""Storage Fibre Channel de cada host: HBAs, portas do storage, LUNs e caminhos."""

import re

from pyVmomi import vim

from ..log import debug_print
from .comum import _erro_curto, _identificar_host, _texto


def _wwn(numero):
    """WWN no formato 50:00:00:... (a API entrega um inteiro, as vezes negativo)."""
    if numero is None:
        return ''
    texto = format(numero & 0xFFFFFFFFFFFFFFFF, '016x')
    return ':'.join(texto[i:i + 2] for i in range(0, 16, 2))


def _gbps(velocidade):
    if not velocidade:
        return 0
    # a API documenta bits por segundo; alguns drivers (ex.: lpfc) informam direto em Gb
    return round(velocidade / 1e9, 1) if velocidade >= 1e6 else velocidade


def _datastores_por_disco(datastores_list):
    """{canonicalName do disco: [datastores VMFS]}."""
    mapa = {}
    for ds in datastores_list or []:
        try:
            info = ds.info
            if isinstance(info, vim.host.VmfsDatastoreInfo):
                for extent in info.vmfs.extent or []:
                    mapa.setdefault(extent.diskName, []).append(_texto(ds.name))
        except Exception as e:
            debug_print(f" Aviso: datastore ignorado no diagrama de storage: {e}", 2)
    return mapa


def _marcar_nvme(hbas):
    """Marca os adaptadores NVMe sobre FC, que repetem os WWNs das portas fisicas.

    Usa o protocolo informado pela API; sem ele, considera NVMe o adaptador sem
    targets cujo WWPN ja pertence a outro de numero menor.
    """
    hbas.sort(key=lambda h: int(re.sub(r'\D', '', h['nome']) or 0))
    vistos = set()
    for hba in hbas:
        protocolo = hba.pop('protocolo')
        hba['nvme'] = protocolo == 'nvme' or (not protocolo and hba['wwpn'] in vistos and not hba['alvos'])
        vistos.add(hba['wwpn'])


def _montar_storage_host(host, datastores_disco):
    """HBAs FC (com as portas do storage que cada uma enxerga) e LUNs FC de um host."""
    storage = host.config.storageDevice
    adaptadores = [h for h in (storage.hostBusAdapter or []) if isinstance(h, vim.host.FibreChannelHba)]
    if not adaptadores:
        return {'hbas': [], 'luns': []}

    discos = {lun.key: lun for lun in storage.scsiLun or []}
    topologia = storage.scsiTopology
    alvos_por_hba = {a.adapter: (a.target or []) for a in ((topologia.adapter if topologia else None) or [])}

    hbas = []
    for hba in adaptadores:
        alvos = []
        for alvo in alvos_por_hba.get(hba.key, []):
            transporte = alvo.transport
            if not isinstance(transporte, vim.host.FibreChannelTargetTransport):
                continue
            discos_alvo = [d for d in (discos.get(item.scsiLun) for item in alvo.lun or []) if d]
            modelos = sorted({f'{_texto(d.vendor).strip()} {_texto(d.model).strip()}' for d in discos_alvo})
            alvos.append({'wwpn': _wwn(transporte.portWorldWideName), 'wwnn': _wwn(transporte.nodeWorldWideName),
                          'modelo': ', '.join(modelos) or 'Storage',
                          'discos': [d.canonicalName for d in discos_alvo]})
        hbas.append({
            'nome': hba.device,
            'tipo': 'FCoE' if isinstance(hba, vim.host.FibreChannelOverEthernetHba) else 'FC',
            'modelo': _texto(hba.model).strip(),
            'driver': _texto(hba.driver),
            'estado': _texto(hba.status),
            'gb': _gbps(hba.speed),
            'wwnn': _wwn(hba.nodeWorldWideName),
            'wwpn': _wwn(hba.portWorldWideName),
            'protocolo': _texto(getattr(hba, 'storageProtocol', None)),
            'alvos': alvos,
        })
    _marcar_nvme(hbas)

    chaves = {h.key for h in adaptadores}
    luns = []
    multipath = storage.multipathInfo
    for lun in ((multipath.lun if multipath else None) or []):
        caminhos = [c for c in lun.path or [] if c.adapter in chaves]
        if not caminhos:
            continue
        disco = discos.get(lun.lun)
        nome = disco.canonicalName if disco else lun.lun
        usaveis = [c for c in caminhos
                   if str(getattr(c, 'state', None) or getattr(c, 'pathState', None)) in ('active', 'standby')]
        luns.append({
            'disco': nome,
            'datastore': ', '.join(datastores_disco.get(nome, [])) or '-',
            # redundancia exige ao menos dois caminhos utilizaveis, em HBAs diferentes
            'alerta': len(usaveis) < 2 or len({c.adapter for c in usaveis}) < 2,
        })
    return {'hbas': hbas, 'luns': luns}


def obter_storage_hosts(hosts_list, datastores_list):
    """Dados da aba Host Storage: um item por host com HBA FC, em ordem de nome."""
    if not hosts_list:
        return {'hosts': []}
    debug_print(f"\n Processando storage de {len(hosts_list)} hosts...", 1)
    datastores_disco = _datastores_por_disco(datastores_list)
    hosts = []
    for host in hosts_list:
        item = {'nome': '', 'cluster': '', 'dc': '', 'aviso': '', 'hbas': [], 'luns': []}
        try:
            _identificar_host(item, host)
            if str(host.runtime.connectionState) != 'connected':
                debug_print(f" Storage do host '{item['nome']}' indisponivel (desconectado)", 2)
                continue
            item.update(_montar_storage_host(host, datastores_disco))
        except Exception as e:
            debug_print(f" Aviso: storage do host '{item['nome']}' ignorado: {e}", 1)
            item['aviso'] = f'Falha ao ler o storage do host: {_erro_curto(e)}'
        if item['hbas'] or item['aviso']:
            hosts.append(item)
    hosts.sort(key=lambda h: h['nome'].lower())
    return {'hosts': hosts}
