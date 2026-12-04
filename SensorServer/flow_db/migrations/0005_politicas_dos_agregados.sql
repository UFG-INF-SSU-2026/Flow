-- 0005: atualizacao e retencao dos dois resumos (hora e dia), feitas por jobs do TimescaleDB que rodam como o dono do esquema:
-- a borda nao tem nenhuma parte nisso.
--
-- ATENCAO: ESTES NUMEROS DEPENDEM UNS DOS OUTROS E DOS 14 DIAS DE RETENCAO DAS LEITURAS (0002).
--   * Atualizacao: so a janela de 3 dias atras ate 1 hora atras (nunca o historico inteiro). Ela precisa ser MENOR que a
--     retencao das leituras. Atualizar uma regiao em que o dado bruto ja foi apagado faz o resumo daquela regiao sumir junto;
--     por isso tambem nunca se roda `refresh_continuous_aggregate(..., NULL, NULL)` num banco em que a retencao ja agiu.
--   * Retencao do resumo: 90 dias, por politica propria. E ela, e nao a das leituras, que decide quanto tempo o resumo vive: o
--     apagamento do dado bruto nao toca nos resumos.
--   * O fim da janela (1 hora atras) e o motivo da defasagem: a hora corrente ainda nao esta no resumo.
-- A janela do resumo por dia precisa de ao menos dois dias de largura; os 3 dias atendem.
SELECT add_continuous_aggregate_policy('resumo_hora',
    start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '30 minutes');
SELECT add_continuous_aggregate_policy('resumo_dia',
    start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '1 hour');

SELECT add_retention_policy('resumo_hora', INTERVAL '90 days');
SELECT add_retention_policy('resumo_dia',  INTERVAL '90 days');
