package com.example.sensorapp

import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

/** Ultima comunicacao de um dispositivo. [instante] e null se a data veio em formato ilegivel. */
data class Comunicacao(val deviceId: String, val fonte: String, val instante: Long?)

data class AlertaCuidador(val instante: Long?, val deviceId: String, val tipo: String, val mensagem: String, val episodioId: String?)

data class ConfirmacaoCuidador(
    val instante: Long?,
    val tipo: String,
    val episodioId: String?,
    val resultado: String?,
    val estado: String?,
    val motivo: String?
)

data class EpisodioCuidador(
    val episodioId: String,
    val deviceId: String,
    val tipo: String,
    val estado: String,
    val abertoEm: Long?,
    val atualizadoEm: Long?,
    val encerradoEm: Long?,
    val resultado: String?
)

/**
 * Ultimo sinais.leitura valido do ESP32 (`ultimosSinais` do estado). Cada valor e null se faltou ou veio invalido naquele
 * evento. O batimento e SIMULADO pelo firmware. [instante] e o relogio do servidor.
 */
data class UltimosSinais(val instante: Long, val temperaturaC: Double?, val batimentoBpm: Int?)

/** Resposta de GET /cuidador/<user_id>/estado. [geradoEm] e o relogio do servidor, em milissegundos. */
data class Estado(
    val userId: Int,
    val geradoEm: Long,
    val comunicacoes: List<Comunicacao>,
    val episodioAberto: EpisodioCuidador?,
    val alertas: List<AlertaCuidador>,
    /** null: sem sinais vitais recentes (ou campo ausente/ilegivel: e opcional e nao invalida a resposta). */
    val ultimosSinais: UltimosSinais? = null
)

/** Resposta de GET /cuidador/<user_id>/historico, mais recentes primeiro. */
data class Historico(
    val userId: Int,
    val geradoEm: Long,
    val alertas: List<AlertaCuidador>,
    val confirmacoes: List<ConfirmacaoCuidador>,
    val episodios: List<EpisodioCuidador>
)

/**
 * Le a resposta (ja decifrada) do estado. Devolve null, sem lancar excecao, se faltar campo obrigatorio ou se algum tipo
 * estiver errado: a tela ignora a resposta e mantem o ultimo dado.
 */
fun lerEstado(json: String): Estado? {
    val raiz = objeto(json) ?: return null
    val (userId, geradoEm) = cabecalho(raiz) ?: return null
    val comunicacoes = lista(raiz.opt("comunicacoes")) { comunicacao(it) } ?: return null
    if (!raiz.has("episodioAberto")) return null
    val bruto = raiz.opt("episodioAberto")
    val episodioAberto = when (bruto) {
        JSONObject.NULL -> null
        is JSONObject -> episodio(bruto) ?: return null
        else -> return null
    }
    val alertas = lista(raiz.opt("alertas")) { alerta(it) } ?: return null
    return Estado(userId, geradoEm, comunicacoes, episodioAberto, alertas, ultimosSinais(raiz.opt("ultimosSinais")))
}

/** Como [lerEstado], para a resposta do historico. */
fun lerHistorico(json: String): Historico? {
    val raiz = objeto(json) ?: return null
    val (userId, geradoEm) = cabecalho(raiz) ?: return null
    val alertas = lista(raiz.opt("alertas")) { alerta(it) } ?: return null
    val confirmacoes = lista(raiz.opt("confirmacoes")) { confirmacao(it) } ?: return null
    val episodios = lista(raiz.opt("episodios")) { episodio(it) } ?: return null
    return Historico(userId, geradoEm, alertas, confirmacoes, episodios)
}

// ---------------------------------------------------------------- painel do estado

/**
 * Sem noticia ha mais que isso, o dispositivo (ou a leitura dos sinais) deixa de contar como "no ar". O ESP32 manda os
 * sinais a cada 3 s e o celular envia a cada 1 s: 2 min da folga para a rede oscilar sem acender o aviso.
 */
