"""Datas da busca rápida."""

from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DouConfigEntry, DouCoordinator
from .entity import preparar


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DouConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria os campos de data."""
    async_add_entities(
        [DataBusca(entry.runtime_data, "inicio"), DataBusca(entry.runtime_data, "fim")]
    )


class DataBusca(DateEntity):
    """Data inicial ou final da busca rápida."""

    _attr_should_poll = False

    def __init__(self, coordinator: DouCoordinator, campo: str) -> None:
        """Prepara o campo."""
        self._coordinator = coordinator
        self._campo = campo
        preparar(self, coordinator, f"busca_{campo}")

    @property
    def native_value(self) -> date:
        """Data escolhida."""
        return getattr(self._coordinator, f"rapida_{self._campo}")

    async def async_set_value(self, value: date) -> None:
        """Muda a data."""
        setattr(self._coordinator, f"rapida_{self._campo}", value)
        self.async_write_ha_state()
