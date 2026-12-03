"""Shared skeleton for the Trident agents.

Config loading (dotenv), chain RPC endpoints for Ethereum and Base,
and small helpers every agent reuses. No secrets live here — any API
key comes from the environment only, and the demo works without one.
"""

from __future__ import annotations

import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

CHAINS = {
    "ethereum": {
        "name": "Ethereum",
        "chain_id": 1,
        "rpc_env": "ETH_RPC_URL",
        "default_rpc": "https://eth.llamarpc.com",
    },
    "base": {
        "name": "Base",
        "chain_id": 8453,
        "rpc_env": "BASE_RPC_URL",
        "default_rpc": "https://mainnet.base.org",
    },
}

# Public RPCs, tried in order. Public endpoints go down or rate-limit;
# the agent fails over instead of dying on one bad host.
DEFAULT_RPCS = {
    "ethereum": [
        "https://eth.llamarpc.com",
        "https://ethereum.publicnode.com",
        "https://eth.drpc.org",
        "https://cloudflare-eth.com",
        "https://1rpc.io/eth",
    ],
    "base": [
        "https://mainnet.base.org",
        "https://base.llamarpc.com",
        "https://base.publicnode.com",
        "https://1rpc.io/base",
    ],
}


def chain_config(chain: str) -> dict:
    """Config for a supported chain name (``ethereum`` or ``base``)."""
    key = chain.lower()
    if key not in CHAINS:
        raise ValueError(
            f"Unsupported chain {chain!r}; supported: {', '.join(sorted(CHAINS))}"
        )
    cfg = dict(CHAINS[key])
    cfg["rpc_url"] = os.environ.get(cfg["rpc_env"]) or cfg["default_rpc"]
    return cfg


@lru_cache(maxsize=None)
def get_web3(chain: str):
    """Cached Web3 client for a chain. Tries the configured RPC first,
    then public fallbacks; raises if none respond."""
    from web3 import Web3

    cfg = chain_config(chain)
    candidates = []
    env_url = os.environ.get(cfg["rpc_env"])
    if env_url:
        candidates.append(env_url)
    candidates += [u for u in DEFAULT_RPCS[chain.lower()] if u not in candidates]
    for url in candidates:
        w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 10}))
        try:
            w3.eth.block_number  # probe: must answer before we trust it
            return w3
        except Exception:
            continue
    raise RuntimeError(f"No working RPC for {chain} (tried {len(candidates)} endpoints)")


def http_get_json(url: str, params: dict | None = None, timeout: int = 20):
    """GET JSON from a public API. Returns (data, error); error is None on success."""
    import requests

    try:
        resp = requests.get(
            url,
            params=params,
            timeout=timeout,
            headers={"User-Agent": "Trident-Safety/0.1"},
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        return resp.json(), None
    except Exception as exc:  # network down, timeout, bad JSON — never crash
        return None, f"{type(exc).__name__}: {exc}"
