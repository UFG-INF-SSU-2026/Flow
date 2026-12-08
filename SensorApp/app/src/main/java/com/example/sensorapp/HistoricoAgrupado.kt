package com.example.sensorapp

import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/*
 * Historico do cuidador organizado para a tela: um cartao por episodio (em vez de uma linha por registro), agrupado por
 * dia, com prioridade e totais do periodo. Sem android.*: roda na JVM.
 *
 * Origem dos dados. O celular so coleta aceleracao e luz (MonitorService/MainActivity); temperatura corporal, batimento
 * (simulado), a luz de outro comodo e a imobilidade medida pelo ESP32 vem do Wokwi. Com [SOMENTE_DADOS_DO_CELULAR] ligado, o historico mostra apenas o que nasceu em
 * dispositivo de fonte "app": episodios e alertas cujo `deviceId` e de um dispositivo que o estado informa como "app".
 * As confirmacoes seguem o episodio a que pertencem.
 */

/**
 * Filtro "so dados coletados pelo celular". Desligado (padrao): a tela mostra toda metrica, alerta e episodio que o
 * servidor entrega ao cuidador, de qualquer fonte, e so o que tem dado. Ligado: so o que nasceu em dispositivo "app".
 */
const val SOMENTE_DADOS_DO_CELULAR = false

/** Fonte (campo `fonte` das comunicacoes) do celular. */
const val FONTE_CELULAR = "app"

/**
 * Tipos de alerta que so o celular produz (leitura de luz). Os demais alertas conhecidos nascem no ESP32. O servidor manda o
 * tipo SEM o prefixo "alerta_" ("luz_inadequada"); compare sempre com [tipoDeAlerta], que aceita as duas formas.
 */
val TIPOS_DE_ALERTA_DO_CELULAR: Set<String> = setOf("luz_inadequada")

/** Alertas de luz (do celular e do ESP32): informativos, e nao de atencao como os de saude e de queda. */
val TIPOS_DE_ALERTA_DE_LUZ: Set<String> = setOf("luz_inadequada", "ambiente_escuro", "luz_acesa_de_madrugada")

/** O tipo do alerta sem o prefixo "alerta_" (o servidor ja manda assim; tolera a forma com prefixo). */
fun tipoDeAlerta(tipo: String): String = tipo.removePrefix("alerta_")

/** O alerta nasceu no celular? */
fun alertaDoCelular(tipo: String): Boolean = tipoDeAlerta(tipo) in TIPOS_DE_ALERTA_DO_CELULAR

/** O servidor devolve ate este numero de itens em cada lista do historico (HISTORICO_CUIDADOR_MAX). */
const val LIMITE_DE_ITENS_DO_HISTORICO = 150

private const val DIA_MS = 86_400_000L

/**
 * Nivel de destaque do item. NAO e uma regra clinica nem vem do servidor: so descreve o que o dado diz sobre o ciclo de
 * confirmacao (aberto, expirado, confirmado) e a natureza do alerta.
 */
enum class Prioridade { URGENTE, SEM_CONFIRMACAO, ATENCAO, INFORMATIVO }

data class ItemHistorico(
    val chave: String,
    val instante: Long?,
    val hora: String,
    val prioridade: Prioridade,
    val selo: String,
    val titulo: String,
    val resumo: String,
    val detalhes: List<String>
)

data class DiaHistorico(val rotulo: String, val itens: List<ItemHistorico>)

data class TotaisDoPeriodo(
    val ocorrencias: Int,
    val emAndamento: Int,
    val semConfirmacao: Int,
    val confirmadas: Int,
    val alertas: Int
)

data class HistoricoOrganizado(
    val dias: List<DiaHistorico>,
    val totais: TotaisDoPeriodo,
    /** Episodios e alertas deixados de fora por nao serem do celular. */
    val ocultos: Int,
    /** Alguma lista chegou ao limite do servidor: pode haver registros mais antigos que nao vieram. */
    val truncado: Boolean,
    val somenteCelular: Boolean
)

