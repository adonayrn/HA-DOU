"""Sensores do DOU."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import MAX_LISTA, DouConfigEntry, DouCoordinator
from .entity import preparar


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DouConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria os sensores."""
    async_add_entities(
        [SensorRecentes(entry.runtime_data), SensorBuscaRapida(entry.runtime_data)]
    )


class SensorRecentes(CoordinatorEntity[DouCoordinator], SensorEntity):
    """Quantidade de publicações nos últimos 7 dias."""

    _unrecorded_attributes = frozenset({"publicacoes"})

    def __init__(self, coordinator: DouCoordinator) -> None:
        """Prepara o sensor."""
        super().__init__(coordinator)
        preparar(self, coordinator, "recentes")

    @property
    def native_value(self) -> int:
        """Total de publicações."""
        return len(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Lista de publicações."""
        return {
            "publicacoes": [p.como_dict() for p in self.coordinator.data[:MAX_LISTA]]
        }


class SensorBuscaRapida(SensorEntity):
    """Resultado da última busca rápida."""

    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"publicacoes"})

    def __init__(self, coordinator: DouCoordinator) -> None:
        """Prepara o sensor."""
        self._coordinator = coordinator
        preparar(self, coordinator, "busca_rapida")

    async def async_added_to_hass(self) -> None:
        """Atualiza quando uma busca começa ou termina."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._coordinator.sinal_rapida, self.async_write_ha_state
            )
        )

    @property
    def native_value(self) -> int | None:
        """Total encontrado."""
        resultado = self._coordinator.rapida_resultado
        return None if resultado is None else len(resultado)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Período e lista de publicações."""
        coord = self._coordinator
        atributos: dict[str, Any] = {"buscando": coord.rapida_buscando}
        if coord.rapida_resultado is not None and coord.rapida_feita:
            nome, inicio, fim = coord.rapida_feita
            atributos |= {
                "nome": nome,
                "data_inicio": inicio.isoformat(),
                "data_fim": fim.isoformat(),
                "publicacoes": [
                    p.como_dict() for p in coord.rapida_resultado[:MAX_LISTA]
                ],
            }
        return atributos
