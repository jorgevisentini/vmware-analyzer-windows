"""Inventario: lista de objetos do vCenter e leitura de propriedades em lote.

No pyVmomi, cada acesso a uma propriedade de um objeto gerenciado (host.hardware,
vm.config...) e uma chamada SOAP ao vCenter. Para evitar milhares de idas e voltas,
obter_todos_objetos() busca de uma vez, via PropertyCollector, apenas as
propriedades que os coletores usam (lista PROPRIEDADES) e entrega cada objeto
envolto em um ObjetoPreCarregado, que responde a partir desse cache.

Qualquer propriedade fora da lista continua funcionando: o proxy cai na leitura
normal do pyVmomi (mesmo resultado, so que com uma chamada a mais). Se a busca
em lote falhar, o tipo afetado simplesmente volta a esse modo.
"""

from pyVmomi import vim, vmodl
from pyVmomi.VmomiSupport import ManagedObject

from .log import debug_print
from .util import safe_get_value

# Propriedades lidas pelos coletores, por tipo. Caminhos aninhados ('hardware.cpuInfo')
# trazem so o trecho necessario de propriedades grandes (host.config, vm.config...).
PROPRIEDADES = {
    vim.Datacenter: ['name'],
    vim.Folder: ['name', 'parent'],
    vim.ClusterComputeResource: [
        'name', 'parent', 'host', 'datastore', 'configurationEx', 'summary',
        'drsRecommendation', 'drsFault'],
    vim.HostSystem: [
        'name', 'vm', 'hardware.cpuInfo', 'hardware.cpuPkg', 'hardware.memorySize',
        'summary.hardware', 'summary.quickStats', 'summary.config.product', 'runtime.connectionState',
        # so as partes de config.storageDevice que a aba LUNs usa (o restante e grande e nao e lido)
        'config.storageDevice.scsiLun', 'config.storageDevice.multipathInfo',
        'config.storageDevice.plugStoreTopology',
        # aba Host Storage
        'config.storageDevice.hostBusAdapter', 'config.storageDevice.scsiTopology',
        # aba Host Network
        'parent', 'config.network', 'configManager.networkSystem'],
    vim.VirtualMachine: [
        'name', 'runtime.powerState', 'runtime.host', 'summary.quickStats.uptimeSeconds',
        'guest.ipAddress', 'guest.guestFullName', 'config.hardware', 'snapshot'],
    vim.Datastore: ['name', 'parent', 'summary', 'vm', 'host', 'capability', 'iormConfiguration', 'info'],
    vim.dvs.VmwareDistributedVirtualSwitch: [
        'name', 'portgroup', 'summary', 'config.host', 'config.uplinkPortPolicy'],
    vim.DistributedVirtualPortgroup: ['name', 'config', 'host', 'vm'],
}
# Somente com --with-devices (IPs por placa de rede).
PROPRIEDADES_VM_DISPOSITIVOS = ['guest.net']
# layoutEx e grande: so para VMs com snapshot (tamanho) ou com --with-devices (espaco em uso).
PROPRIEDADE_LAYOUT = 'layoutEx'
OBJETOS_POR_PAGINA = 250


class _CachePropriedades:
    """Propriedades pre-carregadas por moId e os caminhos pedidos para cada objeto."""

    def __init__(self):
        self.props = {}
        self.caminhos = {}

    def limpar(self):
        self.props.clear()
        self.caminhos.clear()

    def registrar(self, moid, caminhos, props):
        self.caminhos.setdefault(moid, set()).update(caminhos)
        self.props.setdefault(moid, {}).update(props)

    def proxy(self, mo):
        """Envolve o objeto gerenciado no proxy, se ele tiver propriedades no cache."""
        if type(mo) is ObjetoPreCarregado:
            return mo
        moid = getattr(mo, '_moId', None) if isinstance(mo, ManagedObject) else None
        if moid is not None and moid in self.caminhos:
            return ObjetoPreCarregado(mo, self.props[moid], self.caminhos[moid])
        return mo

    def embrulhar(self, valor):
        if type(valor) is ObjetoPreCarregado:
            return valor
        if isinstance(valor, ManagedObject):
            return self.proxy(valor)
        if isinstance(valor, list) and valor and isinstance(valor[0], ManagedObject):
            return [self.proxy(v) for v in valor]
        return valor


