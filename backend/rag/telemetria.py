"""Telemetria do RAG: traces no MLflow Tracing (OpenTelemetry por baixo).

Opcional e fail-open: sem `MLFLOW_TRACKING_URI`, sem o pacote `mlflow-tracing` ou com o
servidor fora do ar, tudo aqui vira no-op e a API continua respondendo. O envio é
assíncrono, com fila limitada (variáveis MLFLOW_ASYNC_TRACE_LOGGING_*).

Conteúdo (pergunta, trechos, rascunhos, pareceres) só entra no trace com
`RAG_TRACE_CONTEUDO=1` (Mac de avaliação). Sem isso, o trace guarda IDs, contagens,
decisões, tempos e tokens. Os atributos seguem as convenções GenAI do OpenTelemetry
(`gen_ai.*`), para o mesmo span poder ir a um coletor OTLP no futuro.

Destinos: um servidor MLflow (`MLFLOW_TRACKING_URI=http://127.0.0.1:5001`) ou o MLflow do
Databricks (`MLFLOW_TRACKING_URI=databricks` + `DATABRICKS_HOST` + `DATABRICKS_TOKEN`, por HTTPS).
No Databricks o experimento precisa de um caminho do workspace: os nomes ganham a pasta
`RAG_MLFLOW_PASTA` (padrão `/Shared`, visível para todo o workspace). Essas variáveis podem
ficar no backend/.env (carregar_destino).
"""
from __future__ import annotations

import contextvars
import logging
import os
import time
from contextlib import contextmanager
from typing import Any

log = logging.getLogger(__name__)

_mlflow = None            # módulo mlflow quando a telemetria está ativa
_ultima_tentativa = 0.0   # religar sem travar cada pedido quando o servidor volta
_ESPERA_RELIGAR_S = 60.0


# De onde veio a pergunta: 'site' (chat do FCTE Campus) ou 'coleta-fcte' (integração com token).
# A API marca por requisição (rag/api.py) e todo trace sai com a tag `origem`.
_origem: contextvars.ContextVar[str] = contextvars.ContextVar('origem', default='site')


def definir_origem(origem: str) -> contextvars.Token:
    return _origem.set(origem)


def origem_atual() -> str:
    return _origem.get()


_DESTINO = ('MLFLOW_TRACKING_URI', 'DATABRICKS_HOST', 'DATABRICKS_TOKEN', 'RAG_MLFLOW_PASTA', 'RAG_TRACE_CONTEUDO')


def carregar_destino() -> None:
    """Traz do backend/.env as variáveis do MLflow/Databricks que o processo não recebeu.
    Nos testes (pytest) não: eles sobem a API de verdade e mandariam traces falsos para o Databricks."""
    if 'PYTEST_CURRENT_TEST' in os.environ:
        return
    try:
        from rag.config import ambiente_backend
        ambiente = ambiente_backend()
    except Exception:  # sem config (teste isolado): fica só o ambiente do processo
        return
    for chave in _DESTINO:
        if not os.environ.get(chave) and ambiente.get(chave):
            os.environ[chave] = str(ambiente[chave]).strip()


def nome_experimento(nome: str) -> str:
    """'fcte-campus-rag' -> '/Shared/fcte-campus-rag' no Databricks (ou a pasta de RAG_MLFLOW_PASTA)."""
    pasta = os.environ.get('RAG_MLFLOW_PASTA', '').strip()
    if not pasta and os.environ.get('MLFLOW_TRACKING_URI', '').strip().startswith('databricks'):
        pasta = '/Shared'
    return f"{pasta.rstrip('/')}/{nome}" if pasta and not nome.startswith('/') else nome


def conteudo_ativo() -> bool:
    return os.environ.get('RAG_TRACE_CONTEUDO', '').strip().lower() in ('1', 'true', 'sim')


def iniciar() -> bool:
    """Liga a telemetria se houver URI e pacote. Pode ser chamada de novo; não lança."""
    global _mlflow, _ultima_tentativa
    if _mlflow is not None:
        return True
    carregar_destino()
    uri = os.environ.get('MLFLOW_TRACKING_URI', '').strip()
    if not uri:
        return False
    agora = time.monotonic()
    if _ultima_tentativa and agora - _ultima_tentativa < _ESPERA_RELIGAR_S:
        return False
    _ultima_tentativa = agora
    os.environ.setdefault('MLFLOW_ENABLE_ASYNC_TRACE_LOGGING', 'true')
    os.environ.setdefault('MLFLOW_ASYNC_TRACE_LOGGING_MAX_QUEUE_SIZE', '500')
    # Sem isso o cliente repete a chamada por minutos com o servidor fora do ar.
    os.environ.setdefault('MLFLOW_HTTP_REQUEST_MAX_RETRIES', '1')
    os.environ.setdefault('MLFLOW_HTTP_REQUEST_TIMEOUT', '5')
    if uri.startswith(('http://', 'https://')) and not _servidor_responde(uri):
        log.warning('Telemetria desligada por enquanto: %s não respondeu; tento de novo em %ss.', uri, int(_ESPERA_RELIGAR_S))
        return False
    try:
        import mlflow
    except ImportError:
        log.info('Telemetria desligada: pacote mlflow-tracing ausente.')
        return False
    try:
        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(nome_experimento(os.environ.get('RAG_MLFLOW_EXPERIMENT', 'fcte-campus-rag')))
    except Exception as erro:  # servidor fora do ar, URI inválida, permissão
        log.warning('Telemetria desligada por enquanto (%s); tento de novo em %ss.', type(erro).__name__, int(_ESPERA_RELIGAR_S))
        return False
    _mlflow = mlflow
    log.info('Telemetria ligada: %s (conteúdo %s).', uri, 'incluído' if conteudo_ativo() else 'omitido')
    return True


