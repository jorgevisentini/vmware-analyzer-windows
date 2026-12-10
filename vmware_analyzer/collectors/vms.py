"""Coleta de VMs."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from pyVmomi import vim

from .devices import _build_disk_usage_by_key, _build_guest_net_by_key, _extrair_info_cdrom, _extrair_info_controladora, _extrair_info_disco, _extrair_info_nic, _rotulo_controlador_disco
from .perf import (_build_counter_map, _get_realtime_20s_interval_id, _pick_counter_id, _query_perf_lote,
                   _query_vm_perf_last_sample)
from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def _format_uptime_seconds_to_hm(uptime_seconds):
    try:
        seconds = safe_get_value(uptime_seconds, 'number')
        if not seconds or seconds <= 0:
            return 0
        total_minutes = int(seconds // 60)
        hours = total_minutes // 60
        minutes = total_minutes % 60
        return f"{hours:02d}h {minutes:02d}m"
    except Exception:
        return 0


def processar_vm_individual(vm, perf_manager=None, interval_id=0, counter_index=None, host_name_by_moid=None,
                            with_devices=False, perf_cache=None):
    try:
        vm_name = safe_get_value(getattr(vm, 'name', None), 'string')
        vm_info = {
            'vm': vm_name, 'status': 0, 'uptime': 0, 'cpus': 0,
            'cpu_usage_mhz': 0, 'cpu_usage_percent': 0, 'memory_mb': 0,
            'memory_usage_mb': 0, 'memory_usage_percent': 0, 'nics': 0,
            'primary_ip': 0, 'disks': 0, 'total_disk_gb': 0, 'os_tools': "", 'host': "",
            'cdrom_devices': [], 'hard_disks': [], 'disk_controllers': [], 'network_adapters': [],
        }
        runtime = getattr(vm, 'runtime', None)
        power_state = getattr(runtime, 'powerState', None) if runtime else None
        if power_state is not None:
            ps = str(power_state)
            if '.' in ps:
                ps = ps.split('.')[-1]
            vm_info['status'] = safe_get_value(ps, 'string')
        if runtime is not None and host_name_by_moid:
            host_ref = getattr(runtime, 'host', None)
            moid = getattr(host_ref, '_moId', None) if host_ref is not None else None
            if moid:
                vm_info['host'] = host_name_by_moid.get(moid, "") or ""
        summary = getattr(vm, 'summary', None)
        quickStats = getattr(summary, 'quickStats', None) if summary else None
        uptime_seconds = getattr(quickStats, 'uptimeSeconds', None) if quickStats else None
        vm_info['uptime'] = _format_uptime_seconds_to_hm(uptime_seconds)
        guest = getattr(vm, 'guest', None)
        config = getattr(vm, 'config', None)
        hardware = getattr(config, 'hardware', None) if config else None
        if hardware:
            vm_info['cpus'] = safe_get_value(getattr(hardware, 'numCPU', 0), 'number')
            vm_info['memory_mb'] = safe_get_value(getattr(hardware, 'memoryMB', 0), 'number')
            devices = getattr(hardware, 'device', []) or []
            nics_count = disks_count = 0
            total_kb = 0
            cdrom_devices = []
            hard_disks = []
            disk_controllers = []
            network_adapters = []
            controllers_by_key = {}
            guest_net_by_key = _build_guest_net_by_key(guest) if with_devices else {}
            disk_usage_by_key = _build_disk_usage_by_key(vm) if with_devices else {}
            disk_controller_types = (
                vim.vm.device.VirtualSCSIController,
                vim.vm.device.VirtualSATAController,
                vim.vm.device.VirtualIDEController,
                vim.vm.device.VirtualNVMEController,
            )
            if with_devices:
                for dev in devices:
                    try:
                        if isinstance(dev, disk_controller_types):
                            _, node_prefix = _rotulo_controlador_disco(dev)
                            bus_number = safe_get_value(getattr(dev, 'busNumber', 0), 'number')
                            controllers_by_key[getattr(dev, 'key', None)] = {
                                'node_prefix': node_prefix, 'bus_number': bus_number,
                            }
                            disk_controllers.append(_extrair_info_controladora(dev))
                    except Exception:
                        continue
            for dev in devices:
                try:
                    if isinstance(dev, vim.vm.device.VirtualEthernetCard):
                        nics_count += 1
                        if with_devices:
                            network_adapters.append(_extrair_info_nic(dev, guest_net_by_key))
                    elif isinstance(dev, vim.vm.device.VirtualDisk):
                        disks_count += 1
                        cap_kb = safe_get_value(getattr(dev, 'capacityInKB', 0), 'number')
                        total_kb += cap_kb
                        if with_devices:
                            hard_disks.append(_extrair_info_disco(dev, controllers_by_key, disk_usage_by_key))
                    elif isinstance(dev, vim.vm.device.VirtualCdrom):
                        if with_devices:
                            cdrom_devices.append(_extrair_info_cdrom(dev))
                except Exception:
                    continue
            vm_info['nics'] = safe_get_value(nics_count, 'number')
            vm_info['disks'] = safe_get_value(disks_count, 'number')
            vm_info['total_disk_gb'] = round((total_kb / (1024 ** 2)), 2) if total_kb > 0 else 0
            vm_info['cdrom_devices'] = cdrom_devices
            vm_info['hard_disks'] = hard_disks
            vm_info['disk_controllers'] = disk_controllers
            vm_info['network_adapters'] = network_adapters
        ip = getattr(guest, 'ipAddress', None) if guest else None
        if ip:
            vm_info['primary_ip'] = safe_get_value(ip, 'string')
        os_tools = ""
        if guest:
            os_tools = getattr(guest, 'guestFullName', None) or ""
        vm_info['os_tools'] = os_tools if isinstance(os_tools, str) else ""
        cpu_mhz_cid = _pick_counter_id(counter_index, 'cpu.usagemhz', prefer_rollups=['latest', 'average'])
        cpu_pct_cid = _pick_counter_id(counter_index, 'cpu.usage', prefer_rollups=['latest', 'average'])
        mem_act_cid = _pick_counter_id(counter_index, 'mem.active', prefer_rollups=['latest', 'average'])
        mem_pct_cid = _pick_counter_id(counter_index, 'mem.usage', prefer_rollups=['latest', 'average'])
        cids = [cid for cid in [cpu_mhz_cid, cpu_pct_cid, mem_act_cid, mem_pct_cid] if cid]
        vm_moid = getattr(vm, '_moId', None)
        if perf_cache is not None and vm_moid in perf_cache:
            perf_vals = perf_cache[vm_moid]
        else:
            perf_vals = _query_vm_perf_last_sample(perf_manager, interval_id, vm, cids)
        if cpu_mhz_cid:
            vm_info['cpu_usage_mhz'] = safe_get_value(perf_vals.get(int(cpu_mhz_cid), 0), 'number')
        if cpu_pct_cid:
            raw = safe_get_value(perf_vals.get(int(cpu_pct_cid), 0), 'number')
            vm_info['cpu_usage_percent'] = round(raw / 100, 1) if raw else 0
        if mem_act_cid:
            raw_kb = safe_get_value(perf_vals.get(int(mem_act_cid), 0), 'number')
            vm_info['memory_usage_mb'] = round(raw_kb / 1024, 1) if raw_kb else 0
        if mem_pct_cid:
            raw = safe_get_value(perf_vals.get(int(mem_pct_cid), 0), 'number')
            vm_info['memory_usage_percent'] = round(raw / 100, 1) if raw else 0
        return vm_info
    except Exception as e:
        debug_print(f" Erro ao processar VM: {e}", 1)
        return {
            'vm': safe_get_value(getattr(vm, 'name', None), 'string'),
            'status': 0, 'uptime': 0, 'cpus': 0, 'cpu_usage_mhz': 0, 'cpu_usage_percent': 0,
            'memory_mb': 0, 'memory_usage_mb': 0, 'memory_usage_percent': 0, 'nics': 0,
            'primary_ip': 0, 'disks': 0, 'total_disk_gb': 0, 'os_tools': "", 'host': "",
            'cdrom_devices': [], 'hard_disks': [], 'disk_controllers': [], 'network_adapters': [],
        }


def _metricas_em_lote(vms_list, perf_manager, interval_id, counter_index):
    """Metricas de todas as VMs ligadas em poucas chamadas. VMs desligadas nao tem
    amostra em tempo real: entram vazias, sem consulta. Retorna None sem perf_manager."""
    if not perf_manager:
        return None
    cids = [cid for cid in (
        _pick_counter_id(counter_index, 'cpu.usagemhz', prefer_rollups=['latest', 'average']),
        _pick_counter_id(counter_index, 'cpu.usage', prefer_rollups=['latest', 'average']),
        _pick_counter_id(counter_index, 'mem.active', prefer_rollups=['latest', 'average']),
        _pick_counter_id(counter_index, 'mem.usage', prefer_rollups=['latest', 'average']),
    ) if cid]
    ligadas, cache = [], {}
    for vm in vms_list:
        try:
            estado = str(getattr(getattr(vm, 'runtime', None), 'powerState', '') or '').split('.')[-1]
        except Exception:
            estado = ''
        if estado == 'poweredOn':
            ligadas.append(vm)
        else:
            cache[getattr(vm, '_moId', None)] = {}
    cache.update(_query_perf_lote(perf_manager, interval_id, ligadas, cids))
    return cache


def obter_vms_detalhes_paralelo(vms_list, perf_manager=None, host_name_by_moid=None, with_devices=False):
    vms_info = []
    if not vms_list:
        debug_print(" Nenhuma VM para processar", 1)
        return vms_info
    interval_id = _get_realtime_20s_interval_id(perf_manager) if perf_manager else 20
    counter_index = _build_counter_map(perf_manager) if perf_manager else {'by_full': {}, 'by_group_name': {}}
    perf_cache = _metricas_em_lote(vms_list, perf_manager, interval_id, counter_index)
    debug_print(f"\n Processando {len(vms_list)} VMs em paralelo...", 1)
    num_workers = _calc_workers(len(vms_list), 30, "VMWARE_ANALYZER_WORKERS_VMS")
    debug_print(f" Usando {num_workers} threads paralelas (VMs)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_vm = {
            executor.submit(processar_vm_individual, vm, perf_manager, interval_id, counter_index, host_name_by_moid,
                            with_devices, perf_cache): vm
            for vm in vms_list
        }
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_vm):
            try:
                result = future.result()
                if result:
                    vms_info.append(result)
            except Exception as e:
                vm = future_to_vm[future]
                debug_print(f" Erro ao processar VM: {e}", 1)
                vms_info.append({
                    'vm': safe_get_value(getattr(vm, 'name', None), 'string'),
                    'status': 0, 'uptime': 0, 'cpus': 0, 'cpu_usage_mhz': 0, 'cpu_usage_percent': 0,
                    'memory_mb': 0, 'memory_usage_mb': 0, 'memory_usage_percent': 0, 'nics': 0,
                    'primary_ip': 0, 'disks': 0, 'total_disk_gb': 0, 'os_tools': "", 'host': "",
                    'cdrom_devices': [], 'hard_disks': [], 'disk_controllers': [], 'network_adapters': [],
                })
            _p_done += 1
            _progress_step("VMs", _p_done, len(vms_list), _p_start, _p_state)

    def _status_order(x):
        s = str(x.get('status', '')).strip().lower()
        if s == 'poweredon':
            return 0
        if s == 'poweredoff':
            return 1
        return 2

    vms_info.sort(key=_status_order)
    debug_print(f"\n Total de VMs coletadas: {len(vms_info)}", 1)
    return vms_info
