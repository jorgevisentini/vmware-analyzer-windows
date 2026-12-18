"""Comparacao antes/depois dos paths de storage (validacao de migracao) e leitura do baseline.

Usada pelo subcomando paths-validation. Portada do projeto vmware-paths-validation-windows.
O baseline e o proprio relatorio anterior: ele carrega os dados da coleta em um JSON oculto.
"""

import json
import re
from pathlib import Path

from .log import LOGGER, debug_print

# Estados de path considerados saudaveis (sem diferenciar maiusculas/minusculas)
HEALTHY_PATH_STATUSES = {"active", "standby"}

# Id da tag <script> com os dados da coleta; "vpv-data" e o id do projeto antigo e continua aceito
DATA_SCRIPT_ID = "vmwa-paths-data"
LEGACY_DATA_SCRIPT_ID = "vpv-data"


def _normalize_device_rows(rows: list[dict]) -> list[dict]:
    """
    Converte as linhas retornadas por collect_host_storage_devices (colunas
    de exibicao + campos internos "_canonical_name"/"_path_statuses") para o
    formato normalizado usado tanto no payload embutido no HTML quanto na
    comparacao (compare_host_devices).
    """
    return [
        {
            "canonical_name": row["_canonical_name"],
            "name": row["Name"],
            "lun": row["LUN"],
            "paths": row["Paths"],
            "path_statuses": row["_path_statuses"],
            "path_names": row["_path_names"],
            "datastore": row["Datastore"],
            "adapter": row["Adapter"],
        }
        for row in rows
    ]


def build_raw_data(cluster_name: str, generated_at: str, device_rows_by_host: dict[str, list[dict]]) -> dict:
    """
    Monta o payload que sera embutido no HTML gerado (ver html_report.SiteBuilder.set_raw_data),
    usado depois como baseline por --compare-with.
    """
    hosts_payload = {
        host_name: _normalize_device_rows(rows) for host_name, rows in device_rows_by_host.items()
    }
    return {"cluster": cluster_name, "generated_at": generated_at, "hosts": hosts_payload}


def compare_host_devices(old_devices: list[dict], new_devices: list[dict]) -> dict:
    """
    Compara os devices de um host entre dois momentos (baseline "antes" x
    coleta atual "depois"), identificando: LUNs que sumiram/apareceram,
    mudancas na quantidade de paths (com os Runtime Names especificos
    adicionados/removidos, quando disponiveis), devices com o mesmo total
    de paths mas com paths diferentes ("path_swaps") e paths que nao estao
    saudaveis (fora de HEALTHY_PATH_STATUSES) na coleta atual.

    Ambas as listas devem estar no formato normalizado (ver _normalize_device_rows).
    """
    old_by_key = {d["canonical_name"]: d for d in old_devices}
    new_by_key = {d["canonical_name"]: d for d in new_devices}

    missing_devices = sorted(set(old_by_key) - set(new_by_key))
    new_devices_found = sorted(set(new_by_key) - set(old_by_key))

    path_count_changes = []
    path_swaps = []
    for key in sorted(set(old_by_key) & set(new_by_key)):
        old_dev, new_dev = old_by_key[key], new_by_key[key]
        before, after = old_dev["paths"], new_dev["paths"]

        # Runtime Names especificos adicionados/removidos (so calculavel se
        # ambos os lados tiverem "path_names" no payload embutido; baselines
        # gerados por versoes antigas do script podem nao ter esse campo).
        added = removed = None
        if "path_names" in old_dev and "path_names" in new_dev:
            old_names, new_names = set(old_dev["path_names"]), set(new_dev["path_names"])
            added = sorted(new_names - old_names)
            removed = sorted(old_names - new_names)

        if before != after:
            path_count_changes.append(
                {"canonical_name": key, "before": before, "after": after, "added": added, "removed": removed}
            )
        elif added or removed:
            # Mesma quantidade de paths, mas a composicao mudou (ex: um path
            # antigo foi removido e um novo assumiu o lugar).
            path_swaps.append({"canonical_name": key, "added": added, "removed": removed})

    unhealthy_paths = []
    for key in sorted(new_by_key):
        statuses = new_by_key[key].get("path_statuses") or []
        bad = [s for s in statuses if s.strip().lower() not in HEALTHY_PATH_STATUSES]
        if bad:
            unhealthy_paths.append({"canonical_name": key, "statuses": bad})

    lun_count_before, lun_count_after = len(old_devices), len(new_devices)
    path_count_before = sum(d["paths"] for d in old_devices)
    path_count_after = sum(d["paths"] for d in new_devices)

    # Criterios criticos. A quantidade total de LUNs NAO entra aqui: LUNs que
    # sumiram ja sao pegas por missing_devices, e LUNs novas sao informativas
    # (comum numa troca de SAN, em que as LUNs novas ganham canonicalNames novos).
    ok = (
        not missing_devices
        and not any(change["after"] < change["before"] for change in path_count_changes)
        and not unhealthy_paths
    )

    return {
        "lun_count_before": lun_count_before,
        "lun_count_after": lun_count_after,
        "path_count_before": path_count_before,
        "path_count_after": path_count_after,
        "missing_devices": missing_devices,
        "new_devices": new_devices_found,
        "path_count_changes": path_count_changes,
        "path_swaps": path_swaps,
        "unhealthy_paths": unhealthy_paths,
        "ok": ok,
    }


