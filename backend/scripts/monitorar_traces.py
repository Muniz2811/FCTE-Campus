"""Resumo dos traces reais do RAG (as perguntas que chegaram, inclusive do Coleta) num período.

Lê o experimento de traces (RAG_MLFLOW_EXPERIMENT, padrão fcte-campus-rag; /Shared/... no
Databricks) e registra num run do experimento do CI (fcte-campus-ci) as métricas agregadas que
um trace sozinho não tem:
  traces, perguntas_llm (traces com chamada ao Gemini), erros (sem a avaliação automática);
  latencia_p50/p95/p99_ms (todas e só as que chamaram o Gemini, e por modo);
  tokens_entrada/saida/total, tokens_por_pergunta;
  custo_total_usd, custo_por_pergunta_usd (de mlflow.trace.cost; traces antigos sem custo são
  calculados pela mesma tabela de preços do MLflow, a partir do modelo e dos tokens).
O custo de cada pergunta, ao vivo, já vai no próprio trace (rag/telemetria.py).

Serve também para outro RAG no mesmo Databricks (ex.: o RUmo, do Grupo 04): --traces rumo-rag
--saida rumo-ci --preco-entrada 0.075 --preco-saida 0.30 (US$ por milhão de tokens; para modelos
que a tabela do MLflow não conhece, como o gpt-oss-20b na Groq).

Uso: python scripts/monitorar_traces.py [--dias 7] [--traces nome] [--saida nome]
     [--preco-entrada X --preco-saida Y] [--sem-registrar]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MODELO_PADRAO = 'gemini-3.5-flash-lite'


def experimento(nome: str) -> str:
    pasta = os.environ.get('RAG_MLFLOW_PASTA', '').strip() or ('/Shared' if os.environ.get('MLFLOW_TRACKING_URI', '').startswith('databricks') else '')
    return f"{pasta.rstrip('/')}/{nome}" if pasta and not nome.startswith('/') else nome


def percentil(valores: list[float], p: float) -> float | None:
    if not valores:
        return None
    v = sorted(valores)
    return float(v[min(len(v) - 1, int(round(p * (len(v) - 1))))])


def ler_traces(cliente, exp_id: str, desde_ms: int) -> list:
    saida, token = [], None
    while True:
        pagina = cliente.search_traces(locations=[exp_id], max_results=500, order_by=['timestamp_ms DESC'], page_token=token)
        for t in pagina:
            if t.info.request_time < desde_ms:
                return saida
            saida.append(t)
        token = pagina.token
        if not token:
            return saida


PRECOS: tuple[float, float] | None = None   # (entrada, saída) em US$ por milhão de tokens


def custo_de(t) -> float | None:
    meta = t.info.trace_metadata
    if meta.get('mlflow.trace.cost'):
        return float(json.loads(meta['mlflow.trace.cost']).get('total_cost') or 0)
    uso = json.loads(meta['mlflow.trace.tokenUsage']) if meta.get('mlflow.trace.tokenUsage') else None
    if not uso:
        return None
    if PRECOS:
        return (int(uso.get('input_tokens', 0)) * PRECOS[0] + int(uso.get('output_tokens', 0)) * PRECOS[1]) / 1e6
    from mlflow.tracing.utils import calculate_cost_by_model_and_token_usage
    calc = calculate_cost_by_model_and_token_usage(os.environ.get('GEMINI_MODEL', MODELO_PADRAO), uso, 'gemini')
    return float(calc['total_cost']) if calc else None


def resumir(traces: list) -> dict:
    m: dict[str, float | int | None] = {'traces': len(traces)}
    lat_todas = [t.info.execution_duration for t in traces if t.info.execution_duration]
    com_llm = [t for t in traces if t.info.trace_metadata.get('mlflow.trace.tokenUsage')]
    lat_llm = [t.info.execution_duration for t in com_llm if t.info.execution_duration]
    m['perguntas_llm'] = len(com_llm)
    m['erros'] = sum(1 for t in traces if str(t.info.state).upper().endswith('ERROR'))
    for nome, lat in (('todas', lat_todas), ('llm', lat_llm)):
        for p in (50, 95, 99):
            m[f'latencia_p{p}_ms.{nome}'] = percentil(lat, p / 100)
    por_modo = defaultdict(list)
    for t in com_llm:
        por_modo[t.info.tags.get('modo') or 'sem_modo'].append(t.info.execution_duration)
    for modo, lat in por_modo.items():
        m[f'latencia_p95_ms.{modo}'] = percentil([x for x in lat if x], .95)
        m[f'perguntas.{modo}'] = len(lat)
    usos = [json.loads(t.info.trace_metadata['mlflow.trace.tokenUsage']) for t in com_llm]
    for chave, nome in (('input_tokens', 'tokens_entrada'), ('output_tokens', 'tokens_saida'), ('total_tokens', 'tokens_total')):
        m[nome] = sum(int(u.get(chave, 0)) for u in usos)
    m['tokens_por_pergunta'] = round(m['tokens_total'] / len(usos), 1) if usos else None
    custos = [c for c in (custo_de(t) for t in com_llm) if c is not None]
    m['custo_total_usd'] = round(sum(custos), 6)
    m['custo_por_pergunta_usd'] = round(statistics.mean(custos), 6) if custos else None
    m['custo_p95_usd'] = percentil(custos, .95)
    return m


def markdown(m: dict, dias: int) -> str:
    fmt = lambda v: '—' if v is None else (f'{v:.6f}' if isinstance(v, float) and v < 1 else (f'{v:,.0f}' if isinstance(v, float) else str(v)))   # noqa: E731
    linhas = [f'### Traces reais do RAG · últimos {dias} dias', '', '| métrica | valor |', '|---|---|']
    linhas += [f'| {k} | {fmt(v)} |' for k, v in m.items()]
    return '\n'.join(linhas) + '\n'


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dias', type=int, default=7)
    parser.add_argument('--traces', default=os.environ.get('RAG_MLFLOW_EXPERIMENT', 'fcte-campus-rag'), help='experimento dos traces')
    parser.add_argument('--saida', default=os.environ.get('MLFLOW_EXPERIMENT_CI', 'fcte-campus-ci'), help='experimento onde registrar')
    parser.add_argument('--preco-entrada', type=float, help='US$ por milhão de tokens de entrada (traces sem custo)')
    parser.add_argument('--preco-saida', type=float, help='US$ por milhão de tokens de saída (traces sem custo)')
    parser.add_argument('--sem-registrar', action='store_true', help='só imprime, não cria run no MLflow')
    args = parser.parse_args()
    global PRECOS
    if args.preco_entrada is not None and args.preco_saida is not None:
        PRECOS = (args.preco_entrada, args.preco_saida)
    if not os.environ.get('MLFLOW_TRACKING_URI'):
        print('Defina MLFLOW_TRACKING_URI (e DATABRICKS_HOST/DATABRICKS_TOKEN no Databricks).')
        return 2
    import mlflow
    from mlflow import MlflowClient
    cliente = MlflowClient()
    exp = cliente.get_experiment_by_name(experimento(args.traces))
    if exp is None:
        print('Experimento de traces não encontrado.')
        return 1
    desde = int((time.time() - args.dias * 86400) * 1000)
    # Só uso real: fora as perguntas da avaliação automática (origem 'avaliacao').
    traces = [t for t in ler_traces(cliente, exp.experiment_id, desde) if t.info.tags.get('origem') != 'avaliacao']
    metricas = resumir(traces)
    resumo = markdown(metricas, args.dias).replace('### Traces reais do RAG', f'### Traces reais · {args.traces}')
    print(resumo)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(resumo)
    if not args.sem_registrar:
        mlflow.set_experiment(experimento(args.saida))
        with mlflow.start_run(run_name=f"monitor-traces-{time.strftime('%Y-%m-%d')}"):
            mlflow.set_tags({'tipo': 'monitor_traces', 'dias': str(args.dias), 'experimento_traces': exp.name})
            mlflow.log_metrics({k: float(v) for k, v in metricas.items() if v is not None})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
