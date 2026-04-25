# SmartFlow Extrator

Sistema Python para extrair dados estruturados de processos judiciais trabalhistas (PDFs do PJe).

> **Para integração:** ver [`INTEGRATION.md`](./INTEGRATION.md) — guia completo (auto-contido, pode ser entregue a outro agente AI).
> **Exemplo de output:** ver [`INTEGRATION_example_output.json`](./INTEGRATION_example_output.json)

## TL;DR

```bash
# Setup
cd Motores/atual && pip install -e .

# Use programaticamente
python3 -c "
import os, sys
sys.path.insert(0, '.')
os.chdir('extrator')
from extrator.extract_final import process_file
print(process_file('Processo_1234567-89.2024.5.02.0001'))
"

# Ou via CLI
PYTHONPATH=. python3 -m extrator.extract_final --file 1234567-89

# Ver qualidade do batch
PYTHONPATH=. python3 -m extrator.scripts.quality_report

# Rodar testes
python3 -m unittest discover -s extrator/tests
```

## Status

- **39 testes** automatizados (4.2s)
- **168 processos** validados (TRT2, TRT15)
- **0 bugs reais** em Data de Demissão
- **9 alertas** de validação automática
- **0.87s** tempo médio por processo

## Pipeline completo

```
PDF → pdftotext → TXT → process_file() → JSON (56 campos) → Supabase → laudo / checklist / chat
```

## Quando precisar de ajuda

1. **Como integrar?** → [`INTEGRATION.md`](./INTEGRATION.md)
2. **O que cada campo significa?** → [`INTEGRATION.md` § 4](./INTEGRATION.md#4-schema-de-dados--input-e-output)
3. **Algum campo está vazio sem motivo?** → rodar `quality_report` filtrado
4. **Quer adicionar TRT/Vara novo?** → [`INTEGRATION.md` § 11](./INTEGRATION.md#11-como-adicionar-novo-trtvara)
5. **Bug ou regressão?** → checar `tests/test_tier1_regression.py` e `tests/test_golden_anchors.py`