/** `deviceId` dos dispositivos que o estado informa como de fonte "app". Sem estado: vazio. */
fun dispositivosDoCelular(estado: Estado?): Set<String> =
    estado?.comunicacoes?.filter { it.fonte == FONTE_CELULAR }?.map { it.deviceId }?.toSet().orEmpty()

/**
 * Organiza o historico: filtra a origem, corta o periodo (os [dias] mais recentes, contados a partir de [agoraMs], o
 * relogio do servidor), junta cada episodio com suas confirmacoes e agrupa por dia, do mais recente para o mais antigo.
 * Item sem data legivel fica de fora (nao da para dizer se esta no periodo).
 */
fun organizarHistorico(
    historico: Historico,
    dispositivosDoCelular: Set<String>,
    agoraMs: Long,
    dias: Int,
    fuso: TimeZone = TimeZone.getDefault(),
    somenteCelular: Boolean = SOMENTE_DADOS_DO_CELULAR
): HistoricoOrganizado {
    val episodios = historico.episodios.filter { !somenteCelular || it.deviceId in dispositivosDoCelular }
    val alertas = historico.alertas.filter { !somenteCelular || it.deviceId in dispositivosDoCelular }
    val ocultos = (historico.episodios.size - episodios.size) + (historico.alertas.size - alertas.size)
    val corte = agoraMs - dias * DIA_MS

    val confirmacoes = historico.confirmacoes.filter { it.episodioId != null }.groupBy { it.episodioId }
    val dosEpisodios = episodios.filter { (it.abertoEm ?: return@filter false) >= corte }
    val dosAlertas = alertas.filter { (it.instante ?: return@filter false) >= corte }

    val itens = dosEpisodios.map { itemDoEpisodio(it, confirmacoes[it.episodioId].orEmpty(), fuso) } +
        dosAlertas.map { itemDoAlerta(it, fuso) }
    val ordenados = itens.sortedByDescending { it.instante ?: Long.MIN_VALUE }

    val porDia = LinkedHashMap<String, MutableList<ItemHistorico>>()
    for (item in ordenados) porDia.getOrPut(rotuloDoDia(item.instante!!, agoraMs, fuso)) { mutableListOf() }.add(item)

    val totais = TotaisDoPeriodo(
        ocorrencias = dosEpisodios.size,
        emAndamento = dosEpisodios.count { it.estado != "encerrado" },
        semConfirmacao = dosEpisodios.count { it.estado == "encerrado" && it.resultado.maiuscula() == "EXPIRADO" },
        confirmadas = dosEpisodios.count { it.estado == "encerrado" && it.resultado.maiuscula() == "CONFIRMADO" },
        alertas = dosAlertas.size
    )
    val truncado = historico.alertas.size >= LIMITE_DE_ITENS_DO_HISTORICO ||
        historico.episodios.size >= LIMITE_DE_ITENS_DO_HISTORICO ||
        historico.confirmacoes.size >= LIMITE_DE_ITENS_DO_HISTORICO
    return HistoricoOrganizado(porDia.map { DiaHistorico(it.key, it.value) }, totais, ocultos, truncado, somenteCelular)
}

/** Totais em uma linha: "3 ocorrências: 2 sem confirmação, 1 confirmada · 1 alerta". */
fun textoDosTotais(t: TotaisDoPeriodo): String {
    if (t.ocorrencias == 0 && t.alertas == 0) return "Nenhuma ocorrência nem alerta no período."
    val partes = mutableListOf<String>()
    if (t.ocorrencias > 0) {
        val detalhe = mutableListOf<String>()
        if (t.emAndamento > 0) detalhe.add("${t.emAndamento} em andamento")
        if (t.semConfirmacao > 0) detalhe.add("${t.semConfirmacao} sem confirmação")
        if (t.confirmadas > 0) detalhe.add("${t.confirmadas} ${if (t.confirmadas == 1) "confirmada" else "confirmadas"}")
        val base = "${t.ocorrencias} ${if (t.ocorrencias == 1) "ocorrência" else "ocorrências"}"
        partes.add(if (detalhe.isEmpty()) base else "$base: ${detalhe.joinToString(", ")}")
    }
    if (t.alertas > 0) partes.add("${t.alertas} ${if (t.alertas == 1) "alerta" else "alertas"}")
    return partes.joinToString(" · ")
}

