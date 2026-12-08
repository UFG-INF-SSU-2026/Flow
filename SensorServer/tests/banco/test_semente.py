"""Semente de demonstracao contra o PostgreSQL real: popular, limpar, isolamento e a atualizacao que nao apaga o resumo antigo.
Roda com `pytest -m banco`. Quem grava e o Repo (papel da borda); atualizar resumos e limpar usam o papel administrativo."""
from datetime import datetime, timedelta, timezone

import pytest

from borda import const as c_borda
from flow_db import semente
from flow_db.repo import inicio_do_bucket

pytestmark = pytest.mark.banco

DEMO, OUTRO = 9, 5
PARAMS = dict(device_wokwi="esp32-demo", device_app="celular-demo", passo_denso_s=600, passo_esparso_s=3600)


@pytest.fixture
def admin(banco_pg):
    conn = semente.conectar_admin()
    yield conn
    conn.close()


def _contar(admin, user_id):
    internas = semente._tabelas_internas(admin)
    consultas = {t: f"SELECT count(*) FROM {t} WHERE user_id = %s" for t in ("leituras", "alertas", "confirmacoes", "episodios")}
    consultas.update({r: f"SELECT count(*) FROM {i} WHERE user_id = %s" for r, i in internas.items()})
    return {t: admin.execute(q, (user_id,)).fetchone()[0] for t, q in consultas.items()}


def _popular(repo, admin, user_id=DEMO):
    s = semente.gerar(user_id=user_id, agora=datetime.now(timezone.utc), **PARAMS)
    semente.limpar(admin, user_id)
    semente.gravar(repo, s)
    semente.atualizar_resumos(admin)
    return s


def _leitura_de_outro(repo, instante):
    repo.gravar_leituras([{"instante_ingestao": instante, "user_id": OUTRO, "device_id": "d", "fonte": "wokwi",
                           "tipo_evento": "sinais.leitura", "schema_version": 3,
                           "payload": {"eventType": "sinais.leitura", "temperaturaCorporalC": 36.6}}])


def test_popular_deixa_os_quatro_periodos_com_dados(repo, admin):
    _popular(repo, admin)
    agora = datetime.now(timezone.utc)
    for nome, p in c_borda.PERIODOS_RESUMO_CUIDADOR.items():
        bucket = p["bucket_s"]
        fim = inicio_do_bucket(agora, bucket) + timedelta(seconds=bucket)
        serie = repo.serie_agregada(DEMO, fim - timedelta(days=p["dias"]), fim, bucket)
        assert serie, nome
        if nome == "90d":
            assert len({x["instante"] for x in serie}) >= 70      # ~83 dias de historia, menos o dia em curso


def test_o_resumo_antigo_sobrevive_a_retencao_e_a_nova_atualizacao(repo, admin):
    _popular(repo, admin)
    antes = _contar(admin, DEMO)
    assert antes["resumo_dia"] > 70 and antes["leituras"] > 0
    semente.aplicar_retencao(admin)
    semente.atualizar_resumos(admin)          # so de onde ainda ha bruto: o resumo dos dias sem bruto fica
    depois = _contar(admin, DEMO)
    assert depois["leituras"] < antes["leituras"]
    assert depois["resumo_dia"] >= antes["resumo_dia"] - 1 and depois["resumo_hora"] == antes["resumo_hora"]


def test_popular_de_novo_da_o_mesmo_resultado(repo, admin):
    _popular(repo, admin)
    primeira = _contar(admin, DEMO)
    _popular(repo, admin)
    assert _contar(admin, DEMO) == primeira


def test_limpar_remove_tudo_do_usuario_e_nao_toca_nos_outros(repo, admin):
    # Meio-dia local de dois dias atras (e nao "agora - 2 dias"): entre 00:00 e 03:00 UTC isso cairia num dia local que a
    # primeira atualizacao (que comeca no pedaco do bruto, a meia-noite UTC) nao cobre inteiro, e o resumo por dia do outro
    # so apareceria na atualizacao da semente, como se ela o tivesse tocado.
    meio_dia = inicio_do_bucket(datetime.now(timezone.utc), 86400) - timedelta(days=2) + timedelta(hours=12)
    _leitura_de_outro(repo, meio_dia)
    semente.atualizar_resumos(admin)
    do_outro = _contar(admin, OUTRO)
    assert do_outro["leituras"] == 1 and do_outro["resumo_hora"] == 1
    _popular(repo, admin)
    assert _contar(admin, DEMO)["resumo_hora"] > 0
    semente.limpar(admin, DEMO)
    assert set(_contar(admin, DEMO).values()) == {0}
    assert _contar(admin, OUTRO) == do_outro


def test_a_semente_so_grava_no_usuario_de_demonstracao(repo, admin):
    _popular(repo, admin)
    outros = admin.execute("SELECT count(*) FROM leituras WHERE user_id <> %s OR conta_id <> %s", (DEMO, semente.MARCADOR)).fetchone()[0]
    assert outros == 0
    assert admin.execute("SELECT count(*) FROM alertas WHERE user_id <> %s", (DEMO,)).fetchone()[0] == 0
    assert admin.execute("SELECT count(*) FROM episodios WHERE estado <> 'encerrado'").fetchone()[0] == 0
    assert admin.execute("SELECT count(*) FROM leituras WHERE payload ? 'localizacao'").fetchone()[0] == 0


def test_recusa_quando_a_atualizacao_apagaria_o_resumo_de_outro_usuario(repo, admin):
    _leitura_de_outro(repo, datetime.now(timezone.utc) - timedelta(days=30))
    semente.atualizar_resumos(admin)
    admin.execute("SELECT drop_chunks('leituras', older_than => now() - interval '20 days')")     # o bruto some, o resumo fica
    assert _contar(admin, OUTRO)["resumo_hora"] == 1 and _contar(admin, OUTRO)["leituras"] == 0
    with pytest.raises(semente.ErroSemente, match="banco separado"):
        semente.conferir_que_a_atualizacao_nao_apaga_outros(admin, DEMO, datetime.now(timezone.utc) - timedelta(days=83))


def test_camadas_so_conta(repo, admin):
    _popular(repo, admin)
    nomes = [c[0] for c in semente.camadas(admin)]
    assert nomes == ["leituras", "resumo_hora", "resumo_dia"]
