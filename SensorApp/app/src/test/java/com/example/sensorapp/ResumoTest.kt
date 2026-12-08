package com.example.sensorapp

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Leitura do resumo, grade, lacunas, escala, segmentos e as regras "so celular". Casos de exemplo do contrato do resumo. */
class ResumoTest {

    private fun medida(v: Double) = """{"min":${v - 0.5},"media":$v,"max":${v + 0.5}}"""
    private fun dia(n: Int) = java.time.Instant.parse("2026-11-20T03:00:00Z").plusSeconds((n - 20) * 86_400L).toString()

    /** [pontos]: um por dia a partir de 20/11; null = sem dado (bucket nulo); some = bucket ausente. */
    private fun resumo(
        periodo: String = "7d", bucket: Long = 86400, dias: Int = 7, fonte: String? = "app",
        valores: List<Double?> = List(dias) { 1.0 + it }, ausentes: Set<Int> = emptySet(),
        alertas: Map<Int, String> = emptyMap(), extra: String = "", temperatura: Boolean = true, luz: Boolean = true,
        batimento: Boolean = false, luzEsp32: Boolean = false
    ): String {
        val pontos = valores.mapIndexedNotNull { i, v ->
            if (i in ausentes) return@mapIndexedNotNull null
            val m = if (v == null) "null" else medida(v)
            fun se(sim: Boolean) = if (sim) m else "null"
            """{"instante":"${dia(20 + i)}","atividade":$m,"temperaturaCorporal":${se(temperatura)},"batimento":${se(batimento)},""" +
                """"luzApp":${se(luz)},"luzWokwi":${se(luzEsp32)},"alertas":${alertas[i] ?: "{}"}}"""
        }
        return """{"schemaVersion":1,"userId":1,"geradoEm":"2026-11-27T10:00:00.123456+00:00","periodo":"$periodo",
            "bucketSegundos":$bucket,"inicio":"${dia(20)}","fim":"${dia(20 + dias)}",
            "atividadeFonte":${if (fonte == null) "null" else "\"$fonte\""},"pontos":[${pontos.joinToString(",")}]$extra}"""
    }

    @Test
    fun periodoCompletoDoCelular() {
        val r = lerResumo(resumo())!!
        assertEquals("7d", r.periodo)
        assertEquals(7, grade(r).size)
        assertEquals(7, pontosNaGrade(r).count { it != null })
        assertTrue(atividadeDisponivel(r))
        assertEquals(listOf(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0), serieDeAtividade(r))
        assertEquals(7, serieDeLuzDoCelular(r).filterNotNull().size)
        assertTrue(serieDeLuzDoEsp32(r).all { it == null })
    }

    @Test
    fun bucketNuloEBucketAusenteDaoOMesmoResultado() {
        val nulo = lerResumo(resumo(valores = listOf(1.0, 2.0, null, null, null, 6.0, 7.0)))!!
        val ausente = lerResumo(resumo(ausentes = setOf(2, 3, 4), valores = listOf(1.0, 2.0, 0.0, 0.0, 0.0, 6.0, 7.0)))!!
        val esperado = listOf(1.0, 2.0, null, null, null, 6.0, 7.0)
        assertEquals(esperado, serieDeAtividade(nulo))
        assertEquals(esperado, serieDeAtividade(ausente))
        assertEquals(listOf(0..1, 5..6), segmentos(serieDeAtividade(nulo)))
    }

    @Test
    fun noventaDiasSemNenhumDado() {
        val r = lerResumo(resumo("90d", dias = 90, fonte = null, valores = List(90) { null }))!!
        assertEquals(90, grade(r).size)
        assertFalse(atividadeDisponivel(r))
        assertNull(escala(serieDeLuzDoCelular(r)))
        assertTrue(segmentos(serieDeLuzDoCelular(r)).isEmpty())
        assertTrue(serieDeAtividade(r).isEmpty())
    }

    @Test
    fun atividadeDoEsp32EMostradaMasComFiltroDoCelularNao() {
        val r = lerResumo(resumo(fonte = "wokwi"))!!
        assertTrue(atividadeDisponivel(r))
        assertEquals(7, serieDeAtividade(r).size)
        assertFalse(atividadeDisponivel(r, somenteCelular = true))
        assertTrue(serieDeAtividade(r, somenteCelular = true).isEmpty())
    }

    @Test
    fun alertasPorIntervaloContamTodosOsTiposOuSoOsDoCelular() {
        val r = lerResumo(resumo(alertas = mapOf(
            1 to """{"alerta_temperatura_corporal_alta":2,"alerta_imobilidade":1}""",
            3 to """{"alerta_luz_inadequada":2,"alerta_imobilidade":1}""",
            5 to """{"alerta_luz_inadequada":1}""")))!!
        assertEquals(listOf(0, 3, 0, 3, 0, 1, 0), alertasPorIntervalo(r))
        assertEquals(listOf(0, 0, 0, 2, 0, 1, 0), alertasPorIntervalo(r, somenteCelular = true))
    }

