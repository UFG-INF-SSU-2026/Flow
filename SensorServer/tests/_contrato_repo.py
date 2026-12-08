"""
O contrato do `Repo`, escrito uma vez e usado por dois lados: o banco falso (tests/unit/test_repo_contrato.py) e o
PostgreSQL real (tests/banco/test_contrato_repos.py, `pytest -m banco`). Se os dois passam, o falso e uma boa imitacao.
Cada funcao recebe um `repo` vazio.
"""
from datetime import datetime, timedelta, timezone

T0 = datetime(2026, 10, 19, 12, 0, 0, tzinfo=timezone.utc)


def _t(seg: int) -> datetime:
    return T0 + timedelta(seconds=seg)


def leitura(seg=0, user_id=1, fonte="app"):
    return {"instante_ingestao": _t(seg), "user_id": user_id, "device_id": "cel1", "fonte": fonte,
            "tipo_evento": "telemetria", "schema_version": 3, "instante_origem": None, "conta_id": "idoso1",
            "payload": {"x": seg, "acentuado": "luz inadequada ç"}}


def comando(msg="m1", seg=0, episodio="e1", tipo="queda.confirmacao_solicitada"):
    return {"criado_em": _t(seg), "user_id": 1, "device_id": None, "canal": "todos", "message_id": msg, "tipo": tipo,
            "payload": {"a": 1}, "expira_em": _t(seg + 7), "episodio_id": episodio}


def episodio(**extra):
    base = {"episodio_id": "e1", "user_id": 1, "device_id": None, "tipo": "IMOBILIDADE_PROLONGADA",
            "estado": "aguardando_confirmacao", "aberto_em": T0, "atualizado_em": T0, "encerrado_em": None,
            "motivo_encerramento": None, "dados": {"timeout_s": 5}}
    base.update(extra)
    return base


def leituras_em_lote_e_recentes(repo):
    assert repo.gravar_leituras([leitura(i) for i in range(3)]) == 3
    assert repo.gravar_leituras([]) == 0
    lidas = repo.ler_leituras_recentes(T0)
    assert [l["payload"]["x"] for l in lidas] == [0, 1, 2] and [l["id"] for l in lidas] == sorted(l["id"] for l in lidas)
    assert lidas[0]["payload"]["acentuado"] == "luz inadequada ç" and lidas[0]["conta_id"] == "idoso1"
    assert [l["payload"]["x"] for l in repo.ler_leituras_recentes(_t(1))] == [1, 2]
    assert [l["payload"]["x"] for l in repo.ler_leituras_recentes(T0, antes_de=_t(2))] == [0, 1]
    assert [l["payload"]["x"] for l in repo.ler_leituras_recentes(T0, limite=2)] == [1, 2]     # as mais recentes


def listar_leituras_mais_recentes_primeiro_com_filtro_e_limite(repo):
    repo.gravar_leituras([leitura(0, user_id=1), leitura(1, user_id=2), leitura(2, user_id=1), leitura(3, user_id=2)])
    assert [l["payload"]["x"] for l in repo.listar_leituras()] == [3, 2, 1, 0]                 # mais novas primeiro
    assert [l["payload"]["x"] for l in repo.listar_leituras(user_id=1)] == [2, 0]
    assert [l["payload"]["x"] for l in repo.listar_leituras(limite=2)] == [3, 2]
    assert [l["payload"]["x"] for l in repo.listar_leituras(user_id=2, limite=1)] == [3]
    assert repo.listar_leituras(user_id=9) == []


def lote_com_linha_invalida_nao_grava_nenhuma(repo, excecao):
    import pytest
    with pytest.raises(excecao):
        repo.gravar_leituras([leitura(0), leitura(1, fonte="outra")])
    assert repo.ler_leituras_recentes(T0) == []


