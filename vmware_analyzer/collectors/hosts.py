"""Coleta de hosts ESXi."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def _versao_esxi(summary):
    """Versao e build do ESXi (summary.config.product), ex.: '8.0.3, 25067014'."""
    try:
        config = getattr(summary, 'config', None) if summary else None
        product = getattr(config, 'product', None) if config else None
        partes = (str(getattr(product, 'version', '') or '').strip(),
                  str(getattr(product, 'build', '') or '').strip()) if product else ()
        return ', '.join(p for p in partes if p)
    except Exception:
        return ''


def _hardware_texto(summary, campo):
    """Texto de summary.hardware.<campo>: 'model' (ex.: 'PowerEdge R640') ou 'vendor' (ex.: 'Dell Inc.')."""
    try:
        hw = getattr(summary, 'hardware', None) if summary else None
        return str(getattr(hw, campo, '') or '').strip() if hw else ''
    except Exception:
        return ''


def processar_host_individual(host):
    try:
        host_name = safe_get_value(getattr(host, 'name', None), 'string')
        host_info = {
            'nome': host_name, 'esxi_version': '', 'vendor': '', 'model': '', 'cpu_model': 0, 'num_cpus': 0, 'cores_per_cpu': 0,
            'total_cores': 0, 'total_memory_gb': 0, 'cpu_usage_percent': 0,
            'memory_usage_percent': 0, 'vms_count': 0, 'vcpus_per_core': 0
        }
        hardware = getattr(host, 'hardware', None)
        if hardware and getattr(hardware, 'cpuInfo', None):
            cpu_info = hardware.cpuInfo
            if hasattr(cpu_info, 'numCpuPkgs'):
                host_info['num_cpus'] = safe_get_value(cpu_info.numCpuPkgs, 'number')
            elif getattr(hardware, 'cpuPkg', None):
                host_info['num_cpus'] = safe_get_value(len(hardware.cpuPkg), 'number')
            else:
                host_info['num_cpus'] = 1
            host_info['total_cores'] = safe_get_value(getattr(cpu_info, 'numCpuCores', 0), 'number')
            if host_info['num_cpus'] > 0:
                host_info['cores_per_cpu'] = host_info['total_cores'] // host_info['num_cpus']
        cpu_model = 0
        summary = getattr(host, 'summary', None)
        if summary and getattr(summary, 'hardware', None) and getattr(summary.hardware, 'cpuModel', None):
            cpu_model = safe_get_value(summary.hardware.cpuModel, 'string')
        elif hardware and getattr(hardware, 'cpuPkg', None):
            cpu_pkg = hardware.cpuPkg[0]
            if getattr(cpu_pkg, 'description', None):
                cpu_model = safe_get_value(cpu_pkg.description, 'string')
        host_info['cpu_model'] = cpu_model
        host_info['esxi_version'] = _versao_esxi(summary)
        host_info['vendor'] = _hardware_texto(summary, 'vendor')
        host_info['model'] = _hardware_texto(summary, 'model')
        total_memory_bytes = 0
        if hardware and getattr(hardware, 'memorySize', None):
            total_memory_bytes = safe_get_value(hardware.memorySize, 'number')
        elif summary and getattr(summary, 'hardware', None) and getattr(summary.hardware, 'memorySize', None):
            total_memory_bytes = safe_get_value(summary.hardware.memorySize, 'number')
        if total_memory_bytes > 0:
            host_info['total_memory_gb'] = round(total_memory_bytes / (1024 ** 3), 2)
        if summary and getattr(summary, 'quickStats', None):
            qs = summary.quickStats
            if getattr(qs, 'overallCpuUsage', None) and hardware and getattr(hardware, 'cpuInfo', None):
                cpu_mhz_used = safe_get_value(qs.overallCpuUsage, 'number')
                hz = safe_get_value(getattr(hardware.cpuInfo, 'hz', 0), 'number')
                cores = safe_get_value(getattr(hardware.cpuInfo, 'numCpuCores', 0), 'number')
                if hz > 0 and cores > 0:
                    cpu_mhz_total = (hz / 1_000_000) * cores
                    if cpu_mhz_total > 0:
                        host_info['cpu_usage_percent'] = round((cpu_mhz_used / cpu_mhz_total) * 100, 1)
            if getattr(qs, 'overallMemoryUsage', None) and host_info['total_memory_gb'] > 0:
                mem_used_mb = safe_get_value(qs.overallMemoryUsage, 'number')
                total_mem_mb = host_info['total_memory_gb'] * 1024
                if total_mem_mb > 0:
                    host_info['memory_usage_percent'] = round((mem_used_mb / total_mem_mb) * 100, 1)
        vms_count = 0
        total_vcpus = 0
        for vm in getattr(host, 'vm', []) or []:
            try:
                vms_count += 1
                cfg = getattr(vm, 'config', None)
                hw = getattr(cfg, 'hardware', None) if cfg else None
                total_vcpus += safe_get_value(getattr(hw, 'numCPU', 0), 'number') if hw else 0
            except Exception:
                continue
        host_info['vms_count'] = vms_count
        host_info['vcpus_per_core'] = round(total_vcpus / host_info['total_cores'], 2) if host_info['total_cores'] > 0 else 0
        return host_info
    except Exception as e:
        debug_print(f" Erro ao processar host: {e}", 1)
        return {
            'nome': safe_get_value(getattr(host, 'name', None), 'string'),
            'esxi_version': '', 'vendor': '', 'model': '', 'cpu_model': 0, 'num_cpus': 0, 'cores_per_cpu': 0, 'total_cores': 0,
            'total_memory_gb': 0, 'cpu_usage_percent': 0, 'memory_usage_percent': 0,
            'vms_count': 0, 'vcpus_per_core': 0
        }


def obter_hosts_detalhes_paralelo(hosts_list):
    hosts_info = []
    if not hosts_list:
        debug_print(" Nenhum host para processar", 1)
        return hosts_info
    debug_print(f"\n Processando {len(hosts_list)} hosts em paralelo...", 1)
    num_workers = _calc_workers(len(hosts_list), 20, "VMWARE_ANALYZER_WORKERS_HOSTS")
    debug_print(f" Usando {num_workers} threads paralelas (hosts)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_host = {executor.submit(processar_host_individual, host): host for host in hosts_list}
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_host):
            try:
                result = future.result()
                if result:
                    hosts_info.append(result)
            except Exception as e:
                host = future_to_host[future]
                debug_print(f" Erro ao processar host: {e}", 1)
                hosts_info.append({
                    'nome': safe_get_value(getattr(host, 'name', None), 'string'),
                    'esxi_version': '', 'vendor': '', 'model': '', 'cpu_model': 0, 'num_cpus': 0, 'cores_per_cpu': 0, 'total_cores': 0,
                    'total_memory_gb': 0, 'cpu_usage_percent': 0, 'memory_usage_percent': 0,
                    'vms_count': 0, 'vcpus_per_core': 0
                })
            _p_done += 1
            _progress_step("Hosts", _p_done, len(hosts_list), _p_start, _p_state)
    debug_print(f"\n Total de hosts coletados: {len(hosts_info)}", 1)
    return hosts_info
