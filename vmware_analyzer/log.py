"""Logging: avisos e erros em stderr, progresso em stdout e arquivo de log opcional."""

import logging
import sys
from pathlib import Path


LOGGER = logging.getLogger('vmware_analyzer')


class _MaxLevelFilter(logging.Filter):
    def __init__(self, max_level):
        super().__init__()
        self.max_level = max_level

    def filter(self, record):
        return record.levelno <= self.max_level


def configurar_logging(nivel_console, log_file=None):
    """Configura o logging do analisador.

    nivel_console: 0 = so avisos e erros, 1 = progresso, 2 = detalhado.
    Avisos e erros vao sempre para stderr; o restante para stdout. Com log_file,
    tudo (inclusive o nivel detalhado) tambem e gravado no arquivo, com data e hora.
    """
    LOGGER.handlers.clear()
    LOGGER.setLevel(logging.DEBUG)
    LOGGER.propagate = False
    console_level = {0: logging.WARNING, 1: logging.INFO}.get(nivel_console, logging.DEBUG)
    simples = logging.Formatter('%(message)s')
    out = logging.StreamHandler(sys.stdout)
    out.setLevel(console_level)
    out.addFilter(_MaxLevelFilter(logging.INFO))
    out.setFormatter(simples)
    err = logging.StreamHandler(sys.stderr)
    err.setLevel(logging.WARNING)
    err.setFormatter(simples)
    LOGGER.addHandler(out)
    LOGGER.addHandler(err)
    if log_file:
        try:
            caminho = Path(log_file)
            caminho.parent.mkdir(parents=True, exist_ok=True)
            arquivo = logging.FileHandler(caminho, encoding='utf-8')
            arquivo.setLevel(logging.DEBUG)
            arquivo.setFormatter(logging.Formatter('%(asctime)s %(levelname)-7s [%(threadName)s] %(message)s'))
            LOGGER.addHandler(arquivo)
        except OSError as e:
            LOGGER.warning(f" Aviso: nao foi possivel abrir o arquivo de log '{log_file}': {e}")


def debug_print(message, level=1):
    """Encaminha mensagens para o logging.

    Mensagens que comecam com 'Erro' viram ERROR e com 'Aviso' viram WARNING: sao
    sempre exibidas, mesmo com -q. As demais seguem o nivel pedido
    (1 = progresso, 2 = detalhado).
    """
    text = str(message)
    head = text.lstrip().lower()
    if head.startswith('erro'):
        LOGGER.error(text)
    elif head.startswith('aviso'):
        LOGGER.warning(text)
    elif level >= 2:
        LOGGER.debug(text)
    else:
        LOGGER.info(text)
