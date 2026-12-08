<!-- markdownlint-disable MD024 -->
# Schemas — Flow (templates para validação)

Documento único dos contratos que passam pelo servidor. Cada seção traz o schema **na sua versão atual** e, ao final, o **backlog de mudanças** daquele schema entre versões.

Cada schema evolui de forma independente: a versão atual de cada um fica na tabela abaixo e no cabeçalho da sua seção, e as regras gerais se referem sempre à "versão atual do schema", nunca a um número fixo.

> **Fonte única dos contratos:** os schemas legíveis por máquina ficam em `SensorServer/schemas/` (um arquivo por contrato, com `x-versao`; política de versão em `SensorServer/schemas/README.md`). A borda confere a **estrutura** contra eles (`validacao.py`); a **semântica** (faixas, sentinelas) é regra da análise. Este documento é a descrição humana e é conferido contra os arquivos e contra `const.py` por `tests/unit/test_contratos.py`. A seção 3 (comando do bridge ao firmware) não é JSON e não tem arquivo de schema.

## Versões atuais

| Seção | Schema | Versão atual (`schemaVersion`) |
| --- | --- | --- |
| 1 | Wokwi → servidor: telemetria | 3 |
| 1.1 | Wokwi → servidor: sinais vitais | 3 |
| 2 | Wokwi → servidor: eventos de retorno | 3 |
| 3 | Servidor → firmware: push entregue por SSE (mensagem da seção 6) | 3 |
| 4 | App Android → servidor: telemetria | 3 |
| 4.2 | App: `leitura_ambiente` (bloco aninhado, versão própria) | 3 |
| 4.3 | App: `localizacao` (bloco aninhado, versão própria) | 3 |
| 5 | App Android → servidor: eventos de retorno | 3 |
| 6 | Servidor → dispositivo: push | 3 |
| 7 | Autenticação: login | 3 |
| 8 | Autenticação: refresh | 3 |
| 11 | Autenticação: emissão de certificado | 1 |

**Como evoluir um schema:** (1) altere a seção; (2) incremente a versão no cabeçalho da seção e nesta tabela; (3) adicione uma linha ao backlog daquela seção. Nada mais precisa mudar.

---

## 0. Convenções gerais

- **Envelope de transporte** (idêntico em todas as rotas e no push): `{"nonce": "<base64>", "ciphertext": "<base64>"}`, AES-256-GCM. Os schemas abaixo descrevem o **texto decifrado**.
- **Autenticação:** toda rota, exceto `/`, `/health`, `/auth/login` e `/auth/refresh`, exige `Authorization: Bearer <access_token>`.
- **`schemaVersion`** é obrigatório **na raiz** de todo payload de produtor e se refere à versão do schema daquele payload (ver tabela de versões atuais). Se ausente, o servidor assume `1`. A versão **mais recente** de cada contrato é definida num único lugar do servidor (uma constante `const.SCHEMA_VERSION_*` por contrato); `const.SCHEMA_VERSION_MINIMA` (hoje `1`) é a menor aceita.
  - Versão **de `1` até a mais recente** é aceita e **usada**, inclusive a anterior à atual (as regras logam o aviso "desatualizada"). Na regra de queda a versão decide a prioridade entre dispositivos do mesmo usuário (arquitetura, 9.2.1); wokwi v1/v2 (sem `valueMax`) alimentam a regra de forma degradada, e app v1/v2 (sem `acelerometro`) não geram leitura de aceleração.
  - Versão **maior que a mais recente**, menor que a mínima, não inteira (inclui `"3"` e `3.0`) ou booleana é **descartada e logada**. Em `/dados` e `/eventos` a resposta é `200` com `{"status": "ok", "descartado": true, "motivo": "schemaVersion_nao_suportado"}` e o conteúdo não chega ao buffer nem às regras. Em `/auth/login`, `/auth/refresh` e `/auth/certificado` a resposta é `400` (a ausência é aceita).
- **`source`** é obrigatório e deve ser `app` ou `wokwi` em `/dados` e `/eventos`; ausente ou inválido = `400`. **`user_id`** deve ser um número inteiro JSON; string (mesmo só de dígitos), booleano, decimal, `null` ou ausente = `400`. O corpo decifrado deve ser um objeto JSON; senão `400`.
- **`user_id` e `source`** continuam no payload de telemetria, mas **devem coincidir com as claims do token** (`user_ids`, `fonte`); divergência = `403`. O `device_id`/`deviceId` que o payload declarar também deve ser o `device_id` do token (o informado no login); divergência = `403`. O bridge faz login com o `deviceId` do firmware (`FLOW_BRIDGE_DEVICE`).
- **Tempos:** `issuedAt`/`expiresAt` em ISO 8601 UTC com milissegundos e `Z`. Prazos para o dispositivo são **relativos** (`timeoutMs`), nunca absolutos.

---

