"""Rotas do cuidador: estado, historico e resumo so dos user_ids do token, cifrados, sem localizacao; banco fora da 503."""
import json
from datetime import datetime, timedelta

import pytest

from borda import auth, const as const_borda, tempo
from flow_db import repositorios
from flow_db.repo import grade_de_buckets, inicio_do_bucket


@pytest.fixture
def cuidador(cli, contas):
    auth.criar_conta("cuidador1", "cuidador", [1], ["app"], "senha-cuidador")
    return cli.login("cuidador1", "senha-cuidador", "app", "cel-cuidador")["access_token"]


@pytest.fixture
def historico_do_usuario_1(banco):
    agora = tempo.agora_utc()
    banco.gravar_leituras([{"instante_ingestao": agora - timedelta(seconds=5), "user_id": 1, "device_id": "cel1",
                            "fonte": "app", "tipo_evento": "telemetria", "schema_version": 3, "instante_origem": None,
                            "conta_id": "idoso1", "payload": {"localizacao": {"latitude": -16.6, "longitude": -49.2}}}])
    banco.gravar_alerta({"instante": agora, "user_id": 1, "device_id": "cel1", "tipo": "luz", "mensagem": "luz inadequada",
                         "dados": {}, "episodio_id": None, "schema_version": 3})
    banco.gravar_confirmacao({"instante": agora, "user_id": 1, "tipo": "confirmacao.resposta", "episodio_id": "e1",
                              "dados": {"state": "ESTOU_BEM", "deviceId": "cel1", "messageId": "m1"},
                              "message_id": "m1", "schema_version": 3})
    banco.gravar_episodio({"episodio_id": "e1", "user_id": 1, "device_id": None, "tipo": "QUEDA", "estado": "aguardando_confirmacao",
                           "aberto_em": agora, "atualizado_em": agora, "encerrado_em": None, "motivo_encerramento": None,
                           "dados": {}})


def test_estado_do_proprio_idoso(cli, cuidador, historico_do_usuario_1):
    r = cli.get("/cuidador/1/estado", cuidador)
    assert r.status_code == 200
    e = cli.corpo(r)
    assert e["userId"] == 1 and e["geradoEm"]
    assert [c["deviceId"] for c in e["comunicacoes"]] == ["cel1"]
    assert e["episodioAberto"]["episodioId"] == "e1"
    assert [a["mensagem"] for a in e["alertas"]] == ["luz inadequada"]
    assert e["ultimosSinais"] is None                                       # nenhum sinais.leitura
    assert "latitude" not in r.get_data(as_text=True) and "latitude" not in str(e)


def test_estado_traz_os_ultimos_sinais_validos(cli, cuidador, banco):
    agora = tempo.agora_utc()
    def sinal(segundos, **payload):
        return {"instante_ingestao": agora - timedelta(seconds=segundos), "user_id": 1, "device_id": "bridge-dev",
                "fonte": "wokwi", "tipo_evento": "sinais.leitura", "schema_version": 3, "instante_origem": None,
                "conta_id": "bridge1", "payload": payload}
    banco.gravar_leituras([sinal(9, temperaturaCorporalC=36.6, batimentoBpm=70, luminosidadeLux=300.0),
                           sinal(6, temperaturaCorporalC=37.1, batimentoBpm=88, luminosidadeLux=280.0),
                           sinal(3, temperaturaCorporalC=99.0, batimentoBpm=999)])       # o mais novo nao vale: fica o anterior
    e = cli.corpo(cli.get("/cuidador/1/estado", cuidador))
    assert e["ultimosSinais"] == {"instante": (agora - timedelta(seconds=6)).isoformat(), "temperaturaCorporalC": 37.1,
                                  "batimentoBpm": 88}


