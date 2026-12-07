from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Callable, Protocol


class DependenciaIndisponivel(Exception):
    """Banco ou broker fora do ar: a requisição responde 503 e a mensagem consumida é reentregue."""


class RepositorioIndisponivel(DependenciaIndisponivel):
    """Lançada pelo repositório quando o banco não responde."""


class BrokerIndisponivel(DependenciaIndisponivel):
    """Lançada pelo `EventBus` quando o broker não confirma a publicação (DG-73: sem outbox)."""


@dataclass(frozen=True)
class ConfigMercado:
    excesso_demanda_minimo_percentual: Decimal = Decimal("0")
    leilao_janela_adesao_minutos: int = 60
    leilao_duracao_horas: int = 24
    leilao_incremento_minimo_percentual: Decimal = Decimal("1")


class EventBus(Protocol):
    def publish(self, topic: str, key: str, message: dict) -> None: ...   # síncrono; falha = BrokerIndisponivel
    def subscribe(self, topic: str, handler: Callable[[dict], None]) -> None: ...
    def disponivel(self) -> bool: ...


class Clock(Protocol):
    def now(self) -> datetime: ...          # datetime com timezone UTC
    def sleep(self, segundos: float) -> None: ...


class ChavesPublicas(Protocol):
    def obter(self, kid: str) -> object | None: ...   # chave pública RSA do kid, ou None se desconhecido


class MercadoRepositorio(Protocol):
    """DG-73: o Mercado lê o `public` dos outros serviços e grava só a sua tabela, `public.mercado`.

    Leituras do `public` (somente leitura; os donos gravam antes de publicar o evento):
    - produto: `{produtoId, nome, unidade}`; só produtos com `unidade_medida` aceita pelo contrato;
    - oferta (`public.fornecimento`): `{fornecimentoId, fornecedorId, produtoId, unidade, preco (2 casas),
      quantidadeDisponivel (0 se inativa), origem (endereço principal do fornecedor ou None)}`;
    - demanda (`public.demanda`): `{demandaId, compradorId, produtoId, unidade, tipo, status, quantidade,
      precoMaximo, destino (endereço principal do comprador ou None), prazoDesejado (fim do dia da
      data_limite), recebidaEm}`.

    Linha de `public.mercado`: `{linhaId, negociacaoId, produtoId, fornecimentoId, demandaId, modo, status,
    quantidade, precoUnitario, participacao, duracaoHoras, criadaEm}`; na leitura vêm também `fornecedorId` e
    `origem` (do fornecimento) e `compradorId` (da demanda, ou None).
    """

    def transacao(self) -> AbstractContextManager[None]: ...
    def disponivel(self) -> bool: ...
    def bloquear_produto(self, produto_id: str) -> None: ...   # até o fim da transação, entre as réplicas
    # public dos outros serviços
    def obter_produto(self, produto_id: str) -> dict | None: ...
    def obter_oferta(self, fornecimento_id: str) -> dict | None: ...
    def listar_ofertas_do_produto(self, produto_id: str) -> list[dict]: ...
    def obter_demanda(self, demanda_id: str) -> dict | None: ...
    def listar_demandas_ativas(self, produto_id: str) -> list[dict]: ...   # únicas e com status ATIVA
    def listar_produtos_ativos(self) -> list[str]: ...   # com demanda ativa ou com linha de leilão
    # public.mercado
    def listar_linhas(self, *, produto_id: str | None = None, negociacao_id: str | None = None,
                      demanda_id: str | None = None, fornecimento_id: str | None = None,
                      status: tuple[str, ...] | None = None) -> list[dict]: ...
    def listar_produtos_em_formacao(self) -> list[str]: ...
    def listar_negociacoes(self, empresa: str, escopo: str, modo: str | None, situacao: str | None,
                           offset: int, limite: int) -> tuple[list[list[dict]], int]: ...
    def inserir_linha(self, linha: dict) -> None: ...
    def atualizar_linha(self, linha: dict) -> None: ...
    def remover_linha(self, linha_id: str) -> None: ...
