"""Dados derivados para as abas do dashboard: Dashboard, capacidade, desastre, topologia e DRS."""

from datetime import datetime

from . import __version__
from .util import safe_get_value


def _snapshot_age_days(timestamp_str):
    try:
        if not timestamp_str:
            return None
        dt = datetime.strptime(str(timestamp_str), '%d/%m/%Y %H:%M:%S')
        return max(0, (datetime.now() - dt).days)
    except Exception:
        return None


def _montar_payload_dashboard(clusters, hosts, vms, datastores, vcenter_host,
                             hosts_info, clusters_info, vms_info,
                             datastores_info, snapshots_info):
    def n(v):
        return safe_get_value(v, 'number')

    vms_on = vms_off = vms_other = 0
    alloc_vcpus = 0
    alloc_vram_gb = 0.0
    os_counter = {}
    for vm in (vms_info or []):
        status = str(vm.get('status', '')).strip().lower()
        if status == 'poweredon':
            vms_on += 1
        elif status == 'poweredoff':
            vms_off += 1
        else:
            vms_other += 1
        alloc_vcpus += n(vm.get('cpus', 0))
        alloc_vram_gb += n(vm.get('memory_mb', 0)) / 1024.0
        os_name = str(vm.get('os_tools') or '').strip() or 'Desconhecido'
        os_counter[os_name] = os_counter.get(os_name, 0) + 1

    phys_cores = 0
    phys_ram_gb = 0.0
    cpu_usages = []
    mem_usages = []
    hosts_cpu = []
    hosts_mem = []
    model_counter = {}
    for h in (hosts_info or []):
        model_name = str(h.get('model') or '').strip() or 'N\u00e3o informado'
        model_counter[model_name] = model_counter.get(model_name, 0) + 1
        phys_cores += n(h.get('total_cores', 0))
        phys_ram_gb += n(h.get('total_memory_gb', 0))
        cu = n(h.get('cpu_usage_percent', 0))
        mu = n(h.get('memory_usage_percent', 0))
        cpu_usages.append(cu)
        mem_usages.append(mu)
        hosts_cpu.append({'name': h.get('nome'), 'value': round(cu, 1)})
        hosts_mem.append({'name': h.get('nome'), 'value': round(mu, 1)})
    avg_cpu = round(sum(cpu_usages) / len(cpu_usages), 1) if cpu_usages else 0
    avg_mem = round(sum(mem_usages) / len(mem_usages), 1) if mem_usages else 0
    hosts_cpu = sorted(hosts_cpu, key=lambda x: x['value'], reverse=True)[:8]
    hosts_mem = sorted(hosts_mem, key=lambda x: x['value'], reverse=True)[:8]
    vcpu_core_ratio = round(alloc_vcpus / phys_cores, 2) if phys_cores > 0 else 0
    ram_overcommit = round(alloc_vram_gb / phys_ram_gb, 2) if phys_ram_gb > 0 else 0

    cluster_cpu = sorted(
        [{'name': c.get('cluster'), 'value': n(c.get('cpu_usage_percent', 0))} for c in (clusters_info or [])],
        key=lambda x: x['value'], reverse=True)[:10]
    cluster_mem = sorted(
        [{'name': c.get('cluster'), 'value': n(c.get('memory_usage_percent', 0))} for c in (clusters_info or [])],
        key=lambda x: x['value'], reverse=True)[:10]
    cluster_oc = sorted(
        [{'name': c.get('cluster'), 'value': n(c.get('vcpu_x_core', 0))} for c in (clusters_info or [])],
        key=lambda x: x['value'], reverse=True)[:10]

    cap_gb = used_gb = free_gb = prov_gb = 0.0
    ds_prov = []
    for d in (datastores_info or []):
        cap = n(d.get('total_capacity_gb', 0))
        free = n(d.get('free_space_gb', 0))
        prov = n(d.get('provisioned_space_gb', 0))
        used = max(0, cap - free)
        cap_gb += cap
        free_gb += free
        prov_gb += prov
        used_gb += used
        prov_pct = n(d.get('provisioned_space_percent', 0))
        used_pct = round((used / cap) * 100, 1) if cap > 0 else 0
        ds_prov.append({'name': d.get('datastore'), 'provisioned_pct': round(prov_pct, 1),
                        'used_pct': used_pct, 'capacity_gb': round(cap, 1)})
    used_pct_total = round((used_gb / cap_gb) * 100, 1) if cap_gb > 0 else 0
    prov_pct_total = round((prov_gb / cap_gb) * 100, 1) if cap_gb > 0 else 0
    top_ds = sorted(ds_prov, key=lambda x: x['provisioned_pct'], reverse=True)[:10]
    ds_high = sorted([d for d in ds_prov if d['provisioned_pct'] >= 90],
                     key=lambda x: x['provisioned_pct'], reverse=True)[:10]

    total_snaps = 0
    snap_size_gb = 0.0
    snap_vms = 0
    oldest_days = 0
    old_snaps = []
    top_snap_vms = []
    for v in (snapshots_info or []):
        cnt = n(v.get('snapshots_count', 0))
        if cnt > 0:
            snap_vms += 1
        total_snaps += cnt
        vm_size = 0.0
        for s in v.get('snapshots', []):
            sz = n(s.get('size_gb', 0))
            snap_size_gb += sz
            vm_size += sz
            age = _snapshot_age_days(s.get('timestamp'))
            if age is not None:
                if age > oldest_days:
                    oldest_days = age
                old_snaps.append({'vm': v.get('vm'), 'name': s.get('name'),
                                  'timestamp': s.get('timestamp'),
                                  'size_gb': round(sz, 2), 'age_days': age})
        top_snap_vms.append({'vm': v.get('vm'), 'count': int(cnt), 'size_gb': round(vm_size, 2)})
    top_snap_vms = sorted(top_snap_vms, key=lambda x: x['size_gb'], reverse=True)[:10]
    old_snaps = sorted(old_snaps, key=lambda x: x['age_days'], reverse=True)[:10]

    os_sorted = sorted(os_counter.items(), key=lambda kv: kv[1], reverse=True)
    os_dist = [{'name': k, 'value': val} for k, val in os_sorted[:8]]
    if len(os_sorted) > 8:
        os_dist.append({'name': 'Outros', 'value': sum(val for _, val in os_sorted[8:])})

    model_sorted = sorted(model_counter.items(), key=lambda kv: kv[1], reverse=True)
    host_models = [{'name': k, 'value': val} for k, val in model_sorted[:8]]
    if len(model_sorted) > 8:
        host_models.append({'name': 'Outros', 'value': sum(val for _, val in model_sorted[8:])})

    return {
        'generated_at': datetime.now().strftime('%d/%m/%Y - %H:%M:%S'),
        'version': __version__,
        'vcenter': vcenter_host or '',
        'totals': {
            'clusters': int(n(clusters)), 'hosts': int(n(hosts)),
            'vms': int(n(vms)), 'datastores': int(n(datastores)),
            'vms_on': vms_on, 'vms_off': vms_off, 'vms_other': vms_other,
            'total_snapshots': int(total_snaps), 'snapshot_vms': snap_vms,
            'snapshot_size_gb': round(snap_size_gb, 2),
            'oldest_snapshot_days': int(oldest_days),
        },
        'compute': {
            'phys_cores': int(phys_cores), 'alloc_vcpus': int(alloc_vcpus),
            'vcpu_core_ratio': vcpu_core_ratio, 'phys_ram_gb': round(phys_ram_gb, 1),
            'alloc_vram_gb': round(alloc_vram_gb, 1), 'ram_overcommit': ram_overcommit,
            'avg_cpu_usage': avg_cpu, 'avg_mem_usage': avg_mem,
        },
        'storage': {
            'capacity_gb': round(cap_gb, 1), 'used_gb': round(used_gb, 1),
            'free_gb': round(free_gb, 1), 'provisioned_gb': round(prov_gb, 1),
            'used_pct': used_pct_total, 'provisioned_pct': prov_pct_total,
        },
        'charts': {
            'vm_power': {'on': vms_on, 'off': vms_off, 'other': vms_other},
            'cluster_cpu': cluster_cpu, 'cluster_mem': cluster_mem,
            'cluster_overcommit': cluster_oc,
            'top_datastores_prov': top_ds, 'os_distribution': os_dist, 'host_models': host_models,
            'top_snapshot_vms': top_snap_vms,
        },
        'risks': {
            'datastores_high_prov': ds_high, 'old_snapshots': old_snaps,
            'hosts_high_cpu': hosts_cpu, 'hosts_high_mem': hosts_mem,
        },
    }