def comando_e_idempotente_pelo_message_id(repo):
    ids = [repo.gravar_comando(comando(f"m{i}", i)) for i in range(3)]
    assert ids == sorted(ids) and None not in ids
    assert repo.gravar_comando(comando("m1", 1)) is None                  # mesmo message_id: nada regravado
    achados = repo.listar_comandos_de_episodios(["e1"])
    assert [c["message_id"] for c in achados] == ["m0", "m1", "m2"]
    assert repo.listar_comandos_de_episodios([]) == [] and repo.listar_comandos_de_episodios(["outro"]) == []


def alerta_e_confirmacao_voltam_com_id(repo):
    a = repo.gravar_alerta({"instante": T0, "user_id": 1, "device_id": "cel1", "tipo": "imobilidade",
                            "mensagem": "parado", "dados": {"k": 1}, "episodio_id": None, "schema_version": 3})
    c = repo.gravar_confirmacao({"instante": T0, "user_id": 1, "tipo": "episodio.aberto", "dados": {"k": 2},
                                 "episodio_id": "e1", "message_id": "m1", "schema_version": 3})
    assert isinstance(a, int) and isinstance(c, int)


def episodio_upsert_preserva_encerramento_e_funde_dados(repo):
    repo.gravar_episodio(episodio())
    repo.gravar_episodio(episodio(estado="encerrado", tipo="DESCONHECIDO", atualizado_em=_t(5), encerrado_em=_t(5),
                                  motivo_encerramento="CONFIRMADO", dados={"extra": 1}))
    repo.gravar_episodio(episodio(estado="encerrado", atualizado_em=_t(6), dados={}))   # nao apaga o motivo ja gravado
    (e,) = repo.listar_episodios_recentes(T0 - timedelta(days=1))
    assert (e["estado"], e["tipo"], e["motivo_encerramento"], e["encerrado_em"]) == (
        "encerrado", "IMOBILIDADE_PROLONGADA", "CONFIRMADO", _t(5))
    assert e["dados"] == {"timeout_s": 5, "extra": 1}


def episodios_recentes_incluem_os_abertos_de_qualquer_idade(repo):
    repo.gravar_episodio(episodio(episodio_id="velho-aberto", aberto_em=T0 - timedelta(days=3),
                                  atualizado_em=T0 - timedelta(days=3)))
    repo.gravar_episodio(episodio(episodio_id="velho-encerrado", estado="encerrado", aberto_em=T0 - timedelta(days=3),
                                  atualizado_em=T0 - timedelta(days=3), encerrado_em=T0 - timedelta(days=3)))
    repo.gravar_episodio(episodio(episodio_id="novo-encerrado", estado="encerrado", aberto_em=_t(-10), atualizado_em=_t(-5),
                                  encerrado_em=_t(-5)))
    achados = repo.listar_episodios_recentes(T0 - timedelta(hours=1))
    assert [e["episodio_id"] for e in achados] == ["velho-aberto", "novo-encerrado"]


def estado_do_dispositivo_upsert_e_leitura_por_device(repo):
    def estado(user, seg, valor):
        return {"user_id": user, "device_id": "bridge-dev", "atualizado_em": _t(seg), "versao_regra": 1,
                "estado": {"estado_atual": valor}}
    repo.gravar_estado_dispositivo(estado(1, 0, "NORMAL"))
    repo.gravar_estado_dispositivo(estado(1, 1, "ALERTA"))
    repo.gravar_estado_dispositivo(estado(2, 2, "NORMAL"))
    assert repo.ler_estado_por_dispositivo("bridge-dev")["user_id"] == 2             # o atualizado por ultimo
    assert repo.ler_estado_por_dispositivo("nenhum") is None
    repo.gravar_estado_dispositivo(estado(2, 3, "ALERTA"))
    assert repo.ler_estado_por_dispositivo("bridge-dev")["estado"] == {"estado_atual": "ALERTA"}


