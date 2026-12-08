# Banco de dados (PostgreSQL + TimescaleDB)

Só a **borda** (Servidor 1) fala com o banco, por uma única interface (`flow_db/repo.py`, implementada em `flow_db/pg.py`; o `BancoFalso` em memória a imita para testes e para `FLOW_DB_FAKE=1`). A análise (Servidor 2) não tem banco nem credencial dele. **Dois papéis de banco:** o **administrativo** (`FLOW_DB_ADMIN_USER`/`FLOW_DB_ADMIN_PASSWORD`, o superusuário que o `docker-compose.yml` cria e dono do esquema), usado só pelo `docker compose`, por `python -m flow_db` (migração e status) e pelo backup; e o da **borda**, `flow_borda` (`FLOW_DB_USER`/`FLOW_DB_PASSWORD`), que só faz `SELECT`, `INSERT`, `UPDATE` e `DELETE` nas tabelas do app, sem DDL (em `schema_migrations` só lê, para conferir a versão na subida). `python -m flow_db migrar` aplica as migrações com o papel administrativo e **cria `flow_borda`** (ou atualiza a senha, se já existe) com os `GRANT` e o `ALTER DEFAULT PRIVILEGES` das tabelas futuras; a senha vem de `FLOW_DB_PASSWORD` e nunca é escrita em SQL versionado. As variáveis `FLOW_DB_ADMIN_*` do `.env` só entram no ambiente de `python -m flow_db`: a borda, o modo de desenvolvimento e a CLI de contas nunca as recebem. **A conexão é sempre TLS:** o PostgreSQL sobe com o certificado único do projeto (`certs/`) e a borda conecta com `sslmode=verify-full` (ou `verify-ca`, em `FLOW_DB_SSLMODE`), confiando só nesse certificado; o IP ou nome de `FLOW_DB_HOST` precisa estar nele. O banco é o PostgreSQL 17 na imagem `timescale/timescaledb:2.30.2-pg17` (versão **fixada**), e **só a tabela `leituras` é uma hypertable do TimescaleDB** (particionada pelo tempo, em `instante_ingestao`); todas as outras são tabelas comuns do PostgreSQL. Sobre ela o próprio banco mantém dois **resumos contínuos** (por hora e por dia), aplica **retenção em camadas** e **comprime** o dado bruto antigo (seções abaixo).

## Subir do zero (a partir de `SensorServer/`)

```
cp .env.example .env     # preencha FLOW_JWT_SECRET, FLOW_ANALISE_TOKEN, FLOW_DB_ADMIN_PASSWORD, FLOW_DB_PASSWORD
pip install -r requirements.txt
python scripts/gerar_certificado.py    # CA e certificados TLS (o container carrega o do banco ao subir)
docker compose up -d --wait
python -m flow_db migrar        # aplica as migrações pendentes e garante o papel flow_borda (idempotente, com trava)
python -m flow_db status        # versão aplicada x disponível
python -m borda                 # a borda; recusa subir se o banco faltar ou estiver defasado
python -m analise               # a análise, em outro terminal
# ou: scripts/preparar.sh e scripts/tudo.sh (ver INSTRUCOES.md)
```

Sem Docker, para desenvolver: `FLOW_DB_FAKE=1 python -m borda.server` (banco em memória; os dados somem ao parar).

**Certificado reemitido** (`python scripts/gerar_certificado.py --forcar`): `docker compose restart db`. O TLS não exige recriar o volume. O banco apresenta o certificado que a CA do projeto emitiu para ele (`certs/banco.crt` e `certs/banco.key`, os únicos arquivos de `certs/` que o container recebe; a chave da CA nunca é montada), e a borda o confere com `sslmode=verify-full`, confiando só em `certs/ca.crt`. Sem `banco.crt` e `banco.key` o container não sobe, e sem `ca.crt` a borda não conecta.

