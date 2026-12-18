"""Geracao do HTML: templates, escape e tabelas."""

import html
import json
import os
import re
from datetime import datetime
from pathlib import Path

from . import __version__
from .log import debug_print
from .paths import REPORTS_DIR, TEMPLATES_DIR


_TOKEN_RE = re.compile(r'\{[a-z_]+\}|__[A-Z][A-Z_]*[A-Z]__')


def _preencher_tokens(template, valores):
    """Substitui tokens '{chave}' e '__CHAVE__' numa unica passada.

    O texto inserido nao e reprocessado: um valor que contenha '{vms}' ou
    '__DASHBOARD_DATA__' (ex.: o nome de uma VM) continua literal. Tokens sem valor
    ficam intactos, entao chaves de CSS/JS do template nao sao afetadas.
    """
    return _TOKEN_RE.sub(lambda m: str(valores[m.group(0)]) if m.group(0) in valores else m.group(0), template)


def render_template(template_path, context, extra_tokens=None):
    template = Path(template_path).read_text(encoding='utf-8')
    valores = {'{' + key + '}': value for key, value in context.items()}
    valores.update(extra_tokens or {})
    return _preencher_tokens(template, valores)


def _chartjs_tag():
    """Retorna a tag <script> do Chart.js: inline (vendorizado, offline) ou CDN como fallback."""
    vendor = TEMPLATES_DIR / 'vendor' / 'chart.umd.min.js'
    try:
        if vendor.is_file():
            return '<script>\n' + vendor.read_text(encoding='utf-8') + '\n</script>'
    except Exception as e:
        debug_print(f" Aviso: Chart.js vendorizado nao pode ser lido ({e}); usando CDN.", 1)
    return '<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>'


def _cytoscape_tag():
    """Retorna a tag <script> do Cytoscape.js: inline (vendorizado, offline) ou CDN como fallback."""
    vendor = TEMPLATES_DIR / 'vendor' / 'cytoscape.min.js'
    try:
        if vendor.is_file():
            return '<script>\n' + vendor.read_text(encoding='utf-8') + '\n</script>'
    except Exception as e:
        debug_print(f" Aviso: Cytoscape vendorizado nao pode ser lido ({e}); usando CDN.", 1)
    return '<script src="https://cdn.jsdelivr.net/npm/cytoscape@3.30.2/dist/cytoscape.min.js"></script>'


def _esc_html(value):
    """Escapa um valor para HTML: seguro em texto e em atributos entre aspas.

    Todo dado vindo do vCenter (inclusive o que o VMware Tools reporta de dentro
    da VM, como guestFullName e ipAddress) deve passar por aqui antes de entrar
    no HTML.
    """
    return html.escape(str(value if value is not None else ''), quote=True)


def _esc_txt(value):
    """Como _esc_html, mas exibe '-' para texto ausente (None, '' ou o 0 que a
    coleta usa como padrao quando a propriedade nao existe)."""
    if value is None or value == '' or value == 0:
        return '-'
    return _esc_html(value)


def _s(value):
    """Texto de uma celula, como o Python o exibiria (None vira vazio)."""
    return str(value if value is not None else '')


def _txt(value):
    """Como _s, mas '-' para texto ausente (None, '' ou o 0 que a coleta usa como padrao)."""
    if value is None or value == '' or value == 0:
        return '-'
    return str(value)


# =============================================================================
# Modelo das tabelas do dashboard
#
# O Python envia so o texto de cada celula (sem HTML) num JSON; o template monta
# as linhas em JS (funcoes _rows* no fim do template), escapando tudo. Cada linha
# e uma lista na ordem das colunas da tabela; os comentarios indicam os campos
# extras (booleanos e sub-tabelas) que o JS usa para pills e linhas expansiveis.
# =============================================================================

def _tabela_hosts(hosts_info):
    return [[_s(h['nome']), _txt(h.get('esxi_version')), _txt(h.get('vendor')), _txt(h.get('model')), _txt(h['cpu_model']), _s(h['num_cpus']), _s(h['cores_per_cpu']),
             _s(h['total_cores']), _s(h['total_memory_gb']), _s(h['cpu_usage_percent']),
             _s(h['memory_usage_percent']), _s(h['vms_count']), _s(h['vcpus_per_core'])]
            for h in (hosts_info or [])]


def _tabela_clusters(clusters_info):
    # 9 colunas de texto + [ha_enabled, drs_enabled, drs_behavior, evc_mode]
    return [[_s(c['cluster']), _s(c['hosts']), _s(c['vms']), _s(c['cpu_cores']), _s(c['cpu_threads']),
             _s(c['total_memory_gb']), _s(c['cpu_usage_percent']), _s(c['memory_usage_percent']),
             _s(c['vcpu_x_core']), bool(c.get('ha_enabled')), bool(c.get('drs_enabled')),
             _s(c.get('drs_behavior')), _s(c.get('evc_mode') or '')]
            for c in (clusters_info or [])]


