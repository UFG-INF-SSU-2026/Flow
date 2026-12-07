package com.example.sensorapp

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.util.AttributeSet
import android.util.TypedValue
import android.view.View
import androidx.core.content.ContextCompat
import kotlin.math.max

/**
 * Grafico simples de linha ou de barras, desenhado em Canvas. Recebe a serie ja pronta (ver Resumo.kt) e so desenha:
 * sem toque, sem zoom, sem animacao. Lacuna (valor nulo) interrompe a linha.
 */
class GraficoView @JvmOverloads constructor(
    contexto: Context,
    atributos: AttributeSet? = null,
    estilo: Int = 0
) : View(contexto, atributos, estilo) {

    private enum class Modo { LINHA, BARRAS }

    private var modo = Modo.LINHA
    private var valores: List<Double?> = emptyList()
    private var escala: Escala? = null
    private var casas = 1
    private var rotuloInicio = ""
    private var rotuloFim = ""

    private fun dp(v: Float) = v * resources.displayMetrics.density
    private fun sp(v: Float) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, v, resources.displayMetrics)

    private val pincelLinha = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(contexto, R.color.grafico_linha)
        style = Paint.Style.STROKE
        strokeWidth = dp(2f)
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val pincelPonto = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(contexto, R.color.grafico_linha)
        style = Paint.Style.FILL
    }
    private val pincelBarra = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(contexto, R.color.grafico_barra)
        style = Paint.Style.FILL
    }
    private val pincelEixo = Paint().apply {
        color = ContextCompat.getColor(contexto, R.color.grafico_eixo)
        strokeWidth = dp(1f)
    }
    private val pincelTexto = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(contexto, R.color.grafico_texto)
        textSize = sp(10f)
    }

    /** Linha da media por intervalo. [casas]: casas decimais dos numeros do eixo. */
    fun linha(valores: List<Double?>, escala: Escala?, casas: Int, rotuloInicio: String, rotuloFim: String) {
        this.modo = Modo.LINHA
        this.valores = valores
        this.escala = escala
        this.casas = casas
        this.rotuloInicio = rotuloInicio
        this.rotuloFim = rotuloFim
        contentDescription = "Gráfico de linha com ${valores.count { it != null }} pontos, de $rotuloInicio a $rotuloFim"
        invalidate()
    }

    /** Barras com o total por intervalo. */
    fun barras(totais: List<Int>, rotuloInicio: String, rotuloFim: String) {
        this.modo = Modo.BARRAS
        this.valores = totais.map { it.toDouble() }
        this.escala = Escala(0.0, max(totais.maxOrNull() ?: 0, 1).toDouble())
        this.casas = 0
        this.rotuloInicio = rotuloInicio
        this.rotuloFim = rotuloFim
        contentDescription = "Gráfico de barras com ${totais.sum()} ocorrências, de $rotuloInicio a $rotuloFim"
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val faixa = escala ?: return
        if (valores.isEmpty()) return

        val margemEsq = dp(40f)
        val topo = dp(8f)
        val base = height - dp(20f)
        val esq = margemEsq
        val dir = width - dp(8f)
        val largura = dir - esq
        val altura = base - topo
        if (largura <= 0f || altura <= 0f) return

        canvas.drawLine(esq, base, dir, base, pincelEixo)
        canvas.drawLine(esq, topo, esq, base, pincelEixo)

        // valores minimo e maximo do eixo vertical e as datas das pontas do eixo horizontal
        pincelTexto.textAlign = Paint.Align.RIGHT
        canvas.drawText(numeroDoEixo(faixa.max, casas), esq - dp(4f), topo + pincelTexto.textSize * 0.8f, pincelTexto)
        canvas.drawText(numeroDoEixo(faixa.min, casas), esq - dp(4f), base, pincelTexto)
        pincelTexto.textAlign = Paint.Align.LEFT
        canvas.drawText(rotuloInicio, esq, height - dp(4f), pincelTexto)
        pincelTexto.textAlign = Paint.Align.RIGHT
        canvas.drawText(rotuloFim, dir, height - dp(4f), pincelTexto)

        val n = valores.size
        val amplitude = (faixa.max - faixa.min).takeIf { it > 0.0 } ?: 1.0
        fun y(v: Double) = (base - ((v - faixa.min) / amplitude * altura)).toFloat()

        if (modo == Modo.BARRAS) {
            val passo = largura / n
            val larguraBarra = max(passo * 0.7f, dp(2f))
            for (i in 0 until n) {
                val v = valores[i] ?: continue
                if (v <= 0.0) continue
                val centro = esq + passo * (i + 0.5f)
                canvas.drawRect(centro - larguraBarra / 2, y(v), centro + larguraBarra / 2, base, pincelBarra)
            }
            return
        }

        fun x(i: Int) = if (n == 1) esq + largura / 2 else esq + largura * i / (n - 1)
        for (trecho in segmentos(valores)) {
            if (trecho.first == trecho.last) {
                canvas.drawCircle(x(trecho.first), y(valores[trecho.first]!!), dp(3f), pincelPonto)
                continue
            }
            val caminho = Path()
            for (i in trecho) {
                val px = x(i)
                val py = y(valores[i]!!)
                if (i == trecho.first) caminho.moveTo(px, py) else caminho.lineTo(px, py)
            }
            canvas.drawPath(caminho, pincelLinha)
        }
    }
}
