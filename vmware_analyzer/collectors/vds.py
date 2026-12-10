"""Distributed Virtual Switches, port groups e uplinks."""

from concurrent.futures import ThreadPoolExecutor

from pyVmomi import vim

from ..inventory import _retrieve_props_batch, esta_pre_carregado
from ..log import debug_print
from ..util import _calc_workers, safe_get_value


def _get_pg_vlan_id(pg):
    try:
        config = getattr(pg, 'config', None)
        if config is None:
            return 0
        default_port_config = getattr(config, 'defaultPortConfig', None)
        if default_port_config is None:
            return 0
        vlan = getattr(default_port_config, 'vlan', None)
        if vlan is None:
            return 0
        if isinstance(vlan, vim.dvs.VmwareDistributedVirtualSwitch.VlanIdSpec):
            vlan_id = safe_get_value(getattr(vlan, 'vlanId', 0), 'number')
            return vlan_id if vlan_id else 0
        if isinstance(vlan, vim.dvs.VmwareDistributedVirtualSwitch.TrunkVlanSpec):
            ranges = getattr(vlan, 'vlanId', []) or []
            parts = []
            for r in ranges:
                start = safe_get_value(getattr(r, 'start', 0), 'number')
                end = safe_get_value(getattr(r, 'end', 0), 'number')
                if start == end:
                    parts.append(str(int(start)))
                else:
                    parts.append(f"{int(start)}-{int(end)}")
            return ', '.join(parts) if parts else 0
        if isinstance(vlan, vim.dvs.VmwareDistributedVirtualSwitch.PvlanSpec):
            pvlan_id = safe_get_value(getattr(vlan, 'pvlanId', 0), 'number')
            return pvlan_id if pvlan_id else 0
        return 0
    except Exception:
        return 0


def _get_pg_port_binding(pg):
    try:
        config = getattr(pg, 'config', None)
        if config is None:
            return 0
        pg_type = getattr(config, 'type', None)
        if pg_type is None:
            return 0
        pg_type_str = str(pg_type).strip()
        if '.' in pg_type_str:
            pg_type_str = pg_type_str.split('.')[-1]
        mapping = {
            'earlyBinding': 'Static binding',
            'ephemeral': 'Ephemeral - no binding',
            'lateBinding': 'Late binding',
        }
        return mapping.get(pg_type_str, safe_get_value(pg_type_str, 'string') or 0)
    except Exception:
        return 0


def _get_pg_port_allocation(pg):
    try:
        config = getattr(pg, 'config', None)
        if config is None:
            return 0
        auto_expand = getattr(config, 'autoExpand', None)
        if auto_expand is None:
            return 0
        return 'Elastic' if auto_expand else 'Fixed'
    except Exception:
        return 0


def _get_pg_used_ports(pg):
    try:
        vms = getattr(pg, 'vm', []) or []
        return len(vms)
    except Exception:
        return 0


class _PGShim:
    __slots__ = ('name', 'config', 'host', 'vm')

    def __init__(self, name=None, config=None, host=None, vm=None):
        self.name = name
        self.config = config
        self.host = host
        self.vm = vm


def _processar_port_groups_vds(portgroups, pg_props=None):
    pg_info_list = []
    for pg in portgroups:
        try:
            src = pg
            if pg_props:
                _mid = getattr(pg, '_moId', None)
                _pp = pg_props.get(_mid) if _mid else None
                if _pp is not None:
                    src = _PGShim(
                        name=_pp.get('name'),
                        config=_pp.get('config'),
                        host=_pp.get('host'),
                        vm=_pp.get('vm'),
                    )
            pg_name = safe_get_value(getattr(src, 'name', None), 'string')
            vlan_id = _get_pg_vlan_id(src)
            hosts = safe_get_value(len(getattr(src, 'host', []) or []), 'number')
            vms = safe_get_value(len(getattr(src, 'vm', []) or []), 'number')
            config = getattr(src, 'config', None)
            num_ports = safe_get_value(getattr(config, 'numPorts', 0) if config else 0, 'number')
            used_ports = _get_pg_used_ports(src)
            port_allocation = _get_pg_port_allocation(src)
            port_binding = _get_pg_port_binding(src)
            pg_info_list.append({
                'name': pg_name,
                'vlan_id': vlan_id if vlan_id != 0 and vlan_id != '' else 0,
                'hosts': hosts,
                'virtual_machines': vms,
                'num_ports': num_ports,
                'used_ports': used_ports,
                'port_allocation': port_allocation,
                'port_binding': port_binding,
            })
        except Exception as e:
            debug_print(f" Erro ao processar port group: {e}", 1)
            pg_info_list.append({
                'name': safe_get_value(getattr(pg, 'name', None), 'string'),
                'vlan_id': 0, 'hosts': 0, 'virtual_machines': 0,
                'num_ports': 0, 'used_ports': 0, 'port_allocation': 0, 'port_binding': 0,
            })
    pg_info_list.sort(key=lambda x: str(x.get('name', '')))
    return pg_info_list


