"""Avaliação de recuperação para o CI: a evidência anotada chega aos 5 trechos entregues?

Roda a busca real (`rag.consulta.busca.buscar`) no modo BM25 do perfil light sobre o corpus
versionado (data/chunks/chunks.jsonl), sem Chroma, sem modelos e sem Gemini: determinística,
grátis e em segundos. Usa as perguntas com evidência anotada dos três conjuntos (gabarito,
conferencia_final, conferencia_coloquial) e a relevância automática do experimento_busca.py
(mesma fonte e >= 60% das palavras do trecho anotado).

Métricas: hit@k (alguma evidência nos k entregues), recall médio (fração das evidências
cobertas), MRR (1/posição do primeiro trecho que cobre uma evidência). O portão compara com
avaliacao/limiares_ci.json e sai com código 1 se cair abaixo: segura regressão de chunking,
catálogo, BM25, entidades ou do próprio gabarito. Não mede a resposta (isso é a avaliação
online, scripts/avaliar_online.py) nem o perfil full (E5 + reranker), que exige os modelos.

Uso: python scripts/avaliar_recuperacao_ci.py [--saida pasta] [--mlflow] [--atualizar-linha-base]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
from copy import deepcopy
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / 'scripts'))

from rag.armazenamento.indice import metadados_chunk  # noqa: E402
from rag.config import caminho_projeto, carregar_config  # noqa: E402
from rag.consulta.busca import buscar  # noqa: E402
from experimento_busca import casos, cobre  # noqa: E402

LIMIARES = RAIZ / 'avaliacao' / 'limiares_ci.json'


def base_lexical(config: dict) -> tuple[list[dict], dict]:
    """Os trechos como o índice os guarda (metadados + texto), lidos do corpus versionado."""
    arquivo = caminho_projeto(config['caminhos']['chunks'])
    bruto = arquivo.read_bytes()
    chunks = [json.loads(l) for l in bruto.decode('utf-8').splitlines() if l.strip()]
    trechos = [{**metadados_chunk(c), 'chunk_id': c['chunk_id'], 'texto': c['texto'], 'secoes': c['secoes']} for c in chunks]
    manifesto = {'assinatura': 'ci-' + hashlib.sha256(bruto).hexdigest()[:12], 'embeddings': None,
                 'indice': {'colecao': 'ci-bm25', 'total': len(trechos)},
                 'corpus': {'total_fontes': len({c['source_id'] for c in chunks})}}
    return trechos, manifesto


def avaliar(config: dict) -> dict:
    cfg = deepcopy(config)
    cfg['busca']['metodo'] = 'bm25'
    cfg['busca']['reranker']['ativo'] = False
    base = base_lexical(cfg)
    linhas = []
    for caso in casos():
        trechos = buscar(caso['pergunta'], cfg, base_lexical=base)['trechos']
        cobertas = [any(cobre(ev, t) for t in trechos) for ev in caso['evidencias']]
        primeira = next((i for i, t in enumerate(trechos, 1) if any(cobre(ev, t) for ev in caso['evidencias'])), None)
        linhas.append({'id': caso['id'], 'conjunto': caso['conjunto'], 'tipo': caso['tipo'],
                       'hit': any(cobertas), 'recall': sum(cobertas) / len(cobertas),
                       'rr': 1 / primeira if primeira else 0.0, 'entregues': [t['chunk_id'] for t in trechos]})

    def resumo(sub):
        return {'casos': len(sub), 'hit_at_k': round(statistics.mean(l['hit'] for l in sub), 4),
                'recall_medio': round(statistics.mean(l['recall'] for l in sub), 4),
                'mrr': round(statistics.mean(l['rr'] for l in sub), 4)}
    return {'k': cfg['busca']['top_k'], 'metodo': 'bm25', 'assinatura_corpus': base[1]['assinatura'],
            'geral': resumo(linhas),
            'por_conjunto': {c: resumo([l for l in linhas if l['conjunto'] == c]) for c in sorted({l['conjunto'] for l in linhas})},
            'falhas': [l['id'] for l in linhas if not l['hit']], 'linhas': linhas}


def conferir(resultado: dict, limiares: dict) -> list[str]:
    problemas = []
    for nome, minimo in limiares['minimos'].items():
        valor = resultado['geral'][nome]
        if valor + 1e-9 < minimo:
            problemas.append(f'{nome} = {valor:.3f} abaixo do mínimo {minimo:.3f}')
    return problemas


def markdown(resultado: dict, limiares: dict, problemas: list[str]) -> str:
    g = resultado['geral']
    linhas = [f"### Recuperação (BM25, top-{resultado['k']}) · corpus `{resultado['assinatura_corpus']}`", '',
              '| conjunto | casos | hit@k | recall | MRR |', '|---|---|---|---|---|']
    for nome, r in [('**geral**', g), *resultado['por_conjunto'].items()]:
        linhas.append(f"| {nome} | {r['casos']} | {r['hit_at_k']:.3f} | {r['recall_medio']:.3f} | {r['mrr']:.3f} |")
    linhas += ['', 'Mínimos: ' + ', '.join(f'{k} ≥ {v:.3f}' for k, v in limiares['minimos'].items())]
    if resultado['falhas']:
        linhas.append(f"Sem evidência nos {resultado['k']} trechos: {', '.join(resultado['falhas'])}")
    linhas.append('**Reprovado:** ' + '; '.join(problemas) if problemas else '**Aprovado.**')
    return '\n'.join(linhas) + '\n'


def registrar_mlflow(resultado: dict) -> None:
    if not os.environ.get('MLFLOW_TRACKING_URI'):
        return
    import mlflow
    from rag.telemetria import nome_experimento   # /Shared/... no Databricks
    mlflow.set_experiment(nome_experimento(os.environ.get('MLFLOW_EXPERIMENT_CI', 'fcte-campus-ci')))
    with mlflow.start_run(run_name=f"ci-recuperacao-{os.environ.get('GITHUB_SHA', 'local')[:7]}"):
        mlflow.set_tags({'tipo': 'recuperacao_ci', 'metodo': 'bm25', 'git_sha': os.environ.get('GITHUB_SHA', ''),
                         'assinatura_corpus': resultado['assinatura_corpus']})
        mlflow.log_metrics({f'geral.{k}': v for k, v in resultado['geral'].items() if k != 'casos'})
        for conjunto, r in resultado['por_conjunto'].items():
            mlflow.log_metrics({f'{conjunto}.{k}': v for k, v in r.items() if k != 'casos'})
        mlflow.log_dict(resultado, 'recuperacao_ci.json')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--saida', help='pasta para gravar resultado.json e resumo.md')
    parser.add_argument('--mlflow', action='store_true', help='registra no MLflow se MLFLOW_TRACKING_URI estiver definido')
    parser.add_argument('--atualizar-linha-base', action='store_true',
                        help='grava os valores atuais (menos a tolerância) como novos mínimos; use só em mudança aprovada')
    args = parser.parse_args()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    os.environ.setdefault('RAG_TRACE_CONTEUDO', '0')
    resultado = avaliar(carregar_config())
    limiares = json.loads(LIMIARES.read_text(encoding='utf-8'))
    if args.atualizar_linha_base:
        tol = limiares.get('tolerancia', 0.0)
        limiares['minimos'] = {k: round(max(0.0, resultado['geral'][k] - tol), 3) for k in limiares['minimos']}
        limiares['linha_base'] = {**resultado['geral'], 'assinatura_corpus': resultado['assinatura_corpus']}
        LIMIARES.write_text(json.dumps(limiares, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    problemas = conferir(resultado, limiares)
    resumo = markdown(resultado, limiares, problemas)
    print(resumo)
    if args.saida:
        pasta = Path(args.saida)
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / 'resultado.json').write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding='utf-8')
        (pasta / 'resumo.md').write_text(resumo, encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(resumo)
    if args.mlflow:
        registrar_mlflow(resultado)
    return 1 if problemas else 0


if __name__ == '__main__':
    raise SystemExit(main())
