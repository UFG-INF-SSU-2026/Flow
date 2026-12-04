-- 0006: compressao do dado bruto antigo de `leituras` e pedacos de 1 dia.
--
-- Pedaco (chunk) de 1 dia em vez de 7: a compressao e a retencao agem em pedaco inteiro. Com 7 dias, "comprimir depois de
-- 3 dias" so alcancava dado com 5 dias ou mais, e a retencao de 14 dias deixava dado ate 21 dias. Com 1 dia, comprime a partir
-- de 3 dias e o bruto fica no maximo 15 dias. So vale para pedacos NOVOS; os que ja existiam seguem com 7 dias ate a retencao.
-- O custo e o numero de pedacos: cerca de 15 na janela de 14 dias.
SELECT set_chunk_time_interval('leituras', INTERVAL '1 day');

-- Segmentada por usuario e fonte (o que a analise e o cuidador filtram) e ordenada pelo tempo, do mais novo para o mais antigo.
-- A chave primaria (id, instante_ingestao) nao exige `id` nem na segmentacao nem na ordenacao.
ALTER TABLE leituras SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'user_id, fonte',
    timescaledb.compress_orderby   = 'instante_ingestao DESC'
);

-- Comprime o pedaco inteiramente mais velho que 3 dias. A analise so rele os ultimos ~30 s ao reiniciar e os resumos leem
-- uma janela de 3 dias, entao nada que roda sozinho depende de dado comprimido; mesmo assim, o dado comprimido continua
-- legivel por consulta comum. O prazo (3 dias) tem de ficar abaixo da retencao das leituras (14 dias).
SELECT add_compression_policy('leituras', INTERVAL '3 days');
