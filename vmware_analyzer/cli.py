"""Linha de comando: argumentos, fluxo principal e codigos de saida."""

import argparse
import os
from pathlib import Path

from .collectors.clusters import obter_cluster_ha_drs_evc, obter_clusters_detalhes_paralelo, obter_vmhost_groups, obter_vmhost_rules
from .collectors.datastores import obter_datastores_detalhes_paralelo
from .collectors.hosts import obter_hosts_detalhes_paralelo
from .collectors.luns import obter_luns_hosts_paralelo
from .collectors.network import obter_rede_hosts
from .collectors.snapshots import obter_snapshots_vms_paralelo
from .collectors.storage import obter_storage_hosts
from .collectors.storage_paths import find_cluster, list_available_clusters, list_clusters
from .collectors.storage_paths import collect_cluster as coletar_cluster_paths
from .collectors.vds import obter_vds_detalhes
from .collectors.vms import obter_vms_detalhes_paralelo
from .config import _cfg_bool, _cfg_get, obter_credenciais_vcenter
from .connection import criar_conexao_vcenter
from .history import _montar_registro_historico, _montar_timeline_data, gravar_historico_run, ler_historico
from .inventory import obter_todos_objetos
from .log import LOGGER, configurar_logging, debug_print
from .paths import CONFIG_PATH
from .paths_compare import load_baseline
from .paths_report import TEMPLATE_FILE as PATHS_TEMPLATE, load_template as carregar_template_paths, write_cluster_report
from .payloads import _enriquecer_clusters_com_ha_drs_evc, _enriquecer_clusters_com_vms, _montar_capacity_payload, _montar_disaster_payload, _montar_drs_score_payload, _montar_payload_dashboard, _montar_topology_payload
from .render import gerar_html
from .util import PerfTimer, safe_get_value
from .vsphere_connect import Disconnect


# Codigos de saida do processo
EXIT_OK = 0
EXIT_ERRO = 1          # configuracao incompleta, falha de conexao ou dashboard nao gerado
EXIT_DIVERGENCIA = 3   # paths-validation: relatorio gerado, mas com divergencia ou host com falha na coleta
EXIT_INTERROMPIDO = 130  # Ctrl+C (argumentos invalidos saem com 2, pelo argparse)


def _parse_args(argv=None):
    # Opcoes comuns aos dois subcomandos (log e ajuda), definidas uma unica vez
    comum = argparse.ArgumentParser(add_help=False)
    comum.add_argument('-h', '--help', action='help',
                       help='Exibe esta ajuda e finaliza.')
    verb_grp = comum.add_mutually_exclusive_group()
    verb_grp.add_argument('-v', '--verbose', action='store_true',
                          help='Mensagens detalhadas (o progresso ja e exibido por padrao).')
    verb_grp.add_argument('-q', '--quiet', action='store_true',
                          help='Somente avisos e erros no terminal.')
    comum.add_argument('--log-file', metavar='ARQUIVO',
                       help='Grava o log detalhado no arquivo.')

    parser = argparse.ArgumentParser(
        prog='vmware-analyzer.py',
        description='VMware Analyzer: use um dos subcomandos abaixo. '
                    'Use "vmware-analyzer.py SUBCOMANDO --help" para ver as opcoes de cada um.',
        epilog='Codigos de saida: 0 = sucesso, 1 = erro, 2 = argumentos invalidos, 130 = interrompido.',
        add_help=False,
        allow_abbrev=False,
    )
    parser.add_argument('-h', '--help', action='help',
                        help='Exibe esta ajuda e finaliza.')
    sub = parser.add_subparsers(dest='comando', metavar='SUBCOMANDO')

    inv = sub.add_parser(
        'inventory', parents=[comum], add_help=False, allow_abbrev=False,
        help='Coleta o inventario do vCenter e gera o relatorio HTML em reports/.',
        description='Coleta o inventario do vCenter e gera o relatorio HTML em reports/.',
    )
    inv.add_argument('--with-devices', action='store_true',
                     help='Coleta CD/DVD, discos, controladoras e placas de rede de cada VM (HTML maior).')

    pv = sub.add_parser(
        'paths-validation', parents=[comum], add_help=False, allow_abbrev=False,
        help='Valida adapters, LUNs e paths de storage de um cluster e gera o relatorio HTML em reports/.',
        description='Valida adapters, LUNs e paths de storage de um cluster e gera o relatorio HTML em reports/. '
                    'Com --compare-with, compara com um relatorio anterior (antes/depois de uma migracao de storage).',
        epilog='Codigos de saida: 0 = sucesso, 1 = erro, 2 = argumentos invalidos, '
               '3 = relatorio gerado com divergencia ou host com falha na coleta, 130 = interrompido.',
    )
    pv.add_argument('--cluster', required=True, metavar='NOME',
                    help="Nome exato do cluster no vCenter. Use 'all' para todos os clusters.")
    pv.add_argument('--compare-with', metavar='RELATORIO_ANTERIOR.html',
                    help='Relatorio paths-validation anterior, usado como baseline da comparacao.')
    args = parser.parse_args(argv)
    if args.comando is None:
        # Sem subcomando: mostra a ajuda (em vez de so a mensagem de erro) e sai com 2
        parser.print_help()
        raise SystemExit(2)
    return args