**Atualizar um banco que já existe:** `python -m flow_db migrar` aplica as migrações que faltam sem recriar o volume. As migrações `0003`/`0004` criam os resumos **vazios**, e a `0007` os **apaga e recria** (um agregado contínuo não ganha coluna nova): depois de migrar, rode `python -m flow_db semente camadas`, que atualiza os resumos do início do bruto que ainda existe até agora (nunca antes dele) e aplica a retenção. O que já não tem bruto (mais de 14 dias) não volta; a semente de demonstração, se usada, é refeita com `semente popular`. Nunca use `refresh_continuous_aggregate(..., NULL, NULL)` depois que a retenção rodou (ver a seção Resumos contínuos).

**Banco antigo:** a migração `0001_base.sql` cria a extensão `timescaledb` e converte `leituras` em hypertable, e isso exige a imagem do TimescaleDB. Um volume criado antes, com a imagem `postgres:17` simples (ou com o esquema anterior), não serve: recrie com `docker compose down -v` e suba de novo (`scripts/preparar.sh`). Os dados de teste não são migrados, **inclusive as contas**: depois do `down -v`, recrie-as (`python -m borda.auth criar-conta`, ver `INSTRUCOES.md`).

## Retenção

Os prazos são sempre **maiores que o atraso máximo tolerado** (a restauração da análise olha só os últimos 30 s de leituras e 1 h de episódios).

| Tabela | Prazo | Quem apaga |
|---|---|---|
| `leituras` | 14 dias | Política do TimescaleDB (`add_retention_policy`, migração `0002`), em segundo plano no banco. O apagamento é por pedaço (chunk) e só de pedaço inteiramente mais velho que o prazo. Os pedaços novos têm 1 dia (migração `0006`): uma leitura fica de 14 a 15 dias; os pedaços antigos, de 7 dias, valem até a retenção os apagar (14 a 21). |
| `resumo_hora`, `resumo_dia` | 90 dias | Política própria (`add_retention_policy`, migração `0005`, recriada na `0007`), também por pedaço (7 dias). **Os resumos sobrevivem ao apagamento do bruto**: é assim que há 90 dias de história com 14 dias de bruto. |
| `alertas`, `confirmacoes`, `comandos_push` | 90 dias | Um passo da **própria borda** (`passo_retencao`, thread `flow-retencao`), ao subir e a cada hora, com o papel `flow_borda` (que já tem `DELETE`). É o único trabalho de fundo novo. |
| `episodios` | 90 dias após a última atualização | O mesmo passo, **só os encerrados**: episódio aberto nunca é apagado. |

`estado_dispositivo`, `contas` e `sessoes` não entram: a primeira tem uma linha por dispositivo, as contas são cadastro e as sessões vencidas já são podadas a cada login. Os prazos das tabelas comuns ficam em `borda/const.py` (`RETENCAO_HISTORICO_DIAS`, `INTERVALO_RETENCAO_S`); o de `leituras`, na migração (para mudar, uma migração nova com `remove_retention_policy` e outro `add_retention_policy`). Banco fora do ar: o passo registra uma linha de log (com limite de repetição) e tenta de novo na hora seguinte. 
## Resumos contínuos, compressão e jobs

| Recurso | O que é | Migração |
|---|---|---|
| `resumo_hora` | Agregado contínuo de `leituras`: por hora, usuário e fonte, **contagem, soma, mínimo e máximo** de temperatura corporal, batimento, atividade e luz (colunas `temperatura_corporal_*`, `batimento_*`, `atividade_*`, `luz_*`). A média é `soma / contagem`, calculada na consulta. | `0003`, recriado na `0007` |
| `resumo_dia` | Agregado **sobre** o de hora: o mesmo, por dia de `America/Sao_Paulo` (origem fixa às 03:00 UTC). Soma das contagens e somas, menor dos mínimos, maior dos máximos. | `0004`, recriado na `0007` |
| Atualização | Um job por resumo (hora a cada 30 min, dia a cada 1 h), janela de **3 dias atrás até 1 hora atrás**. Roda como o dono do esquema; a borda não participa. | `0005`, recriada na `0007` |
| Retenção dos resumos | 90 dias, política própria. | `0005`, recriada na `0007` |
| Compressão de `leituras` | Pedaços inteiramente mais velhos que 3 dias, segmentados por `user_id, fonte` e ordenados por `instante_ingestao DESC`. Continua legível por consulta comum. | `0006` |
| Pedaço de 1 dia | Para os pedaços novos de `leituras`. Faz a compressão a partir de 3 dias e a retenção de 14 dias agirem com precisão de um dia. | `0006` |

