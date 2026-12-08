# Engenharia de software — Flow

Este documento é a entrada para a visão de engenharia de software do projeto: **requisitos**, **casos de uso**,
**arquitetura**, **design** (decomposição, decisões e modelos), **verificação e validação** e **gestão de configuração**.
Ele não repete o detalhe técnico: cada seção diz o essencial e aponta para o documento que o descreve por inteiro.

| Área | Aqui | Detalhe em |
| --- | --- | --- |
| Problema e contexto | Seção 1 | [`analise-inicial.md`](analise-inicial.md) |
| Requisitos e rastreabilidade | Seção 2 | [`testes.md`](testes.md) (testes de cada requisito) |
| Casos de uso | Seção 3 | [`arquitetura.md`](arquitetura.md), 4.4 |
| Arquitetura | Seção 4 | [`arquitetura.md`](arquitetura.md) |
| Design | Seção 5 | [`arquitetura.md`](arquitetura.md), [`schemas.md`](schemas.md), [`banco.md`](banco.md) |
| Verificação e validação | Seção 6 | [`testes.md`](testes.md) |
| Configuração, implantação e evolução | Seção 7 | [`INSTRUCOES.md`](../INSTRUCOES.md), [`operacao.md`](operacao.md) |
| Riscos e limitações | Seção 8 | [`arquitetura.md`](arquitetura.md), 13.2 |

---

## 1. Escopo e partes interessadas

**Problema.** Pessoas idosas que moram sozinhas estão expostas a quedas, a longos períodos parados e a condições do
ambiente que prejudicam o sono e o bem-estar, e quem cuida delas raramente fica sabendo a tempo
([`analise-inicial.md`](analise-inicial.md)).

**Objetivo do protótipo.** Fechar o laço percepção → decisão → atuação para uma pessoa em casa: perceber com o celular e
com um ESP32 (simulado no Wokwi), decidir num servidor central, pedir confirmação ao idoso e deixar o resultado visível
ao cuidador.

| Parte interessada | Papel no sistema | O que espera |
| --- | --- | --- |
| Pessoa idosa | Usuário primário (conta `idoso`; o ESP32 usa uma conta `dispositivo` da mesma pessoa) | Ser percebida sem interagir; ser chamada só quando há suspeita; um botão simples ("Estou bem") |
| Cuidador ou familiar | Usuário secundário (conta `cuidador`) | Ver o estado, o histórico e a evolução das pessoas que acompanha, sem acesso a quem não acompanha |
| Operador | Conta `admin` e acesso ao computador do servidor | Instalar, criar contas, migrar o banco, fazer backup e diagnosticar |
| Grupo e disciplina | Desenvolvedores e avaliadores | Requisitos verificáveis, decisões justificadas, testes reproduzíveis ([`entregas.md`](entregas.md)) |

**Fora do escopo** (registrado como evolução, [`arquitetura.md`](arquitetura.md), 2.3 e 15): aviso ativo ao cuidador no
momento do episódio, pulseira real de sinais vitais, calibração com quedas reais, várias residências num servidor
central e acesso pela internet.

---

## 2. Requisitos

Os identificadores são os mesmos do relatório técnico. O **risco principal** escolhido pelo grupo é a **segurança dos
dados** ([`analise-inicial.md`](analise-inicial.md), seção 5), e por isso quatro dos nove requisitos são de segurança ou
de robustez.

### 2.1 Funcionais

