"""Modo de resposta escolhido em tempo de execução (painel do site), usado também pelo /perguntar do Coleta.

Os modos são os braços do experimento de busca (scripts/experimento_busca.py). Trocar o modo só altera três
chaves da configuração, lidas a cada pergunta: multiagente.padrao, multiagente.por_subconsulta e busca.grafo.ativo.
A escolha fica num arquivo pequeno para sobreviver a reinícios. Trocar exige RAG_ADMIN_SENHA.
"""
import json
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path

from rag.config import caminho_projeto

# Recall e tempo médio da rodada de 02/12/2026 (26 perguntas, base de 453 trechos).
MODOS = {
    'convencional': {'rotulo': 'Convencional', 'multiagente': False, 'por_subconsulta': 0, 'grafo': False,
                     'recall': 69, 'tempo_s': 3.5, 'descricao': 'Uma busca híbrida e uma chamada ao Gemini. O mais rápido.'},
    'convencional_grafo': {'rotulo': 'Convencional + grafo', 'multiagente': False, 'por_subconsulta': 0, 'grafo': True,
                           'recall': 67, 'tempo_s': 4.9, 'descricao': 'Convencional com o grafo de conhecimento propondo candidatos.'},
    'multiagente': {'rotulo': 'Multiagente', 'multiagente': True, 'por_subconsulta': 0, 'grafo': False,
                    'recall': 83, 'tempo_s': 7.5, 'descricao': 'Pesquisador reformula a pergunta e o Redator responde; até 5 trechos no total.'},
    'multiagente_3': {'rotulo': 'Multiagente, 3 por subconsulta', 'multiagente': True, 'por_subconsulta': 3, 'grafo': False,
                      'recall': 85, 'tempo_s': 10.5, 'descricao': 'Cada subconsulta garante 3 trechos. Melhor recall medido.'},
    'multiagente_3_grafo': {'rotulo': 'Multiagente, 3 por subconsulta + grafo', 'multiagente': True, 'por_subconsulta': 3,
                            'grafo': True, 'recall': 81, 'tempo_s': 25.1, 'descricao': 'O mais lento; o grafo não melhorou o recall.'},
}

_trava = threading.Lock()
_falhas: dict[str, deque] = {}


def arquivo() -> Path:
    return Path(os.environ.get('RAG_MODO_ARQUIVO') or caminho_projeto('data/modo_ativo.json'))


def atual(config: dict) -> str:
    multi, grafo = config.get('multiagente', {}), config.get('busca', {}).get('grafo', {})
    chave = (bool(multi.get('padrao')), int(multi.get('por_subconsulta') or 0) if multi.get('padrao') else 0, bool(grafo.get('ativo')))
    for nome, m in MODOS.items():
        if (m['multiagente'], m['por_subconsulta'], m['grafo']) == chave:
            return nome
    return 'personalizado'


def aplicar(config: dict, nome: str, info: dict | None = None) -> None:
    m = MODOS[nome]
    multi = config.setdefault('multiagente', {})
    multi['padrao'], multi['por_subconsulta'] = m['multiagente'], m['por_subconsulta']
    config.setdefault('busca', {}).setdefault('grafo', {})['ativo'] = m['grafo']
    if info is not None:
        info['defaultAnswerMode'] = 'multiagente' if m['multiagente'] else 'convencional'
        info['multiagentChunksPerSubquery'] = m['por_subconsulta']
        info['answerModeId'] = nome


def editavel(config: dict) -> bool:
    """Só o perfil completo troca de modo: o light (Vercel) fica no convencional e tem disco só de leitura."""
    return config.get('perfil') == 'full' and bool(os.environ.get('RAG_ADMIN_SENHA'))


def restaurar(config: dict, info: dict | None = None) -> None:
    """Na inicialização, reaplica a última escolha salva (se houver e for válida)."""
    if config.get('perfil') != 'full':
        return
    try:
        nome = json.loads(arquivo().read_text(encoding='utf-8')).get('modo')
    except (OSError, ValueError, AttributeError):
        return
    if nome in MODOS:
        aplicar(config, nome, info)


def salvar(nome: str) -> None:
    destino = arquivo()
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix('.tmp')
    temporario.write_text(json.dumps({'modo': nome, 'em': time.strftime('%Y-%m-%dT%H:%M:%S%z')}), encoding='utf-8')
    temporario.replace(destino)


def senha_confere(senha: str, ip: str) -> bool | None:
    """True/False conforme a senha; None quando o IP errou demais no último minuto (5 tentativas)."""
    agora = time.monotonic()
    with _trava:
        falhas = _falhas.setdefault(ip, deque(maxlen=5))
        while falhas and falhas[0] <= agora - 60:
            falhas.popleft()
        if len(falhas) >= 5:
            return None
        esperada = os.environ.get('RAG_ADMIN_SENHA', '')
        ok = bool(esperada) and secrets.compare_digest(senha.encode(), esperada.encode())
        if not ok:
            falhas.append(agora)
            if len(_falhas) > 2048:
                _falhas.clear()
        return ok


def descrever(config: dict) -> dict:
    return {'ativo': atual(config), 'editavel': editavel(config), 'perfil': config.get('perfil'),
            'modos': [{'id': nome, **{k: v for k, v in m.items() if k in ('rotulo', 'descricao', 'recall', 'tempo_s')}}
                      for nome, m in MODOS.items()]}