## 1. Wokwi (ESP32 + acelerômetro MPU6050) → servidor: telemetria

`POST /dados` · **Versão atual: 3**

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema (se ausente, servidor assume `1`) |
| `eventType` | string | `imobilidade.leitura` ou `imobilidade.decisao` |
| `deviceId` | string | obrigatório |
| `entityId` | string | obrigatório |
| `eventTimeMs` | inteiro | ms desde o boot (`millis()`) |
| `sequence` | inteiro | crescente por `deviceId`; `<=` último visto = duplicado (lacunas são normais: os eventos da seção 2 consomem o mesmo contador) |
| `value` | número | m/s²; `0..160`, exceto os sentinelas abaixo |
| `valueMax` | número | opcional, só em `imobilidade.leitura`. Máximo de `value` amostrado no ciclo de 1 s (~50 ms); `value <= valueMax`; mesma faixa `0..160` |
| `unit` | string | `"m/s2"` |
| `state` | string | depende do `eventType` (abaixo) |

`state` válido por `eventType`:

| `eventType` | `state` |
| --- | --- |
| `imobilidade.leitura` | `NORMAL`, `AGUARDANDO_CONFIRMACAO`, `ALERTA_CONFIRMADO` |
| `imobilidade.decisao` | `SUSPEITA_IMOBILIDADE`, `CONFIRMADO_OK`, `MOVIMENTO_RETOMADO`, `ALERTA_IMOBILIDADE`, `REARMADO_MANUAL`, `LEITURA_INVALIDA`, `LEITURA_FORA_DE_FAIXA` |

Exceções de `value`: `LEITURA_INVALIDA` → exatamente `-1.0`; `LEITURA_FORA_DE_FAIXA` → `> 160`. Com o sensor em ±8 g a magnitude máxima mensurável é ≈136 m/s², então `LEITURA_FORA_DE_FAIXA` só ocorreria se a faixa do sensor fosse ampliada; o teto é mantido igual ao do app por consistência de contrato.

Versões 1 e 2 não trazem `valueMax`: a leitura entra na regra de queda com o pico igual a `value`, marcada como degradada.

> O **firmware** inclui `"user_id": <int>` e `"source": "wokwi"` antes de cifrar, **tanto na telemetria quanto nos eventos de retorno (seção 2)**. O `user_id` vem da resposta do próprio login (`user_ids[0]`), não de configuração manual; o servidor confere ambos contra o token. O bridge **não carimba nem lê** nada: só repassa o envelope.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v1 → v2 | `schemaVersion` adicionado (se ausente, o servidor assume `1`). |
| v2 → v3 | Novo campo opcional `valueMax` em `imobilidade.leitura`. Teto plausível de `value`/`valueMax` passa de `30` para **`160` m/s²** (MPU6050 em ±8 g); sentinela `LEITURA_FORA_DE_FAIXA` passa de `> 30` para `> 160`. `sequence` passa a compartilhar o contador com os eventos da seção 2 (lacunas são normais). `user_id`/`source` acrescentados pelo bridge passam a ser conferidos contra o token; `user_id` vem do login do bridge. |

---

## 1.1 Wokwi (ESP32 + sensores de temperatura e luz) → servidor: sinais vitais e luz ambiente

`POST /dados` · **Versão atual: 3** (a versão é a da fonte `wokwi`, a mesma da seção 1)

Contrato `wokwi-sinais`. O evento `sinais.leitura` leva a temperatura corporal do idoso e, opcionalmente, o batimento e a luz do cômodo do ESP32. Não tem `value`, `unit` nem `state`: a unidade está no nome do campo e não há estado a relatar. Sem temperatura corporal válida o firmware não envia o evento.

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema (se ausente, servidor assume `1`) |
| `eventType` | string | `sinais.leitura` |
| `deviceId` | string | obrigatório |
| `entityId` | string | obrigatório |
| `eventTimeMs` | inteiro | ms desde o boot (`millis()`) |
| `sequence` | inteiro | o mesmo contador global do firmware da seção 1 (lacunas são normais); a análise deduplica os sinais por `(user_id, deviceId)`, à parte da imobilidade: `<=` último visto = duplicado |
| `temperaturaCorporalC` | número | obrigatório. Temperatura **corporal** em graus Celsius, com uma casa decimal. Faixa plausível `30,0..43,0`; fora dela o evento é descartado como inválido |
| `batimentoBpm` | inteiro | opcional. Batimento em bpm. **O do ESP32 é simulado pelo firmware** (não há sensor de pulso no Wokwi): fica entre 40 e 130. Faixa plausível `30..220`; fora dela o evento é descartado como inválido |
| `luminosidadeLux` | número | opcional. Luz do cômodo do ESP32, em lux (não é a do celular: os dois ficam em lugares diferentes). Negativa: evento descartado como inválido |

> `user_id` e `source` são incluídos pelo firmware antes de cifrar e conferidos contra o token, como na seção 1.