| ID | Requisito | Critério de aceitação |
| --- | --- | --- |
| RF1 | Coletar dados do celular e do ESP32, ligados à mesma pessoa pela conta | O app envia acelerômetro, luz e temperatura de cor (e, se permitido, localização) a cada segundo; o ESP32 envia o acelerômetro e a decisão da sua máquina de imobilidade a cada ciclo de cerca de 1 s e, a cada 3 s, temperatura corporal, luz do cômodo e um batimento simulado. Tudo validado pelo contrato da fonte e gravado com o `user_id` da conta |
| RF2 | Detectar situações que merecem atenção | Queda provável (impacto seguido de imobilidade, fundindo as duas fontes), imobilidade prolongada e luz fria à noite (celular); temperatura corporal alta, batimento alto ou baixo, ambiente escuro de dia e luz acesa de madrugada (ESP32). Limites em [`arquitetura.md`](arquitetura.md), 8 e 9 |
| RF3 | Pedir confirmação ao idoso e registrar a resposta | Em queda provável ou imobilidade prolongada, pedido em todos os dispositivos da pessoa (alarme, vibração, lanterna, voz e notificação no celular; buzzer e LEDs no ESP32); o primeiro "Estou bem" encerra o episódio como `CONFIRMADO`; sem resposta em 5 s (mais 2 s de margem), `EXPIRADO`. Tudo gravado |
| RF4 | Permitir ao cuidador acompanhar as pessoas vinculadas | Estado atual (últimos sinais, última comunicação de cada dispositivo, episódio em aberto, últimos alertas), histórico de 90 dias e resumos de 7, 15, 30 ou 90 dias em gráficos; nunca de pessoa não vinculada e nunca com localização |
| RF5 | Persistir de forma durável | Leituras (14 dias), resumos por hora e por dia (90 dias), alertas, confirmações e episódios (90 dias), contas e sessões, em PostgreSQL com TimescaleDB; nada se perde ao reiniciar os processos |

### 2.2 Não funcionais

| ID | Requisito | Como é atendido |
| --- | --- | --- |
| RNF1 | Canal cifrado em todas as pontas, com identidade do servidor validada | TLS com CA própria entre todos os componentes, inclusive borda ↔ análise e borda ↔ banco; nenhum serviço escuta em texto claro; corpos e push também em AES-256-GCM ([`arquitetura.md`](arquitetura.md), 5) |
| RNF2 | Autenticação de cada participante e autorização por papel e por pessoa | Senha com scrypt, tokens curtos com renovação de uso único, bloqueio por tentativas, certificado de cliente por dispositivo ligado à conta e ao `device_id` do token, RBAC que nega por padrão e escopo por `user_id` (4.3) |
| RNF3 | Segredos fora do repositório; credenciais administrativas fora do aplicativo | `.env`, `segredos.h`, certificados e backups no `.gitignore`; a credencial administrativa do banco só chega a `python -m flow_db`; a borda roda com um papel sem DDL |
| RNF4 | Tolerância a dados atrasados ou repetidos e a falhas de rede, do banco ou da análise | Deduplicação por sequência, leitura com mais de 30 s só reconstrói estado, resposta tardia marcada, filas limitadas, restauração da análise a partir do banco, reconexão do push com `Last-Event-ID` ([`arquitetura.md`](arquitetura.md), 12) |

**Regras transversais** (valem para todos os requisitos):

- **Dado de saúde e localização não vão para log** (nem na Serial do firmware): mensagens de erro trazem o caminho e a
  regra, nunca o valor.
- **A localização não entra nas decisões nem chega ao cuidador**; só o `admin` a lê, para depuração (13.3).
- **Os limites ficam num lugar só** (`analise/const.py`, `comum/const.py`, `borda/const.py`), e mudá-los não exige
  recompilar o app nem o firmware.

### 2.3 Restrições

- O ESP32 é **simulado** no Wokwi (extensão do VS Code); não há hardware físico. O Wokwi não simula sensor de pulso, então
  o batimento é gerado pelo firmware e não tem valor clínico.
- O servidor roda **na mesma rede** dos dispositivos, num computador com Docker (banco), Python (borda, análise e bridge)
  e o gateway `wokwigw`.
- O app é Android (Kotlin), sem Firebase: o push depende de um serviço em primeiro plano.
- Orientação da disciplina: não usar potenciômetro como sensor ([`entregas.md`](entregas.md)).

### 2.4 Rastreabilidade

