"""Nome da busca rápida."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DouConfigEntry, DouCoordinator
from .entity import preparar


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DouConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria o campo de nome."""
    async_add_entities([NomeBusca(entry.runtime_data)])


class NomeBusca(TextEntity):
    """Nome procurado na busca rápida."""

    _attr_should_poll = False
    _attr_native_max = 150

    def __init__(self, coordinator: DouCoordinator) -> None:
        """Prepara o campo."""
        self._coordinator = coordinator
        preparar(self, coordinator, "busca_nome")

    @property
    def native_value(self) -> str:
        """Nome escolhido."""
        return self._coordinator.rapida_nome

    async def async_set_value(self, value: str) -> None:
        """Muda o nome."""
        self._coordinator.rapida_nome = value
        self.async_write_ha_state()
