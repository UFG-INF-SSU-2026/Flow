<!-- markdownlint-disable MD024 -->
# Flow — roadmap dos módulos externos (app, bridge e dispositivos simples)

**Contexto:** projeto acadêmico de um sistema ubíquo (monitoramento de pessoa idosa). Este roadmap cobre o que fica **fora do `SensorServer/`**: o app Android (`SensorApp/`), a ponte (`WokwiBridge/`, que passa a se chamar `Bridge/`) e o firmware simulado (`sketch/`). O servidor tem roadmap próprio; aqui só entram as mudanças mínimas nele que estes módulos exigem (seção 4).

**Duas vias de entrada, já definidas:** dispositivos **capazes** (celular, relógio) falam **direto** com o servidor, pelo app. Dispositivos **simples** (ESP32, Arduino, Wokwi) não têm TLS, tela nem capacidade para isso: falam com o **bridge**, que fala com o servidor. O servidor roda só para testes, então **mudanças destrutivas em versões antigas são permitidas** (renomear pastas, trocar variáveis, apagar o que ficou obsoleto), desde que a arquitetura e o funcionamento, no final, sejam os mesmos.

---

## 0. Regras de execução (valem para todos os passos)

### 0.1 Entrada esperada

1. O zip do projeto no estado atual (`Flow-main`), com a arquitetura simplificada concluída e `pytest` do servidor em 100%.
2. Os testes do bridge (hoje em `WokwiBridge/`, `pytest`) e do app (`./gradlew testDebugUnitTest`, na JVM) passando no ponto de partida, **confirmados por você**.
3. Para os passos de confiança na CA (E1 e E5): o passo "CA própria" do roadmap do servidor já entregue. Sem ele, o app e o bridge continuam confiando no certificado único atual. Para E4 e E5, também o passo S2 (contas `dispositivo` com `device_ids`); para E3, o passo S5 (contrato de localização).
4. Este documento. Ele é só o guia de quem implementa.

### 0.2 Escopo

**Dentro:** `SensorApp/`, `WokwiBridge/` (renomeada para `Bridge/`, D5), `sketch/`, e a **raiz** e `docs/` do repositório (`README.md`, `INSTRUCOES.md`, `docs/arquitetura.md`, `docs/schemas.md`). Mudanças no `SensorServer/` só as da seção 4, listadas e pequenas. `docs/arquitetura.md`, `docs/schemas.md`, `INSTRUCOES.md`, `README.md` e `.gitignore` também recebem edições do roadmap do servidor: cada um edita só as seções do que entrega, e os passos do servidor (S1, S2, S5) vêm antes dos que dependem deles.

**Fora, só deixado pronto:** app para relógio (Wear OS) e outros dispositivos capazes (entram pelo mesmo contrato do app), proxy reverso (descartado: nada fica entre os dispositivos e a borda), túnel ou servidor externo como o Cloudflare (avaliado na seção 3.2), serviço de notificação ao cuidador, notificação por serviço externo de push (FCM), chave AES por dispositivo, mTLS, localização em segundo plano com o app fechado.

### 0.3 Regras

1. **Este documento não entra no projeto e nunca é citado nele.** Nem arquivo, nem menção em código, comentário, commit, README, `docs/` ou `INSTRUCOES.md`. O que muda no projeto é descrito na documentação própria dele, sem referência a este plano.
2. **Quem implementa não compila, não executa testes nem sobe simulação.** Nem `gradlew`, nem `pytest`, nem o bridge, nem o Wokwi, nem o emulador. Quando for hora de rodar, **pede-se a você** (dizendo qual comando) e você devolve o resultado. Como o código Kotlin não é compilado por quem implementa, os passos do app são **pequenos**, e cada um termina num pedido de compilação e de teste.
3. **Poucos testes.** Só o indispensável de cada passo. O app tem os testes de mensagem de push na JVM; o bridge tem `tests/test_bridge.py`. Apagar o que o passo tornar obsoleto e acrescentar só o que ele lista.
4. **Segurança não regride, em nenhum passo:**
   - **HTTPS** em toda ponta, inclusive entre o dispositivo (Arduino, ESP32) e a API do bridge e a própria API, mesmo em loopback. **HTTP puro é exceção, nunca padrão, e só vale com a justificativa escrita exigida na seção 3.1**: sem ela, não há como habilitar; TLS 1.2 ou superior; **a verificação do certificado e do nome do host nunca é desligada**; a única confiança é a CA do projeto (nada de "confiar em todos").
   - **Autenticação** por login e token, **feita só pelo servidor**. O bridge não tem contas, não decide autorização e não valida credencial: repassa o login do dispositivo e guarda só os tokens em memória (D6). A API do bridge exige o token de sessão local emitido no login (D9); na via alternativa de D6, exige ainda um token de API.
   - **Autorização** por papel, fonte e escopo; a identidade (`user_id`, `device_id`) vem do token, nunca do corpo.
   - **Criptografia da mensagem:** o envelope AES-GCM continua em tudo o que o servidor já exige (D1).
   - Nenhum segredo no Git; o segredo do dispositivo mora no firmware (arquivo de segredos do `sketch/` fora do Git) e nunca em disco no bridge (D6); permissões do Android só quando necessárias, pedidas na hora e com o app funcionando sem elas.
5. **Commit:** ao fim de cada rodada, uma **única mensagem de uma linha, com prefixo** (`refactor:`, `chore:`, `fix:`, `test:`, `feat:`) que cubra tudo o que foi alterado.
6. **Checkmarks:** ao concluir algo, marcar a caixa correspondente neste documento e informar o que foi marcado.
7. **Projeto acadêmico:** a cada decisão, a opção mais simples que cumpre o requisito.
8. **Mudança destrutiva é permitida:** sem camadas de compatibilidade com o bridge ou com variáveis antigas; o que ficar obsoleto é apagado, e a documentação passa a descrever só o estado final.

### Progresso geral

