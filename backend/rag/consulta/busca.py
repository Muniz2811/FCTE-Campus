"""Recuperação de evidências. Não produz respostas de linguagem natural."""
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from rag.armazenamento.leitura import abrir_indice, carregar_base_lexical
from rag.consulta.busca_lexical import ordenar_bm25, fundir_rrf
from rag import telemetria


def grupo_de_fonte(source_id: str) -> str:
    """Fonte para o limite por fonte. As fichas do mapa (uma por prédio/andar, MAP-*) contam
    como uma fonte só: senão várias salas ocupam a lista e expulsam os documentos."""
    return 'MAP' if source_id.startswith('MAP-') else source_id


def selecionar_diversos(candidatos: list[dict], top_k: int, max_por_fonte: int) -> list[dict]:
    escolhidos, por_fonte = [], Counter()
    for trecho in candidatos:
        grupo = grupo_de_fonte(trecho['source_id'])
        if por_fonte[grupo] >= max_por_fonte:
            continue
        escolhidos.append(trecho)
        por_fonte[grupo] += 1
        if len(escolhidos) == top_k:
            break
    # Não relaxar o limite para completar cinco com mais trechos da mesma fonte.
    return [dict(t, posicao=i) for i, t in enumerate(escolhidos, 1)]


def elegiveis_em(trechos, data: str):
    hoje = int(data.replace('-', ''))
    return [t for t in trechos if t.get('status') == 'aprovado' and t.get('rascunho') is False
            and t.get('abrangencia') in ('Gama', 'UnB geral', 'DF')
            and int(t['validade_ord']) >= hoje]


def buscar(pergunta: str, config: dict, modelo=None, base_lexical=None) -> dict:
    """Recupera evidências; o span registra os IDs em cada estágio (onde a evidência se perdeu)."""
    cfg = config['busca']
    with telemetria.span('busca', 'RETRIEVER', entradas={'consulta': telemetria.texto(pergunta)},
                         atributos={'rag.busca.metodo': cfg.get('metodo', 'densa'), 'rag.busca.top_k': cfg.get('top_k'),
                                    'rag.busca.candidatos': cfg.get('candidatos'), 'rag.busca.max_por_fonte': cfg.get('max_por_fonte'),
                                    'rag.busca.reranker': bool(cfg.get('reranker', {}).get('ativo')),
                                    'rag.perfil': config.get('perfil', 'full')}) as sp:
        resultado = _buscar(pergunta, config, modelo, base_lexical, sp)
        sp.atributos({'rag.indice.assinatura': resultado['assinatura_indice'],
                      'rag.busca.retornados': len(resultado['trechos'])})
        sp.saidas({'chunkIds': [t['chunk_id'] for t in resultado['trechos']],
                   'fontes': [t['source_id'] for t in resultado['trechos']]})
        return resultado


def _expandir(pergunta: str, config: dict, sp) -> str:
    """Siglas e nomes equivalentes (entidades.yaml) só na parte lexical; o vetor usa a pergunta."""
    from rag.consulta.grafo import grafo
    extras = grafo(config).variantes_ausentes(pergunta)
    sp.atributos({'rag.grafo.variantes_adicionadas': len(extras)})
    return f'{pergunta} {" ".join(extras)}' if extras else pergunta


def _com_grafo(pergunta: str, candidatos: list[dict], elegiveis: list[dict], config: dict, sp) -> list[dict]:
    """Acrescenta os candidatos propostos pelo grafo; o reranker decide se sobem."""
    from rag.consulta.grafo import grafo
    cfg = config['busca']['grafo']
    ancoras = _ids(candidatos[:config['busca']['top_k']])
    por_id = {c['chunk_id']: c for c in elegiveis}
    ja = set(_ids(candidatos))
    propostos = [(cid, motivo) for cid, motivo in grafo(config).candidatos(pergunta, ancoras, limite=cfg.get('max_candidatos', 12))
                 if cid in por_id and cid not in ja]   # só trechos elegíveis (aprovados e válidos hoje)
    sp.atributos({'rag.grafo.candidatos_propostos': len(propostos)})
    sp.saidas({'grafo': [{'chunkId': cid, 'motivo': motivo} for cid, motivo in propostos]})
    return candidatos + [dict(por_id[cid], origem_grafo=motivo) for cid, motivo in propostos]


def _ids(itens):
    return [c['chunk_id'] for c in itens]


