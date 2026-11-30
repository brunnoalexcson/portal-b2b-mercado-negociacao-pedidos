"""Regressão QA #43: mensagens publicadas completas e subconjunto consumido por Pedidos."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.contratos import validar_evento
from app.jsonio import loads

SERVICO = Path(__file__).resolve().parents[1]
REPO = Path(os.environ.get("PEDIDOS_RAIZ_REPO", SERVICO.parents[1]))
FIXTURES = Path(__file__).parent / "fixtures"
CONTRATOS = FIXTURES / "contratos" / "pedidos"
PRODUTORES = FIXTURES / "produtores"
TOPICOS = ("produto_cadastrado", "produto_atualizado", "fornecimento_criado")


def exemplo(topico):
    return loads((CONTRATOS / f"{topico}.exemplo.json").read_text(encoding="utf-8"))


def validar_schema(mensagem, caminho):
    schema = loads(caminho.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(mensagem)


@pytest.mark.parametrize("topico", TOPICOS)
def test_mensagem_canonica_valida_contrato_completo_do_produtor(topico):
    validar_schema(exemplo(topico), PRODUTORES / f"{topico}.schema.json")


@pytest.mark.parametrize("consumidor", ("pedidos", "mercado"))
@pytest.mark.parametrize("topico", TOPICOS)
def test_mensagem_canonica_valida_schema_dos_dois_consumidores(topico, consumidor):
    validar_schema(exemplo(topico), FIXTURES / "contratos" / consumidor / f"{topico}.schema.json")


@pytest.mark.parametrize("topico", TOPICOS)
def test_pedidos_consume_mensagem_completa_ignorando_campos_adicionais(topico):
    mensagem = exemplo(topico)
    mensagem["payload"]["campoFuturo"] = {"opcional": True}
    evento = validar_evento(topico, mensagem)
    assert evento["payload"]["produtoId"] == "35000000-0000-4000-8000-000000000001"
    assert "campoFuturo" not in evento["payload"]
    if topico.startswith("produto_"):
        assert evento["payload"]["tipoTransporte"] == "GRANEL"
        assert "categoria" not in evento["payload"]
    else:
        assert evento["payload"]["origem"] == {"cidade": "Rio Verde", "uf": "GO"}
        assert "preco" not in evento["payload"]


@pytest.mark.parametrize("topico", ("produto_cadastrado", "produto_atualizado"))
@pytest.mark.parametrize("peso", (None, 12))
def test_peso_nulo_ou_informado_valida_produtor_e_pedidos(topico, peso):
    mensagem = exemplo(topico)
    mensagem["payload"]["pesoUnitarioKg"] = peso
    validar_schema(mensagem, PRODUTORES / f"{topico}.schema.json")
    assert validar_evento(topico, mensagem)["payload"]["pesoUnitarioKg"] == peso


@pytest.mark.parametrize("grupo", ("ausente", None, "grupo-1"))
def test_grupo_opcional_do_produtor_e_ignorado_por_pedidos(grupo):
    mensagem = exemplo("fornecimento_criado")
    if grupo == "ausente":
        mensagem["payload"].pop("grupoId", None)
    else:
        mensagem["payload"]["grupoId"] = grupo
    validar_schema(mensagem, PRODUTORES / "fornecimento_criado.schema.json")
    assert "grupoId" not in validar_evento("fornecimento_criado", mensagem)["payload"]


def raiz_publicada():
    if "PEDIDOS_RAIZ_REPO" not in os.environ and not (REPO / "docs" / "pedidos").is_dir():
        pytest.skip("Execução standalone sem checkout: sincronismo requer PEDIDOS_RAIZ_REPO; contratos usam snapshots locais")
    assert (REPO / "docs" / "pedidos").is_dir(), "PEDIDOS_RAIZ_REPO deve apontar para o checkout real"
    return REPO


@pytest.mark.parametrize("topico", TOPICOS)
def test_exemplo_publicado_e_payload_da_esp_sao_os_mesmos_validados(topico):
    repo = raiz_publicada()
    publicado = loads((repo / "docs" / "pedidos" / "contratos" / f"{topico}.exemplo.json").read_text(encoding="utf-8"))
    assert publicado == exemplo(topico)
    validar_schema(publicado, PRODUTORES / f"{topico}.schema.json")
    for consumidor in ("pedidos", "mercado"):
        caminho = repo / "docs" / consumidor / "contratos" / f"{topico}.schema.json"
        validar_schema(publicado, caminho)
        assert loads(caminho.read_text(encoding="utf-8")) == loads(
            (FIXTURES / "contratos" / consumidor / caminho.name).read_text(encoding="utf-8"))
    esp = (repo / "docs" / "pedidos" / "requisitos.md").read_text(encoding="utf-8")
    anexo = esp.split("## Anexo A", 1)[1]
    bloco = re.search(r"`" + re.escape(topico) + r"` \(chave:.*?```json\s*(.*?)\s*```", anexo, re.S)
    assert bloco is not None, f"Exemplo {topico} ausente do Anexo A"
    assert loads(bloco.group(1)) == exemplo(topico)["payload"]


def test_gerador_reproduz_os_tres_exemplos_publicados(tmp_path):
    repo = raiz_publicada()
    gerador = repo / "services" / "pedidos-service" / "validacao" / "gerar_contratos.py"
    subprocess.run([sys.executable, str(gerador), str(tmp_path)],
                   check=True, capture_output=True, text=True)
    for topico in TOPICOS:
        gerado = loads((tmp_path / f"{topico}.exemplo.json").read_text(encoding="utf-8"))
        assert gerado == exemplo(topico)
        validar_schema(gerado, PRODUTORES / f"{topico}.schema.json")