def test_estado_sem_batimento_traz_so_a_temperatura(cli, cuidador, banco):
    agora = tempo.agora_utc()
    banco.gravar_leituras([{"instante_ingestao": agora, "user_id": 1, "device_id": "bridge-dev", "fonte": "wokwi",
                            "tipo_evento": "sinais.leitura", "schema_version": 3, "instante_origem": None, "conta_id": None,
                            "payload": {"temperaturaCorporalC": 36.8}}])
    s = cli.corpo(cli.get("/cuidador/1/estado", cuidador))["ultimosSinais"]
    assert (s["temperaturaCorporalC"], s["batimentoBpm"]) == (36.8, None)


def test_historico_do_proprio_idoso(cli, cuidador, historico_do_usuario_1):
    h = cli.corpo(cli.get("/cuidador/1/historico", cuidador))
    assert [c["estado"] for c in h["confirmacoes"]] == ["ESTOU_BEM"]
    assert set(h["confirmacoes"][0]) == {"instante", "tipo", "episodioId", "estado"}      # sem deviceId nem messageId
    assert len(h["alertas"]) == 1 and len(h["episodios"]) == 1 and "latitude" not in str(h)


def test_outra_pessoa_e_recusada(cli, cuidador):
    r = cli.get("/cuidador/2/historico", cuidador)
    assert r.status_code == 403 and r.get_json()["codigo"] == "fora_de_escopo"


def test_login_do_cuidador_exige_device_id(cli, contas):
    auth.criar_conta("cuidador1", "cuidador", [1], ["app"], "senha-cuidador")
    r = cli.post("/auth/login", {"schemaVersion": 3, "identificador": "cuidador1", "segredo": "senha-cuidador", "fonte": "app"})
    assert r.status_code == 400


def test_banco_fora_da_503(cli, cuidador, monkeypatch):
    def quebrado():
        raise ConnectionError("banco fora")
    monkeypatch.setattr(repositorios, "repo", quebrado)
    assert cli.get("/cuidador/1/estado", cuidador).status_code == 503


# ---------------------------------------------------------------- resumo
PERIODOS = const_borda.PERIODOS_RESUMO_CUIDADOR
CHAVES_DO_PONTO = {"instante", "atividade", "temperaturaCorporal", "batimento", "luzApp", "luzWokwi", "alertas"}
CHAVES_DA_MEDIDA = {"min", "media", "max"}


def _grade(periodo: str) -> list[datetime]:
    """Os buckets que a resposta tem de trazer para o relogio atual (o periodo acaba no fim do bucket em curso)."""
    bucket_s, dias = PERIODOS[periodo]["bucket_s"], PERIODOS[periodo]["dias"]
    fim = inicio_do_bucket(tempo.agora_utc(), bucket_s) + timedelta(seconds=bucket_s)
    return grade_de_buckets(fim - timedelta(days=dias), fim, bucket_s)


def _leitura(instante, fonte, tipo_evento, payload, user_id=1):
    return {"instante_ingestao": instante, "user_id": user_id, "device_id": "cel1" if fonte == "app" else "bridge-dev",
            "fonte": fonte, "tipo_evento": tipo_evento, "schema_version": 3, "instante_origem": None, "conta_id": None,
            "payload": payload}


def _do_celular(instante, user_id=1, magnitude=12.81, luminosidade=120.0):
    return _leitura(instante, "app", "telemetria", {"acelerometro": {"magnitude": magnitude},
                                                    "leitura_ambiente": {"luminosidade": luminosidade},
                                                    "localizacao": {"latitude": -16.6, "longitude": -49.2}}, user_id)


def _do_esp32(instante, temperatura=36.5, atividade=1.5, user_id=1, batimento=72, lux=300.0):
    sinais = {"temperaturaCorporalC": temperatura, "batimentoBpm": batimento, "luminosidadeLux": lux}
    return [_leitura(instante, "wokwi", "sinais.leitura", {k: v for k, v in sinais.items() if v is not None}, user_id),
            _leitura(instante, "wokwi", "imobilidade.leitura", {"value": atividade}, user_id)]