def _montar_capacity_payload(clusters_info, datastores_info, dashboard_payload):
    """Dados por cluster (capacidade fisica vs alocado + datastores do cluster) para o simulador de capacidade."""
    def n(v):
        return safe_get_value(v, 'number')
    ds_by_ref = {}
    for d in (datastores_info or []):
        ref = d.get('ref')
        if ref:
            ds_by_ref[ref] = d
    clusters = []
    for c in (clusters_info or []):
        cap = free = 0.0
        for ref in (c.get('ds_refs') or []):
            d = ds_by_ref.get(ref)
            if not d:
                continue
            cap += n(d.get('total_capacity_gb', 0))
            free += n(d.get('free_space_gb', 0))
        used = max(0.0, cap - free)
        clusters.append({
            'name': c.get('cluster') or 'Cluster',
            'cpu_cores': int(n(c.get('cpu_cores', 0))),
            'phys_ram_gb': round(n(c.get('total_memory_gb', 0)), 1),
            'alloc_vcpus': int(n(c.get('alloc_vcpus', 0))),
            'alloc_vram_gb': round(n(c.get('alloc_vram_gb', 0)), 1),
            'storage': {
                'capacity_gb': round(cap, 1),
                'used_gb': round(used, 1),
                'free_gb': round(free, 1),
            },
        })
    clusters.sort(key=lambda x: (x['name'] or '').lower())
    storage = (dashboard_payload or {}).get('storage', {}) or {}
    return {
        'clusters': clusters,
        'storage': {
            'capacity_gb': storage.get('capacity_gb', 0),
            'used_gb': storage.get('used_gb', 0),
            'free_gb': storage.get('free_gb', 0),
        },
        'thresholds': {'vcpu_per_core': 5, 'ram_overcommit': 1.0, 'storage_warn_pct': 85},
    }


