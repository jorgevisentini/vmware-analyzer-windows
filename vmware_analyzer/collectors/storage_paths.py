"""Coleta de adapters (HBAs), devices (LUNs) e paths de storage dos hosts de um cluster.

Usada pelo subcomando paths-validation. Portada do projeto vmware-paths-validation-windows.
No pyVmomi cada acesso a uma propriedade de um managed object e uma chamada ao vCenter;
por isso `host.config` (grande) e lido uma unica vez por host.
"""

import re

from pyVmomi import vim

from ..log import LOGGER, debug_print

HOST_COLLECTION_ERROR = "erro na coleta"
HOST_CONNECTION_STATE = {
    vim.HostSystem.ConnectionState.connected: "connected",
    vim.HostSystem.ConnectionState.disconnected: "disconnected",
    vim.HostSystem.ConnectionState.notResponding: "notResponding",
}
HOST_POWER_STATE = {
    vim.HostSystem.PowerState.poweredOn: "poweredOn",
    vim.HostSystem.PowerState.poweredOff: "poweredOff",
    vim.HostSystem.PowerState.standBy: "standBy",
    vim.HostSystem.PowerState.unknown: "unknown",
}
HOST_SUMMARY_COLUMNS = [
    "Cluster",
    "Host",
    "LUNs",
    "Paths",
    "Estado de Conexao",
    "Power State",
    "Hypervisor",
    "Vendor",
    "Model",
]
_RUNTIME_NAME_RE = re.compile(r":C\d+:T(\d+):L(\d+)$")


def find_cluster(content, cluster_name: str):
    view = content.viewManager.CreateContainerView(
        content.rootFolder, [vim.ClusterComputeResource], True
    )
    try:
        for cluster in view.view:
            if cluster.name == cluster_name:
                return cluster
    finally:
        view.Destroy()
    return None


def list_clusters(content) -> list:
    """Retorna todos os clusters do vCenter, ordenados por nome."""
    view = content.viewManager.CreateContainerView(
        content.rootFolder, [vim.ClusterComputeResource], True
    )
    try:
        clusters = list(view.view)
    finally:
        view.Destroy()
    return sorted(clusters, key=lambda cluster: cluster.name)


def list_available_clusters(content) -> list[str]:
    return [cluster.name for cluster in list_clusters(content)]


def collect_host_summary(cluster_name: str, host_name: str, host) -> dict:
    """
    Coleta os dados gerais do host a partir de `host.summary` (uma unica
    chamada ao vCenter). No pyVmomi cada acesso a uma propriedade de um
    managed object (ex: host.config, host.hardware) e uma ida ao vCenter que
    traz o objeto inteiro — host.config e host.hardware sao bem grandes.
    """
    summary = host.summary
    runtime = summary.runtime if summary is not None else None

    connection_state = power_state = "N/A"
    if runtime is not None:
        connection_state = HOST_CONNECTION_STATE.get(runtime.connectionState, str(runtime.connectionState))
        power_state = HOST_POWER_STATE.get(runtime.powerState, str(runtime.powerState))

    # Hypervisor: versao e build do ESXi, no mesmo formato do inventory (ex.: "8.0.3, 25067014")
    hypervisor = vendor = model = "N/A"
    product = summary.config.product if summary is not None and summary.config is not None else None
    if product is not None:
        parts = (str(product.version or "").strip(), str(product.build or "").strip())
        hypervisor = ", ".join(part for part in parts if part) or "N/A"
    hardware = summary.hardware if summary is not None else None
    if hardware is not None:
        vendor = hardware.vendor or "N/A"
        model = hardware.model or "N/A"

    return {
        "Cluster": cluster_name,
        "Host": host_name,
        "Estado de Conexao": connection_state,
        "Power State": power_state,
        "Hypervisor": hypervisor,
        "Vendor": vendor,
        "Model": model,
    }


def _format_wwn(wwn) -> str:
    if not wwn:
        return "N/A"
    # A API devolve o WWN como xsd:long (64 bits COM sinal): WWNs com o bit
    # mais alto ligado chegam negativos. A mascara converte para sem sinal.
    hex_str = format(int(wwn) & 0xFFFFFFFFFFFFFFFF, "016x")
    return ":".join(hex_str[i : i + 2] for i in range(0, 16, 2))


