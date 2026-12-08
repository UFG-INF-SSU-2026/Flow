"""
Regras de negocio do sinais.leitura do wokwi: temperatura corporal alta, batimento alto ou baixo e luz ambiente do ESP32
(escuro de dia, acesa de madrugada).

Fluxo: sinais.leitura -> validacao estrutural (contrato wokwi-sinais) -> validacao da faixa plausivel -> deduplicacao por
sequence -> avaliacao de cada condicao com debounce -> alertas.

Contrato do evento (schemas/wokwi-sinais.json):
    schemaVersion (opcional), eventType, deviceId, entityId, eventTimeMs, sequence, temperaturaCorporalC (graus Celsius),
    batimentoBpm (opcional, bpm; SIMULADO pelo firmware) e luminosidadeLux (opcional, lux)

Cada condicao tem o seu debounce (LEITURAS_SINAIS_PARA_ALERTA leituras seguidas fora para alertar, LEITURAS_SINAIS_PARA_REARMAR
seguidas normais para rearmar) e e independente das outras. Um campo opcional ausente nao conta nem a favor nem contra.

Este modulo segue o molde de regra_luz.py (validar_evento / eh_duplicado / avaliar_regra).

RELOGIO E ESTADO EXPLICITOS: a regra nao le o relogio e o estado mora num `EstadoSinais` (parametro `estado=`; sem ele
vale o `PADRAO` do modulo, de que `_estados` e apelido).

DADO DE SAUDE: nenhuma mensagem de erro, aviso ou log deste modulo traz o valor da temperatura corporal nem do batimento
(nem, por simetria, o da luz). O valor so aparece no dicionario do alerta, que vai para o banco.
"""

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from analise import const as const_analise   # TEMPERATURA_CORPORAL_*, LEITURAS_SINAIS_*, REINICIO_FIRMWARE_MS, MAX_ESTADOS_LEGADOS
from comum import const as const_comum       # SCHEMA_VERSION_WOKWI/PADRAO

TIPO_EVENTO = "sinais.leitura"
TIPO_ALERTA = "alerta_temperatura_corporal_alta"
TIPO_ALERTA_BATIMENTO_ALTO = "alerta_batimento_alto"
TIPO_ALERTA_BATIMENTO_BAIXO = "alerta_batimento_baixo"
TIPO_ALERTA_AMBIENTE_ESCURO = "alerta_ambiente_escuro"
TIPO_ALERTA_LUZ_DE_MADRUGADA = "alerta_luz_acesa_de_madrugada"


class EventoInvalido(Exception):
    """Temperatura corporal ou batimento fora da faixa plausivel, ou luz negativa (a estrutura invalida e barrada antes,
    pelo contrato)."""


@dataclass
class Condicao:
    """Debounce de uma condicao de alerta (batimento alto, batimento baixo, ambiente escuro, luz de madrugada)."""
    fora: int = 0           # leituras consecutivas com a condicao presente
    normais: int = 0        # leituras consecutivas sem ela
    alerta_ativo: bool = False


def _condicoes_novas() -> dict[str, Condicao]:
    return {t: Condicao() for t in (TIPO_ALERTA_BATIMENTO_ALTO, TIPO_ALERTA_BATIMENTO_BAIXO, TIPO_ALERTA_AMBIENTE_ESCURO,
                                     TIPO_ALERTA_LUZ_DE_MADRUGADA)}


@dataclass
class EstadoDispositivo:
    """Estado mantido em memoria por (user_id, deviceId)."""
    ultimo_sequence: int | None = None
    ultimo_event_time_ms: float | None = None   # eventTimeMs do ultimo evento aceito (ms desde que o firmware ligou)
    leituras_fora_do_limiar: int = 0            # consecutivas
    leituras_normais: int = 0                   # consecutivas
    alerta_ativo: bool = False
    # As outras condicoes, por tipo de alerta (a temperatura corporal usa os tres campos acima).
    condicoes: dict[str, Condicao] = field(default_factory=_condicoes_novas)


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
    """Validacao SEMANTICA (a estrutura ja foi conferida pelo contrato): faixa plausivel da temperatura corporal e, se
    vierem, do batimento e da luz. Levanta EventoInvalido se falhar. A mensagem nunca traz o valor."""
    schema_version = evento.get("schemaVersion", const_comum.SCHEMA_VERSION_PADRAO)
    if isinstance(schema_version, int) and schema_version < const_comum.SCHEMA_VERSION_WOKWI:
        print(f"  [sinais] aviso: evento com schemaVersion={schema_version} desatualizado "
              f"(atual={const_comum.SCHEMA_VERSION_WOKWI}), deviceId={evento.get('deviceId')}")

    temperatura = evento["temperaturaCorporalC"]
    if not (const_analise.TEMPERATURA_CORPORAL_MIN_C <= temperatura <= const_analise.TEMPERATURA_CORPORAL_MAX_C):
        raise EventoInvalido(
            f"temperaturaCorporalC fora da faixa plausivel "
            f"({const_analise.TEMPERATURA_CORPORAL_MIN_C:g}-{const_analise.TEMPERATURA_CORPORAL_MAX_C:g} C)")
    batimento = evento.get("batimentoBpm")
    if batimento is not None and not (const_analise.BATIMENTO_MIN_BPM <= batimento <= const_analise.BATIMENTO_MAX_BPM):
        raise EventoInvalido(
            f"batimentoBpm fora da faixa plausivel ({const_analise.BATIMENTO_MIN_BPM}-{const_analise.BATIMENTO_MAX_BPM} bpm)")
    lux = evento.get("luminosidadeLux")
    if lux is not None and lux < 0:
        raise EventoInvalido("luminosidadeLux negativa")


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
        do_device.condicoes = _condicoes_novas()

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