def _enriquecer_clusters_com_vms(clusters_info, vms_info):
    """Preenche, a partir de vms_info (ja coletado), os agregados de VM por cluster
    (vms, alloc_vcpus, alloc_vram_gb, vcpu_x_core) e as VMs por host em dr_hosts,
    evitando reler config.hardware por VM durante a varredura de clusters."""
    if not clusters_info:
        return
    host_to_cluster = {}
    host_entry = {}
    acc = {}
    for c in clusters_info:
        acc[id(c)] = {'vms': 0, 'vcpus': 0, 'vram_mb': 0.0}
        for dh in (c.get('dr_hosts') or []):
            hn = dh.get('name')
            if not hn:
                continue
            dh['vms'] = []
            host_to_cluster[hn] = c
            host_entry[hn] = dh
    for vm in (vms_info or []):
        hn = vm.get('host') or ''
        if not hn:
            continue
        c = host_to_cluster.get(hn)
        if c is None:
            continue
        ram_mb = safe_get_value(vm.get('memory_mb', 0), 'number')
        cpus = int(safe_get_value(vm.get('cpus', 0), 'number'))
        a = acc[id(c)]
        a['vms'] += 1
        a['vcpus'] += cpus
        a['vram_mb'] += ram_mb
        dh = host_entry.get(hn)
        if dh is not None:
            dh['vms'].append({
                'name': vm.get('vm') or 'VM',
                'ram_gb': round(ram_mb / 1024, 2) if ram_mb else 0,
                'cpus': cpus,
                'power': vm.get('status') or ''
            })
    for c in clusters_info:
        a = acc[id(c)]
        cores = safe_get_value(c.get('cpu_cores', 0), 'number')
        c['vms'] = safe_get_value(a['vms'], 'number')
        c['alloc_vcpus'] = safe_get_value(a['vcpus'], 'number')
        c['alloc_vram_gb'] = safe_get_value(round(a['vram_mb'] / 1024, 2) if a['vram_mb'] else 0, 'number')
        c['vcpu_x_core'] = safe_get_value(round(a['vcpus'] / cores, 2) if cores else 0, 'number')


