"""Dublês em memória das portas do §5.1, usados pela suíte de aceitação.

DG-73: o `RepositorioMemoria` imita o `public` do Banco. As tabelas dos outros serviços (produto, fornecimento,
endereço e demanda) são gravadas pelos testes com os métodos `gravar_*`, como os donos gravam antes de publicar o
evento; o Mercado só lê delas e grava `public.mercado`, com as mesmas regras do `RepositorioPostgres`."""
import copy
from contextlib import contextmanager
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from app.adaptadores.postgres import fim_do_dia
from app.contratos import UNIDADES
from app.jsonio import utc

Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")


def _copia(valor):
    return copy.deepcopy(valor)


class ViolacaoDeRestricao(Exception):
    """Como o IntegrityError do PostgreSQL: chave única, FK ou CHECK de `public.mercado`."""


class RepositorioMemoria:
    """`MercadoRepositorio` em memória. Cada transação trabalha sobre uma cópia; uma exceção desfaz tudo e
    descarta as publicações pendentes do `EventBusMemoria` ligado a ele."""

    def __init__(self):
        self._dados = {nome: {} for nome in ("produto", "fornecimento", "endereco", "demanda", "mercado")}
        self._antes = None
        self.falhas: dict[str, object] = {}
        self.bloqueios: list[str] = []
        self.ouvintes: list = []
        self.pronto = True

    # ------------------------------------------------------------ apoio aos testes

    def falhar(self, metodo: str, excecao):
        """Faz `metodo` lançar `excecao` (classe ou instância) em toda chamada."""
        self.falhas[metodo] = excecao

    def _checar(self, metodo: str):
        excecao = self.falhas.get(metodo)
        if excecao is None:
            return
        if isinstance(excecao, type):
            raise excecao(f"falha simulada em {metodo}")
        raise type(excecao)(*excecao.args)

    def _escrita(self, metodo: str):
        self._checar(metodo)
        if self._antes is None:
            raise RuntimeError(f"{metodo} fora de transação")

    @property
    def em_transacao(self) -> bool:
        return self._antes is not None

    def tabela(self, nome: str) -> dict:
        return self._dados[nome]

    # ------------------------------------------------------------ o public dos outros serviços (os donos gravam)

    def gravar_produto(self, produto_id: str, nome: str = "Produto", unidade: str = "TON"):
        self._dados["produto"][produto_id.lower()] = {"nome": nome, "unidade_medida": unidade}

    def gravar_oferta(self, fornecimento_id: str, fornecedor_id: str, produto_id: str, preco, quantidade,
                      ativo: bool = True):
        self._dados["fornecimento"][fornecimento_id.lower()] = {
            "fornecedor_id": fornecedor_id.lower(), "produto_id": produto_id.lower(),
            "preco_unitario": Decimal(str(preco)),
            "quantidade_disponivel": int(Decimal(str(quantidade))), "ativo": ativo}

    def alterar_oferta(self, fornecimento_id: str, **campos):
        self._dados["fornecimento"][fornecimento_id.lower()].update(campos)

    def gravar_endereco(self, empresa_id: str, local: dict | None):
        """Endereço principal da empresa (`None` apaga)."""
        if local is None:
            self._dados["endereco"].pop(empresa_id.lower(), None)
        else:
            self._dados["endereco"][empresa_id.lower()] = {"cidade": local["cidade"], "estado": local["uf"]}

    def gravar_demanda(self, demanda_id: str, comprador_id: str, produto_id: str, quantidade, *, tipo="UNICA",
                       preco_maximo=None, data_limite: date | None = None, status="ATIVA",
                       criada_em: datetime | None = None):
        self._dados["demanda"][demanda_id.lower()] = {
            "comprador_id": comprador_id.lower(), "produto_id": produto_id.lower(),
            "quantidade_desejada": int(Decimal(str(quantidade))),
            "tipo_demanda": tipo, "preco_maximo": None if preco_maximo is None else Decimal(str(preco_maximo)),
            "data_limite": data_limite, "status": status, "data_criacao": criada_em or datetime(2026, 11, 20)}

    def alterar_demanda(self, demanda_id: str, **campos):
        self._dados["demanda"][demanda_id.lower()].update(campos)

    # ------------------------------------------------------------ porta

    @contextmanager
    def transacao(self):
        self._checar("transacao")
        if self._antes is not None:
            raise RuntimeError("Transação aninhada")
        self._antes = _copia(self._dados)
        try:
            yield
        except BaseException:
            self._dados = self._antes
            self._antes = None
            for ouvinte in self.ouvintes:
                ouvinte.descartar()
            raise
        self._antes = None
        for ouvinte in self.ouvintes:
            ouvinte.confirmar()

    def disponivel(self) -> bool:
        self._checar("disponivel")
        return self.pronto

    def bloquear_produto(self, produto_id):
        self._escrita("bloquear_produto")
        self.bloqueios.append(produto_id)

    def _endereco(self, empresa_id: str) -> dict | None:
        endereco = self._dados["endereco"].get(empresa_id)
        if endereco is None or not endereco["cidade"].strip() or not endereco["estado"].strip():
            return None
        return {"cidade": endereco["cidade"].strip(), "uf": endereco["estado"].strip().upper()}

    def _unidade(self, produto_id: str) -> str | None:
        produto = self._dados["produto"].get(produto_id)
        if produto is None or produto["unidade_medida"] not in UNIDADES:
            return None
        return produto["unidade_medida"]

    def obter_produto(self, produto_id):
        self._checar("obter_produto")
        unidade = self._unidade(produto_id)
        if unidade is None:
            return None
        return {"produtoId": produto_id, "nome": self._dados["produto"][produto_id]["nome"], "unidade": unidade}

    def _oferta(self, fornecimento_id: str) -> dict | None:
        linha = self._dados["fornecimento"].get(fornecimento_id)
        if linha is None or self._unidade(linha["produto_id"]) is None:
            return None
        return {
            "fornecimentoId": fornecimento_id, "fornecedorId": linha["fornecedor_id"], "produtoId": linha["produto_id"],
            "unidade": self._unidade(linha["produto_id"]),
            "preco": linha["preco_unitario"].quantize(Q2, rounding=ROUND_HALF_UP),
            "quantidadeDisponivel": Decimal(linha["quantidade_disponivel"] if linha["ativo"] else 0).quantize(Q2),
            "origem": self._endereco(linha["fornecedor_id"]),
        }

    def obter_oferta(self, fornecimento_id):
        self._checar("obter_oferta")
        return self._oferta(fornecimento_id)

    def listar_ofertas_do_produto(self, produto_id):
        self._checar("listar_ofertas_do_produto")
        ofertas = [self._oferta(f) for f, linha in sorted(self._dados["fornecimento"].items())
                   if linha["produto_id"] == produto_id]
        return [oferta for oferta in ofertas if oferta is not None]

    def _demanda(self, demanda_id: str) -> dict | None:
        linha = self._dados["demanda"].get(demanda_id)
        if linha is None or self._unidade(linha["produto_id"]) is None:
            return None
        preco = linha["preco_maximo"]
        return {
            "demandaId": demanda_id, "compradorId": linha["comprador_id"], "produtoId": linha["produto_id"],
            "unidade": self._unidade(linha["produto_id"]), "tipo": linha["tipo_demanda"], "status": linha["status"],
            "quantidade": Decimal(linha["quantidade_desejada"]).quantize(Q2),
            "precoMaximo": None if preco is None else preco.quantize(Q2, rounding=ROUND_HALF_UP),
            "destino": self._endereco(linha["comprador_id"]), "prazoDesejado": fim_do_dia(linha["data_limite"]),
            "recebidaEm": utc(linha["data_criacao"]),
        }

    def obter_demanda(self, demanda_id):
        self._checar("obter_demanda")
        return self._demanda(demanda_id)

    def listar_demandas_ativas(self, produto_id):
        self._checar("listar_demandas_ativas")
        demandas = [self._demanda(d) for d, linha in self._dados["demanda"].items()
                    if linha["produto_id"] == produto_id and linha["status"] == "ATIVA"
                    and (linha["tipo_demanda"] or "UNICA") != "RECORRENTE"]
        return sorted((d for d in demandas if d is not None), key=lambda d: (d["recebidaEm"], d["demandaId"]))

    def listar_produtos_ativos(self):
        self._checar("listar_produtos_ativos")
        produtos = {linha["produto_id"] for linha in self._dados["demanda"].values()
                    if linha["status"] == "ATIVA" and (linha["tipo_demanda"] or "UNICA") != "RECORRENTE"}
        produtos |= {linha["produtoId"] for linha in self._dados["mercado"].values()
                     if linha["modo"] == "LEILAO_DIRETO"}
        return sorted(produtos)

    # ------------------------------------------------------------ public.mercado

    def _linha(self, linha: dict) -> dict:
        fornecimento = self._dados["fornecimento"][linha["fornecimentoId"]]
        demanda = self._dados["demanda"].get(linha["demandaId"]) if linha["demandaId"] else None
        return {**_copia(linha), "fornecedorId": fornecimento["fornecedor_id"],
                "compradorId": demanda["comprador_id"] if demanda else None,
                "origem": self._endereco(fornecimento["fornecedor_id"])}

    def listar_linhas(self, *, produto_id=None, negociacao_id=None, demanda_id=None, fornecimento_id=None,
                      status=None):
        self._checar("listar_linhas")
        filtros = {"produtoId": produto_id, "negociacaoId": negociacao_id, "demandaId": demanda_id,
                   "fornecimentoId": fornecimento_id}
        linhas = [linha for linha in self._dados["mercado"].values()
                  if all(valor is None or linha[campo] == valor for campo, valor in filtros.items())
                  and (status is None or linha["status"] in status)]
        linhas.sort(key=lambda linha: (linha["negociacaoId"], linha["fornecimentoId"]))
        return [self._linha(linha) for linha in linhas]

    def listar_produtos_em_formacao(self):
        self._checar("listar_produtos_em_formacao")
        return sorted({linha["produtoId"] for linha in self._dados["mercado"].values()
                       if linha["status"] == "FORMACAO"})

    def listar_negociacoes(self, empresa, escopo, modo, situacao, offset, limite):
        self._checar("listar_negociacoes")
        grupos: dict[str, list] = {}
        for linha in self.listar_linhas():
            if linha["status"] != "FORMACAO":
                grupos.setdefault(linha["negociacaoId"], []).append(linha)
        visiveis = []
        for linhas in grupos.values():
            status = {linha["status"] for linha in linhas}
            atual = "ABERTA" if "ABERTO" in status else "CONCLUIDA" if "ENCERRADO" in status else "SEM_ACORDO"
            if not (linhas[0]["modo"] == "LEILAO_DIRETO"
                    or (escopo == "BUYER" and any(linha["compradorId"] == empresa for linha in linhas))
                    or (escopo == "SUPPLIER" and any(linha["fornecedorId"] == empresa for linha in linhas))):
                continue
            if (modo is None or linhas[0]["modo"] == modo) and (situacao is None or atual == situacao):
                visiveis.append(linhas)
        visiveis.sort(key=lambda linhas: (min(linha["criadaEm"] for linha in linhas), linhas[0]["negociacaoId"]),
                      reverse=True)
        return [_copia(linhas) for linhas in visiveis[offset:offset + limite]], len(visiveis)

    def _conferir(self, linha: dict, ignorar: str | None = None):
        """Restrições de `public.mercado` (001_mercado.sql)."""
        if linha["quantidade"] <= 0 or linha["quantidade"] != int(linha["quantidade"]):
            raise ViolacaoDeRestricao("ck_mercado_quantidade")
        if linha["produtoId"] not in self._dados["produto"]:
            raise ViolacaoDeRestricao("fk_mercado_produto")
        if linha["fornecimentoId"] not in self._dados["fornecimento"]:
            raise ViolacaoDeRestricao("fk_mercado_fornecimento")
        if linha["demandaId"] is not None and linha["demandaId"] not in self._dados["demanda"]:
            raise ViolacaoDeRestricao("fk_mercado_demanda")
        for chave, outra in self._dados["mercado"].items():
            if (chave != ignorar and outra["negociacaoId"] == linha["negociacaoId"]
                    and outra["fornecimentoId"] == linha["fornecimentoId"]):
                raise ViolacaoDeRestricao("uq_mercado_negociacao_fornecimento")

    @staticmethod
    def _gravavel(linha: dict) -> dict:
        campos = ("linhaId", "negociacaoId", "produtoId", "fornecimentoId", "demandaId", "modo", "status",
                  "quantidade", "precoUnitario", "participacao", "duracaoHoras", "criadaEm")
        dados = {campo: _copia(linha[campo]) for campo in campos}
        dados["quantidade"] = Decimal(dados["quantidade"]).quantize(Q2)
        dados["precoUnitario"] = Decimal(dados["precoUnitario"]).quantize(Q2, rounding=ROUND_HALF_UP)
        if dados["participacao"] is not None:
            dados["participacao"] = Decimal(dados["participacao"]).quantize(Q4)
        return dados

    def inserir_linha(self, linha):
        self._escrita("inserir_linha")
        dados = self._gravavel(linha)
        if dados["linhaId"] in self._dados["mercado"]:
            raise ViolacaoDeRestricao("pk_mercado")
        self._conferir(dados)
        self._dados["mercado"][dados["linhaId"]] = dados

    def atualizar_linha(self, linha):
        self._escrita("atualizar_linha")
        dados = self._gravavel(linha)
        if dados["linhaId"] not in self._dados["mercado"]:
            return
        self._conferir(dados, ignorar=dados["linhaId"])
        self._dados["mercado"][dados["linhaId"]] = dados

    def remover_linha(self, linha_id):
        self._escrita("remover_linha")
        self._dados["mercado"].pop(linha_id, None)