def _alerta(instante, tipo, user_id=1):
    return {"instante": instante, "user_id": user_id, "device_id": None, "tipo": tipo, "mensagem": "m", "dados": {},
            "episodio_id": None, "schema_version": 3}


def _resumo(cli, token, periodo="7d", usuario=1):
    r = cli.get(f"/cuidador/{usuario}/resumo?periodo={periodo}", token)
    assert r.status_code == 200
    return cli.corpo(r)


def test_resumo_de_7_dias_completo_com_atividade_do_celular(cli, cuidador, banco, relogio):
    grade = _grade("7d")
    banco.gravar_leituras([l for b in grade for l in [_do_celular(b), *_do_esp32(b)]])
    r = _resumo(cli, cuidador)
    assert (r["schemaVersion"], r["userId"], r["periodo"], r["bucketSegundos"]) == (1, 1, "7d", 21600)
    assert r["geradoEm"] == tempo.agora_utc().isoformat() and r["atividadeFonte"] == "app"
    assert [p["instante"] for p in r["pontos"]] == [b.isoformat() for b in grade] and len(r["pontos"]) == 28
    assert (r["inicio"], r["fim"]) == (grade[0].isoformat(), (grade[-1] + timedelta(hours=6)).isoformat())
    for p in r["pontos"]:
        assert set(p) == CHAVES_DO_PONTO and p["alertas"] == {}
        assert all(set(p[m]) == CHAVES_DA_MEDIDA for m in ("atividade", "temperaturaCorporal", "batimento", "luzApp", "luzWokwi"))
        assert p["atividade"]["media"] == pytest.approx(3.0)             # a do celular (|12,81 - 9,81|), nao a do ESP32 (1,5)
        assert p["temperaturaCorporal"]["media"] == 36.5 and p["batimento"]["media"] == 72
        assert p["luzApp"]["media"] == 120.0 and p["luzWokwi"]["media"] == 300.0     # cada lugar no seu campo, sem misturar


def test_resumo_de_15_dias_com_buracos_traz_todos_os_buckets_com_nulos(cli, cuidador, banco, relogio):
    grade = _grade("15d")
    sem_dado = set(grade[10:13])
    banco.gravar_leituras([_do_celular(b) for b in grade if b not in sem_dado])
    r = _resumo(cli, cuidador, "15d")
    assert r["bucketSegundos"] == 43200 and len(r["pontos"]) == 30
    for b, p in zip(grade, r["pontos"]):
        assert p["instante"] == b.isoformat()
        assert (p["atividade"] is None and p["luzApp"] is None) == (b in sem_dado)
        assert p["temperaturaCorporal"] is None and p["batimento"] is None and p["luzWokwi"] is None


def test_resumo_de_90_dias_sem_nenhum_dado(cli, cuidador, relogio):
    r = _resumo(cli, cuidador, "90d")
    assert r["bucketSegundos"] == 86400 and len(r["pontos"]) == 90 and r["atividadeFonte"] is None
    assert all(p["atividade"] is None and p["temperaturaCorporal"] is None and p["batimento"] is None
               and p["luzApp"] is None and p["luzWokwi"] is None and p["alertas"] == {} for p in r["pontos"])


@pytest.mark.parametrize("periodo, pontos", [("30d", 30), ("90d", 90)])
def test_resumo_de_um_dia_por_ponto_segue_o_dia_de_sao_paulo(cli, cuidador, banco, relogio, periodo, pontos):
    grade = _grade(periodo)
    banco.gravar_leituras([_do_celular(grade[-1])])
    r = _resumo(cli, cuidador, periodo)
    assert len(r["pontos"]) == pontos and grade[-1].isoformat().endswith("03:00:00+00:00")
    assert [p["instante"] for p in r["pontos"]] == [b.isoformat() for b in grade]
    assert r["pontos"][-1]["luzApp"]["media"] == 120.0 and r["pontos"][-2]["luzApp"] is None