- [ ] Passo E0: escopo congelado e decisões respondidas
- [ ] Passo E1: app confia na CA e usa um único cliente HTTP
- [ ] Passo E2: notificações no app
- [ ] Passo E3: GPS (permissão, coleta e envio)
- [ ] Passo E4: bridge para dispositivos simples, desacoplado do Wokwi, com API HTTPS
- [ ] Passo E5: N dispositivos simples para 1 bridge (Wokwi, Arduino e ESP32 reais, software)
- [ ] Passo E6: teste de sistema (roteiro manual, rodado por você)
- [ ] Checklist curta (seção 6) toda marcada

---

## 1. Como está hoje (mapa)

- [ ] Mapa conferido contra o código

**App (`SensorApp/`, Kotlin, OkHttp):**

- Tráfego em claro **já está desligado** (`network_security_config.xml`, `cleartextTrafficPermitted="false"`), e a única confiança é o certificado embutido em `res/raw/flow_cert.pem`.
- Há **três** clientes HTTP separados: `MainActivity.httpClient`, `AuthClient.http` e `PushClient.client`, cada um com a sua configuração. O refresh e o retry de 401 ficam no `AuthClient`.
- Não há **nenhuma** notificação do sistema, serviço em primeiro plano nem permissão além de `INTERNET` e `ACCESS_NETWORK_STATE`. O push (SSE, `PushClient`) só funciona **com o app aberto**; `AlertaController` toca o alarme dentro da tela.
- Não há localização.
- Pendência registrada em `docs/arquitetura.md`: um `503` no refresh (banco fora) é tratado como "refresh recusado" e **desloga** o idoso (`AuthClient.renovar`).
- A chave AES está duplicada em `CryptoUtils.kt`, `borda/crypto_utils.py` e `WokwiBridge/crypto_utils.py`.

**Bridge (`WokwiBridge/bridge.py`, ~410 linhas, um arquivo):**

- Faz **tudo**: lê a serial do Wokwi (RFC2217, `localhost:4000`), faz login com **uma** conta (`bridge1`), envia telemetria e eventos, escuta o push por SSE e escreve a tradução na serial (`traduzir`, `tratar_push`, `_forma_invalida`).
- É **1 bridge : 1 simulação : 1 conta : 1 `device_id`**, e o nome e o código só falam de Wokwi, embora o papel dele seja ser a porta de entrada de **qualquer dispositivo simples**. O servidor amarra o `device_id` do token ao `deviceId` de cada evento (`403` se diferir).
- Já fala HTTPS e confere o certificado (`verify=`); a variável `FLOW_TLS_CERT` aponta o certificado do servidor.

**Firmware (`sketch/`):** ESP32 simulado só fala serial; o `DEVICE_ID` é uma constante de compilação.

---

## 2. Alvo

```mermaid
flowchart TD
    APP[App Android<br/>celular, relógio] -->|HTTPS, AES, token| SRV[Servidor 1, borda]
    W[Wokwi] --> AD1[Adaptador serial]
    AR[Arduino / ESP32 reais, USB] --> AD1
    ESP[ESP32 com WiFi] -->|HTTPS, CA do projeto embutida| BR
    SW[Simulador em software] --> AD2[Adaptador software]
    AD1 -->|HTTPS, repassa login e eventos| BR
    AD2 -->|HTTPS, repassa login e eventos| BR
    subgraph BR [Bridge: 1 processo]
      API[API local HTTPS] --> S1[Sessão do dispositivo 1]
      API --> S2[Sessão do dispositivo 2]
      API --> SN[Sessão do dispositivo N]
    end
    BR -->|HTTPS, AES, token de cada conta| SRV
```

O desenho é o mesmo de antes para o app (direto na borda). Para os dispositivos simples, o bridge deixa de conhecer o Wokwi: ele recebe **eventos** de um dispositivo pela API, os traduz e encaminha ao servidor com a identidade daquele dispositivo, e devolve os **comandos** do servidor ao mesmo dispositivo. Wokwi, uma placa real na USB e um simulador em software são só adaptadores. N dispositivos para 1 bridge.


---

## 3. Decisões abertas (se não houver resposta, vale a recomendação)

