"""
Batimento (alto e baixo) e luz ambiente do ESP32 (escuro de dia, acesa de madrugada) no sinais.leitura: campos opcionais,
faixa plausivel, debounce por condicao, independencia entre condicoes e dispositivos, hora local da ingestao, contrato dos
alertas e nenhum valor de sinal vital em log.
"""
from datetime import datetime, timedelta, timezone

import pytest

from analise import const as const_analise, nucleo
from comum import const as const_comum, contratos

NORMAL = 36.4187
ALTO = 187          # valores "esquisitos": se aparecerem num log, o teste acha
BAIXO = 34
REPOUSO = 72


def utc(dia_hora_local: tuple[int, int], minuto: int = 0) -> datetime:
    """Instante UTC de uma hora LOCAL (UTC-3) em 14/10/2026: (dia, hora)."""
    dia, hora = dia_hora_local
    return datetime(2026, 10, dia, hora, minuto, tzinfo=timezone.utc) - timedelta(hours=const_analise.FUSO_LOCAL_HORAS)


def leitura(instante: datetime, seq: int, device="bridge-dev", user_id=1, temperatura=NORMAL, **extra) -> nucleo.Leitura:
    p = {"schemaVersion": const_comum.SCHEMA_VERSION_WOKWI, "eventType": "sinais.leitura", "deviceId": device,
         "entityId": "idoso-sim", "eventTimeMs": seq * 3000, "sequence": seq, "temperaturaCorporalC": temperatura, **extra}
    return nucleo.Leitura(instante, user_id, device, "wokwi", p, const_comum.SCHEMA_VERSION_WOKWI)


def serie(inicio: datetime, valores: list, campo: str, **extra) -> list[nucleo.Leitura]:
    return [leitura(inicio + timedelta(seconds=3 * i), i + 1, **{campo: v}, **extra) for i, v in enumerate(valores)]


def tipos(d) -> list[str]:
    return [a.tipo for a in d.alertas]


@pytest.fixture
def estado():
    return nucleo.novo_estado()


DIA = utc((14, 14))           # 14h local
NOITE = utc((14, 20))         # 20h local: nem dia nem madrugada
MADRUGADA = utc((15, 2))      # 2h local