**De onde vêm as métricas** (as funções SQL `temperatura_corporal_valida` e `atividade_valida`, da migração `0003`, e `batimento_valido` e `luz_valida`, da `0007`, extraem cada uma do `payload` e devolvem `NULL` para o que não vale; um campo com o tipo errado não derruba a atualização):

- Temperatura corporal: `temperaturaCorporalC` de `sinais.leitura` (wokwi), só de 30,0 a 43,0 °C, a faixa plausível da análise.
- Atividade (aceleração dinâmica, m/s²), **sempre separada por fonte**: no wokwi, o `value` de `imobilidade.leitura`, sem os sentinelas (`-1,0` e acima de 160); no app, `|acelerometro.magnitude − 9,81|`, na faixa 0 a 160, como a análise faz.
- Batimento (bpm): `batimentoBpm` de `sinais.leitura` (wokwi), só de 30 a 220, a faixa plausível da análise. O do ESP32 é **simulado** pelo firmware.
- Luz (lux, a partir de 0), **sempre separada por fonte**: no app, `leitura_ambiente.luminosidade`; no wokwi, `luminosidadeLux` de `sinais.leitura`. O celular e o ESP32 ficam em lugares diferentes: a linha do resumo é por fonte e as duas nunca se misturam.
- Nenhuma métrica lê o bloco `localizacao`. Faixas e gravidade repetem as de `analise/const.py`; um teste unitário avisa se divergirem.

**Como as camadas se relacionam (o ponto mais fácil de quebrar):**

- O resumo é atualizado **só dentro da janela de 3 dias**, e essa janela é **menor** que os 14 dias do bruto. Atualizar uma região em que o bruto já foi apagado faz o resumo daquela região sumir. Por isso: **nunca** `refresh_continuous_aggregate(..., NULL, NULL)` depois que a retenção rodou, e a janela da política nunca passa dos 14 dias. Um teste unitário confere a relação entre os números das migrações `0002`, `0005`, `0006` e `0007`.
- O prazo da compressão (3 dias) também fica abaixo dos 14 dias.
- Os pedaços internos dos resumos foram fixados em 7 dias (o padrão seria 70), senão a retenção de 90 dias deixaria o resumo viver até cerca de 160 dias.
- Os resumos não têm leitura em tempo real (`materialized_only`): a consulta devolve só o que já foi materializado. O resumo por hora tem defasagem de até cerca de 1 h 30; o **dia em curso só aparece no resumo por dia depois que termina** (visto no teste manual: a atualização só materializa dia inteiro, e a política usa a mesma regra de janela), então a série do dia de hoje, quando precisar, sai do resumo por hora. A rota de resumo do cuidador (`docs/schemas.md`, seção 12) lê esses resumos pelo `Repo` (`serie_agregada`: reagrupa o resumo por hora com `time_bucket` na meia-noite de `America/Sao_Paulo` para 6 e 12 horas, e lê o resumo por dia para 1 dia) e conta os alertas direto da tabela `alertas` (`contar_alertas`, também com `time_bucket`); por isso, nos períodos de 30 e 90 dias, o dia em curso vem vazio até terminar.

**Permissões:** `flow_borda` **só lê** os resumos. Os privilégios padrão dariam escrita em tudo, então `garantir_papel_borda` (a cada `python -m flow_db migrar`) tira `INSERT`, `UPDATE` e `DELETE` das duas views e das tabelas internas onde o TimescaleDB guarda o resultado. Os jobs de política pertencem ao papel administrativo. A borda continua sem DDL.

**Remover os dados de um usuário** (por exemplo, uma demonstração) exige apagar também dos resumos: atualizar o resumo por janela não resolve, porque ele é por tempo, não por usuário. O jeito que funciona é apagar do bruto e das tabelas internas dos resumos, com o papel administrativo, sem atualização completa depois (ou usar um banco separado e apagá-lo inteiro).

