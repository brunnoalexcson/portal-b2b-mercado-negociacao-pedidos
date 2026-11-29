"""Tela de teste da Negociação, só para a demonstração (serviço `portal` do compose.demo.yml).

Entrega as páginas de demo/web, faz o papel do Mercado e do Pedidos publicando os eventos do popular.py e repassa
as chamadas à API com um token de teste do perfil escolhido. Não há login: o perfil vem no cabeçalho X-Perfil.
"""
import asyncio
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from demo import popular

# sufixo fixo: as empresas continuam as mesmas depois de reiniciar a tela, e as diretas abertas seguem visíveis
popular.SUFIXO = "portal"
popular.COMPRADOR, popular.OUTRO = "comprador-a-portal", "comprador-b-portal"
popular.FORNECEDOR, popular.FORNECEDOR_A = "fornecedor-x-portal", "fornecedor-a-portal"
popular.FORNECEDOR_B = "fornecedor-b-portal"

PERFIS = {
    "comprador-a": (popular.COMPRADOR, "BUYER"),
    "comprador-b": (popular.OUTRO, "BUYER"),
    "fornecedor-x": (popular.FORNECEDOR, "SUPPLIER"),
    "fornecedor-a": (popular.FORNECEDOR_A, "SUPPLIER"),
}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/demo/cenarios/{tipo}")
def criar_cenario(tipo: Literal["direta", "compra-imediata", "leilao", "leilao-curto"]):
    """Publica o que o Mercado publicaria. A negociação aparece na API alguns instantes depois."""
    negociacao_id = str(uuid4())
    if tipo.startswith("leilao"):
        # o leilão curto encerra em 2 minutos, para dar tempo de ver o fechamento
        mensagem = popular.leilao(negociacao_id, 2 if tipo == "leilao-curto" else 120)
    else:
        mensagem = popular.direta(negociacao_id, tipo == "compra-imediata")
    asyncio.run(popular.publicar(mensagem))
    return {"negociacaoId": negociacao_id}


class Reserva(BaseModel):
    negociacaoId: str
    situacao: Literal["CONFIRMADA", "RECUSADA"]
    fornecimentoId: str | None = None


@app.post("/demo/reservas")
def responder_reserva(reserva: Reserva):
    """Responde a reserva como o Pedidos responderia."""
    try:
        popular.responder(reserva.situacao, reserva.negociacaoId, reserva.fornecimentoId)
    except TimeoutError:
        raise HTTPException(404, "Não há pedido temporário para esta negociação.") from None
    return {"situacao": reserva.situacao}


@app.api_route("/api/v1/negociacoes{resto:path}", methods=["GET", "POST"])
async def repassar(resto: str, request: Request):
    perfil = PERFIS.get(request.headers.get("x-perfil", ""))
    if perfil is None:
        raise HTTPException(400, "Perfil de demonstração desconhecido.")
    cabecalhos = {nome: valor for nome, valor in request.headers.items()
                  if nome in ("content-type", "idempotency-key")}
    async with httpx.AsyncClient(timeout=10) as cliente:
        emitido = await cliente.post(f"{popular.IDENTITY}/token",
                                     params={"empresa": perfil[0], "escopo": perfil[1], "minutos": 5})
        emitido.raise_for_status()
        cabecalhos["authorization"] = f"Bearer {emitido.json()['access_token']}"
        resposta = await cliente.request(request.method, f"{popular.API}/api/v1/negociacoes{resto}",
                                         params=request.query_params, content=await request.body(),
                                         headers=cabecalhos)
    return Response(resposta.content, resposta.status_code, media_type=resposta.headers.get("content-type"))


app.mount("/", StaticFiles(directory=Path(__file__).with_name("web"), html=True), name="web")
