"""Relatorio HTML do subcomando paths-validation.

Gera um arquivo HTML unico e autocontido (mini-SPA: cada "pagina" e uma <section> mostrada
ou escondida via JavaScript, pelo hash da URL) a partir do template proprio
templates/vmware-analyzer_paths-validation_template.html, que usa o mesmo tema e visual do
relatorio do inventory. Portado do projeto vmware-paths-validation-windows.

Este modulo monta os trechos dinamicos (menu lateral, faixa de informacoes, paginas, tabelas,
cards) e os insere nos marcadores {{NOME}} do template. O relatorio tambem embute os dados da
coleta em um JSON oculto, que serve de baseline para --compare-with.
"""

import json
import re
from datetime import datetime
from functools import lru_cache
from html import escape
from pathlib import Path

from .collectors.storage_paths import HOST_COLLECTION_ERROR, HOST_SUMMARY_COLUMNS
from .log import LOGGER, debug_print
from .paths import REPORTS_DIR, TEMPLATES_DIR
from .paths_compare import (
    DATA_SCRIPT_ID, HEALTHY_PATH_STATUSES, _has_details, _normalize_device_rows,
    _validation_status_label, build_raw_data, compare_host_devices,
)

TEMPLATE_FILE = TEMPLATES_DIR / "vmware-analyzer_paths-validation_template.html"
_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")
# Classes CSS aplicadas a valores conhecidos de status/estado (ex: coluna
# "Status" dos Storage Adapters e dos Paths, "Operation State" dos Devices).
# Valores nao mapeados caem em "status-neutral". Quando a celula contem mais
# de um valor (lista separada por virgula, ex: operationalState), a pior
# severidade encontrada prevalece (ver `_badge_class_for`).
STATUS_BADGE_CLASS = {
    # saudavel / em uso -> verde
    "online": "status-online",
    "active": "status-online",
    "connected": "status-online",
    "ok": "status-online",
    "novo": "status-online",
    # fora de operacao / erro -> vermelho
    "offline": "status-offline",
    "dead": "status-offline",
    "disconnected": "status-offline",
    "error": "status-offline",
    "erro na coleta": "status-offline",
    "lostcommunication": "status-offline",
    "timeout": "status-offline",
    "divergencia": "status-offline",
    "removido": "status-offline",
    "removida": "status-offline",
    # atencao / degradado -> amarelo
    "standby": "status-warning",
    "disabled": "status-warning",
    "degraded": "status-warning",
    "off": "status-warning",
    "quiesced": "status-warning",
    "alterado": "status-warning",
    "alterada": "status-warning",
    "atencao": "status-warning",
    # indeterminado -> cinza
    "unknown": "status-neutral",
    "unknownstate": "status-neutral",
    "sem alteracao": "status-neutral",
}

_BADGE_SEVERITY_ORDER = ("status-offline", "status-warning", "status-neutral", "status-online")


def _badge_class_for(text: str) -> str:
    """Resolve a classe CSS do badge para um valor (ou lista de valores separados por virgula)."""
    normalized = text.strip().lower()
    if normalized in STATUS_BADGE_CLASS:
        return STATUS_BADGE_CLASS[normalized]

    tokens = [token.strip() for token in normalized.split(",") if token.strip()]
    if not tokens:
        return "status-neutral"

    classes = {STATUS_BADGE_CLASS.get(token, "status-neutral") for token in tokens}
    for severity in _BADGE_SEVERITY_ORDER:
        if severity in classes:
            return severity
    return "status-neutral"


# --------------------------------------------------------------------------
# Icones (Lucide, https://lucide.dev — licenca ISC), embutidos como SVG inline
# --------------------------------------------------------------------------
_ICON_PATHS = {
    "dashboard": '<rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    "server": '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/><rect width="20" height="8" x="2" y="14" rx="2" ry="2"/><line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>',
    "cpu": '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
    "route": '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
    "layers": '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
    "plug": '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
    "check": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    "x": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "calendar": '<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
}


def icon(name: str) -> str:
    """Retorna o SVG inline de um icone (ver _ICON_PATHS); string vazia se o nome nao existir."""
    paths = _ICON_PATHS.get(name)
    if not paths:
        return ""
    return (
        '<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths}</svg>'
    )


# Id da pagina inicial: o JavaScript do template usa este mesmo valor ("page-index").
INDEX_PAGE_ID = "page-index"