## Tabelas

| Tabela | Conteúdo |
|---|---|
| `leituras` | **Hypertable** (por `instante_ingestao`). Uma linha por leitura aceita (fonte, `conta_id` do token, `payload` em jsonb). A chave primária é `(id, instante_ingestao)`: o TimescaleDB exige a coluna de tempo em toda chave única. |
| `alertas` | Alertas das regras (luz inadequada do celular, imobilidade, temperatura corporal alta, batimento alto ou baixo, ambiente escuro e luz acesa de madrugada no ESP32). A coluna `tipo` vai sem o prefixo `alerta_`. |
| `confirmacoes` | Registros do ciclo de confirmação (`episodio.aberto`, `push.ack`, `confirmacao.resposta`, `episodio.encerrado`). |
| `episodios` | Um episódio de queda por linha, com o estado e o motivo do encerramento. |
| `comandos_push` | **Histórico** das mensagens de push (`message_id` único) e o **elo** entre a resposta do dispositivo e o episódio: é daqui que a restauração tira os `messageId` de cada episódio ao reiniciar. Não há tabela de entregas: o rastro da entrega é um log estruturado, e o `push.ack` do idoso já fica em `confirmacoes`. |
| `estado_dispositivo` | Resumo da imobilidade por dispositivo (`GET /estado/<device_id>`), gravado só quando muda. |
| `contas` | Contas de login (`id`, `papel`, `user_ids`, `fontes`, hash scrypt da senha, `criada_em`). Criadas pela CLI `python -m borda.auth criar-conta`, que exige o banco no ar. |
| `sessoes` | Refresh tokens em uso (só o hash do token, a conta, a fonte, o `device_id` e `expira_em`). Uso único: `DELETE ... RETURNING`. Sem chave estrangeira para `contas`: remover a conta faz o refresh recusar. As vencidas são podadas a cada login ou refresh. |

Quem grava é sempre a borda: as leituras em lote (uma só thread) e, numa transação, as decisões da análise (`borda/efeitos.py`). Se o banco cai, as leituras ficam numa fila limitada em memória (`MAX_FILA_LEITURAS`) e nenhuma decisão é aplicada nem push enviado até ele voltar. Contas e sessões também estão no banco (tabelas comuns): não há arquivo de dados em disco. Com o banco fora, só login e refresh falham (`503`); o access token é conferido sem banco e quem já está logado segue enviando.

## Testes

- `pytest` — padrão. Usa o banco falso em memória; não precisa de Docker. O contrato do `Repo` (`tests/_contrato_repo.py`) roda aqui.
- `pytest -m banco` — o mesmo contrato contra o PostgreSQL real, num banco descartável `flow_teste` (recriado a cada sessão), por TLS (os casos do resumo materializam os resumos antes de cada consulta, com o papel administrativo, que é quem os atualiza; o `Repo` lê como `flow_borda`), e `tests/banco/test_timescaledb.py`: resumos iguais ao cálculo direto sobre o bruto (incluindo sentinelas e valores fora da faixa), resumo que permanece depois que o bruto some, chunk comprimido legível com o mesmo resultado, jobs de política presentes e `flow_borda` que lê os resumos mas não faz DDL nem escreve neles. Exige o container no ar, `FLOW_DB_ADMIN_PASSWORD` e `FLOW_DB_PASSWORD` no `.env` (o administrativo cria o banco, migra e limpa as tabelas; o `Repo` roda como `flow_borda`, sem DDL) e a CA e os certificados gerados (`certs/`).

## Backup e restauração (a partir de `SensorServer/`, com o container `flow-db` no ar)

Os dois usam o papel **administrativo** (`FLOW_DB_ADMIN_USER`, padrão `flow`) e rodam sem agendamento, quando você quiser.

```bash
scripts/backup.sh              # backup em backups/flow_<data>.dump (no Windows: scripts\backup.ps1)
scripts/backup.sh --testar     # idem e, em seguida, restaura num banco descartável, compara as contagens e o apaga
                               # (no Windows: scripts\backup.ps1 -Testar). Pare a borda antes, para a comparação ser exata.
```

