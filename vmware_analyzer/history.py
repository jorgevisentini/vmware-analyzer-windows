"""Historico de execucoes (um JSON por execucao) e dados da timeline."""

import json
from datetime import datetime

from . import __version__
from .log import debug_print
from .paths import _resolver_caminho


def _history_dir():
    return _resolver_caminho('reports/history')


def _montar_registro_historico(payload_dashboard):
    """Extrai um resumo compacto (1 registro) do payload do Dashboard para o historico."""
    t = payload_dashboard.get('totals', {})
    c = payload_dashboard.get('compute', {})
    s = payload_dashboard.get('storage', {})
    agora = datetime.now()
    return {
        'run_ts': agora.strftime('%Y-%m-%dT%H:%M:%S'),
        'run_label': agora.strftime('%d/%m/%Y %H:%M'),
        'version': payload_dashboard.get('version', __version__),
        'clusters': t.get('clusters', 0), 'hosts': t.get('hosts', 0),
        'vms': t.get('vms', 0), 'vms_on': t.get('vms_on', 0), 'vms_off': t.get('vms_off', 0),
        'datastores': t.get('datastores', 0),
        'total_snapshots': t.get('total_snapshots', 0),
        'snapshot_vms': t.get('snapshot_vms', 0),
        'snapshot_size_gb': t.get('snapshot_size_gb', 0),
        'oldest_snapshot_days': t.get('oldest_snapshot_days', 0),
        'phys_cores': c.get('phys_cores', 0), 'alloc_vcpus': c.get('alloc_vcpus', 0),
        'vcpu_core_ratio': c.get('vcpu_core_ratio', 0),
        'phys_ram_gb': c.get('phys_ram_gb', 0), 'alloc_vram_gb': c.get('alloc_vram_gb', 0),
        'ram_overcommit': c.get('ram_overcommit', 0),
        'avg_cpu_usage': c.get('avg_cpu_usage', 0), 'avg_mem_usage': c.get('avg_mem_usage', 0),
        'capacity_gb': s.get('capacity_gb', 0), 'used_gb': s.get('used_gb', 0),
        'free_gb': s.get('free_gb', 0), 'provisioned_gb': s.get('provisioned_gb', 0),
        'used_pct': s.get('used_pct', 0), 'provisioned_pct': s.get('provisioned_pct', 0),
    }


def gravar_historico_run(registro):
    """Grava 1 arquivo JSON por execucao em reports/history/. Retorna o caminho ou None."""
    out_dir = _history_dir()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        debug_print(f" Erro ao criar diretorio de historico: {e}", 1)
        return None
    ts = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    caminho = out_dir / f"run_{ts}.json"
    try:
        with open(caminho, 'w', encoding='utf-8') as f:
            json.dump(registro, f, ensure_ascii=False, indent=2)
        return str(caminho)
    except Exception as e:
        debug_print(f" Erro ao gravar historico JSON: {e}", 1)
        return None


def ler_historico():
    """Le todos os JSON de reports/history/, ordena por run_ts."""
    out_dir = _history_dir()
    registros = []
    try:
        arquivos = sorted(out_dir.glob('run_*.json'))
    except Exception:
        arquivos = []
    for arq in arquivos:
        try:
            with open(arq, 'r', encoding='utf-8') as f:
                registros.append(json.load(f))
        except Exception as e:
            debug_print(f" Aviso: historico ignorado ({arq.name}): {e}", 1)
    registros = [r for r in registros if isinstance(r, dict) and r.get('run_ts')]
    registros.sort(key=lambda r: r.get('run_ts', ''))
    return registros


def _montar_timeline_data(registros):
    """Constroi labels + series prontos para o Chart.js da aba Timeline."""
    campos = ['capacity_gb', 'used_gb', 'provisioned_gb', 'free_gb',
              'vms', 'vms_on', 'vms_off', 'total_snapshots', 'snapshot_size_gb',
              'vcpu_core_ratio', 'ram_overcommit', 'avg_cpu_usage', 'avg_mem_usage']
    series = {k: [] for k in campos}
    labels = []
    for r in registros:
        labels.append(r.get('run_label') or r.get('run_ts') or '')
        for k in campos:
            try:
                series[k].append(round(float(r.get(k, 0) or 0), 2))
            except Exception:
                series[k].append(0)
    return {'labels': labels, 'count': len(labels), 'series': series}