    @Test
    fun temperaturaCorporalEPortaDoResumo() {
        val r = lerResumo(resumo())!!
        assertEquals(1.0, r.pontos.first().temperatura!!.media, 1e-9)
    }

    @Test
    fun todasAsMetricasComDadoViramGrafico() {
        val r = lerResumo(resumo(alertas = mapOf(2 to """{"alerta_luz_inadequada":2}""", 4 to """{"alerta_luz_inadequada":1,"alerta_imobilidade":1}""")))!!
        val g = graficosDoResumo(r)
        assertEquals(listOf("temperatura", "atividade", "luz_celular", "alerta:alerta_luz_inadequada", "alerta:alerta_imobilidade"), g.map { it.chave })
        assertEquals("Temperatura corporal (°C)", g[0].titulo)
        assertEquals("Atividade do celular (m/s²)", g[1].titulo)
        assertEquals("Faixa no período: 0,5 a 7,5 °C", g[0].legenda)
        assertEquals("Alertas: luz inadequada", g[3].titulo)
        assertEquals("Total no período: 3", g[3].legenda)
        assertTrue(g[3].barras && !g[0].barras)
        assertEquals(listOf(0.0, 0.0, 2.0, 0.0, 1.0, 0.0, 0.0), g[3].valores)
    }

    @Test
    fun metricaSemNenhumDadoNemAparece() {
        // temperatura nunca enviada, luz nunca enviada, nenhum alerta: so a atividade
        val r = lerResumo(resumo(temperatura = false, luz = false))!!
        assertEquals(listOf("atividade"), graficosDoResumo(r).map { it.chave })
        // nada de nada: lista vazia, nenhuma mensagem de "sem dados" por metrica
        val vazio = lerResumo(resumo("90d", dias = 90, fonte = null, valores = List(90) { null }))!!
        assertTrue(graficosDoResumo(vazio).isEmpty())
        // alerta que nao ocorreu no periodo nao gera grafico
        assertTrue(graficosDoResumo(lerResumo(resumo(alertas = mapOf(1 to """{"alerta_imobilidade":0}""")))!!).none { it.barras })
    }

    @Test
    fun tipoDeAlertaNovoApareceSemMudarOApp() {
        val r = lerResumo(resumo(alertas = mapOf(0 to """{"alerta_queda_de_pressao":4}""")))!!
        val g = graficosDoResumo(r).first { it.barras }
        assertEquals("Alertas: queda de pressao", g.titulo)
    }

    @Test
    fun atividadeDoEsp32TemTituloProprio() {
        val g = graficosDoResumo(lerResumo(resumo(fonte = "wokwi"))!!).first { it.chave == "atividade" }
        assertEquals("Atividade do sensor (ESP32) (m/s²)", g.titulo)
    }

    @Test
    fun filtroDoCelularTiraTemperaturaEAlertasDoEsp32() {
        val r = lerResumo(resumo(fonte = "wokwi", alertas = mapOf(1 to """{"alerta_imobilidade":1,"alerta_luz_inadequada":1}""")))!!
        assertEquals(listOf("luz_celular", "alerta:alerta_luz_inadequada"), graficosDoResumo(r, somenteCelular = true).map { it.chave })
    }

    @Test
    fun batimentoELuzDoEsp32TemGraficosProprios() {
        val g = graficosDoResumo(lerResumo(resumo(batimento = true, luzEsp32 = true))!!)
        assertEquals(listOf("temperatura", "batimento", "atividade", "luz_celular", "luz_esp32"), g.map { it.chave })
        assertEquals("Batimento (simulado) (bpm)", g[1].titulo)              // o valor do ESP32 e sorteado: a tela diz isso
        assertEquals("Luz ambiente do celular (lux)", g[3].titulo)
        assertEquals("Luz ambiente do ESP32 (lux)", g[4].titulo)
        assertEquals("Faixa no período: 1 a 8 bpm", g[1].legenda)         // 0,5 e 7,5 com zero casas
    }

    @Test
    fun luzDoCelularEDoEsp32NuncaSeMisturam() {
        val r = lerResumo(resumo(luz = false, luzEsp32 = true))!!
        assertTrue(serieDeLuzDoCelular(r).all { it == null })
        assertEquals(listOf(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0), serieDeLuzDoEsp32(r))
        assertEquals(listOf("temperatura", "atividade", "luz_esp32"), graficosDoResumo(r).map { it.chave })
    }

    @Test
    fun filtroDoCelularTiraBatimentoELuzDoEsp32() {
        val r = lerResumo(resumo(batimento = true, luzEsp32 = true))!!
        assertEquals(listOf("atividade", "luz_celular"), graficosDoResumo(r, somenteCelular = true).map { it.chave })
    }

    @Test
    fun alertasComOTipoComoOServidorManda() {
        // a rota devolve o tipo SEM o prefixo "alerta_" (como fica na tabela de alertas)
        val r = lerResumo(resumo(alertas = mapOf(1 to """{"luz_inadequada":2,"imobilidade":1,"batimento_alto":1}""",
            2 to """{"ambiente_escuro":1}""")))!!
        assertEquals(listOf(0, 4, 1, 0, 0, 0, 0), alertasPorIntervalo(r))
        assertEquals(listOf(0, 2, 0, 0, 0, 0, 0), alertasPorIntervalo(r, somenteCelular = true))   // a luz do ESP32 nao e do celular
        val titulos = graficosDoResumo(r).filter { it.barras }.map { it.titulo }
        assertTrue("Alertas: batimento alto" in titulos && "Alertas: ambiente escuro" in titulos && "Alertas: luz inadequada" in titulos)
    }

