"""Avaliação online: as perguntas anotadas contra a API publicada (POST /perguntar, Bearer).

Roda depois do deploy (CD) e toda semana. Gasta cota do Gemini: uma chamada por pergunta.
Métricas automáticas (sem juiz LLM; o julgamento semântico continua humano, avaliar_rag.py):
  disponibilidade  respostas que não vieram 'unavailable';
  rastreabilidade  respondidas em que toda afirmação cita só trechos entregues na resposta;
  fonte_correta    respondíveis cuja resposta cita ao menos uma fonte da evidência anotada;
  ausencia         não respondíveis que voltaram 'insufficient' (o RAG recusou sem evidência);
  latencia_p50/p95 em ms, do campo tempo_ms.
Portão em avaliacao/limiares_ci.json["online"]. Registra no MLflow se MLFLOW_TRACKING_URI existir.

Uso: RAG_URL=https://... RAG_API_TOKEN=... python scripts/avaliar_online.py [--limite N] [--saida pasta] [--mlflow]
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

RAIZ = Path(__file__).resolve().parents[1]
CONJUNTOS = ('gabarito', 'conferencia_final', 'conferencia_coloquial')
LIMIARES = RAIZ / 'avaliacao' / 'limiares_ci.json'


def perguntas() -> list[dict]:
    saida = []
    for nome in CONJUNTOS:
        for p in json.loads((RAIZ / f'avaliacao/{nome}.json').read_text(encoding='utf-8'))['perguntas']:
            saida.append({**p, 'conjunto': nome})
    return saida


def perguntar(cliente: httpx.Client, url: str, token: str, texto: str, tentativas: int) -> dict:
    for tentativa in range(tentativas):
        try:
            r = cliente.post(f"{url.rstrip('/')}/perguntar", json={'pergunta': texto},
                             headers={'Authorization': f'Bearer {token}', 'X-RAG-Avaliacao': '1'})
            if r.status_code in (401, 403):
                raise SystemExit('Token recusado pela API (RAG_API_TOKEN).')
            corpo = r.json()
            if corpo.get('status') != 'unavailable' or tentativa == tentativas - 1:
                return corpo
        except (httpx.HTTPError, ValueError):
            if tentativa == tentativas - 1:
                return {'status': 'unavailable', 'fontes': [], 'afirmacoes': [], 'trechos': [], 'tempo_ms': None}
        time.sleep(10 * (tentativa + 1))
    return {'status': 'unavailable'}


def avaliar(url: str, token: str, limite: int | None, intervalo: float, tentativas: int) -> dict:
    lista = perguntas()[:limite] if limite else perguntas()
    linhas = []
    with httpx.Client(timeout=120) as cliente:
        for i, p in enumerate(lista):
            if i:
                time.sleep(intervalo)
            r = perguntar(cliente, url, token, p['pergunta'], tentativas)
            ids = {t.get('chunk_id') for t in r.get('trechos') or []}
            citados = [cid for a in r.get('afirmacoes') or [] for cid in a.get('chunk_ids') or []]
            esperadas = {ev['source_id'] for ev in p.get('evidencias') or []}
            linhas.append({
                'id': p['id'], 'conjunto': p['conjunto'], 'respondivel': bool(p.get('respondiveis')), 'status': r.get('status'),
                'rastreavel': r.get('status') != 'answered' or (bool(r.get('fontes')) and bool(citados) and set(citados) <= ids),
                'fonte_correta': bool(esperadas & {f.get('doc_id') for f in r.get('fontes') or []}),
                'tempo_ms': r.get('tempo_ms'), 'base_version': r.get('base_version')})
            print(f"{p['id']:>4} {p['conjunto']:<22} {r.get('status')}", flush=True)
    def taxa(sub, campo):
        return round(sum(1 for l in sub if campo(l)) / len(sub), 4) if sub else None
    respondiveis = [l for l in linhas if l['respondivel']]
    sem_resposta = [l for l in linhas if not l['respondivel']]
    respondidas = [l for l in linhas if l['status'] == 'answered']
    tempos = sorted(l['tempo_ms'] for l in linhas if isinstance(l['tempo_ms'], int))
    return {
        'url': url, 'casos': len(linhas), 'base_version': next((l['base_version'] for l in linhas if l['base_version']), None),
        'metricas': {
            'disponibilidade': taxa(linhas, lambda l: l['status'] != 'unavailable'),
            'rastreabilidade': taxa(respondidas, lambda l: l['rastreavel']),
            'fonte_correta': taxa(respondiveis, lambda l: l['fonte_correta']),
            'ausencia': taxa(sem_resposta, lambda l: l['status'] == 'insufficient'),
            'latencia_p50_ms': statistics.median(tempos) if tempos else None,
            'latencia_p95_ms': tempos[min(len(tempos) - 1, int(0.95 * len(tempos)))] if tempos else None,
        },
        'linhas': linhas,
    }


def conferir(resultado: dict, limiares: dict) -> list[str]:
    problemas = []
    m = resultado['metricas']
    for nome, minimo in limiares.get('minimos', {}).items():
        if m.get(nome) is not None and m[nome] + 1e-9 < minimo:
            problemas.append(f'{nome} = {m[nome]:.3f} abaixo do mínimo {minimo:.3f}')
    teto = limiares.get('latencia_p95_ms_maximo')
    if teto and m.get('latencia_p95_ms') and m['latencia_p95_ms'] > teto:
        problemas.append(f"latência p95 = {m['latencia_p95_ms']} ms acima de {teto} ms")
    return problemas


def markdown(resultado: dict, problemas: list[str]) -> str:
    m = resultado['metricas']
    fmt = lambda v: '—' if v is None else (f'{v:.3f}' if isinstance(v, float) else str(v))   # noqa: E731
    linhas = [f"### Avaliação online · {resultado['casos']} perguntas · base `{resultado['base_version']}`", '',
              '| métrica | valor |', '|---|---|', *[f'| {k} | {fmt(v)} |' for k, v in m.items()], '']
    linhas.append('**Reprovado:** ' + '; '.join(problemas) if problemas else '**Aprovado.**')
    return '\n'.join(linhas) + '\n'


def registrar_mlflow(resultado: dict) -> None:
    if not os.environ.get('MLFLOW_TRACKING_URI'):
        return
    import mlflow
    nome = os.environ.get('MLFLOW_EXPERIMENT_CI', 'fcte-campus-ci')
    # Mesma regra de rag.telemetria.nome_experimento: no Databricks o experimento precisa de caminho absoluto.
    pasta = os.environ.get('RAG_MLFLOW_PASTA', '').strip() or ('/Shared' if os.environ['MLFLOW_TRACKING_URI'].startswith('databricks') else '')
    mlflow.set_experiment(f"{pasta.rstrip('/')}/{nome}" if pasta and not nome.startswith('/') else nome)
    with mlflow.start_run(run_name=f"online-{os.environ.get('GITHUB_SHA', 'local')[:7]}"):
        mlflow.set_tags({'tipo': 'avaliacao_online', 'url': resultado['url'], 'git_sha': os.environ.get('GITHUB_SHA', ''),
                         'base_version': resultado['base_version'] or ''})
        mlflow.log_metrics({k: float(v) for k, v in resultado['metricas'].items() if v is not None})
        mlflow.log_dict(resultado, 'avaliacao_online.json')


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--limite', type=int, help='só as N primeiras perguntas (teste rápido)')
    parser.add_argument('--intervalo', type=float, default=4.0, help='segundos entre perguntas (cota do Gemini)')
    parser.add_argument('--tentativas', type=int, default=2)
    parser.add_argument('--saida')
    parser.add_argument('--mlflow', action='store_true')
    args = parser.parse_args()
    url, token = os.environ.get('RAG_URL', '').strip(), os.environ.get('RAG_API_TOKEN', '').strip()
    if not url or not token:
        print('Defina RAG_URL e RAG_API_TOKEN.')
        return 2
    resultado = avaliar(url, token, args.limite, args.intervalo, args.tentativas)
    problemas = conferir(resultado, json.loads(LIMIARES.read_text(encoding='utf-8')).get('online', {}))
    resumo = markdown(resultado, problemas)
    print(resumo)
    if args.saida:
        pasta = Path(args.saida)
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / 'resultado.json').write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(resumo)
    if args.mlflow:
        registrar_mlflow(resultado)
    return 1 if problemas else 0


if __name__ == '__main__':
    raise SystemExit(main())
