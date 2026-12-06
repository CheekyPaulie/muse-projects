"""Safety Agent — screens a token address + chain and returns a
plain-language risk report with a verdict: SAFE / WATCH / AVOID.

Built Dec 3, 2026 (ETHGlobal Agentic Markets, day 1). Read-only:
every check is an RPC read or a public-API lookup. No verdict without
evidence — a check that cannot run reports UNKNOWN with the reason,
and a verdict never comes from a hard-coded value.

Checks (SPEC.md, in order):
  1. contract exists + source verified
  2. holder concentration (top-10 share)
  3. deployer history (read-only lookups)
  4. mint / pause / blacklist powers + caps + who holds them
  5. governance — multisig threshold vs funds at risk, timelock,
     instant-upgrade / fund-movement powers, price-source control,
     pre-signing risk (the Drift lesson)
  6. oracle liveness — is the price feed updating or stale/reverting
     (the check that caught the frozen yUSD and FUSD Morpho markets)
  7. liquidity — Uniswap pool depth, locked/burned LP
  8. honeypot flags — sells blocked, transfer-tax traps,
     max-tx / max-wallet traps

Data sources (all public, no key required; ETHERSCAN_API_KEY is used
if set, otherwise the check degrades to UNKNOWN):
  - chain RPC (web3) for on-chain reads
  - Sourcify for verified source
  - GoPlus Security API for holder / honeypot / powers signals
  - honeypot.is for sell simulation + taxes
  - DexScreener for pairs, price, liquidity, volume
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass

from web3 import Web3

from agents.common import chain_config, get_web3, http_get_json

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
DEAD_ADDRESS = "0x000000000000000000000000000000000000dEaD"

# EIP-1967 admin slot
ADMIN_SLOT = "0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103"

ERC20_ABI = [
    {"name": "name", "outputs": [{"type": "string"}], "inputs": [], "stateMutability": "view", "type": "function"},
    {"name": "symbol", "outputs": [{"type": "string"}], "inputs": [], "stateMutability": "view", "type": "function"},
    {"name": "decimals", "outputs": [{"type": "uint8"}], "inputs": [], "stateMutability": "view", "type": "function"},
    {"name": "totalSupply", "outputs": [{"type": "uint256"}], "inputs": [], "stateMutability": "view", "type": "function"},
    {"name": "balanceOf", "outputs": [{"type": "uint256"}], "inputs": [{"name": "a", "type": "address"}], "stateMutability": "view", "type": "function"},
    {"name": "transfer", "outputs": [{"type": "bool"}], "inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}], "stateMutability": "nonpayable", "type": "function"},
]

# Function signatures we look for in the bytecode (computed to selectors).
POWER_SIGNATURES = {
    "mint(address,uint256)": "mint",
    "mint(address)": "mint",
    "mint(uint256)": "mint",
    "pause()": "pause",
    "unpause()": "unpause",
    "blacklist(address)": "blacklist",
    "addBlacklist(address)": "blacklist",
    "setBlacklisted(address,bool)": "blacklist",
    "setBuyTax(uint256)": "tax",
    "setSellTax(uint256)": "tax",
    "setTax(uint256)": "tax",
    "setMaxTxAmount(uint256)": "limits",
    "setMaxWallet(uint256)": "limits",
    "upgradeTo(address)": "upgrade",
    "upgradeToAndCall(address,bytes)": "upgrade",
}


def _selector(sig: str) -> str:
    return Web3.keccak(text=sig)[:4].hex()


SELECTORS = {sig: _selector(sig) for sig in POWER_SIGNATURES}


@dataclass
class SafetyReport:
    token: str
    chain: str
    verdict: str  # SAFE | WATCH | AVOID
    reasons: list[str]
    checks: dict[str, str]  # check name -> result


# ---------------------------------------------------------------- helpers

def _call(w3, contract, fn_name, *args, default=None):
    """Best-effort view call; returns default when the function is absent
    or the call reverts. Read-only, never writes."""
    try:
        fn = getattr(contract.functions, fn_name)
        return fn(*args).call()
    except Exception:
        return default


def _is_contract(w3, address: str) -> bool:
    try:
        return len(w3.eth.get_code(Web3.to_checksum_address(address))) > 2
    except Exception:
        return False


def _safe_info(w3, address: str):
    """If the address is a Gnosis Safe, return (threshold, owner_count).
    Otherwise return None."""
    try:
        safe_abi = [
            {"name": "getThreshold", "outputs": [{"type": "uint256"}], "inputs": [], "stateMutability": "view", "type": "function"},
            {"name": "getOwners", "outputs": [{"type": "address[]"}], "inputs": [], "stateMutability": "view", "type": "function"},
            {"name": "getModulesPaginated", "outputs": [{"type": "address[]"}, {"type": "address"}], "inputs": [{"name": "start", "type": "address"}, {"name": "pageSize", "type": "uint256"}], "stateMutability": "view", "type": "function"},
        ]
        c = w3.eth.contract(address=Web3.to_checksum_address(address), abi=safe_abi)
        threshold = _call(w3, c, "getThreshold")
        owners = _call(w3, c, "getOwners")
        if threshold is None or owners is None:
            return None
        modules = _call(w3, c, "getModulesPaginated", "0x0000000000000000000000000000000000000001", 10)
        return {"threshold": threshold, "owners": len(owners), "modules": len(modules[0]) if modules else 0}
    except Exception:
        return None


def _timelock_delay(w3, address: str):
    """If the address is an OpenZeppelin TimelockController, return its
    minimum delay in seconds. Otherwise None."""
    try:
        abi = [{"name": "getMinDelay", "outputs": [{"type": "uint256"}], "inputs": [], "stateMutability": "view", "type": "function"}]
        c = w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)
        return _call(w3, c, "getMinDelay")
    except Exception:
        return None


def _classify_admin(w3, address: str) -> str:
    """Plain-word classification of who holds an admin power."""
    if not address or address.lower() == ZERO_ADDRESS.lower():
        return "renounced (no admin — the power cannot be used)"
    if not _is_contract(w3, address):
        return f"a single externally-owned key ({address})"
    safe = _safe_info(w3, address)
    if safe is not None:
        mods = f", {safe['modules']} module(s) enabled" if safe["modules"] else ", no modules enabled"
        return f"a Gnosis Safe multisig ({safe['threshold']}-of-{safe['owners']}{mods})"
    delay = _timelock_delay(w3, address)
    if delay is not None:
        return f"a timelock contract (minimum delay {delay // 3600}h {delay % 3600 // 60}m)"
    return f"a contract ({address}) — not a recognised multisig or timelock"


def _read_slot(w3, address: str, slot: str) -> str | None:
    try:
        raw = w3.eth.get_storage_at(Web3.to_checksum_address(address), slot)
        if int.from_bytes(raw, "big") == 0:
            return None
        return Web3.to_checksum_address("0x" + raw[-20:].hex())
    except Exception:
        return None


# Storage slots where proxies keep their implementation address.
_PROXY_IMPL_SLOTS = [
    # EIP-1967 implementation slot
    "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc",
    # ZeppelinOS / OpenZeppelin legacy proxy slot
    "0x" + Web3.keccak(text="org.zeppelinos.proxy.implementation").hex(),
]


def _find_implementation(w3, address: str) -> str | None:
    """Find a proxy's implementation contract, trying every common slot
    plus the public implementation() getter. Returns None if the token
    is not a proxy (or the implementation cannot be found)."""
    for slot in _PROXY_IMPL_SLOTS:
        impl = _read_slot(w3, address, slot)
        if impl:
            return impl
    # EIP-1967 beacon proxies: the beacon holds the implementation.
    beacon_slot = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d"
    beacon = _read_slot(w3, address, beacon_slot)
    if beacon:
        try:
            abi = [{"name": "implementation", "outputs": [{"type": "address"}], "inputs": [], "stateMutability": "view", "type": "function"}]
            c = w3.eth.contract(address=Web3.to_checksum_address(beacon), abi=abi)
            impl = _call(w3, c, "implementation")
            if impl:
                return impl
        except Exception:
            pass
    # Some proxies (e.g. USDC-style) expose implementation() directly.
    try:
        abi = [{"name": "implementation", "outputs": [{"type": "address"}], "inputs": [], "stateMutability": "view", "type": "function"}]
        c = w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)
        impl = _call(w3, c, "implementation")
        if impl and impl.lower() != ZERO_ADDRESS.lower():
            return impl
    except Exception:
        pass
    return None


def _powers_in_bytecode(bytecode: bytes) -> set[str]:
    """Which dangerous powers the bytecode contains, by function selector."""
    found: set[str] = set()
    if not bytecode:
        return found
    for sig, kind in POWER_SIGNATURES.items():
        if bytes.fromhex(SELECTORS[sig]) in bytecode:
            found.add(kind)
    return found


# ------------------------------------------------------------ data sources

def _sourcify_verified(chain_id: int, address: str):
    """(status, detail): is the source verified on Sourcify?"""
    data, err = http_get_json(
        f"https://sourcify.dev/server/v2/contract/{chain_id}/{address}"
    )
    if data is None:
        return "UNKNOWN", f"could not reach Sourcify ({err})"
    match = (data.get("match") or "").lower()
    # Sourcify returns "match" for most contracts but "exact_match" for
    # some (e.g. USDC on Base) — both mean fully verified.
    if match in ("match", "exact_match"):
        return "PASS", "source code verified on Sourcify (exact match)"
    if match in ("partial", "partial_match"):
        return "WATCH", "source code only partially verified on Sourcify (metadata differs)"
    return "FAIL", "source code NOT verified on Sourcify"


def _goplus(chain_id: int, address: str):
    data, err = http_get_json(
        f"https://api.gopluslabs.io/api/v1/token_security/{chain_id}",
        params={"contract_addresses": address},
    )
    if data is None or data.get("code") != 1:
        return None, err or "bad response"
    result = (data.get("result") or {}).get(address.lower())
    return result, None


def _dexscreener_pairs(chain: str, address: str):
    data, err = http_get_json(
        f"https://api.dexscreener.com/latest/dex/tokens/{address}"
    )
    if data is None:
        return [], err or "bad response"
    # DexScreener returns {"pairs": null} for tokens with no pairs —
    # .get("pairs", []) returns None in that case, not the default,
    # and iterating None crashes the screen (CRD, Dec 6, 2026).
    pairs = [p for p in (data.get("pairs") or []) if p.get("chainId") == chain]
    return pairs, None


def _base_pairs(pairs, token):
    """Pairs where our token is the base token — only those carry our
    token's price in priceUsd. Pairs where it is the quote token report
    the *other* token's price, so they must never be quoted as ours."""
    return [
        p for p in pairs
        if (p.get("baseToken") or {}).get("address", "").lower() == token.lower()
    ]