**Regras de alerta.** Cada condição tem o seu debounce, independente das outras e por `(user_id, deviceId)`: duas leituras consecutivas com a condição geram **um** alerta (gravado em `alertas`); enquanto ela durar, nenhum alerta novo; duas leituras consecutivas sem ela rearmam. Um campo opcional ausente não conta nem a favor nem contra.

| Condição | Tipo do alerta (`dados.tipo`; na coluna `tipo`, sem o prefixo `alerta_`) | Contrato |
| --- | --- | --- |
| temperatura corporal **≥ 37,8 °C** | `alerta_temperatura_corporal_alta` | `alerta-sinais` |
| batimento **> 120 bpm** | `alerta_batimento_alto` | `alerta-batimento` |
| batimento **< 50 bpm** | `alerta_batimento_baixo` | `alerta-batimento` |
| luz **< 50 lux** das 8 h às 18 h | `alerta_ambiente_escuro` | `alerta-luz-ambiente` |
| luz **> 50 lux** das 23 h às 6 h | `alerta_luz_acesa_de_madrugada` | `alerta-luz-ambiente` |

A hora das regras de luz é a de **ingestão** no servidor, em UTC-3 fixo (o ESP32 não tem relógio de parede: `eventTimeMs` conta desde o boot). A regra de luz do celular (seção 4) é outra: usa a cor da luz (`cct`), que o ESP32 não mede. Os alertas são consultados pelo cuidador no estado e no histórico (seção 12); não há notificação ativa. Os limiares são valores iniciais, sem validação clínica. Os sinais não alimentam a regra de imobilidade, o resumo de estado nem a regra de queda. Nenhum log traz valor de sinal vital.

Os contratos dos alertas ficam em `SensorServer/schemas/` e, como os demais alertas, não têm seção. `alerta-sinais`: `tipo`, `deviceId`, `eventTimeMs`, `sequence`, `temperaturaCorporalC`, `limiarC`, `mensagem` (sem número). `alerta-batimento`: os mesmos, com `batimentoBpm` e `limiarBpm`. `alerta-luz-ambiente`: os mesmos, com `luminosidadeLux`, `limiarLux` e `horaLocal`.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 | Contrato criado, com o evento `sinais.leitura` e o campo `temperaturaCorporalC`; sem mudança de versão da fonte. |
| v3 | Campos opcionais `batimentoBpm` e `luminosidadeLux`, com as regras de batimento e de luz do ESP32; sem mudança de versão (os campos são opcionais). |

---

## 2. Wokwi → servidor: eventos de retorno

`POST /eventos` · **Versão atual: 3**

Emitidos pelo firmware como JSON, cifrados no envelope (seção 0) e enviados por HTTPS ao bridge em `POST /eventos` (o bridge só repassa à borda, que exige o certificado do dispositivo, seção 11).

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema |
| `eventType` | string | `push.ack` ou `confirmacao.resposta` |
| `deviceId` | string | obrigatório |
| `entityId` | string | obrigatório |
| `eventTimeMs` | inteiro | ms desde o boot |
| `sequence` | inteiro | mesmo contador da seção 1 |
| `messageId` | string | `messageId` da mensagem de push a que se refere |
| `state` | string | depende do `eventType` (abaixo) |
| `user_id` | inteiro | incluído pelo firmware (ver nota da seção 1); deve estar em `token.user_ids` |
| `source` | string | incluído pelo firmware; `"wokwi"` |

| `eventType` | `state` | Significado |
| --- | --- | --- |
| `push.ack` | `ATIVADO` | comando recebido e buzzer ligado |
| `push.ack` | `REJEITADO` | comando inválido (ex.: `timeoutMs` fora de `0 < t <= BUZZER_MAX_MS`) |
| `confirmacao.resposta` | `ESTOU_BEM` | botão pressionado com buzzer ativo |
| `confirmacao.resposta` | `SEM_RESPOSTA` | tempo esgotado sem botão |

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Schema criado: eventos `push.ack` e `confirmacao.resposta` enviados a `POST /eventos`. |

---

## 3. Servidor → firmware: push entregue por SSE

`GET /push/wokwi` (SSE, pelo bridge; exige o certificado do dispositivo, seção 11) · **Versão atual: 3**

O firmware abre o stream com `Authorization: Bearer <access token>` e, ao reconectar, `Last-Event-ID` com o `id` do último evento **processado**. Cada evento `push` leva em `data:` um envelope AES (seção 0) cujo texto é a **mensagem da seção 6** (a mesma do app, sem tradução e sem o bridge no meio). O evento `reautenticar` pede ao firmware que renove os tokens e reabra o stream. Linhas que começam com `:` são keepalive.