const val LIMITE_NO_AR_MS = 2 * 60_000L

/** Faixa do topo: ha episodio esperando resposta (queda ou imobilidade) ou nao. */
data class BlocoDoEpisodio(val aberto: Boolean, val titulo: String, val detalhe: String)

/** Ultimos sinais do ESP32 ja formatados. Valor que faltou vem null. [recente] e false se a leitura passou de [LIMITE_NO_AR_MS]. */
data class BlocoDosSinais(val temperatura: String?, val batimento: String?, val medicao: String, val recente: Boolean)

data class LinhaDoDispositivo(val nome: String, val deviceId: String, val quando: String, val noAr: Boolean)

data class LinhaDoAlerta(val titulo: String, val quando: String, val selo: String, val prioridade: Prioridade)

/** A secao "Estado" da tela do cuidador, pronta para desenhar: a Activity so monta as views. */
data class PainelDoEstado(
    val episodio: BlocoDoEpisodio,
    /** null: nenhuma leitura de sinais recebida (o campo e opcional no estado). */
    val sinais: BlocoDosSinais?,
    val dispositivos: List<LinhaDoDispositivo>,
    val alertas: List<LinhaDoAlerta>
)

/**
 * Monta o painel do estado. [decorridoMs] e o tempo local desde a chegada da resposta: cada idade e (geradoEm - instante),
 * os dois do servidor, mais esse tempo; o relogio do celular nao entra.
 */
fun painelDoEstado(estado: Estado, decorridoMs: Long, fuso: TimeZone = TimeZone.getDefault()): PainelDoEstado {
    val agoraServidor = estado.geradoEm + decorridoMs
    return PainelDoEstado(
        episodio = blocoDoEpisodio(estado.episodioAberto, fuso),
        sinais = estado.ultimosSinais?.let { blocoDosSinais(it, agoraServidor - it.instante) },
        dispositivos = estado.comunicacoes.map { linhaDoDispositivo(it, agoraServidor) },
        alertas = estado.alertas.map { linhaDoAlerta(it, agoraServidor, fuso) }
    )
}

private fun blocoDoEpisodio(e: EpisodioCuidador?, fuso: TimeZone): BlocoDoEpisodio =
    if (e == null) {
        BlocoDoEpisodio(false, "Nenhum episódio em aberto", "Nenhuma suspeita de queda ou de imobilidade esperando resposta.")
    } else {
        BlocoDoEpisodio(
            true,
            "${rotulo(e.tipo)}: ${estadoLegivel(e.estado)}",
            e.abertoEm?.let { "Desde " + hora(it, fuso) + ". O pedido de confirmação está nos dispositivos da pessoa." }
                ?: "O pedido de confirmação está nos dispositivos da pessoa."
        )
    }

/** "36,5 °C", "73 bpm" e "Medido há 8 s"; leitura velha: "Sem leitura recente: a última foi há 6 min". */
fun blocoDosSinais(s: UltimosSinais, idadeMs: Long): BlocoDosSinais {
    val recente = idadeMs < LIMITE_NO_AR_MS
    return BlocoDosSinais(
        temperatura = s.temperaturaC?.let { String.format(Locale.forLanguageTag("pt-BR"), "%.1f", it) + " °C" },
        batimento = s.batimentoBpm?.let { "$it bpm" },
        medicao = if (recente) "Medido " + ha(idadeMs) else "Sem leitura recente: a última foi " + ha(idadeMs),
        recente = recente
    )
}

private fun linhaDoDispositivo(c: Comunicacao, agoraServidor: Long): LinhaDoDispositivo {
    val idade = c.instante?.let { agoraServidor - it }
    return LinhaDoDispositivo(
        nome = when (c.fonte) {
            "wokwi" -> "Dispositivo da casa (ESP32)"
            FONTE_CELULAR -> "Celular"
            else -> rotulo(c.fonte)
        },
        deviceId = c.deviceId,
        quando = idade?.let { ha(it).replaceFirstChar { ch -> ch.titlecase(Locale.ROOT) } } ?: "Sem data",
        noAr = idade != null && idade < LIMITE_NO_AR_MS
    )
}

