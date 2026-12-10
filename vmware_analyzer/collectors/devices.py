"""Dispositivos virtuais das VMs (--with-devices): CD/DVD, discos, controladoras e NICs."""

from pyVmomi import vim

from ..util import safe_get_value


def _extrair_info_cdrom(dev):
    """Coleta as informacoes de uma unidade de CD/DVD virtual (vim.vm.device.VirtualCdrom).

    Campos VMware API usados:
      - device.deviceInfo.label                (Nome do dispositivo)
      - device.connectable.connected            (Conectado ou nao)
      - device.backing (tipo)                   (ISO / Client Device / Host Device)
      - backing.fileName (quando IsoBackingInfo) (Caminho da ISO montada)
    """
    label = ''
    try:
        info = getattr(dev, 'deviceInfo', None)
        label = safe_get_value(getattr(info, 'label', ''), 'string') if info else ''
    except Exception:
        label = ''
    connected = False
    try:
        connectable = getattr(dev, 'connectable', None)
        connected = bool(getattr(connectable, 'connected', False)) if connectable else False
    except Exception:
        connected = False
    backing = getattr(dev, 'backing', None)
    backing_type = 'Desconhecido'
    iso_path = ''
    try:
        if isinstance(backing, vim.vm.device.VirtualCdrom.IsoBackingInfo):
            backing_type = 'ISO'
            iso_path = safe_get_value(getattr(backing, 'fileName', ''), 'string')
        elif isinstance(backing, vim.vm.device.VirtualCdrom.RemotePassthroughBackingInfo):
            backing_type = 'Client Device'
        elif isinstance(backing, vim.vm.device.VirtualCdrom.RemoteAtapiBackingInfo):
            backing_type = 'Host Device (Remote)'
        elif isinstance(backing, vim.vm.device.VirtualCdrom.AtapiBackingInfo):
            backing_type = 'Host Device'
    except Exception:
        pass
    return {
        'label': label or 'CD/DVD Drive',
        'connected': connected,
        'backing_type': backing_type,
        'iso_path': iso_path,
    }


def _rotulo_controlador_disco(dev):
    """Retorna (tipo_label, node_prefix) para uma controladora de disco (SCSI/SATA/IDE/NVMe)."""
    if isinstance(dev, vim.vm.device.ParaVirtualSCSIController):
        return 'VMware Paravirtual', 'SCSI'
    if isinstance(dev, vim.vm.device.VirtualLsiLogicSASController):
        return 'LSI Logic SAS', 'SCSI'
    if isinstance(dev, vim.vm.device.VirtualLsiLogicController):
        return 'LSI Logic Parallel', 'SCSI'
    if isinstance(dev, vim.vm.device.VirtualBusLogicController):
        return 'BusLogic Parallel', 'SCSI'
    if isinstance(dev, vim.vm.device.VirtualAHCIController):
        return 'AHCI', 'SATA'
    if isinstance(dev, vim.vm.device.VirtualSATAController):
        return 'SATA', 'SATA'
    if isinstance(dev, vim.vm.device.VirtualIDEController):
        return 'IDE', 'IDE'
    if isinstance(dev, vim.vm.device.VirtualNVMEController):
        return 'NVMe', 'NVMe'
    return 'Desconhecido', '?'


def _extrair_info_controladora(dev):
    """Coleta as informacoes de uma controladora de disco virtual.

    Campos VMware API usados:
      - device.deviceInfo.label   (Nome/numero da controladora)
      - tipo da classe do device  (VMware Paravirtual / LSI Logic SAS / etc.)
      - device.sharedBus          (Bus Sharing: None / Physical / Virtual)
    """
    label = ''
    try:
        info = getattr(dev, 'deviceInfo', None)
        label = safe_get_value(getattr(info, 'label', ''), 'string') if info else ''
    except Exception:
        label = ''
    tipo_label, _ = _rotulo_controlador_disco(dev)
    bus_sharing = '-'
    try:
        shared = getattr(dev, 'sharedBus', None)
        if shared is not None:
            s = str(shared)
            if '.' in s:
                s = s.split('.')[-1]
            bus_sharing = {
                'noSharing': 'None', 'physicalSharing': 'Physical', 'virtualSharing': 'Virtual',
            }.get(s, s)
    except Exception:
        pass
    return {
        'label': label or 'Controller',
        'type': tipo_label,
        'bus_sharing': bus_sharing,
    }