| Requisito | Onde está no código | Testes automatizados | Verificação manual |
| --- | --- | --- | --- |
| RF1 | `SensorApp/` (sensores), `sketch/sketch.ino`, `borda/validacao.py`, `SensorServer/schemas/` | `test_contratos.py`, `test_validacao.py`, `test_dados_http.py`, `test_sinais_http.py`, `testes_integrados/`, `sketch/host_test/` | V1 |
| RF2 | `analise/regra_queda.py`, `regra_imobilidade.py`, `regra_luz.py`, `regra_sinais.py`, `nucleo.py` | `test_regra_queda_*.py`, `test_regras_legadas.py`, `test_regra_sinais.py`, `test_regra_batimento_e_luz_ambiente.py`, `test_nucleo.py`, `test_queda_ponta_a_ponta.py` | V1, V2 |
| RF3 | `borda/efeitos.py`, `borda/sse_hub.py`, canais; `AlertaController` e `Atuadores` no app; buzzer e LEDs no firmware | `test_push_sse.py`, `test_push_resiliencia.py`, `test_regra_queda_retorno.py`, `test_falha_de_canal.py`, `AtuadoresTest`, `MensagemPushTest`, `sketch/host_test/` | V1, V9, V10 |
| RF4 | Rotas `/cuidador/*` em `borda/server.py`; `CuidadorActivity`, `Cuidador.kt`, `Resumo.kt`, `HistoricoAgrupado.kt` | `test_cuidador.py`, `test_resumo_cuidador.py`, `CuidadorTest`, `ResumoTest`, `HistoricoAgrupadoTest` | V1, V9 |
| RF5 | `flow_db/` (`repo.py`, `pg.py`, migrações) | `test_repo_contrato.py`, `tests/banco/`, `test_banco_servidor.py`, `test_flow_db_migracoes.py` | V3 |
| RNF1 | `comum/tls.py`, `borda/crypto_utils.py`, `Bridge/` | `test_tls.py`, `test_texto_claro_recusado.py` (servidor e bridge), `test_sem_texto_claro.py`, `test_certificado_de_cliente.py` | V6 |
| RNF2 | `borda/auth.py`, `borda/authz.py`, `borda/emissao.py` | `test_auth.py`, `test_auth_http.py`, `test_authz.py`, `test_authz_http.py`, `test_user_id_http.py`, `test_isolamento_dispositivos.py`, `test_emissao.py` | V4, V5 |
| RNF3 | `.gitignore`, `comum/const.py` (carregador do `.env`) | `test_dotenv.py`, `test_inicializacao.py`, `test_dois_processos.py` | — |
| RNF4 | `analise/nucleo.py`, `borda/server.py` (filas e restauração), `borda/cliente_analise.py` | `test_nucleo.py`, `test_banco_servidor.py`, `test_push_resiliencia.py`, `test_falha_de_canal.py`, `Bridge/tests/integration/test_falhas.py` | V7, V8, V9, V11 |

Verificações manuais V1 a V11: roteiro em [`testes.md`](testes.md); resultados no relatório técnico.

---

## 3. Casos de uso

| ID | Caso de uso | Ator | Fluxo principal | Exceções | Requisitos |
| --- | --- | --- | --- | --- | --- |
| UC1 | Ser monitorado | Idoso (celular e ESP32) | Os dispositivos fazem login, obtêm o certificado e enviam leituras continuamente; o servidor grava, analisa e registra alertas | Rede, bridge ou servidor fora: a leitura é descartada e a seguinte prevalece; análise fora: a borda grava e enfileira | RF1, RF2, RF5, RNF4 |
| UC2 | Confirmar que está bem | Idoso | Em queda provável ou imobilidade prolongada, o servidor envia o pedido a todos os dispositivos da pessoa; o idoso toca "Estou bem" em qualquer um; o episódio fecha como `CONFIRMADO` e os outros dispositivos silenciam | Sem resposta no prazo: `EXPIRADO`; resposta depois do prazo: gravada como tardia; dispositivo sem conexão: recebe o pedido ao reconectar, se ainda não expirou | RF3, RNF4 |
| UC3 | Acompanhar a pessoa | Cuidador | Faz login no app, escolhe a pessoa e vê o estado (atualizado por consulta enquanto a tela está visível), o histórico e os resumos do período | Pessoa não vinculada: `403`; sem conexão: o app mantém o último dado e mostra há quanto tempo | RF4, RNF2 |
| UC4 | Provisionar um dispositivo | Operador e dispositivo | O operador cria a conta (`python -m borda.auth criar-conta`, com o `device_id` no caso do ESP32); o dispositivo faz login, gera a chave, envia o CSR e recebe o certificado de cliente | `device_id` fora da lista: `403`; certificado recusado: o dispositivo pede outro sozinho | RNF2, RNF3 |
| UC5 | Operar o servidor | Operador | Prepara certificados e banco (`scripts/preparar.sh`), sobe borda e análise, faz backup, carrega dados sintéticos de demonstração quando quiser | Banco defasado: a borda não sobe até migrar | RF5, RNF3 |

