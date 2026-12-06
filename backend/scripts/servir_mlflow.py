"""Sobe o servidor MLflow local (porta 5001).

Onde ficam os dados:
  - MLFLOW_BACKEND_STORE_URI no backend/.env (ex.: Postgres do Supabase): runs, métricas e
    traces vão para o schema `mlflow` desse banco, separado das tabelas do RAG
    (fcte_rag_*) e fora da API pública do Supabase (só `public` é exposto por padrão).
  - Sem a variável: SQLite em data/mlflow/mlflow.db (só neste computador).
  - Arquivos (JSONs anexados aos runs): MLFLOW_ARTIFACTS_DESTINATION=s3://<bucket> no Storage
    do Supabase (compartilhado; exige MLFLOW_S3_ENDPOINT_URL e as chaves S3 no .env),
    ou MLFLOW_ARTIFACTS_DIR, ou data/mlflow/artifacts (só neste computador).

Rodar com o ambiente do servidor:
  .venv-mlflow/Scripts/python scripts/servir_mlflow.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

RAIZ = Path(__file__).resolve().parents[1]
SCHEMA = 'mlflow'


def ler_env(caminho: Path) -> dict[str, str]:
    """Leitura mínima do .env (o ambiente do servidor não tem python-dotenv). Nunca imprime valores."""
    valores = {}
    if caminho.is_file():
        for linha in caminho.read_text(encoding='utf-8').splitlines():
            linha = linha.strip()
            if linha and not linha.startswith('#') and '=' in linha:
                chave, valor = linha.split('=', 1)
                valores[chave.strip()] = valor.strip().strip('"').strip("'")
    return {**valores, **os.environ}


def com_schema(uri: str) -> str:
    """Faz o MLflow criar e usar as tabelas no schema `mlflow` (search_path)."""
    separador = '&' if '?' in uri else '?'
    return f'{uri}{separador}options=-csearch_path%3D{SCHEMA}'


def preparar_postgres(uri: str) -> None:
    """Confere que a conexão cai no schema `mlflow`. Não cria nada: o schema e o usuário
    dedicado (mlflow_app, search_path = mlflow) são criados uma vez pelo SQL em https://muniz2811.github.io/residencia-grupo-9/entrega-final/referencia/ (seção do MLflow).
    O pooler do Supabase ignora `options=-csearch_path`, então quem garante o schema é o usuário."""
    import psycopg2
    with psycopg2.connect(uri) as conexao, conexao.cursor() as cursor:
        cursor.execute('select current_schema()')
        atual = cursor.fetchone()[0]
    if atual != SCHEMA:
        raise SystemExit(f'A conexão do MLFLOW_BACKEND_STORE_URI cai no schema "{atual}", não em "{SCHEMA}". '
                         'Use o usuário mlflow_app (search_path = mlflow); o MLflow não sobe para não criar tabelas fora dele.')


S3 = ('MLFLOW_S3_ENDPOINT_URL', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_DEFAULT_REGION')


def main() -> int:
    env = ler_env(RAIZ / '.env')
    dados = RAIZ / 'data/mlflow'
    destino_s3 = env.get('MLFLOW_ARTIFACTS_DESTINATION', '').strip()
    if destino_s3:
        # Storage do Supabase (compartilhado pelo time). As credenciais vêm do .env só para o servidor.
        faltando = [chave for chave in S3 if not env.get(chave)]
        if not destino_s3.startswith('s3://') or faltando:
            raise SystemExit(f'MLFLOW_ARTIFACTS_DESTINATION precisa ser s3://<bucket> e do .env faltam: {", ".join(faltando) or "nada"}')
        os.environ.update({chave: env[chave] for chave in S3})
        artefatos = destino_s3
    else:
        artefatos = Path(env.get('MLFLOW_ARTIFACTS_DIR') or dados / 'artifacts')
        artefatos.mkdir(parents=True, exist_ok=True)
    uri = env.get('MLFLOW_BACKEND_STORE_URI', '').strip()
    if uri.startswith(('postgresql://', 'postgres://')):
        uri = uri.replace('postgres://', 'postgresql://', 1)
        preparar_postgres(uri)
        # SQLAlchemy 2.1 usa o driver psycopg 3 em "postgresql://"; o instalado é o psycopg2.
        loja = com_schema(uri.replace('postgresql://', 'postgresql+psycopg2://', 1))
        destino = f'Postgres {urlsplit(uri).hostname} (schema {SCHEMA})'
    else:
        dados.mkdir(parents=True, exist_ok=True)
        loja = f'sqlite:///{(dados / "mlflow.db").as_posix()}'
        destino = 'SQLite local (data/mlflow/mlflow.db)'
    print(f'MLflow em http://127.0.0.1:5001 · metadados: {destino} · arquivos: {artefatos}', flush=True)
    os.environ.setdefault('MLFLOW_DISABLE_AGENT_HINT', '1')
    comando = [str(Path(sys.executable).with_name('mlflow.exe' if os.name == 'nt' else 'mlflow')), 'server',
               '--host', '127.0.0.1', '--port', '5001', '--workers', '1',
               '--backend-store-uri', loja, '--artifacts-destination', str(artefatos)]
    return subprocess.call(comando)


if __name__ == '__main__':
    sys.exit(main())
