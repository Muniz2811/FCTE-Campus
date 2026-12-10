"""Chat e API v1. Em produção, a mesma aplicação serve o build do frontend."""
import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from dotenv import dotenv_values
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from rag.config import carregar_config, caminho_projeto, configurar_cache, ambiente_backend
from rag.consulta.geracao import FalhaGeracao, GeradorGemini
from rag.consulta.servico import ServicoRAG
from rag.consulta.comparacao import Comparador, painel_historico
from rag.consulta.multiagente import OrquestradorMultiagente
from rag import modos, telemetria
from rag.acesso import Acesso
from rag.integracao import PerguntaIntegracao, RespostaIntegracao, resposta_integracao, indisponivel
from rag.consulta.locais import consultar_locais
from rag.grade import RespostaGrade
from rag.grade_consulta import consultar_grade
from rag.grade_visual import LeitorVisual, LIMITE_BYTES

ROTA_GRADE = '/api/v1/grade/consultar'
LIMITE_CORPO_GRADE = LIMITE_BYTES + 64 * 1024  # arquivo + campos do multipart
TIMEOUT_GERACAO_GRADE_S = 30


class Pergunta(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=1200)
    campus: Literal['gama'] = 'gama'
    placeId: str | None = Field(default=None, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')
    previousRequestId: UUID | None = None


def criar_servico():
    config = carregar_config()
    configurar_cache(config)
    # Um caminho explicitamente fornecido pode reutilizar a chave existente, sem copiar .env.
    arquivo = Path(os.environ.get('RAG_ENV_FILE', caminho_projeto('.env')))
    valores = dotenv_values(arquivo) if arquivo.is_file() else {}
    chave = os.environ.get('GEMINI_API_KEY') or valores.get('GEMINI_API_KEY') or ''
    config['geracao']['modelo'] = os.environ.get('GEMINI_MODEL') or valores.get('GEMINI_MODEL') or config['geracao']['modelo']
    log = logging.getLogger('uvicorn.error')
    log.info('Inicializando RAG: perfil=%s, busca=%s, armazenamento=%s',
             config.get('perfil', 'full'), config['busca']['metodo'], config['indice']['backend'])
    servico = ServicoRAG(config, chave)
    log.info('RAG pronto: %s fontes, %s chunks, reranker=%s',
             servico.info['sources'], servico.info['chunks'], servico.info['rerankerEnabled'])
    return servico


def _perguntar_documental(servico, texto, place_id=None, anterior=None, *, max_trechos=None):
    if servico.config.get('multiagente', {}).get('padrao', False):
        resposta = OrquestradorMultiagente(
            servico, max_trechos=max_trechos, duracao_s=servico.config['geracao']['timeout_s'],
        ).executar(texto, previous_request_id=anterior, place_id=place_id)
        campos = ('status', 'answer', 'message', 'sources', 'claims', 'retrieved', 'requestId',
                  'baseVersion', 'model', 'retrievalProfile', 'retrievalMethod', 'retrievalSignature',
                  'rerankerEnabled', 'usage', 'multiagent', 'maxTrechosAplicado')
        return {campo: resposta[campo] for campo in campos if campo in resposta}

    limite = min(max_trechos, servico.config['busca']['top_k']) if max_trechos is not None else None
    resposta = servico.perguntar(texto, place_id, anterior, max_trechos=limite)
    if limite is not None:
        resposta['maxTrechosAplicado'] = limite
    return resposta


def versao_do_codigo() -> str | None:
    """Commit em execução: RENDER_GIT_COMMIT/GIT_SHA ou, na VM, o HEAD do próprio checkout (sem chamar o git)."""
    commit = (os.environ.get('RENDER_GIT_COMMIT') or os.environ.get('GIT_SHA') or '').strip()
    if not commit:
        try:
            git = Path(caminho_projeto('..')).resolve() / '.git'
            head = (git / 'HEAD').read_text(encoding='utf-8').strip()
            if head.startswith('ref: '):
                ref = head[5:]
                arquivo = git / ref
                if arquivo.is_file():
                    commit = arquivo.read_text(encoding='utf-8').strip()
                else:   # ref compactada em packed-refs
                    linhas = (git / 'packed-refs').read_text(encoding='utf-8').splitlines()
                    commit = next((l.split()[0] for l in linhas if l.endswith(' ' + ref)), '')
            else:
                commit = head
        except OSError:
            commit = ''
    return commit[:40] if len(commit) >= 7 and all(c in '0123456789abcdef' for c in commit.lower()) else None


def create_app(factory=criar_servico, *, acesso=None, grade=None):
    """`grade(conteudo, pergunta)` é injetável em testes; por padrão usa o leitor visual e o gerador do serviço."""
    acesso = acesso if acesso is not None else Acesso.do_ambiente()
    vaga_grade = threading.BoundedSemaphore(1)  # uma leitura de documento por vez: cota do Gemini e memória
    @asynccontextmanager
    async def lifespan(app):
        # Telemetria opcional (MLFLOW_TRACKING_URI): ligar aqui evita custo no primeiro pedido.
        await asyncio.to_thread(telemetria.iniciar)
        try:
            app.state.rag = await asyncio.to_thread(factory)
        except Exception as erro:
            logging.getLogger(__name__).error('Inicialização do RAG falhou: %s', type(erro).__name__)
            app.state.rag = None
        if isinstance(getattr(app.state.rag, 'config', None), dict):
            # Última escolha do painel de modos, se houver (só no perfil completo).
            modos.restaurar(app.state.rag.config, getattr(app.state.rag, 'info', None))
        app.state.comparador = Comparador(app.state.rag) if app.state.rag is not None else None
        servico = app.state.rag
        if grade is not None:
            app.state.grade = grade
        elif servico is not None and hasattr(servico, 'gerador'):
            leitor = LeitorVisual(servico.config['geracao'], servico.gerador.chave)
            # Gerador próprio com timeout curto: uma chamada pendurada é repetida em vez de esperar 90 s.
            gerador = GeradorGemini({**servico.config['geracao'], 'timeout_s': TIMEOUT_GERACAO_GRADE_S, 'duplicar_s': 0}, servico.gerador.chave)
            app.state.grade = lambda conteudo, pergunta: consultar_grade(conteudo, pergunta, leitor, gerador)
        else:
            app.state.grade = None
        yield
        if app.state.rag is not None:
            app.state.rag.close()

    app = FastAPI(title='FCTE Campus · Assistente RAG', version='1.0.0', lifespan=lifespan,
                  docs_url=None if acesso.somente_integracao else '/docs',
                  redoc_url=None if acesso.somente_integracao else '/redoc',
                  openapi_url=None if acesso.somente_integracao else '/openapi.json')
    ambiente = ambiente_backend()
    hosts = [host.strip() for host in ambiente.get('RAG_ALLOWED_HOSTS', '127.0.0.1,localhost,[::1]').split(',') if host.strip()]
    # O health check usa o domínio público real, que pode diferir do exemplo no .env.
    host_render = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip()
    if host_render and host_render not in hosts:
        hosts.append(host_render)
    # Vercel: o domínio de produção e o de cada deploy chegam por variável de ambiente.
    hosts_vercel = [os.environ.get(k, '').strip() for k in ('VERCEL_PROJECT_PRODUCTION_URL', 'VERCEL_BRANCH_URL', 'VERCEL_URL')]
    hosts += [h for h in hosts_vercel if h and h not in hosts]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    origens = set(ambiente.get('RAG_ALLOWED_ORIGINS', 'http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173,http://localhost:4173').split(','))
    origens |= {f'https://{h}' for h in hosts_vercel if h}

    @app.middleware('http')
    async def proteger(request, call_next):
        if acesso.somente_integracao and request.url.path not in {'/perguntar', '/api/v1/health', '/api/v1/multiagent', ROTA_GRADE}:
            return JSONResponse({'detail': 'Not Found'}, status_code=404)
        origem = request.headers.get('origin')
        if origem and origem not in origens and origem != str(request.base_url).rstrip('/'):
            return JSONResponse({'detail': 'Origem não autorizada.'}, status_code=403)
        if request.method == 'POST':
            try:
                limite = LIMITE_CORPO_GRADE if request.url.path == ROTA_GRADE else 8192
                if int(request.headers.get('content-length', '0')) > limite:
                    return JSONResponse({'detail': 'Arquivo muito grande.' if limite != 8192 else 'Pergunta muito grande.'}, status_code=413)
            except ValueError:
                return JSONResponse({'detail': 'Requisição inválida.'}, status_code=400)
        bloqueio = await acesso.proteger(request)
        if bloqueio is not None:
            return bloqueio
        # Chamada com token (Coleta FCTE pelo túnel) ou sem (chat do site): vira a tag `origem` do trace.
        integracao = request.url.path == '/perguntar' or bool(request.headers.get('authorization'))
        # A avaliação automática (scripts/avaliar_online.py, com o mesmo token) vira origem própria,
        # para não se misturar ao uso real no monitoramento (scripts/monitorar_traces.py).
        avaliacao = integracao and request.headers.get('x-rag-avaliacao') == '1'
        telemetria.definir_origem('avaliacao' if avaliacao else 'coleta-fcte' if integracao else 'site')
        resposta = await call_next(request)
        resposta.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api/') or request.url.path == '/perguntar' else 'no-cache'
        resposta.headers['X-Content-Type-Options'] = 'nosniff'
        return resposta

    @app.exception_handler(FalhaGeracao)
    async def falha_geracao(_request, erro):
        return JSONResponse({'detail': str(erro)}, status_code=erro.status)

    @app.get('/api/v1/health')
    def health():
        servico = app.state.rag
        if servico is None:
            return JSONResponse({'status': 'unavailable', 'message': 'Não foi possível abrir o RAG. Confira o índice e o terminal do backend.'}, status_code=503)
        # Commit no ar: o CD confere que o deploy subiu a versão testada.
        return {**servico.info, 'codeVersion': versao_do_codigo()}

    class TrocaModo(BaseModel):
        model_config = ConfigDict(extra='forbid')
        modo: str = Field(min_length=1, max_length=40)

    @app.get('/api/v1/modo')
    def modo_atual():
        servico = app.state.rag
        if servico is None:
            raise FalhaGeracao('O RAG do Grupo 09 está indisponível.', 503)
        return modos.descrever(servico.config)

    @app.put('/api/v1/modo')
    def trocar_modo(troca: TrocaModo, request: Request):
        servico = app.state.rag
        if servico is None:
            raise FalhaGeracao('O RAG do Grupo 09 está indisponível.', 503)
        if not modos.editavel(servico.config):
            return JSONResponse({'detail': 'A troca de modo não está habilitada neste servidor.'}, status_code=403)
        ok = modos.senha_confere(request.headers.get('x-admin-senha', ''), request.client.host if request.client else '?')
        if ok is None:
            return JSONResponse({'detail': 'Muitas tentativas. Aguarde um minuto.'}, status_code=429, headers={'Retry-After': '60'})
        if not ok:
            return JSONResponse({'detail': 'Senha incorreta.'}, status_code=401)
        if troca.modo not in modos.MODOS:
            return JSONResponse({'detail': 'Modo desconhecido.'}, status_code=422)
        modos.aplicar(servico.config, troca.modo, servico.info)
        try:
            modos.salvar(troca.modo)
        except OSError:
            logging.getLogger(__name__).warning('Modo %s aplicado, mas não salvo em disco', troca.modo)
        logging.getLogger(__name__).info('Modo de resposta alterado para %s', troca.modo)
        return modos.descrever(servico.config)

    @app.post('/api/v1/chat')
    def chat(pergunta: Pergunta):
        servico = app.state.rag
        if servico is None:
            raise FalhaGeracao('O RAG ainda não está disponível. Confira o terminal do backend.', 503)
        try:
            anterior = str(pergunta.previousRequestId) if pergunta.previousRequestId else None
            return _perguntar_documental(servico, pergunta.text, pergunta.placeId, anterior)
        except ValueError:
            raise FalhaGeracao('A base está desatualizada ou a pergunta excede o limite de tokens. Confira o índice e reformule.', 503) from None
        except OSError:
            raise FalhaGeracao('Não foi possível acessar o índice ou salvar a execução local.', 503) from None

    @app.post('/perguntar', response_model=RespostaIntegracao,
              responses={401: {'description': 'Token Bearer ausente ou inválido'},
                         429: {'description': 'Serviço ocupado ou cota atingida'},
                         503: {'description': 'Serviço indisponível'}, 504: {'description': 'Timeout da geração'}})
    def perguntar_integracao(entrada: PerguntaIntegracao):
        inicio = time.monotonic()
        try:
            servico = app.state.rag
            if servico is None:
                raise FalhaGeracao('O RAG do Grupo 09 está indisponível.', 503)
            if entrada.contexto.navegacao is not None:
                # Localização/rota pedida pelo Coleta: também vira trace (antes só as perguntas documentais).
                with telemetria.span('navegacao', 'RETRIEVER', entradas={'pedido': entrada.contexto.navegacao.model_dump(mode='json')}) as sp:
                    resultado = consultar_locais(entrada.contexto.navegacao, servico.config, servico.info['baseVersion'])
                    resultado['tempo_ms'] = int((time.monotonic() - inicio) * 1000)
                    telemetria.marcar_trace(request_id=str(resultado.get('request_id') or uuid4()), modo='navegacao',
                                            tags={'operacao': getattr(entrada.contexto.navegacao, 'operacao', '')},
                                            pergunta=entrada.pergunta)
                    sp.saidas({'locais': len((resultado.get('navegacao') or {}).get('locais') or []), 'status': resultado.get('status')})
                return resultado
            anterior = entrada.contexto.previous_request_id
            resposta = _perguntar_documental(servico, entrada.pergunta, anterior=str(anterior) if anterior else None,
                                           max_trechos=entrada.max_trechos)
            return resposta_integracao(resposta, int((time.monotonic() - inicio) * 1000), resposta['maxTrechosAplicado'])
        except (FalhaGeracao, ValueError, OSError) as erro:
            status = erro.status if isinstance(erro, FalhaGeracao) else 503
            mensagem = str(erro) if isinstance(erro, FalhaGeracao) else 'Não foi possível consultar a base do Grupo 09.'
            return JSONResponse(indisponivel(mensagem, status, int((time.monotonic() - inicio) * 1000)), status_code=status)

    @app.post(ROTA_GRADE, response_model=RespostaGrade,
              responses={413: {'description': 'Arquivo acima de 8 MB'}, 415: {'description': 'Tipo de arquivo não aceito'},
                         422: {'description': 'Arquivo ilegível'}, 429: {'description': 'Leitura em andamento ou cota atingida'},
                         503: {'description': 'Serviço indisponível'}})
    def grade_consultar(arquivo: UploadFile = File(...), pergunta: str | None = Form(default=None, max_length=1200)):
        # Rota pública como o chat. O arquivo é lido só em memória; nada é gravado em data/execucoes.
        if app.state.grade is None:
            raise FalhaGeracao('A leitura de documentos não está disponível. Confira o terminal do backend.', 503)
        conteudo = arquivo.file.read(LIMITE_BYTES + 1)
        if len(conteudo) > LIMITE_BYTES:
            raise FalhaGeracao('O arquivo excede o limite de 8 MB.', 413)
        if not conteudo:
            raise FalhaGeracao('O arquivo enviado está vazio.', 422)
        if not vaga_grade.acquire(blocking=False):
            raise FalhaGeracao('Já há um documento sendo lido. Aguarde e tente novamente.', 429)
        try:
            # Leitura de grade como trace (tipo, tamanho e quantas turmas saíram; o arquivo nunca entra).
            with telemetria.span('grade.leitura', 'CHAIN', atributos={'rag.grade.bytes': len(conteudo)}) as sp:
                resposta = app.state.grade(conteudo, pergunta)
                grade_lida = getattr(resposta, 'grade', None) or (resposta.get('grade') if isinstance(resposta, dict) else None)
                turmas = getattr(grade_lida, 'turmas', None) if grade_lida is not None and not isinstance(grade_lida, dict) else (grade_lida or {}).get('turmas')
                telemetria.marcar_trace(request_id=str(uuid4()), modo='grade', tags={'turmas': len(turmas or [])})
                sp.saidas({'turmas': len(turmas or [])})
            return resposta
        finally:
            vaga_grade.release()

    @app.get('/api/v1/evaluation')
    def evaluation():
        try:
            return painel_historico(app.state.rag.info if app.state.rag else None)
        except (OSError, ValueError, KeyError):
            raise FalhaGeracao('Os arquivos da avaliação histórica não estão disponíveis.', 503) from None

    @app.post('/api/v1/multiagent')
    def multiagent(pergunta: Pergunta):
        if app.state.rag is None:
            raise FalhaGeracao('O backend RAG nao esta disponivel.', 503)
        try:
            return OrquestradorMultiagente(app.state.rag).executar(
                pergunta.text, previous_request_id=str(pergunta.previousRequestId)
                if pergunta.previousRequestId is not None else None)
        except (ValueError, OSError, KeyError, TypeError):
            # A pergunta ja foi validada pelo schema (422); o que sobra e configuracao, indice ou disco.
            raise FalhaGeracao('Falha tecnica no fluxo multiagente. Confira configuracao e indice do backend.', 503) from None

    @app.post('/api/v1/comparison/{arm}')
    def comparison(arm: Literal['rag', 'llm', 'multiagente'], pergunta: Pergunta):
        if app.state.comparador is None:
            raise FalhaGeracao('O backend RAG não está disponível.', 503)
        resultado = app.state.comparador.executar(arm, pergunta.text)
        return JSONResponse(resultado, status_code=resultado['technicalStatus'])

    web_dir = Path(os.environ.get('RAG_WEB_DIR', caminho_projeto('../dist'))).resolve()
    if (web_dir / 'index.html').is_file():
        app.mount('/', StaticFiles(directory=web_dir, html=True), name='chat')
    return app


app = create_app()
