# VMware Analyzer para Windows

Ferramenta de inventário e análise de ambientes VMware vSphere/vCenter que coleta informações pela API do vSphere e gera um dashboard HTML interativo.

> Versão do analisador principal: **1.29.0**

## Sumário

- [Visão geral](#visão-geral)
- [Principais recursos](#principais-recursos)
- [Arquitetura e fluxo de execução](#arquitetura-e-fluxo-de-execução)
- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Configuração](#configuração)
- [Credenciais e Windows DPAPI](#credenciais-e-windows-dpapi)
- [Uso do analisador principal](#uso-do-analisador-principal)
- [Parâmetros de linha de comando](#parâmetros-de-linha-de-comando)
- [Subcomando paths-validation](#subcomando-paths-validation)
- [Variáveis de ambiente](#variáveis-de-ambiente)
- [Relatórios gerados](#relatórios-gerados)
- [Conteúdo do dashboard](#conteúdo-do-dashboard)
- [Métricas e cálculos](#métricas-e-cálculos)
- [Histórico e timeline](#histórico-e-timeline)
- [Permissões no vCenter](#permissões-no-vcenter)
- [Segurança e privacidade](#segurança-e-privacidade)
- [Desempenho e paralelismo](#desempenho-e-paralelismo)
- [Personalização dos templates](#personalização-dos-templates)
- [Solução de problemas](#solução-de-problemas)
- [Limitações conhecidas](#limitações-conhecidas)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Validação local](#validação-local)

## Visão geral

O `vmware-analyzer.py` conecta-se a um vCenter ou host ESXi por HTTPS, percorre o inventário disponível para a conta configurada e coleta dados de:

- datacenters;
- clusters;
- hosts ESXi;
- máquinas virtuais;
- datastores;
- snapshots;
- grupos e regras de afinidade/anti-afinidade;
- Distributed Virtual Switches (vDS) e Distributed Port Groups;
- LUNs SCSI e multipath;
- HA, DRS, EVC e DRS Score;
- métricas de CPU e memória;
- relacionamentos usados para montar a topologia do ambiente.

O resultado é um arquivo HTML autocontido em relação aos dados coletados: os dados são incorporados no próprio documento, que pode ser aberto diretamente em um navegador sem servidor web. Bibliotecas gráficas podem depender de CDN quando suas cópias locais não estão disponíveis; consulte [Execução offline](#execução-offline).

O projeto é voltado para **Windows**, pois o analisador usa a Windows Data Protection API (DPAPI) por meio de `ctypes` para proteger a senha armazenada localmente.

## Principais recursos

- Inventário consolidado de infraestrutura VMware.
- Dashboard com indicadores, gráficos e pontos de atenção.
- Tabelas pesquisáveis, ordenáveis e expansíveis.
- Coleta paralela para hosts, clusters, VMs, snapshots, datastores e LUNs.
- Métricas em tempo real de VMs, usando a amostra mais recente do intervalo de 20 segundos quando disponível.
- Histórico em JSON e gráficos de evolução temporal.
- Simulador de capacidade para inclusão de novas VMs.
- Simulador de indisponibilidade simultânea de até três hosts.
- Topologia interativa entre vCenter, datacenters, clusters, hosts, datastores e vDS.
- Diagrama de rede por host, das interfaces VMkernel ao switch físico e ao gateway.
- Diagrama de storage Fibre Channel por host, das portas do storage às HBAs.
- Coleta opcional de dispositivos virtuais detalhados para reduzir o tamanho do HTML por padrão.
- Compatibilidade com `pyVmomi` 8.x e 9.x por meio de uma camada própria de conexão.
- Armazenamento local da senha com Windows DPAPI.

## Arquitetura e fluxo de execução

```mermaid
flowchart TD
    A[vmware-analyzer.conf] --> B[Carrega configuração e credenciais]
    B --> C[Decifra senha com Windows DPAPI]
    C --> D[Negocia versão da API vSphere]
    D --> E[Autentica no vCenter/ESXi]
    E --> F[Obtém inventário]
    F --> G[Coletas paralelas]
    G --> H[Hosts e clusters]
    G --> I[VMs e snapshots]
    G --> J[Datastores e LUNs]
    F --> K[vDS, grupos, regras, HA/DRS/EVC]
    H --> L[Payloads Dashboard, capacidade, desastre e topologia]
    I --> L
    J --> L
    K --> L
    L --> M[Histórico JSON opcional]
    L --> N[Dashboard HTML]
    N --> O[reports/]
```

Fluxo do analisador principal:

1. Carrega `vmware-analyzer.conf` a partir da mesma pasta do script.
2. Resolve a senha, dando prioridade a `password_enc`.
3. Cria um contexto TLS e conecta-se ao endpoint `/sdk`.
4. Consulta `vimServiceVersions.xml` para escolher a versão mais recente da API suportada pelo cliente e pelo servidor.
5. Obtém o inventário visível para a conta autenticada e lê em lote, via Property Collector, as propriedades usadas na análise.
6. Coleta detalhes de hosts, clusters, VMs, snapshots, datastores, vDS e LUNs a partir desse cache; as métricas de desempenho das VMs são consultadas em lotes.
7. Enriquece os clusters com informações de VMs, HA, DRS, EVC e DRS Score.
8. Monta os dados dos dashboards, simuladores e topologia.
9. Opcionalmente grava uma amostra histórica em JSON e lê as amostras anteriores.
10. Renderiza o dashboard HTML em `reports/`.
11. Encerra a sessão no vCenter.

A camada `vmware_analyzer/vsphere_connect.py` substitui o antigo `pyVim.connect.SmartConnect`, removido no `pyVmomi` 9.x. Se a negociação automática de API falhar, é usado como fallback `vim.version.version11`, correspondente ao nível de API amplamente suportado desde vSphere 6.5.

## Requisitos

### Plataforma

- Windows 10, Windows 11 ou Windows Server com suporte a Windows DPAPI.
- Acesso de rede HTTPS ao vCenter ou ESXi configurado, normalmente na porta `443`.
- Navegador moderno para abrir o dashboard HTML.

### Software

- Python 3.
- `pip`.
- Dependência Python declarada pelo projeto:

```text
pyvmomi>=8.0.0,<10
```

O código possui uma camada de compatibilidade para `pyVmomi` 8.x e 9.x. O projeto foi validado localmente com Python 3.13.15 e `pyVmomi` 9.1.0.0. O limite `<10` evita que uma futura versão principal, ainda não testada, seja instalada automaticamente.

### Acesso ao ambiente VMware

A máquina que executa o script precisa conseguir acessar:

```text
https://<vcenter-ou-esxi>:<porta>/sdk
https://<vcenter-ou-esxi>:<porta>/sdk/vimServiceVersions.xml
```

O script não altera objetos no vCenter. Ele autentica, lê inventário e propriedades, consulta métricas e encerra a sessão.

## Instalação

Execute os comandos a partir da raiz do projeto.

### 1. Criar um ambiente virtual

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Prompt de Comando (`cmd.exe`):

```bat
python -m venv .venv
.venv\Scripts\activate.bat
```

Se a política de execução do PowerShell impedir a ativação, é possível usar diretamente o Python do ambiente virtual nos comandos seguintes:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe vmware-analyzer.py --help
```

### 2. Instalar as dependências

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 3. Criar a configuração local

Crie `vmware-analyzer.conf` na mesma pasta de `vmware-analyzer.py`. Esse arquivo está no `.gitignore` porque contém dados locais e pode conter credenciais.

## Configuração

Exemplo completo e seguro para a primeira execução:

```ini
[vcenter]
host = vcenter.exemplo.local
user = dominio\usuario-leitura
port = 443
password =
password_enc =
verify_ssl = false
ca_file =
```

> Em arquivos INI, uma barra invertida no nome do usuário não precisa ser duplicada. No exemplo acima, mantenha o formato aceito pelo seu vCenter, como `DOMINIO\usuario` ou `usuario@dominio`.

### Seção `[vcenter]`

| Opção | Obrigatória | Padrão | Descrição |
|---|---:|---:|---|
| `host` | Sim | vazio | FQDN ou endereço IP do vCenter/ESXi. Não inclua `https://` nem `/sdk`. |
| `user` | Sim | vazio | Usuário usado na autenticação. |
| `port` | Não | `443` | Porta HTTPS da API. Valores inválidos retornam ao padrão `443`. |
| `password` | Condicional | vazio | Senha em texto claro usada apenas para entrada inicial. O analisador principal tenta cifrá-la e esvazia este campo. |
| `password_enc` | Condicional | vazio | Senha cifrada em Base64 contendo um blob Windows DPAPI. Tem prioridade no analisador principal. Não deve ser criada manualmente. |
| `verify_ssl` | Não | `false` | Com `true`, valida o certificado TLS e o hostname do vCenter. Veja [Certificados TLS](#certificados-tls). |
| `ca_file` | Não | vazio | Arquivo PEM com a CA do vCenter, usado quando `verify_ssl = true`. Vazio usa as CAs confiáveis do Windows. Caminho relativo é resolvido a partir da pasta do script. |

É necessário fornecer a senha por um destes meios:

1. `password_enc` já gerado;
2. `password` em texto claro apenas para a primeira execução; ou
3. prompt interativo, quando a entrada padrão é um terminal.

### Níveis de log

| Nível | Comportamento |
|---:|---|
| `0` | Execução silenciosa: apenas avisos, erros e o caminho final do relatório. |
| `1` | Padrão. Informações básicas, contagens, progresso aproximado, ETA, avisos e resumo de desempenho. |
| `2` | Informações detalhadas, incluindo quantidade de threads e erros recuperáveis mais específicos. |

Avisos e erros são sempre exibidos, em qualquer nível, e vão para a saída de erro (`stderr`). As demais mensagens e o caminho final do relatório vão para a saída padrão (`stdout`).

## Credenciais e Windows DPAPI

O analisador principal protege a senha com a Windows Data Protection API:

1. Se `password_enc` estiver preenchido, tenta decifrá-lo.
2. Caso não exista senha cifrada, usa `password`.
3. Se `password` estiver vazio e houver um terminal interativo, solicita a senha sem ecoá-la.
4. Ao obter uma senha em texto claro, tenta cifrá-la com DPAPI.
5. Grava o blob em `password_enc` e limpa `password`.

Características importantes:

- a senha cifrada fica vinculada ao **usuário Windows atual** e, normalmente, à máquina em que foi criada;
- copiar `password_enc` para outro usuário ou computador pode impedir a decifragem;
- se houver um `password_enc` inválido, o analisador principal não usa `password` como fallback nessa mesma execução: limpe `password_enc` e execute novamente;
- o arquivo de configuração não deve ser versionado, enviado por e-mail ou incluído em chamados;
- o blob DPAPI não é texto claro, mas ainda deve ser tratado como informação sensível.

Para regenerar a senha cifrada:

1. abra `vmware-analyzer.conf`;
2. limpe `password_enc`;
3. informe temporariamente `password` ou deixe-o vazio para receber o prompt;
4. execute o analisador com o mesmo usuário Windows que fará as execuções futuras;
5. confirme que `password` foi limpo e `password_enc` foi preenchido.

## Uso do analisador principal

O script tem dois subcomandos e **um deles é obrigatório**; sem subcomando, ele encerra com erro e código `2`:

| Subcomando | Função |
|---|---|
| `inventory` | Coleta o inventário do vCenter e gera o relatório HTML. É o modo descrito neste README. |
| `paths-validation` | Validação de adapters, LUNs e paths de storage de um cluster, com relatório próprio e comparação antes/depois de uma migração. |

Opções comuns aos dois: `-h`, `-v`, `-q` e `--log-file`. `--with-devices` é só do `inventory`; `--cluster` e `--compare-with` são só do `paths-validation`.

O script pode ser executado de qualquer pasta: configuração, templates, `reports/` e histórico são resolvidos a partir da pasta onde está `vmware-analyzer.py`.

### Ajuda

```powershell
python vmware-analyzer.py --help
python vmware-analyzer.py inventory --help
```

A ajuda termina sem conectar ao vCenter.

### Execução padrão

```powershell
python vmware-analyzer.py inventory
```

Por padrão:

- não coleta detalhes de dispositivos virtuais;
- gera o payload do Dashboard;
- grava e carrega o histórico;
- cria um dashboard em `reports/`;
- imprime o caminho do arquivo gerado na última linha.

### Incluir dispositivos das VMs

```powershell
python vmware-analyzer.py inventory --with-devices
```

Essa opção adiciona, para cada VM:

- unidades de CD/DVD e ISO montada;
- discos virtuais, provisionamento, espaço em uso, compartilhamento, modo e caminho;
- controladoras SCSI, SATA, IDE e NVMe;
- adaptadores de rede, estado, tipo, MAC, Port ID e endereços IP informados pelo VMware Tools.

A coleta aumenta o tempo de execução, o volume consultado e o tamanho do HTML.

### Mais ou menos mensagens

```powershell
python vmware-analyzer.py inventory -v     # detalhado
python vmware-analyzer.py inventory -q     # só avisos e erros
```

### Gravar o log em arquivo

```powershell
python vmware-analyzer.py inventory --log-file logs\analise.log
```

O arquivo recebe todas as mensagens, inclusive as detalhadas, mesmo com `-q`. Se já existir, as novas mensagens são acrescentadas ao final.

### Combinar opções

```powershell
python vmware-analyzer.py inventory --with-devices -v
```

## Parâmetros de linha de comando

| Parâmetro | Descrição |
|---|---|
| `--help`, `-h` | Exibe a ajuda e finaliza antes da conexão. |
| `--with-devices` (só `inventory`) | Habilita detalhes de CD/DVD, discos, controladoras e NICs de cada VM. Desabilitado por padrão. |
| `-v`, `--verbose` | Ativa as mensagens detalhadas (nível 2). O progresso (nível 1) já é exibido por padrão. |
| `-q`, `--quiet` | Exibe apenas avisos, erros e o caminho final. Não pode ser combinado com `-v`. |
| `--log-file ARQUIVO` | Grava o log detalhado no arquivo. Caminho relativo é resolvido a partir da pasta atual. |

Opções desconhecidas ou combinações inválidas encerram o script com uma mensagem de uso e código de saída `2`, antes de qualquer conexão.

### Códigos de saída

Os códigos desta tabela são do `inventory`. Os do `paths-validation` estão na [seção própria](#subcomando-paths-validation).

| Código | Significado |
|---:|---|
| `0` | Dashboard gerado; a última linha da saída padrão é o caminho do arquivo. |
| `1` | Erro: configuração incompleta, falha de conexão ou dashboard não gerado. |
| `2` | Argumentos de linha de comando inválidos. |
| `130` | Execução interrompida com `Ctrl+C`. |

Em qualquer saída após a conexão, inclusive erro inesperado ou `Ctrl+C`, a sessão do vCenter é encerrada (logout).

## Subcomando paths-validation

O `paths-validation` incorpora ao analisador a função do projeto `vmware-paths-validation-windows`: coletar adapters (HBAs), LUNs e paths de storage dos hosts de um cluster, gerar um relatório HTML e comparar uma coleta anterior com a atual para validar migrações de storage, zoning ou SAN. Ele não altera nada no vCenter.

### Uso previsto

```powershell
python vmware-analyzer.py paths-validation --cluster CLUSTER-A
python vmware-analyzer.py paths-validation --cluster all
python vmware-analyzer.py paths-validation --cluster CLUSTER-A --compare-with reports\relatorio_antes.html
```

| Opção | Obrigatória | Descrição |
|---|---:|---|
| `--cluster NOME` | Sim | Nome exato do cluster, sem correspondência parcial. `all` (sem diferenciar maiúsculas) processa todos os clusters do vCenter. |
| `--compare-with RELATORIO.html` | Não | Relatório `paths-validation` anterior, usado como baseline. Não pode ser combinado com `--cluster all`, porque o baseline é de um único cluster. |
| `-v`, `-q`, `--log-file` | Não | Iguais às do `inventory`. |

Credenciais, senha com DPAPI, `verify_ssl` e conexão são as do `vmware-analyzer.conf`; não existe arquivo de configuração próprio.

### Relatório

- **Um relatório por cluster.** Com `--cluster all`, sai um arquivo para cada cluster, cada um com o nome do seu cluster; uma falha em um cluster não interrompe os demais.
- **Nome do arquivo:** `reports/vmware-analyzer_paths-validation_report_<CLUSTER>_AAAA-MM-DD_HHMMSS.html`. Caracteres inválidos em nomes de arquivo do Windows no nome do cluster são trocados por `_`. O caminho de cada relatório gerado é impresso na saída padrão; se já existir um arquivo com o mesmo nome (duas execuções no mesmo segundo), é acrescentado `_2`, `_3` etc., e nada é sobrescrito.
- **Template próprio**, independente do template do `inventory`, mas com o mesmo tema e visual: claro, escuro ou do sistema (padrão: sistema), com a escolha salva no navegador na chave `vmwa-theme`.
- **Cabeçalho:** data de geração, vCenter, Datacenter e Cluster. As páginas não têm a linha de caminho (breadcrumb) nem a linha de resumo abaixo do título.
- **Páginas:** Hosts do cluster, Validação de Migração (somente com baseline válido e hosts em comum), Resumo do Host, Storage Adapters, detalhe de cada adapter e Storage Devices.
- **Colunas de Hosts do cluster:** `Host`, `LUNs`, `Paths`, `Estado de Conexao`, `Power State`, `Hypervisor` (versão e build do ESXi, ordenada pelo build), `Vendor` e `Model`, os mesmos nomes da tabela de Hosts do `inventory`.
- **Ordem padrão das tabelas** (ordem natural: `esx2` antes de `esx10`; um clique no cabeçalho reordena): Hosts do cluster por `Host` (sem a coluna `Cluster`, porque o relatório é de um único cluster); Resumo do Host por `Device`, incluindo as LUNs removidas; Storage Adapters por `Adapter`; Storage Devices e os Devices de cada adapter por `Name`, com `Name` antes de `LUN`.
- **Baseline:** o próprio relatório carrega os dados da coleta em um JSON oculto, e o relatório gerado hoje serve de baseline para a próxima comparação. Relatórios gerados pelo projeto antigo (`vpv-data`) continuam aceitos como baseline.
- **Histórico:** o `paths-validation` **não grava nada em `reports/history/`**, que alimenta somente a aba Timeline do `inventory`.

### Validação de migração

A comparação indexa os devices pelo `canonical_name` e considera apenas os hosts presentes nos dois relatórios. Cada host recebe um status:

| Status | Regra |
|---|---|
| `Divergencia` | Algum device anterior desapareceu, algum device ficou com menos paths, ou existe path atual fora de `active`/`standby`. |
| `Atencao` | Sem condição crítica, mas algum device manteve a quantidade de paths e trocou um ou mais Runtime Names. |
| `OK` | Sem condição crítica e sem troca na composição dos paths. |

Devices novos e aumento na quantidade de paths são informativos e não alteram o status.

### Códigos de saída

| Código | Significado |
|---:|---|
| `0` | Relatório(s) gerado(s) sem problemas. |
| `1` | Erro: configuração, credencial, conexão, cluster não encontrado, baseline inválido ou falha em um cluster. |
| `2` | Argumentos de linha de comando inválidos. |
| `3` | Relatório(s) gerado(s), mas com host em `Divergencia` ou host com falha na coleta. |
| `130` | Execução interrompida com `Ctrl+C`. |

O código `3` existe para tarefas agendadas e automações poderem distinguir "gerou, mas há divergência" de um sucesso limpo, sem abrir o HTML. Ele é diferente do `2` do projeto antigo, porque no analisador o `2` já significa argumentos inválidos. Quem migrar do projeto `vmware-paths-validation-windows` e tratar o código `2` como divergência deve passar a tratar o `3`.

## Variáveis de ambiente

| Variável | Padrão | Finalidade |
|---|---:|---|
| `VMWARE_ANALYZER_WORKERS_HOSTS` | até `20` | Número máximo de threads para hosts. |
| `VMWARE_ANALYZER_WORKERS_CLUSTERS` | até `20` | Número máximo de threads para clusters. |
| `VMWARE_ANALYZER_WORKERS_VMS` | até `30` | Número máximo de threads para VMs. |
| `VMWARE_ANALYZER_WORKERS_SNAPSHOTS` | até `30` | Número máximo de threads para snapshots. |
| `VMWARE_ANALYZER_WORKERS_DATASTORES` | até `20` | Número máximo de threads para datastores. |
| `VMWARE_ANALYZER_WORKERS_LUNS` | até `20` | Número máximo de threads para LUNs. |
| `VMWARE_ANALYZER_WORKERS_NETWORK` | até `20` | Número máximo de threads para a rede dos hosts (CDP/LLDP). |
| `VMWARE_ANALYZER_WORKERS_VDS` | até `8` | Número máximo de consultas simultâneas de uplinks (`FetchDVPorts`), uma por vDS. |
| `VMWARE_ANALYZER_TEMPLATE` | `templates/vmware-analyzer_inventory_template.html` | Substitui o template do dashboard principal. |

O valor efetivo de cada variável `VMWARE_ANALYZER_WORKERS_*` é limitado à quantidade de itens da respectiva coleta. Valores menores que `1` são convertidos para `1`; valores inválidos são ignorados e o padrão é utilizado.

Exemplo em PowerShell:

```powershell
$env:VMWARE_ANALYZER_WORKERS_VMS = "12"
$env:VMWARE_ANALYZER_WORKERS_SNAPSHOTS = "8"
python vmware-analyzer.py inventory
```

Exemplo em `cmd.exe`:

```bat
set VMWARE_ANALYZER_WORKERS_VMS=12
python vmware-analyzer.py inventory
```

## Relatórios gerados

### Relatório do inventory

Formato do nome:

```text
reports/vmware-analyzer_inventory_report_YYYY-MM-DD_HHMMSS.html
```

Exemplo:

```text
reports/vmware-analyzer_inventory_report_2026-09-22_160228.html
```

### Histórico

Formato padrão:

```text
reports/history/run_YYYY-MM-DD_HHMMSS.json
```

Cada arquivo contém uma amostra compacta dos totais, capacidade, uso e overcommit da execução.

### Comportamento de caminhos

- `vmware-analyzer.conf`, os templates padrão, `reports/` e os caminhos relativos de `ca_file` são resolvidos a partir da **pasta do script**, independentemente do diretório atual.
- O caminho informado em `VMWARE_ANALYZER_TEMPLATE` é usado como está; prefira caminhos absolutos.

## Conteúdo do dashboard

### Dashboard

Consolida:

- totais de clusters, hosts, VMs, datastores e snapshots;
- VMs ligadas, desligadas e em outros estados;
- cores físicos, vCPUs alocadas e relação vCPU por core;
- memória física, vRAM alocada e overcommit de RAM;
- média de uso de CPU e memória dos hosts;
- capacidade, uso, espaço livre e provisionamento de storage;
- distribuição de VMs por estado e sistema operacional;
- utilização de CPU e memória por cluster;
- top datastores por provisionamento;
- top VMs por tamanho de snapshots;
- datastores com provisionamento igual ou superior a 90%;
- snapshots mais antigos;
- hosts com maior uso de CPU e memória.

O endereço do vCenter (o valor de `host` no `.conf`) aparece no cabeçalho, com o aviso **Confidencial · Uso Interno**. O usuário não é inserido no HTML.

### Timeline

Exibe séries históricas de:

- capacidade, uso, provisionamento e espaço livre de storage;
- VMs totais, ligadas e desligadas;
- relação vCPU/core e overcommit de RAM;
- uso médio de CPU e memória;
- quantidade e tamanho total de snapshots.

São necessárias execuções em momentos diferentes para formar uma evolução útil.

### Plan Capacity

Simula a adição de uma ou mais VMs por cluster. Para cada VM (ou grupo de VMs iguais) são informados:

- quantidade de VMs com essa configuração (padrão `1`); vCPU, RAM e disco são multiplicados por ela;
- vCPU;
- RAM em GB;
- cluster de destino;
- disco em GB, opcionalmente zero.

O simulador agrega as solicitações por cluster e compara o estado projetado com:

- limite de `5:1` vCPU por core físico;
- memória física do cluster, com limite base `1.0:1`;
- capacidade dos datastores associados ao cluster.

Classificação visual:

- até 85%: `Comporta`;
- acima de 85% e até 100%: `No limite`;
- acima de 100%: `Não comporta`.

Esses valores são constantes do payload atual e não são opções do arquivo de configuração.

### Plan Host Disaster

Permite selecionar até três hosts de um cluster como indisponíveis. O simulador:

- considera somente VMs ligadas nos hosts selecionados;
- ordena as VMs por RAM decrescente;
- tenta realocá-las nos hosts conectados restantes usando First-Fit Decreasing, com base na RAM livre;
- mostra a utilização projetada dos hosts sobreviventes;
- lista VMs sem destino quando não há RAM suficiente.

A simulação é orientativa: não executa vMotion, não altera o vCenter e não modela todos os requisitos reais de HA, CPU, afinidade, reservas, admission control, storage ou rede.

### Topology

#### Overview

Mostra uma malha interativa:

```text
vCenter → Datacenter → Cluster → Host
                         ├── Host ↔ Datastore
                         └── Host ↔ vDS
```

Recursos da aba:

- filtro por datacenter e cluster;
- busca por nome;
- exibição opcional de datastores e vDS;
- layouts em malha, anéis ou hierarquia;
- destaque de vizinhos ao passar o mouse;
- detalhes ao clicar em um nó;
- contagem agregada de VMs nos hosts e clusters.

As VMs não são representadas como nós individuais para reduzir a complexidade visual.

#### Host Network

Diagrama de um host por vez, escolhido por datacenter, cluster e nome:

A lista **Layout** alterna entre dois desenhos:

- **Vertical** (padrão): gateway e switches físicos no topo, um bloco por switch virtual (com caixa em volta no vSwitch padrão e no NSX, sem caixa no vDS), com os port groups, as interfaces VMkernel e a contagem de VMs. Os port groups só de VMs aparecem ao marcar **Port groups de VMs**, que vem desmarcada. A linha tracejada do gateway vai até os switches físicos. Com mais de cinco port groups no mesmo switch, eles são dispostos em grade, ligados ao switch por linhas que passam entre as colunas.
- **Horizontal**: em colunas, `Gateway ┄ VMkernel ─ Port Group ─ vSwitch / vDS ─ vmnic ─ Switch físico`.

- Port groups padrão aparecem todos. Port groups de vDS aparecem quando têm VM ou VMkernel no host. Os de VMs podem ser ocultados.
- Cada port group mostra a quantidade de VMs neste host (inclusive desligadas), sem os nomes.
- O switch físico e a porta vêm de CDP ou LLDP. Sem anúncio, aparece "Switch não identificado". No vSwitch padrão só há CDP; LLDP exige vDS.
- A rota padrão só é desenhada quando o gateway pertence à sub-rede da interface. É uma ligação lógica: o caminho físico até o roteador não é conhecido pelo vCenter.
- A consulta CDP/LLDP é uma chamada por host. Se a conta não tiver permissão, o diagrama é gerado sem os switches e a página informa o motivo.
- O HTML passa a conter IPs, MACs e nomes de switches: trate o arquivo como informação sensível.

#### Host Storage

Diagrama Fibre Channel de um host por vez:

```text
Storage (portas) ─ HBA ─ Host
```

- Só aparecem hosts conectados com HBA FC ou FCoE.
- Cada HBA liga nas portas do storage que ela enxerga. A linha é um caminho lógico: os switches SAN não aparecem, porque o vCenter não os informa.
- Ao clicar no storage ou em uma porta, aparecem as quantidades de LUNs e datastores (VMFS). "LUNs sem datastore" só é exibido quando houver, e inclui os usados como RDM.
- Ao clicar no host, aparecem as quantidades e o WWPN e o WWNN de todas as HBAs físicas.
- A página avisa quando um LUN não tem dois caminhos utilizáveis em HBAs diferentes.
- HBAs offline podem ser ocultadas. Adaptadores NVMe sobre FC, que repetem os WWNs das portas físicas, ficam ocultos por padrão. Namespaces NVMe não são representados.

### Hosts

Campos exibidos:

- nome;
- versão e build do ESXi (coluna `Hypervisor`, ex.: `8.0.3, 25067014`);
- fabricante (`Vendor`, ex.: `Dell Inc.`) e modelo do servidor (`Model`, ex.: `PowerEdge R640`), de `summary.hardware`;
- modelo de CPU (`Processor Type`);
- quantidade de sockets;
- cores por CPU;
- total de cores;
- memória total;
- uso de CPU e memória;
- quantidade de VMs;
- relação vCPU/core.

A lista abre ordenada por Host. A coluna Hypervisor ordena pelo número do build.

### Clusters

Campos exibidos:

- nome e datacenter associado;
- hosts e VMs;
- cores e threads;
- memória total;
- uso de CPU e memória;
- relação vCPU/core;
- HA;
- modo do DRS;
- EVC Mode;
- Cluster DRS Score;
- distribuição das VMs por faixa de DRS Score;
- contagem de recomendações e falhas DRS.

DRS Score e seus buckets dependem de propriedades disponíveis no vSphere 7 ou superior e de DRS habilitado.

### VMs

Campos básicos:

- nome, estado e uptime;
- vCPU;
- CPU em MHz e percentual;
- memória configurada, usada e percentual;
- quantidade de NICs;
- IP primário;
- quantidade e capacidade total provisionada dos discos;
- sistema operacional informado pelo VMware Tools;
- host atual;
- indicação de ISO montada.

Com `--with-devices`, a linha da VM torna-se expansível e inclui:

- **CD/DVD:** conexão, tipo de backing e caminho da ISO;
- **Hard Disks:** capacidade provisionada, espaço em uso, tipo Thin/Thick/RDM, sharing, arquivo VMDK, disk mode e virtual device node;
- **Controladoras:** tipo e bus sharing;
- **Network Adapters:** conexão, Port ID, tipo, MAC e IPs reportados pelo guest.

Os endereços IP do detalhe de NIC e o nome do sistema operacional dependem das informações disponibilizadas pelo VMware Tools.

### Snapshots

Agrupa snapshots por VM e permite expandir:

- nome;
- descrição;
- data e hora;
- tamanho estimado em GB;
- presença de memória;
- quiesce do sistema de arquivos convidado.

### VM/Host Groups

Lista grupos de hosts e de VMs por cluster, com seus membros.

### VM/Host Rules

Lista regras de:

- VM/Host;
- afinidade de VMs;
- anti-afinidade de VMs;
- dependência de VMs;
- outros tipos retornados pela API.

Exibe nome, tipo, cluster, estado, conflito/compliance, origem e membros relacionados.

### Datastores

Campos principais:

- capacidade total;
- espaço provisionado e percentual;
- espaço livre e percentual;
- tipo de filesystem;
- quantidade de VMs e hosts.

Detalhes expansíveis de capacidades:

- Thin Provisioning;
- Storage I/O Control e modo;
- Storage DRS I/O Metrics;
- Statistics Collection;
- Clustered VMDK.

### vDS

Para cada Distributed Virtual Switch:

- quantidade de redes/port groups;
- hosts;
- VMs únicas conectadas;
- portas;
- uplinks configurados;
- uplinks conectados.

Ao expandir, são mostrados:

- nome do Distributed Port Group;
- VLAN única, trunk ou PVLAN;
- hosts e VMs;
- portas totais e usadas;
- alocação Fixed/Elastic;
- binding Static, Ephemeral ou Late;
- host, nome do uplink, NIC física e estado do link.

### LUNs

Agrupa LUNs SCSI por host e exibe:

- device;
- display name;
- tamanho;
- fabricante e modelo;
- tipo SSD, HDD local ou HDD remoto;
- plugin multipath, como NMP/HPP quando informado;
- quantidade de paths.

A busca aceita trechos do Device ou Name, incluindo WWNs.

### Changelog

O template principal contém um changelog detalhado das versões e alterações de interface do dashboard.

## Métricas e cálculos

### Hosts

- **CPU total aproximada:** frequência por core × total de cores.
- **CPU usada (%):** `overallCpuUsage / CPU total estimada × 100`.
- **Memória usada (%):** `overallMemoryUsage / memória física × 100`.
- **vCPU/core:** soma das vCPUs das VMs associadas ao host dividida pelos cores físicos.

### VMs

O script consulta a última amostra disponível dos contadores:

- `cpu.usagemhz`;
- `cpu.usage`;
- `mem.active`;
- `mem.usage`.

Ele prefere os rollups `latest` e `average` e usa o intervalo em tempo real de 20 segundos. Percentuais VMware expressos em centésimos são divididos por 100.

### Datastores

- **Usado:** `capacidade - espaço livre`.
- **Provisionado:** `usado + uncommitted`.
- **Provisionado (%):** `provisionado / capacidade × 100`.
- **Livre (%):** `livre / capacidade × 100`.

Por causa de thin provisioning, o valor provisionado pode exceder 100% da capacidade física.

### Snapshots

O tamanho é estimado com `vm.layoutEx`: cada snapshot soma seus arquivos de estado (`.vmsn`) e memória (`.vmem`) e o delta de disco criado a partir dele, ou seja, os arquivos que aparecem na cadeia dos snapshots filhos (ou na cadeia atual da VM, para o snapshot atual) e não na cadeia do próprio snapshot. O disco base nunca entra no cálculo. Até a versão 1.19.1, o primeiro snapshot incluía indevidamente o disco base. Dependendo do tipo de datastore, privilégios, estado da VM ou propriedades retornadas pelo vCenter, o tamanho pode ser zero ou não refletir exatamente o consumo apresentado por outras ferramentas.

### Indicadores do Dashboard

- **vCPU/core global:** vCPUs configuradas em todas as VMs ÷ cores físicos dos hosts.
- **Overcommit de RAM:** vRAM configurada ÷ RAM física.
- **Média de CPU/memória:** média aritmética dos percentuais dos hosts coletados.
- **Datastores em atenção:** provisionamento maior ou igual a 90%.
- Rankings de hosts, clusters, datastores e snapshots são limitados aos maiores itens no payload.

## Histórico e timeline

Cada execução grava em `reports/history/` um JSON contendo:

- timestamp e versão do script;
- quantidades de objetos;
- estado das VMs;
- dados de snapshots;
- cores físicos e vCPUs;
- memória física e vRAM;
- overcommit;
- médias de utilização;
- capacidade, uso, espaço livre e provisionamento de storage.

Exemplo de diretório:

```text
reports/
└── history/
    ├── run_2026-09-01_174018.json
    ├── run_2026-09-08_164402.json
    └── run_2026-09-22_160228.json
```

A timeline inclui todos os pontos gravados.

Para reiniciar a timeline, mova ou remova manualmente os arquivos `run_*.json` após revisar seu conteúdo e manter um backup, se necessário.

## Permissões no vCenter

Use uma conta dedicada e com privilégios mínimos de leitura. O conjunto exato depende da versão do vSphere e da estrutura de permissões do ambiente, mas a conta precisa conseguir visualizar e consultar:

- inventário de datacenters, clusters, hosts, VMs e datastores;
- configuração e resumo de hardware;
- métricas de performance;
- snapshots e `layoutEx`;
- configurações de HA, DRS, EVC, grupos e regras;
- storage devices, multipath e LUNs dos hosts (também usados pelo `paths-validation`: adapters, topologia SCSI, paths e extents VMFS dos datastores);
- vDS, Distributed Port Groups e portas uplink.

Se parte das permissões estiver ausente, o script geralmente continua e preenche os campos indisponíveis com `0`, vazio, `N/A` ou avisos. Isso pode produzir um relatório parcial sem fazer a execução falhar por completo.

## Segurança e privacidade

### Certificados TLS

Por padrão (`verify_ssl = false`), o analisador não valida o certificado nem o hostname TLS. Isso permite conexão com certificados autoassinados, mas não protege contra interceptação por um endpoint não confiável; nesse modo, execute apenas em redes administrativas confiáveis.

Para validar o certificado, habilite na seção `[vcenter]`:

```ini
[vcenter]
verify_ssl = true
; opcional: CA interna em PEM. Vazio usa as CAs confiáveis do Windows.
ca_file = certs/vcenter-ca.pem
```

A CA raiz do vCenter (VMCA) pode ser baixada em `https://<vcenter>/certs/download.zip`. O `host` configurado precisa coincidir com o nome do certificado; com validação habilitada, um certificado inválido faz a conexão falhar com código de saída `1`.

### Dados sensíveis nos relatórios

O dashboard pode conter informações operacionais sensíveis, incluindo:

- nomes de hosts, clusters, VMs, datastores, port groups e switches;
- endereços IP e MAC;
- caminhos de VMDKs e ISOs;
- topologia e relações de storage/rede;
- uso, capacidade, snapshots e configurações de HA/DRS;
- WWNs e identificação de LUNs.

Trate `reports/` como conteúdo confidencial. O projeto já ignora `reports/`, `vmware-analyzer.conf` e `.env` no Git, mas isso não substitui controles de acesso, retenção e descarte seguro.

### Dados omitidos ou mascarados

- A senha nunca é inserida no HTML.
- O usuário do vCenter é omitido do dashboard.
- O endereço do vCenter aparece completo no relatório.
- Os arquivos históricos não armazenam credenciais nem nomes individuais de VMs, mas contêm indicadores do ambiente.

## Desempenho e paralelismo

Padrões de concorrência:

| Coleta | Threads máximas padrão |
|---|---:|
| Hosts | 20 |
| Clusters | 20 |
| VMs | 30 |
| Snapshots | 30 |
| Datastores | 20 |
| LUNs | 20 |
| vDS (uplinks) | 8 |

No pyVmomi, cada leitura de propriedade de um objeto do vCenter é uma chamada de rede. Para não fazer dezenas de chamadas por VM, o analisador:

- lê numa única consulta paginada, via Property Collector, só as propriedades usadas de todos os hosts, VMs, clusters, datastores, vDS e port groups (por exemplo, do host, só `scsiLun`, `multipathInfo` e `plugStoreTopology` de `config.storageDevice`, e da VM só `summary.quickStats.uptimeSeconds`);
- lê `layoutEx` apenas das VMs com snapshot ou, com `--with-devices`, de todas;
- busca a definição dos contadores de desempenho só até o nível 2 (`QueryPerfCounterByLevel`), cerca de 1/3 da lista completa, voltando à lista completa se algum contador usado não estiver nela;
- consulta as métricas das VMs ligadas em lotes de 100 por chamada de `QueryPerf`.

Se a leitura em lote falhar (por exemplo, por falta de privilégio em algum tipo de objeto), o tipo afetado volta automaticamente à leitura objeto a objeto, com o mesmo resultado. As chamadas que continuam individuais são `FetchDVPorts` (uplinks, uma por vDS, feitas em paralelo) e `IsClusteredVmdkEnabled` (uma por datastore, só quando o datastore suporta Clustered VMDK; sem suporte, o recurso é exibido como desabilitado).

No navegador, com `--with-devices`, a sub-tabela de dispositivos de cada VM só é montada quando a VM é expandida, o que mantém a página leve mesmo com milhares de VMs.

Recomendações:

- reduza os workers em vCenters com alta latência ou que apresentem erros de sessão/timeout;
- evite `--with-devices` quando o objetivo for apenas capacidade e inventário;
- use `-v` para investigar uma fase lenta;
- agende execuções fora de janelas críticas caso o inventário seja muito grande.

O resumo de desempenho mostra o tempo incremental e acumulado de cada etapa quando o nível de log é pelo menos `1`.

## Personalização dos templates

### Dashboard principal

O template padrão é:

```text
templates/vmware-analyzer_inventory_template.html
```

Para usar outro arquivo:

```powershell
$env:VMWARE_ANALYZER_TEMPLATE = "C:\caminho\dashboard-customizado.html"
python vmware-analyzer.py inventory
```

O template customizado deve preservar os tokens consumidos pelo gerador. Entre eles:

```text
{clusters}
{hosts}
{vms}
{datastores}
{total_snapshots}
{app_version}
{vcenter_host}
{vcenter_user}
{data_hora}
__TABLES_DATA__
__DASHBOARD_DATA__
__TIMELINE_DATA__
__CAPACITY_DATA__
__DISASTER_DATA__
__TOPOLOGY_DATA__
__HOSTNET_DATA__
__HOSTSTOR_DATA__
__DRS_SCORE_DATA__
__CHARTJS__
__CYTOSCAPE__
```

A substituição de `{token}` é textual, não usa `str.format`, para não conflitar com chaves de CSS e JavaScript.

As tabelas de inventário (Hosts, Clusters, VMs, Snapshots, VM/Host Groups e Rules, Datastores, vDS e LUNs) são montadas no navegador a partir de `__TABLES_DATA__`, pelas funções `_rows*` do template. O formato de cada linha está documentado nas funções `_tabela_*` de `vmware_analyzer/render.py`.

### Execução offline

O analisador procura primeiro:

```text
templates/vendor/chart.umd.min.js
templates/vendor/cytoscape.min.js
```

Quando esses arquivos não existem ou não podem ser lidos, injeta referências a:

- Chart.js 4.4.1 via jsDelivr;
- Cytoscape.js 3.30.2 via jsDelivr.

Na estrutura atual, a pasta `templates/vendor/` não está incluída. Portanto, gráficos e topologia precisam de acesso à CDN ao abrir o dashboard. As tabelas e o restante do HTML continuam incorporados localmente, mas os componentes dependentes dessas bibliotecas podem não funcionar sem internet.

Para uso totalmente offline, disponibilize as versões compatíveis nos nomes e caminhos esperados. Revise e aprove os arquivos de terceiros conforme a política de segurança da organização.

## Solução de problemas

### `Erro: configuracao incompleta`

Verifique se `vmware-analyzer.conf` está na mesma pasta de `vmware-analyzer.py` e contém `host`, `user` e uma senha resolvível.

```ini
[vcenter]
host = vcenter.exemplo.local
user = usuario@exemplo.local
port = 443
password =
password_enc = ...
```

### `Erro ao decifrar a senha (DPAPI)`

O blob foi provavelmente criado por outro usuário Windows ou em outra máquina, ou foi corrompido. Limpe `password_enc` e gere-o novamente com o usuário correto.

### `Erro: nao foi possivel conectar ao vCenter`

O motivo aparece na linha anterior. Para mais detalhes, execute com `-v`.

Depois verifique:

- DNS/FQDN e porta;
- conectividade HTTPS;
- usuário e senha;
- bloqueios de firewall ou proxy;
- disponibilidade do endpoint `/sdk`;
- permissões e bloqueio da conta;
- certificado inválido para o `host`, quando `verify_ssl = true`.

### Gráficos ou topologia não aparecem

Abra o console do navegador e verifique falhas ao carregar Chart.js ou Cytoscape.js. Em ambiente sem internet, instale as cópias locais conforme [Execução offline](#execução-offline).

### Métricas de VM aparecem como zero

Possíveis causas:

- contador indisponível na versão do vCenter;
- falta de permissão para métricas;
- VM desligada;
- ausência de amostra no intervalo em tempo real;
- falha temporária em `QueryPerf`.

### IP ou sistema operacional vazio

Essas informações vêm de `vm.guest` e podem depender de VMware Tools instalado, em execução e atualizado na VM.

### DRS Score ausente

As propriedades de DRS Score são esperadas em vSphere 7+ e dependem de suporte e configuração do cluster. HA/DRS/EVC básicos podem continuar disponíveis mesmo sem o score.

### Snapshot com tamanho zero

O tamanho depende de `layoutEx` e dos arquivos correlacionados pela API. Nem todos os ambientes, datastores ou estados expõem todos os dados necessários.

### Uplinks, LUNs ou capabilities vazios

A conta pode não ter permissão para essas propriedades, o host pode estar desconectado, ou o recurso pode não ser aplicável/suportado pela versão do ESXi.

## Limitações conhecidas

- O armazenamento seguro de senha é específico de Windows DPAPI.
- A validação TLS está desabilitada por padrão (habilite com `verify_ssl = true`).
- Não há filtro de escopo por datacenter/cluster na linha de comando; é coletado todo o inventário visível para a conta.
- Métricas representam uma amostra recente, não uma média histórica de longo prazo.
- Valores `0`, vazios ou `N/A` também podem significar propriedade indisponível ou erro recuperado, não necessariamente valor real zero.
- A estimativa de tamanho de snapshots e discos em uso depende de `layoutEx`.
- A simulação de capacidade é matemática e não substitui capacity planning completo.
- A simulação de desastre considera principalmente RAM livre e VMs ligadas; não reproduz integralmente as decisões de HA/DRS.
- A topologia agrega VMs como contagens e não representa redes padrão, cada VM ou todos os vínculos possíveis.
- O dashboard HTML pode ficar grande ao usar `--with-devices` em ambientes extensos.
- Sem bibliotecas vendorizadas, gráficos e topologia dependem de CDN.

## Estrutura do projeto

```text
vmware-analyzer-windows/
├── vmware-analyzer.py            # ponto de entrada (python vmware-analyzer.py)
├── vmware_analyzer/             # código do analisador
│   ├── cli.py                   # argumentos, fluxo principal e códigos de saída
│   ├── config.py                # vmware-analyzer.conf e senha com DPAPI
│   ├── connection.py            # contexto TLS e login
│   ├── vsphere_connect.py       # SmartConnect compatível com pyVmomi 8/9
│   ├── inventory.py             # inventário e leitura em lote (Property Collector)
│   ├── collectors/              # hosts, clusters, VMs, dispositivos, métricas,
│   │                            # datastores, snapshots, LUNs, vDS e storage_paths
│   │                            # (adapters, devices e paths do paths-validation)
│   ├── payloads.py              # Dashboard, capacidade, desastre, topologia, DRS
│   ├── history.py               # histórico JSON e timeline
│   ├── render.py                # dados das tabelas e geração do HTML (inventory)
│   ├── paths_compare.py         # comparação antes/depois e baseline (paths-validation)
│   ├── paths_report.py          # relatório HTML do paths-validation
│   ├── log.py, paths.py, util.py
├── templates/
│   ├── vmware-analyzer_inventory_template.html
│   └── vmware-analyzer_paths-validation_template.html
├── requirements.txt
├── vmware-analyzer.conf          # local, ignorado pelo Git
├── reports/                     # gerado localmente, ignorado pelo Git
│   └── history/
├── .gitignore
└── README.md
```

| Arquivo | Responsabilidade |
|---|---|
| `vmware-analyzer.py` | Ponto de entrada; chama `vmware_analyzer.cli`. |
| `vmware_analyzer/` | Coleta, cálculos, histórico e geração do dashboard, um módulo por responsabilidade. |
| `templates/vmware-analyzer_inventory_template.html` | Interface principal e lógica JavaScript das tabelas, dashboards e simuladores. |
| `templates/vmware-analyzer_paths-validation_template.html` | Template do relatório do `paths-validation`, independente do template do `inventory`, com o mesmo tema e visual. |
| `vmware-analyzer.conf` | Credenciais e opções locais. |
| `reports/` | Dashboards e históricos produzidos em execução. |

## Validação local

### Conferir a ajuda sem acessar o vCenter

```powershell
python vmware-analyzer.py --help
```

### Conferir a dependência instalada

```powershell
python -m pip show pyvmomi
```

### Teste funcional

Um teste funcional exige acesso autorizado ao vCenter:

```powershell
python vmware-analyzer.py inventory
```

Confirme ao final:

1. ausência de erro de conexão;
2. criação de `reports/vmware-analyzer_inventory_report_*.html`;
3. abertura das abas e tabelas no navegador;
4. carregamento dos gráficos e da topologia;
5. criação de `reports/history/run_*.json`;
6. ausência de senha em texto claro no arquivo de configuração.

Para testar a coleta detalhada:

```powershell
python vmware-analyzer.py inventory --with-devices
```