def slugify(value: str) -> str:
    """Converte um nome (ex: host, adaptador) em um identificador seguro para uso em ids HTML."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return slug.strip("_") or "item"


def host_summary_page_id(host_name: str) -> str:
    return f"page-hs-{slugify(host_name)}"


def storage_adapters_page_id(host_name: str) -> str:
    return f"page-sa-{slugify(host_name)}"


def adapter_detail_page_id(host_name: str, adapter_device: str) -> str:
    return f"page-ad-{slugify(host_name)}-{slugify(adapter_device)}"


def storage_devices_page_id(host_name: str) -> str:
    return f"page-sd-{slugify(host_name)}"


VALIDATION_PAGE_ID = "page-validation"


def _nav_link(page_id: str, label: str, *, icon_name: str | None = None, css: str = "", count: int | None = None) -> str:
    icon_html = icon(icon_name) if icon_name else ""
    count_html = f'<span class="nav-count">{count}</span>' if count is not None else ""
    classes = f"tab-btn {css}".strip()
    return (
        f'<a class="{classes}" data-page="{page_id}" href="#{page_id}" title="{escape(label)}">'
        f'{icon_html}<span class="nav-label">{escape(label)}</span>{count_html}</a>'
    )


def _nav_group(link_html: str, children_html: str, label: str) -> str:
    """Grupo recolhivel do menu: link (pagina) + botao de expandir + filhos."""
    return (
        '<div class="nav-group">'
        f'<div class="nav-row">{link_html}'
        f'<button type="button" class="nav-caret" aria-expanded="false" aria-label="Expandir {escape(label)}">'
        f"{icon('chevron')}</button></div>"
        f'<div class="nav-children">{children_html}</div>'
        "</div>"
    )


def _build_sidebar(hosts: list[str], adapters_by_host: dict[str, list[str]], *, has_validation: bool) -> str:
    items = [_nav_link(INDEX_PAGE_ID, "Hosts do cluster", icon_name="dashboard", count=len(hosts))]

    if has_validation:
        items.append(_nav_link(VALIDATION_PAGE_ID, "Validacao de Migracao", icon_name="shield"))

    items.append('<div class="nav-sep"></div>')
    if hosts:
        items.append('<div class="nav-title">Hosts</div>')

    for host_name in sorted(hosts, key=_natural_key):  # ordem natural: esx2 antes de esx10
        adapter_links = "".join(
            _nav_link(adapter_detail_page_id(host_name, adapter_device), adapter_device, css="nav-child")
            for adapter_device in adapters_by_host.get(host_name, [])
        ) or '<div class="nav-empty">Nenhum adaptador</div>'

        adapters_group = _nav_group(
            _nav_link(storage_adapters_page_id(host_name), "Storage Adapters", icon_name="cpu", css="nav-child"),
            adapter_links,
            f"Storage Adapters de {host_name}",
        )
        devices_link = _nav_link(storage_devices_page_id(host_name), "Storage Devices", icon_name="database", css="nav-child")

        # O nome do host e, ao mesmo tempo, um link (leva para o "Resumo do
        # Host") e um grupo recolhivel (botao a direita) com Storage
        # Adapters / Storage Devices.
        items.append(
            _nav_group(
                _nav_link(host_summary_page_id(host_name), host_name, icon_name="server"),
                adapters_group + devices_link,
                host_name,
            )
        )

    return "\n".join(items)


def render_stat_cards(cards: list[dict]) -> str:
    """
    Renderiza um grupo de cards de estatisticas (rotulo + valor + icone).
    Cada item: {"label": str, "value": str|int, "icon": nome em _ICON_PATHS,
    "tone": None|"ok"|"warn"|"bad"|"info"|"neutral"} — "tone" define a cor do icone.
    """
    parts = []
    for card in cards:
        tone = card.get("tone")
        tone_class = f" tone-{tone}" if tone else ""
        parts.append(
            f'<div class="card{tone_class}">'
            f'<span class="card-icon">{icon(card.get("icon") or "dashboard")}</span>'
            f'<div class="label">{escape(str(card["label"]))}</div>'
            f'<div class="value">{escape(str(card["value"]))}</div>'
            "</div>"
        )
    return f'<section class="cards">{"".join(parts)}</section>'


class RawHTML(str):
    """
    Marca uma string como HTML ja seguro para insercao direta em uma celula
    de render_table (nao passa por escape(), pois o caller ja escapou/montou
    o HTML manualmente, ex: paths coloridos por diff de baseline).
    """


def _render_badge_group(text: str) -> str:
    """
    Renderiza um badge por valor de `text` (valores separados por virgula
    geram um badge individual cada, sem a virgula entre eles — ex:
    "active, active, dead" -> 3 badges lado a lado, cada um com sua propria cor).
    """
    tokens = [token.strip() for token in text.split(",") if token.strip()] or [text.strip()]
    return "".join(
        f'<span class="status-badge {_badge_class_for(token)}">{escape(token)}</span>' for token in tokens
    )


def badge(text: str) -> str:
    """Badge(s) de status colorido(s) para uso fora de tabelas (ex: ao lado de um titulo)."""
    return _render_badge_group(text)


# Tabelas com mais linhas do que isto ganham automaticamente o campo de filtro.
_AUTO_SEARCH_MIN_ROWS = 5


def _natural_key(value) -> list:
    """Chave de ordenacao natural, sem diferenciar maiusculas: 'esx2' vem antes de 'esx10'."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(value))]


