"""
Interface unica de acesso ao banco. Quem usa so conhece isto, nunca SQL.

Convencoes: instantes sao datetime com fuso (UTC); os dicts de entrada tem as chaves das colunas (ver pg.py).
`transacao()` agrupa varias escritas numa so: tudo ou nada.
"""
from abc import ABC, abstractmethod
from contextlib import AbstractContextManager
from datetime import datetime, timedelta, timezone
from typing import Sequence

# Os buckets do resumo contam a partir da meia-noite de America/Sao_Paulo (UTC-3; o Brasil nao tem horario de verao desde
# 2019, o mesmo pressuposto do resumo por dia do banco). Assim um bucket de 1 dia e um dia civil local e os de 6 h e 12 h
# cabem dentro dele.
FUSO_DOS_BUCKETS = timezone(timedelta(hours=-3))


def inicio_do_bucket(instante: datetime, bucket_segundos: int) -> datetime:
    """O inicio (em UTC) do bucket que contem `instante`. `bucket_segundos` e multiplo de 1 hora e divide 1 dia (3600, 21600,
    43200, 86400...); ValueError se nao for. Serve ao banco falso e a quem monta a grade do resumo: um so lugar define o limite."""
    if bucket_segundos < 3600 or bucket_segundos % 3600 or 86400 % bucket_segundos:
        raise ValueError(f"bucket invalido: {bucket_segundos!r} s (multiplo de 1 hora que divide 1 dia)")
    local = instante.astimezone(FUSO_DOS_BUCKETS)
    meia_noite = local.replace(hour=0, minute=0, second=0, microsecond=0)
    passados = int((local - meia_noite).total_seconds()) // bucket_segundos
    return (meia_noite + timedelta(seconds=passados * bucket_segundos)).astimezone(timezone.utc)


def grade_de_buckets(inicio: datetime, fim: datetime, bucket_segundos: int) -> list[datetime]:
    """Os inicios de todos os buckets de [inicio, fim), em ordem crescente. `inicio` e `fim` ja alinhados (ver inicio_do_bucket)."""
    grade, atual = [], inicio
    while atual < fim:
        grade.append(atual)
        atual += timedelta(seconds=bucket_segundos)
    return grade