def transacao_e_tudo_ou_nada(repo):
    import pytest
    with repo.transacao() as tx:
        tx.gravar_episodio(episodio())
        tx.gravar_comando(comando())
    with pytest.raises(RuntimeError):
        with repo.transacao() as tx:
            tx.gravar_episodio(episodio(episodio_id="e2"))
            tx.gravar_comando(comando("m9", episodio="e2"))
            raise RuntimeError("falha no meio")
    assert [e["episodio_id"] for e in repo.listar_episodios_recentes(T0 - timedelta(days=1))] == ["e1"]
    assert repo.listar_comandos_de_episodios(["e2"]) == []


def contas_e_sessoes(repo):
    conta = {"id": "idoso1", "papel": "idoso", "user_ids": [1], "fontes": ["app"], "hash": "scrypt$aa$bb", "criada_em": T0}
    assert repo.criar_conta(conta) is True
    assert repo.criar_conta({**conta, "hash": "outro"}) is False                      # duplicada: recusada, nada muda
    assert repo.buscar_conta("idoso1") == {**conta, "device_ids": []} and repo.buscar_conta("nenhuma") is None
    bridge = {"id": "bridge1", "papel": "dispositivo", "user_ids": [1], "fontes": ["wokwi"], "device_ids": ["esp32-1", "esp32-2"],
              "hash": "scrypt$cc$dd", "criada_em": T0}
    assert repo.criar_conta(bridge) is True and repo.buscar_conta("bridge1") == bridge       # device_ids vai e volta

    def sessao(token, seg):
        return {"token_hash": token, "conta_id": "idoso1", "fonte": "app", "device_id": "cel1", "expira_em": _t(seg)}
    repo.gravar_sessao(sessao("a", 10))
    repo.gravar_sessao(sessao("b", 20))
    repo.gravar_sessao(sessao("c", 30))
    assert repo.consumir_sessao("a") == sessao("a", 10)
    assert repo.consumir_sessao("a") is None                                           # uso unico
    assert repo.podar_sessoes(_t(20)) == 1                                             # "b" venceu (expira_em <= agora)
    assert repo.consumir_sessao("b") is None and repo.consumir_sessao("c") == sessao("c", 30)


def podar_historico_apaga_so_o_velho_e_nunca_episodio_aberto(repo):
    corte = _t(100)
    for seg in (50, 150):
        repo.gravar_alerta({"instante": _t(seg), "user_id": 1, "device_id": None, "tipo": "luz", "mensagem": "m",
                            "dados": {}, "episodio_id": None, "schema_version": 3})
        repo.gravar_confirmacao({"instante": _t(seg), "user_id": 1, "tipo": "push.ack", "dados": {}, "episodio_id": None,
                                 "message_id": None, "schema_version": 3})
    repo.gravar_comando(comando("velho", seg=50, episodio="e1"))
    repo.gravar_comando(comando("novo", seg=150, episodio="e1"))
    repo.gravar_episodio(episodio(episodio_id="velho-encerrado", estado="encerrado", atualizado_em=_t(50), encerrado_em=_t(50)))
    repo.gravar_episodio(episodio(episodio_id="velho-aberto", estado="aberto", atualizado_em=_t(50)))
    repo.gravar_episodio(episodio(episodio_id="novo-encerrado", estado="encerrado", atualizado_em=_t(150), encerrado_em=_t(150)))
    repo.gravar_leituras([leitura(50)])
    assert repo.podar_historico(corte) == {"alertas": 1, "confirmacoes": 1, "comandos_push": 1, "episodios": 1}
    assert repo.podar_historico(corte) == {"alertas": 0, "confirmacoes": 0, "comandos_push": 0, "episodios": 0}   # repetir nao apaga mais
    restantes = {e["episodio_id"] for e in repo.listar_episodios_recentes(T0 - timedelta(days=1))}
    assert restantes == {"velho-aberto", "novo-encerrado"}
    assert [c["message_id"] for c in repo.listar_comandos_de_episodios(["e1"])] == ["novo"]
    assert len(repo.ler_leituras_recentes(T0)) == 1                       # `leituras` nao e tocada por este metodo


