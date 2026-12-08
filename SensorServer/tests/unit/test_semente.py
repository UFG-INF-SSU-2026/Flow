"""Semente de demonstracao (flow_db/semente.py): o gerador, as margens de tempo, o formato e o isolamento, sem banco real
(o banco falso recebe o que o gerador produz). A parte contra o PostgreSQL esta em tests/banco/test_semente.py."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from analise import const as c_analise
from borda import const as c_borda
from flow_db import semente
from flow_db.fake import BancoFalso
from flow_db.repo import inicio_do_bucket

AGORA = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
DEMO = 9
PARAMS = dict(user_id=DEMO, device_wokwi="esp32-demo", device_app="celular-demo", agora=AGORA,
              passo_denso_s=600, passo_esparso_s=3600)


@pytest.fixture(scope="module")
def s():
    return semente.gerar(**PARAMS)


def test_determinismo_mesmos_parametros_mesmos_dados(s):
    outra = semente.gerar(**PARAMS)
    assert (outra.leituras, outra.alertas, outra.confirmacoes, outra.episodios) == (s.leituras, s.alertas, s.confirmacoes, s.episodios)


def test_a_aleatoriedade_depende_da_semente_e_do_usuario(s):
    assert semente.gerar(**{**PARAMS, "semente": 7}).leituras != s.leituras
    assert semente.gerar(**{**PARAMS, "user_id": 10}).leituras[0]["payload"] != s.leituras[0]["payload"]


def test_grava_so_no_usuario_de_demonstracao_e_rotula(s):
    assert {l["user_id"] for l in s.leituras} == {DEMO}
    assert all(x["user_id"] == DEMO for x in s.alertas + s.confirmacoes + s.episodios)
    assert {l["conta_id"] for l in s.leituras} == {semente.MARCADOR}
    assert all(x["dados"]["sintetico"] is True for x in s.alertas + s.confirmacoes + s.episodios)


def test_dispositivos_sao_os_informados(s):
    assert {(l["fonte"], l["device_id"]) for l in s.leituras} == {("wokwi", "esp32-demo"), ("app", "celular-demo")}


def test_margens_de_tempo(s):
    fim = max(l["instante_ingestao"] for l in s.leituras)
    assert fim <= AGORA - timedelta(minutes=5)                    # fora da releitura de ~30 s da analise
    for e in s.episodios:
        assert e["aberto_em"] <= AGORA - timedelta(hours=1)       # fora da restauracao da ultima hora
    for registro, campo in [(x, "instante") for x in s.alertas + s.confirmacoes] + [(e, "aberto_em") for e in s.episodios]:
        assert AGORA - registro[campo] < timedelta(days=85)       # a limpeza horaria da borda e os resumos agem aos 90
        assert registro[campo] <= AGORA
    assert min(l["instante_ingestao"] for l in s.leituras) >= AGORA - timedelta(days=85)


def test_nenhum_episodio_aberto_e_ha_resultados_variados(s):
    assert s.episodios and all(e["estado"] == "encerrado" and e["encerrado_em"] and e["motivo_encerramento"] for e in s.episodios)
    assert {e["motivo_encerramento"] for e in s.episodios} == {"CONFIRMADO", "EXPIRADO"}
    assert {e["tipo"] for e in s.episodios} == {semente.MOTIVO_A, semente.MOTIVO_B}
    ids = {e["episodio_id"] for e in s.episodios}
    assert {x["episodio_id"] for x in s.confirmacoes} == ids
    for e in s.episodios:
        tipos = [x["tipo"] for x in s.confirmacoes if x["episodio_id"] == e["episodio_id"]]
        assert tipos[0] == "episodio.aberto" and tipos[-1] == "episodio.encerrado"
        assert ("confirmacao.resposta" in tipos) == (e["motivo_encerramento"] == "CONFIRMADO")


def test_alertas_de_todos_os_tipos_e_das_regras(s):
    # Na coluna `tipo`, sem o prefixo "alerta_" (como a analise grava); com ele, so em `dados`.
    assert {a["tipo"] for a in s.alertas} == {"temperatura_corporal_alta", "luz_inadequada", "imobilidade", "batimento_alto",
                                              "batimento_baixo", "ambiente_escuro", "luz_acesa_de_madrugada"}
    for a in s.alertas:
        assert a["mensagem"] == a["dados"]["mensagem"] and a["schema_version"] == semente.SCHEMA_VERSION
        assert a["dados"]["tipo"] == "alerta_" + a["tipo"]
    febre = [a for a in s.alertas if a["tipo"] == "temperatura_corporal_alta"]
    assert len(febre) == len(semente.FEBRES)
    assert all(a["dados"]["temperaturaCorporalC"] >= c_analise.TEMPERATURA_CORPORAL_LIMIAR_C for a in febre)
    assert all(a["mensagem"] == "Temperatura corporal acima do limite" for a in febre)    # frase sem numero


@pytest.mark.parametrize("passos", [(600, 3600), (semente.PASSO_DENSO_S, semente.PASSO_ESPARSO_S)])
def test_os_alertas_dos_sinais_sao_os_que_a_analise_daria(passos):
    """Os sinais.leitura da semente passam pela analise de verdade: os alertas de temperatura corporal, batimento e luz do
    ESP32 que ela emite sao exatamente os que a semente gravou (mesmo tipo, mesmo instante, mesmos dados)."""
    from analise import nucleo
    from comum import const as c_comum
    gerada = semente.gerar(**{**PARAMS, "passo_denso_s": passos[0], "passo_esparso_s": passos[1]})
    sinais = [nucleo.Leitura(l["instante_ingestao"], l["user_id"], l["device_id"], "wokwi",
                             {k: v for k, v in l["payload"].items() if k not in ("user_id", "source")}, c_comum.SCHEMA_VERSION_WOKWI)
              for l in gerada.leituras if l["tipo_evento"] == "sinais.leitura"]
    decisoes = nucleo.processar_lote(nucleo.novo_estado(), sinais)
    assert decisoes.descartes == []
    da_analise = sorted((a.instante, a.tipo, a.dados["sequence"]) for a in decisoes.alertas)
    da_semente = sorted((a["instante"], a["tipo"], a["dados"]["sequence"]) for a in gerada.alertas
                        if a["tipo"] not in ("imobilidade", "luz_inadequada"))
    assert da_analise == da_semente
    assert {tipo for _, tipo, _ in da_analise} == {"temperatura_corporal_alta", "batimento_alto", "batimento_baixo",
                                                   "ambiente_escuro", "luz_acesa_de_madrugada"}


def test_formato_dos_dispositivos(s):
    tipos = {(l["fonte"], l["tipo_evento"]) for l in s.leituras}
    assert {("wokwi", "imobilidade.leitura"), ("wokwi", "sinais.leitura"), ("app", "leitura_ambiente")} <= tipos
    for l in s.leituras:
        p = l["payload"]
        if l["tipo_evento"] == "sinais.leitura":
            assert isinstance(p["temperaturaCorporalC"], float) and c_analise.TEMPERATURA_CORPORAL_MIN_C <= p["temperaturaCorporalC"] <= c_analise.TEMPERATURA_CORPORAL_MAX_C
            assert not {"value", "unit", "state"} & set(p)
            assert isinstance(p["batimentoBpm"], int) and 40 <= p["batimentoBpm"] <= 130          # a faixa do firmware
            assert isinstance(p["luminosidadeLux"], float) and p["luminosidadeLux"] >= 0
        elif l["tipo_evento"] == "imobilidade.leitura":
            assert isinstance(p["value"], float) and (p["value"] == -1.0 or 0 <= p["value"] <= c_analise.ACEL_MAX_PLAUSIVEL)
            assert p["eventType"] == "imobilidade.leitura" and p["deviceId"] == l["device_id"]
        elif l["fonte"] == "app":
            assert p["acelerometro"]["magnitude"] >= c_analise.GRAVIDADE and p["leitura_ambiente"]["luminosidade"] >= 0
    assert any(l["payload"].get("value") == -1.0 for l in s.leituras if l["fonte"] == "wokwi")   # o sentinela tambem existe


def test_nenhuma_localizacao_nem_no_banco_falso(s):
    banco = BancoFalso()
    semente.gravar(banco, s)
    assert len(banco.tabelas["leituras"]) == len(s.leituras)
    assert "localizacao" not in json.dumps(banco.tabelas, default=str)


def test_os_quatro_periodos_do_cuidador_tem_dados(s):
    banco = BancoFalso()
    semente.gravar(banco, s)
    for nome, p in c_borda.PERIODOS_RESUMO_CUIDADOR.items():
        bucket = p["bucket_s"]
        fim = inicio_do_bucket(AGORA, bucket) + timedelta(seconds=bucket)
        serie = banco.serie_agregada(DEMO, fim - timedelta(days=p["dias"]), fim, bucket)
        assert serie, nome
        assert {x["fonte"] for x in serie} == {"wokwi", "app"}, nome


def test_numeros_repetidos_batem_com_a_analise_e_a_borda():
    assert semente.GRAVIDADE == c_analise.GRAVIDADE
    assert semente.LIMIAR_TEMPERATURA_C == c_analise.TEMPERATURA_CORPORAL_LIMIAR_C
    assert semente.LEITURAS_TEMPERATURA_PARA_ALERTA == c_analise.LEITURAS_SINAIS_PARA_ALERTA
    assert semente.LEITURAS_TEMPERATURA_PARA_REARMAR == c_analise.LEITURAS_SINAIS_PARA_REARMAR
    assert (semente.LIMIAR_BATIMENTO_ALTO_BPM, semente.LIMIAR_BATIMENTO_BAIXO_BPM) == (
        c_analise.BATIMENTO_LIMIAR_ALTO_BPM, c_analise.BATIMENTO_LIMIAR_BAIXO_BPM)
    assert (semente.LUX_LIMIAR_ESCURO, semente.LUX_LIMIAR_ACESO) == (c_analise.LUX_LIMIAR_ESCURO, c_analise.LUX_LIMIAR_ACESO)
    assert (semente.HORA_INICIO_DIA, semente.HORA_FIM_DIA) == (c_analise.HORA_INICIO_DIA, c_analise.HORA_FIM_DIA)
    assert (semente.HORA_INICIO_MADRUGADA, semente.HORA_FIM_MADRUGADA) == (
        c_analise.HORA_INICIO_MADRUGADA, c_analise.HORA_FIM_MADRUGADA)
    assert semente.FUSO_LOCAL.utcoffset(None) == timedelta(hours=c_analise.FUSO_LOCAL_HORAS)
    assert semente.CCT_LIMIAR_FRIO == c_analise.CCT_LIMIAR_FRIO
    assert semente.LEITURAS_LUZ_PARA_ALERTA == c_analise.LEITURAS_CONSECUTIVAS_PARA_ALERTA
    assert (semente.HORA_INICIO_NOITE, semente.HORA_FIM_NOITE) == (c_analise.HORA_INICIO_NOITE, c_analise.HORA_FIM_NOITE)
    from comum import const as c_comum
    assert semente.TIMEOUT_CONFIRMACAO_S == c_comum.TIMEOUT_CONFIRMACAO_S and semente.MARGEM_SERVIDOR_S == c_comum.MARGEM_SERVIDOR_S
    assert semente.SCHEMA_VERSION == c_comum.SCHEMA_VERSION_WOKWI == c_comum.SCHEMA_VERSION_MENSAGEM
    assert semente.IDADE_MAXIMA < timedelta(days=c_borda.RETENCAO_HISTORICO_DIAS)
    assert semente.DIAS_DENSOS == 14                   # a retencao do bruto (migracao 0002)


@pytest.mark.parametrize("mudanca", [{"user_id": 0}, {"device_app": "esp32-demo"}, {"device_wokwi": ""}, {"passo_denso_s": 0}])
def test_recusa_parametros_invalidos(mudanca):
    with pytest.raises(ValueError):
        semente.gerar(**{**PARAMS, **mudanca})


def test_nada_dispara_a_semente_sozinho():
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for pasta in ("scripts", "borda", "analise", "comum"):
        for dentro, _, arquivos in os.walk(os.path.join(raiz, pasta)):
            for nome in arquivos:
                if nome.endswith((".py", ".sh", ".ps1")):
                    with open(os.path.join(dentro, nome), encoding="utf-8") as f:
                        assert "semente" not in f.read().lower(), os.path.join(dentro, nome)
    with open(os.path.join(raiz, "flow_db", "migracoes.py"), encoding="utf-8") as f:
        assert "semente" not in f.read().lower()
