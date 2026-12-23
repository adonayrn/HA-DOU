"""Base das entidades."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import DouCoordinator


def preparar(entidade: Entity, coordinator: DouCoordinator, chave: str) -> None:
    """Define identificação e dispositivo comuns."""
    entry = coordinator.config_entry
    entidade._attr_has_entity_name = True
    entidade._attr_translation_key = chave
    entidade._attr_unique_id = f"{entry.entry_id}_{chave}"
    entidade._attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="DOU",
        manufacturer="Imprensa Nacional",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url="https://inlabs.in.gov.br/",
    )
