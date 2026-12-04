"""Resumo do cuidador sem HTTP: limites dos buckets, lista fechada de periodos, escolha da fonte de atividade e lacunas."""
from datetime import datetime, timedelta, timezone

import pytest

from borda import const as const_borda
from borda import server
from flow_db import buckets
from flow_db.fake import BancoFalso

AGORA = datetime(2026, 11, 20, 15, 30, 0, tzinfo=timezone.utc)      # 12:30 em America/Sao_Paulo


class TestInicioDoBucket:
    @pytest.mark.parametrize("hora,esperado", [(0, 0), (5, 0), (6, 6), (11, 6), (12, 12), (23, 18)])
    def test_seis_horas_a_partir_da_meia_noite_utc(self, hora, esperado):
        instante = datetime(2026, 11, 20, hora, 59, 59, tzinfo=timezone.utc)
        assert buckets.inicio_do_bucket(instante, 6 * 3600) == datetime(2026, 11, 20, esperado, tzinfo=timezone.utc)

    def test_doze_horas(self):
        assert buckets.inicio_do_bucket(AGORA, 12 * 3600) == datetime(2026, 11, 20, 12, tzinfo=timezone.utc)

    @pytest.mark.parametrize("instante,esperado", [
        (datetime(2026, 11, 20, 2, 59, 59, tzinfo=timezone.utc), datetime(2026, 11, 19, 3, tzinfo=timezone.utc)),
        (datetime(2026, 11, 20, 3, 0, 0, tzinfo=timezone.utc), datetime(2026, 11, 20, 3, tzinfo=timezone.utc)),
        (datetime(2026, 11, 21, 2, 59, 59, tzinfo=timezone.utc), datetime(2026, 11, 20, 3, tzinfo=timezone.utc))])
    def test_o_dia_comeca_a_meia_noite_local(self, instante, esperado):
        assert buckets.inicio_do_bucket(instante, 86400) == esperado

    @pytest.mark.parametrize("tamanho", [0, -3600, 7 * 3600, 90_000, 172_800])
    def test_tamanho_que_nao_divide_um_dia_e_recusado(self, tamanho):
        with pytest.raises(ValueError):
            buckets.inicio_do_bucket(AGORA, tamanho)


