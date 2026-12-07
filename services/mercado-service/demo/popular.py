"""Popula a demonstração: grava no public do Banco 4 empresas com endereço, 1 produto, 2 ofertas e 2 demandas
(demanda > oferta), como Identity, Produtos, Fornecimento e Demanda gravam, publica os eventos deles no Kafka e imprime
os IDs, corpos prontos para o /docs e um token de 2 h para cada empresa.

DG-73: o Mercado lê produto, oferta e demanda do public; o evento só avisa que algo mudou. Por isso a carga grava no
public antes de publicar (com MERCADO_DEMO_ADMIN_URL, um usuário que grava nessas tabelas).

Roda na imagem de teste pelo Compose: serviço `popular` do compose.demo.yml."""
import asyncio
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
from aiokafka import AIOKafkaProducer

from app.jsonio import dumps, instante
from tests.publico import Publico

API = os.getenv("MERCADO_API_URL", "http://gateway:8080")
IDENTITY = os.getenv("MERCADO_IDENTITY_URL", "http://identity:8000")
KAFKA = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "broker:9092")
ADMIN = os.getenv("MERCADO_DEMO_ADMIN_URL", "")
D = Decimal

SUFIXO = uuid4().hex[:12]


def uid(tipo: str) -> str:
    """UUID da execução (DG-71): o tipo nos 8 primeiros dígitos e o sufixo da execução nos 12 últimos."""
    return f"{tipo}-0000-4000-8000-{SUFIXO}"


EMPRESAS = {
    "Comprador A": (uid("30000001"), "BUYER"),
    "Comprador B": (uid("30000004"), "BUYER"),
    "Fornecedor X": (uid("30000002"), "SUPPLIER"),
    "Fornecedor Y": (uid("30000003"), "SUPPLIER"),
}
COMP_A, COMP_B = EMPRESAS["Comprador A"][0], EMPRESAS["Comprador B"][0]
FORN_X, FORN_Y = EMPRESAS["Fornecedor X"][0], EMPRESAS["Fornecedor Y"][0]
PRODUTO = uid("35000001")
OFERTA_X, OFERTA_Y = uid("34000001"), uid("34000002")
DEMANDA_A, DEMANDA_B = uid("36000001"), uid("36000002")


def agora() -> str:
    return instante(datetime.now(timezone.utc))


def evento(topico, fonte, agregado, payload):
    return topico, agregado, {
        "eventId": str(uuid4()), "eventType": topico, "eventVersion": "1.0", "timestamp": agora(),
        "source": fonte, "correlationId": f"demo-{SUFIXO}", "aggregateId": agregado, "payload": payload}


def oferta(oferta_id, fornecedor, preco, quantidade, cidade):
    return evento("fornecimento_criado", "fornecimentos-service", oferta_id, {
        "fornecimentoId": oferta_id, "fornecedorId": fornecedor, "produtoId": PRODUTO, "unidade": "TON",
        "preco": D(preco), "quantidadeDisponivel": D(quantidade), "origem": {"cidade": cidade, "uf": "GO"},
        "criadoEm": agora()})


def demanda(demanda_id, comprador, quantidade, preco_maximo, cidade):
    return evento("demanda_criada", "demanda-service", demanda_id, {
        "demandaId": demanda_id, "compradorId": comprador, "produtoId": PRODUTO, "unidade": "TON",
        "quantidade": D(quantidade), "precoMaximo": None if preco_maximo is None else D(preco_maximo),
        "destino": {"cidade": cidade, "uf": "GO"}, "prazoDesejado": None, "tipo": "UNICA", "criadoEm": agora()})


CIDADES = {FORN_X: "Rio Verde", FORN_Y: "Jataí", COMP_A: "Anápolis", COMP_B: "Goiânia"}


def gravar_no_public():
    """O que os donos gravam antes de publicar: empresas e endereços (Identity), produto, ofertas e demandas."""
    publico = Publico(ADMIN)
    for nome, (empresa, _) in EMPRESAS.items():
        publico.empresa(empresa, f"{nome} (demo {SUFIXO})")
        publico.endereco(empresa, {"cidade": CIDADES[empresa], "uf": "GO"})
    publico.produto(PRODUTO, "Milho em grão", "TON")
    publico.fornecimento(OFERTA_X, FORN_X, PRODUTO, "8.00", 60)
    publico.fornecimento(OFERTA_Y, FORN_Y, PRODUTO, "7.50", 40)
    publico.demanda(DEMANDA_A, COMP_A, PRODUTO, 50, preco_maximo="9.00")
    publico.demanda(DEMANDA_B, COMP_B, PRODUTO, 80)