O firmware **age** só depois de validar. Descarta (log curto, sem conteúdo): `schemaVersion` diferente de 3; `userId` diferente do da sessão; campo ausente ou de tipo errado (`messageId`, `messageType`, `episodeId`, `issuedAt`, `expiresAt`, `userId`, `payload`); `messageId` fora de `A-Z a-z 0-9 -` ou com mais de 39 caracteres; tipo desconhecido; `payload.timeoutMs` que não é inteiro; `payload.resultado` fora de `CONFIRMADO`, `EXPIRADO` e `CANCELADO`; evento acima de 2048 bytes (descartado inteiro, nunca truncado); envelope ou JSON inválido; pedido já vencido (`expiresAt`, só com o relógio válido). `messageId` repetido é ignorado sem log.

| `messageType` | `payload` | Efeito no firmware |
| --- | --- | --- |
| `queda.confirmacao_solicitada` | `timeoutMs` inteiro, `motivo` | liga o buzzer e responde `push.ack` `ATIVADO`; `timeoutMs` fora de `0 < t <= BUZZER_MAX_MS` (teto do firmware, hoje 30 s) responde `push.ack` `REJEITADO` (seção 2) |
| `queda.confirmacao_encerrada` | `resultado`: `CONFIRMADO`, `EXPIRADO` ou `CANCELADO` | desliga o buzzer, sem evento de retorno; `CONFIRMADO` com o buzzer tocando vale como o "Estou bem" local |

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 | O canal deixa de ser linhas de texto `CMD;BUZZER_ON;...`/`CMD;BUZZER_OFF;...` lidas do bridge em `GET /v1/dispositivos/<id>/comandos`: o firmware recebe a própria mensagem da seção 6 por SSE (envelope AES), validada por ele. Sem mudança de `schemaVersion`: a mensagem da seção 6 já era v3. |

---

## 4. App Android (Kotlin) → servidor: telemetria

`POST /dados` · **Versão atual: 3**

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema (na raiz) |
| `user_id` | inteiro | obrigatório; deve estar em `token.user_ids` |
| `source` | string | `"app"`; deve coincidir com `token.fonte` |
| `device_id` | string | `ANDROID_ID` |
| `device_model` | string | `Build.MODEL` |
| `timestamp_envio` | inteiro | epoch ms |
| `sensores` | objeto | chave = tipo do sensor (string); valor = `{nome: string, valores: número[], timestamp_leitura: inteiro}`; pode ser `{}` |
| `acelerometro` | objeto | opcional (ausente se não houver leitura válida); ver 4.1 |
| `leitura_ambiente` | objeto | opcional (ausente se não houver leitura válida); ver 4.2 |
| `localizacao` | objeto | opcional (ausente se não houver posição aproveitável); ver 4.3 |

### 4.1 `acelerometro`

Bloco da telemetria do app (versionado pela raiz). Derivado do `TYPE_ACCELEROMETER`.

| Campo | Tipo | Regra |
| --- | --- | --- |
| `magnitude` | número | m/s², norma `sqrt(x²+y²+z²)` da última amostra; `0..160` (inclui gravidade) |
| `magnitude_max_janela` | número | máximo da magnitude entre o envio anterior e este; `magnitude <= magnitude_max_janela <= 160` |
| `amostras` | inteiro | `>= 1`, amostras na janela |
| `janela_ms` | inteiro | `> 0`, duração da janela |

**Deduplicação:** o servidor descarta a leitura de aceleração cujo `timestamp_envio` (epoch ms, raiz do payload) seja menor ou igual ao último aceito para `(user_id, source, device_id)`. Se o valor regredir mais de 60 s (`TOLERANCIA_RELOGIO_S`), considera-se reajuste de relógio do celular e o valor passa a ser a nova referência. Payload sem `acelerometro` aproveitável ou sem `timestamp_envio` numérico não é duplicata: simplesmente não contribui.

### Backlog de mudanças (telemetria do app, incluindo `acelerometro`)

| Versão | Mudança |
| --- | --- |
| v1 → v2 | `schemaVersion` adicionado, apenas dentro de `leitura_ambiente` (ver 4.2). |
| v2 → v3 | `schemaVersion` passa a existir **na raiz** do payload. Novo bloco opcional `acelerometro` (seção 4.1). `user_id` deve estar em `token.user_ids` e `source` deve coincidir com `token.fonte`; divergência = `403`. |

### 4.2 `leitura_ambiente`

Bloco aninhado com **versão própria** · **Versão atual: 3**

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste bloco (se ausente, servidor assume `1`) |
| `device_id` | string | obrigatório |
| `event_time` | string | ISO 8601 com offset (`yyyy-MM-dd'T'HH:mm:ss.SSSXXX`) |
| `luminosidade` | número | lux, `>= 0` |
| `cct` | número | Kelvin, `1000..12000` |
| `seq_num` | inteiro | crescente por `device_id`; `<=` último visto = duplicado |

#### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v1 → v2 | `schemaVersion` adicionado (se ausente, o servidor assume `1`). |
| v2 → v3 | Versão do bloco passa de `2` para `3`, sem mudança de campos. |