| # | Decisão | Recomendação |
| --- | --- | --- |
| D1 | O envelope AES-GCM com chave fixa continua? Com TLS ele é defesa em profundidade | **Manter** nas rotas que o servidor já cifra (login, telemetria, eventos, push). Não é removido sem o aval do professor |
| D2 | Como o app recebe notificação com o app fechado | **Serviço em primeiro plano** que mantém o SSE, com notificação persistente discreta. **Sem FCM** (seria um serviço externo falando com o dispositivo, o que a arquitetura proíbe) |
| D3 | Tipo do serviço em primeiro plano (Android 14 ou superior exige declarar) | `specialUse` (com a justificativa no manifesto) combinado com `location` quando o GPS estiver ligado. Evitar `dataSync` (limite de 6 horas no Android 15) |
| D4 | Como obter localização | `LocationManager` do Android (sem Google Play Services), pedindo `ACCESS_FINE_LOCATION` com `ACCESS_COARSE_LOCATION` aceito. **Sem** `ACCESS_BACKGROUND_LOCATION`: o GPS só vale com o app visível ou com o serviço em primeiro plano ativo |
| D5 | Estrutura e nome da pasta do bridge | Renomear `WokwiBridge/` para `Bridge/` **já no início do passo E4** (mudança destrutiva permitida), com núcleo em pacote próprio e `adaptadores/`. Sem manter o nome antigo |
| D6 | De onde vêm as credenciais dos dispositivos simples e quem autentica | **O dispositivo guarda o segredo** (sugestão discutida com o professor): o firmware (Wokwi, Arduino, ESP32) manda `login` com o seu identificador e segredo, e o bridge **só repassa** ao `/auth/login`, sem conta, senha ou regra de autorização próprias. O bridge guarda apenas os **tokens em memória** (o dispositivo não faz AES-GCM nem refresh) e os anexa às chamadas seguintes; quem autentica e autoriza é **sempre o servidor**. O bridge **não guarda o segredo**: repassa-o no login e o descarta; se o refresh falhar, responde `401` com o código `relogin` e o dispositivo manda a linha `login` de novo. Alternativa: o adaptador manda conta e senha no registro e a API do bridge exige token |
| D7 | Identidade de cada simulação diante do servidor | **Uma conta `dispositivo` por simulação** (`--user-id`, `device_id` e token próprios). O servidor **não muda**. Alternativa (uma conta para várias simulações) enfraquece o isolamento e exige mudar o servidor |
| D8 | Quem carimba o `deviceId` dos eventos | **Ninguém no bridge.** O dispositivo declara o seu `deviceId` no login e nos eventos, e o **servidor** já recusa (`403`) o evento cujo `deviceId` difere do que está no token. O bridge só confere a forma da mensagem. (Na via alternativa de D6, o bridge sobrescreve com o registrado.) O bridge **carimba** `user_id` (vindo da resposta do login) e `source: wokwi`, que o firmware não conhece. A linha `login` do firmware traz `deviceId`; o bridge a entrega ao `/auth/login` como `device_id`, o nome do contrato do servidor. O servidor grava o `device_id` do token (S2) |
| D9 | Onde a API do bridge escuta e se exige token | Por padrão `127.0.0.1`, HTTPS, **sem conta nem segredo próprios** na via recomendada de D6: o `POST /v1/login` devolve um **token de sessão local** (opaco, só em memória, sem valor para o servidor) que o dispositivo apresenta nas demais rotas. A autorização continua sendo do servidor; o token local só amarra a chamada à sessão do dispositivo que fez o login (sem ele, qualquer processo que alcance a API agiria em nome de um dispositivo já logado). Teto de sessões simultâneas. **Só se houver um dispositivo com rede** (ex.: ESP32 com WiFi), passa a escutar também na interface da rede local, **sempre em HTTPS**, com o IP do bridge nos SAN do certificado (`--nome bridge --ip <IP>`). Listener HTTP: **não existe** por padrão (seção 3.1). Na via alternativa de D6, token obrigatório |
| D10 | Onde vai a localização no contrato | Bloco novo `localizacao` dentro da telemetria do app (como `leitura_ambiente`, com versão própria). Fica no `payload` de `leituras` e herda a retenção do servidor |

---

### 3.1 Transporte entre o dispositivo e a API: HTTPS é a regra; HTTP só com justificativa escrita

O contrato entre o lado do dispositivo e o bridge é **uma API HTTP**. A regra, sem ambiguidade:

1. **HTTPS é o padrão e o único que sobe sozinho.** O bridge não abre listener HTTP por padrão. Um ESP32 com WiFi usa HTTPS com a **CA do projeto embutida** no firmware (por exemplo `WiFiClientSecure::setCACert`), com a verificação do nome do servidor ligada. Não existe `setInsecure()` nem equivalente em nenhum firmware do projeto.
2. **Placas sem WiFi ou sem TLS** (Uno, por exemplo) **não** falam HTTP pela rede: ligam-se por **serial ou USB** a um adaptador no computador, que fala HTTPS com a API (é o caso do Wokwi). A serial é um trecho local, não uma rede.
3. **HTTP puro** só é permitido se **todos** os critérios abaixo forem cumpridos e registrados em `docs/excecao-http.md` (em linguagem do projeto, sem citar este plano). Faltando qualquer um, a exceção não existe:
   - **Impossibilidade técnica comprovada:** o modelo da placa, a razão de não suportar TLS e a alternativa serial/USB que foi descartada, e por quê.
   - **Segmento isolado:** o listener HTTP escuta **só** numa interface ou endereço indicado, nunca em `0.0.0.0`, numa rede que só os dispositivos usam.
   - **Nenhum segredo e nenhum dado pessoal no trecho HTTP:** nada de senha, token, localização ou dado do idoso. Isso **exclui a via recomendada de D6** (o segredo do dispositivo iria em claro): o dispositivo HTTP usa a via alternativa, com credencial retida do lado do bridge, e só manda telemetria técnica.
   - **Risco residual declarado:** qualquer máquina do segmento pode forjar telemetria daquele dispositivo (não há autenticação no trecho). O documento diz isso e diz por que é aceitável.
   - **Prazo e plano de saída:** quando e como a exceção deixa de existir.
4. **Como o bridge impõe isso:** o listener HTTP só sobe com `FLOW_BRIDGE_PERMITIR_HTTP=1` **e** com o arquivo `docs/excecao-http.md` presente; sobe com um aviso em log a cada inicialização e com a lista fixa de rotas de telemetria (nada de login ou comandos). **Nunca** rebaixa o trecho bridge → servidor: ele continua HTTPS.
5. **Um teste** (E5): sem a variável e sem o arquivo, o bridge não abre nenhum listener HTTP. Mais nenhum teste para isto.

Resposta curta para o dono do projeto: HTTP só adiciona risco e documentação a escrever. A recomendação é **não usar HTTP**: ESP32 com WiFi usa HTTPS, o resto usa serial/USB.

### 3.2 Servidor ou túnel externo (Cloudflare): útil? Não agora

Avaliado e **fora do escopo**:

- **O que resolveria:** alcançar o servidor de fora da rede local (celular em 4G, demonstração remota), sem abrir porta no roteador, e com certificado público (o Android e o navegador confiam sem CA própria).
- **Por que não ajuda agora:** o servidor roda só para testes na rede local; a CA própria já resolve a confiança; um túnel exige conta, e um domínio para algo estável (o túnel rápido sem conta troca de endereço a cada subida); e é mais uma peça para configurar e explicar.
- **Custos de segurança se um dia entrar:** o TLS termina no provedor, que passa a ver o conteúdo em claro por trás do HTTPS. O que protegeria localização e confirmações dele é o **envelope AES-GCM**, hoje com **chave fixa no repositório** (D1): nesse cenário a chave por dispositivo deixa de ser opcional. Além disso, o stream SSE atravessa o túnel com limite de ociosidade (os comentários de keepalive já existentes cobrem).
- **Como ficaria, se pedirem:** `cloudflared` no computador do servidor apontando para `https://127.0.0.1:5000`, sem mudar o servidor; o app e o bridge só trocam o endereço base. Nenhum passo deste roadmap precisa mudar para deixar isso possível.

