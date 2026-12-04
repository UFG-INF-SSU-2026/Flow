-- 0004: resumo por dia, montado em cima do resumo por hora (agregado sobre agregado): soma das contagens e das somas, menor dos
-- minimos e maior dos maximos, o que da o mesmo numero que o calculo direto sobre as leituras. O dia e o de America/Sao_Paulo:
-- comeca a meia-noite local (03:00 UTC), nao a meia-noite UTC.
--
-- O dia e contado com ORIGEM FIXA as 03:00 UTC (UTC-3), e nao com o fuso por nome ('America/Sao_Paulo'). Com o fuso por
-- nome, o TimescaleDB 2.30.2 trata o dia como bucket de largura variavel e, num agregado sobre agregado, deixa de
-- rematerializar o dia cuja PRIMEIRA hora (03:00 UTC) muda depois de o dia ja ter sido atualizado uma vez: o dia some do
-- resumo, embora a hora esteja no resumo por hora. Com a origem fixa o dia e de largura fixa e isso nao acontece. O
-- pressuposto e o mesmo do resto do sistema (borda e banco falso usam UTC-3 fixo): o Brasil nao tem horario de verao
-- desde 2019; se voltasse, o dia teria de ser reavaliado.
--
-- As mesmas colunas do resumo por hora, com `dia` no lugar de `hora`. Como la, criado SEM DADOS (a politica de atualizacao esta
-- na 0005) e com o pedaco interno de 7 dias, para a retencao de 90 dias valer de fato.
CREATE MATERIALIZED VIEW resumo_dia
WITH (timescaledb.continuous, timescaledb.materialized_only = true) AS
SELECT
    time_bucket('1 day', hora, origin => '2000-01-01 03:00:00+00'::timestamptz) AS dia,
    user_id,
    fonte,
    sum(temperatura_corporal_contagem) AS temperatura_corporal_contagem,
    sum(temperatura_corporal_soma)     AS temperatura_corporal_soma,
    min(temperatura_corporal_minima)   AS temperatura_corporal_minima,
    max(temperatura_corporal_maxima)   AS temperatura_corporal_maxima,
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