`backups/` está no `.gitignore`: o dump tem dados pessoais. Passo a passo manual (o que o script faz):

Backup (formato customizado, só o banco `flow`):

```bash
docker compose exec -T db pg_dump -U flow -Fc flow > backup_flow.dump
```

Restauração em um banco **novo** (serve também de teste: não toca no `flow`). Com TimescaleDB, a restauração fica entre `timescaledb_pre_restore()` e `timescaledb_post_restore()`:

```bash
docker compose exec -T db psql -U flow -d postgres -c "CREATE DATABASE flow_restaurado"
docker compose exec -T db psql -U flow -d flow_restaurado -c "SELECT timescaledb_pre_restore()"
docker compose exec -T db pg_restore -U flow -d flow_restaurado --no-owner < backup_flow.dump
docker compose exec -T db psql -U flow -d flow_restaurado -c "SELECT timescaledb_post_restore()"
```

Conferência: as contagens de `leituras`, `alertas`, `episodios` e a última linha de `schema_migrations` em `flow_restaurado` devem ser iguais às de `flow` na hora do backup. Para descartar: `DROP DATABASE flow_restaurado WITH (FORCE)`. Registre a data do primeiro `--testar` bem-sucedido.

**O papel da borda não faz DDL** (conferência negativa, com a credencial da borda, entre processos reais; a senha é a de `FLOW_DB_PASSWORD`). Os dois comandos devem ser **recusados** (`permission denied`):

```bash
docker compose exec -T -e PGPASSWORD="<FLOW_DB_PASSWORD>" db psql -h 127.0.0.1 -U flow_borda -d flow -c "CREATE TABLE teste_ddl (i int)"
docker compose exec -T -e PGPASSWORD="<FLOW_DB_PASSWORD>" db psql -h 127.0.0.1 -U flow_borda -d flow -c "DROP TABLE alertas"
```

## Verificações com o sistema em uso (SQL, via `docker compose exec -T db psql -U flow -d flow`)

```sql
-- conexões da aplicação
SELECT application_name, state, count(*) FROM pg_stat_activity WHERE datname = 'flow' GROUP BY 1, 2;

-- retenção de `leituras` ativa (14 dias; deve listar um job policy_retention)
SELECT job_id, proc_name, schedule_interval, config FROM timescaledb_information.jobs WHERE proc_name = 'policy_retention';

-- jobs de atualização, retenção e compressão (devem aparecer 6: 2 de atualização, 3 de retenção, 1 de compressão)
SELECT job_id, proc_name, hypertable_name, schedule_interval, config FROM timescaledb_information.jobs WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL ORDER BY job_id;

-- resumos contínuos e o que já foi materializado
SELECT view_name, materialized_only FROM timescaledb_information.continuous_aggregates;
SELECT dia, user_id, fonte, temperatura_corporal_contagem, temperatura_corporal_soma / NULLIF(temperatura_corporal_contagem, 0) AS temperatura_corporal_media FROM resumo_dia ORDER BY dia DESC LIMIT 10;

-- compressão: tamanho antes e depois (rode antes e depois de `SELECT compress_chunk(c) FROM show_chunks('leituras', older_than => INTERVAL '3 days') c`)
SELECT pg_size_pretty(before_compression_total_bytes) AS antes, pg_size_pretty(after_compression_total_bytes) AS depois FROM hypertable_compression_stats('leituras');

-- hypertables (a de `leituras` e as internas dos resumos) e seus pedaços (chunks)
SELECT hypertable_name, num_chunks, compression_enabled FROM timescaledb_information.hypertables;
SELECT chunk_name, range_start, range_end, is_compressed FROM timescaledb_information.chunks WHERE hypertable_name = 'leituras' ORDER BY range_start;

-- contas cadastradas (o hash da senha nao e listado)
SELECT id, papel, user_ids, fontes FROM contas;

-- tamanho em disco (para `leituras`, hypertable_size soma todos os chunks; pg_total_relation_size só veria a tabela-mãe)
SELECT pg_size_pretty(hypertable_size('leituras')) AS leituras;
SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) FROM pg_class
 WHERE relname IN ('alertas', 'confirmacoes', 'episodios', 'comandos_push', 'estado_dispositivo');
SELECT pg_size_pretty(pg_database_size(current_database()));

-- conexões da aplicação cifradas (ssl = t)
SELECT a.application_name, s.ssl, s.version FROM pg_stat_ssl s JOIN pg_stat_activity a USING (pid) WHERE a.application_name = 'flow';

-- leituras mais recentes
SELECT id, instante_ingestao, user_id, fonte FROM leituras ORDER BY id DESC LIMIT 10;
```

