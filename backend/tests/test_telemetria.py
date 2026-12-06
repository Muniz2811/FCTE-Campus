

def test_nome_do_experimento_no_databricks(monkeypatch):
    from rag.telemetria import nome_experimento
    monkeypatch.delenv('RAG_MLFLOW_PASTA', raising=False)
    monkeypatch.setenv('MLFLOW_TRACKING_URI', 'http://127.0.0.1:5001')
    assert nome_experimento('fcte-campus-rag') == 'fcte-campus-rag'          # servidor próprio: nome curto
    monkeypatch.setenv('MLFLOW_TRACKING_URI', 'databricks')
    assert nome_experimento('fcte-campus-rag') == '/Shared/fcte-campus-rag'  # Databricks exige caminho
    monkeypatch.setenv('RAG_MLFLOW_PASTA', '/Users/pessoa@exemplo.com/')
    assert nome_experimento('fcte-campus-avaliacao') == '/Users/pessoa@exemplo.com/fcte-campus-avaliacao'


def test_origem_da_pergunta_por_requisicao():
    from rag import telemetria
    token = telemetria.definir_origem('coleta-fcte')
    try:
        assert telemetria.origem_atual() == 'coleta-fcte'
    finally:
        telemetria._origem.reset(token)
    assert telemetria.origem_atual() == 'site'          # padrão: chat do site
