"""
Regra de sinais vitais (temperatura corporal): contrato, faixa plausivel, deduplicacao propria, roteamento no nucleo,
alerta (debounce, um so por condicao, rearme), restauracao e ausencia do valor nos logs.
"""
from datetime import datetime, timedelta, timezone

import pytest

from analise import api, const as const_analise, nucleo, regra_queda, regra_sinais
from comum import const as const_comum, contratos

T0 = datetime(2026, 10, 14, 12, 0, 0, tzinfo=timezone.utc)
LIMIAR = const_analise.TEMPERATURA_CORPORAL_LIMIAR_C
ALTA = 38.7319       # valores "esquisitos": se aparecerem num log, o teste acha
NORMAL = 36.4187


def em(segundos: float) -> datetime:
    return T0 + timedelta(seconds=segundos)


def sinal(seq, temperatura, **extra) -> dict:
    p = {"schemaVersion": const_comum.SCHEMA_VERSION_WOKWI, "eventType": "sinais.leitura", "deviceId": "bridge-dev",
         "entityId": "idoso-sim", "eventTimeMs": seq * 3000, "sequence": seq, "temperaturaCorporalC": temperatura}
    p.update(extra)
    return p


def leitura(t, seq, temperatura, user_id=1, **extra) -> nucleo.Leitura:
    return nucleo.Leitura(em(t), user_id, "bridge-dev", "wokwi", sinal(seq, temperatura, **extra),
                          const_comum.SCHEMA_VERSION_WOKWI)


def imobilidade(t, seq, value=0.3) -> nucleo.Leitura:
    p = {"schemaVersion": const_comum.SCHEMA_VERSION_WOKWI, "eventType": "imobilidade.leitura", "deviceId": "bridge-dev",
         "entityId": "idoso-sim", "eventTimeMs": seq * 1000, "sequence": seq, "value": value, "valueMax": value,
         "unit": "m/s2", "state": "NORMAL"}
    return nucleo.Leitura(em(t), 1, "bridge-dev", "wokwi", p, const_comum.SCHEMA_VERSION_WOKWI)


def motivos(d) -> list[str]:
    return [x.motivo for x in d.descartes]


@pytest.fixture
def estado():
    return nucleo.novo_estado()


# ------------------------------------------------------------------ contrato
class TestContrato:
    def test_obrigatorios(self):
        assert set(contratos.obrigatorios("wokwi-sinais")) == {
            "eventType", "deviceId", "entityId", "eventTimeMs", "sequence", "temperaturaCorporalC"}

    def test_sem_a_temperatura_corporal_e_invalido(self):
        p = sinal(1, NORMAL)
        del p["temperaturaCorporalC"]
        assert contratos.validar("wokwi-sinais", p)

    @pytest.mark.parametrize("ruim", ["36.5", True, None, [36.5]])
    def test_tipo_errado_da_temperatura_corporal(self, ruim):
        assert contratos.validar("wokwi-sinais", sinal(1, ruim))

    def test_campo_comum_ausente(self):
        p = sinal(1, NORMAL)
        del p["deviceId"]
        assert contratos.validar("wokwi-sinais", p)

    def test_a_telemetria_de_imobilidade_nao_aceita_o_evento_de_sinais(self):
        assert contratos.validar("wokwi-telemetria", sinal(1, NORMAL))

    def test_alerta_do_servidor_obedece_ao_contrato(self):
        alerta = _alerta_depois_de(regra_sinais.EstadoSinais(), [ALTA, ALTA])
        assert alerta is not None and contratos.validar("alerta-sinais", alerta) == []


def _alerta_depois_de(estado, temperaturas, user_id=1, a_partir=1):
    """Avalia a sequencia pela regra (sem o nucleo) e devolve o ultimo alerta emitido (ou None)."""
    ultimo = None
    for seq, t in enumerate(temperaturas, start=a_partir):
        ultimo = regra_sinais.avaliar_regra(user_id, sinal(seq, t), estado=estado) or ultimo
    return ultimo