def render_table(
    columns: list[str],
    rows: list[dict],
    *,
    badge_column: str | None = None,
    badge_columns: list[str] | None = None,
    empty_message: str = "Nenhum registro encontrado.",
    searchable: bool | None = None,
    sort_by: str | None = None,
    build_columns: list[str] | None = None,
) -> str:
    """
    Renderiza uma tabela HTML ordenavel (via JS injetado por SiteBuilder.render).

    Se `badge_column` e/ou `badge_columns` forem informados, os valores dessas
    colunas sao exibidos como "badges" coloridos (ex: online = verde, offline
    = vermelho), conforme STATUS_BADGE_CLASS. Se a celula contiver varios
    valores separados por virgula, cada um vira um badge individual (ver
    `_render_badge_group`), em vez de um unico badge com a virgula dentro do
    texto. Valores do tipo `RawHTML` sao inseridos diretamente na celula, sem escapar.

    `searchable` controla o campo de filtro acima da tabela; None (padrao)
    exibe o filtro apenas quando a tabela tem mais de _AUTO_SEARCH_MIN_ROWS linhas.

    `sort_by` e a coluna pela qual a tabela ja abre ordenada (ordem natural, crescente); o
    cabecalho dela mostra a seta de ordenacao e um clique nele inverte a ordem.

    `build_columns` lista colunas de ESXi no formato "versao, build" (ex.: "8.0.3, 25067014"):
    ao clicar no cabecalho, elas ordenam pelo numero do build, como no inventory.
    """
    if not rows:
        return f'<div class="empty-state">{escape(empty_message)}</div>'

    badge_cols = set(badge_columns or [])
    if badge_column:
        badge_cols.add(badge_column)

    build_cols = set(build_columns or [])

    def header_cell(col: str) -> str:
        attrs = ""
        if col == sort_by:
            attrs += ' class="sort-asc"'
        if col in build_cols:
            attrs += ' data-sort="build"'
        return f"<th{attrs}>{escape(col)}</th>"

    header_html = "".join(header_cell(col) for col in columns)

    if sort_by in columns:
        rows = sorted(rows, key=lambda row: _natural_key(row.get(sort_by, "")))

    body_rows = []
    for row in rows:
        cells = []
        for col in columns:
            value = row.get(col, "")
            if isinstance(value, RawHTML):
                cells.append(f"<td>{value}</td>")
                continue
            text = "" if value is None else str(value)
            if col in badge_cols:
                cells.append(f"<td>{_render_badge_group(text)}</td>")
            else:
                cells.append(f"<td>{escape(text)}</td>")
        body_rows.append(f"<tr>{''.join(cells)}</tr>")

    if searchable is None:
        searchable = len(rows) > _AUTO_SEARCH_MIN_ROWS
    head_html = ""
    if searchable:
        head_html = (
            '<div class="panel-head">'
            f'<span class="search-wrap">{icon("search")}'
            '<input class="search" type="search" placeholder="Filtrar..." aria-label="Filtrar tabela"></span>'
            '<span class="row-count"></span>'
            "</div>"
        )

    return (
        '<div class="table-block">'
        f"{head_html}"
        '<div class="table-scroll"><table class="report-table">'
        f"<thead><tr>{header_html}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table></div></div>"
    )