def _enriquecer_clusters_com_ha_drs_evc(clusters_info, ha_drs_info):
    """Mescla em clusters_info (por nome de cluster) os dados de HA/DRS/EVC/DRS Score
    coletados por obter_cluster_ha_drs_evc."""
    if not clusters_info or not ha_drs_info:
        return
    by_name = {str(x.get('cluster', '')): x for x in ha_drs_info}
    campos = (
        'ha_enabled', 'ha_host_monitoring', 'ha_vm_monitoring', 'ha_admission_control_enabled',
        'drs_enabled', 'drs_behavior', 'evc_mode',
        'drs_score', 'drs_score_buckets', 'drs_recommendations_count', 'drs_faults_count',
    )
    for c in clusters_info:
        src = by_name.get(str(c.get('cluster', '')))
        if not src:
            continue
        for campo in campos:
            c[campo] = src.get(campo)


def _montar_drs_score_payload(clusters_info):
    """Payload por cluster com HA/DRS/EVC e DRS Score (Cluster + buckets de VM),
    consumido pelo front-end (cards com gauge Chart.js) na aba Clusters."""
    def n(v):
        return safe_get_value(v, 'number')
    clusters = []
    for c in (clusters_info or []):
        clusters.append({
            'name': c.get('cluster') or 'Cluster',
            'ha_enabled': bool(c.get('ha_enabled')),
            'drs_enabled': bool(c.get('drs_enabled')),
            'drs_behavior': c.get('drs_behavior') or '',
            'evc_mode': c.get('evc_mode') or '',
            'drs_score': c.get('drs_score'),
            'drs_score_buckets': c.get('drs_score_buckets') or [0, 0, 0, 0, 0],
            'drs_recommendations_count': int(n(c.get('drs_recommendations_count', 0))),
            'drs_faults_count': int(n(c.get('drs_faults_count', 0))),
        })
    clusters.sort(key=lambda x: (x['name'] or '').lower())
    return {'clusters': clusters}


def _montar_disaster_payload(clusters_info):
    """Por cluster: hosts (RAM fisica/usada/livre) e suas VMs (RAM/vCPU/estado) para simular
    a falha de um host e o rebalanceamento das VMs nos hosts online, com base na RAM livre."""
    def n(v):
        return safe_get_value(v, 'number')
    clusters = []
    for c in (clusters_info or []):
        dr_hosts = c.get('dr_hosts') or []
        if not dr_hosts:
            continue
        hosts = []
        for h in dr_hosts:
            vms = []
            for vm in (h.get('vms') or []):
                vms.append({
                    'name': vm.get('name') or 'VM',
                    'ram_gb': round(n(vm.get('ram_gb', 0)), 2),
                    'cpus': int(n(vm.get('cpus', 0))),
                    'power': vm.get('power') or ''
                })
            total = round(n(h.get('total_ram_gb', 0)), 2)
            used = round(n(h.get('used_ram_gb', 0)), 2)
            hosts.append({
                'name': h.get('name') or 'Host',
                'total_ram_gb': total,
                'used_ram_gb': used,
                'free_ram_gb': round(max(0.0, total - used), 2),
                'conn_state': h.get('conn_state') or '',
                'vm_count': len(vms),
                'vms': vms
            })
        if not hosts:
            continue
        hosts.sort(key=lambda x: (x['name'] or '').lower())
        clusters.append({'name': c.get('cluster') or 'Cluster', 'hosts': hosts})
    clusters.sort(key=lambda x: (x['name'] or '').lower())
    return {'clusters': clusters}


