"""Citações e protocolo Gemini com HTTP falso; não usa chave real nem rede."""
import json
import httpx
import pytest

from rag.consulta.geracao import GeradorGemini, FalhaGeracao, resolver_resposta

TRECHOS = [{'chunk_id': 'c_exemplo', 'source_id': 'EX-001', 'titulo': 'Fonte de exemplo',
            'texto': 'A biblioteca tem mesas para estudo.', 'url': 'https://exemplo.invalid',
            'secoes': ['Biblioteca'], 'versao': 'exemplo-v1', 'data_revisao': '2026-11-11',
            'validade': 'desconhecida', 'distancia': .1}]
CONFIG = {'modelo': 'gemini-exemplo', 'temperatura': .1, 'timeout_s': 10, 'max_output_tokens': 100}


def test_resolve_citacoes_ate_trecho_fonte_e_versao():
    result = resolver_resposta({'status': 'answered', 'message': '', 'claims': [
        {'text': 'A biblioteca tem mesas para estudo.', 'chunk_ids': ['c_exemplo']}]}, TRECHOS)
    assert result['answer'] == 'A biblioteca tem mesas para estudo. [1]'
    assert result['sources'][0]['id'] == 'c_exemplo'
    assert result['sources'][0]['version'] == 'exemplo-v1'
    assert result['claims'][0]['sourceIds'] == ['c_exemplo']


@pytest.mark.parametrize('ids', [[], ['c_inventado']])
def test_rejeita_afirmacao_sem_evidencia_recuperada(ids):
    with pytest.raises(FalhaGeracao):
        resolver_resposta({'status': 'answered', 'message': '', 'claims': [{'text': 'Afirmacao.', 'chunk_ids': ids}]}, TRECHOS)


def test_ausencia_nao_fabrica_citacoes():
    result = resolver_resposta({'status': 'insufficient', 'claims': [], 'message': 'Não há informação de ocupação atual na base.'}, TRECHOS)
    assert result['status'] == 'insufficient'
    assert result['sources'] == []


def test_api_key_fica_no_cabecalho_e_nao_na_url_e_json_e_validado():
    def responder(request):
        assert request.headers['x-goog-api-key'] == 'chave-de-exemplo'
        assert 'chave-de-exemplo' not in str(request.url)
        payload = json.loads(request.content)
        assert payload['generationConfig']['responseMimeType'] == 'application/json'
        text = json.dumps({'status': 'insufficient', 'claims': [], 'message': 'Sem dados.'})
        return httpx.Response(200, json={'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': text}]}}]})
    gerador = GeradorGemini(CONFIG, 'chave-de-exemplo', transport=httpx.MockTransport(responder))
    assert gerador.gerar('Ocupação agora?', TRECHOS)['status'] == 'insufficient'
    gerador.close()


def test_quota_e_erro_seguro_sem_expor_resposta_do_provedor():
    gerador = GeradorGemini(CONFIG, 'chave-de-exemplo', transport=httpx.MockTransport(
        lambda _: httpx.Response(429, json={'error': {'message': 'conteudo externo'}})))
    with pytest.raises(FalhaGeracao) as exc:
        gerador.gerar('Pergunta', TRECHOS)
    assert exc.value.status == 429
    assert 'conteudo externo' not in str(exc.value)
    gerador.close()


def test_sobrecarga_503_tenta_de_novo_e_cota_nao(monkeypatch):
    """Gemini 503 ("high demand") passa em segundos: repete até 2 vezes. 429 (cota) falha na hora."""
    import rag.consulta.geracao as geracao
    monkeypatch.setattr(geracao.time, 'sleep', lambda _s: None)
    ok = json.dumps({'status': 'insufficient', 'claims': [], 'message': 'Sem dados.'})
    chamadas = []

    def responder(_request):
        chamadas.append(1)
        if len(chamadas) < 3:
            return httpx.Response(503, json={'error': {'message': 'high demand'}})
        return httpx.Response(200, json={'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': ok}]}}]})
    gerador = GeradorGemini(CONFIG, 'chave-de-exemplo', transport=httpx.MockTransport(responder))
    assert gerador.gerar('Pergunta', TRECHOS)['status'] == 'insufficient' and len(chamadas) == 3
    gerador.close()

    sempre = []
    gerador = GeradorGemini(CONFIG, 'chave-de-exemplo', transport=httpx.MockTransport(
        lambda _r: sempre.append(1) or httpx.Response(503, json={})))
    with pytest.raises(FalhaGeracao):
        gerador.gerar('Pergunta', TRECHOS)
    assert len(sempre) == 3   # 1 + 2 novas tentativas, nunca em laço
    gerador.close()


def test_chamada_pendurada_e_repetida_em_vez_de_esperar_o_timeout_inteiro():
    """Gemini às vezes não responde; uma nova tentativa costuma voltar em segundos. No máximo 2 novas."""
    ok = json.dumps({'status': 'insufficient', 'claims': [], 'message': 'Sem dados.'})
    chamadas = []

    def responder(request):
        chamadas.append(request.extensions['timeout']['read'])
        if len(chamadas) == 1:
            raise httpx.ReadTimeout('sem resposta', request=request)
        return httpx.Response(200, json={'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': ok}]}}]})
    gerador = GeradorGemini({**CONFIG, 'timeout_s': 60}, 'chave-de-exemplo', transport=httpx.MockTransport(responder))
    assert gerador.gerar('Pergunta', TRECHOS)['status'] == 'insufficient'
    assert len(chamadas) == 2 and chamadas[0] <= 25   # cada tentativa tem teto próprio
    gerador.close()

    sempre = []
    def travar(request):
        sempre.append(1)
        raise httpx.ReadTimeout('sem resposta', request=request)
    gerador = GeradorGemini({**CONFIG, 'timeout_s': 60}, 'chave-de-exemplo', transport=httpx.MockTransport(travar))
    with pytest.raises(FalhaGeracao) as exc:
        gerador.gerar('Pergunta', TRECHOS)
    assert exc.value.status == 504 and len(sempre) == 3   # 1 + 2 novas tentativas, nunca em laço
    gerador.close()


def test_chamada_lenta_ganha_copia_e_vale_a_primeira_que_responder():
    """Fila do Gemini: se a primeira não volta logo, uma cópia é disparada e a mais rápida vence."""
    import threading
    import time as tempo
    from rag.consulta.geracao import chamar_gemini
    ok = json.dumps({'status': 'insufficient', 'claims': [], 'message': 'Sem dados.'})
    chamadas, trava = [], threading.Lock()

    def responder(_request):
        with trava:
            chamadas.append(1)
            ordem = len(chamadas)
        if ordem == 1:
            tempo.sleep(0.6)   # a primeira "fica na fila"
            return httpx.Response(200, json={'marca': 'lenta'})
        return httpx.Response(200, json={'marca': 'rapida', 'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': ok}]}}]})
    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        inicio = tempo.perf_counter()
        r = chamar_gemini(cliente, 'gemini-exemplo', 'chave', {}, 10, duplicar_s=0.1)
        assert r.json()['marca'] == 'rapida' and tempo.perf_counter() - inicio < 0.5 and len(chamadas) == 2
    # Resposta rápida: nenhuma cópia.
    rapidas = []
    with httpx.Client(transport=httpx.MockTransport(lambda _r: rapidas.append(1) or httpx.Response(200, json={}))) as cliente:
        chamar_gemini(cliente, 'gemini-exemplo', 'chave', {}, 10, duplicar_s=1)
    assert len(rapidas) == 1