# ------------------------------------------------------------------ faixa plausivel
class TestFaixa:
    @pytest.mark.parametrize("t", [const_analise.TEMPERATURA_CORPORAL_MIN_C, 36.5, const_analise.TEMPERATURA_CORPORAL_MAX_C])
    def test_dentro_da_faixa(self, t):
        regra_sinais.validar_evento(sinal(1, t))

    @pytest.mark.parametrize("t", [29.9, 43.1, -127, 85, 125])
    def test_fora_da_faixa(self, t):
        with pytest.raises(regra_sinais.EventoInvalido):
            regra_sinais.validar_evento(sinal(1, t))

    def test_fora_da_faixa_vira_descarte_semantico(self, estado):
        d = nucleo.processar_leitura(estado, leitura(0, 1, 85))
        assert motivos(d) == [nucleo.DESCARTE_SEMANTICA] and not d.alertas

    def test_estrutura_invalida_vira_descarte_de_estrutura(self, estado):
        p = sinal(1, NORMAL)
        del p["temperaturaCorporalC"]
        d = nucleo.processar_leitura(estado, nucleo.Leitura(em(0), 1, "bridge-dev", "wokwi", p, const_comum.SCHEMA_VERSION_WOKWI))
        assert motivos(d) == [nucleo.DESCARTE_ESTRUTURA]


# ------------------------------------------------------------------ deduplicacao
class TestDeduplicacao:
    def test_repetido_e_atrasado_sao_duplicados(self, estado):
        assert motivos(nucleo.processar_leitura(estado, leitura(0, 5, NORMAL))) == []
        assert motivos(nucleo.processar_leitura(estado, leitura(1, 5, NORMAL))) == [nucleo.DESCARTE_DUPLICADA]
        assert motivos(nucleo.processar_leitura(estado, leitura(2, 4, NORMAL))) == [nucleo.DESCARTE_DUPLICADA]
        assert motivos(nucleo.processar_leitura(estado, leitura(3, 6, NORMAL))) == []

    def test_independe_da_imobilidade(self, estado):
        """O contador do firmware e um so, mas cada regra deduplica os seus eventos: a imobilidade em sequence 10 nao faz
        o sinal de sequence 7 ser duplicado, nem o contrario."""
        nucleo.processar_leitura(estado, imobilidade(0, 10))
        assert motivos(nucleo.processar_leitura(estado, leitura(1, 7, NORMAL))) == []
        assert motivos(nucleo.processar_leitura(estado, imobilidade(2, 11))) == []
        assert motivos(nucleo.processar_leitura(estado, leitura(3, 8, NORMAL))) == []

    def test_por_usuario_e_dispositivo(self, estado):
        nucleo.processar_leitura(estado, leitura(0, 5, NORMAL, user_id=1))
        assert motivos(nucleo.processar_leitura(estado, leitura(1, 5, NORMAL, user_id=2))) == []

    def test_reinicio_do_firmware_recomeca_a_contagem(self, estado):
        nucleo.processar_leitura(estado, leitura(0, 50, ALTA, eventTimeMs=150_000))
        d = nucleo.processar_leitura(estado, leitura(1, 1, ALTA, eventTimeMs=3_000))     # contador e relogio da placa recuaram
        assert motivos(d) == []
        assert estado.sinais.estados[(1, "bridge-dev")].leituras_fora_do_limiar == 1     # contagem anterior esquecida


