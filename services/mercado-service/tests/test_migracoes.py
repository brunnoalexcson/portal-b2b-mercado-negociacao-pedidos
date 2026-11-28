"""Issue #29: a prontidão exige a última migração; a constante não pode ficar para trás."""
import ast
from pathlib import Path

from app.adaptadores.postgres import VERSAO_MIGRACAO

VERSOES = Path(__file__).resolve().parent.parent / "migracoes" / "versions"


def _cabecalho(arquivo: Path) -> tuple[str, str | None]:
    valores = {}
    for no in ast.parse(arquivo.read_text(encoding="utf-8")).body:
        if isinstance(no, ast.Assign) and len(no.targets) == 1 and isinstance(no.targets[0], ast.Name):
            if no.targets[0].id in ("revision", "down_revision"):
                valores[no.targets[0].id] = ast.literal_eval(no.value)
    return valores["revision"], valores.get("down_revision")


def test_versao_exigida_pela_prontidao_e_a_ultima_migracao():
    revisoes = dict(_cabecalho(arquivo) for arquivo in VERSOES.glob("*.py"))
    assert revisoes, "nenhuma migração encontrada"
    anteriores = set(revisoes.values())
    cabecas = [revisao for revisao in revisoes if revisao not in anteriores]
    assert cabecas == [VERSAO_MIGRACAO]