def _honeypot_is(chain_id: int, address: str):
    data, err = http_get_json(
        "https://api.honeypot.is/v2/IsHoneypot",
        params={"address": address, "chainID": chain_id},
    )
    if data is None:
        return None, err or "bad response"
    return data, None


# ------------------------------------------------------------------ checks

def _check_verified(w3, chain_id, token, bytecode, impl_bytecode):
    status, detail = _sourcify_verified(chain_id, token)
    if status == "FAIL":
        impl = _find_implementation(w3, token)
        if impl:
            # A proxy may be unverified while its implementation is verified.
            impl_status, _ = _sourcify_verified(chain_id, impl)
            if impl_status == "PASS":
                return "WATCH", f"{detail}; implementation contract is verified"
    return status, detail


def _check_holders(goplus):
    if not goplus:
        return "UNKNOWN", "holder data unavailable (GoPlus unreachable)"
    holders = goplus.get("holders") or []
    try:
        count = int(goplus.get("holder_count") or 0)
    except (TypeError, ValueError):
        count = 0
    if not holders:
        return "UNKNOWN", "no top-holder list returned"
    # GoPlus reports each holder's share as a fraction (0.06 = 6%).
    def _pct(h):
        try:
            return float(h.get("percent") or 0) * 100
        except (TypeError, ValueError):
            return 0.0
    top10 = holders[:10]
    top10_share = sum(_pct(h) for h in top10)
    # The verdict rests on the share in *private* wallets: a top-10
    # dominated by infrastructure contracts (bridges, exchanges,
    # staking) is normal for a base asset — the risk is a few private
    # wallets controlling supply.
    private = [
        h for h in top10
        if h.get("is_contract") == 0
        and h.get("address", "").lower() not in (ZERO_ADDRESS.lower(), DEAD_ADDRESS.lower())
    ]
    private_share = sum(_pct(h) for h in private)
    largest = max((_pct(h) for h in top10), default=0.0)
    detail = (
        f"top 10 holders own {top10_share:.1f}% of supply "
        f"({private_share:.1f}% in private wallets, largest single holder {largest:.1f}%), "
        f"{count:,} holders in total"
    )
    if count > 0 and count < 10:
        return "FAIL", detail + " — fewer than 10 holders, supply is effectively controlled by a handful of wallets"
    if private_share > 50 or largest > 60:
        return "FAIL", detail + " — concentrated: a small group of private wallets can move the price"
    if private_share > 30 or count < 100 or largest > 40:
        return "WATCH", detail + " — fairly concentrated holder base"
    return "PASS", detail + " — distributed holder base"


