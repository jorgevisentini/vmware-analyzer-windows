"""Caminhos do projeto, sempre a partir da pasta do projeto (nunca do diretorio atual)."""

from pathlib import Path


# Pasta do projeto (a que contem vmware-analyzer.py, templates/ e reports/). O
# script pode ser chamado de qualquer pasta: nada depende do diretorio atual.
BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / 'vmware-analyzer.conf'
TEMPLATES_DIR = BASE_DIR / 'templates'
REPORTS_DIR = BASE_DIR / 'reports'


def _resolver_caminho(caminho):
    """Caminho absoluto; caminhos relativos sao resolvidos a partir de BASE_DIR."""
    p = Path(str(caminho)).expanduser()
    return p if p.is_absolute() else BASE_DIR / p
