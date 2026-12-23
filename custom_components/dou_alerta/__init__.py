"""DOU (Diário Oficial da União) para o Home Assistant."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import DouError
from .const import (
    ATTR_DATA_FIM,
    ATTR_DATA_INICIO,
    ATTR_NOME,
    CONF_ORGAO,
    DOMAIN,
    PLATFORMS,
    SERVICO_BUSCAR,
)
from .coordinator import DouConfigEntry, DouCoordinator, validar_periodo

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ESQUEMA_BUSCAR = vol.Schema(
    {
        vol.Required(ATTR_NOME): vol.All(cv.string, vol.Strip, vol.Length(min=3)),
        vol.Required(ATTR_DATA_INICIO): cv.date,
        vol.Optional(ATTR_DATA_FIM): cv.date,
        vol.Optional(CONF_ORGAO): cv.string,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registra a ação de busca."""

    async def buscar(chamada: ServiceCall) -> ServiceResponse:
        entradas = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entradas:
            raise ServiceValidationError("Configure a integração do DOU primeiro.")
        inicio = chamada.data[ATTR_DATA_INICIO]
        fim = chamada.data.get(ATTR_DATA_FIM) or dt_util.now().date()
        validar_periodo(inicio, fim)
        try:
            achadas = await entradas[0].runtime_data.cliente.buscar(
                [chamada.data[ATTR_NOME]], inicio, fim, chamada.data.get(CONF_ORGAO)
            )
        except DouError as err:
            raise HomeAssistantError(str(err)) from err
        return {
            "total": len(achadas),
            "publicacoes": [p.como_dict() for p in achadas],
        }

    hass.services.async_register(
        DOMAIN,
        SERVICO_BUSCAR,
        buscar,
        schema=ESQUEMA_BUSCAR,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DouConfigEntry) -> bool:
    """Inicia o monitoramento."""
    coordinator = DouCoordinator(hass, entry)
    await coordinator.async_carregar()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # A primeira leitura baixa vários arquivos, então não segura a inicialização.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), "dou_alerta_primeira_leitura"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DouConfigEntry) -> bool:
    """Encerra o monitoramento."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: DouConfigEntry) -> None:
    """Apaga o histórico."""
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
