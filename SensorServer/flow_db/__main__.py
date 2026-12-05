"""CLI: python -m flow_db {migrar|status|semente ...}. Carrega SensorServer/.env (via comum/const.py).

Roda com o papel ADMINISTRATIVO (FLOW_DB_ADMIN_USER e FLOW_DB_ADMIN_PASSWORD): e o unico ponto de entrada do projeto cujo
ambiente recebe essas variaveis. `migrar` aplica as migracoes e garante o papel `flow_borda` (a borda nunca tem DDL).
`semente` (popular, limpar, camadas) grava e remove dados SINTETICOS de demonstracao; so roda quando chamado (ver semente.py).
"""
import argparse
import os
import sys

os.environ["FLOW_SERVICO"] = "admin"     # ANTES do import abaixo: comum/const.py decide aqui se traz FLOW_DB_ADMIN_*

from comum import const  # noqa: F401  (efeito colateral: carrega o .env; variavel de ambiente do terminal vence)

from . import config, migracoes


def _status() -> int:
    import psycopg
    from .conexao import versao_aplicada
    with psycopg.connect(config.dsn_admin(), autocommit=True, row_factory=psycopg.rows.dict_row) as conn:
        atual = versao_aplicada(conn)
    print(f"migracao aplicada: {atual} (disponivel: {migracoes.ultima_disponivel()})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m flow_db")
    sub = ap.add_subparsers(dest="comando", required=True)
    sub.add_parser("migrar")
    sub.add_parser("status")
    sem = sub.add_parser("semente", help="dados sinteticos de demonstracao (a mao; nada os dispara sozinho)")
    acoes = sem.add_subparsers(dest="acao", required=True)
    pop = acoes.add_parser("popular")
    pop.add_argument("--user-id", type=int, required=True)
    pop.add_argument("--device-id-wokwi", required=True, help="o DEVICE_ID do firmware")
    pop.add_argument("--device-id-app", required=True, help="o device_id do celular da demonstracao")
    pop.add_argument("--aplicar-retencao", action="store_true", help="depois de atualizar os resumos, apaga o bruto com mais de 14 dias")
    acoes.add_parser("limpar").add_argument("--user-id", type=int, required=True)
    acoes.add_parser("camadas")
    a = ap.parse_args(argv)
    try:
        if a.comando == "semente":
            from . import semente
            return semente.executar(a)
        if a.comando == "migrar":
            feitas = migracoes.aplicar()
            print("migracoes aplicadas: " + (", ".join(f"{v:04d}" for v in feitas) if feitas else "nenhuma (em dia)"))
            migracoes.garantir_papel_borda()
            print(f"papel da borda garantido: {config.usuario()} (sem DDL)")
        else:
            return _status()
    except (config.ConfigBanco, migracoes.MigracaoInvalida) as e:
        print(f"erro: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001  (erro de conexao etc.: mensagem curta, sem senha)
        print(f"erro: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