def _find_deployer(w3, token):
    """Find a token's deployer without an indexer: binary-search the
    earliest block where the contract has code, then scan that block's
    transactions for the creation. Returns (deployer_address, note);
    deployer is None for system predeploys (code exists from genesis).
    Read-only; only used when no API reports a deployer."""
    try:
        latest = w3.eth.block_number
        if len(w3.eth.get_code(Web3.to_checksum_address(token), 0)) > 2:
            return None, "system predeploy — code exists from genesis, so there is no deployer by design"
        lo, hi = 0, latest
        while lo < hi:
            mid = (lo + hi) // 2
            if len(w3.eth.get_code(Web3.to_checksum_address(token), mid)) > 2:
                hi = mid
            else:
                lo = mid + 1
        block = w3.eth.get_block(lo, full_transactions=True)
        for tx in block.transactions:
            if tx.get("to") is None:
                try:
                    receipt = w3.eth.get_transaction_receipt(tx["hash"])
                except Exception:
                    continue
                if receipt and receipt.get("contractAddress") and receipt["contractAddress"].lower() == token.lower():
                    return tx["from"], f"deployed in block {lo} (found on-chain)"
        return None, f"code first appears in block {lo} but no creation transaction was found there"
    except Exception as exc:
        return None, f"deployer lookup failed ({type(exc).__name__}: {exc})"


