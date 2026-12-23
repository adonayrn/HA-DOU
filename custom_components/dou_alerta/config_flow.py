"""Tela de configuração."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import DouConexaoError, DouLoginError, InlabsClient, normalizar
from .const import (
    CONF_EMAIL,
    CONF_INTERVALO,
    CONF_NOMES,
    CONF_NOTIFICAR,
    CONF_ORGAO,
    CONF_SENHA,
    DOMAIN,
    INTERVALO_PADRAO,
)

NAO_SAO_DESTINOS = {"send_message", "persistent_notification"}
CADASTRO = {"cadastro": "https://inlabs.in.gov.br/"}

CAMPOS_CONTA = {
    vol.Required(CONF_EMAIL): TextSelector(
        TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
    ),
    vol.Required(CONF_SENHA): TextSelector(
        TextSelectorConfig(
            type=TextSelectorType.PASSWORD, autocomplete="current-password"
        )
    ),
}


def _limpar_nomes(nomes: list[str]) -> list[str]:
    """Tira espaços e repetições."""
    limpos = (" ".join(n.split()) for n in nomes)
    return list({normalizar(n): n for n in limpos if n}.values())


class DouConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pede a conta do INLABS e os nomes a procurar."""

    VERSION = 1

    def _campos_busca(self) -> dict[vol.Marker, Any]:
        destinos = sorted(
            f"notify.{s}"
            for s in self.hass.services.async_services_for_domain("notify")
            if s not in NAO_SAO_DESTINOS
        )
        return {
            vol.Required(CONF_NOMES): TextSelector(TextSelectorConfig(multiple=True)),
            vol.Optional(CONF_ORGAO): TextSelector(),
            vol.Optional(CONF_NOTIFICAR): SelectSelector(
                SelectSelectorConfig(
                    options=destinos,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_INTERVALO, default=INTERVALO_PADRAO): NumberSelector(
                NumberSelectorConfig(min=1, max=24, step=1, mode=NumberSelectorMode.BOX)
            ),
        }

    async def _testar_conta(self, dados: Mapping[str, Any]) -> dict[str, str]:
        sessao = async_create_clientsession(self.hass)
        try:
            await InlabsClient(sessao, dados[CONF_EMAIL], dados[CONF_SENHA]).entrar()
        except DouLoginError:
            return {"base": "invalid_auth"}
        except DouConexaoError:
            return {"base": "cannot_connect"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configura a integração."""
        erros: dict[str, str] = {}
        if user_input is not None:
            dados = user_input | {CONF_NOMES: _limpar_nomes(user_input[CONF_NOMES])}
            await self.async_set_unique_id(dados[CONF_EMAIL].strip().lower())
            self._abort_if_unique_id_configured()
            erros = self._validar_nomes(dados) or await self._testar_conta(dados)
            if not erros:
                return self.async_create_entry(title="DOU (Diário Oficial da União)", data=dados)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(CAMPOS_CONTA | self._campos_busca()), user_input
            ),
            errors=erros,
            description_placeholders=CADASTRO,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Altera os nomes e as opções."""
        entry = self._get_reconfigure_entry()
        erros: dict[str, str] = {}
        if user_input is not None:
            dados = user_input | {CONF_NOMES: _limpar_nomes(user_input[CONF_NOMES])}
            erros = self._validar_nomes(dados)
            if not erros:
                conta = {k: entry.data[k] for k in (CONF_EMAIL, CONF_SENHA)}
                return self.async_update_reload_and_abort(entry, data=conta | dados)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(self._campos_busca()), user_input or entry.data
            ),
            errors=erros,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """O INLABS recusou a senha guardada."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pede a senha nova."""
        entry = self._get_reauth_entry()
        erros: dict[str, str] = {}
        if user_input is not None:
            erros = await self._testar_conta(entry.data | user_input)
            if not erros:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )
        senha = {k: v for k, v in CAMPOS_CONTA.items() if k == CONF_SENHA}
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=vol.Schema(senha), errors=erros
        )

    @staticmethod
    def _validar_nomes(dados: Mapping[str, Any]) -> dict[str, str]:
        nomes = dados[CONF_NOMES]
        if not nomes or any(len(n.split()) < 2 for n in nomes):
            return {CONF_NOMES: "nome_incompleto"}
        return {}
