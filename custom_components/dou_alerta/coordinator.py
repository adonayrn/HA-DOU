"""Verificação periódica e busca rápida."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ServiceValidationError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    SECOES,
    SECOES_EXTRAS,
    DouError,
    DouLoginError,
    InlabsClient,
    Publicacao,
    normalizar,
    procurar_no_zip,
)
from .const import (
    CONF_EMAIL,
    CONF_INTERVALO,
    CONF_NOMES,
    CONF_NOTIFICAR,
    CONF_ORGAO,
    CONF_SENHA,
    DIAS_DISPONIVEIS,
    DIAS_RECENTES,
    DIAS_RECUPERACAO,
    DOMAIN,
    EVENTO_NOVA,
    INTERVALO_PADRAO,
)

_LOGGER = logging.getLogger(__name__)
MAX_AVISOS_SEPARADOS = 3
# Acima disso a lista é dividida, para não passar do limite do celular.
MAX_POR_AVISO = 10
MAX_LISTA = 50

type DouConfigEntry = ConfigEntry[DouCoordinator]


def data_br(valor: str | date) -> str:
    """Formata a data como dd/mm/aaaa."""
    if isinstance(valor, str):
        valor = date.fromisoformat(valor)
    return valor.strftime("%d/%m/%Y")


def validar_periodo(inicio: date, fim: date) -> None:
    """Recusa períodos que o INLABS não atende."""
    hoje = dt_util.now().date()
    if inicio > fim:
        raise ServiceValidationError("A data inicial é maior que a data final.")
    if fim > hoje:
        raise ServiceValidationError("A data final está no futuro.")
    if inicio < hoje - timedelta(days=DIAS_DISPONIVEIS):
        raise ServiceValidationError(
            f"O INLABS só guarda os últimos {DIAS_DISPONIVEIS} dias."
        )


def _local(p: Publicacao) -> str:
    """Dia, seção e página da publicação."""
    local = f"{data_br(p.data)}, {p.secao}"
    return f"{local}, página {p.pagina}" if p.pagina else local


def _referencia(p: Publicacao) -> str:
    """Link da página ou, sem ele, o número do Diário Oficial."""
    if p.link:
        return p.link
    return f"Diário Oficial nº {p.edicao}" if p.edicao else ""


def _avisos(novas: list[Publicacao]) -> list[tuple[str, str, str]]:
    """Monta título, mensagem e link de toque, sempre com o dia e o link no texto."""
    if len(novas) <= MAX_AVISOS_SEPARADOS:
        return [
            (
                f"{p.nome} no Diário Oficial",
                "\n".join(
                    filter(None, (f"{_local(p)}: {p.titulo}", p.orgao, _referencia(p)))
                ),
                p.link or "/",
            )
            for p in novas
        ]
    partes = [
        novas[i : i + MAX_POR_AVISO] for i in range(0, len(novas), MAX_POR_AVISO)
    ]
    titulo = f"{len(novas)} publicações no Diário Oficial"
    return [
        (
            f"{titulo} ({n} de {len(partes)})" if len(partes) > 1 else titulo,
            "\n\n".join(
                "\n".join(filter(None, (f"{p.nome}, {_local(p)}", _referencia(p))))
                for p in parte
            ),
            "/",
        )
        for n, parte in enumerate(partes, 1)
    ]


def _markdown(publicacoes: list[Publicacao]) -> str:
    linhas = []
    for p in publicacoes[:MAX_LISTA]:
        titulo = p.titulo.replace("[", "(").replace("]", ")")
        if p.link:
            titulo = f"[{titulo}]({p.link})"
        elif p.edicao:
            titulo = f"{titulo} ({_referencia(p)})"
        linhas.append(f"- **{p.nome}**, {_local(p)}: {titulo}")
    if len(publicacoes) > MAX_LISTA:
        linhas.append(f"\nMais {len(publicacoes) - MAX_LISTA} publicações.")
    return "\n".join(linhas)


class DouCoordinator(DataUpdateCoordinator[list[Publicacao]]):
    """Procura os nomes no DOU e avisa quando surge uma publicação nova."""

    config_entry: DouConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DouConfigEntry) -> None:
        """Prepara o coordenador."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                hours=entry.data.get(CONF_INTERVALO, INTERVALO_PADRAO)
            ),
        )
        self.nomes: list[str] = entry.data[CONF_NOMES]
        self.orgao: str | None = entry.data.get(CONF_ORGAO)
        self.cliente = InlabsClient(
            async_create_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_SENHA],
        )
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}"
        )
        self._conhecidas: dict[str, Publicacao] = {}
        self._arquivos: set[str] = set()
        # Dia da última verificação completa; None antes da primeira.
        self._ultima: date | None = None

        hoje = dt_util.now().date()
        self.rapida_nome = self.nomes[0]
        self.rapida_inicio = hoje - timedelta(days=DIAS_RECENTES)
        self.rapida_fim = hoje
        self.rapida_buscando = False
        self.rapida_resultado: list[Publicacao] | None = None
        self.rapida_feita: tuple[str, date, date] | None = None
        self.sinal_rapida = f"{DOMAIN}_{entry.entry_id}_busca_rapida"

    @property
    def _alvo(self) -> list[str]:
        return [*sorted(map(normalizar, self.nomes)), f"@{normalizar(self.orgao or '')}"]

    async def async_carregar(self) -> None:
        """Carrega o que já foi lido e avisado."""
        self.data = []
        if not (salvo := await self._store.async_load()):
            return
        nomes = set(map(normalizar, self.nomes))
        self._conhecidas = {
            p.chave: p
            for p in (Publicacao(**d) for d in salvo["publicacoes"])
            if normalizar(p.nome) in nomes
        }
        # Se os nomes ou o filtro mudaram, as edições são lidas de novo.
        if salvo["alvo"] == self._alvo:
            self._arquivos = set(salvo["arquivos"])
            if salvo["ultima"]:
                self._ultima = date.fromisoformat(salvo["ultima"])
        self.data = self._recentes()

    def _recentes(self) -> list[Publicacao]:
        corte = (dt_util.now().date() - timedelta(days=DIAS_RECENTES)).isoformat()
        return sorted(
            (p for p in self._conhecidas.values() if p.data >= corte),
            key=lambda p: p.data,
            reverse=True,
        )

    async def _async_update_data(self) -> list[Publicacao]:
        hoje = dt_util.now().date()
        dias = DIAS_RECENTES
        if self._ultima:
            # Cobre o tempo em que o Home Assistant ficou desligado.
            dias = min(max(dias, (hoje - self._ultima).days + 2), DIAS_RECUPERACAO)

        novas: list[Publicacao] = []
        try:
            for n in range(dias + 1):
                dia = hoje - timedelta(days=n)
                for secao in SECOES + SECOES_EXTRAS:
                    novas += await self._ler_arquivo(dia, secao, hoje)
        except DouLoginError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DouError as err:
            raise UpdateFailed(str(err)) from err
        else:
            self._ultima = hoje
        finally:
            # Mesmo se a leitura parar no meio, avisa e guarda o que já leu.
            if novas:
                await self._avisar(novas)
            await self._salvar(hoje)
        return self._recentes()

    async def _ler_arquivo(
        self, dia: date, secao: str, hoje: date
    ) -> list[Publicacao]:
        chave = f"{dia.isoformat()}-{secao}"
        if chave in self._arquivos:
            return []
        conteudo = await self.cliente.baixar(dia, secao)
        achadas: list[Publicacao] = []
        if conteudo:
            achadas = await self.hass.async_add_executor_job(
                procurar_no_zip, conteudo, self.nomes, self.orgao
            )
        # A edição normal não muda depois de publicada. Já as extras podem
        # crescer durante o dia, e só são dadas como lidas dois dias depois.
        if (conteudo and secao in SECOES) or dia <= hoje - timedelta(days=2):
            self._arquivos.add(chave)

        novas = [p for p in achadas if p.chave not in self._conhecidas]
        self._conhecidas |= {p.chave: p for p in novas}
        if self._ultima is None:
            # Primeira leitura: avisa só o que saiu hoje.
            return [p for p in novas if p.data == hoje.isoformat()]
        return novas

    async def _salvar(self, hoje: date) -> None:
        corte = (hoje - timedelta(days=DIAS_RECUPERACAO + 5)).isoformat()
        self._arquivos = {a for a in self._arquivos if a >= corte}
        self._conhecidas = {c: p for c, p in self._conhecidas.items() if p.data >= corte}
        await self._store.async_save(
            {
                "alvo": self._alvo,
                "arquivos": sorted(self._arquivos),
                "publicacoes": [p.como_dict() for p in self._conhecidas.values()],
                "ultima": self._ultima.isoformat() if self._ultima else None,
            }
        )

    async def _avisar(self, novas: list[Publicacao]) -> None:
        for p in novas:
            self.hass.bus.async_fire(EVENTO_NOVA, p.como_dict())
        persistent_notification.async_create(
            self.hass,
            _markdown(novas),
            title="Nome encontrado no Diário Oficial",
            notification_id=f"{DOMAIN}_{novas[0].id}",
        )

        servico = self.config_entry.data.get(CONF_NOTIFICAR)
        if not servico:
            return
        for titulo, mensagem, link in _avisos(novas):
            try:
                await self.hass.services.async_call(
                    "notify",
                    servico.removeprefix("notify."),
                    {
                        "title": titulo,
                        "message": mensagem,
                        # url: iPhone; clickAction: Android.
                        "data": {"url": link, "clickAction": link},
                    },
                    blocking=True,
                )
            except Exception:  # noqa: BLE001 - o aviso no painel já foi criado
                _LOGGER.exception("Falha ao enviar o aviso por %s", servico)

    @callback
    def async_iniciar_busca_rapida(self) -> None:
        """Começa a busca do painel, que segue em segundo plano."""
        nome = " ".join(self.rapida_nome.split())
        inicio, fim = self.rapida_inicio, self.rapida_fim
        if len(nome) < 3:
            raise ServiceValidationError("Informe o nome da busca rápida.")
        validar_periodo(inicio, fim)
        if self.rapida_buscando:
            raise ServiceValidationError("Já há uma busca em andamento.")
        self.rapida_buscando = True
        async_dispatcher_send(self.hass, self.sinal_rapida)
        self.config_entry.async_create_background_task(
            self.hass, self._busca_rapida(nome, inicio, fim), "dou_alerta_busca_rapida"
        )

    async def _busca_rapida(self, nome: str, inicio: date, fim: date) -> None:
        try:
            resultado = await self.cliente.buscar([nome], inicio, fim, self.orgao)
        except DouError as err:
            texto = f"A busca falhou: {err}"
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Erro inesperado na busca rápida")
            texto = "A busca falhou. Veja o registro do Home Assistant."
        else:
            self.rapida_resultado = resultado
            self.rapida_feita = (nome, inicio, fim)
            texto = _markdown(resultado) or "Nenhuma publicação encontrada."
        finally:
            self.rapida_buscando = False
        async_dispatcher_send(self.hass, self.sinal_rapida)
        persistent_notification.async_create(
            self.hass,
            texto,
            title=f"Busca no DOU: {nome}, {data_br(inicio)} a {data_br(fim)}",
            notification_id=f"{DOMAIN}_busca_{self.config_entry.entry_id}",
        )