### 4.3 `localizacao`

Bloco aninhado da telemetria do app, com **versão própria** · **Versão atual: 3** · Contrato: `schemas/app-localizacao.json`

**Dado sensível.** Só a fonte `app` o envia e só o `admin` o lê (`GET /dados`). Nenhum log do servidor traz latitude ou longitude.

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste bloco (se ausente, o servidor assume `1`) |
| `latitude` | número | obrigatório; graus, `-90..90`, finito |
| `longitude` | número | obrigatório; graus, `-180..180`, finito |
| `precisao_m` | número | obrigatório; metros, `>= 0`, finito |
| `instante_medicao` | string | obrigatório; ISO 8601 com offset, instante em que a posição foi medida |

**Quem faz o quê:** o app remove só o que é absurdo (fora de faixa, não finito, posição velha demais) e envia. O servidor **não confia nisso**: confere o bloco pelo schema, na borda, antes de enfileirar a leitura.

**Bloco inválido** (campo ausente, tipo errado, fora de faixa, não finito, ou vindo de fonte que não seja `app`): é **rejeitado**, ou seja, retirado da leitura antes de ela ser gravada, e o resto da telemetria segue normalmente (`200`). A rejeição vira uma linha no terminal da borda, só com os **nomes** dos campos (`[dados] localizacao rejeitada: latitude`), com limite de repetição, e soma no contador `borda.localizacao_rejeitadas` do `/health`.

**Bloco válido** é gravado no `payload` de `leituras` (herda a retenção dela) e **não segue à análise**: nenhuma regra o usa.

#### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Bloco criado: `latitude`, `longitude`, `precisao_m` e `instante_medicao`, todos obrigatórios; `schemaVersion` próprio dentro do bloco. |

---

## 5. App Android → servidor: eventos de retorno

`POST /eventos` · **Versão atual: 3**

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema |
| `user_id` | inteiro | deve estar em `token.user_ids` |
| `source` | string | `"app"` |
| `device_id` | string | `ANDROID_ID` |
| `eventType` | string | `push.ack` ou `confirmacao.resposta` |
| `messageId` | string | mensagem de push a que se refere |
| `event_time` | string | ISO 8601 com offset |
| `state` | string | mesma tabela da seção 2 (`ATIVADO`/`REJEITADO`; `ESTOU_BEM`/`SEM_RESPOSTA`). Para o app, `ATIVADO` = alerta sonoro e botão exibidos |

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Schema criado: eventos `push.ack` e `confirmacao.resposta` enviados a `POST /eventos`. |

---

## 6. Servidor → dispositivo: push

SSE (`GET /push/app`, `GET /push/wokwi`) · **Versão atual: 3**

Cada evento SSE:

```json
id: <contador por usuário e canal>
event: push
data: {"nonce": "...", "ciphertext": "..."}
```

`id` é um inteiro crescente por usuário e canal. Parte de um valor derivado do instante de subida do servidor (em segundos), para nunca ficar atrás do `Last-Event-ID` guardado pelo cliente depois de um reinício; cabe em inteiro de 32 bits, e o cliente deve guardá-lo como tal ou maior. `Last-Event-ID` ausente, vazio, não numérico ou negativo vale `0`. Cada conexão tem fila pequena (16); cliente que não consome e a enche é desconectado e, ao reconectar com `Last-Event-ID`, recebe o que ainda não expirou.

Eventos SSE sem `data` cifrado: `event: reautenticar` (token a expirar; cliente renova e reconecta) e comentários `:keepalive` a cada 15 s.

Texto decifrado do `data`:

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema |
| `messageId` | string | UUID v4; dispositivo ignora repetidos |
| `messageType` | string | `queda.confirmacao_solicitada` ou `queda.confirmacao_encerrada` |
| `userId` | inteiro | deve ser o do próprio dispositivo; senão descartar |
| `episodeId` | string | UUID v4 do episódio de queda |
| `issuedAt` | string | ISO 8601 UTC com `Z` |
| `expiresAt` | string | ISO 8601 UTC com `Z`; mensagem expirada não é entregue nem executada. Verificado pelo servidor (antes de enviar) e pela ponte do Wokwi; o app não depende de relógio absoluto e usa apenas `timeoutMs` |
| `payload` | objeto | depende de `messageType` |

| `messageType` | `payload` |
| --- | --- |
| `queda.confirmacao_solicitada` | `timeoutMs` (inteiro, `> 0`, default do servidor `5000`; **recalculado no reenvio**), `motivo` (string: `IMPACTO_SEGUIDO_DE_IMOBILIDADE` ou `IMOBILIDADE_PROLONGADA`, conforme o gatilho que abriu o episódio) |
| `queda.confirmacao_encerrada` | `resultado`: `CONFIRMADO`, `EXPIRADO` ou `CANCELADO` |

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Contrato de mensagem de push criado (SSE cifrado, `queda.confirmacao_solicitada` e `queda.confirmacao_encerrada`). |

