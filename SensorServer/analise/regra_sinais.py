"""
Regra de negocio: temperatura corporal alta (sinais vitais do wokwi).

Fluxo: sinais.leitura -> validacao estrutural (contrato wokwi-sinais) -> validacao da faixa plausivel -> deduplicacao por
sequence -> avaliacao com debounce -> alerta.

Contrato do evento (schemas/wokwi-sinais.json):
    schemaVersion (opcional), eventType, deviceId, entityId, eventTimeMs, sequence, temperaturaCorporalC (graus Celsius)

Este modulo segue o molde de regra_luz.py (validar_evento / eh_duplicado / avaliar_regra).

RELOGIO E ESTADO EXPLICITOS: a regra nao le o relogio e o estado mora num `EstadoSinais` (parametro `estado=`; sem ele
vale o `PADRAO` do modulo, de que `_estados` e apelido).

DADO DE SAUDE: nenhuma mensagem de erro, aviso ou log deste modulo traz o valor da temperatura corporal. O valor so
aparece no dicionario do alerta, que vai para o banco.
"""

import threading
from dataclasses import dataclass, field

from analise import const as const_analise   # TEMPERATURA_CORPORAL_*, LEITURAS_SINAIS_*, REINICIO_FIRMWARE_MS, MAX_ESTADOS_LEGADOS
from comum import const as const_comum       # SCHEMA_VERSION_WOKWI/PADRAO

TIPO_EVENTO = "sinais.leitura"
TIPO_ALERTA = "alerta_temperatura_corporal_alta"


class EventoInvalido(Exception):
    """Temperatura corporal fora da faixa plausivel (a estrutura invalida e barrada antes, pelo contrato)."""


@dataclass
class EstadoDispositivo:
    """Estado mantido em memoria por (user_id, deviceId)."""
    ultimo_sequence: int | None = None
    ultimo_event_time_ms: float | None = None   # eventTimeMs do ultimo evento aceito (ms desde que o firmware ligou)
    leituras_fora_do_limiar: int = 0            # consecutivas
    leituras_normais: int = 0                   # consecutivas
    alerta_ativo: bool = False


@dataclass
class EstadoSinais:
    """A tabela de estados da regra (uma instancia por 'mundo': laco da analise, simulacao, teste)."""
    estados: dict[tuple[int, str], EstadoDispositivo] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


PADRAO = EstadoSinais()
_estados = PADRAO.estados     # apelido da tabela do PADRAO (limpar uma limpa a outra)
_estados_lock = PADRAO.lock


def _estado_do(user_id: int, device_id: str, estado: "EstadoSinais | None" = None) -> EstadoDispositivo:
    tab = PADRAO if estado is None else estado
    chave = (user_id, device_id)
    with tab.lock:
        atual = tab.estados.pop(chave, None) or EstadoDispositivo()
        tab.estados[chave] = atual   # reinsere no fim: o primeiro do dict e sempre o menos usado
        while len(tab.estados) > const_analise.MAX_ESTADOS_LEGADOS:
            del tab.estados[next(iter(tab.estados))]
        return atual


def validar_evento(evento: dict) -> None:
    """Validacao SEMANTICA (a estrutura ja foi conferida pelo contrato): faixa plausivel da temperatura corporal.
    Levanta EventoInvalido se falhar. A mensagem nunca traz o valor."""
    schema_version = evento.get("schemaVersion", const_comum.SCHEMA_VERSION_PADRAO)
    if isinstance(schema_version, int) and schema_version < const_comum.SCHEMA_VERSION_WOKWI:
        print(f"  [sinais] aviso: evento com schemaVersion={schema_version} desatualizado "
              f"(atual={const_comum.SCHEMA_VERSION_WOKWI}), deviceId={evento.get('deviceId')}")

    temperatura = evento["temperaturaCorporalC"]
    if not (const_analise.TEMPERATURA_CORPORAL_MIN_C <= temperatura <= const_analise.TEMPERATURA_CORPORAL_MAX_C):
        raise EventoInvalido(
            f"temperaturaCorporalC fora da faixa plausivel "
            f"({const_analise.TEMPERATURA_CORPORAL_MIN_C:g}-{const_analise.TEMPERATURA_CORPORAL_MAX_C:g} C)")