# ------------------------------------------------------------------ roteamento
class TestRoteamento:
    def test_sinal_valido_nao_vira_descarte_nem_alimenta_imobilidade_resumo_ou_queda(self, estado, monkeypatch):
        chamadas = []
        monkeypatch.setattr(regra_queda, "avaliar", lambda *a, **k: chamadas.append(a))
        d = nucleo.processar_leitura(estado, leitura(0, 1, NORMAL))
        assert d.descartes == [] and d.alertas == [] and d.estados == [] and d.comandos == []
        assert estado.imobilidade.estados == {} and chamadas == []

    def test_sinal_nao_dispara_queda_nem_com_alerta(self, estado, monkeypatch):
        chamadas = []
        monkeypatch.setattr(regra_queda, "avaliar", lambda *a, **k: chamadas.append(a))
        total = nucleo.processar_lote(estado, [leitura(0, 1, ALTA), leitura(3, 2, ALTA)])
        assert len(total.alertas) == 1 and total.comandos == [] and chamadas == []

    def test_imobilidade_segue_como_antes(self, estado):
        d = nucleo.processar_leitura(estado, imobilidade(0, 1))
        assert d.descartes == [] and len(d.estados) == 1 and (1, "bridge-dev") in estado.imobilidade.estados

    def test_event_type_desconhecido_continua_descartado_como_estrutura(self, estado):
        d = nucleo.processar_leitura(estado, leitura(0, 1, NORMAL, eventType="batimento.leitura"))
        assert motivos(d) == [nucleo.DESCARTE_ESTRUTURA]

    def test_falha_inesperada_na_regra_e_contada_e_nao_derruba(self, estado, monkeypatch):
        def quebra(*_a, **_k):
            raise RuntimeError("bug")
        monkeypatch.setattr(regra_sinais, "avaliar_regra", quebra)
        assert motivos(nucleo.processar_leitura(estado, leitura(0, 1, ALTA))) == [nucleo.DESCARTE_FALHA]


# ------------------------------------------------------------------ alerta
class TestAlerta:
    def test_o_limiar_dispara_e_so_depois_do_debounce(self, estado):
        d1 = nucleo.processar_leitura(estado, leitura(0, 1, LIMIAR))
        assert d1.alertas == []
        (alerta,) = nucleo.processar_leitura(estado, leitura(3, 2, LIMIAR)).alertas
        assert alerta.tipo == "temperatura_corporal_alta" and alerta.schema_version == const_comum.SCHEMA_VERSION_WOKWI
        assert alerta.user_id == 1 and alerta.device_id == "bridge-dev" and alerta.instante == em(3)
        assert alerta.dados["tipo"] == "alerta_temperatura_corporal_alta"
        assert alerta.dados["limiarC"] == LIMIAR and alerta.dados["sequence"] == 2 and alerta.dados["eventTimeMs"] == 6000
        assert alerta.dados["temperaturaCorporalC"] == LIMIAR
        assert alerta.como_linha()["mensagem"] == "Temperatura corporal acima do limite"

    def test_mensagem_nao_tem_numero(self, estado):
        total = nucleo.processar_lote(estado, [leitura(0, 1, ALTA), leitura(3, 2, ALTA)])
        assert not any(c.isdigit() for c in total.alertas[0].dados["mensagem"])

    def test_abaixo_do_limiar_nunca_alerta(self, estado):
        total = nucleo.processar_lote(estado, [leitura(3 * i, i + 1, 37.7) for i in range(10)])
        assert total.alertas == []

    def test_uma_leitura_normal_no_meio_zera_a_contagem(self, estado):
        total = nucleo.processar_lote(estado, [leitura(0, 1, ALTA), leitura(3, 2, NORMAL), leitura(6, 3, ALTA)])
        assert total.alertas == []

    def test_um_so_alerta_enquanto_a_condicao_durar(self, estado):
        total = nucleo.processar_lote(estado, [leitura(3 * i, i + 1, ALTA) for i in range(10)])
        assert len(total.alertas) == 1

    def test_rearma_depois_das_leituras_normais_e_alerta_de_novo(self, estado):
        itens = [leitura(0, 1, ALTA), leitura(3, 2, ALTA),             # alerta 1
                 leitura(6, 3, NORMAL), leitura(9, 4, NORMAL),         # rearma
                 leitura(12, 5, ALTA), leitura(15, 6, ALTA)]           # alerta 2
        assert len(nucleo.processar_lote(estado, itens).alertas) == 2

    def test_uma_leitura_normal_so_nao_rearma(self, estado):
        itens = [leitura(0, 1, ALTA), leitura(3, 2, ALTA), leitura(6, 3, NORMAL),
                 leitura(9, 4, ALTA), leitura(12, 5, ALTA)]
        assert len(nucleo.processar_lote(estado, itens).alertas) == 1

    def test_estados_independentes_por_usuario(self, estado):
        itens = [leitura(0, 1, ALTA, user_id=1), leitura(1, 1, ALTA, user_id=2),
                 leitura(3, 2, ALTA, user_id=1), leitura(4, 2, ALTA, user_id=2)]
        assert sorted(a.user_id for a in nucleo.processar_lote(estado, itens).alertas) == [1, 2]


