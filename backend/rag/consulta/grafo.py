"""Grafo de conhecimento do campus, montado só com o que já está nas fontes do catálogo.

Nós: entidades (config/entidades.yaml), documentos, trechos, ambientes, andares (mapas
importados do coleta). Ligações, cada uma com a fonte que a sustenta:
  trecho  -PARTE_DE->  documento         (fonte: o próprio documento)
  trecho  -MENCIONA->  entidade          (fonte: documento do trecho; marcação da ingestão)
  trecho  -DESCREVE->  ambiente          (fonte: ficha do mapa)
  ambiente -FICA_EM->  andar -PARTE_DE-> prédio   (fonte: ficha do mapa)
Variantes (sigla = nome) ficam no nó da entidade, com a fonte da equivalência.
Nenhuma ligação é inferida por modelo: sem fonte, não entra.

Uso na busca: o grafo só PROPÕE candidatos (trechos das entidades citadas, vizinhos do mesmo
documento, ficha do ambiente citado) e expande siglas na parte lexical. Quem decide a ordem
continua sendo o reranker, e os limites (top_k, por fonte) continuam valendo.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from rag.config import caminho_projeto
from rag.ingestao.normalizacao import carregar_entidades, compilar, marcar

_ID_MAPA = re.compile(r'\(identificador no mapa: ([A-Za-z0-9_-]+)\)')


def sem_acento(texto: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', texto.casefold()) if unicodedata.category(c) != 'Mn')


@dataclass(frozen=True)
class Ligacao:
    origem: str
    tipo: str
    destino: str
    fonte: str


@dataclass
class GrafoCampus:
    nos: dict[str, dict] = field(default_factory=dict)
    saidas: dict[str, list[Ligacao]] = field(default_factory=dict)
    entradas: dict[str, list[Ligacao]] = field(default_factory=dict)
    compiladas: list = field(default_factory=list)

    def no(self, nid: str, **atributos) -> str:
        self.nos.setdefault(nid, {}).update(atributos)
        return nid

    def ligar(self, origem: str, tipo: str, destino: str, fonte: str) -> None:
        if not fonte:
            return  # regra do projeto: ligação sem fonte não entra
        lig = Ligacao(origem, tipo, destino, fonte)
        self.saidas.setdefault(origem, []).append(lig)
        self.entradas.setdefault(destino, []).append(lig)

    # ---------------- consultas ----------------

    def entidades_em(self, texto: str) -> list[str]:
        return marcar(texto, self.compiladas)

    def ambientes_em(self, texto: str) -> list[str]:
        """Ambientes do mapa citados pelo nome (ex.: "Lab. de Mockup") ou pelo identificador."""
        alvo = sem_acento(texto)
        achados = []
        for nid, attrs in self.nos.items():
            if attrs.get('tipo') != 'ambiente':
                continue
            nome = attrs['nome_norm']
            if (len(nome) >= 6 and nome in alvo) or re.search(rf'(?<![a-z0-9]){re.escape(attrs["codigo"].lower())}(?![a-z0-9])', alvo):
                achados.append(nid)
        return achados

    def variantes_ausentes(self, texto: str) -> list[str]:
        """Outros nomes das entidades citadas (UAC -> Unidade Acadêmica), para a parte lexical."""
        alvo = sem_acento(texto)
        extras = []
        for eid in self.entidades_em(texto):
            for variante in self.nos[f'ent:{eid}'].get('variantes', []):
                if sem_acento(variante) not in alvo and variante not in extras:
                    extras.append(variante)
        return extras

    def candidatos(self, texto: str, ancoras: list[str], *, limite: int = 12) -> list[tuple[str, str]]:
        """(chunk_id, motivo) para entrar no reranking. Ordem: ficha do ambiente citado,
        trechos que mencionam as entidades citadas, vizinhos de documento das âncoras."""
        propostos: dict[str, str] = {}
        for amb in self.ambientes_em(texto):
            for lig in self.entradas.get(amb, []):
                if lig.tipo == 'DESCREVE':
                    propostos.setdefault(lig.origem[6:], f'ambiente:{self.nos[amb]["nome"]}')
        for eid in self.entidades_em(texto):
            for lig in self.entradas.get(f'ent:{eid}', []):
                if lig.tipo == 'MENCIONA':
                    propostos.setdefault(lig.origem[6:], f'menciona:{eid}')
        for cid in ancoras:
            for lig in self.saidas.get(f'chunk:{cid}', []):
                if lig.tipo != 'PARTE_DE':
                    continue
                for irmao in self.entradas.get(lig.destino, []):
                    if irmao.tipo == 'PARTE_DE':
                        propostos.setdefault(irmao.origem[6:], f'mesmo_documento:{lig.destino[4:]}')
        for cid in ancoras:
            propostos.pop(cid, None)
        return list(propostos.items())[:limite]

    def localizar(self, texto: str) -> list[dict]:
        """Caminho ambiente -> andar -> prédio, com a fonte de cada passo."""
        caminhos = []
        for amb in self.ambientes_em(texto):
            passos = [{'no': self.nos[amb]['nome'], 'codigo': self.nos[amb]['codigo']}]
            atual = amb
            while True:
                proxima = next((l for l in self.saidas.get(atual, []) if l.tipo in ('FICA_EM', 'PARTE_DE')), None)
                if proxima is None:
                    break
                passos.append({'ligacao': proxima.tipo, 'no': self.nos[proxima.destino].get('nome'), 'fonte': proxima.fonte})
                atual = proxima.destino
            caminhos.append({'ambiente': amb, 'caminho': passos})
        return caminhos

    def resumo(self) -> dict:
        por_tipo: dict[str, int] = {}
        for ligs in self.saidas.values():
            for lig in ligs:
                por_tipo[lig.tipo] = por_tipo.get(lig.tipo, 0) + 1
        nos: dict[str, int] = {}
        for attrs in self.nos.values():
            nos[attrs.get('tipo', '?')] = nos.get(attrs.get('tipo', '?'), 0) + 1
        return {'nos': nos, 'ligacoes': por_tipo}


def montar(config: dict) -> GrafoCampus:
    caminhos = config['caminhos']
    entidades = carregar_entidades(caminho_projeto(caminhos['entidades']))
    g = GrafoCampus(compiladas=compilar(entidades))
    for ent in entidades:
        g.no(f'ent:{ent["id"]}', tipo=ent['tipo'], nome=ent['nome'], variantes=list(ent['variantes']), fonte=ent['fonte'])
    with open(caminho_projeto(caminhos['chunks']), encoding='utf-8') as arq:
        trechos = [json.loads(linha) for linha in arq if linha.strip()]
    for t in trechos:
        cid, doc = f'chunk:{t["chunk_id"]}', f'doc:{t["source_id"]}'
        g.no(doc, tipo='documento', nome=t['titulo'])
        g.no(cid, tipo='trecho', source_id=t['source_id'])
        g.ligar(cid, 'PARTE_DE', doc, t['source_id'])
        for eid in t.get('entidades') or []:
            if f'ent:{eid}' in g.nos:
                g.ligar(cid, 'MENCIONA', f'ent:{eid}', t['source_id'])
    # Mapas do coleta: ambiente -> andar -> prédio, e a ficha (trecho) que descreve cada ambiente.
    fichas = {}
    for t in trechos:
        if t['source_id'].startswith('MAP-'):
            for codigo in _ID_MAPA.findall(t['texto']):
                fichas.setdefault((t['source_id'], codigo), t['chunk_id'])
    for arquivo in sorted(Path(caminho_projeto('data/imports/mapas')).glob('MAP-*.json')):
        mapa = json.loads(arquivo.read_text(encoding='utf-8'))
        fonte, predio_id = mapa['source_id'], mapa['predio_id'].lower()
        predio = f'ent:predio-{predio_id}' if f'ent:predio-{predio_id}' in g.nos else g.no(f'predio:{predio_id}', tipo='predio', nome=mapa['predio'])
        andar = g.no(f'andar:{fonte}', tipo='andar', nome=f'{mapa["andar"].get("nome", "")} da {mapa["predio"]}'.strip())
        g.ligar(andar, 'PARTE_DE', predio, fonte)
        for amb in mapa.get('ambientes', []):
            nid = g.no(f'amb:{fonte}/{amb["id"]}', tipo='ambiente', nome=amb['nome'], codigo=amb['id'],
                       categoria=amb.get('categoria'), nome_norm=sem_acento(amb['nome']))
            g.ligar(nid, 'FICA_EM', andar, fonte)
            if (fonte, amb['id']) in fichas:
                g.ligar(f'chunk:{fichas[(fonte, amb["id"])]}', 'DESCREVE', nid, fonte)
    return g


_GRAFO: tuple[float, GrafoCampus] | None = None


def grafo(config: dict) -> GrafoCampus:
    """Montado uma vez por processo; refeito se os chunks mudarem."""
    global _GRAFO
    marca = caminho_projeto(config['caminhos']['chunks']).stat().st_mtime
    if _GRAFO is None or _GRAFO[0] != marca:
        _GRAFO = (marca, montar(config))
    return _GRAFO[1]