# --------------------------------------------------------------------------
# Construtor do relatorio
# --------------------------------------------------------------------------
class SiteBuilder:
    """
    Monta um relatorio HTML unico (um so arquivo) com menu lateral de navegacao entre
    "secoes" (mostradas/escondidas via JS). `generated_at`, `vcenter_host` e `datacenter_name`
    (opcionais) aparecem na faixa de informacoes abaixo da barra superior, junto com o cluster.
    As paginas nao tem linha de caminho nem de resumo abaixo do titulo.
    """

    def __init__(self, cluster_name: str, *, generated_at: str | None = None,
                 vcenter_host: str | None = None, datacenter_name: str | None = None):
        self.cluster_name = cluster_name
        self.generated_at = generated_at
        self.vcenter_host = vcenter_host
        self.datacenter_name = datacenter_name
        self.hosts: list[str] = []
        self.adapters_by_host: dict[str, list[str]] = {}
        self._sections: list[str] = []
        self._has_validation = False
        self._raw_data: dict | None = None

    def register_host(self, host_name: str, adapter_devices: list[str]) -> None:
        """Registra um host (e seus adaptadores) para aparecer no menu lateral."""
        if host_name not in self.adapters_by_host:
            self.hosts.append(host_name)
        self.adapters_by_host[host_name] = list(adapter_devices)

    def _add_section(self, page_id: str, heading: str, content_html: str, *, visible: bool) -> None:
        hidden_attr = "" if visible else " hidden"
        self._sections.append(
            f'<section class="page" id="{page_id}" data-title="{escape(heading)}"{hidden_attr}>'
            f'<h1 class="page-title">{escape(heading)}</h1>'
            f"{content_html}"
            "</section>"
        )

    def set_index_page(self, *, heading: str, content_html: str) -> None:
        self._add_section(INDEX_PAGE_ID, heading, content_html, visible=True)

    def add_host_summary_page(self, host_name: str, *, heading: str, content_html: str) -> None:
        self._add_section(host_summary_page_id(host_name), heading, content_html, visible=False)

    def add_storage_adapters_page(self, host_name: str, *, heading: str, content_html: str) -> None:
        self._add_section(storage_adapters_page_id(host_name), heading, content_html, visible=False)

    def add_adapter_detail_page(self, host_name: str, adapter_device: str, *, heading: str, content_html: str) -> None:
        self._add_section(adapter_detail_page_id(host_name, adapter_device), heading, content_html, visible=False)

    def add_storage_devices_page(self, host_name: str, *, heading: str, content_html: str) -> None:
        self._add_section(storage_devices_page_id(host_name), heading, content_html, visible=False)

    def add_validation_page(self, *, heading: str, content_html: str) -> None:
        """Pagina de comparacao/validacao (ex: antes/depois de uma migracao de SAN)."""
        self._has_validation = True
        self._add_section(VALIDATION_PAGE_ID, heading, content_html, visible=False)

    def set_raw_data(self, data: dict) -> None:
        """Guarda os dados da coleta para embuti-los no HTML: o relatorio vira baseline de --compare-with."""
        self._raw_data = data

    def _toolbar_html(self) -> str:
        items = []
        if self.generated_at:
            items.append(f'<span class="tb-item">{icon("calendar")}Gerado em <b>{escape(self.generated_at)}</b></span>')
        if self.vcenter_host:
            items.append(f'<span class="tb-item">{icon("server")}vCenter <b>{escape(self.vcenter_host)}</b></span>')
        if self.datacenter_name:
            items.append(f'<span class="tb-item">{icon("database")}Datacenter <b>{escape(self.datacenter_name)}</b></span>')
        items.append(f'<span class="tb-item">{icon("layers")}Cluster <b>{escape(self.cluster_name)}</b></span>')
        return f'<div class="toolbar">{"".join(items)}</div>'

    def render(self, *, page_title: str) -> str:
        """Preenche o template com o menu lateral, a faixa de informacoes, as secoes e o payload de baseline."""
        data_script = ""
        if self._raw_data is not None:
            # Troca "</" para nenhum valor poder fechar a tag <script> prematuramente
            json_payload = json.dumps(self._raw_data, ensure_ascii=False).replace("</", "<\\/")
            data_script = f'<script type="application/json" id="{DATA_SCRIPT_ID}">{json_payload}</script>'

        return fill_template(
            load_template(),
            {
                "PAGE_TITLE": escape(page_title),
                "CLUSTER_NAME": escape(self.cluster_name),
                "SIDEBAR": _build_sidebar(self.hosts, self.adapters_by_host, has_validation=self._has_validation),
                "TOOLBAR": self._toolbar_html(),
                "SECTIONS": "\n".join(self._sections),
                "DATA_SCRIPT": data_script,
            },
        )