O cenário de referência (uma pessoa com celular e ESP32 ao mesmo tempo) está em [`arquitetura.md`](arquitetura.md), 4.4.

---

## 4. Arquitetura

**Estilo:** estrela. Todos os dispositivos falam com um único ponto lógico, a **borda**; a decisão fica num segundo
serviço, a **análise**, que só a borda chama. O ESP32 alcança a borda por um **bridge** HTTPS sem estado.

| Visão | Resumo | Detalhe |
| --- | --- | --- |
| Lógica (componentes) | Dispositivos (app, firmware), bridge, borda (autentica, autoriza, valida, grava, entrega), análise (regras), banco | [`arquitetura.md`](arquitetura.md), 2 e 3 |
| Processos | Borda: requisições + threads de descarga (lotes a cada 0,25 s), vigia (prazos) e retenção; análise: API local com estado em memória, restaurável a partir do banco | 2.2, 8 e 12 |
| Implantação | Um computador com o banco em Docker, a borda, a análise, o bridge e o `wokwigw`; o celular na mesma rede; o ESP32 no Wokwi do mesmo computador | [`INSTRUCOES.md`](../INSTRUCOES.md), [`operacao.md`](operacao.md) |
| Dados | Hypertable de leituras, resumos contínuos por hora e por dia, tabelas comuns do histórico, contas e sessões | [`banco.md`](banco.md) |
| Segurança | TLS em todas as pontas, certificado de cliente, tokens, RBAC com escopo por pessoa, envelope AES | [`arquitetura.md`](arquitetura.md), 4, 5 e 13 |

---

## 5. Design

### 5.1 Decomposição e dependências

| Pacote | Responsabilidade | Não pode depender de |
| --- | --- | --- |
| `SensorServer/borda/` | Rotas, autenticação, autorização, certificado, push, efeitos das decisões | `analise/` (fala com ela só por HTTPS) |
| `SensorServer/analise/` | Núcleo e regras de negócio | `borda/`, `flow_db/` |
| `SensorServer/comum/` | Constantes, contratos, mensagens de push, contrato borda ↔ análise, TLS | `borda/`, `analise/` |
| `SensorServer/flow_db/` | Interface única do repositório (`Repo`), PostgreSQL, banco falso, migrações | `borda/`, `analise/` |

As fronteiras são conferidas por teste (`test_fronteiras.py`). Detalhe por arquivo: [`arquitetura.md`](arquitetura.md),
2.2. O app separa a lógica pura (testável na JVM: `Cuidador.kt`, `Resumo.kt`, `HistoricoAgrupado.kt`, `Tempo.kt`,
`TextosDaTela.kt`, `MensagemPush.kt` e outros) das telas e dos serviços Android. O firmware separa o protocolo em
cabeçalhos (`envelope.h`, `certificado.h`, `sessao.h`, `push.h`) do laço principal em `sketch.ino`.

### 5.2 Decisões de design

