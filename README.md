# FCTE Campus · RAG do Grupo 09

Assistente do campus Gama (UnB/FCTE): RAG com busca híbrida, reranker, multiagente e Gemini, usado pelo app Coleta FCTE.

**Documentação completa** (arquitetura, como o RAG funciona, multiagente, multimodal, MLflow, experimentos, execução e implantação): https://muniz2811.github.io/residencia-grupo-9/entrega-final/

```powershell
npm ci
python -m venv backend/.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env     # preencha GEMINI_API_KEY
npm run rag:prepare; npm run rag:index; npm run rag:check
npm run dev:rag    # API em http://127.0.0.1:8001
npm run dev        # site em http://127.0.0.1:5173
```

| Pasta | Conteúdo |
|---|---|
| `backend/` | O RAG (Python/FastAPI): ingestão, busca, multiagente, avaliação |
| `src/` | Site do assistente (React + Vite) |
| `api/` | Entrada da função Python do Vercel (precisa ficar na raiz) |
| `Dockerfile` · `vercel.json` · `*.command` | Deploys: Render, Vercel e Mac |
