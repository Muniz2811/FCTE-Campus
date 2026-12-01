"""Exporta uma rodada de avaliação (avaliacao/resultados/<pasta>) para o MLflow.

Um run-pai por rodada e um run-filho por braço (llm, rag, multiagente...). Métricas com
numerador/denominador viram três valores (`x.valor`, `x.numerador`, `x.denominador`);
denominador zero fica fora (não aplicável). Os JSONs da rodada sobem como artefatos e
continuam sendo a fonte da verdade. No fim, confere se as contagens no MLflow batem
com o metricas.json.

Uso (ambiente do servidor, que tem o MLflow completo):
  .venv-mlflow/Scripts/python scripts/exportar_mlflow.py avaliacao/resultados/semana3-llm-rag-20261112-v1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import mlflow
from mlflow.tracking import MlflowClient

RAIZ = Path(__file__).resolve().parents[1]


def achatar(prefixo: str, valor, saida: dict[str, float]) -> None:
    if isinstance(valor, bool):
        saida[prefixo] = float(valor)
    elif isinstance(valor, (int, float)):
        saida[prefixo] = float(valor)
    elif isinstance(valor, dict):
        if {'numerador', 'denominador'} <= valor.keys() and not valor['denominador']:
            return  # não aplicável: não vira zero
        for chave, filho in valor.items():
            achatar(f'{prefixo}.{chave}' if prefixo else chave, filho, saida)


def sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def exportar(pasta: Path, experimento: str) -> str:
    metricas = json.loads((pasta / 'metricas.json').read_text(encoding='utf-8'))
    mlflow.set_experiment(experimento)
    rodada = pasta.name
    tags = {'rodada': rodada, 'origem': 'importacao_historica', 'avaliador': metricas.get('avaliador', '')[:250]}
    for nome in ('gabarito.json', 'configuracao.json'):
        if (pasta / nome).is_file():
            tags[f'sha256.{nome}'] = sha(pasta / nome)
    with mlflow.start_run(run_name=rodada, tags=tags) as pai:
        mlflow.log_param('configuracao_preservada', metricas.get('configuracao_preservada'))
        mlflow.log_artifacts(str(pasta), artifact_path='rodada')
        for braco, valores in metricas['bracos'].items():
            with mlflow.start_run(run_name=f'{rodada} · {braco}', nested=True, tags={**tags, 'braco': braco}):
                plano: dict[str, float] = {}
                achatar('', valores, plano)
                for teste, por_braco in metricas.get('testes', {}).items():
                    if braco in por_braco:
                        achatar(f'teste.{teste}', por_braco[braco], plano)
                mlflow.log_metrics({k.replace(' ', '_'): v for k, v in plano.items()})
                perguntas = [p for p in metricas.get('perguntas', []) if p.get('braco') == braco]
                mlflow.log_dict(perguntas, 'perguntas.json')
        return pai.info.run_id


def conferir(pasta: Path, run_id: str) -> bool:
    """As contagens que o projeto já usava precisam reaparecer iguais no MLflow."""
    metricas = json.loads((pasta / 'metricas.json').read_text(encoding='utf-8'))
    cliente = MlflowClient()
    filhos = cliente.search_runs([cliente.get_run(run_id).info.experiment_id],
                                 filter_string=f"tags.mlflow.parentRunId = '{run_id}'")
    ok = True
    for run in filhos:
        braco = run.data.tags['braco']
        esperado: dict[str, float] = {}
        achatar('', metricas['bracos'][braco], esperado)
        for chave, valor in esperado.items():
            if not chave.endswith(('numerador', 'denominador')):
                continue
            obtido = run.data.metrics.get(chave)
            if obtido != valor:
                ok = False
                print(f'  DIVERGE {braco} {chave}: json={valor} mlflow={obtido}')
        print(f'  {braco}: {sum(1 for c in esperado if c.endswith(("numerador", "denominador")))} contagens conferidas')
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('pasta', type=Path)
    parser.add_argument('--experimento', default='fcte-campus-avaliacao')
    args = parser.parse_args()
    pasta = args.pasta if args.pasta.is_absolute() else RAIZ / args.pasta
    mlflow.set_tracking_uri(os.environ.get('MLFLOW_TRACKING_URI', 'http://127.0.0.1:5001'))
    run_id = exportar(pasta, args.experimento)
    print(f'run {run_id} ({pasta.name})')
    return 0 if conferir(pasta, run_id) else 1


if __name__ == '__main__':
    sys.exit(main())