def historico_e_ultimas_comunicacoes_do_usuario(repo):
    repo.gravar_leituras([leitura(0), leitura(5), {**leitura(3), "device_id": "esp32"}, leitura(9, user_id=2)])
    com = repo.ultimas_comunicacoes(1, T0)
    assert [(c["device_id"], c["instante"]) for c in com] == [("cel1", _t(5)), ("esp32", _t(3))]
    assert set(com[0]) == {"device_id", "fonte", "instante"}                         # nunca o payload
    assert repo.ultimas_comunicacoes(1, _t(6)) == []
    for seg in (10, 20, 30):
        repo.gravar_alerta({"instante": _t(seg), "user_id": 1, "device_id": "cel1", "tipo": "luz", "mensagem": f"m{seg}",
                            "dados": {"segredo": 1}, "episodio_id": None, "schema_version": 3})
    repo.gravar_alerta({"instante": _t(40), "user_id": 2, "device_id": None, "tipo": "luz", "mensagem": "outro",
                        "dados": {}, "episodio_id": None, "schema_version": 3})
    repo.gravar_confirmacao({"instante": _t(15), "user_id": 1, "tipo": "episodio.encerrado",
                             "dados": {"resultado": "EXPIRADO"}, "episodio_id": "e1", "message_id": None, "schema_version": 3})
    repo.gravar_episodio(episodio(episodio_id="velho-aberto", estado="aberto", atualizado_em=T0 - timedelta(days=200)))
    repo.gravar_episodio(episodio(episodio_id="e1", estado="encerrado", atualizado_em=_t(15), encerrado_em=_t(15),
                                  motivo_encerramento="EXPIRADO"))
    h = repo.historico_do_usuario(1, T0, 2)
    assert [a["mensagem"] for a in h["alertas"]] == ["m30", "m20"] and "dados" not in h["alertas"][0]
    assert h["confirmacoes"][0]["dados"] == {"resultado": "EXPIRADO"}
    assert [e["episodio_id"] for e in h["episodios"]] == ["e1", "velho-aberto"]          # aberto de qualquer idade
    assert repo.historico_do_usuario(3, T0, 10) == {"alertas": [], "confirmacoes": [], "episodios": []}


TODOS = [leituras_em_lote_e_recentes, listar_leituras_mais_recentes_primeiro_com_filtro_e_limite,
         comando_e_idempotente_pelo_message_id, alerta_e_confirmacao_voltam_com_id,
         episodio_upsert_preserva_encerramento_e_funde_dados, episodios_recentes_incluem_os_abertos_de_qualquer_idade,
         estado_do_dispositivo_upsert_e_leitura_por_device, transacao_e_tudo_ou_nada, contas_e_sessoes,
         podar_historico_apaga_so_o_velho_e_nunca_episodio_aberto, historico_e_ultimas_comunicacoes_do_usuario]


# ---- resumo (serie agregada e alertas por bucket) ----------------------------------------------------------------------
# Os buckets comecam na meia-noite de America/Sao_Paulo (03:00 UTC); BASE e a meia-noite local de 2026-10-19.
BASE = datetime(2026, 10, 19, 3, 0, 0, tzinfo=timezone.utc)
SEIS_HORAS, DOZE_HORAS, UM_DIA = 6 * 3600, 12 * 3600, 86400


def _h(horas: float) -> datetime:
    return BASE + timedelta(hours=horas)


def _bruta(horas, fonte, tipo_evento, payload, user_id=1):
    return {"instante_ingestao": _h(horas), "user_id": user_id, "device_id": "d1", "fonte": fonte,
            "tipo_evento": tipo_evento, "schema_version": 3, "instante_origem": None, "conta_id": None, "payload": payload}


def _app(horas, magnitude=None, luminosidade=None, user_id=1):
    """Telemetria do celular, com o bloco de localizacao que nunca pode sair no resumo."""
    payload = {"localizacao": {"latitude": -16.6, "longitude": -49.2}}
    if magnitude is not None:
        payload["acelerometro"] = {"magnitude": magnitude}
    if luminosidade is not None:
        payload["leitura_ambiente"] = {"luminosidade": luminosidade}
    return _bruta(horas, "app", "telemetria", payload, user_id)