| # | Decisão | Alternativas consideradas | Por quê | Custo aceito | Onde |
| --- | --- | --- | --- | --- | --- |
| DD1 | Topologia em estrela, decisão no servidor | Decidir em cada dispositivo | Uma visão por pessoa permite fundir as fontes (um movimento visto por um dispositivo cancela a suspeita do outro) | Ponto central; servidor local nesta fase | [`arquitetura.md`](arquitetura.md), 3 e 9.2.1 |
| DD2 | Separar borda (fronteira) e análise (decisão) | Um processo só | Menos superfície no código que mais muda (regras); reiniciar a análise não desconecta ninguém | Dois processos, contrato entre eles e restauração de estado | 2.2 e 8 |
| DD3 | Bridge fino e sem estado; o firmware é dono do protocolo | Bridge com login, tokens e cifra (protótipo anterior, 1:1) | Feedback do Marco 3; atende vários dispositivos; reaproveita a conexão TLS (handshake de cerca de 3,2 s no ESP32 simulado) | Mais código no firmware | 11.3; [`entregas.md`](entregas.md) |
| DD4 | Push por SSE | WebSocket, MQTT | O retorno já tem `POST` autenticado; o SSE é HTTP comum, repassável pelo bridge fino, autorizado como qualquer rota e retomável com `Last-Event-ID` | Conexão que morre em silêncio só é percebida em até 40 s | 10.5 |
| DD5 | Prazo de confirmação relativo (`timeoutMs`) | Prazo absoluto | Relógios dos dispositivos não são sincronizados | Prazo recalculado no reenvio | 6.3 e 10 |
| DD6 | Certificado de cliente emitido pelo servidor a partir de um CSR gerado no aparelho | Só token; certificado embutido no app ou no firmware | Um token vazado sozinho não basta; a chave privada nunca sai do aparelho | Sem revogação: validade curta (7 dias) | 5; [`schemas.md`](schemas.md), 11 |
| DD7 | Contratos em JSON Schema como fonte única, versionados por contrato | Um schema de aplicação unificado | Cada produtor evolui sozinho; a documentação é conferida contra os schemas por teste | Uma tabela de versões para manter | 6; [`SensorServer/schemas/README.md`](../SensorServer/schemas/README.md) |
| DD8 | Repositório com interface única e banco falso em memória | Testar sempre no PostgreSQL | Suíte rápida sem Docker; a mesma suíte de contrato roda também no banco real | Duas implementações para manter iguais | [`banco.md`](banco.md), Testes |
| DD9 | Núcleo de regras puro: sem relógio global, sem I/O, estado explícito | Regras com acesso ao banco e ao relógio | Testável com relógio congelado; restaurável a partir do banco | O estado precisa ser reconstruído após reinício | 2.2 (`nucleo.py`) |
| DD10 | Decisões gravadas numa transação; push só depois do commit | Entregar e depois gravar | O cuidador nunca vê um pedido que não está no banco, e vice-versa | Decisões guardadas e regravadas se o banco falha | 8 e 12 |
| DD11 | Resumos contínuos no próprio banco (TimescaleDB) | Calcular na consulta ou na borda | 90 dias de gráficos com só 14 de bruto; consulta lê centenas de linhas em vez de milhares | Defasagem de até cerca de 1 h 30; mudar as colunas exige migração que recria os resumos (`0007`) | [`banco.md`](banco.md) |
| DD12 | Telemetria por substituição, sem fila no dispositivo | Fila e reenvio no dispositivo | É leitura de estado: a seguinte é mais útil que a antiga | Leituras perdidas durante a falha | 12 |
| DD13 | Batimento simulado no firmware, com limites e episódios | Potenciômetro; não ter batimento | Wokwi sem sensor de pulso; orientação de não usar potenciômetro; exercita o caminho até o alerta e o gráfico | Dado sem valor clínico, marcado como simulado no app | [`wokwi.md`](wokwi.md) |
| DD14 | Luz do celular e do ESP32 sempre separadas | Uma luz da pessoa | Os dispositivos ficam em cômodos diferentes | Duas regras e duas séries de luz | 8.2 e 8.4 |

### 5.3 Modelos de comportamento

| Modelo | Onde |
| --- | --- |
| Máquina de queda por pessoa (`OBSERVANDO` → `POS_IMPACTO` → episódio) e fusão de fontes | [`arquitetura.md`](arquitetura.md), 9.2 e 9.2.1 |
| Ciclo de vida do episódio (`ABERTO` → `CONFIRMADO` ou `EXPIRADO`) | 9.3 |
| Máquina de imobilidade do firmware (`NORMAL` → `AGUARDANDO_CONFIRMACAO` → `ALERTA_CONFIRMADO`) | 8.3 e 11.2 |
| Condições dos sinais vitais e da luz do ESP32 (duas leituras para alertar, duas para rearmar) | 8.4 |
| Ciclo do stream de push (abertura, keepalive, reautenticação, reconexão) | 10.4 |
| Boot do firmware (login → chave e CSR → certificado → online) | 11.2 |

### 5.4 Interfaces e dados

- **API da borda** (rotas, permissões e escopo): [`arquitetura.md`](arquitetura.md), 4.3 e 7.
- **Contratos de mensagem**, campo a campo e com o histórico de versões: [`schemas.md`](schemas.md); a fonte legível por
  máquina está em `SensorServer/schemas/`.
