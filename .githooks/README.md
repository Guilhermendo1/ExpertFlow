# Git Hooks do SmartFlow

Hooks versionados para manter qualidade do código.

## Ativação (uma vez por clone)

```bash
git config core.hooksPath .githooks
```

Isso faz o Git procurar hooks nesta pasta em vez de `.git/hooks/`.

## Hooks disponíveis

### `pre-commit`
Roda automaticamente **antes** de cada `git commit`. Executa a suite de testes
de regressão do extrator se algum arquivo Python em `Motores/atual/extrator/`
foi modificado.

**Comportamento:**
- Nenhum arquivo `.py` do extrator alterado → hook não roda (commit prossegue)
- Arquivos alterados + testes passam → commit prossegue
- Arquivos alterados + testes falham → commit abortado

**Tempo médio:** ~150ms (14 testes).

## Bypass pontual

Use com cuidado — só em casos excepcionais (ex: commit de doc sem código):

```bash
git commit --no-verify -m "docs: ..."
```

## Desativação

```bash
git config --unset core.hooksPath
```