def _obter_uplinks_conectados_vds(vds, host_name_by_moid=None):
    """Consulta as portas uplink f\u00edsicas do vDS (por host membro) e retorna
    o detalhe de conex\u00e3o de cada uma (linkUp) via FetchDVPorts."""
    detail = []
    try:
        criteria = vim.dvs.PortCriteria()
        criteria.uplinkPort = True
        ports = vds.FetchDVPorts(criteria) or []
        for p in ports:
            try:
                state = getattr(p, 'state', None)
                runtime = getattr(state, 'runtimeInfo', None) if state is not None else None
                link_up = bool(getattr(runtime, 'linkUp', False)) if runtime is not None else False
                device = getattr(runtime, 'linkPeer', None) if runtime is not None else None
                cfg = getattr(p, 'config', None)
                uplink_name = safe_get_value(getattr(cfg, 'name', None), 'string') if cfg else ''
                host_ref = getattr(p, 'proxyHost', None)
                host_mid = getattr(host_ref, '_moId', None)
                host_name = (host_name_by_moid or {}).get(host_mid, host_mid or '')
                detail.append({
                    'uplink': uplink_name or '-',
                    'host': host_name,
                    'device': safe_get_value(device, 'string') if device else '-',
                    'connected': link_up,
                })
            except Exception:
                continue
    except Exception as e:
        debug_print(f" Aviso: FetchDVPorts (uplinks) falhou: {e}", 1)
        detail = []
    detail.sort(key=lambda x: (str(x.get('host', '')), str(x.get('uplink', ''))))
    return detail


def obter_vds_detalhes(vds_list, content=None, host_name_by_moid=None):
    vds_info = []
    if not vds_list:
        debug_print(" Nenhum vDS para processar", 1)
        return vds_info
    debug_print(f"\n Processando {len(vds_list)} vDS...", 1)
    pg_props = {}
    if content is not None:
        try:
            all_pgs = []
            for _vds in vds_list:
                for _pg in (getattr(_vds, 'portgroup', []) or []):
                    if not esta_pre_carregado(_pg):  # os pre-carregados ja tem as propriedades
                        all_pgs.append(_pg)
            if all_pgs:
                pg_props = _retrieve_props_batch(
                    content, all_pgs,
                    vim.dvs.DistributedVirtualPortgroup,
                    ['name', 'config', 'host', 'vm'],
                )
                debug_print(
                    f" Port groups pre-coletados em lote: {len(pg_props)}/{len(all_pgs)}", 1)
        except Exception as e:
            debug_print(f" Aviso: pre-coleta de port groups falhou, usando modo lazy: {e}", 1)
            pg_props = {}
    # FetchDVPorts e uma chamada por vDS: todas em paralelo, antes do laco.
    num_workers = _calc_workers(len(vds_list), 8, "VMWARE_ANALYZER_WORKERS_VDS")
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        uplinks_por_vds = list(executor.map(
            lambda v: _obter_uplinks_conectados_vds(v, host_name_by_moid), vds_list))
    for vds, uplinks_detail in zip(vds_list, uplinks_por_vds):
        try:
            name = safe_get_value(getattr(vds, 'name', None), 'string')
            portgroups = list(getattr(vds, 'portgroup', []) or [])
            networks = len(portgroups)
            summary = getattr(vds, 'summary', None)
            hosts = safe_get_value(getattr(summary, 'numHosts', 0), 'number') if summary else 0
            ports = safe_get_value(getattr(summary, 'numPorts', 0), 'number') if summary else 0
            host_refs = []
            try:
                _dvs_config = getattr(vds, 'config', None)
                for _m in (getattr(_dvs_config, 'host', []) or []):
                    _mcfg = getattr(_m, 'config', None)
                    _hh = getattr(_mcfg, 'host', None) if _mcfg is not None else getattr(_m, 'host', None)
                    _mid = getattr(_hh, '_moId', None)
                    if _mid:
                        host_refs.append(_mid)
            except Exception:
                host_refs = []
            if not host_refs:
                try:
                    for _h in (getattr(summary, 'host', []) or []):
                        _mid = getattr(_h, '_moId', None)
                        if _mid:
                            host_refs.append(_mid)
                except Exception:
                    pass
            uplinks = 0
            try:
                _dvs_config = getattr(vds, 'config', None)
                _uplink_policy = getattr(_dvs_config, 'uplinkPortPolicy', None) if _dvs_config is not None else None
                _uplink_names = getattr(_uplink_policy, 'uplinkPortName', None) if _uplink_policy is not None else None
                uplinks = len(_uplink_names) if _uplink_names else 0
            except Exception:
                uplinks = 0
            uplinks_total = len(uplinks_detail)
            uplinks_connected = len([u for u in uplinks_detail if u.get('connected')])
            vm_set = set()
            for pg in portgroups:
                try:
                    _mid = getattr(pg, '_moId', None)
                    _pp = pg_props.get(_mid) if (pg_props and _mid) else None
                    _vms = _pp.get('vm') if _pp is not None else (getattr(pg, 'vm', []) or [])
                    for vm in (_vms or []):
                        try:
                            vm_set.add(str(vm))
                        except Exception:
                            continue
                except Exception:
                    continue
            virtual_machines = len(vm_set)
            port_groups_info = _processar_port_groups_vds(portgroups, pg_props)
            vds_info.append({
                'name': name,
                'ref': getattr(vds, '_moId', None),
                'networks': safe_get_value(networks, 'number'),
                'hosts': safe_get_value(hosts, 'number'),
                'virtual_machines': safe_get_value(virtual_machines, 'number'),
                'ports': safe_get_value(ports, 'number'),
                'uplinks': safe_get_value(uplinks, 'number'),
                'uplinks_total': uplinks_total,
                'uplinks_connected': uplinks_connected,
                'uplinks_detail': uplinks_detail,
                'host_refs': host_refs,
                'port_groups': port_groups_info,
            })
        except Exception as e:
            debug_print(f" Erro ao processar vDS: {e}", 1)
            vds_info.append({
                'name': safe_get_value(getattr(vds, 'name', None), 'string'),
                'networks': 0, 'hosts': 0, 'virtual_machines': 0, 'ports': 0, 'uplinks': 0,
                'uplinks_total': 0, 'uplinks_connected': 0, 'uplinks_detail': [],
                'port_groups': [],
            })
    vds_info.sort(key=lambda x: str(x.get('name', '')))
    debug_print(f"\n Total de vDS coletados: {len(vds_info)}", 1)
    return vds_info
