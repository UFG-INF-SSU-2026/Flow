-- 0007: os resumos (hora e dia) passam a ter o batimento e a luz do ESP32.
--
-- O evento `sinais.leitura` do ESP32 traz, alem da temperatura corporal, `batimentoBpm` (inteiro, bpm) e `luminosidadeLux`
-- (lux). Um agregado continuo nao ganha coluna nova nem troca a funcao que usa: por isso os dois resumos sao APAGADOS E
-- RECRIADOS aqui, com a mesma definicao de 0003/0004 (mesma origem 03:00 UTC, mesmos pedacos de 7 dias) mais o batimento, e
-- com a luz contada tambem para o ESP32. As politicas de 0005 saem junto com os resumos e sao recriadas iguais.
--
-- CONSEQUENCIA: os resumos recomecam vazios. A politica de atualizacao so olha os ultimos 3 dias; para refazer o resumo dos
-- 14 dias de bruto que ainda existem, rode depois de migrar `python -m flow_db semente camadas` (atualiza do inicio do bruto
-- ate agora; ver docs/banco.md). O que ja nao tem bruto (mais de 14 dias) nao volta: a semente de demonstracao, se usada, e
-- refeita com `semente popular`.
--
-- Luz: continua uma linha por fonte. A do celular (`app`, leitura_ambiente.luminosidade) e a do ESP32 (`wokwi`,
-- `luminosidadeLux` de `sinais.leitura`) medem lugares diferentes e nunca sao misturadas: quem le escolhe pela coluna `fonte`.

DROP MATERIALIZED VIEW resumo_dia;
DROP MATERIALIZED VIEW resumo_hora;

