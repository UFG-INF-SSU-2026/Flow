/*
  Atividade 03 - Software para Sistemas Ubíquos
  Recorte individual: DECISÃO E ATUAÇÃO
  Cenário: Monitoramento e assistência a uma pessoa idosa

  Responsabilidade: Decisão e atuação
    - histerese (dois limiares)
    - persistência da condição por período mínimo
    - confirmação humana ("estou bem")
    - rearme manual
    - atuação segura (alarme travado, sem disparos repetidos)

  Sensor: MPU6050 via Wire (I2C direto, sem biblioteca externa)
  Leitura baseada no exemplo oficial do Wokwi (Koepel, 2021)
  Wire.begin() sem pinos → usa padrão ESP32: SDA=GPIO21, SCL=GPIO22

  Sinais vitais e ambiente (sinais.leitura, a cada SINAIS_MS, independente da máquina de imobilidade):
    - temperatura corporal: NTC (wokwi-ntc-temperature-sensor) no D35;
    - luz: fotorresistor LDR (wokwi-photoresistor-sensor) no D34;
    - batimento cardíaco: SIMULADO em software, entre 40 e 130 bpm, quase sempre perto do repouso e, de vez em quando, um episódio
      alto ou baixo que dispara o alerta do servidor (o Wokwi não tem sensor de pulso simulado; os dados da pulseira do idoso são
      mockados, como previsto no README).

  Comunicação: somente HTTPS (TLS 1.2+) com a API do bridge, pelo WiFi (transporte_wifi.h). O firmware é dono do protocolo:
  faz o próprio login (sessao.h), gera a chave e pede o certificado de cliente (mTLS), cifra cada mensagem (envelope.h) e recebe
  o push do servidor por SSE (push.h). O bridge só repassa. A Serial serve só a mensagens de diagnóstico para quem olha o
  monitor do simulador; nenhum evento, push, token, chave nem credencial passa por ela.

  Limitações:
  - MPU6050 simulado não replica ruído real nem deriva térmica.
  - eventTimeMs = millis() desde início da simulação (sem RTC).
  - Ciclo de leitura/decisão a 1x/s, controlado por millis() (não-bloqueante); botões são lidos a cada volta do loop.
  - No simulador, repouso = todos os sliders zerados = magnitude ~0 m/s².
    Em hardware real, o eixo Z leria ~9.8 m/s² (gravidade).
  - Sinais vitais: o ADC do ESP32 real é não linear e ruidoso (aqui, média de ADC_AMOSTRAS leituras); o batimento é aleatório
    limitado, não uma medição. Nenhum valor de sinal vital vai para a Serial (dado de saúde, como no servidor).
*/

#include <Wire.h>
#include "segredos.h"          // FLOW_IDENTIFICADOR, FLOW_SEGREDO e FLOW_CHAVE_AES_B64 (nao vai para o Git; modelo: segredos.h.example)
#include "envelope.h"          // AES-256-GCM no formato do servidor
#include "transporte_wifi.h"   // unico transporte: HTTPS direto com o bridge (WiFi do Wokwi); nao ha serial para a rede
#include "certificado.h"       // chave EC P-256 e CSR gerados no dispositivo
#include "sessao.h"            // login, tokens, emissao do certificado e envio cifrado
#include "push.h"              // push do servidor por SSE

// ---- MPU6050 ----
const int MPU_ADDR = 0x68;

// ---- Pinos ----
#define PIN_BTN_CONFIRM   25
#define PIN_BTN_REARM     26
#define PIN_LED_SUSPEITA  27
#define PIN_LED_ALERTA    14
#define PIN_BUZZER        13   // buzzer (wokwi-buzzer): terminal 1 -> GND, terminal 2 -> D13

// Sensores ANALOGICOS, em pinos do ADC1 (GPIO 32 a 39). O ADC2 (GPIO 0, 2, 4, 12 a 15 e 25 a 27) nao le com o Wi-Fi ligado, e o
// firmware usa o Wi-Fi o tempo todo. Alimentados pelo 3V3 (o ADC do ESP32 le no maximo 3,3 V).
#define PIN_LDR           34   // fotorresistor (wokwi-photoresistor-sensor): AO -> D34; DO sem uso
#define PIN_NTC           35   // termistor (wokwi-ntc-temperature-sensor): OUT -> D35

