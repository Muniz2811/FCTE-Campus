"""Entrada do Vercel (api/index.py): inicializa sem o evento de lifespan, aceita o domínio do
deploy e grava os registros em /tmp. Sem credenciais: o RAG fica indisponível, mas a API responde."""
import asyncio
import importlib
import sys
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[2]


def test_entrada_do_vercel_sobe_sem_lifespan(monkeypatch, tmp_path):
    monkeypatch.setenv('VERCEL', '1')
    monkeypatch.setenv('VERCEL_URL', 'fcte-campus-abc.vercel.app')
    monkeypatch.setenv('RAG_REQUIRE_AUTH', 'true')
    monkeypatch.setenv('RAG_API_TOKEN', 'x' * 40)
    monkeypatch.setenv('RAG_ENV_FILE', str(tmp_path / 'nenhum.env'))
    monkeypatch.setenv('RAG_EXECUCOES_DIR', str(tmp_path / 'execucoes'))
    for nome in [m for m in sys.modules if m == 'rag.api' or m.startswith('api')]:
        sys.modules.pop(nome)
    monkeypatch.syspath_prepend(str(RAIZ))
    entrada = importlib.import_module('api.index')

    async def pedir():
        transporte = httpx.ASGITransport(app=entrada.app)      # sem lifespan, como numa função
        async with httpx.AsyncClient(transport=transporte, base_url='https://fcte-campus-abc.vercel.app') as c:
            return await c.get('/api/v1/health')
    r = asyncio.run(pedir())
    assert r.status_code in (200, 503)                          # respondeu pelo host do Vercel
    assert hasattr(entrada._rag.state, 'rag')                   # a inicialização rodou
    from rag.config import carregar_config
    assert carregar_config()['caminhos']['execucoes'] == str(tmp_path / 'execucoes')


def test_requirements_da_raiz_igual_ao_do_light():
    """O Vercel lê requirements.txt da raiz e não aceita '-r': a lista é copiada do light."""
    pacotes = lambda p: sorted(l.strip() for l in p.read_text(encoding='utf-8').splitlines() if l.strip() and not l.lstrip().startswith('#'))
    assert pacotes(RAIZ / 'requirements.txt') == pacotes(RAIZ / 'backend' / 'requirements-api.txt')