## Roteiro de demonstração (SQL)

Seis consultas curtas mostram o banco trabalhando, na ordem em que se explica: o bruto fatiado em pedaços, as tarefas do próprio banco, os resumos, a compressão, as camadas de retenção e a série lida do resumo comparada com o cálculo sobre o bruto. Rodam em menos de um segundo num banco com a semente e podem ser repetidas por quem quiser (`docker compose exec db psql -U flow -d flow`, papel administrativo). Os horários saem em UTC; o dia dos resumos começa às 03:00 UTC, a meia-noite de Brasília.

**Preparo.** Os dados de demonstração são **sintéticos** (`python -m flow_db semente popular --user-id 9 --device-id-wokwi <ID do firmware> --device-id-app <ID do celular> --aplicar-retencao`; para desfazer, `semente limpar --user-id 9`). Sem a retenção aplicada o bruto ainda teria cerca de 83 dias e o passo 5 não mostraria as camadas; se a semente já estava carregada sem ela, `semente camadas` a aplica. Depois, no `psql`, o preparo abaixo roda o job de compressão agora (ele roda sozinho a cada 12 h) e cria, **só nesta sessão**, uma função que mede uma consulta pelo plano de execução e as views usadas no passo 6. O `9` é o `user_id` da pessoa de demonstração (o mesmo do exemplo do `INSTRUCOES.md`, seção 1.5); troque se usar outro.

```sql
-- ---- preparo da sessao (rodar uma vez, antes dos passos) ----
-- Pre-condicao: `python -m flow_db semente popular ... --aplicar-retencao` (ou `semente camadas`) ja rodou. Sem a retencao o
-- bruto ainda teria ~83 dias e o passo 5 nao mostraria as camadas.
DO $$ BEGIN
    IF (SELECT min(instante_ingestao) FROM leituras) < now() - interval '16 days' THEN
        RAISE EXCEPTION 'o bruto ainda tem mais de 16 dias: rode "python -m flow_db semente camadas" antes';
    END IF;
END $$;

-- O job de compressao roda sozinho a cada 12 h; aqui ele roda agora, para os pedacos com mais de 3 dias ja estarem comprimidos.
SELECT job_id AS job_compressao FROM timescaledb_information.jobs
WHERE proc_name = 'policy_compression' AND hypertable_name = 'leituras' \gset
CALL run_job(:job_compressao);

-- Mede uma consulta pelo plano de execucao do proprio PostgreSQL (EXPLAIN ANALYZE) e devolve o tempo de execucao.
-- Roda uma vez para aquecer o cache e mede a segunda. Existe so nesta sessao (pg_temp).
CREATE FUNCTION pg_temp.medir(consulta text) RETURNS TABLE (tempo_ms numeric) LANGUAGE plpgsql AS $f$
DECLARE plano jsonb; texto text;
BEGIN
    EXECUTE consulta;
    EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || consulta INTO texto;
    plano := texto::jsonb;
    tempo_ms := round((plano -> 0 ->> 'Execution Time')::numeric, 2);
    RETURN NEXT;
END $f$;

-- Janela (dos ~10 aos ~1 dia atras, em faixas INTEIRAS de 12 h): onde o bruto e o resumo existem ao mesmo tempo.
-- A origem 03:00 UTC e a dos resumos (meia-noite de Brasilia).
CREATE TEMP VIEW janela AS
SELECT time_bucket('12 hours', now() - interval '10 days', origin => '2000-01-01 03:00:00+00') AS ini,
       time_bucket('12 hours', now() - interval '1 day',   origin => '2000-01-01 03:00:00+00') AS fim;

-- A mesma serie (atividade do app, 12 em 12 horas) lida do resumo por hora e calculada sobre o bruto.
CREATE TEMP VIEW serie_do_resumo AS
SELECT time_bucket('12 hours', hora, origin => '2000-01-01 03:00:00+00') AS bucket, fonte,
       sum(atividade_contagem)::bigint AS leituras_validas,
       round((sum(atividade_soma) / nullif(sum(atividade_contagem), 0))::numeric, 2) AS atividade_media,
       round(max(atividade_maxima)::numeric, 2) AS atividade_maxima
FROM resumo_hora, janela
WHERE user_id = 9 AND fonte = 'app' AND hora >= ini AND hora < fim
GROUP BY 1, 2;

CREATE TEMP VIEW serie_do_bruto AS
SELECT time_bucket('12 hours', instante_ingestao, origin => '2000-01-01 03:00:00+00') AS bucket, fonte,
       count(atividade_valida(fonte, tipo_evento, payload))::bigint AS leituras_validas,
       round(avg(atividade_valida(fonte, tipo_evento, payload))::numeric, 2) AS atividade_media,
       round(max(atividade_valida(fonte, tipo_evento, payload))::numeric, 2) AS atividade_maxima
FROM leituras, janela
WHERE user_id = 9 AND fonte = 'app'
  AND tipo_evento IN ('sinais.leitura', 'imobilidade.leitura', 'telemetria', 'leitura_ambiente')
  AND instante_ingestao >= ini AND instante_ingestao < fim
GROUP BY 1, 2;
```

