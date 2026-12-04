"""Resumo do cuidador, sem HTTP: limites dos buckets, lista fechada de periodos, uniao das medidas e fonte da atividade."""
from datetime import datetime, timedelta, timezone

import pytest

from borda import const as const_borda
from borda import server
from flow_db.repo import FUSO_DOS_BUCKETS, grade_de_buckets, inicio_do_bucket

MEIA_NOITE_LOCAL = datetime(2026, 10, 19, 3, 0, tzinfo=timezone.utc)      # 00:00 em America/Sao_Paulo


class TestBuckets:
    @pytest.mark.parametrize("instante, bucket_s, esperado", [
        (MEIA_NOITE_LOCAL, 21600, MEIA_NOITE_LOCAL),
        (MEIA_NOITE_LOCAL + timedelta(hours=5, minutes=59, seconds=59), 21600, MEIA_NOITE_LOCAL),
        (MEIA_NOITE_LOCAL + timedelta(hours=6), 21600, MEIA_NOITE_LOCAL + timedelta(hours=6)),
        (MEIA_NOITE_LOCAL + timedelta(hours=13), 43200, MEIA_NOITE_LOCAL + timedelta(hours=12)),
        (MEIA_NOITE_LOCAL - timedelta(seconds=1), 86400, MEIA_NOITE_LOCAL - timedelta(days=1)),
        (MEIA_NOITE_LOCAL + timedelta(hours=23, minutes=59), 86400, MEIA_NOITE_LOCAL),
        (MEIA_NOITE_LOCAL + timedelta(minutes=90), 3600, MEIA_NOITE_LOCAL + timedelta(hours=1)),
    ])
    def test_inicio_do_bucket(self, instante, bucket_s, esperado):
        assert inicio_do_bucket(instante, bucket_s) == esperado

    def test_aceita_instante_em_outro_fuso_e_devolve_utc(self):
        local = (MEIA_NOITE_LOCAL + timedelta(hours=7)).astimezone(FUSO_DOS_BUCKETS)
        assert inicio_do_bucket(local, 21600) == MEIA_NOITE_LOCAL + timedelta(hours=6)

    @pytest.mark.parametrize("bucket_s", [0, -3600, 1800, 7000, 5 * 3600, 2 * 86400])
    def test_bucket_invalido(self, bucket_s):
        with pytest.raises(ValueError):
            inicio_do_bucket(MEIA_NOITE_LOCAL, bucket_s)

    def test_grade_cobre_o_intervalo_sem_buraco(self):
        grade = grade_de_buckets(MEIA_NOITE_LOCAL, MEIA_NOITE_LOCAL + timedelta(days=7), 21600)
        assert len(grade) == 28 and grade[0] == MEIA_NOITE_LOCAL and grade[-1] == MEIA_NOITE_LOCAL + timedelta(days=7, hours=-6)
        assert all(b - a == timedelta(hours=6) for a, b in zip(grade, grade[1:]))

    def test_grade_vazia_quando_inicio_nao_vem_antes_do_fim(self):
        assert grade_de_buckets(MEIA_NOITE_LOCAL, MEIA_NOITE_LOCAL, 21600) == []


class TestPeriodos:
    def test_lista_fechada(self):
        assert list(const_borda.PERIODOS_RESUMO_CUIDADOR) == ["7d", "15d", "30d", "90d"]

    @pytest.mark.parametrize("nome, pontos, bucket_s", [("7d", 28, 21600), ("15d", 30, 43200), ("30d", 30, 86400), ("90d", 90, 86400)])
    def test_tamanho_de_cada_periodo(self, nome, pontos, bucket_s):
        p = const_borda.PERIODOS_RESUMO_CUIDADOR[nome]
        assert p["bucket_s"] == bucket_s and p["dias"] * 86400 // p["bucket_s"] == pontos

    def test_nenhum_periodo_passa_do_que_o_banco_guarda(self):
        assert all(p["dias"] <= const_borda.RETENCAO_HISTORICO_DIAS for p in const_borda.PERIODOS_RESUMO_CUIDADOR.values())

    def test_todo_bucket_e_aceito_pelo_banco(self):
        for p in const_borda.PERIODOS_RESUMO_CUIDADOR.values():
            inicio_do_bucket(MEIA_NOITE_LOCAL, p["bucket_s"])


def _medida(contagem, minimo, media, maximo):
    return {"contagem": contagem, "min": minimo, "media": media, "max": maximo}


def _linha(fonte, atividade=None):
    return {"instante": MEIA_NOITE_LOCAL, "fonte": fonte, "atividade": atividade, "temperatura_corporal": None, "luz": None}


class TestFonteDaAtividade:
    def test_celular_vence_quando_mediu_atividade(self):
        assert server._fonte_da_atividade([_linha("wokwi", _medida(1, 1, 1, 1)), _linha("app", _medida(1, 2, 2, 2))]) == "app"

    def test_so_esp32(self):
        assert server._fonte_da_atividade([_linha("wokwi", _medida(1, 1, 1, 1))]) == "wokwi"

    def test_celular_sem_atividade_nao_conta(self):
        """O celular que so mandou luz nao toma o lugar do ESP32."""
        assert server._fonte_da_atividade([_linha("app"), _linha("wokwi", _medida(1, 1, 1, 1))]) == "wokwi"

    def test_sem_dado(self):
        assert server._fonte_da_atividade([]) is None
        assert server._fonte_da_atividade([_linha("app")]) is None


class TestMedidaDoPonto:
    def test_sem_medida(self):
        assert server._medida_do_ponto([]) is None

    def test_uma_medida_perde_so_a_contagem(self):
        assert server._medida_do_ponto([_medida(3, 1.0, 2.0, 4.0)]) == {"min": 1.0, "media": 2.0, "max": 4.0}

    def test_duas_fontes_pesam_pela_contagem(self):
        m = server._medida_do_ponto([_medida(1, 10.0, 10.0, 10.0), _medida(3, 2.0, 6.0, 9.0)])
        assert m == {"min": 2.0, "media": 7.0, "max": 10.0}
