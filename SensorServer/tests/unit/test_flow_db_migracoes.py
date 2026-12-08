"""Migracoes e configuracao do banco: verificacoes ESTATICAS (sem banco). O contrato contra o Postgres real fica em tests/banco."""
import re

import pytest

from _apoio import ambiente_tls
from flow_db import config, migracoes, versao


def test_sequencia_de_migracoes_e_valida_e_comeca_em_1():
    lista = migracoes.listar()
    assert [m.versao for m in lista] == list(range(1, len(lista) + 1))


def test_versao_minima_nao_passa_da_ultima_migracao():
    assert versao.MIGRACAO_MINIMA <= migracoes.ultima_disponivel()


def test_listar_recusa_nome_fora_do_padrao(tmp_path):
    (tmp_path / "1_curto.sql").write_text("SELECT 1;")
    with pytest.raises(migracoes.MigracaoInvalida):
        migracoes.listar(tmp_path)


def test_listar_recusa_buraco_na_sequencia(tmp_path):
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0003_c.sql").write_text("SELECT 1;")
    with pytest.raises(migracoes.MigracaoInvalida, match="esperado 0002"):
        migracoes.listar(tmp_path)


def test_o_esquema_so_tem_as_tabelas_que_a_borda_usa():
    criadas = set()
    for m in migracoes.listar():
        criadas |= set(re.findall(r"CREATE TABLE\s+(?:IF NOT EXISTS\s+)?([a-z_]+)", m.caminho.read_text(encoding="utf-8")))
    assert criadas == {"leituras", "alertas", "confirmacoes", "episodios", "comandos_push", "estado_dispositivo",
                       "contas", "sessoes"}


def test_faixas_do_resumo_por_hora_sao_as_da_analise():
    """O resumo (migracao 0003) repete em SQL as faixas e a gravidade da analise; se la mudarem, aqui avisa."""
    from analise import const as c
    sql = next(m for m in migracoes.listar() if m.nome == "agregado_por_hora").caminho.read_text(encoding="utf-8")
    assert f"BETWEEN {c.TEMPERATURA_CORPORAL_MIN_C} AND {c.TEMPERATURA_CORPORAL_MAX_C}" in sql
    assert f"BETWEEN {c.ACEL_MIN_PLAUSIVEL} AND {c.ACEL_MAX_PLAUSIVEL}" in sql
    assert f"- {c.GRAVIDADE})" in sql


def test_faixas_dos_resumos_recriados_sao_as_da_analise():
    """A migracao 0007 recria os resumos com o batimento e a luz do ESP32: as faixas dela tambem sao as da analise."""
    from analise import const as c
    sql = next(m for m in migracoes.listar() if m.nome == "resumos_com_batimento_e_luz_do_esp32").caminho.read_text(encoding="utf-8")
    assert f"BETWEEN {float(c.BATIMENTO_MIN_BPM)} AND {float(c.BATIMENTO_MAX_BPM)}" in sql
    assert "'luminosidadeLux')::float8 >= 0.0" in sql
    assert sql.count("origin => '2000-01-01 03:00:00+00'") == 2 and "'America/Sao_Paulo'" not in sql   # origem fixa (ver 0004)


def test_retencao_do_bruto_e_a_janela_de_atualizacao_dos_resumos_convivem():
    """A janela de atualizacao (0005) precisa ser menor que a retencao das leituras (0002); do contrario o resumo antigo some."""
    todas = {m.nome: m.caminho.read_text(encoding="utf-8") for m in migracoes.listar()}
    bruto = int(re.search(r"add_retention_policy\('leituras', INTERVAL '(\d+) days'", todas["retencao_leituras"]).group(1))
    janelas = [int(d) for nome in ("politicas_dos_agregados", "resumos_com_batimento_e_luz_do_esp32")
               for d in re.findall(r"start_offset => INTERVAL '(\d+) days'", todas[nome])]
    comprime = int(re.search(r"add_compression_policy\('leituras', INTERVAL '(\d+) days'", todas["compressao_leituras"]).group(1))
    assert janelas and all(j < bruto for j in janelas)
    assert comprime < bruto


class TestConfig:
    def test_senha_ausente_nao_gera_dsn(self, monkeypatch):
        monkeypatch.delenv("FLOW_DB_PASSWORD", raising=False)
        with pytest.raises(config.ConfigBanco, match="FLOW_DB_PASSWORD"):
            config.dsn()

    def test_dsn_usa_o_usuario_e_a_senha_do_ambiente(self, monkeypatch):
        monkeypatch.setenv("FLOW_DB_PASSWORD", "Senha_ok-123")
        monkeypatch.setenv("FLOW_DB_USER", "alguem")
        for nome, valor in ambiente_tls().items():
            monkeypatch.setenv(nome, valor)
        dsn = config.dsn()
        assert "Senha_ok-123" in dsn and "alguem" in dsn

    def test_porta_invalida_e_recusada(self, monkeypatch):
        monkeypatch.setenv("FLOW_DB_PORT", "abc")
        with pytest.raises(config.ConfigBanco, match="FLOW_DB_PORT"):
            config.porta()
