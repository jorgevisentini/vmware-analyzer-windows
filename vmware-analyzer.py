#!/usr/bin/env python3
"""VMware Analyzer para Windows.

Subcomandos: inventory (coleta o inventario do vCenter e gera o relatorio HTML
em reports/) e paths-validation. O codigo fica no pacote vmware_analyzer/; este
arquivo e apenas o ponto de entrada.
Uso: python vmware-analyzer.py --help
"""
import sys

from vmware_analyzer.cli import executar

if __name__ == "__main__":
    sys.exit(executar())