class Repo(ABC):
    # ---- leituras ----
    @abstractmethod
    def gravar_leituras(self, leituras: Sequence[dict]) -> int:
        """Um lote numa transacao so. Chaves: instante_ingestao, user_id, device_id, fonte, tipo_evento, schema_version,
        instante_origem, conta_id, payload. Devolve quantas linhas gravou."""

    @abstractmethod
    def ler_leituras_recentes(self, desde: datetime, antes_de: datetime | None = None, limite: int = 5000) -> list[dict]:
        """As leituras mais recentes com instante_ingestao >= desde (e < antes_de, se dado), ate `limite` (as MAIS
        RECENTES, se houver mais), em ordem crescente de id. Serve a reconstruir o estado da analise."""

    @abstractmethod
    def listar_leituras(self, user_id: int | None = None, limite: int = 200) -> list[dict]:
        """As `limite` leituras mais recentes (instante_ingestao e id, do mais novo para o mais velho), so do `user_id` se
        dado. Serve a rota de depuracao GET /dados; nao reconstrui estado (para isso, ler_leituras_recentes)."""

    # ---- decisoes ----
    @abstractmethod
    def gravar_comando(self, comando: dict) -> int | None:
        """Chaves: criado_em, user_id, device_id, canal, message_id, tipo, payload, expira_em, episodio_id. Devolve o id,
        ou None se o message_id ja existia (nada e regravado)."""

    @abstractmethod
    def gravar_alerta(self, alerta: dict) -> int:
        """Chaves: instante, user_id, device_id, tipo, mensagem, dados, episodio_id, schema_version."""

    @abstractmethod
    def gravar_confirmacao(self, confirmacao: dict) -> int:
        """Chaves: instante, user_id, tipo, dados, episodio_id, message_id, schema_version."""

    @abstractmethod
    def gravar_episodio(self, episodio: dict) -> None:
        """Upsert por episodio_id. Chaves: episodio_id, user_id, device_id, tipo, estado, aberto_em, atualizado_em,
        encerrado_em, motivo_encerramento, dados. No conflito: atualiza estado/atualizado_em, preserva encerrado_em e
        motivo ja gravados quando o novo vier vazio, e funde `dados`."""

    @abstractmethod
    def gravar_estado_dispositivo(self, estado: dict) -> None:
        """Upsert por (user_id, device_id). Chaves: user_id, device_id, atualizado_em, versao_regra, estado."""

    # ---- consultas ----
    @abstractmethod
    def ler_estado_por_dispositivo(self, device_id: str) -> dict | None:
        """O estado gravado para `device_id` (o atualizado por ultimo, se mais de um usuario o usar), ou None.
        A rota /estado/<device_id> nao sabe o usuario."""

    @abstractmethod
    def listar_episodios_recentes(self, desde: datetime) -> list[dict]:
        """Episodios abertos (de qualquer idade) e os atualizados desde `desde`, em ordem de aberto_em."""

    @abstractmethod
    def listar_comandos_de_episodios(self, episodio_ids: Sequence[str]) -> list[dict]:
        """Comandos de push dos episodios dados, em ordem de id (campos: id, episodio_id, message_id, tipo, criado_em,
        expira_em). Devolve os `message_id` que ligam a resposta do dispositivo ao episodio."""

    @abstractmethod
    def ultimas_comunicacoes(self, user_id: int, desde: datetime) -> list[dict]:
        """A leitura mais recente de cada dispositivo do `user_id` com instante_ingestao >= desde: so device_id, fonte e
        instante (o de ingestao), nunca o payload (a localizacao do app vai nele). Mais recente primeiro."""

    @abstractmethod
    def historico_do_usuario(self, user_id: int, desde: datetime, limite: int) -> dict[str, list[dict]]:
        """{"alertas", "confirmacoes", "episodios"} do `user_id`, cada lista com ate `limite` itens, mais recentes primeiro:
        alertas e confirmacoes com instante >= desde; episodios abertos (de qualquer idade) ou atualizados desde `desde`.
        So as colunas de resumo: alertas (instante, device_id, tipo, mensagem, episodio_id), confirmacoes (instante, tipo,
        episodio_id, dados) e episodios (episodio_id, device_id, tipo, estado, aberto_em, atualizado_em, encerrado_em,
        motivo_encerramento)."""

    @abstractmethod
    def serie_agregada(self, user_id: int, inicio: datetime, fim: datetime, bucket_segundos: int) -> list[dict]:
        """Resumo das leituras do `user_id` com instante_ingestao em [inicio, fim), em buckets de `bucket_segundos` (ver
        inicio_do_bucket; `inicio` e `fim` alinhados a ele). Uma linha por (bucket, fonte) que tenha algum valor valido, em ordem
        crescente de `instante` (inicio do bucket, UTC) e depois de `fonte`: {instante, fonte, temperatura_corporal, batimento,
        atividade, luz}. Cada metrica e None (sem valor valido naquele bucket e fonte) ou {contagem, min, media, max}. Bucket sem dado nao
        aparece: quem monta a resposta completa a grade. Um valor fora da faixa plausivel ou de tipo errado nao conta.
        Metricas (as fontes dizem o que cada uma mede, por isso a fonte volta junto):
          temperatura_corporal (C): so wokwi, `sinais.leitura`, campo temperaturaCorporalC entre 30 e 43;
          batimento (bpm): so wokwi, `sinais.leitura`, campo batimentoBpm entre 30 e 220 (o do ESP32 e simulado);
          atividade (aceleracao dinamica, m/s2): wokwi = `value` de `imobilidade.leitura`, de 0 a 160 (o sentinela -1 fica
            de fora); app = |modulo de acelerometro.magnitude - 9,81|, com o modulo de 0 a 160;
          luz (lux): app = leitura_ambiente.luminosidade >= 0; wokwi = luminosidadeLux de `sinais.leitura`, >= 0. Cada fonte
            mede um lugar: as duas nunca se misturam (a linha e por fonte).
        Nunca le nem devolve o bloco `localizacao` nem o payload."""

    @abstractmethod
    def ultimos_sinais(self, user_id: int, desde: datetime) -> dict | None:
        """O `sinais.leitura` mais recente do `user_id` (instante_ingestao >= desde) que tenha temperatura corporal ou batimento
        valido (as mesmas faixas de serie_agregada): {instante, temperatura_corporal, batimento}, cada valor None se invalido ou
        ausente naquele evento. None se nao houver. Nunca le o payload alem desses dois campos."""

    @abstractmethod
    def contar_alertas(self, user_id: int, inicio: datetime, fim: datetime, bucket_segundos: int) -> list[dict]:
        """Alertas do `user_id` com instante em [inicio, fim), contados por bucket (o mesmo de serie_agregada) e por tipo:
        [{instante, tipo, contagem}], em ordem crescente de `instante` e depois de `tipo`; so as combinacoes que ocorreram.
        Conta todos os alertas do intervalo (sem o limite de itens do historico)."""

    # ---- contas e sessoes de login ----
    @abstractmethod
    def criar_conta(self, conta: dict) -> bool:
        """Chaves: id, papel, user_ids (lista de int), fontes (lista de str), device_ids (lista de str; opcional, vazia se
        ausente), hash, criada_em. Devolve False, sem gravar nada, se ja existe uma conta com esse id."""

    @abstractmethod
    def buscar_conta(self, conta_id: str) -> dict | None:
        """A conta (mesmas chaves de criar_conta) ou None."""

    @abstractmethod
    def gravar_sessao(self, sessao: dict) -> None:
        """Chaves: token_hash, conta_id, fonte, device_id, expira_em."""

    @abstractmethod
    def consumir_sessao(self, token_hash: str) -> dict | None:
        """Uso unico e atomico: devolve a sessao e a apaga na mesma operacao (vencida ou nao), ou None se nao existe."""

    @abstractmethod
    def podar_sessoes(self, agora: datetime) -> int:
        """Apaga as sessoes com expira_em <= agora. Devolve quantas."""

    @abstractmethod
    def podar_historico(self, corte: datetime) -> dict[str, int]:
        """Retencao das tabelas comuns que crescem, numa transacao so: apaga `alertas` e `confirmacoes` com instante < corte,
        `comandos_push` com criado_em < corte e `episodios` ENCERRADOS com atualizado_em < corte (episodio aberto nunca sai).
        Devolve quantas linhas saíram de cada tabela. `leituras` fica de fora: a politica do TimescaleDB cuida dela."""

    @abstractmethod
    def transacao(self) -> AbstractContextManager["Repo"]:
        """with repo.transacao() as tx: ... commit ao sair; qualquer excecao desfaz tudo."""

    def fechar(self) -> None:
        pass