const char* DEVICE_ID = "esp32-decisao-imobilidade-01";
const char* ENTITY_ID = "idoso-simulado-01";

// ---- Versao do schema do payload (docs/schemas.md, secao 1) ----
const int SCHEMA_VERSION = 3;

// ---- Faixa do sensor (Marco 3) ----
// MPU6050 em +-8 g: ACCEL_CONFIG (0x1C) = 0x10 -> 4096 LSB/g. Teto plausivel de 160 m/s2 (igual ao do app).
// Em +-8 g a magnitude maxima mensuravel e ~136 m/s2, entao o teto e um limite de contrato, nao atingivel.
const uint8_t ACCEL_CONFIG_8G      = 0x10;
const float   ACCEL_LSB_POR_G      = 4096.0;
const float   MAGNITUDE_MAX_PLAUSIVEL = 160.0;
const unsigned long AMOSTRA_MS     = 50;   // amostragem rapida entre ciclos, para capturar o PICO (valueMax)

// ---- Buzzer (Marco 3) ----
const unsigned int  BUZZER_FREQ_HZ = 2000;
const unsigned long BUZZER_MAX_MS  = 30000; // TETO DE SEGURANCA do firmware: o buzzer nunca passa disso,
                                            // mesmo que servidor/bridge morram. NAO e o timeout de confirmacao
                                            // (esse vem na mensagem, em timeoutMs).
                                            // INVARIANTE: TIMEOUT_CONFIRMACAO_S * 1000 (SensorServer/const.py) precisa
                                            // ser <= BUZZER_MAX_MS. Acima disso o firmware rejeita TODO pedido
                                            // (push.ack REJEITADO) e o buzzer nunca toca. E a excecao a regra de que
                                            // o timeout vem so do servidor: ajuste as duas juntas.

// ---- Histerese em m/s² ----
// Repouso no Wokwi: sliders zerados → magnitude ≈ 0 m/s²
// Para simular imobilidade: deixe todos os sliders em zero
// Para simular movimento: mova qualquer slider acima de 3 m/s²
const float LIMIAR_BAIXO = 2.0;
const float LIMIAR_ALTO  = 5.0;

// ---- Persistência / janelas ----
const unsigned long T_PERSISTENCIA_MS = 5000;
const unsigned long T_CONFIRMACAO_MS  = 8000;
const unsigned long DEBOUNCE_MS       = 50;

// ---- Sinais vitais e ambiente (docs/schemas.md, secao 1.1; docs/wokwi.md) ----
const int           ADC_FUNDO_ESCALA = 4095;   // 12 bits (padrao do ESP32; o setup() fixa a resolucao); no Wokwi, 3,3 V = 4095
const int           ADC_AMOSTRAS     = 8;      // leituras seguidas por medida: a media reduz o ruido
const unsigned long SINAIS_MS        = 3000;   // intervalo entre sinais.leitura (a analise confirma o alerta com 2 leituras seguidas)

// NTC (10 kohm + 10 kohm fixos). BETA igual ao atributo "beta" do diagram.json.
const float NTC_BETA = 3950.0;
// Faixa plausivel da temperatura corporal: a MESMA da analise (SensorServer/analise/const.py, TEMPERATURA_CORPORAL_MIN_C e _MAX_C).
// Fora dela nao ha leitura valida e nada e enviado (docs/schemas.md, secao 1.1). O NTC solto do corpo (ex.: 24 C) cai aqui.
const float TEMP_CORPORAL_MIN_C = 30.0;
const float TEMP_CORPORAL_MAX_C = 43.0;

// LDR em serie com 10 kohm fixos. GAMMA e RL10 (kohm) iguais aos atributos "gamma" e "rl10" do diagram.json.
const float LDR_GAMMA     = 0.7;
const float LDR_RL10_KOHM = 50.0;
const float LUX_TETO      = 100000.0;      // teto do sensor (luz direta do sol); acima disso o valor satura aqui

