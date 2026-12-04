"""
Recursos do TimescaleDB contra o PostgreSQL real: resumos por hora e por dia, retencao em camadas, compressao e permissoes.
Roda com `pytest -m banco` (container no ar). Quem prepara e confere os dados e o papel ADMINISTRATIVO; a leitura dos resumos
e o teste de "sem DDL" usam o papel da borda, como em producao.
"""
import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from analise import const as const_analise

pytestmark = pytest.mark.banco

TZ_LOCAL_DESLOCAMENTO = timedelta(hours=3)    # America/Sao_Paulo = UTC-3 (sem horario de verao): o dia local comeca 03:00 UTC


@pytest.fixture
def admin(banco_pg):
    from flow_db import config
    with psycopg.connect(config.dsn_admin(), autocommit=True) as conn:
        conn.execute("TRUNCATE leituras RESTART IDENTITY")
        for resumo in ("resumo_hora", "resumo_dia"):
            conn.execute(f"DELETE FROM {_tabela_interna(conn, resumo)}")
        yield conn


@pytest.fixture
def conn_borda(banco_pg):
    from flow_db import config
    with psycopg.connect(config.dsn(), autocommit=True) as conn:
        yield conn


def _tabela_interna(conn, resumo: str) -> str:
    esquema, tabela = conn.execute(
        "SELECT materialization_hypertable_schema, materialization_hypertable_name "
        "FROM timescaledb_information.continuous_aggregates WHERE view_name = %s", (resumo,)).fetchone()
    return f"{esquema}.{tabela}"


def _inserir(conn, instante, user_id, fonte, tipo, payload, device="d1"):
    conn.execute(
        "INSERT INTO leituras (instante_ingestao, user_id, device_id, fonte, tipo_evento, schema_version, payload) "
        "VALUES (%s, %s, %s, %s, %s, 3, %s::jsonb)",
        (instante, user_id, device, fonte, tipo, json.dumps(payload)))


def _base() -> datetime:
    """Inicio (UTC) de um dia local de Sao Paulo, 5 dias atras: dentro da retencao do bruto (14 dias) e com o dado de
    tres dias para tras comprimivel."""
    dia_utc = (datetime.now(timezone.utc) - timedelta(days=5)).replace(hour=0, minute=0, second=0, microsecond=0)
    return dia_utc + TZ_LOCAL_DESLOCAMENTO


def _semear(conn):
    """Dados conhecidos em dois dias locais. Devolve o que se espera de cada metrica (calculado aqui, em Python)."""
    t0 = _base()
    # Wokwi, usuario 1: atividade com os sentinelas (-1,0 e 200) que devem sair; temperatura com valores fora da faixa e um texto.
    for minuto, valor in ((5, 1.0), (10, 3.0), (15, -1.0), (20, 200.0), (25, 5.0)):
        _inserir(conn, t0 + timedelta(minutes=minuto), 1, "wokwi", "imobilidade.leitura", {"eventType": "imobilidade.leitura", "value": valor})
    _inserir(conn, t0 + timedelta(minutes=30), 1, "wokwi", "imobilidade.leitura", {"eventType": "imobilidade.leitura", "value": "texto"})
    for minuto, valor in ((6, 36.5), (12, 38.1), (18, 29.9), (24, 44.0), (30, 37.0)):
        _inserir(conn, t0 + timedelta(minutes=minuto), 1, "wokwi", "sinais.leitura", {"eventType": "sinais.leitura", "temperaturaCorporalC": valor})
    _inserir(conn, t0 + timedelta(minutes=36), 1, "wokwi", "sinais.leitura", {"eventType": "sinais.leitura", "temperaturaCorporalC": "37,0"})
    # App, usuario 1: a atividade e a magnitude menos a gravidade; a luz vem de leitura_ambiente. Localizacao nunca entra.
    g = const_analise.GRAVIDADE
    for minuto, magnitude in ((7, g + 2.0), (14, g - 1.0), (21, g + 4.0)):
        _inserir(conn, t0 + timedelta(minutes=minuto), 1, "app", "telemetria",
                 {"acelerometro": {"magnitude": magnitude, "magnitude_max_janela": magnitude + 1},
                  "localizacao": {"latitude": -23.5, "longitude": -46.6}})
    for minuto, lux in ((8, 100.0), (16, 300.0)):
        _inserir(conn, t0 + timedelta(minutes=minuto), 1, "app", "leitura_ambiente",
                 {"leitura_ambiente": {"luminosidade": lux, "cct": 4000}, "acelerometro": {"magnitude": g, "magnitude_max_janela": g}})
    # Usuario 2 e outro dia local (03:30 UTC do dia seguinte), para separar por usuario e por dia.
    _inserir(conn, t0 + timedelta(hours=24, minutes=30), 2, "wokwi", "sinais.leitura", {"eventType": "sinais.leitura", "temperaturaCorporalC": 36.0})
    _inserir(conn, t0 + timedelta(hours=24, minutes=40), 2, "wokwi", "sinais.leitura", {"eventType": "sinais.leitura", "temperaturaCorporalC": 37.0})
    # Hora anterior ao dia local (02:30 UTC): pertence ao dia local anterior.
    _inserir(conn, t0 - timedelta(minutes=30), 1, "wokwi", "sinais.leitura", {"eventType": "sinais.leitura", "temperaturaCorporalC": 35.0})
    return t0


