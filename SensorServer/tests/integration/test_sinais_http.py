"""Sinais vitais (temperatura corporal) pelo POST /dados: gravacao em `leituras`, descartes com o motivo certo, alerta
no estado do cuidador, isolamento da imobilidade e nenhum valor em log. A analise roda em memoria apos cada POST."""
from datetime import datetime

import pytest

from analise import nucleo
from borda import auth
from comum import const as const_comum

pytestmark = pytest.mark.usefixtures("pipeline")

ALTA = 38.7319
NORMAL = 36.4187


def _sinal(seq=1, temperatura=NORMAL, **extra) -> dict:
    corpo = {"schemaVersion": const_comum.SCHEMA_VERSION_WOKWI, "source": "wokwi", "user_id": 1,
             "eventType": "sinais.leitura", "deviceId": "bridge-dev", "entityId": "idoso-sim",
             "eventTimeMs": seq * 3000, "sequence": seq, "temperaturaCorporalC": temperatura}
    corpo.update(extra)
    return corpo


@pytest.fixture
def cuidador(cli, contas):
    auth.criar_conta("cuidador1", "cuidador", [1], ["app"], "senha-cuidador")
    return cli.login("cuidador1", "senha-cuidador", "app", "cel-cuidador")["access_token"]


@pytest.fixture
def descartes(pipeline, monkeypatch):
    """Os motivos de descarte que a analise devolveu, em ordem."""
    motivos = []
    original = pipeline.analise.analisar

    def espia(corpo):
        resposta = original(corpo)
        motivos.extend(x["motivo"] for x in resposta["decisoes"]["descartes"])
        return resposta

    monkeypatch.setattr(pipeline.analise, "analisar", espia)
    return motivos


def _alertas_do_cuidador(cli, cuidador) -> list[dict]:
    return cli.corpo(cli.get("/cuidador/1/estado", cuidador))["alertas"]


class TestSinaisValidos:
    def test_e_gravado_com_o_tipo_de_evento_e_nao_e_descartado(self, cli, tokens, banco, descartes):
        r = cli.post("/dados", _sinal(1), tokens["dispositivo"])
        assert r.status_code == 200 and r.get_json() == {"status": "ok", "user_id": 1, "source": "wokwi"}
        (l,) = banco.tabelas["leituras"]
        assert l["tipo_evento"] == "sinais.leitura" and l["fonte"] == "wokwi" and l["device_id"] == "bridge-dev"
        assert l["payload"]["temperaturaCorporalC"] == NORMAL
        assert descartes == [] and banco.tabelas["alertas"] == []

    def test_sem_schemaVersion_e_aceito_como_versao_antiga(self, cli, tokens, banco, descartes):
        corpo = _sinal(1)
        del corpo["schemaVersion"]
        assert cli.post("/dados", corpo, tokens["dispositivo"]).status_code == 200
        assert len(banco.tabelas["leituras"]) == 1 and descartes == []

    def test_nao_cria_estado_de_imobilidade_nem_episodio(self, cli, tokens, banco):
        for seq in (1, 2, 3):
            cli.post("/dados", _sinal(seq, ALTA), tokens["dispositivo"])
        assert banco.tabelas["estado_dispositivo"] == [] and banco.tabelas["episodios"] == []
        assert banco.tabelas["comandos_push"] == []

    def test_imobilidade_continua_aceita_ao_lado_dos_sinais(self, cli, tokens, banco, descartes):
        cli.post("/dados", _sinal(1), tokens["dispositivo"])
        cli.post("/dados", {"schemaVersion": 3, "source": "wokwi", "user_id": 1, "eventType": "imobilidade.leitura",
                            "deviceId": "bridge-dev", "entityId": "idoso-sim", "eventTimeMs": 1000, "sequence": 1,
                            "value": 0.3, "valueMax": 0.4, "unit": "m/s2", "state": "NORMAL"}, tokens["dispositivo"])
        assert descartes == [] and len(banco.tabelas["estado_dispositivo"]) == 1


