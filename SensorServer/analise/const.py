"""
Constantes da ANALISE: limiares e prazos das regras (queda, imobilidade, luz, sinais vitais).

Este modulo nao importa nada. Quem usa importa o modulo
(`from analise import const as const_analise`) e le `const_analise.X` na hora do uso. As constantes comuns (versoes
dos contratos, prazos da mensagem de push) estao em comum/const.py; as da borda, em borda/const.py.
Ver comum/const.py para as regras de uso.
"""
# ===========================================================================
# 1. MEMORIA DAS REGRAS
# ===========================================================================

# Teto de entradas das tabelas em memoria das regras de imobilidade, de luz e de sinais: estados por (user_id, device_id), um
# teto para cada tabela. O device_id vem do cliente: ao estourar, os mais antigos saem. Valor bem acima do uso real
# (poucos usuarios e dispositivos); serve so para o consumo de memoria nao crescer sem limite.
MAX_ESTADOS_LEGADOS = 1_000

# ===========================================================================
# 2. FAIXA FISICA DA ACELERACAO
# ===========================================================================

# Teto plausivel de aceleracao (m/s2). Contrato comum de app e wokwi
# (MPU6050 em +-8 g). Leitura acima disso e invalida ou fora de faixa.
# Definicao unica (antes TETO_PLAUSIVEL e VALUE_MAX_PLAUSIVEL).
ACEL_MAX_PLAUSIVEL = 160.0

# Piso plausivel de aceleracao (m/s2). Magnitude nao e negativa.
ACEL_MIN_PLAUSIVEL = 0.0

# Aceleracao da gravidade (m/s2). Subtraida da magnitude do celular para obter
# a aceleracao DINAMICA (em repouso o celular mede ~9,81).
GRAVIDADE = 9.81

# ===========================================================================
# 3. DETECCAO DE QUEDA E CONFIRMACAO
# ===========================================================================
# Os prazos do pedido de confirmacao (TIMEOUT_CONFIRMACAO_S, MARGEM_SERVIDOR_S, TTL_ENCERRAMENTO_S) sao comuns:
# ver comum/const.py.

# Aceleracao dinamica (m/s2) a partir da qual uma leitura e IMPACTO, por
# fonte. Valores iniciais, a calibrar com dados reais.
LIMIAR_IMPACTO = {"wokwi": 20.0, "app": 15.0}

# Aceleracao dinamica (m/s2) abaixo da qual a leitura e REPOUSO, por fonte.
# Igual ou acima disso e movimento. Valores iniciais, a calibrar.
LIMIAR_REPOUSO = {"wokwi": 2.0, "app": 1.5}

# Imobilidade (s) exigida depois do impacto para abrir o episodio.
T_POS_IMPACTO_S = 3

# Depois de um impacto, se passar mais que isto (s) sem leitura aproveitavel,
# o impacto e descartado e a maquina volta a OBSERVANDO. A calibrar.
INTERVALO_MAX_ENTRE_LEITURAS_S = 2

# Idade maxima (s) da ultima leitura de uma fonte para participar da fusao de
# fontes. Deve ser menor ou igual a INTERVALO_MAX_ENTRE_LEITURAS_S.
JANELA_FUSAO_S = 0.5

# Intervalo minimo (s) entre episodios do mesmo usuario, contado a partir do
# encerramento do anterior.
COOLDOWN_S = 10

# Reinicio do firmware (wokwi): o contador `sequence` e o `eventTimeMs` (ms desde que a placa ligou) recomecam do zero. Se o
# `eventTimeMs` de um evento retroceder MAIS que isto (ms) em relacao ao ultimo aceito do mesmo dispositivo, a regra de
# imobilidade entende que o firmware reiniciou e recomeca a contagem; retrocesso menor e evento atrasado ou repetido
# (continua descartado). Um reinicio depois de uma execucao mais curta que isto (cerca de 6 s) nao e percebido.
REINICIO_FIRMWARE_MS = 5000

# No maximo um log de "leitura desatualizada" por (usuario, fonte, versao)
# neste intervalo (s), para nao inundar o console.
LOG_DESATUALIZADA_INTERVALO_S = 60

# Regressao (s) de timestamp_envio do app acima da qual se assume reajuste de
# relogio do celular e a referencia da deduplicacao e reiniciada
# (regra_queda.eh_duplicado_app).
TOLERANCIA_RELOGIO_S = 60

# Tempo (s) que o mapa messageId -> episodio guarda cada entrada DEPOIS de a
# mensagem expirar, para classificar respostas tardias. Menor valor = mapa
# menor, mas respostas muito atrasadas passam a ser gravadas como mensagem
# desconhecida. A poda roda no passo do vigia.
RETENCAO_MENSAGENS_S = 3600