-- Faixa plausivel do batimento: a mesma da analise (analise/const.py, BATIMENTO_MIN_BPM e BATIMENTO_MAX_BPM).
CREATE FUNCTION batimento_valido(fonte text, tipo_evento text, payload jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE WHEN fonte = 'wokwi' AND tipo_evento = 'sinais.leitura' THEN
               CASE WHEN jsonb_typeof(payload -> 'batimentoBpm') = 'number' THEN
                   CASE WHEN (payload -> 'batimentoBpm')::float8 BETWEEN 30.0 AND 220.0
                        THEN (payload -> 'batimentoBpm')::float8 END
               END
           END
$$;

-- A luz passa a depender do tipo do evento (a do ESP32 vem em `sinais.leitura`): a assinatura muda, entao a antiga sai.
DROP FUNCTION luz_valida(text, jsonb);
CREATE FUNCTION luz_valida(fonte text, tipo_evento text, payload jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
               WHEN fonte = 'app' THEN
                   CASE WHEN jsonb_typeof(payload -> 'leitura_ambiente' -> 'luminosidade') = 'number' THEN
                       CASE WHEN (payload -> 'leitura_ambiente' -> 'luminosidade')::float8 >= 0.0
                            THEN (payload -> 'leitura_ambiente' -> 'luminosidade')::float8 END
                   END
               WHEN fonte = 'wokwi' AND tipo_evento = 'sinais.leitura' THEN
                   CASE WHEN jsonb_typeof(payload -> 'luminosidadeLux') = 'number' THEN
                       CASE WHEN (payload -> 'luminosidadeLux')::float8 >= 0.0
                            THEN (payload -> 'luminosidadeLux')::float8 END
                   END
           END
$$;

CREATE MATERIALIZED VIEW resumo_hora
WITH (timescaledb.continuous, timescaledb.materialized_only = true) AS
SELECT
    -- Origem 03:00 UTC (meia-noite local), como em 0003: o resumo por dia so aceita a origem dele se for igual a desta.
    time_bucket('1 hour', instante_ingestao, origin => '2000-01-01 03:00:00+00'::timestamptz) AS hora,
    user_id,
    fonte,
    count(temperatura_corporal_valida(fonte, tipo_evento, payload)) AS temperatura_corporal_contagem,
    sum(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_soma,
    min(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_minima,
    max(temperatura_corporal_valida(fonte, tipo_evento, payload))   AS temperatura_corporal_maxima,
    count(batimento_valido(fonte, tipo_evento, payload))            AS batimento_contagem,
    sum(batimento_valido(fonte, tipo_evento, payload))              AS batimento_soma,
    min(batimento_valido(fonte, tipo_evento, payload))              AS batimento_minima,
    max(batimento_valido(fonte, tipo_evento, payload))              AS batimento_maxima,
    count(atividade_valida(fonte, tipo_evento, payload))            AS atividade_contagem,
    sum(atividade_valida(fonte, tipo_evento, payload))              AS atividade_soma,
    min(atividade_valida(fonte, tipo_evento, payload))              AS atividade_minima,
    max(atividade_valida(fonte, tipo_evento, payload))              AS atividade_maxima,
    count(luz_valida(fonte, tipo_evento, payload))                  AS luz_contagem,
    sum(luz_valida(fonte, tipo_evento, payload))                    AS luz_soma,
    min(luz_valida(fonte, tipo_evento, payload))                    AS luz_minima,
    max(luz_valida(fonte, tipo_evento, payload))                    AS luz_maxima
FROM leituras
WHERE tipo_evento IN ('sinais.leitura', 'imobilidade.leitura', 'telemetria', 'leitura_ambiente')
GROUP BY 1, 2, 3
HAVING count(temperatura_corporal_valida(fonte, tipo_evento, payload))
     + count(batimento_valido(fonte, tipo_evento, payload))
     + count(atividade_valida(fonte, tipo_evento, payload))
     + count(luz_valida(fonte, tipo_evento, payload)) > 0
WITH NO DATA;

-- Pedacos de 7 dias, como em 0003 (a retencao de 90 dias apaga por pedaco inteiro).
SELECT set_chunk_time_interval('resumo_hora', INTERVAL '7 days');

CREATE MATERIALIZED VIEW resumo_dia
WITH (timescaledb.continuous, timescaledb.materialized_only = true) AS
SELECT
    -- Origem fixa 03:00 UTC, e nao o fuso por nome: ver o comentario de 0004 (o dia sumia do resumo).
    time_bucket('1 day', hora, origin => '2000-01-01 03:00:00+00'::timestamptz) AS dia,
    user_id,
    fonte,
    sum(temperatura_corporal_contagem) AS temperatura_corporal_contagem,
    sum(temperatura_corporal_soma)     AS temperatura_corporal_soma,
    min(temperatura_corporal_minima)   AS temperatura_corporal_minima,
    max(temperatura_corporal_maxima)   AS temperatura_corporal_maxima,
    sum(batimento_contagem)            AS batimento_contagem,
    sum(batimento_soma)                AS batimento_soma,
    min(batimento_minima)              AS batimento_minima,
    max(batimento_maxima)              AS batimento_maxima,
    sum(atividade_contagem)            AS atividade_contagem,
    sum(atividade_soma)                AS atividade_soma,
    min(atividade_minima)              AS atividade_minima,
    max(atividade_maxima)              AS atividade_maxima,
    sum(luz_contagem)                  AS luz_contagem,
    sum(luz_soma)                      AS luz_soma,
    min(luz_minima)                    AS luz_minima,
    max(luz_maxima)                    AS luz_maxima
FROM resumo_hora
GROUP BY 1, 2, 3
WITH NO DATA;

SELECT set_chunk_time_interval('resumo_dia', INTERVAL '7 days');

-- As mesmas politicas de 0005 (ver la por que estes numeros dependem uns dos outros e dos 14 dias de retencao das leituras).
SELECT add_continuous_aggregate_policy('resumo_hora',
    start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '30 minutes');
SELECT add_continuous_aggregate_policy('resumo_dia',
    start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '1 hour');

SELECT add_retention_policy('resumo_hora', INTERVAL '90 days');
SELECT add_retention_policy('resumo_dia',  INTERVAL '90 days');