---

## 4. Mudanças no SensorServer exigidas por este roadmap

Todas pertencem ao roadmap do servidor; aqui só se registra a dependência. Quem implementa os passos deste roadmap **não** refaz o que o servidor entrega.

| Onde | Mudança | Entregue por | Libera |
| --- | --- | --- | --- |
| Contrato de localização (`schemas/`, `docs/schemas.md`, validação, aviso de rejeição, teste e nota de dado sensível em `docs/arquitetura.md`) | Bloco `localizacao` opcional (D10), validado só no servidor; bloco inválido é rejeitado com aviso no terminal e contador no `/health` | Passo S5 | E3 |
| Contas `dispositivo` | Passam a ter lista de `device_ids`; a CLI pede `--device-id`; login com `deviceId` fora da lista leva `403`; `/dados` grava o `device_id` do token | Passo S2 | E4 e E5 |
| CA própria e `--nome bridge` no script de certificado | Substitui o certificado único | Passo S1 | E1 e E4 |

---

## 5. Passos (em ordem; cada um termina com os testes do módulo verdes)

### Passo E0 — Escopo e decisões

- [ ] Lista curta confirmada
- [ ] Decisões D1 a D10 respondidas (ou adotada a recomendação)

Fora desta lista, nada entra: confiança na CA e cliente HTTP único no app; notificações; GPS; bridge desacoplado com API e renomeado para `Bridge/`; N dispositivos simples para 1 bridge (Wokwi, placas reais, software); documentação e teste de sistema.

### Passo E1 — App: confiança na CA e cliente HTTP único

- [ ] `flow_cert.pem` do app passa a ser a CA (arquivo gerado pelo script do servidor)
- [ ] `network_security_config.xml` confia só nessa CA; tráfego em claro continua desligado
- [ ] Um único `OkHttpClient` (`FlowHttp`), com variantes por `newBuilder()`
- [ ] `AuthClient`, `PushClient` e `MainActivity` usam o cliente único
- [ ] `503` no refresh não desloga (pendência registrada)
- [ ] Testes do app ajustados
- [ ] `docs/arquitetura.md` e `INSTRUCOES.md` atualizados
- [ ] Compilação e `gradlew testDebugUnitTest` em 100% (confirmado por você)
- [ ] Commit sugerido

1. **Confiança.** Depois do passo da CA no servidor, `res/raw/flow_cert.pem` é a **CA** (o script a copia). Conferir `network_security_config.xml`: `base-config` sem tráfego em claro, `trust-anchors` com **só** `@raw/flow_cert`, **sem** `system` nem `user`. Nada de `TrustManager` próprio nem de `hostnameVerifier` permissivo: a verificação de nome continua ligada.
2. **Cliente único.** Novo objeto `FlowHttp` (arquivo próprio) que cria **um** `OkHttpClient` base com: o interceptor de autorização (hoje em `AuthClient.interceptor`), o autenticador de 401 com uma só repetição (hoje `X-Retry-Auth`) e os timeouts de chamada. As variantes saem por `FlowHttp.cliente.newBuilder()`: a do **SSE** com `readTimeout(0)` e sem `callTimeout`, mantendo pool de conexões e a configuração TLS do base.
3. **Migração dos três usos:** `AuthClient` (login e refresh), `PushClient` (SSE) e `MainActivity` (telemetria e eventos) deixam de construir o próprio `OkHttpClient`. O envelope AES (`CryptoUtils`) não muda (D1).
4. **Fechar a pendência do `503`.** Em `AuthClient.renovar`, quando o código HTTP for 500 ou mais, **devolver `false` sem chamar `sair()`** (a sessão é mantida e a renovação é tentada de novo depois). Só `401`, `403` e `400` encerram a sessão. Remover a nota correspondente de `docs/arquitetura.md` (pendências).
5. **Testes (JVM).** Um teste que confere a política de `renovar` (código 503 não encerra, 401 encerra) se for viável sem a rede, injetando o resultado da chamada; se exigir refatoração grande, deixar para o roteiro do passo E6. Nenhum outro teste novo.
6. **Pedidos a você:** `./gradlew assembleDebug` e `./gradlew testDebugUnitTest`.

### Passo E2 — Notificações no app

- [ ] Canais de notificação (alerta de queda e serviço)
- [ ] Permissão `POST_NOTIFICATIONS` pedida na hora e opcional
- [ ] Serviço em primeiro plano mantendo o stream SSE (D2, D3)
- [ ] Notificação de pedido de confirmação com a ação "Estou bem"
- [ ] A notificação some quando o episódio é encerrado ou o prazo expira
- [ ] Teste JVM do mapeamento mensagem → notificação
- [ ] `docs/arquitetura.md` (seção do app) e `INSTRUCOES.md` atualizados
- [ ] Compilação e `testDebugUnitTest` em 100%; roteiro de uso confirmado por você
- [ ] Commit sugerido

Hoje o alerta só aparece com o app aberto. O alvo é o idoso ser avisado com o app em segundo plano ou a tela apagada, sem mudar a regra de que **só o servidor fala com o dispositivo** (por isso sem FCM, D2).

