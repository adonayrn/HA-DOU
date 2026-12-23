"""Botões do DOU."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import DouConfigEntry, DouCoordinator
from .entity import preparar


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DouConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria o botão."""
    async_add_entities([BotaoBuscar(entry.runtime_data)])


class BotaoBuscar(ButtonEntity):
    """Faz a busca rápida."""

    def __init__(self, coordinator: DouCoordinator) -> None:
        """Prepara o botão."""
        self._coordinator = coordinator
        preparar(self, coordinator, "buscar")

    async def async_press(self) -> None:
        """Busca no período escolhido."""
        self._coordinator.async_iniciar_busca_rapida()
