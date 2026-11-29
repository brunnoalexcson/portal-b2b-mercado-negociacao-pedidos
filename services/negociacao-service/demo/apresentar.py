"""Percorre o roteiro de apresentação do README etapa por etapa contra a stack do compose.demo.yml.

    python demo/apresentar.py            pausa com Enter entre as etapas
    python demo/apresentar.py --direto   executa do início ao fim sem pausa
"""
import asyncio
import sys
import time
from decimal import Decimal as D
from uuid import uuid4

import httpx
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from app.jsonio import dumps, loads
from demo import popular

DIRETO = "--direto" in sys.argv[1:]


def etapa(numero: int, titulo: str, descricao: str):
    print(f"\n{'=' * 78}\n {numero}. {titulo}\n{'=' * 78}\n  {descricao}\n")


def conferir(rotulo: str, esperado, obtido):
    if obtido != esperado:
        print(f"  ERRO  {rotulo}: esperado {esperado}, veio {obtido}")
        sys.exit(1)
    print(f"  OK  {rotulo}: esperado {esperado}, veio {obtido}")


def onde_conferir(swagger: str, console: str):
    print(f"\n  Confira no Swagger (http://localhost:18106/docs): {swagger}")
    print(f"  Confira no Console (http://localhost:18086): Topics → {console}")


def pausa():
    if DIRETO or not sys.stdin.isatty():
        return
    try:
        input("\n  [Enter] para a próxima etapa... ")
    except EOFError:
        return


def esperar(descricao: str, condicao):
    # espera até 90 s (cobre o leilão curto de 1 minuto até o encerramento pelo agendador)
    fim = time.monotonic() + 90.0
    ultimo = None
    while time.monotonic() < fim:
        try:
            ultimo = condicao()
            if ultimo:
                return ultimo
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            ultimo = exc
        time.sleep(0.5)
    print(f"  ERRO  tempo esgotado esperando {descricao}: {ultimo!r}")
    sys.exit(1)


async def _ler_evento(topico: str, predicado, esperar_extras: float = 0.0):
    consumidor = AIOKafkaConsumer(
        topico, bootstrap_servers=popular.KAFKA, group_id=None, auto_offset_reset="earliest",
    )
    await consumidor.start()
    encontradas = []
    try:
        # espera até 30 s pela primeira mensagem do tópico que atende ao predicado
        fim = asyncio.get_running_loop().time() + 30.0
        while asyncio.get_running_loop().time() < fim:
            lote = await consumidor.getmany(timeout_ms=500)
            for mensagens in lote.values():
                for msg in mensagens:
                    valor = loads(msg.value.decode("utf-8"))
                    if predicado(valor):
                        if not encontradas:
                            fim = asyncio.get_running_loop().time() + esperar_extras
                        encontradas.append(valor)
        if encontradas:
            return encontradas
    finally:
        await consumidor.stop()
    print(f"  ERRO  mensagem esperada não encontrada no tópico {topico} em 30s")
    sys.exit(1)


def ler_evento(topico: str, predicado, esperar_extras: float = 0.0):
    return asyncio.run(_ler_evento(topico, predicado, esperar_extras))


async def _publicar_bruto(topico: str, chave: str, corpo: bytes):
    produtor = AIOKafkaProducer(bootstrap_servers=popular.KAFKA, acks="all")
    await produtor.start()
    try:
        await produtor.send_and_wait(topico, corpo, key=chave.encode())
    finally:
        await produtor.stop()


def chamar(cliente: httpx.Client, metodo: str, rota: str, jwt_token: str,
           corpo: dict | None = None, chave_idem: str | None = None):
    cabecalhos = {"Authorization": f"Bearer {jwt_token}"}
    conteudo = None
    if corpo is not None:
        cabecalhos["Content-Type"] = "application/json"
        conteudo = dumps(corpo)
    if chave_idem is not None:
        cabecalhos["Idempotency-Key"] = chave_idem
    resposta = cliente.request(metodo, f"{popular.API}{rota}", content=conteudo, headers=cabecalhos)
    dados = loads(resposta.text) if resposta.text else {}
    return resposta.status_code, dados


