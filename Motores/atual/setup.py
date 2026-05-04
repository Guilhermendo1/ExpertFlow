"""Setup shim — toda a configuração está em pyproject.toml.

Este arquivo existe apenas porque pip < 22 não suporta editable installs
(PEP 660) usando exclusivamente pyproject.toml. Manter ambos.
"""
from setuptools import setup

setup()