def _servidor_responde(uri: str) -> bool:
    try:
        import httpx
        return httpx.get(uri.rstrip('/') + '/health', timeout=1.0).is_success
    except Exception:
        return False


def ativa() -> bool:
    return _mlflow is not None or iniciar()


def texto(valor: str | None) -> Any:
    """Texto livre (pergunta, rascunho, feedback): inteiro só com RAG_TRACE_CONTEUDO=1."""
    if valor is None:
        return None
    return valor if conteudo_ativo() else {'omitido': True, 'caracteres': len(valor)}


def uso_tokens(uso: dict | None) -> dict:
    """usageMetadata do Gemini -> atributos GenAI. Campo ausente fica fora (não vira zero)."""
    if not uso:
        return {'gen_ai.usage.reportado': False}
    mapa = {'promptTokenCount': 'gen_ai.usage.input_tokens', 'candidatesTokenCount': 'gen_ai.usage.output_tokens',
            'thoughtsTokenCount': 'gen_ai.usage.reasoning_tokens', 'totalTokenCount': 'gen_ai.usage.total_tokens'}
    attrs: dict[str, Any] = {destino: int(uso[origem]) for origem, destino in mapa.items() if origem in uso}
    attrs['gen_ai.usage.reportado'] = True
    # Formato que a UI do MLflow soma por trace e usa no custo. O Gemini cobra o raciocínio
    # (thoughtsTokenCount) como saída: entra em output_tokens, senão o custo sai subestimado.
    if 'promptTokenCount' in uso or 'candidatesTokenCount' in uso:
        saida = int(uso.get('candidatesTokenCount', 0)) + int(uso.get('thoughtsTokenCount', 0))
        attrs['mlflow.chat.tokenUsage'] = {'input_tokens': int(uso.get('promptTokenCount', 0)),
                                           'output_tokens': saida,
                                           'total_tokens': int(uso.get('totalTokenCount', 0))}
    return attrs


class _Span:
    """Fachada que nunca lança: falha de telemetria não pode mudar a resposta."""

    def __init__(self, real=None):
        self._real = real

    def _chamar(self, metodo: str, *args):
        if self._real is None:
            return
        try:
            getattr(self._real, metodo)(*args)
        except Exception as erro:
            log.debug('Telemetria: %s falhou (%s)', metodo, type(erro).__name__)

    def atributos(self, valores: dict):
        self._chamar('set_attributes', {k: v for k, v in valores.items() if v is not None})

    def entradas(self, valores):
        self._chamar('set_inputs', valores)

    def saidas(self, valores):
        self._chamar('set_outputs', valores)

    @property
    def trace_id(self) -> str | None:
        return getattr(self._real, 'trace_id', None) if self._real is not None else None


@contextmanager
def span(nome: str, tipo: str = 'UNKNOWN', *, atributos: dict | None = None, entradas: Any = None):
    """Abre um span filho do span atual (ou a raiz de um novo trace)."""
    if not ativa():
        yield _Span()
        return
    attrs = {k: v for k, v in (atributos or {}).items() if v is not None}
    # Chamada a LLM: modelo e provedor nas chaves do MLflow. Com o Databricks, quem calcula o custo
    # (mlflow.llm.cost, somado em mlflow.trace.cost) é o cliente, a partir delas e dos tokens; sem
    # elas o custo não aparece. O servidor MLflow local calculava sozinho ao gravar.
    if attrs.get('gen_ai.request.model') and attrs.get('gen_ai.system'):
        attrs.setdefault('mlflow.llm.model', attrs['gen_ai.request.model'])
        attrs.setdefault('mlflow.llm.provider', attrs['gen_ai.system'])
    try:
        gerenciador = _mlflow.start_span(name=nome, span_type=tipo, attributes=attrs)
        real = gerenciador.__enter__()
    except Exception as erro:
        log.debug('Telemetria: span %s não abriu (%s)', nome, type(erro).__name__)
        yield _Span()
        return
    fachada = _Span(real)
    if entradas is not None:
        fachada.entradas(entradas)
    try:
        yield fachada
    except BaseException as erro:
        try:
            gerenciador.__exit__(type(erro), erro, erro.__traceback__)
        except Exception:
            pass
        raise
    else:
        try:
            gerenciador.__exit__(None, None, None)
        except Exception:
            pass


def marcar_trace(*, request_id: str, previous_request_id: str | None = None, modo: str,
                 tags: dict | None = None, pergunta: str | None = None, resposta: str | None = None) -> None:
    """Liga o trace ao requestId da API (e o turno anterior). Chamar dentro do span raiz."""
    if _mlflow is None or trace_atual() is None:
        return
    try:
        metadados = {'requestId': request_id, 'modo': modo, 'origem': origem_atual()}
        if previous_request_id:
            metadados['previousRequestId'] = previous_request_id
        _mlflow.update_current_trace(
            client_request_id=request_id, tags={'modo': modo, 'origem': origem_atual(), **{k: str(v) for k, v in (tags or {}).items()}},
            metadata=metadados,
            request_preview=pergunta[:300] if pergunta and conteudo_ativo() else None,
            response_preview=resposta[:300] if resposta and conteudo_ativo() else None)
    except Exception as erro:
        log.debug('Telemetria: trace não marcado (%s)', type(erro).__name__)


def trace_atual() -> str | None:
    if _mlflow is None:
        return None
    try:
        return _mlflow.get_active_trace_id()
    except Exception:
        return None