# ------------------------------------------------------------------ batimento
class TestBatimento:
    def test_sem_o_campo_nada_muda(self, estado):
        d = nucleo.processar_lote(estado, [leitura(DIA + timedelta(seconds=3 * i), i + 1) for i in range(5)])
        assert d.alertas == [] and d.descartes == []

    def test_alto_depois_do_debounce(self, estado):
        d1 = nucleo.processar_leitura(estado, leitura(DIA, 1, batimentoBpm=ALTO))
        assert d1.alertas == []
        (alerta,) = nucleo.processar_leitura(estado, leitura(DIA + timedelta(seconds=3), 2, batimentoBpm=ALTO)).alertas
        assert alerta.tipo == "batimento_alto" and alerta.dados["tipo"] == "alerta_batimento_alto"
        assert alerta.dados["limiarBpm"] == const_analise.BATIMENTO_LIMIAR_ALTO_BPM and alerta.dados["batimentoBpm"] == ALTO
        assert alerta.dados["sequence"] == 2 and alerta.como_linha()["mensagem"] == "Batimento acima do limite"
        assert contratos.validar("alerta-batimento", alerta.dados) == []

    def test_baixo_depois_do_debounce(self, estado):
        d = nucleo.processar_lote(estado, serie(DIA, [BAIXO, BAIXO], "batimentoBpm"))
        (alerta,) = d.alertas
        assert alerta.tipo == "batimento_baixo" and alerta.dados["limiarBpm"] == const_analise.BATIMENTO_LIMIAR_BAIXO_BPM
        assert contratos.validar("alerta-batimento", alerta.dados) == []

    @pytest.mark.parametrize("bpm", [const_analise.BATIMENTO_LIMIAR_ALTO_BPM, const_analise.BATIMENTO_LIMIAR_BAIXO_BPM, REPOUSO])
    def test_no_limiar_ou_em_repouso_nao_alerta(self, estado, bpm):
        assert nucleo.processar_lote(estado, serie(DIA, [bpm] * 6, "batimentoBpm")).alertas == []

    def test_um_so_alerta_enquanto_durar_e_rearma_depois_de_duas_normais(self, estado):
        valores = [ALTO, ALTO, ALTO, ALTO, REPOUSO, ALTO, ALTO, REPOUSO, REPOUSO, ALTO, ALTO]
        assert tipos(nucleo.processar_lote(estado, serie(DIA, valores, "batimentoBpm"))) == ["batimento_alto", "batimento_alto"]

    def test_alto_e_baixo_sao_condicoes_separadas(self, estado):
        valores = [ALTO, ALTO, BAIXO, BAIXO]
        assert tipos(nucleo.processar_lote(estado, serie(DIA, valores, "batimentoBpm"))) == ["batimento_alto", "batimento_baixo"]

    def test_independente_da_temperatura_corporal(self, estado):
        itens = [leitura(DIA + timedelta(seconds=3 * i), i + 1, temperatura=38.7319, batimentoBpm=ALTO) for i in range(2)]
        assert sorted(tipos(nucleo.processar_lote(estado, itens))) == ["batimento_alto", "temperatura_corporal_alta"]

    def test_campo_ausente_no_meio_nao_zera_a_contagem(self, estado):
        itens = [leitura(DIA, 1, batimentoBpm=ALTO), leitura(DIA + timedelta(seconds=3), 2),
                 leitura(DIA + timedelta(seconds=6), 3, batimentoBpm=ALTO)]
        assert tipos(nucleo.processar_lote(estado, itens)) == ["batimento_alto"]

    @pytest.mark.parametrize("bpm", [const_analise.BATIMENTO_MIN_BPM - 1, const_analise.BATIMENTO_MAX_BPM + 1])
    def test_fora_da_faixa_plausivel_descarta_o_evento(self, estado, bpm):
        d = nucleo.processar_leitura(estado, leitura(DIA, 1, batimentoBpm=bpm))
        assert [x.motivo for x in d.descartes] == [nucleo.DESCARTE_SEMANTICA] and d.alertas == []

    def test_tipo_errado_e_estrutura_invalida(self, estado):
        d = nucleo.processar_leitura(estado, leitura(DIA, 1, batimentoBpm="72"))
        assert [x.motivo for x in d.descartes] == [nucleo.DESCARTE_ESTRUTURA]

    def test_reinicio_do_firmware_esquece_o_alerta(self, estado):
        antes = serie(DIA, [ALTO, ALTO], "batimentoBpm")
        for item in antes:
            item.payload["eventTimeMs"] += 600_000                                   # 10 min depois de ligar
        assert tipos(nucleo.processar_lote(estado, antes)) == ["batimento_alto"]
        depois = DIA + timedelta(minutes=5)
        reinicio = [leitura(depois + timedelta(seconds=3 * i), i + 1, batimentoBpm=ALTO) for i in range(2)]   # millis() recomeca
        assert tipos(nucleo.processar_lote(estado, reinicio)) == ["batimento_alto"]


