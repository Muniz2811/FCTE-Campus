"""Experimento de recuperação: a evidência esperada chega ao Redator?

Compara braços de busca/seleção nas perguntas com evidência anotada (gabarito,
conferencia_final, conferencia_coloquial), sem gerar resposta. O plano do Pesquisador
(subconsultas) é pedido ao Gemini uma vez por pergunta, guardado em `planos.json` e
reaproveitado em todos os braços; `--planos` reusa os de uma rodada anterior.

Relevância AUTOMÁTICA e aproximada: um trecho entregue conta para uma evidência esperada
quando vem da mesma fonte e contém >= 60% das palavras do trecho anotado. Não substitui o
julgamento humano do protocolo (avaliar_rag.py); serve para escolher o que levar até ele.

Registra no MLflow (run-pai e um run por braço, com traces das buscas) se
MLFLOW_TRACKING_URI estiver definido. Resultado também em avaliacao/resultados/<pasta>.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
import unicodedata
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.environ.setdefault('RAG_TRACE_CONTEUDO', '1')   # perguntas públicas do conjunto de avaliação
os.environ.setdefault('MLFLOW_DISABLE_AGENT_HINT', '1')

from rag import telemetria  # noqa: E402
from rag.consulta.busca import buscar  # noqa: E402
from rag.consulta.multiagente import Limites, OrquestradorMultiagente, Plano, PROMPT_PESQUISADOR, selecionar_evidencias  # noqa: E402

CONJUNTOS = ('gabarito', 'conferencia_final', 'conferencia_coloquial')
BRACOS = {
    'convencional': {'multi': False, 'grafo': False},
    'convencional+grafo': {'multi': False, 'grafo': True},
    'multiagente': {'multi': True, 'grafo': False, 'por_subconsulta': 0},
    'multiagente+3porsub': {'multi': True, 'grafo': False, 'por_subconsulta': 3},
    'multiagente+3porsub+grafo': {'multi': True, 'grafo': True, 'por_subconsulta': 3},
}


def palavras(texto: str) -> set[str]:
    t = ''.join(c for c in unicodedata.normalize('NFD', texto.casefold()) if unicodedata.category(c) != 'Mn')
    return {p for p in re.findall(r'[a-z0-9]+', t) if len(p) >= 4 or p.isdigit()}


def cobre(evidencia: dict, trecho: dict) -> bool:
    alvo = palavras(evidencia['trecho'])
    return bool(alvo) and trecho['source_id'] == evidencia['source_id'] and len(alvo & palavras(trecho['texto'])) / len(alvo) >= 0.6


def casos() -> list[dict]:
    saida = []
    for nome in CONJUNTOS:
        for p in json.loads((RAIZ / f'avaliacao/{nome}.json').read_text(encoding='utf-8'))['perguntas']:
            if p.get('respondiveis') and p.get('evidencias'):
                saida.append({**p, 'conjunto': nome})
    return saida


def planejar(orq: OrquestradorMultiagente, pergunta: str) -> list[str]:
    timeout = float(orq.servico.config['geracao']['timeout_s'])
    for tentativa in range(3):
        try:
            plano, _ = orq._gemini('pesquisador', PROMPT_PESQUISADOR, Plano, {'pergunta': pergunta, 'contexto': None}, timeout)
            return list(dict.fromkeys(s.strip() for s in plano.subconsultas if s.strip()))
        except Exception as erro:  # cota/instabilidade: espera e tenta de novo
            print(f'  plano falhou ({type(erro).__name__}), tentativa {tentativa + 1}', flush=True)
            time.sleep(8 * (tentativa + 1))
    return [pergunta]


def rodar_braco(nome: str, braco: dict, lista: list[dict], planos: dict, servico, reranker_candidatos: int | None = None) -> dict:
    config = deepcopy(servico.config)
    config['busca'].setdefault('grafo', {})['ativo'] = braco['grafo']
    if reranker_candidatos:
        config['busca']['reranker']['candidatos'] = reranker_candidatos
    limites = Limites(chunks=config['busca']['top_k'], max_por_fonte=config['busca']['max_por_fonte'],
                      por_subconsulta=braco.get('por_subconsulta', 0))
    linhas = []
    for caso in lista:
        inicio = time.perf_counter()
        with telemetria.span(f'experimento.{nome}', 'CHAIN', entradas={'pergunta': caso['pergunta']},
                             atributos={'rag.experimento.braco': nome, 'rag.caso': caso['id'], 'rag.conjunto': caso['conjunto']}) as sp:
            consultas = planos[caso['id']] if braco['multi'] else [caso['pergunta']]
            resultados = [buscar(q, config, modelo=servico.modelo, base_lexical=servico.base_lexical)['trechos'] for q in consultas]
            entregues = selecionar_evidencias(resultados, limites)[0] if braco['multi'] else resultados[0]
            cobertas = [any(cobre(ev, t) for t in entregues) for ev in caso['evidencias']]
            linha = {'id': caso['id'], 'conjunto': caso['conjunto'], 'tipo': caso['tipo'], 'subconsultas': len(consultas),
                     'entregues': [t['chunk_id'] for t in entregues], 'evidencias_esperadas': len(cobertas),
                     'evidencias_cobertas': sum(cobertas), 'duracao_s': round(time.perf_counter() - inicio, 3)}
            sp.saidas(linha)
            sp.atributos({'rag.hit': bool(linha['evidencias_cobertas']),
                          'rag.recall': linha['evidencias_cobertas'] / linha['evidencias_esperadas']})
        linhas.append(linha)
    n = len(linhas)
    resumo = {
        'casos': n,
        'hit': sum(l['evidencias_cobertas'] > 0 for l in linhas) / n,
        'recall_medio': statistics.mean(l['evidencias_cobertas'] / l['evidencias_esperadas'] for l in linhas),
        'evidencias_cobertas': sum(l['evidencias_cobertas'] for l in linhas),
        'evidencias_esperadas': sum(l['evidencias_esperadas'] for l in linhas),
        'trechos_entregues_medio': statistics.mean(len(l['entregues']) for l in linhas),
        'duracao_media_s': statistics.mean(l['duracao_s'] for l in linhas),
    }
    for tipo in sorted({l['tipo'] for l in linhas}):
        sub = [l for l in linhas if l['tipo'] == tipo]
        resumo[f'recall.{tipo}'] = statistics.mean(l['evidencias_cobertas'] / l['evidencias_esperadas'] for l in sub)
    return {'resumo': resumo, 'linhas': linhas}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--planos', help='planos.json de uma rodada anterior (não chama o Gemini)')
    parser.add_argument('--bracos', help='só estes braços, separados por vírgula (padrão: todos)')
    parser.add_argument('--reranker-candidatos', help='quantos candidatos o reranker avalia, ex.: 30,20,15 (padrão: o do rag.yaml)')
    args = parser.parse_args()
    bracos = {n: BRACOS[n] for n in (args.bracos.split(',') if args.bracos else BRACOS)}
    variantes = [int(v) for v in args.reranker_candidatos.split(',')] if args.reranker_candidatos else [None]
    os.environ.setdefault('RAG_INDEX_BACKEND', 'chroma')
    from rag.api import criar_servico
    servico = criar_servico()
    lista = casos()
    pasta = RAIZ / 'avaliacao/resultados' / f'experimento-busca-{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}'
    pasta.mkdir(parents=True)
    if args.planos:
        planos = json.loads(Path(args.planos).read_text(encoding='utf-8'))
    else:
        orq = OrquestradorMultiagente(servico)
        planos = {}
        for caso in lista:
            planos[caso['id']] = planejar(orq, caso['pergunta'])
            print(f"plano {caso['id']}: {len(planos[caso['id']])} subconsulta(s)", flush=True)
            time.sleep(1.5)
    (pasta / 'planos.json').write_text(json.dumps(planos, ensure_ascii=False, indent=2), encoding='utf-8')

    mlflow = None
    if telemetria.iniciar():
        import mlflow
        mlflow.set_experiment(telemetria.nome_experimento('fcte-campus-experimentos'))
    resultados = {}
    pai = mlflow.start_run(run_name=pasta.name, tags={'tipo': 'experimento_busca', 'indice': servico.info['baseVersion']}) if mlflow else None
    try:
        for (base, braco), rc in ((b, v) for b in bracos.items() for v in variantes):
            nome = f'{base}@rerank{rc}' if rc else base
            filho = mlflow.start_run(run_name=nome, nested=True, tags={'braco': base}) if mlflow else None
            try:
                resultados[nome] = rodar_braco(nome, braco, lista, planos, servico, rc)
                if mlflow:
                    mlflow.log_params({'grafo': braco['grafo'], 'multiagente': braco['multi'], 'reranker_candidatos': rc or servico.config['busca']['reranker']['candidatos'],
                                       'por_subconsulta': braco.get('por_subconsulta', 0), 'casos': len(lista)})
                    mlflow.log_metrics({k.replace('.', '_'): v for k, v in resultados[nome]['resumo'].items()})
                    mlflow.log_dict(resultados[nome]['linhas'], 'por_pergunta.json')
            finally:
                if filho:
                    mlflow.end_run()
            r = resultados[nome]['resumo']
            print(f"{nome:40s} hit {r['hit']:.0%}  recall {r['recall_medio']:.0%} "
                  f"({r['evidencias_cobertas']}/{r['evidencias_esperadas']})  trechos {r['trechos_entregues_medio']:.1f}  tempo {r['duracao_media_s']:.1f}s", flush=True)
        if mlflow:
            mlflow.log_artifact(str(pasta / 'planos.json'))
    finally:
        if pai:
            mlflow.end_run()
    (pasta / 'resultados.json').write_text(json.dumps({
        'relevancia': 'automática: mesma fonte e >= 60% das palavras do trecho anotado (aproximação)',
        'indice': servico.info['baseVersion'], 'bracos': resultados}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'resultado: {pasta.relative_to(RAIZ)}')
    servico.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
