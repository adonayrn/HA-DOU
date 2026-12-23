"""Cliente do INLABS, o serviço de dados do DOU da Imprensa Nacional.

Segue o script oficial: https://github.com/Imprensa-Nacional/inlabs
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
import html
import io
import logging
import re
import unicodedata
from xml.etree import ElementTree
import zipfile

import aiohttp

_LOGGER = logging.getLogger(__name__)

URL_LOGIN = "https://inlabs.in.gov.br/logar.php"
URL_DOWNLOAD = "https://inlabs.in.gov.br/index.php"
# Sem sessão válida, o INLABS redireciona para esta página.
PAGINA_LOGIN = "/acessar.php"
COOKIE_SESSAO = "inlabs_session_cookie"
SECOES = ("DO1", "DO2", "DO3")
SECOES_EXTRAS = ("DO1E", "DO2E", "DO3E")
TEMPO_LOGIN = aiohttp.ClientTimeout(total=60)
TEMPO_DOWNLOAD = aiohttp.ClientTimeout(total=600)
TAMANHO_TRECHO = 150
EXTENSOES_IMAGEM = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff")

_RE_TAG_BLOCO = re.compile(r"</?(?:p|br|div|tr|td|th|li|table|h\d)\b[^>]*>", re.I)
_RE_TAG = re.compile(r"<[^>]+>")
_RE_PAGINA_LINK = re.compile(r"[?&]pagina=(\d+)", re.IGNORECASE)


class DouError(Exception):
    """Falha ao consultar o DOU."""


class DouConexaoError(DouError):
    """O INLABS não respondeu."""


class DouLoginError(DouError):
    """E-mail ou senha recusados."""


class DouFormatoError(DouError):
    """O INLABS respondeu em um formato desconhecido."""


@dataclass(frozen=True, slots=True)
class Publicacao:
    """Uma publicação que cita um nome procurado."""

    id: str
    nome: str
    titulo: str
    data: str
    secao: str
    orgao: str
    tipo: str
    trecho: str
    link: str
    # Vazias nas publicações guardadas antes de estes campos existirem.
    pagina: str = ""
    edicao: str = ""

    @property
    def chave(self) -> str:
        """Identifica a publicação para um nome."""
        # Uma matéria longa pode citar o nome em mais de uma página.
        local = f"{self.data}|{self.secao}|{self.pagina}"
        return f"{normalizar(self.nome)}|{self.id}|{local}"

    def como_dict(self) -> dict[str, str]:
        """Converte para dicionário."""
        return asdict(self)


def normalizar(texto: str) -> str:
    """Remove acentos, maiúsculas e espaços repetidos."""
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acento.casefold().split())


def _texto(valor: str | None) -> str:
    valor = _RE_TAG.sub("", _RE_TAG_BLOCO.sub(" ", valor or ""))
    return " ".join(html.unescape(valor).split())


def _pagina(artigo: ElementTree.Element, link: str) -> str:
    """Página em que a matéria começa, ou vazio se não for informada."""
    pagina = (artigo.get("numberPage") or "").strip()
    if pagina.isdecimal() and int(pagina):
        return str(int(pagina))
    # Sem o número, o link do PDF costuma trazer a página.
    achada = _RE_PAGINA_LINK.search(link)
    return achada[1] if achada else ""


def _trecho(texto: str, nome: str) -> str:
    """Recorta o texto em volta do nome."""
    # Entre as palavras pode haver diferença de acento, por isso a busca é
    # feita palavra a palavra no texto original.
    palavras = texto.split()
    alvo = normalizar(nome).split()
    limpas = [normalizar(p).strip(".,;:()[]\"'") for p in palavras]
    for i in range(len(palavras) - len(alvo) + 1):
        if limpas[i : i + len(alvo)] == alvo:
            antes = " ".join(palavras[:i])[-TAMANHO_TRECHO:]
            depois = " ".join(palavras[i + len(alvo) :])[:TAMANHO_TRECHO]
            meio = " ".join(palavras[i : i + len(alvo)])
            return f"{antes} {meio} {depois}".strip()
    return texto[: TAMANHO_TRECHO * 2]


def procurar_no_zip(
    conteudo: bytes, nomes: Iterable[str], orgao: str | None = None
) -> list[Publicacao]:
    """Procura os nomes em todas as matérias de um arquivo do INLABS."""
    padroes = [
        (nome, re.compile(rf"(?<!\w){re.escape(normalizar(nome))}(?!\w)"))
        for nome in nomes
    ]
    filtro = normalizar(orgao or "")
    achadas: dict[str, Publicacao] = {}
    materias = 0
    try:
        with zipfile.ZipFile(io.BytesIO(conteudo)) as arquivo:
            membros = [m for m in arquivo.namelist() if not m.endswith("/")]
            if membros and all(m.lower().endswith(EXTENSOES_IMAGEM) for m in membros):
                # Algumas edições extras trazem só a imagem da página, sem texto.
                _LOGGER.warning(
                    "Edição do DOU só com imagem, sem texto para pesquisar: %s",
                    ", ".join(membros),
                )
                return []
            for membro in membros:
                if not membro.lower().endswith(".xml"):
                    continue
                try:
                    raiz = ElementTree.fromstring(arquivo.read(membro))
                except ElementTree.ParseError as err:
                    _LOGGER.warning("Matéria ilegível no DOU (%s): %s", membro, err)
                    continue
                for artigo in raiz.iter("article"):
                    materias += 1
                    for pub in _procurar_no_artigo(artigo, padroes, filtro):
                        achadas.setdefault(pub.chave, pub)
    except zipfile.BadZipFile as err:
        raise DouFormatoError("O INLABS enviou um arquivo corrompido") from err
    if not materias:
        raise DouFormatoError("O arquivo do INLABS não tem matérias reconhecíveis")
    return list(achadas.values())


def _procurar_no_artigo(
    artigo: ElementTree.Element,
    padroes: list[tuple[str, re.Pattern[str]]],
    filtro: str,
) -> list[Publicacao]:
    orgao = _texto(artigo.get("artCategory"))
    if filtro and filtro not in normalizar(orgao):
        return []
    partes = {
        campo: _texto(artigo.findtext(f".//{campo}"))
        for campo in ("Identifica", "Titulo", "SubTitulo", "Ementa", "Texto")
    }
    corpo = " ".join(p for p in partes.values() if p)
    normalizado = normalizar(corpo)
    nomes = [nome for nome, padrao in padroes if padrao.search(normalizado)]
    if not nomes:
        return []
    try:
        data = datetime.strptime(artigo.get("pubDate", ""), "%d/%m/%Y").date()
    except ValueError as err:
        raise DouFormatoError("Matéria do INLABS sem data reconhecível") from err
    tipo = _texto(artigo.get("artType"))
    link = artigo.get("pdfPage", "").strip()
    if not link.startswith(("http://", "https://")):
        link = ""
    # O site do DOU atende por HTTPS, mas o INLABS ainda informa HTTP.
    link = link.replace("http://pesquisa.in.gov.br/", "https://pesquisa.in.gov.br/")
    return [
        Publicacao(
            id=artigo.get("idMateria") or artigo.get("id") or "",
            nome=nome,
            titulo=partes["Identifica"] or partes["Titulo"] or tipo or "Publicação",
            data=data.isoformat(),
            secao=artigo.get("pubName", ""),
            orgao=orgao,
            tipo=tipo,
            trecho=_trecho(corpo, nome),
            link=link,
            pagina=_pagina(artigo, link),
            edicao=_texto(artigo.get("editionNumber")),
        )
        for nome in nomes
    ]


class InlabsClient:
    """Baixa as edições do DOU com a conta do usuário."""

    def __init__(self, sessao: aiohttp.ClientSession, email: str, senha: str) -> None:
        """Guarda a sessão, que deve ter cookies próprios."""
        self._sessao = sessao
        self._email = email
        self._senha = senha
        self._conectado = False
        # Um download por vez, para não pesar no INLABS nem na memória.
        self._trava = asyncio.Lock()

    async def entrar(self) -> None:
        """Faz login."""
        self._sessao.cookie_jar.clear()
        try:
            async with self._sessao.post(
                URL_LOGIN,
                data={"email": self._email, "password": self._senha},
                timeout=TEMPO_LOGIN,
            ) as resposta:
                resposta.raise_for_status()
                await resposta.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise DouConexaoError(f"Erro ao entrar no INLABS: {err}") from err
        self._conectado = any(c.key == COOKIE_SESSAO for c in self._sessao.cookie_jar)
        if not self._conectado:
            raise DouLoginError("O INLABS recusou o e-mail ou a senha")

    async def baixar(self, dia: date, secao: str) -> bytes | None:
        """Baixa uma seção de um dia, ou None se ela não foi publicada."""
        async with self._trava:
            entrou_agora = not self._conectado
            if entrou_agora:
                await self.entrar()
            while True:
                conteudo = await self._baixar(dia, secao)
                if conteudo is None or conteudo.startswith(b"PK"):
                    return conteudo
                # Veio uma página: a sessão venceu ou não houve essa edição.
                publicada = await self._foi_publicada(dia, secao)
                if publicada is False:
                    return None
                if publicada:
                    raise DouFormatoError(
                        f"O INLABS não enviou o arquivo {dia.isoformat()}-{secao}"
                    )
                if entrou_agora:
                    self._conectado = False
                    raise DouFormatoError("O INLABS encerrou a sessão")
                await self.entrar()
                entrou_agora = True

    async def _foi_publicada(self, dia: date, secao: str) -> bool | None:
        """Consulta as listas do INLABS; None se a sessão venceu.

        Em dias sem edição, o INLABS responde com uma página em vez de 404.
        """
        for pasta, item in (
            ("", dia.isoformat()),
            (dia.isoformat(), f"{dia.isoformat()}-{secao}.zip"),
        ):
            lista = await self._listar(pasta)
            if lista is None:
                return None
            if item not in lista:
                return False
        return True

    async def _listar(self, pasta: str) -> str | None:
        """Lê a lista de dias ou de arquivos, ou None se a sessão venceu."""
        try:
            async with self._sessao.get(
                URL_DOWNLOAD, params={"p": pasta}, timeout=TEMPO_LOGIN
            ) as resposta:
                if resposta.url.path.endswith(PAGINA_LOGIN):
                    return None
                resposta.raise_for_status()
                return await resposta.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise DouConexaoError(f"Erro ao consultar o INLABS: {err}") from err

    async def _baixar(self, dia: date, secao: str) -> bytes | None:
        try:
            async with self._sessao.get(
                URL_DOWNLOAD,
                params={"p": dia.isoformat(), "dl": f"{dia.isoformat()}-{secao}.zip"},
                headers={"origem": "736372697074"},
                timeout=TEMPO_DOWNLOAD,
            ) as resposta:
                if resposta.status == 404:
                    return None
                resposta.raise_for_status()
                return await resposta.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise DouConexaoError(f"Erro ao baixar o DOU: {err}") from err

    async def buscar(
        self, nomes: list[str], inicio: date, fim: date, orgao: str | None = None
    ) -> list[Publicacao]:
        """Procura os nomes em todas as edições do período."""
        achadas: dict[str, Publicacao] = {}
        for n in range((fim - inicio).days + 1):
            dia = fim - timedelta(days=n)
            for secao in SECOES + SECOES_EXTRAS:
                if conteudo := await self.baixar(dia, secao):
                    for pub in await asyncio.to_thread(
                        procurar_no_zip, conteudo, nomes, orgao
                    ):
                        achadas.setdefault(pub.chave, pub)
        return sorted(achadas.values(), key=lambda p: p.data, reverse=True)
