# SmartFlow Extrator + Relatório EPI

Dois módulos integrados:

1. **`extrator/`** — extrai dados estruturados de processos trabalhistas (PJe) → JSON com 56 campos
2. **`extrator/relatorio_epi/`** — gera relatório pericial de EPIs (DOCX + JSON) → módulo apartado, pago sob demanda

## 📚 Documentação

| Para... | Leia |
|---|---|
| Visão geral do extrator (input PDF → JSON) | [`INTEGRATION.md`](./INTEGRATION.md) |
| Schema dos 56 campos do JSON | [`INTEGRATION.md` § 4](./INTEGRATION.md#4-schema-de-dados--input-e-output) |
| Exemplo de output | [`INTEGRATION_example_output.json`](./INTEGRATION_example_output.json) |
| **Relatório de EPI** (módulo apartado pago) | [`relatorio_epi/INTEGRATION.md`](./relatorio_epi/INTEGRATION.md) |
| Schema da tabela `relatorios_epi` | [`../database/migrations/2026-04-29-relatorios-epi.sql`](../database/migrations/2026-04-29-relatorios-epi.sql) |

## TL;DR

```bash
# Setup
cd Motores/atual && pip install -e .

# Extrair processo (PDF → JSON estruturado)
PYTHONPATH=. python3 -m extrator.extract_final --file 1234567-89

# Gerar relatório de EPI (DOCX + JSON + Supabase)
PYTHONPATH=. python3 -m extrator.relatorio_epi 1001424-29.2025.5.02.0511

# Ver qualidade do batch
PYTHONPATH=. python3 -m extrator.scripts.quality_report

# Rodar testes
python3 -m unittest discover -s extrator/tests
# Ran 66 tests in 4.5s — OK
```

## Status do sistema

| Métrica | Valor |
|---|---|
| Processos validados | 168 |
| TRTs cobertos | TRT2, TRT15 |
| Tempo médio extração | 0.87s/processo |
| Tempo médio relatório EPI | 1.3-1.5s (CAs cached) ou 9-12s (com crawler) |
| Bugs reais em Data Demissão | **0** |
| Testes automatizados | **66** |
| Custo amortizado | ~R$ 0.0015/processo |

## Pipeline completo

```
PDF do processo
  ↓ pdftotext
TXT
  ↓ extract_final.process_file()
JSON 56 campos → Supabase processos
  │
  ├─→ checklist (módulo separado)
  ├─→ laudo (módulo separado)
  ├─→ chat RAG (módulo separado)
  └─→ relatorio_epi (apartado, pago)
       │
       ↓ relatorio_epi.gerar()
       ├─ Crawler enriquece CAs (consultaca.com)
       ├─ Detecta CAs vencidos
       ├─ Calcula cobertura temporal por agente
       ↓
       DOCX + JSON → Supabase relatorios_epi + Storage
```

## Quando precisar de ajuda

1. **Como integrar o extrator?** → [`INTEGRATION.md`](./INTEGRATION.md)
2. **Como integrar o relatório de EPI?** → [`relatorio_epi/INTEGRATION.md`](./relatorio_epi/INTEGRATION.md)
3. **O que cada campo significa?** → Schema no INTEGRATION.md correspondente
4. **Algum campo está vazio sem motivo?** → rodar `quality_report` filtrado
5. **Quer adicionar TRT/Vara novo?** → [`INTEGRATION.md` § 11](./INTEGRATION.md#11-como-adicionar-novo-trtvara)
6. **Quer adicionar agente NR à matriz?** → [`relatorio_epi/INTEGRATION.md` § 13](./relatorio_epi/INTEGRATION.md#13-como-adicionar-novo-agente-na-matriz)
7. **Bug ou regressão?** → checar testes em `tests/`
