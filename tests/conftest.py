import sys
from pathlib import Path

# Add Motores/atual to sys.path so test modules can import from it
_atual = Path(__file__).resolve().parent.parent / "Motores" / "atual"
sys.path.insert(0, str(_atual))
# Add Motores/atual/extrator para imports de utils.text, utils.cnpj etc.
sys.path.insert(0, str(_atual / "extrator"))