---

## 7. Autenticação: login

`POST /auth/login` (corpo e resposta em envelope) · **Versão atual: 3**

Requisição:

| Campo | Tipo | Regra |
| --- | --- | --- |
| `schemaVersion` | inteiro | versão atual deste schema |
| `identificador` | string | id da conta |
| `segredo` | string | senha |
| `fonte` | string | fontes atuais: `app` e `wokwi` (uma nova fonte entra aqui); deve estar nas `fontes` permitidas da conta (a conta `admin` pode omiti-la) |
| `device_id` | string | identifica o dispositivo (vai para a claim do token); até 64 caracteres, senão `400` |

Resposta `200`:

| Campo | Tipo | Regra |
| --- | --- | --- |
| `access_token` | string | JWT HS256, validade padrão 1 h |
| `refresh_token` | string | opaco, uso único, validade padrão 7 dias |
| `expires_in` | inteiro | segundos de validade do `access_token` |
| `papel` | string | `idoso`, `dispositivo`, `admin` (futuro: `cuidador`); o cliente escolhe a interface por ele |
| `user_ids` | inteiro[] | pessoas monitoradas a que a conta se refere |

Claims do `access_token`: `sub`, `papel`, `user_ids`, `fonte`, `device_id`, `iat`, `exp`, `jti`.

Falhas: `401` credencial inválida (resposta idêntica para conta inexistente e senha errada); `429` bloqueio temporário por tentativas.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Contrato de login criado. |

---

## 8. Autenticação: refresh

`POST /auth/refresh` (corpo e resposta em envelope) · **Versão atual: 3**

Requisição: `schemaVersion` (versão atual deste schema; ausente é aceita) e `refresh_token`. Resposta: mesma da seção 7. O refresh anterior é invalidado; reutilizá-lo devolve `401`.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Contrato de refresh criado. |

---

## 9. Códigos de falha de autenticação/autorização

| HTTP | Quando |
| --- | --- |
| `401` | token ausente, malformado, expirado ou com assinatura inválida; credencial de login inválida |
| `400` | corpo que não é envelope ou não decifra para objeto JSON; `source` ausente ou inválido; `user_id` inválido; `device_id` inválido no login; `schemaVersion` inválido ou maior que a atual em login/refresh |
| `403` | papel sem a permissão da rota; `fonte` do token diferente da exigida; `user_id`/`source`/`device_id` do payload divergem do token |
| `413` | corpo da requisição acima de `MAX_CONTENT_LENGTH` (64 KiB), em qualquer rota com corpo; `codigo`: `corpo_grande` |
| `429` | bloqueio temporário de login |

Corpo: `{"status": "erro", "codigo": "<texto curto>"}`. Falhas de conteúdo de evento já autenticado continuam descartadas internamente com resposta `200` (inclui `schemaVersion` não suportado em `/dados` e `/eventos`, com `descartado: true`). Toda negação `401`/`403`/`413` vai para `auditoria.jsonl`, rotacionado por tamanho, sem o conteúdo da requisição.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v3 (criação) | Códigos `401`, `403` e `429` e formato do corpo de erro criados junto com a autenticação. Código `413` (`corpo_grande`) para corpo acima do limite, auditado como as demais negações. |

---

## 10. Registro de confirmações (saída do servidor)

Tabela `confirmacoes` (coluna `dados`, gravada pela borda a partir das decisões da análise) · uma linha JSON por ocorrência. É saída do servidor, não um contrato de produtor, e **não tem `schemaVersion`**.

Campos comuns: `timestamp` (ISO 8601 UTC) e `tipo`: `episodio.aberto`, `push.entrega`, `push.ack`, `confirmacao.resposta` ou `episodio.encerrado`. Toda linha traz `episodeId`.

| `tipo` | Campos próprios |
| --- | --- |
| `episodio.aberto` | `motivo` (`IMPACTO_SEGUIDO_DE_IMOBILIDADE` ou `IMOBILIDADE_PROLONGADA`). Só no gatilho A: `fonte_do_disparo` (fonte da leitura que fechou a condição), `versao_referencia`, `fontes_usadas` (lista de `{fonte, device_id, versao, degradada}`) e `fontes_desatualizadas` (lista de `{fonte, device_id, versao}`, vazia se não houve) |
| `push.entrega` | **Não é mais gravada** (o resultado da entrega por canal vai só para o log da borda); o tipo continua aceito pelo contrato só para ler registros antigos. `messageId`, `messageType`, `canal`, `resultado`: `ENTREGUE_AO_CANAL`, `SEM_CANAL_ATIVO`, `TIPO_NAO_SUPORTADO` ou `ERRO_NO_CANAL` (o canal levantou exceção; os demais canais seguem) |
| `push.ack`, `confirmacao.resposta` | `eventType`, `state`, `messageId`, `device_id`, `source`. `episodeId` é o da `messageId`; `tardia: true` se o episódio já estava encerrado; `mensagem_desconhecida: true` (com `episodeId: null`) se a `messageId` é desconhecida ou de outro usuário |
| `episodio.encerrado` | `resultado`: `CONFIRMADO` ou `EXPIRADO` |

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| sem versão | Campos de fusão no `episodio.aberto` do gatilho A; `tardia` para qualquer retorno de episódio encerrado; `mensagem_desconhecida`. |