def _atualizar(conn, t0):
    ini, fim = t0 - timedelta(days=1), t0 + timedelta(days=3)
    conn.execute("CALL refresh_continuous_aggregate('resumo_hora', %s, %s)", (ini, fim))
    conn.execute("CALL refresh_continuous_aggregate('resumo_dia', %s, %s)", (ini, fim))


def _linha(conn, resumo, coluna_tempo, instante, user_id, fonte):
    cur = conn.execute(f"SELECT * FROM {resumo} WHERE {coluna_tempo} = %s AND user_id = %s AND fonte = %s", (instante, user_id, fonte))
    cols = [d.name for d in cur.description]
    linha = cur.fetchone()
    return dict(zip(cols, linha)) if linha else None


def _esperado(valores):
    return {"contagem": len(valores), "soma": sum(valores) if valores else None,
            "minima": min(valores) if valores else None, "maxima": max(valores) if valores else None}


def _confere(linha, metrica, valores):
    esp = _esperado(valores)
    assert linha[f"{metrica}_contagem"] == esp["contagem"], metrica
    for campo in ("soma", "minima", "maxima"):
        if esp[campo] is None:
            assert linha[f"{metrica}_{campo}"] is None, (metrica, campo)
        else:
            assert linha[f"{metrica}_{campo}"] == pytest.approx(esp[campo]), (metrica, campo)


