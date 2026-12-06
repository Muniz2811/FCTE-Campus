"""O .env.ngrok gerado para o túnel leva a telemetria do backend/.env (Databricks), se houver."""
import sys
from pathlib import Path

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import servir_ngrok  # noqa: E402


def test_tunel_herda_databricks_do_env(tmp_path, monkeypatch):
    for nome in servir_ngrok.CAMPOS_BASE + servir_ngrok.CAMPOS_TELEMETRIA + ('RAG_API_TOKEN',):
        monkeypatch.delenv(nome, raising=False)
    base = tmp_path / '.env'
    base.write_text('GEMINI_API_KEY=chave-falsa\nMLFLOW_TRACKING_URI=databricks\n'
                    'DATABRICKS_HOST=https://exemplo.cloud.databricks.com\nDATABRICKS_TOKEN=dapi-falso\n', encoding='utf-8')
    arquivo = tmp_path / '.env.ngrok'
    servir_ngrok.preparar_configuracao('https://exemplo.ngrok-free.app', arquivo, base)
    gerado = dotenv_values(arquivo)
    assert gerado['MLFLOW_TRACKING_URI'] == 'databricks' and gerado['DATABRICKS_TOKEN'] == 'dapi-falso'
    assert gerado['RAG_API_ONLY'] == 'true' and 'RAG_TRACE_CONTEUDO' not in gerado   # só o que estava preenchido


def test_tunel_sem_telemetria_continua_igual(tmp_path, monkeypatch):
    for nome in servir_ngrok.CAMPOS_BASE + servir_ngrok.CAMPOS_TELEMETRIA + ('RAG_API_TOKEN',):
        monkeypatch.delenv(nome, raising=False)
    base = tmp_path / '.env'
    base.write_text('GEMINI_API_KEY=chave-falsa\n', encoding='utf-8')
    arquivo = tmp_path / '.env.ngrok'
    servir_ngrok.preparar_configuracao('https://exemplo.ngrok-free.app', arquivo, base)
    assert 'MLFLOW_TRACKING_URI' not in dotenv_values(arquivo)


def test_tunel_reaproveita_o_token_do_env(tmp_path, monkeypatch):
    for nome in servir_ngrok.CAMPOS_BASE + servir_ngrok.CAMPOS_TELEMETRIA + ('RAG_API_TOKEN',):
        monkeypatch.delenv(nome, raising=False)
    base = tmp_path / '.env'
    base.write_text('GEMINI_API_KEY=chave-falsa\nRAG_API_TOKEN=' + 't' * 40 + '\n', encoding='utf-8')
    arquivo = tmp_path / '.env.ngrok'
    servir_ngrok.preparar_configuracao('https://exemplo.ngrok-free.app', arquivo, base)
    assert dotenv_values(arquivo)['RAG_API_TOKEN'] == 't' * 40      # o mesmo que o Coleta já usa