class TestSinaisDescartados:
    def test_sem_a_temperatura_corporal(self, cli, tokens, banco, descartes):
        corpo = _sinal(1)
        del corpo["temperaturaCorporalC"]
        cli.post("/dados", corpo, tokens["dispositivo"])
        assert descartes == [nucleo.DESCARTE_ESTRUTURA] and banco.tabelas["alertas"] == []

    def test_tipo_errado(self, cli, tokens, descartes):
        cli.post("/dados", _sinal(1, temperatura="38.7"), tokens["dispositivo"])
        assert descartes == [nucleo.DESCARTE_ESTRUTURA]

    @pytest.mark.parametrize("fora", [85, -127, 29.9, 43.5])
    def test_fora_da_faixa_plausivel(self, cli, tokens, banco, descartes, fora):
        cli.post("/dados", _sinal(1, fora), tokens["dispositivo"])
        assert descartes == [nucleo.DESCARTE_SEMANTICA] and banco.tabelas["alertas"] == []

    def test_duplicado(self, cli, tokens, descartes):
        cli.post("/dados", _sinal(5), tokens["dispositivo"])
        cli.post("/dados", _sinal(5), tokens["dispositivo"])
        cli.post("/dados", _sinal(4), tokens["dispositivo"])
        assert descartes == [nucleo.DESCARTE_DUPLICADA, nucleo.DESCARTE_DUPLICADA]

    def test_um_event_type_desconhecido_continua_descartado(self, cli, tokens, descartes):
        cli.post("/dados", _sinal(1, eventType="batimento.leitura"), tokens["dispositivo"])
        assert descartes == [nucleo.DESCARTE_ESTRUTURA]

    def test_devolve_200_mesmo_descartado(self, cli, tokens):
        assert cli.post("/dados", _sinal(1, 85), tokens["dispositivo"]).status_code == 200


class TestAlerta:
    def test_fora_do_limiar_por_duas_leituras_gera_um_alerta_visivel_ao_cuidador(self, cli, tokens, banco, cuidador):
        cli.post("/dados", _sinal(1, ALTA), tokens["dispositivo"])
        assert banco.tabelas["alertas"] == [] and _alertas_do_cuidador(cli, cuidador) == []
        cli.post("/dados", _sinal(2, ALTA), tokens["dispositivo"])
        (linha,) = banco.tabelas["alertas"]
        assert linha["tipo"] == "temperatura_corporal_alta" and linha["user_id"] == 1
        assert linha["mensagem"] == "Temperatura corporal acima do limite"
        assert linha["dados"]["tipo"] == "alerta_temperatura_corporal_alta" and linha["dados"]["temperaturaCorporalC"] == ALTA
        (visto,) = _alertas_do_cuidador(cli, cuidador)
        assert visto["mensagem"] == "Temperatura corporal acima do limite"

    def test_condicao_que_dura_nao_repete_o_alerta(self, cli, tokens, banco):
        for seq in range(1, 8):
            cli.post("/dados", _sinal(seq, ALTA), tokens["dispositivo"])
        assert len(banco.tabelas["alertas"]) == 1

    def test_rearma_e_alerta_de_novo(self, cli, tokens, banco):
        for seq, t in enumerate([ALTA, ALTA, NORMAL, NORMAL, ALTA, ALTA], start=1):
            cli.post("/dados", _sinal(seq, t), tokens["dispositivo"])
        assert len(banco.tabelas["alertas"]) == 2

    def test_alerta_do_dispositivo_de_outro_usuario_nao_aparece_para_o_cuidador(self, cli, tokens, banco, cuidador):
        assert cli.get("/cuidador/2/estado", cuidador).status_code == 403

    def test_dentro_do_alvo_de_tempo_ate_o_cuidador(self, cli, tokens, cuidador, relogio):
        """Cadencia de 3 s e debounce de 2: o alerta ja esta no estado do cuidador na segunda leitura, 3 s depois da
        primeira. Somados os ate 3 s da primeira leitura alterada e os ate 5 s do polling do app, o pior caso e ~11 s."""
        primeira = relogio.agora()
        cli.post("/dados", _sinal(1, ALTA), tokens["dispositivo"])
        assert _alertas_do_cuidador(cli, cuidador) == []
        relogio.avancar(const_cadencia_s := 3)
        cli.post("/dados", _sinal(2, ALTA), tokens["dispositivo"])
        (alerta,) = _alertas_do_cuidador(cli, cuidador)
        assert datetime.fromisoformat(alerta["instante"]).timestamp() - primeira == const_cadencia_s


class TestSemValorEmLog:
    def test_nenhum_log_do_fluxo_traz_o_valor(self, cli, tokens, cuidador, capsys):
        cli.post("/dados", _sinal(1, ALTA), tokens["dispositivo"])
        cli.post("/dados", _sinal(2, ALTA), tokens["dispositivo"])
        cli.post("/dados", _sinal(3, 85.3), tokens["dispositivo"])
        cli.post("/dados", _sinal(3, 85.3), tokens["dispositivo"])
        cli.post("/dados", _sinal(4, NORMAL), tokens["dispositivo"])
        _alertas_do_cuidador(cli, cuidador)
        saida = capsys.readouterr()
        texto = saida.out + saida.err
        assert "ALERTA gerado" in texto
        for numero in ("38.7319", "36.4187", "38.7", "85.3"):
            assert numero not in texto