# Maximo de dispositivos rastreados na deduplicacao da telemetria do app (device_id vem do payload do cliente).
# Passou disso, a referencia mais antiga e descartada (regra_queda.eh_duplicado_app).
MAX_REFERENCIAS_DEDUP = 1000

# Valores de 'motivo' na mensagem e no registro do episodio.
MOTIVO_A = "IMPACTO_SEGUIDO_DE_IMOBILIDADE"   # gatilho A (preferencial)
MOTIVO_B = "IMOBILIDADE_PROLONGADA"           # gatilho B

# ===========================================================================
# 4. REGRA DE LUZ (MARCO 2)
# ===========================================================================

# Leitura com CCT (Kelvin) abaixo disto e descartada (fora de faixa).
CCT_MIN_VALIDO = 1000

# Leitura com CCT (Kelvin) acima disto e descartada (fora de faixa).
CCT_MAX_VALIDO = 12000

# CCT (Kelvin) acima do qual a luz e considerada "fria" (rica em azul).
CCT_LIMIAR_FRIO = 4500

# Janela noturna da regra de luz: das 18h as 06h.
HORA_INICIO_NOITE = 18
HORA_FIM_NOITE = 6

# Debounce: leituras consecutivas com a condicao presente para gerar alerta.
LEITURAS_CONSECUTIVAS_PARA_ALERTA = 3

# ===========================================================================
# 5. SINAIS VITAIS (temperatura corporal e batimento)
# ===========================================================================

# Faixa plausivel da temperatura corporal (graus Celsius). Leitura fora dela e descartada como semantica invalida.
TEMPERATURA_CORPORAL_MIN_C = 30.0
TEMPERATURA_CORPORAL_MAX_C = 43.0

# Temperatura corporal (graus Celsius) a partir da qual a leitura esta fora do limiar (>=). Valor inicial, sem validacao
# clinica: o alerta e so uma consulta ao estado e ao historico do cuidador.
TEMPERATURA_CORPORAL_LIMIAR_C = 37.8

# Debounce: leituras consecutivas fora do limiar para gerar o alerta, e leituras consecutivas normais para rearmar. Vale
# para cada condicao dos sinais (temperatura corporal, batimento alto, batimento baixo) e da luz do ESP32.
LEITURAS_SINAIS_PARA_ALERTA = 2
LEITURAS_SINAIS_PARA_REARMAR = 2

# Batimento (bpm), campo opcional `batimentoBpm` do sinais.leitura. O do ESP32 e SIMULADO pelo firmware (nao ha sensor de
# pulso no Wokwi). Faixa plausivel: fora dela o evento inteiro e descartado como semantica invalida (a mesma faixa do
# resumo no banco, funcao batimento_valido da migracao 0007).
BATIMENTO_MIN_BPM = 30
BATIMENTO_MAX_BPM = 220
# Limiares do alerta (valores iniciais, sem validacao clinica): acima de ALTO ou abaixo de BAIXO a leitura esta fora.
BATIMENTO_LIMIAR_ALTO_BPM = 120
BATIMENTO_LIMIAR_BAIXO_BPM = 50

# ===========================================================================
# 5b. LUZ AMBIENTE DO ESP32 (lux)
# ===========================================================================

# Campo opcional `luminosidadeLux` do sinais.leitura (fotorresistor do ESP32). Diferente da luz do celular (regra 4, que
# usa a cor da luz, CCT): o ESP32 so mede lux. Ele tambem nao tem relogio de parede, entao a hora e a de INGESTAO no
# servidor, no fuso local (UTC-3 fixo, o mesmo dos resumos: o Brasil nao tem horario de verao desde 2019).
FUSO_LOCAL_HORAS = -3
# Escuro de dia: abaixo de LUX_LIMIAR_ESCURO entre HORA_INICIO_DIA (inclusive) e HORA_FIM_DIA (exclusive).
LUX_LIMIAR_ESCURO = 50.0
HORA_INICIO_DIA = 8
HORA_FIM_DIA = 18
# Luz acesa de madrugada: acima de LUX_LIMIAR_ACESO de HORA_INICIO_MADRUGADA (inclusive) ate HORA_FIM_MADRUGADA (exclusive).
LUX_LIMIAR_ACESO = 50.0
HORA_INICIO_MADRUGADA = 23
HORA_FIM_MADRUGADA = 6

# ===========================================================================
# 6. ACAO SOBRE DADO RECENTE
# ===========================================================================

# Idade (s), contada do instante da ingestao, acima da qual uma leitura ou resposta so RECONSTROI o estado das regras
# e nao pode disparar acao (agir apenas sobre o recente). Evita alertar com dado velho ao reenviar a fila depois de uma
# parada. A decisao sobre item antigo e descartada. Valor inicial, a calibrar.
IDADE_MAX_ACAO_S = 30