def _hba_type_label(hba) -> str:
    if isinstance(hba, vim.host.FibreChannelOverEthernetHba):
        return "FCoE"
    if isinstance(hba, vim.host.FibreChannelHba):
        return "Fibre Channel"
    if isinstance(hba, vim.host.InternetScsiHba):
        return "iSCSI Software Adapter" if hba.isSoftwareBased else "iSCSI"
    if isinstance(hba, vim.host.SerialAttachedHba):
        return "SAS"
    if isinstance(hba, vim.host.BlockHba):
        return "Block SCSI"
    if isinstance(hba, vim.host.ParallelScsiHba):
        return "Parallel SCSI"
    if isinstance(hba, vim.host.RdmaHba):
        return "RDMA"
    if isinstance(hba, vim.host.PcieHba):
        return "PCIe"
    if isinstance(hba, vim.host.TcpHba):
        return "TCP/IP"
    return getattr(hba, "driver", None) or type(hba).__name__.rsplit(".", 1)[-1]


def _hba_identifier(hba) -> str:
    if isinstance(hba, vim.host.FibreChannelHba):
        return _format_wwn(hba.portWorldWideName)
    if isinstance(hba, vim.host.InternetScsiHba):
        return hba.iScsiName or "N/A"
    if isinstance(hba, vim.host.SerialAttachedHba):
        return hba.nodeWorldWideName or "N/A"
    return "N/A"


def _path_target_identifier(transport) -> str:
    if transport is None:
        return "N/A"
    if isinstance(transport, vim.host.FibreChannelTargetTransport):
        return _format_wwn(transport.portWorldWideName)
    if isinstance(transport, vim.host.InternetScsiTargetTransport):
        return transport.iScsiName or "N/A"
    return "N/A"


def _format_capacity(scsi_lun) -> str:
    if isinstance(scsi_lun, vim.host.ScsiDisk) and scsi_lun.capacity:
        total_bytes = scsi_lun.capacity.block * scsi_lun.capacity.blockSize
        return f"{total_bytes / (1024 ** 3):.2f} GB"
    return "N/A"


def _datastore_extents(datastore, cache: dict | None) -> tuple[str, list[str]] | None:
    """
    Retorna (nome do datastore, diskNames dos extents VMFS) ou None se o
    datastore nao for VMFS/nao puder ser lido. Usa `cache` (por moId) para nao
    reconsultar `datastore.info` de datastores compartilhados entre os hosts
    do cluster (cada acesso e uma ida ao vCenter).
    """
    key = getattr(datastore, "_moId", None)
    if cache is not None and key is not None and key in cache:
        return cache[key]

    result = None
    try:
        info = datastore.info
    except Exception:
        info = None
    vmfs = getattr(info, "vmfs", None) if info is not None else None
    if vmfs and vmfs.extent:
        name = getattr(info, "name", None) or "N/A"
        result = (name, [extent.diskName for extent in vmfs.extent])

    if cache is not None and key is not None:
        cache[key] = result
    return result


def _build_datastore_by_diskname(host, datastore_cache: dict | None = None) -> dict[str, str]:
    """Mapeia canonicalName de um device -> nome(s) de datastore VMFS que o utilizam como extent."""
    mapping: dict[str, set[str]] = {}
    for datastore in host.datastore or []:
        extents = _datastore_extents(datastore, datastore_cache)
        if extents is None:
            continue
        name, disk_names = extents
        for disk_name in disk_names:
            mapping.setdefault(disk_name, set()).add(name)
    return {disk_name: ", ".join(sorted(names)) for disk_name, names in mapping.items()}