def _build_disk_usage_by_key(vm):
    """Mapeia device key (VirtualDisk) -> tamanho em uso no datastore (bytes), somando os
    arquivos (.vmdk de dados + deltas de snapshot) referenciados pela cadeia do disco.

    Campos VMware API usados:
      - vm.layoutEx.disk[].key             (device key do VirtualDisk correspondente)
      - vm.layoutEx.disk[].chain[].fileKey  (chaves dos arquivos que compoem o disco)
      - vm.layoutEx.file[].key / .size      (tamanho em bytes de cada arquivo)
    """
    result = {}
    try:
        layout_ex = getattr(vm, 'layoutEx', None)
        if layout_ex is None:
            return result
        file_size_by_key = {}
        for f in (getattr(layout_ex, 'file', []) or []):
            try:
                file_size_by_key[int(getattr(f, 'key', -1))] = safe_get_value(getattr(f, 'size', 0), 'number')
            except Exception:
                continue
        for disk_layout in (getattr(layout_ex, 'disk', []) or []):
            try:
                dkey = getattr(disk_layout, 'key', None)
                if dkey is None:
                    continue
                total_bytes = 0
                for chain in (getattr(disk_layout, 'chain', []) or []):
                    for fk in (getattr(chain, 'fileKey', []) or []):
                        try:
                            total_bytes += file_size_by_key.get(int(fk), 0)
                        except Exception:
                            continue
                result[int(dkey)] = total_bytes
            except Exception:
                continue
    except Exception:
        pass
    return result


def _extrair_info_disco(dev, controllers_by_key, disk_usage_by_key=None):
    """Coleta as informacoes de um disco virtual (vim.vm.device.VirtualDisk).

    Campos VMware API usados:
      - device.deviceInfo.label                          (Nome do disco)
      - device.capacityInKB                               (Provisionado)
      - vm.layoutEx (via disk_usage_by_key)               (Em Uso, ver _build_disk_usage_by_key)
      - backing.thinProvisioned / backing.eagerlyScrub    (Type)
      - backing.sharing                                    (Sharing)
      - backing.fileName                                   (Disk File)
      - backing.diskMode                                   (Disk Mode)
      - device.controllerKey + device.unitNumber           (Virtual Device Node)
    """
    label = ''
    try:
        info = getattr(dev, 'deviceInfo', None)
        label = safe_get_value(getattr(info, 'label', ''), 'string') if info else ''
    except Exception:
        label = ''
    cap_kb = safe_get_value(getattr(dev, 'capacityInKB', 0), 'number')
    provisioned_gb = round(cap_kb / (1024 ** 2), 2) if cap_kb else 0
    used_gb = 0
    try:
        dev_key = getattr(dev, 'key', None)
        used_bytes = (disk_usage_by_key or {}).get(dev_key, 0) if dev_key is not None else 0
        used_gb = round(used_bytes / (1024 ** 3), 2) if used_bytes else 0
    except Exception:
        used_gb = 0
    backing = getattr(dev, 'backing', None)
    tipo = 'Desconhecido'
    sharing = '-'
    disk_file = ''
    disk_mode = '-'
    try:
        if isinstance(backing, vim.vm.device.VirtualDisk.RawDiskMappingVer1BackingInfo):
            compat = safe_get_value(getattr(backing, 'compatibilityMode', ''), 'string') or ''
            tipo = 'Raw Device Mapping (Physical)' if 'physical' in compat else 'Raw Device Mapping (Virtual)'
            disk_file = safe_get_value(getattr(backing, 'fileName', ''), 'string')
        elif isinstance(backing, vim.vm.device.VirtualDisk.FlatVer2BackingInfo):
            thin = bool(getattr(backing, 'thinProvisioned', False))
            eager = getattr(backing, 'eagerlyScrub', None)
            if thin:
                tipo = 'Thin Provision'
            elif eager is True:
                tipo = 'Thick Provision Eager Zeroed'
            elif eager is False:
                tipo = 'Thick Provision Lazy Zeroed'
            else:
                tipo = 'Thick Provision'
            disk_file = safe_get_value(getattr(backing, 'fileName', ''), 'string')
        elif backing is not None:
            disk_file = safe_get_value(getattr(backing, 'fileName', ''), 'string')
    except Exception:
        pass
    try:
        share_val = getattr(backing, 'sharing', None) if backing else None
        if share_val is not None:
            s = str(share_val)
            if '.' in s:
                s = s.split('.')[-1]
            sharing = {'sharingNone': 'No sharing', 'sharingMultiWriter': 'Multi-writer'}.get(s, s)
    except Exception:
        pass
    try:
        mode_val = getattr(backing, 'diskMode', None) if backing else None
        if mode_val:
            s = str(mode_val)
            if '.' in s:
                s = s.split('.')[-1]
            disk_mode = {
                'persistent': 'Dependent',
                'independent_persistent': 'Independent - Persistent',
                'independent_nonpersistent': 'Independent - Nonpersistent',
                'nonpersistent': 'Nonpersistent',
                'undoable': 'Undoable',
                'append': 'Append',
            }.get(s, s)
    except Exception:
        pass
    device_node = '-'
    try:
        ckey = getattr(dev, 'controllerKey', None)
        unit = getattr(dev, 'unitNumber', None)
        ctrl = controllers_by_key.get(ckey) if ckey is not None else None
        if ctrl and unit is not None:
            device_node = f"{ctrl['node_prefix']}({ctrl['bus_number']}:{unit})"
    except Exception:
        pass
    return {
        'label': label or 'Hard Disk',
        'size_gb': provisioned_gb,
        'provisioned_gb': provisioned_gb,
        'used_gb': used_gb,
        'type': tipo,
        'sharing': sharing,
        'disk_file': disk_file,
        'disk_mode': disk_mode,
        'device_node': device_node,
    }


