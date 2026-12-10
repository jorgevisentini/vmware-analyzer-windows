"""Metricas de desempenho (PerformanceManager) das VMs."""

from pyVmomi import vim

from ..inventory import objeto_real
from ..log import debug_print
from ..util import safe_get_value

# VMs por chamada de QueryPerf em lote.
VMS_POR_CONSULTA_PERF = 100
# Contadores usados pelas VMs; todos existem ate o nivel 2 de coleta. Pedir so esse nivel
# (QueryPerfCounterByLevel) traz cerca de 1/3 da lista completa (perfManager.perfCounter).
CONTADORES_USADOS = ('cpu.usagemhz', 'cpu.usage', 'mem.active', 'mem.usage')
NIVEL_CONTADORES = 2


def _listar_contadores(perf_manager):
    """Contadores ate o nivel 2; se faltar algum dos usados (ou a consulta falhar), a lista completa."""
    try:
        lista = perf_manager.QueryPerfCounterByLevel(level=NIVEL_CONTADORES) or []
        nomes = {f"{getattr(getattr(c, 'groupInfo', None), 'key', '')}.{getattr(getattr(c, 'nameInfo', None), 'key', '')}"
                 for c in lista}
        if all(n in nomes for n in CONTADORES_USADOS):
            return lista
        debug_print(" Aviso: contadores de desempenho incompletos no nivel 2; usando a lista completa.", 2)
    except Exception as e:
        debug_print(f" Aviso: QueryPerfCounterByLevel falhou; usando a lista completa: {e}", 2)
    return getattr(perf_manager, 'perfCounter', []) or []


def _get_realtime_20s_interval_id(perf_manager):
    try:
        intervals = getattr(perf_manager, 'historicalInterval', []) or []
        for it in intervals:
            try:
                if safe_get_value(getattr(it, 'samplingPeriod', 0), 'number') == 20:
                    key = safe_get_value(getattr(it, 'key', 0), 'number')
                    return key if key else 20
            except Exception:
                continue
        return 20
    except Exception:
        return 20


def _build_counter_map(perf_manager):
    by_full = {}
    by_group_name = {}
    try:
        counters = _listar_contadores(perf_manager)
        for c in counters:
            try:
                group = getattr(getattr(c, 'groupInfo', None), 'key', '') or ''
                name = getattr(getattr(c, 'nameInfo', None), 'key', '') or ''
                rollup = getattr(getattr(c, 'rollupType', None), 'value', '') or str(getattr(c, 'rollupType', '') or '')
                if '.' in rollup:
                    rollup = rollup.split('.')[-1]
                unit = getattr(getattr(c, 'unitInfo', None), 'key', '') or ''
                stats_type = getattr(getattr(c, 'statsType', None), 'value', '') or str(getattr(c, 'statsType', '') or '')
                if '.' in stats_type:
                    stats_type = stats_type.split('.')[-1]
                level = safe_get_value(getattr(c, 'level', 0), 'number')
                cid = safe_get_value(getattr(c, 'key', 0), 'number')
                if not group or not name or not cid:
                    continue
                full = f"{group}.{name}.{rollup}"
                gn = f"{group}.{name}"
                by_full[full] = cid
                by_group_name.setdefault(gn, []).append({
                    'id': cid, 'rollup': rollup, 'unit': unit, 'statsType': stats_type, 'level': level
                })
            except Exception:
                continue
    except Exception:
        pass
    return {'by_full': by_full, 'by_group_name': by_group_name}


def _pick_counter_id(counter_index, group_name, prefer_rollups=None):
    try:
        if not counter_index:
            return 0
        by_full = counter_index.get('by_full', {}) or {}
        by_gn = counter_index.get('by_group_name', {}) or {}
        prefer_rollups = prefer_rollups or ['latest', 'average', 'summation', 'maximum', 'minimum']
        for r in prefer_rollups:
            cid = safe_get_value(by_full.get(f"{group_name}.{r}", 0), 'number')
            if cid:
                return cid
        items = by_gn.get(group_name, []) or []
        if items:
            return safe_get_value(items[0].get('id', 0), 'number')
        return 0
    except Exception:
        return 0


def _query_vm_perf_last_sample(perf_manager, interval_id, vm, counter_ids):
    values = {}
    try:
        if not perf_manager or not interval_id or not vm or not counter_ids:
            return values
        metric_ids = []
        for cid in counter_ids:
            try:
                metric_ids.append(vim.PerformanceManager.MetricId(counterId=int(cid), instance=""))
            except Exception:
                continue
        if not metric_ids:
            return values
        qspec = vim.PerformanceManager.QuerySpec(
            entity=objeto_real(vm), metricId=metric_ids, intervalId=int(interval_id), maxSample=1
        )
        results = perf_manager.QueryPerf(querySpec=[qspec]) or []
        if not results:
            return values
        r = results[0]
        vlist = getattr(r, 'value', []) or []
        for series in vlist:
            try:
                cid = safe_get_value(getattr(getattr(series, 'id', None), 'counterId', 0), 'number')
                samples = getattr(series, 'value', []) or []
                if cid and samples:
                    values[int(cid)] = safe_get_value(samples[-1], 'number')
            except Exception:
                continue
        return values
    except Exception:
        return values


def _ultimos_valores(entity_metric):
    values = {}
    for series in (getattr(entity_metric, 'value', []) or []):
        try:
            cid = safe_get_value(getattr(getattr(series, 'id', None), 'counterId', 0), 'number')
            samples = getattr(series, 'value', []) or []
            if cid and samples:
                values[int(cid)] = safe_get_value(samples[-1], 'number')
        except Exception:
            continue
    return values


def _query_perf_lote(perf_manager, interval_id, vms, counter_ids, tamanho_lote=VMS_POR_CONSULTA_PERF):
    """Ultima amostra das metricas de varias VMs, em lotes de QueryPerf.

    Retorna {moId: {counterId: valor}}. VMs de um lote que falhar ficam de fora, e o
    chamador volta a consulta-las individualmente.
    """
    resultado = {}
    if not perf_manager or not interval_id or not vms or not counter_ids:
        return resultado
    metric_ids = [vim.PerformanceManager.MetricId(counterId=int(cid), instance="") for cid in counter_ids]
    for inicio in range(0, len(vms), tamanho_lote):
        lote = vms[inicio:inicio + tamanho_lote]
        specs = [vim.PerformanceManager.QuerySpec(entity=objeto_real(vm), metricId=metric_ids,
                                                  intervalId=int(interval_id), maxSample=1) for vm in lote]
        try:
            series_por_vm = perf_manager.QueryPerf(querySpec=specs) or []
        except Exception as e:
            debug_print(f" Metricas em lote falharam para {len(lote)} VMs; consultando uma a uma: {e}", 2)
            continue
        for vm in lote:
            resultado[getattr(vm, '_moId', None)] = {}
        for entity_metric in series_por_vm:
            moid = getattr(getattr(entity_metric, 'entity', None), '_moId', None)
            if moid:
                resultado[moid] = _ultimos_valores(entity_metric)
    return resultado
