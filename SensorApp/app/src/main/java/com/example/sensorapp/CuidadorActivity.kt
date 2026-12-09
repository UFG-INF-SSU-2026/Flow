package com.example.sensorapp

import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.example.sensorapp.databinding.ActivityCuidadorBinding
import okhttp3.Request
import org.json.JSONObject

/**
 * Tela do cuidador, so leitura: estado atual (painel com a situacao, os sinais, os dispositivos e os ultimos alertas), e do periodo escolhido os totais, um grafico por metrica que tenha dado
 * (temperatura corporal, atividade, luz e alertas por tipo; metrica sem dado nem aparece) e o historico em cartoes por dia. O estado e o historico atualizam por polling a cada [INTERVALO_MS]; o resumo dos graficos
 * carrega ao abrir e ao trocar de periodo e depois a cada [INTERVALO_RESUMO_MS]. So com a tela visivel (onResume liga,
 * onPause desliga). O ultimo dado fica so em memoria. Nao liga sensores, localizacao nem o [MonitorService].
 *
 * Origem dos dados: tudo que o servidor entrega ao cuidador; ver [SOMENTE_DADOS_DO_CELULAR] (HistoricoAgrupado.kt) para restringir.
 */
class CuidadorActivity : AppCompatActivity() {

    private enum class Aviso { NENHUM, SEM_CONEXAO, SEM_ACESSO }

    /** O que um ciclo trouxe. Resposta invalida vem como null: o ultimo dado daquela parte fica como estava. */
    private class Resultado(val estado: Estado?, val historico: Historico?, val aviso: Aviso)

    private lateinit var binding: ActivityCuidadorBinding
    private val app: FlowApp get() = application as FlowApp
    private val handler = Handler(Looper.getMainLooper())

    private var pessoas: List<Int> = emptyList()
    private var pessoaAtual = -1
    private var ativo = false          // entre onResume e onPause
    private var emCiclo = false        // um ciclo so comeca se o anterior terminou
    private var emResumo = false       // idem, para a busca do resumo dos graficos
    private var geracao = 0            // sobe a cada troca de pessoa: resposta da pessoa anterior e descartada

    private var estado: Estado? = null
    private var historico: Historico? = null
    private var chegadaEstado = 0L     // SystemClock.elapsedRealtime() da ultima resposta valida
    private var chegadaHistorico = 0L
    private var aviso = Aviso.NENHUM

    private var periodo = Periodo.SETE_DIAS
    private val resumos = mutableMapOf<Periodo, ResumoCuidador>()       // ultimo resumo de cada periodo (so em memoria)
    private val chegadaResumo = mutableMapOf<Periodo, Long>()

    private val expandidos = mutableSetOf<String>()                     // cartoes com os detalhes abertos
    private var diasDesenhados: List<DiaHistorico>? = null              // evita refazer os cartoes quando nada mudou
    private var graficosDesenhados: List<GraficoDoResumo>? = null       // idem para os graficos
    private var painelDesenhado: PainelDoEstado? = null                 // idem para o painel do estado

    private val aoExpirarSessao: () -> Unit = { runOnUiThread { voltarAoLogin() } }