// Batimento SIMULADO (o Wokwi nao tem sensor de pulso simulado; a pulseira do idoso e mockada, README, "Fase de crescimento"):
// passeio "com peso", sempre entre BPM_MIN e BPM_MAX. A cada amostra o valor anda 1/BPM_PESO da distancia ate um ALVO, mais um
// ruido de +-BPM_RUIDO. O alvo e BPM_REPOUSO; com chance de 1 em BPM_CHANCE_EPISODIO por amostra comeca um episodio de
// BPM_EPISODIO_AMOSTRAS amostras com alvo alto ou baixo, alem dos limiares de alerta do servidor (acima de 120 e abaixo de 50,
// SensorServer/analise/const.py). Com SINAIS_MS = 3 s: um episodio a cada ~5 min, em media, de ~1 min.
const int  BPM_MIN               = 40;
const int  BPM_MAX               = 130;
const int  BPM_INICIAL           = 72;
const int  BPM_REPOUSO           = 72;
const int  BPM_ALVO_ALTO         = 128;
const int  BPM_ALVO_BAIXO        = 42;
const int  BPM_PESO              = 4;      // anda 1/4 da distancia ate o alvo por amostra
const int  BPM_RUIDO             = 2;
const long BPM_CHANCE_EPISODIO   = 100;
const int  BPM_EPISODIO_AMOSTRAS = 20;

// ---- Estado ----
enum EstadoSistema { NORMAL, AGUARDANDO_CONFIRMACAO, ALERTA_CONFIRMADO };
EstadoSistema estado = NORMAL;

const char* nomeEstado(EstadoSistema e) {
  switch (e) {
    case NORMAL:                 return "NORMAL";
    case AGUARDANDO_CONFIRMACAO: return "AGUARDANDO_CONFIRMACAO";
    case ALERTA_CONFIRMADO:      return "ALERTA_CONFIRMADO";
  }
  return "DESCONHECIDO";
}

bool contandoPersistencia = false;
unsigned long tInicioBaixo = 0;
unsigned long tInicioConfirmacao = 0;
uint32_t sequence = 0;

// ---- Ciclo de leitura/decisão não-bloqueante (1x/s) ----
unsigned long tUltimoCiclo = 0;
const unsigned long CICLO_MS = 1000;

// ---- Cliques pendentes (capturados a cada volta do loop, aplicados no próximo ciclo) ----
bool pendingConfirm = false;
bool pendingRearm   = false;
bool pendingBuzzerConfirm = false;   // clique em "Estou bem" enquanto o buzzer toca (tratado a cada volta do loop)

// ---- Buzzer / comandos recebidos do bridge (Marco 3) ----
bool buzzerAtivo = false;
int mpuErro = 0;                      // != 0: o MPU nao respondeu no setup (codigo do Wire)
unsigned long tProximoErro = 0;

// LEDs exclusivos: AMARELO = suspeita (a maquina local esta fora de NORMAL), VERMELHO = certeza (o servidor pediu a confirmacao
// e o buzzer toca). Com o vermelho aceso o amarelo apaga; um "Estou bem" ja pressionado e ainda nao consumido pela maquina
// tambem o apaga na hora (sem piscar ate o proximo ciclo). Chamado a cada mudanca de estado, de buzzer ou de botao.
void atualizarLedAmarelo() {
  digitalWrite(PIN_LED_SUSPEITA, (estado != NORMAL && !buzzerAtivo && !pendingConfirm) ? HIGH : LOW);
}
unsigned long tBuzzerInicio = 0;
unsigned long buzzerTimeoutMs = 0;
char buzzerMsgId[40] = "";

// ---- Pico de aceleracao entre ciclos (valueMax) ----
unsigned long tUltimaAmostra = 0;
float magMaxCiclo = 0.0;

// ---- Sinais vitais e ambiente ----
unsigned long tUltimoSinais = 0;
bool sinaisSuspensos = false;          // temperatura sem leitura valida: so serve para a mensagem da Serial sair UMA vez por mudanca
int bpmAtual = BPM_INICIAL;
int bpmAlvo = BPM_REPOUSO;
int bpmEpisodioRestante = 0;            // amostras que faltam no episodio alto/baixo em curso (0 = em repouso)

// ---- Debounce ----
int lastRawConfirm = HIGH, stableConfirm = HIGH;
unsigned long lastChangeConfirm = 0;
int lastRawRearm = HIGH, stableRearm = HIGH;
unsigned long lastChangeRearm = 0;

// ---- Variáveis do MPU6050 ----
int16_t AcX, AcY, AcZ;