def _conectar_vcenter():
    """Le as credenciais do .conf e abre a sessao no vCenter.

    Retorna (conexao, host, usuario) ou None (o erro ja foi registrado no log).
    """
    host, usuario, senha, porta = obter_credenciais_vcenter()
    verify_ssl = _cfg_bool('vcenter', 'verify_ssl', False)
    ca_file = (_cfg_get('vcenter', 'ca_file', '') or '').strip() or None

    if not all([host, usuario, senha]):
        LOGGER.error(f" Erro: configuracao incompleta. Edite '{CONFIG_PATH}' (host/user/password).")
        return None

    conexao = criar_conexao_vcenter(host, usuario, senha, porta, verify_ssl=verify_ssl, ca_file=ca_file)
    if not conexao:
        LOGGER.error(" Erro: nao foi possivel conectar ao vCenter. Veja a mensagem acima; use -v para mais detalhes.")
        return None
    return conexao, host, usuario


def main(argv=None):
    args = _parse_args(argv)

    # 0 = so avisos e erros, 1 = progresso (padrao), 2 = detalhado
    nivel_log = 0 if args.quiet else 2 if args.verbose else 1
    # --log-file relativo vale a partir da pasta atual
    configurar_logging(nivel_log, os.path.abspath(args.log_file) if args.log_file else None)

    if args.comando == 'paths-validation':
        return _paths_validation(args)

    timer = PerfTimer()
    debug_print(" Iniciando coleta com observabilidade de performance...", 1)

    with_devices = args.with_devices
    conectado = _conectar_vcenter()
    timer.mark("conectar_vcenter")
    if not conectado:
        return EXIT_ERRO
    conexao, VCENTER_HOST, VCENTER_USER = conectado

    # A partir daqui a sessao esta aberta: o finally garante o logout mesmo se
    # a coleta falhar com uma excecao inesperada ou for interrompida (Ctrl+C).
    nome_arquivo = None
    try:
        nome_arquivo = _coletar_e_gerar(conexao, timer, VCENTER_HOST, VCENTER_USER, with_devices)
    finally:
        try:
            Disconnect(conexao)
        except Exception as e:
            LOGGER.debug(f" Logout do vCenter falhou: {e}")
        timer.mark("disconnect")

    debug_print(timer.summary_text(), 1)
    if not nome_arquivo:
        LOGGER.error(" Erro: o dashboard nao foi gerado.")
        return EXIT_ERRO
    print(nome_arquivo)
    return EXIT_OK