/** Mesmo titulo e mesma prioridade do cartao do historico; quando: "Hoje 16:57", "Ontem 16:09" ou "05/12 23:02". */
private fun linhaDoAlerta(a: AlertaCuidador, agoraServidor: Long, fuso: TimeZone): LinhaDoAlerta {
    val luz = tipoDeAlerta(a.tipo) in TIPOS_DE_ALERTA_DE_LUZ
    return LinhaDoAlerta(
        titulo = rotulo(tipoDeAlerta(a.tipo)),
        quando = a.instante?.let { rotuloDoDia(it, agoraServidor, fuso) + " " + hora(it, fuso) } ?: "",
        selo = if (luz) "Informativo" else "Atenção",
        prioridade = if (luz) Prioridade.INFORMATIVO else Prioridade.ATENCAO
    )
}

/**
 * Alertas, confirmacoes e episodios numa lista so, do mais recente para o mais antigo. Item sem data legivel vai para o
 * fim e mostra so a descricao.
 */
fun linhasDoHistorico(historico: Historico, fuso: TimeZone = TimeZone.getDefault()): List<String> {
    val itens = mutableListOf<Pair<Long?, String>>()
    for (a in historico.alertas) itens.add(a.instante to descricao(a))
    for (c in historico.confirmacoes) itens.add(c.instante to descricao(c))
    for (e in historico.episodios) itens.add(e.abertoEm to descricao(e))
    // sortedByDescending e estavel; null conta como o mais antigo.
    return itens.sortedByDescending { it.first ?: Long.MIN_VALUE }.map { comData(it.first, it.second, fuso) }
}

/** Idade em texto curto: "agora", "há 40 s", "há 3 min", "há 2 h", "há 5 dias". Valor negativo conta como zero. */
fun ha(ms: Long): String {
    val s = maxOf(ms, 0L) / 1000
    return when {
        s < 5 -> "agora"
        s < 60 -> "há $s s"
        s < 3600 -> "há ${s / 60} min"
        s < 86400 -> "há ${s / 3600} h"
        else -> "há ${s / 86400} dias"
    }
}

// ---------------------------------------------------------------- descricoes

private fun descricao(a: AlertaCuidador) = "Alerta: " + semSublinhado(a.tipo.removePrefix("alerta_"))

private fun descricao(c: ConfirmacaoCuidador): String {
    val texto = when (c.estado) {
        "ESTOU_BEM" -> "Estou bem"
        "SEM_RESPOSTA" -> "Sem resposta"
        else -> c.resultado?.let { semSublinhado(it.lowercase(Locale.ROOT)) } ?: semSublinhado(c.tipo)
    }
    return "Confirmação: $texto"
}

private fun descricao(e: EpisodioCuidador): String {
    val situacao = e.resultado?.let { it.lowercase(Locale.ROOT) } ?: e.estado
    return "${rotulo(e.tipo)}: ${estadoLegivel(situacao)}"
}

private fun rotulo(tipo: String): String = semSublinhado(tipo).replaceFirstChar { it.titlecase(Locale.ROOT) }

/** Estado do episodio para a tela: so "aguardando_confirmacao" precisa de acento. */
private fun estadoLegivel(estado: String) =
    if (estado == "aguardando_confirmacao") "aguardando confirmação" else semSublinhado(estado)

private fun semSublinhado(texto: String) = texto.replace('_', ' ').replace('.', ' ')

private fun comData(instante: Long?, texto: String, fuso: TimeZone) =
    if (instante == null) texto else dataHora(instante, fuso) + "  " + texto

private fun hora(millis: Long, fuso: TimeZone): String {
    val formato = SimpleDateFormat("HH:mm", Locale.US)
    formato.timeZone = fuso
    return formato.format(java.util.Date(millis))
}

