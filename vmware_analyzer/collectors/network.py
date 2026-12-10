"""Rede de cada host: vmnics, switches, port groups, VMkernel, gateway e vizinhos CDP/LLDP."""

import ipaddress
import re
from concurrent.futures import ThreadPoolExecutor

from pyVmomi import vim

from ..log import debug_print
from ..util import _calc_workers
from .comum import _erro_curto, _identificar_host, _texto
from .vds import _get_pg_vlan_id


def _ordem_natural(nome):
    """Chave de ordenacao em que vmnic2 vem antes de vmnic10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r'(\d+)', nome)]


def _portgroups_dvs(dvpg_list):
    """{key do port group distribuido: (nome, vlan)}."""
    mapa = {}
    for pg in dvpg_list or []:
        try:
            config = pg.config
            mapa[config.key] = (_texto(config.name), _get_pg_vlan_id(pg) or 0)
        except Exception as e:
            debug_print(f" Aviso: port group ignorado no diagrama de rede: {e}", 2)
    return mapa


def _vms_por_host(vms_list):
    """{moId do host: [chave da rede, ...]}, uma entrada por VM e rede, a partir das placas virtuais.

    A chave e ('dvs', switchUuid, portgroupKey), ('std', nome) ou ('nsx', id).
    Inclui VMs desligadas.
    """
    mapa = {}
    for vm in vms_list or []:
        try:
            host = getattr(vm.runtime, 'host', None)
            hardware = getattr(vm.config, 'hardware', None) if vm.config else None
            if host is None or not hardware:
                continue
            redes = set()
            for dev in hardware.device or []:
                if not isinstance(dev, vim.vm.device.VirtualEthernetCard):
                    continue
                backing = dev.backing
                porta = getattr(backing, 'port', None)
                if porta is not None:
                    redes.add(('dvs', porta.switchUuid, porta.portgroupKey))
                elif getattr(backing, 'opaqueNetworkId', None):
                    redes.add(('nsx', backing.opaqueNetworkId))
                elif getattr(backing, 'deviceName', None):
                    redes.add(('std', backing.deviceName))
            if redes:
                mapa.setdefault(host._moId, []).extend(redes)
        except Exception as e:
            debug_print(f" Aviso: VM ignorada no diagrama de rede: {e}", 2)
    return mapa


def _vizinho(hint):
    """Switch fisico anunciado para uma vmnic (LLDP ou CDP), ou None."""
    if hint is None:
        return None
    lldp = getattr(hint, 'lldpInfo', None)
    cdp = getattr(hint, 'connectedSwitchPort', None)
    if cdp:
        # switches Cisco Nexus anunciam o nome como "hostname(SERIAL)"
        nome, serial = _texto(cdp.devId), ''
        partes = re.match(r'^(.+?)\s*\(([A-Z0-9]{8,})\)$', nome)
        if partes:
            nome, serial = partes.groups()
        return {'proto': 'CDP', 'switch': nome, 'serial': serial, 'porta': _texto(cdp.portId),
                'ip': _texto(cdp.address), 'modelo': _texto(cdp.hardwarePlatform)}
    if lldp:
        extras = {p.key: p.value for p in (lldp.parameter or [])}
        return {'proto': 'LLDP', 'switch': _texto(extras.get('System Name') or lldp.chassisId),
                'porta': _texto(lldp.portId), 'ip': _texto(extras.get('Management Address')),
                'modelo': _texto(extras.get('System Description'))}
    return None


def _consultar_vizinhos(host):
    """({vmnic: vizinho}, mensagem de erro ou '')."""
    try:
        hints = host.configManager.networkSystem.QueryNetworkHint() or []
        return {h.device: _vizinho(h) for h in hints}, ''
    except Exception as e:
        return {}, _erro_curto(e)


def _gateway_na_subrede(gateway, ip, mascara):
    try:
        return ipaddress.ip_address(gateway) in ipaddress.ip_network(f'{ip}/{mascara}', strict=False)
    except ValueError:
        return False


def _montar_rede_host(host, dv_pgs, vms_host, vizinhos):
    """Switches (com uplinks e port groups), vmnics e VMkernel de um host."""
    rede = host.config.network
    switches, por_nome, por_uuid, por_key_pnic = [], {}, {}, {}

    def novo_switch(nome, tipo, mtu, pnics):
        sw = {'nome': nome, 'tipo': tipo, 'mtu': mtu or 0, 'pgs': [], '_pgs': {}}
        switches.append(sw)
        for key in pnics or []:
            por_key_pnic[key] = nome
        return sw

    def port_group(sw, chave, nome, vlan):
        pg = sw['_pgs'].get(chave)
        if pg is None:
            pg = sw['_pgs'][chave] = {'nome': nome, 'vlan': vlan, 'vms': 0}
            sw['pgs'].append(pg)
        return pg

    for vs in rede.vswitch or []:
        por_nome[vs.name] = novo_switch(vs.name, 'std', vs.mtu, vs.pnic)
    for ps in rede.proxySwitch or []:
        por_uuid[ps.dvsUuid] = novo_switch(_texto(ps.dvsName), 'vds', ps.mtu, ps.pnic)
    nsx = [novo_switch(_texto(getattr(s, 'name', None) or s.uuid), 'nsx', 0, s.pnic)
           for s in (getattr(rede, 'opaqueSwitch', None) or [])]

    # Port groups padrao sao do proprio host: entram todos, mesmo sem VMs
    std = {}
    for pg in rede.portgroup or []:
        sw = por_nome.get(pg.spec.vswitchName)
        if sw:
            std[pg.spec.name] = port_group(sw, pg.spec.name, pg.spec.name, pg.spec.vlanId)

    def pg_dvs(switch_uuid, key):
        # Port groups distribuidos: so os que tem VM ou VMkernel neste host
        sw = por_uuid.get(switch_uuid)
        if sw is None:
            return None
        nome, vlan = dv_pgs.get(key, (key, 0))
        return port_group(sw, key, nome, vlan)

    for chave in vms_host:
        if chave[0] == 'dvs':
            pg = pg_dvs(chave[1], chave[2])
        elif chave[0] == 'std':
            pg = std.get(chave[1])
        else:
            pg = port_group(nsx[0], chave[1], f'Segmento NSX {chave[1]}', 0) if nsx else None
        if pg is not None:
            pg['vms'] += 1

    pilhas = {}
    for pilha in getattr(rede, 'netStackInstance', None) or []:
        cfg = pilha.ipRouteConfig
        pilhas[pilha.key] = _texto(cfg.defaultGateway) if cfg else ''
    padrao = getattr(rede, 'ipRouteConfig', None)
    if padrao and not pilhas.get('defaultTcpipStack'):
        pilhas['defaultTcpipStack'] = _texto(padrao.defaultGateway)

    vmks = []
    for vmk in rede.vnic or []:
        spec = vmk.spec
        porta = spec.distributedVirtualPort
        opaca = getattr(spec, 'opaqueNetwork', None)
        if porta:
            sw, pg = por_uuid.get(porta.switchUuid), pg_dvs(porta.switchUuid, porta.portgroupKey)
        elif opaca and nsx:
            sw = nsx[0]
            pg = port_group(sw, opaca.opaqueNetworkId, f'Segmento NSX {opaca.opaqueNetworkId}', 0)
        else:
            pg = std.get(vmk.portgroup)
            sw = next((s for s in switches if pg in s['pgs']), None) if pg else None
        ip = spec.ip
        rota = getattr(spec, 'ipRouteSpec', None)
        proprio = rota.ipRouteConfig.defaultGateway if rota and rota.ipRouteConfig else None
        gateway = _texto(proprio) or pilhas.get(spec.netStackInstanceKey, '')
        # So ha rota a desenhar se o gateway pertence a sub-rede da interface
        if not (gateway and ip and _gateway_na_subrede(gateway, ip.ipAddress, ip.subnetMask)):
            gateway = ''
        vmks.append({
            'nome': vmk.device,
            'ip': _texto(ip.ipAddress) if ip else '',
            'mascara': _texto(ip.subnetMask) if ip else '',
            'mtu': spec.mtu or 0,
            'mac': _texto(spec.mac),
            'pilha': _texto(spec.netStackInstanceKey),
            'gateway': gateway,
            'switch': sw['nome'] if sw else '',
            'pg': pg['nome'] if pg else '',
        })

    nics = [{
        'nome': nic.device,
        'mac': _texto(nic.mac),
        'driver': _texto(nic.driver),
        'mbps': nic.linkSpeed.speedMb if nic.linkSpeed else 0,
        'switch': por_key_pnic.get(nic.key, ''),
        'vizinho': vizinhos.get(nic.device),
    } for nic in (rede.pnic or [])]
    nics.sort(key=lambda n: _ordem_natural(n['nome']))

    for sw in switches:
        del sw['_pgs']
        sw['pgs'].sort(key=lambda p: p['nome'].lower())

    # Switches na ordem da primeira vmnic de cada um (sem vmnic por ultimo), para que
    # as vmnics aparecam em ordem de nome da esquerda para a direita no diagrama
    posicao = {}
    for i, nic in enumerate(nics):
        posicao.setdefault(nic['switch'], i)
    switches.sort(key=lambda s: posicao.get(s['nome'], len(nics)))

    return {'switches': switches, 'nics': nics, 'vmks': vmks}


def obter_rede_hosts(hosts_list, vms_list, dvpg_list):
    """Dados da aba Host Network: um item por host, em ordem de nome."""
    if not hosts_list:
        return {'hosts': []}
    debug_print(f"\n Processando rede de {len(hosts_list)} hosts...", 1)
    dv_pgs = _portgroups_dvs(dvpg_list)
    vms_host = _vms_por_host(vms_list)

    def processar(host):
        item = {'nome': '', 'cluster': '', 'dc': '', 'aviso': '',
                'switches': [], 'nics': [], 'vmks': []}
        try:
            _identificar_host(item, host)
            if str(host.runtime.connectionState) != 'connected':
                item['aviso'] = 'Host desconectado: dados de rede indisponiveis.'
                return item
            vizinhos, falha = _consultar_vizinhos(host)
            item.update(_montar_rede_host(host, dv_pgs, vms_host.get(host._moId, []), vizinhos))
            if falha:
                item['aviso'] = f'Consulta CDP/LLDP falhou: {falha}'
        except Exception as e:
            debug_print(f" Aviso: rede do host '{item['nome']}' ignorada: {e}", 1)
            item['aviso'] = f'Falha ao ler a rede do host: {_erro_curto(e)}'
        return item

    num_workers = _calc_workers(len(hosts_list), 20, "VMWARE_ANALYZER_WORKERS_NETWORK")
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        hosts = list(executor.map(processar, hosts_list))
    hosts.sort(key=lambda h: h['nome'].lower())
    return {'hosts': hosts}
