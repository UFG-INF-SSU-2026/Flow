"""
Semente de demonstracao: ~84 dias de dados SINTETICOS para UMA pessoa de demonstracao. Rodada a mao, nunca sozinha.

    python -m flow_db semente popular --user-id N --device-id-wokwi ID --device-id-app ID [--aplicar-retencao]
    python -m flow_db semente limpar  --user-id N
    python -m flow_db semente camadas

Por que existe: `instante_ingestao` e o relogio do servidor, entao a API nao grava no passado, e as leituras brutas duram 14
dias. Sem isto os periodos longos do cuidador ficam vazios e o banco nao tem o que comprimir nem resumir.

O que faz:
  * `popular`: apaga o que ja existe do `user_id` (a execucao repetida da o mesmo resultado), grava as leituras, os alertas, os
    episodios de queda (todos encerrados) e as confirmacoes, e atualiza os resumos na janela inteira. So depois, se pedido,
    aplica a retencao do bruto: a retencao antes da atualizacao perderia o resumo dos dias antigos.
  * `limpar`: remove do bruto, dos alertas, das confirmacoes, dos episodios e dos resumos TUDO do `user_id` (inclusive o que
    chegou ao vivo com ele). Nos resumos o apagamento e direto nas tabelas internas, com o papel administrativo, porque a
    atualizacao por janela e por tempo, nao por usuario, e apagaria tambem o resumo antigo dos outros.
  * `camadas`: atualiza os resumos so onde o bruto ainda existe, aplica a retencao do bruto e mostra contagens por camada.

Regras: o `user_id` e sempre dado por quem roda (nunca descoberto); nao cria contas nem guarda senha; so contagens vao ao
terminal, nunca valores de saude; os dados nunca trazem localizacao; as leituras levam `conta_id = MARCADOR` e os demais
registros levam `"sintetico": true` em `dados`. Usa o papel da borda para gravar e o administrativo para o resto.

Os dados ficam no mesmo formato dos dispositivos (leituras do Wokwi com `value`, e `sinais.leitura` com
`temperaturaCorporalC`, `batimentoBpm` e `luminosidadeLux`; telemetria do app com `acelerometro.magnitude` e
`leitura_ambiente.luminosidade`), senao os resumos nao os enxergam. O ESP32 e o celular medem a luz em lugares diferentes, e
o batimento, como o do firmware, e SIMULADO. Os alertas da semente sao os que a analise daria para essas leituras (um teste
unitario passa os sinais da semente pela analise e compara). Este modulo nao importa
`analise` nem `borda`: os numeros que repetem os deles estao em constantes abaixo, conferidas por um teste unitario.
"""
import math
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

MARCADOR = "semente-demonstracao"       # leituras.conta_id das linhas da semente
USER_ID_TOKEN_MAX = 2_147_483_647

# ---- tempo ----
FUSO_LOCAL = timezone(timedelta(hours=-3))          # America/Sao_Paulo (mesmo pressuposto do resumo por dia)
DIAS = 83                  # do dia local mais antigo a hoje: o registro mais velho tem menos de 85 dias (a limpeza horaria
#                            da borda e a retencao dos resumos agem aos 90)
DIAS_DENSOS = 14           # igual a retencao do bruto: so ele sobrevive de fato como bruto
PASSO_DENSO_S = 120
PASSO_ESPARSO_S = 1800
MARGEM_FIM_BRUTO = timedelta(minutes=10)    # a analise relê os ultimos ~30 s ao reiniciar
MARGEM_EPISODIO = timedelta(hours=3)        # a restauracao da analise olha a ultima hora
IDADE_MAXIMA = timedelta(days=85)

