"""Coleta de clusters: capacidade, HA/DRS/EVC, VM/Host Groups e Rules."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from time import perf_counter

from pyVmomi import vim

from ..inventory import _resolve_dc_name, nome_objeto
from ..log import debug_print
from ..util import _calc_workers, _progress_step, safe_get_value


def processar_cluster_individual(cluster):
    try:
        cluster_name = safe_get_value(getattr(cluster, 'name', None), 'string')
        hosts_in_cluster = list(getattr(cluster, 'host', []) or [])
        hosts_count = len(hosts_in_cluster)
        cpu_cores = cpu_threads = 0
        mem_total_bytes = cpu_used_mhz_sum = cpu_total_mhz_sum = mem_used_mb_sum = mem_total_mb_sum = 0
        dr_hosts = []
        for h in hosts_in_cluster:
            try:
                hardware = getattr(h, 'hardware', None)
                summary = getattr(h, 'summary', None)
                host_mem_bytes = 0
                host_used_mb = 0
                if hardware and getattr(hardware, 'cpuInfo', None):
                    ci = hardware.cpuInfo
                    cpu_cores += safe_get_value(getattr(ci, 'numCpuCores', 0), 'number')
                    cpu_threads += safe_get_value(getattr(ci, 'numCpuThreads', 0), 'number')
                    hz = safe_get_value(getattr(ci, 'hz', 0), 'number')
                    cores = safe_get_value(getattr(ci, 'numCpuCores', 0), 'number')
                    if hz > 0 and cores > 0:
                        cpu_total_mhz_sum += (hz / 1_000_000) * cores
                if hardware and getattr(hardware, 'memorySize', None):
                    host_mem_bytes = safe_get_value(hardware.memorySize, 'number')
                    mem_total_bytes += host_mem_bytes
                if summary and getattr(summary, 'quickStats', None):
                    qs = summary.quickStats
                    cpu_used_mhz_sum += safe_get_value(getattr(qs, 'overallCpuUsage', 0), 'number')
                    host_used_mb = safe_get_value(getattr(qs, 'overallMemoryUsage', 0), 'number')
                    mem_used_mb_sum += host_used_mb
                hrun = getattr(h, 'runtime', None)
                hconn = getattr(hrun, 'connectionState', None) if hrun else None
                conn_state = str(hconn).split('.')[-1] if hconn is not None else ''
                dr_hosts.append({
                    'name': safe_get_value(getattr(h, 'name', None), 'string'),
                    'total_ram_gb': round(host_mem_bytes / (1024 ** 3), 2) if host_mem_bytes > 0 else 0,
                    'used_ram_gb': round(host_used_mb / 1024, 2) if host_used_mb > 0 else 0,
                    'conn_state': conn_state,
                    'vms': []
                })
            except Exception:
                continue
        if mem_total_bytes > 0:
            mem_total_mb_sum = mem_total_bytes / (1024 * 1024)
        mem_total_gb = round(mem_total_bytes / (1024 ** 3), 2) if mem_total_bytes > 0 else 0
        cpu_usage_percent = round((cpu_used_mhz_sum / cpu_total_mhz_sum) * 100, 1) if cpu_total_mhz_sum > 0 else 0
        memory_usage_percent = round((mem_used_mb_sum / mem_total_mb_sum) * 100, 1) if mem_total_mb_sum > 0 else 0
        ds_refs = []
        try:
            for d in (getattr(cluster, 'datastore', []) or []):
                mid = getattr(d, '_moId', None)
                if mid:
                    ds_refs.append(mid)
        except Exception:
            ds_refs = []
        return {
            'cluster': cluster_name, 'datacenter': _resolve_dc_name(cluster),
            'hosts': safe_get_value(hosts_count, 'number'),
            'vms': 0, 'cpu_cores': safe_get_value(cpu_cores, 'number'),
            'cpu_threads': safe_get_value(cpu_threads, 'number'), 'total_memory_gb': safe_get_value(mem_total_gb, 'number'),
            'cpu_usage_percent': safe_get_value(cpu_usage_percent, 'number'),
            'memory_usage_percent': safe_get_value(memory_usage_percent, 'number'),
            'vcpu_x_core': 0,
            'alloc_vcpus': 0,
            'alloc_vram_gb': 0,
            'ds_refs': ds_refs,
            'dr_hosts': dr_hosts
        }
    except Exception as e:
        debug_print(f" Erro ao processar cluster: {e}", 1)
        return {
            'cluster': safe_get_value(getattr(cluster, 'name', None), 'string'),
            'hosts': 0, 'vms': 0, 'cpu_cores': 0, 'cpu_threads': 0, 'total_memory_gb': 0,
            'cpu_usage_percent': 0, 'memory_usage_percent': 0, 'vcpu_x_core': 0,
            'alloc_vcpus': 0, 'alloc_vram_gb': 0
        }


def obter_clusters_detalhes_paralelo(clusters_list):
    clusters_info = []
    if not clusters_list:
        debug_print(" Nenhum cluster para processar", 1)
        return clusters_info
    debug_print(f"\n Processando {len(clusters_list)} clusters em paralelo...", 1)
    num_workers = _calc_workers(len(clusters_list), 20, "VMWARE_ANALYZER_WORKERS_CLUSTERS")
    debug_print(f" Usando {num_workers} threads paralelas (clusters)", 2)
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        future_to_cluster = {executor.submit(processar_cluster_individual, c): c for c in clusters_list}
        _p_start, _p_done, _p_state = perf_counter(), 0, {}
        for future in as_completed(future_to_cluster):
            try:
                result = future.result()
                if result:
                    clusters_info.append(result)
            except Exception as e:
                c = future_to_cluster[future]
                debug_print(f" Erro ao processar cluster: {e}", 1)
                clusters_info.append({
                    'cluster': safe_get_value(getattr(c, 'name', None), 'string'),
                    'hosts': 0, 'vms': 0, 'cpu_cores': 0, 'cpu_threads': 0, 'total_memory_gb': 0,
                    'cpu_usage_percent': 0, 'memory_usage_percent': 0, 'vcpu_x_core': 0,
                    'alloc_vcpus': 0, 'alloc_vram_gb': 0
                })
            _p_done += 1
            _progress_step("Clusters", _p_done, len(clusters_list), _p_start, _p_state)
    clusters_info.sort(key=lambda x: safe_get_value(x.get('cpu_usage_percent', 0), 'number'), reverse=True)
    debug_print(f"\n Total de clusters coletados: {len(clusters_info)}", 1)
    return clusters_info


def obter_cluster_ha_drs_evc(clusters_list):
    """Coleta config de HA (vSphere Availability), DRS, EVC Mode e DRS Score por cluster.

    Campos VMware API usados:
      - cluster.configurationEx.dasConfig  (vim.cluster.DasConfigInfo)
          .enabled, .admissionControlEnabled, .admissionControlPolicy,
          .hostMonitoring, .vmMonitoring
      - cluster.configurationEx.drsConfig  (vim.cluster.DrsConfigInfo)
          .enabled, .defaultVmBehavior
      - cluster.summary.currentEVCModeKey  (string, vazio se EVC desabilitado)
      - cluster.summary.drsScore e cluster.summary.numVmsPerDrsScoreBucket
          (SummaryEx, vSphere 7+; ja calculado pelo vCenter, sem processamento local)
      - cluster.drsRecommendation / cluster.drsFault (contagem direta das listas)
    """
    info = []
    if not clusters_list:
        return info

    for cluster in clusters_list:
        try:
            name = safe_get_value(getattr(cluster, 'name', None), 'string')
            config_ex = getattr(cluster, 'configurationEx', None)

            das_config = getattr(config_ex, 'dasConfig', None) if config_ex else None
            ha_enabled = bool(getattr(das_config, 'enabled', False)) if das_config else False

            host_monitoring_raw = getattr(das_config, 'hostMonitoring', None) if das_config else None
            host_monitoring = str(host_monitoring_raw).split('.')[-1] if host_monitoring_raw else ''

            vm_monitoring_raw = getattr(das_config, 'vmMonitoring', None) if das_config else None
            vm_monitoring = str(vm_monitoring_raw).split('.')[-1] if vm_monitoring_raw else ''

            admission_enabled = bool(getattr(das_config, 'admissionControlEnabled', False)) if das_config else False

            drs_config = getattr(config_ex, 'drsConfig', None) if config_ex else None
            drs_enabled = bool(getattr(drs_config, 'enabled', False)) if drs_config else False
            drs_behavior_raw = getattr(drs_config, 'defaultVmBehavior', None) if drs_config else None
            drs_behavior = str(drs_behavior_raw).split('.')[-1] if drs_behavior_raw else ''

            summary = getattr(cluster, 'summary', None)
            evc_mode = safe_get_value(getattr(summary, 'currentEVCModeKey', None), 'string') if summary else ''

            drs_score_raw = getattr(summary, 'drsScore', None) if summary else None
            drs_score = safe_get_value(drs_score_raw, 'number') if drs_score_raw is not None else None

            buckets_raw = getattr(summary, 'numVmsPerDrsScoreBucket', None) if summary else None
            drs_score_buckets = list(buckets_raw) if buckets_raw else [0, 0, 0, 0, 0]

            drs_recommendations_count = len(getattr(cluster, 'drsRecommendation', []) or [])
            drs_faults_count = len(getattr(cluster, 'drsFault', []) or [])

            info.append({
                'cluster': name,
                'ha_enabled': ha_enabled,
                'ha_host_monitoring': host_monitoring,
                'ha_vm_monitoring': vm_monitoring,
                'ha_admission_control_enabled': admission_enabled,
                'drs_enabled': drs_enabled,
                'drs_behavior': drs_behavior,
                'evc_mode': evc_mode or '',
                'drs_score': drs_score,
                'drs_score_buckets': drs_score_buckets,
                'drs_recommendations_count': drs_recommendations_count,
                'drs_faults_count': drs_faults_count,
            })
        except Exception as e:
            debug_print(f" Erro ao processar HA/DRS/EVC do cluster: {e}", 1)
            info.append({
                'cluster': safe_get_value(getattr(cluster, 'name', None), 'string'),
                'ha_enabled': False, 'ha_host_monitoring': '', 'ha_vm_monitoring': '',
                'ha_admission_control_enabled': False,
                'drs_enabled': False, 'drs_behavior': '', 'evc_mode': '',
                'drs_score': None, 'drs_score_buckets': [0, 0, 0, 0, 0],
                'drs_recommendations_count': 0, 'drs_faults_count': 0,
            })

    debug_print(f"\n Total de clusters com HA/DRS/EVC coletados: {len(info)}", 1)
    return info


def obter_vmhost_groups(clusters_list):
    groups_info = []
    if not clusters_list:
        debug_print(" Nenhum cluster para processar VM/Host Groups", 1)
        return groups_info
    debug_print(f"\n Processando VM/Host Groups de {len(clusters_list)} clusters...", 1)
    for cluster in clusters_list:
        try:
            cluster_name = safe_get_value(getattr(cluster, 'name', None), 'string')
            config_ex = getattr(cluster, 'configurationEx', None)
            if config_ex is None:
                continue
            groups = getattr(config_ex, 'group', []) or []
            for group in groups:
                try:
                    group_name = safe_get_value(getattr(group, 'name', None), 'string')
                    members = []
                    if isinstance(group, vim.cluster.HostGroup):
                        group_type = 'Host Group'
                        for host in (getattr(group, 'host', []) or []):
                            try:
                                members.append(nome_objeto(host))
                            except Exception:
                                continue
                    elif isinstance(group, vim.cluster.VmGroup):
                        group_type = 'VM Group'
                        for vm in (getattr(group, 'vm', []) or []):
                            try:
                                members.append(nome_objeto(vm))
                            except Exception:
                                continue
                    else:
                        group_type = safe_get_value(type(group).__name__, 'string')
                    groups_info.append({
                        'name': group_name,
                        'type': group_type,
                        'cluster': cluster_name,
                        'members': members,
                    })
                except Exception as e:
                    debug_print(f" Erro ao processar grupo: {e}", 1)
                    continue
        except Exception as e:
            debug_print(f" Erro ao processar cluster para groups: {e}", 1)
            continue
    groups_info.sort(key=lambda x: (str(x.get('cluster', '')), str(x.get('type', '')), str(x.get('name', ''))))
    debug_print(f"\n Total de VM/Host Groups coletados: {len(groups_info)}", 1)
    return groups_info


def _get_rule_type(rule):
    try:
        if isinstance(rule, vim.cluster.VmHostRuleInfo):
            return 'VM/Host Rule'
        if isinstance(rule, vim.cluster.AffinityRuleSpec):
            return 'VM Affinity Rule'
        if isinstance(rule, vim.cluster.AntiAffinityRuleSpec):
            return 'VM Anti-Affinity Rule'
        if isinstance(rule, vim.cluster.DependencyRuleInfo):
            return 'VM Dependency Rule'
        return safe_get_value(type(rule).__name__, 'string')
    except Exception:
        return ''


def _get_group_members(config_ex, group_name):
    try:
        groups = getattr(config_ex, 'group', []) or []
        for group in groups:
            try:
                gname = safe_get_value(getattr(group, 'name', None), 'string')
                if gname != group_name:
                    continue
                members = []
                if isinstance(group, vim.cluster.HostGroup):
                    for host in (getattr(group, 'host', []) or []):
                        try:
                            members.append(nome_objeto(host))
                        except Exception:
                            continue
                elif isinstance(group, vim.cluster.VmGroup):
                    for vm in (getattr(group, 'vm', []) or []):
                        try:
                            members.append(nome_objeto(vm))
                        except Exception:
                            continue
                return members
            except Exception:
                continue
    except Exception:
        pass
    return []


def obter_vmhost_rules(clusters_list):
    rules_info = []
    if not clusters_list:
        debug_print(" Nenhum cluster para processar VM/Host Rules", 1)
        return rules_info
    debug_print(f"\n Processando VM/Host Rules de {len(clusters_list)} clusters...", 1)
    for cluster in clusters_list:
        try:
            cluster_name = safe_get_value(getattr(cluster, 'name', None), 'string')
            config_ex = getattr(cluster, 'configurationEx', None)
            if config_ex is None:
                continue
            rules = getattr(config_ex, 'rule', []) or []
            for rule in rules:
                try:
                    rule_name = safe_get_value(getattr(rule, 'name', None), 'string')
                    rule_type = _get_rule_type(rule)
                    enabled = getattr(rule, 'enabled', None)
                    enabled_str = 'Yes' if enabled else 'No'
                    in_compliance = getattr(rule, 'inCompliance', None)
                    conflicts_val = 0 if (in_compliance is None or in_compliance) else 1
                    if getattr(rule, 'userCreated', None) is True:
                        defined_by = 'User'
                    elif getattr(rule, 'userCreated', None) is False:
                        defined_by = 'System'
                    else:
                        defined_by = ''
                    vm_group_name = ''
                    host_group_name = ''
                    vm_group_members = []
                    host_group_members = []
                    if isinstance(rule, vim.cluster.VmHostRuleInfo):
                        vm_group_name = safe_get_value(getattr(rule, 'vmGroupName', None), 'string') or ''
                        host_group_name = safe_get_value(getattr(rule, 'affineHostGroupName', None), 'string') or ''
                        if not host_group_name:
                            host_group_name = safe_get_value(getattr(rule, 'antiAffineHostGroupName', None), 'string') or ''
                        if vm_group_name:
                            vm_group_members = _get_group_members(config_ex, vm_group_name)
                        if host_group_name:
                            host_group_members = _get_group_members(config_ex, host_group_name)
                    elif isinstance(rule, (vim.cluster.AffinityRuleSpec, vim.cluster.AntiAffinityRuleSpec)):
                        vm_group_name = 'Virtual Machines'
                        for vm_ref in (getattr(rule, 'vm', []) or []):
                            try:
                                vm_group_members.append(
                                    nome_objeto(vm_ref)
                                )
                            except Exception:
                                continue
                    rules_info.append({
                        'name': rule_name,
                        'type': rule_type,
                        'cluster': cluster_name,
                        'enabled': enabled_str,
                        'conflicts': conflicts_val,
                        'defined_by': defined_by,
                        'vm_group_name': vm_group_name,
                        'host_group_name': host_group_name,
                        'vm_group_members': vm_group_members,
                        'host_group_members': host_group_members,
                    })
                except Exception as e:
                    debug_print(f" Erro ao processar rule: {e}", 1)
                    continue
        except Exception as e:
            debug_print(f" Erro ao processar cluster para rules: {e}", 1)
            continue
    rules_info.sort(key=lambda x: (str(x.get('cluster', '')), str(x.get('name', ''))))
    debug_print(f"\n Total de VM/Host Rules coletadas: {len(rules_info)}", 1)
    return rules_info