private fun dataHora(millis: Long, fuso: TimeZone): String {
    val formato = SimpleDateFormat("dd/MM HH:mm", Locale.US)
    formato.timeZone = fuso
    return formato.format(java.util.Date(millis))
}

// ---------------------------------------------------------------- leitura (org.json)
// opt() + tipo explicito de proposito: optString/optInt convertem outros tipos em vez de recusar.

private fun objeto(json: String): JSONObject? = try {
    JSONObject(json)
} catch (e: org.json.JSONException) {
    null
}

/** userId e geradoEm; null se schemaVersion nao for 1 ou se algum dos tres faltar. */
private fun cabecalho(raiz: JSONObject): Pair<Int, Long>? {
    if ((raiz.opt("schemaVersion") as? Number)?.toInt() != 1) return null
    val userId = (raiz.opt("userId") as? Number)?.toInt() ?: return null
    val geradoEm = lerIso8601(raiz.opt("geradoEm") as? String) ?: return null
    return userId to geradoEm
}

/** Todos os itens ou nada: um item invalido invalida a lista. */
private fun <T> lista(bruto: Any?, ler: (JSONObject) -> T?): List<T>? {
    val arr = bruto as? JSONArray ?: return null
    val itens = ArrayList<T>(arr.length())
    for (i in 0 until arr.length()) {
        itens.add(ler(arr.opt(i) as? JSONObject ?: return null) ?: return null)
    }
    return itens
}

/** Texto opcional: ausente ou null viram null; outro tipo tambem (campo opcional nao invalida a resposta). */
private fun JSONObject.texto(chave: String): String? = opt(chave) as? String

private fun JSONObject.instante(chave: String): Long? = lerIso8601(texto(chave))

private fun comunicacao(o: JSONObject): Comunicacao? {
    return Comunicacao(
        deviceId = o.texto("deviceId") ?: return null,
        fonte = o.texto("fonte") ?: return null,
        instante = o.instante("instante")
    )
}

/** Tolerante: ausente, null, sem instante ou sem nenhum valor valido = null. Tipo errado num valor = so aquele valor null. */
private fun ultimosSinais(bruto: Any?): UltimosSinais? {
    val o = bruto as? JSONObject ?: return null
    val instante = o.instante("instante") ?: return null
    val temperatura = (o.opt("temperaturaCorporalC") as? Number)?.toDouble()?.takeIf { it.isFinite() }
    val batimento = (o.opt("batimentoBpm") as? Number)?.toInt()
    if (temperatura == null && batimento == null) return null
    return UltimosSinais(instante, temperatura, batimento)
}

private fun alerta(o: JSONObject): AlertaCuidador? {
    return AlertaCuidador(
        instante = o.instante("instante"),
        deviceId = o.texto("deviceId") ?: return null,
        tipo = o.texto("tipo") ?: return null,
        mensagem = o.texto("mensagem") ?: return null,
        episodioId = o.texto("episodioId")
    )
}

private fun confirmacao(o: JSONObject): ConfirmacaoCuidador? {
    return ConfirmacaoCuidador(
        instante = o.instante("instante"),
        tipo = o.texto("tipo") ?: return null,
        episodioId = o.texto("episodioId"),
        resultado = o.texto("resultado"),
        estado = o.texto("estado"),
        motivo = o.texto("motivo")
    )
}

private fun episodio(o: JSONObject): EpisodioCuidador? {
    return EpisodioCuidador(
        episodioId = o.texto("episodioId") ?: return null,
        deviceId = o.texto("deviceId") ?: return null,
        tipo = o.texto("tipo") ?: return null,
        estado = o.texto("estado") ?: return null,
        abertoEm = o.instante("abertoEm"),
        atualizadoEm = o.instante("atualizadoEm"),
        encerradoEm = o.instante("encerradoEm"),
        resultado = o.texto("resultado")
    )
}