class TestAgregados:
    def test_existem_e_respondem(self, admin):
        for resumo in ("resumo_hora", "resumo_dia"):
            existe = admin.execute("SELECT 1 FROM timescaledb_information.continuous_aggregates WHERE view_name = %s", (resumo,)).fetchone()
            assert existe, resumo
            assert admin.execute(f"SELECT count(*) FROM {resumo}").fetchone()[0] == 0

    def test_hora_igual_ao_calculo_direto_sobre_o_bruto(self, admin):
        t0 = _semear(admin)
        _atualizar(admin, t0)
        g = const_analise.GRAVIDADE
        # wokwi, usuario 1, a hora do dia local: sentinelas e texto fora da atividade; temperatura so na faixa plausivel
        wokwi = _linha(admin, "resumo_hora", "hora", t0, 1, "wokwi")
        _confere(wokwi, "atividade", [1.0, 3.0, 5.0])
        _confere(wokwi, "temperatura_corporal", [36.5, 38.1, 37.0])
        _confere(wokwi, "luz", [])
        # app, mesma hora: atividade = |magnitude - gravidade| (as leituras de luz trazem magnitude = gravidade, atividade 0)
        app = _linha(admin, "resumo_hora", "hora", t0, 1, "app")
        _confere(app, "atividade", [2.0, 1.0, 4.0, 0.0, 0.0])
        _confere(app, "luz", [100.0, 300.0])
        _confere(app, "temperatura_corporal", [])
        # usuario 2 so aparece onde tem dado
        assert _linha(admin, "resumo_hora", "hora", t0, 2, "wokwi") is None
        assert _linha(admin, "resumo_hora", "hora", t0 + timedelta(hours=24), 2, "wokwi")["temperatura_corporal_contagem"] == 2
        assert g == 9.81     # o valor escrito na funcao do banco; ver tambem tests/unit/test_flow_db_migracoes.py

    def test_dia_igual_ao_calculo_direto_e_comeca_a_meia_noite_local(self, admin):
        t0 = _semear(admin)
        _atualizar(admin, t0)
        # a leitura de 02:30 UTC (35,0) e do dia local anterior; as demais do usuario 1 estao no dia que comeca em t0 (03:00 UTC)
        anterior = _linha(admin, "resumo_dia", "dia", t0 - timedelta(days=1), 1, "wokwi")
        _confere(anterior, "temperatura_corporal", [35.0])
        dia = _linha(admin, "resumo_dia", "dia", t0, 1, "wokwi")
        _confere(dia, "temperatura_corporal", [36.5, 38.1, 37.0])
        _confere(dia, "atividade", [1.0, 3.0, 5.0])
        _confere(_linha(admin, "resumo_dia", "dia", t0, 1, "app"), "luz", [100.0, 300.0])
        _confere(_linha(admin, "resumo_dia", "dia", t0 + timedelta(days=1), 2, "wokwi"), "temperatura_corporal", [36.0, 37.0])

    def test_o_dia_bate_com_o_calculo_direto_no_banco(self, admin):
        """Conferencia cruzada: o resumo diario contra a soma das leituras agrupadas pelo mesmo dia local, em SQL puro."""
        t0 = _semear(admin)
        _atualizar(admin, t0)
        direto = admin.execute(
            "SELECT time_bucket('1 day', instante_ingestao, 'America/Sao_Paulo') d, user_id, count(*), "
            "       sum((payload->>'temperaturaCorporalC')::float8) FILTER (WHERE (payload->>'temperaturaCorporalC')::float8 BETWEEN 30 AND 43) "
            "FROM leituras WHERE tipo_evento = 'sinais.leitura' AND jsonb_typeof(payload->'temperaturaCorporalC') = 'number' "
            "GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
        resumo = admin.execute(
            "SELECT dia, user_id, sum(temperatura_corporal_soma) FROM resumo_dia WHERE temperatura_corporal_contagem > 0 "
            "GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
        assert [(d, u, pytest.approx(s)) for d, u, _, s in direto] == [(d, u, s) for d, u, s in resumo]

    def test_o_resumo_permanece_depois_que_o_bruto_antigo_some(self, admin):
        t0 = _semear(admin)
        _atualizar(admin, t0)
        antes_hora = admin.execute("SELECT count(*) FROM resumo_hora").fetchone()[0]
        antes_dia = admin.execute("SELECT count(*) FROM resumo_dia").fetchone()[0]
        assert antes_hora > 0 and antes_dia > 0
        admin.execute("SELECT drop_chunks('leituras', older_than => now() - INTERVAL '1 day')")   # o que a retencao faz, so que antes
        assert admin.execute("SELECT count(*) FROM leituras").fetchone()[0] == 0
        assert admin.execute("SELECT count(*) FROM resumo_hora").fetchone()[0] == antes_hora
        assert admin.execute("SELECT count(*) FROM resumo_dia").fetchone()[0] == antes_dia

    def test_atualizar_so_na_janela_da_politica_preserva_o_resumo_sem_bruto(self, admin):
        """A regra da migracao 0005: a politica atualiza so os ultimos 3 dias, entao o resumo mais velho, cujo bruto ja
        sumiu, nao e tocado. (Atualizar sem janela, depois que o bruto some, o apagaria: por isso ninguem faz isso.)"""
        t0 = _semear(admin)
        _atualizar(admin, t0)
        antes = admin.execute("SELECT count(*) FROM resumo_hora").fetchone()[0]
        admin.execute("SELECT drop_chunks('leituras', older_than => now() - INTERVAL '1 day')")
        job = admin.execute("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name = 'policy_refresh_continuous_aggregate' "
                            "AND hypertable_name = 'resumo_hora'").fetchone()[0]
        admin.execute("CALL run_job(%s)", (job,))
        assert admin.execute("SELECT count(*) FROM resumo_hora").fetchone()[0] == antes

    def test_valor_de_tipo_errado_nao_derruba_a_atualizacao(self, admin):
        t0 = _base()
        _inserir(admin, t0 + timedelta(minutes=1), 1, "wokwi", "imobilidade.leitura", {"value": {"a": 1}})
        _inserir(admin, t0 + timedelta(minutes=2), 1, "app", "telemetria", {"acelerometro": "x"})
        _inserir(admin, t0 + timedelta(minutes=3), 1, "app", "leitura_ambiente", {"leitura_ambiente": {"luminosidade": "alta"}})
        _atualizar(admin, t0)
        assert admin.execute("SELECT count(*) FROM resumo_hora").fetchone()[0] == 0      # nenhuma metrica valida: sem linha


class TestCompressao:
    def test_compressao_ligada_com_a_segmentacao_combinada(self, admin):
        linha = admin.execute("SELECT compression_enabled FROM timescaledb_information.hypertables WHERE hypertable_name = 'leituras'").fetchone()
        assert linha[0] is True
        seg = admin.execute("SELECT attname, segmentby_column_index, orderby_column_index, orderby_asc "
                            "FROM timescaledb_information.compression_settings WHERE hypertable_name = 'leituras'").fetchall()
        assert {r[0] for r in seg if r[1] is not None} == {"user_id", "fonte"}
        assert [(r[0], r[3]) for r in seg if r[2] is not None] == [("instante_ingestao", False)]

    def test_chunk_comprimido_continua_legivel_com_o_mesmo_resultado(self, admin):
        t0 = _semear(admin)
        consulta = "SELECT user_id, fonte, tipo_evento, payload::text FROM leituras ORDER BY instante_ingestao, id"
        antes = admin.execute(consulta).fetchall()
        assert len(antes) > 0
        chunks = [r[0] for r in admin.execute("SELECT format('%I.%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks "
                                              "WHERE hypertable_name = 'leituras'").fetchall()]
        for c in chunks:
            admin.execute("SELECT compress_chunk(%s)", (c,))
        comprimidos = admin.execute("SELECT count(*) FROM timescaledb_information.chunks WHERE hypertable_name = 'leituras' AND is_compressed").fetchone()[0]
        assert comprimidos == len(chunks)
        assert admin.execute(consulta).fetchall() == antes
        # a atualizacao do resumo tambem le o bruto comprimido
        _atualizar(admin, t0)
        _confere(_linha(admin, "resumo_hora", "hora", t0, 1, "wokwi"), "atividade", [1.0, 3.0, 5.0])

    def test_pedaco_de_1_dia_para_os_novos(self, admin):
        intervalo = admin.execute("SELECT time_interval FROM timescaledb_information.dimensions WHERE hypertable_name = 'leituras'").fetchone()[0]
        assert intervalo == timedelta(days=1)


class TestPoliticas:
    def test_jobs_de_politica_presentes(self, admin):
        jobs = admin.execute("SELECT proc_name, hypertable_name FROM timescaledb_information.jobs "
                             "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL").fetchall()
        assert sorted(jobs) == sorted([
            ("policy_compression", "leituras"),
            ("policy_retention", "leituras"),
            ("policy_retention", "resumo_hora"),
            ("policy_retention", "resumo_dia"),
            ("policy_refresh_continuous_aggregate", "resumo_hora"),
            ("policy_refresh_continuous_aggregate", "resumo_dia"),
        ])

    def test_retencao_em_camadas_e_janela_de_atualizacao_menor_que_o_bruto(self, admin):
        def config(proc, tabela):
            return admin.execute("SELECT config FROM timescaledb_information.jobs WHERE proc_name = %s AND hypertable_name = %s", (proc, tabela)).fetchone()[0]
        assert config("policy_retention", "leituras")["drop_after"] == "14 days"
        assert config("policy_retention", "resumo_hora")["drop_after"] == "90 days"
        assert config("policy_retention", "resumo_dia")["drop_after"] == "90 days"
        for resumo in ("resumo_hora", "resumo_dia"):
            janela = config("policy_refresh_continuous_aggregate", resumo)
            assert janela["start_offset"] == "3 days"        # menor que os 14 dias do bruto: nunca alcanca o que ja foi apagado

    def test_pedaco_interno_dos_resumos_fixado_em_7_dias(self, admin):
        for resumo in ("resumo_hora", "resumo_dia"):
            intervalo = admin.execute("SELECT time_interval FROM timescaledb_information.dimensions WHERE hypertable_name = "
                                      "split_part(%s, '.', 2)", (_tabela_interna(admin, resumo),)).fetchone()[0]
            assert intervalo == timedelta(days=7), resumo


class TestPermissoes:
    def test_borda_le_os_resumos(self, admin, conn_borda):
        t0 = _semear(admin)
        _atualizar(admin, t0)
        assert conn_borda.execute("SELECT count(*) FROM resumo_hora").fetchone()[0] > 0
        assert conn_borda.execute("SELECT count(*) FROM resumo_dia").fetchone()[0] > 0

    @pytest.mark.parametrize("comando", [
        "CREATE TABLE ddl_da_borda (i int)",
        "ALTER TABLE leituras ADD COLUMN extra int",
        "CREATE MATERIALIZED VIEW ddl_da_borda WITH (timescaledb.continuous) AS "
        "SELECT time_bucket('1 hour', instante_ingestao) h, count(*) FROM leituras GROUP BY 1 WITH NO DATA",
        "CALL refresh_continuous_aggregate('resumo_hora', NULL, NULL)",
        "SELECT compress_chunk(c) FROM show_chunks('leituras') c",
        "DROP MATERIALIZED VIEW resumo_dia",
        "DELETE FROM resumo_hora",
        "UPDATE resumo_dia SET user_id = 0",
        "INSERT INTO resumo_hora (hora, user_id, fonte) VALUES (now(), 1, 'app')",
    ])
    def test_borda_nao_faz_ddl_nem_mexe_nos_resumos(self, conn_borda, comando):
        with pytest.raises(psycopg.Error) as erro:
            conn_borda.execute(comando)
        assert isinstance(erro.value, (psycopg.errors.InsufficientPrivilege, psycopg.errors.WrongObjectType, psycopg.errors.FeatureNotSupported)), erro.value

    def test_borda_nao_escreve_na_tabela_interna_do_resumo(self, admin, conn_borda):
        for resumo in ("resumo_hora", "resumo_dia"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn_borda.execute(f"DELETE FROM {_tabela_interna(admin, resumo)}")

    def test_jobs_pertencem_ao_administrativo(self, admin):
        donos = {r[0] for r in admin.execute("SELECT owner FROM timescaledb_information.jobs WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL").fetchall()}
        assert donos == {admin.execute("SELECT current_user").fetchone()[0]}
