import sys
from pathlib import Path

# Add Motores/atual to sys.path so test modules can import from it
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual"))