# ---- repeticoes dos numeros da analise (analise/const.py) ----
GRAVIDADE = 9.81
LIMIAR_TEMPERATURA_C = 37.8
LEITURAS_TEMPERATURA_PARA_ALERTA = 2      # o debounce de todas as condicoes do sinais.leitura
LEITURAS_TEMPERATURA_PARA_REARMAR = 2
LIMIAR_BATIMENTO_ALTO_BPM, LIMIAR_BATIMENTO_BAIXO_BPM = 120, 50
LUX_LIMIAR_ESCURO, LUX_LIMIAR_ACESO = 50.0, 50.0
HORA_INICIO_DIA, HORA_FIM_DIA = 8, 18
HORA_INICIO_MADRUGADA, HORA_FIM_MADRUGADA = 23, 6
CCT_LIMIAR_FRIO = 4500
LEITURAS_LUZ_PARA_ALERTA = 3
HORA_INICIO_NOITE, HORA_FIM_NOITE = 18, 6
TIMEOUT_CONFIRMACAO_S = 5
MARGEM_SERVIDOR_S = 2
SCHEMA_VERSION = 3
MOTIVO_A = "IMPACTO_SEGUIDO_DE_IMOBILIDADE"
MOTIVO_B = "IMOBILIDADE_PROLONGADA"

ENTITY_ID = "idoso-simulado-01"
SEMENTE_ALEATORIA = 42
TAMANHO_LOTE = 500

# Febres, batimento alto ou baixo e luz do ESP32 fora do normal: (dias atras, hora local de inicio, duracao em horas).
# Episodios de queda: (dias atras, motivo, resultado).
FEBRES = ((41, 14, 16), (5, 19, 12))
BATIMENTOS_ALTOS = ((23, 16, 1), (4, 10, 1))
BATIMENTOS_BAIXOS = ((61, 3, 1), (12, 2, 1))
ESCUROS_DE_DIA = ((29, 10, 3), (7, 13, 2))
LUZES_DE_MADRUGADA = ((47, 0, 2), (3, 23, 1))
EPISODIOS = ((70, MOTIVO_A, "CONFIRMADO"), (52, MOTIVO_B, "EXPIRADO"), (33, MOTIVO_B, "CONFIRMADO"),
             (11, MOTIVO_A, "CONFIRMADO"), (6, MOTIVO_B, "EXPIRADO"), (2, MOTIVO_A, "CONFIRMADO"))


@dataclass
class Semente:
    leituras: list = field(default_factory=list)
    alertas: list = field(default_factory=list)
    confirmacoes: list = field(default_factory=list)
    episodios: list = field(default_factory=list)

    def contagens(self) -> dict:
        return {"leituras": len(self.leituras), "alertas": len(self.alertas),
                "confirmacoes": len(self.confirmacoes), "episodios": len(self.episodios)}


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _hora_decimal(t: datetime, meia_noite: datetime) -> float:
    return (t - meia_noite).total_seconds() / 3600


@dataclass
class _Condicao:
    """O mesmo debounce da analise (regra_sinais): alerta na LEITURAS_..._PARA_ALERTA-esima leitura seguida fora, uma vez
    por ocorrencia, e rearme depois de LEITURAS_..._PARA_REARMAR leituras normais seguidas."""
    fora: int = 0
    normais: int = 0
    ativo: bool = False

    def confirma(self, presente: bool) -> bool:
        if not presente:
            self.fora, self.normais = 0, self.normais + 1
            if self.ativo and self.normais >= LEITURAS_TEMPERATURA_PARA_REARMAR:
                self.ativo = False
            return False
        self.normais, self.fora = 0, self.fora + 1
        if self.ativo or self.fora < LEITURAS_TEMPERATURA_PARA_ALERTA:
            return False
        self.ativo = True
        return True


