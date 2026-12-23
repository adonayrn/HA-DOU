"""Testes com um INLABS simulado, no formato do script e dos XML oficiais."""

from datetime import timedelta
import io
from pathlib import Path
import zipfile

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_mock_service,
)

from custom_components.dou_alerta.api import (
    DouConexaoError,
    DouFormatoError,
    DouLoginError,
    InlabsClient,
    procurar_no_zip,
)
from custom_components.dou_alerta.const import DOMAIN, EVENTO_NOVA
from homeassistant.components import persistent_notification
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

CONTA = {"email": "teste@example.com", "senha": "senha-de-teste"}
DADOS = CONTA | {"nomes": ["Maria da Silva"], "intervalo_horas": 2}


@pytest.fixture(autouse=True)
def _habilitar(enable_custom_integrations):
    """Carrega a integração."""


def dia(n=0):
    return dt_util.now().date() - timedelta(days=n)


def materia(pk, texto="Nomear <b>MARIA</b> DA&nbsp;SILVA, matrícula 1", n=0, orgao="Ministério da Saúde/Gabinete", pagina="45", link=True):
    pdf = f"http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=1&amp;pagina={pk}" if link else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?><xml><article id="{pk}9" idMateria="{pk}"
 pubName="DO2" numberPage="{pagina}" editionNumber="236" artType="Portaria" pubDate="{dia(n):%d/%m/%Y}" artCategory="{orgao}"
 pdfPage="{pdf}">
 <body><Identifica><![CDATA[PORTARIA Nº {pk}]]></Identifica><Ementa/>
 <Texto><![CDATA[<p>{texto}</p>]]></Texto></body></article></xml>"""


def zipar(*materias):
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as z:
        z.writestr("foto.jpg", b"x")
        for i, m in enumerate(materias):
            z.writestr(f"{i}.xml", m)
    return saida.getvalue()


@pytest.fixture
def inlabs(monkeypatch):
    """INLABS falso: arquivos por (dia, seção)."""

    class Falso:
        arquivos: dict = {}
        pedidos: list = []
        login_ok = True
        fora = False

    falso = Falso()
    falso.arquivos, falso.pedidos = {}, []

    async def entrar(self):
        if falso.fora:
            raise DouConexaoError("fora do ar")
        if not falso.login_ok:
            raise DouLoginError("recusado")
        self._conectado = True

    async def _baixar(self, data, secao):
        falso.pedidos.append((data, secao))
        if falso.fora:
            raise DouConexaoError("fora do ar")
        return falso.arquivos.get((data, secao))

    monkeypatch.setattr(InlabsClient, "entrar", entrar)
    monkeypatch.setattr(InlabsClient, "_baixar", _baixar)
    return falso


async def esperar(hass):
    await hass.async_block_till_done(wait_background_tasks=True)


async def iniciar(hass, dados=DADOS):
    entry = MockConfigEntry(domain=DOMAIN, data=dados, unique_id=CONTA["email"])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await esperar(hass)
    return entry


def estado(hass, entry, plataforma, chave):
    return hass.states.get(alvo(hass, entry, plataforma, chave))


def alvo(hass, entry, plataforma, chave):
    return er.async_get(hass).async_get_entity_id(
        plataforma, DOMAIN, f"{entry.entry_id}_{chave}"
    )


def test_procura():
    conteudo = zipar(
        materia(1),
        materia(2, "MARIA DA SILVA SAURO e ANA MARIA DA SILVA"),
        materia(3, "MARIA DA SILVANA"),
        materia(4, "José Conceição", orgao="Prefeitura"),
        "<xml><quebrado",
    )
    r = procurar_no_zip(conteudo, ["maria da silva", "Jose Conceicao"])
    assert [(p.id, p.nome) for p in r] == [
        ("1", "maria da silva"),
        ("2", "maria da silva"),
        ("4", "Jose Conceicao"),
    ]
    assert r[0].titulo == "PORTARIA Nº 1"
    assert "Nomear MARIA DA SILVA, matrícula 1" in r[0].trecho
    assert r[0].link.endswith("data=1&pagina=1")
    r = procurar_no_zip(conteudo, ["Jose Conceicao"], "ministerio da saude")
    assert r == []
    with pytest.raises(DouFormatoError):
        procurar_no_zip(zipar("<xml><outro/></xml>"), ["x"])


def test_edicao_so_com_imagem(caplog):
    """Como a extra de 13/12/2026: não há texto, mas não é uma falha."""
    assert procurar_no_zip(zipar(), ["x"]) == []
    assert "foto.jpg" in caplog.text


def test_pagina():
    def pagina(xml):
        return procurar_no_zip(zipar(xml), ["Maria da Silva"])[0].pagina

    assert pagina(materia(7)) == "45"
    assert pagina(materia(7, pagina="")) == "7"  # vem do link do PDF
    assert pagina(materia(7, pagina="0")) == "7"
    assert pagina(materia("x", pagina="")) == ""


async def test_historico_sem_pagina(hass, hass_storage, inlabs):
    """O histórico gravado antes de existir a página continua valendo."""
    entry = MockConfigEntry(domain=DOMAIN, data=DADOS, unique_id=CONTA["email"])
    antiga = procurar_no_zip(zipar(materia(1)), ["Maria da Silva"])[0].como_dict()
    del antiga["pagina"]
    chave = f"{DOMAIN}.{entry.entry_id}"
    hass_storage[chave] = {
        "version": 1,
        "key": chave,
        "data": {
            "alvo": ["maria da silva", "@"],
            "arquivos": [],
            "publicacoes": [antiga],
            "ultima": dia().isoformat(),
        },
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await esperar(hass)
    sensor = estado(hass, entry, "sensor", "recentes")
    assert sensor.state == "1"
    assert sensor.attributes["publicacoes"][0]["pagina"] == ""


async def test_http_login_e_sessao_vencida(hass, aiohttp_server, socket_enabled, monkeypatch):
    """Passa pelo cliente HTTP de verdade, contra um servidor local."""
    from aiohttp import CookieJar, ClientSession, web

    logins = []

    async def logar(req):
        form = await req.post()
        logins.append(form["password"])
        resp = web.Response(text="ok")
        if form["password"] == "certa":
            resp.set_cookie("inlabs_session_cookie", "abc")
        return resp

    async def acessar(req):
        return web.Response(text="<html>login</html>")

    async def index(req):
        assert req.cookies["inlabs_session_cookie"] == "abc"
        # A sessão vence depois do primeiro arquivo, até o próximo login.
        if fechado or (len(logins) == 1 and baixados):
            raise web.HTTPFound("/acessar.php")
        if "dl" not in req.query:
            pasta = req.query["p"]
            itens = ["2026-01-01", "2026-01-04", "2026-01-05"]
            if pasta:
                itens = [f"{pasta}-DO1E.zip"]
                if pasta == "2026-01-05":
                    itens.append(f"{pasta}-DO1.zip")
            return web.Response(text="".join(f"<a>{i}</a>" for i in itens))
        assert req.query["dl"] == f"{req.query['p']}-DO1.zip"
        if req.query["p"] in ("2026-01-04", "2026-01-05", "2026-01-10"):
            return web.Response(text="<html>pagina comum</html>")
        baixados.append(1)
        if req.query["p"] == "2026-01-03":
            return web.Response(status=404)
        return web.Response(body=zipar(materia(1)))

    baixados, fechado = [], []
    app = web.Application()
    app.router.add_post("/logar.php", logar)
    app.router.add_get("/index.php", index)
    app.router.add_get("/acessar.php", acessar)
    srv = await aiohttp_server(app)
    base = "custom_components.dou_alerta.api."
    monkeypatch.setattr(base + "URL_LOGIN", str(srv.make_url("/logar.php")))
    monkeypatch.setattr(base + "URL_DOWNLOAD", str(srv.make_url("/index.php")))
    from datetime import date

    async with ClientSession(cookie_jar=CookieJar(unsafe=True)) as s:
        c = InlabsClient(s, "a@b.c", "certa")
        assert (await c.baixar(date(2026, 1, 1), "DO1")).startswith(b"PK")
        assert (await c.baixar(date(2026, 1, 2), "DO1")).startswith(b"PK")
        assert len(logins) == 2
        assert await c.baixar(date(2026, 1, 3), "DO1") is None
        # Dia sem edição e dia só com edição extra: página comum, não 404.
        assert await c.baixar(date(2026, 1, 10), "DO1") is None
        assert await c.baixar(date(2026, 1, 4), "DO1") is None
        assert len(logins) == 2
        # Arquivo que consta na lista e não veio é erro, não falta de edição.
        with pytest.raises(DouFormatoError, match="2026-01-05-DO1"):
            await c.baixar(date(2026, 1, 5), "DO1")
        fechado.append(1)
        with pytest.raises(DouFormatoError, match="sessão"):
            await c.baixar(date(2026, 1, 1), "DO1")
        assert len(logins) == 3
        with pytest.raises(DouLoginError):
            await InlabsClient(s, "a@b.c", "errada").entrar()


async def test_formulario(hass, inlabs):
    async def abrir(contexto):
        return await hass.config_entries.flow.async_init(DOMAIN, context=contexto)

    async def enviar(f, dados):
        return await hass.config_entries.flow.async_configure(f["flow_id"], dados)

    f = await abrir({"source": "user"})
    f = await enviar(f, DADOS | {"nomes": ["Maria"]})
    assert f["errors"] == {"nomes": "nome_incompleto"}
    inlabs.login_ok = False
    f = await enviar(f, DADOS)
    assert f["errors"] == {"base": "invalid_auth"}
    inlabs.login_ok, inlabs.fora = True, True
    f = await enviar(f, DADOS)
    assert f["errors"] == {"base": "cannot_connect"}
    inlabs.fora = False
    f = await enviar(f, DADOS | {"nomes": [" Maria  da Silva", "MARIA DA SILVA"]})
    assert f["type"] is FlowResultType.CREATE_ENTRY
    await esperar(hass)
    entry = f["result"]
    assert len(entry.data["nomes"]) == 1

    f = await abrir({"source": "reconfigure", "entry_id": entry.entry_id})
    f = await enviar(f, {"nomes": ["João Souza", "Ana Lima"], "intervalo_horas": 4})
    assert f["reason"] == "reconfigure_successful"
    await esperar(hass)
    assert entry.data["nomes"] == ["João Souza", "Ana Lima"]
    assert entry.data["senha"] == CONTA["senha"]


async def test_avisa_uma_vez_e_nao_baixa_de_novo(hass, inlabs):
    eventos = async_capture_events(hass, EVENTO_NOVA)
    avisos = async_mock_service(hass, "notify", "mobile_app_x")
    inlabs.arquivos[(dia(3), "DO2")] = zipar(materia(1, n=3))
    entry = await iniciar(hass, DADOS | {"notificar": "notify.mobile_app_x"})
    assert not eventos  # publicação antiga não gera aviso na instalação
    assert estado(hass, entry, "sensor", "recentes").state == "1"
    assert len(inlabs.pedidos) == 8 * 6

    inlabs.pedidos.clear()
    inlabs.arquivos[(dia(), "DO2")] = zipar(materia(2))
    await entry.runtime_data.async_refresh()
    assert len(inlabs.pedidos) == 2 * 6  # só hoje e ontem
    # Uma extra cresce ao longo do dia.
    inlabs.arquivos[(dia(), "DO2E")] = zipar(materia(5, "nada"))
    await entry.runtime_data.async_refresh()
    inlabs.arquivos[(dia(), "DO2E")] = zipar(materia(5, "nada"), materia(6))
    await entry.runtime_data.async_refresh()
    assert [e.data["id"] for e in eventos] == ["2", "6"]
    assert len(avisos) == 2
    assert avisos[0].data["data"]["clickAction"].endswith("pagina=2")
    assert f"{dia():%d/%m/%Y}, DO2, página 45:" in avisos[0].data["message"]

    # Reiniciar não repete o aviso.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await esperar(hass)
    assert len(avisos) == 2
    assert estado(hass, entry, "sensor", "recentes").state == "3"


async def test_avisos_com_dia_e_link(hass, inlabs):
    """Cada publicação leva o seu link; sem link, o número da edição."""
    avisos = async_mock_service(hass, "notify", "zap")
    base = "https://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data=1&pagina="
    hoje = f"{dia():%d/%m/%Y}"
    # A mesma matéria em duas páginas gera dois links.
    inlabs.arquivos[(dia(), "DO2")] = zipar(
        materia(1), materia(1, pagina="46"), materia(2, link=False)
    )
    entry = await iniciar(hass, DADOS | {"notificar": "notify.zap"})
    textos = [a.data["message"] for a in avisos]
    assert len(textos) == 3
    assert all(hoje in t for t in textos)
    assert textos[0].endswith(f"{base}1") and "página 45" in textos[0]
    assert textos[1].endswith(f"{base}1") and "página 46" in textos[1]
    assert textos[2].endswith("Diário Oficial nº 236")
    painel = persistent_notification._async_get_or_create_notifications(hass)
    texto = painel[f"{DOMAIN}_1"]["message"]
    assert texto.count(hoje) == 3
    assert texto.count(f"]({base}1)") == 2
    assert "PORTARIA Nº 2 (Diário Oficial nº 236)" in texto

    # Com muitas, a lista é dividida e nenhum link se perde.
    avisos.clear()
    inlabs.arquivos[(dia(), "DO2E")] = zipar(*(materia(n) for n in range(100, 112)))
    await entry.runtime_data.async_refresh()
    assert [a.data["title"] for a in avisos] == [
        "12 publicações no Diário Oficial (1 de 2)",
        "12 publicações no Diário Oficial (2 de 2)",
    ]
    tudo = "\n".join(a.data["message"] for a in avisos)
    assert all(f"{base}{n}" in tudo for n in range(100, 112))
    assert tudo.count(hoje) == 12


async def test_falhas(hass, inlabs):
    eventos = async_capture_events(hass, EVENTO_NOVA)
    inlabs.arquivos[(dia(), "DO1")] = zipar(materia(1))
    entry = await iniciar(hass, DADOS | {"notificar": "notify.nao_existe"})
    assert len(eventos) == 1  # a falha do celular não impede o resto
    inlabs.fora = True
    await entry.runtime_data.async_refresh()
    await esperar(hass)
    assert estado(hass, entry, "sensor", "recentes").state == "unavailable"

    inlabs.fora, inlabs.login_ok = False, False
    entry.runtime_data.cliente._conectado = False
    await entry.runtime_data.async_refresh()
    await esperar(hass)
    fluxos = hass.config_entries.flow.async_progress()
    assert [f["step_id"] for f in fluxos] == ["reauth_confirm"]
    inlabs.login_ok = True
    f = await hass.config_entries.flow.async_configure(
        fluxos[0]["flow_id"], {"senha": "nova"}
    )
    assert f["reason"] == "reauth_successful"
    await esperar(hass)
    assert entry.data["senha"] == "nova"
    assert len(eventos) == 1


async def test_busca_rapida_no_painel(hass, inlabs):
    entry = await iniciar(hass)
    inlabs.arquivos[(dia(40), "DO3")] = zipar(materia(7, "Contratar JOÃO SOUZA", n=40))
    inlabs.pedidos.clear()

    async def definir(plataforma, chave, **valor):
        await hass.services.async_call(
            plataforma,
            "set_value",
            {"entity_id": alvo(hass, entry, plataforma, chave)} | valor,
            blocking=True,
        )

    async def apertar():
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": alvo(hass, entry, "button", "buscar")},
            blocking=True,
        )

    await definir("text", "busca_nome", value="Joao Souza")
    await definir("date", "busca_inicio", date=dia(41).isoformat())
    await definir("date", "busca_fim", date=dia(39).isoformat())
    await apertar()
    await esperar(hass)
    assert {p[0] for p in inlabs.pedidos} == {dia(39), dia(40), dia(41)}
    sensor = estado(hass, entry, "sensor", "busca_rapida")
    assert sensor.state == "1"
    assert sensor.attributes["buscando"] is False
    assert sensor.attributes["publicacoes"][0]["id"] == "7"
    assert sensor.attributes["publicacoes"][0]["data"] == dia(40).isoformat()
    assert sensor.attributes["publicacoes"][0]["pagina"] == "45"
    avisos = persistent_notification._async_get_or_create_notifications(hass)
    texto = avisos[f"{DOMAIN}_busca_{entry.entry_id}"]["message"]
    assert f"{dia(40):%d/%m/%Y}, DO2, página 45:" in texto

    for inicio in (dia(38), dia(200)):
        await definir("date", "busca_inicio", date=inicio.isoformat())
        with pytest.raises(ServiceValidationError):
            await apertar()


async def test_acao_buscar(hass, inlabs):
    inlabs.arquivos[(dia(1), "DO1")] = zipar(materia(1, "OUTRA PESSOA", n=1))
    await iniciar(hass)
    r = await hass.services.async_call(
        DOMAIN,
        "buscar",
        {"nome": "Outra Pessoa", "data_inicio": dia(2).isoformat()},
        blocking=True,
        return_response=True,
    )
    assert r["total"] == 1
    assert r["publicacoes"][0]["pagina"] == "45"


async def test_nome_e_logo(hass, hass_client, inlabs):
    """O nome, as entidades do README e a logo chegam ao Home Assistant."""
    assert await async_setup_component(hass, "brands", {})
    entry = await iniciar(hass)
    integracao = await async_get_integration(hass, DOMAIN)
    assert integracao.name == "DOU (Diário Oficial da União)"
    assert alvo(hass, entry, "button", "buscar").startswith("button.dou_")

    cliente = await hass_client()
    resposta = await cliente.get(f"/api/brands/integration/{DOMAIN}/icon.png")
    assert resposta.status == 200
    logo = Path(integracao.file_path) / "brand" / "icon.png"
    assert await resposta.read() == logo.read_bytes()