_CACHE = _CachePropriedades()


def _ler(obj, props, caminhos, caminho):
    if caminho in props:
        return _CACHE.embrulhar(props[caminho])
    if caminho in caminhos:
        return None  # pedido ao vCenter e nao definido (unset)
    prefixo = caminho + '.'
    if any(c.startswith(prefixo) for c in caminhos):
        return _NoPreCarregado(obj, props, caminhos, caminho)
    valor = obj
    for parte in caminho.split('.'):
        valor = getattr(valor, parte)
    return _CACHE.embrulhar(valor)


class ObjetoPreCarregado:
    """Proxy de um objeto gerenciado do pyVmomi que responde a partir do cache.

    isinstance() continua funcionando (via __class__), assim como str(), == e hash.
    Para passar o objeto a uma chamada da API, use objeto_real().
    """
    __slots__ = ('_obj', '_props', '_caminhos')

    def __init__(self, obj, props, caminhos):
        self._obj = obj
        self._props = props
        self._caminhos = caminhos

    @property
    def __class__(self):
        return self._obj.__class__

    def __getattr__(self, nome):
        if nome.startswith('__'):
            raise AttributeError(nome)
        return _ler(self._obj, self._props, self._caminhos, nome)

    def __repr__(self):
        return repr(self._obj)

    def __str__(self):
        return str(self._obj)

    def __eq__(self, outro):
        return self._obj == objeto_real(outro)

    def __hash__(self):
        return hash(self._obj)


class _NoPreCarregado:
    """Nivel intermediario de um caminho aninhado (ex.: host.hardware de 'hardware.cpuInfo')."""
    __slots__ = ('_obj', '_props', '_caminhos', '_caminho')

    def __init__(self, obj, props, caminhos, caminho):
        self._obj = obj
        self._props = props
        self._caminhos = caminhos
        self._caminho = caminho

    def __getattr__(self, nome):
        if nome.startswith('__'):
            raise AttributeError(nome)
        return _ler(self._obj, self._props, self._caminhos, self._caminho + '.' + nome)

    def __bool__(self):
        # Falso quando nada abaixo deste nivel veio preenchido, como seria com o valor real None.
        prefixo = self._caminho + '.'
        return any(k.startswith(prefixo) and v is not None for k, v in self._props.items())


def objeto_real(obj):
    """Objeto do pyVmomi por tras do proxy (para usar como argumento de chamadas da API)."""
    return obj._obj if type(obj) is ObjetoPreCarregado else obj


def esta_pre_carregado(obj):
    return type(obj) is ObjetoPreCarregado


def nome_objeto(ref):
    """Nome de um objeto gerenciado, usando o cache quando possivel."""
    return safe_get_value(getattr(_CACHE.proxy(ref), 'name', None), 'string')


def _retrieve_props_lote(content, object_set, tipos_caminhos):
    """RetrievePropertiesEx paginado. Retorna [(objeto, {caminho: valor}), ...]."""
    pc = content.propertyCollector
    spec = vmodl.query.PropertyCollector.FilterSpec(
        propSet=[vmodl.query.PropertyCollector.PropertySpec(type=t, all=False, pathSet=list(c))
                 for t, c in tipos_caminhos.items()],
        objectSet=object_set)
    options = vmodl.query.PropertyCollector.RetrieveOptions(maxObjects=OBJETOS_POR_PAGINA)
    resultado = []
    res = pc.RetrievePropertiesEx(specSet=[spec], options=options)
    while res is not None:
        for o in (getattr(res, 'objects', None) or []):
            resultado.append((o.obj, {p.name: p.val for p in (getattr(o, 'propSet', None) or [])}))
        token = getattr(res, 'token', None)
        if not token:
            break
        res = pc.ContinueRetrievePropertiesEx(token=token)
    return resultado