    private val ciclo = object : Runnable {
        override fun run() {
            if (!ativo) return
            if (app.auth.sessao == null) {      // sessao encerrada (refresh recusado): volta ao login
                voltarAoLogin()
                return
            }
            redesenhar()                        // recalcula o "ha X" mesmo sem resposta nova
            buscar()
            buscarResumoSeNecessario()
            handler.postDelayed(this, INTERVALO_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val sessao = app.auth.sessao
        if (sessao == null || sessao.papel != "cuidador") {
            voltarAoLogin()
            return
        }
        binding = ActivityCuidadorBinding.inflate(layoutInflater)
        setContentView(binding.root)

        pessoas = sessao.userIds
        pessoaAtual = pessoas.first()
        if (pessoas.size > 1) {
            val adaptador = ArrayAdapter(this, android.R.layout.simple_spinner_item, pessoas.map { "Pessoa $it" })
            adaptador.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
            binding.spPessoa.adapter = adaptador
            binding.spPessoa.visibility = View.VISIBLE
            binding.spPessoa.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(pai: AdapterView<*>?, v: View?, posicao: Int, id: Long) {
                    if (pessoas[posicao] != pessoaAtual) trocarDePessoa(pessoas[posicao])
                }

                override fun onNothingSelected(pai: AdapterView<*>?) {}
            }
        }
        binding.togglePeriodo.check(R.id.btnPeriodo7d)
        binding.togglePeriodo.addOnButtonCheckedListener { _, botao, marcado ->
            if (!marcado) return@addOnButtonCheckedListener
            val novo = when (botao) {
                R.id.btnPeriodo15d -> Periodo.QUINZE_DIAS
                R.id.btnPeriodo30d -> Periodo.UM_MES
                R.id.btnPeriodo90d -> Periodo.TRES_MESES
                else -> Periodo.SETE_DIAS
            }
            if (novo != periodo) trocarDePeriodo(novo)
        }
        binding.btnSair.setOnClickListener {
            app.auth.sair()
            app.prefs.edit().remove(PREF_ULTIMO_USUARIO).apply()
            voltarAoLogin()
        }
        app.aoSessaoExpirada = aoExpirarSessao
        redesenhar()
    }

    override fun onResume() {
        super.onResume()
        if (!::binding.isInitialized) return
        ativo = true
        handler.removeCallbacks(ciclo)
        handler.post(ciclo)
    }

    override fun onPause() {
        ativo = false
        handler.removeCallbacks(ciclo)
        super.onPause()
    }

    override fun onDestroy() {
        if (app.aoSessaoExpirada === aoExpirarSessao) app.aoSessaoExpirada = null
        super.onDestroy()
    }

    private fun voltarAoLogin() {
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }

    private fun trocarDePessoa(userId: Int) {
        pessoaAtual = userId
        geracao++
        emCiclo = false
        emResumo = false
        estado = null
        historico = null
        resumos.clear()
        chegadaResumo.clear()
        graficosDesenhados = null
        painelDesenhado = null
        expandidos.clear()
        aviso = Aviso.NENHUM
        redesenhar()
        if (ativo) {
            handler.removeCallbacks(ciclo)
            handler.post(ciclo)                 // busca na hora
        }
    }

    /** Mostra na hora o que ja se sabe do periodo (se ja foi visto) e busca o resumo dele em seguida. */
    private fun trocarDePeriodo(novo: Periodo) {
        periodo = novo
        redesenhar()
        if (ativo) {
            handler.removeCallbacks(ciclo)
            handler.post(ciclo)
        }
    }

    // ---------------------------------------------------------------- rede (thread propria)

    private fun buscar() {
        if (emCiclo) return
        emCiclo = true
        val minhaGeracao = geracao
        val userId = pessoaAtual
        Thread {
            val resultado = baixarCiclo(userId)
            runOnUiThread {
                if (isDestroyed || minhaGeracao != geracao) return@runOnUiThread
                emCiclo = false
                aplicar(resultado)
            }
        }.start()
    }

    /** O resumo dos graficos muda devagar: busca se o periodo ainda nao tem resumo ou se o ultimo ja passou de [INTERVALO_RESUMO_MS]. */
    private fun buscarResumoSeNecessario() {
        if (emResumo) return
        val escolhido = periodo
        val ultima = chegadaResumo[escolhido]
        if (ultima != null && SystemClock.elapsedRealtime() - ultima < INTERVALO_RESUMO_MS) return
        emResumo = true
        val minhaGeracao = geracao
        val userId = pessoaAtual
        Thread {
            val (resumo, _) = baixar(userId, "resumo?periodo=${escolhido.parametro}", ::lerResumo)
            runOnUiThread {
                if (isDestroyed || minhaGeracao != geracao) return@runOnUiThread
                emResumo = false
                if (resumo != null && resumo.userId == userId && resumo.periodo == escolhido.parametro) {
                    resumos[escolhido] = resumo
                    chegadaResumo[escolhido] = SystemClock.elapsedRealtime()
                }
                redesenhar()
            }
        }.start()
    }

    private fun baixarCiclo(userId: Int): Resultado {
        val (novoEstado, avisoEstado) = baixar(userId, "estado", ::lerEstado)
        if (avisoEstado != Aviso.NENHUM) return Resultado(null, null, avisoEstado)
        val (novoHistorico, avisoHistorico) = baixar(userId, "historico", ::lerHistorico)
        return Resultado(novoEstado, novoHistorico, avisoHistorico)
    }

    private fun <T> baixar(userId: Int, rota: String, ler: (String) -> T?): Pair<T?, Aviso> {
        try {
            val req = Request.Builder().url("${app.baseUrl()}/cuidador/$userId/$rota").get().build()
            FlowHttp.cliente.newCall(req).execute().use { resp ->
                val corpo = resp.body?.string().orEmpty()
                return when {
                    resp.code == 200 -> Pair(decifrar(corpo)?.let(ler), Aviso.NENHUM)
                    resp.code == 403 && corpo.contains("fora_de_escopo") -> Pair(null, Aviso.SEM_ACESSO)
                    else -> Pair(null, Aviso.SEM_CONEXAO)
                }
            }
        } catch (e: Exception) {       // qualquer falha vira "sem conexao": uma excecao solta travaria o polling
            Log.w("CuidadorActivity", "GET /cuidador/${rota.substringBefore('?')} falhou: ${e.javaClass.simpleName}")
            return Pair(null, Aviso.SEM_CONEXAO)
        }
    }

    /** Abre o envelope {nonce, ciphertext}; null se a resposta nao for um envelope valido. */
    private fun decifrar(corpo: String): String? = try {
        val e = JSONObject(corpo)
        CryptoUtils.decrypt(e.getString("nonce"), e.getString("ciphertext"))
    } catch (e: Exception) {
        Log.w("CuidadorActivity", "resposta ilegivel: ${e.javaClass.simpleName}")
        null
    }

    // ---------------------------------------------------------------- tela (thread principal)

    private fun aplicar(r: Resultado) {
        val agora = SystemClock.elapsedRealtime()
        aviso = r.aviso
        if (aviso == Aviso.SEM_ACESSO) {
            estado = null
            historico = null
            resumos.clear()
            chegadaResumo.clear()
        }
        r.estado?.let { estado = it; chegadaEstado = agora }
        r.historico?.let { historico = it; chegadaHistorico = agora }
        redesenhar()
    }

    private fun redesenhar() {
        val agora = SystemClock.elapsedRealtime()
        val e = estado
        val atualizado = if (e != null) "Atualizado " + ha(agora - chegadaEstado) else null
        binding.tvAviso.text = when (aviso) {
            Aviso.SEM_ACESSO -> "Sem acesso a esta pessoa."
            Aviso.SEM_CONEXAO -> if (atualizado != null) "Sem conexão. $atualizado." else "Sem conexão."
            Aviso.NENHUM -> atualizado ?: "Carregando…"
        }
        redesenharEstado(agora)
        redesenharHistorico(agora)
        redesenharGraficos(agora)
    }

    private fun redesenharEstado(agora: Long) {
        val e = estado
        if (e == null) {
            binding.llEstado.removeAllViews()
            painelDesenhado = null
            return
        }
        val painel = painelDoEstado(e, agora - chegadaEstado)
        if (painel == painelDesenhado) return               // nada mudou: nao refaz
        painelDesenhado = painel
        val ll = binding.llEstado
        ll.removeAllViews()

        ll.addView(faixaDoEpisodio(painel.episodio))

        ll.addView(subtitulo("Sinais vitais"))
        val s = painel.sinais
        if (s == null) {
            ll.addView(textoSecundario("Nenhuma leitura do dispositivo da casa ainda."))
        } else {
            val linha = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            linha.addView(blocoDeValor("Temperatura corporal", s.temperatura ?: "—", null, s.recente),
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { setMargins(0, 0, dp(8), 0) })
            linha.addView(blocoDeValor("Batimento", s.batimento ?: "—", "simulado", s.recente),
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            ll.addView(linha)
            ll.addView(textoSecundario(s.medicao).apply {
                if (!s.recente) setTextColor(cor(R.color.prio_atencao_texto))
                setPadding(dp(2), dp(6), 0, 0)
            })
        }

        ll.addView(subtitulo("Dispositivos"))
        if (painel.dispositivos.isEmpty()) {
            ll.addView(textoSecundario("Nenhuma comunicação registrada."))
        } else {
            ll.addView(cartaoDeLinhas(painel.dispositivos.map { linhaDeDispositivo(it) }))
        }

        ll.addView(subtitulo("Últimos alertas"))
        if (painel.alertas.isEmpty()) {
            ll.addView(textoSecundario("Nenhum alerta recente."))
        } else {
            ll.addView(cartaoDeLinhas(painel.alertas.map { linhaDeAlerta(it) }))
        }
    }

    private fun redesenharHistorico(agora: Long) {
        val h = historico
        if (h == null) {
            binding.tvTotais.text = ""
            binding.tvNota.text = ""
            binding.tvHistoricoVazio.visibility = View.GONE
            binding.llHistorico.removeAllViews()
            diasDesenhados = null
            return
        }
        // o relogio do servidor na chegada da resposta mais o tempo local decorrido (o relogio do celular nao entra)
        val agoraServidor = h.geradoEm + (agora - chegadaHistorico)
        val organizado = organizarHistorico(h, dispositivosDoCelular(estado), agoraServidor, periodo.dias)
        binding.tvTotais.text = textoDosTotais(organizado.totais)
        binding.tvNota.text = textoDaNota(organizado).orEmpty()
        binding.tvNota.visibility = if (binding.tvNota.text.isEmpty()) View.GONE else View.VISIBLE
        if (organizado.dias.isEmpty()) {
            binding.tvHistoricoVazio.text = "Nenhum registro nos últimos ${periodo.rotulo}."
            binding.tvHistoricoVazio.visibility = View.VISIBLE
        } else {
            binding.tvHistoricoVazio.visibility = View.GONE
        }
        if (organizado.dias == diasDesenhados) return       // nada mudou: nao refaz (preserva a rolagem e os cartoes abertos)
        diasDesenhados = organizado.dias
        binding.llHistorico.removeAllViews()
        for (dia in organizado.dias) {
            binding.llHistorico.addView(TextView(this).apply {
                text = dia.rotulo
                textSize = 14f
                setTypeface(typeface, Typeface.BOLD)
                setPadding(0, dp(14), 0, 0)
            })
            for (item in dia.itens) binding.llHistorico.addView(cartao(item))
        }
    }

    private fun redesenharGraficos(agora: Long) {
        val r = resumos[periodo]
        if (r == null) {
            binding.tvGraficosInfo.text = "Carregando gráficos…"
            binding.llGraficos.removeAllViews()
            graficosDesenhados = null
            return
        }
        val graficos = graficosDoResumo(r)
        binding.tvGraficosInfo.text = if (graficos.isEmpty()) {
            "Nenhuma leitura no período."
        } else {
            "Gráficos atualizados ${ha(agora - (chegadaResumo[periodo] ?: agora))} · cada ponto = ${textoDoIntervalo(r.bucketSegundos)}"
        }
        if (graficos == graficosDesenhados) return          // nada mudou: nao refaz os graficos
        graficosDesenhados = graficos
        val (inicio, fim) = rotulosDoEixo(r)
        binding.llGraficos.removeAllViews()
        for (g in graficos) {
            binding.llGraficos.addView(TextView(this).apply {
                text = g.titulo
                textSize = 14f
                setTypeface(typeface, Typeface.BOLD)
                setPadding(0, dp(12), 0, 0)
            })
            binding.llGraficos.addView(GraficoView(this).apply {
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(if (g.barras) 110 else 130))
                if (g.barras) barras(g.valores.map { (it ?: 0.0).toInt() }, inicio, fim)
                else linha(g.valores, g.escala, g.casas, inicio, fim)
            })
            binding.llGraficos.addView(TextView(this).apply {
                text = g.legenda
                textSize = 12f
                setTextColor(corSecundaria)
            })
        }
    }

    // ---------------------------------------------------------------- painel do estado

    private fun cor(id: Int) = ContextCompat.getColor(this, id)

    private fun fundoDeCartao() = GradientDrawable().apply {
        cornerRadius = dp(12).toFloat()
        setStroke(dp(1), cor(R.color.cartao_borda))
    }

    private fun subtitulo(texto: String) = TextView(this).apply {
        text = texto
        textSize = 14f
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(16), 0, dp(6))
    }