# ------------------------------------------------------------------ luz ambiente do ESP32
class TestLuzAmbiente:
    def test_sem_o_campo_nada_muda(self, estado):
        assert nucleo.processar_lote(estado, [leitura(DIA + timedelta(seconds=3 * i), i + 1) for i in range(5)]).alertas == []

    def test_escuro_de_dia(self, estado):
        (alerta,) = nucleo.processar_lote(estado, serie(DIA, [12.5, 12.5], "luminosidadeLux")).alertas
        assert alerta.tipo == "ambiente_escuro" and alerta.dados["horaLocal"] == 14
        assert alerta.dados["limiarLux"] == const_analise.LUX_LIMIAR_ESCURO
        assert contratos.validar("alerta-luz-ambiente", alerta.dados) == []

    def test_acesa_de_madrugada(self, estado):
        (alerta,) = nucleo.processar_lote(estado, serie(MADRUGADA, [300.0, 300.0], "luminosidadeLux")).alertas
        assert alerta.tipo == "luz_acesa_de_madrugada" and alerta.dados["horaLocal"] == 2
        assert alerta.como_linha()["mensagem"] == "Luz acesa de madrugada (sensor do ESP32)"
        assert contratos.validar("alerta-luz-ambiente", alerta.dados) == []

    @pytest.mark.parametrize("instante,lux", [(DIA, 300.0), (NOITE, 0.0), (NOITE, 300.0), (MADRUGADA, 10.0),
                                              (DIA, const_analise.LUX_LIMIAR_ESCURO),
                                              (MADRUGADA, const_analise.LUX_LIMIAR_ACESO)])
    def test_sem_alerta_fora_das_condicoes(self, estado, instante, lux):
        assert nucleo.processar_lote(estado, serie(instante, [lux] * 4, "luminosidadeLux")).alertas == []

    @pytest.mark.parametrize("hora,escuro_alerta", [(7, False), (8, True), (17, True), (18, False)])
    def test_bordas_do_dia(self, estado, hora, escuro_alerta):
        d = nucleo.processar_lote(estado, serie(utc((14, hora), 58), [5.0, 5.0], "luminosidadeLux"))
        assert tipos(d) == (["ambiente_escuro"] if escuro_alerta else [])

    @pytest.mark.parametrize("dia_hora,aceso_alerta", [((14, 22), False), ((14, 23), True), ((15, 5), True), ((15, 6), False)])
    def test_bordas_da_madrugada(self, estado, dia_hora, aceso_alerta):
        d = nucleo.processar_lote(estado, serie(utc(dia_hora, 0), [500.0, 500.0], "luminosidadeLux"))
        assert tipos(d) == (["luz_acesa_de_madrugada"] if aceso_alerta else [])

    def test_a_hora_e_a_da_ingestao_e_nao_a_do_firmware(self, estado):
        itens = serie(DIA, [5.0, 5.0], "luminosidadeLux")
        for item in itens:
            item.payload["eventTimeMs"] = 2 * 3600 * 1000 + item.payload["sequence"]   # "2h" desde que ligou: nao importa
        assert tipos(nucleo.processar_lote(estado, itens)) == ["ambiente_escuro"]

    def test_um_so_alerta_e_rearme(self, estado):
        valores = [5.0, 5.0, 5.0, 300.0, 5.0, 5.0, 300.0, 300.0, 5.0, 5.0]
        assert tipos(nucleo.processar_lote(estado, serie(DIA, valores, "luminosidadeLux"))) == ["ambiente_escuro"] * 2

    def test_dispositivos_em_lugares_diferentes_sao_independentes(self, estado):
        itens = []
        for i in range(2):
            t = DIA + timedelta(seconds=3 * i)
            itens += [leitura(t, i + 1, device="esp32-quarto", luminosidadeLux=5.0),
                      leitura(t, i + 1, device="esp32-sala", luminosidadeLux=400.0)]
        (alerta,) = nucleo.processar_lote(estado, itens).alertas
        assert alerta.device_id == "esp32-quarto"

    def test_luz_negativa_descarta_o_evento(self, estado):
        d = nucleo.processar_leitura(estado, leitura(DIA, 1, luminosidadeLux=-1.0))
        assert [x.motivo for x in d.descartes] == [nucleo.DESCARTE_SEMANTICA]

    def test_luz_e_batimento_no_mesmo_evento(self, estado):
        itens = [leitura(DIA + timedelta(seconds=3 * i), i + 1, batimentoBpm=BAIXO, luminosidadeLux=5.0) for i in range(2)]
        assert sorted(tipos(nucleo.processar_lote(estado, itens))) == ["ambiente_escuro", "batimento_baixo"]


# ------------------------------------------------------------------ nenhum valor em log
class TestSemValorEmLog:
    def test_alertas_e_descartes_nao_imprimem_o_batimento(self, capsys, estado):
        itens = serie(DIA, [ALTO, ALTO, BAIXO, BAIXO], "batimentoBpm")
        itens.append(leitura(DIA + timedelta(seconds=30), 9, batimentoBpm=250))
        nucleo.processar_lote(estado, itens)
        saida = capsys.readouterr()
        texto = saida.out + saida.err
        assert "alerta emitido" in texto and "faixa plausivel" in texto
        for n in (str(ALTO), str(BAIXO), "250"):
            assert n not in texto