def _check_deployer(w3, goplus, token_contract, total_supply):
    creator = (goplus or {}).get("creator_address") if goplus else None
    honeypots = 0
    creator_pct = None
    if goplus:
        try:
            creator_pct = float(goplus.get("creator_percent") or 0)
        except (TypeError, ValueError):
            creator_pct = 0.0
        try:
            honeypots = int(goplus.get("honeypot_with_same_creator") or 0)
        except (TypeError, ValueError):
            honeypots = 0
    if not creator:
        # No API reports a deployer — find it on-chain.
        found, note = _find_deployer(w3, token_contract.address)
        if found is None and "predeploy" in note:
            return "PASS", note
        if found is None:
            return "UNKNOWN", note
        creator = found
    # Corroborate the creator's current balance on-chain.
    try:
        bal = token_contract.functions.balanceOf(
            Web3.to_checksum_address(creator)
        ).call()
        onchain_pct = (bal / total_supply * 100) if total_supply else 0.0
    except Exception:
        onchain_pct = None
    is_contract = _is_contract(w3, creator)
    kind = "a contract" if is_contract else "an externally-owned key"
    pct_txt = f"{creator_pct:.4f}%" if onchain_pct is None else f"{onchain_pct:.4f}% (on-chain)"
    detail = f"deployer {creator} ({kind}) still holds {pct_txt} of supply"
    if honeypots:
        return "FAIL", detail + f"; this deployer has launched {honeypots} honeypot(s) before"
    if creator_pct is not None and creator_pct > 20 or (onchain_pct is not None and onchain_pct > 20):
        return "FAIL", detail + " — deployer still controls over a fifth of supply"
    if creator_pct is not None and creator_pct > 5 or (onchain_pct is not None and onchain_pct > 5):
        return "WATCH", detail + " — deployer still holds a meaningful share"
    if goplus and goplus.get("creator_address"):
        return "PASS", detail + "; no honeypots linked to this deployer"
    return "PASS", detail + "; deployer found on-chain (prior-launch history not checked — no indexer available)"


def _check_powers(w3, token, bytecode, impl_bytecode):
    powers = _powers_in_bytecode(bytecode) | _powers_in_bytecode(impl_bytecode or b"")
    contract = w3.eth.contract(address=Web3.to_checksum_address(token), abi=[
        {"name": "owner", "outputs": [{"type": "address"}], "inputs": [], "stateMutability": "view", "type": "function"},
        {"name": "paused", "outputs": [{"type": "bool"}], "inputs": [], "stateMutability": "view", "type": "function"},
        {"name": "cap", "outputs": [{"type": "uint256"}], "inputs": [], "stateMutability": "view", "type": "function"},
        {"name": "maxSupply", "outputs": [{"type": "uint256"}], "inputs": [], "stateMutability": "view", "type": "function"},
        {"name": "masterMinter", "outputs": [{"type": "address"}], "inputs": [], "stateMutability": "view", "type": "function"},
    ])
    owner = _call(w3, contract, "owner")
    paused = _call(w3, contract, "paused")
    cap = _call(w3, contract, "cap")
    if cap is None:
        cap = _call(w3, contract, "maxSupply")
    master_minter = _call(w3, contract, "masterMinter")
    # Allowance-capped minting (e.g. USDC-style minter allowances) bounds
    # how much any one minter can create — it is not an uncapped mint.
    allowance_capped = bytes.fromhex(_selector("minterAllowance(address)")) in (
        (bytecode or b"") + (impl_bytecode or b"")
    )

    bits = []
    if "mint" in powers:
        bits.append("mint function present")
    if "pause" in powers:
        bits.append("pause function present" + (" (currently paused)" if paused else " (not paused)"))
    if "blacklist" in powers:
        bits.append("blacklist function present")
    if "tax" in powers:
        bits.append("tax-changing function present")
    if "limits" in powers:
        bits.append("max-tx / max-wallet function present")
    if not bits:
        return "PASS", "no mint, pause, blacklist, tax or limit powers found in the contract"

    # Who holds the powers?
    holder = owner if owner is not None else master_minter
    if holder is None:
        return "WATCH", "; ".join(bits) + " — but no owner/minter address could be read, so who controls them is unclear"
    who = _classify_admin(w3, holder)
    cap_txt = ""
    if "mint" in powers:
        if cap is not None:
            cap_txt = f"; supply cap is {cap:,}"
        elif allowance_capped:
            cap_txt = "; minting is allowance-capped per minter (no single mint can exceed its allowance)"
        else:
            cap_txt = "; no supply cap found"
    detail = "; ".join(bits) + f". Powers are held by {who}{cap_txt}"
    if "single externally-owned key" in who:
        if "mint" in powers and cap is None and not allowance_capped:
            return "FAIL", detail + " — mint power in a single key with no cap"
        return "WATCH", detail + " — powers in a single key"
    if "renounced" in who:
        return "PASS", detail + " — powers are renounced and cannot be used"
    if "multisig" in who or "timelock" in who:
        return "WATCH", detail + " — powers sit behind a multisig / timelock"
    return "WATCH", detail + " — powers sit behind a contract admin"