def _montar_topology_payload(clusters_info, datastores_info, vds_info,
                             host_name_by_moid, vcenter_host, datacenters_count=0):
    """Monta nodes/edges da topologia vCenter -> Datacenter -> Cluster -> Hosts,
    com cross-links Host<->Datastore (mount) e Host<->vDS (uplink). As VMs sao
    agregadas como contagem nos hosts/clusters (nao viram nodes)."""
    def n(v):
        return safe_get_value(v, 'number')

    nodes = []
    edges = []
    node_ids = set()
    edge_seen = set()

    def add_node(nid, ntype, label, extra=None):
        if nid in node_ids:
            return
        node_ids.add(nid)
        d = {'id': nid, 'type': ntype, 'label': label}
        if extra:
            d.update(extra)
        nodes.append(d)

    def add_edge(src, dst, kind):
        if src not in node_ids or dst not in node_ids:
            return
        key = (src, dst, kind)
        if key in edge_seen:
            return
        edge_seen.add(key)
        edges.append({'source': src, 'target': dst, 'kind': kind})

    vc_label = vcenter_host or 'vCenter'
    add_node('vc', 'vcenter', vc_label)

    host_node_by_name = {}
    host_dc_by_name = {}
    host_count = 0

    for c in (clusters_info or []):
        cname = c.get('cluster') or 'Cluster'
        dcname = c.get('datacenter') or 'Datacenter'
        dc_id = 'dc:' + dcname
        cl_id = 'cl:' + cname
        add_node(dc_id, 'datacenter', dcname)
        add_edge('vc', dc_id, 'contains')
        add_node(cl_id, 'cluster', cname, {
            'dc': dcname,
            'hosts': int(n(c.get('hosts', 0))),
            'vms': int(n(c.get('vms', 0))),
        })
        add_edge(dc_id, cl_id, 'contains')
        for h in (c.get('dr_hosts') or []):
            hname = h.get('name') or 'Host'
            h_id = 'host:' + hname
            total = round(n(h.get('total_ram_gb', 0)), 2)
            used = round(n(h.get('used_ram_gb', 0)), 2)
            pct = round((used / total * 100), 1) if total > 0 else 0
            vms_list = h.get('vms') or []
            add_node(h_id, 'host', hname, {
                'dc': dcname, 'cluster': cname,
                'vms': len(vms_list),
                'ram_gb': total, 'ram_used_gb': used, 'ram_pct': pct,
                'conn': h.get('conn_state') or 'connected',
            })
            add_edge(cl_id, h_id, 'member')
            host_node_by_name[hname] = h_id
            host_dc_by_name[hname] = dcname
            host_count += 1

    cluster_by_dsref = {}
    for c in (clusters_info or []):
        cl_id = 'cl:' + (c.get('cluster') or 'Cluster')
        for ref in (c.get('ds_refs') or []):
            cluster_by_dsref.setdefault(ref, []).append(cl_id)

    for ds in (datastores_info or []):
        ref = ds.get('ref')
        if not ref:
            continue
        ds_id = 'ds:' + str(ref)
        connected_hosts = []
        for moid in (ds.get('host_refs') or []):
            hname = host_name_by_moid.get(moid) if host_name_by_moid else None
            if hname and hname in host_node_by_name:
                connected_hosts.append(hname)
        ds_dc = host_dc_by_name.get(connected_hosts[0], '') if connected_hosts else ''
        add_node(ds_id, 'datastore', ds.get('datastore') or 'Datastore', {
            'dc': ds_dc,
            'cap_gb': round(n(ds.get('total_capacity_gb', 0)), 2),
            'free_pct': round(n(ds.get('free_space_percent', 0)), 1),
            'vms': int(n(ds.get('vms', 0))),
        })
        if connected_hosts:
            for hname in connected_hosts:
                add_edge(host_node_by_name[hname], ds_id, 'mount')
        else:
            for cl_id in cluster_by_dsref.get(ref, []):
                add_edge(cl_id, ds_id, 'mount')

    for idx, vds in enumerate(vds_info or []):
        ref = vds.get('ref') or ('vds-' + str(idx))
        vds_id = 'vds:' + str(ref)
        connected_hosts = []
        for moid in (vds.get('host_refs') or []):
            hname = host_name_by_moid.get(moid) if host_name_by_moid else None
            if hname and hname in host_node_by_name:
                connected_hosts.append(hname)
        vds_dc = host_dc_by_name.get(connected_hosts[0], '') if connected_hosts else ''
        add_node(vds_id, 'vds', vds.get('name') or 'vDS', {
            'dc': vds_dc,
            'hosts': int(n(vds.get('hosts', 0))),
            'networks': int(n(vds.get('networks', 0))),
            'vms': int(n(vds.get('virtual_machines', 0))),
        })
        if connected_hosts:
            for hname in connected_hosts:
                add_edge(host_node_by_name[hname], vds_id, 'uplink')
        else:
            add_edge('vc', vds_id, 'uplink')

    stats = {
        'datacenters': int(datacenters_count or 0),
        'clusters': sum(1 for nd in nodes if nd['type'] == 'cluster'),
        'hosts': host_count,
        'datastores': sum(1 for nd in nodes if nd['type'] == 'datastore'),
        'vds': sum(1 for nd in nodes if nd['type'] == 'vds'),
    }
    return {'vcenter': vc_label, 'stats': stats, 'nodes': nodes, 'edges': edges}