def test_resumo_so_com_dados_do_esp32(cli, cuidador, banco, relogio):
    grade = _grade("7d")
    banco.gravar_leituras([l for b in grade for l in _do_esp32(b)])
    r = _resumo(cli, cuidador)
    assert r["atividadeFonte"] == "wokwi"
    assert all(p["luzApp"] is None and p["luzWokwi"]["media"] == 300.0 and p["atividade"]["media"] == 1.5
               and p["temperaturaCorporal"]["media"] == 36.5 and p["batimento"]["media"] == 72 for p in r["pontos"])


def test_resumo_luz_do_celular_e_do_esp32_nunca_se_misturam(cli, cuidador, banco, relogio):
    b = _grade("7d")[2]
    banco.gravar_leituras([_do_celular(b, luminosidade=10.0), _do_celular(b, luminosidade=30.0),
                           *_do_esp32(b, lux=500.0), *_do_esp32(b, lux=700.0, batimento=None)])
    p = _resumo(cli, cuidador)["pontos"][2]
    assert p["luzApp"] == {"min": 10.0, "media": 20.0, "max": 30.0}
    assert p["luzWokwi"] == {"min": 500.0, "media": 600.0, "max": 700.0}
    assert p["batimento"] == {"min": 72, "media": 72, "max": 72}                       # o evento sem batimento nao conta


def test_resumo_ignora_batimento_e_luz_invalidos(cli, cuidador, banco, relogio):
    b = _grade("7d")[1]
    banco.gravar_leituras([*_do_esp32(b, batimento=25, lux=-1.0), *_do_esp32(b, batimento=221), *_do_esp32(b, batimento=80)])
    p = _resumo(cli, cuidador)["pontos"][1]
    assert p["batimento"] == {"min": 80, "media": 80, "max": 80} and p["luzWokwi"]["min"] == 300.0


def test_resumo_celular_so_com_luz_nao_toma_o_lugar_da_atividade_do_esp32(cli, cuidador, banco, relogio):
    b = _grade("7d")[5]
    banco.gravar_leituras([_leitura(b, "app", "telemetria", {"leitura_ambiente": {"luminosidade": 80.0}}), *_do_esp32(b)])
    r = _resumo(cli, cuidador)
    assert r["atividadeFonte"] == "wokwi" and r["pontos"][5]["atividade"]["media"] == 1.5 and r["pontos"][5]["luzApp"]["media"] == 80.0


def test_resumo_alertas_no_mesmo_bucket_da_serie(cli, cuidador, banco, relogio):
    grade = _grade("7d")
    banco.gravar_leituras([_do_celular(grade[3])])
    for minutos, tipo in ((10, "alerta_temperatura_corporal_alta"), (20, "alerta_temperatura_corporal_alta"), (30, "alerta_imobilidade")):
        banco.gravar_alerta(_alerta(grade[3] + timedelta(minutes=minutos), tipo))
    banco.gravar_alerta(_alerta(grade[4], "alerta_luz_inadequada"))                    # primeiro instante do bucket seguinte
    banco.gravar_alerta(_alerta(grade[3], "alerta_luz_inadequada", user_id=2))         # de outra pessoa
    r = _resumo(cli, cuidador)
    assert r["pontos"][3]["alertas"] == {"alerta_temperatura_corporal_alta": 2, "alerta_imobilidade": 1}
    assert r["pontos"][4]["alertas"] == {"alerta_luz_inadequada": 1}
    assert all(p["alertas"] == {} for i, p in enumerate(r["pontos"]) if i not in (3, 4))


def test_resumo_conta_mais_alertas_que_o_limite_do_historico(cli, cuidador, banco, relogio):
    b = _grade("90d")[40]
    for _ in range(const_borda.HISTORICO_CUIDADOR_MAX + 10):
        banco.gravar_alerta(_alerta(b + timedelta(hours=2), "alerta_luz_inadequada"))
    assert _resumo(cli, cuidador, "90d")["pontos"][40]["alertas"] == {"alerta_luz_inadequada": const_borda.HISTORICO_CUIDADOR_MAX + 10}