**1. O bruto é fatiado no tempo.** Um pedaço (chunk) por dia; só os últimos ~15 dias existem, e os com mais de 3 dias já estão comprimidos.

```sql
SELECT range_start::date AS de, range_end::date AS ate, is_compressed AS comprimido
FROM timescaledb_information.chunks
WHERE hypertable_name = 'leituras'
ORDER BY range_start;
```

**2. O próprio banco faz a manutenção.** Retenção, atualização dos resumos e compressão são tarefas agendadas do TimescaleDB, sem código da aplicação.

```sql
SELECT CASE proc_name WHEN 'policy_retention' THEN 'retencao'
                      WHEN 'policy_compression' THEN 'compressao'
                      ELSE 'atualizacao do resumo' END AS tarefa,
       hypertable_name AS alvo,
       schedule_interval AS roda_a_cada,
       coalesce(config ->> 'drop_after', config ->> 'compress_after',
                (config ->> 'start_offset') || ' ate ' || (config ->> 'end_offset') || ' atras') AS prazo
FROM timescaledb_information.jobs
WHERE hypertable_name IS NOT NULL
ORDER BY job_id;
```

**3. Resumos por hora e por dia.** O por dia lê o por hora.

```sql
SELECT c.view_name AS resumo,
       coalesce(p.view_name, 'leituras') AS le_de,
       (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I', c.view_name), false, true, '')))[1]::text::int AS linhas
FROM timescaledb_information.continuous_aggregates c
LEFT JOIN timescaledb_information.continuous_aggregates p ON p.materialization_hypertable_name = c.hypertable_name
ORDER BY c.view_name DESC;
```

**4. Tamanho antes e depois da compressão.** Soma só dos pedaços que já estão comprimidos (tabela, índices e TOAST); é o número medido no banco em que se roda, sem estimativa.

```sql
SELECT total_chunks AS pedacos,
       number_compressed_chunks AS comprimidos,
       pg_size_pretty(before_compression_total_bytes) AS antes,
       pg_size_pretty(after_compression_total_bytes) AS depois
FROM hypertable_compression_stats('leituras');
```

**5. Retenção em camadas.** O bruto mais antigo tem cerca de 14 dias; o resumo por dia mais antigo da pessoa tem o tamanho da semente (cerca de 83 dias; a retenção dos resumos é de 90). O bruto expira, o resumo fica.