def _registrar(resultado, tipos_caminhos):
    for obj, props in resultado:
        moid = getattr(obj, '_moId', None)
        if not moid:
            continue
        caminhos = set()
        for tipo, lista in tipos_caminhos.items():
            if isinstance(obj, tipo):
                caminhos.update(lista)
        _CACHE.registrar(moid, caminhos, props)
    return len(resultado)


def _pre_carregar_view(content, view, tipos_caminhos):
    """Busca as propriedades de todos os objetos da ContainerView numa unica consulta
    (paginada). Se ela falhar, tenta tipo a tipo; o tipo que falhar fica sem cache."""
    traversal = vmodl.query.PropertyCollector.TraversalSpec(
        name='porView', path='view', skip=False, type=vim.view.ContainerView)
    object_set = [vmodl.query.PropertyCollector.ObjectSpec(obj=view, skip=True, selectSet=[traversal])]
    try:
        return _registrar(_retrieve_props_lote(content, object_set, tipos_caminhos), tipos_caminhos)
    except Exception as e:
        debug_print(f" Aviso: leitura em lote das propriedades falhou ({e}); tentando por tipo.", 1)
    total = 0
    for tipo, caminhos in tipos_caminhos.items():
        try:
            total += _registrar(_retrieve_props_lote(content, object_set, {tipo: caminhos}), {tipo: caminhos})
        except Exception as e:
            debug_print(f" Aviso: leitura em lote de {tipo.__name__} falhou, usando leitura individual: {e}", 1)
    return total


def _pre_carregar_objetos(content, objs, tipo, caminhos):
    """Acrescenta ao cache propriedades extras de uma lista de objetos (ex.: layoutEx)."""
    if not objs:
        return 0
    object_set = [vmodl.query.PropertyCollector.ObjectSpec(obj=objeto_real(o)) for o in objs]
    try:
        return _registrar(_retrieve_props_lote(content, object_set, {tipo: caminhos}), {tipo: caminhos})
    except Exception as e:
        debug_print(f" Aviso: leitura em lote de {', '.join(caminhos)} falhou, usando leitura individual: {e}", 1)
        return 0