def _paths_validation(args):
    """Subcomando paths-validation: coleta adapters, LUNs e paths de um cluster (ou de todos) e gera o relatorio.

    Codigos de saida: 0 = ok, 1 = erro, 3 = relatorio(s) gerado(s), mas com divergencia na
    validacao ou host(s) com falha na coleta.
    """
    # O template e verificado antes de conectar: se faltar, falha sem coletar nada
    try:
        carregar_template_paths()
    except OSError as e:
        LOGGER.error(f" Erro: {e}")
        return EXIT_ERRO

    todos = args.cluster.strip().lower() == 'all'
    if todos and args.compare_with:
        # O baseline e o relatorio de UM cluster: nao ha como aplica-lo a todos
        LOGGER.error(" Erro: --compare-with nao pode ser usado com --cluster all: "
                     "informe o cluster correspondente ao relatorio anterior.")
        return EXIT_ERRO

    # O baseline tambem e lido antes de conectar: um caminho invalido falha de imediato
    old_hosts = {}
    cluster_baseline = None
    if args.compare_with:
        baseline = load_baseline(Path(args.compare_with))
        if baseline is None:
            return EXIT_ERRO
        cluster_baseline, old_hosts = baseline

    conectado = _conectar_vcenter()
    if not conectado:
        return EXIT_ERRO
    conexao, vcenter_host, _usuario = conectado

    resultados, falhas = [], []
    try:
        content = conexao.RetrieveContent()
        if todos:
            clusters = list_clusters(content)
            if not clusters:
                LOGGER.error(" Erro: nenhum cluster encontrado no vCenter.")
                return EXIT_ERRO
            debug_print(f" {len(clusters)} cluster(s) encontrado(s). Gerando um relatorio por cluster...", 1)
        else:
            debug_print(f" Procurando o cluster '{args.cluster}'...", 1)
            cluster = find_cluster(content, args.cluster)
            if cluster is None:
                LOGGER.error(f" Erro: cluster '{args.cluster}' nao encontrado no vCenter.")
                disponiveis = list_available_clusters(content)
                if disponiveis:
                    LOGGER.error(" Clusters disponiveis:")
                    for nome in disponiveis:
                        LOGGER.error(f"   - {nome}")
                return EXIT_ERRO
            if cluster_baseline and cluster.name != cluster_baseline:
                LOGGER.error(f" Erro: o relatorio de --compare-with e do cluster '{cluster_baseline}', mas o cluster "
                             f"atual e '{cluster.name}'. Informe o relatorio anterior do mesmo cluster.")
                return EXIT_ERRO
            clusters = [cluster]

        # Cache de datastores compartilhado entre os hosts e clusters (ver _datastore_extents)
        datastore_cache = {}
        for cluster in clusters:
            nome = cluster.name
            try:
                dados = coletar_cluster_paths(cluster, nome, datastore_cache)
                # O relatorio e gravado logo apos a coleta de cada cluster: no modo "all",
                # uma falha em um cluster posterior nao perde os anteriores
                resultado = write_cluster_report(dados, old_hosts, vcenter_host=vcenter_host)
                resultados.append(resultado)
                print(resultado['path'])
            except Exception as e:
                if not todos:
                    raise
                LOGGER.error(f" Erro: falha ao processar o cluster '{nome}': {e}")
                falhas.append(nome)
    finally:
        try:
            Disconnect(conexao)
        except Exception as e:
            LOGGER.debug(f" Logout do vCenter falhou: {e}")

    if falhas:
        LOGGER.error(f" Erro: {len(falhas)} de {len(clusters)} cluster(s) com falha: {', '.join(falhas)}")
        return EXIT_ERRO

    divergentes = [h for r in resultados for h in r['divergent_hosts']]
    hosts_com_falha = [h for r in resultados for h in r['failed_hosts']]
    if divergentes:
        LOGGER.warning(f" Aviso: validacao com divergencia em {len(divergentes)} host(s): {', '.join(divergentes)}")
    if hosts_com_falha:
        LOGGER.warning(f" Aviso: {len(hosts_com_falha)} host(s) com falha na coleta: {', '.join(hosts_com_falha)}")
    return EXIT_DIVERGENCIA if divergentes or hosts_com_falha else EXIT_OK