1. **Permissões e manifesto.** `POST_NOTIFICATIONS` (Android 13 ou superior, pedida em tempo de execução, na primeira vez que o monitoramento começa, com uma frase explicando o motivo); `FOREGROUND_SERVICE` e `FOREGROUND_SERVICE_SPECIAL_USE` (D3, com a propriedade de justificativa). Sem a permissão de notificação, o app **continua funcionando** como hoje (alarme dentro da tela) e mostra um aviso discreto de que o aviso em segundo plano está desligado.
2. **Canais.** `alerta_queda` (importância alta, som e vibração, visível na tela de bloqueio) para o pedido de confirmação; `monitoramento` (importância baixa, silencioso) para a notificação persistente do serviço. Criados na subida do app.
3. **Serviço em primeiro plano.** Um `Service` próprio que **hospeda o `PushClient`** (o stream SSE, com `Last-Event-ID`) enquanto o monitoramento estiver ligado. A atividade passa a **ligar** e **desligar** o serviço, em vez de manter o `PushClient` sozinha. Reconexão e reenvio de `Last-Event-ID` ficam como hoje. A notificação persistente mostra o estado ("conectado" ou "reconectando") e tem a ação de parar o monitoramento.
4. **Notificação do pedido de confirmação.** Construída a partir da mensagem de push já validada (`MensagemPush.kt`): título e texto vêm do tipo da mensagem; o `timeoutMs` define o `setTimeoutAfter`. Toque abre a tela de confirmação do app. **Ação "Estou bem"** na própria notificação: um `PendingIntent` para o serviço, que envia o mesmo evento de resposta que o botão da tela envia hoje (`push.ack` e `confirmacao.resposta`, com o `messageId` e a identidade vinda do token), pelo cliente HTTP único. A ação **não tem caminho próprio**: usa o mesmo token, o mesmo `device_id` do login e as mesmas regras do servidor que o botão da tela (papel `idoso`, fonte `app`, `user_id` e `device_id` conferidos com o token; divergência é `403`). Token vencido segue o fluxo de sempre (`401`, refresh e uma repetição); falha do servidor não é tratada como confirmação, e a notificação continua até o prazo.
5. **Encerramento.** Ao chegar o push de encerramento do episódio, ou ao vencer o prazo, a notificação é cancelada e o alarme sonoro para.
6. **Bateria.** Documentar em `INSTRUCOES.md` que, em alguns aparelhos, é preciso tirar o app da otimização de bateria. O app **não** pede essa isenção sozinho.
7. **Teste (JVM).** Uma função pura `NotificacaoDoPush` (mensagem → título, texto, prazo, ação) com um teste parametrizado, ao lado dos testes de `MensagemPush`. O resto é conferido no passo E6.
8. **Pedidos a você:** `assembleDebug`, `testDebugUnitTest`, e instalar no aparelho ou emulador para o roteiro curto (permitir e negar a permissão; app em segundo plano; tela apagada).

### Passo E3 — GPS: permissão, coleta e envio

- [ ] Contrato no servidor entregue antes (passo S5 do roadmap do servidor)
- [ ] Permissão de localização pedida na hora, com explicação, e opcional (D4)
- [ ] Coleta pelo `LocationManager`, sem localização em segundo plano com o app fechado
- [ ] Bloco `localizacao` na telemetria (D10), montado pelo app, que **só remove valores absurdos**
- [ ] Interruptor no app para desligar o envio; indicação visível de que está enviando
- [ ] Teste mínimo do app (montador do bloco)
- [ ] `docs/arquitetura.md` (seção do app) e `INSTRUCOES.md` atualizados
- [ ] Compilação e testes em 100% (confirmado por você)
- [ ] Commit sugerido

A localização é **dado sensível**: mínimo necessário, com consentimento claro, cifrada em trânsito e sob retenção.

1. **Contrato (do servidor).** Definido e validado pelo passo S5: bloco `localizacao` opcional, com `latitude`, `longitude`, `precisao_m`, `instante_medicao` e `schemaVersion` próprio. O app **não** repete a validação do servidor: o servidor sempre valida, e o bloco inválido é rejeitado lá, com aviso no terminal da borda e contador no `/health`, sem derrubar o resto da telemetria.
2. **Permissões (app).** `ACCESS_FINE_LOCATION` e `ACCESS_COARSE_LOCATION` no manifesto. Pedidas em tempo de execução, **só quando o idoso liga** o envio, com um diálogo dizendo para que serve e que pode desligar a qualquer momento. Se negar (ou aceitar só a aproximada), o app funciona sem localização ou com a aproximada, e mostra o estado. **Sem** `ACCESS_BACKGROUND_LOCATION` (D4).
3. **Coleta.** Um módulo `Localizacao` com `LocationManager` (provedores `GPS` e `NETWORK`, o que estiver ligado), com atualizações **espaçadas** (por exemplo a cada 30 a 60 s e a partir de 25 m) enquanto o monitoramento estiver ligado. A última posição boa e sua idade ficam em memória. Se o serviço do passo E2 estiver ativo com o GPS ligado, declarar o tipo de serviço `location` (D3).
4. **Montagem do bloco (o que o app faz).** O montador apenas **descarta o que é absurdo**: latitude ou longitude fora de faixa ou não finitas, `precisao_m` negativa ou não finita, posição mais velha que um limite (por exemplo 2 minutos). Se sobrar algo inválido, o bloco **não é enviado**; o app não corrige valores nem tenta adivinhar. Nada além disso é validado no app.
5. **Envio.** A posição vai **dentro do lote de telemetria já existente** (mesmo cliente HTTP, mesmo envelope AES, mesmo token), com a frequência da coleta, não a de cada leitura do acelerômetro. Latitude e longitude **nunca** são impressas em log.
6. **Privacidade na interface.** Interruptor "Enviar localização" (desligado por padrão) e indicador visível quando estiver enviando. Desligar para a coleta e o envio imediatamente.
7. **Teste (JVM).** Um teste do montador do bloco: valores absurdos e posição velha levam à omissão do bloco. Nada de teste do GPS em si. O teste do contrato é do servidor (S5).
8. **Pedidos a você:** `assembleDebug` e `testDebugUnitTest`; depois o roteiro de permissões no aparelho.

### Passo E4 — Bridge: núcleo desacoplado do Wokwi, com API HTTPS

- [ ] Pasta renomeada para `Bridge/`; núcleo separado em módulos (sem serial nem Wokwi)
- [ ] API HTTPS local (D9), repassando o login do dispositivo (D6)
- [ ] Confiança na CA do projeto, verificação de nome mantida
- [ ] `bridge.py` antigo removido; `fake_firmware` e testes adaptados
- [ ] `docs/arquitetura.md` (seção 11.3) e `INSTRUCOES.md` atualizados
- [ ] `pytest` do bridge em 100% (confirmado por você)
- [ ] Commit sugerido