def _confirma(cond: Condicao, presente: bool) -> bool:
    """Atualiza o debounce de uma condicao e diz se o alerta deve sair agora (uma vez por ocorrencia; rearma depois de
    LEITURAS_SINAIS_PARA_REARMAR leituras normais seguidas)."""
    if not presente:
        cond.fora = 0
        cond.normais += 1
        if cond.alerta_ativo and cond.normais >= const_analise.LEITURAS_SINAIS_PARA_REARMAR:
            cond.alerta_ativo = False
        return False
    cond.normais = 0
    cond.fora += 1
    if cond.alerta_ativo or cond.fora < const_analise.LEITURAS_SINAIS_PARA_ALERTA:
        return False
    cond.alerta_ativo = True
    return True


def _base_do_alerta(tipo: str, evento: dict) -> dict:
    return {"tipo": tipo, "deviceId": str(evento["deviceId"]), "eventTimeMs": evento["eventTimeMs"],
            "sequence": evento["sequence"]}


def avaliar_batimento(user_id: int, evento: dict, estado: EstadoSinais | None = None) -> dict | None:
    """Batimento alto (> BATIMENTO_LIMIAR_ALTO_BPM) ou baixo (< BATIMENTO_LIMIAR_BAIXO_BPM), cada um com o seu debounce.
    Sem `batimentoBpm` no evento nada muda. Devolve o alerta confirmado agora, ou None (as duas condicoes se excluem)."""
    batimento = evento.get("batimentoBpm")
    if batimento is None:
        return None
    condicoes = _estado_do(user_id, str(evento["deviceId"]), estado).condicoes
    alto = _confirma(condicoes[TIPO_ALERTA_BATIMENTO_ALTO], batimento > const_analise.BATIMENTO_LIMIAR_ALTO_BPM)
    baixo = _confirma(condicoes[TIPO_ALERTA_BATIMENTO_BAIXO], batimento < const_analise.BATIMENTO_LIMIAR_BAIXO_BPM)
    if alto:
        return {**_base_do_alerta(TIPO_ALERTA_BATIMENTO_ALTO, evento), "batimentoBpm": batimento,
                "limiarBpm": const_analise.BATIMENTO_LIMIAR_ALTO_BPM, "mensagem": "Batimento acima do limite"}
    if baixo:
        return {**_base_do_alerta(TIPO_ALERTA_BATIMENTO_BAIXO, evento), "batimentoBpm": batimento,
                "limiarBpm": const_analise.BATIMENTO_LIMIAR_BAIXO_BPM, "mensagem": "Batimento abaixo do limite"}
    return None


def hora_local(instante: datetime) -> int:
    """Hora (0-23) do instante (UTC, com fuso) no fuso local fixo (FUSO_LOCAL_HORAS)."""
    return (instante + timedelta(hours=const_analise.FUSO_LOCAL_HORAS)).hour


def avaliar_luz_ambiente(user_id: int, evento: dict, instante: datetime, estado: EstadoSinais | None = None) -> dict | None:
    """Luz do ESP32 (`luminosidadeLux`): ambiente escuro de dia (< LUX_LIMIAR_ESCURO entre HORA_INICIO_DIA e HORA_FIM_DIA)
    ou luz acesa de madrugada (> LUX_LIMIAR_ACESO de HORA_INICIO_MADRUGADA a HORA_FIM_MADRUGADA). `instante` e o da
    ingestao (o ESP32 nao tem relogio de parede). Sem `luminosidadeLux` nada muda. Devolve o alerta confirmado agora ou None."""
    lux = evento.get("luminosidadeLux")
    if lux is None:
        return None
    hora = hora_local(instante)
    de_dia = const_analise.HORA_INICIO_DIA <= hora < const_analise.HORA_FIM_DIA
    de_madrugada = hora >= const_analise.HORA_INICIO_MADRUGADA or hora < const_analise.HORA_FIM_MADRUGADA
    condicoes = _estado_do(user_id, str(evento["deviceId"]), estado).condicoes
    escuro = _confirma(condicoes[TIPO_ALERTA_AMBIENTE_ESCURO], de_dia and lux < const_analise.LUX_LIMIAR_ESCURO)
    aceso = _confirma(condicoes[TIPO_ALERTA_LUZ_DE_MADRUGADA], de_madrugada and lux > const_analise.LUX_LIMIAR_ACESO)
    if escuro:
        return {**_base_do_alerta(TIPO_ALERTA_AMBIENTE_ESCURO, evento), "luminosidadeLux": lux,
                "limiarLux": const_analise.LUX_LIMIAR_ESCURO, "horaLocal": hora,
                "mensagem": "Ambiente escuro durante o dia (sensor do ESP32)"}
    if aceso:
        return {**_base_do_alerta(TIPO_ALERTA_LUZ_DE_MADRUGADA, evento), "luminosidadeLux": lux,
                "limiarLux": const_analise.LUX_LIMIAR_ACESO, "horaLocal": hora,
                "mensagem": "Luz acesa de madrugada (sensor do ESP32)"}
    return None