def test_lista_fechada_de_periodos():
    assert list(const_borda.PERIODOS_RESUMO) == ["7d", "15d", "30d", "90d"]
    for dias, bucket_s in const_borda.PERIODOS_RESUMO.values():
        assert buckets.DIA_S % bucket_s == 0 or bucket_s == buckets.DIA_S        # cada bucket e um tamanho que o banco entende
        assert dias * buckets.DIA_S % bucket_s == 0
    assert [d * buckets.DIA_S // b for d, b in const_borda.PERIODOS_RESUMO.values()] == [28, 30, 30, 90]


def _leitura(instante, fonte, tipo, payload, user_id=1):
    return {"instante_ingestao": instante, "user_id": user_id, "device_id": "d1", "fonte": fonte, "tipo_evento": tipo,
            "schema_version": 3, "instante_origem": None, "conta_id": None, "payload": payload}


class TestMontarResumo:
    @pytest.mark.parametrize("periodo,pontos", [("7d", 28), ("15d", 30), ("30d", 30), ("90d", 90)])
    def test_todos_os_buckets_estao_presentes_mesmo_sem_dado(self, periodo, pontos):
        r = server._montar_resumo(BancoFalso(), 1, periodo, AGORA)
        assert len(r["pontos"]) == pontos and r["periodo"] == periodo and r["atividadeFonte"] is None
        assert r["bucketSegundos"] == const_borda.PERIODOS_RESUMO[periodo][1]
        assert all(p["temperaturaCorporal"] is p["atividade"] is p["luz"] is None and p["alertas"] == {} for p in r["pontos"])

    def test_os_buckets_sao_contiguos_e_o_ultimo_contem_agora(self):
        r = server._montar_resumo(BancoFalso(), 1, "7d", AGORA)
        instantes = [datetime.fromisoformat(p["instante"]) for p in r["pontos"]]
        assert [b - a for a, b in zip(instantes, instantes[1:])] == [timedelta(hours=6)] * 27
        assert datetime.fromisoformat(r["inicio"]) == instantes[0]
        assert datetime.fromisoformat(r["fim"]) == instantes[-1] + timedelta(hours=6)
        assert instantes[-1] <= AGORA < datetime.fromisoformat(r["fim"])

    def test_buckets_diarios_comecam_a_meia_noite_local(self):
        r = server._montar_resumo(BancoFalso(), 1, "30d", AGORA)
        ultimo = datetime.fromisoformat(r["pontos"][-1]["instante"])
        assert ultimo == datetime(2026, 11, 20, 3, tzinfo=timezone.utc)
        assert datetime.fromisoformat(r["pontos"][0]["instante"]) == ultimo - timedelta(days=29)

    def test_media_minimo_maximo_e_lacuna(self):
        banco = BancoFalso()
        inicio_do_ultimo = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
        banco.gravar_leituras([
            _leitura(inicio_do_ultimo - timedelta(hours=12) + timedelta(minutes=1), "wokwi", "sinais.leitura", {"temperaturaCorporalC": 36.0}),
            _leitura(inicio_do_ultimo - timedelta(hours=12) + timedelta(minutes=2), "wokwi", "sinais.leitura", {"temperaturaCorporalC": 37.0}),
            _leitura(inicio_do_ultimo - timedelta(hours=12) + timedelta(minutes=3), "wokwi", "sinais.leitura", {"temperaturaCorporalC": 38.0}),
            _leitura(inicio_do_ultimo + timedelta(minutes=5), "app", "leitura_ambiente", {"leitura_ambiente": {"luminosidade": 250.0}}),
        ])
        pontos = server._montar_resumo(banco, 1, "15d", AGORA)["pontos"]
        assert pontos[-1]["luz"] == {"minimo": 250.0, "media": 250.0, "maximo": 250.0} and pontos[-1]["temperaturaCorporal"] is None
        assert pontos[-2]["temperaturaCorporal"] == {"minimo": 36.0, "media": 37.0, "maximo": 38.0}
        assert pontos[-2]["luz"] is None and all(p["temperaturaCorporal"] is None for p in pontos[:-2])

    def test_alertas_por_tipo_no_mesmo_bucket_da_serie(self):
        banco = BancoFalso()
        for minutos, tipo in ((5, "luz"), (6, "luz"), (7, "imobilidade")):
            banco.gravar_alerta({"instante": datetime(2026, 11, 20, 12, minutos, tzinfo=timezone.utc), "user_id": 1,
                                 "device_id": None, "tipo": tipo, "mensagem": None, "dados": {}, "episodio_id": None,
                                 "schema_version": 3})
        pontos = server._montar_resumo(banco, 1, "7d", AGORA)["pontos"]
        assert pontos[-1]["alertas"] == {"luz": 2, "imobilidade": 1} and pontos[-2]["alertas"] == {}
        assert server._montar_resumo(banco, 2, "7d", AGORA)["pontos"][-1]["alertas"] == {}

    def test_alerta_alem_dos_150_itens_do_historico_continua_contado(self):
        banco = BancoFalso()
        for i in range(200):
            banco.gravar_alerta({"instante": AGORA - timedelta(minutes=i), "user_id": 1, "device_id": None, "tipo": "luz",
                                 "mensagem": None, "dados": {}, "episodio_id": None, "schema_version": 3})
        total = sum(sum(p["alertas"].values()) for p in server._montar_resumo(banco, 1, "7d", AGORA)["pontos"])
        assert total == 200 > const_borda.HISTORICO_CUIDADOR_MAX


class TestFonteDaAtividade:
    def _linha(self, fonte, amostras):
        return {"fonte": fonte, "atividade_contagem": amostras}

    def test_sem_amostra_nenhuma_fonte(self):
        assert server._fonte_da_atividade([]) is None
        assert server._fonte_da_atividade([self._linha("app", 0), self._linha("wokwi", 0)]) is None

    def test_a_fonte_com_mais_amostras_no_periodo(self):
        serie = [self._linha("app", 3), self._linha("wokwi", 2), self._linha("wokwi", 4)]
        assert server._fonte_da_atividade(serie) == "wokwi"

    def test_empate_e_deterministico(self):
        assert server._fonte_da_atividade([self._linha("wokwi", 2), self._linha("app", 2)]) == "app"

    def test_so_a_fonte_escolhida_entra_na_atividade_do_ponto(self):
        banco = BancoFalso()
        t = datetime(2026, 11, 20, 12, 10, tzinfo=timezone.utc)
        banco.gravar_leituras([
            _leitura(t, "wokwi", "imobilidade.leitura", {"value": 4.0}),
            _leitura(t + timedelta(minutes=1), "wokwi", "imobilidade.leitura", {"value": 6.0}),
            _leitura(t + timedelta(minutes=2), "app", "telemetria", {"acelerometro": {"magnitude": 9.81 + 100.0}})])
        r = server._montar_resumo(banco, 1, "7d", AGORA)
        assert r["atividadeFonte"] == "wokwi"
        assert r["pontos"][-1]["atividade"] == {"minimo": 4.0, "media": 5.0, "maximo": 6.0}