def obter_todos_objetos(conexao, with_devices=False):
    try:
        content = conexao.RetrieveContent()
        containerView = content.viewManager.CreateContainerView(
            container=content.rootFolder,
            type=[
                vim.Datacenter,
                vim.Folder,
                vim.ClusterComputeResource,
                vim.HostSystem,
                vim.VirtualMachine,
                vim.Datastore,
                vim.dvs.VmwareDistributedVirtualSwitch,
                vim.DistributedVirtualPortgroup,
            ],
            recursive=True
        )
        all_objects = containerView.view
        _CACHE.limpar()
        _resolve_dc_name._cache.clear()
        tipos = {t: list(c) for t, c in PROPRIEDADES.items()}
        if with_devices:
            tipos[vim.VirtualMachine] += PROPRIEDADES_VM_DISPOSITIVOS
        pre_carregados = _pre_carregar_view(content, containerView, tipos)
        containerView.Destroy()
        debug_print(f" Propriedades pre-carregadas em lote: {pre_carregados} objetos", 1)

        clusters_count = hosts_count = vms_count = datastores_count = 0
        vds_count = dvpg_count = datacenters_count = 0
        hosts_list = []
        datacenters_list = []
        clusters_list = []
        vms_list = []
        datastores_list = []
        vds_list = []
        dvpg_list = []
        for raw in all_objects:
            obj = _CACHE.proxy(raw)
            if isinstance(raw, vim.ClusterComputeResource):
                clusters_count += 1
                clusters_list.append(obj)
            elif isinstance(raw, vim.HostSystem):
                hosts_count += 1
                hosts_list.append(obj)
            elif isinstance(raw, vim.VirtualMachine):
                vms_count += 1
                vms_list.append(obj)
            elif isinstance(raw, vim.Datastore):
                datastores_count += 1
                datastores_list.append(obj)
            elif isinstance(raw, vim.dvs.VmwareDistributedVirtualSwitch):
                vds_count += 1
                vds_list.append(obj)
            elif isinstance(raw, vim.DistributedVirtualPortgroup):
                dvpg_count += 1
                dvpg_list.append(obj)
            elif isinstance(raw, vim.Datacenter):
                datacenters_count += 1
                datacenters_list.append(obj)

        # layoutEx so onde e usado: VMs com snapshot e, com --with-devices, todas.
        com_layout = [vm for vm in vms_list if esta_pre_carregado(vm) and (
            with_devices or vm.snapshot is not None)]
        if com_layout:
            n = _pre_carregar_objetos(content, com_layout, vim.VirtualMachine, [PROPRIEDADE_LAYOUT])
            debug_print(f" layoutEx pre-carregado em lote: {n} VMs", 2)

        debug_print(
            f" Objetos encontrados - Datacenters: {datacenters_count}, Clusters: {clusters_count}, Hosts: {hosts_count}, "
            f"VMs: {vms_count}, Datastores: {datastores_count}, "
            f"vDS: {vds_count}, Port Groups: {dvpg_count}", 1
        )
        return {
            'datacenters': datacenters_count,
            'clusters': clusters_count, 'hosts': hosts_count, 'vms': vms_count, 'datastores': datastores_count,
            'vds': vds_count, 'dvpg': dvpg_count,
            'datacenters_list': datacenters_list,
            'hosts_list': hosts_list, 'clusters_list': clusters_list, 'vms_list': vms_list,
            'datastores_list': datastores_list, 'vds_list': vds_list, 'dvpg_list': dvpg_list,
            'content': content
        }
    except Exception as e:
        debug_print(f" Erro ao obter objetos: {e}", 1)
        return {
            'datacenters': 0,
            'clusters': 0, 'hosts': 0, 'vms': 0, 'datastores': 0, 'vds': 0, 'dvpg': 0,
            'datacenters_list': [],
            'hosts_list': [], 'clusters_list': [], 'vms_list': [], 'datastores_list': [],
            'vds_list': [], 'dvpg_list': [], 'content': None
        }


def _resolve_dc_name(entity, _cache=None):
    """Resolve o nome do Datacenter de um objeto subindo pela cadeia .parent.
    Memoiza por _moId para evitar refetch das pastas intermediarias repetidas."""
    if _cache is None:
        _cache = _resolve_dc_name._cache
    try:
        seen = []
        node = entity
        hops = 0
        while node is not None and hops < 50:
            mid = getattr(node, '_moId', None)
            if mid is not None and mid in _cache:
                name = _cache[mid]
                for s in seen:
                    _cache[s] = name
                return name
            if isinstance(node, vim.Datacenter):
                name = safe_get_value(getattr(node, 'name', None), 'string')
                if mid is not None:
                    _cache[mid] = name
                for s in seen:
                    _cache[s] = name
                return name
            if mid is not None:
                seen.append(mid)
            node = getattr(node, 'parent', None)
            hops += 1
    except Exception:
        pass
    return ''


_resolve_dc_name._cache = {}


def _retrieve_props_batch(content, objs, obj_type, path_set):
    """Busca propriedades de varios objetos em poucas chamadas via PropertyCollector,
    evitando round-trips lazy por objeto. Retorna {moId: {prop: val}}."""
    result = {}
    if not content or not objs:
        return result
    try:
        object_set = [vmodl.query.PropertyCollector.ObjectSpec(obj=objeto_real(o)) for o in objs]
        for obj, props in _retrieve_props_lote(content, object_set, {obj_type: path_set}):
            moid = getattr(obj, '_moId', None)
            if moid:
                result[moid] = props
    except Exception as e:
        debug_print(f" Aviso: PropertyCollector em lote falhou ({obj_type}): {e}", 1)
        return {}
    return result