/** Aviso sobre a origem e o limite dos dados mostrados; null se nao ha nada a dizer. */
fun textoDaNota(o: HistoricoOrganizado): String? {
    val frases = mutableListOf<String>()
    if (o.somenteCelular) {
        frases.add("Mostrando só dados coletados pelo celular.")
        if (o.ocultos > 0) {
            frases.add("${o.ocultos} ${if (o.ocultos == 1) "registro de outra fonte ficou" else "registros de outras fontes ficaram"} de fora.")
        }
    }
    if (o.truncado) frases.add("O servidor entrega no máximo $LIMITE_DE_ITENS_DO_HISTORICO itens por lista: pode haver registros mais antigos.")
    return if (frases.isEmpty()) null else frases.joinToString(" ")
}

// ---------------------------------------------------------------- itens

private fun itemDoEpisodio(e: EpisodioCuidador, confirmacoes: List<ConfirmacaoCuidador>, fuso: TimeZone): ItemHistorico {
    val aberto = e.estado != "encerrado"
    val resultado = e.resultado.maiuscula()
    val prioridade: Prioridade
    val selo: String
    val resumo: String
    when {
        aberto -> {
            prioridade = Prioridade.URGENTE
            selo = "Aguardando confirmação"
            resumo = e.abertoEm?.let { "Aguardando resposta desde ${formatar(it, "HH:mm", fuso)}" } ?: "Aguardando resposta"
        }
        resultado == "EXPIRADO" -> {
            prioridade = Prioridade.SEM_CONFIRMACAO
            selo = "Sem confirmação"
            resumo = "Prazo esgotado sem resposta"
        }
        resultado == "CONFIRMADO" -> {
            prioridade = Prioridade.INFORMATIVO
            selo = "Confirmado"
            val resposta = confirmacoes.firstOrNull { it.tipo == "confirmacao.resposta" && it.estado == "ESTOU_BEM" }
            val segundos = if (resposta?.instante != null && e.abertoEm != null) (resposta.instante - e.abertoEm) / 1000 else -1L
            resumo = if (segundos >= 0) "Respondeu “Estou bem” em $segundos s" else "Respondeu “Estou bem”"
        }
        else -> {
            prioridade = Prioridade.ATENCAO
            selo = "Encerrado"
            resumo = e.resultado?.let { "Resultado: ${semSublinhado(it.lowercase(Locale.ROOT))}" } ?: "Encerrado"
        }
    }
    return ItemHistorico(
        chave = "ep:${e.episodioId}",
        instante = e.abertoEm,
        hora = e.abertoEm?.let { formatar(it, "HH:mm", fuso) } ?: "",
        prioridade = prioridade,
        selo = selo,
        titulo = capitalizar(semSublinhado(e.tipo)),
        resumo = resumo,
        detalhes = detalhesDoEpisodio(e, confirmacoes, fuso)
    )
}