---

## 11. Autenticação: emissão de certificado

`POST /auth/certificado` (corpo e resposta em envelope) · **Versão atual: 1**

Troca o pedido de certificado (CSR) que o cliente gerou por um certificado de cliente de validade curta, assinado pela CA de dispositivos (independente da CA raiz). A chave privada é gerada no próprio cliente e nunca chega ao servidor. Exige `Authorization: Bearer` de um token com a permissão `certificado:emitir`, que têm os papéis `idoso` e `cuidador` (fonte `app`) e `dispositivo` (fonte `wokwi`); `admin` recebe `403`.

Requisição:

| Campo | Tipo | Regra |
| --- | --- | --- |
| `csr` | string | pedido de certificado em PEM, um único bloco: chave EC na curva P-256, assinado com ECDSA e SHA-256, com assinatura válida (prova de posse da chave) |
| `schemaVersion` | inteiro | versão atual deste schema; ausente é aceita, maior que a atual ou inválida dá `400` |

Resposta `200`:

| Campo | Tipo | Regra |
| --- | --- | --- |
| `certificado` | string | certificado X.509 em PEM |

O servidor ignora do CSR tudo o que não é a chave pública: assunto e extensões pedidas (SAN, `CA:TRUE`, usos de chave) não influenciam o certificado. Campos extras no pedido (`device_id`, `user_id`, conta) também são ignorados. O `device_id` do certificado é o do login: o do app (livre, até 64 caracteres) ou o do dispositivo.

Certificado emitido:

| Item | Valor |
| --- | --- |
| Assunto | `CN` = `device_id` do token; `OU` = conta do token (nunca do CSR) |
| Emissor | CA de dispositivos (`certs/ca-dispositivos.crt`) |
| Uso | `ExtendedKeyUsage` só `clientAuth`; `KeyUsage` só `digitalSignature`; `BasicConstraints` `CA:FALSE`; sem SAN |
| Validade | `CERT_DISPOSITIVO_DIAS` dias (`borda/const.py`) a partir da emissão, com folga de 5 minutos para trás, e nunca além da validade da CA |
| Serial | aleatório |

Falhas: `400` com `codigo: csr_invalido` (CSR recusado: texto que não é um único PEM de pedido, chave que não é EC P-256, assinatura que não é ECDSA com SHA-256 ou que não confere) ou corpo fora do contrato ou `schemaVersion` inválido ou maior que a atual; `401` sem token ou token inválido; `403` papel sem a permissão (`sem_permissao`); `503` com `codigo: emissao_indisponivel` (CA de dispositivos ausente, ilegível, vencida ou com chave que não corresponde ao certificado; as demais rotas seguem funcionando). Nenhuma resposta nem mensagem de erro traz o conteúdo do CSR.

**Uso do certificado (a borda confere).** A borda não sobe sem a CA de dispositivos (`certs/ca-dispositivos.crt`). O TLS dela pede certificado de cliente de forma opcional e confia nessa CA (e na raiz, só para o certificado do bridge): certificado de outra CA, vencido ou sem `clientAuth` tem o handshake recusado ou é ignorado. O app (e o cuidador) fala direto com a borda, sem bridge. Para todo token com fonte, toda rota protegida, exceto esta, exige que a conexão traga um certificado cujo `OU` e `CN` sejam a conta e o `device_id` do token: sem certificado, `401` com `codigo: certificado_ausente` (o app emite o seu e repete); certificado de outra conta ou de outro `device_id`, `403` com `codigo: certificado_incompativel`. Login, refresh e esta rota passam sem certificado, porque quem as chama ainda não tem um. O certificado vale por conexão: o app precisa abrir uma conexão nova depois de receber o certificado. O Wokwi (fonte `wokwi`) passa pelo bridge, e a borda **também** exige dele o certificado: o bridge termina o TLS do dispositivo, o confere no handshake e, na conexão com a borda, se identifica com o próprio certificado (`certs/bridge.crt`, CA raiz, `clientAuth`, `CN=bridge`) e repassa o do dispositivo no cabeçalho `X-Flow-Certificado-Cliente` (DER em base64, sem quebras de linha). A borda só lê esse cabeçalho numa conexão do bridge, confere o certificado repassado de novo (CA de dispositivos, validade, `clientAuth`) e compara conta e `device_id` com o token, com os mesmos `401 certificado_ausente` e `403 certificado_incompativel`. Um token `wokwi` que fale direto com a borda, sem certificado, leva `401`.