def _describe_scsi_lun(scsi_lun, fallback_key: str | None, datastore_by_diskname: dict) -> dict:
    """
    Campos comuns de exibicao de um device (ScsiLun), usados tanto na visao
    por adapter quanto na visao Storage Devices. `fallback_key` e usado como
    canonicalName quando a key nao pode ser resolvida para um ScsiLun.
    """
    canonical_name = scsi_lun.canonicalName if scsi_lun else (fallback_key or "N/A")
    display_name = (scsi_lun.displayName if scsi_lun and scsi_lun.displayName else canonical_name) or "N/A"
    return {
        "canonical_name": canonical_name,
        "name": display_name,
        "capacity": _format_capacity(scsi_lun) if scsi_lun else "N/A",
        "datastore": datastore_by_diskname.get(canonical_name, "N/A"),
        "operational_state": (
            ", ".join(scsi_lun.operationalState) if scsi_lun and scsi_lun.operationalState else "N/A"
        ),
    }


def _path_status(path, default: str) -> str:
    """Estado do path: prefere `state` (pathState esta obsoleto desde o vSphere 4.0)."""
    return getattr(path, "state", None) or getattr(path, "pathState", None) or default


def _lun_sort_key(lun, name) -> tuple:
    """Ordena por numero de LUN (numericamente: 2 antes de 10); LUNs sem numero ('N/A') vao para o fim."""
    if isinstance(lun, int):
        return (0, lun, str(name))
    if isinstance(lun, str) and lun.isdigit():
        return (0, int(lun), str(name))
    return (1, 0, str(name))


def collect_adapter_devices(interface, scsi_lun_by_key: dict, datastore_by_diskname: dict) -> list[dict]:
    """Lista os devices (LUNs) unicos visiveis atraves de um adaptador (via topologia SCSI)."""
    rows = []
    seen_keys = set()
    for target in (interface.target if interface else []) or []:
        for topo_lun in target.lun or []:
            if topo_lun.scsiLun is None:
                continue
            lun_key = str(topo_lun.scsiLun)
            if lun_key in seen_keys:
                continue
            seen_keys.add(lun_key)

            info = _describe_scsi_lun(scsi_lun_by_key.get(lun_key), lun_key, datastore_by_diskname)
            rows.append(
                {
                    "LUN": topo_lun.lun,
                    "Name": info["name"],
                    "Capacity": info["capacity"],
                    "Datastore": info["datastore"],
                    "Operation State": info["operational_state"],
                }
            )

    rows.sort(key=lambda r: _lun_sort_key(r["LUN"], r["Name"]))
    return rows


def collect_adapter_paths(hba, storage, scsi_lun_by_key: dict) -> list[dict]:
    """Lista os caminhos (paths) de multipathing que passam por um adaptador especifico."""
    rows = []
    if not storage.multipathInfo or not storage.multipathInfo.lun:
        return rows

    for logical_unit in storage.multipathInfo.lun:
        device_key = str(logical_unit.lun) if logical_unit.lun is not None else None
        scsi_lun = scsi_lun_by_key.get(device_key) if device_key else None
        device_name = scsi_lun.canonicalName if scsi_lun else (device_key or "N/A")

        for path in logical_unit.path or []:
            if str(path.adapter) != hba.key:
                continue

            match = _RUNTIME_NAME_RE.search(path.name or "")
            lun_number = match.group(2) if match else "N/A"

            target_id = _path_target_identifier(path.transport)
            if target_id == "N/A" and match:
                target_id = f"T{match.group(1)}"

            status = _path_status(path, "N/A")

            rows.append(
                {
                    "LUN": lun_number,
                    "Runtime Name": path.name,
                    "Target": target_id,
                    "Status": status,
                    "Device": device_name,
                }
            )

    rows.sort(key=lambda r: r["Runtime Name"] or "")
    return rows