def _coletar_e_gerar(conexao, timer, VCENTER_HOST, VCENTER_USER, with_devices):
    """Coleta o inventario e gera o dashboard. Retorna o caminho do HTML ou None."""
    debug_print("\n Coletando informacoes do vCenter...\n", 1)
    objetos = obter_todos_objetos(conexao, with_devices)
    timer.mark("obter_todos_objetos")

    clusters = objetos['clusters']
    hosts = objetos['hosts']
    vms = objetos['vms']
    datastores = objetos['datastores']
    hosts_list = objetos['hosts_list']
    clusters_list = objetos['clusters_list']
    vms_list = objetos['vms_list']
    datastores_list = objetos.get('datastores_list', [])
    vds_list = objetos.get('vds_list', [])
    datacenters = objetos.get('datacenters', 0)

    debug_print(f" [Perf] Contagens - clusters={clusters}, hosts={hosts}, vms={vms}, datastores={datastores}", 1)

    content = objetos.get('content', None)
    perf_manager = getattr(content, 'perfManager', None) if content else None

    hosts_info = obter_hosts_detalhes_paralelo(hosts_list)
    timer.mark("processar_hosts")

    clusters_info = obter_clusters_detalhes_paralelo(clusters_list)
    timer.mark("processar_clusters")

    host_name_by_moid = {}
    for _h in hosts_list:
        try:
            _mid = getattr(_h, '_moId', None)
            if _mid:
                host_name_by_moid[_mid] = safe_get_value(getattr(_h, 'name', None), 'string')
        except Exception:
            continue

    vms_info = obter_vms_detalhes_paralelo(vms_list, perf_manager, host_name_by_moid, with_devices)
    timer.mark("processar_vms")

    try:
        _enriquecer_clusters_com_vms(clusters_info, vms_info)
    except Exception as e:
        debug_print(f" Aviso: enriquecimento de clusters a partir de vms_info ignorado: {e}", 1)
    timer.mark("enriquecer_clusters")

    try:
        cluster_ha_drs_info = obter_cluster_ha_drs_evc(clusters_list)
        _enriquecer_clusters_com_ha_drs_evc(clusters_info, cluster_ha_drs_info)
    except Exception as e:
        debug_print(f" Aviso: coleta de HA/DRS/EVC ignorada: {e}", 1)
    timer.mark("processar_ha_drs_evc")

    snapshots_info = obter_snapshots_vms_paralelo(vms_list)
    timer.mark("processar_snapshots")

    vmhost_groups_info = obter_vmhost_groups(clusters_list)
    timer.mark("processar_vmhost_groups")

    vmhost_rules_info = obter_vmhost_rules(clusters_list)
    timer.mark("processar_vmhost_rules")

    datastores_info = obter_datastores_detalhes_paralelo(datastores_list)
    timer.mark("processar_datastores")

    vds_info = obter_vds_detalhes(vds_list, content, host_name_by_moid)
    timer.mark("processar_vds")

    luns_info = obter_luns_hosts_paralelo(hosts_list)
    timer.mark("processar_luns")

    hostnet_payload = None
    try:
        hostnet_payload = obter_rede_hosts(hosts_list, vms_list, objetos.get('dvpg_list', []))
    except Exception as e:
        debug_print(f" Aviso: diagrama de rede dos hosts ignorado: {e}", 1)
    timer.mark("processar_rede_hosts")

    hoststor_payload = None
    try:
        hoststor_payload = obter_storage_hosts(hosts_list, datastores_list)
    except Exception as e:
        debug_print(f" Aviso: diagrama de storage dos hosts ignorado: {e}", 1)
    timer.mark("processar_storage_hosts")

    payload_dashboard = None
    try:
        payload_dashboard = _montar_payload_dashboard(
            clusters, hosts, vms, datastores, VCENTER_HOST,
            hosts_info, clusters_info, vms_info, datastores_info, snapshots_info
        )
    except Exception as e:
        debug_print(f" Erro ao montar payload do Dashboard: {e}", 1)
        payload_dashboard = None
    timer.mark("payload_dashboard")

    timeline_payload = None
    if payload_dashboard is not None:
        try:
            registro_hist = _montar_registro_historico(payload_dashboard)
            caminho_hist = gravar_historico_run(registro_hist)
            if caminho_hist:
                debug_print(f" Historico atualizado: {caminho_hist}", 1)
            registros_hist = ler_historico()
            timeline_payload = _montar_timeline_data(registros_hist)
            debug_print(f" Timeline: {timeline_payload.get('count', 0)} ponto(s) historico(s)", 1)
        except Exception as e:
            debug_print(f" Erro ao processar historico/timeline: {e}", 1)
            timeline_payload = None
        timer.mark("historico_timeline")

    capacity_payload = None
    try:
        capacity_payload = _montar_capacity_payload(clusters_info, datastores_info, payload_dashboard)
    except Exception as e:
        debug_print(f" Aviso: payload de capacidade ignorado: {e}", 1)
        capacity_payload = None

    disaster_payload = None
    try:
        disaster_payload = _montar_disaster_payload(clusters_info)
    except Exception as e:
        debug_print(f" Aviso: payload de disaster ignorado: {e}", 1)
        disaster_payload = None

    topology_payload = None
    try:
        topology_payload = _montar_topology_payload(
            clusters_info, datastores_info, vds_info,
            host_name_by_moid, VCENTER_HOST, datacenters
        )
    except Exception as e:
        debug_print(f" Aviso: payload de topologia ignorado: {e}", 1)
        topology_payload = None

    drs_score_payload = None
    try:
        drs_score_payload = _montar_drs_score_payload(clusters_info)
    except Exception as e:
        debug_print(f" Aviso: payload de DRS Score ignorado: {e}", 1)
        drs_score_payload = None

    nome_arquivo = None
    try:
        nome_arquivo = gerar_html(
            clusters, hosts, vms, datastores,
            VCENTER_HOST, VCENTER_USER,
            hosts_info, clusters_info, vms_info, datastores_info, snapshots_info,
            vmhost_groups_info, vmhost_rules_info, vds_info, luns_info,
            dashboard_payload=payload_dashboard, timeline_payload=timeline_payload,
            capacity_payload=capacity_payload, disaster_payload=disaster_payload,
            topology_payload=topology_payload, drs_score_payload=drs_score_payload,
            hostnet_payload=hostnet_payload, hoststor_payload=hoststor_payload,
            with_devices=with_devices
        )
    except FileNotFoundError as e:
        debug_print(f" Aviso: dashboard detalhado ignorado (template ausente): {e}", 1)
    except Exception as e:
        debug_print(f" Erro ao gerar dashboard detalhado: {e}", 1)
    timer.mark("gerar_html")

    return nome_arquivo


def executar(argv=None):
    """Ponto de entrada: roda main() e converte Ctrl+C no codigo de saida 130."""
    try:
        return main(argv)
    except KeyboardInterrupt:
        LOGGER.error(" Erro: execucao interrompida pelo usuario.")
        return EXIT_INTERROMPIDO