bool lerMPU() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B); // registrador ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) return false; // false = repeated start
  
  if (Wire.requestFrom(MPU_ADDR, 6) != 6) return false;
  
  AcX = Wire.read() << 8 | Wire.read();
  AcY = Wire.read() << 8 | Wire.read();
  AcZ = Wire.read() << 8 | Wire.read();
  return true;
}

float calcMagnitude() {
  // Converte para m/s² (±8g configurado no setup: 4096 LSB/g)
  float ax = (AcX / ACCEL_LSB_POR_G) * 9.80665;
  float ay = (AcY / ACCEL_LSB_POR_G) * 9.80665;
  float az = (AcZ / ACCEL_LSB_POR_G) * 9.80665;
  return sqrt(ax*ax + ay*ay + az*az);
}

// Todo evento de saida passa por aqui: cifrado e enviado pelo HTTPS do bridge (sessao.h). Sem sessao e sem certificado nada sai
// (sem fila: a leitura seguinte prevalece). `retorno` = push.ack e confirmacao.resposta (vao para /eventos; o resto, para /dados).
void enviarLinha(const char* json, bool retorno = false) {
  sessaoEnviar(json, retorno);
}

// valueMax < 0 = nao incluir o campo (so imobilidade.leitura envia o pico do ciclo)
void emitirEvento(const char* eventType, const char* estadoTexto, float value, float valueMax = -1.0) {
  sequence++;
  char buf[320];
  int n = snprintf(buf, sizeof(buf),
    "{\"schemaVersion\":%d,\"eventType\":\"%s\",\"deviceId\":\"%s\",\"entityId\":\"%s\",\"eventTimeMs\":%lu,"
    "\"sequence\":%lu,\"value\":%.2f,", SCHEMA_VERSION, eventType, DEVICE_ID, ENTITY_ID, (unsigned long)millis(),
    (unsigned long)sequence, value);
  if (valueMax >= 0.0) n += snprintf(buf + n, sizeof(buf) - n, "\"valueMax\":%.2f,", valueMax);
  // "user_id" (da sessao) e "source" sao do firmware agora: o bridge nao carimba mais nada (docs/schemas.md, secao 1)
  snprintf(buf + n, sizeof(buf) - n, "\"unit\":\"m/s2\",\"state\":\"%s\",\"user_id\":%ld,\"source\":\"wokwi\"}", estadoTexto,
           sessaoUserId());
  enviarLinha(buf);
}

// Evento de retorno (push.ack / confirmacao.resposta): vai ao servidor em POST /eventos.
void emitirEventoRetorno(const char* eventType, const char* estadoTexto, const char* messageId) {
  sequence++;
  char buf[320];
  snprintf(buf, sizeof(buf),
    "{\"schemaVersion\":%d,\"eventType\":\"%s\",\"deviceId\":\"%s\",\"entityId\":\"%s\",\"eventTimeMs\":%lu,"
    "\"sequence\":%lu,\"messageId\":\"%s\",\"state\":\"%s\",\"user_id\":%ld,\"source\":\"wokwi\"}", SCHEMA_VERSION, eventType,
    DEVICE_ID, ENTITY_ID, (unsigned long)millis(), (unsigned long)sequence, messageId, estadoTexto, sessaoUserId());
  enviarLinha(buf, true);
}

// ---- Sinais vitais e ambiente: leitura e conversao dos sensores ----
// Media de ADC_AMOSTRAS leituras do ADC, arredondada.
int lerAdc(int pino) {
  long soma = 0;
  for (int i = 0; i < ADC_AMOSTRAS; i++) soma += analogRead(pino);
  return (int)((soma + ADC_AMOSTRAS / 2) / ADC_AMOSTRAS);
}

// Leitura do NTC -> graus Celsius, com UMA casa decimal (como pede o contrato). Formula da documentacao do Wokwi
// (wokwi-ntc-temperature-sensor) com ADC_FUNDO_ESCALA no lugar de 1023. false = sem leitura valida: pino em 0 V ou em 3,3 V (sensor solto
// ou saturado) ou fora da faixa corporal. Nada e escrito em `celsius` nesse caso.
bool ntcParaCelsius(int adc, float& celsius) {
  if (adc <= 0 || adc >= ADC_FUNDO_ESCALA) return false;
  float c = 1.0 / (log(1.0 / ((float)ADC_FUNDO_ESCALA / adc - 1.0)) / NTC_BETA + 1.0 / 298.15) - 273.15;
  c = roundf(c * 10.0f) / 10.0f;
  if (!(c >= TEMP_CORPORAL_MIN_C && c <= TEMP_CORPORAL_MAX_C)) return false;   // a negacao tambem barra NaN
  celsius = c;
  return true;
}