- **Modelo de dados**, retenção, resumos e migrações: [`banco.md`](banco.md).

---

## 6. Verificação e validação

| Nível | O que verifica | Onde |
| --- | --- | --- |
| Unitário | Regras, núcleo, autenticação, autorização, contratos, migrações, fronteiras entre pacotes | `SensorServer/tests/unit/`, `Bridge/tests/unit/` |
| Integração | Borda real com banco e análise em memória; TLS real nos testes de certificado, push e queda ponta a ponta | `SensorServer/tests/integration/` |
| Banco real | O mesmo contrato do repositório e os recursos do TimescaleDB no PostgreSQL | `SensorServer/tests/banco/` |
| Ponta a ponta | Cliente no papel do firmware → bridge real → borda real | `testes_integrados/` |
| Firmware no PC | Lógica do firmware com Arduino falso; envelope e CSR conferidos contra o servidor | `sketch/host_test/` |
| App | Lógica pura na JVM | `SensorApp/app/src/test/` |
| Validação manual | V1 a V11 com o sistema completo, celular real e Wokwi | [`testes.md`](testes.md), Verificações manuais |

Nenhuma suíte usa os segredos ou certificados reais: cada uma gera os seus. Comandos, cobertura por suíte e roteiro
manual: [`testes.md`](testes.md); resultados: relatório técnico.

---

## 7. Gestão de configuração, implantação e evolução

- **Repositório:** um só, com os quatro componentes (`SensorServer/`, `SensorApp/`, `sketch/`, `Bridge/`) e os testes de
  ponta a ponta. Segredos, certificados, backups e saídas de build ficam fora do Git (`.gitignore`). O APK é publicado nas
  [releases](https://github.com/UFG-INF-SSU-2026/Flow/releases/latest).
- **Versionamento dos contratos:** campo opcional novo não muda a versão; mudança incompatível sobe a versão, que fica em
  um único lugar do servidor (`SCHEMA_VERSION_*`), e versões anteriores aceitas continuam valendo
  ([`SensorServer/schemas/README.md`](../SensorServer/schemas/README.md)).
- **Evolução do banco:** migrações numeradas em `flow_db/migrations/`, aplicadas por `python -m flow_db migrar`; a borda
  recusa subir com o banco atrás da versão mínima que ela exige ([`banco.md`](banco.md)).
- **Configuração:** um `.env` para o servidor (borda e análise) e outro para o bridge; limites e prazos nos `const.py`
  (regras transversais, seção 2.2) ([`arquitetura.md`](arquitetura.md), 14; [`operacao.md`](operacao.md)).
- **Dependências fixadas:** imagem `timescale/timescaledb:2.30.2-pg17`, ArduinoJson 7.4.2, core ESP32 3.x;
  `requirements.txt` do servidor e do bridge.
- **Implantação e execução:** [`INSTRUCOES.md`](../INSTRUCOES.md).
- **Evolução e pendências:** [`arquitetura.md`](arquitetura.md), 15.
- **Uso de IA no desenvolvimento:** declarado em [`entregas.md`](entregas.md) e no relatório técnico.

---

## 8. Riscos e limitações

| Risco | Tratamento |
| --- | --- |
| Vazamento ou acesso indevido a dados de saúde e localização (risco principal) | RNF1 a RNF3; sem valor em log; localização fora da análise e do cuidador; retenção de 14 e 90 dias |
| Falso positivo de queda | Confirmação ativa com o próprio idoso antes de qualquer outra coisa (UC2) |
| Limiares sem calibração com quedas reais | Declarado; limites centralizados em `analise/const.py` para ajuste |
| Conexão de push que morre em silêncio | Keepalive e prazo de leitura; pedido nesse intervalo fecha como `EXPIRADO`, visível ao cuidador |
| Chave AES fixa e compartilhada; CAs sem rotação nem revogação | Declarado; certificado de cliente com validade curta |
| Batimento simulado tomado por medida real | Marcado como "(simulado)" no app e na documentação |

Lista completa das limitações assumidas: [`arquitetura.md`](arquitetura.md), 13.2.