def _dispositivos_vm(vm):
    """Sub-tabelas de dispositivos (--with-devices)."""
    def ips(nic):
        lista = nic.get('ip_addresses') or []
        return ', '.join(str(ip) for ip in lista) if lista else '-'
    return {
        # [label, conectado, tipo, iso]
        'cd': [[_s(cd.get('label', '')), bool(cd.get('connected')), _s(cd.get('backing_type', '')),
                _s(cd.get('iso_path') or '-')] for cd in (vm.get('cdrom_devices') or [])],
        # [label, provisionado, em uso, type, sharing, arquivo, modo, device node]
        'hd': [[_s(hd.get('label', '')), _s(hd.get('provisioned_gb', 0)), _s(hd.get('used_gb', 0)),
                _s(hd.get('type', '')), _s(hd.get('sharing', '')), _s(hd.get('disk_file') or '-'),
                _s(hd.get('disk_mode', '')), _s(hd.get('device_node', ''))] for hd in (vm.get('hard_disks') or [])],
        # [label, type, bus sharing]
        'ctrl': [[_s(ct.get('label', '')), _s(ct.get('type', '')), _s(ct.get('bus_sharing', ''))]
                 for ct in (vm.get('disk_controllers') or [])],
        # [label, conectado, port id, adapter type, mac, ips]
        'nic': [[_s(n.get('label', '')), bool(n.get('connected')), _s(n.get('port_id') or '-'),
                 _s(n.get('adapter_type', '')), _s(n.get('mac_address') or '-'), _s(ips(n))]
                for n in (vm.get('network_adapters') or [])],
    }


def _tabela_vms(vms_info, with_devices):
    linhas = []
    for vm in (vms_info or []):
        cds = vm.get('cdrom_devices', []) or []
        if not cds:
            cd_resumo = 0          # sem CD/DVD
        elif any(c.get('backing_type') == 'ISO' and c.get('connected') for c in cds):
            cd_resumo = 2          # ISO montada
        else:
            cd_resumo = 1          # sem ISO
        celulas = [_s(vm['vm']), _s(vm['status']), _s(vm['uptime']), _s(vm['cpus']), _s(vm['cpu_usage_mhz']),
                   _s(vm['cpu_usage_percent']), _s(vm['memory_mb']), _s(vm['memory_usage_mb']),
                   _s(vm['memory_usage_percent']), _s(vm['nics']), _txt(vm['primary_ip']), _s(vm['disks']),
                   _s(vm['total_disk_gb']), _txt(vm.get('os_tools', '') or ''), _txt(vm.get('host', '') or '')]
        linhas.append([celulas, cd_resumo, _dispositivos_vm(vm) if with_devices else None])
    return linhas


def _tabela_snapshots(snapshots_info):
    # [vm, quantidade, [[nome, descricao, data, tamanho, memoria, quiesce], ...]]
    return [[_s(v['vm']), _s(v['snapshots_count']),
             [[_s(x['name']), _s(x['description']), _s(x['timestamp']), _s(x['size_gb']),
               _s(x['memory_snapshot']), _s(x['quiesce_guest_fs'])] for x in v['snapshots']]]
            for v in (snapshots_info or [])]


def _tabela_grupos(groups_info):
    # [nome, tipo, cluster, [membros]]
    return [[_s(g['name']), _s(g['type']), _s(g['cluster']), [_s(m) for m in g['members']]]
            for g in (groups_info or [])]


def _tabela_regras(rules_info):
    # 6 colunas + [vm_group_name, host_group_name, [membros vm], [membros host]]
    return [[_s(r['name']), _s(r['type']), _s(r['cluster']), _s(r['enabled']), _s(r['conflicts']),
             _s(r['defined_by']), _s(r['vm_group_name']), _s(r['host_group_name']),
             [_s(m) for m in r['vm_group_members']], [_s(m) for m in r['host_group_members']]]
            for r in (rules_info or [])]


def _tabela_datastores(datastores_info):
    # 9 colunas + [capabilities (true/false/null) na ordem do JS, modo SIOC]
    linhas = []
    for d in (datastores_info or []):
        caps = d.get('capabilities', {}) or {}
        linhas.append([
            _s(d['datastore']), _s(d['total_capacity_gb']), _s(d['provisioned_space_gb']),
            _s(d['provisioned_space_percent']), _s(d['free_space_gb']), _s(d['free_space_percent']),
            _txt(d['file_system']), _s(d['vms']), _s(d['hosts']),
            [caps.get('thin_provisioning'), caps.get('sioc_status'), caps.get('sdrs_io_metrics'),
             caps.get('statistics_collection'), caps.get('clustered_vmdk')],
            _s(caps.get('sioc_mode') or '-'),
        ])
    return linhas