def _temperatura(horas, valor, user_id=1):
    return _bruta(horas, "wokwi", "sinais.leitura", {"temperaturaCorporalC": valor}, user_id)


def _sinais(horas, user_id=1, **payload):
    """sinais.leitura do ESP32 com os campos dados (temperaturaCorporalC, batimentoBpm, luminosidadeLux)."""
    return _bruta(horas, "wokwi", "sinais.leitura", payload, user_id)


def _imobilidade(horas, valor, user_id=1):
    return _bruta(horas, "wokwi", "imobilidade.leitura", {"value": valor}, user_id)


def _alerta(horas, tipo, user_id=1):
    return {"instante": _h(horas), "user_id": user_id, "device_id": None, "tipo": tipo, "mensagem": "m", "dados": {},
            "episodio_id": None, "schema_version": 3}


COLUNAS_DA_SERIE = {"instante", "fonte", "temperatura_corporal", "batimento", "atividade", "luz"}


def _medida(contagem, minimo, media, maximo):
    import pytest
    return {"contagem": contagem, "min": pytest.approx(minimo), "media": pytest.approx(media), "max": pytest.approx(maximo)}


def serie_resume_cada_fonte_no_seu_bucket(repo):
    repo.gravar_leituras([
        _app(1, magnitude=12.81, luminosidade=100), _app(2, magnitude=8.81, luminosidade=300),      # atividade = |modulo - 9,81|
        _temperatura(1, 36.0), _temperatura(2, 38.0), _imobilidade(3, 0.5), _imobilidade(4, 1.5),
        _app(7, luminosidade=50),                                                                      # so luz, no bucket seguinte
        _app(1, magnitude=11.81, luminosidade=10, user_id=2)])                                         # de outra pessoa
    serie = repo.serie_agregada(1, _h(0), _h(24), SEIS_HORAS)
    assert [(l["instante"], l["fonte"]) for l in serie] == [(_h(0), "app"), (_h(0), "wokwi"), (_h(6), "app")]
    assert all(set(l) == COLUNAS_DA_SERIE for l in serie)                                              # nunca o payload
    celular, esp32, depois = serie
    assert celular["atividade"] == _medida(2, 1.0, 2.0, 3.0) and celular["luz"] == _medida(2, 100, 200, 300)
    assert celular["temperatura_corporal"] is None
    assert esp32["temperatura_corporal"] == _medida(2, 36.0, 37.0, 38.0) and esp32["atividade"] == _medida(2, 0.5, 1.0, 1.5)
    assert esp32["luz"] is None and esp32["batimento"] is None and celular["batimento"] is None
    assert depois["luz"] == _medida(1, 50, 50, 50) and depois["atividade"] is None


def serie_resume_batimento_e_luz_do_esp32_separada_da_do_celular(repo):
    repo.gravar_leituras([
        _sinais(1, temperaturaCorporalC=36.0, batimentoBpm=60, luminosidadeLux=200.0),
        _sinais(2, temperaturaCorporalC=36.0, batimentoBpm=100, luminosidadeLux=400.0),
        _sinais(2, batimentoBpm=30), _sinais(2, batimentoBpm=220),                                    # 30 e 220 valem
        _sinais(3, batimentoBpm=29), _sinais(3, batimentoBpm=221), _sinais(3, batimentoBpm="80"),     # fora da faixa, texto
        _sinais(3, batimentoBpm=True), _sinais(3, luminosidadeLux=-1.0), _sinais(3, luminosidadeLux="9"),
        _bruta(3, "wokwi", "imobilidade.leitura", {"batimentoBpm": 70, "luminosidadeLux": 70.0}),     # so do sinais.leitura
        _bruta(3, "app", "sinais.leitura", {"batimentoBpm": 70, "luminosidadeLux": 70.0}),           # batimento so do wokwi
        _app(1, luminosidade=10), _app(2, luminosidade=30),
        _sinais(1, batimentoBpm=90, luminosidadeLux=999.0, user_id=2)])                               # de outra pessoa
    celular, esp32 = repo.serie_agregada(1, _h(0), _h(24), SEIS_HORAS)
    assert (celular["fonte"], esp32["fonte"]) == ("app", "wokwi")
    assert celular["luz"] == _medida(2, 10, 20, 30) and celular["batimento"] is None
    assert esp32["luz"] == _medida(2, 200, 300, 400)                       # nunca misturada com a do celular
    assert esp32["batimento"] == _medida(4, 30, 102.5, 220)
    assert esp32["temperatura_corporal"] == _medida(2, 36.0, 36.0, 36.0)