// Leitura do LDR -> lux. Formula da documentacao do Wokwi (wokwi-photoresistor-sensor): o LDR esta em serie com 10 kohm e o AO fica
// entre os dois. 0 V = mais claro do que o sensor mede (satura em LUX_TETO); 3,3 V = escuro total (0 lux).
float ldrParaLux(int adc) {
  if (adc <= 0) return LUX_TETO;
  if (adc >= ADC_FUNDO_ESCALA) return 0.0;
  float resistencia = 10000.0 * adc / (ADC_FUNDO_ESCALA - adc);           // ohms
  float lux = pow(LDR_RL10_KOHM * 1000.0 * pow(10.0, LDR_GAMMA) / resistencia, 1.0 / LDR_GAMMA);
  if (!(lux >= 0.0)) return 0.0;
  return lux > LUX_TETO ? LUX_TETO : lux;
}

// Proximo batimento simulado (bpm). Chamado uma vez por sinais.leitura. Os limites superiores de random() sao exclusivos.
int batimentoSimulado() {
  if (bpmEpisodioRestante > 0) {
    if (--bpmEpisodioRestante == 0) bpmAlvo = BPM_REPOUSO;              // fim do episodio: volta a puxar para o repouso
  } else if (random(0, BPM_CHANCE_EPISODIO) == 0) {
    bpmAlvo = random(0, 2) == 0 ? BPM_ALVO_ALTO : BPM_ALVO_BAIXO;
    bpmEpisodioRestante = BPM_EPISODIO_AMOSTRAS;
  }
  bpmAtual += (bpmAlvo - bpmAtual) / BPM_PESO + (int)random(-BPM_RUIDO, BPM_RUIDO + 1);
  if (bpmAtual < BPM_MIN) bpmAtual = BPM_MIN;
  if (bpmAtual > BPM_MAX) bpmAtual = BPM_MAX;
  return bpmAtual;
}

// sinais.leitura (docs/schemas.md, secao 1.1): vai a POST /dados como a telemetria. `temperaturaCorporalC` e o que o servidor exige;
// `batimentoBpm` e `luminosidadeLux` sao opcionais no contrato. A analise usa os tres (alertas de temperatura, batimento e luz do
// ambiente do ESP32) e os resumos do app do cuidador tambem. Sem value, unit nem state, como o contrato.
void emitirSinais(float temperaturaC, int bpm, float lux) {
  sequence++;
  char buf[384];
  int n = snprintf(buf, sizeof(buf),
    "{\"schemaVersion\":%d,\"eventType\":\"sinais.leitura\",\"deviceId\":\"%s\",\"entityId\":\"%s\",\"eventTimeMs\":%lu,"
    "\"sequence\":%lu,\"temperaturaCorporalC\":%.1f,\"batimentoBpm\":%d,\"luminosidadeLux\":%.2f,"
    "\"user_id\":%ld,\"source\":\"wokwi\"}", SCHEMA_VERSION, DEVICE_ID, ENTITY_ID, (unsigned long)millis(),
    (unsigned long)sequence, temperaturaC, bpm, lux, sessaoUserId());
  if (n > 0 && (size_t)n < sizeof(buf)) enviarLinha(buf);                 // truncado = JSON quebrado: nao envia
}