# ------------------------------------------------------------------ estado e restauracao
class TestRestauracao:
    def test_limpar_estado_zera_a_regra(self, estado):
        nucleo.processar_lote(estado, [leitura(0, 1, ALTA), leitura(3, 2, ALTA)])
        assert estado.sinais.estados
        nucleo.limpar_estado(estado)
        assert estado.sinais.estados == {}
        assert len(nucleo.processar_lote(estado, [leitura(0, 1, ALTA), leitura(3, 2, ALTA)]).alertas) == 1

    def test_estado_novo_e_independente(self):
        a, b = nucleo.novo_estado(), nucleo.novo_estado()
        nucleo.processar_leitura(a, leitura(0, 1, ALTA))
        assert b.sinais.estados == {} and a.sinais is not b.sinais

    def test_padrao_aponta_para_a_tabela_do_modulo(self):
        assert nucleo.PADRAO.sinais is regra_sinais.PADRAO and regra_sinais._estados is regra_sinais.PADRAO.estados

    def test_restaurar_reconstroi_o_debounce_sem_emitir_alerta(self):
        agora = datetime.now(timezone.utc)
        analise = api.Analise(relogio=lambda: agora, estado=nucleo.novo_estado())
        antigas = [{"tipo": "leitura", **nucleo.Leitura(agora - timedelta(seconds=6 - 3 * i), 1, "bridge-dev", "wokwi",
                                                         sinal(i + 1, ALTA), const_comum.SCHEMA_VERSION_WOKWI).para_json()}
                   for i in range(2)]
        analise.restaurar({"leituras": antigas, "episodios": [], "mensagens": []})
        estado = analise.estado.sinais.estados[(1, "bridge-dev")]
        assert estado.alerta_ativo and estado.ultimo_sequence == 2                # lembra do alerta, que nao foi emitido de novo
        d = nucleo.processar_leitura(analise.estado, leitura(0, 3, ALTA))
        assert d.alertas == []                                                      # ja estava ativo: nao repete


# ------------------------------------------------------------------ nenhum valor em log
class TestSemValorEmLog:
    NUMEROS = ("38.7319", "36.4187", "85.3", "99.9")

    def _saida(self, capsys, estado, itens):
        nucleo.processar_lote(estado, itens)
        out = capsys.readouterr()
        return out.out + out.err

    def test_fluxo_normal_com_alerta_nao_imprime_o_valor(self, capsys, estado):
        saida = self._saida(capsys, estado, [leitura(0, 1, ALTA), leitura(3, 2, ALTA), leitura(6, 3, NORMAL)])
        assert "alerta emitido" in saida
        for n in self.NUMEROS:
            assert n not in saida

    def test_descartes_nao_imprimem_o_valor(self, capsys, estado):
        saida = self._saida(capsys, estado, [leitura(0, 1, 99.9), leitura(1, 2, 85.3), leitura(2, 3, NORMAL),
                                             leitura(3, 3, NORMAL), leitura(4, 4, "36.4187")])
        assert "faixa plausivel" in saida and "duplicado" in saida and "estrutura invalida" in saida
        for n in self.NUMEROS:
            assert n not in saida

    def test_aviso_de_versao_antiga_nao_imprime_o_valor(self, capsys, estado):
        antiga = nucleo.Leitura(em(0), 1, "bridge-dev", "wokwi", sinal(1, ALTA), 2)     # a versao vem da borda
        saida = self._saida(capsys, estado, [antiga])
        assert "desatualizado" in saida and "38.7319" not in saida

    def test_falha_na_regra_nao_imprime_o_valor(self, capsys, estado, monkeypatch):
        def quebra(*_a, **_k):
            raise RuntimeError("falhou")
        monkeypatch.setattr(regra_sinais, "avaliar_regra", quebra)
        saida = self._saida(capsys, estado, [leitura(0, 1, ALTA)])
        assert "falha" in saida and "38.7319" not in saida
