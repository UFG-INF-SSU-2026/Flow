-- 0003: resumo por hora das leituras, calculado pelo proprio TimescaleDB (agregado continuo). Uma linha por hora, usuario e
-- fonte, com contagem, soma, minimo e maximo de tres metricas: temperatura corporal, atividade e luz. A media nao e gravada:
-- e soma / contagem, calculada na consulta. Guardar a soma e a contagem e o que deixa o resumo diario ser montado em cima
-- deste (migracao 0004) sem perder exatidao.
--
-- Cada metrica sai de uma funcao que le o `payload` (jsonb) e devolve o valor ou NULL; um NULL nao entra na contagem nem
-- nas somas. As funcoes conferem o tipo (jsonb_typeof) antes de converter, entao um campo com texto no lugar do numero vira
-- NULL em vez de derrubar a atualizacao do resumo inteiro. As faixas repetem as da analise (analise/const.py): se la mudarem,
-- uma migracao nova substitui a funcao (so vale para as horas atualizadas dali em diante).
--   * temperatura corporal (C): so `sinais.leitura` do wokwi, campo `temperaturaCorporalC`, faixa plausivel 30,0 a 43,0.
--   * atividade (aceleracao dinamica, m/s2), SEMPRE separada por fonte porque as duas medem de um jeito:
--       wokwi: `value` de `imobilidade.leitura`; o sentinela -1,0 (leitura invalida) e o que passa de 160 ficam de fora;
--       app:   modulo de `acelerometro.magnitude` menos a gravidade (9,81), como a analise faz, na faixa 0 a 160.
--   * luz (lux): `leitura_ambiente.luminosidade` do app, maior ou igual a zero.
-- Nenhuma metrica le o bloco `localizacao`.
--
-- O agregado e criado SEM DADOS: criar com dados nao e permitido dentro da transacao em que cada migracao roda. A atualizacao
-- fica por conta da politica da migracao 0005; o historico anterior a ela, num banco que ja tinha leituras, se preenche uma
-- vez com `CALL refresh_continuous_aggregate('resumo_hora', NULL, NULL)`, e SO antes de a retencao das leituras ter apagado
-- algo (atualizar sem janela depois disso apaga o resumo cujo dado bruto ja nao existe).
--
-- Sem a leitura em tempo real (materialized_only): a consulta devolve so o que ja foi materializado, entao o resumo tem
-- defasagem de ate cerca de uma hora e meia (ver a janela da politica na 0005).

CREATE FUNCTION temperatura_corporal_valida(fonte text, tipo_evento text, payload jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE WHEN fonte = 'wokwi' AND tipo_evento = 'sinais.leitura' THEN
               CASE WHEN jsonb_typeof(payload -> 'temperaturaCorporalC') = 'number' THEN
                   CASE WHEN (payload -> 'temperaturaCorporalC')::float8 BETWEEN 30.0 AND 43.0
                        THEN (payload -> 'temperaturaCorporalC')::float8 END
               END
           END
$$;

CREATE FUNCTION atividade_valida(fonte text, tipo_evento text, payload jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
               WHEN fonte = 'wokwi' AND tipo_evento = 'imobilidade.leitura' THEN
                   CASE WHEN jsonb_typeof(payload -> 'value') = 'number' THEN
                       CASE WHEN (payload -> 'value')::float8 BETWEEN 0.0 AND 160.0
                            THEN (payload -> 'value')::float8 END
                   END
               WHEN fonte = 'app' THEN
                   CASE WHEN jsonb_typeof(payload -> 'acelerometro' -> 'magnitude') = 'number' THEN
                       CASE WHEN (payload -> 'acelerometro' -> 'magnitude')::float8 BETWEEN 0.0 AND 160.0
                            THEN abs((payload -> 'acelerometro' -> 'magnitude')::float8 - 9.81) END
                   END
           END
$$;

CREATE FUNCTION luz_valida(fonte text, payload jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE WHEN fonte = 'app' THEN
               CASE WHEN jsonb_typeof(payload -> 'leitura_ambiente' -> 'luminosidade') = 'number' THEN
                   CASE WHEN (payload -> 'leitura_ambiente' -> 'luminosidade')::float8 >= 0.0
                        THEN (payload -> 'leitura_ambiente' -> 'luminosidade')::float8 END
               END
           END
$$;

CREATE MATERIALIZED VIEW resumo_hora
WITH (timescaledb.continuous, timescaledb.materialized_only = true) AS
SELECT
    -- Origem 03:00 UTC (meia-noite local): a hora e a mesma de sempre, mas o resumo por dia (0004) so aceita a origem
    -- dele se for igual a deste.
    time_bucket('1 hour', instante_ingestao, origin => '2000-01-01 03:00:00+00'::timestamptz) AS hora,
    user_id,
    fonte,
    count(temperatura_corporal_valida(fonte, tipo_evento, payload)) AS temperatura_corporal_contagem,
    sum(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_soma,
    min(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_minima,
    max(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_maxima,
    count(atividade_valida(fonte, tipo_evento, payload))            AS atividade_contagem,
    sum(atividade_valida(fonte, tipo_evento, payload))              AS atividade_soma,
    min(atividade_valida(fonte, tipo_evento, payload))              AS atividade_minima,
    max(atividade_valida(fonte, tipo_evento, payload))              AS atividade_maxima,
    count(luz_valida(fonte, payload))                               AS luz_contagem,
    sum(luz_valida(fonte, payload))                                 AS luz_soma,
    min(luz_valida(fonte, payload))                                 AS luz_minima,
    max(luz_valida(fonte, payload))                                 AS luz_maxima
FROM leituras
WHERE tipo_evento IN ('sinais.leitura', 'imobilidade.leitura', 'telemetria', 'leitura_ambiente')
GROUP BY 1, 2, 3
HAVING count(temperatura_corporal_valida(fonte, tipo_evento, payload))
     + count(atividade_valida(fonte, tipo_evento, payload))
     + count(luz_valida(fonte, payload)) > 0
WITH NO DATA;

-- A retencao apaga por pedaco (chunk) inteiro. O padrao do pedaco de um agregado e 10 vezes o da tabela de origem; fixar em 7
-- dias evita que o resumo, com retencao de 90 dias (0005), fique ate cerca de 160 dias. Precisa vir antes do primeiro dado.
SELECT set_chunk_time_interval('resumo_hora', INTERVAL '7 days');
