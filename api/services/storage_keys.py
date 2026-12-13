"""Ownership checks for storage keys a client sends back to us.

Upload-url endpoints mint keys under an org-scoped prefix; any key later
accepted from a request body must still sit under that prefix, otherwise a
tenant can reference another tenant's files.
"""

from fastapi import HTTPException
from loguru import logger


def key_under_prefix(key: str, prefix: str) -> bool:
    """True when ``key`` is inside ``prefix`` with no path-traversal segments."""
    return key.startswith(prefix) and ".." not in key.split("/")


def require_key_under_prefix(key: str, prefix: str) -> None:
    if not key_under_prefix(key, prefix):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "invalid_storage_key",
                "message": "Storage key does not belong to your organization",
            },
        )


def require_own_ambient_noise_key(configs: dict | None, organization_id: int) -> None:
    """Reject a workflow config whose ambient-noise key is outside the org prefix."""
    key = ((configs or {}).get("ambient_noise_configuration") or {}).get("storage_key")
    if key:
        require_key_under_prefix(key, f"ambient-noise/{organization_id}/")


def ambient_noise_config_for_org(cfg: dict | None, organization_id: int) -> dict | None:
    """Load-time guard: drop a foreign storage_key so the default sound plays."""
    key = (cfg or {}).get("storage_key")
    if key and not key_under_prefix(key, f"ambient-noise/{organization_id}/"):
        logger.warning("Ignoring ambient noise key outside workflow org prefix")
        return {k: v for k, v in cfg.items() if k not in ("storage_key", "storage_backend")}
    return cfg
