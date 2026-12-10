"""Snapshots das VMs, com tamanho calculado a partir do layoutEx."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def _build_layoutex_structures(vm):
    file_map = {}
    snap_info_by_mor = {}
    all_snap_file_keys = set()
    all_vm_disk_keys = set()
    current_snap_str = None
    try:
        layout_ex = getattr(vm, 'layoutEx', None)
        if layout_ex is None:
            return file_map, snap_info_by_mor, all_snap_file_keys, all_vm_disk_keys, current_snap_str
        for f in (getattr(layout_ex, 'file', []) or []):
            try:
                file_map[int(getattr(f, 'key', -1))] = f
            except Exception:
                continue
        snap_root = getattr(vm, 'snapshot', None)
        current_mor = getattr(snap_root, 'currentSnapshot', None) if snap_root else None
        current_snap_str = str(current_mor) if current_mor is not None else None
        for sl in (getattr(layout_ex, 'snapshot', []) or []):
            try:
                mor = getattr(sl, 'key', None)
                data_key = int(getattr(sl, 'dataKey', -1))
                memory_key = int(getattr(sl, 'memoryKey', -1))
                disk_keys = []
                for disk_layout in (getattr(sl, 'disk', []) or []):
                    for chain in (getattr(disk_layout, 'chain', []) or []):
                        for fk in (getattr(chain, 'fileKey', []) or []):
                            try:
                                k = int(fk)
                                disk_keys.append(k)
                                all_snap_file_keys.add(k)
                            except Exception:
                                continue
                snap_info_by_mor[str(mor)] = {
                    'disk_keys': disk_keys,
                    'data_key': data_key,
                    'memory_key': memory_key,
                }
            except Exception:
                continue
        for disk_layout in (getattr(layout_ex, 'disk', []) or []):
            for chain in (getattr(disk_layout, 'chain', []) or []):
                for fk in (getattr(chain, 'fileKey', []) or []):
                    try:
                        all_vm_disk_keys.add(int(fk))
                    except Exception:
                        continue
    except Exception as e:
        debug_print(f" Erro em _build_layoutex_structures: {e}", 2)
    return file_map, snap_info_by_mor, all_snap_file_keys, all_vm_disk_keys, current_snap_str


def _calc_snapshot_size_bytes(mor_str, snap_info_by_mor, file_map,
                               all_vm_disk_keys, current_snap_str, child_mor_strs=()):
    """Tamanho de um snapshot: arquivos .vmsn/.vmem + deltas criados a partir dele.

    layoutEx.snapshot[].disk[].chain e a cadeia do disco no momento do snapshot (do
    disco base ao delta mais recente). O delta criado ao tirar o snapshot S aparece
    na cadeia dos filhos de S ou, se S for o snapshot atual, na cadeia atual da VM
    (layoutEx.disk). A cadeia do proprio S (que inclui o disco base) nao conta.
    """
    total = 0
    info = snap_info_by_mor.get(mor_str)
    if info is None:
        return 0
    my_chain = set(info['disk_keys'])
    my_keys = set()
    for child in (child_mor_strs or ()):
        child_info = snap_info_by_mor.get(child)
        if child_info is not None:
            my_keys |= set(child_info['disk_keys']) - my_chain
    if current_snap_str is not None and mor_str == current_snap_str:
        my_keys |= set(all_vm_disk_keys) - my_chain
    for fk in my_keys:
        if fk in file_map:
            sz = safe_get_value(getattr(file_map[fk], 'size', 0), 'number')
            if sz and sz > 0:
                total += sz
    dk = info['data_key']
    if dk not in (-1, 0) and dk in file_map:
        sz = safe_get_value(getattr(file_map[dk], 'size', 0), 'number')
        if sz and sz > 0:
            total += sz
    mk = info['memory_key']
    if mk not in (-1, 0) and mk in file_map:
        sz = safe_get_value(getattr(file_map[mk], 'size', 0), 'number')
        if sz and sz > 0:
            total += sz
    return total


def _coletar_snapshots_arvore(snapshot_list, file_map, snap_info_by_mor,
                               all_snap_file_keys, all_vm_disk_keys,
                               current_snap_str, resultado,
                               parent_mor_str=None):
    for snap_tree in (snapshot_list or []):
        try:
            snap_mor = getattr(snap_tree, 'snapshot', None)
            mor_str = str(snap_mor) if snap_mor is not None else None
            name = safe_get_value(getattr(snap_tree, 'name', None), 'string') or ''
            description = str(getattr(snap_tree, 'description', '') or '').strip()
            quiesced = bool(getattr(snap_tree, 'quiesced', False))
            create_time = getattr(snap_tree, 'createTime', None)
            if create_time is not None:
                try:
                    timestamp_str = create_time.strftime('%d/%m/%Y %H:%M:%S')
                except Exception:
                    timestamp_str = str(create_time)
            else:
                timestamp_str = ''
            size_bytes = 0
            has_memory = False
            if mor_str and file_map:
                child_mor_strs = [str(getattr(c, 'snapshot', None))
                                  for c in (getattr(snap_tree, 'childSnapshotList', []) or [])]
                size_bytes = _calc_snapshot_size_bytes(
                    mor_str, snap_info_by_mor, file_map,
                    all_vm_disk_keys, current_snap_str, child_mor_strs
                )
                info = snap_info_by_mor.get(mor_str, {})
                mk = info.get('memory_key', -1)
                has_memory = mk not in (-1, 0) and mk in file_map
            size_gb = round(size_bytes / (1024 ** 3), 2) if size_bytes > 0 else 0
            resultado.append({
                'mor_str': mor_str,
                'name': name,
                'description': description,
                'timestamp': timestamp_str,
                'size_gb': size_gb,
                'memory_snapshot': 'Yes' if has_memory else 'No',
                'quiesce_guest_fs': 'Yes' if quiesced else 'No',
            })
        except Exception as e:
            debug_print(f" Erro ao coletar snapshot da arvore: {e}", 2)
        _coletar_snapshots_arvore(
            getattr(snap_tree, 'childSnapshotList', []) or [],
            file_map, snap_info_by_mor, all_snap_file_keys, all_vm_disk_keys,
            current_snap_str, resultado,
            parent_mor_str=str(getattr(snap_tree, 'snapshot', None))
        )


def processar_vm_snapshot_individual(vm):
    try:
        vm_name = safe_get_value(getattr(vm, 'name', None), 'string')
        snap_info_root = getattr(vm, 'snapshot', None)
        if snap_info_root is None:
            return None
        root_list = getattr(snap_info_root, 'rootSnapshotList', []) or []
        if not root_list:
            return None
        file_map, snap_info_by_mor, all_snap_file_keys, all_vm_disk_keys, current_snap_str = \
            _build_layoutex_structures(vm)
        snapshots_detalhes = []
        _coletar_snapshots_arvore(
            root_list, file_map, snap_info_by_mor, all_snap_file_keys,
            all_vm_disk_keys, current_snap_str, snapshots_detalhes,
            parent_mor_str=None
        )
        if not snapshots_detalhes:
            return None
        return {
            'vm': vm_name,
            'snapshots_count': len(snapshots_detalhes),
            'snapshots': snapshots_detalhes,
        }
    except Exception as e:
        debug_print(f" Erro ao processar snapshot da VM: {e}", 1)
        return None


def obter_snapshots_vms_paralelo(vms_list):
    snapshots_info = []
    if not vms_list:
        debug_print(" Nenhuma VM para processar snapshots", 1)
        return snapshots_info
    debug_print(f"\n Processando snapshots de {len(vms_list)} VMs em paralelo...", 1)
    num_workers = _calc_workers(len(vms_list), 30, "VMWARE_ANALYZER_WORKERS_SNAPSHOTS")
    debug_print(f" Usando {num_workers} threads paralelas (snapshots)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_vm = {
            executor.submit(processar_vm_snapshot_individual, vm): vm
            for vm in vms_list
        }
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_vm):
            try:
                result = future.result()
                if result is not None:
                    snapshots_info.append(result)
            except Exception as e:
                debug_print(f" Erro ao processar snapshot da VM: {e}", 1)
            _p_done += 1
            _progress_step("Snapshots", _p_done, len(vms_list), _p_start, _p_state)
    snapshots_info.sort(key=lambda x: x.get('snapshots_count', 0), reverse=True)
    debug_print(f"\n Total de VMs com snapshots: {len(snapshots_info)}", 1)
    return snapshots_info