O bridge atual mistura três coisas: **falar com o servidor**, **traduzir** e **falar com a serial do Wokwi**. Este passo separa as duas primeiras da terceira e põe a API entre elas. Como mudança destrutiva é permitida, o arquivo antigo é **substituído**, sem versão de transição.

1. **Renomear** `WokwiBridge/` para `Bridge/` (e atualizar `.gitignore`, `pytest.ini`, `.env.example` e scripts que a citam), e criar os **módulos do núcleo**: `sessao.py` (login, refresh, envio cifrado, SSE do servidor, hoje `Sessao`), `traducao.py` (hoje `traduzir`, `_forma_invalida`, `_expirada`) e `api.py` (a API local). `bridge.py` vira só o ponto de entrada. Nenhum desses módulos importa `serial` nem sabe o que é RFC2217.
2. **API local (HTTPS, `127.0.0.1` por padrão, `FLOW_BRIDGE_HOST` e `FLOW_BRIDGE_PORT`, D9; nenhum listener HTTP, seção 3.1):**
   - `POST /v1/login`: o adaptador entrega o `login` que o dispositivo mandou (`identificador`, `segredo`, `deviceId`, `fonte`); o bridge o **repassa** ao `/auth/login` do servidor (cifrado, traduzindo `deviceId` para `device_id`) e guarda os tokens da sessão em memória. Erro do servidor volta como está (`401`, `403`, `429`, `503`); o bridge não o interpreta e **descarta o segredo** depois de repassá-lo. Aceito o login, devolve ao adaptador o **token de sessão local** (D9), que as demais rotas exigem.
   - `POST /v1/eventos`: o adaptador envia a linha ou o evento bruto do firmware (JSON); o bridge confere a forma, carimba `user_id` e `source` (D8) e encaminha ao servidor (`/dados` ou `/eventos`), cifrado, com o token da sessão. Sem o token de sessão local, `401`; a renovação (`/auth/refresh`) é do bridge. Se o refresh falhar, o bridge responde `401` com o código `relogin` e o dispositivo manda a linha `login` de novo (o bridge não guarda o segredo para refazê-lo).
   - `GET /v1/comandos`: stream SSE com os comandos já **traduzidos** para o formato serial do firmware; o adaptador só os escreve na serial. Reaproveita a regra de deduplicação (`vistas`) e de expiração que existe hoje.
   - `GET /v1/estado`: saúde da sessão (logada, conectada ao push, últimos erros); sem dados pessoais.
   - Erros padronizados (`401` sem token, `400` evento inválido, `502` servidor indisponível).
3. **TLS da API.** O bridge serve HTTPS com um certificado emitido pela **CA do projeto** (`gerar_certificado.py --nome bridge`, nome `127.0.0.1` e `localhost`, feito no servidor) e `FLOW_BRIDGE_API_CERT`/`FLOW_BRIDGE_API_KEY`. O adaptador confia na CA.
4. **Confiança no servidor.** `FLOW_TLS_CERT` do bridge passa a se chamar `FLOW_TLS_CA` e aponta `certs/ca.crt`; a chamada ao servidor usa `verify=<CA>` (nunca `False`). O endereço de `FLOW_SERVIDOR` precisa estar nos SAN do certificado do servidor.
5. **Sem transição.** O `bridge.py` antigo, com a serial dentro, é removido. A leitura da serial passa a existir só como adaptador (passo E5); até lá, o `fake_firmware.py` chama a API para os testes manuais.
6. **Testes.** Os de `test_bridge.py` que cobrem tradução, forma inválida e SSE passam a apontar para os módulos novos (mesmos casos). Acrescentar **no máximo** dois: evento sem token de sessão local é recusado (`401`) e o login é repassado ao servidor sem o bridge guardar o segredo.
7. **Pedidos a você:** `pytest` em `Bridge/`; depois, com `fake_firmware.py`, a queda de ponta a ponta (como o cenário B do roteiro antigo).

### Passo E5 — N dispositivos simples para 1 bridge; o Wokwi e as placas reais como adaptadores

- [ ] Sessão por dispositivo criada pelo login que o dispositivo manda e o bridge repassa (D6, D7)
- [ ] Estado isolado por simulação (sessão, deduplicação, expiração, SSE)
- [ ] Limite configurável de simulações
- [ ] Adaptador serial (Wokwi e placas reais) como processo próprio, uma serial por dispositivo
- [ ] Adaptador de simulação em software
- [ ] `sketch/`: porta e identificador configuráveis por simulação
- [ ] Teste de isolamento entre duas simulações
- [ ] Dispositivo com WiFi (se houver) usando HTTPS com a CA embutida; nenhuma verificação desligada no firmware
- [ ] Nenhum listener HTTP por padrão; exceção HTTP só com `docs/excecao-http.md` completo (seção 3.1) ou inexistente
- [ ] `docs/arquitetura.md` (seções 11 e 13), `INSTRUCOES.md`, `README.md` e `.gitignore` descrevendo só o estado final, sem citar este plano
- [ ] `pytest` em 100% (confirmado por você)
- [ ] Commit sugerido

