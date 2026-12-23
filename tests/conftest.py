"""Deixa a pasta custom_components visível para os testes."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