@lru_cache(maxsize=None)
def load_template(path: Path = TEMPLATE_FILE) -> str:
    """Le (uma vez, com cache) o template HTML do relatorio."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(f"Template do relatorio nao encontrado: {path}") from None


def fill_template(template: str, values: dict[str, str]) -> str:
    """
    Substitui os marcadores {{NOME}} do template em uma unica passada: um valor que contenha
    um texto como '{{SECTIONS}}' (ex: vindo do vCenter) nunca e substituido de novo.
    """
    return _PLACEHOLDER_RE.sub(lambda match: values.get(match.group(1), match.group(0)), template)


# --------------------------------------------------------------------------
# Paginas
# --------------------------------------------------------------------------
VALIDATION_COLUMNS = ["Host", "LUNs Antes", "LUNs Depois", "Paths Antes", "Paths Depois", "Status"]
STORAGE_ADAPTERS_COLUMNS = ["Adapter", "Model", "Type", "Status", "Identifier", "Targets", "Devices", "Paths"]
DEVICES_COLUMNS = ["Name", "LUN", "Capacity", "Datastore", "Operation State"]
PATHS_COLUMNS = ["LUN", "Runtime Name", "Target", "Status", "Device"]
STORAGE_DEVICES_COLUMNS = [
    "Name",
    "LUN",
    "Capacity",
    "Datastore",
    "Operational State",
    "Adapter",
    "Path Selection Policy",
    "Paths",
]
HOST_LUN_PATHS_COLUMNS = ["Device", "Qtd Paths", "Paths", "Status"]
# Colunas exibidas em "Hosts do cluster" (a coluna Cluster fica de fora: o relatorio e de um unico cluster)
HOST_TABLE_COLUMNS = [column for column in HOST_SUMMARY_COLUMNS if column != "Cluster"]


def _escape_join(values) -> str:
    """Junta valores (vindos do vCenter/baseline) com ', ' escapando cada um para HTML."""
    return ", ".join(escape(str(value)) for value in values)


def _format_path_count_change(change: dict) -> str:
    """Formata (em HTML) uma linha de mudanca de quantidade de paths, incluindo os Runtime Names quando disponiveis."""
    text = f"{escape(change['canonical_name'])}: {change['before']} &rarr; {change['after']}"
    extras = []
    if change.get("removed"):
        extras.append("removido(s): " + _escape_join(change["removed"]))
    if change.get("added"):
        extras.append("novo(s): " + _escape_join(change["added"]))
    if extras:
        text += " (" + "; ".join(extras) + ")"
    return text


def _format_path_swap(swap: dict) -> str:
    """Formata (em HTML) uma linha de troca de paths (mesma quantidade, composicao diferente)."""
    parts = [f"{escape(swap['canonical_name'])}:"]
    if swap.get("removed"):
        parts.append("removido(s) " + _escape_join(swap["removed"]))
    if swap.get("added"):
        parts.append("novo(s) " + _escape_join(swap["added"]))
    return " ".join(parts)


def build_validation_content(
    comparison_by_host: dict[str, dict],
    hosts_only_before: list[str],
    hosts_only_after: list[str],
    failed_hosts: dict[str, str] | None = None,
) -> str:
    """Monta o HTML da pagina 'Validacao de Migracao' a partir das comparacoes por host."""
    summary_rows = [
        {
            "Host": host_name,
            "LUNs Antes": comparison["lun_count_before"],
            "LUNs Depois": comparison["lun_count_after"],
            "Paths Antes": comparison["path_count_before"],
            "Paths Depois": comparison["path_count_after"],
            "Status": _validation_status_label(comparison),
        }
        for host_name, comparison in sorted(comparison_by_host.items())
    ]
    labels = [row["Status"] for row in summary_rows]
    count_ok, count_warn, count_bad = labels.count("OK"), labels.count("Atencao"), labels.count("Divergencia")

    parts = [
        render_stat_cards(
            [
                {"label": "Hosts comparados", "value": len(summary_rows), "icon": "server"},
                {"label": "OK", "value": count_ok, "icon": "check", "tone": "ok"},
                {"label": "Atencao", "value": count_warn, "icon": "alert", "tone": "warn" if count_warn else "neutral"},
                {"label": "Divergencia", "value": count_bad, "icon": "x", "tone": "bad" if count_bad else "neutral"},
            ]
        ),
        render_table(VALIDATION_COLUMNS, summary_rows, badge_column="Status"),
    ]

    if failed_hosts:
        parts.append(
            "<h2>Hosts nao validados (falha na coleta)</h2>"
            '<div class="note">'
            + "<br>".join(f"{escape(name)}: {escape(error)}" for name, error in sorted(failed_hosts.items()))
            + "</div>"
        )
    if hosts_only_before:
        parts.append(
            "<h2>Hosts presentes apenas no relatorio anterior</h2>"
            f'<div class="note">{_escape_join(hosts_only_before)}</div>'
        )
    if hosts_only_after:
        parts.append(
            "<h2>Hosts novos (nao existiam no relatorio anterior)</h2>"
            f'<div class="note">{_escape_join(hosts_only_after)}</div>'
        )

    for host_name, comparison in sorted(comparison_by_host.items()):
        # Hosts sem divergencia, mas com alteracoes informativas (devices
        # novos, mais paths), tambem ganham a secao de detalhes.
        if not _has_details(comparison):
            continue
        details = [
            f"<h2>Detalhes: {escape(host_name)} {badge(_validation_status_label(comparison))}</h2>"
        ]
        if comparison["missing_devices"]:
            details.append(
                "<p><strong>Devices que sumiram (existiam antes, nao encontrados agora):</strong><br>"
                f"{_escape_join(comparison['missing_devices'])}</p>"
            )
        if comparison["new_devices"]:
            details.append(
                "<p><strong>Devices novos (nao existiam no relatorio anterior, informativo):</strong><br>"
                f"{_escape_join(comparison['new_devices'])}</p>"
            )
        shrunk = [c for c in comparison["path_count_changes"] if c["after"] < c["before"]]
        grown = [c for c in comparison["path_count_changes"] if c["after"] > c["before"]]
        if shrunk:
            details.append(
                "<p><strong>Devices com MENOS paths do que antes:</strong><br>"
                + "<br>".join(_format_path_count_change(c) for c in shrunk)
                + "</p>"
            )
        if grown:
            details.append(
                "<p><strong>Devices com MAIS paths do que antes (informativo):</strong><br>"
                + "<br>".join(_format_path_count_change(c) for c in grown)
                + "</p>"
            )
        if comparison.get("path_swaps"):
            details.append(
                "<p><strong>Devices com paths alterados (mesma quantidade de paths, composicao diferente):</strong><br>"
                + "<br>".join(_format_path_swap(s) for s in comparison["path_swaps"])
                + "</p>"
            )
        if comparison["unhealthy_paths"]:
            details.append(
                "<p><strong>Devices com paths nao saudaveis (fora de active/standby):</strong><br>"
                + "<br>".join(
                    f"{escape(d['canonical_name'])}: {_escape_join(d['statuses'])}"
                    for d in comparison["unhealthy_paths"]
                )
                + "</p>"
            )
        parts.append(details[0] + '<div class="note">' + "".join(details[1:]) + "</div>")

    return "\n".join(parts)


def add_validation_page(
    builder: SiteBuilder,
    comparison_by_host: dict[str, dict],
    hosts_only_before: list[str],
    hosts_only_after: list[str],
    failed_hosts: dict[str, str] | None = None,
) -> None:
    content_html = build_validation_content(comparison_by_host, hosts_only_before, hosts_only_after, failed_hosts)
    builder.add_validation_page(heading="Validacao de Migracao", content_html=content_html)


def add_index_page(
    builder: SiteBuilder,
    summary_rows: list[dict],
    device_rows_by_host: dict[str, list[dict]] | None = None,
) -> None:
    connected = sum(1 for row in summary_rows if row.get("Estado de Conexao") == "connected")
    total_hosts = len(summary_rows)
    # LUNs unicas no cluster (uma LUN compartilhada por varios hosts conta uma vez).
    unique_luns = len(
        {row["_canonical_name"] for rows in (device_rows_by_host or {}).values() for row in rows}
    )
    cards_html = render_stat_cards(
        [
            {"label": "Hosts", "value": total_hosts, "icon": "server"},
            {
                "label": "Conectados",
                "value": f"{connected}/{total_hosts}",
                "icon": "plug",
                "tone": "ok" if connected == total_hosts else "warn",
            },
            {"label": "LUNs unicas", "value": unique_luns, "icon": "database", "tone": "info"},
            {"label": "Paths", "value": sum(row.get("Paths", 0) for row in summary_rows), "icon": "route", "tone": "info"},
        ]
    )
    content_html = cards_html + render_table(
        HOST_TABLE_COLUMNS, summary_rows, badge_column="Estado de Conexao", sort_by="Host",
        build_columns=["Hypervisor"]
    )
    builder.set_index_page(
        heading=f"Hosts do cluster: {builder.cluster_name}",
        content_html=content_html,
    )


def _diff_paths_cell(current_paths: list[str], old_paths: list[str] | None) -> RawHTML | str:
    """
    Monta o conteudo da celula "Paths" da tabela LUNs e Paths. Se `old_paths`
    for informado (modo --compare-with), destaca em verde os paths novos
    (presentes agora, ausentes no relatorio anterior) e em vermelho os paths
    removidos (presentes no relatorio anterior, ausentes agora).
    """
    if old_paths is None:
        return ", ".join(current_paths) if current_paths else "N/A"

    old_set = set(old_paths)
    current_set = set(current_paths)
    removed = [p for p in old_paths if p not in current_set]

    parts = []
    for path_name in current_paths:
        if path_name in old_set:
            parts.append(escape(path_name))
        else:
            parts.append(f'<span class="diff-added">{escape(path_name)}</span>')
    for path_name in removed:
        parts.append(f'<span class="diff-removed">{escape(path_name)}</span>')

    return RawHTML(", ".join(parts)) if parts else "N/A"


def _lun_change_label(old_device: dict | None, current_paths: list[str]) -> str:
    """
    Rotulo da coluna 'Alteracao' de uma LUN que ainda existe na coleta atual:
      - "Novo": LUN nao existia no relatorio anterior.
      - "N/A": relatorio anterior nao tem "path_names" (baseline de versao antiga do script).
      - "Alterado": o conjunto de Runtime Names mudou (mesma LUN, paths diferentes).
      - "Sem alteracao": os Runtime Names sao exatamente os mesmos de antes.
    """
    if old_device is None:
        return "Novo"
    old_paths = old_device.get("path_names")
    if old_paths is None:
        return "N/A"
    return "Sem alteracao" if set(old_paths) == set(current_paths) else "Alterado"


def build_lun_paths_rows(device_rows: list[dict], old_devices_by_canonical: dict[str, dict] | None = None) -> list[dict]:
    """
    Monta as linhas Device x Paths (quantidade + Runtime Name de cada path) para
    a pagina 'Resumo do Host'. Se `old_devices_by_canonical` for informado
    (modo --compare-with):
      - Colore os paths novos (verde) e removidos (vermelho) na celula "Paths".
      - Adiciona a coluna "Alteracao" (Novo/Alterado/Sem alteracao) por LUN.
      - Inclui, ao final, uma linha para cada LUN que existia no relatorio
        anterior mas nao foi encontrada na coleta atual (badge "Removida",
        com todos os paths antigos marcados em vermelho).
    """
    rows = []
    current_canonical_names = set()
    for row in device_rows:
        current_canonical_names.add(row["_canonical_name"])

        old_device = None
        old_paths = None
        if old_devices_by_canonical is not None:
            old_device = old_devices_by_canonical.get(row["_canonical_name"])
            if old_device is None:
                # Device novo (nao existia no relatorio anterior): todos os
                # paths atuais sao, de fato, novos.
                old_paths = []
            elif "path_names" in old_device:
                old_paths = old_device["path_names"]
            else:
                # Relatorio anterior nao tem esse dado (gerado por uma versao
                # antiga do script, antes do campo "path_names" existir no
                # payload embutido). Nao ha como comparar com seguranca, entao
                # nao colore nada (old_paths permanece None).
                old_paths = None

        record = {
            "Device": row["Name"],
            "Qtd Paths": row["Paths"],
            "Paths": _diff_paths_cell(row["_path_names"], old_paths),
            "Status": ", ".join(row["_path_statuses"]) if row["_path_statuses"] else "N/A",
        }
        if old_devices_by_canonical is not None:
            record["Alteracao"] = _lun_change_label(old_device, row["_path_names"])
        rows.append(record)

    if old_devices_by_canonical is not None:
        removed_keys = sorted(set(old_devices_by_canonical) - current_canonical_names)
        for canonical_name in removed_keys:
            old_device = old_devices_by_canonical[canonical_name]
            old_paths = old_device.get("path_names") or []
            rows.append(
                {
                    "Device": old_device.get("name", canonical_name),
                    "Qtd Paths": 0,
                    "Paths": _diff_paths_cell([], old_paths) if old_paths else "N/A",
                    "Status": "N/A",
                    "Alteracao": "Removida",
                }
            )
    return rows


def add_host_summary_page(
    builder: SiteBuilder,
    device_rows: list[dict],
    host_name: str,
    old_devices_by_canonical: dict[str, dict] | None = None,
) -> None:
    unhealthy = sum(
        1
        for row in device_rows
        for status in row["_path_statuses"]
        if status.strip().lower() not in HEALTHY_PATH_STATUSES
    )
    totals_html = render_stat_cards(
        [
            {"label": "LUNs", "value": len(device_rows), "icon": "database"},
            {"label": "Paths", "value": sum(row["Paths"] for row in device_rows), "icon": "route", "tone": "info"},
            {
                "label": "Paths nao saudaveis",
                "value": unhealthy,
                "icon": "alert" if unhealthy else "check",
                "tone": "bad" if unhealthy else "ok",
            },
        ]
    )

    comparing = old_devices_by_canonical is not None
    lun_paths_columns = HOST_LUN_PATHS_COLUMNS + ["Alteracao"] if comparing else HOST_LUN_PATHS_COLUMNS
    lun_paths_html = render_table(
        lun_paths_columns,
        build_lun_paths_rows(device_rows, old_devices_by_canonical),
        badge_columns=["Status", "Alteracao"] if comparing else ["Status"],
        sort_by="Device",
        empty_message="Nenhuma LUN encontrada neste host.",
    )
    legend_html = ""
    if comparing:
        legend_html = (
            '<p class="diff-legend">Comparando com o relatorio anterior — '
            '<span class="diff-added">verde</span> = path novo, '
            '<span class="diff-removed">vermelho</span> = path removido. '
            "Linhas marcadas como <strong>Removida</strong> sao LUNs que existiam no relatorio "
            "anterior e nao foram encontradas na coleta atual.</p>"
        )
    builder.add_host_summary_page(
        host_name,
        heading=f"Resumo do Host: {host_name}",
        content_html=f"{totals_html}\n<h2>LUNs e Paths</h2>\n{legend_html}{lun_paths_html}",
    )


def add_storage_adapters_page(builder: SiteBuilder, adapter_summaries: list[dict], host_name: str) -> None:
    content_html = render_table(
        STORAGE_ADAPTERS_COLUMNS,
        adapter_summaries,
        badge_column="Status",
        sort_by="Adapter",
        empty_message="Nenhum adaptador de armazenamento encontrado neste host.",
    )
    builder.add_storage_adapters_page(
        host_name,
        heading=f"Storage Adapters: {host_name}",
        content_html=content_html,
    )


def add_storage_devices_page(builder: SiteBuilder, device_rows: list[dict], host_name: str) -> None:
    content_html = render_table(
        STORAGE_DEVICES_COLUMNS,
        device_rows,
        badge_column="Operational State",
        sort_by="Name",
        empty_message="Nenhum device de armazenamento encontrado neste host.",
    )
    builder.add_storage_devices_page(
        host_name,
        heading=f"Storage Devices: {host_name}",
        content_html=content_html,
    )


def add_adapter_detail_page(builder: SiteBuilder, record: dict, host_name: str) -> None:
    adapter_name = record["summary"]["Adapter"]
    devices_html = render_table(
        DEVICES_COLUMNS,
        record["devices"],
        badge_column="Operation State",
        sort_by="Name",
        empty_message="Nenhum device encontrado para este adaptador.",
    )
    paths_html = render_table(
        PATHS_COLUMNS,
        record["paths"],
        badge_column="Status",
        empty_message="Nenhum path encontrado para este adaptador.",
    )
    content_html = f"""
    <h2>Devices</h2>
    {devices_html}
    <h2>Paths</h2>
    {paths_html}
    """
    builder.add_adapter_detail_page(
        host_name,
        adapter_name,
        heading=f"Adapter: {adapter_name} ({host_name})",
        content_html=content_html,
    )


# --------------------------------------------------------------------------
# Relatorio de um cluster
# --------------------------------------------------------------------------
def _safe_filename(name: str) -> str:
    """Remove caracteres invalidos em nomes de arquivo no Windows."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "cluster"


