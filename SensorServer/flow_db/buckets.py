"""
Limites dos buckets das series do cuidador: a mesma conta no banco falso e na rota, que repete o que o PostgreSQL faz.

  * Bucket menor que um dia (dividindo 24 h): multiplos do tamanho a partir da meia-noite UTC, como o `time_bucket` do
    TimescaleDB (sua origem e uma segunda-feira a 00:00 UTC, o que da no mesmo para 1, 6 e 12 horas).
  * Bucket de um dia: o dia local de America/Sao_Paulo, que comeca 03:00 UTC (fuso fixo UTC-3, sem horario de verao desde
    2019), como o resumo por dia (migracao 0004). Se o horario de verao voltasse, esta conta e a migracao mudam juntas.
"""
from datetime import datetime, timedelta, timezone

DIA_S = 86_400
_INICIO_DO_TEMPO = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DESLOCAMENTO_DO_DIA_LOCAL = timedelta(hours=3)      # a meia-noite local (UTC-3) cai as 03:00 UTC


def inicio_do_bucket(instante: datetime, bucket_s: int) -> datetime:
    """Inicio (UTC) do bucket de `bucket_s` segundos que contem `instante`. Os tamanhos aceitos dividem um dia ou valem
    exatamente um dia; qualquer outro levanta ValueError."""
    if bucket_s != DIA_S and (bucket_s <= 0 or DIA_S % bucket_s):
        raise ValueError(f"bucket_s precisa dividir um dia ou valer um dia: {bucket_s!r}")
    passo = timedelta(seconds=bucket_s)
    deslocamento = _DESLOCAMENTO_DO_DIA_LOCAL if bucket_s == DIA_S else timedelta(0)
    return _INICIO_DO_TEMPO + (instante - deslocamento - _INICIO_DO_TEMPO) // passo * passo + deslocamento