def _buscar(pergunta: str, config: dict, modelo, base_lexical, sp) -> dict:
    if not pergunta.strip():
        raise ValueError('Pergunta vazia')
    cfg = config['busca']
    if cfg['top_k'] <= 0 or cfg['max_por_fonte'] <= 0 or cfg['candidatos'] < cfg['top_k']:
        raise ValueError('Parâmetros de busca inválidos')
    agora = datetime.now(ZoneInfo(config['aquisicao']['fuso_horario']))
    metodo = cfg.get('metodo', 'densa')
    if metodo == 'bm25':
        if cfg.get('reranker', {}).get('ativo'):
            raise ValueError('O perfil BM25 leve não permite carregar reranker neural')
        if base_lexical is None:
            indice, manifesto = abrir_indice(config)
            base_lexical = carregar_base_lexical(indice, manifesto, config)
        textos, manifesto = base_lexical
        elegiveis = elegiveis_em(textos, agora.date().isoformat())
        candidatos = ordenar_bm25(pergunta, elegiveis, cfg['bm25_k1'], cfg['bm25_b'])[:cfg['candidatos']]
    elif metodo in ('hibrida_rrf', 'densa'):
        from rag.armazenamento.embeddings import VetorizadorE5
        indice, manifesto = abrir_indice(config)
        modelo = modelo if modelo is not None else VetorizadorE5(config['embeddings'])
        vetor = modelo.pergunta(pergunta)
    else:
        raise ValueError('Método de busca desconhecido')
    usar_grafo = bool(cfg.get('grafo', {}).get('ativo')) and metodo in ('hibrida_rrf', 'bm25')
    if metodo == 'hibrida_rrf':
        # Corpus local pequeno. Ambos os rankings usam o MESMO conjunto elegível.
        # Em corpus grande, substituir esta leitura por índice lexical persistente.
        elegiveis = indice.consultar(vetor, indice.contar(), agora.date().isoformat())
        lexical = _expandir(pergunta, config, sp) if usar_grafo else pergunta
        lexicais = ordenar_bm25(lexical, elegiveis, cfg['bm25_k1'], cfg['bm25_b'])
        candidatos = fundir_rrf(elegiveis[:cfg['candidatos']], lexicais[:cfg['candidatos']], cfg['rrf_k'])
    if usar_grafo:
        candidatos = _com_grafo(pergunta, candidatos, elegiveis, config, sp)
    elif metodo == 'densa':
        candidatos = indice.consultar(vetor, cfg['candidatos'], agora.date().isoformat())
    estagios = {'candidatos': _ids(candidatos)}
    reranker = cfg.get('reranker', {})
    if reranker.get('ativo'):
        from rag.consulta.reranking import reordenar
        with telemetria.span('reranking', 'RERANKER', atributos={'rag.reranker.limiar': reranker.get('limiar')}) as rr:
            # Os candidatos do grafo entram além dos 30 do RRF; o reranker precisa avaliar todos.
            extras = sum('origem_grafo' in c for c in candidatos)
            candidatos = reordenar(pergunta, candidatos, {**reranker, 'candidatos': reranker['candidatos'] + extras})
            estagios['reordenados'] = _ids(candidatos)
            limiar = reranker.get('limiar')
            if limiar is not None:
                candidatos = [c for c in candidatos if c['score_reranker'] >= limiar]
                estagios['acima_do_limiar'] = _ids(candidatos)
            rr.saidas({k: v for k, v in estagios.items() if k != 'candidatos'})
    escolhidos = selecionar_diversos(candidatos, cfg['top_k'], cfg['max_por_fonte'])
    # Ordem efetiva em cada estágio: diferença entre eles mostra corte por limiar ou limite por fonte.
    sp.atributos({'rag.busca.candidatos_avaliados': len(estagios['candidatos'])})
    sp.entradas({'consulta': telemetria.texto(pergunta), 'estagios': estagios})
    return {'pergunta': pergunta, 'executado_em': agora.isoformat(timespec='seconds'),
            'etapa': 'recuperacao_sem_geracao', 'assinatura_indice': manifesto['assinatura'],
            'embeddings': manifesto['embeddings'], 'colecao': manifesto['indice']['colecao'],
            'config_busca': cfg, 'candidatos_avaliados': candidatos, 'corpus_fontes': manifesto['corpus']['total_fontes'],
            'trechos': escolhidos,
            'perfil': config.get('perfil', 'full'), 'metodo': metodo,
            'limite': ('Score BM25 mede correspondência lexical, não probabilidade de relevância ou verdade.'
                       if metodo == 'bm25' else 'Distância cosseno não é probabilidade de verdade. Logit neural e corte experimental não garantem relevância ou verdade; calibração diagnóstica em perguntas conhecidas.')}
