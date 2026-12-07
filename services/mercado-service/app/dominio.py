"""Regras do Mercado: aptidão, balanço, sugestão, lote e participação (funções puras) e o serviço que as aplica
sobre as portas do §5.1, uma transação por mensagem, requisição ou rodada do agendador.

DG-73: o Mercado não guarda cópia de produtos, ofertas e demandas. Lê do `public` do Banco o que os donos gravam
(produto, fornecimento, demanda e endereço) e grava só `public.mercado`, uma linha por oferta em cada negociação e
no lote em formação. Saldo e situação da demanda, balanço, sugestão de leilão e janela de adesão são calculados a
cada operação a partir dessas tabelas, sempre com o produto bloqueado entre as réplicas.
"""
import logging
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Callable
from uuid import NAMESPACE_URL, uuid4, uuid5

from app import contratos
from app.contratos import CTX, MAX_QUANTIDADE, MAX_VALOR, Q2, Q4, EventoInvalido, q2, q4, qi
from app.jsonio import utc
from app.portas import Clock, ConfigMercado, DependenciaIndisponivel, EventBus, MercadoRepositorio

log = logging.getLogger("app.dominio")

ZERO = Decimal("0.00")
UM = Decimal("1")
MAX_ITENS_LOTE = 1000
TOPICOS_CONSUMIDOS = tuple(contratos.PRODUTORES)
TOPICOS_COM_UNIDADE = ("fornecimento_criado", "fornecimento_atualizado", "demanda_criada", "demanda_recorrente_gerada")

AGUARDANDO, ATENDIDA, CANCELADA = "AGUARDANDO", "ATENDIDA", "CANCELADA"
ABERTA, EM_FORMACAO, CONVERTIDA, ENCERRADA = "ABERTA", "EM_FORMACAO", "CONVERTIDA", "ENCERRADA"
CONCLUIDA, SEM_ACORDO = "CONCLUIDA", "SEM_ACORDO"
VENDA_DIRETA, LEILAO_DIRETO = "VENDA_DIRETA", "LEILAO_DIRETO"
SEM_DEMANDA, SEM_OFERTA, OFERTA_SUFICIENTE, DEMANDA_EXCEDENTE = (
    "SEM_DEMANDA", "SEM_OFERTA", "OFERTA_SUFICIENTE", "DEMANDA_EXCEDENTE")
# status das linhas de public.mercado (DG-73); no fechamento, também DESERTO, RECUSADO e EXPIRADO
FORMACAO, ABERTO, ENCERRADO, RECUSADO = "FORMACAO", "ABERTO", "ENCERRADO", "RECUSADO"
STATUS_VIVOS = (FORMACAO, ABERTO, ENCERRADO)
DEMANDA_ATIVA, RECORRENTE = "ATIVA", "RECORRENTE"

# IDs derivados (DG-73): a sugestão de um produto e os eventos de uma negociação têm sempre o mesmo ID
NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/brunnoalexcson/portal-b2b-mercado-negociacao-pedidos/mercado")


def id_sugestao(produto_id: str) -> str:
    """A sugestão de leilão é a do produto: o mesmo ID em todas as rodadas (DG-73)."""
    return str(uuid5(NAMESPACE, f"sugestao:{produto_id}"))


def id_evento(topico: str, negociacao_id: str) -> str:
    """Sem outbox, uma publicação repetida depois de falha leva o mesmo `eventId` (DG-73)."""
    return str(uuid5(NAMESPACE, f"{topico}:{negociacao_id}"))