def _validation_status_label(comparison: dict) -> str:
    """
    Status exibido por host na tabela-resumo da Validacao de Migracao:
      - "Divergencia": algum criterio critico falhou (ver compare_host_devices.ok).
      - "Atencao": sem criticos, mas ao menos um device teve a composicao dos
        paths alterada mantendo a mesma quantidade total (path_swaps) — ex: um
        path antigo foi removido e um novo assumiu o lugar.
      - "OK": nenhuma alteracao relevante detectada.
    """
    if not comparison["ok"]:
        return "Divergencia"
    if comparison.get("path_swaps"):
        return "Atencao"
    return "OK"


def _has_details(comparison: dict) -> bool:
    """True se o host tem algo a detalhar (critico ou informativo) na pagina de validacao."""
    return bool(
        not comparison["ok"]
        or comparison.get("path_swaps")
        or comparison["new_devices"]
        or comparison["path_count_changes"]
    )


def extract_embedded_data(html_text: str) -> dict | None:
    """
    Extrai o payload JSON embutido em um relatorio paths-validation anterior (id atual ou
    o do projeto antigo). Retorna None se o arquivo nao tiver esse payload ou se o JSON for invalido.
    """
    for script_id in (DATA_SCRIPT_ID, LEGACY_DATA_SCRIPT_ID):
        match = re.search(
            rf'<script type="application/json" id="{script_id}">(.*?)</script>',
            html_text,
            re.DOTALL,
        )
        if not match:
            continue
        try:
            # O gerador troca "</" por "<\/" dentro do JSON; json.loads aceita "\/" normalmente
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
    return None


def load_baseline(compare_path: Path) -> tuple[str | None, dict[str, list[dict]]] | None:
    """
    Le o relatorio anterior informado em --compare-with e retorna
    (nome do cluster do baseline, devices por host do payload embutido):
      - None se o arquivo nao existir/nao puder ser lido (erro fatal);
      - (None, {}) se o arquivo nao tiver o payload: a comparacao e ignorada com um aviso.
    Chamado ANTES de conectar ao vCenter, para nao coletar o cluster inteiro
    so para descobrir no fim que o caminho do baseline esta errado.
    """
    if not compare_path.is_file():
        LOGGER.error(f" Erro: arquivo para comparacao nao encontrado: {compare_path}")
        return None
    try:
        html_text = compare_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        LOGGER.error(f" Erro: falha ao ler o arquivo para comparacao '{compare_path}': {exc}")
        return None

    old_data = extract_embedded_data(html_text)
    if old_data is None:
        LOGGER.warning(
            f" Aviso: o arquivo '{compare_path}' nao contem dados de baseline "
            "(nao e um relatorio paths-validation?). A comparacao sera ignorada."
        )
        return None, {}

    debug_print(
        f" Baseline para comparacao: '{compare_path}' (gerado em {old_data.get('generated_at', '?')}).", 1
    )
    old_hosts = old_data.get("hosts", {}) or {}
    if old_hosts and not any("path_names" in d for devices in old_hosts.values() for d in devices):
        LOGGER.warning(
            f" Aviso: '{compare_path}' foi gerado por uma versao anterior ao campo 'path_names'. "
            "A coloracao de paths novos/removidos na pagina 'Resumo do Host' sera ignorada "
            "(as demais comparacoes continuam normalmente)."
        )
    return old_data.get("cluster"), old_hosts