def collect_host_storage_adapters(storage, datastore_by_diskname: dict) -> list[dict]:
    """
    Coleta os adaptadores de armazenamento (HBAs) de um host a partir do seu
    `host.config.storageDevice` (lido uma unica vez pelo chamador). Retorna uma
    lista de registros, cada um com:
      - "summary": dict com as colunas exibidas na pagina "Storage Adapters"
      - "devices": lista de devices visiveis atraves do adaptador
      - "paths": lista de paths de multipathing atraves do adaptador

    Campos marcados como "link" na API do vCenter (ex: ScsiTopology.Interface.adapter,
    ScsiTopology.Lun.scsiLun, MultipathInfo.LogicalUnit.lun) nao trazem o
    objeto completo: vem como um 'Link' (subclasse de str) contendo apenas a
    'key' do objeto referenciado, que precisa ser resolvida contra a lista
    completa (hostBusAdapter/scsiLun).
    """
    if storage is None or not storage.hostBusAdapter:
        return []

    scsi_lun_by_key = {lun.key: lun for lun in (storage.scsiLun or [])}

    topology_by_key = {}
    if storage.scsiTopology and storage.scsiTopology.adapter:
        for interface in storage.scsiTopology.adapter:
            if interface.adapter is not None:
                topology_by_key[str(interface.adapter)] = interface

    records = []
    for hba in storage.hostBusAdapter:
        interface = topology_by_key.get(hba.key)
        targets = interface.target if (interface and interface.target) else []

        device_rows = collect_adapter_devices(interface, scsi_lun_by_key, datastore_by_diskname)
        path_rows = collect_adapter_paths(hba, storage, scsi_lun_by_key)

        summary = {
            "Adapter": hba.device,
            "Model": hba.model or "N/A",
            "Type": _hba_type_label(hba),
            "Status": hba.status or "N/A",
            "Identifier": _hba_identifier(hba),
            "Targets": len(targets),
            "Devices": len(device_rows),
            "Paths": len(path_rows),
        }
        records.append({"summary": summary, "devices": device_rows, "paths": path_rows})

    records.sort(key=lambda r: r["summary"]["Adapter"])
    return records


def _build_lun_number_by_device_key(storage) -> dict[str, int]:
    """Mapeia a key (link) de um ScsiLun -> numero de LUN, a partir da topologia SCSI."""
    mapping: dict[str, int] = {}
    if storage.scsiTopology and storage.scsiTopology.adapter:
        for interface in storage.scsiTopology.adapter:
            for target in interface.target or []:
                for topo_lun in target.lun or []:
                    if topo_lun.scsiLun is None:
                        continue
                    mapping.setdefault(str(topo_lun.scsiLun), topo_lun.lun)
    return mapping


def collect_host_storage_devices(storage, datastore_by_diskname: dict) -> list[dict]:
    """
    Coleta os devices (LUNs) de um host, um registro por device, agregando
    os adaptadores que o enxergam e a quantidade total de paths (baseado em
    storageDevice.multipathInfo). `storage` e o `host.config.storageDevice`
    lido uma unica vez pelo chamador.
    """
    if storage is None or not storage.multipathInfo or not storage.multipathInfo.lun:
        return []

    scsi_lun_by_key = {lun.key: lun for lun in (storage.scsiLun or [])}
    adapter_device_by_key = {hba.key: hba.device for hba in (storage.hostBusAdapter or [])}
    lun_number_by_device_key = _build_lun_number_by_device_key(storage)

    rows = []
    for logical_unit in storage.multipathInfo.lun:
        device_key = str(logical_unit.lun) if logical_unit.lun is not None else None
        scsi_lun = scsi_lun_by_key.get(device_key) if device_key else None
        info = _describe_scsi_lun(scsi_lun, device_key, datastore_by_diskname)

        paths = logical_unit.path or []
        adapters = sorted(
            {adapter_device_by_key.get(str(path.adapter), str(path.adapter)) for path in paths if path.adapter}
        )

        lun_number = lun_number_by_device_key.get(device_key, "N/A")
        if lun_number == "N/A" and paths:
            match = _RUNTIME_NAME_RE.search(paths[0].name or "")
            if match:
                lun_number = int(match.group(2))

        policy = logical_unit.policy.policy if logical_unit.policy else "N/A"
        path_statuses = [_path_status(path, "unknown") for path in paths]
        path_names = [path.name for path in paths if path.name]

        rows.append(
            {
                "LUN": lun_number,
                "Name": info["name"],
                "Capacity": info["capacity"],
                "Datastore": info["datastore"],
                "Operational State": info["operational_state"],
                "Adapter": ", ".join(adapters) if adapters else "N/A",
                "Path Selection Policy": policy,
                "Paths": len(paths),
                # Campos internos (nao aparecem nas colunas da tabela) usados para
                # comparacao de baseline via --compare-with e para a pagina de
                # Resumo do Host (Device x Paths).
                "_canonical_name": info["canonical_name"],
                "_path_statuses": path_statuses,
                "_path_names": path_names,
            }
        )

    rows.sort(key=lambda r: _lun_sort_key(r["LUN"], r["Name"]))
    return rows