def serie_so_conta_o_valido_e_so_o_intervalo_pedido(repo):
    repo.gravar_leituras([
        _imobilidade(1, -1.0), _imobilidade(1, 200.0), _imobilidade(1, "x"), _imobilidade(1, True),   # sentinela, acima, tipo errado
        _imobilidade(1, 0.0), _imobilidade(1, 160.0), _imobilidade(1, 2.0),                           # 0 e 160 valem
        _temperatura(1, 25.0), _temperatura(1, 44.0), _temperatura(1, "37"),                          # fora da faixa, texto
        _temperatura(1, 30.0), _temperatura(1, 43.0), _temperatura(1, 36.5),                          # 30 e 43 valem
        _bruta(1, "wokwi", "imobilidade.decisao", {"value": 5.0}),                                    # evento que nao entra
        _bruta(1, "app", "sinais.leitura", {"temperaturaCorporalC": 36.0}),                          # temperatura so do wokwi
        _app(1, magnitude=200.0, luminosidade=-5), _app(1, luminosidade="abc"),                       # app: tudo invalido, sem linha
        _bruta(1, "app", "telemetria", {"acelerometro": 5, "leitura_ambiente": []}),
        _temperatura(-1, 36.0), _temperatura(24, 36.0),                                               # antes do inicio e no fim: fora
        _temperatura(1, 36.0, user_id=2)])
    serie = repo.serie_agregada(1, _h(0), _h(24), SEIS_HORAS)
    assert [(l["instante"], l["fonte"]) for l in serie] == [(_h(0), "wokwi")]
    assert serie[0]["atividade"] == _medida(3, 0.0, 54.0, 160.0)
    assert serie[0]["temperatura_corporal"] == _medida(3, 30.0, 36.5, 43.0) and serie[0]["luz"] is None


def serie_sem_leitura_do_usuario_e_vazia(repo):
    assert repo.serie_agregada(1, _h(0), _h(24), SEIS_HORAS) == []
    repo.gravar_leituras([_app(1, magnitude=11.0, luminosidade=5, user_id=2)])
    assert repo.serie_agregada(1, _h(0), _h(24), SEIS_HORAS) == []


def serie_de_um_dia_segue_o_dia_de_sao_paulo(repo):
    """23:59:59 local ainda e o dia anterior; a meia-noite local abre o dia (03:00 UTC, nao 00:00 UTC)."""
    repo.gravar_leituras([_app(-1 / 3600, luminosidade=1), _app(0, luminosidade=2), _app(23.99, luminosidade=4), _app(24, luminosidade=8)])
    por_dia = repo.serie_agregada(1, _h(-24), _h(48), UM_DIA)
    assert [(l["instante"], l["luz"]["contagem"]) for l in por_dia] == [(_h(-24), 1), (_h(0), 2), (_h(24), 1)]
    assert por_dia[1]["luz"]["media"] == 3.0
    por_meio_dia = repo.serie_agregada(1, _h(-24), _h(48), DOZE_HORAS)
    assert [l["instante"] for l in por_meio_dia] == [_h(-12), _h(0), _h(12), _h(24)]