# ===========================================================================
# Gerador (puro: sem banco, sem relogio; `agora` entra por parametro)
# ===========================================================================
def gerar(user_id: int, device_wokwi: str, device_app: str, agora: datetime, semente: int = SEMENTE_ALEATORIA,
          passo_denso_s: int = PASSO_DENSO_S, passo_esparso_s: int = PASSO_ESPARSO_S) -> Semente:
    """Mesmos parametros e mesmo `agora`, mesmos dados (cada dia usa um gerador proprio, semeado pelo dia)."""
    if not 0 < user_id <= USER_ID_TOKEN_MAX:
        raise ValueError("user_id invalido")
    if not device_wokwi or not device_app or device_wokwi == device_app:
        raise ValueError("informe um device_id para o Wokwi e outro, diferente, para o app")
    if passo_denso_s < 1 or passo_esparso_s < passo_denso_s:
        raise ValueError("passos invalidos (1 <= denso <= esparso)")
    agora = agora.astimezone(timezone.utc)
    fim_bruto = agora - MARGEM_FIM_BRUTO
    hoje = agora.astimezone(FUSO_LOCAL).date()
    meia_noite_de = lambda d: datetime(d.year, d.month, d.day, tzinfo=FUSO_LOCAL).astimezone(timezone.utc)  # noqa: E731
    inicio = meia_noite_de(hoje - timedelta(days=DIAS))
    s = Semente()
    def janelas(definicao):
        return [(meia_noite_de(hoje - timedelta(days=d)) + timedelta(hours=h), timedelta(hours=dur)) for d, h, dur in definicao]

    def dentro(t, lista):
        return any(ini <= t < ini + dur for ini, dur in lista)

    febres = janelas(FEBRES)
    altos, baixos = janelas(BATIMENTOS_ALTOS), janelas(BATIMENTOS_BAIXOS)
    escuros, madrugadas_acesas = janelas(ESCUROS_DE_DIA), janelas(LUZES_DE_MADRUGADA)
    condicoes = {tipo: _Condicao() for tipo in ("alerta_batimento_alto", "alerta_batimento_baixo", "alerta_ambiente_escuro",
                                                "alerta_luz_acesa_de_madrugada")}

    seq = 0
    temp_fora = temp_normal = 0
    temp_ativo = False
    luz_frias = 0
    luz_ativo = False

    def ms(t):
        return int((t - inicio).total_seconds() * 1000)

    def leitura(t, fonte, device, tipo, payload, origem=None):
        s.leituras.append({"instante_ingestao": t, "user_id": user_id, "device_id": device, "fonte": fonte,
                           "tipo_evento": tipo, "schema_version": SCHEMA_VERSION, "instante_origem": origem,
                           "conta_id": MARCADOR, "payload": payload})

    def evento_wokwi(t, tipo, extra, estado=None):
        nonlocal seq
        seq += 1
        base = {"schemaVersion": SCHEMA_VERSION, "eventType": tipo, "deviceId": device_wokwi, "entityId": ENTITY_ID,
                "eventTimeMs": ms(t), "sequence": seq}
        if estado is not None:
            base.update(value=extra["value"], valueMax=extra["valueMax"], unit="m/s2", state=estado)
        else:
            base.update(extra)
        base.update(user_id=user_id, source="wokwi")
        leitura(t, "wokwi", device_wokwi, tipo, base)
        return seq

    def evento_app(t, dinamica, lux, cct, seq_app):
        magnitude = round(GRAVIDADE + dinamica, 3)
        leitura(t, "app", device_app, "leitura_ambiente", {
            "schemaVersion": SCHEMA_VERSION, "device_id": device_app, "device_model": "Aparelho de demonstracao",
            "timestamp_envio": int(t.timestamp() * 1000),
            "acelerometro": {"magnitude": magnitude, "magnitude_max_janela": round(magnitude + 0.4, 3),
                             "amostras": 50, "janela_ms": 1000},
            "leitura_ambiente": {"schemaVersion": SCHEMA_VERSION, "device_id": device_app, "event_time": _iso(t),
                                 "luminosidade": lux, "cct": cct, "seq_num": seq_app}}, origem=t)

    def alerta(t, device, tipo, dados):
        # Na coluna `tipo` vai sem o prefixo "alerta_", como a analise grava; o prefixo fica so em `dados`.
        s.alertas.append({"instante": t, "user_id": user_id, "device_id": device, "tipo": tipo.removeprefix("alerta_"),
                          "mensagem": dados["mensagem"], "dados": {**dados, "sintetico": True},
                          "episodio_id": None, "schema_version": SCHEMA_VERSION})

    seq_app = 0
    for i in range(DIAS + 1):
        dia = hoje - timedelta(days=DIAS - i)
        meia = meia_noite_de(dia)
        rng = random.Random(f"{semente}|{user_id}|{dia.isoformat()}")
        passo = passo_denso_s if (hoje - dia).days < DIAS_DENSOS else passo_esparso_s
        luz_fria_hoje = rng.random() < 0.07
        for k in range(0, 86400 // passo):
            t = meia + timedelta(seconds=k * passo)
            # o gerador sorteia sempre na mesma ordem, entre ou nao no intervalo, para o dia ser estavel
            h = _hora_decimal(t, meia)
            acordado = 7 <= h < 21
            ruido = [rng.gauss(0, 1) for _ in range(8)]
            rajada, sentinela = rng.random() < 0.03, rng.random() < 0.005
            if t < inicio or t > fim_bruto:
                continue
            # atividade: o Wokwi manda a aceleracao dinamica; o app, a magnitude com a gravidade
            if acordado:
                dinamica_w = abs(1.6 + 1.0 * ruido[0]) + (rng.uniform(4, 9) if rajada else 0.0)
                dinamica_a = abs(1.8 + 1.2 * ruido[1])
            else:
                dinamica_w, dinamica_a = abs(0.25 + 0.15 * ruido[0]), abs(0.1 + 0.08 * ruido[1])
            valor = -1.0 if sentinela else round(min(dinamica_w, 40.0), 2)
            evento_wokwi(t, "imobilidade.leitura", {"value": valor, "valueMax": round(max(valor, 0) + 0.3, 2)},
                         estado="NORMAL")

            # temperatura corporal (uma casa decimal); a febre tem inicio e fim marcados
            temp = 36.3 + 0.25 * math.sin(2 * math.pi * (h - 10) / 24) + 0.08 * ruido[2]
            temp = min(max(temp, 35.9), 37.2)
            for ini, dur in febres:
                if ini <= t < ini + dur:
                    fase = (t - ini) / dur
                    temp = min(max(37.9 + 0.5 * math.sin(math.pi * fase) + 0.1 * ruido[3], 37.9), 39.0)
            temp = round(temp, 1)

            # batimento SIMULADO (como o do firmware): repouso com ritmo dia/noite e alguns episodios fora dos limiares
            if dentro(t, altos):
                bpm = min(max(124 + 3 * abs(ruido[6]), 121), 130)
            elif dentro(t, baixos):
                bpm = min(max(46 - 2 * abs(ruido[6]), 41), 49)
            else:
                bpm = min(max((76 + 6 * math.sin(2 * math.pi * (h - 9) / 24) if acordado else 62) + 3 * ruido[6], 53), 110)
            bpm = int(round(bpm))

            # luz do ESP32 (outro comodo, nao o do celular): claro de dia, escuro de madrugada, e alguns episodios
            if dentro(t, escuros):
                lux_e = min(max(18 + 6 * ruido[7], 3), 40)
            elif dentro(t, madrugadas_acesas):
                lux_e = max(220 + 25 * ruido[7], 90)
            elif HORA_INICIO_DIA <= h < HORA_FIM_DIA:
                lux_e = max(190 + 110 * math.sin(math.pi * (h - 8) / 10) + 20 * ruido[7], 70)
            elif h >= HORA_INICIO_MADRUGADA or h < HORA_FIM_MADRUGADA:
                lux_e = min(abs(1.5 * ruido[7]), 10)
            else:
                lux_e = max(85 + 15 * ruido[7], 20)
            lux_e = round(lux_e, 2)

            seq_t = evento_wokwi(t, "sinais.leitura", {"temperaturaCorporalC": temp, "batimentoBpm": bpm,
                                                       "luminosidadeLux": lux_e})
            hora_local = int(h)
            de_dia = HORA_INICIO_DIA <= hora_local < HORA_FIM_DIA
            de_madrugada = hora_local >= HORA_INICIO_MADRUGADA or hora_local < HORA_FIM_MADRUGADA
            base = {"deviceId": device_wokwi, "eventTimeMs": ms(t), "sequence": seq_t}
            if condicoes["alerta_batimento_alto"].confirma(bpm > LIMIAR_BATIMENTO_ALTO_BPM):
                alerta(t, device_wokwi, "alerta_batimento_alto", {
                    "tipo": "alerta_batimento_alto", **base, "batimentoBpm": bpm, "limiarBpm": LIMIAR_BATIMENTO_ALTO_BPM,
                    "mensagem": "Batimento acima do limite"})
            if condicoes["alerta_batimento_baixo"].confirma(bpm < LIMIAR_BATIMENTO_BAIXO_BPM):
                alerta(t, device_wokwi, "alerta_batimento_baixo", {
                    "tipo": "alerta_batimento_baixo", **base, "batimentoBpm": bpm, "limiarBpm": LIMIAR_BATIMENTO_BAIXO_BPM,
                    "mensagem": "Batimento abaixo do limite"})
            if condicoes["alerta_ambiente_escuro"].confirma(de_dia and lux_e < LUX_LIMIAR_ESCURO):
                alerta(t, device_wokwi, "alerta_ambiente_escuro", {
                    "tipo": "alerta_ambiente_escuro", **base, "luminosidadeLux": lux_e, "limiarLux": LUX_LIMIAR_ESCURO,
                    "horaLocal": hora_local, "mensagem": "Ambiente escuro durante o dia (sensor do ESP32)"})
            if condicoes["alerta_luz_acesa_de_madrugada"].confirma(de_madrugada and lux_e > LUX_LIMIAR_ACESO):
                alerta(t, device_wokwi, "alerta_luz_acesa_de_madrugada", {
                    "tipo": "alerta_luz_acesa_de_madrugada", **base, "luminosidadeLux": lux_e, "limiarLux": LUX_LIMIAR_ACESO,
                    "horaLocal": hora_local, "mensagem": "Luz acesa de madrugada (sensor do ESP32)"})
            if temp >= LIMIAR_TEMPERATURA_C:
                temp_fora, temp_normal = temp_fora + 1, 0
            else:
                temp_normal, temp_fora = temp_normal + 1, 0
                if temp_ativo and temp_normal >= LEITURAS_TEMPERATURA_PARA_REARMAR:
                    temp_ativo = False
            if temp_fora >= LEITURAS_TEMPERATURA_PARA_ALERTA and not temp_ativo:
                temp_ativo = True
                alerta(t, device_wokwi, "alerta_temperatura_corporal_alta", {
                    "tipo": "alerta_temperatura_corporal_alta", "deviceId": device_wokwi, "eventTimeMs": ms(t),
                    "sequence": seq_t, "temperaturaCorporalC": temp, "limiarC": LIMIAR_TEMPERATURA_C,
                    "mensagem": "Temperatura corporal acima do limite"})

            # luz: dia claro, tarde quente e, em alguns dias, luz fria entre 19 h e 23 h
            if 7 <= h < 18:
                lux = 350 + 250 * math.sin(math.pi * (h - 7) / 11) + 40 * ruido[4]
                cct = 5000 + 300 * ruido[5]
            elif 18 <= h < 23:
                lux, cct = 110 + 25 * ruido[4], 2700 + 150 * ruido[5]
                if luz_fria_hoje and 19 <= h < 23:
                    cct = 5600 + 200 * ruido[5]
            else:
                lux, cct = rng.uniform(0, 3), 2700.0
            lux, cct = round(max(lux, 0.0), 1), round(min(max(cct, 1000), 12000))
            seq_app += 1
            evento_app(t, dinamica_a, lux, cct, seq_app)
            noite = h >= HORA_INICIO_NOITE or h < HORA_FIM_NOITE
            if noite and cct > CCT_LIMIAR_FRIO:
                luz_frias += 1
                if luz_frias >= LEITURAS_LUZ_PARA_ALERTA and not luz_ativo:
                    luz_ativo = True
                    alerta(t, device_app, "alerta_luz_inadequada", {
                        "tipo": "alerta_luz_inadequada", "device_id": device_app, "event_time": _iso(t),
                        "luminosidade": lux, "cct": cct, "seq_num": seq_app,
                        "mensagem": f"Luz fria (CCT={cct}K) detectada durante a noite ({LEITURAS_LUZ_PARA_ALERTA} "
                                    "leituras consecutivas). Pode inibir a producao de melatonina do idoso."})
            else:
                luz_frias, luz_ativo = 0, False

    _episodios(s, user_id, device_wokwi, agora, hoje, semente, meia_noite_de, evento_wokwi, alerta)
    s.leituras.sort(key=lambda l: (l["instante_ingestao"], l["fonte"], l["tipo_evento"]))
    return s


def _episodios(s, user_id, device, agora, hoje, semente, meia_noite_de, evento_wokwi, alerta) -> None:
    """Episodios de queda ja encerrados, com as confirmacoes, o impacto no bruto e o alerta de imobilidade."""
    rng = random.Random(f"{semente}|{user_id}|episodios")
    for dias_atras, motivo, resultado in EPISODIOS:
        t0 = meia_noite_de(hoje - timedelta(days=dias_atras)) + timedelta(hours=rng.randint(9, 19), minutes=rng.randint(0, 59),
                                                                         seconds=rng.randint(0, 59))
        if t0 > agora - MARGEM_EPISODIO:
            continue
        ep_id, msg_id = _uuid(rng), _uuid(rng)
        if motivo == MOTIVO_A:       # o impacto e o repouso logo depois entram no bruto, como o firmware os enviaria
            for dt, v in ((-3, 28.0), (-2, 0.3), (-1, 0.2), (0, 0.2)):
                evento_wokwi(t0 + timedelta(seconds=dt), "imobilidade.leitura", {"value": v, "valueMax": v + 0.3},
                             estado="NORMAL")
        seq_alerta = evento_wokwi(t0, "imobilidade.decisao", {"value": 0.2, "valueMax": 0.5}, estado="ALERTA_IMOBILIDADE")
        alerta(t0, device, "alerta_imobilidade", {
            "tipo": "alerta_imobilidade", "device_id": device, "entity_id": ENTITY_ID,
            "event_time_ms": int(t0.timestamp() * 1000) % 2**32, "sequence": seq_alerta, "value": 0.2, "unit": "m/s2",
            "mensagem": f"Imobilidade confirmada para '{ENTITY_ID}' (magnitude=0.2 m/s2, sem confirmacao 'estou bem' "
                        "dentro do tempo de espera)."})
        duracao = 3.1 if resultado == "CONFIRMADO" else TIMEOUT_CONFIRMACAO_S + MARGEM_SERVIDOR_S
        fim = t0 + timedelta(seconds=duracao)
        s.episodios.append({"episodio_id": ep_id, "user_id": user_id, "device_id": device, "tipo": motivo,
                            "estado": "encerrado", "aberto_em": t0, "atualizado_em": fim, "encerrado_em": fim,
                            "motivo_encerramento": resultado,
                            "dados": {"timeout_s": TIMEOUT_CONFIRMACAO_S, "sintetico": True}})
        passos = [("episodio.aberto", 0.0, {"motivo": motivo}, None),
                  ("push.ack", 0.4, {"eventType": "push.ack", "state": "ATIVADO", "messageId": msg_id}, msg_id)]
        if resultado == "CONFIRMADO":
            passos.append(("confirmacao.resposta", 2.5, {"eventType": "confirmacao.resposta", "state": "ESTOU_BEM",
                                                         "messageId": msg_id}, msg_id))
        passos.append(("episodio.encerrado", duracao, {"resultado": resultado}, None))
        for tipo, dt, extra, mid in passos:
            instante = t0 + timedelta(seconds=dt)
            dados = {"timestamp": instante.isoformat(), "tipo": tipo, **extra, "episodeId": ep_id, "sintetico": True}
            s.confirmacoes.append({"instante": instante, "user_id": user_id, "tipo": tipo, "dados": dados,
                                   "episodio_id": ep_id, "message_id": mid, "schema_version": SCHEMA_VERSION})


# ===========================================================================
# Gravacao pelo Repo (papel da borda)
# ===========================================================================
def gravar(repo, s: Semente, lote: int = TAMANHO_LOTE) -> None:
    for i in range(0, len(s.leituras), lote):
        repo.gravar_leituras(s.leituras[i:i + lote])
    with repo.transacao() as tx:
        for e in s.episodios:
            tx.gravar_episodio(e)
        for a in s.alertas:
            tx.gravar_alerta(a)
        for c in s.confirmacoes:
            tx.gravar_confirmacao(c)


# ===========================================================================
# Operacoes administrativas (conexao psycopg autocommit, papel administrativo)
# ===========================================================================
def _tabelas_internas(conn) -> dict:
    return {v: f"{e}.{t}" for v, e, t in conn.execute(
        "SELECT view_name, materialization_hypertable_schema, materialization_hypertable_name "
        "FROM timescaledb_information.continuous_aggregates WHERE view_name IN ('resumo_hora', 'resumo_dia')").fetchall()}


def conectar_admin():
    import psycopg
    from . import config
    conn = psycopg.connect(config.dsn_admin(), autocommit=True)
    conn.execute("SET statement_timeout = '15min'")     # o padrao da conexao (5 s) e curto para apagar e atualizar 80 dias
    return conn


def _linha(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def limpar(conn, user_id: int) -> dict:
    """Apaga tudo do `user_id`, numa transacao so. Devolve quantas linhas sairam de cada lugar."""
    internas = _tabelas_internas(conn)
    saiu = {}
    with conn.transaction():
        for resumo in ("resumo_dia", "resumo_hora"):
            saiu[resumo] = conn.execute(f"DELETE FROM {internas[resumo]} WHERE user_id = %s", (user_id,)).rowcount
        for tabela in ("leituras", "alertas", "confirmacoes", "episodios"):
            saiu[tabela] = conn.execute(f"DELETE FROM {tabela} WHERE user_id = %s", (user_id,)).rowcount
    return saiu


def _inicio_do_bruto(conn):
    """Inicio do pedaco mais antigo de `leituras` (ou None): daqui para tras o bruto ja nao existe."""
    return _linha(conn, "SELECT min(range_start) FROM timescaledb_information.chunks WHERE hypertable_name = 'leituras'")[0]


def conferir_que_a_atualizacao_nao_apaga_outros(conn, user_id: int, inicio_novo: datetime) -> None:
    """Atualizar um resumo numa regiao sem bruto apaga o resumo dela. Se OUTRO usuario tem resumo onde o bruto ja sumiu e a
    semente vai atualizar, recusa antes de gravar qualquer coisa (saida: banco separado para a demonstracao)."""
    antigo = _inicio_do_bruto(conn) or datetime.now(timezone.utc)
    inicio_novo = inicio_novo.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    for resumo, coluna in (("resumo_hora", "hora"), ("resumo_dia", "dia")):
        if _linha(conn, f"SELECT 1 FROM {resumo} WHERE user_id <> %s AND {coluna} >= %s AND {coluna} < %s LIMIT 1",
                  (user_id, inicio_novo, antigo)):
            raise ErroSemente(
                "ha resumo de outro usuario em dias em que o bruto ja foi apagado; atualizar essa janela o apagaria. "
                "Use um banco separado para a demonstracao (FLOW_DB_NAME) e rode `migrar` nele.")


def atualizar_resumos(conn) -> tuple[datetime, datetime] | None:
    """Atualiza hora e dia do inicio do bruto existente ate agora (nunca antes dele: la o bruto sumiu e o resumo se perderia).
    Devolve a janela usada, ou None se nao ha bruto."""
    inicio = _inicio_do_bruto(conn)
    if inicio is None:
        return None
    fim = datetime.now(timezone.utc)
    for resumo in ("resumo_hora", "resumo_dia"):         # a hora primeiro: o dia e montado em cima dela
        conn.execute(f"CALL refresh_continuous_aggregate('{resumo}', %s, %s)", (inicio, fim))
    return inicio, fim


def aplicar_retencao(conn) -> None:
    """Roda agora o job de retencao de `leituras` (o mesmo que o TimescaleDB roda em segundo plano)."""
    achado = _linha(conn, "SELECT job_id FROM timescaledb_information.jobs "
                          "WHERE proc_name = 'policy_retention' AND hypertable_name = 'leituras'")
    if achado is None:
        raise ErroSemente("job de retencao de leituras nao encontrado (as migracoes foram aplicadas?)")
    conn.execute("CALL run_job(%s)", (achado[0],))


def camadas(conn) -> list[tuple]:
    """Contagens por camada (nunca valores): [(nome, linhas, mais_antigo, mais_novo)] do bruto e dos dois resumos."""
    saida = []
    for nome, coluna in (("leituras", "instante_ingestao"), ("resumo_hora", "hora"), ("resumo_dia", "dia")):
        n, antigo, novo = _linha(conn, f"SELECT count(*), min({coluna}), max({coluna}) FROM {nome}")
        saida.append((nome, n, antigo, novo))
    return saida


class ErroSemente(RuntimeError):
    pass


# ===========================================================================
# CLI (chamada por `python -m flow_db semente ...`)
# ===========================================================================
def _imprimir_camadas(conn) -> None:
    print("camada          linhas  mais antigo          mais novo")
    for nome, n, a, b in camadas(conn):
        fmt = lambda x: x.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M") if x else "-"  # noqa: E731
        print(f"{nome:<14} {n:>7}  {fmt(a):<19}  {fmt(b)}")


def executar(a) -> int:
    from . import config, conexao
    from .pg import Pg
    conn = conectar_admin()
    etapa = "inicio"
    try:
        print(f"banco: {config.nome_banco()}")
        if a.acao == "limpar":
            etapa = "limpeza"
            saiu = limpar(conn, a.user_id)
            print("removido: " + ", ".join(f"{k}={v}" for k, v in saiu.items()))
            print(f"user_id {a.user_id}: sem dados no banco (contas e sessoes nao foram tocadas).")
            return 0
        if a.acao == "camadas":
            etapa = "atualizacao dos resumos"
            print("janela atualizada: " + ("nenhuma (sem bruto)" if atualizar_resumos(conn) is None else "do inicio do bruto ate agora"))
            etapa = "retencao do bruto"
            aplicar_retencao(conn)
            _imprimir_camadas(conn)
            return 0
        agora = datetime.now(timezone.utc)
        s = gerar(a.user_id, a.device_id_wokwi, a.device_id_app, agora)
        etapa = "conferencia"
        conferir_que_a_atualizacao_nao_apaga_outros(conn, a.user_id, min(l["instante_ingestao"] for l in s.leituras))
        etapa = "limpeza previa"
        limpar(conn, a.user_id)
        etapa = "gravacao"
        pool = conexao.criar_pool()
        try:
            gravar(Pg(pool), s)
        finally:
            pool.close()
        etapa = "atualizacao dos resumos"
        atualizar_resumos(conn)
        if a.aplicar_retencao:
            etapa = "retencao do bruto"
            aplicar_retencao(conn)
        print("gravado: " + ", ".join(f"{k}={v}" for k, v in s.contagens().items()))
        _imprimir_camadas(conn)
        print("Dados SINTETICOS de demonstracao: nao apresente como dado real. Refaca a semente se passar de ~5 dias.")
        return 0
    except BaseException as e:  # noqa: BLE001  (diz em que estado ficou a conta e relanca)
        estado = {"inicio": "nada foi alterado", "conferencia": "nada foi alterado",
                  "limpeza previa": f"limpeza possivelmente parcial do user_id {getattr(a, 'user_id', '?')}",
                  "limpeza": "limpeza possivelmente parcial (a transacao desfaz o que nao terminou)",
                  "gravacao": f"user_id {getattr(a, 'user_id', '?')} com dados PARCIAIS e resumos sem atualizar",
                  "atualizacao dos resumos": "bruto gravado, resumos possivelmente desatualizados",
                  "retencao do bruto": "dados e resumos gravados, retencao nao aplicada"}.get(etapa, "desconhecido")
        print(f"interrompido na etapa '{etapa}' ({type(e).__name__}): {estado}. "
              "Rode `popular` de novo ou `limpar` para resolver.")
        if isinstance(e, ErroSemente):
            print(f"erro: {e}")
            return 1
        raise
    finally:
        conn.close()
