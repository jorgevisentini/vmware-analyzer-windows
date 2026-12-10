"""LUNs por host ESXi."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from pyVmomi import vim

from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def processar_luns_host_individual(host):
    try:
        host_name = safe_get_value(getattr(host, 'name', None), 'string')
        luns = []
        config = getattr(host, 'config', None)
        if config is None:
            return {'host': host_name, 'luns_count': 0, 'luns': []}
        storage_device = getattr(config, 'storageDevice', None)
        if storage_device is None:
            return {'host': host_name, 'luns_count': 0, 'luns': []}

        scsi_luns = getattr(storage_device, 'scsiLun', []) or []
        multipath_info = getattr(storage_device, 'multipathInfo', None)
        plug_store_topology = getattr(storage_device, 'plugStoreTopology', None)

        # -------------------------------------------------------------------
        # PathCount
        # multipathInfo.lun[i].lun == scsiLun.key  →  conta len(lun.path)
        # -------------------------------------------------------------------
        path_count_map = {}  # scsiLun.key -> int
        if multipath_info:
            for lun_mp in (getattr(multipath_info, 'lun', []) or []):
                try:
                    lun_ref = str(getattr(lun_mp, 'lun', '') or '').strip()
                    paths = getattr(lun_mp, 'path', []) or []
                    if lun_ref:
                        path_count_map[lun_ref] = len(paths)
                except Exception:
                    continue

        # -------------------------------------------------------------------
        # MultipathPlugin — lookup em dois passos:
        #   1) plugStoreTopology.device[i].key  →  device[i].lun (== scsiLun.key)
        #   2) plugStoreTopology.plugin[i].device[] (keys de device)  →  plugin[i].name
        # -------------------------------------------------------------------
        lun_key_to_plugin_name = {}  # scsiLun.key -> plugin.name (NMP/HPP/...)
        if plug_store_topology:
            # Passo 1: monta mapa device.key → scsiLun.key (campo .lun)
            devkey_to_lun = {}
            for dev_topo in (getattr(plug_store_topology, 'device', []) or []):
                try:
                    dev_k = str(getattr(dev_topo, 'key', '') or '').strip()
                    lun_k = str(getattr(dev_topo, 'lun', '') or '').strip()
                    if dev_k:
                        devkey_to_lun[dev_k] = lun_k
                except Exception:
                    continue
            # Passo 2: plugin.device[] (lista de device.key) → scsiLun.key → plugin.name
            for plugin_obj in (getattr(plug_store_topology, 'plugin', []) or []):
                try:
                    pn = str(getattr(plugin_obj, 'name', '') or '').strip()
                    for dev_k in (getattr(plugin_obj, 'device', []) or []):
                        lun_k = devkey_to_lun.get(str(dev_k).strip(), '')
                        if lun_k:
                            lun_key_to_plugin_name[lun_k] = pn
                except Exception:
                    continue

        for scsi_lun in scsi_luns:
            try:
                # Filtrar apenas discos (ScsiDisk), ignorar CD-ROMs, etc.
                if not isinstance(scsi_lun, vim.host.ScsiDisk):
                    continue

                lun_key = str(getattr(scsi_lun, 'key', '') or '').strip()
                device_name = safe_get_value(getattr(scsi_lun, 'deviceName', None), 'string')
                display_name = safe_get_value(getattr(scsi_lun, 'displayName', None), 'string')
                vendor = safe_get_value(getattr(scsi_lun, 'vendor', None), 'string')
                model = safe_get_value(getattr(scsi_lun, 'model', None), 'string')

                ssd = getattr(scsi_lun, 'ssd', None)
                local_disk = getattr(scsi_lun, 'localDisk', None)
                if ssd is True:
                    drive_type = 'SSD'
                elif local_disk is True:
                    drive_type = 'HDD (Local)'
                elif local_disk is False:
                    drive_type = 'HDD (Remote)'
                else:
                    drive_type = 'HDD'

                capacity_obj = getattr(scsi_lun, 'capacity', None)
                size_gb = 0
                if capacity_obj is not None:
                    blocks = safe_get_value(getattr(capacity_obj, 'block', 0), 'number')
                    block_size = safe_get_value(getattr(capacity_obj, 'blockSize', 512), 'number')
                    if blocks > 0 and block_size > 0:
                        size_gb = round((blocks * block_size) / (1024 ** 3), 2)

                # PathCount: lookup direto pelo scsiLun.key
                path_count = path_count_map.get(lun_key, 0)

                # MultipathPlugin: lookup direto pelo scsiLun.key
                multipath_plugin = lun_key_to_plugin_name.get(lun_key, 0)

                luns.append({
                    'device': device_name,
                    'name': display_name,
                    'size_gb': size_gb,
                    'vendor': vendor,
                    'model': model,
                    'drive_type': drive_type,
                    'multipath_plugin': multipath_plugin,
                    'path_count': path_count,
                })
            except Exception as e:
                debug_print(f" Erro ao processar LUN do host {host_name}: {e}", 2)
                continue

        luns.sort(key=lambda x: str(x.get('device', '')))
        return {
            'host': host_name,
            'luns_count': len(luns),
            'luns': luns,
        }
    except Exception as e:
        debug_print(f" Erro ao processar LUNs do host: {e}", 1)
        return {
            'host': safe_get_value(getattr(host, 'name', None), 'string'),
            'luns_count': 0,
            'luns': [],
        }


def obter_luns_hosts_paralelo(hosts_list):
    luns_info = []
    if not hosts_list:
        debug_print(" Nenhum host para processar LUNs", 1)
        return luns_info
    debug_print(f"\n Processando LUNs de {len(hosts_list)} hosts em paralelo...", 1)
    num_workers = _calc_workers(len(hosts_list), 20, "VMWARE_ANALYZER_WORKERS_LUNS")
    debug_print(f" Usando {num_workers} threads paralelas (LUNs)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_host = {
            executor.submit(processar_luns_host_individual, host): host
            for host in hosts_list
        }
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_host):
            try:
                result = future.result()
                if result is not None:
                    luns_info.append(result)
            except Exception as e:
                host = future_to_host[future]
                debug_print(f" Erro ao processar LUNs do host: {e}", 1)
                luns_info.append({
                    'host': safe_get_value(getattr(host, 'name', None), 'string'),
                    'luns_count': 0,
                    'luns': [],
                })
            _p_done += 1
            _progress_step("LUNs", _p_done, len(hosts_list), _p_start, _p_state)
    luns_info.sort(key=lambda x: str(x.get('host', '')))
    debug_print(f"\n Total de hosts com LUNs coletados: {len(luns_info)}", 1)
    return luns_info
