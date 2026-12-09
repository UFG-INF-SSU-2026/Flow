package com.example.sensorapp

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.TimeZone

/** Leitura das respostas do cuidador, painel do estado, texto do historico, idade ("ha X") e leitor de datas ISO 8601. */
class CuidadorTest {

    private val utc = TimeZone.getTimeZone("UTC")

    private val episodioJson = """{"episodioId":"e1","deviceId":"d1","tipo":"queda","estado":"aguardando_confirmacao",
        "abertoEm":"2026-11-24T19:30:00+00:00","atualizadoEm":"2026-11-24T19:31:00+00:00","encerradoEm":null,"resultado":null}"""

    private fun estadoJson(episodio: String = episodioJson) = """{"schemaVersion":1,"userId":1,
        "geradoEm":"2026-11-24T19:40:00.123456+00:00",
        "comunicacoes":[{"deviceId":"d1","fonte":"app","instante":"2026-11-24T19:39:20+00:00"}],
        "episodioAberto":$episodio,
        "alertas":[{"instante":"2026-11-24T19:20:00+00:00","deviceId":"d1","tipo":"alerta_luz_inadequada","mensagem":"m","episodioId":null}]}"""

    @Test
    fun estadoValidoELido() {
        val e = lerEstado(estadoJson())!!
        assertEquals(1, e.userId)
        assertEquals("d1", e.comunicacoes[0].deviceId)
        assertEquals("queda", e.episodioAberto!!.tipo)
        assertNull(e.episodioAberto!!.encerradoEm)
        assertEquals(1, e.alertas.size)
        val painel = painelDoEstado(e, 0, utc)
        assertTrue(painel.episodio.aberto)
        assertEquals("Queda: aguardando confirmação", painel.episodio.titulo)
        assertTrue(painel.episodio.detalhe.startsWith("Desde 19:30."))
        assertEquals(listOf(LinhaDoAlerta("Luz inadequada", "Hoje 19:20", "Informativo", Prioridade.INFORMATIVO)), painel.alertas)
    }

    private fun comSinais(sinais: String) = estadoJson().replace("\"episodioAberto\":", "\"ultimosSinais\":$sinais,\"episodioAberto\":")

    @Test
    fun ultimosSinaisViramOBlocoDeSinaisComAIdade() {
        val e = lerEstado(comSinais("""{"instante":"2026-11-24T19:39:52+00:00","temperaturaCorporalC":36.6,"batimentoBpm":72}"""))!!
        assertEquals(UltimosSinais(lerIso8601("2026-11-24T19:39:52+00:00")!!, 36.6, 72), e.ultimosSinais)
        // geradoEm 19:40:00.123 - 19:39:52 = ~8 s, mais o tempo desde a chegada (0)
        assertEquals(BlocoDosSinais("36,6 °C", "72 bpm", "Medido há 8 s", true), painelDoEstado(e, 0, utc).sinais)
    }

    @Test
    fun ultimosSinaisSoComTemperaturaOuSoComBatimento() {
        val soTemp = lerEstado(comSinais("""{"instante":"2026-11-24T19:39:00+00:00","temperaturaCorporalC":37.9,"batimentoBpm":null}"""))!!
        assertEquals(BlocoDosSinais("37,9 °C", null, "Medido há 1 min", true), painelDoEstado(soTemp, 0, utc).sinais)
        val soBpm = lerEstado(comSinais("""{"instante":"2026-11-24T19:39:00+00:00","temperaturaCorporalC":null,"batimentoBpm":125}"""))!!
        assertEquals(BlocoDosSinais(null, "125 bpm", "Medido há 1 min", true), painelDoEstado(soBpm, 0, utc).sinais)
    }

