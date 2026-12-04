"""O contrato do Repo contra o PostgreSQL real (a mesma bateria roda no banco falso em tests/unit/test_repo_contrato.py)."""
import pytest

import _contrato_repo as contrato

pytestmark = pytest.mark.banco


@pytest.mark.parametrize("caso", contrato.TODOS, ids=lambda f: f.__name__)
def test_contrato(repo, caso):
    caso(repo)


class _RepoQueMaterializa:
    """O Repo real, mas que materializa os resumos da janela antes de cada `serie_agregada`: quem os atualiza e o job do
    TimescaleDB (papel administrativo), nao a borda. O resto vai direto ao `Repo` (que roda como `flow_borda`)."""

    def __init__(self, repo, atualizar):
        self._repo, self._atualizar = repo, atualizar

    def __getattr__(self, nome):
        return getattr(self._repo, nome)

    def serie_agregada(self, user_id, inicio, fim, bucket_segundos):
        self._atualizar(inicio, fim)
        return self._repo.serie_agregada(user_id, inicio, fim, bucket_segundos)


@pytest.mark.parametrize("caso", contrato.RESUMO, ids=lambda f: f.__name__)
def test_contrato_do_resumo(repo, atualizar_resumos, caso):
    caso(_RepoQueMaterializa(repo, atualizar_resumos))


def test_lote_com_linha_invalida_nao_grava_nenhuma(repo):
    import psycopg
    contrato.lote_com_linha_invalida_nao_grava_nenhuma(repo, psycopg.errors.CheckViolation)


def test_versao_do_esquema_atende_ao_que_o_codigo_exige(pool):
    from flow_db import conexao, versao
    assert conexao.verificar_versao_minima(pool, versao.MIGRACAO_MINIMA) >= versao.MIGRACAO_MINIMA
