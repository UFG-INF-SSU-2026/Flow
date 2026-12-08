package com.example.sensorapp

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.TimeZone

/** Historico em cartoes: agrupamento por episodio, prioridade, filtro "so dados do celular", periodo, dias e totais. */
class HistoricoAgrupadoTest {

    private val utc = TimeZone.getTimeZone("UTC")
    private fun t(iso: String) = lerIso8601("2026-11-25T$iso+00:00")!!
    private val agora = t("21:45:00")
    private val celular = setOf("cel")

    private fun ep(id: String, device: String, hora: String, resultado: String?, estado: String = if (resultado == null) "aguardando_confirmacao" else "encerrado",
                   tipo: String = "IMPACTO_SEGUIDO_DE_IMOBILIDADE", fim: String? = null) =
        EpisodioCuidador(id, device, tipo, estado, t(hora), t(fim ?: hora), if (resultado == null) null else t(fim ?: hora), resultado)

    private fun conf(id: String?, hora: String, tipo: String, estado: String? = null, resultado: String? = null) =
        ConfirmacaoCuidador(t(hora), tipo, id, resultado, estado, null)

    private fun alerta(device: String, hora: String, tipo: String, msg: String = "m") = AlertaCuidador(t(hora), device, tipo, msg, null)

    /** Os tres episodios da tela antiga: 18:11 confirmado (dois push.ack) e 21:32 e 21:40 expirados. */
    private fun historicoDaFoto() = Historico(
        1, agora,
        alertas = emptyList(),
        confirmacoes = listOf(
            conf("c", "21:41:07", "confirmacao.resposta", "SEM_RESPOSTA"),
            conf("c", "21:41:07", "episodio.encerrado", resultado = "EXPIRADO"),
            conf("c", "21:40:01", "push.ack", "ATIVADO"),
            conf("c", "21:40:00", "episodio.aberto"),
            conf("b", "21:32:07", "episodio.encerrado", resultado = "EXPIRADO"),
            conf("b", "21:32:06", "confirmacao.resposta", "SEM_RESPOSTA"),
            conf("b", "21:32:01", "push.ack", "ATIVADO"),
            conf("b", "21:32:00", "episodio.aberto"),
            conf("a", "18:11:03", "episodio.encerrado", resultado = "CONFIRMADO"),
            conf("a", "18:11:03", "confirmacao.resposta", "ESTOU_BEM"),
            conf("a", "18:11:01", "push.ack", "ATIVADO"),
            conf("a", "18:11:01", "push.ack", "ATIVADO"),
            conf("a", "18:11:00", "episodio.aberto")
        ),
        episodios = listOf(
            ep("c", "cel", "21:40:00", "EXPIRADO", fim = "21:41:07"),
            ep("b", "cel", "21:32:00", "EXPIRADO", fim = "21:32:07"),
            ep("a", "cel", "18:11:00", "CONFIRMADO", fim = "18:11:03")
        )
    )

    private fun organizar(h: Historico, dispositivos: Set<String> = celular, dias: Int = 7, somente: Boolean = true) =
        organizarHistorico(h, dispositivos, agora, dias, utc, somente)

    @Test
    fun quinzeLinhasViramTresCartoes() {
        val o = organizar(historicoDaFoto())
        val itens = o.dias.flatMap { it.itens }
        assertEquals(3, itens.size)
        assertEquals(listOf("21:40", "21:32", "18:11"), itens.map { it.hora })
        assertEquals(listOf("Sem confirmação", "Sem confirmação", "Confirmado"), itens.map { it.selo })
        assertTrue(itens.all { it.titulo == "Impacto seguido de imobilidade" })
        assertEquals(listOf("Hoje"), o.dias.map { it.rotulo })
    }

    @Test
    fun prioridadeVemDoCicloDeConfirmacao() {
        val h = historicoDaFoto().let {
            it.copy(episodios = it.episodios + ep("d", "cel", "21:44:00", null) + ep("e", "cel", "21:43:00", "ALGO_NOVO"))
        }
        val porId = organizar(h).dias.flatMap { it.itens }.associateBy { it.chave }
        assertEquals(Prioridade.URGENTE, porId["ep:d"]!!.prioridade)
        assertEquals("Aguardando confirmação", porId["ep:d"]!!.selo)
        assertEquals(Prioridade.SEM_CONFIRMACAO, porId["ep:c"]!!.prioridade)
        assertEquals(Prioridade.INFORMATIVO, porId["ep:a"]!!.prioridade)
        assertEquals(Prioridade.ATENCAO, porId["ep:e"]!!.prioridade)      // resultado que o app nao conhece: nunca "tudo bem"
    }