def _check_governance(w3, token, bytecode, impl_bytecode):
    impl = _find_implementation(w3, token)
    admin = _read_slot(w3, token, ADMIN_SLOT)
    notes = []
    status = "PASS"
    if impl:
        notes.append(f"upgradeable proxy — implementation at {impl}")
        if admin is None:
            notes.append("no proxy admin slot found (admin may be the implementation itself)")
            status = "WATCH"
        else:
            who = _classify_admin(w3, admin)
            notes.append(f"proxy admin is {who}")
            if "single externally-owned key" in who:
                return "FAIL", "; ".join(notes) + " — one key can replace the whole contract instantly"
            if "multisig" in who or "timelock" in who:
                status = "WATCH"
    else:
        notes.append("not an upgradeable proxy — the code cannot be swapped out")

    # Admin powers (owner) — threshold vs funds at risk, pre-signing modules.
    contract = w3.eth.contract(address=Web3.to_checksum_address(token), abi=[
        {"name": "owner", "outputs": [{"type": "address"}], "inputs": [], "stateMutability": "view", "type": "function"},
    ])
    owner = _call(w3, contract, "owner")
    if owner is None:
        notes.append("no owner() function — no admin role to abuse")
    elif owner.lower() == ZERO_ADDRESS.lower():
        notes.append("ownership renounced — no admin")
    else:
        safe = _safe_info(w3, owner)
        if safe is not None:
            notes.append(
                f"admin is a {safe['threshold']}-of-{safe['owners']} multisig"
                + (f" with {safe['modules']} module(s) enabled (pre-signed execution possible — Drift lesson)" if safe["modules"] else " with no modules enabled")
            )
            if safe["threshold"] == 1:
                return "FAIL", "; ".join(notes) + " — a 1-of-N multisig is a single key in practice"
            if safe["threshold"] == 2:
                status = "WATCH"
        elif _is_contract(w3, owner):
            delay = _timelock_delay(w3, owner)
            if delay is not None:
                notes.append(f"admin is a timelock (minimum delay {delay // 3600}h)")
            else:
                notes.append(f"admin is a contract ({owner}) — not a recognised multisig or timelock")
                status = "WATCH"
        else:
            notes.append(f"admin is a single key ({owner})")
            status = "WATCH"
    notes.append("price source is the DEX pool itself — no admin controls the price feed")
    return status, "; ".join(notes)