    @Test
    fun sinaisVelhosAvisamQueNaoHaLeituraRecente() {
        val e = lerEstado(comSinais("""{"instante":"2026-11-24T19:39:00+00:00","temperaturaCorporalC":36.5,"batimentoBpm":73}"""))!!
        // 60 s na resposta + 59 s na tela: ainda recente; + 60 s: passou de 2 min
        assertTrue(painelDoEstado(e, 59_000, utc).sinais!!.recente)
        val velho = painelDoEstado(e, 120_000, utc).sinais!!
        assertEquals(false, velho.recente)
        assertEquals("Sem leitura recente: a última foi há 3 min", velho.medicao)
    }

    @Test
    fun ultimosSinaisAusentesNulosOuIlegiveisNaoInvalidamOEstado() {
        for (sinais in listOf("null", "\"x\"", """{"temperaturaCorporalC":36.6}""",
                              """{"instante":"ontem","batimentoBpm":70}""",
                              """{"instante":"2026-11-24T19:39:00+00:00","temperaturaCorporalC":"36","batimentoBpm":"70"}""")) {
            val e = lerEstado(comSinais(sinais))
            assertNotNull(sinais, e)
            assertNull(sinais, e!!.ultimosSinais)
            assertNull(sinais, painelDoEstado(e, 0, utc).sinais)
        }
        assertNull(lerEstado(estadoJson())!!.ultimosSinais)                        // servidor antigo: campo ausente
    }

    @Test
    fun estadoComEpisodioAbertoNulo() {
        val e = lerEstado(estadoJson("null"))!!
        assertNull(e.episodioAberto)
        val faixa = painelDoEstado(e, 0, utc).episodio
        assertEquals(false, faixa.aberto)
        assertEquals("Nenhum episódio em aberto", faixa.titulo)
    }

    @Test
    fun dispositivosTemNomeLegivelEAlertasMostramODiaEASeveridade() {
        val e = lerEstado(estadoJson().replace(
            "\"comunicacoes\":[{\"deviceId\":\"d1\",\"fonte\":\"app\",\"instante\":\"2026-11-24T19:39:20+00:00\"}]",
            "\"comunicacoes\":[{\"deviceId\":\"esp\",\"fonte\":\"wokwi\",\"instante\":\"2026-11-24T19:10:00+00:00\"}," +
                "{\"deviceId\":\"cel\",\"fonte\":\"app\",\"instante\":null}]"
        ).replace(
            "{\"instante\":\"2026-11-24T19:20:00+00:00\",\"deviceId\":\"d1\",\"tipo\":\"alerta_luz_inadequada\"",
            "{\"instante\":\"2026-11-23T16:57:00+00:00\",\"deviceId\":\"esp\",\"tipo\":\"batimento_baixo\""
        ))!!
        val painel = painelDoEstado(e, 0, utc)
        assertEquals(LinhaDoDispositivo("Dispositivo da casa (ESP32)", "esp", "Há 30 min", false), painel.dispositivos[0])
        assertEquals(LinhaDoDispositivo("Celular", "cel", "Sem data", false), painel.dispositivos[1])
        assertEquals(LinhaDoAlerta("Batimento baixo", "Ontem 16:57", "Atenção", Prioridade.ATENCAO), painel.alertas[0])
    }

    @Test
    fun jsonInvalidoOuSemCampoObrigatorioDevolveNull() {
        assertNull(lerEstado("isto nao e json"))
        assertNull(lerEstado("{}"))
        assertNull(lerEstado(estadoJson().replace("\"episodioAberto\"", "\"outro\"")))
        assertNull(lerEstado(estadoJson().replace("\"userId\":1", "\"userId\":\"1\"")))
        assertNull(lerEstado(estadoJson().replace("\"schemaVersion\":1", "\"schemaVersion\":2")))
        assertNull(lerEstado(estadoJson().replace("\"geradoEm\":\"2026-11-24T19:40:00.123456+00:00\"", "\"geradoEm\":\"ontem\"")))
        assertNull(lerEstado(estadoJson(episodioJson.replace("\"estado\":\"aguardando_confirmacao\",", ""))))
        assertNull(lerHistorico("""{"schemaVersion":1,"userId":1,"geradoEm":"2026-11-24T19:40:00+00:00","alertas":[]}"""))
        assertNull(lerHistorico("""{"schemaVersion":1,"userId":1,"geradoEm":"2026-11-24T19:40:00+00:00",
            "alertas":[1],"confirmacoes":[],"episodios":[]}"""))
    }

