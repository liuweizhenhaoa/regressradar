"""Company-owned identity, authorization and audit extension points; no local identities."""
from typing import Any, Dict, Optional, Protocol

from starlette.requests import Request


class EnterpriseAdapter(Protocol):
    async def authenticate(self, request: Request) -> Optional[Dict[str, Any]]:
        ...

    async def authorize(self, actor: Dict[str, Any], action: str, resource: str) -> bool:
        ...

    async def audit(self, event: Dict[str, Any]) -> None:
        ...