def _firmware_reiniciou(do_device: EstadoDispositivo, tempo_ms) -> bool:
    """O eventTimeMs so recua se o firmware reiniciou: dentro de uma execucao ele so cresce."""
    if isinstance(tempo_ms, bool) or not isinstance(tempo_ms, (int, float)) or do_device.ultimo_event_time_ms is None:
        return False
    return tempo_ms < do_device.ultimo_event_time_ms - const_analise.REINICIO_FIRMWARE_MS


def eh_duplicado(user_id: int, evento: dict, estado: EstadoSinais | None = None) -> bool:
    """Deduplicacao por (user_id, deviceId) + sequence, separada da deduplicacao da imobilidade (o contador do firmware
    e um so, mas cada regra ve apenas os seus eventos).

    Excecao: o firmware que reinicia recomeca o contador. O sinal do reinicio e o eventTimeMs recuar mais que
    REINICIO_FIRMWARE_MS: a contagem e o alerta em aberto sao esquecidos e o evento e aceito."""
    device_id = str(evento["deviceId"])
    do_device = _estado_do(user_id, device_id, estado)
    seq = evento["sequence"]
    tempo_ms = evento.get("eventTimeMs")

    if do_device.ultimo_sequence is not None and seq <= do_device.ultimo_sequence:
        if not _firmware_reiniciou(do_device, tempo_ms):
            return True
        print(f"  [sinais] dispositivo {device_id} reiniciou: contagem de sequence e alerta anterior esquecidos")
        do_device.leituras_fora_do_limiar = 0
        do_device.leituras_normais = 0
        do_device.alerta_ativo = False

    do_device.ultimo_sequence = seq
    if isinstance(tempo_ms, (int, float)) and not isinstance(tempo_ms, bool):
        do_device.ultimo_event_time_ms = tempo_ms
    return False


def avaliar_regra(user_id: int, evento: dict, estado: EstadoSinais | None = None) -> dict | None:
    """
    Aplica a regra de temperatura corporal alta (>= limiar, com debounce).

    Retorna o dicionario do alerta se a condicao for confirmada nesta chamada, ou None caso contrario (inclui "ainda nao
    confirmou" e "alerta ja estava ativo, nao repete"). O alerta so e rearmado depois de LEITURAS_SINAIS_PARA_REARMAR
    leituras normais consecutivas.
    """
    device_id = str(evento["deviceId"])
    do_device = _estado_do(user_id, device_id, estado)
    temperatura = evento["temperaturaCorporalC"]

    if temperatura < const_analise.TEMPERATURA_CORPORAL_LIMIAR_C:
        do_device.leituras_fora_do_limiar = 0
        do_device.leituras_normais += 1
        if do_device.alerta_ativo and do_device.leituras_normais >= const_analise.LEITURAS_SINAIS_PARA_REARMAR:
            do_device.alerta_ativo = False
        return None

    do_device.leituras_normais = 0
    do_device.leituras_fora_do_limiar += 1

    if do_device.alerta_ativo:
        return None     # ja alertamos para esta condicao

    if do_device.leituras_fora_do_limiar >= const_analise.LEITURAS_SINAIS_PARA_ALERTA:
        do_device.alerta_ativo = True
        return {
            "tipo": TIPO_ALERTA,
            "deviceId": device_id,
            "eventTimeMs": evento["eventTimeMs"],
            "sequence": evento["sequence"],
            "temperaturaCorporalC": temperatura,
            "limiarC": const_analise.TEMPERATURA_CORPORAL_LIMIAR_C,
            "mensagem": "Temperatura corporal acima do limite",
        }

    return None
