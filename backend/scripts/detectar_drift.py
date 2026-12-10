"""Detecção de drift: compara a rodada mais recente com as anteriores no MLflow e sinaliza desvios.

Lê os runs de um experimento de acompanhamento (fcte-campus-ci ou rumo-ci) por tipo
(monitor_traces, avaliacao_online, recuperacao_ci). Para cada métrica vigiada, a linha de base
é a média das até 4 rodadas anteriores do mesmo tipo. Três famílias de drift:
  qualidade   (o modelo ou a base mudou de comportamento): rastreabilidade, fonte_correta,
              disponibilidade, ausencia, hit@k, recall, MRR caem mais que QUEDA_MAX (absoluto)
  desempenho  latência p95 com LLM sobe mais que ALTA_MAX (relativo)
  uso/custo   tokens e custo por pergunta sobem mais que ALTA_MAX (relativo): pergunta maior,
              contexto maior ou troca de preço
Sem histórico (menos de 2 rodadas), só registra. Escreve o relatório em --saida (markdown) e no
GITHUB_STEP_SUMMARY; sai com código 1 se houver drift, para o workflow abrir o alerta.

Uso: python scripts/detectar_drift.py --experimento fcte-campus-ci [--saida drift.md]
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys

QUEDA_MAX = 0.10   # queda absoluta tolerada nas taxas (0 a 1)
ALTA_MAX = 0.50    # alta relativa tolerada em latência, tokens e custo
JANELA = 4

VIGIADAS = {
    'avaliacao_online': {'queda': ['disponibilidade', 'rastreabilidade', 'fonte_correta', 'ausencia', 'com_fonte'],
                         'alta': ['latencia_p95_ms']},
    'recuperacao_ci': {'queda': ['geral.hit_at_k', 'geral.recall_medio', 'geral.mrr'], 'alta': []},
    'monitor_traces': {'queda': [],
                       'alta': ['latencia_p95_ms.llm', 'tokens_por_pergunta', 'custo_por_pergunta_usd']},
}


def experimento(nome: str) -> str:
    pasta = '/Shared' if os.environ.get('MLFLOW_TRACKING_URI', '').startswith('databricks') else ''
    return f'{pasta}/{nome}' if pasta and not nome.startswith('/') else nome


def comparar(runs: list, regras: dict) -> tuple[list[str], list[str]]:
    """runs do mais novo para o mais antigo. Devolve (alertas, linhas da tabela)."""
    atual, anteriores = runs[0].data.metrics, [r.data.metrics for r in runs[1:JANELA + 1]]
    alertas, linhas = [], []
    for tipo_regra, nomes in (('queda', regras['queda']), ('alta', regras['alta'])):
        for nome in nomes:
            if nome not in atual:
                continue
            base = [m[nome] for m in anteriores if nome in m]
            if not base:
                linhas.append(f'| {nome} | {atual[nome]:.4g} | — | sem histórico |')
                continue
            media = statistics.mean(base)
            if tipo_regra == 'queda':
                desvio = atual[nome] - media
                ruim = desvio < -QUEDA_MAX
                txt = f'{desvio:+.3f}'
            else:
                desvio = (atual[nome] - media) / media if media else 0.0
                ruim = desvio > ALTA_MAX
                txt = f'{desvio:+.0%}'
            linhas.append(f"| {nome} | {atual[nome]:.4g} | {media:.4g} | {txt}{' ⚠️' if ruim else ''} |")
            if ruim:
                alertas.append(f'{nome}: {atual[nome]:.4g} contra média {media:.4g} das últimas {len(base)} rodadas ({txt})')
    return alertas, linhas


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--experimento', default='fcte-campus-ci')
    parser.add_argument('--saida', help='arquivo markdown com o relatório')
    args = parser.parse_args()
    if not os.environ.get('MLFLOW_TRACKING_URI'):
        print('Defina MLFLOW_TRACKING_URI.')
        return 2
    from mlflow import MlflowClient
    cliente = MlflowClient()
    exp = cliente.get_experiment_by_name(experimento(args.experimento))
    if exp is None:
        print(f'Experimento {args.experimento} não encontrado.')
        return 0
    partes, todos = [f'## Drift · {args.experimento}', ''], []
    for tipo, regras in VIGIADAS.items():
        runs = cliente.search_runs([exp.experiment_id], filter_string=f"tags.tipo = '{tipo}'",
                                   order_by=['attributes.start_time DESC'], max_results=JANELA + 1)
        if not runs:
            continue
        alertas, linhas = comparar(runs, regras)
        partes += [f'### {tipo} · {runs[0].info.run_name}', '', '| métrica | atual | média anterior | desvio |',
                   '|---|---|---|---|', *linhas, '']
        todos += [f'{tipo} → {a}' for a in alertas]
    partes += ['**Drift detectado:**', *[f'- {a}' for a in todos]] if todos else ['Nenhum drift acima dos limites.']
    relatorio = '\n'.join(partes) + '\n'
    print(relatorio)
    if args.saida:
        with open(args.saida, 'w', encoding='utf-8') as f:
            f.write(relatorio)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(relatorio)
    return 1 if todos else 0


if __name__ == '__main__':
    raise SystemExit(main())