def aguardar_negociacao(cliente: httpx.Client, negociacao_id: str, jwt_token: str, status_esperado: str | None = None):
    def _obter():
        codigo, corpo = chamar(cliente, "GET", f"/api/v1/negociacoes/{negociacao_id}", jwt_token)
        if codigo == 200 and (status_esperado is None or corpo.get("status") == status_esperado):
            return corpo
        return None

    return esperar(f"negociação {negociacao_id} ({status_esperado or '200'})", _obter)


def main():
    if any(arg != "--direto" for arg in sys.argv[1:]):
        sys.exit(__doc__)

    with httpx.Client(timeout=5) as cliente:
        # ------------------------------------------------------------------ 1. ambiente e abertura das diretas
        etapa(
            1,
            "Prontidão, tokens e abertura das negociações diretas (passos 1 a 5)",
            "Confere /health/ready, emite tokens no Identity de teste e publica dois modo_negociacao_definido "
            "(direta comum e compra imediata), consultando a direta comum com Comprador A e Comprador B.",
        )
        esperar("/health/ready", lambda: cliente.get(f"{popular.API}/health/ready").status_code == 200)

        tok_comprador_a = popular.token(cliente, popular.COMPRADOR, "BUYER")
        tok_comprador_b = popular.token(cliente, popular.OUTRO, "BUYER")
        tok_fornecedor_x = popular.token(cliente, popular.FORNECEDOR, "SUPPLIER")
        tok_fornecedor_a_sup = popular.token(cliente, popular.FORNECEDOR_A, "SUPPLIER")
        tok_fornecedor_a_buy = popular.token(cliente, popular.FORNECEDOR_A, "BUYER")

        print(f"  Sufixo das empresas: {popular.SUFIXO} (perfis prontos em http://localhost:18107/docs → GET /tokens)")
        print(f"  Token Comprador A ({popular.COMPRADOR}):\n    {tok_comprador_a}")
        print(f"  Token Comprador B ({popular.OUTRO}):\n    {tok_comprador_b}")
        print(f"  Token Fornecedor X ({popular.FORNECEDOR}):\n    {tok_fornecedor_x}")
        print(f"  Token Fornecedor A ({popular.FORNECEDOR_A}, SUPPLIER):\n    {tok_fornecedor_a_sup}")

        direta_id = str(uuid4())
        imediata_id = str(uuid4())
        asyncio.run(popular.publicar(popular.direta(direta_id, False)))
        asyncio.run(popular.publicar(popular.direta(imediata_id, True)))
        print(f"\n  Direta comum:    {direta_id}")
        print(f"  Compra imediata: {imediata_id}")

        detalhe = aguardar_negociacao(cliente, direta_id, tok_comprador_a)
        aguardar_negociacao(cliente, imediata_id, tok_comprador_a)
        conferir("direta status", "ABERTO", detalhe["status"])
        conferir("direta vez", "BUYER", detalhe["vez"])
        conferir("direta reservaSituacao", "PENDENTE", detalhe["reservaSituacao"])
        conferir("direta precoAtual", D("130.00"), detalhe["precoAtual"])
        conferir("direta acoesPermitidas (Comprador A)", ["PROPOR", "RECUSAR"], detalhe["acoesPermitidas"])

        cod_prop, propostas = chamar(cliente, "GET", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a)
        conferir("GET .../propostas status", 200, cod_prop)
        conferir("proposta 1 precoUnitario", D("130.00"), propostas["items"][0]["precoUnitario"])

        cod_outro, erro_outro = chamar(cliente, "GET", f"/api/v1/negociacoes/{direta_id}", tok_comprador_b)
        conferir("GET direta pelo Comprador B", (404, "NEGOCIACAO_NAO_ENCONTRADA"), (cod_outro, erro_outro["codigo"]))

        ev_reserva = ler_evento("pedido_temporario_solicitado", lambda v: v.get("aggregateId") == direta_id)[0]
        conferir(
            "pedido_temporario_solicitado (tipo, precoUnitario)",
            ("VENDA_DIRETA", D("130.00")),
            (ev_reserva["payload"]["tipo"], ev_reserva["payload"]["precoUnitario"]),
        )
        onde_conferir(
            f"Authorize com o token do Comprador A → GET /api/v1/negociacoes/{direta_id} e .../propostas",
            f"pedido_temporario_solicitado (chaves {direta_id} e {imediata_id}, tipo VENDA_DIRETA, 130.00)",
        )
        pausa()

        # ------------------------------------------------------------------ 2. contraproposta e regras de erro
        etapa(
            2,
            "Contraproposta na direta, idempotência e aceite antes da reserva (passos 6 e 7)",
            "Testa o teto da oferta (130.01 → 422), envia contraproposta de 125.00 com Idempotency-Key demo-1, "
            "valida replay e conflito de idempotência, tentativa fora da vez e aceite com reserva pendente.",
        )
        cod_teto, erro_teto = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("130.01")},
        )
        conferir("proposta 130.01 acima da oferta", (422, "PROPOSTA_ACIMA_DA_OFERTA"), (cod_teto, erro_teto["codigo"]))

        cod_p2, prop2 = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("125.00")}, chave_idem="demo-1",
        )
        conferir("contraproposta 125.00 status", 201, cod_p2)
        conferir("proposta 2 (sequencia, precoUnitario)", (2, D("125.00")), (prop2["sequencia"], prop2["precoUnitario"]))

        _, detalhe_p2 = chamar(cliente, "GET", f"/api/v1/negociacoes/{direta_id}", tok_comprador_a)
        conferir("detalhe após contraproposta (precoAtual, vez)", (D("125.00"), "SUPPLIER"),
                 (detalhe_p2["precoAtual"], detalhe_p2["vez"]))

        cod_rep, prop_rep = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("125.00")}, chave_idem="demo-1",
        )
        conferir("replay demo-1 (status, propostaId)", (201, prop2["propostaId"]), (cod_rep, prop_rep["propostaId"]))

        cod_conf, erro_conf = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("124.00")}, chave_idem="demo-1",
        )
        conferir("demo-1 com outro corpo", (409, "IDEMPOTENCIA_CONFLITO"), (cod_conf, erro_conf["codigo"]))

        cod_vez, erro_vez = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("124.00")},
        )
        conferir("nova proposta sem chave do Comprador A", (409, "FORA_DA_VEZ"), (cod_vez, erro_vez["codigo"]))

        cod_pend, erro_pend = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{direta_id}/aceitar", tok_fornecedor_x,
        )
        conferir("aceite do Fornecedor X antes da reserva", (409, "RESERVA_PENDENTE"), (cod_pend, erro_pend["codigo"]))
        onde_conferir(
            f"GET /api/v1/negociacoes/{direta_id} (precoAtual 125.00, vez SUPPLIER) e .../propostas (130.00 e 125.00)",
            f"negociacao_fechada (ainda sem mensagem para {direta_id})",
        )
        pausa()

        # ------------------------------------------------------------------ 3. confirmação da reserva e aceite
        etapa(
            3,
            "Confirmação da reserva e aceite do fornecedor na direta (passos 8 a 10)",
            "Publica pedido_atualizado CONFIRMADA como o Pedidos e aceita a proposta de 125.00 como Fornecedor X.",
        )
        popular.responder("CONFIRMADA", direta_id)
        confirmada = esperar(
            "reserva CONFIRMADA na direta",
            lambda: d if (d := chamar(cliente, "GET", f"/api/v1/negociacoes/{direta_id}", tok_fornecedor_x)[1])
            .get("reservaSituacao") == "CONFIRMADA" else None,
        )
        conferir("reservaSituacao após pedido_atualizado", "CONFIRMADA", confirmada["reservaSituacao"])
        conferir("acoesPermitidas (Fornecedor X)", ["PROPOR", "ACEITAR", "RECUSAR"], confirmada["acoesPermitidas"])

        cod_ac, encerrada = chamar(cliente, "POST", f"/api/v1/negociacoes/{direta_id}/aceitar", tok_fornecedor_x)
        conferir("POST .../aceitar status", 200, cod_ac)
        conferir("direta após aceite (status, precoAtual, acoesPermitidas)",
                 ("ENCERRADO", D("125.00"), []),
                 (encerrada["status"], encerrada["precoAtual"], encerrada["acoesPermitidas"]))

        cod_ac2, erro_ac2 = chamar(cliente, "POST", f"/api/v1/negociacoes/{direta_id}/aceitar", tok_fornecedor_x)
        conferir("segundo aceite na direta", (409, "NEGOCIACAO_ENCERRADA"), (cod_ac2, erro_ac2["codigo"]))

        fechada_direta = ler_evento("negociacao_fechada", lambda v: v.get("aggregateId") == direta_id)[0]["payload"]
        aloc_direta = fechada_direta["alocacoes"][0]
        conferir(
            "negociacao_fechada da direta (status, quantidade, valorUnitario, valorTotal)",
            ("ENCERRADO", D("10.00"), D("125.00"), D("1250.00")),
            (fechada_direta["status"], aloc_direta["quantidade"],
             aloc_direta["valorUnitario"], aloc_direta["valorTotal"]),
        )
        onde_conferir(
            f"GET /api/v1/negociacoes/{direta_id} (status ENCERRADO, precoAtual 125.00)",
            f"negociacao_fechada (chave {direta_id}, status ENCERRADO, 10.00 × 125.00 = 1250.00)",
        )
        pausa()

        # ------------------------------------------------------------------ 4. compra imediata, recusa e DLT
        etapa(
            4,
            "Compra imediata, recusa e mensagem inválida na DLT (passos 11 a 13)",
            "Mostra o bloqueio de contraproposta na compra imediata e o fechamento automático ao confirmar a reserva, "
            "a recusa de uma direta e o envio de evento fora do contrato para a negociacao.dlt.",
        )
        cod_im, erro_im = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{imediata_id}/propostas", tok_comprador_a,
            {"precoUnitario": D("125.00")},
        )
        conferir("proposta em compra imediata", (409, "COMPRA_IMEDIATA"), (cod_im, erro_im["codigo"]))

        popular.responder("CONFIRMADA", imediata_id)
        imediata_fim = aguardar_negociacao(cliente, imediata_id, tok_comprador_a, "ENCERRADO")
        conferir("compra imediata após reserva (status, acoesPermitidas)",
                 ("ENCERRADO", []), (imediata_fim["status"], imediata_fim["acoesPermitidas"]))

        fechada_im = ler_evento("negociacao_fechada", lambda v: v.get("aggregateId") == imediata_id)[0]["payload"]
        aloc_im = fechada_im["alocacoes"][0]
        conferir(
            "negociacao_fechada da compra imediata (valorUnitario, valorTotal)",
            (D("130.00"), D("1300.00")),
            (aloc_im["valorUnitario"], aloc_im["valorTotal"]),
        )

        recusa_id = str(uuid4())
        asyncio.run(popular.publicar(popular.direta(recusa_id, False)))
        aguardar_negociacao(cliente, recusa_id, tok_comprador_a)
        cod_rec, recusada = chamar(cliente, "POST", f"/api/v1/negociacoes/{recusa_id}/recusar", tok_fornecedor_x)
        conferir("POST .../recusar status", 200, cod_rec)
        conferir("direta recusada status", "RECUSADO", recusada["status"])
        fechada_rec = ler_evento("negociacao_fechada", lambda v: v.get("aggregateId") == recusa_id)[0]["payload"]
        conferir("negociacao_fechada da recusa (status, alocacoes)",
                 ("RECUSADO", []), (fechada_rec["status"], fechada_rec["alocacoes"]))

        id_dlt = f"E-62-{popular.SUFIXO}"
        asyncio.run(_publicar_bruto(
            "modo_negociacao_definido", "demo", dumps({"eventId": id_dlt, "payload": {}}).encode(),
        ))
        ev_dlt = ler_evento("negociacao.dlt", lambda v: v.get("aggregateId") == id_dlt)[0]["payload"]
        conferir("negociacao.dlt (topicoOrigem, error)",
                 ("modo_negociacao_definido", "EVENTO_INVALIDO"),
                 (ev_dlt["topicoOrigem"], ev_dlt["error"]))
        onde_conferir(
            f"GET /api/v1/negociacoes/{imediata_id} (ENCERRADO) e GET /api/v1/negociacoes/{recusa_id} (RECUSADO)",
            f"negociacao_fechada (chaves {imediata_id} com 1300.00 e {recusa_id} RECUSADO) e negociacao.dlt (chave {id_dlt})",
        )
        pausa()

        # ------------------------------------------------------------------ 5. leilão e recálculo do lote
        etapa(
            5,
            "Leilão: abertura, reservas e recálculo do lote (passos 14 e 15)",
            "Publica leilao_iniciado com 2 ofertas (600.00 + 1950.00 = 2550.00), confirma a oferta A e recusa a "
            "oferta B, abrindo o leilão com o lote recalculado para 5.00 t, preço inicial 600.00 e incremento 6.00.",
        )
        leilao_id = str(uuid4())
        oferta_a = f"oferta-a-{popular.SUFIXO}"
        oferta_b = f"oferta-b-{popular.SUFIXO}"
        asyncio.run(popular.publicar(popular.leilao(leilao_id, 120)))
        print(f"  Leilão:   {leilao_id}\n  Oferta A: {oferta_a}\n  Oferta B: {oferta_b}")

        leilao_ini = aguardar_negociacao(cliente, leilao_id, tok_comprador_a)
        conferir("leilão inicial (status, precoInicial, incrementoMinimo, acoesPermitidas)",
                 ("AGUARDANDO_RESERVAS", D("2550.00"), D("25.50"), []),
                 (leilao_ini["status"], leilao_ini["precoInicial"],
                  leilao_ini["incrementoMinimo"], leilao_ini["acoesPermitidas"]))

        popular.responder("CONFIRMADA", leilao_id, oferta_a)
        popular.responder("RECUSADA", leilao_id, oferta_b)
        leilao_ab = aguardar_negociacao(cliente, leilao_id, tok_comprador_a, "ABERTO")
        conferir(
            "lote recalculado (quantidadeTotal, precoInicial, incrementoMinimo)",
            (D("5.00"), D("600.00"), D("6.00")),
            (leilao_ab["quantidadeTotal"], leilao_ab["precoInicial"], leilao_ab["incrementoMinimo"]),
        )
        conferir(
            "ofertas após recálculo (A situacao/participacao, B situacao)",
            ("CONFIRMADA", D("1.0000"), "RECUSADA"),
            (leilao_ab["ofertas"][0]["situacao"], leilao_ab["ofertas"][0]["participacao"],
             leilao_ab["ofertas"][1]["situacao"]),
        )
        conferir("acoesPermitidas Comprador A", ["DAR_LANCE"], leilao_ab["acoesPermitidas"])
        _, leilao_forn = chamar(cliente, "GET", f"/api/v1/negociacoes/{leilao_id}", tok_fornecedor_a_sup)
        conferir("acoesPermitidas Fornecedor A", [], leilao_forn["acoesPermitidas"])
        onde_conferir(
            f"GET /api/v1/negociacoes/{leilao_id} (status ABERTO, precoInicial 600.00, incrementoMinimo 6.00)",
            f"pedido_temporario_solicitado (2 mensagens LEILAO para {leilao_id}) e pedido_atualizado",
        )
        pausa()

        # ------------------------------------------------------------------ 6. lances, erros e sigilo
        etapa(
            6,
            "Leilão: lances, regras de erro e sigilo do comprador (passos 16 e 17)",
            "Valida o lance mínimo inicial (600.00) e com incremento (606.00), idempotência, conflito de interesse "
            "do fornecedor e o sigilo do compradorId (OCULTO para outros compradores, visível ao fornecedor).",
        )
        cod_l0, erro_l0 = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_a, {"valor": D("599.99")},
        )
        conferir("lance 599.99 abaixo do preço inicial", (422, "LANCE_INSUFICIENTE"), (cod_l0, erro_l0["codigo"]))

        cod_l1, lance1 = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_a,
            {"valor": D("600.00"), "demandaId": "demanda-a"}, chave_idem="lance-1",
        )
        conferir("lance 1 (status, sequencia, valor, sem demandaId)",
                 (201, 1, D("600.00"), False),
                 (cod_l1, lance1["sequencia"], lance1["valor"], "demandaId" in lance1))

        cod_l1_rep, lance1_rep = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_a,
            {"valor": D("600.00"), "demandaId": "demanda-a"}, chave_idem="lance-1",
        )
        conferir("replay lance-1 (status, lanceId)", (201, lance1["lanceId"]), (cod_l1_rep, lance1_rep["lanceId"]))

        cod_l1_conf, erro_l1_conf = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_a,
            {"valor": D("700.00")}, chave_idem="lance-1",
        )
        conferir("lance-1 com outro valor", (409, "IDEMPOTENCIA_CONFLITO"), (cod_l1_conf, erro_l1_conf["codigo"]))

        cod_l2_err, erro_l2 = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_b, {"valor": D("605.99")},
        )
        conferir("lance 605.99 abaixo de 600.00 + 6.00", (422, "LANCE_INSUFICIENTE"), (cod_l2_err, erro_l2["codigo"]))

        cod_l2, lance2 = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_b, {"valor": D("606.00")},
        )
        conferir("lance 2 (status, sequencia, valor)", (201, 2, D("606.00")),
                 (cod_l2, lance2["sequencia"], lance2["valor"]))

        cod_ci, erro_ci = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_fornecedor_a_buy, {"valor": D("700.00")},
        )
        conferir("Fornecedor A com token BUYER", (403, "CONFLITO_DE_INTERESSE"), (cod_ci, erro_ci["codigo"]))

        cod_sup, erro_sup = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{leilao_id}/lances", tok_fornecedor_a_sup, {"valor": D("700.00")},
        )
        conferir("Fornecedor A com token SUPPLIER", (403, "ACESSO_NEGADO"), (cod_sup, erro_sup["codigo"]))

        _, lances_a = chamar(cliente, "GET", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_a)
        _, lances_b = chamar(cliente, "GET", f"/api/v1/negociacoes/{leilao_id}/lances", tok_comprador_b)
        _, lances_f = chamar(cliente, "GET", f"/api/v1/negociacoes/{leilao_id}/lances", tok_fornecedor_a_sup)
        conferir("sigilo para Comprador A", [popular.COMPRADOR, "OCULTO"],
                 [item["compradorId"] for item in lances_a["items"]])
        conferir("sigilo para Comprador B", ["OCULTO", popular.OUTRO],
                 [item["compradorId"] for item in lances_b["items"]])
        conferir("visão do Fornecedor A", [popular.COMPRADOR, popular.OUTRO],
                 [item["compradorId"] for item in lances_f["items"]])

        ev_lance2 = ler_evento(
            "lance_realizado",
            lambda v: v.get("aggregateId") == leilao_id and v.get("payload", {}).get("sequencia") == 2,
        )[0]["payload"]
        conferir("lance_realizado 2 (valor, compradorId sem máscara)",
                 (D("606.00"), popular.OUTRO), (ev_lance2["valor"], ev_lance2["compradorId"]))
        onde_conferir(
            f"GET /api/v1/negociacoes/{leilao_id}/lances com tokens do Comprador A, Comprador B e Fornecedor A",
            f"lance_realizado (chave {leilao_id}, lances 600.00 e 606.00 com compradorId sem máscara)",
        )
        pausa()

        # ------------------------------------------------------------------ 7. leilão deserto e encerramento com rateio
        etapa(
            7,
            "Leilão deserto e leilão curto até o encerramento com rateio (passos 18 a 20)",
            "Mostra um leilão deserto (duas reservas recusadas) e abre um leilão curto de 1 minuto com as duas "
            "ofertas confirmadas, lances de 2550.00 e 2600.00 e rateio proporcional em dataFim (611.76 + 1988.24).",
        )
        deserto_id = str(uuid4())
        asyncio.run(popular.publicar(popular.leilao(deserto_id, 120)))
        aguardar_negociacao(cliente, deserto_id, tok_comprador_a)
        popular.responder("RECUSADA", deserto_id, oferta_a)
        popular.responder("RECUSADA", deserto_id, oferta_b)
        deserto = aguardar_negociacao(cliente, deserto_id, tok_comprador_a, "DESERTO")
        conferir("leilão com reservas recusadas status", "DESERTO", deserto["status"])
        fechada_des = ler_evento("negociacao_fechada", lambda v: v.get("aggregateId") == deserto_id)[0]["payload"]
        conferir("negociacao_fechada do deserto (status, alocacoes)",
                 ("DESERTO", []), (fechada_des["status"], fechada_des["alocacoes"]))

        curto_id = str(uuid4())
        asyncio.run(popular.publicar(popular.leilao(curto_id, 1)))
        curto_ini = aguardar_negociacao(cliente, curto_id, tok_comprador_a)
        print(f"  Leilão curto: {curto_id} (dataFim {curto_ini['dataFim']})")
        popular.responder("CONFIRMADA", curto_id, oferta_a)
        popular.responder("CONFIRMADA", curto_id, oferta_b)
        curto_ab = aguardar_negociacao(cliente, curto_id, tok_comprador_a, "ABERTO")
        conferir("leilão curto aberto (precoInicial, incrementoMinimo)",
                 (D("2550.00"), D("25.50")), (curto_ab["precoInicial"], curto_ab["incrementoMinimo"]))

        cod_c1, _ = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{curto_id}/lances", tok_comprador_a, {"valor": D("2550.00")},
        )
        cod_c2, _ = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{curto_id}/lances", tok_comprador_b,
            {"valor": D("2600.00"), "demandaId": "demanda-b"},
        )
        conferir("lances no leilão curto (2550.00 e 2600.00)", (201, 201), (cod_c1, cod_c2))

        print("  Aguardando dataFim para o agendador encerrar o leilão...")
        curto_fim = aguardar_negociacao(cliente, curto_id, tok_comprador_b, "ENCERRADO")
        conferir("leilão encerrado (status, compradorId, acoesPermitidas)",
                 ("ENCERRADO", popular.OUTRO, []),
                 (curto_fim["status"], curto_fim["compradorId"], curto_fim["acoesPermitidas"]))

        cod_pos, erro_pos = chamar(
            cliente, "POST", f"/api/v1/negociacoes/{curto_id}/lances", tok_comprador_a, {"valor": D("2700.00")},
        )
        conferir("lance após encerramento", (409, "LEILAO_NAO_ABERTO"), (cod_pos, erro_pos["codigo"]))

        fechamentos_curto = ler_evento(
            "negociacao_fechada", lambda v: v.get("aggregateId") == curto_id, esperar_extras=5.0,
        )
        conferir("negociacao_fechada do leilão curto (mensagens)", 1, len(fechamentos_curto))
        fechada_curto = fechamentos_curto[0]["payload"]
        aloc_a, aloc_b = fechada_curto["alocacoes"]
        conferir("negociacao_fechada do leilão (status, compradorId, demandaId)",
                 ("ENCERRADO", popular.OUTRO, "demanda-b"),
                 (fechada_curto["status"], fechada_curto["compradorId"], fechada_curto["demandaId"]))
        conferir("rateio oferta A (quantidade, valorUnitario, valorTotal)",
                 (D("5.00"), D("122.35"), D("611.76")),
                 (aloc_a["quantidade"], aloc_a["valorUnitario"], aloc_a["valorTotal"]))
        conferir("rateio oferta B (quantidade, valorUnitario, valorTotal)",
                 (D("15.00"), D("132.55"), D("1988.24")),
                 (aloc_b["quantidade"], aloc_b["valorUnitario"], aloc_b["valorTotal"]))
        conferir("soma das alocações do rateio", D("2600.00"), aloc_a["valorTotal"] + aloc_b["valorTotal"])
        onde_conferir(
            f"GET /api/v1/negociacoes/{deserto_id} (DESERTO) e GET /api/v1/negociacoes/{curto_id} (ENCERRADO)",
            f"negociacao_fechada (chave {curto_id}, demandaId demanda-b, rateio 611.76 + 1988.24 = 2600.00)",
        )

    print(f"\n{'=' * 78}\n Roteiro concluído com todas as verificações aprovadas.\n{'=' * 78}")


if __name__ == "__main__":
    main()
