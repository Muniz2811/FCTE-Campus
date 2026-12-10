"""Integridade dos dados versionados para o CI: catálogo, corpus de chunks e conjuntos de avaliação.

Complementa scripts/03_validar_catalogo.py (regras do catálogo) com o que liga as três partes:
  - chunks.jsonl: IDs únicos, total igual ao de chunks.config.json, configuração de chunking
    igual à registrada, nenhum rascunho;
  - cada chunk vem de uma fonte aprovada e indexável do catálogo, na mesma versão e hash;
  - cada fonte aprovada e indexável tem ao menos um chunk (fonte aprovada que não entrou);
  - cada evidência anotada (gabarito e conferências) aponta para uma fonte do corpus e ainda é
    encontrada em algum chunk dela: se o texto da fonte mudou, o gabarito ficou velho.
Sai com código 1 se houver problema. Não abre índice nem modelos.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / 'scripts'))

from rag.config import caminho_projeto, carregar_config  # noqa: E402
from experimento_busca import CONJUNTOS, cobre  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    config = carregar_config()
    problemas: list[str] = []
    arquivo = caminho_projeto(config['caminhos']['chunks'])
    chunks = [json.loads(l) for l in arquivo.read_text(encoding='utf-8').splitlines() if l.strip()]
    meta = json.loads(arquivo.with_name('chunks.config.json').read_text(encoding='utf-8'))
    with open(caminho_projeto(config['caminhos']['catalogo']), encoding='utf-8', newline='') as f:
        catalogo = {linha['source_id']: linha for linha in csv.DictReader(f)}

    repetidos = [cid for cid, n in Counter(c['chunk_id'] for c in chunks).items() if n > 1]
    if repetidos:
        problemas.append(f'chunk_id repetido: {repetidos[:5]}')
    if len(chunks) != meta['total_chunks']:
        problemas.append(f"chunks.jsonl tem {len(chunks)} trechos; chunks.config.json diz {meta['total_chunks']}")
    if meta.get('rascunho'):
        problemas.append('chunks.config.json marcado como rascunho')
    configs = {c['config_chunking'] for c in chunks}
    if configs != {meta['config_chunking']}:
        problemas.append(f"config_chunking dos trechos {sorted(configs)} difere da registrada {meta['config_chunking']}")

    indexaveis = {sid for sid, f in catalogo.items() if f['status'] == 'aprovado' and f.get('indexavel', 'true').lower() == 'true'}
    for c in chunks:
        fonte = catalogo.get(c['source_id'])
        if fonte is None:
            problemas.append(f"{c['chunk_id']}: fonte {c['source_id']} não está no catálogo")
        elif c['source_id'] not in indexaveis:
            problemas.append(f"{c['chunk_id']}: fonte {c['source_id']} não está aprovada/indexável")
        elif (c['versao'], c['sha256_original']) != (fonte['versao'], fonte['sha256']):
            problemas.append(f"{c['chunk_id']}: versão/hash diferem do catálogo para {c['source_id']} (rode 04_chunks.py)")
        if c.get('rascunho'):
            problemas.append(f"{c['chunk_id']}: trecho em rascunho")
    sem_chunk = sorted(indexaveis - {c['source_id'] for c in chunks})
    if sem_chunk:
        problemas.append(f'fontes aprovadas sem nenhum trecho no corpus: {sem_chunk}')

    # Evidências anotadas como nota do avaliador (não citação literal), aceitas por nome.
    excecoes = json.loads((RAIZ / 'avaliacao/limiares_ci.json').read_text(encoding='utf-8')).get('evidencias_nao_literais', {})
    por_fonte: dict[str, list[dict]] = {}
    for c in chunks:
        por_fonte.setdefault(c['source_id'], []).append(c)
    evidencias = 0
    for nome in CONJUNTOS:
        for p in json.loads((RAIZ / f'avaliacao/{nome}.json').read_text(encoding='utf-8'))['perguntas']:
            for ev in p.get('evidencias') or []:
                evidencias += 1
                if ev['source_id'] not in por_fonte:
                    problemas.append(f"{nome}/{p['id']}: evidência aponta para {ev['source_id']}, ausente do corpus")
                elif f"{nome}/{p['id']}:{ev['source_id']}" in excecoes:
                    continue
                elif not any(cobre(ev, c) for c in por_fonte[ev['source_id']]):
                    problemas.append(f"{nome}/{p['id']}: trecho anotado não é mais encontrado em {ev['source_id']} (gabarito desatualizado?)")

    print(f'{len(chunks)} trechos de {len(por_fonte)} fontes; {len(indexaveis)} fontes aprovadas e indexáveis; '
          f'{evidencias} evidências anotadas conferidas.')
    for p in problemas:
        print(f'  ERRO: {p}')
    print('Nenhum problema encontrado.' if not problemas else f'{len(problemas)} problema(s).')
    return 1 if problemas else 0


if __name__ == '__main__':
    raise SystemExit(main())