def _rotulo_tipo_placa_rede(dev):
    """Retorna o rotulo do tipo de adaptador de rede virtual (Adapter Type)."""
    if isinstance(dev, vim.vm.device.VirtualVmxnet3):
        return 'VMXNET 3'
    if isinstance(dev, vim.vm.device.VirtualVmxnet2):
        return 'VMXNET 2 (Enhanced)'
    if isinstance(dev, vim.vm.device.VirtualVmxnet):
        return 'VMXNET'
    if isinstance(dev, vim.vm.device.VirtualE1000e):
        return 'E1000E'
    if isinstance(dev, vim.vm.device.VirtualE1000):
        return 'E1000'
    if isinstance(dev, vim.vm.device.VirtualPCNet32):
        return 'PCNet32'
    if isinstance(dev, vim.vm.device.VirtualSriovEthernetCard):
        return 'SR-IOV'
    return 'Desconhecido'


def _build_guest_net_by_key(guest):
    """Mapeia device key -> dados de guest.net (IP(s) e status de link), usados para
    complementar os adaptadores de rede coletados via hardware.device.

    Campos VMware API usados:
      - guest.net[].deviceConfigId  (chave do device correspondente)
      - guest.net[].ipAddress       (IP(s) reportado(s) pelo VMware Tools)
    """
    result = {}
    try:
        net_list = getattr(guest, 'net', []) or []
        for n in net_list:
            key = getattr(n, 'deviceConfigId', None)
            if key is not None:
                result[key] = {
                    'ipAddress': [ip for ip in (getattr(n, 'ipAddress', []) or []) if ip],
                }
    except Exception:
        pass
    return result


def _extrair_info_nic(dev, guest_net_by_key):
    """Coleta as informacoes de um adaptador de rede virtual (vim.vm.device.VirtualEthernetCard).

    Campos VMware API usados:
      - device.deviceInfo.label      (Nome do adaptador de rede)
      - device.connectable.connected (Conectado ou nao)
      - tipo da classe do device     (Adapter Type: VMXNET 3 / E1000 / etc.)
      - device.macAddress            (MAC Address)
      - device.backing (tipo)        (Network / Port Group)
      - backing.port.portKey         (Port ID, quando ligado a um vDS)
      - guest.net[].ipAddress        (IP Address, via VMware Tools)
    """
    label = ''
    try:
        info = getattr(dev, 'deviceInfo', None)
        label = safe_get_value(getattr(info, 'label', ''), 'string') if info else ''
    except Exception:
        label = ''
    connected = False
    try:
        connectable = getattr(dev, 'connectable', None)
        connected = bool(getattr(connectable, 'connected', False)) if connectable else False
    except Exception:
        connected = False
    mac_address = ''
    try:
        mac_address = safe_get_value(getattr(dev, 'macAddress', ''), 'string')
    except Exception:
        mac_address = ''
    backing = getattr(dev, 'backing', None)
    port_id = ''
    network_name = ''
    try:
        if isinstance(backing, vim.vm.device.VirtualEthernetCard.DistributedVirtualPortBackingInfo):
            port = getattr(backing, 'port', None)
            port_id = safe_get_value(getattr(port, 'portKey', ''), 'string') if port else ''
        elif isinstance(backing, vim.vm.device.VirtualEthernetCard.OpaqueNetworkBackingInfo):
            network_name = safe_get_value(getattr(backing, 'opaqueNetworkId', ''), 'string')
        if isinstance(backing, vim.vm.device.VirtualEthernetCard.NetworkBackingInfo):
            network_name = safe_get_value(getattr(backing, 'deviceName', ''), 'string')
    except Exception:
        pass
    ip_addresses = []
    try:
        key = getattr(dev, 'key', None)
        nic_info = guest_net_by_key.get(key) if key is not None else None
        if nic_info:
            ip_addresses = nic_info.get('ipAddress') or []
    except Exception:
        ip_addresses = []
    return {
        'label': label or 'Network Adapter',
        'connected': connected,
        'adapter_type': _rotulo_tipo_placa_rede(dev),
        'mac_address': mac_address or '-',
        'port_id': port_id or '-',
        'network_name': network_name or '-',
        'ip_addresses': ip_addresses,
    }