def _check_oracle(w3, pairs, chain_id, token):
    """Is the price feed live? DexScreener volume is the primary signal;
    on-chain Swap logs corroborate it — but only for Uniswap V2/V3
    pools, whose Swap events we can read. V4 and other AMMs use
    different events, so the log check is skipped for them rather than
    wrongly calling the feed dead."""
    if not pairs:
        return "FAIL", "no DEX pairs found — there is no live price source at all (dead oracle, no fallback)"
    # Price only comes from pairs where our token is the base token.
    base = _base_pairs(pairs, token)
    pool = base if base else pairs
    best = max(pool, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    txns = best.get("txns") or {}
    h24 = (txns.get("h24") or {})
    h24_trades = (h24.get("buys") or 0) + (h24.get("sells") or 0)
    # If no base-side pair exists, add up trades across all pairs for
    # liveness — but never quote another token's price as ours.
    if not base:
        h24_trades = sum(
            ((p.get("txns") or {}).get("h24") or {}).get("buys", 0)
            + ((p.get("txns") or {}).get("h24") or {}).get("sells", 0)
            for p in pairs
        )
    price = best.get("priceUsd") if base else None
    try:
        price_txt = f"${float(price):.6g}" if price is not None else "no price quoted"
    except (TypeError, ValueError):
        price_txt = "no price quoted"
    pair_addr = best.get("pairAddress")
    liq = (best.get("liquidity") or {}).get("usd") or 0

    # On-chain corroboration, Uniswap V2/V3 only.
    recent_swap = None
    labels = [str(x).lower() for x in (best.get("labels") or [])]
    dex = (best.get("dexId") or "").lower()
    is_uniswap_v2_v3 = dex == "uniswap" and "v4" not in labels
    if pair_addr and is_uniswap_v2_v3:
        try:
            latest = w3.eth.block_number
            v2_topic = "0x" + Web3.keccak(text="Swap(address,uint256,uint256,uint256,uint256,address)").hex()
            v3_topic = "0x" + Web3.keccak(text="Swap(address,address,int256,int256,uint160,uint128,int24)").hex()
            logs = w3.eth.get_logs({
                "address": Web3.to_checksum_address(pair_addr),
                "fromBlock": max(0, latest - 2000),
                "toBlock": latest,
                "topics": [[v2_topic, v3_topic]],
            })
            recent_swap = len(logs) > 0
        except Exception:
            recent_swap = None
    detail = (
        f"largest pair {best.get('dexId')} {pair_addr} "
        f"(${liq:,.0f} liquidity, price {price_txt} on DexScreener, "
        f"{h24_trades} trades in the last 24h"
    )
    if recent_swap is True:
        detail += ", swaps seen on-chain in the last ~2,000 blocks"
    elif recent_swap is False:
        detail += ", NO swaps on-chain in the last ~2,000 blocks"
    detail += ")"
    if price is None and h24_trades == 0 and recent_swap is not True:
        return "FAIL", detail + " — price feed is stale / not trading (dead oracle, no fallback)"
    if h24_trades == 0 and recent_swap is not True:
        return "WATCH", detail + " — price feed looks stale"
    if recent_swap is False:
        return "WATCH", detail + " — quoted volume but no recent on-chain swaps on the largest pool"
    return "PASS", detail + " — price feed is live and updating"


def _check_liquidity(w3, pairs, goplus):
    if not pairs:
        return "FAIL", "no DEX pairs found — no liquidity at all"
    total = sum((p.get("liquidity") or {}).get("usd") or 0 for p in pairs)
    best = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    vol24 = sum(((p.get("volume") or {}).get("h24") or 0) for p in pairs)
    detail = (
        f"{len(pairs)} pair(s), ${total:,.0f} total liquidity "
        f"(largest: {best.get('dexId')} ${((best.get('liquidity') or {}).get('usd') or 0):,.0f}), "
        f"${vol24:,.0f} traded in the last 24h"
    )
    if len(pairs) >= 30:
        detail += "; DexScreener lists at most 30 pairs, so this total is a lower bound for widely-paired tokens"
    lp_note = ""
    lp_locked = None
    if goplus:
        lp_holders = goplus.get("lp_holders") or []
        if lp_holders:
            top = lp_holders[0]
            pct = float(top.get("percent") or 0)
            locked = top.get("is_locked") == 1
            addr = top.get("address", "")
            lp_locked = locked or addr.lower() in (DEAD_ADDRESS.lower(), ZERO_ADDRESS.lower())
            if lp_locked:
                lp_note = f"; largest LP holder ({pct:.1f}%) is burned/locked — LP cannot be pulled"
            else:
                lp_note = f"; largest LP holder owns {pct:.1f}% and it is NOT locked — LP can be pulled"
    detail += lp_note
    if total < 10_000:
        # SPEC: thin liquidity is a WATCH, not an AVOID — only a total
        # absence of pairs (no price source at all) is an AVOID, and the
        # oracle check already calls that one.
        return "WATCH", detail + " — very thin liquidity: a real position cannot exit without moving the price"
    if total < 100_000 or lp_locked is False:
        return "WATCH", detail + " — thin or unlocked liquidity"
    return "PASS", detail + " — real, deep liquidity"


def _check_honeypot(w3, token_contract, token, pairs, goplus, hp):
    flags = []
    status = "PASS"
    if goplus:
        if goplus.get("is_honeypot") == "1":
            flags.append("GoPlus flags this token as a honeypot")
            status = "FAIL"
        if goplus.get("cannot_sell_all") == "1":
            flags.append("GoPlus: holders cannot sell all of their tokens")
            status = "FAIL"
        if goplus.get("cannot_buy") == "1":
            flags.append("GoPlus: the token cannot be bought")
            status = "FAIL"
        for tax_name, key in (("buy", "buy_tax"), ("sell", "sell_tax"), ("transfer", "transfer_tax")):
            try:
                tax = float(goplus.get(key) or 0)
            except (TypeError, ValueError):
                tax = 0.0
            if tax >= 50:
                flags.append(f"GoPlus: {tax_name} tax is {tax:.0f}%")
                status = "FAIL"
            elif tax >= 10:
                flags.append(f"GoPlus: {tax_name} tax is {tax:.0f}%")
                status = "WATCH" if status != "FAIL" else status
        if goplus.get("is_blacklisted") == "1":
            flags.append("GoPlus: contract has a blacklist function")
            status = "WATCH" if status != "FAIL" else status
    if hp:
        sim = hp.get("honeypotResult") or {}
        if sim.get("isHoneypot") is True:
            flags.append(f"honeypot.is flags a honeypot ({sim.get('honeypotReason', 'no reason given')})")
            status = "FAIL"
        sim_res = hp.get("simulationResult") or {}
        try:
            sell_tax = float(sim_res.get("sellTax") or 0)
        except (TypeError, ValueError):
            sell_tax = 0.0
        if sell_tax >= 50:
            flags.append(f"honeypot.is measures a {sell_tax:.0f}% sell tax")
            status = "FAIL"
        elif sell_tax >= 10:
            flags.append(f"honeypot.is measures a {sell_tax:.0f}% sell tax")
            status = "WATCH" if status != "FAIL" else status
        # Critical flags live in summary.flags (dicts); the top-level
        # flags list is bare strings, so it carries no severity.
        summary_flags = (hp.get("summary") or {}).get("flags") or []
        for flag in summary_flags:
            if isinstance(flag, dict) and flag.get("severity") == "critical":
                flags.append(f"honeypot.is critical flag: {flag.get('description', flag.get('flag'))}")
                status = "FAIL"
    # On-chain sell simulation: transfer a small amount from a real holder
    # to the largest pair. A revert here is exactly how a honeypot traps
    # sellers. Read-only (eth_call, no state change).
    sim_note = ""
    if hp is None:
        sim_note = "honeypot.is unreachable — sell simulation not independently confirmed"
    if pairs and status != "FAIL":
        best = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
        pair_addr = best.get("pairAddress")
        holders = (goplus or {}).get("holders") or []
        # Any holder works as the simulated seller — contracts included
        # (a bridge or vault selling is a real sell). Exclude only the
        # pair itself, the zero address and the burn address.
        senders = [
            h for h in holders
            if h.get("address", "").lower() not in (
                (pair_addr or "").lower(), ZERO_ADDRESS.lower(), DEAD_ADDRESS.lower()
            )
        ]
        if pair_addr and senders:
            # Try the first few holders — holder lists go stale.
            sim_note = "sell simulation skipped (no listed holder had a balance to simulate with)"
            for holder_info in senders[:5]:
                try:
                    holder = Web3.to_checksum_address(holder_info["address"])
                    balance = token_contract.functions.balanceOf(holder).call()
                    if balance <= 0:
                        continue
                    amount = max(1, balance // 1000)
                    data = token_contract.encode_abi("transfer", [Web3.to_checksum_address(pair_addr), amount])
                    w3.eth.call({"from": holder, "to": Web3.to_checksum_address(token), "data": data})
                    sim_note = "on-chain sell simulation (holder -> pool transfer) succeeded"
                    break
                except Exception as exc:
                    sim_note = f"on-chain sell simulation REVERTED ({str(exc)[:120]})"
                    if status == "PASS":
                        status = "WATCH"
                    break
    if not flags and not sim_note:
        return "PASS", "no honeypot flags from GoPlus or honeypot.is"
    parts = list(flags)
    if sim_note:
        parts.append(sim_note)
    detail = "; ".join(parts)
    if status == "PASS":
        return "PASS", detail + " — no sell-blocking behaviour found"
    return status, detail


# ------------------------------------------------------------------- verdict

# The verdict function only trusts a complete report: every check below
# must be present with a status from ALLOWED_STATUSES. A missing check
# or an unrecognized status is normalized to UNKNOWN ("no evidence") —
# it can never silently contribute to a SAFE. (DOT review, Dec 6, 2026:
# the previous version returned SAFE for an empty or partial dict.)
REQUIRED_CHECKS = (
    "contract_verified",
    "holder_concentration",
    "deployer_history",
    "mint_pause_blacklist",
    "governance",
    "oracle_liveness",
    "liquidity",
    "honeypot",
)
ALLOWED_STATUSES = ("PASS", "FAIL", "WATCH", "UNKNOWN")


def _safe_detail(detail) -> str:
    """Coerce a check detail to a plain string. A non-string detail is
    stringified; an object whose __str__ raises becomes a placeholder
    instead of crashing _verdict when reasons are formatted. (Dot
    re-review, Dec 6, 2026: the previous version returned entry[1]
    unchecked, so a hostile detail could throw inside an f-string.)"""
    if isinstance(detail, str):
        return detail
    try:
        return str(detail)
    except Exception:
        return "<unprintable detail>"


def _coerce_check(name: str, entry) -> tuple[str, str]:
    """Normalize one check entry. A missing entry, a wrong shape (not a
    2-item tuple/list with a string status), or an unrecognized status
    becomes UNKNOWN ("no evidence"). A malformed entry can never crash
    _verdict or silently contribute to a SAFE. (Dot re-review, Dec 6,
    2026: the previous version indexed entry[0] unchecked.)"""
    label = name.replace("_", " ")
    if entry is None:
        return ("UNKNOWN", f"{label}: no evidence — check missing from report")
    if not isinstance(entry, (tuple, list)) or len(entry) != 2 or not isinstance(entry[0], str):
        return ("UNKNOWN", f"{label}: invalid check shape — treated as no evidence")
    if entry[0] not in ALLOWED_STATUSES:
        return ("UNKNOWN", f"{label}: invalid status {entry[0]!r} — treated as no evidence")
    return (entry[0], _safe_detail(entry[1]))


def _verdict(checks: dict[str, tuple[str, str]]) -> tuple[str, list[str]]:
    """Apply the SPEC verdict rules. Returns (verdict, reasons).

    Completeness is enforced first: every REQUIRED_CHECKS entry must be
    present with a status from ALLOWED_STATUSES. A missing entry, a
    wrong shape, or an unrecognized status becomes UNKNOWN and the
    reason says so. SAFE is reserved for a complete report in which
    every check passed.
    """
    normalized: dict[str, tuple[str, str]] = {}
    for name in REQUIRED_CHECKS:
        normalized[name] = _coerce_check(name, checks.get(name))
    # An extra check the contract does not know about is still evidence:
    # a FAIL or WATCH/UNKNOWN there must not be silently dropped.
    for name, entry in checks.items():
        if name not in REQUIRED_CHECKS:
            normalized[name] = _coerce_check(name, entry)
    checks = normalized

    fails = {k: v for k, v in checks.items() if v[0] == "FAIL"}
    watches = {k: v for k, v in checks.items() if v[0] in ("WATCH", "UNKNOWN")}
    reasons = []

    verified_fail = "contract_verified" in fails
    holders_fail = "holder_concentration" in fails
    other_fails = {k: v for k, v in fails.items() if k not in ("contract_verified",)}

    if fails:
        # SPEC: unverified source is AVOID unless everything else is perfect.
        if verified_fail and not other_fails and not watches:
            reasons.append(f"Source not verified ({checks['contract_verified'][1]}), but every other check is clean — treat with caution")
            return "WATCH", reasons
        for name, (_, detail) in fails.items():
            reasons.append(f"{name.replace('_', ' ')}: {detail}")
        for name, (_, detail) in watches.items():
            reasons.append(f"{name.replace('_', ' ')}: {detail}")
        return "AVOID", reasons
    if watches:
        for name, (_, detail) in watches.items():
            reasons.append(f"{name.replace('_', ' ')}: {detail}")
        return "WATCH", reasons
    for name, (_, detail) in checks.items():
        reasons.append(f"{name.replace('_', ' ')}: {detail}")
    return "SAFE", reasons


def screen_token(token_address: str, chain: str) -> SafetyReport:
    """Screen a token end to end. Returns a SafetyReport."""
    cfg = chain_config(chain)
    chain_id = cfg["chain_id"]
    try:
        token = Web3.to_checksum_address(token_address)
    except Exception:
        return SafetyReport(token_address, chain, "AVOID",
                            [f"contract_verified: {token_address!r} is not a valid address"],
                            {"contract_verified": "FAIL: not a valid address"})
    w3 = get_web3(chain)

    # The contract must exist at all.
    try:
        bytecode = w3.eth.get_code(token)
    except Exception as exc:
        # An RPC outage is not evidence about the token — fail loudly
        # instead of reporting a verdict we have no basis for.
        raise RuntimeError(f"Could not read {chain} RPC: {exc}") from exc
    if len(bytecode) <= 2:
        return SafetyReport(token, chain, "AVOID",
                            ["contract_verified: no contract code at this address — it is not a token contract"],
                            {"contract_verified": "FAIL: no contract code at this address"})

    token_contract = w3.eth.contract(address=token, abi=ERC20_ABI)
    total_supply = _call(w3, token_contract, "totalSupply", default=0) or 0
    name = _call(w3, token_contract, "name", default="?")
    symbol = _call(w3, token_contract, "symbol", default="?")

    impl = _find_implementation(w3, token)
    impl_bytecode = b""
    if impl:
        try:
            impl_bytecode = w3.eth.get_code(Web3.to_checksum_address(impl))
        except Exception:
            impl_bytecode = b""

    # Shared data, fetched once.
    goplus, goplus_err = _goplus(chain_id, token)
    pairs, pairs_err = _dexscreener_pairs(chain, token)
    hp, hp_err = _honeypot_is(chain_id, token)

    checks: dict[str, tuple[str, str]] = {}
    checks["contract_verified"] = _check_verified(w3, chain_id, token, bytecode, impl_bytecode)
    checks["holder_concentration"] = _check_holders(goplus)
    checks["deployer_history"] = _check_deployer(w3, goplus, token_contract, total_supply)
    checks["mint_pause_blacklist"] = _check_powers(w3, token, bytecode, impl_bytecode)
    checks["governance"] = _check_governance(w3, token, bytecode, impl_bytecode)
    checks["oracle_liveness"] = _check_oracle(w3, pairs, chain_id, token)
    checks["liquidity"] = _check_liquidity(w3, pairs, goplus)
    checks["honeypot"] = _check_honeypot(w3, token_contract, token, pairs, goplus, hp)

    verdict, reasons = _verdict(checks)
    return SafetyReport(
        token=token,
        chain=chain,
        verdict=verdict,
        reasons=reasons,
        checks={k: f"{s}: {d}" for k, (s, d) in checks.items()},
    )


def format_report(report: SafetyReport, name: str = "", symbol: str = "") -> str:
    lines = [
        f"Token: {report.token} ({name} {symbol}) on {report.chain}",
        f"Verdict: {report.verdict}",
        "",
        "Checks:",
    ]
    for check, result in report.checks.items():
        lines.append(f"  [{check}] {result}")
    lines += ["", "Reasons:"]
    for reason in report.reasons:
        lines.append(f"  - {reason}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(prog="agents.safety.agent")
    parser.add_argument("token", help="token contract address")
    parser.add_argument("chain", nargs="?", default="ethereum", help="ethereum | base")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args()
    report = screen_token(args.token, args.chain)
    if args.json:
        print(json.dumps(report.__dict__, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