1. **Modelo.** Um **dispositivo** (uma simulação Wokwi, uma placa real ou um simulador em software) tem: `device_id` e a própria `Sessao` (tokens em memória, vindos do login que ele mandou; D6/D7), fila de comandos, deduplicação e prazo de expiração. Dois estados nunca são compartilhados entre simulações.
2. **Sessão.** Não há "registro" separado: a sessão do dispositivo nasce quando o `login` dele é repassado (`POST /v1/login`) e o servidor o aceita. `DELETE /v1/dispositivos/{device_id}` encerra a sessão e o SSE; `GET /v1/dispositivos` lista os `device_id` e o estado (sem tokens nem segredos). *(Via alternativa de D6: `PUT /v1/simulacoes/{id}` com conta e senha, protegido por token da API.)*
3. **Rotas por dispositivo.** As rotas do passo E4 passam a ser `/v1/dispositivos/{device_id}/eventos`, `/comandos` e `/estado`. Sem login aceito pelo servidor, o dispositivo não existe no bridge. Todas exigem o token de sessão local daquele `device_id`; o token de outro dispositivo leva `403`.
4. **Recursos.** Uma thread (ou tarefa) de SSE por simulação; um teto `FLOW_BRIDGE_MAX_SIMULACOES` (padrão pequeno, por exemplo 8) para o login recusar além disso (`429`). Reconexão independente: uma simulação cair não derruba as outras.
5. **Adaptador serial** (processo próprio, ex.: `python -m adaptadores.serial --dispositivo sim1 --porta rfc2217://localhost:4000`): lê a serial, `POST` dos eventos, `GET` do stream de comandos e escreve na serial. A **mesma** porta serve o Wokwi (`rfc2217://...`) e uma placa real (`COM3`, `/dev/ttyUSB0`), porque a biblioteca de serial aceita as duas formas; por isso não há adaptador "só do Wokwi". O firmware real (Arduino, ESP32) precisa falar o mesmo protocolo de linhas do `sketch/` (documentar o formato em `docs/`). Credenciais lidas do **ambiente** do adaptador, nunca de argumento de linha de comando. Um processo por dispositivo.
6. **Adaptador em software** (o `fake_firmware.py` evolui para isso): gera eventos de uma pessoa simulada, para demonstrar N idosos sem N janelas de Wokwi. Permite o cenário de teste com duas simulações ao mesmo tempo.
7. **`sketch/` (o firmware guarda o segredo, D6).** O firmware passa a mandar uma linha `login` ao ligar (e de novo se o bridge pedir) com `identificador`, `segredo` e `deviceId`, lidos de um arquivo de segredos do projeto (por exemplo `segredos.h`, **fora do Git**, com um `segredos.h.example` versionado). O `DEVICE_ID` continua sendo a identidade do dispositivo (D8). Várias simulações Wokwi no mesmo computador precisam de **portas RFC2217 diferentes** (`wokwi.toml`, `rfc2217ServerPort`) e uma pasta de projeto cada. Documentar como duplicar o projeto para uma segunda simulação e a ressalva: a linha de login trafega em claro só no trecho **local** (serial ou USB), nunca na rede.
8. **Servidor (D7 e S2):** uma conta `dispositivo` por simulação, com a lista de `device_ids` (`python -m borda.auth criar-conta --id bridgeN --papel dispositivo --user-id N --fontes wokwi --device-id <DEVICE_ID do firmware>`). Login com `deviceId` fora da lista leva `403`.
9. **Teste.** **Um** teste de isolamento: dois dispositivos com login repassado; um recebe um comando de push; o outro **não** o recebe; um evento com o `deviceId` do outro é recusado pelo servidor (`403`); e o token de sessão local de um não abre as rotas do outro (`403`). Mais nenhum.
10. **Dispositivo com rede (só se existir um).** Um ESP32 com WiFi chama a API do bridge **direto**, por HTTPS, com a CA embutida no firmware (seção 3.1). Isso exige: o bridge escutando também na rede local (D9), o IP dele nos SAN do certificado emitido pela CA do projeto, e o firmware com o certificado da CA (não o do servidor) em `segredos.h`/`ca.h` fora do Git quando for o caso. Sem um dispositivo assim, este item não se aplica.
11. **Exceção HTTP.** Só se, e somente se, a seção 3.1 for cumprida por escrito; senão, o código do listener HTTP **nem é escrito**. Se for escrito: `docs/excecao-http.md`, a variável `FLOW_BRIDGE_PERMITIR_HTTP`, a lista de rotas e **um teste** de que, por padrão, não há listener HTTP.
12. **Pedidos a você:** `pytest` em `Bridge/` e o roteiro do passo E6 com dois dispositivos (e, se tiver uma placa real, com ela).

### Passo E6 — Teste de sistema (roteiro manual, rodado por você)

- [ ] Roteiro rodado com tudo no ar (banco, borda, análise, bridge com 2 dispositivos e app no aparelho)
- [ ] Cenários A a H confirmados por você
- [ ] Checklist curta (seção 6) marcada a partir dos resultados
- [ ] Commit sugerido (só se o roteiro levar a alguma correção)

Não é automatizado e não entra nas suítes (regra 3). Quem implementa não o executa (regra 2): pede a você cada passo e espera. Pré-requisito: servidor com a CA no ar (roadmap do servidor), contas `idoso1`, `bridge1` e `bridge2` criadas, com `--device-id` nas de `dispositivo` (`bridge1` com o mesmo `--user-id` de `idoso1`; `bridge2` com outro).