    @Test
    fun resumoDoCartaoDizSoOQueODadoDiz() {
        val itens = organizar(historicoDaFoto()).dias.flatMap { it.itens }.associateBy { it.chave }
        assertEquals("Prazo esgotado sem resposta", itens["ep:c"]!!.resumo)
        assertEquals("Respondeu “Estou bem” em 3 s", itens["ep:a"]!!.resumo)
        val aberto = organizar(historicoDaFoto().copy(episodios = listOf(ep("d", "cel", "21:44:00", null)))).dias[0].itens[0]
        assertEquals("Aguardando resposta desde 21:44", aberto.resumo)
    }

    @Test
    fun detalhesEmOrdemComRepeticoesJuntas() {
        val a = organizar(historicoDaFoto()).dias[0].itens.first { it.chave == "ep:a" }
        assertEquals(
            listOf(
                "18:11:00  Episódio aberto",
                "18:11:01  Aviso entregue ao dispositivo (×2)",
                "18:11:03  Respondeu “Estou bem”",
                "18:11:03  Encerrado: confirmado"
            ), a.detalhes
        )
        val b = organizar(historicoDaFoto()).dias[0].itens.first { it.chave == "ep:b" }
        assertEquals(
            listOf(
                "21:32:00  Episódio aberto",
                "21:32:01  Aviso entregue ao dispositivo",
                "21:32:06  Dispositivo informou: sem resposta",
                "21:32:07  Encerrado: prazo esgotado"
            ), b.detalhes
        )
    }

    @Test
    fun totaisDoPeriodo() {
        val o = organizar(historicoDaFoto())
        assertEquals(TotaisDoPeriodo(3, 0, 2, 1, 0), o.totais)
        assertEquals("3 ocorrências: 2 sem confirmação, 1 confirmada", textoDosTotais(o.totais))
        assertEquals("1 ocorrência: 1 em andamento · 2 alertas", textoDosTotais(TotaisDoPeriodo(1, 1, 0, 0, 2)))
        assertEquals("Nenhuma ocorrência nem alerta no período.", textoDosTotais(TotaisDoPeriodo(0, 0, 0, 0, 0)))
    }

    @Test
    fun soDadosDoCelularFiltraEpisodiosEAlertasDeOutraFonte() {
        val h = historicoDaFoto().copy(
            episodios = historicoDaFoto().episodios + ep("w", "esp32", "20:00:00", "EXPIRADO"),
            alertas = listOf(
                alerta("cel", "21:00:00", "alerta_luz_inadequada"),
                alerta("esp32", "21:10:00", "alerta_imobilidade"),
                alerta("esp32", "21:11:00", "alerta_temperatura_corporal_alta")
            ),
            confirmacoes = historicoDaFoto().confirmacoes + conf("w", "20:00:03", "push.ack", "ATIVADO")
        )
        val o = organizar(h)
        val chaves = o.dias.flatMap { it.itens }.map { it.chave }
        assertFalse(chaves.contains("ep:w"))
        assertEquals(3 + 1, chaves.size)
        assertEquals(3, o.ocultos)
        assertEquals(1, o.totais.alertas)
        assertEquals("Mostrando só dados coletados pelo celular. 3 registros de outras fontes ficaram de fora.", textoDaNota(o))
    }

    @Test
    fun semOFiltroMostraTudo() {
        val h = historicoDaFoto().copy(alertas = listOf(alerta("esp32", "21:10:00", "alerta_imobilidade")))
        val o = organizar(h, emptySet(), somente = false)
        assertEquals(4, o.dias.flatMap { it.itens }.size)
        assertEquals(0, o.ocultos)
        assertNull(textoDaNota(o))
    }

    @Test
    fun semDispositivoDoCelularNadaApareceMasOAvisoDizPorque() {
        val o = organizar(historicoDaFoto(), emptySet())
        assertTrue(o.dias.isEmpty())
        assertEquals(3, o.ocultos)
        assertTrue(textoDaNota(o)!!.contains("3 registros de outras fontes"))
    }

    @Test
    fun dispositivosDoCelularVemDoEstado() {
        val e = Estado(1, agora, listOf(Comunicacao("cel", "app", agora), Comunicacao("esp32", "wokwi", agora)), null, emptyList())
        assertEquals(setOf("cel"), dispositivosDoCelular(e))
        assertEquals(emptySet<String>(), dispositivosDoCelular(null))
    }