def _tabela_vds(vds_info):
    # 6 colunas + [uplinks_total, uplinks_connected, [port groups], [uplinks]]
    return [[_s(v['name']), _s(v['networks']), _s(v['hosts']), _s(v['virtual_machines']), _s(v['ports']),
             _s(v['uplinks']), v.get('uplinks_total', 0), v.get('uplinks_connected', 0),
             [[_s(pg['name']), _s(pg['vlan_id']), _s(pg['hosts']), _s(pg['virtual_machines']), _s(pg['num_ports']),
               _s(pg['used_ports']), _s(pg['port_allocation']), _s(pg['port_binding'])]
              for pg in v.get('port_groups', [])],
             [[_s(u.get('host', '')), _s(u.get('uplink', '')), _s(u.get('device', '')), bool(u.get('connected'))]
              for u in v.get('uplinks_detail', [])]]
            for v in (vds_info or [])]


def _tabela_luns(luns_info):
    # [host, quantidade, [[device, nome, tamanho, vendor, modelo, tipo, plugin, caminhos], ...]]
    return [[_s(h['host']), _s(h['luns_count']),
             [[_s(lun['device']), _s(lun['name']), _s(lun['size_gb']), _s(lun['vendor']), _s(lun['model']),
               _s(lun['drive_type']), _s(lun['multipath_plugin']), _s(lun['path_count'])] for lun in h['luns']]]
            for h in (luns_info or [])]


def _montar_tabelas(hosts_info, clusters_info, vms_info, snapshots_info, vmhost_groups_info,
                    vmhost_rules_info, datastores_info, vds_info, luns_info, with_devices):
    return {
        'with_devices': bool(with_devices),
        'hosts': _tabela_hosts(hosts_info),
        'clusters': _tabela_clusters(clusters_info),
        'vms': _tabela_vms(vms_info, with_devices),
        'snapshots': _tabela_snapshots(snapshots_info),
        'groups': _tabela_grupos(vmhost_groups_info),
        'rules': _tabela_regras(vmhost_rules_info),
        'datastores': _tabela_datastores(datastores_info),
        'vds': _tabela_vds(vds_info),
        'luns': _tabela_luns(luns_info),
    }


def gerar_html(clusters, hosts, vms, datastores, vcenter_host, vcenter_user,
               hosts_info, clusters_info, vms_info, datastores_info, snapshots_info,
               vmhost_groups_info, vmhost_rules_info, vds_info, luns_info,
               dashboard_payload=None, timeline_payload=None, capacity_payload=None,
               disaster_payload=None, topology_payload=None, drs_score_payload=None,
               hostnet_payload=None, hoststor_payload=None, with_devices=False):
    data_hora = datetime.now().strftime("%d/%m/%Y - %H:%M:%S")
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    nome_arquivo = REPORTS_DIR / f"vmware-analyzer_inventory_report_{timestamp}.html"
    total_snapshots = sum(v.get('snapshots_count', 0) for v in (snapshots_info or []))
    tabelas = _montar_tabelas(hosts_info, clusters_info, vms_info, snapshots_info, vmhost_groups_info,
                              vmhost_rules_info, datastores_info, vds_info, luns_info, with_devices)

    context = {
        'clusters': clusters, 'hosts': hosts, 'vms': vms, 'datastores': datastores,
        'total_snapshots': total_snapshots,
        'app_version': __version__,
        'vcenter_host': html.escape(str(vcenter_host or '')), 'vcenter_user': '', 'data_hora': data_hora,
    }

    def _json_token(payload, rotulo):
        if payload is None:
            return 'null'
        try:
            # '<' -> \u003c impede que um valor feche a tag <script> do template
            return json.dumps(payload, ensure_ascii=False).replace('<', '\\u003c')
        except Exception as e:
            debug_print(f" Aviso: dados de {rotulo} ignorados: {e}", 1)
            return 'null'

    data_tokens = {
        '__DASHBOARD_DATA__': _json_token(dashboard_payload, 'Dashboard'),
        '__TIMELINE_DATA__': _json_token(timeline_payload, 'timeline'),
        '__CAPACITY_DATA__': _json_token(capacity_payload, 'capacidade'),
        '__DISASTER_DATA__': _json_token(disaster_payload, 'disaster'),
        '__TOPOLOGY_DATA__': _json_token(topology_payload, 'topologia'),
        '__HOSTNET_DATA__': _json_token(hostnet_payload, 'rede dos hosts'),
        '__HOSTSTOR_DATA__': _json_token(hoststor_payload, 'storage dos hosts'),
        '__DRS_SCORE_DATA__': _json_token(drs_score_payload, 'DRS Score'),
        '__TABLES_DATA__': _json_token(tabelas, 'tabelas'),
        '__CHARTJS__': _chartjs_tag(),
        '__CYTOSCAPE__': _cytoscape_tag(),
    }

    template_path = (os.getenv('VMWARE_ANALYZER_TEMPLATE')
                     or str(TEMPLATES_DIR / 'vmware-analyzer_inventory_template.html'))
    html_content = render_template(template_path, context, data_tokens)

    Path(nome_arquivo).parent.mkdir(parents=True, exist_ok=True)
    with open(nome_arquivo, 'w', encoding='utf-8') as f:
        f.write(html_content)

    debug_print(f"\n Dashboard gerado com sucesso: {nome_arquivo}", 1)
    return str(nome_arquivo)