| Cenário | O que fazer | Resultado esperado |
| --- | --- | --- |
| **A. Confiança e HTTPS** | no app: login normal; depois trocar o certificado do servidor (`gerar_certificado.py --forcar`) e reiniciar a borda; no bridge, apontar `FLOW_SERVIDOR` para um endereço fora dos SAN | o app e o bridge seguem conectando após a renovação sem recompilar; o endereço fora dos SAN é recusado (falha de verificação do certificado); nenhuma tela ou log aceita "continuar mesmo assim" |
| **B. Cliente único e refresh** | com o app logado, parar o banco (`docker compose stop db`) e esperar o access token expirar; religar o banco | o app **não** desloga; a renovação volta a funcionar quando o banco volta |
| **C. Notificações** | monitoramento ligado; app em segundo plano e depois tela apagada; disparar uma queda (`simular_queda.py`); tocar "Estou bem" na notificação | a notificação aparece com som; a ação responde o episódio (fica `CONFIRMADO` no banco, com a identidade da conta `idoso1`, igual ao botão da tela); a notificação some. Sem a permissão de notificação, o alarme dentro do app segue funcionando e há o aviso discreto |
| **D. GPS** | negar a permissão; depois permitir só a aproximada; depois a precisa; ligar e desligar o interruptor; conferir `leituras` (`payload->'localizacao'`) | negada: app funciona, nada enviado; aproximada e precisa: bloco enviado com a precisão correspondente; interruptor desligado: o envio para na hora; nenhuma latitude ou longitude em logs do app, do bridge ou da borda |
| **E. Dois dispositivos no bridge** | subir o bridge; ligar `sim1` (segredo da conta `bridge1`) e `sim2` (segredo da conta `bridge2`), cada um com o seu adaptador (Wokwi, placa ou software); disparar a queda só em `sim1` | entre os simuladores, só `sim1` recebe o pedido de confirmação e responde (o app de `idoso1`, se estiver ligado, também o recebe: `bridge1` e `idoso1` têm o mesmo `user_id`); `sim2` segue normal; os `device_id` e `user_id` nas leituras são os de cada conta; matar o adaptador de um não derruba o outro |
| **F. Segurança do bridge** | `curl` em `POST /v1/eventos` sem token de sessão local e com o token local de outro dispositivo; `curl http://127.0.0.1:<porta>` em texto claro; login com senha errada repassado pelo bridge; procurar o segredo em disco | `401` sem token e `403` com o de outro dispositivo; o texto claro falha; senha errada recusada **pelo servidor** (o bridge só devolve o erro) e **nada** de segredo fica em disco no bridge (conferir a pasta e o `git status`; o `segredos.h` do sketch está ignorado) |
| **G. Segredos fora do Git** | `git status` e `git check-ignore -v` nos `.env` do bridge e do app (`local.properties`) | nenhum segredo listado; `flow_cert.pem` (a CA, pública) conforme a regra do repositório |
| **H. Transporte dos dispositivos** | `curl http://<IP do bridge>:<porta>` e `ss -ltn` no computador do bridge; se houver ESP32 com WiFi, conectá-lo com a CA certa e depois com uma CA errada ou com o IP fora dos SAN | nenhuma porta HTTP aberta; o ESP32 conecta com a CA certa e **recusa** a errada e o IP fora dos SAN (sem `setInsecure`); se existir uma exceção HTTP, o `docs/excecao-http.md` está completo e o log mostra o aviso a cada subida |

---

## 6. Checklist curta

(Cada item só é marcado depois de confirmado por você. O roteiro do passo E6 produz as confirmações.)

- [ ] App, bridge e servidor falam **só HTTPS**, confiando **só na CA do projeto**, com verificação de nome ligada em todos; nada em texto claro, nem em loopback.
- [ ] O app usa **um** cliente HTTP; o refresh não desloga com o servidor ou o banco fora.
- [ ] O idoso recebe o pedido de confirmação por **notificação** com o app em segundo plano, e pode responder pela notificação; sem a permissão, o app continua funcionando.
- [ ] O GPS só é pedido quando o idoso liga o envio; funciona com negação e com permissão aproximada; o app só remove absurdos e o servidor valida e rejeita com aviso; vai cifrado em trânsito dentro da telemetria; não aparece em log.
- [ ] O bridge **não conhece o Wokwi**: o Wokwi é um adaptador que fala com a API do bridge.
- [ ] **N dispositivos simples : 1 bridge**, cada um com sessão, conta e `device_id` próprios; um não vê comando do outro; o segredo mora no firmware (fora do Git) e nunca em disco no bridge.
- [ ] O bridge **não autentica nem autoriza**: não tem contas nem regras de acesso; repassa o login ao servidor, descarta o segredo e só guarda tokens em memória.
- [ ] Autenticação (login e token), autorização (papel, fonte, escopo) e envelope AES-GCM continuam valendo em todas as rotas; a API do bridge só aceita chamadas com o token de sessão local emitido depois de o servidor aceitar o login.
- [ ] Entre dispositivo e API vale **HTTPS**; HTTP só existe como exceção com justificativa escrita completa (ou não existe, que é a recomendação).
- [ ] Não há segredo no Git.
- [ ] `docs/arquitetura.md`, `docs/schemas.md` e `INSTRUCOES.md` descrevem tudo isto, sem citar este plano.

---

## 7. Ordem de ganho x risco

| Passo | Ganho | Risco |
| --- | --- | --- |
| E1 CA e cliente único | Alto (renovar certificado sem recompilar; base para o resto) | Médio (código Kotlin sem compilar aqui; TLS) |
| E2 Notificações | Alto (o alerta chega com o app fechado) | Alto (serviço em primeiro plano, permissões e regras do Android 13 a 15) |
| E3 GPS | Médio (requisito de ubiquidade) | Médio (privacidade, permissões, contrato novo no servidor) |
| E4 Núcleo e API do bridge | Alto (desacopla o Wokwi) | Médio (refatoração de um arquivo único com testes existentes) |
| E5 N simulações | Alto (N : 1) | Médio (concorrência, isolamento, várias portas do Wokwi) |
| E6 Teste de sistema | Alto (prova do conjunto) | Baixo (só confere) |

---

## 8. O que fazer agora

1. Responder as decisões da seção 3 que quiser mudar (sem resposta, vale a recomendação). **D2/D3** (como a notificação chega com o app fechado), **D6/D7** (segredo no firmware, bridge só repassando, e uma conta por dispositivo) e **D4** (GPS sem localização em segundo plano) são as que mais pesam.
2. Esperar, no roadmap do servidor: o passo S1 (CA própria) antes do E1; o S5 (localização) antes do E3; o S1 e o S2 (contas com `device_ids`) antes do E4 e do E5. O E2 não depende do servidor. Até o E4 chegar, o bridge atual aponta `FLOW_TLS_CERT` para `ca.crt` e a conta dele ganha `--device-id` (só configuração).
3. Passo E1, depois E2 e E3, na ordem.
4. Passos E4 e E5 (bridge); E6 (teste de sistema) por último.

Ao fim de cada rodada, uma mensagem de commit de uma linha com prefixo cobrindo tudo o que foi alterado nela.