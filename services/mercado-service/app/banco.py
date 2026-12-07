"""Prepara o banco do Mercado fora da AWS (demonstração, CI e Compose do kit): `python -m app.banco`.

Na AWS quem cria `public.mercado` é o runner da Infra (migrations/*.sql do BDSD) e o Mercado não roda DDL.
Aqui, com a DSN de um usuário que cria tabelas (`MIGRATION_DATABASE_URL` ou `--dsn`):
- `--baseline <pasta>`: aplica o 01_estrutura.sql e o 02_carga_perfis.sql do BDSD quando `public.produto` não
  existe (volume antigo da demonstração, de antes do DG-73);
- aplica `banco/001_mercado.sql` quando `public.mercado` não existe;
- `--conceder <role>`: dá à role só o que o Mercado usa (DG-73): SELECT nas tabelas que ele lê e SELECT,
  INSERT, UPDATE e DELETE em `public.mercado`.
Rodar de novo não muda nada.
"""
import argparse
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

SQL_MERCADO = Path(__file__).resolve().parents[1] / "banco" / "001_mercado.sql"
LEITURA = ("produto", "fornecimento", "endereco", "demanda")
BASELINE = ("01_estrutura.sql", "02_carga_perfis.sql")


def _existe(conexao, tabela: str) -> bool:
    return conexao.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{tabela}",)).fetchone()[0]


def preparar(dsn: str, baseline: Path | None = None, conceder: tuple[str, ...] = ()) -> list[str]:
    """Devolve o que foi feito, para o log."""
    feito = []
    with psycopg.connect(dsn, autocommit=True) as conexao:
        if baseline is not None and not _existe(conexao, "produto"):
            for arquivo in BASELINE:
                conexao.execute((baseline / arquivo).read_text(encoding="utf-8"))
            feito.append(f"baseline do BDSD aplicado ({', '.join(BASELINE)})")
        if not _existe(conexao, "mercado"):
            conexao.execute(SQL_MERCADO.read_text(encoding="utf-8"))
            feito.append("public.mercado criada")
        for role in conceder:
            nome = sql.Identifier(role)
            conexao.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(nome))
            conexao.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier("public", tabela) for tabela in LEITURA), nome))
            conexao.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON public.mercado TO {}").format(nome))
            feito.append(f"permissões do Mercado concedidas a {role}")
    return feito


def main(argumentos=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dsn", default=os.environ.get("MIGRATION_DATABASE_URL"))
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--conceder", action="append", default=[])
    opcoes = parser.parse_args(argumentos)
    if not opcoes.dsn:
        parser.error("informe --dsn ou MIGRATION_DATABASE_URL")
    for passo in preparar(opcoes.dsn, opcoes.baseline, tuple(opcoes.conceder)) or ["nada a fazer"]:
        print(f"app.banco: {passo}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