```sql
SELECT 'bruto (leituras)' AS camada, date_trunc('minute', min(instante_ingestao)) AS mais_antigo,
       floor(extract(epoch FROM now() - min(instante_ingestao)) / 86400)::int AS dias_atras
FROM leituras WHERE user_id = 9
UNION ALL
SELECT 'resumo por dia', min(dia), floor(extract(epoch FROM now() - min(dia)) / 86400)::int
FROM resumo_dia WHERE user_id = 9;
```

**6. A série vem do resumo, com o mesmo resultado do bruto.** A janela vai de cerca de 10 a cerca de 1 dia atrás, em faixas inteiras de 12 h: é onde o bruto e o resumo existem ao mesmo tempo. (a) a série lida do resumo por hora com `time_bucket`; (b) quantas linhas diferem da mesma conta feita sobre o bruto (esperado: 0); (c) quantas linhas cada caminho lê na janela e o tempo de execução do plano (`EXPLAIN ANALYZE`, segunda execução).

```sql
SELECT * FROM serie_do_resumo ORDER BY bucket DESC LIMIT 8;

SELECT (SELECT count(*) FROM (SELECT * FROM serie_do_resumo EXCEPT SELECT * FROM serie_do_bruto) a)
     + (SELECT count(*) FROM (SELECT * FROM serie_do_bruto EXCEPT SELECT * FROM serie_do_resumo) b) AS linhas_diferentes,
       (SELECT count(*) FROM serie_do_resumo) AS pontos_do_resumo,
       (SELECT count(*) FROM serie_do_bruto) AS pontos_do_bruto;

SELECT 'resumo por hora' AS origem,
       (SELECT count(*) FROM resumo_hora, janela WHERE user_id = 9 AND fonte = 'app' AND hora >= ini AND hora < fim) AS linhas_de_origem,
       m.tempo_ms
FROM pg_temp.medir('SELECT * FROM serie_do_resumo') m
UNION ALL
SELECT 'bruto (leituras)',
       (SELECT count(*) FROM leituras, janela WHERE user_id = 9 AND fonte = 'app'
          AND tipo_evento IN ('sinais.leitura', 'imobilidade.leitura', 'telemetria', 'leitura_ambiente')
          AND instante_ingestao >= ini AND instante_ingestao < fim),
       m.tempo_ms
FROM pg_temp.medir('SELECT * FROM serie_do_bruto') m;
```

**O que foi medido.** Numa semente de ~83 dias (~38 mil leituras de uma pessoa), em PostgreSQL 16 com TimescaleDB 2.30.2: pedaços comprimidos de 13 MB para 1496 kB (o "antes" depende do histórico da tabela: num banco em que a semente tinha sido carregada duas vezes deu 24 MB, causa não verificada); no passo 6c, 216 linhas lidas no resumo contra 6480 no bruto, e cerca de 0,3 ms contra cerca de 20 ms (o bruto, com os pedaços antigos lidos comprimidos). São números **daquele banco e daquele volume**: não valem para outro volume nem para outra máquina, e o roteiro mostra os do banco em que roda. Os blocos lidos do plano variam entre sessões (cache do catálogo) e por isso não são mostrados.

## Pendências

- **Compressão e resumos não verificados em volume real:** o ganho de compressão, o comportamento da atualização e os tempos do roteiro foram vistos só com dados sintéticos pequenos. Não afirme ganho sem medir no seu banco (passos 4 e 6 do roteiro acima).
- **Resumos com defasagem:** até cerca de 1 h 30 no de hora; o dia em curso só entra no de dia depois que termina.
- **Dia em UTC-3 fixo:** o dia do resumo usa `America/Sao_Paulo`; se o Brasil voltar ao horário de verão, o dia passa a ter 23 ou 25 horas em parte do ano e deve ser reavaliado.
- **Leitura em tempo real dos resumos:** não ligada; leitura de dado ainda não materializado não foi verificada.
- **Imagem fixada:** `timescale/timescaledb:2.30.2-pg17`. A existência da tag no registro e a subida do container com ela não foram conferidas aqui (as migrações foram executadas num TimescaleDB 2.30.2 compilado sobre PostgreSQL 16 e, até a `0007`, sobre PostgreSQL 17).
- **Backup automático:** não existe; `scripts/backup.sh` é manual.
