"""To-do list platform: manage the router diversion IP list."""

from __future__ import annotations

from typing import Any

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import RppError
from .const import DOMAIN
from .coordinator import RppCoordinator
from .entity import RppEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c: RppCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([RppIpTodoList(c, entry.entry_id)])


class RppIpTodoList(RppEntity, TodoListEntity):
    """Each to-do item is one IP / CIDR in the panel's diversion list."""

    _attr_name = "分流 IP 列表"
    _attr_icon = "mdi:format-list-bulleted"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "ip_todo_list")

    @property
    def todo_items(self) -> list[TodoItem]:
        items: list[TodoItem] = []
        for entry in self.status.get("ips") or []:
            items.append(
                TodoItem(
                    uid=entry.get("ip"),
                    summary=entry.get("ip"),
                    description=entry.get("note") or "",
                    status=TodoItemStatus.NEEDS_ACTION,
                )
            )
        return items

    async def async_create_todo_item(self, item: TodoItem) -> None:
        ip = (item.summary or "").strip()
        if not ip:
            raise HomeAssistantError("IP 不能为空")
        try:
            await self.api.add_ip(ip, item.description or "")
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Update the note of an existing IP (uid is the IP)."""
        uid = (item.uid or "").strip()
        if not uid:
            raise HomeAssistantError("缺少 IP")
        note = item.description or ""
        try:
            # panel has no 'edit note' API: remove + re-add with the new note
            await self.api.remove_ip(uid)
            await self.api.add_ip(uid, note)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        try:
            for uid in uids:
                await self.api.remove_ip(uid)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