A emissão é registrada no log da borda (serial, conta, `device_id` e fim da validade), nunca o CSR, o certificado, o token nem chave. Não há tabela, consulta nem revogação: a validade curta é a única proteção. A resposta não tem schema próprio, como nas demais rotas de `/auth`.

### Backlog de mudanças

| Versão | Mudança |
| --- | --- |
| v1 (criação) | Contrato de emissão de certificado criado. |

---

## 12. Cuidador: estado, histórico e resumo (saída do servidor)

`GET /cuidador/<user_id>/estado`, `GET /cuidador/<user_id>/historico` e `GET /cuidador/<user_id>/resumo?periodo=...` · resposta em envelope · sem schema de pedido (não há corpo)

Exigem token de `cuidador` (permissão `cuidador:ler`) com certificado de cliente, e o `user_id` precisa estar nos
`user_ids` do token (senão `403` com `codigo: fora_de_escopo`). Banco fora: `503`. Datas em ISO 8601 com fuso.

| Campo | Rota | Conteúdo |
| --- | --- | --- |
| `schemaVersion`, `userId`, `geradoEm` | as duas | versão (1), a pessoa e o instante da resposta no servidor |
| `comunicacoes` | estado | `[{deviceId, fonte, instante}]`: a última leitura de cada dispositivo |
| `ultimosSinais` | estado | o último `sinais.leitura` válido: `{instante, temperaturaCorporalC, batimentoBpm}` (cada valor `null` se faltou ou veio fora da faixa naquele evento; o batimento é simulado), ou `null` se não houver |
| `episodioAberto` | estado | episódio em aberto ou `null` |
| `alertas` | as duas | `[{instante, deviceId, tipo, mensagem, episodioId}]`; no estado, os mais recentes |
| `confirmacoes` | histórico | `[{instante, tipo, episodioId, resultado?, estado?, motivo?}]` |
| `episodios` | histórico | `[{episodioId, deviceId, tipo, estado, abertoEm, atualizadoEm, encerradoEm, resultado}]` |

O histórico alcança `RETENCAO_HISTORICO_DIAS` (90) e traz até `HISTORICO_CUIDADOR_MAX` itens de cada lista, mais
recentes primeiro. Localização e leituras brutas nunca saem nestas rotas.

### Resumo (`/resumo`)

`periodo` é obrigatório e vem de uma lista fechada (`PERIODOS_RESUMO_CUIDADOR`); qualquer outro valor, ou a falta dele,
dá `400`. A série sai dos resumos contínuos do banco (`docs/banco.md`); o servidor só completa os intervalos sem dado,
escolhe a fonte da atividade e junta as medidas das fontes de um intervalo.

| `periodo` | Origem | Intervalo (`bucketSegundos`) | Pontos |
| --- | --- | --- | --- |
| `7d` | resumo por hora | 6 h (21600) | 28 |
| `15d` | resumo por hora | 12 h (43200) | 30 |
| `30d` | resumo por dia | 1 dia (86400) | 30 |
| `90d` | resumo por dia | 1 dia (86400) | 90 |

| Campo | Conteúdo |
| --- | --- |
| `schemaVersion`, `userId`, `geradoEm` | como nas outras rotas |
| `periodo`, `bucketSegundos` | o pedido e o tamanho do intervalo |
| `inicio`, `fim` | o primeiro intervalo começa em `inicio`; `fim` é exclusivo e fecha o intervalo em curso |
| `atividadeFonte` | `"app"`, `"wokwi"` ou `null`: a fonte de **todas** as atividades do período (o celular, se ele mediu atividade; senão o ESP32). As duas medem de um jeito e nunca se misturam |
| `pontos` | um por intervalo, **todos presentes**, em ordem crescente |

Cada ponto: `instante` (início do intervalo), `atividade` (aceleração dinâmica, m/s²), `temperaturaCorporal` (°C),
`batimento` (bpm; o do ESP32 é simulado), `luzApp` (lux, a do celular) e `luzWokwi` (lux, a do ESP32), cada uma
`{min, media, max}` ou `null` se não houve amostra válida no intervalo, e `alertas`, um objeto `{tipo: quantidade}` (vazio
sem alertas; o `tipo` vem sem o prefixo `alerta_`), contado no mesmo intervalo da série. As duas luzes medem lugares
diferentes e nunca se misturam.

Os intervalos começam na meia-noite de `America/Sao_Paulo` (03:00 UTC) e seguem em múltiplos do tamanho (6 h: 03:00,
09:00, 15:00, 21:00 UTC). A média de um intervalo com duas fontes pesa pela contagem de amostras. Os resumos têm defasagem
(`docs/banco.md`): o intervalo mais recente pode vir incompleto, e nos períodos de 30 e 90 dias o dia em curso só aparece
depois de terminar.

