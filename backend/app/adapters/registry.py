"""
ORDURA Partner Adapter Registry (Slice 2 — MP-1).

Provides immutable, fail-closed lookup of registered partner adapters by
`delivery_partners.adapter_name` along with deterministic version resolution.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Iterable, Mapping

from backend.app.adapters.base import BasePartnerAdapter
from backend.app.adapters.partner_a import MockPartnerAAdapter
from backend.app.adapters.partner_b import MockPartnerBAdapter
from backend.app.core.exceptions import ParseError


class AdapterRegistry:
    """Immutable, fail-closed registry mapping `adapter_name` -> `BasePartnerAdapter`."""

    def __init__(self, adapters: Iterable[BasePartnerAdapter]) -> None:
        table: dict[str, BasePartnerAdapter] = {}
        for adapter in adapters:
            if not isinstance(adapter, BasePartnerAdapter):
                raise TypeError(
                    f"Expected BasePartnerAdapter instance, got {type(adapter).__name__}."
                )
            name = adapter.adapter_name
            if not isinstance(name, str) or not name or name != name.strip():
                raise ValueError(f"Invalid adapter_name {name!r}.")
            version = adapter.adapter_version
            if not isinstance(version, str) or not version or version != version.strip():
                raise ValueError(f"Invalid adapter_version {version!r} for adapter '{name}'.")
            if name in table:
                raise ValueError(f"Duplicate adapter registration for '{name}'.")
            table[name] = adapter
        self._adapters: Mapping[str, BasePartnerAdapter] = MappingProxyType(table)

    def has(self, adapter_name: str) -> bool:
        """Returns True strictly when `adapter_name` is an exact registered string."""
        if not isinstance(adapter_name, str) or not adapter_name:
            return False
        return adapter_name in self._adapters

    def get(self, adapter_name: str) -> BasePartnerAdapter:
        """
        Resolves `adapter_name` strictly by exact match.
        Fails closed with `ParseError(reason_code='UNSUPPORTED_EVENT')` if unregistered.
        """
        if not isinstance(adapter_name, str) or adapter_name not in self._adapters:
            raise ParseError(
                f"Unregistered or unsupported partner adapter: {adapter_name!r}.",
                reason_code="UNSUPPORTED_EVENT",
                details={"adapter_name": adapter_name if isinstance(adapter_name, str) else None},
            )
        return self._adapters[adapter_name]

    def get_version(self, adapter_name: str) -> str:
        """Returns exact `adapter_version` for a registered adapter (fails closed if unknown)."""
        return self.get(adapter_name).adapter_version

    def list_registered(self) -> tuple[tuple[str, str], ...]:
        """Returns deterministic sorted `(adapter_name, adapter_version)` pairs."""
        return tuple(
            (name, self._adapters[name].adapter_version)
            for name in sorted(self._adapters.keys())
        )


def create_default_adapter_registry() -> AdapterRegistry:
    """Builds the default MVP adapter registry with `mock_partner_a` and `mock_partner_b`."""
    return AdapterRegistry(
        (
            MockPartnerAAdapter(),
            MockPartnerBAdapter(),
        )
    )


DEFAULT_ADAPTER_REGISTRY: AdapterRegistry = create_default_adapter_registry()

__all__ = [
    "AdapterRegistry",
    "create_default_adapter_registry",
    "DEFAULT_ADAPTER_REGISTRY",
]