EVENTOS = [
    evento("produto_cadastrado", "produtos-service", PRODUTO, {
        "produtoId": PRODUTO, "nome": "Milho em grão", "unidade": "TON", "cadastradoEm": agora()}),
    oferta(OFERTA_X, FORN_X, "8.00", "60", "Rio Verde"),
    oferta(OFERTA_Y, FORN_Y, "7.50", "40", "Jataí"),
    demanda(DEMANDA_A, COMP_A, "50", "9.00", "Anápolis"),
    demanda(DEMANDA_B, COMP_B, "80", None, "Goiânia"),
]


async def publicar():
    produtor = AIOKafkaProducer(bootstrap_servers=KAFKA, acks="all")
    await produtor.start()
    try:
        for topico, chave, mensagem in EVENTOS:
            await produtor.send_and_wait(topico, dumps(mensagem).encode(), key=chave.encode())
    finally:
        await produtor.stop()


def token(empresa, escopo, minutos=120):
    resposta = httpx.post(f"{IDENTITY}/token", params={"empresa": empresa, "escopo": escopo, "minutos": minutos},
                          timeout=5)
    resposta.raise_for_status()
    return resposta.json()["access_token"]


def esperar(condicao, limite, descricao):
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        try:
            resultado = condicao()
            if resultado:
                return resultado
        except httpx.HTTPError:
            pass
        time.sleep(1)
    sys.exit(f"Tempo esgotado esperando {descricao}.")


def main():
    if not ADMIN:
        sys.exit("Informe MERCADO_DEMO_ADMIN_URL: a carga grava no public como os outros serviços (DG-73).")
    esperar(lambda: httpx.get(f"{API}/health/ready", timeout=3).status_code == 200, 120, "o /health/ready")
    gravar_no_public()
    asyncio.run(publicar())
    leitura = token(COMP_A, "BUYER", 5)

    def balanco_com_sugestao():
        dados = httpx.get(f"{API}/api/v1/mercado/produtos/{PRODUTO}/balanco", timeout=5,
                          headers={"Authorization": f"Bearer {leitura}"}).json()
        return dados if dados.get("sugestaoId") and dados.get("demandaTotal") == 130 else None

    balanco = esperar(balanco_com_sugestao, 60, "a sugestão de leilão")
    tokens = {nome: token(empresa, escopo) for nome, (empresa, escopo) in EMPRESAS.items()}

    linha = "=" * 78
    print(f"\n{linha}\nCENÁRIO DA DEMONSTRAÇÃO (sufixo {SUFIXO})\n{linha}")
    print(f"Produto ............ {PRODUTO}  (Milho em grão, TON)")
    print(f"Oferta X ........... {OFERTA_X}  ({FORN_X}, 8.00 x 60, Rio Verde/GO)")
    print(f"Oferta Y ........... {OFERTA_Y}  ({FORN_Y}, 7.50 x 40, Jataí/GO)")
    print(f"Demanda A .......... {DEMANDA_A}  ({COMP_A}, 50, máximo 9.00)")
    print(f"Demanda B .......... {DEMANDA_B}  ({COMP_B}, 80, sem máximo)")
    print(f"Balanço ............ oferta {balanco['ofertaTotal']} x demanda {balanco['demandaTotal']} "
          f"-> {balanco['situacao']}")
    print(f"Sugestão de leilão . {balanco['sugestaoId']}")
    print(f"\n{linha}\nCORPOS PARA O /docs\n{linha}")
    print(f"Direta (Comprador A): {{\"demandaId\": \"{DEMANDA_A}\", \"fornecimentoId\": \"{OFERTA_Y}\", "
          f"\"quantidade\": 10, \"compraImediata\": true}}")
    print(f"Aceite (Fornecedor X): {{\"fornecimentoId\": \"{OFERTA_X}\", \"quantidade\": 60, "
          f"\"duracaoLeilaoHoras\": 48}}")
    print(f"Aceite (Fornecedor Y): {{\"fornecimentoId\": \"{OFERTA_Y}\", \"quantidade\": 40}}")
    print(f"\n{linha}\nTOKENS (válidos por 2 h; cole no Authorize do /docs, sem a palavra Bearer)\n{linha}")
    for nome, (empresa, escopo) in EMPRESAS.items():
        print(f"\n{nome} ({empresa}, {escopo}):\n{tokens[nome]}")
    print()


if __name__ == "__main__":
    main()
