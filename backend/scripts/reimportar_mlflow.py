"""Reimporta para o MLflow todas as rodadas de avaliacao/resultados (os JSONs são a fonte da verdade).

Uso depois de trocar o banco do MLflow (ex.: SQLite -> Postgres do Supabase):
  MLFLOW_TRACKING_URI=http://127.0.0.1:5001 python scripts/reimportar_mlflow.py
Para o Databricks: MLFLOW_TRACKING_URI=databricks, DATABRICKS_HOST e DATABRICKS_TOKEN no backend/.env
(os experimentos ficam em /Shared ou em RAG_MLFLOW_PASTA):
  .venv/Scripts/python scripts/reimportar_mlflow.py

Cada pasta vira run(s) com a tag `rodada=<pasta>`; rodar de novo pula o que já existe.
  - metricas.json com `bracos`  -> run por braço, contagens conferidas (exportar_mlflow.py)
  - metricas.json do avaliador  -> métricas julgadas (hit@5, precisão, fundamentação...)
  - só execucoes.json do avaliador -> métricas técnicas (sucesso, latência, tokens)
  - experimento-busca-*         -> run por braço do experimento de recuperação
  - demais formatos             -> run com os arquivos anexados (sem métricas inventadas)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / 'scripts'))
os.environ.setdefault('MLFLOW_DISABLE_AGENT_HINT', '1')
from rag.telemetria import carregar_destino, nome_experimento  # noqa: E402
carregar_destino()   # MLFLOW_TRACKING_URI/DATABRICKS_* do backend/.env
os.environ.setdefault('MLFLOW_TRACKING_URI', 'http://127.0.0.1:5001')

import mlflow  # noqa: E402
from mlflow.tracking import MlflowClient  # noqa: E402

import avaliar_rag  # noqa: E402
import exportar_mlflow  # noqa: E402

RESULTADOS = RAIZ / 'avaliacao/resultados'
EXP_AVALIACAO, EXP_EXPERIMENTOS = nome_experimento('fcte-campus-avaliacao'), nome_experimento('fcte-campus-experimentos')


def ja_importada(cliente: MlflowClient, experimento: str, rodada: str) -> bool:
    exp = cliente.get_experiment_by_name(experimento)
    return bool(exp and cliente.search_runs([exp.experiment_id], filter_string=f"tags.rodada = '{rodada}'", max_results=1))


def ler(caminho: Path):
    return json.loads(caminho.read_text(encoding='utf-8'))


def experimento_busca(pasta: Path) -> None:
    dados = ler(pasta / 'resultados.json')
    mlflow.set_experiment(EXP_EXPERIMENTOS)
    with mlflow.start_run(run_name=pasta.name, tags={'rodada': pasta.name, 'tipo': 'experimento_busca', 'origem': 'reimportacao',
                                                      'indice': dados.get('indice', ''), 'relevancia': dados.get('relevancia', '')[:250]}):
        for nome, braco in dados['bracos'].items():
            with mlflow.start_run(run_name=nome, nested=True, tags={'rodada': pasta.name, 'braco': nome}):
                mlflow.log_metrics({k.replace('.', '_'): float(v) for k, v in braco['resumo'].items()})
                mlflow.log_dict(braco['linhas'], 'por_pergunta.json')
        mlflow.log_artifacts(str(pasta), artifact_path='rodada')


def so_arquivos(pasta: Path) -> None:
    mlflow.set_experiment(EXP_AVALIACAO)
    with mlflow.start_run(run_name=pasta.name, tags={'rodada': pasta.name, 'tipo': 'arquivo_historico', 'origem': 'reimportacao'}):
        mlflow.log_artifacts(str(pasta), artifact_path='rodada')


def importar(pasta: Path, cliente: MlflowClient) -> str:
    nome = pasta.name
    experimento = EXP_EXPERIMENTOS if nome.startswith('experimento-busca') else EXP_AVALIACAO
    if ja_importada(cliente, experimento, nome):
        return 'já estava'
    metricas = pasta / 'metricas.json'
    if nome.startswith('experimento-busca') and (pasta / 'resultados.json').is_file():
        experimento_busca(pasta)
        return 'experimento (run por braço)'
    if metricas.is_file() and 'bracos' in ler(metricas):
        run_id = exportar_mlflow.exportar(pasta, EXP_AVALIACAO)
        return 'comparação por braço, contagens ' + ('conferem' if exportar_mlflow.conferir(pasta, run_id) else 'DIVERGEM')
    if metricas.is_file():
        avaliar_rag.registrar_metricas_mlflow(pasta, ler(metricas))
        if (pasta / 'execucoes.json').is_file() and {'hashes_antes', 'execucoes'} <= ler(pasta / 'execucoes.json').keys():
            avaliar_rag.registrar_execucao_mlflow(pasta, ler(pasta / 'execucoes.json'))
        return 'julgada + execução'
    execucoes = pasta / 'execucoes.json'
    if execucoes.is_file() and {'hashes_antes', 'execucoes'} <= (registro := ler(execucoes)).keys():
        avaliar_rag.registrar_execucao_mlflow(pasta, registro)
        return 'execução (métricas técnicas)'
    so_arquivos(pasta)
    return 'só arquivos'


def main() -> int:
    mlflow.set_tracking_uri(os.environ['MLFLOW_TRACKING_URI'])
    cliente = MlflowClient()
    for pasta in sorted(p for p in RESULTADOS.iterdir() if p.is_dir()):
        try:
            print(f'{pasta.name:42s} {importar(pasta, cliente)}', flush=True)
        except Exception as erro:  # uma rodada com formato inesperado não impede as outras
            print(f'{pasta.name:42s} ERRO {type(erro).__name__}: {str(erro)[:120]}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
