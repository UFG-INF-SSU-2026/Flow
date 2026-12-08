package com.example.sensorapp

import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.abs

/*
 * Resposta de GET /cuidador/<user_id>/resumo?periodo=...: leitura tolerante, grade de tempo, escalas e segmentos dos
 * graficos. Sem android.*: roda na JVM.
 *
 * Metricas que a rota entrega: atividade, temperatura corporal, batimento (SIMULADO pelo firmware do ESP32), luz do celular
 * e luz do ESP32 (lugares diferentes: nunca misturadas) e contagem de alertas por tipo. Uma metrica so vira grafico se ha ao
 * menos um valor dela no periodo ([graficosDoResumo]). Localizacao nao existe na resposta (o servidor nunca a devolve ao
 * cuidador).
 */

/** Periodos aceitos pela rota (lista fechada do servidor) e como aparecem no seletor da tela. */
enum class Periodo(val parametro: String, val rotulo: String, val dias: Int) {
    SETE_DIAS("7d", "7 dias", 7),
    QUINZE_DIAS("15d", "15 dias", 15),
    UM_MES("30d", "1 mês", 30),
    TRES_MESES("90d", "3 meses", 90)
}

/** Resumo de um intervalo. [min] e [max] podem faltar; [media] e obrigatoria. */
data class MedidaResumo(val min: Double?, val media: Double, val max: Double?)

data class PontoResumo(
    val instante: Long,
    val atividade: MedidaResumo?,
    val temperatura: MedidaResumo?,
    val batimento: MedidaResumo?,
    /** `luzApp`: a luz medida pelo celular. */
    val luzCelular: MedidaResumo?,
    /** `luzWokwi`: a luz medida pelo ESP32, em outro comodo. */
    val luzEsp32: MedidaResumo?,
    /** tipo do alerta -> quantidade no intervalo (so os que ocorreram). */
    val alertas: Map<String, Int>
)

data class ResumoCuidador(
    val userId: Int,
    val geradoEm: Long,
    val periodo: String,
    val bucketSegundos: Long,
    val inicio: Long,
    val fim: Long,
    /** "app", "wokwi" ou null: de que fonte vem a serie de atividade do periodo. */
    val atividadeFonte: String?,
    val pontos: List<PontoResumo>
)

/** Limite de seguranca da grade: o maior periodo tem ~90 intervalos. */
private const val MAX_INTERVALOS = 400

/** O servidor conta os intervalos a partir da meia-noite de America/Sao_Paulo (UTC-3), nao do fuso do aparelho. */
private val FUSO_DOS_INTERVALOS: TimeZone = TimeZone.getTimeZone("GMT-03:00")

/**
 * Le a resposta (ja decifrada). Devolve null, sem lancar excecao, se faltar algo do cabecalho (versao, usuario, datas,
 * tamanho do intervalo, lista de pontos). Dentro da lista, ponto sem data legivel e ignorado, campo de medida ausente ou
 * com tipo errado vira "sem dado" e a ordem dos pontos nao importa.
 */
fun lerResumo(json: String): ResumoCuidador? {
    val raiz = try {
        JSONObject(json)
    } catch (e: JSONException) {
        return null
    }
    if ((raiz.opt("schemaVersion") as? Number)?.toInt() != 1) return null
    val userId = (raiz.opt("userId") as? Number)?.toInt() ?: return null
    val geradoEm = lerIso8601(raiz.opt("geradoEm") as? String) ?: return null
    val periodo = raiz.opt("periodo") as? String ?: return null
    val bucket = (raiz.opt("bucketSegundos") as? Number)?.toLong()?.takeIf { it > 0 } ?: return null
    val inicio = lerIso8601(raiz.opt("inicio") as? String) ?: return null
    val fim = lerIso8601(raiz.opt("fim") as? String) ?: return null
    if (fim <= inicio) return null
    val brutos = raiz.opt("pontos") as? JSONArray ?: return null
    val pontos = ArrayList<PontoResumo>(brutos.length())
    for (i in 0 until brutos.length()) {
        val o = brutos.opt(i) as? JSONObject ?: continue
        val instante = lerIso8601(o.opt("instante") as? String) ?: continue
        pontos.add(PontoResumo(instante, medida(o.opt("atividade")), medida(o.opt("temperaturaCorporal")),
            medida(o.opt("batimento")), medida(o.opt("luzApp")), medida(o.opt("luzWokwi")), contagens(o.opt("alertas"))))
    }
    return ResumoCuidador(userId, geradoEm, periodo, bucket, inicio, fim, raiz.opt("atividadeFonte") as? String,
        pontos.sortedBy { it.instante })
}

