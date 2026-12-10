"""
Camada de compatibilidade para conexao ao vCenter / ESXi.

O pyVmomi 9.x removeu o pacote 'pyVim' (que fornecia
'pyVim.connect.SmartConnect' / 'Disconnect'). Este modulo reimplementa
SmartConnect / Disconnect usando apenas primitivas presentes no pyVmomi
(SoapStubAdapter + vim.ServiceInstance), funcionando tanto no pyVmomi 8.x
quanto no 9.x.

A negociacao de versao replica o comportamento do SmartConnect original:
le '/sdk/vimServiceVersions.xml' do servidor e escolhe a versao da API mais
recente, dentre as suportadas pelo cliente (pyVmomi instalado), que o servidor
tambem suporta. Assim funciona contra vCenters antigos e novos.
"""

import ssl
import urllib.request
import xml.etree.ElementTree as ET

from pyVmomi import vim, VmomiSupport
from pyVmomi.SoapAdapter import SoapStubAdapter

# vSphere 6.5: amplamente suportado. Usado apenas se a negociacao falhar.
_FALLBACK_VERSION = "vim.version.version11"


def _local(tag):
    """Nome local do elemento, ignorando namespace XML."""
    return tag.rsplit("}", 1)[-1]


def _norm_ns(name):
    """Normaliza um namespace removendo o prefixo 'urn:'."""
    if not name:
        return ""
    name = name.strip()
    return name[4:] if name.startswith("urn:") else name


def _fetch_server_versions(host, port, path, ssl_context, timeout=20):
    """Le vimServiceVersions.xml e retorna {namespace: set(versionIds)}."""
    url = "https://{0}:{1}{2}/vimServiceVersions.xml".format(host, int(port), path)
    request = urllib.request.Request(url)
    with urllib.request.urlopen(request, context=ssl_context, timeout=timeout) as resp:
        data = resp.read()

    root = ET.fromstring(data)
    result = {}
    for ns_el in root:
        if _local(ns_el.tag) != "namespace":
            continue
        name = None
        versions = set()
        for child in ns_el:
            local = _local(child.tag)
            if local == "name":
                name = _norm_ns((child.text or "").strip())
            elif local == "version":
                if child.text:
                    versions.add(child.text.strip())
            elif local == "priorVersions":
                for v_el in child:
                    if _local(v_el.tag) == "version" and v_el.text:
                        versions.add(v_el.text.strip())
        if name:
            result[name] = versions
    return result


def _negotiate_version(host, port, path, ssl_context):
    """Melhor versao da API vim25 comum entre cliente e servidor (ou None)."""
    try:
        server = _fetch_server_versions(host, port, path, ssl_context)
    except Exception:
        return None
    if not server:
        return None

    preferred = VmomiSupport.GetServiceVersions("vim25")  # mais novo -> mais antigo
    version_id_map = getattr(VmomiSupport, "versionIdMap", {})
    for version in preferred:
        namespace = _norm_ns(VmomiSupport.GetWsdlNamespace(version))
        version_id = str(version_id_map.get(version, "")).strip()
        if namespace in server and version_id and version_id in server[namespace]:
            return version
    return None


def SmartConnect(host="localhost", user="root", pwd="", port=443,
                 sslContext=None, path="/sdk"):
    """Conecta ao vCenter/ESXi e retorna um vim.ServiceInstance autenticado.

    Assinatura compativel com o uso do projeto:
        SmartConnect(host=, user=, pwd=, port=, sslContext=)
    """
    if sslContext is None:
        sslContext = ssl.create_default_context()
        sslContext.check_hostname = False
        sslContext.verify_mode = ssl.CERT_NONE

    version = _negotiate_version(host, port, path, sslContext) or _FALLBACK_VERSION

    stub = SoapStubAdapter(
        host=host,
        port=int(port),
        path=path,
        version=version,
        sslContext=sslContext,
    )
    service_instance = vim.ServiceInstance("ServiceInstance", stub)
    content = service_instance.RetrieveContent()
    content.sessionManager.Login(user, pwd)
    return service_instance


def Disconnect(service_instance):
    """Encerra a sessao do ServiceInstance, se possivel."""
    if service_instance is None:
        return
    try:
        service_instance.content.sessionManager.Logout()
    except Exception:
        pass