def alertas_sao_contados_por_bucket_e_tipo_sem_limite(repo):
    for horas, tipo, n in ((1, "alerta_luz_inadequada", 2), (1, "alerta_temperatura_corporal_alta", 2), (2, "alerta_imobilidade", 1),
                           (6, "alerta_luz_inadequada", 1), (13, "alerta_luz_inadequada", 200)):
        for _ in range(n):
            repo.gravar_alerta(_alerta(horas, tipo))
    for alerta in (_alerta(1, "alerta_luz_inadequada", user_id=2), _alerta(-1, "alerta_luz_inadequada"),
                   _alerta(24, "alerta_luz_inadequada")):     # outra pessoa, antes, no fim
        repo.gravar_alerta(alerta)
    contagem = repo.contar_alertas(1, _h(0), _h(24), SEIS_HORAS)
    assert [(c["instante"], c["tipo"], c["contagem"]) for c in contagem] == [
        (_h(0), "alerta_imobilidade", 1), (_h(0), "alerta_luz_inadequada", 2), (_h(0), "alerta_temperatura_corporal_alta", 2),
        (_h(6), "alerta_luz_inadequada", 1), (_h(12), "alerta_luz_inadequada", 200)]                                        # 200 num bucket so: acima do limite do historico (150)
    assert all(set(c) == {"instante", "tipo", "contagem"} for c in contagem)
    por_dia = repo.contar_alertas(1, _h(0), _h(24), UM_DIA)
    assert [(c["instante"], c["tipo"], c["contagem"]) for c in por_dia] == [
        (_h(0), "alerta_imobilidade", 1), (_h(0), "alerta_luz_inadequada", 203), (_h(0), "alerta_temperatura_corporal_alta", 2)]


def ultimos_sinais_pegam_o_evento_valido_mais_recente(repo):
    assert repo.ultimos_sinais(1, _h(-48)) is None
    repo.gravar_leituras([
        _sinais(1, temperaturaCorporalC=36.6, batimentoBpm=70, luminosidadeLux=300.0),
        _sinais(2, temperaturaCorporalC=37.2, batimentoBpm=88),
        _sinais(3, temperaturaCorporalC=99.0, batimentoBpm=999),                 # nada valido: nao conta
        _sinais(3.5, luminosidadeLux=50.0),                                    # so luz: nao conta
        _imobilidade(4, 0.5), _app(4, luminosidade=10),                        # outros eventos: nao contam
        _sinais(5, temperaturaCorporalC=36.0, batimentoBpm=60, user_id=2)])    # de outra pessoa
    u = repo.ultimos_sinais(1, _h(-48))
    assert u == {"instante": _h(2), "temperatura_corporal": 37.2, "batimento": 88}
    repo.gravar_leituras([_sinais(6, temperaturaCorporalC=36.9)])             # sem batimento
    assert repo.ultimos_sinais(1, _h(-48)) == {"instante": _h(6), "temperatura_corporal": 36.9, "batimento": None}
    assert repo.ultimos_sinais(1, _h(7)) is None                                # nada desde
    repo.gravar_leituras([_sinais(8, temperaturaCorporalC=50.0, batimentoBpm=75)])
    assert repo.ultimos_sinais(1, _h(7)) == {"instante": _h(8), "temperatura_corporal": None, "batimento": 75}


def alertas_sem_ocorrencia_devolvem_lista_vazia(repo):
    assert repo.contar_alertas(1, _h(0), _h(24), SEIS_HORAS) == []
    repo.gravar_alerta(_alerta(1, "alerta_luz_inadequada", user_id=2))
    assert repo.contar_alertas(1, _h(0), _h(24), SEIS_HORAS) == []


RESUMO = [serie_resume_cada_fonte_no_seu_bucket, serie_resume_batimento_e_luz_do_esp32_separada_da_do_celular,
          ultimos_sinais_pegam_o_evento_valido_mais_recente, serie_so_conta_o_valido_e_so_o_intervalo_pedido,
          serie_sem_leitura_do_usuario_e_vazia, serie_de_um_dia_segue_o_dia_de_sao_paulo,
          alertas_sao_contados_por_bucket_e_tipo_sem_limite, alertas_sem_ocorrencia_devolvem_lista_vazia]
