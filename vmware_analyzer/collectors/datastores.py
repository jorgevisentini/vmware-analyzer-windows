"""Coleta de datastores e capabilities."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from pyVmomi import vim

from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def processar_datastore_individual(ds):
    try:
        ds_name = safe_get_value(getattr(ds, 'name', None), 'string')
        ds_info = {
            'datastore': ds_name, 'ref': getattr(ds, '_moId', None),
            'total_capacity_gb': 0, 'provisioned_space_gb': 0,
            'provisioned_space_percent': 0, 'free_space_gb': 0, 'free_space_percent': 0,
            'file_system': 0, 'vms': 0, 'hosts': 0
        }
        summary = getattr(ds, 'summary', None)
        if summary:
            capacity = safe_get_value(getattr(summary, 'capacity', 0), 'number')
            free_space = safe_get_value(getattr(summary, 'freeSpace', 0), 'number')
            if capacity > 0:
                ds_info['total_capacity_gb'] = round(capacity / (1024 ** 3), 2)
            if free_space > 0:
                ds_info['free_space_gb'] = round(free_space / (1024 ** 3), 2)
            if ds_info['total_capacity_gb'] > 0:
                ds_info['free_space_percent'] = round(
                    (ds_info['free_space_gb'] / ds_info['total_capacity_gb']) * 100, 1
                )
            ds_type = getattr(summary, 'type', None)
            if ds_type:
                ds_info['file_system'] = safe_get_value(ds_type, 'string')
        uncommitted = 0
        if summary and getattr(summary, 'uncommitted', None) is not None:
            uncommitted = safe_get_value(getattr(summary, 'uncommitted', 0), 'number')
        capacity_b = safe_get_value(getattr(summary, 'capacity', 0), 'number') if summary else 0
        free_b = safe_get_value(getattr(summary, 'freeSpace', 0), 'number') if summary else 0
        used_b = max(0, capacity_b - free_b) if capacity_b > 0 and free_b >= 0 else 0
        provisioned_b = used_b + (uncommitted if uncommitted else 0)
        ds_info['provisioned_space_gb'] = round(provisioned_b / (1024 ** 3), 2) if provisioned_b > 0 else 0
        ds_info['provisioned_space_percent'] = round(
            (ds_info['provisioned_space_gb'] / ds_info['total_capacity_gb']) * 100, 1
        ) if ds_info['total_capacity_gb'] > 0 else 0
        vms = getattr(ds, 'vm', []) or []
        ds_info['vms'] = safe_get_value(len(vms), 'number')
        hosts = getattr(ds, 'host', []) or []
        ds_info['hosts'] = safe_get_value(len(hosts), 'number')
        host_refs = []
        for hm in hosts:
            try:
                key = getattr(hm, 'key', None)
                mid = getattr(key, '_moId', None) if key is not None else getattr(hm, '_moId', None)
                if mid:
                    host_refs.append(mid)
            except Exception:
                continue
        ds_info['host_refs'] = host_refs
        ds_info['capabilities'] = _obter_capabilities_datastore(ds)
        return ds_info
    except Exception as e:
        debug_print(f" Erro ao processar datastore: {e}", 1)
        return {
            'datastore': safe_get_value(getattr(ds, 'name', None), 'string'),
            'total_capacity_gb': 0, 'provisioned_space_gb': 0, 'provisioned_space_percent': 0,
            'free_space_gb': 0, 'free_space_percent': 0, 'file_system': 0, 'vms': 0, 'hosts': 0,
            'capabilities': {},
        }


def _obter_capabilities_datastore(ds):
    """Coleta as informacoes exibidas em 'Datastore Capabilities' na UI do vSphere.

    Campos VMware API usados:
      - datastore.capability.perFileThinProvisioningSupported  (Thin Provisioning)
      - datastore.capability.clusteredVmdkSupported            (Clustered VMDK, suporte)
      - datastore.IsClusteredVmdkEnabled()                      (Clustered VMDK, habilitado)
      - datastore.iormConfiguration.enabled                     (Storage I/O Control, status)
      - datastore.iormConfiguration.congestionThresholdMode/
        percentOfPeakThroughput/congestionThreshold             (Mode)
      - datastore.iormConfiguration.statsCollectionEnabled      (Statistics Collection)
      - datastore.parent (vim.StoragePod).podStorageDrsEntry.
        storageDrsConfig.podConfig.ioLoadBalanceEnabled          (Storage DRS I/O Metrics)
    """
    caps = {
        'thin_provisioning': None,
        'sioc_status': None,
        'sioc_mode': None,
        'sdrs_io_metrics': None,
        'statistics_collection': None,
        'clustered_vmdk': None,
    }
    try:
        capability = getattr(ds, 'capability', None)
        if capability is not None:
            caps['thin_provisioning'] = bool(getattr(capability, 'perFileThinProvisioningSupported', False))
    except Exception:
        pass
    try:
        iorm = getattr(ds, 'iormConfiguration', None)
        if iorm is not None:
            caps['sioc_status'] = bool(getattr(iorm, 'enabled', False))
            caps['statistics_collection'] = bool(getattr(iorm, 'statsCollectionEnabled', False))
            threshold_mode = getattr(iorm, 'congestionThresholdMode', None)
            if threshold_mode == 'automatic':
                pct = getattr(iorm, 'percentOfPeakThroughput', None)
                caps['sioc_mode'] = f"{pct}% of peak throughput" if pct is not None else None
            elif threshold_mode == 'manual':
                thr = getattr(iorm, 'congestionThreshold', None)
                caps['sioc_mode'] = f"{thr} ms" if thr is not None else None
    except Exception:
        pass
    try:
        parent = getattr(ds, 'parent', None)
        if isinstance(parent, vim.StoragePod):
            entry = getattr(parent, 'podStorageDrsEntry', None)
            cfg = getattr(entry, 'storageDrsConfig', None) if entry is not None else None
            pod_cfg = getattr(cfg, 'podConfig', None) if cfg is not None else None
            if pod_cfg is not None:
                caps['sdrs_io_metrics'] = bool(getattr(pod_cfg, 'ioLoadBalanceEnabled', False))
    except Exception:
        pass
    try:
        capability = getattr(ds, 'capability', None)
        if capability is not None and getattr(capability, 'clusteredVmdkSupported', None) is False:
            caps['clustered_vmdk'] = False      # sem suporte: nao pode estar habilitado (evita 1 chamada)
        else:
            caps['clustered_vmdk'] = bool(ds.IsClusteredVmdkEnabled())
    except Exception:
        pass
    return caps


def obter_datastores_detalhes_paralelo(datastores_list):
    datastores_info = []
    if not datastores_list:
        debug_print(" Nenhum datastore para processar", 1)
        return datastores_info
    debug_print(f"\n Processando {len(datastores_list)} datastores em paralelo...", 1)
    num_workers = _calc_workers(len(datastores_list), 20, "VMWARE_ANALYZER_WORKERS_DATASTORES")
    debug_print(f" Usando {num_workers} threads paralelas (datastores)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_ds = {executor.submit(processar_datastore_individual, ds): ds for ds in datastores_list}
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_ds):
            try:
                result = future.result()
                if result:
                    datastores_info.append(result)
            except Exception as e:
                ds = future_to_ds[future]
                debug_print(f" Erro ao processar datastore: {e}", 1)
                datastores_info.append({
                    'datastore': safe_get_value(getattr(ds, 'name', None), 'string'),
                    'total_capacity_gb': 0, 'provisioned_space_gb': 0, 'provisioned_space_percent': 0,
                    'free_space_gb': 0, 'free_space_percent': 0, 'file_system': 0, 'vms': 0, 'hosts': 0,
                    'capabilities': {},
                })
            _p_done += 1
            _progress_step("Datastores", _p_done, len(datastores_list), _p_start, _p_state)
    datastores_info.sort(
        key=lambda x: safe_get_value(x.get('provisioned_space_percent', 0), 'number'), reverse=True
    )
    debug_print(f"\n Total de datastores coletados: {len(datastores_info)}", 1)
    return datastores_info