class ErroMercado(Exception):
    """Erro de negócio do catálogo do §10, identificado pelo `codigo`."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


def validar_config(config: ConfigMercado) -> ConfigMercado:
    """Valores inválidos impedem a subida do serviço (§5)."""
    for nome in ("excesso_demanda_minimo_percentual", "leilao_incremento_minimo_percentual"):
        valor = getattr(config, nome)
        if not isinstance(valor, Decimal) or not valor.is_finite() or valor < 0:
            raise ValueError(f"Configuração inválida: {nome}")
    for nome in ("leilao_janela_adesao_minutos", "leilao_duracao_horas"):
        valor = getattr(config, nome)
        if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
            raise ValueError(f"Configuração inválida: {nome}")
    return config


# ---------------------------------------------------------------- regras puras

def valor_item(quantidade: Decimal, preco: Decimal) -> Decimal:
    """`quantidade × precoUnitario`, 2 casas, ROUND_HALF_UP (RN-14, RN-22)."""
    return CTX.multiply(quantidade, preco).quantize(Q2, rounding=ROUND_HALF_UP, context=CTX)


def negociavel(oferta: dict) -> bool:
    return oferta["preco"] > 0 and oferta["quantidadeDisponivel"] > 0


def disponivel_livre(oferta: dict, comprometido: dict[str, Decimal]) -> Decimal:
    return max(ZERO, oferta["quantidadeDisponivel"] - comprometido.get(oferta["fornecimentoId"], ZERO))


def saldo_negociavel(demanda: dict) -> Decimal:
    """`saldo − emNegociacao`, nunca negativo (decisão da etapa 1)."""
    return max(ZERO, demanda["saldo"] - demanda["emNegociacao"])


def prazo_vencido_em(demanda: dict, agora: datetime) -> bool:
    return demanda["prazoDesejado"] is not None and demanda["prazoDesejado"] < agora


def conta_no_balanco(demanda: dict) -> bool:
    """Demanda aberta: aguardando e com o prazo em dia (RN-06, RN-10)."""
    return demanda["situacao"] == AGUARDANDO and not demanda["prazoVencido"]


def aberta_agora(demanda: dict, agora: datetime) -> bool:
    """Demanda aberta para a API-07 e a aptidão, com o prazo conferido em `agora` (DG-69)."""
    return conta_no_balanco(demanda) and not prazo_vencido_em(demanda, agora)


def derivar_demanda(bruta: dict, linhas: list[dict], agora: datetime) -> dict:
    """DG-73: a demanda do `public` com o que o Mercado calcula das linhas de `public.mercado` dela.
    - `emNegociacao`: quantidade das vendas diretas abertas;
    - `saldo`: quantidade menos o acordado nas linhas encerradas (venda direta e leilão com vencedor);
    - situação: ATENDIDA com saldo 0; CANCELADA se o status no `public` não é ATIVA; senão AGUARDANDO;
    - `prazoVencido`: o fim do dia da `data_limite` já passou (RN-10)."""
    em_negociacao = sum((linha["quantidade"] for linha in linhas
                         if linha["modo"] == VENDA_DIRETA and linha["status"] == ABERTO), ZERO)
    acordado = sum((linha["quantidade"] for linha in linhas if linha["status"] == ENCERRADO), ZERO)
    saldo = max(ZERO, bruta["quantidade"] - acordado)
    if saldo == 0:
        situacao = ATENDIDA
    elif bruta["status"] != DEMANDA_ATIVA:
        situacao = CANCELADA
    else:
        situacao = AGUARDANDO
    return {
        "demandaId": bruta["demandaId"], "demandaOrigemId": None, "compradorId": bruta["compradorId"],
        "produtoId": bruta["produtoId"], "unidade": bruta["unidade"], "quantidade": bruta["quantidade"],
        "precoMaximo": bruta["precoMaximo"], "destino": bruta["destino"], "prazoDesejado": bruta["prazoDesejado"],
        "saldo": saldo, "emNegociacao": em_negociacao, "situacao": situacao,
        "prazoVencido": prazo_vencido_em(bruta, agora), "recebidaEm": bruta["recebidaEm"], "encerradaEm": None,
    }


def situacao_balanco(oferta_total: Decimal, demanda_total: Decimal) -> str:
    if demanda_total == 0:
        return SEM_DEMANDA
    if oferta_total == 0:
        return SEM_OFERTA
    if oferta_total >= demanda_total:
        return OFERTA_SUFICIENTE
    return DEMANDA_EXCEDENTE


def gatilho_sugestao(oferta_total: Decimal, demanda_total: Decimal, excesso_minimo_percentual: Decimal) -> bool:
    limite = CTX.multiply(oferta_total, CTX.add(UM, CTX.divide(excesso_minimo_percentual, Decimal(100))))
    return oferta_total > 0 and demanda_total > limite


def oferta_apta(oferta: dict, livre: Decimal, demanda: dict, agora: datetime) -> bool:
    """RN-07."""
    return (oferta["produtoId"] == demanda["produtoId"] and negociavel(oferta) and livre > 0
            and (demanda["precoMaximo"] is None or oferta["preco"] <= demanda["precoMaximo"])
            and oferta["fornecedorId"] != demanda["compradorId"] and aberta_agora(demanda, agora))


def chave_vitrine(oferta: dict, livre: Decimal):
    """RN-11: preço crescente, disponível livre decrescente e `fornecimentoId` (DG-73: o `public` não tem a data de
    criação da oferta)."""
    return (oferta["preco"], -livre, oferta["fornecimentoId"])


def incremento_minimo(preco_inicial: Decimal, percentual: Decimal) -> Decimal:
    """RN-22: `max(0.01, precoInicial × percentual / 100)`, 2 casas, ROUND_HALF_UP."""
    bruto = CTX.divide(CTX.multiply(preco_inicial, percentual), Decimal(100))
    return max(Q2, bruto.quantize(Q2, rounding=ROUND_HALF_UP, context=CTX))


def participacoes(valores: list[Decimal]) -> list[Decimal]:
    """RN-23: maior resto, piso de 0.0001 e soma 1.0000."""
    total = sum(valores, ZERO)
    exatos = [CTX.divide(valor, total) for valor in valores]
    truncados = [exato.quantize(Q4, rounding=ROUND_DOWN, context=CTX) for exato in exatos]
    partes = [max(Q4, truncado) for truncado in truncados]
    restos = [exato - truncado for exato, truncado in zip(exatos, truncados)]
    diferenca = UM - sum(partes, ZERO)
    if diferenca > 0:
        unidades = int(diferenca / Q4)
        for indice in sorted(range(len(partes)), key=lambda i: (-restos[i], i))[:unidades]:
            partes[indice] += Q4
    elif diferenca < 0:
        falta = -diferenca
        for indice in sorted(range(len(partes)), key=lambda i: (-partes[i], i)):
            if falta <= 0:
                break
            retirada = min(falta, partes[indice] - Q4)
            partes[indice] -= retirada
            falta -= retirada
    return [q4(parte) for parte in partes]


def montar_lote(aceites: list[dict], ofertas: dict[str, dict | None], produto_id: str | None = None) -> list[dict]:
    """RN-21: itens na ordem dos aceites (DG-73: ordem do `fornecimentoId`), com `min(aceite, disponível)`; saem os
    que zeram, os de oferta não negociável, os de `valorItem` 0.00 e os que estourariam os limites do lote."""
    itens, soma_quantidade, soma_valor = [], ZERO, ZERO
    for aceite in aceites:
        oferta = ofertas.get(aceite["fornecimentoId"])
        if oferta is None or not negociavel(oferta):
            continue
        if produto_id is not None and oferta["produtoId"] != produto_id:
            continue
        quantidade = min(aceite["quantidade"], oferta["quantidadeDisponivel"])
        if quantidade <= 0:
            continue
        valor = valor_item(quantidade, oferta["preco"])
        if valor <= 0:
            continue
        if (len(itens) >= MAX_ITENS_LOTE or soma_quantidade + quantidade > MAX_QUANTIDADE
                or soma_valor + valor > MAX_VALOR):
            continue
        itens.append({
            "fornecimentoId": oferta["fornecimentoId"], "fornecedorId": oferta["fornecedorId"],
            "quantidade": quantidade, "precoUnitario": oferta["preco"], "valorItem": valor,
            "participacao": None, "origem": oferta["origem"],
        })
        soma_quantidade += quantidade
        soma_valor += valor
    if itens:
        for item, parte in zip(itens, participacoes([item["valorItem"] for item in itens])):
            item["participacao"] = parte
    return itens


def situacao_negociacao(linhas: list[dict]) -> str:
    """DG-73: ABERTA enquanto há linha ABERTO; CONCLUIDA se alguma linha fechou ENCERRADO; senão SEM_ACORDO."""
    status = {linha["status"] for linha in linhas}
    if ABERTO in status:
        return ABERTA
    return CONCLUIDA if ENCERRADO in status else SEM_ACORDO


def paginar(itens: list, pagina: int, tamanho: int) -> dict:
    inicio = (pagina - 1) * tamanho
    return {"items": itens[inicio:inicio + tamanho], "page": pagina, "size": tamanho, "total": len(itens)}


# ---------------------------------------------------------------- estado de um produto

@dataclass
class Estado:
    """Tudo o que o Mercado sabe de um produto num instante, calculado do `public` (DG-73)."""
    produto_id: str
    ofertas: list[dict]
    demandas: list[dict]
    linhas: list[dict]
    formacao: list[dict]               # aceites do lote em formação, na ordem do fornecimentoId
    comprometido: dict[str, Decimal]   # RN-04: quantidade nos aceites do lote em formação, por oferta
    oferta_total: Decimal
    demanda_total: Decimal
    gatilho: bool

    @property
    def situacao(self) -> str:
        return situacao_balanco(self.oferta_total, self.demanda_total)

    @property
    def excesso(self) -> Decimal:
        return max(ZERO, self.demanda_total - self.oferta_total)

    @property
    def sugestao(self) -> str | None:
        """EM_FORMACAO com aceites; ABERTA com o gatilho da RN-16; senão não há sugestão."""
        if self.formacao:
            return EM_FORMACAO
        return ABERTA if self.gatilho else None

    def livre(self, oferta: dict) -> Decimal:
        return disponivel_livre(oferta, self.comprometido)

    def em_leilao(self, fornecedor: str) -> bool:
        """O fornecedor tem leilão aberto deste produto (RN-17)."""
        return any(linha["modo"] == LEILAO_DIRETO and linha["status"] == ABERTO and linha["fornecedorId"] == fornecedor
                   for linha in self.linhas)

    def elegiveis(self) -> set[str]:
        """Fornecedores elegíveis (§4): oferta negociável com disponível livre > 0 e sem leilão aberto do produto."""
        candidatos = {oferta["fornecedorId"] for oferta in self.ofertas
                      if negociavel(oferta) and self.livre(oferta) > 0}
        return {fornecedor for fornecedor in candidatos if not self.em_leilao(fornecedor)}


@dataclass
class _Operacao:
    agora: datetime
    correlacao: str | None
    eventos: list = field(default_factory=list)
    bloqueados: set = field(default_factory=set)


class Mercado:
    def __init__(self, repositorio: MercadoRepositorio, event_bus: EventBus, clock: Clock,
                 config: ConfigMercado = ConfigMercado(),
                 ao_consumir: Callable[[str, str], None] | None = None):
        self.repo = repositorio
        self.bus = event_bus
        self.clock = clock
        self.config = validar_config(config)
        self.ao_consumir = ao_consumir

    def agora(self) -> datetime:
        return utc(self.clock.now())

    # ------------------------------------------------------------ apoio

    def _bloquear(self, op: _Operacao, *produtos: str):
        novos = sorted(set(produtos) - op.bloqueados)
        for produto in novos:
            self.repo.bloquear_produto(produto)
            op.bloqueados.add(produto)
        if novos:
            op.agora = self.agora()   # DG-69: o prazo é conferido com o instante de depois da espera

    def _publicar(self, op: _Operacao):
        """Publica no fim da operação, antes do commit (DG-73): se o broker falha, nada é gravado."""
        for topico, chave, mensagem in op.eventos:
            self.bus.publish(topico, chave, mensagem)

    def _estado(self, produto_id: str, agora: datetime) -> Estado:
        repo = self.repo
        ofertas = repo.listar_ofertas_do_produto(produto_id)
        linhas = repo.listar_linhas(produto_id=produto_id, status=STATUS_VIVOS)
        formacao = sorted((linha for linha in linhas if linha["status"] == FORMACAO),
                          key=lambda linha: linha["fornecimentoId"])
        comprometido: dict[str, Decimal] = {}
        for linha in formacao:
            oferta = linha["fornecimentoId"]
            comprometido[oferta] = comprometido.get(oferta, ZERO) + linha["quantidade"]
        da_demanda: dict[str, list] = {}
        for linha in linhas:
            if linha["demandaId"] is not None:
                da_demanda.setdefault(linha["demandaId"], []).append(linha)
        demandas = [derivar_demanda(bruta, da_demanda.get(bruta["demandaId"], []), agora)
                    for bruta in repo.listar_demandas_ativas(produto_id)]
        oferta_total = sum((disponivel_livre(oferta, comprometido) for oferta in ofertas if negociavel(oferta)), ZERO)
        demanda_total = sum((saldo_negociavel(demanda) for demanda in demandas if conta_no_balanco(demanda)), ZERO)
        return Estado(produto_id, ofertas, demandas, linhas, formacao, comprometido, oferta_total, demanda_total,
                      gatilho_sugestao(oferta_total, demanda_total, self.config.excesso_demanda_minimo_percentual))

    def _demanda(self, demanda_id: str, agora: datetime) -> dict | None:
        """A demanda única do `public` com saldo e situação calculados; o modelo recorrente não é demanda do
        Mercado (DG-73)."""
        bruta = self.repo.obter_demanda(demanda_id)
        if bruta is None or bruta["tipo"] == RECORRENTE:
            return None
        return derivar_demanda(bruta, self.repo.listar_linhas(demanda_id=demanda_id, status=STATUS_VIVOS), agora)

    def _produto_conhecido(self, produto_id: str) -> dict:
        produto = self.repo.obter_produto(produto_id)
        if produto is None:
            raise ErroMercado("PRODUTO_NAO_ENCONTRADO")
        return produto

    def _unidade(self, produto_id: str) -> str | None:
        produto = self.repo.obter_produto(produto_id)
        return produto["unidade"] if produto else None

    def _duracao_leilao(self, linhas: list[dict]) -> int:
        """DG-70: a duração informada no primeiro aceite; sem ela, `LEILAO_DURACAO_HORAS`."""
        return (linhas[0]["duracaoHoras"] if linhas else None) or self.config.leilao_duracao_horas

    def _janela(self, estado: Estado) -> datetime | None:
        """RN-18: a janela começa no primeiro aceite; todas as linhas do lote guardam esse instante (DG-73)."""
        if not estado.formacao:
            return None
        return estado.formacao[0]["criadaEm"] + timedelta(minutes=self.config.leilao_janela_adesao_minutos)

    def _janela_aberta(self, estado: Estado, agora: datetime) -> bool:
        return bool(estado.formacao) and agora < self._janela(estado)

    # ------------------------------------------------------------ lote (RN-16, RN-21)

    def _recalcular(self, op: _Operacao, produto_id: str) -> tuple[Estado, str | None]:
        """Fecha o lote em formação que perdeu o gatilho da RN-16. Devolve o estado de antes do fechamento e o
        `negociacaoId` do leilão aberto, se houve."""
        estado = self._estado(produto_id, op.agora)
        if estado.formacao and not estado.gatilho:
            return estado, self._fechar_lote(op, estado)
        return estado, None

    def _fechar_lote(self, op: _Operacao, estado: Estado) -> str | None:
        """T1 = agora (RN-21). As linhas do lote viram o leilão (`ABERTO`, com quantidade, preço e participação do
        item) e as que ficam fora são apagadas. Publica `modo_negociacao_definido` e `leilao_iniciado`."""
        repo, produto_id, formacao = self.repo, estado.produto_id, estado.formacao
        negociacao_id = formacao[0]["negociacaoId"]
        correlacao = op.correlacao or negociacao_id
        ofertas = {linha["fornecimentoId"]: repo.obter_oferta(linha["fornecimentoId"]) for linha in formacao}
        itens = montar_lote(formacao, ofertas, produto_id)
        if not itens:
            for linha in formacao:
                repo.remover_linha(linha["linhaId"])
            log.info("Lote fechado sem itens", extra={"correlationId": correlacao, "produtoId": produto_id})
            return None
        duracao = self._duracao_leilao(formacao)
        por_oferta = {item["fornecimentoId"]: item for item in itens}
        for linha in formacao:
            item = por_oferta.get(linha["fornecimentoId"])
            if item is None:
                repo.remover_linha(linha["linhaId"])
                continue
            linha.update(status=ABERTO, quantidade=item["quantidade"], precoUnitario=item["precoUnitario"],
                         participacao=item["participacao"], duracaoHoras=duracao, criadaEm=op.agora)
            repo.atualizar_linha(linha)
        unidade = self._unidade(produto_id) or ofertas[itens[0]["fornecimentoId"]]["unidade"]
        preco_inicial = sum((item["valorItem"] for item in itens), ZERO)
        negociacao = {
            "negociacaoId": negociacao_id, "modo": LEILAO_DIRETO, "produtoId": produto_id, "unidade": unidade,
            "compraImediata": False, "itens": itens,
            "quantidadeTotal": sum((item["quantidade"] for item in itens), ZERO), "valorReferencia": preco_inicial,
            "precoInicial": preco_inicial,
            "incrementoMinimo": incremento_minimo(preco_inicial, self.config.leilao_incremento_minimo_percentual),
            "sugestaoId": id_sugestao(produto_id), "iniciaEm": op.agora,
            "encerraEm": op.agora + timedelta(hours=duracao), "definidaEm": op.agora,
        }
        op.eventos.append(("modo_negociacao_definido", negociacao_id, contratos.evento_modo_negociacao_definido(
            negociacao, None, op.agora, correlacao, id_evento("modo_negociacao_definido", negociacao_id))))
        op.eventos.append(("leilao_iniciado", negociacao_id, contratos.evento_leilao_iniciado(
            negociacao, self.config.leilao_incremento_minimo_percentual, op.agora, correlacao,
            id_evento("leilao_iniciado", negociacao_id))))
        log.info("Leilão iniciado", extra={"correlationId": correlacao, "produtoId": produto_id,
                                           "negociacaoId": negociacao_id})
        return negociacao_id

    # ------------------------------------------------------------ consumo (RN-31, RN-32)

    def handler(self, topico: str) -> Callable[[dict], None]:
        def tratar(mensagem: dict) -> None:
            self.consumir(topico, mensagem)
        tratar.__name__ = f"tratar_{topico}"
        return tratar

    def consumir(self, topico: str, mensagem) -> str:
        try:
            evento = contratos.validar_evento(topico, mensagem)
        except EventoInvalido as erro:
            return self._dlt(topico, mensagem, "EVENTO_INVALIDO", erro.detalhe, "", 1)
        except (TypeError, ValueError, RecursionError):
            return self._dlt(topico, mensagem, "EVENTO_INVALIDO", "Mensagem fora do contrato.", "", 1)
        pilha, detalhe = "", ""
        for tentativa in (1, 2, 3):
            try:
                with self.repo.transacao():
                    op = _Operacao(self.agora(), evento.correlation_id)
                    resultado = self._aplicar(op, evento)
                    self._publicar(op)
            except DependenciaIndisponivel:
                raise
            except EventoInvalido as erro:
                return self._dlt(topico, mensagem, "EVENTO_INVALIDO", erro.detalhe, "", 1)
            except Exception as exc:
                pilha = traceback.format_exc()
                detalhe = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                log.warning("Falha ao processar mensagem (execução %s de 3)", tentativa,
                            extra={"correlationId": evento.correlation_id, "eventId": evento.event_id})
                if tentativa < 3:
                    self.clock.sleep(tentativa)
            else:
                self._contar(topico, resultado)
                return resultado
        return self._dlt(topico, mensagem, "PROCESSAMENTO_FALHOU", detalhe, pilha, 3)

    def _contar(self, topico: str, resultado: str):
        if self.ao_consumir is not None:
            self.ao_consumir(topico, resultado)

    def _dlt(self, topico: str, mensagem, erro: str, detalhe: str, pilha: str, tentativa: int) -> str:
        chave, envelope = contratos.evento_dlt(topico, mensagem, erro, detalhe, pilha, tentativa, self.agora())
        log.warning("Mensagem enviada para mercado.dlt: %s", erro,
                    extra={"correlationId": envelope["correlationId"],
                           "eventId": mensagem.get("eventId") if isinstance(mensagem, dict) else None})
        try:
            self.bus.publish(contratos.TOPICO_DLT, chave, envelope)
        except Exception:
            log.exception("Falha ao publicar em mercado.dlt", extra={"correlationId": envelope["correlationId"]})
        self._contar(topico, "dlt")
        return "dlt"

    def _aplicar(self, op: _Operacao, evento: contratos.Evento) -> str:
        """DG-73: o evento avisa que o `public` mudou; o Mercado lê o estado atual de lá. Por isso reprocessar o
        mesmo evento, ou recebê-lo fora de ordem, não muda o resultado."""
        payload = evento.payload
        if evento.topico in TOPICOS_COM_UNIDADE:
            # RN-03: a unidade do evento é comparada com a do produto, já bloqueado (DG-69)
            self._bloquear(op, payload["produtoId"])
            produto = self.repo.obter_produto(payload["produtoId"])
            if produto is not None and produto["unidade"] != payload["unidade"]:
                raise EventoInvalido(contratos.UNIDADE_DIFERENTE)
        efeitos = {
            "produto_cadastrado": self._produto, "produto_atualizado": self._produto,
            "fornecimento_criado": self._oferta, "fornecimento_atualizado": self._oferta,
            "estoque_atualizado": self._oferta, "demanda_criada": self._demanda_mudou,
            "demanda_recorrente_gerada": self._ignorar, "demanda_cancelada": self._demanda_mudou,
            "negociacao_fechada": self._negociacao_fechada,
        }
        return efeitos[evento.topico](op, payload)

    @staticmethod
    def _ignorar(op: _Operacao, p: dict) -> str:
        """DG-73: a ocorrência recorrente não está no `public.demanda`; o Mercado não a negocia."""
        return "ignorado"

    def _produto(self, op: _Operacao, p: dict) -> str:
        """Nome e unidade são lidos do `public.produto`; não há o que gravar."""
        return "aplicado" if self.repo.obter_produto(p["produtoId"]) is not None else "ignorado"

    def _oferta(self, op: _Operacao, p: dict) -> str:
        """Oferta criada, alterada ou com estoque novo: recalcula os produtos envolvidos. DG-67: o aceite de uma
        oferta que mudou de produto sai do lote em formação do produto anterior."""
        repo, fornecimento = self.repo, p["fornecimentoId"]
        oferta = repo.obter_oferta(fornecimento)
        aceites = repo.listar_linhas(fornecimento_id=fornecimento, status=(FORMACAO,))
        produtos = {linha["produtoId"] for linha in aceites} | ({oferta["produtoId"]} if oferta else set())
        if not produtos:
            return "ignorado"
        self._bloquear(op, *produtos)
        oferta = repo.obter_oferta(fornecimento)
        for linha in repo.listar_linhas(fornecimento_id=fornecimento, status=(FORMACAO,)):
            if oferta is None or linha["produtoId"] != oferta["produtoId"]:
                repo.remover_linha(linha["linhaId"])
        for produto in sorted(produtos):
            self._recalcular(op, produto)
        return "aplicado" if oferta is not None else "ignorado"

    def _demanda_mudou(self, op: _Operacao, p: dict) -> str:
        """Demanda criada ou cancelada: recalcula o produto. O modelo recorrente é ignorado (DG-73)."""
        if p.get("tipo") == RECORRENTE:
            return "ignorado"
        demanda = self.repo.obter_demanda(p["demandaId"])
        if demanda is None or demanda["tipo"] == RECORRENTE:
            return "ignorado"
        self._bloquear(op, demanda["produtoId"])
        self._recalcular(op, demanda["produtoId"])
        return "aplicado"

    def _negociacao_fechada(self, op: _Operacao, p: dict) -> str:
        """RN-25 a RN-27, sobre as linhas da negociação (DG-73):
        - ENCERRADO: a linha com alocação fica ENCERRADO com a quantidade alocada (na venda direta, a soma das
          alocações); a linha sem alocação fica RECUSADO. No leilão, a demanda do vencedor vai para as linhas
          encerradas se for do comprador, do produto e ainda tiver saldo, e o saldo dela cai;
        - DESERTO, RECUSADO ou EXPIRADO: as linhas ficam com esse status e a quantidade volta para a demanda."""
        repo = self.repo
        linhas = repo.listar_linhas(negociacao_id=p["negociacaoId"], status=(ABERTO,))
        if not linhas:
            return "ignorado"
        produto_id = linhas[0]["produtoId"]
        self._bloquear(op, produto_id)
        linhas = repo.listar_linhas(negociacao_id=p["negociacaoId"], status=(ABERTO,))
        if not linhas:
            return "ignorado"
        encerrado = p["status"] == ENCERRADO
        alocado: dict[str, Decimal] = {}
        for alocacao in p["alocacoes"]:
            alocado[alocacao["fornecimentoId"]] = alocado.get(alocacao["fornecimentoId"], ZERO) + alocacao["quantidade"]
        vencedora = None
        if linhas[0]["modo"] == LEILAO_DIRETO and encerrado and p["demandaId"] is not None:
            demanda = self._demanda(p["demandaId"], op.agora)
            if (demanda is not None and demanda["situacao"] == AGUARDANDO
                    and demanda["compradorId"] == p["compradorId"] and demanda["produtoId"] == produto_id):
                vencedora = demanda["demandaId"]
        for linha in linhas:
            if linha["modo"] == VENDA_DIRETA:
                quantidade = sum(alocado.values(), ZERO)
            else:
                quantidade = alocado.get(linha["fornecimentoId"], ZERO)
            if encerrado and quantidade > 0:
                linha.update(status=ENCERRADO, quantidade=quantidade)
                if linha["modo"] == LEILAO_DIRETO:
                    linha["demandaId"] = vencedora
            else:
                linha["status"] = RECUSADO if encerrado else p["status"]
            repo.atualizar_linha(linha)
        self._recalcular(op, produto_id)
        return "aplicado"

    # ------------------------------------------------------------ prazos (RN-21 a, RN-33)

    def executar_prazos(self) -> int:
        """Fecha os lotes com a janela de adesão vencida ou sem o gatilho da RN-16 (por exemplo, demanda que venceu
        o prazo). Uma transação por produto."""
        with self.repo.transacao():
            produtos = self.repo.listar_produtos_em_formacao()
        fechados = 0
        for produto_id in produtos:
            with self.repo.transacao():
                op = _Operacao(self.agora(), None)
                self._bloquear(op, produto_id)
                estado = self._estado(produto_id, op.agora)
                if not estado.formacao or (estado.gatilho and op.agora < self._janela(estado)):
                    continue
                self._fechar_lote(op, estado)
                self._publicar(op)
                fechados += 1
        return fechados

    # ------------------------------------------------------------ projeções

    @staticmethod
    def _item_saida(linha: dict) -> dict:
        return {
            "fornecimentoId": linha["fornecimentoId"], "fornecedorId": linha["fornecedorId"],
            "quantidade": qi(linha["quantidade"]), "precoUnitario": q2(linha["precoUnitario"]),
            "valorItem": q2(valor_item(linha["quantidade"], linha["precoUnitario"])),
            "participacao": None if linha["participacao"] is None else q4(linha["participacao"]),
            "origem": linha["origem"],
        }

    def _detalhe_negociacao(self, linhas: list[dict], agora: datetime, compra_imediata: bool | None = None) -> dict:
        """DG-73: a negociação é o conjunto das linhas com o mesmo `negociacaoId`. `compraImediata` da venda direta
        e `encerradaEm` não ficam no Banco: só a resposta da API-07 leva `compraImediata`."""
        linhas = sorted(linhas, key=lambda linha: linha["fornecimentoId"])
        primeira, leilao = linhas[0], linhas[0]["modo"] == LEILAO_DIRETO
        produto_id = primeira["produtoId"]
        situacao = situacao_negociacao(linhas)
        valor = sum((valor_item(linha["quantidade"], linha["precoUnitario"]) for linha in linhas), ZERO)
        definida = min(linha["criadaEm"] for linha in linhas)
        contexto = None
        if leilao and situacao == ABERTA:
            contexto = {"situacao": self._estado(produto_id, agora).situacao, "desde": None}
        return {
            "negociacaoId": primeira["negociacaoId"], "modo": primeira["modo"], "produtoId": produto_id,
            "unidade": self._unidade(produto_id), "situacao": situacao,
            "demandaId": None if leilao else primeira["demandaId"],
            "compradorId": None if leilao else primeira["compradorId"],
            "compraImediata": False if leilao else compra_imediata,
            "quantidadeTotal": qi(sum((linha["quantidade"] for linha in linhas), ZERO)), "valorReferencia": q2(valor),
            "precoInicial": q2(valor) if leilao else None,
            "incrementoMinimo": (incremento_minimo(valor, self.config.leilao_incremento_minimo_percentual)
                                 if leilao else None),
            "sugestaoId": id_sugestao(produto_id) if leilao else None, "iniciaEm": definida if leilao else None,
            "encerraEm": definida + timedelta(hours=self._duracao_leilao(linhas)) if leilao else None,
            "itens": [self._item_saida(linha) for linha in linhas], "definidaEm": definida, "encerradaEm": None,
            "contextoProduto": contexto, "agora": agora,
        }

    def _projecao_sugestao(self, estado: Estado, empresa: str, agora: datetime) -> dict:
        formacao = estado.formacao
        meus = [linha for linha in formacao if linha["fornecedorId"] == empresa]
        return {
            "sugestaoId": id_sugestao(estado.produto_id), "produtoId": estado.produto_id,
            "unidade": self._unidade(estado.produto_id), "situacao": estado.sugestao or ENCERRADA,
            "excessoDemanda": qi(estado.excesso),
            "quantidadeNoLote": qi(sum((linha["quantidade"] for linha in formacao), ZERO)),
            "fornecedoresNoLote": len({linha["fornecedorId"] for linha in formacao}),
            "janelaEncerraEm": self._janela(estado), "duracaoLeilaoHoras": self._duracao_leilao(formacao),
            "minhaParticipacao": ({"fornecimentoId": meus[0]["fornecimentoId"], "quantidade": qi(meus[0]["quantidade"])}
                                  if meus else None),
            "negociacaoId": None, "agora": agora,
        }

    def _projecao_convertida(self, estado: Estado, linhas: list[dict], empresa: str, agora: datetime) -> dict:
        """Sugestão que já virou o leilão das `linhas` (repetição de um aceite com a mesma chave)."""
        meus = [linha for linha in linhas if linha["fornecedorId"] == empresa]
        return {
            "sugestaoId": id_sugestao(estado.produto_id), "produtoId": estado.produto_id,
            "unidade": self._unidade(estado.produto_id), "situacao": CONVERTIDA,
            "excessoDemanda": qi(estado.excesso),
            "quantidadeNoLote": qi(sum((linha["quantidade"] for linha in linhas), ZERO)),
            "fornecedoresNoLote": len({linha["fornecedorId"] for linha in linhas}),
            "janelaEncerraEm": None, "duracaoLeilaoHoras": self._duracao_leilao(linhas),
            "minhaParticipacao": ({"fornecimentoId": meus[0]["fornecimentoId"], "quantidade": qi(meus[0]["quantidade"])}
                                  if meus else None),
            "negociacaoId": linhas[0]["negociacaoId"], "agora": agora,
        }

    @staticmethod
    def _detalhe_demanda(demanda: dict) -> dict:
        return {
            "demandaId": demanda["demandaId"], "demandaOrigemId": demanda["demandaOrigemId"],
            "produtoId": demanda["produtoId"], "unidade": demanda["unidade"],
            "quantidade": qi(demanda["quantidade"]), "saldo": qi(demanda["saldo"]),
            "emNegociacao": qi(demanda["emNegociacao"]), "saldoNegociavel": qi(saldo_negociavel(demanda)),
            "precoMaximo": None if demanda["precoMaximo"] is None else q2(demanda["precoMaximo"]),
            "destino": demanda["destino"], "prazoDesejado": demanda["prazoDesejado"],
            "situacao": demanda["situacao"], "prazoVencido": demanda["prazoVencido"],
            "recebidaEm": demanda["recebidaEm"], "encerradaEm": demanda["encerradaEm"],
        }

    # ------------------------------------------------------------ consultas (API-04, 05, 06, 08, 09, 10)

    def balanco(self, produto_id: str) -> dict:
        with self.repo.transacao():
            agora = self.agora()
            produto = self._produto_conhecido(produto_id)
            estado = self._estado(produto_id, agora)
            excesso = estado.demanda_total - estado.oferta_total if estado.situacao == DEMANDA_EXCEDENTE else ZERO
            return {
                "produtoId": produto_id, "unidade": produto["unidade"], "ofertaTotal": qi(estado.oferta_total),
                "demandaTotal": qi(estado.demanda_total), "situacao": estado.situacao, "situacaoDesde": None,
                "excessoDemanda": qi(excesso),
                "sugestaoId": id_sugestao(produto_id) if estado.sugestao else None, "agora": agora,
            }

    def vitrine(self, produto_id: str, empresa: str, demanda_id: str | None, pagina: int, tamanho: int) -> dict:
        with self.repo.transacao():
            agora = self.agora()
            self._produto_conhecido(produto_id)
            demanda = None
            if demanda_id is not None:
                demanda = self._demanda(demanda_id, agora)
                if demanda is None or demanda["compradorId"] != empresa:
                    raise ErroMercado("DEMANDA_NAO_ENCONTRADA")
                if demanda["produtoId"] != produto_id:
                    raise ErroMercado("PRODUTO_DIFERENTE")
            estado = self._estado(produto_id, agora)
            listadas = []
            for oferta in estado.ofertas:
                livre = estado.livre(oferta)
                if negociavel(oferta) and livre > 0:
                    listadas.append((oferta, livre))
            listadas.sort(key=lambda par: chave_vitrine(*par))
            itens = [{
                "fornecimentoId": oferta["fornecimentoId"], "fornecedorId": oferta["fornecedorId"],
                "preco": q2(oferta["preco"]), "quantidadeDisponivel": qi(livre), "origem": oferta["origem"],
                "apta": None if demanda is None else oferta_apta(oferta, livre, demanda, agora),
            } for oferta, livre in listadas]
            return paginar(itens, pagina, tamanho)

    def demanda(self, empresa: str, demanda_id: str) -> dict:
        with self.repo.transacao():
            demanda = self._demanda(demanda_id, self.agora())
            if demanda is None or demanda["compradorId"] != empresa:
                raise ErroMercado("DEMANDA_NAO_ENCONTRADA")
            return self._detalhe_demanda(demanda)

    def negociacoes(self, empresa: str, escopo: str, modo: str | None, situacao: str | None,
                    pagina: int, tamanho: int) -> dict:
        with self.repo.transacao():
            grupos, total = self.repo.listar_negociacoes(empresa, escopo, modo, situacao,
                                                         (pagina - 1) * tamanho, tamanho)
            itens = []
            for linhas in grupos:
                itens.append({
                    "negociacaoId": linhas[0]["negociacaoId"], "modo": linhas[0]["modo"],
                    "produtoId": linhas[0]["produtoId"], "situacao": situacao_negociacao(linhas),
                    "quantidadeTotal": qi(sum((linha["quantidade"] for linha in linhas), ZERO)),
                    "valorReferencia": q2(sum((valor_item(linha["quantidade"], linha["precoUnitario"])
                                               for linha in linhas), ZERO)),
                    "definidaEm": min(linha["criadaEm"] for linha in linhas),
                })
            return {"items": itens, "page": pagina, "size": tamanho, "total": total}

    @staticmethod
    def _visivel(linhas: list[dict], empresa: str, escopo: str) -> bool:
        """RN-12."""
        if linhas[0]["modo"] == LEILAO_DIRETO:
            return True
        if escopo == "BUYER":
            return linhas[0]["compradorId"] == empresa
        return escopo == "SUPPLIER" and linhas[0]["fornecedorId"] == empresa

    def negociacao(self, empresa: str, escopo: str, negociacao_id: str) -> dict:
        with self.repo.transacao():
            agora = self.agora()
            linhas = [linha for linha in self.repo.listar_linhas(negociacao_id=negociacao_id)
                      if linha["status"] != FORMACAO]
            if not linhas or not self._visivel(linhas, empresa, escopo):
                raise ErroMercado("NEGOCIACAO_NAO_ENCONTRADA")
            return self._detalhe_negociacao(linhas, agora)

    def _sugestoes_ativas(self, agora: datetime) -> list[Estado]:
        estados = []
        for produto_id in self.repo.listar_produtos_ativos():
            estado = self._estado(produto_id, agora)
            if estado.sugestao is not None:
                estados.append(estado)
        return estados

    def sugestoes(self, empresa: str, pagina: int, tamanho: int) -> dict:
        with self.repo.transacao():
            agora = self.agora()
            visiveis = [self._projecao_sugestao(estado, empresa, agora) for estado in self._sugestoes_ativas(agora)
                        if any(linha["fornecedorId"] == empresa for linha in estado.formacao)
                        or empresa in estado.elegiveis()]
            return paginar(visiveis, pagina, tamanho)

    def contar_sugestoes_ativas(self) -> int:
        with self.repo.transacao():
            return len(self._sugestoes_ativas(self.agora()))

    # ------------------------------------------------------------ negociação direta (API-07, RN-14, RN-15, RN-35)

    def abrir_direta(self, empresa: str, demanda_id: str, fornecimento_id: str, quantidade: Decimal,
                     compra_imediata: bool, correlacao: str, idempotente: bool = False) -> dict:
        repo = self.repo
        with repo.transacao():
            op = _Operacao(self.agora(), correlacao)
            demanda = self._demanda(demanda_id, op.agora)
            if demanda is None or demanda["compradorId"] != empresa:
                raise ErroMercado("DEMANDA_NAO_ENCONTRADA")
            produto_id = demanda["produtoId"]
            self._bloquear(op, produto_id)
            demanda = self._demanda(demanda_id, op.agora)
            aberta = [linha for linha in repo.listar_linhas(demanda_id=demanda_id, fornecimento_id=fornecimento_id,
                                                            status=(ABERTO,))
                      if linha["modo"] == VENDA_DIRETA]
            if idempotente and aberta and aberta[0]["quantidade"] == quantidade:
                # RN-30 (DG-73): a mesma direta já aberta; a repetição traz o mesmo corpo, inclusive compraImediata
                return self._detalhe_negociacao(aberta, op.agora, compra_imediata)
            if not aberta_agora(demanda, op.agora):
                raise ErroMercado("DEMANDA_ENCERRADA")
            oferta = repo.obter_oferta(fornecimento_id)
            if oferta is None or not negociavel(oferta):
                raise ErroMercado("OFERTA_INDISPONIVEL")
            if oferta["produtoId"] != produto_id:
                raise ErroMercado("PRODUTO_DIFERENTE")
            if oferta["fornecedorId"] == demanda["compradorId"]:
                raise ErroMercado("CONFLITO_DE_INTERESSE")
            if demanda["precoMaximo"] is not None and oferta["preco"] > demanda["precoMaximo"]:
                raise ErroMercado("PRECO_ACIMA_DO_MAXIMO")
            if aberta:
                raise ErroMercado("NEGOCIACAO_JA_ABERTA")
            if quantidade > saldo_negociavel(demanda):
                raise ErroMercado("QUANTIDADE_ACIMA_DO_SALDO")
            if quantidade > self._estado(produto_id, op.agora).livre(oferta):
                raise ErroMercado("QUANTIDADE_INDISPONIVEL")
            valor = valor_item(quantidade, oferta["preco"])
            if valor <= 0 or valor > MAX_VALOR:
                raise ErroMercado("VALIDACAO_INVALIDA")
            negociacao_id = str(uuid4())
            repo.inserir_linha({
                "linhaId": str(uuid4()), "negociacaoId": negociacao_id, "produtoId": produto_id,
                "fornecimentoId": fornecimento_id, "demandaId": demanda_id, "modo": VENDA_DIRETA, "status": ABERTO,
                "quantidade": quantidade, "precoUnitario": oferta["preco"], "participacao": q4(UM),
                "duracaoHoras": None, "criadaEm": op.agora,
            })
            negociacao = {
                "negociacaoId": negociacao_id, "modo": VENDA_DIRETA, "produtoId": produto_id,
                "unidade": self._unidade(produto_id) or oferta["unidade"], "compraImediata": compra_imediata,
                "itens": [{
                    "fornecimentoId": fornecimento_id, "fornecedorId": oferta["fornecedorId"],
                    "quantidade": quantidade, "precoUnitario": oferta["preco"], "valorItem": valor,
                    "participacao": q4(UM), "origem": oferta["origem"],
                }],
                "quantidadeTotal": quantidade, "valorReferencia": valor, "definidaEm": op.agora,
            }
            op.eventos.append(("modo_negociacao_definido", negociacao_id, contratos.evento_modo_negociacao_definido(
                negociacao, demanda, op.agora, correlacao, id_evento("modo_negociacao_definido", negociacao_id))))
            self._recalcular(op, produto_id)
            corpo = self._detalhe_negociacao(repo.listar_linhas(negociacao_id=negociacao_id), op.agora,
                                             compra_imediata)
            self._publicar(op)
            log.info("Negociação direta aberta", extra={"correlationId": correlacao, "produtoId": produto_id,
                                                        "demandaId": demanda_id, "negociacaoId": negociacao_id})
            return corpo

    # ------------------------------------------------------------ aceites (API-11, 12, 13, RN-17 a RN-21)

    def _produto_da_sugestao(self, sugestao_id: str) -> str | None:
        for produto_id in self.repo.listar_produtos_ativos():
            if id_sugestao(produto_id) == sugestao_id:
                return produto_id
        return None

    def _depois_do_aceite(self, op: _Operacao, produto_id: str, empresa: str, antecipar: bool) -> dict:
        """Fecha o lote que perdeu o gatilho (RN-16) ou, num aceite novo (`antecipar`), aquele em que já entraram
        todos os elegíveis (RN-20). Devolve a projeção da sugestão: CONVERTIDA com o `negociacaoId`, ou ENCERRADA
        se o lote fechou sem itens."""
        estado = self._estado(produto_id, op.agora)
        no_lote = {linha["fornecedorId"] for linha in estado.formacao}
        if estado.formacao and (not estado.gatilho or (antecipar and estado.elegiveis() <= no_lote)):
            corpo = self._projecao_sugestao(estado, empresa, op.agora)
            negociacao_id = self._fechar_lote(op, estado)
            corpo.update(situacao=CONVERTIDA if negociacao_id else ENCERRADA, negociacaoId=negociacao_id)
            return corpo
        return self._projecao_sugestao(estado, empresa, op.agora)

    def _repeticao_do_aceite(self, estado: Estado, empresa: str, fornecimento_id: str, quantidade: Decimal,
                             agora: datetime) -> dict | None:
        """RN-30 (DG-73): o mesmo aceite, com a mesma quantidade, já está no lote ou já virou o leilão."""
        for linha in estado.formacao:
            if (linha["fornecimentoId"] == fornecimento_id and linha["fornecedorId"] == empresa
                    and linha["quantidade"] == quantidade):
                return self._projecao_sugestao(estado, empresa, agora)
        for linha in estado.linhas:
            if (linha["modo"] == LEILAO_DIRETO and linha["status"] == ABERTO
                    and linha["fornecimentoId"] == fornecimento_id and linha["fornecedorId"] == empresa
                    and linha["quantidade"] == quantidade):
                leilao = [outra for outra in estado.linhas if outra["negociacaoId"] == linha["negociacaoId"]]
                return self._projecao_convertida(estado, leilao, empresa, agora)
        return None

    def aceitar(self, empresa: str, sugestao_id: str, fornecimento_id: str, quantidade: Decimal,
                correlacao: str, idempotente: bool = False, duracao_horas: int | None = None) -> dict:
        repo = self.repo
        with repo.transacao():
            op = _Operacao(self.agora(), correlacao)
            produto_id = self._produto_da_sugestao(sugestao_id)
            if produto_id is None:
                raise ErroMercado("SUGESTAO_NAO_ENCONTRADA")
            self._bloquear(op, produto_id)
            estado = self._estado(produto_id, op.agora)
            if idempotente:
                repetido = self._repeticao_do_aceite(estado, empresa, fornecimento_id, quantidade, op.agora)
                if repetido is not None:
                    return repetido
            if not (estado.sugestao == ABERTA or self._janela_aberta(estado, op.agora)):
                raise ErroMercado("SUGESTAO_ENCERRADA")
            oferta = repo.obter_oferta(fornecimento_id)
            if oferta is None or not negociavel(oferta):
                raise ErroMercado("OFERTA_INDISPONIVEL")
            if oferta["fornecedorId"] != empresa:
                raise ErroMercado("OFERTA_DE_OUTRA_EMPRESA")
            if oferta["produtoId"] != produto_id:
                raise ErroMercado("PRODUTO_DIFERENTE")
            if estado.em_leilao(empresa):
                raise ErroMercado("FORNECEDOR_EM_LEILAO")
            if any(linha["fornecimentoId"] == fornecimento_id for linha in estado.formacao):
                raise ErroMercado("ACEITE_JA_REGISTRADO")
            if quantidade > estado.livre(oferta):
                raise ErroMercado("QUANTIDADE_INDISPONIVEL")
            if estado.formacao:
                primeira = estado.formacao[0]
                negociacao_id, criada = primeira["negociacaoId"], primeira["criadaEm"]
                duracao = primeira["duracaoHoras"]
            else:
                # DG-70: só o aceite que abre a janela define a duração do leilão; nos seguintes, ela é ignorada.
                negociacao_id, criada, duracao = str(uuid4()), op.agora, duracao_horas
            repo.inserir_linha({
                "linhaId": str(uuid4()), "negociacaoId": negociacao_id, "produtoId": produto_id,
                "fornecimentoId": fornecimento_id, "demandaId": None, "modo": LEILAO_DIRETO, "status": FORMACAO,
                "quantidade": quantidade, "precoUnitario": oferta["preco"], "participacao": None,
                "duracaoHoras": duracao, "criadaEm": criada,
            })
            corpo = self._depois_do_aceite(op, produto_id, empresa, antecipar=True)
            self._publicar(op)
            return corpo

    def _preparar_mudanca(self, op: _Operacao, empresa: str, sugestao_id: str,
                          fornecimento_id: str) -> tuple[Estado, dict]:
        produto_id = self._produto_da_sugestao(sugestao_id)
        if produto_id is None:
            raise ErroMercado("SUGESTAO_NAO_ENCONTRADA")
        self._bloquear(op, produto_id)
        estado = self._estado(produto_id, op.agora)
        for linha in estado.formacao:
            if linha["fornecimentoId"] == fornecimento_id and linha["fornecedorId"] == empresa:
                if not self._janela_aberta(estado, op.agora):
                    raise ErroMercado("SUGESTAO_ENCERRADA")
                return estado, linha
        if any(linha["modo"] == LEILAO_DIRETO and linha["status"] != FORMACAO
               and linha["fornecimentoId"] == fornecimento_id and linha["fornecedorId"] == empresa
               for linha in estado.linhas):
            raise ErroMercado("SUGESTAO_ENCERRADA")   # o aceite já virou leilão
        raise ErroMercado("ACEITE_NAO_ENCONTRADO")

    def alterar_aceite(self, empresa: str, sugestao_id: str, fornecimento_id: str, quantidade: Decimal,
                       correlacao: str) -> dict:
        repo = self.repo
        with repo.transacao():
            op = _Operacao(self.agora(), correlacao)
            estado, aceite = self._preparar_mudanca(op, empresa, sugestao_id, fornecimento_id)
            oferta = repo.obter_oferta(fornecimento_id)
            livre = estado.livre(oferta) if oferta is not None else ZERO
            if quantidade > livre + aceite["quantidade"]:
                raise ErroMercado("QUANTIDADE_INDISPONIVEL")
            aceite["quantidade"] = quantidade
            repo.atualizar_linha(aceite)
            corpo = self._depois_do_aceite(op, estado.produto_id, empresa, antecipar=False)
            self._publicar(op)
            return corpo

    def remover_aceite(self, empresa: str, sugestao_id: str, fornecimento_id: str, correlacao: str) -> None:
        repo = self.repo
        with repo.transacao():
            op = _Operacao(self.agora(), correlacao)
            estado, aceite = self._preparar_mudanca(op, empresa, sugestao_id, fornecimento_id)
            repo.remover_linha(aceite["linhaId"])
            self._recalcular(op, estado.produto_id)
            self._publicar(op)