class EventBusMemoria:
    """`EventBus` em memória. Publicações dentro de uma transação só aparecem em `publicados` no commit, como no
    Kafka quando o commit dá certo depois do envio (DG-73); as de fora (DLT) aparecem na hora. Com `falhar_envio`,
    toda publicação lança `BrokerIndisponivel`. Nunca chama handlers de forma síncrona."""

    def __init__(self, repositorio: RepositorioMemoria | None = None):
        self.publicados: list[tuple[str, str, dict]] = []
        self.assinaturas: dict[str, object] = {}
        self.pronto = True
        self.falhar_envio = False
        self._pendentes: list[tuple[str, str, dict]] = []
        self._repositorio = repositorio
        if repositorio is not None:
            repositorio.ouvintes.append(self)

    def publish(self, topic, key, message):
        if self.falhar_envio:
            from app.portas import BrokerIndisponivel
            raise BrokerIndisponivel("falha simulada no broker")
        registro = (topic, key, copy.deepcopy(message))
        if self._repositorio is not None and self._repositorio.em_transacao:
            self._pendentes.append(registro)
        else:
            self.publicados.append(registro)

    def confirmar(self):
        self.publicados.extend(self._pendentes)
        self._pendentes.clear()

    def descartar(self):
        self._pendentes.clear()

    def subscribe(self, topic, handler):
        self.assinaturas[topic] = handler

    def disponivel(self):
        return self.pronto

    def entregar(self, topic, message):
        self.assinaturas[topic](message)

    def do_topico(self, topic) -> list[dict]:
        return [mensagem for topico, _, mensagem in self.publicados if topico == topic]


class RelogioFalso:
    """`Clock` controlado pelo teste; `sleep` só registra o valor."""

    def __init__(self, agora: datetime):
        self.agora = utc(agora)
        self.esperas: list[float] = []

    def now(self) -> datetime:
        return self.agora

    def sleep(self, segundos: float) -> None:
        self.esperas.append(segundos)


def novo_id() -> str:
    return str(uuid4())
