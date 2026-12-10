"""Avaliação online do RUmo (Grupo 04) a partir do nosso CI: as perguntas-ouro deles na API publicada.

Lê rag/avaliacao/perguntas/perguntas_ouro.jsonl do repositório deles (checkout no workflow) e
pergunta em POST /perguntar com o token da integração (o mesmo que o Coleta usa). As chamadas
vão com X-RUmo-Origem: avaliacao, para ficarem fora do resumo de uso real.
Métricas (automáticas, sem juiz):
  disponibilidade    respostas HTTP 200
  com_fonte          respostas que acharam base e citaram ao menos uma fonte
  fonte_correta      respostas que citam ao menos um dos docs_esperados
  degradado          respostas que caíram para o modo extrativo (LLM fora)
  latencia_p50/p95   do campo tempo_ms
Só relata (sai 0): é monitoramento do sistema parceiro. Registra em /Shared/rumo-ci no MLflow.

Uso: RUMO_URL=https://... RUMO_API_TOKEN=... python scripts/avaliar_online_rumo.py <perguntas_ouro.jsonl>
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx


def percentil(v: list[int], p: float):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p * (len(v) - 1))))] if v else None


def avaliar(url: str, token: str, casos: list[dict], intervalo: float) -> dict:
    linhas = []
    with httpx.Client(timeout=90) as cliente:
        for i, c in enumerate(casos):
            if i:
                time.sleep(intervalo)
            try:
                r = cliente.post(f"{url.rstrip('/')}/perguntar", json={'pergunta': c['pergunta']},
                                 headers={'Authorization': f'Bearer {token}', 'X-RUmo-Origem': 'avaliacao'})
                if r.status_code in (401, 403):
                    raise SystemExit('Token recusado pela API do RUmo (RUMO_API_TOKEN).')
                corpo = r.json() if r.status_code == 200 else {}
            except (httpx.HTTPError, ValueError):
                r, corpo = None, {}
            docs = {f.get('doc_id') for f in corpo.get('fontes') or []}
            linhas.append({'id': c['id'], 'eixo': c.get('eixo'), 'ok': r is not None and r.status_code == 200,
                           'com_fonte': bool(corpo.get('encontrou_base')) and bool(docs),
                           'fonte_correta': bool(docs & set(c.get('docs_esperados') or [])),
                           'degradado': corpo.get('backend') == 'extrativo', 'tempo_ms': corpo.get('tempo_ms')})
            print(f"{c['id']:>4} {c.get('eixo', ''):<6} {'ok' if linhas[-1]['ok'] else 'FALHA'} fontes={sorted(d for d in docs if d)}", flush=True)
    taxa = lambda campo: round(sum(1 for l in linhas if l[campo]) / len(linhas), 4) if linhas else None   # noqa: E731
    tempos = [l['tempo_ms'] for l in linhas if isinstance(l['tempo_ms'], int)]
    metricas = {'casos': len(linhas), 'disponibilidade': taxa('ok'), 'com_fonte': taxa('com_fonte'),
                'fonte_correta': taxa('fonte_correta'), 'degradado': taxa('degradado'),
                'latencia_p50_ms': percentil(tempos, .5), 'latencia_p95_ms': percentil(tempos, .95)}
    for eixo in sorted({l['eixo'] for l in linhas if l['eixo']}):
        sub = [l for l in linhas if l['eixo'] == eixo]
        metricas[f'fonte_correta.{eixo}'] = round(statistics.mean(l['fonte_correta'] for l in sub), 4)
    return {'url': url, 'metricas': metricas, 'linhas': linhas}


def registrar(resultado: dict) -> None:
    if not os.environ.get('MLFLOW_TRACKING_URI'):
        return
    import mlflow
    pasta = '/Shared' if os.environ['MLFLOW_TRACKING_URI'].startswith('databricks') else ''
    mlflow.set_experiment(f"{pasta}/{os.environ.get('RUMO_EXPERIMENTO_CI', 'rumo-ci')}" if pasta else 'rumo-ci')
    with mlflow.start_run(run_name=f"online-rumo-{time.strftime('%Y-%m-%d')}"):
        mlflow.set_tags({'tipo': 'avaliacao_online', 'sistema': 'rumo', 'url': resultado['url']})
        mlflow.log_metrics({k: float(v) for k, v in resultado['metricas'].items() if v is not None})
        mlflow.log_dict(resultado, 'avaliacao_online_rumo.json')


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('perguntas', help='caminho do perguntas_ouro.jsonl do RUmo')
    parser.add_argument('--limite', type=int)
    parser.add_argument('--intervalo', type=float, default=3.0, help='segundos entre perguntas (limite deles: 30/min por IP)')
    parser.add_argument('--mlflow', action='store_true')
    args = parser.parse_args()
    url, token = os.environ.get('RUMO_URL', '').strip(), os.environ.get('RUMO_API_TOKEN', '').strip()
    if not url or not token:
        print('Sem RUMO_URL ou RUMO_API_TOKEN: avaliação do RUmo pulada.')
        return 0
    casos = [json.loads(l) for l in Path(args.perguntas).read_text(encoding='utf-8').splitlines() if l.strip()]
    resultado = avaliar(url, token, casos[:args.limite] if args.limite else casos, args.intervalo)
    m = resultado['metricas']
    resumo = '\n'.join([f"### Avaliação online · RUmo ({m['casos']} perguntas-ouro)", '', '| métrica | valor |', '|---|---|',
                        *[f'| {k} | {"—" if v is None else v} |' for k, v in m.items()]]) + '\n'
    print(resumo)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(resumo)
    if args.mlflow:
        registrar(resultado)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