    private fun textoSecundario(texto: String) = TextView(this).apply {
        text = texto
        textSize = 13f
        setTextColor(corSecundaria)
    }

    /** Selo arredondado, igual ao do cartao do historico. */
    private fun selo(texto: String, p: Prioridade) = TextView(this).apply {
        val (fundo, corDoTexto) = coresDoSelo(p)
        text = texto
        textSize = 11f
        setTextColor(cor(corDoTexto))
        setTypeface(typeface, Typeface.BOLD)
        setPadding(dp(8), dp(2), dp(8), dp(2))
        background = GradientDrawable().apply {
            cornerRadius = dp(10).toFloat()
            setColor(cor(fundo))
        }
    }

    /** Faixa do topo: vermelha com o episodio em aberto, verde sem nenhum. */
    private fun faixaDoEpisodio(b: BlocoDoEpisodio): View {
        val (fundo, corDoTexto) = coresDoSelo(if (b.aberto) Prioridade.URGENTE else Prioridade.INFORMATIVO)
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(cor(fundo))
            }
            addView(TextView(this@CuidadorActivity).apply {
                text = b.titulo
                textSize = 16f
                setTypeface(typeface, Typeface.BOLD)
                setTextColor(cor(corDoTexto))
            })
            addView(TextView(this@CuidadorActivity).apply {
                text = b.detalhe
                textSize = 13f
                setTextColor(cor(corDoTexto))
                setPadding(0, dp(2), 0, 0)
            })
        }
    }

    /** Bloco de um sinal: rotulo pequeno, valor grande e, se houver, uma marca ("simulado"). Leitura velha fica esmaecida. */
    private fun blocoDeValor(rotulo: String, valor: String, marca: String?, recente: Boolean): View {
        val raiz = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(12))
            background = fundoDeCartao()
            alpha = if (recente) 1f else 0.55f
        }
        val topo = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        topo.addView(TextView(this).apply {
            text = rotulo
            textSize = 12f
            setTextColor(corSecundaria)
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        if (marca != null) topo.addView(selo(marca, Prioridade.ATENCAO))
        raiz.addView(topo)
        raiz.addView(TextView(this).apply {
            text = valor
            textSize = 26f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(4), 0, 0)
        })
        return raiz
    }

    /** Cartao com bordas e uma linha embaixo da outra. */
    private fun cartaoDeLinhas(linhas: List<View>): View {
        val raiz = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(4), dp(12), dp(4))
            background = fundoDeCartao()
        }
        for (l in linhas) raiz.addView(l)
        return raiz
    }

    /** Ponto (verde no ar, cinza fora), nome e identificador, e ha quanto tempo falou. */
    private fun linhaDeDispositivo(d: LinhaDoDispositivo): View {
        val linha = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(8), 0, dp(8))
        }
        linha.addView(View(this).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(cor(if (d.noAr) R.color.estado_no_ar else R.color.grafico_eixo))
            }
        }, LinearLayout.LayoutParams(dp(10), dp(10)).apply { setMargins(0, 0, dp(12), 0) })
        val textos = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        textos.addView(TextView(this).apply {
            text = d.nome
            textSize = 15f
            setTypeface(typeface, Typeface.BOLD)
        })
        textos.addView(TextView(this).apply {
            text = d.deviceId
            textSize = 12f
            setTextColor(corSecundaria)
        })
        linha.addView(textos, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        linha.addView(TextView(this).apply {
            text = d.quando
            textSize = 13f
            setTextColor(if (d.noAr) cor(R.color.estado_no_ar) else corSecundaria)
        })
        return linha
    }

    /** Titulo e quando, com o selo de prioridade do historico. */
    private fun linhaDeAlerta(a: LinhaDoAlerta): View {
        val linha = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(8), 0, dp(8))
        }
        val textos = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        textos.addView(TextView(this).apply {
            text = a.titulo
            textSize = 15f
            setTypeface(typeface, Typeface.BOLD)
        })
        if (a.quando.isNotEmpty()) textos.addView(TextView(this).apply {
            text = a.quando
            textSize = 12f
            setTextColor(corSecundaria)
        })
        linha.addView(textos, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        linha.addView(selo(a.selo, a.prioridade))
        return linha
    }

    // ---------------------------------------------------------------- cartoes

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private val corSecundaria: Int by lazy {
        val atributos = obtainStyledAttributes(intArrayOf(android.R.attr.textColorSecondary))
        try {
            atributos.getColorStateList(0)?.defaultColor ?: ContextCompat.getColor(this, R.color.grafico_texto)
        } finally {
            atributos.recycle()
        }
    }

    private fun cartao(item: ItemHistorico): View {
        val (fundo, texto) = coresDoSelo(item.prioridade)
        val raiz = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setStroke(dp(1), ContextCompat.getColor(this@CuidadorActivity, R.color.cartao_borda))
            }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(8) }
        }
        val cabecalho = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        cabecalho.addView(TextView(this).apply {
            text = item.selo
            textSize = 12f
            setTextColor(ContextCompat.getColor(this@CuidadorActivity, texto))
            setTypeface(typeface, Typeface.BOLD)
            setPadding(dp(8), dp(2), dp(8), dp(2))
            background = GradientDrawable().apply {
                cornerRadius = dp(10).toFloat()
                setColor(ContextCompat.getColor(this@CuidadorActivity, fundo))
            }
        })
        cabecalho.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))
        cabecalho.addView(TextView(this).apply {
            text = item.hora
            textSize = 13f
            setTextColor(corSecundaria)
        })
        raiz.addView(cabecalho)
        raiz.addView(TextView(this).apply {
            text = item.titulo
            textSize = 15f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(6), 0, 0)
        })
        raiz.addView(TextView(this).apply {
            text = item.resumo
            textSize = 13f
            setTextColor(corSecundaria)
        })
        if (item.detalhes.isNotEmpty()) {
            val detalhes = TextView(this).apply {
                text = item.detalhes.joinToString("\n")
                textSize = 12f
                setTextColor(corSecundaria)
                setPadding(0, dp(6), 0, 0)
                visibility = if (item.chave in expandidos) View.VISIBLE else View.GONE
            }
            val alternar = TextView(this).apply {
                textSize = 12f
                setPadding(0, dp(6), 0, 0)
                setTextColor(ContextCompat.getColor(this@CuidadorActivity, R.color.grafico_linha))
            }
            fun atualizarTextoDoAlternar() {
                alternar.text = if (detalhes.visibility == View.VISIBLE) "Ocultar detalhes" else "Ver detalhes"
            }
            atualizarTextoDoAlternar()
            raiz.setOnClickListener {
                if (detalhes.visibility == View.VISIBLE) {
                    detalhes.visibility = View.GONE
                    expandidos.remove(item.chave)
                } else {
                    detalhes.visibility = View.VISIBLE
                    expandidos.add(item.chave)
                }
                atualizarTextoDoAlternar()
            }
            raiz.addView(alternar)
            raiz.addView(detalhes)
        }
        return raiz
    }

    /** (fundo, texto) do selo de cada nivel de prioridade. */
    private fun coresDoSelo(p: Prioridade): Pair<Int, Int> = when (p) {
        Prioridade.URGENTE -> R.color.prio_urgente_fundo to R.color.prio_urgente_texto
        Prioridade.SEM_CONFIRMACAO -> R.color.prio_sem_confirmacao_fundo to R.color.prio_sem_confirmacao_texto
        Prioridade.ATENCAO -> R.color.prio_atencao_fundo to R.color.prio_atencao_texto
        Prioridade.INFORMATIVO -> R.color.prio_informativo_fundo to R.color.prio_informativo_texto
    }

    private companion object {
        const val INTERVALO_MS = 5_000L
        const val INTERVALO_RESUMO_MS = 60_000L
    }
}
