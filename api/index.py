"""Entrada do Vercel: o RAG light (rag/api.py) como uma função Python (ASGI).

O código do RAG fica em backend/; este arquivo só o coloca no caminho de import e garante que a
inicialização (lifespan: carregar chunks, índice BM25 e o cliente do Supabase) rode uma vez por
instância, mesmo se a plataforma não mandar o evento de lifespan.
Variáveis no painel do Vercel: as mesmas do serviço light do Render (.env.render).
"""
import asyncio
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / 'backend'
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)
# Disco do Vercel é só leitura, exceto /tmp: registros de pergunta vão para lá.
os.environ.setdefault('RAG_EXECUCOES_DIR', '/tmp/execucoes')
os.environ.setdefault('RAG_PROFILE', 'light')
os.environ.setdefault('RAG_INDEX_BACKEND', 'supabase')
os.environ.setdefault('HF_HOME', '/tmp/hf')

from rag.api import app as _rag  # noqa: E402

_trava = asyncio.Lock()
_contexto = None


async def app(scope, receive, send):
    global _contexto
    if scope['type'] == 'lifespan':
        return await _rag(scope, receive, send)
    if not hasattr(_rag.state, 'rag'):          # lifespan não rodou nesta instância
        async with _trava:
            if not hasattr(_rag.state, 'rag'):
                _contexto = _rag.router.lifespan_context(_rag)
                await _contexto.__aenter__()
    await _rag(scope, receive, send)