    @Test
    fun leituraTolerante() {
        // campo com tipo errado, campo ausente e lista fora de ordem: ignora o que nao entende, sem falhar
        val ruim = """{"schemaVersion":1,"userId":1,"geradoEm":"2026-11-27T10:00:00+00:00","periodo":"7d","bucketSegundos":86400,
            "inicio":"${dia(20)}","fim":"${dia(23)}","atividadeFonte":"app","pontos":[
            {"instante":"${dia(22)}","atividade":{"min":1,"media":"alto","max":3},"luzApp":{"media":9},"batimento":"72","alertas":{"alerta_luz_inadequada":"muitos"}},
            {"instante":"${dia(21)}","atividade":{"min":1,"media":5.5,"max":9}},
            {"instante":"ontem","atividade":{"media":1}},
            "lixo",
            {"instante":"${dia(20)}","atividade":null,"luzApp":null}]}"""
        val r = lerResumo(ruim)!!
        assertEquals(listOf(dia(20), dia(21), dia(22)).map { lerIso8601(it)!! }, r.pontos.map { it.instante })
        assertEquals(listOf(null, 5.5, null), serieDeAtividade(r))
        assertEquals(listOf(null, null, 9.0), serieDeLuzDoCelular(r))
        assertTrue(r.pontos.all { it.batimento == null && it.luzEsp32 == null })      // tipo errado ou ausente = sem dado
        assertEquals(listOf(0, 0, 0), alertasPorIntervalo(r))
    }

    @Test
    fun respostaInvalidaDevolveNull() {
        assertNull(lerResumo("isto nao e json"))
        assertNull(lerResumo("{}"))
        assertNull(lerResumo(resumo().replace("\"schemaVersion\":1", "\"schemaVersion\":2")))
        assertNull(lerResumo(resumo().replace("\"bucketSegundos\":86400", "\"bucketSegundos\":0")))
        assertNull(lerResumo(resumo().replace("\"userId\":1", "\"userId\":\"1\"")))
        assertNull(lerResumo(resumo().replace("\"pontos\":[", "\"outros\":[")))
        assertNotNull(lerResumo(resumo(valores = emptyList(), dias = 7)))     // resposta vazia e valida: grade toda sem dado
        assertEquals(7, grade(lerResumo(resumo(valores = emptyList(), dias = 7))!!).size)
    }

    @Test
    fun gradeDeSeisHorasEQuinzeDias() {
        val seis = lerResumo(resumo(bucket = 21600, dias = 7).replace("\"fim\":\"${dia(27)}\"", "\"fim\":\"${dia(27)}\""))!!
        assertEquals(28, grade(seis).size)
        assertEquals("6 h", textoDoIntervalo(21600))
        assertEquals("12 h", textoDoIntervalo(43200))
        assertEquals("1 dia", textoDoIntervalo(86400))
        assertEquals("2 dias", textoDoIntervalo(172800))
    }

    @Test
    fun escala() {
        assertNull(escala(emptyList()))
        assertNull(escala(listOf(null, null)))
        val e = escala(listOf(2.0, null, 12.0))!!
        assertEquals(1.0, e.min, 1e-9)
        assertEquals(13.0, e.max, 1e-9)
        val um = escala(listOf(5.0))!!                       // um ponto so: abre uma faixa
        assertTrue(um.min < 5.0 && um.max > 5.0)
        val iguais = escala(listOf(0.0, 0.0))!!              // valores iguais a zero
        assertEquals(0.0, iguais.min, 1e-9)
        assertEquals(1.0, iguais.max, 1e-9)
        assertEquals(0.0, escala(listOf(0.1, 10.0))!!.min, 1e-9)   // nao desce abaixo de zero
        val negativa = escala(listOf(-4.0, -2.0))!!
        assertTrue(negativa.min < -4.0)
    }

    @Test
    fun segmentosSeparamAsLacunas() {
        assertEquals(listOf(0..2), segmentos(listOf(1.0, 2.0, 3.0)))
        assertEquals(listOf(0..0, 2..2, 4..5), segmentos(listOf(1.0, null, 2.0, null, 3.0, 4.0)))
        assertTrue(segmentos(listOf(null, null)).isEmpty())
        assertTrue(segmentos(emptyList()).isEmpty())
    }

    @Test
    fun rotulosEmFusoDoServidor() {
        val r = lerResumo(resumo())!!
        assertEquals("20/11" to "26/11", rotulosDoEixo(r))      // 03:00 UTC = meia-noite local do servidor
        assertEquals("1,6", numeroDoEixo(1.55, 1))
        assertEquals("12", numeroDoEixo(12.0, 0))
    }
}