// Chamado a cada volta do loop. A cada SINAIS_MS (e so com sessao) le os sensores e envia. Sem temperatura valida nao envia nada
// (o contrato a exige), mas a imobilidade segue normal. A Serial so diz QUE ha ou nao leitura valida, nunca o valor.
void servirSinais() {
  unsigned long agora = millis();
  if (agora - tUltimoSinais < SINAIS_MS) return;
  if (!sessaoOnline()) return;                                            // sem sessao nada sai: nao gasta o intervalo
  tUltimoSinais = agora;
  float temperaturaC = 0.0;
  if (!ntcParaCelsius(lerAdc(PIN_NTC), temperaturaC)) {
    if (!sinaisSuspensos) {
      sinaisSuspensos = true;
      Serial.println("sinais vitais suspensos: NTC sem leitura valida (solto ou fora da faixa corporal)");
    }
    return;
  }
  if (sinaisSuspensos) {
    sinaisSuspensos = false;
    Serial.println("sinais vitais retomados: NTC com leitura valida");
  }
  emitirSinais(temperaturaC, batimentoSimulado(), ldrParaLux(lerAdc(PIN_LDR)));
}

void desligarBuzzer() {
  noTone(PIN_BUZZER);
  buzzerAtivo = false;
  digitalWrite(PIN_LED_ALERTA, LOW);   // LED vermelho acompanha o pedido do servidor
  atualizarLedAmarelo();               // sem o vermelho, o amarelo volta se a suspeita local continua
}

void ligarBuzzer(const char* messageId, long timeoutMs) {
  // Idempotencia (docs/schemas.md, secao 6: o dispositivo ignora messageId repetido): com o buzzer tocando, o MESMO
  // messageId nao reinicia o tempo nem reemite push.ack. Um messageId DIFERENTE substitui o episodio em curso (vale o
  // pedido mais novo): reinicia o tempo, emite push.ack ATIVADO para o novo e nao emite SEM_RESPOSTA para o anterior
  // (o servidor ja encerra ou expira o episodio antigo por conta propria).
  if (buzzerAtivo && strcmp(messageId, buzzerMsgId) == 0) return;

  // Valida: timeout em (0, BUZZER_MAX_MS] e messageId que cabe no buffer
  if (timeoutMs <= 0 || (unsigned long)timeoutMs > BUZZER_MAX_MS || strlen(messageId) == 0 || strlen(messageId) >= sizeof(buzzerMsgId)) {
    emitirEventoRetorno("push.ack", "REJEITADO", messageId);
    return;
  }
  strncpy(buzzerMsgId, messageId, sizeof(buzzerMsgId) - 1);
  buzzerMsgId[sizeof(buzzerMsgId) - 1] = '\0';
  buzzerTimeoutMs = (unsigned long)timeoutMs;
  tBuzzerInicio = millis();
  buzzerAtivo = true;
  pendingBuzzerConfirm = false;
  tone(PIN_BUZZER, BUZZER_FREQ_HZ);
  digitalWrite(PIN_LED_ALERTA, HIGH);  // LED vermelho: so liga quando o servidor pede (BUZZER_ON)
  atualizarLedAmarelo();               // certeza: o amarelo (suspeita) apaga
  emitirEventoRetorno("push.ack", "ATIVADO", messageId);
}

// Push do servidor (push.h ja decifrou e validou a mensagem). Pedido de confirmacao: liga o buzzer (ver ligarBuzzer).
void aoPushSolicitado(const char* messageId, long timeoutMs) {
  ligarBuzzer(messageId, timeoutMs);
}

// Encerramento (CONFIRMADO, EXPIRADO ou CANCELADO): desliga o buzzer sem emitir evento (o servidor ja encerrou o episodio).
void aoPushEncerrado(const char* resultado) {
  if (!buzzerAtivo) return;
  desligarBuzzer();
  // Confirmado por outro dispositivo (o app): vale como o "Estou bem" daqui. So com o buzzer tocando: um encerramento reenviado na
  // reconexao nao pode apagar um alerta local sem relacao com ele.
  if (strcmp(resultado, "CONFIRMADO") == 0) { pendingConfirm = true; atualizarLedAmarelo(); }
}

// Resposta do idoso / fim do tempo, avaliado a cada volta do loop (nao espera o ciclo de 1 s).
void atenderBuzzer() {
  if (!buzzerAtivo) { pendingBuzzerConfirm = false; return; }
  if (pendingBuzzerConfirm) {
    pendingBuzzerConfirm = false;
    desligarBuzzer();
    emitirEventoRetorno("confirmacao.resposta", "ESTOU_BEM", buzzerMsgId);
  } else if (millis() - tBuzzerInicio >= buzzerTimeoutMs) {
    desligarBuzzer();
    emitirEventoRetorno("confirmacao.resposta", "SEM_RESPOSTA", buzzerMsgId);
  }
}