    @Test
    fun historicoJuntaEOrdenaDoMaisRecenteParaOMaisAntigo() {
        val h = lerHistorico(
            """{"schemaVersion":1,"userId":1,"geradoEm":"2026-11-24T20:00:00+00:00",
            "alertas":[{"instante":"2026-11-24T19:00:00+00:00","deviceId":"d1","tipo":"alerta_luz_inadequada","mensagem":"m","episodioId":null}],
            "confirmacoes":[{"instante":"2026-11-24T19:45:00+00:00","tipo":"confirmacao.resposta","episodioId":"e1","estado":"ESTOU_BEM"}],
            "episodios":[{"episodioId":"e1","deviceId":"d1","tipo":"queda","estado":"encerrado","abertoEm":"2026-11-24T19:30:00+00:00",
              "atualizadoEm":"2026-11-24T19:50:00+00:00","encerradoEm":"2026-11-24T19:50:00+00:00","resultado":"EXPIRADO"},
              {"episodioId":"e0","deviceId":"d1","tipo":"queda","estado":"encerrado","abertoEm":"ilegivel",
              "atualizadoEm":null,"encerradoEm":null,"resultado":"CONFIRMADO"}]}"""
        )!!
        assertEquals(
            listOf(
                "24/11 19:45  Confirmação: Estou bem",
                "24/11 19:30  Queda: expirado",
                "24/11 19:00  Alerta: luz inadequada",
                "Queda: confirmado"
            ),
            linhasDoHistorico(h, utc)
        )
    }

    @Test
    fun haNosLimites() {
        assertEquals("agora", ha(-1000))
        assertEquals("agora", ha(4999))
        assertEquals("há 5 s", ha(5000))
        assertEquals("há 40 s", ha(40_000))
        assertEquals("há 59 s", ha(59_999))
        assertEquals("há 1 min", ha(60_000))
        assertEquals("há 3 min", ha(3 * 60_000L))
        assertEquals("há 59 min", ha(3_599_999))
        assertEquals("há 1 h", ha(3_600_000))
        assertEquals("há 2 h", ha(2 * 3_600_000L))
        assertEquals("há 1 dias", ha(86_400_000))
        assertEquals("há 5 dias", ha(5 * 86_400_000L))
    }

    @Test
    fun lerIso8601ComESemFracaoEComTextoInvalido() {
        val base = 1795549166000L // 2026-11-24T19:39:26Z
        assertEquals(base, lerIso8601("2026-11-24T19:39:26+00:00"))
        assertEquals(base, lerIso8601("2026-11-24T19:39:26.123456+00:00"))
        assertEquals(base, lerIso8601("2026-11-24T16:39:26-03:00"))
        assertNull(lerIso8601("ontem"))
        assertNull(lerIso8601("2026-13-45T25:00:00+00:00"))
        assertNull(lerIso8601(""))
        assertNull(lerIso8601(null))
        assertNotNull(lerIso8601("2026-11-24T19:39:26.5+00:00"))
    }

    @Test
    fun ultimaComunicacaoUsaGeradoEmMenosInstanteMaisOTempoDecorrido() {
        val e = lerEstado(estadoJson())!! // geradoEm 19:40:00, instante 19:39:20 -> 40 s
        assertEquals(LinhaDoDispositivo("Celular", "d1", "Há 40 s", true), painelDoEstado(e, 0, utc).dispositivos[0])
        assertEquals(LinhaDoDispositivo("Celular", "d1", "Há 3 min", false), painelDoEstado(e, 140_000, utc).dispositivos[0])
    }
}
