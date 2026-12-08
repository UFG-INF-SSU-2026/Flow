"""Repo sobre PostgreSQL. SQL parametrizado; nenhuma string de usuario vira SQL."""
from contextlib import contextmanager
from datetime import datetime
from typing import Sequence

from ._pg import PgBase, jsonb
from .repo import Repo


_METRICAS = ("temperatura_corporal", "batimento", "atividade", "luz")


class Pg(PgBase, Repo):
    def gravar_leituras(self, leituras: Sequence[dict]) -> int:
        if not leituras:
            return 0
        linhas = [(l["instante_ingestao"], l["user_id"], l["device_id"], l["fonte"], l.get("tipo_evento"),
                   l["schema_version"], l.get("instante_origem"), l.get("conta_id"), jsonb(l["payload"]))
                  for l in leituras]
        with self._cx() as conn, conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO leituras (instante_ingestao, user_id, device_id, fonte, tipo_evento, schema_version,"
                " instante_origem, conta_id, payload) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", linhas)
        return len(linhas)

    def ler_leituras_recentes(self, desde: datetime, antes_de: datetime | None = None, limite: int = 5000) -> list[dict]:
        params: list = [desde]
        filtro = ""
        if antes_de is not None:
            filtro = " AND instante_ingestao < %s"
            params.append(antes_de)
        params.append(limite)
        with self._cx() as conn:     # as mais recentes primeiro (DESC + LIMIT) e a ordem crescente de volta
            return conn.execute(
                "SELECT * FROM (SELECT * FROM leituras WHERE instante_ingestao >= %s" + filtro +
                " ORDER BY id DESC LIMIT %s) recentes ORDER BY id", params).fetchall()

    def listar_leituras(self, user_id: int | None = None, limite: int = 200) -> list[dict]:
        filtro, params = ("", []) if user_id is None else (" WHERE user_id = %s", [user_id])
        with self._cx() as conn:
            return conn.execute("SELECT * FROM leituras" + filtro + " ORDER BY instante_ingestao DESC, id DESC LIMIT %s",
                                params + [limite]).fetchall()

    def gravar_comando(self, c: dict) -> int | None:
        with self._cx() as conn:
            linha = conn.execute(
                "INSERT INTO comandos_push (criado_em, user_id, device_id, canal, message_id, tipo, payload, expira_em,"
                " episodio_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (message_id) DO NOTHING RETURNING id",
                (c["criado_em"], c["user_id"], c.get("device_id"), c["canal"], c["message_id"], c["tipo"],
                 jsonb(c["payload"]), c.get("expira_em"), c.get("episodio_id"))).fetchone()
        return None if linha is None else linha["id"]

    def gravar_alerta(self, a: dict) -> int:
        with self._cx() as conn:
            return conn.execute(
                "INSERT INTO alertas (instante, user_id, device_id, tipo, mensagem, dados, episodio_id, schema_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (a["instante"], a["user_id"], a.get("device_id"), a["tipo"], a.get("mensagem"),
                 jsonb(a.get("dados", {})), a.get("episodio_id"), a.get("schema_version"))).fetchone()["id"]

    def gravar_confirmacao(self, c: dict) -> int:
        with self._cx() as conn:
            return conn.execute(
                "INSERT INTO confirmacoes (instante, user_id, tipo, dados, episodio_id, message_id, schema_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (c["instante"], c["user_id"], c["tipo"], jsonb(c.get("dados", {})), c.get("episodio_id"),
                 c.get("message_id"), c.get("schema_version"))).fetchone()["id"]

    def gravar_episodio(self, e: dict) -> None:
        with self._cx() as conn:
            conn.execute(
                "INSERT INTO episodios (episodio_id, user_id, device_id, tipo, estado, aberto_em, atualizado_em,"
                " encerrado_em, motivo_encerramento, dados) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (episodio_id) DO UPDATE SET"
                " estado = EXCLUDED.estado, atualizado_em = EXCLUDED.atualizado_em,"
                " encerrado_em = COALESCE(EXCLUDED.encerrado_em, episodios.encerrado_em),"
                " motivo_encerramento = COALESCE(EXCLUDED.motivo_encerramento, episodios.motivo_encerramento),"
                " device_id = COALESCE(episodios.device_id, EXCLUDED.device_id),"
                " dados = episodios.dados || EXCLUDED.dados",
                (e["episodio_id"], e["user_id"], e.get("device_id"), e["tipo"], e["estado"], e["aberto_em"],
                 e["atualizado_em"], e.get("encerrado_em"), e.get("motivo_encerramento"), jsonb(e.get("dados", {}))))

    def gravar_estado_dispositivo(self, s: dict) -> None:
        with self._cx() as conn:
            conn.execute(
                "INSERT INTO estado_dispositivo (user_id, device_id, atualizado_em, versao_regra, estado)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (user_id, device_id) DO UPDATE SET"
                " atualizado_em = EXCLUDED.atualizado_em, versao_regra = EXCLUDED.versao_regra,"
                " estado = EXCLUDED.estado",
                (s["user_id"], s["device_id"], s["atualizado_em"], s["versao_regra"], jsonb(s["estado"])))

    def ler_estado_por_dispositivo(self, device_id: str) -> dict | None:
        with self._cx() as conn:
            return conn.execute("SELECT * FROM estado_dispositivo WHERE device_id = %s ORDER BY atualizado_em DESC LIMIT 1",
                                (device_id,)).fetchone()

    def listar_episodios_recentes(self, desde: datetime) -> list[dict]:
        with self._cx() as conn:
            return conn.execute("SELECT * FROM episodios WHERE estado <> 'encerrado' OR atualizado_em >= %s"
                                " ORDER BY aberto_em", (desde,)).fetchall()

    def listar_comandos_de_episodios(self, episodio_ids: Sequence[str]) -> list[dict]:
        ids = list(episodio_ids)
        if not ids:
            return []
        with self._cx() as conn:
            return conn.execute("SELECT id, episodio_id, message_id, tipo, criado_em, expira_em FROM comandos_push"
                                " WHERE episodio_id = ANY(%s) ORDER BY id", (ids,)).fetchall()

    def ultimas_comunicacoes(self, user_id: int, desde: datetime) -> list[dict]:
        with self._cx() as conn:
            linhas = conn.execute(
                "SELECT DISTINCT ON (device_id) device_id, fonte, instante_ingestao AS instante FROM leituras"
                " WHERE user_id = %s AND instante_ingestao >= %s ORDER BY device_id, instante_ingestao DESC, id DESC",
                (user_id, desde)).fetchall()
        return sorted(linhas, key=lambda c: c["instante"], reverse=True)

    def historico_do_usuario(self, user_id: int, desde: datetime, limite: int) -> dict[str, list[dict]]:
        with self._cx() as conn:
            alertas = conn.execute(
                "SELECT instante, device_id, tipo, mensagem, episodio_id FROM alertas"
                " WHERE user_id = %s AND instante >= %s ORDER BY instante DESC, id DESC LIMIT %s",
                (user_id, desde, limite)).fetchall()
            confirmacoes = conn.execute(
                "SELECT instante, tipo, episodio_id, dados FROM confirmacoes"
                " WHERE user_id = %s AND instante >= %s ORDER BY instante DESC, id DESC LIMIT %s",
                (user_id, desde, limite)).fetchall()
            episodios = conn.execute(
                "SELECT episodio_id, device_id, tipo, estado, aberto_em, atualizado_em, encerrado_em, motivo_encerramento"
                " FROM episodios WHERE user_id = %s AND (estado <> 'encerrado' OR atualizado_em >= %s)"
                " ORDER BY atualizado_em DESC LIMIT %s", (user_id, desde, limite)).fetchall()
        return {"alertas": alertas, "confirmacoes": confirmacoes, "episodios": episodios}

    def serie_agregada(self, user_id: int, inicio: datetime, fim: datetime, bucket_segundos: int) -> list[dict]:
        # Le so os resumos continuos, nunca `leituras`. Bucket de 1 dia: o resumo por dia, que ja e o dia local. Menor que
        # 1 dia: o resumo por hora, reagrupado com time_bucket a partir da meia-noite de America/Sao_Paulo (a mesma origem
        # de `inicio_do_bucket`). A media nao e gravada: e soma / contagem. A soma de bigint volta numeric, por isso o ::bigint.
        if bucket_segundos == 86400:
            colunas = ", ".join(f"{m}_contagem::bigint AS {m}_contagem, {m}_soma, {m}_minima, {m}_maxima" for m in _METRICAS)
            consulta = (f"SELECT dia AS instante, fonte, {colunas} FROM resumo_dia"
                        " WHERE user_id = %s AND dia >= %s AND dia < %s ORDER BY dia, fonte")
            params: list = [user_id, inicio, fim]
        else:
            colunas = ", ".join(f"sum({m}_contagem)::bigint AS {m}_contagem, sum({m}_soma) AS {m}_soma,"
                                f" min({m}_minima) AS {m}_minima, max({m}_maxima) AS {m}_maxima" for m in _METRICAS)
            consulta = (f"SELECT time_bucket(make_interval(secs => %s::double precision), hora, 'America/Sao_Paulo') AS instante,"
                        f" fonte, {colunas} FROM resumo_hora WHERE user_id = %s AND hora >= %s AND hora < %s"
                        " GROUP BY 1, 2 ORDER BY 1, 2")
            params = [bucket_segundos, user_id, inicio, fim]
        with self._cx() as conn:
            linhas = conn.execute(consulta, params).fetchall()
        serie = []
        for l in linhas:
            medidas = {m: ({"contagem": l[f"{m}_contagem"], "min": l[f"{m}_minima"],
                            "media": l[f"{m}_soma"] / l[f"{m}_contagem"], "max": l[f"{m}_maxima"]}
                           if l[f"{m}_contagem"] else None) for m in _METRICAS}
            if any(medidas.values()):
                serie.append({"instante": l["instante"], "fonte": l["fonte"], **medidas})
        return serie

    def ultimos_sinais(self, user_id: int, desde: datetime) -> dict | None:
        # As mesmas funcoes de validacao dos resumos (migracoes 0003 e 0007): so os dois campos saem do payload.
        with self._cx() as conn:
            return conn.execute(
                "SELECT instante, temperatura_corporal, batimento FROM ("
                " SELECT instante_ingestao AS instante, id,"
                "  temperatura_corporal_valida(fonte, tipo_evento, payload) AS temperatura_corporal,"
                "  batimento_valido(fonte, tipo_evento, payload) AS batimento"
                " FROM leituras WHERE user_id = %s AND instante_ingestao >= %s AND tipo_evento = 'sinais.leitura') s"
                " WHERE temperatura_corporal IS NOT NULL OR batimento IS NOT NULL"
                " ORDER BY instante DESC, id DESC LIMIT 1", (user_id, desde)).fetchone()

    def contar_alertas(self, user_id: int, inicio: datetime, fim: datetime, bucket_segundos: int) -> list[dict]:
        # Direto da tabela `alertas` (sem o limite de itens do historico), no mesmo bucket local da serie.
        with self._cx() as conn:
            return conn.execute(
                "SELECT time_bucket(make_interval(secs => %s::double precision), instante, 'America/Sao_Paulo') AS instante,"
                " tipo, count(*) AS contagem FROM alertas WHERE user_id = %s AND instante >= %s AND instante < %s"
                " GROUP BY 1, 2 ORDER BY 1, 2", (bucket_segundos, user_id, inicio, fim)).fetchall()

    def criar_conta(self, c: dict) -> bool:
        with self._cx() as conn:
            linha = conn.execute(
                "INSERT INTO contas (id, papel, user_ids, fontes, device_ids, hash, criada_em) VALUES (%s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (id) DO NOTHING RETURNING id",
                (c["id"], c["papel"], list(c["user_ids"]), list(c["fontes"]), list(c.get("device_ids") or []), c["hash"],
                 c["criada_em"])).fetchone()
        return linha is not None

    def buscar_conta(self, conta_id: str) -> dict | None:
        with self._cx() as conn:
            return conn.execute("SELECT * FROM contas WHERE id = %s", (conta_id,)).fetchone()

    def gravar_sessao(self, s: dict) -> None:
        with self._cx() as conn:
            conn.execute("INSERT INTO sessoes (token_hash, conta_id, fonte, device_id, expira_em)"
                         " VALUES (%s, %s, %s, %s, %s)",
                         (s["token_hash"], s["conta_id"], s.get("fonte"), s.get("device_id"), s["expira_em"]))

    def consumir_sessao(self, token_hash: str) -> dict | None:
        with self._cx() as conn:
            return conn.execute("DELETE FROM sessoes WHERE token_hash = %s RETURNING *", (token_hash,)).fetchone()

    def podar_sessoes(self, agora: datetime) -> int:
        with self._cx() as conn:
            return conn.execute("DELETE FROM sessoes WHERE expira_em <= %s", (agora,)).rowcount

    def podar_historico(self, corte: datetime) -> dict[str, int]:
        apagar = (("alertas", "instante < %s"), ("confirmacoes", "instante < %s"), ("comandos_push", "criado_em < %s"),
                  ("episodios", "estado = 'encerrado' AND atualizado_em < %s"))
        with self._cx() as conn:        # uma transacao: tudo ou nada
            return {tabela: conn.execute(f"DELETE FROM {tabela} WHERE {filtro}", (corte,)).rowcount
                    for tabela, filtro in apagar}

    @contextmanager
    def transacao(self):
        if self._conn is not None:      # ja dentro de uma transacao: reaproveita
            yield self
            return
        with self._pool.connection() as conn:   # commit ao sair; rollback se a excecao subir
            yield Pg(self._pool, conn)