bool debounceRead(int pin, int &lastRaw, int &stable, unsigned long &lastChange) {
  int raw = digitalRead(pin);
  if (raw != lastRaw) { lastChange = millis(); lastRaw = raw; }
  if ((millis() - lastChange) > DEBOUNCE_MS && raw != stable) {
    stable = raw;
    return true;
  }
  return false;
}

void setup() {
  Serial.begin(115200);
  while (!Serial) delay(10); // aguarda serial ficar pronta

  pinMode(PIN_BTN_CONFIRM,  INPUT_PULLUP);
  pinMode(PIN_BTN_REARM,    INPUT_PULLUP);
  pinMode(PIN_LED_SUSPEITA, OUTPUT);
  pinMode(PIN_LED_ALERTA,   OUTPUT);
  pinMode(PIN_BUZZER,       OUTPUT);
  noTone(PIN_BUZZER);
  analogReadResolution(12);                                // ADC_FUNDO_ESCALA = 4095
  pinMode(PIN_LDR, INPUT);
  pinMode(PIN_NTC, INPUT);

  digitalWrite(PIN_LED_SUSPEITA, LOW);
  digitalWrite(PIN_LED_ALERTA,   LOW);

  // Rede primeiro: a sessao se abre sozinha, em segundo plano, nas voltas do loop() (sessao.h); ate a falha do sensor chega ao servidor.
  envelopeIniciar();
  wifiIniciar();

  // Inicializa I2C com pinos padrão do ESP32 (SDA=21, SCL=22)
  Wire.begin();

  // Acorda o MPU6050 (sai do modo sleep)
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B); // PWR_MGMT_1
  Wire.write(0x00); // 0 = acorda o sensor
  int err = Wire.endTransmission();

  // Marco 3: faixa do acelerometro em +-8 g (ACCEL_CONFIG = 0x10)
  if (err == 0) {
    Wire.beginTransmission(MPU_ADDR);
    Wire.write(0x1C);              // ACCEL_CONFIG
    Wire.write(ACCEL_CONFIG_8G);
    err = Wire.endTransmission();
  }

  if (err != 0) {
    mpuErro = err;                                           // firmware "parado": so a rede segue, para avisar o servidor
    Serial.println("MPU6050 NAO encontrado: firmware parado");
    return;
  }

  Serial.println("MPU6050 encontrado e iniciado!");
  Serial.println("Protótipo iniciado - perfil: Decisão e atuação (MPU6050)");
  Serial.println("Repouso = sliders zerados. Movimento = qualquer slider acima de 3 m/s²");
}

// Rede em segundo plano: uma operacao BLOQUEANTE por volta (login, chave, emissao, renovacao OU abrir/ler o push).
void servirRede() {
  if (!sessaoAvancar()) pushAvancar();
}