def test_resumo_so_devolve_a_pessoa_do_token(cli, cuidador, banco, relogio):
    b = _grade("7d")[0]
    banco.gravar_leituras([_do_celular(b, luminosidade=100.0), _do_celular(b, user_id=2, luminosidade=999.0)])
    banco.gravar_alerta(_alerta(b, "alerta_luz_inadequada", user_id=2))
    r = _resumo(cli, cuidador)
    assert r["userId"] == 1 and r["pontos"][0]["luzApp"]["max"] == 100.0 and r["pontos"][0]["alertas"] == {}
    recusa = cli.get("/cuidador/2/resumo?periodo=7d", cuidador)
    assert recusa.status_code == 403 and recusa.get_json()["codigo"] == "fora_de_escopo"
    assert "999" not in recusa.get_data(as_text=True)


def test_resumo_nunca_traz_localizacao_nem_leitura_bruta(cli, cuidador, banco, relogio):
    b = _grade("7d")[0]
    banco.gravar_leituras([_do_celular(b), *_do_esp32(b)])
    r = cli.get("/cuidador/1/resumo?periodo=7d", cuidador)
    texto = json.dumps(cli.corpo(r)) + r.get_data(as_text=True)
    for proibido in ("localizacao", "latitude", "longitude", "payload", "deviceId", "device_id", "cel1", "bridge-dev"):
        assert proibido not in texto


def test_resumo_sem_token_e_papel_errado(cli, tokens, relogio):
    assert cli.get("/cuidador/1/resumo?periodo=7d", None).status_code == 401
    assert cli.get("/cuidador/1/resumo?periodo=7d", tokens["invalido"]).status_code == 401
    for papel in ("idoso", "dispositivo", "admin"):
        assert cli.get("/cuidador/1/resumo?periodo=7d", tokens[papel]).status_code == 403


@pytest.mark.parametrize("consulta", ["", "?periodo=", "?periodo=1d", "?periodo=7D", "?periodo=7", "?periodo=7d,15d", "?periodo=all",
                                      "?outro=7d", "?periodo=%27%3B--"])
def test_resumo_com_periodo_invalido_ou_ausente_e_400(cli, cuidador, consulta):
    r = cli.get(f"/cuidador/1/resumo{consulta}", cuidador)
    assert r.status_code == 400 and r.get_json()["status"] == "erro"
    assert "7d, 15d, 30d, 90d" in r.get_json()["mensagem"]


def test_resumo_periodo_invalido_nao_chega_ao_banco(cli, cuidador, monkeypatch):
    def quebrado():
        raise AssertionError("tocou no banco")
    monkeypatch.setattr(repositorios, "repo", quebrado)
    assert cli.get("/cuidador/1/resumo?periodo=1d", cuidador).status_code == 400


def test_resumo_com_banco_fora_da_503_curto(cli, cuidador, monkeypatch, capsys):
    def quebrado():
        raise ConnectionError("senha=segredo-do-banco")
    monkeypatch.setattr(repositorios, "repo", quebrado)
    r = cli.get("/cuidador/1/resumo?periodo=30d", cuidador)
    assert r.status_code == 503 and r.get_json() == {"status": "erro", "mensagem": "banco indisponivel"}
    assert "segredo-do-banco" not in capsys.readouterr().out


def test_resumo_sem_leitura_de_saude_no_log(cli, cuidador, banco, relogio, capsys):
    banco.gravar_leituras([_do_celular(_grade("7d")[0], magnitude=14.321, luminosidade=777.5), *_do_esp32(_grade("7d")[0], 39.123)])
    _resumo(cli, cuidador)
    saida = capsys.readouterr()
    assert not any(v in saida.out + saida.err for v in ("14.321", "777.5", "39.123"))