/** Linha do tempo do episodio, em ordem: abertura, o que o dispositivo respondeu (repeticoes juntas) e o encerramento. */
private fun detalhesDoEpisodio(e: EpisodioCuidador, confirmacoes: List<ConfirmacaoCuidador>, fuso: TimeZone): List<String> {
    val linhas = mutableListOf<Pair<Long?, String>>()
    e.abertoEm?.let { linhas.add(it to "Episódio aberto") }
    val relevantes = confirmacoes.filter { it.tipo != "episodio.aberto" && it.tipo != "episodio.encerrado" }
    for ((_, grupo) in relevantes.groupBy { it.tipo to it.estado }) {
        val primeira = grupo.minByOrNull { it.instante ?: Long.MAX_VALUE }!!
        val vezes = if (grupo.size > 1) " (×${grupo.size})" else ""
        linhas.add(primeira.instante to textoDaConfirmacao(primeira) + vezes)
    }
    if (e.estado == "encerrado") {
        val como = when (e.resultado.maiuscula()) {
            "CONFIRMADO" -> "confirmado"
            "EXPIRADO" -> "prazo esgotado"
            else -> e.resultado?.let { semSublinhado(it.lowercase(Locale.ROOT)) } ?: "sem resultado informado"
        }
        linhas.add((e.encerradoEm ?: e.atualizadoEm) to "Encerrado: $como")
    }
    return linhas.sortedBy { it.first ?: Long.MAX_VALUE }
        .map { (quando, texto) -> if (quando == null) texto else formatar(quando, "HH:mm:ss", fuso) + "  " + texto }
}

private fun textoDaConfirmacao(c: ConfirmacaoCuidador): String = when (c.tipo) {
    "push.ack" -> when (c.estado) {
        "ATIVADO" -> "Aviso entregue ao dispositivo"
        "REJEITADO" -> "Aviso rejeitado pelo dispositivo"
        else -> "Aviso: " + semSublinhado((c.estado ?: "sem estado").lowercase(Locale.ROOT))
    }
    "confirmacao.resposta" -> when (c.estado) {
        "ESTOU_BEM" -> "Respondeu “Estou bem”"
        "SEM_RESPOSTA" -> "Dispositivo informou: sem resposta"
        else -> "Resposta: " + semSublinhado((c.estado ?: "sem estado").lowercase(Locale.ROOT))
    }
    else -> capitalizar(semSublinhado(c.tipo))
}

private fun itemDoAlerta(a: AlertaCuidador, fuso: TimeZone): ItemHistorico {
    val luz = tipoDeAlerta(a.tipo) in TIPOS_DE_ALERTA_DE_LUZ
    return ItemHistorico(
        chave = "al:${a.instante}:${a.deviceId}:${a.tipo}",
        instante = a.instante,
        hora = a.instante?.let { formatar(it, "HH:mm", fuso) } ?: "",
        prioridade = if (luz) Prioridade.INFORMATIVO else Prioridade.ATENCAO,
        selo = if (luz) "Informativo" else "Atenção",
        titulo = capitalizar(semSublinhado(a.tipo.removePrefix("alerta_"))),
        resumo = a.mensagem,
        detalhes = emptyList()
    )
}

// ---------------------------------------------------------------- texto e datas

private fun String?.maiuscula(): String? = this?.uppercase(Locale.ROOT)

private fun semSublinhado(texto: String) = texto.replace('_', ' ').replace('.', ' ')

private fun capitalizar(texto: String) = texto.lowercase(Locale.ROOT).replaceFirstChar { it.titlecase(Locale.ROOT) }

private fun formatar(millis: Long, padrao: String, fuso: TimeZone): String {
    val formato = SimpleDateFormat(padrao, Locale.US)
    formato.timeZone = fuso
    return formato.format(Date(millis))
}

/** "Hoje", "Ontem" ou "dd/MM", pelo dia no [fuso] em relacao a [agoraMs]. */
internal fun rotuloDoDia(instante: Long, agoraMs: Long, fuso: TimeZone): String {
    val dia = formatar(instante, "yyyyMMdd", fuso)
    val hoje = formatar(agoraMs, "yyyyMMdd", fuso)
    val ontem = Calendar.getInstance(fuso).apply { timeInMillis = agoraMs; add(Calendar.DAY_OF_MONTH, -1) }
        .let { formatar(it.timeInMillis, "yyyyMMdd", fuso) }
    return when (dia) {
        hoje -> "Hoje"
        ontem -> "Ontem"
        else -> formatar(instante, "dd/MM", fuso)
    }
}