    @Test
    fun alertaDeLuzEInformativoEOutroTipoNovoEAtencao() {
        val h = Historico(1, agora, listOf(alerta("cel", "21:00:00", "alerta_luz_inadequada", "Luz fria"), alerta("cel", "21:01:00", "alerta_novo_tipo")),
            emptyList(), emptyList())
        val itens = organizar(h).dias[0].itens
        assertEquals("Novo tipo", itens[0].titulo)
        assertEquals(Prioridade.ATENCAO, itens[0].prioridade)
        assertEquals("Luz inadequada", itens[1].titulo)
        assertEquals(Prioridade.INFORMATIVO, itens[1].prioridade)
        assertEquals("Luz fria", itens[1].resumo)
    }

    @Test
    fun tiposComoOServidorMandaLuzDoEsp32EInformativaEBatimentoEAtencao() {
        // a rota devolve o tipo sem o prefixo "alerta_"; o ESP32 ("esp") nao e do celular, por isso somente = false
        val h = Historico(1, agora, listOf(alerta("esp", "21:00:00", "ambiente_escuro"), alerta("esp", "21:01:00", "luz_acesa_de_madrugada"),
            alerta("esp", "21:02:00", "batimento_alto"), alerta("cel", "21:03:00", "luz_inadequada")), emptyList(), emptyList())
        val porTitulo = organizar(h, somente = false).dias[0].itens.associateBy { it.titulo }
        assertEquals(Prioridade.INFORMATIVO, porTitulo["Ambiente escuro"]!!.prioridade)
        assertEquals(Prioridade.INFORMATIVO, porTitulo["Luz acesa de madrugada"]!!.prioridade)
        assertEquals(Prioridade.INFORMATIVO, porTitulo["Luz inadequada"]!!.prioridade)
        assertEquals(Prioridade.ATENCAO, porTitulo["Batimento alto"]!!.prioridade)
        assertTrue(alertaDoCelular("luz_inadequada") && alertaDoCelular("alerta_luz_inadequada"))
        assertFalse(alertaDoCelular("ambiente_escuro"))
    }

    @Test
    fun periodoCortaOsMaisAntigosEDiasTemRotulo() {
        val ontem = EpisodioCuidador("o", "cel", "queda", "encerrado", agora - 86_400_000L, null, null, "CONFIRMADO")
        val antigo = EpisodioCuidador("x", "cel", "queda", "encerrado", agora - 10 * 86_400_000L, null, null, "EXPIRADO")
        val semData = EpisodioCuidador("s", "cel", "queda", "encerrado", null, null, null, "EXPIRADO")
        val h = Historico(1, agora, emptyList(), emptyList(), historicoDaFoto().episodios + ontem + antigo + semData)
        val sete = organizar(h, dias = 7)
        assertEquals(listOf("Hoje", "Ontem"), sete.dias.map { it.rotulo })
        assertEquals(4, sete.totais.ocorrencias)
        val quinze = organizar(h, dias = 15)
        assertEquals(5, quinze.totais.ocorrencias)
        assertEquals("15/11", quinze.dias.last().rotulo)
    }

    @Test
    fun avisaQuandoOServidorChegouAoLimite() {
        val muitos = List(LIMITE_DE_ITENS_DO_HISTORICO) { conf(null, "10:00:00", "push.ack", "ATIVADO") }
        val o = organizar(historicoDaFoto().copy(confirmacoes = muitos))
        assertTrue(o.truncado)
        assertTrue(textoDaNota(o)!!.contains("no máximo 150 itens"))
        assertFalse(organizar(historicoDaFoto()).truncado)
    }

    @Test
    fun confirmacaoSemEpisodioNaoViraCartao() {
        val h = historicoDaFoto().copy(episodios = emptyList(), confirmacoes = listOf(conf(null, "21:00:00", "push.ack", "ATIVADO")))
        assertTrue(organizar(h).dias.isEmpty())
    }

    @Test
    fun padraoMostraTudoQueOServidorEntregaDeQualquerFonte() {
        val h = historicoDaFoto().copy(
            episodios = historicoDaFoto().episodios + ep("w", "esp32", "20:00:00", "EXPIRADO"),
            alertas = listOf(alerta("esp32", "21:10:00", "alerta_imobilidade"), alerta("esp32", "21:11:00", "alerta_temperatura_corporal_alta"))
        )
        val o = organizarHistorico(h, emptySet(), agora, 7, utc)          // sem filtro explicito: vale o padrao
        assertFalse(SOMENTE_DADOS_DO_CELULAR)
        assertEquals(6, o.dias.flatMap { it.itens }.size)
        assertEquals(0, o.ocultos)
        assertNull(textoDaNota(o))
    }
}