def _unique_report_path(cluster_name: str) -> Path:
    """Caminho do relatorio em reports/; acrescenta _2, _3... se ja existir um no mesmo segundo."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = (f"vmware-analyzer_paths-validation_report_{_safe_filename(cluster_name)}_"
            f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}")
    output_path = REPORTS_DIR / f"{stem}.html"
    suffix = 2
    while output_path.exists():
        output_path = REPORTS_DIR / f"{stem}_{suffix}.html"
        suffix += 1
    return output_path


def write_cluster_report(data: dict, old_hosts: dict[str, list[dict]], vcenter_host: str | None = None) -> dict:
    """
    Monta o relatorio HTML de um cluster (dados de collect_cluster) e grava em reports/.
    Retorna {"path": Path, "divergent_hosts": [...], "failed_hosts": {...}}.
    """
    cluster_name = data["cluster_name"]
    summary_rows = data["summary_rows"]
    adapter_records_by_host = data["adapter_records_by_host"]
    device_rows_by_host = data["device_rows_by_host"]
    failed_hosts = data.get("failed_hosts") or {}

    host_names = [row["Host"] for row in summary_rows]
    adapters_by_host = {
        host_name: [record["summary"]["Adapter"] for record in adapter_records_by_host[host_name]]
        for host_name in host_names
    }

    generated_at = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    # old_hosts (--compare-with) ja foi lido antes da conexao, para que a pagina
    # "Resumo do Host" possa colorir os paths novos/removidos.
    builder = SiteBuilder(cluster_name, generated_at=generated_at, vcenter_host=vcenter_host,
                          datacenter_name=data.get("datacenter_name"))
    for host_name in host_names:
        builder.register_host(host_name, adapters_by_host[host_name])

    add_index_page(builder, summary_rows, device_rows_by_host)
    debug_print(" Pagina inicial adicionada ao relatorio.", 2)

    for host_name in host_names:
        records = adapter_records_by_host[host_name]

        old_devices_by_canonical = None
        if host_name in old_hosts:
            old_devices_by_canonical = {d["canonical_name"]: d for d in old_hosts[host_name]}

        add_host_summary_page(builder, device_rows_by_host[host_name], host_name, old_devices_by_canonical)
        add_storage_adapters_page(builder, [record["summary"] for record in records], host_name)
        add_storage_devices_page(builder, device_rows_by_host[host_name], host_name)
        for record in records:
            add_adapter_detail_page(builder, record, host_name)
        debug_print(f"   - Paginas do host {host_name} adicionadas ao relatorio.", 2)

    # Hosts com falha na coleta ficam fora do payload embutido: se este relatorio for
    # usado como baseline, eles nao aparecem como "sem LUNs".
    builder.set_raw_data(
        build_raw_data(
            cluster_name,
            generated_at,
            {name: rows for name, rows in device_rows_by_host.items() if name not in failed_hosts},
        )
    )

    divergent_hosts: list[str] = []
    if old_hosts:
        collected_hosts = [name for name in host_names if name not in failed_hosts]
        hosts_only_before = sorted(set(old_hosts) - set(host_names))
        hosts_only_after = sorted(set(collected_hosts) - set(old_hosts))
        comparison_by_host = {
            host_name: compare_host_devices(old_hosts[host_name], _normalize_device_rows(device_rows_by_host[host_name]))
            for host_name in collected_hosts
            if host_name in old_hosts
        }
        divergent_hosts = sorted(name for name, c in comparison_by_host.items() if not c["ok"])

        if comparison_by_host:
            add_validation_page(builder, comparison_by_host, hosts_only_before, hosts_only_after, failed_hosts)
            ok_count = sum(1 for c in comparison_by_host.values() if c["ok"])
            debug_print(
                f" Pagina de validacao adicionada: {ok_count}/{len(comparison_by_host)} host(s) sem divergencias.", 1
            )
        else:
            debug_print(" Nenhum host em comum entre os dois relatorios; validacao nao gerada.", 1)

    html = builder.render(page_title=f"VMware Analyzer - Paths Validation - {cluster_name}")
    output_path = _unique_report_path(cluster_name)
    output_path.write_text(html, encoding="utf-8")
    return {"path": output_path, "divergent_hosts": divergent_hosts, "failed_hosts": failed_hosts}
