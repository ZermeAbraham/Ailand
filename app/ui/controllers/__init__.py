"""Controladores especializados para el patrón Facade de IslandWindow."""

from __future__ import annotations


class DelegateAttr:
    """Descriptor de delegación 1:1 hacia un atributo de un controlador hijo."""

    __slots__ = ("_controller", "_attr")

    def __init__(self, controller: str, attr: str) -> None:
        self._controller = controller
        self._attr = attr

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        return getattr(getattr(obj, self._controller), self._attr)

    def __set__(self, obj, value) -> None:
        setattr(getattr(obj, self._controller), self._attr, value)
