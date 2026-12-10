"""Async client for the Powston REST API (https://app.powston.com/api/docs)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import API_BASE

_LOGGER = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=30)


class PowstonError(Exception):
    """Base error."""


class PowstonConnectionError(PowstonError):
    """Network-level failure or persistent 5xx."""


class PowstonAuthError(PowstonError):
    """API key rejected."""


class PowstonSubscriptionError(PowstonError):
    """Account reachable but the Powston subscription is not active (HTTP 403)."""


class PowstonApiError(PowstonError):
    """Unexpected HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class PowstonRefusedError(PowstonError):
    """Powston answered 200 but reported that it did nothing (`"status": false`)."""


def normalize_api_key(raw: str) -> str:
    """Accept keys pasted with or without a leading 'Bearer '."""
    key = raw.strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


class PowstonApi:
    """Thin wrapper around the endpoints the integration uses."""

    def __init__(
        self, session: aiohttp.ClientSession, api_key: str, base_url: str = API_BASE
    ) -> None:
        self._session = session
        self._key = normalize_api_key(api_key)
        self._base = base_url.rstrip("/")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        retries: int = 1,
    ) -> Any:
        url = f"{self._base}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
        }
        last_err: Exception | None = None
        for attempt in range(retries + 1):
            try:
                async with self._session.request(
                    method, url, headers=headers, json=json, params=params, timeout=_TIMEOUT
                ) as resp:
                    if resp.status == 401:
                        raise PowstonAuthError("API key rejected (401)")
                    if resp.status == 403:
                        text = (await resp.text())[:300]
                        if "subscription" in text.lower():
                            raise PowstonSubscriptionError(text)
                        raise PowstonAuthError(f"Forbidden (403): {text}")
                    if resp.status >= 500:
                        text = (await resp.text())[:200]
                        last_err = PowstonConnectionError(f"HTTP {resp.status}: {text}")
                        if attempt < retries:
                            await asyncio.sleep(1.5)
                            continue
                        raise last_err
                    if resp.status >= 400:
                        text = (await resp.text())[:300]
                        raise PowstonApiError(resp.status, text)
                    if resp.status == 204:
                        return None
                    return await resp.json(content_type=None)
            except (TimeoutError, aiohttp.ClientError) as err:
                last_err = err
                if attempt < retries:
                    await asyncio.sleep(1.5)
                    continue
                raise PowstonConnectionError(str(err) or type(err).__name__) from err
        raise PowstonConnectionError(str(last_err))  # pragma: no cover

    # ---- account / topology -------------------------------------------------

    async def get_user(self) -> dict[str, Any]:
        return await self._request("GET", "user")

    async def get_sites(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "sites")
        return [s for s in data if isinstance(s, dict)] if isinstance(data, list) else []

    async def get_site(self, site_id: int) -> dict[str, Any]:
        return await self._request("GET", f"site/{site_id}")

    async def get_inverters(self, site_id: int) -> list[dict[str, Any]]:
        data = await self._request("GET", f"inverters/{site_id}")
        return [i for i in data if isinstance(i, dict)] if isinstance(data, list) else []

    # ---- live data ----------------------------------------------------------

    async def get_runtime_params(self, inverter_id: int) -> dict[str, Any]:
        return await self._request("GET", f"runtime_params/{inverter_id}")

    async def get_inverter_params(self, inverter_id: int) -> dict[str, Any]:
        return await self._request("GET", f"inverter_params/{inverter_id}")

    async def get_inverter_action(self, inverter_id: int) -> dict[str, Any]:
        return await self._request("GET", f"inverter_action/{inverter_id}")

    async def get_my_price(self, site_id: int) -> dict[str, Any]:
        return await self._request("GET", f"my_price/{site_id}")

    async def get_site_statistics(self, site_id: int) -> dict[str, Any]:
        return await self._request("GET", f"site_statistics/{site_id}")

    # ---- control ------------------------------------------------------------

    async def get_manual_actions(self, inverter_id: int) -> list[dict[str, Any]]:
        data = await self._request("GET", f"manual_actions/{inverter_id}")
        return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []

    async def set_manual_action(
        self,
        inverter_id: int,
        mode: str,
        *,
        minutes: int | None = 10,
        notes: str = "Home Assistant",
        start_time: str | None = None,
        end_time: str | None = None,
        min_soc: float | None = None,
        max_soc: float | None = None,
        min_buy_price: float | None = None,
        max_buy_price: float | None = None,
        min_sell_price: float | None = None,
        max_sell_price: float | None = None,
        action_params: dict[str, Any] | None = None,
        export_limit: bool | None = None,
    ) -> Any:
        body: dict[str, Any] = {
            "mode": mode,
            "notes": notes,
            "minutes": minutes,
            "start_time": start_time,
            "end_time": end_time,
            "min_soc": min_soc,
            "max_soc": max_soc,
            "min_buy_price": min_buy_price,
            "max_buy_price": max_buy_price,
            "min_sell_price": min_sell_price,
            "max_sell_price": max_sell_price,
            "action_params": action_params or {},
        }
        # Powston types exportLimit as a non-nullable boolean: send it only when set.
        if export_limit is not None:
            body["exportLimit"] = export_limit
        return await self._request("POST", f"set_manual_action/{inverter_id}", json=body, retries=0)

    async def get_user_codes(self, inverter_id: int) -> list[dict[str, Any]]:
        data = await self._request("GET", f"user_codes/{inverter_id}")
        if not isinstance(data, list):
            return []
        # Strip the (large) source text; entities only need metadata.
        out = []
        for code in data:
            if isinstance(code, dict):
                out.append({k: v for k, v in code.items() if k != "user_code"})
        return out

    async def enable_code(self, code_id: int) -> Any:
        return await self._request("POST", f"enable_code/{code_id}", retries=0)

    async def disable_code(
        self, code_id: int, *, resume_at: str | None = None, reason: str | None = None
    ) -> Any:
        body: dict[str, Any] | None = None
        if resume_at or reason:
            body = {"resume_at": resume_at, "reason": reason, "note": "Home Assistant"}
        return await self._request("POST", f"disable_code/{code_id}", json=body, retries=0)

    async def get_scheduled_changes(
        self, site_id: int, *, include_finished: bool = False
    ) -> list[dict[str, Any]]:
        params = {"include_finished": "true"} if include_finished else None
        data = await self._request("GET", f"scheduled_changes/{site_id}", params=params)
        # The response shape isn't published: accept a bare list or a wrapping object.
        if isinstance(data, dict):
            data = data.get("scheduled_changes", data.get("changes", []))
        return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []

    async def post_scheduled_change(self, site_id: int, body: dict[str, Any]) -> Any:
        return await self._request("POST", f"scheduled_changes/{site_id}", json=body, retries=0)

    async def delete_scheduled_change(self, site_id: int, change_id: int) -> Any:
        return await self._request("DELETE", f"scheduled_changes/{site_id}/{change_id}", retries=0)

    # ---- tuning -------------------------------------------------------------

    async def get_training_parameters(self, site_id: int) -> dict[str, Any]:
        data = await self._request("GET", f"training_parameters/{site_id}")
        return data if isinstance(data, dict) else {}

    async def get_tuning_user_code(self, inverter_id: int) -> dict[str, Any]:
        """The inverter's PowstonAutoTuned script: the one tuning reads and writes."""
        data = await self._request("GET", f"tuning_user_code/{inverter_id}")
        code = data.get("user_code") if isinstance(data, dict) else None
        return code if isinstance(code, dict) else {}

    async def post_training_parameters(self, site_id: int, body: dict[str, Any]) -> Any:
        """Write tuning parameters. Send only the keys being changed.

        Powston reports a refusal as HTTP 200 with `"status": false` and a `report`
        (seen 2026-12-10: "No enabled tunable user code for this site; no variables
        were written."), so a 200 alone doesn't mean anything was written.
        """
        data = await self._request("POST", f"training_parameters/{site_id}", json=body, retries=0)
        if isinstance(data, dict) and data.get("status") is False:
            problems = data.get("problems") or []
            detail = "; ".join(str(x) for x in problems) if problems else ""
            raise PowstonRefusedError(
                " ".join(x for x in (str(data.get("report") or "Refused by Powston."), detail) if x)
            )
        return data