private fun medida(bruto: Any?): MedidaResumo? {
    val o = bruto as? JSONObject ?: return null
    val media = (o.opt("media") as? Number)?.toDouble()?.takeIf { it.isFinite() } ?: return null
    return MedidaResumo((o.opt("min") as? Number)?.toDouble(), media, (o.opt("max") as? Number)?.toDouble())
}

private fun contagens(bruto: Any?): Map<String, Int> {
    val o = bruto as? JSONObject ?: return emptyMap()
    val saida = LinkedHashMap<String, Int>()
    for (tipo in o.keys()) {
        val quantidade = (o.opt(tipo) as? Number)?.toInt() ?: continue
        if (quantidade > 0) saida[tipo] = quantidade
    }
    return saida
}

// ---------------------------------------------------------------- grade e series

/** Inicio de cada intervalo do periodo (de `inicio` ate antes de `fim`, de `bucketSegundos` em `bucketSegundos`). */
fun grade(r: ResumoCuidador): List<Long> {
    val passo = r.bucketSegundos * 1000
    val n = minOf((r.fim - r.inicio + passo - 1) / passo, MAX_INTERVALOS.toLong()).toInt()
    return List(n) { r.inicio + it * passo }
}

/** Um ponto por intervalo da grade; intervalo ausente na resposta e intervalo sem dado sao a mesma coisa: null. */
fun pontosNaGrade(r: ResumoCuidador): List<PontoResumo?> {
    val porInstante = r.pontos.associateBy { it.instante }
    return grade(r).map { porInstante[it] }
}

/** A serie de atividade so existe se vier do celular (a do ESP32 mede de outro jeito e nao e mostrada). */
fun atividadeDisponivel(r: ResumoCuidador, somenteCelular: Boolean = SOMENTE_DADOS_DO_CELULAR): Boolean =
    r.atividadeFonte != null && (!somenteCelular || r.atividadeFonte == FONTE_CELULAR)

/** Media de atividade (m/s²) por intervalo; vazia se a fonte nao for mostravel. */
fun serieDeAtividade(r: ResumoCuidador, somenteCelular: Boolean = SOMENTE_DADOS_DO_CELULAR): List<Double?> =
    if (atividadeDisponivel(r, somenteCelular)) pontosNaGrade(r).map { it?.atividade?.media } else emptyList()

/** Media de luz (lux) do celular por intervalo. */
fun serieDeLuzDoCelular(r: ResumoCuidador): List<Double?> = pontosNaGrade(r).map { it?.luzCelular?.media }

/** Media de luz (lux) do ESP32 por intervalo. */
fun serieDeLuzDoEsp32(r: ResumoCuidador): List<Double?> = pontosNaGrade(r).map { it?.luzEsp32?.media }

/** Total de alertas por intervalo, so dos tipos do celular (ou de todos, com o filtro desligado). */
fun alertasPorIntervalo(r: ResumoCuidador, somenteCelular: Boolean = SOMENTE_DADOS_DO_CELULAR): List<Int> =
    pontosNaGrade(r).map { ponto ->
        ponto?.alertas?.filterKeys { !somenteCelular || alertaDoCelular(it) }?.values?.sum() ?: 0
    }

/** Faixa do eixo vertical. */
data class Escala(val min: Double, val max: Double)

/**
 * Faixa dos valores com 10% de folga. Todos nulos: null. Valores iguais (ou um so): abre uma faixa em volta. Se nenhum
 * valor e negativo, o piso fica em zero (atividade e luz nao tem valor negativo).
 */
fun escala(valores: List<Double?>): Escala? {
    val v = valores.filterNotNull().filter { it.isFinite() }
    if (v.isEmpty()) return null
    val menor = v.min()
    val maior = v.max()
    val folga = if (menor == maior) maxOf(abs(menor) * 0.1, 1.0) else (maior - menor) * 0.1
    val piso = menor - folga
    return Escala(if (menor >= 0.0 && piso < 0.0) 0.0 else piso, maior + folga)
}

/** Trechos contiguos com dado (indices): a linha do grafico e interrompida onde ha lacuna. */
fun segmentos(valores: List<Double?>): List<IntRange> {
    val trechos = mutableListOf<IntRange>()
    var inicio = -1
    for (i in valores.indices) {
        if (valores[i] != null) {
            if (inicio < 0) inicio = i
        } else if (inicio >= 0) {
            trechos.add(inicio until i)
            inicio = -1
        }
    }
    if (inicio >= 0) trechos.add(inicio until valores.size)
    return trechos
}

// ---------------------------------------------------------------- graficos (so de metrica com dado)

/** Um grafico pronto para desenhar. [barras]: total por intervalo (alertas); senao, linha da media por intervalo. */
data class GraficoDoResumo(
    val chave: String,
    val titulo: String,
    val valores: List<Double?>,
    val escala: Escala?,
    val casas: Int,
    val barras: Boolean,
    val legenda: String
)