def datacenter_do_cluster(cluster) -> str:
    """Nome do Datacenter que contem o cluster (sobe pela hierarquia de pastas); '' se nao encontrado."""
    try:
        node = cluster.parent
        while node is not None and not isinstance(node, vim.Datacenter):
            node = getattr(node, 'parent', None)
        return node.name if node is not None else ''
    except Exception:
        return ''


def collect_cluster(cluster, cluster_name: str, datastore_cache: dict) -> dict:
    """
    Coleta resumo, storage adapters e storage devices de todos os hosts de um
    cluster. Uma falha na coleta de um host nao derruba o cluster: o host
    entra no relatorio com o estado HOST_COLLECTION_ERROR, sem devices, e e
    listado em "failed_hosts" (host -> mensagem de erro).
    """
    debug_print(f" Cluster '{cluster_name}': coletando hosts, storage adapters e storage devices...", 1)
    summary_rows = []
    adapter_records_by_host: dict[str, list[dict]] = {}
    device_rows_by_host: dict[str, list[dict]] = {}
    failed_hosts: dict[str, str] = {}
    for esxi_host in cluster.host:
        # Cada acesso a uma propriedade de managed object no pyVmomi e uma
        # chamada ao vCenter: le nome e config (que e grande) uma vez so.
        try:
            host_name = esxi_host.name
        except Exception:
            host_name = str(getattr(esxi_host, "_moId", None) or "host-desconhecido")
        debug_print(f" Coletando dados do host {host_name}...", 2)
        try:
            summary_row = collect_host_summary(cluster_name, host_name, esxi_host)

            host_config = esxi_host.config
            storage = host_config.storageDevice if host_config is not None else None
            datastore_by_diskname = (
                _build_datastore_by_diskname(esxi_host, datastore_cache) if storage is not None else {}
            )

            adapter_records = collect_host_storage_adapters(storage, datastore_by_diskname)
            device_rows = collect_host_storage_devices(storage, datastore_by_diskname)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            LOGGER.warning(f" Aviso: falha ao coletar o host '{host_name}' do cluster '{cluster_name}': {error}")
            failed_hosts[host_name] = error
            summary_row = {column: "N/A" for column in HOST_SUMMARY_COLUMNS}
            summary_row.update({"Cluster": cluster_name, "Host": host_name, "Estado de Conexao": HOST_COLLECTION_ERROR})
            adapter_records, device_rows = [], []

        adapter_records_by_host[host_name] = adapter_records
        device_rows_by_host[host_name] = device_rows
        summary_row["LUNs"] = len(device_rows)
        summary_row["Paths"] = sum(row["Paths"] for row in device_rows)
        summary_rows.append(summary_row)

    debug_print(f" {len(summary_rows)} host(s) encontrado(s) no cluster '{cluster_name}'.", 1)
    for row in summary_rows:
        adapter_count = len(adapter_records_by_host[row["Host"]])
        device_count = len(device_rows_by_host[row["Host"]])
        debug_print(
            f"   - {row['Host']} ({row['Estado de Conexao']}, {row['Power State']}, "
            f"{adapter_count} storage adapter(s), {device_count} storage device(s))",
            2,
        )

    return {
        "cluster_name": cluster_name,
        "datacenter_name": datacenter_do_cluster(cluster),
        "summary_rows": summary_rows,
        "adapter_records_by_host": adapter_records_by_host,
        "device_rows_by_host": device_rows_by_host,
        "failed_hosts": failed_hosts,
    }
