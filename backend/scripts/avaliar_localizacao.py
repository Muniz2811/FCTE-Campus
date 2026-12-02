"""Antes/depois das fichas de sala: a sala certa chega aos trechos e a resposta a usa?

Uso (em backend/): python scripts/avaliar_localizacao.py <rotulo> avaliacao/resultados/localizacao-<data>
Gasta cerca de 4 chamadas Gemini por pergunta (convencional + multiagente).
"""
import json
import os
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.chdir(RAIZ)
os.environ.setdefault('RAG_INDEX_BACKEND', 'chroma')
os.environ.setdefault('RAG_PROFILE', 'full')
os.environ.setdefault('HF_HUB_OFFLINE', '1')

from rag.api import criar_servico  # noqa: E402
from rag.consulta.busca import buscar  # noqa: E402
from rag.consulta.multiagente import OrquestradorMultiagente  # noqa: E402

CASOS = [
    ('L01', 'onde fica a i10?', 'MAP-UAC-0', 'T-043'),
    ('L02', 'Em que andar fica a sala I2?', 'MAP-UAC-0', 'T-001'),
    ('L03', 'Onde fica o Lab. de Hardware 2?', 'MAP-UED-0', 'T-006'),
    ('L04', 'onde fica o laboratório de software e simulação', 'MAP-UED-0', 'T-007'),
    ('L05', 'Onde tem banheiro no térreo da UAC?', 'MAP-UAC-0', None),
    ('L06', 'Onde fica o Chemical Propulsion Laboratory?', 'MAP-PRACA-CONTAINERS-NORTE-0', 'C07'),
    ('L07', 'Onde fica o Laboratório de Sistemas Espaciais (LaSE)?', 'MAP-LDTEA-0', '104'),
    ('L08', 'onde fica o laboratório de foguetes?', 'MAP-LAB-FOGUETES-0', 'T-001'),
    ('L09', 'Onde fica a quadra poliesportiva?', 'MAP-QUADRA-0', 'Q-001'),
    ('L10', 'Onde fica o refeitório do RU?', 'MAP-RU-0', 'T-005'),
    ('L11', 'onde fica o Laboratório Livre?', 'MAP-PRACA-CONTAINERS-NORTE-0', 'C12'),
    ('L12', 'Onde fica o grupo gerador da subestação?', 'MAP-SUBESTACAO-0', 'T-002'),
]


def acha(textos_por_id: dict, ids: list[str], fonte: str, amb: str | None) -> bool:
    for cid in ids:
        t = textos_por_id.get(cid)
        if not t or t[0] != fonte:
            continue
        if amb is None or f'identificador no mapa: {amb})' in t[1]:
            return True
    return False


def com_espera(fn, tentativas=4):
    """Cota por minuto do Gemini: espera e repete; falha técnica não vira 'não sabe'."""
    for n in range(tentativas):
        try:
            return fn()
        except Exception as erro:
            if '429' not in str(getattr(erro, 'status', '')) and 'Cota' not in str(erro) or n == tentativas - 1:
                raise
            print(f'  cota do Gemini, esperando {30 * (n + 1)} s', flush=True)
            time.sleep(30 * (n + 1))


def main():
    rotulo, saida = sys.argv[1], Path(sys.argv[2])
    saida.mkdir(parents=True, exist_ok=True)
    servico = criar_servico()
    textos = {}
    for linha in open(servico.config['caminhos']['chunks'] if Path(servico.config['caminhos']['chunks']).is_absolute()
                      else Path('.') / servico.config['caminhos']['chunks'], encoding='utf-8'):
        c = json.loads(linha)
        textos[c['chunk_id']] = (c['source_id'], c['texto'])
    orq = OrquestradorMultiagente(servico)
    linhas = []
    for cid, pergunta, fonte, amb in CASOS:
        trechos = buscar(pergunta, servico.config, modelo=servico.modelo, base_lexical=servico.base_lexical)['trechos']
        conv = com_espera(lambda: servico.perguntar(pergunta))
        time.sleep(4)
        multi = com_espera(lambda: orq.executar(pergunta))
        time.sleep(4)
        linha = {
            'id': cid, 'pergunta': pergunta, 'fonte_esperada': fonte, 'ambiente_esperado': amb,
            'busca_achou': acha(textos, [t['chunk_id'] for t in trechos], fonte, amb),
            'conv_status': conv.get('status'), 'conv_resposta': conv.get('answer') or conv.get('message'),
            'conv_citou': acha(textos, [s['id'] for s in conv.get('sources', [])], fonte, amb),
            'multi_status': multi.get('status'), 'multi_resposta': multi.get('answer') or multi.get('message'),
            'multi_citou': acha(textos, [s['id'] for s in multi.get('sources', [])], fonte, amb),
        }
        linhas.append(linha)
        print(f"{cid} busca={'S' if linha['busca_achou'] else 'n'} conv={linha['conv_status'][:4]}/{'S' if linha['conv_citou'] else 'n'} "
              f"multi={linha['multi_status'][:4]}/{'S' if linha['multi_citou'] else 'n'} | {(linha['conv_resposta'] or '')[:110]}", flush=True)
    resumo = {k: sum(l[k] for l in linhas) for k in ('busca_achou', 'conv_citou', 'multi_citou')}
    resumo.update(casos=len(linhas), base=servico.info['baseVersion'], chunks=servico.info.get('chunks'))
    print('RESUMO', rotulo, resumo)
    (saida / f'{rotulo}.json').write_text(json.dumps({'resumo': resumo, 'linhas': linhas}, ensure_ascii=False, indent=2), encoding='utf-8')
    servico.close()


if __name__ == '__main__':
    main()