void loop() {
  if (mpuErro != 0) {                                        // firmware parado: so a rede, e o aviso (descartado e logado no servidor)
    servirRede();
    if (sessaoOnline() && millis() >= tProximoErro) {
      tProximoErro = millis() + 10000;
      char buf[200];
      snprintf(buf, sizeof(buf), "{\"schemaVersion\":%d,\"eventType\":\"sistema.erro\",\"state\":\"MPU_NAO_ENCONTRADO\",\"code\":%d,"
               "\"user_id\":%ld,\"source\":\"wokwi\"}", SCHEMA_VERSION, mpuErro, sessaoUserId());
      enviarLinha(buf);
    }
    delay(20);
    return;
  }
  // --- Leitura dos botões a cada volta do loop (rápida, sem delay) ---
  // Garante que um único clique seja capturado, sem precisar segurar o botão.
  bool bordaConfirm = debounceRead(PIN_BTN_CONFIRM, lastRawConfirm, stableConfirm, lastChangeConfirm);
  if (bordaConfirm && stableConfirm == LOW) {
    pendingConfirm = true;                       // maquina de imobilidade (Marco 2), consumido no ciclo de 1 s
    atualizarLedAmarelo();                       // o amarelo apaga na hora
    if (buzzerAtivo) pendingBuzzerConfirm = true; // resposta ao pedido do servidor (Marco 3), tratado ja
  }

  bool bordaRearm = debounceRead(PIN_BTN_REARM, lastRawRearm, stableRearm, lastChangeRearm);
  if (bordaRearm && stableRearm == LOW) pendingRearm = true;

  // --- Marco 3: rede (sessao e push do servidor) e buzzer, a cada volta do loop ---
  servirRede();
  atenderBuzzer();
  servirSinais();                                          // temperatura, luz e batimento, no proprio ritmo (SINAIS_MS)

  // --- Marco 3: amostragem rapida do MPU para capturar o PICO entre ciclos (valueMax) ---
  unsigned long agora = millis();
  if (agora - tUltimaAmostra >= AMOSTRA_MS) {
    tUltimaAmostra = agora;
    if (lerMPU()) {
      float m = calcMagnitude();
      if (m > magMaxCiclo) magMaxCiclo = m;
    }
  }

  // --- Ciclo de leitura do sensor / decisão: só executa 1x por segundo ---
  if (agora - tUltimoCiclo < CICLO_MS) return;
  tUltimoCiclo = agora;

  if (!lerMPU()) {
    emitirEvento("imobilidade.decisao", "LEITURA_INVALIDA", -1.0);
    return;
  }

  float magnitude = calcMagnitude();
  float valueMax = (magMaxCiclo > magnitude) ? magMaxCiclo : magnitude;   // pico do ciclo (>= value)
  magMaxCiclo = 0.0;

  // Heartbeat: emite a leitura + pico + estado atual da máquina a cada ciclo (1x/s)
  emitirEvento("imobilidade.leitura", nomeEstado(estado), magnitude, valueMax);

  // Faixa plausível: 0 a 160 m/s²
  if (magnitude > MAGNITUDE_MAX_PLAUSIVEL) {
    emitirEvento("imobilidade.decisao", "LEITURA_FORA_DE_FAIXA", magnitude);
    return;
  }

  // Consome os cliques capturados desde o ciclo anterior
  bool pressConfirm = pendingConfirm; pendingConfirm = false;
  bool pressRearm   = pendingRearm;   pendingRearm   = false;

  switch (estado) {
    case NORMAL: {
      if (magnitude < LIMIAR_BAIXO) {
        if (!contandoPersistencia) {
          contandoPersistencia = true;
          tInicioBaixo = agora;
        } else if (agora - tInicioBaixo >= T_PERSISTENCIA_MS) {
          estado = AGUARDANDO_CONFIRMACAO;
          tInicioConfirmacao = agora;
          contandoPersistencia = false;
          emitirEvento("imobilidade.decisao", "SUSPEITA_IMOBILIDADE", magnitude);
        }
      } else {
        contandoPersistencia = false;
      }
      break;
    }
    case AGUARDANDO_CONFIRMACAO: {
      if (pressConfirm) {
        estado = NORMAL;
        emitirEvento("imobilidade.decisao", "CONFIRMADO_OK", magnitude);
        break;
      }
      if (magnitude > LIMIAR_ALTO) {
        estado = NORMAL;
        emitirEvento("imobilidade.decisao", "MOVIMENTO_RETOMADO", magnitude);
        break;
      }
      if (agora - tInicioConfirmacao >= T_CONFIRMACAO_MS) {
        estado = ALERTA_CONFIRMADO;
        emitirEvento("imobilidade.decisao", "ALERTA_IMOBILIDADE", magnitude);
      }
      break;
    }
    case ALERTA_CONFIRMADO: {
      // Alerta local: LED AMARELO (o vermelho so liga quando o servidor envia o comando). "Estou bem" (aqui ou, pelo servidor,
      // em outro dispositivo) e o Rearme encerram o alerta; sem nenhum dos dois ele permanece.
      if (pressConfirm) {
        estado = NORMAL;
        contandoPersistencia = false;                        // se a pessoa seguir parada, a contagem recomeca do zero
        emitirEvento("imobilidade.decisao", "CONFIRMADO_OK", magnitude);
        break;
      }
      if (pressRearm) {
        estado = NORMAL;
        contandoPersistencia = false;
        emitirEvento("imobilidade.decisao", "REARMADO_MANUAL", magnitude);
      }
      break;
    }
  }
  atualizarLedAmarelo();                                     // um unico lugar decide o amarelo (ver a funcao)
}