/**
 * Os graficos do periodo, so das metricas que tem algum dado nele: temperatura corporal, batimento (simulado), atividade,
 * luz do celular, luz do ESP32 e, para cada tipo de alerta que ocorreu, um grafico de barras. Metrica sem nenhum valor nao
 * entra na lista (a tela nem a menciona). Com [somenteCelular], so atividade do celular, luz do celular e alertas de luz dele.
 */
fun graficosDoResumo(r: ResumoCuidador, somenteCelular: Boolean = SOMENTE_DADOS_DO_CELULAR): List<GraficoDoResumo> {
    val saida = mutableListOf<GraficoDoResumo>()
    val pontos = pontosNaGrade(r)

    fun linha(chave: String, titulo: String, unidade: String, casas: Int, medida: (PontoResumo) -> MedidaResumo?) {
        val medidas = pontos.map { it?.let(medida) }
        val valores = medidas.map { it?.media }
        val faixa = escala(valores) ?: return                       // nenhum valor: a metrica nao aparece
        val dados = medidas.filterNotNull()
        val menor = dados.minOf { it.min ?: it.media }
        val maior = dados.maxOf { it.max ?: it.media }
        saida.add(GraficoDoResumo(chave, "$titulo ($unidade)", valores, faixa, casas, false,
            "Faixa no período: ${numeroDoEixo(menor, casas)} a ${numeroDoEixo(maior, casas)} $unidade"))
    }

    if (!somenteCelular) linha("temperatura", "Temperatura corporal", "°C", 1) { it.temperatura }
    // O batimento do ESP32 e sorteado pelo firmware (nao ha sensor de pulso): o titulo diz isso na tela.
    if (!somenteCelular) linha("batimento", "Batimento (simulado)", "bpm", 0) { it.batimento }
    if (atividadeDisponivel(r, somenteCelular)) {
        val titulo = if (r.atividadeFonte == FONTE_CELULAR) "Atividade do celular" else "Atividade do sensor (ESP32)"
        linha("atividade", titulo, "m/s²", 1) { it.atividade }
    }
    linha("luz_celular", "Luz ambiente do celular", "lux", 0) { it.luzCelular }
    if (!somenteCelular) linha("luz_esp32", "Luz ambiente do ESP32", "lux", 0) { it.luzEsp32 }

    val porTipo = LinkedHashMap<String, MutableList<Int>>()
    pontos.forEachIndexed { i, ponto ->
        ponto?.alertas?.forEach { (tipo, quantidade) ->
            if (!somenteCelular || alertaDoCelular(tipo)) porTipo.getOrPut(tipo) { MutableList(pontos.size) { 0 } }[i] += quantidade
        }
    }
    for ((tipo, totais) in porTipo.entries.sortedWith(compareByDescending<Map.Entry<String, MutableList<Int>>> { it.value.sum() }.thenBy { it.key })) {
        val total = totais.sum()
        if (total <= 0) continue
        saida.add(GraficoDoResumo("alerta:$tipo", "Alertas: " + tipoDeAlerta(tipo).replace('_', ' ').lowercase(Locale.ROOT),
            totais.map { it.toDouble() }, Escala(0.0, maxOf(totais.max(), 1).toDouble()), 0, true,
            "Total no período: $total"))
    }
    return saida
}

// ---------------------------------------------------------------- rotulos

/** "dd/MM" do instante, no fuso dos intervalos do servidor. */
fun rotuloDeData(instante: Long): String {
    val formato = SimpleDateFormat("dd/MM", Locale.US)
    formato.timeZone = FUSO_DOS_INTERVALOS
    return formato.format(Date(instante))
}

/** Rotulo do primeiro e do ultimo intervalo da grade ("21/11" e "27/11"); vazios sem grade. */
fun rotulosDoEixo(r: ResumoCuidador): Pair<String, String> {
    val g = grade(r)
    return if (g.isEmpty()) "" to "" else rotuloDeData(g.first()) to rotuloDeData(g.last())
}

/** "6 h", "12 h", "1 dia": o tamanho de cada ponto dos graficos. */
fun textoDoIntervalo(bucketSegundos: Long): String {
    val horas = bucketSegundos / 3600
    return if (horas >= 24 && horas % 24 == 0L) "${horas / 24} ${if (horas == 24L) "dia" else "dias"}" else "$horas h"
}

/** Numero para o eixo, com virgula decimal e [casas] casas. */
fun numeroDoEixo(valor: Double, casas: Int): String =
    String.format(Locale.forLanguageTag("pt-BR"), "%.${casas}f", valor)
