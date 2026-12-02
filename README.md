# FCTE Campus · Assistente com fontes

Chat sobre a FCTE/UnB Gama que responde com **fontes citadas**: biblioteca, serviços estudantis,
saúde, acessibilidade, infraestrutura e ambientes da UAC/UED. Projeto acadêmico do Grupo 09, sem
vínculo oficial com a UnB. O mapa e a coleta 3D ficam no projeto
[FcteMapping](https://github.com/Muniz2811/FcteMapping) (coleta-fcte), que consome este RAG.

```text
Pergunta → E5 + BM25 → RRF → reranker → trechos (Chroma ou Supabase)
                                            ↓
     Resposta com fontes ← citações conferidas ← Gemini
```

Base atual: **57 fontes, 453 trechos** (174 de documentos e 279 salas e ambientes do mapa). Detalhes técnicos do RAG (busca, multiagente, avaliação,
MLflow, ingestão) estão em [backend/README.md](backend/README.md).

## Rodar localmente

Requisitos: **Node 22.12+** e **Python 3.12 ou 3.13**. Tudo roda no seu computador; só a geração
da resposta usa a API Gemini.

**Mac, um clique:** abra `iniciar.command` (ou `bash iniciar.command`). Ele instala, prepara
modelos e índice, pede a chave Gemini e abre http://127.0.0.1:8001.

**Passo a passo (Windows; no Mac troque `.venv\Scripts\python.exe` por `.venv/bin/python` e `npm.cmd` por `npm`):**

```powershell
npm.cmd ci
python -m venv backend/.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env      # preencha GEMINI_API_KEY

# primeira vez: modelos fixados e índice Chroma (sem chamar o Gemini)
npm.cmd run rag:prepare
npm.cmd run rag:index
npm.cmd run rag:check                            # espere 57 fontes, 453 chunks

# sempre: dois terminais
npm.cmd run dev:rag                              # API em http://127.0.0.1:8001
npm.cmd run dev                                  # interface em http://127.0.0.1:5173
```

A chave Gemini fica só em `backend/.env`; nunca em variáveis `VITE_*`, no Git ou no chat.
Para usar um `.env` existente em outro lugar: `npm run dev:rag -- --env-file <caminho>`.

| Endereço | Uso |
|---|---|
| http://127.0.0.1:5173 | Interface: Conversa, Métricas, Comparar ao vivo, Como funciona, Minha grade |
| http://127.0.0.1:8001/api/v1/health | Estado da base e da configuração Gemini |
| http://127.0.0.1:8001/docs | Documentação interativa da API |

Verificação: `npm run build`, `npm test`, `npm run test:rag` (não chamam o Gemini).

**Problemas comuns:** `Crie backend/.venv...` → rode a instalação na raiz; índice ou reranker
ausente → `rag:prepare` e `rag:index`; Gemini sem cota/timeout → confira `backend/.env` e reinicie
a API; porta ocupada → feche o outro terminal com o projeto. No Mac com chip Apple, use Python
nativo `arm64` (sem Rosetta).

## Interface

- **Conversa:** resposta, fontes e trechos recuperados. Modo padrão: **multiagente** no perfil
  `full` (local e Mac + ngrok) e **convencional** no `light` (Render), que faz uma só chamada ao
  Gemini por pergunta. `RAG_MULTIAGENTE=true/false` força a escolha. Complementos usam `previousRequestId`.
- **Métricas do RAG:** resultados históricos preservados em `backend/avaliacao/resultados/`; não chama o Gemini.
- **Comparar ao vivo:** a mesma pergunta para Gemini sem documentos, RAG convencional e RAG multiagente
  (Pesquisador → Redator → Revisor), com tempos, tokens e linha do tempo dos agentes (3 a 7 chamadas Gemini).
- **Como funciona:** o caminho de uma pergunta em cada modo, com números medidos.
- **Minha grade:** lê um print ou PDF da grade do SIGAA com OCR local (Tesseract português em
  `backend/rag/tessdata/`); só as linhas recortadas vão ao Gemini.

## Integração com o coleta-fcte

Contrato comum **v1.0** em `POST /perguntar` (OpenAPI em `/docs`), com o mesmo pipeline do chat.

```json
{ "pergunta": "A biblioteca oferece cabines individuais?",
  "contexto": { "campus": "gama", "previous_request_id": null },
  "max_trechos": 5 }
```

`max_trechos` aceita de 1 a 20 (padrão 5); o aplicado vem em `max_trechos_aplicado`. No modo
multiagente padrão (3 trechos por subconsulta), a resposta pode reunir até oito trechos.

A resposta traz `grupo`, `resposta`, `encontrou_base`, `fontes` (com `[n]`, `doc_id`, `chunk_id`,
URL e trecho), `status` e `request_id`. `status`: `answered` (com fontes), `insufficient` (consultou,
faltou evidência) ou `unavailable` (falha de serviço, Gemini ou cota).

No backend do coleta-fcte:

```dotenv
G09_API_URL=https://ENDERECO-DO-FCTE-CAMPUS     # base, sem /perguntar
G09_API_TOKEN=MESMO_VALOR_DE_RAG_API_TOKEN
G09_TIMEOUT_SECONDS=120
```

Responsabilidades: FCTE-Campus (Grupo 09) responde documentação do campus; RU e disciplinas são do
RUmo (Grupo 04); localização no mapa é da ferramenta do coleta-fcte.

## Servir o RAG

| Modo | Para quê | Recuperação |
|---|---|---|
| **Render** (`Dockerfile`) | Sempre no ar, 512 MB | `light`: BM25 sobre os textos no Supabase, sem modelos locais |
| **Mac + ngrok** | Apresentação: RAG completo para o coleta | `full`: E5 + BM25/RRF + reranker |
| **Local** | Desenvolvimento e avaliação | `full`, Chroma local |

As métricas do perfil `full` não valem para o `light`.

### Mac + ngrok (RAG completo)

Tutorial em [docs/servir-no-mac.md](docs/servir-no-mac.md). Resumo:
`bash servir-ngrok.command --url https://SEU-DOMINIO.ngrok-free.app --preparar` na primeira vez e
`bash servir-ngrok.command` nas próximas. Expõe só a API autenticada (`RAG_API_ONLY=true`) e gera
`backend/.env.coleta-ngrok` com as três variáveis `G09_*` para o coleta.

### Render (Docker)

New → Web Service → `Muniz2811/FCTE-Campus`, branch `main`, runtime **Docker**, Dockerfile `./Dockerfile`,
health check `/api/v1/health`. A imagem instala só `backend/requirements-api.txt` (sem PyTorch nem
Chroma). Variáveis no painel:

```dotenv
RAG_PROFILE=light
RAG_INDEX_BACKEND=supabase
SUPABASE_URL=https://SEU-PROJETO.supabase.co
SUPABASE_SECRET_KEY=...                 # só no backend
GEMINI_API_KEY=...
RAG_REQUIRE_AUTH=true
RAG_API_TOKEN=...                       # 32+ caracteres ASCII; diferente das outras chaves
RAG_ALLOWED_HOSTS=SEU-DOMINIO.onrender.com,localhost,127.0.0.1
RAG_ALLOWED_ORIGINS=https://SEU-DOMINIO.onrender.com
```

Gere o token com `python -c "import secrets; print(secrets.token_urlsafe(32))"`. O health esperado
mostra `status: ready`, `retrievalProfile: light`, `sources: 57`, `chunks: 453`. O chat é público;
só `/perguntar` e `/api/v1/multiagent` exigem `Authorization: Bearer`.

| Sintoma | Causa provável |
|---|---|
| HTTP 400 / `Invalid host header` | Domínio real ausente em `RAG_ALLOWED_HOSTS` (sem `https://`) |
| Não inicia | `RAG_REQUIRE_AUTH=true` sem token de 32+ caracteres |
| Health 503 | Supabase ou versão do corpus; ver logs |
| Integração 401/403 | `G09_API_TOKEN` diferente de `RAG_API_TOKEN` |
| Integração 404 | `/perguntar` incluído na URL base |
| Primeira pergunta lenta | Render Free hiberna após 15 min sem tráfego |

O banco vetorial vem do Supabase ([migração](backend/supabase/README.md)); logs em `data/execucoes/`
não persistem no Render Free. Teste local da imagem: `docker compose up --build` (full + Chroma) ou
`docker compose --profile supabase up --build rag-supabase` (light, como no Render), em http://localhost:8000.

## Avaliação e observabilidade

Cada pergunta local pode virar um trace no **MLflow** (agentes, buscas, reranker, chamadas ao
Gemini e tokens), e cada rodada de avaliação ou experimento vira um run com métricas. O histórico
fica no Postgres do Supabase, compartilhado pelo grupo. Como subir e usar:
[backend/README.md](backend/README.md#traces-e-avaliação-no-mlflow-local). Metodologia e resultados:
[Relatório da Semana 3](backend/RELATORIO_SEMANA_3_LLM_X_RAG.md) e [multiagente](backend/RELATORIO_MULTIAGENTE.md).

## Organização

| Pasta | Conteúdo |
|---|---|
| `src/knowledge/` | Contrato HTTP, conversa, respostas e fontes |
| `src/evaluation/` | Métricas, comparação ao vivo e linha do tempo dos agentes |
| `src/app/`, `src/design/` | Interface e identidade visual |
| `backend/rag/` | Ingestão, armazenamento (Chroma/Supabase), consulta, multiagente, telemetria e API |
| `backend/config/`, `backend/data/` | Configuração, catálogo, chunks curados e mapas importados |
| `backend/avaliacao/` | Perguntas e resultados de todas as avaliações (preservados) |
| `backend/scripts/` | Pipeline de ingestão (`01`–`07`), avaliação, experimentos e servidores |

Não vão para o Git: `backend/.env`, `.venv`, modelos (`backend/.cache`), índice (`backend/data/index`),
originais privados e logs de execução.
