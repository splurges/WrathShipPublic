import csv
import calendar as _cal
import io
import json
import math
import os
import re
import hashlib
import html
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote

import streamlit as st
import requests
import threading
import time
import streamlit.components.v1 as components


# ---------- .env loader ----------
TRACKING_ENV_KEYS = {
    "FEDEX_API_KEY", "FEDEX_SECRET_KEY", "FEDEX_ACCOUNT_NUMBER", "FEDEX_CLIENT_ID", "FEDEX_CLIENT_SECRET",
    "UPS_CLIENT_ID", "UPS_CLIENT_SECRET", "UPS_API_KEY", "UPS_SECRET_KEY", "UPS_ACCOUNT_NUMBER", "UPS_SHIPPER_ACCOUNT_NUMBER",
    "USPS_CLIENT_ID", "USPS_CLIENT_SECRET", "USPS_API_KEY", "USPS_SECRET_KEY", "USPS_API_SECRET", "USPS_KEY", "USPS_SECRET", "USPS_CONSUMER_KEY", "USPS_CONSUMER_SECRET", "USPS_CRID", "USPS_MID",
    "ONTRAC_API_KEY", "ONTRAC_TOKEN", "ONTRAC_API_ENDPOINT", "ONTRAC_ENDPOINT", "ONTRAC_ACCOUNT_NUMBER",
}


def local_env_path() -> Path:
    try:
        return Path(__file__).resolve().with_name(".env")
    except Exception:
        return Path(".env")


def read_local_env_values() -> dict:
    env_path = local_env_path()
    values: dict[str, str] = {}
    if not env_path.exists():
        return values

    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                values[key] = value
    except Exception:
        pass
    return values


def load_local_env_file() -> None:
    """
    Loads .env next to dashboard.py without requiring python-dotenv.

    Important: carrier tracking keys are synced fresh on every Streamlit rerun.
    If you delete a carrier API key from .env, the old key is removed from this running app too.
    """
    values = read_local_env_values()

    # Clear stale tracking keys first so removed keys do not keep showing Active.
    for key in TRACKING_ENV_KEYS:
        os.environ.pop(key, None)

    for key, value in values.items():
        if key:
            os.environ[key] = value


load_local_env_file()


try:
    import order_bot
except Exception:
    order_bot = None

# ---------- Discord Rich Presence settings ----------
# This is NOT a secret. Paste your Discord Application ID here if you do not want to use .env.
DISCORD_PRESENCE_CLIENT_ID = "PASTE_YOUR_DISCORD_APPLICATION_ID_HERE"

# These must match the asset names uploaded in the Discord Developer Portal.
DISCORD_PRESENCE_LARGE_IMAGE = "wrathship"
DISCORD_PRESENCE_SMALL_IMAGE = "icyface"

APP_NAME = "Wrathship"
DATA_FILE = "orders.json"
ACCOUNTS_FILE = "accounts.json"
SETTINGS_FILE = "settings.json"
DELETED_FILE = "deleted_orders.json"
SYNC_STATUS_FILE = "sync_status.json"
PAGE_SIZE = 10

RETAILERS = [
    "All Retailers",
    "Pokémon Center",
    "Target",
    "Walmart",
    "Best Buy",
    "Sam's Club",
    "Costco",
    "Amazon",
    "Nike",
    "Shopify",
    "Crunchyroll",
]

RETAILER_EMOJI = {
    "Pokémon Center": "🎮",
    "Target": "🎯",
    "Walmart": "✳️",
    "Best Buy": "🟨",
    "Sam's Club": "💎",
    "Costco": "🟥",
    "Amazon": "🛒",
    "Nike": "👟",
    "Shopify": "🛍️",
    "Crunchyroll": "🍥",
    "Unknown": "📦",
}

CRUNCHYROLL_KNOWN_PRODUCTS = {
    "6314310062": {
        "name": "One Piece - Time of Battle One Piece Trading Card Game Battle Booster Box",
        "image_url": "https://store.crunchyroll.com/on/demandware.static/-/Sites-crunchyroll-master-catalog/default/images/810199500300_one-piece-time-of-battle-one-piece-trading-card-game-battle-booster-box_1.jpg",
        "total": "$135.77",
    }
}

STATUS_LABELS = {
    "all": "All Statuses",
    "confirmed": "Confirmed Order",
    "processing": "Processing",
    "shipped": "📬 Shipped",
    "in_transit": "On the Way",
    "delivered": "Delivered",
    "cancelled": "Canceled",
}

STATUS_OPTIONS = ["all", "confirmed", "shipped", "in_transit", "delivered", "cancelled"]

CARRIERS = {
    "UPS": "https://www.ups.com/track?tracknum={tracking}",
    "FedEx": "https://www.fedex.com/fedextrack/?trknbr={tracking}",
    "USPS": "https://tools.usps.com/go/TrackConfirmAction?tLabels={tracking}",
    "DHL": "https://www.dhl.com/us-en/home/tracking/tracking-express.html?submit=1&tracking-id={tracking}",
    "OnTrac": "https://www.ontrac.com/tracking/?number={tracking}",
    "Other": "https://www.google.com/search?q={tracking}",
}


# ---------- optional Discord Rich Presence ----------
_WRATHSHIP_DISCORD_RPC_THREAD_STARTED = False

def start_wrathship_discord_presence() -> None:
    """
    Optional Discord Rich Presence.
    To use it:
      pip install pypresence
      set DISCORD_CLIENT_ID or DISCORD_RPC_CLIENT_ID in .env
      upload Discord app assets named wrathship and icyface
    """
    global _WRATHSHIP_DISCORD_RPC_THREAD_STARTED
    if _WRATHSHIP_DISCORD_RPC_THREAD_STARTED:
        return

    enabled = str(os.getenv("WRATHSHIP_DISCORD_PRESENCE", "1")).strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return

    client_id = (
        str(DISCORD_PRESENCE_CLIENT_ID or "").strip()
        or os.getenv("DISCORD_CLIENT_ID", "").strip()
        or os.getenv("DISCORD_RPC_CLIENT_ID", "").strip()
        or os.getenv("DISCORD_APPLICATION_ID", "").strip()
    )
    if not client_id:
        return

    # If DISCORD_PRESENCE_CLIENT_ID is filled in above, .env is not needed.
    # .env is only kept as a fallback option.
    def _presence_worker():
        try:
            from pypresence import Presence
        except Exception:
            print("Discord Rich Presence skipped: install pypresence with: pip install pypresence")
            return

        try:
            rpc = Presence(client_id)
            rpc.connect()
        except Exception as e:
            print(f"Discord Rich Presence failed to connect: {e}")
            return

        start_time = int(time.time())
        large_image = str(DISCORD_PRESENCE_LARGE_IMAGE or "wrathship").strip() or "wrathship"
        small_image = str(DISCORD_PRESENCE_SMALL_IMAGE or "icyface").strip() or "icyface"

        while True:
            try:
                rpc.update(
                    details="WrathShip",
                    state="📦 Tracking Orders • v1.0",
                    large_image=large_image,
                    large_text="WrathShip",
                    small_image=small_image,
                    small_text="Tracking Orders",
                    start=start_time,
                )
            except Exception as e:
                print(f"Discord Rich Presence update failed: {e}")
                break
            time.sleep(60)

    _WRATHSHIP_DISCORD_RPC_THREAD_STARTED = True
    threading.Thread(target=_presence_worker, daemon=True).start()


st.set_page_config(page_title=APP_NAME, page_icon="🤖", layout="wide", initial_sidebar_state="collapsed")

try:
    start_wrathship_discord_presence()
except Exception:
    pass


st.markdown("""
<style>
html, body, .stApp, [data-testid="stAppViewContainer"]{
  background:#020b16!important;
  color:#f8fbff!important;
}

/* v34: pure CSS route display to prevent wrong-page flicker before JS runs */
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{display:none!important}
#dashboardView:target{display:block!important}
#ordersView:target{display:block!important}
#insightsView:target{display:block!important}
#accountsView:target{display:block!important}
#trackingView:target{display:block!important}
#settingsView:target{display:block!important}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #dashboardView{display:block!important}

[data-testid="stHeader"]{background:transparent!important}
</style>
""", unsafe_allow_html=True)


# ---------- files ----------
def _fallback(name: str, root: Path) -> Path | None:
    stem, suffix = Path(name).stem, Path(name).suffix
    matches = sorted(root.glob(f"{stem}(*){suffix}"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def local_file(name: str) -> Path:
    roots = [Path.cwd(), Path(__file__).resolve().parent]
    for root in roots:
        p = root / name
        if p.exists():
            return p
    for root in roots:
        p = _fallback(name, root)
        if p:
            return p
    return Path(__file__).resolve().parent / name


def load_json(name: str, default):
    p = local_file(name)
    if not p.exists():
        return default
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def save_json(name: str, data) -> None:
    local_file(name).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_orders_raw() -> dict:
    return load_json(DATA_FILE, {})


def save_orders_raw(data: dict) -> None:
    save_json(DATA_FILE, data)


def load_deleted_orders() -> set[str]:
    data = load_json(DELETED_FILE, [])
    if isinstance(data, list):
        return {str(x) for x in data if str(x).strip()}
    if isinstance(data, dict):
        return {str(k) for k, v in data.items() if v}
    return set()


def save_deleted_orders(keys: set[str]) -> None:
    save_json(DELETED_FILE, sorted({str(k) for k in keys if str(k).strip()}))


def order_delete_ids(storage_key: str, order: dict | None) -> set[str]:
    ids = {str(storage_key)}
    if isinstance(order, dict):
        retailer = canonical_retailer(order.get("retailer"))
        line_id = str(order.get("_line_item_id") or order.get("line_item_id") or "").strip()
        order_no_for_line = str(order.get("order_number") or order.get("order_id") or order.get("id") or order.get("confirmation_number") or "").strip()
        if retailer == "Pokémon Center" and line_id and order_no_for_line:
            ids.add(f"{retailer}|{order_no_for_line}|item:{line_id}")
            ids.add(line_id)
            return ids
        for k in ["order_number", "order_id", "id", "confirmation_number"]:
            v = str(order.get(k) or "").strip()
            if v:
                ids.add(v)
                if retailer:
                    ids.add(f"{retailer}|{v}")
        # also store a stable title/date fingerprint for retailers that re-key during refresh
        title = str(order.get("item_name") or order.get("title") or order.get("subject") or "").strip()
        date = str(order.get("date") or "").strip()
        if title and date:
            fp = safe_key(title + "|" + date)
            ids.add(fp)
            if retailer:
                ids.add(f"{retailer}|{fp}")
    return ids



def is_deleted_order(storage_key: str, order: dict | None, deleted: set[str]) -> bool:
    """Robust permanent delete check, including old Target truncated order numbers."""
    if not deleted:
        return False
    if str(storage_key) in deleted:
        return True
    if isinstance(order, dict) and order.get("_deleted") is True:
        return True
    if not isinstance(order, dict):
        return False

    retailer = canonical_retailer(order.get("retailer"))
    order_no = str(order.get("order_number") or order.get("order_id") or order.get("id") or order.get("confirmation_number") or "").strip()
    title = str(order.get("item_name") or order.get("title") or order.get("subject") or "").strip()
    date = str(order.get("date") or "").strip()

    tokens = set(order_delete_ids(str(storage_key), order))
    if retailer and order_no:
        tokens.add(f"{retailer}|{order_no}")
    if title and date:
        tokens.add(f"{retailer}|{safe_key(title + '|' + date)}")

    if any(t in deleted for t in tokens if t):
        return True

    # Backward compatibility: old deleted_orders.json may only contain order #,
    # while old Target rows sometimes had truncated order numbers.
    if order_no:
        for d in deleted:
            d_num = re.sub(r"\D+", "", str(d))
            if len(d_num) >= 11 and relaxed_same_order_number(d_num, order_no):
                return True
            if "|" in str(d):
                maybe_num = str(d).split("|")[-1]
                if relaxed_same_order_number(maybe_num, order_no):
                    return True

    return False


def delete_matching_orders(remove_key: str, raw_orders: dict, deleted_orders: set[str]) -> int:
    """Delete the clicked order AND any duplicate rows for the same retailer/order number."""
    remove_key = str(remove_key or "")
    target = raw_orders.get(remove_key)
    candidates = set()

    if remove_key in raw_orders:
        candidates.add(remove_key)

    target_retailer = canonical_retailer(target.get("retailer")) if isinstance(target, dict) else ""
    target_order_no = str(target.get("order_number") or target.get("order_id") or target.get("id") or target.get("confirmation_number") or "").strip() if isinstance(target, dict) else ""
    target_line_id = str(target.get("_line_item_id") or target.get("line_item_id") or "").strip() if isinstance(target, dict) else ""

    for key, order in list(raw_orders.items()):
        if not isinstance(order, dict):
            continue

        ids = order_delete_ids(str(key), order)
        retailer = canonical_retailer(order.get("retailer"))
        order_no = str(order.get("order_number") or order.get("order_id") or order.get("id") or order.get("confirmation_number") or "").strip()
        line_id = str(order.get("_line_item_id") or order.get("line_item_id") or "").strip()

        if target_retailer == "Pokémon Center" and target_line_id:
            if remove_key == str(key) or (
                retailer == target_retailer and order_no and target_order_no and
                relaxed_same_order_number(target_order_no, order_no) and line_id == target_line_id
            ):
                candidates.add(str(key))
            continue

        if remove_key == str(key) or remove_key in ids or (order_no and relaxed_same_order_number(remove_key, order_no)):
            candidates.add(str(key))
            continue

        if target_order_no and order_no and retailer == target_retailer and relaxed_same_order_number(target_order_no, order_no):
            candidates.add(str(key))

    for key in list(candidates):
        order = raw_orders.get(key)
        if isinstance(order, dict):
            deleted_orders.update(order_delete_ids(key, order))
            retailer = canonical_retailer(order.get("retailer"))
            order_no = str(order.get("order_number") or order.get("order_id") or order.get("id") or order.get("confirmation_number") or "").strip()
            if retailer and order_no:
                deleted_orders.add(f"{retailer}|{order_no}")
            order["_deleted"] = True
        deleted_orders.add(str(key))
        raw_orders.pop(key, None)

    return len(candidates)

def load_accounts() -> list:
    if order_bot and hasattr(order_bot, "load_accounts"):
        try:
            return order_bot.load_accounts()
        except Exception:
            pass
    return load_json(ACCOUNTS_FILE, [])

# ---------- data helpers ----------
def qget(name: str, default=""):
    try:
        v = st.query_params.get(name, default)
        if isinstance(v, list):
            return v[0] if v else default
        return v
    except Exception:
        return default


def qgetall(name: str) -> list[str]:
    try:
        return list(st.query_params.get_all(name))
    except Exception:
        v = qget(name, "")
        return [v] if v else []


def set_query(**kwargs):
    st.query_params.clear()
    for k, v in kwargs.items():
        if v not in (None, "", [], "All Retailers", "All Carriers", "all"):
            st.query_params[k] = v


def finish_silent_tracking_update(message: str = "Tracking updated.", error: str = "", row_updates: list[dict] | None = None):
    """
    Called inside the hidden tracking iframe after the API call finishes.

    This does NOT reload the visible page. It patches visible rows in-place and shows
    a small toast, so the user stays on the same Orders page number.
    """
    if qget("silent_tracking", "") == "1":
        payload = {
            "ok": not bool(error),
            "message": str(error or message or "Tracking updated."),
            "rows": row_updates or [],
            "view": qget("view", "Orders") or "Orders",
        }
        components.html(
            f"""
            <script>
            (function(){{
              const payload = {json.dumps(payload)};
              const doc = window.top.document;

              function escAttr(value){{
                try{{
                  if(window.top.CSS && window.top.CSS.escape) return window.top.CSS.escape(String(value || ''));
                }}catch(e){{}}
                return String(value || '').replace(/\\\\/g,'\\\\\\\\').replace(/"/g,'\\\\\\"');
              }}

              function showToast(msg, isError){{
                let toast = doc.getElementById('wrathTrackingToast');
                if(!toast){{
                  toast = doc.createElement('div');
                  toast.id = 'wrathTrackingToast';
                  toast.style.position = 'fixed';
                  toast.style.top = '18px';
                  toast.style.right = '18px';
                  toast.style.zIndex = '999999';
                  toast.style.maxWidth = '520px';
                  toast.style.padding = '13px 16px';
                  toast.style.borderRadius = '12px';
                  toast.style.fontWeight = '900';
                  toast.style.fontSize = '14px';
                  toast.style.fontFamily = 'Inter, system-ui, sans-serif';
                  toast.style.boxShadow = '0 16px 40px rgba(0,0,0,.35)';
                  doc.body.appendChild(toast);
                }}
                toast.textContent = msg || '';
                toast.style.color = isError ? '#fecdd3' : '#bbf7d0';
                toast.style.border = isError ? '1px solid #e11d48' : '1px solid #22c55e';
                toast.style.background = isError ? '#3b0b17' : '#052e1a';
                toast.style.display = 'block';
                clearTimeout(window.top.__wrathTrackingToastTimer);
                window.top.__wrathTrackingToastTimer = setTimeout(() => {{
                  try{{ toast.style.display = 'none'; }}catch(e){{}}
                  try{{
                    doc.querySelectorAll('#ordersView .orders-refresh[data-wait-for-toast-reset="1"], #trackingView .tracking-refresh-all[data-wait-for-toast-reset="1"]').forEach(function(btn){{
                      btn.classList.remove('tracking-busy');
                      btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || '↻ Update All Tracking';
                      btn.dataset.oldText = '↻ Update All Tracking';
                      btn.dataset.labelDefault = '↻ Update All Tracking';
                      delete btn.dataset.waitForToastReset;
                    }});
                  }}catch(e){{}}
                }}, 4200);
              }}

              function patchRow(rowData){{
                if(!rowData || !rowData.key) return;
                const rows = doc.querySelectorAll('tr[data-order-key="' + escAttr(rowData.key) + '"]');
                if(!rows || !rows.length) return;
                rows.forEach(function(row){{
                  const cells = row.querySelectorAll('td');
                  const isTracking = !!row.closest('#trackingView');
                  const isOrders = !!row.closest('#ordersView');
                  const isDashboard = !!row.closest('#dashboardView');

                  // Dashboard columns are different from Orders/Tracking:
                  // 0 check, 1 order, 2 retailer, 3 order #, 4 date, 5 qty, 6 status, 7 tracking, 8 remove.
                  // The old silent updater treated Dashboard like Orders and wrote FedEx into Date,
                  // status into Quantity, location into Status, and ETA into Tracking. Keep Dashboard safe.
                  if(isDashboard){{
                    const dashStatusCell = cells[6];
                    if(dashStatusCell && rowData.status_html) dashStatusCell.innerHTML = rowData.status_html;
                    if(rowData.status_key) row.setAttribute('data-status', rowData.status_key);
                    return;
                  }}

                  let trackingCell = null, carrierCell = null, statusCell = null, locationCell = null, etaCell = null, actionsCell = null;
                  if(isTracking){{
                    trackingCell = cells[2];
                    carrierCell = row.querySelector('[data-track-cell="carrier"]') || cells[3];
                    statusCell = row.querySelector('[data-track-cell="status"]') || cells[4];
                    locationCell = row.querySelector('[data-track-cell="location"]') || cells[6];
                    etaCell = row.querySelector('[data-track-cell="eta"]') || cells[7];
                    actionsCell = cells[8];
                  }}else if(isOrders){{
                    trackingCell = cells[3];
                    carrierCell = cells[4];
                    statusCell = cells[5];
                    locationCell = cells[6];
                    etaCell = cells[7];
                    actionsCell = cells[8];
                  }}else{{
                    return;
                  }}

                  if(trackingCell && rowData.tracking_html) trackingCell.innerHTML = rowData.tracking_html;
                  if(carrierCell && rowData.carrier_html) carrierCell.innerHTML = rowData.carrier_html;
                  if(statusCell && rowData.status_html) statusCell.innerHTML = rowData.status_html;
                  if(locationCell && rowData.location !== undefined) locationCell.textContent = rowData.location || '—';
                  if(etaCell && rowData.eta !== undefined) etaCell.textContent = rowData.eta || '—';
                  if(actionsCell && rowData.actions_html) actionsCell.innerHTML = rowData.actions_html;
                  if(rowData.status_key) row.setAttribute('data-status', rowData.status_key);
                  if(rowData.search_text) row.setAttribute('data-search', rowData.search_text);
                }});
              }}

              try{{
                (payload.rows || []).forEach(patchRow);
              }}catch(e){{}}

              try{{
                const updatedKeys = new Set((payload.rows || []).map(function(r){{ return String(r && r.key || ''); }}));
                doc.querySelectorAll('#ordersView .tracking-busy, #trackingView .tracking-busy').forEach(function(btn){{
                  const isUpdateAll = btn.classList.contains('tracking-refresh-all') || btn.classList.contains('orders-refresh');
                  if(isUpdateAll){{
                    btn.dataset.waitForToastReset = '1';
                    return;
                  }}
                  const row = btn.closest && btn.closest('tr[data-order-key]');
                  const key = row ? String(row.getAttribute('data-order-key') || '') : '';
                  if(!updatedKeys.size || !key || updatedKeys.has(key)){{
                    btn.classList.remove('tracking-busy');
                    if(btn.tagName === 'BUTTON'){{
                      var defaultLabel = '↻ Update All';
                      btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || defaultLabel;
                    }}
                  }}
                }});
              }}catch(e){{}}

              try{{
                const closeHash = (String(payload.view || 'Orders') === 'Tracking') ? '#trackingView' : '#ordersView';
                if(window.top.history && window.top.location){{
                  const cleanUrl = window.top.location.pathname + window.top.location.search + closeHash;
                  window.top.history.replaceState(null, '', cleanUrl);
                }}
                doc.querySelectorAll('.track-modal-backdrop').forEach(function(m){{
                  m.style.removeProperty('display');
                  m.style.removeProperty('pointer-events');
                }});
                doc.querySelectorAll('form[data-edit-silent-form="1"] .track-save').forEach(function(btn){{
                  btn.textContent = btn.dataset.oldText || '✎ Save Tracking';
                  btn.style.opacity = '';
                  btn.style.pointerEvents = '';
                }});
              }}catch(e){{}}

              showToast(payload.message, !payload.ok);
            }})();
            </script>
            """,
            height=0,
        )
        st.stop()


def safe_key(value: str) -> str:
    return hashlib.md5(str(value).encode("utf-8")).hexdigest()[:12]



def relaxed_same_order_number(a, b) -> bool:
    a = re.sub(r"\D+", "", str(a or ""))
    b = re.sub(r"\D+", "", str(b or ""))
    if not a or not b:
        return False
    if a == b:
        return True
    # Older Target rows saved only the first 13 digits of the full 15 digit order.
    if len(a) >= 11 and len(b) >= 11 and (a.startswith(b) or b.startswith(a)):
        return True
    return False

def canonical_retailer(value: str) -> str:
    raw = str(value or "Unknown").strip()
    loose = raw.lower().replace("é", "e").replace("’", "'").replace("pokemoncenter", "pokemon center")
    aliases = {
        "pokemon center": "Pokémon Center", "pokémon center": "Pokémon Center", "pokeden center": "Pokémon Center",
        "target": "Target", "walmart": "Walmart", "wal-mart": "Walmart", "bestbuy": "Best Buy", "best buy": "Best Buy",
        "sam's club": "Sam's Club", "sams club": "Sam's Club", "sam’s club": "Sam's Club",
        "costco": "Costco", "amazon": "Amazon", "nike": "Nike", "shopify": "Shopify", "crunchyroll": "Crunchyroll",
    }
    return aliases.get(loose, raw or "Unknown")


def clean_status(status: str) -> str:
    text = re.sub(r"^[^A-Za-z0-9]+", "", str(status or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return text or "Order Confirmed"


def status_key(status: str) -> str:
    s = clean_status(status).lower()
    if "cancel" in s:
        return "cancelled"
    if "deliver" in s:
        return "delivered"
    if "in transit" in s or "out for delivery" in s or "transit" in s or "on the way" in s:
        return "in_transit"
    if "ship" in s or "on its way" in s:
        return "shipped"
    if "process" in s or "prepar" in s or "working" in s:
        return "processing"
    return "confirmed"


def display_status_label(status: str) -> str:
    """
    Display label used after a normal page refresh.
    Keeps carrier tracking icons instead of reducing everything to plain text.
    """
    raw = str(status or "")
    cleaned = clean_status(raw)
    key = status_key(raw)
    lowered = cleaned.lower()

    if key == "in_transit":
        if "out for delivery" in lowered:
            return "🚚 Out for Delivery"
        return "🚚 On the Way"
    if key == "delivered":
        return "✅ Delivered"
    if key == "shipped":
        return "📬 Shipped"
    if key == "cancelled":
        return "Canceled"
    return STATUS_LABELS.get(key, cleaned)


def parse_date(value) -> datetime:
    value = str(value or "").strip()
    if not value or value == "—":
        return datetime.min
    for fmt in ["%b %d, %Y %I:%M %p", "%B %d, %Y", "%b %d, %Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]:
        try:
            return datetime.strptime(value.replace(" 0", " "), fmt)
        except Exception:
            pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return datetime.min


def date_main(dt: datetime) -> str:
    return "—" if dt == datetime.min else dt.strftime("%b %d, %Y").replace(" 0", " ")


def date_time(dt: datetime) -> str:
    return "" if dt == datetime.min else dt.strftime("%I:%M %p").lstrip("0")


def money_num(value):
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:\.\d+)?", str(value or "").replace(",", ""))
    return float(m.group(0)) if m else None


def item_count(order: dict) -> int:
    items = order.get("items") or []
    if items:
        total = 0
        for item in items:
            if isinstance(item, dict):
                qty = str(item.get("qty") or item.get("quantity") or "").strip()
                try:
                    total += int(float(qty)) if qty else 1
                except Exception:
                    total += 1
            else:
                total += 1
        return max(total, 1)
    try:
        return max(1, int(float(order.get("quantity") or order.get("qty") or 1)))
    except Exception:
        return 1


def item_name(order: dict) -> str:
    retailer = canonical_retailer(order.get("retailer"))
    order_no = str(order.get("order_number") or "").strip()
    if retailer == "Crunchyroll" and order_no in CRUNCHYROLL_KNOWN_PRODUCTS:
        return CRUNCHYROLL_KNOWN_PRODUCTS[order_no]["name"]
    items = order.get("items") or []
    names = []
    for item in items:
        if isinstance(item, dict):
            n = str(item.get("name") or item.get("item_name") or "").strip()
        else:
            n = str(item or "").strip()
        if n:
            names.append(n)
    if names:
        return names[0] if len(names) == 1 else f"{names[0]} + {len(names)-1} more"
    n = str(order.get("item_name") or order.get("item") or "").strip()
    if n and n.lower() not in {"none", "item name not pulled yet"}:
        return n
    subj = re.sub(r"Thanks for shopping with us!\s*", "", str(order.get("subject") or ""), flags=re.I)
    return subj[:110] if len(subj) > 6 else "Item name not pulled yet"


def is_bad_order_image(url: str, retailer: str = "") -> bool:
    low = str(url or "").lower()
    if not low:
        return True
    bad = ["logo", "header", "footer", "pixel", "tracking", "spacer", "blank", "transparent", "openrate", "email-logo", "store_logo"]
    if any(x in low for x in bad):
        return True
    if "crunchyroll" in str(retailer or "").lower() and ("crunchyroll" in low and not any(x in low for x in ["product", "cdn", "store", "catalog", "image", "media"])):
        return True
    return False


def first_image(order: dict) -> str:
    retailer = str(order.get("retailer") or "")
    order_no = str(order.get("order_number") or "").strip()
    if canonical_retailer(retailer) == "Crunchyroll" and order_no in CRUNCHYROLL_KNOWN_PRODUCTS:
        return CRUNCHYROLL_KNOWN_PRODUCTS[order_no]["image_url"]
    for item in order.get("items") or []:
        if isinstance(item, dict) and item.get("image_url") and not is_bad_order_image(item.get("image_url"), retailer):
            return str(item.get("image_url"))
    if order.get("image_url") and not is_bad_order_image(order.get("image_url"), retailer):
        return str(order.get("image_url"))
    return ""


def detect_carrier(num: str) -> str:
    num = str(num or "").strip()
    if order_bot and hasattr(order_bot, "detect_carrier"):
        try:
            return order_bot.detect_carrier(num) or "Other"
        except Exception:
            pass
    if re.match(r"1Z[A-Z0-9]{16}", num, re.I): return "UPS"
    if re.match(r"9[0-9]{15,22}", num): return "USPS"
    if re.match(r"[0-9]{12,15}", num): return "FedEx"
    return "Other"


def norm_tracking(raw) -> list[dict]:
    out = []
    for t in raw or []:
        if isinstance(t, dict):
            num = str(t.get("number") or t.get("tracking_number") or "").strip()
            carrier = str(t.get("carrier") or detect_carrier(num) or "Other")
        else:
            num = str(t).strip()
            carrier = detect_carrier(num)
        if num:
            out.append({"number": num, "carrier": carrier})
    return out


def tracking_url(num: str, carrier: str = "") -> str:
    carrier = carrier or detect_carrier(num)
    return CARRIERS.get(carrier, CARRIERS["Other"]).format(tracking=quote(str(num)))


# ---------- carrier API tracking helpers ----------
def carrier_api_name(tracking_number: str, carrier: str | None = None) -> str:
    raw = str(carrier or "").strip().lower().replace(" ", "")
    detected = str(detect_carrier(tracking_number) or "").strip().lower().replace(" ", "")
    c = raw or detected
    if c in {"fedex", "fedexground", "fedexexpress"}:
        return "fedex"
    if c == "ups":
        return "ups"
    if c in {"usps", "postal", "uspostalservice"}:
        return "usps"
    if c in {"ontrac", "ontracground"}:
        return "ontrac"
    return ""


def carrier_status_label(raw_status: str, details: str = "") -> str:
    combined = f"{raw_status or ''} {details or ''}".strip().lower()
    if "delivered" in combined or combined in {"dl", "del"}:
        return "✅ Delivered"
    if "out for delivery" in combined or "out_for_delivery" in combined or combined in {"od", "ofd"}:
        return "🚚 Out for Delivery"
    if any(x in combined for x in ["in transit", "transit", "on the way", "departed", "arrived", "processed through", "moving through network", "accepted", "usps in possession"]):
        return "🚚 On the Way"
    if any(x in combined for x in ["label", "pre-shipment", "pre_transit", "shipping label created", "shipment information", "ready for ups", "initiated"]):
        return "🏷️ Label Created"
    if any(x in combined for x in ["exception", "failure", "failed", "delay", "return", "undeliverable", "lost"]):
        return "⚠️ Tracking Issue"
    return "📦 No Data"


def carrier_format_date(value: str | None) -> str:
    if not value:
        return "—"
    raw = str(value).strip()
    if not raw:
        return "—"
    for fmt in ["%Y%m%d", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%m/%d/%Y", "%B %d, %Y"]:
        try:
            dt = datetime.strptime(raw.replace("Z", "+0000"), fmt)
            return dt.strftime("%b %d, %Y").replace(" 0", " ")
        except Exception:
            pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return raw[:10] if len(raw) >= 10 else raw


def carrier_format_location(data) -> str:
    """
    Robust carrier location formatter.

    USPS Tracking 3.2 can return event locations under different key names
    depending on the event/status. This function checks direct fields, nested
    address/location fields, and a small text fallback.
    """
    if not isinstance(data, dict):
        return "—"

    def pick(obj: dict, keys: list[str]) -> str:
        if not isinstance(obj, dict):
            return ""
        for key in keys:
            val = obj.get(key)
            if val is not None and not isinstance(val, (dict, list)):
                val = str(val).strip()
                if val:
                    return val
        return ""

    # Prefer nested location/address objects when present.
    candidates = [data]
    for nested_key in [
        "address", "location", "eventLocation", "scanLocation", "activityLocation",
        "facility", "currentLocation", "originLocation", "destinationLocation",
        "mailPieceEventLocation", "eventAddress",
    ]:
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            candidates.insert(0, nested)

    for obj in candidates:
        city = pick(obj, ["city", "eventCity", "cityName", "locationCity", "scanCity", "facilityCity", "mailingCity"])
        state = pick(obj, ["state", "eventState", "stateProvince", "stateProvinceCode", "stateOrProvinceCode", "locationState", "scanState", "facilityState"])
        postal = pick(obj, ["postalCode", "eventZIP", "eventZip", "ZIPCode", "zip", "zipCode", "locationPostalCode", "scanPostalCode"])
        country = pick(obj, ["country", "countryCode", "eventCountry", "countryISOCode"])

        if city or state or postal:
            city = city.upper() if city and city.isalpha() else city
            state = state.upper() if state else state
            parts = []
            if city:
                parts.append(city)
            if state:
                parts.append(state)
            if postal and postal not in parts:
                parts.append(postal)
            if country and country.upper() not in {"US", "USA", "UNITED STATES"} and country not in parts:
                parts.append(country)
            return ", ".join(parts)

        # Some carrier APIs return one already-formatted location string.
        full = pick(obj, ["locationDescription", "location", "eventLocationName", "facilityName"])
        if full and full != "—":
            return full

    # Text fallback for strings like "GRIMES, IA 50111" or "GRIMES IA 50111"
    blob = " ".join(
        str(v) for v in data.values()
        if v is not None and not isinstance(v, (dict, list))
    )
    m = re.search(r"\b([A-Z][A-Z .'-]{2,}),?\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)\b", blob)
    if m:
        return f"{m.group(1).strip()}, {m.group(2)} {m.group(3)}"

    return "—"


def _first_str_from(obj, keys: list[str]) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in keys:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if val is not None and not isinstance(val, (dict, list)) and str(val).strip():
            return str(val).strip()
    return ""


# ---------- USPS API tracking helpers ----------
def usps_api_base() -> str:
    env = env_first("USPS_ENV", "USPS_API_ENV", "USPS_MODE").strip().lower()
    if env in {"sandbox", "test", "testing", "tem"}:
        return "https://apis-tem.usps.com"
    return "https://apis.usps.com"


def usps_credentials() -> tuple[str, str]:
    # USPS labels these as Consumer Key/Secret in some screens, and Client ID/Secret in others.
    # Also accept API_KEY/SECRET_KEY because that is how the rest of the app labels carrier keys.
    client_id, client_secret = env_pair(
        ["USPS_CLIENT_ID", "USPS_API_KEY", "USPS_KEY", "USPS_CONSUMER_KEY"],
        ["USPS_CLIENT_SECRET", "USPS_SECRET_KEY", "USPS_API_SECRET", "USPS_SECRET", "USPS_CONSUMER_SECRET"],
    )
    if not client_id or not client_secret:
        settings = load_settings_dict()
        saved = str(settings.get("usps_api_token") or settings.get("usps_token") or "").strip()
        creds = parse_api_credentials(saved)
        client_id = client_id or creds.get("client_id", "") or creds.get("token", "")
        client_secret = client_secret or creds.get("client_secret", "")
    return str(client_id or "").strip(), str(client_secret or "").strip()


def usps_access_token() -> str:
    client_id, client_secret = usps_credentials()
    if not client_id or not client_secret:
        raise RuntimeError("USPS tracking failed: missing USPS credentials. Add USPS_CLIENT_ID and USPS_CLIENT_SECRET to .env, or use USPS_API_KEY and USPS_SECRET_KEY.")
    response = requests.post(
        f"{usps_api_base()}/oauth2/v3/token",
        json={"client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"},
        headers={"Content-Type": "application/json"},
        timeout=20,
    )
    if response.status_code >= 400:
        detail = ""
        try:
            body = response.json()
            detail = str(body.get("error_description") or body.get("error") or "")[:140]
        except Exception:
            detail = response.text[:140]
        suffix = f" ({detail})" if detail else ""
        raise RuntimeError(f"USPS tracking failed: USPS authorization failed. Check your USPS Client ID/Secret in .env{suffix}.")
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("USPS tracking failed: USPS did not return an access token.")
    return token



def usps_request_with_retry(method: str, url: str, **kwargs):
    """
    USPS sometimes resets HTTPS connections on Windows/Streamlit
    (ConnectionResetError 10054). Retry with Connection: close and a normal
    User-Agent, then let the caller handle the final response.
    """
    headers = dict(kwargs.pop("headers", {}) or {})
    headers.setdefault("User-Agent", "WrathShip/1.0")
    headers.setdefault("Connection", "close")
    kwargs["headers"] = headers
    kwargs.setdefault("timeout", 25)

    last_error = None
    for attempt in range(3):
        try:
            return requests.request(method, url, **kwargs)
        except (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError, requests.exceptions.ReadTimeout, requests.exceptions.Timeout) as e:
            last_error = e
            time.sleep(0.7 + attempt * 0.8)
    raise RuntimeError(
        "USPS tracking failed: USPS connection was reset while updating. "
        "Try again in a minute. If it keeps happening, USPS may be temporarily blocking/resetting Tracking API requests."
        f" ({last_error})"
    )

def usps_lookup_tracking(tracking_number: str) -> dict:
    tracking_number = str(tracking_number or "").strip().replace(" ", "")
    if not tracking_number:
        raise RuntimeError("This order has no tracking number to update.")
    token = usps_access_token()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    # Use Tracking 3.0 first because it is a plain GET and is less likely to be reset
    # by USPS/proxies than the Tracking 3.2 GET-with-body request.
    try:
        response = usps_request_with_retry(
            "GET",
            f"{usps_api_base()}/tracking/v3/tracking/{quote(tracking_number)}",
            params={"expand": "DETAIL"},
            headers=headers,
            timeout=25,
        )
    except RuntimeError as first_error:
        # Fallback to Tracking 3.2 before showing an error.
        response = usps_request_with_retry(
            "GET",
            f"{usps_api_base()}/tracking/v3r2/tracking/",
            json=[{"trackingNumber": tracking_number}],
            headers={**headers, "Content-Type": "application/json"},
            timeout=25,
        )

    # If Tracking 3.0 is not available for the account/environment, fall back to 3.2.
    if response.status_code in {405}:
        response = usps_request_with_retry(
            "GET",
            f"{usps_api_base()}/tracking/v3r2/tracking/",
            json=[{"trackingNumber": tracking_number}],
            headers={**headers, "Content-Type": "application/json"},
            timeout=25,
        )

    if response.status_code in {400, 404}:
        # USPS returns 400/404 when the number is invalid, not active yet, or has no tracking data.
        mark_api_last_used("usps")
        detail = ""
        try:
            body = response.json()
            detail = str(body.get("error") or body.get("message") or body.get("detail") or "")[:180]
        except Exception:
            detail = response.text[:180]
        return {
            "carrier": "USPS",
            "tracking_status": "📬 Shipped",
            "tracking_status_raw": "USPS tracking unavailable",
            "tracking_details": detail or "USPS has no tracking data for this number yet.",
            "last_location": "—",
            "estimated_delivery": "—",
            "last_tracking_update": "",
            "usps_response_status": response.status_code,
            "tracking_source": "USPS Tracking 3.2 API",
        }
    if response.status_code in {401, 403}:
        # OAuth worked, but USPS rejected access to the Tracking API resource.
        # This usually means the USPS app is missing/unauthorized for Package Tracking and Notification API
        # or the app is pointed at the wrong environment.
        detail = ""
        try:
            body = response.json()
            detail = str(
                body.get("error_description")
                or body.get("error")
                or body.get("message")
                or body.get("detail")
                or ""
            )[:180]
        except Exception:
            detail = response.text[:180]
        suffix = f" USPS response: {detail}" if detail else ""
        raise RuntimeError(
            "USPS tracking failed: your USPS login worked, but this app is not authorized for the USPS Tracking API. "
            "In the USPS Developer Portal, open the app that created these keys and add/enable Package Tracking and Notification / Tracking v3 access. "
            "Also click Refresh Claims on the USPS app page, then restart this app. Make sure USPS_ENV is production for live keys or sandbox for TEM test keys."
            + suffix
        )
    if response.status_code >= 400:
        raise RuntimeError(f"USPS tracking failed: USPS Tracking API returned {response.status_code}. {response.text[:180]}")
    data = response.json()
    info = data
    if isinstance(data, list):
        info = data[0] if data and isinstance(data[0], dict) else {}
    elif isinstance(data, dict):
        # USPS responses vary by endpoint/version.
        if isinstance(data.get("TrackResults"), dict):
            info = data.get("TrackResults", {}).get("TrackInfo") or data
        elif isinstance(data.get("trackingInfo"), dict):
            info = data.get("trackingInfo") or data
        elif isinstance(data.get("trackingResults"), list):
            info = data.get("trackingResults", [{}])[0] or data
        elif isinstance(data.get("trackingResults"), dict):
            info = data.get("trackingResults") or data
    latest = usps_latest_event(info)

    raw_status = (
        _first_str_from(info, ["status", "statusCategory", "statusSummary", "TrackSummary", "trackingStatus"])
        or _first_str_from(latest, ["status", "eventType", "eventStatus", "eventCode", "statusCategory"])
    )
    details = (
        _first_str_from(latest, ["eventDescription", "description", "statusSummary", "eventStatus", "message"])
        or _first_str_from(info, ["statusSummary", "TrackSummary", "mailClass", "services", "trackingStatus"])
        or raw_status
    )

    eta = _first_str_from(info, [
        "expectedDeliveryDate", "estimatedDeliveryDate", "scheduledDeliveryDate",
        "deliveryDate", "guaranteedDeliveryDate", "predictedDeliveryDate"
    ])
    event_time = _first_str_from(latest, [
        "eventTimestamp", "eventDateTime", "eventTimeStamp", "timestamp",
        "dateTime", "date", "eventDate", "time"
    ])

    last_location = carrier_format_location(latest)
    if last_location == "—":
        # USPS sometimes keeps the newest location at top-level instead of the event object.
        last_location = carrier_format_location(info)

    mark_api_last_used("usps")
    return {
        "carrier": "USPS",
        "tracking_status": carrier_status_label(raw_status, details),
        "tracking_status_raw": raw_status or details,
        "tracking_details": details or raw_status,
        "last_location": last_location,
        "estimated_delivery": carrier_format_date(eta),
        "last_tracking_update": event_time,
        "usps_response_status": response.status_code,
        "tracking_source": "USPS Tracking 3.2 API",
    }



def usps_latest_event(info: dict) -> dict:
    """
    USPS response shapes vary across Tracking 3.0 / 3.2.
    Find the newest event from all common event arrays and nested objects.
    """
    if not isinstance(info, dict):
        return {}

    event_keys = [
        "trackingEvents", "trackEvents", "TrackDetail", "events", "eventHistory",
        "scanEvents", "activity", "activities", "shipmentEvents",
        "packageEvents", "deliveryEvents", "mailPieceEvents", "statusEvents",
    ]

    events: list[dict] = []

    def add_events(value):
        if isinstance(value, dict):
            events.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    events.append(item)

    for key in event_keys:
        add_events(info.get(key))

    # Some 3.2 responses nest event history one level deeper.
    for nested_key in ["trackingInfo", "trackingResults", "trackResult", "package", "mailPiece", "item"]:
        nested = info.get(nested_key)
        if isinstance(nested, dict):
            for key in event_keys:
                add_events(nested.get(key))
        elif isinstance(nested, list):
            for item in nested:
                if isinstance(item, dict):
                    for key in event_keys:
                        add_events(item.get(key))

    if not events:
        return {}

    def event_sort_key(event: dict) -> str:
        return str(
            event.get("eventTimestamp")
            or event.get("eventDateTime")
            or event.get("eventTimeStamp")
            or event.get("timestamp")
            or event.get("dateTime")
            or event.get("eventDate")
            or event.get("date")
            or event.get("time")
            or ""
        )

    try:
        return sorted(events, key=event_sort_key, reverse=True)[0]
    except Exception:
        return events[0]

def should_use_usps_api(tracking_number: str, carrier: str | None = None) -> bool:
    return carrier_api_name(tracking_number, carrier) == "usps"


# ---------- OnTrac API tracking helpers ----------
def ontrac_credentials() -> tuple[str, str]:
    endpoint = env_first("ONTRAC_API_ENDPOINT", "ONTRAC_ENDPOINT")
    token = env_first("ONTRAC_API_KEY", "ONTRAC_TOKEN")
    if not endpoint or not token:
        settings = load_settings_dict()
        saved = str(settings.get("ontrac_api_token") or settings.get("ontrac_token") or "").strip()
        creds = parse_api_credentials(saved)
        endpoint = endpoint or creds.get("endpoint", "")
        token = token or creds.get("token", "")
    return endpoint.strip(), token.strip()


def _ontrac_url(endpoint: str, tracking_number: str) -> str:
    endpoint = str(endpoint or "").strip()
    if "{tracking}" in endpoint:
        return endpoint.replace("{tracking}", quote(tracking_number))
    if "{tracking_number}" in endpoint:
        return endpoint.replace("{tracking_number}", quote(tracking_number))
    return endpoint.rstrip("/") + "/" + quote(tracking_number)


def _ontrac_events(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    for key in ["events", "trackingEvents", "tracking_events", "scans", "activities", "activity"]:
        val = data.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
        if isinstance(val, dict):
            return [val]
    shipment = data.get("shipment") or data.get("package") or data.get("tracking")
    if isinstance(shipment, dict):
        return _ontrac_events(shipment)
    return []


def ontrac_lookup_tracking(tracking_number: str) -> dict:
    tracking_number = str(tracking_number or "").strip().replace(" ", "")
    if not tracking_number:
        raise RuntimeError("This order has no tracking number to update.")
    endpoint, token = ontrac_credentials()
    if not endpoint or not token:
        raise RuntimeError("OnTrac tracking failed: add ONTRAC_API_ENDPOINT and ONTRAC_API_KEY to .env. Example endpoint can include {tracking}.")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}", "X-API-Key": token}
    response = requests.get(_ontrac_url(endpoint, tracking_number), headers=headers, timeout=25)
    if response.status_code >= 400:
        raise RuntimeError(f"OnTrac tracking failed: OnTrac API error {response.status_code}: {response.text[:240]}")
    try:
        data = response.json()
    except Exception:
        raise RuntimeError("OnTrac tracking failed: OnTrac API did not return JSON.")
    events = _ontrac_events(data)
    latest = events[0] if events else {}
    if len(events) > 1:
        try:
            latest = sorted(events, key=lambda e: str(_first_str_from(e, ["timestamp", "dateTime", "datetime", "eventTimestamp", "date"])), reverse=True)[0]
        except Exception:
            pass
    raw_status = _first_str_from(data, ["status", "statusDescription", "currentStatus", "latestStatus", "statusText"]) or _first_str_from(latest, ["status", "eventType", "description", "message"])
    details = _first_str_from(latest, ["description", "message", "eventType", "details"]) or raw_status
    eta = _first_str_from(data, ["estimatedDelivery", "estimated_delivery", "estimatedDeliveryDate", "expectedDeliveryDate", "deliveryDate"])
    event_time = _first_str_from(latest, ["timestamp", "dateTime", "datetime", "eventTimestamp", "date"])
    location = latest.get("location") if isinstance(latest.get("location"), dict) else latest
    mark_api_last_used("ontrac")
    return {
        "carrier": "OnTrac",
        "tracking_status": carrier_status_label(raw_status, details),
        "tracking_status_raw": raw_status,
        "tracking_details": details or raw_status,
        "last_location": carrier_format_location(location),
        "estimated_delivery": carrier_format_date(eta),
        "last_tracking_update": event_time,
        "ontrac_response_status": response.status_code,
        "tracking_source": "OnTrac API",
    }


def should_use_ontrac_api(tracking_number: str, carrier: str | None = None) -> bool:
    return carrier_api_name(tracking_number, carrier) == "ontrac"


# ---------- settings helpers ----------
API_PROVIDERS = [
    ("ups", "UPS API", "Tracking", "🛡️"),
    ("usps", "USPS API", "Tracking", "✈️"),
    ("fedex", "FEDEX API", "Tracking", "FedEx"),
    ("ontrac", "ONTRAC API", "Tracking", "OnTrac"),
]

DISCORD_TOGGLES = [
    ("notify_new_order", "New order", "🛍️", "gold"),
    ("notify_shipped", "Shipped", "🚚", "purple"),
    ("notify_delivered", "Delivered", "✓", "green"),
    ("notify_cancelled", "Cancelled", "×", "red"),
]


def load_settings_dict() -> dict:
    data = load_json(SETTINGS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_settings_dict(settings: dict) -> None:
    if not isinstance(settings, dict):
        settings = {}
    save_json(SETTINGS_FILE, settings)


def setting_enabled(settings: dict, key: str, default: bool = True) -> bool:
    value = settings.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(value)


def mask_secret(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if len(value) <= 6:
        return "•" * len(value)
    return "•" * 12 + value[-4:]


def api_token_key(api_name: str) -> str:
    api_name = str(api_name or "").strip().lower()
    return f"{api_name}_api_token"


def api_last_used_key(api_name: str) -> str:
    api_name = str(api_name or "").strip().lower()
    return f"{api_name}_api_last_used"


def env_first(*names: str) -> str:
    # Read .env fresh so Settings updates after editing/deleting keys.
    file_values = read_local_env_values()
    for name in names:
        key = str(name)
        if key in file_values:
            value = str(file_values.get(key) or "").strip()
            if value:
                return value
    for name in names:
        value = os.getenv(str(name), "").strip()
        if value:
            return value
    return ""


def env_pair(first_names: list[str], second_names: list[str]) -> tuple[str, str]:
    first = env_first(*first_names)
    second = env_first(*second_names)
    return first, second


def tracking_provider_env_status(api_name: str) -> tuple[bool, str]:
    """
    Returns (configured, details) using .env variables.
    This does not call carrier APIs.
    """
    api_name = str(api_name or "").strip().lower()

    if api_name == "fedex":
        key, secret = env_pair(["FEDEX_API_KEY", "FEDEX_CLIENT_ID"], ["FEDEX_SECRET_KEY", "FEDEX_CLIENT_SECRET"])
        account = env_first("FEDEX_ACCOUNT_NUMBER")
        ok = bool(key and secret)
        extra = " + FEDEX_ACCOUNT_NUMBER" if account else ""
        return ok, ("FEDEX_API_KEY + FEDEX_SECRET_KEY" + extra if ok else "missing FEDEX_API_KEY/FEDEX_SECRET_KEY")

    if api_name == "ups":
        key, secret = env_pair(["UPS_CLIENT_ID", "UPS_API_KEY"], ["UPS_CLIENT_SECRET", "UPS_SECRET_KEY"])
        account = env_first("UPS_ACCOUNT_NUMBER", "UPS_SHIPPER_ACCOUNT_NUMBER")
        ok = bool(key and secret)
        extra = " + UPS_ACCOUNT_NUMBER" if account else ""
        return ok, ("UPS_CLIENT_ID + UPS_CLIENT_SECRET" + extra if ok else "missing UPS_CLIENT_ID/UPS_CLIENT_SECRET")

    if api_name == "usps":
        client, secret = env_pair(
            ["USPS_CLIENT_ID", "USPS_API_KEY", "USPS_KEY", "USPS_CONSUMER_KEY"],
            ["USPS_CLIENT_SECRET", "USPS_SECRET_KEY", "USPS_API_SECRET", "USPS_SECRET", "USPS_CONSUMER_SECRET"],
        )
        ok = bool(client and secret)
        return ok, ("USPS credentials found" if ok else "missing USPS_CLIENT_ID/USPS_CLIENT_SECRET or USPS_API_KEY/USPS_SECRET_KEY")

    if api_name == "ontrac":
        key = env_first("ONTRAC_API_KEY", "ONTRAC_TOKEN")
        endpoint = env_first("ONTRAC_API_ENDPOINT", "ONTRAC_ENDPOINT")
        ok = bool(key)
        extra = " + endpoint" if endpoint else ""
        return ok, ("ONTRAC_API_KEY" + extra if ok else "missing ONTRAC_API_KEY")

    return False, "unknown provider"


def api_token_value(settings: dict, api_name: str) -> str:
    """
    Reads tracking API credentials from .env first, then settings.json fallback.
    """
    api_name = str(api_name or "").strip().lower()

    if api_name == "fedex":
        key, secret = env_pair(["FEDEX_API_KEY", "FEDEX_CLIENT_ID"], ["FEDEX_SECRET_KEY", "FEDEX_CLIENT_SECRET"])
        if key and secret:
            return f"{key}:{secret}"

    if api_name == "ups":
        key, secret = env_pair(["UPS_CLIENT_ID", "UPS_API_KEY"], ["UPS_CLIENT_SECRET", "UPS_SECRET_KEY"])
        if key and secret:
            return f"{key}:{secret}"

    if api_name == "usps":
        client, secret = env_pair(
            ["USPS_CLIENT_ID", "USPS_API_KEY", "USPS_KEY", "USPS_CONSUMER_KEY"],
            ["USPS_CLIENT_SECRET", "USPS_SECRET_KEY", "USPS_API_SECRET", "USPS_SECRET", "USPS_CONSUMER_SECRET"],
        )
        if client and secret:
            return f"{client}:{secret}"

    if api_name == "ontrac":
        endpoint = env_first("ONTRAC_API_ENDPOINT", "ONTRAC_ENDPOINT")
        token = env_first("ONTRAC_API_KEY", "ONTRAC_TOKEN")
        if endpoint and token:
            return f"{endpoint}|{token}"
        if token:
            return token

    # Tracking provider keys now come from .env only.
    return ""


def format_api_last_used(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return "Never"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        return dt.strftime("%b %d, %Y %I:%M %p").replace(" 0", " ")
    except Exception:
        return value


def mark_api_last_used(api_name: str) -> None:
    try:
        settings = load_settings_dict()
        settings[api_last_used_key(api_name)] = datetime.now().isoformat(timespec="seconds")
        save_settings_dict(settings)
    except Exception:
        pass

def parse_api_credentials(raw: str) -> dict:
    """
    Accepts client_id:client_secret, client_id|client_secret, JSON, endpoint|token, or a single token.
    """
    raw = str(raw or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                "client_id": str(parsed.get("client_id") or parsed.get("key") or parsed.get("api_key") or parsed.get("consumer_key") or "").strip(),
                "client_secret": str(parsed.get("client_secret") or parsed.get("secret") or parsed.get("api_secret") or parsed.get("consumer_secret") or "").strip(),
                "token": str(parsed.get("token") or parsed.get("bearer") or parsed.get("api_token") or "").strip(),
                "endpoint": str(parsed.get("endpoint") or parsed.get("url") or "").strip(),
            }
    except Exception:
        pass
    for sep in ["|", ":", ","]:
        if sep in raw:
            left, right = raw.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left.lower().startswith(("http://", "https://")):
                return {"endpoint": left, "token": right}
            return {"client_id": left, "client_secret": right}
    return {"token": raw}


def api_connected_value(settings: dict, api_name: str, token: str = "") -> bool:
    api_name = str(api_name or "").strip().lower()
    token = token or api_token_value(settings, api_name)
    return bool(token and settings.get(f"{api_name}_api_connected") is True)


def test_tracking_api_connection(api_name: str, token: str) -> tuple[bool, str]:
    """Best-effort non-shipping/non-label connection tests for direct carrier APIs."""
    api_name = str(api_name or "").strip().lower()
    token = str(token or "").strip()
    creds = parse_api_credentials(token)
    try:
        if api_name == "ups":
            client_id, client_secret = creds.get("client_id", ""), creds.get("client_secret", "")
            if not client_id or not client_secret:
                return False, "UPS needs client_id:client_secret in the API box."
            resp = requests.post(
                "https://onlinetools.ups.com/security/v1/oauth/token",
                data={"grant_type": "client_credentials"},
                auth=(client_id, client_secret),
                timeout=10,
            )
            if resp.status_code == 200 and resp.json().get("access_token"):
                return True, "UPS connection verified."
            return False, f"UPS test failed ({resp.status_code})."
        if api_name == "fedex":
            client_id, client_secret = creds.get("client_id", ""), creds.get("client_secret", "")
            if not client_id or not client_secret:
                return False, "FedEx needs client_id:client_secret in the API box."
            resp = requests.post(
                "https://apis.fedex.com/oauth/token",
                data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret},
                timeout=10,
            )
            if resp.status_code == 200 and resp.json().get("access_token"):
                return True, "FedEx connection verified."
            return False, f"FedEx test failed ({resp.status_code})."
        if api_name == "usps":
            client_id, client_secret = creds.get("client_id", ""), creds.get("client_secret", "")
            if not client_id or not client_secret:
                return False, "USPS needs USPS_CLIENT_ID:USPS_CLIENT_SECRET in the API box."
            resp = requests.post(
                "https://apis.usps.com/oauth2/v3/token",
                json={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret},
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            if resp.status_code == 200 and resp.json().get("access_token"):
                return True, "USPS connection verified."
            return False, f"USPS OAuth test failed ({resp.status_code})."
        if api_name == "ontrac":
            endpoint, bearer = creds.get("endpoint", ""), creds.get("token", "")
            if not endpoint:
                return False, "OnTrac test needs endpoint|token or JSON with endpoint and token."
            headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
            resp = requests.get(endpoint, headers=headers, timeout=10)
            if 200 <= resp.status_code < 300:
                return True, "OnTrac connection verified."
            return False, f"OnTrac test failed ({resp.status_code})."
        return False, "Unknown API."
    except requests.exceptions.Timeout:
        return False, f"{api_name.upper()} test timed out."
    except Exception as exc:
        return False, f"{api_name.upper()} test failed: {exc}"


# ---------- FedEx direct tracking helpers ----------
def fedex_api_base() -> str:
    env = env_first("FEDEX_ENV", "FEDEX_API_ENV", "FEDEX_MODE").strip().lower()
    if env in {"sandbox", "test", "testing"}:
        return "https://apis-sandbox.fedex.com"
    return "https://apis.fedex.com"


def fedex_credentials() -> tuple[str, str]:
    key = env_first("FEDEX_API_KEY", "FEDEX_CLIENT_ID")
    secret = env_first("FEDEX_SECRET_KEY", "FEDEX_CLIENT_SECRET")
    if not key or not secret:
        # settings.json fallback if older saved token is still present as key:secret
        settings = load_settings_dict()
        saved = str(settings.get("fedex_api_token") or settings.get("fedex_token") or "").strip()
        creds = parse_api_credentials(saved)
        key = key or creds.get("client_id", "")
        secret = secret or creds.get("client_secret", "")
    return key, secret


def fedex_access_token() -> str:
    key, secret = fedex_credentials()
    if not key or not secret:
        raise RuntimeError("Missing FedEx API credentials. Put FEDEX_API_KEY and FEDEX_SECRET_KEY in .env, then restart Streamlit.")

    response = requests.post(
        f"{fedex_api_base()}/oauth/token",
        data={
            "grant_type": "client_credentials",
            "client_id": key,
            "client_secret": secret,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=20,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"FedEx OAuth error {response.status_code}: {response.text[:300]}")

    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("FedEx OAuth did not return an access token.")
    return token


def fedex_status_label(raw_status: str, details: str = "") -> str:
    combined = f"{raw_status or ''} {details or ''}".strip().lower()
    if "delivered" in combined or combined in {"dl", "del"}:
        return "✅ Delivered"
    if "out for delivery" in combined or combined in {"od", "ofd"}:
        return "🚚 Out for Delivery"
    if "in transit" in combined or "on the way" in combined or "departed" in combined or "arrived" in combined or combined in {"it", "tr"}:
        return "🚚 On the Way"
    if "label" in combined or "shipment information" in combined or "initiated" in combined or combined in {"oc", "pu"}:
        return "🏷️ Label Created"
    if "exception" in combined or "delay" in combined or "failure" in combined:
        return "⚠️ Tracking Issue"
    return "📦 No Data"


def fedex_format_date(value: str | None) -> str:
    if not value:
        return "—"
    raw = str(value).strip()
    for fmt in ["%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]:
        try:
            dt = datetime.strptime(raw.replace("Z", "+0000"), fmt)
            return dt.strftime("%b %d, %Y").replace(" 0", " ")
        except Exception:
            pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return raw[:10] if len(raw) >= 10 else raw


def fedex_format_location(location: dict | None) -> str:
    if not isinstance(location, dict):
        return "—"
    address = location.get("address") if isinstance(location.get("address"), dict) else location
    parts = []
    for key in ["city", "stateOrProvinceCode", "state", "postalCode", "countryCode", "country"]:
        val = str(address.get(key) or "").strip()
        if val:
            parts.append(val)
    return ", ".join(parts) or "—"


def fedex_parse_date_value(value: str | None):
    if not value:
        return None
    raw = str(value).strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except Exception:
        pass
    for fmt in ["%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]:
        try:
            return datetime.strptime(raw.replace("Z", "+0000"), fmt).date()
        except Exception:
            pass
    return None


def fedex_future_or_today(value: str | None) -> bool:
    dt = fedex_parse_date_value(value)
    if not dt:
        return True
    try:
        return dt >= datetime.now().date()
    except Exception:
        return True


def fedex_extract_window_date(window: dict | None, allow_past: bool = False) -> str:
    if not isinstance(window, dict):
        return "—"
    candidates = []
    for date_key in ["ends", "begins", "window"]:
        val = window.get(date_key)
        if isinstance(val, dict):
            candidates.extend([val.get("dateTime"), val.get("timeStamp"), val.get("date")])
        elif val:
            candidates.append(val)
    for val in candidates:
        if val and (allow_past or fedex_future_or_today(val)):
            return fedex_format_date(val)
    return "—"


def fedex_extract_eta(track: dict) -> str:
    """
    Return the real delivery ETA from FedEx.

    Important:
    Do NOT use tender/ship/pickup scan dates as delivery ETA.
    Also avoid past ETA values unless FedEx says the package was delivered.
    """
    latest = track.get("latestStatusDetail") or {}
    latest_text = " ".join([
        str(latest.get("code") or ""),
        str(latest.get("derivedCode") or ""),
        str(latest.get("statusByLocale") or ""),
        str(latest.get("description") or ""),
    ]).lower()
    delivered = "deliver" in latest_text and "out for delivery" not in latest_text

    date_and_times = track.get("dateAndTimes") or []
    if isinstance(date_and_times, list):
        preferred_types = [
            "ACTUAL_DELIVERY",
            "ESTIMATED_DELIVERY",
            "COMMITMENT",
            "APPOINTMENT_DELIVERY",
            "ANTICIPATED_DELIVERY",
        ]
        by_type = {}
        for item in date_and_times:
            if not isinstance(item, dict):
                continue
            typ = str(item.get("type") or "").upper().strip()
            dt = item.get("dateTime") or item.get("date") or item.get("timeStamp")
            if typ and dt:
                by_type.setdefault(typ, dt)

        for typ in preferred_types:
            if typ in by_type and (delivered or fedex_future_or_today(by_type[typ])):
                return fedex_format_date(by_type[typ])

    eta = fedex_extract_window_date(track.get("estimatedDeliveryTimeWindow"), allow_past=delivered)
    if eta != "—":
        return eta

    transit_eta = fedex_extract_window_date(track.get("standardTransitTimeWindow"), allow_past=False)
    if transit_eta != "—":
        return transit_eta

    return "—"


def fedex_lookup_tracking(tracking_number: str) -> dict:
    tracking_number = str(tracking_number or "").strip().replace(" ", "")
    if not tracking_number:
        raise RuntimeError("This order has no tracking number to update.")

    token = fedex_access_token()
    payload = {
        "includeDetailedScans": True,
        "trackingInfo": [
            {
                "trackingNumberInfo": {
                    "trackingNumber": tracking_number
                }
            }
        ]
    }
    # Do not send accountNumber here. Some FedEx tracking credentials reject it with:
    # INVALID.INPUT.EXCEPTION / "Invalid field value in the input".
    response = requests.post(
        f"{fedex_api_base()}/track/v1/trackingnumbers",
        json=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-locale": "en_US",
        },
        timeout=25,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"FedEx Track error {response.status_code}: {response.text[:300]}")

    data = response.json()
    complete = data.get("output", {}).get("completeTrackResults") or []
    track_results = []
    if complete and isinstance(complete[0], dict):
        track_results = complete[0].get("trackResults") or []
    if not track_results:
        raise RuntimeError("FedEx returned no tracking results.")

    track = track_results[0]
    if not isinstance(track, dict):
        raise RuntimeError("FedEx returned an invalid tracking response.")

    latest = track.get("latestStatusDetail") or {}
    raw_status = str(latest.get("code") or latest.get("derivedCode") or latest.get("statusByLocale") or latest.get("description") or "").strip()
    details = str(latest.get("ancillaryDetails") or latest.get("description") or latest.get("statusByLocale") or "").strip()

    scan_events = track.get("scanEvents") or []
    last_event = scan_events[0] if scan_events and isinstance(scan_events[0], dict) else {}
    location = latest.get("scanLocation") or last_event.get("scanLocation") or last_event.get("location") or {}

    eta = fedex_extract_eta(track)
    event_time = last_event.get("date") or last_event.get("dateTime") or latest.get("scanDateTime") or ""

    mark_api_last_used("fedex")

    return {
        "carrier": "FedEx",
        "tracking_status": fedex_status_label(raw_status, details),
        "tracking_status_raw": raw_status,
        "tracking_details": details or raw_status,
        "last_location": fedex_format_location(location),
        "estimated_delivery": eta,
        "last_tracking_update": event_time,
        "fedex_response_status": response.status_code,
        "tracking_source": "FedEx API",
    }


def should_use_fedex_api(tracking_number: str, carrier: str | None = None) -> bool:
    carrier_text = str(carrier or "").strip().lower().replace(" ", "")
    if carrier_text in {"fedex", "fedexground", "fedexexpress"}:
        return True
    detected = detect_carrier(tracking_number)
    return str(detected or "").strip().lower() == "fedex"


def should_use_ups_api(tracking_number: str, carrier: str | None = None) -> bool:
    carrier_text = str(carrier or "").strip().lower().replace(" ", "")
    if carrier_text == "ups":
        return True
    detected = detect_carrier(tracking_number)
    return str(detected or "").strip().lower() == "ups"


def ups_api_base() -> str:
    env = env_first("UPS_ENV", "UPS_API_ENV", "UPS_MODE").strip().lower()
    if env in {"sandbox", "test", "testing"}:
        return "https://wwwcie.ups.com"
    return "https://onlinetools.ups.com"


def ups_credentials() -> tuple[str, str]:
    client_id, client_secret = env_pair(["UPS_CLIENT_ID", "UPS_API_KEY"], ["UPS_CLIENT_SECRET", "UPS_SECRET_KEY"])
    return client_id.strip(), client_secret.strip()


def ups_access_token() -> str:
    client_id, client_secret = ups_credentials()
    if not client_id or not client_secret:
        raise RuntimeError("UPS tracking failed: missing UPS_CLIENT_ID and UPS_CLIENT_SECRET in .env.")

    response = requests.post(
        f"{ups_api_base()}/security/v1/oauth/token",
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=20,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"UPS tracking failed: UPS auth error {response.status_code}. Check UPS_CLIENT_ID and UPS_CLIENT_SECRET.")
    data = response.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError("UPS tracking failed: UPS did not return an access token.")
    return token


def ups_status_label(raw_status: str, details: str = "") -> str:
    combined = f"{raw_status or ''} {details or ''}".lower()
    if "delivered" in combined:
        return "✅ Delivered"
    if "out for delivery" in combined:
        return "🚚 Out for Delivery"
    if "transit" in combined or "on the way" in combined or "departed" in combined or "arrived" in combined:
        return "🚚 On the Way"
    if "label" in combined or "ready for ups" in combined or "shipment information" in combined:
        return "🏷️ Label Created"
    if "exception" in combined or "delay" in combined or "failed" in combined:
        return "⚠️ Tracking Issue"
    return "📦 No Data"


def ups_format_location(address: dict | None) -> str:
    if not isinstance(address, dict):
        return "—"
    parts = []
    for key in ["city", "stateProvince", "stateProvinceCode", "postalCode", "countryCode", "country"]:
        val = str(address.get(key) or "").strip()
        if val:
            parts.append(val)
    return ", ".join(parts) or "—"


def ups_format_date(value: str | None) -> str:
    if not value:
        return "—"
    raw = str(value).strip()
    for fmt in ["%Y%m%d", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"]:
        try:
            dt = datetime.strptime(raw.replace("Z", "+0000"), fmt)
            return dt.strftime("%b %d, %Y").replace(" 0", " ")
        except Exception:
            pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return raw[:10] if len(raw) >= 10 else raw


def ups_lookup_tracking(tracking_number: str) -> dict:
    tracking_number = str(tracking_number or "").strip().replace(" ", "")
    if not tracking_number:
        raise RuntimeError("This order has no tracking number to update.")

    token = ups_access_token()
    response = requests.get(
        f"{ups_api_base()}/api/track/v1/details/{quote(tracking_number)}",
        params={"locale": "en_US", "returnSignature": "false"},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "transId": hashlib.md5(f'{tracking_number}-{time.time()}'.encode()).hexdigest()[:16],
            "transactionSrc": "Wrathship",
        },
        timeout=25,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"UPS tracking failed: UPS Track error {response.status_code}.")

    data = response.json()
    track_response = data.get("trackResponse") or data.get("TrackResponse") or {}
    shipment = (track_response.get("shipment") or track_response.get("Shipment") or [{}])
    if isinstance(shipment, list) and shipment:
        shipment = shipment[0]
    if not isinstance(shipment, dict):
        shipment = {}

    package = shipment.get("package") or shipment.get("Package") or [{}]
    if isinstance(package, list) and package:
        package = package[0]
    if not isinstance(package, dict):
        package = {}

    activities = package.get("activity") or package.get("Activity") or []
    latest = activities[0] if isinstance(activities, list) and activities and isinstance(activities[0], dict) else {}
    status = latest.get("status") or latest.get("Status") or {}
    raw_status = str(status.get("description") or status.get("Description") or status.get("type") or status.get("code") or "").strip()

    loc = latest.get("location") or latest.get("Location") or {}
    address = loc.get("address") if isinstance(loc, dict) and isinstance(loc.get("address"), dict) else {}

    eta = "—"
    delivery_dates = package.get("deliveryDate") or package.get("DeliveryDate") or []
    if isinstance(delivery_dates, list):
        for item in delivery_dates:
            if isinstance(item, dict) and item.get("date"):
                eta = ups_format_date(item.get("date"))
                break
    elif isinstance(delivery_dates, dict) and delivery_dates.get("date"):
        eta = ups_format_date(delivery_dates.get("date"))

    mark_api_last_used("ups")

    return {
        "carrier": "UPS",
        "tracking_status": ups_status_label(raw_status),
        "tracking_status_raw": raw_status,
        "tracking_details": raw_status,
        "last_location": ups_format_location(address),
        "estimated_delivery": eta,
        "last_tracking_update": latest.get("date") or latest.get("time") or "",
        "ups_response_status": response.status_code,
        "tracking_source": "UPS API",
    }


def lookup_carrier_tracking(tracking_number: str, carrier: str | None = None) -> dict:
    """Route each tracking number to its own carrier API only."""
    api = carrier_api_name(tracking_number, carrier)
    if api == "fedex":
        return fedex_lookup_tracking(tracking_number)
    if api == "ups":
        return ups_lookup_tracking(tracking_number)
    if api == "usps":
        return usps_lookup_tracking(tracking_number)
    if api == "ontrac":
        return ontrac_lookup_tracking(tracking_number)
    detected = detect_carrier(tracking_number) or "Unknown"
    raise RuntimeError(f"No supported carrier API for {carrier or detected}. Set carrier to FedEx, UPS, USPS, or OnTrac.")


def apply_tracking_info_to_one_order(order: dict, number: str, info: dict) -> dict:
    """
    Apply one carrier result to one saved order row only.
    Row refresh must not update split/duplicate rows or other orders.
    """
    tracking_dict = {
        "number": number,
        "carrier": info["carrier"],
        "tracking_status": info["tracking_status"],
        "tracking_status_raw": info.get("tracking_status_raw", ""),
        "tracking_details": info.get("tracking_details", ""),
        "last_location": info.get("last_location", "—"),
        "estimated_delivery": info.get("estimated_delivery", "—"),
        "last_tracking_update": info.get("last_tracking_update", ""),
        "tracking_source": info.get("tracking_source", ""),
    }
    order["tracking_numbers"] = [tracking_dict]
    order["carrier"] = info["carrier"]
    order["status"] = info["tracking_status"]
    order["last_location"] = info.get("last_location", "—")
    order["estimated_delivery"] = info.get("estimated_delivery", "—")
    order["last_tracking_update"] = info.get("last_tracking_update", "")
    return order


def apply_carrier_tracking_update(raw_orders: dict, order_key: str, cached_info: dict | None = None) -> dict:
    """
    Update ONLY the clicked/selected order row.

    FedEx, UPS, USPS, and OnTrac tracking numbers use their own carrier APIs only.
    When Update Tracking all is used, cached_info can
    be passed in so duplicate tracking numbers do not burn another API call.
    """
    if order_key not in raw_orders or not isinstance(raw_orders.get(order_key), dict):
        raise RuntimeError("Order was not found.")
    order = raw_orders[order_key]
    tracking_list = norm_tracking(order.get("tracking_numbers"))
    if not tracking_list:
        raise RuntimeError("This order has no tracking number.")

    number = str(tracking_list[0].get("number") or "").strip().replace(" ", "")
    carrier = tracking_list[0].get("carrier") or order.get("carrier") or ""
    info = dict(cached_info) if isinstance(cached_info, dict) else lookup_carrier_tracking(number, carrier)

    raw_orders[order_key] = apply_tracking_info_to_one_order(order, number, info)
    info["updated_rows"] = 1
    return info


def tracking_status_badge_html(label: str) -> str:
    label = str(label or "📦 No Data")
    if status_key(label) == "shipped" and "📬" not in label:
        label = "📬 Shipped"
    return f'<span class="orders-status os-{escape(status_key(label))}">{escape(label)}</span>'


def tracking_carrier_badge_html(carrier: str, has_tracking: bool = True) -> str:
    c = str(carrier or "Other").strip() or "Other"
    if not has_tracking:
        c = "None"
    cls = c.lower().replace(" ", "-")
    return f'<span class="orders-carrier oc-{escape(cls)}">{escape(c)}</span>'


def tracking_row_update_payload(order_key: str, info: dict, has_tracking: bool = True) -> dict:
    status_label = str(info.get("tracking_status") or "📦 No Data")
    return {
        "key": str(order_key),
        "carrier_html": tracking_carrier_badge_html(str(info.get("carrier") or ""), has_tracking=has_tracking),
        "status_html": tracking_status_badge_html(status_label),
        "status_key": status_key(status_label),
        "location": str(info.get("last_location") or "—"),
        "eta": str(info.get("estimated_delivery") or "—"),
    }


def safe_carrier(value: str) -> str:
    value = str(value or "").strip()
    if not value or value.lower() in {"unknown carrier", "unknown", "auto-detect", "auto detect"}:
        return "Other"
    return value


def address_parts(order: dict) -> tuple[str, str]:
    # Return Address Line 1 and Address Line 2 from the saved order address.
    raw = order.get("address") or order.get("shipping_address") or order.get("ship_to") or ""
    if isinstance(raw, dict):
        line1 = str(raw.get("address1") or raw.get("address_line_1") or raw.get("line1") or raw.get("street") or "").strip()
        line2 = str(raw.get("address2") or raw.get("address_line_2") or raw.get("line2") or raw.get("apt") or raw.get("unit") or "").strip()
        return line1 or "—", line2

    text = html.unescape(str(raw or ""))
    text = re.sub(r"[-]{3,}", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,")
    if not text:
        return "—", ""

    pieces = [p.strip() for p in text.split(",") if p.strip()]
    if pieces:
        start = 0
        if len(pieces) >= 2 and not re.search(r"\d", pieces[0]) and re.search(r"\d", pieces[1]):
            start = 1
        line1 = pieces[start] if start < len(pieces) else pieces[0]
        line2 = ""
        if start + 1 < len(pieces) and re.search(r"\b(?:apt|apartment|unit|room|suite|ste|#)\b", pieces[start + 1], re.I):
            line2 = pieces[start + 1]
        return line1 or "—", line2

    m = re.search(r"\b\d{1,6}\s+[A-Za-z0-9 .'-]+?\s(?:Ave|Avenu|Avenue|Lanee|Lane|Ln|Street|St|Road|Rd|Blvd|Drive|Dr|Way|Court|Ct|Place|Pl)\b", text, re.I)
    if m:
        return m.group(0).strip(), ""
    return text[:72], ""




def customer_name_from_order(order: dict) -> str:
    """Best-effort name for Discord embeds."""
    if not isinstance(order, dict):
        return "—"

    for k in ["customer_name", "recipient_name", "ship_to_name", "shipping_name", "full_name", "name"]:
        v = str(order.get(k) or "").strip()
        if v and not re.search(r"https?://", v, re.I):
            return re.sub(r"\s+", " ", v)

    raw = order.get("address") or order.get("shipping_address") or order.get("ship_to") or ""
    if isinstance(raw, dict):
        first = str(raw.get("first_name") or raw.get("firstname") or "").strip()
        last = str(raw.get("last_name") or raw.get("lastname") or "").strip()
        full = " ".join(x for x in [first, last] if x).strip()
        if full:
            return full
        for k in ["name", "full_name", "recipient", "recipient_name"]:
            v = str(raw.get(k) or "").strip()
            if v:
                return re.sub(r"\s+", " ", v)
        return "—"

    text_addr = html.unescape(str(raw or ""))
    text_addr = re.sub(r"[-]{3,}", " ", text_addr)
    text_addr = re.sub(r"\s+", " ", text_addr).strip(" ,")
    if not text_addr:
        return "—"

    # If the address starts with a name before the street number, pull that prefix.
    m = re.search(r"\b\d{1,6}\s+[A-Za-z0-9 .'-]+?\s(?:Ave|Avenu|Avenue|Lanee|Lane|Ln|Street|St|Road|Rd|Blvd|Drive|Dr|Way|Court|Ct|Place|Pl)\b", text_addr, re.I)
    if m and m.start() > 0:
        prefix = text_addr[:m.start()].strip(" ,")
        prefix = re.sub(r"\b(?:ship(?:ping)? to|deliver(?:y)? to|address)\b[:\s-]*", "", prefix, flags=re.I).strip(" ,")
        if prefix and len(prefix) <= 50 and not re.search(r"\d{3,}", prefix):
            return prefix

    return "—"


def first_tracking_detail(order: dict, field: str) -> str:
    tracking = order.get("tracking_numbers") or []
    for t in tracking:
        if isinstance(t, dict):
            value = str(t.get(field) or "").strip()
            if value:
                return value
    return ""


def normalize_orders(raw: dict, deleted: set[str] | None = None) -> list[dict]:
    deleted = deleted or set()
    rows = []
    for storage_key, order in (raw or {}).items():
        if not isinstance(order, dict):
            continue
        order_number_for_delete = str(order.get("order_number") or order.get("order_id") or order.get("id") or "").strip()
        title_for_delete = str(order.get("item_name") or order.get("title") or order.get("subject") or "").strip()
        date_for_delete = str(order.get("date") or "").strip()
        fingerprint_for_delete = safe_key(title_for_delete + "|" + date_for_delete) if title_for_delete and date_for_delete else ""
        if is_deleted_order(str(storage_key), order, deleted):
            continue
        retailer = canonical_retailer(order.get("retailer"))
        tracking = norm_tracking(order.get("tracking_numbers"))
        first = tracking[0] if tracking else {}
        dt = parse_date(order.get("date"))
        total = None
        if retailer == "Crunchyroll" and order_number_for_delete in CRUNCHYROLL_KNOWN_PRODUCTS:
            total = money_num(order.get("total") or CRUNCHYROLL_KNOWN_PRODUCTS[order_number_for_delete].get("total"))
        if total is None:
            for k in ["total", "order_total", "amount", "price"]:
                total = money_num(order.get(k))
                if total is not None:
                    break
        line1, line2 = address_parts(order)
        carrier = safe_carrier(first.get("carrier", "")) if first else "Other"
        location = (
            first_tracking_detail(order, "last_location")
            or first_tracking_detail(order, "location")
            or str(order.get("last_location") or order.get("location") or "").strip()
            or "—"
        )
        eta = (
            first_tracking_detail(order, "estimated_delivery")
            or first_tracking_detail(order, "est_delivery")
            or str(order.get("estimated_delivery") or order.get("est_delivery") or order.get("delivery_date") or "").strip()
            or "—"
        )
        rows.append({
            "key": str(storage_key),
            "hash": safe_key(storage_key),
            "retailer": retailer,
            "emoji": str(order.get("emoji") or RETAILER_EMOJI.get(retailer, "📦")),
            "order_number": str(order.get("order_number") or "—"),
            "date": dt,
            "sort_date": parse_date(order.get("_last_synced_at")) if order.get("_last_synced_at") else dt,
            "quantity": item_count(order),
            "status_key": status_key(order.get("status")),
            "status": display_status_label(order.get("status")),
            "raw_status": clean_status(order.get("status")),
            "customer_name": customer_name_from_order(order),
            "tracking": first.get("number", ""),
            "carrier": carrier,
            "item_name": item_name(order),
            "image_url": first_image(order),
            "address_line1": line1,
            "address_line2": line2,
            "location": location,
            "est_delivery": eta,
            "total": total,
            "line_item_id": str(order.get("_line_item_id") or order.get("line_item_id") or ""),
            "line_item_index": order.get("line_item_index") or "",
            "line_item_total": order.get("line_item_total") or "",
        })

    # Collapse duplicate rows caused by older Target parser truncating order numbers.
    # Keep only one row per retailer/order, preferring full order # + real product name/image.
    by_order = {}
    deduped_rows = []
    for row in rows:
        retailer_key = str(row.get("retailer") or "").lower()
        order_no = str(row.get("order_number") or "")
        line_item_id = str(row.get("line_item_id") or "")
        if retailer_key in {"pokémon center", "pokemon center"} and line_item_id:
            by_order[(retailer_key, order_no, line_item_id)] = row
            deduped_rows.append(row)
            continue
        match_key = None
        for existing_key, existing_row in by_order.items():
            if existing_key[0] == retailer_key and relaxed_same_order_number(existing_key[1], order_no):
                match_key = existing_key
                break

        if not match_key:
            by_order[(retailer_key, order_no)] = row
            deduped_rows.append(row)
            continue

        old = by_order[match_key]

        def subject_like(x):
            x = str(x or "").lower()
            return any(p in x for p in ["items have arrived", "get ready for something special", "thanks for shopping", "here's your order", "order no."])

        score_old = (len(re.sub(r"\D+", "", old.get("order_number", ""))) * 3) + (20 if old.get("image") else 0) + (0 if subject_like(old.get("item_name")) else 15)
        score_new = (len(re.sub(r"\D+", "", row.get("order_number", ""))) * 3) + (20 if row.get("image") else 0) + (0 if subject_like(row.get("item_name")) else 15)
        if score_new >= score_old:
            old.update(row)
            new_key = (retailer_key, str(row.get("order_number") or ""))
            by_order.pop(match_key, None)
            by_order[new_key] = old

    rows = deduped_rows

    return sorted(rows, key=lambda r: r.get("sort_date") or r["date"], reverse=True)


def row_delete_tokens(r: dict) -> str:
    tokens = {
        str(r.get("key") or "").strip(),
        str(r.get("order_number") or "").strip(),
        str(r.get("tracking") or "").strip(),
    }
    tokens = {t for t in tokens if t and t != "—"}
    return "|".join(sorted(tokens))





# ---------- Discord webhook helpers ----------
DISCORD_WEBHOOK_COLORS = {
    "order_confirmed": 0x2F80ED,     # blue
    "on_the_way": 0xF59E0B,          # orange
    "out_for_delivery": 0xA855F7,    # purple
    "confirmed": 0x22C55E,           # green
    "delivered": 0x22C55E,           # green
    "cancelled": 0xEF4444,
}

def discord_event_key_for_row(row: dict) -> str:
    return "|".join([
        str(row.get("key") or "").strip(),
        str(row.get("order_number") or "").strip(),
        str(row.get("raw_status") or row.get("status") or "").strip(),
        str(row.get("tracking") or "").strip(),
    ])


def discord_status_style(row: dict) -> tuple[str, int]:
    raw = str(row.get("raw_status") or row.get("status") or "").strip()
    label = str(row.get("status") or raw or "Order Confirmed").strip()
    s = raw.lower() or label.lower()

    if "out for delivery" in s:
        return "Out for Delivery", DISCORD_WEBHOOK_COLORS["out_for_delivery"]
    if "on the way" in s or "on its way" in s or "in transit" in s or "ship" in s:
        return "On the Way", DISCORD_WEBHOOK_COLORS["on_the_way"]
    if "deliver" in s:
        return "Delivered", DISCORD_WEBHOOK_COLORS["delivered"]
    if s == "confirmed" or label.lower() == "confirmed":
        return "Confirmed", DISCORD_WEBHOOK_COLORS["confirmed"]
    if "cancel" in s:
        return "Cancelled", DISCORD_WEBHOOK_COLORS["cancelled"]
    return "Order Confirmed", DISCORD_WEBHOOK_COLORS["order_confirmed"]


def discord_order_embed_from_row(row: dict, *, test: bool = False) -> dict:
    status_name, color = discord_status_style(row)
    product_name = str(row.get("item_name") or "Product name not pulled yet").strip()
    order_number = str(row.get("order_number") or "—").strip()
    customer = str(row.get("customer_name") or "—").strip() or "—"
    date_value = row.get("date")
    date_text = date_main(date_value) if isinstance(date_value, datetime) else str(date_value or "—")
    address_line1 = str(row.get("address_line1") or "—").strip()
    address_line2 = str(row.get("address_line2") or "").strip()
    address = address_line1 if address_line1 != "—" else "—"
    if address_line2:
        address = f"{address}\n{address_line2}"

    image_url = str(row.get("image_url") or "").strip()
    if image_url and not re.match(r"^https?://", image_url, re.I):
        image_url = ""

    embed = {
        "title": f"{status_name}",
        "description": f"**{product_name}**",
        "color": int(color),
        "fields": [
            {"name": "Product Name", "value": product_name[:1000] or "—", "inline": False},
            {"name": "Order Number", "value": order_number[:250] or "—", "inline": False},
            {"name": "Date Ordered", "value": date_text[:250] or "—", "inline": False},
            {"name": "Name", "value": customer[:250] or "—", "inline": False},
            {"name": "Address", "value": address[:1000] or "—", "inline": False},
        ],
        "footer": {"text": "Wrathship"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }
    if test:
        embed["title"] = f"Test Webhook • {status_name}"
    if image_url:
        # Discord controls thumbnail size; thumbnail keeps it small on the top-right.
        embed["thumbnail"] = {"url": image_url}
    return embed


def discord_sample_row() -> dict:
    # Fixed sample used only by the Settings "Send Test" button.
    return {
        "key": "test-order",
        "order_number": "67",
        "raw_status": "Order Confirmed",
        "status": "Order Confirmed",
        "item_name": "Sample Product Name",
        "customer_name": "Lebron James",
        "address_line1": "Homeless",
        "address_line2": "",
        "date": datetime.now(),
        "image_url": "",
        "tracking": "",
    }


def send_discord_payload(webhook_url: str, embeds: list[dict]) -> tuple[bool, str]:
    webhook_url = str(webhook_url or "").strip()
    if not webhook_url:
        return False, "Missing Discord webhook."
    try:
        payload = {"content": "", "embeds": embeds[:10]}
        r = requests.post(webhook_url, json=payload, timeout=12)
        if r.status_code >= 400:
            return False, f"Discord webhook failed: {r.status_code}"
        return True, "Sent"
    except Exception as e:
        return False, f"Discord webhook failed: {e}"


def send_discord_order_webhook(row: dict, *, test: bool = False) -> tuple[bool, str]:
    settings = load_settings_dict()
    webhook_url = str(settings.get("discord_webhook") or "").strip()
    return send_discord_payload(webhook_url, [discord_order_embed_from_row(row, test=test)])


def row_for_order_key(raw_orders: dict, order_key: str) -> dict:
    """Build a normalized display row for one saved order key."""
    try:
        rows = normalize_orders({str(order_key): raw_orders.get(order_key)}, load_deleted_orders())
        if rows:
            return rows[0]
    except Exception:
        pass
    order = raw_orders.get(order_key) if isinstance(raw_orders, dict) else {}
    if not isinstance(order, dict):
        order = {}
    line1, line2 = address_parts(order)
    return {
        "key": str(order_key),
        "order_number": str(order.get("order_number") or "—"),
        "raw_status": str(order.get("status") or "—"),
        "status": display_status_label(order.get("status")),
        "item_name": str(order.get("item_name") or order.get("title") or "Product name not pulled yet"),
        "customer_name": customer_name_from_order(order),
        "address_line1": line1,
        "address_line2": line2,
        "date": order.get("date") or "—",
        "image_url": str(order.get("image_url") or ""),
        "tracking": "",
        "carrier": str(order.get("carrier") or ""),
        "last_location": str(order.get("last_location") or "—"),
        "estimated_delivery": str(order.get("estimated_delivery") or "—"),
    }


def discord_tracking_update_embed_from_row(
    row: dict,
    *,
    previous_status: str = "",
    updated_status: str = "",
    previous_location: str = "",
    updated_location: str = "",
    previous_eta: str = "",
    updated_eta: str = "",
) -> dict:
    """Discord embed for manual tracking update button presses."""
    status_name, color = discord_status_style({"raw_status": updated_status or row.get("raw_status") or row.get("status")})

    product_name = str(row.get("item_name") or "Product name not pulled yet").strip()
    order_number = str(row.get("order_number") or "—").strip()
    customer = str(row.get("customer_name") or "—").strip() or "—"
    date_value = row.get("date")
    date_text = date_main(date_value) if isinstance(date_value, datetime) else str(date_value or "—")

    address_line1 = str(row.get("address_line1") or "—").strip()
    address_line2 = str(row.get("address_line2") or "").strip()
    address = address_line1 if address_line1 != "—" else "—"
    if address_line2:
        address = f"{address}\n{address_line2}"

    image_url = str(row.get("image_url") or "").strip()
    if image_url and not re.match(r"^https?://", image_url, re.I):
        image_url = ""

    embed = {
        "title": f"Tracking Updated • {status_name}",
        "description": f"**{product_name}**",
        "color": int(color),
        "fields": [
            {"name": "Product Name", "value": product_name[:1000] or "—", "inline": False},
            {"name": "Order Number", "value": order_number[:250] or "—", "inline": False},
            {"name": "Date Ordered", "value": date_text[:250] or "—", "inline": False},
            {"name": "Name", "value": customer[:250] or "—", "inline": False},
            {"name": "Address", "value": address[:1000] or "—", "inline": False},
            {"name": "Current Status", "value": str(updated_status or row.get("status") or "—")[:250], "inline": False},
            {"name": "Tracking", "value": str(row.get("tracking") or "—")[:250], "inline": False},
            {"name": "Current Location", "value": str(updated_location or row.get("last_location") or "—")[:250], "inline": False},
            {"name": "Est. Delivery", "value": str(updated_eta or row.get("estimated_delivery") or "—")[:250], "inline": False},
        ],
        "footer": {"text": "Wrathship"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }
    if image_url:
        # Top-right small product image.
        embed["thumbnail"] = {"url": image_url}
    return embed


def send_discord_tracking_update_webhook(
    before_order: dict,
    after_raw_orders: dict,
    order_key: str,
    info: dict,
) -> tuple[bool, str]:
    """Send Discord webhook for a manual row tracking update."""
    settings = load_settings_dict()
    webhook_url = str(settings.get("discord_webhook") or "").strip()
    if not webhook_url:
        return False, "No Discord webhook configured."

    after_row = row_for_order_key(after_raw_orders, order_key)
    previous_status = display_status_label(before_order.get("status")) if isinstance(before_order, dict) else "—"
    updated_status = str(info.get("tracking_status") or after_row.get("status") or "—")
    previous_location = str((before_order or {}).get("last_location") or "—") if isinstance(before_order, dict) else "—"
    updated_location = str(info.get("last_location") or after_row.get("last_location") or "—")
    previous_eta = str((before_order or {}).get("estimated_delivery") or "—") if isinstance(before_order, dict) else "—"
    updated_eta = str(info.get("estimated_delivery") or after_row.get("estimated_delivery") or "—")

    embed = discord_tracking_update_embed_from_row(
        after_row,
        previous_status=previous_status,
        updated_status=updated_status,
        previous_location=previous_location,
        updated_location=updated_location,
        previous_eta=previous_eta,
        updated_eta=updated_eta,
    )
    return send_discord_payload(webhook_url, [embed])


def should_notify_discord_for_status(settings: dict, status_name: str, is_new: bool) -> bool:
    s = str(status_name or "").lower()
    if is_new and setting_enabled(settings, "notify_new_order", True):
        return True
    if "on the way" in s or "out for delivery" in s or "ship" in s:
        return setting_enabled(settings, "notify_shipped", True)
    if "deliver" in s or s == "confirmed":
        return setting_enabled(settings, "notify_delivered", True)
    if "cancel" in s:
        return setting_enabled(settings, "notify_cancelled", True)
    return setting_enabled(settings, "notify_new_order", True)


def send_discord_notifications_for_changes(before_raw: dict, after_raw: dict, selected_sites: list[str] | None = None) -> int:
    """Send one Discord embed per new/status-changed order without repeating old events."""
    settings = load_settings_dict()
    webhook_url = str(settings.get("discord_webhook") or "").strip()
    if not webhook_url:
        return 0

    selected = {canonical_retailer(x) for x in (selected_sites or []) if str(x).strip()}
    try:
        before_rows = normalize_orders(before_raw or {}, load_deleted_orders())
        after_rows = normalize_orders(after_raw or {}, load_deleted_orders())
    except Exception:
        return 0

    before_by_key = {str(r.get("key") or ""): r for r in before_rows}
    sent_events = settings.get("discord_sent_events") or []
    if not isinstance(sent_events, list):
        sent_events = []
    sent_set = {str(x) for x in sent_events}

    embeds = []
    new_sent = []
    for row in after_rows:
        if selected and canonical_retailer(row.get("retailer")) not in selected:
            continue

        key = str(row.get("key") or "")
        old = before_by_key.get(key)
        is_new = old is None
        old_status = str((old or {}).get("raw_status") or (old or {}).get("status") or "").strip().lower()
        new_status = str(row.get("raw_status") or row.get("status") or "").strip().lower()
        old_tracking = str((old or {}).get("tracking") or "").strip()
        new_tracking = str(row.get("tracking") or "").strip()

        if not is_new and old_status == new_status and old_tracking == new_tracking:
            continue

        status_name, _ = discord_status_style(row)
        if not should_notify_discord_for_status(settings, status_name, is_new):
            continue

        event_key = discord_event_key_for_row(row)
        if event_key in sent_set:
            continue

        embeds.append(discord_order_embed_from_row(row))
        new_sent.append(event_key)

        if len(embeds) >= 10:
            ok, _ = send_discord_payload(webhook_url, embeds)
            if ok:
                sent_set.update(new_sent)
            embeds, new_sent = [], []

    total_sent = 0
    if embeds:
        ok, _ = send_discord_payload(webhook_url, embeds)
        if ok:
            total_sent += len(embeds)
            sent_set.update(new_sent)

    if sent_set != set(str(x) for x in sent_events):
        settings["discord_sent_events"] = list(sent_set)[-500:]
        save_settings_dict(settings)

    return total_sent


def load_sync_status() -> dict:
    data = load_json(SYNC_STATUS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_sync_status(state: str, message: str, *, phase: str = "", progress: int = 0,
                     selected_sites: list[str] | None = None, sync_days: int | None = None,
                     emails_checked: int | None = None, orders_found: int | None = None,
                     new_orders: int | None = None, updated_orders: int | None = None,
                     errors: list[str] | None = None,
                     started_at: str | None = None, finished_at: str | None = None) -> None:
    """Small live-ish sync status file shown on Dashboard while a background sync runs."""
    try:
        old = load_sync_status()
        payload = {
            "state": state,
            "phase": phase,
            "progress": max(0, min(100, int(progress or 0))),
            "message": message,
            "selected_sites": selected_sites if selected_sites is not None else old.get("selected_sites", []),
            "sync_days": sync_days if sync_days is not None else old.get("sync_days"),
            "emails_checked": int(old.get("emails_checked") or 0) if emails_checked is None else int(emails_checked or 0),
            "orders_found": int(old.get("orders_found") or 0) if orders_found is None else int(orders_found or 0),
            "new_orders": int(old.get("new_orders") or 0) if new_orders is None else int(new_orders or 0),
            "updated_orders": int(old.get("updated_orders") or 0) if updated_orders is None else int(updated_orders or 0),
            "errors": errors if errors is not None else old.get("errors", []),
            "started_at": started_at or old.get("started_at") or datetime.now().isoformat(timespec="seconds"),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        if finished_at:
            payload["finished_at"] = finished_at
        save_json(SYNC_STATUS_FILE, payload)
    except Exception:
        pass


def sync_status_is_running(status: dict) -> bool:
    return str(status.get("state") or "").lower() in {"starting", "running", "saving", "finishing"}


def sync_status_summary(status: dict) -> str:
    if not isinstance(status, dict) or not status:
        return "Starting sync..."
    msg = str(status.get("message") or "").strip()
    if msg:
        return msg
    state = str(status.get("state") or "").strip()
    return state or "Starting sync..."


def background_sync_worker(sync_days: int, selected_sites: list[str]) -> None:
    """Run IMAP sync in the Streamlit server process without locking the visible page."""
    before_sync_raw_for_discord = load_orders_raw()
    result_total = {"emails_checked": 0, "orders_found": 0, "new_orders": 0, "updated_orders": 0, "errors": []}
    started_at = datetime.now().isoformat(timespec="seconds")
    site_text = ", ".join(selected_sites) if selected_sites else "selected retailers"

    save_sync_status(
        "starting",
        f"Starting sync for {site_text}...",
        phase="Starting",
        progress=5,
        selected_sites=selected_sites,
        sync_days=sync_days,
        emails_checked=0,
        orders_found=0,
        new_orders=0,
        updated_orders=0,
        errors=[],
        started_at=started_at,
    )

    try:
        save_sync_status("running", "Loading connected IMAP accounts...", phase="Loading accounts", progress=10)
        accounts = load_accounts()

        if not selected_sites:
            result_total["errors"].append("Select at least one retailer before syncing.")
        elif not accounts:
            result_total["errors"].append("No IMAP accounts connected. Add an account first.")
        elif not order_bot or not hasattr(order_bot, "scan_account"):
            result_total["errors"].append("order_bot.py is missing scan_account().")
        else:
            for idx, acc in enumerate(accounts, start=1):
                email = str(acc.get("email") or "email account")
                save_sync_status(
                    "running",
                    f"Searching {email} for {site_text} orders...",
                    phase=f"Account {idx}/{len(accounts)}",
                    progress=25,
                    selected_sites=selected_sites,
                    sync_days=sync_days,
                    started_at=started_at,
                    **result_total,
                )

                try:
                    save_sync_status(
                        "running",
                        f"Scanning last {sync_days} day(s). Using fast targeted retailer search...",
                        phase="Scanning inbox",
                        progress=42,
                        selected_sites=selected_sites,
                        sync_days=sync_days,
                        started_at=started_at,
                        **result_total,
                    )

                    try:
                        res = order_bot.scan_account(acc, since_days=sync_days, notify=False, retailer_names=selected_sites)
                    except TypeError:
                        res = order_bot.scan_account(acc, since_days=sync_days, notify=False)

                    if isinstance(res, dict):
                        for key in ["emails_checked", "orders_found", "new_orders", "updated_orders"]:
                            try:
                                result_total[key] += int(res.get(key) or 0)
                            except Exception:
                                pass
                        errs = res.get("errors") or []
                        if isinstance(errs, list):
                            result_total["errors"].extend([str(e) for e in errs[:3]])

                    save_sync_status(
                        "running",
                        f"Parsed emails: {result_total['orders_found']} order(s) found, {result_total['new_orders']} new, {result_total['updated_orders']} updated.",
                        phase="Parsing results",
                        progress=65,
                        selected_sites=selected_sites,
                        sync_days=sync_days,
                        started_at=started_at,
                        **result_total,
                    )
                except Exception as e:
                    result_total["errors"].append(str(e))
                    save_sync_status(
                        "running",
                        f"Account scan had an error, saving anything found so far...",
                        phase="Scan warning",
                        progress=62,
                        selected_sites=selected_sites,
                        sync_days=sync_days,
                        started_at=started_at,
                        **result_total,
                    )

        save_sync_status(
            "saving",
            "Updating saved orders and applying permanent delete list...",
            phase="Saving orders",
            progress=75,
            selected_sites=selected_sites,
            sync_days=sync_days,
            started_at=started_at,
            **result_total,
        )

        # Move selected-site rows to the top and keep permanent deletes blocked.
        try:
            raw_after = load_orders_raw()
            deleted = load_deleted_orders()
            now_sync = datetime.now().isoformat(timespec="seconds")
            changed = False

            for key, order in list(raw_after.items()):
                if not isinstance(order, dict):
                    continue

                if is_deleted_order(str(key), order, deleted):
                    raw_after.pop(key, None)
                    changed = True
                    continue

                if selected_sites and canonical_retailer(order.get("retailer")) in selected_sites:
                    order["_last_synced_at"] = now_sync

                    # Keep known Crunchyroll order corrected after sync.
                    if canonical_retailer(order.get("retailer")) == "Crunchyroll":
                        order_no = str(order.get("order_number") or "").strip()
                        if order_no in CRUNCHYROLL_KNOWN_PRODUCTS:
                            cr = CRUNCHYROLL_KNOWN_PRODUCTS[order_no]
                            order["item_name"] = cr["name"]
                            order["image_url"] = cr["image_url"]
                            if not order.get("tracking_numbers"):
                                order["status"] = "🛍️ Order Confirmed"
                            if cr.get("total"):
                                order["total"] = cr["total"]
                            order["items"] = [{
                                "name": cr["name"],
                                "qty": order.get("quantity") or "1",
                                "price": None,
                                "amount": cr.get("total"),
                                "image_url": cr["image_url"],
                                "product_url": None,
                            }]
                    changed = True

            raw_after, split_changed = split_pokemon_center_multi_item_orders(raw_after)
            if split_changed:
                changed = True

            if "Pokémon Center" in selected_sites:
                save_sync_status(
                    "saving",
                    "Checking Pokémon Center item photos...",
                    phase="Product images",
                    progress=84,
                    selected_sites=selected_sites,
                    sync_days=sync_days,
                    started_at=started_at,
                    **result_total,
                )
                raw_after, pc_img_changed = refresh_pokemon_center_images_from_site(raw_after, max_updates=12)
                if pc_img_changed:
                    changed = True

            if changed:
                save_orders_raw(raw_after)

            # Discord webhook notifications for new/status-updated orders.
            try:
                sent_count = send_discord_notifications_for_changes(before_sync_raw_for_discord, raw_after, selected_sites)
                if sent_count:
                    save_sync_status(
                        "saving",
                        f"Sent {sent_count} Discord webhook notification(s).",
                        phase="Discord webhook",
                        progress=90,
                        selected_sites=selected_sites,
                        sync_days=sync_days,
                        started_at=started_at,
                        **result_total,
                    )
            except Exception as notify_error:
                result_total["errors"].append(f"Discord webhook: {notify_error}")

        except Exception as e:
            result_total["errors"].append(str(e))

        if result_total["errors"]:
            save_sync_status(
                "error",
                f"Sync finished with warning: {result_total['errors'][0]}",
                phase="Finished with warning",
                progress=100,
                selected_sites=selected_sites,
                sync_days=sync_days,
                started_at=started_at,
                finished_at=datetime.now().isoformat(timespec="seconds"),
                **result_total,
            )
        else:
            save_sync_status(
                "finished",
                f"Sync complete: {result_total['new_orders']} new, {result_total['updated_orders']} updated, {result_total['orders_found']} found.",
                phase="Complete",
                progress=100,
                selected_sites=selected_sites,
                sync_days=sync_days,
                started_at=started_at,
                finished_at=datetime.now().isoformat(timespec="seconds"),
                **result_total,
            )
    except Exception as e:
        result_total["errors"].append(str(e))
        save_sync_status(
            "error",
            f"Sync failed: {e}",
            phase="Failed",
            progress=100,
            selected_sites=selected_sites,
            sync_days=sync_days,
            started_at=started_at,
            finished_at=datetime.now().isoformat(timespec="seconds"),
            **result_total,
        )



def pc_line_id_from_item(item: dict, index: int) -> str:
    if isinstance(item, dict):
        sku = str(item.get("sku") or item.get("item_sku") or "").strip()
        if sku:
            return sku
        name = str(item.get("name") or item.get("item_name") or "").strip()
        if name:
            return f"line{index+1}-{safe_key(name)}"
    return f"line{index+1}"


def pc_item_line_total(item: dict) -> str | None:
    if not isinstance(item, dict):
        return None
    amount = item.get("amount") or item.get("total")
    if amount:
        return amount
    price = money_num(item.get("price"))
    if price is None:
        return None
    try:
        qty = int(float(str(item.get("qty") or item.get("quantity") or "1").strip() or "1"))
    except Exception:
        qty = 1
    return f"${price * max(qty, 1):.2f}"


def build_pokemon_line_order(parent_key: str, order: dict, item: dict, index: int, total_items: int) -> dict:
    line = dict(order)
    item = dict(item or {})
    line_id = pc_line_id_from_item(item, index)
    item_name_value = str(item.get("name") or item.get("item_name") or order.get("item_name") or "").strip()
    item_img = item.get("image_url") or order.get("image_url")
    item_url = item.get("product_url") or order.get("product_url")
    item_sku = item.get("sku") or item.get("item_sku")

    line["_parent_order_key"] = str(parent_key)
    line["_line_item_id"] = line_id
    line["line_item_id"] = line_id
    line["line_item_index"] = index + 1
    line["line_item_total"] = total_items
    line["item_name"] = item_name_value
    line["items"] = [item]
    line["quantity"] = item.get("qty") or item.get("quantity") or 1
    if item_sku:
        line["sku"] = item_sku
    if item_img:
        line["image_url"] = item_img
    if item_url:
        line["product_url"] = item_url
    line_total = pc_item_line_total(item)
    if line_total:
        line["total"] = line_total
    return line


def split_pokemon_center_multi_item_orders(raw: dict) -> tuple[dict, bool]:
    """Convert one Pokémon Center order with multiple items into one saved row per item."""
    if not isinstance(raw, dict):
        return raw, False

    changed = False
    out = dict(raw)

    for key, order in list(raw.items()):
        if not isinstance(order, dict):
            continue
        if canonical_retailer(order.get("retailer")) != "Pokémon Center":
            continue
        if order.get("_line_item_id") or order.get("line_item_id"):
            continue

        items = [it for it in (order.get("items") or []) if isinstance(it, dict) and str(it.get("name") or it.get("item_name") or "").strip()]
        if len(items) <= 1:
            continue

        order_no = str(order.get("order_number") or "").strip()
        if not order_no:
            continue

        for idx, item in enumerate(items):
            line = build_pokemon_line_order(str(key), order, item, idx, len(items))
            line_id = line.get("_line_item_id") or f"line{idx+1}"
            new_key = f"Pokémon Center|{order_no}|item:{line_id}"
            existing = out.get(new_key)
            if isinstance(existing, dict):
                # Keep newer status/tracking fields if already present, but keep item-specific product info.
                merged = dict(existing)
                for f in ["status", "date", "subject", "source_id", "address", "tracking_numbers", "fulfillment_ids", "_last_synced_at"]:
                    if order.get(f):
                        merged[f] = order.get(f)
                for f in ["item_name", "image_url", "product_url", "sku", "quantity", "items", "total", "_line_item_id", "line_item_id", "line_item_index", "line_item_total"]:
                    if line.get(f):
                        merged[f] = line.get(f)
                out[new_key] = merged
            else:
                out[new_key] = line
            changed = True

        out.pop(key, None)
        changed = True

    return out, changed




POKEMON_CENTER_MANUAL_IMAGES = {
    "10-10416-112": "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Pokemon-Center-Elite-Trainer-Box-Front.jpg",
    "10-10425-120": "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Booster-Box-Front.jpg",
}


def pokemon_center_manual_image_for_sku_local(sku: str | None, name: str | None = None) -> str | None:
    direct = POKEMON_CENTER_MANUAL_IMAGES.get(str(sku or "").strip())
    if direct:
        return direct
    low = str(name or "").lower()
    if "pitch black" in low and ("elite trainer" in low or "pokemon center" in low):
        return "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Pokemon-Center-Elite-Trainer-Box-Front.jpg"
    if "pitch black" in low and ("booster display" in low or "booster box" in low or "36 packs" in low):
        return "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Booster-Box-Front.jpg"
    return None


def is_pc_placeholder_image_url(url: str | None) -> bool:
    s = str(url or "").strip().lower()
    return (not s) or s.startswith("data:image/svg") or ("pkmn" in s and s.startswith("data:image/svg"))


def refresh_pokemon_center_images_from_site(raw: dict, max_updates: int = 12) -> tuple[dict, bool]:
    """Fast image update for Pokémon Center.

    Uses manual SKU image map first. Does not crawl thousands of URLs.
    If no manual image exists, it makes at most a tiny order_bot lookup.
    """
    if not isinstance(raw, dict):
        return raw, False

    changed = False
    updates = 0
    for key, order in list(raw.items()):
        if updates >= max_updates:
            break
        if not isinstance(order, dict):
            continue
        if canonical_retailer(order.get("retailer")) != "Pokémon Center":
            continue

        items = order.get("items") or []
        first_item = items[0] if items and isinstance(items[0], dict) else {}
        current_img = order.get("image_url")
        item_img = first_item.get("image_url") if isinstance(first_item, dict) else None

        if not is_pc_placeholder_image_url(current_img) and not is_pc_placeholder_image_url(item_img):
            continue

        sku = str(order.get("sku") or first_item.get("sku") or "").strip()
        name = str(order.get("item_name") or first_item.get("name") or "").strip()

        img = pokemon_center_manual_image_for_sku_local(sku, name)

        # Very quick fallback through order_bot, but no brute-force crawler in v46.
        if not img and order_bot and hasattr(order_bot, "fetch_pokemon_product_info"):
            try:
                info = order_bot.fetch_pokemon_product_info(item_name=name, skus=[sku] if sku else [], html_body="")
                img = info.get("image_url") if isinstance(info, dict) else None
            except Exception:
                img = None

        if img and not is_pc_placeholder_image_url(img):
            order["image_url"] = img
            if items and isinstance(items[0], dict):
                items[0]["image_url"] = img
                order["items"] = items
            changed = True
            updates += 1

    return raw, changed


# ---------- query actions ----------
raw_orders = load_orders_raw()
raw_orders, _pc_split_changed = split_pokemon_center_multi_item_orders(raw_orders)
raw_orders, _pc_image_changed = refresh_pokemon_center_images_from_site(raw_orders, max_updates=12)
if _pc_split_changed or _pc_image_changed:
    save_orders_raw(raw_orders)
deleted_orders = load_deleted_orders()
rows_all = normalize_orders(raw_orders, deleted_orders)

remove_key = qget("remove", "")
selected_remove = qgetall("sel")
action = qget("action", "")

SYNC_RETAILERS = ["Pokémon Center", "Target", "Walmart", "Best Buy", "Sam's Club", "Costco", "Amazon", "Nike", "Shopify", "Crunchyroll"]


# ---------- settings actions ----------
if action == "save_discord_webhook":
    settings = load_settings_dict()
    settings["discord_webhook"] = qget("discord_webhook", "").strip()
    save_settings_dict(settings)
    st.session_state["settings_notice"] = "Discord webhook saved"
    set_query(view="Settings")
    st.rerun()

if action == "send_test_webhook":
    settings = load_settings_dict()
    webhook_url = qget("discord_webhook", "").strip() or str(settings.get("discord_webhook") or "").strip()
    if not webhook_url:
        st.session_state["settings_error"] = "Add a Discord webhook first."
    else:
        if qget("discord_webhook", "").strip():
            settings["discord_webhook"] = webhook_url
            save_settings_dict(settings)
        ok, msg = send_discord_payload(webhook_url, [discord_order_embed_from_row(discord_sample_row(), test=True)])
        if ok:
            st.session_state["settings_notice"] = "Discord test sent"
        else:
            st.session_state["settings_error"] = msg
    set_query(view="Settings")
    st.rerun()

if action == "toggle_setting":
    toggle_key = qget("setting", "").strip()
    valid_toggles = {k for k, _, _, _ in DISCORD_TOGGLES}
    if toggle_key in valid_toggles:
        settings = load_settings_dict()
        settings[toggle_key] = not setting_enabled(settings, toggle_key, True)
        save_settings_dict(settings)
        st.session_state["settings_notice"] = "Notification setting updated"
    set_query(view="Settings")
    st.rerun()

if action == "test_api_connection":
    api_name = qget("api_name", "").strip().lower()
    token_value = qget("api_token", "").strip()
    valid_test_apis = {"ups", "usps", "fedex", "ontrac"}
    if api_name not in valid_test_apis:
        st.session_state["settings_error"] = "Test connection is only for UPS, USPS, FedEx, and OnTrac."
    else:
        settings = load_settings_dict()
        existing = api_token_value(settings, api_name)
        token_to_test = token_value or existing
        if not token_to_test:
            st.session_state["settings_error"] = f"Enter a {api_name.upper()} API key first."
        else:
            if token_value:
                settings[api_token_key(api_name)] = token_value
            ok, msg = test_tracking_api_connection(api_name, token_to_test)
            now = datetime.now().isoformat(timespec="seconds")
            settings[f"{api_name}_api_connected"] = bool(ok)
            settings[f"{api_name}_api_tested_at"] = now
            settings[f"{api_name}_api_last_test_message"] = msg
            if ok:
                settings[f"{api_name}_api_connected_at"] = settings.get(f"{api_name}_api_connected_at") or now
                settings[api_last_used_key(api_name)] = now
                st.session_state["settings_notice"] = msg
            else:
                st.session_state["settings_error"] = msg
            save_settings_dict(settings)
    set_query(view="Settings")
    st.rerun()

if action == "save_api_key":
    api_name = qget("api_name", "").strip().lower()
    token_value = qget("api_token", "").strip()
    valid_apis = {k for k, _, _, _ in API_PROVIDERS}
    if api_name not in valid_apis:
        st.session_state["settings_error"] = "Unknown API."
    else:
        settings = load_settings_dict()
        existing = api_token_value(settings, api_name)
        if not token_value and not existing:
            st.session_state["settings_error"] = f"Enter a {api_name.upper()} API key first."
        else:
            if token_value:
                settings[api_token_key(api_name)] = token_value
            # For carrier APIs, saved does not mean verified. Use Test Connection.
            settings[f"{api_name}_api_connected"] = bool(settings.get(f"{api_name}_api_connected") is True and api_token_value(settings, api_name))
            st.session_state["settings_notice"] = f"{api_name.upper()} API saved. Click Test Connection to verify."
            save_settings_dict(settings)
    set_query(view="Settings")
    st.rerun()

if action == "add_imap_account":
    email_value = qget("imap_email", "").strip()
    server_value = qget("imap_server", "imap.gmail.com").strip() or "imap.gmail.com"
    port_raw = qget("imap_port", "993").strip() or "993"
    password_value = qget("imap_password", "").strip()
    try:
        port_value = int(port_raw)
    except Exception:
        port_value = 993

    if not email_value or not password_value:
        st.session_state["accounts_error"] = "Email and app password are required."
    else:
        accounts = load_json(ACCOUNTS_FILE, [])
        if not isinstance(accounts, list):
            accounts = []
        existing = next((a for a in accounts if str(a.get("email") or "").lower() == email_value.lower()), None)
        account_payload = {
            "id": email_value,
            "email": email_value,
            "server": server_value,
            "port": port_value,
            "app_password": password_value,
            "provider": "IMAP",
            "connected": True,
            "last_sync": existing.get("last_sync", "") if isinstance(existing, dict) else "",
            "last_sync_days": existing.get("last_sync_days", 7) if isinstance(existing, dict) else 7,
        }
        if existing is not None:
            existing.update(account_payload)
        else:
            accounts.append(account_payload)
        save_json(ACCOUNTS_FILE, accounts)
        st.session_state["accounts_notice"] = f"Added IMAP account {email_value}"
    set_query(view="Accounts")
    st.rerun()

if action == "edit_imap_account":
    account_id = qget("account_id", "").strip()
    email_value = qget("imap_email", "").strip()
    server_value = qget("imap_server", "imap.gmail.com").strip() or "imap.gmail.com"
    port_raw = qget("imap_port", "993").strip() or "993"
    password_value = qget("imap_password", "").strip()
    try:
        port_value = int(port_raw)
    except Exception:
        port_value = 993

    accounts = load_json(ACCOUNTS_FILE, [])
    if not isinstance(accounts, list):
        accounts = []

    existing = next((a for a in accounts if str(a.get("id") or a.get("email") or "") == account_id), None)
    if existing is None and email_value:
        existing = next((a for a in accounts if str(a.get("email") or "").lower() == email_value.lower()), None)

    if existing is None:
        st.session_state["accounts_error"] = "Account not found."
    elif not email_value:
        st.session_state["accounts_error"] = "Email is required."
    else:
        old_password = str(existing.get("app_password") or existing.get("password") or "")
        existing.update({
            "id": email_value,
            "email": email_value,
            "server": server_value,
            "port": port_value,
            "provider": "IMAP",
            "connected": True,
            "app_password": password_value or old_password,
        })
        save_json(ACCOUNTS_FILE, accounts)
        st.session_state["accounts_notice"] = "IMAP settings updated"
    set_query(view="Accounts")
    st.rerun()

if action == "remove_account":
    account_id = qget("account_id", "").strip()
    accounts = load_json(ACCOUNTS_FILE, [])
    if isinstance(accounts, list):
        before = len(accounts)
        accounts = [a for a in accounts if str(a.get("id") or a.get("email") or "") != account_id]
        save_json(ACCOUNTS_FILE, accounts)
        st.session_state["accounts_notice"] = "Account removed" if len(accounts) < before else "Account not found"
    set_query(view="Accounts")
    st.rerun()


if action == "run_custom_sync" and qget("silent_sync", "") == "1":
    try:
        sync_days = int(qget("sync_days", "7") or "7")
    except Exception:
        sync_days = 7
    sync_days = sync_days if sync_days in {1, 7, 30} else 7
    selected_sites_raw = [s for s in qgetall("site") if str(s).strip()]
    selected_sites = [s for s in selected_sites_raw if s in SYNC_RETAILERS]

    if selected_sites and order_bot and hasattr(order_bot, "scan_account"):
        threading.Thread(
            target=background_sync_worker,
            args=(sync_days, selected_sites),
            daemon=True,
        ).start()
        st.write("SYNC_STARTED")
    else:
        st.write("SYNC_NOT_STARTED")
    st.stop()


if action == "run_custom_sync" and qget("silent_sync", "") != "1":
    try:
        sync_days = int(qget("sync_days", "7") or "7")
    except Exception:
        sync_days = 7
    sync_days = sync_days if sync_days in {1, 7, 30} else 7

    selected_sites_raw = [s for s in qgetall("site") if str(s).strip()]
    selected_sites = [s for s in selected_sites_raw if s in SYNC_RETAILERS]

    if not selected_sites:
        st.session_state["accounts_error"] = "Select at least one retailer before syncing."
        set_query(view="Accounts")
        st.rerun()
    elif not load_accounts():
        st.session_state["accounts_error"] = "No IMAP accounts connected. Add an account first."
        set_query(view="Accounts")
        st.rerun()
    elif not order_bot or not hasattr(order_bot, "scan_account"):
        st.session_state["accounts_error"] = "order_bot.py is missing scan_account()."
        set_query(view="Accounts")
        st.rerun()
    else:
        # Start sync in background so the visible Streamlit page does NOT sit blank.
        try:
            site_text = "all sites" if len(selected_sites) == len(SYNC_RETAILERS) else ", ".join(selected_sites)
            save_sync_status(
                "starting",
                f"Starting sync for {site_text}...",
                phase="Starting",
                progress=3,
                selected_sites=selected_sites,
                sync_days=sync_days,
                emails_checked=0,
                orders_found=0,
                new_orders=0,
                updated_orders=0,
                errors=[],
                started_at=datetime.now().isoformat(timespec="seconds"),
            )
            threading.Thread(
                target=background_sync_worker,
                args=(sync_days, selected_sites),
                daemon=True,
            ).start()
            st.session_state["accounts_notice"] = f"Sync started for {site_text}."
        except Exception as e:
            st.session_state["accounts_error"] = f"Sync could not start: {e}"
            set_query(view="Accounts")
            st.rerun()

    # Stay on Accounts while syncing so the sync status only appears there.
    set_query(view="Accounts", sync_started="1")
    st.rerun()



if action == "import_order":
    product_name = qget("import_product_name", "").strip()
    order_number = qget("import_order_number", "").strip()
    carrier_value = qget("import_carrier", "Auto-detect").strip() or "Auto-detect"
    tracking_number = qget("import_tracking", "").strip().replace(" ", "")
    address_value = qget("import_address", "").strip()
    source_view = qget("source_view", qget("view", "Orders")) or "Orders"
    silent_import = qget("silent_import", "") == "1"
    import_saved = False
    if source_view not in {"Orders", "Tracking", "Dashboard"}:
        source_view = "Orders"

    if not product_name or not order_number:
        st.session_state["tracking_error"] = "Product Name and Order Number are required."
    else:
        if tracking_number:
            if carrier_value in {"", "Auto-detect", "Auto detect"}:
                carrier_value = detect_carrier(tracking_number) or "Other"
            carrier_value = safe_carrier(carrier_value)
            tracking_payload = [{"number": tracking_number, "carrier": carrier_value}]
            imported_status = "📬 Shipped"
        else:
            carrier_value = ""
            tracking_payload = []
            imported_status = "Confirmed Order"

        now_iso = datetime.now().isoformat(timespec="seconds")
        manual_key_base = "manual_" + safe_key("|".join([product_name, order_number, tracking_number, now_iso]))
        manual_key = manual_key_base
        i = 2
        while manual_key in raw_orders:
            manual_key = f"{manual_key_base}_{i}"
            i += 1

        raw_orders[manual_key] = {
            "retailer": "Manual Import",
            "emoji": "📦",
            "item_name": product_name,
            "title": product_name,
            "order_number": order_number,
            "date": datetime.now().strftime("%b %d, %Y"),
            "status": imported_status,
            "address": address_value,
            "tracking_numbers": tracking_payload,
            "items": [{"name": product_name, "quantity": 1, "image_url": ""}],
            "quantity": 1,
            "source": "Manual Import",
            "_source": "manual_import",
            "_last_synced_at": now_iso,
        }
        save_orders_raw(raw_orders)
        st.session_state["tracking_notice"] = "Imported order added"
        import_saved = True

    if silent_import:
        components.html(f"""
        <script>
        (function(){{
          const payload = {{
            type: 'wrath_import_order_done',
            saved: {str(import_saved).lower()},
            message: {json.dumps("Imported order added" if import_saved else "Import failed")},
            sourceView: {json.dumps(source_view)}
          }};
          [window.parent, window.parent && window.parent.parent, window.top].forEach(function(w){{
            try{{ if(w) w.postMessage(payload, '*'); }}catch(e){{}}
          }});
        }})();
        </script>
        """, height=0)
        st.stop()

    set_query(view=source_view, q=qget("q", ""), status=qget("status", "all"), retailer=qget("retailer", "All Retailers"))
    st.rerun()


if action == "save_tracking":
    edit_key = qget("edit_key", "") or qget("edit", "")
    tracking_number = qget("tracking_number", "").strip().replace(" ", "")
    chosen_carrier = qget("tracking_carrier", "Auto-detect").strip()
    title_value = qget("tracking_title", "").strip()
    row_updates = []
    saved_ok = False

    if edit_key in raw_orders:
        order = raw_orders[edit_key]
        if tracking_number:
            carrier = detect_carrier(tracking_number) if chosen_carrier in {"", "Auto-detect", "Auto detect"} else chosen_carrier
            carrier = safe_carrier(carrier)
            order["tracking_numbers"] = [{"number": tracking_number, "carrier": carrier}]
            if status_key(order.get("status")) in {"confirmed", "processing"}:
                order["status"] = "📬 Shipped"
        else:
            carrier = ""
            order["tracking_numbers"] = []
            order["status"] = "Confirmed Order"
            for _clear_key in ["last_location", "location", "estimated_delivery", "est_delivery", "last_tracking_update", "tracking_details"]:
                order[_clear_key] = ""

        if title_value:
            order["item_name"] = title_value

        raw_orders[edit_key] = order
        save_orders_raw(raw_orders)
        st.session_state["tracking_notice"] = "Tracking updated"
        saved_ok = True

        track_masked = order_tracking_mask(tracking_number) if tracking_number else "—"
        copy_btn = ""
        if tracking_number:
            copy_btn = f'<button type="button" class="copybtn" title="Copy tracking number" onclick="navigator.clipboard.writeText(&quot;{escape(tracking_number, quote=True)}&quot;);this.textContent=&quot;✓&quot;;setTimeout(()=>this.textContent=&quot;⧉&quot;,900)">⧉</button>'

        order_info = {
            "carrier": carrier if tracking_number else "",
            "tracking_status": order.get("status") or ("📬 Shipped" if tracking_number else "Confirmed Order"),
            "last_location": order.get("last_location") or order.get("location") or "—",
            "estimated_delivery": order.get("estimated_delivery") or order.get("est_delivery") or "—",
        }
        payload = tracking_row_update_payload(edit_key, order_info, has_tracking=bool(tracking_number))
        payload["tracking_html"] = f'<span class="orders-track">{escape(track_masked)}{copy_btn}</span>' if qget("view", "Orders") != "Tracking" else f'<span class="tracking-number">{escape(track_masked)}</span>'
        payload["search_text"] = " ".join([
            str(order.get("item_name") or order.get("title") or ""),
            str(order.get("order_number") or ""),
            tracking_number,
            str(carrier or ""),
            str(order.get("status") or ""),
            str(order.get("retailer") or ""),
            str(order.get("address") or ""),
        ]).lower()

        view_for_actions = qget("view", "Orders") or "Orders"
        if tracking_number:
            refresh_href = f'?view={quote(view_for_actions)}&action=update_tracking&silent_tracking=1&track_key={quote(str(edit_key))}&q={quote(qget("q", ""))}&status={quote(qget("status", ""))}&retailer={quote(qget("retailer", ""))}'
            open_href = tracking_url(tracking_number, carrier)
            if view_for_actions == "Tracking":
                edit_href = f"#tracking-edit-{safe_key(edit_key)}"
                trash_href = f'?view=Tracking&remove={quote(str(edit_key))}&q={quote(qget("q", ""))}&retailer={quote(qget("retailer", ""))}'
                payload["actions_html"] = f'<div class="tracking-actions"><a class="tracking-action tracking-edit" href="{edit_href}" target="_self" title="Edit tracking">✎</a><a class="tracking-action tracking-refresh" data-silent-tracking="1" target="trackingSilentFrame" href="{refresh_href}" title="Update this row only">↻</a><a class="tracking-action tracking-open" target="_blank" href="{escape(open_href, quote=True)}" title="Open carrier tracking">↗</a><a class="tracking-action tracking-trash order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self" title="Remove order">🗑</a></div>'
            else:
                edit_href = f"#edit-{safe_key(edit_key)}"
                trash_href = f'?view=Orders&remove={quote(str(edit_key))}&q={quote(qget("q", ""))}&status={quote(qget("status", ""))}&retailer={quote(qget("retailer", ""))}'
                payload["actions_html"] = f'<div class="order-row-actions"><a class="order-edit" href="{edit_href}" target="_self">✎</a><a class="order-refresh" data-silent-tracking="1" target="trackingSilentFrame" href="{refresh_href}" title="Update this row only">↻</a><a class="order-open" target="_blank" href="{escape(open_href, quote=True)}" title="Open carrier tracking">↗</a><a class="order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self">🗑</a></div>'
        else:
            view_for_actions = qget("view", "Orders") or "Orders"
            if view_for_actions == "Tracking":
                edit_href = f"#tracking-edit-{safe_key(edit_key)}"
                trash_href = f'?view=Tracking&remove={quote(str(edit_key))}&q={quote(qget("q", ""))}&retailer={quote(qget("retailer", ""))}'
                payload["actions_html"] = f'<div class="tracking-actions"><a class="tracking-action tracking-edit" href="{edit_href}" target="_self" title="Edit tracking">✎</a><span class="tracking-action tracking-refresh disabled">↻</span><span class="tracking-action tracking-open disabled">↗</span><a class="tracking-action tracking-trash order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self" title="Remove order">🗑</a></div>'
            else:
                edit_href = f"#edit-{safe_key(edit_key)}"
                trash_href = f'?view=Orders&remove={quote(str(edit_key))}&q={quote(qget("q", ""))}&status={quote(qget("status", ""))}&retailer={quote(qget("retailer", ""))}'
                payload["actions_html"] = f'<div class="order-row-actions"><a class="order-edit" href="{edit_href}" target="_self">✎</a><span class="order-refresh disabled">↻</span><span class="order-open disabled">↗</span><a class="order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self">🗑</a></div>'

        row_updates.append(payload)

    if qget("silent_tracking", "") == "1":
        finish_silent_tracking_update(
            message="Tracking saved" if saved_ok else "Tracking could not be saved.",
            error="" if saved_ok else "Order not found.",
            row_updates=row_updates,
        )

    set_query(view=qget("view", "Orders"), q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""))
    st.rerun()

if action == "update_tracking":
    track_key = qget("track_key", "")
    before_order = dict(raw_orders.get(track_key) or {}) if isinstance(raw_orders.get(track_key), dict) else {}
    try:
        info = apply_carrier_tracking_update(raw_orders, track_key)
        save_orders_raw(raw_orders)

        # Manual tracking update webhook: show current/previous status and updated status.
        webhook_ok, webhook_msg = send_discord_tracking_update_webhook(before_order, raw_orders, track_key, info)

        status_msg = info.get("tracking_status", "updated")
        eta_msg = info.get("estimated_delivery", "—")
        loc_msg = info.get("last_location", "—")
        message = f"Tracking updated: {status_msg} • ETA {eta_msg} • {loc_msg}"
        if webhook_ok:
            message += " • Discord sent"
        elif webhook_msg != "No Discord webhook configured.":
            message += f" • Discord failed: {webhook_msg}"
        st.session_state["tracking_notice"] = message
        finish_silent_tracking_update(message=message, row_updates=[tracking_row_update_payload(track_key, info)])
    except Exception as e:
        err_text = str(e)
        if len(err_text) > 160:
            err_text = err_text[:157] + "..."
        st.session_state["tracking_error"] = err_text
        finish_silent_tracking_update(error=err_text)
    set_query(view=qget("view", "Orders"), q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""))
    st.rerun()

if action == "refresh_tracking":
    updated = 0
    failed = 0
    last_error = ""
    row_updates = []
    tracking_cache: dict[tuple[str, str], dict] = {}

    for key in list(raw_orders.keys()):
        try:
            if not isinstance(raw_orders.get(key), dict):
                continue
            tracking_list = norm_tracking(raw_orders[key].get("tracking_numbers"))
            if not tracking_list:
                continue

            number = str(tracking_list[0].get("number") or "").strip().replace(" ", "")
            carrier = str(tracking_list[0].get("carrier") or raw_orders[key].get("carrier") or detect_carrier(number) or "").strip()
            cache_key = (number, carrier.lower())

            before_order = dict(raw_orders.get(key) or {}) if isinstance(raw_orders.get(key), dict) else {}
            if cache_key in tracking_cache:
                info = apply_carrier_tracking_update(raw_orders, key, cached_info=tracking_cache[cache_key])
            else:
                info = apply_carrier_tracking_update(raw_orders, key)
                tracking_cache[cache_key] = dict(info)

            row_updates.append(tracking_row_update_payload(key, info))
            try:
                send_discord_tracking_update_webhook(before_order, raw_orders, key, info)
            except Exception:
                pass
            updated += 1
        except Exception as e:
            failed += 1
            last_error = str(e)
            if len(last_error) > 160:
                last_error = last_error[:157] + "..."

    if updated:
        save_orders_raw(raw_orders)
    if failed and not updated:
        msg = last_error or f"{failed} tracking updates failed"
        st.session_state["tracking_error"] = msg
        finish_silent_tracking_update(error=msg, row_updates=row_updates)
    elif failed:
        msg = f"Updated {updated} row(s), {failed} failed"
        st.session_state["tracking_notice"] = msg
        finish_silent_tracking_update(message=msg, row_updates=row_updates)
    else:
        msg = f"Updated {updated} row(s)"
        st.session_state["tracking_notice"] = msg
        finish_silent_tracking_update(message=msg, row_updates=row_updates)
    set_query(view=qget("view", "Orders"), q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""))
    st.rerun()

if remove_key:
    deleted_orders = load_deleted_orders()
    deleted_count = delete_matching_orders(remove_key, raw_orders, deleted_orders)
    if deleted_count:
        save_orders_raw(raw_orders)
        save_deleted_orders(deleted_orders)
    if qget("silent_delete", "") == "1":
        st.write("OK")
        st.stop()
    st.session_state["deleted_notice"] = deleted_count
    set_query(view=qget("view", "Dashboard"), page=qget("page", "1"), q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""), carrier=qget("carrier", ""), range=qget("range", ""), date_from=qget("date_from", ""), date_to=qget("date_to", ""))
    st.rerun()

if action == "remove_selected" and selected_remove:
    deleted_count = 0
    deleted_orders = load_deleted_orders()
    for key in selected_remove:
        deleted_count += delete_matching_orders(key, raw_orders, deleted_orders)
    save_orders_raw(raw_orders)
    save_deleted_orders(deleted_orders)
    if qget("silent_delete", "") == "1":
        st.write("OK")
        st.stop()
    st.session_state["deleted_notice"] = deleted_count
    set_query(view=qget("view", "Dashboard"), page=qget("page", "1"), q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""), carrier=qget("carrier", ""), range=qget("range", ""), date_from=qget("date_from", ""), date_to=qget("date_to", ""))
    st.rerun()

if action == "clear":
    set_query(view=qget("view", "Dashboard"))
    st.rerun()

if action == "refresh":
    if order_bot and hasattr(order_bot, "scan_account"):
        for acc in load_accounts():
            try:
                order_bot.scan_account(acc, since_days=7, notify=False)
            except Exception as e:
                st.toast(f"Refresh error: {e}")
    # If refresh re-imports emails for orders you deleted, hide them again.
    deleted_orders = load_deleted_orders()
    if deleted_orders:
        refreshed = load_orders_raw()
        changed = False
        for key, order in list(refreshed.items()):
            if isinstance(order, dict):
                order_number = str(order.get("order_number") or order.get("order_id") or order.get("id") or "").strip()
                title = str(order.get("item_name") or order.get("title") or order.get("subject") or "").strip()
                date = str(order.get("date") or "").strip()
                fp = safe_key(title + "|" + date) if title and date else ""
                if str(key) in deleted_orders or order_number in deleted_orders or fp in deleted_orders or order.get("_deleted") is True:
                    refreshed.pop(key, None)
                    changed = True
        if changed:
            save_orders_raw(refreshed)
    set_query(view=qget("view", "Dashboard"), page="1", q=qget("q", ""), status=qget("status", ""), retailer=qget("retailer", ""), carrier=qget("carrier", ""), range=qget("range", ""), notify="1")
    st.rerun()

# ---------- css ----------
st.markdown(r'''
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@500;600;700;800&display=swap');
:root{--bg:#020916;--panel:#071220;--line:#142a43;--text:#f6fbff;--muted:#95a6bd;--blue:#0b86ff;--red:#a11f29;}
html,body,[data-testid="stAppViewContainer"]{background:radial-gradient(circle at top left,#06162b 0,#020916 34%,#020916 100%)!important;color:var(--text)!important;font-family:Inter,system-ui,sans-serif!important;}
[data-testid="stSidebar"],[data-testid="stHeader"],footer{display:none!important}.block-container{padding:0 18px 8px 292px!important;max-width:100%!important}*{box-sizing:border-box}.stDownloadButton{display:none!important}
.fixed-side{position:fixed;z-index:50;left:16px;top:12px;bottom:12px;width:254px;background:linear-gradient(180deg,#071321,#03101c);border:1px solid #18304c;border-radius:14px;padding:34px 14px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.018),0 12px 42px rgba(0,0,0,.24)}
.brand{display:flex;align-items:center;gap:15px;margin:16px 18px 38px;font-size:20px;font-weight:800;color:#fff}.brand .bot{width:38px;height:38px;display:grid;place-items:center;border-radius:13px;background:linear-gradient(180deg,#1d64ff,#805aff);box-shadow:0 0 24px rgba(56,130,255,.65);font-size:22px}.fixed-side a,.fixed-side a:visited,.fixed-side a:hover,.fixed-side a:active,.fixed-side a *{text-decoration:none!important}.nav-item{height:59px;display:flex;align-items:center;gap:15px;padding:0 20px;margin:7px 0;border-radius:12px;color:#eef6ff!important;text-decoration:none!important;font-weight:700;font-size:16px}.nav-item span{color:#eef6ff!important;text-decoration:none!important}.nav-item .ico{font-size:20px;width:25px;text-align:center;color:#eef6ff!important}.nav-item.active{background:linear-gradient(90deg,#0c4f96,#082f63);border:1px solid #0e447c;box-shadow:0 11px 25px rgba(0,104,255,.18)}.nav-item.active .ico{color:#1fb0ff!important}.nav-item:not(.active):hover{background:#091a2c}.team{position:absolute;left:14px;right:14px;bottom:22px;height:74px;border:1px solid #142b45;border-radius:12px;display:flex;align-items:center;gap:12px;padding:0 13px;background:#071423}.team-b{width:36px;height:36px;border-radius:50%;display:grid;place-items:center;background:#155cf2;font-weight:800}.team-t{line-height:1.25}.team-t b{font-size:14px}.team-t span{font-size:12px;color:#8ea4be}.shell{position:relative;max-width:1668px;margin:0 auto;border:1px solid #17314e;border-radius:14px;padding:24px 38px 14px;background:rgba(4,13,24,.55);min-height:calc(100vh - 24px)}
.top{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px}.title{display:flex;align-items:center;gap:18px}.title h1{font-size:29px;margin:0;font-weight:800}.title p{display:none}.top-actions{display:flex;gap:10px;align-items:center;margin-top:0}.bell{position:relative;height:46px;width:58px;border:1px solid #152d49;border-radius:10px;display:grid;place-items:center;background:#061321;color:#ffb000;font-size:20px;box-shadow:0 0 0 1px rgba(255,255,255,.015)}.bell svg{width:21px;height:21px;stroke:#ffb000;stroke-width:2;fill:none;stroke-linecap:round;stroke-linejoin:round}.bell:after{content:'';display:none;position:absolute;right:9px;top:8px;width:8px;height:8px;background:#ffb000;border-radius:50%;box-shadow:0 0 7px rgba(255,176,0,.5)}.bell.has-dot:after{display:block}.datebox{height:42px;width:282px;border:1px solid #152d49;border-radius:10px;background:#061321;display:flex;align-items:center;gap:10px;padding:0 13px;color:#d8e3f2;font-weight:600;font-size:12.5px;box-shadow:0 0 0 1px rgba(255,255,255,.015);white-space:nowrap}.datebox .cal{width:18px;height:18px;color:#d8e3f2;display:grid;place-items:center;flex:0 0 18px}.datebox .cal svg{width:18px;height:18px;stroke:#d8e3f2;stroke-width:2;fill:none;stroke-linecap:round;stroke-linejoin:round}.datebox .chev{margin-left:auto;color:#b6c5d9;font-size:13px}.stats{display:grid;grid-template-columns:repeat(7,1fr);gap:14px;margin-top:14px}.card{height:110px;border:1px solid #17314e;border-radius:13px;background:linear-gradient(180deg,#071625,#05101d);padding:14px 16px 12px;display:flex;flex-direction:column;justify-content:space-between;overflow:hidden}.card-top{display:flex;align-items:flex-start;gap:12px}.card .ic{width:40px;height:40px;border-radius:13px;display:grid;place-items:center;font-size:22px;line-height:1;flex:0 0 40px}.card .num{font-size:24px;line-height:1;font-weight:700;letter-spacing:0}.card .label{font-size:14px;color:#eef6ff;font-weight:700;line-height:1.1}.card .pct{display:inline-flex;margin-top:6px;font-size:11px;border-radius:8px;padding:5px 8px;font-weight:800;background:#06294c;color:#4bb2ff}.blue{background:#062b52;color:#22a7ff}.red{background:#321625;color:#ff5468}.orange{background:#39230d;color:#ff9d26}.green{background:#07351e;color:#38e281}.orders-panel{border:1px solid #17314e;border-radius:14px;background:rgba(5,16,29,.92);margin-top:12px;padding:16px 18px 14px}.deleted-toast{height:38px;min-width:220px;border:1px solid #14532d;border-radius:10px;background:#082416;color:#4ade80;display:inline-flex;align-items:center;padding:0 14px;font-weight:800;font-size:14px;box-shadow:0 12px 30px rgba(0,0,0,.28);animation:fadeDelete 4.2s ease forwards;pointer-events:none;white-space:nowrap}@keyframes fadeDelete{0%,65%{opacity:1;transform:translateY(0)}100%{opacity:0;transform:translateY(-8px);visibility:hidden}}.orders-title{display:none}.control-row{display:grid;grid-template-columns: 2.05fr 1.3fr 1.15fr .66fr .64fr .88fr .86fr 1.18fr;gap:14px;margin-bottom:18px}.ctrl,.ctrl-btn,.csv-link{height:46px;border:1px solid #17395b;border-radius:9px;background:#071524;color:#f3f8ff;padding:0 14px;font-weight:700;font-size:13px;display:flex;align-items:center;justify-content:center;text-decoration:none;white-space:nowrap}.csv-link{background:#f6fbff!important;color:#087de8!important;border-color:#5aaeff!important;box-shadow:inset 0 0 0 1px rgba(255,255,255,.35)}.csv-link:hover{background:#ffffff!important;color:#006fd6!important;filter:brightness(1)!important}.clear-x{font-size:17px;line-height:1;font-weight:500;margin-right:7px;display:inline-block;transform:translateY(-1px)}.ctrl{display:block}.ctrl::placeholder{color:#7d90aa}.ctrl-btn{cursor:pointer}.bluebtn{background:#0f5ded!important;border-color:#126efc!important}.redbtn{background:#a31f29!important;border-color:#c6333d!important}.csv-link:hover,.ctrl-btn:hover{filter:brightness(1.12)}
.table-wrap{border:1px solid #102842;border-radius:10px;overflow:hidden;background:#03101d}.orders-table{width:100%;border-collapse:collapse;table-layout:fixed}.orders-table th{height:42px;background:#0a1a2c;color:#dbe7f7;font-size:13px;text-align:left;font-weight:700}.orders-table td{height:62px;border-top:1px solid #10263f;color:#f5f9ff;font-size:13px;vertical-align:middle}.pgrow{display:none}.filler-row td{height:62px;color:transparent!important}.page-anchor{position:absolute;left:-9999px;top:auto}.delete-row{display:none!important}.orders-table tr:has(.delete-row:checked){display:none!important}.orders-table th:first-child,.orders-table td:first-child{padding-left:12px}.orders-table th:last-child,.orders-table td:last-child{padding-right:12px}.check{appearance:none;-webkit-appearance:none;width:17px;height:17px;border:1.5px solid #9eadc1;border-radius:4px;background:#071320;display:inline-grid;place-content:center;vertical-align:middle}.check:checked{background:#0b7fff;border-color:#0b7fff}.check:checked:after{content:'✓';font-size:12px;color:#fff;font-weight:900;line-height:1}.ord-flex{display:flex;align-items:center;gap:12px;min-width:0}.thumb{width:42px;height:42px;border-radius:8px;border:1px solid #36516e;object-fit:cover;background:#0d1c2d;display:grid;place-items:center}.thumb-f{font-size:19px}.prod{font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:310px}.sub{font-size:11px;color:#93a6bf;margin-top:5px}.retail-pill{display:inline-flex;align-items:center;gap:7px;height:31px;padding:0 12px;border-radius:17px;background:#0d1b2b;font-weight:700;white-space:nowrap}.date-main{font-weight:700}.date-sub{color:#92a6c0;font-size:11px;margin-top:4px}.status{display:inline-flex;align-items:center;gap:7px;height:31px;padding:0 13px;border-radius:7px;font-weight:800;font-size:12px;white-space:nowrap}.status:before{content:'●';font-size:13px}.s-confirmed{background:#1d1239;color:#d0adff}.s-shipped{background:#3a210e;color:#ff8a1a}.s-in_transit{background:#3d2713;color:#ffb15e}.s-delivered{background:#10351e;color:#4ade80}.s-cancelled{background:#35151b;color:#ff6666}.s-processing{background:#102c40;color:#38bdf8}.track,.track:visited,.track:hover,.track:active{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-width:150px;height:34px;border:1px solid #0b89eb;border-radius:9px;background:#062344;color:#f4f8ff!important;text-decoration:none!important;font-weight:700;font-size:12px}.track *{color:#f4f8ff!important;text-decoration:none!important}.track .arrow{font-size:15px;line-height:1;color:#f4f8ff!important}.remove{height:38px;min-width:78px;padding:0 16px;border:1px solid #db2637;border-radius:7px;background:#07121f;color:#ff4b5d;font-weight:800;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;text-decoration:none!important}.bottom{height:64px;display:grid;grid-template-columns:1fr auto 1fr;align-items:center;color:#c6d2e3}.showing{font-size:14px}.pager{display:flex;gap:8px;align-items:center;justify-content:center;grid-column:2}.page-btn,.page-num{height:38px;min-width:42px;border:1px solid #132a43;border-radius:10px;background:#061320;color:#f4f8ff!important;font-weight:800;text-decoration:none!important;display:flex;align-items:center;justify-content:center;padding:0 12px;font-size:14px;line-height:1}.page-num.active{background:#0f5ded;border-color:#126efc;box-shadow:0 0 18px rgba(15,93,237,.22)}.empty-row{text-align:center;color:#8fa2ba!important;height:360px!important}.sort{font-size:10px;color:#c1ccdb;margin-left:6px}@media(max-width:1250px){.stats{grid-template-columns:repeat(4,1fr)}.control-row{grid-template-columns:1fr 1fr}.shell{padding-left:22px;padding-right:22px}.block-container{padding-left:286px!important}}@media(max-height:950px){.card{height:102px;padding:12px 14px}.card .ic{width:36px;height:36px;font-size:22px}.card .num{font-size:26px}.orders-table td{height:58px}.shell{padding-top:4px}.stats{margin-top:6px}.orders-panel{padding:14px}.control-row{margin-bottom:14px}.empty-row{height:330px!important}}

/* Force remove buttons to stay red */
.remove,
.remove:visited,
.remove:hover,
.remove:active,
button.remove,
a.remove {
  color:#ff4b5d!important;
  border-color:#db2637!important;
  background:#07121f!important;
  text-decoration:none!important;
}
.remove * {
  color:#ff4b5d!important;
  text-decoration:none!important;
}

.orders-hidden{display:none!important}
.app-view{display:none}

/* Make inactive Orders icon stay white when Dashboard is active */
.nav-item:not(.active) .ico{color:#eef6ff!important}
.nav-item:not(.active) .ico svg{color:#eef6ff!important}
body:has(#dashboardView:target) .nav-orders .ico,
body:has(#dashboardView:target) .nav-orders .ico svg{color:#eef6ff!important}


.page-btn,.page-num{cursor:pointer;user-select:none}


/* current-view-dashboard-icon-fix */
.nav-item:not(.active) .ico,
.nav-item:not(.active) .ico svg{color:#eef6ff!important}


/* No-refresh sidebar switching */
body:has(#ordersView:target) #ordersView{display:block!important}
body:has(#ordersView:target) #dashboardView{display:none!important}
body:has(#dashboardView:target) #dashboardView{display:block!important}
body:has(#dashboardView:target) #ordersView{display:none!important}
body:has(.track-modal-backdrop:target) #ordersView{display:block!important}
body:has(.track-modal-backdrop:target) #dashboardView{display:none!important}

/* Correct highlighted sidebar button after hash switch */
body:has(#ordersView:target) .nav-dashboard{background:transparent!important;border-color:transparent!important;box-shadow:none!important}
body:has(#ordersView:target) .nav-dashboard .ico,body:has(#ordersView:target) .nav-dashboard .ico svg{color:#eef6ff!important}
body:has(#ordersView:target) .nav-orders{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}
body:has(#ordersView:target) .nav-orders .ico,body:has(#ordersView:target) .nav-orders .ico svg{color:#1fb0ff!important}

body:has(#dashboardView:target) .nav-orders{background:transparent!important;border-color:transparent!important;box-shadow:none!important}
body:has(#dashboardView:target) .nav-orders .ico,body:has(#dashboardView:target) .nav-orders .ico svg{color:#eef6ff!important}
body:has(#dashboardView:target) .nav-dashboard{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}
body:has(#dashboardView:target) .nav-dashboard .ico,body:has(#dashboardView:target) .nav-dashboard .ico svg{color:#1fb0ff!important}
.nav-item:not(.active) .ico,.nav-item:not(.active) .ico svg{color:#eef6ff!important}


.orders-page-radio{display:none}
.orders-page-btn{cursor:pointer;user-select:none}
.page-btn,.page-num{cursor:pointer;user-select:none}


/* clean-view-switch-v2: hash based no-refresh Dashboard/Orders switching */
.app-view{display:none}
#dashboardView{display:none}
#ordersView{display:none}

body:has(#ordersView:target) #ordersView{display:block!important}
body:has(#ordersView:target) #dashboardView{display:none!important}
body:has(#dashboardView:target) #dashboardView{display:block!important}
body:has(#dashboardView:target) #ordersView{display:none!important}
body:has(.track-modal-backdrop:target) #ordersView{display:block!important}
body:has(.track-modal-backdrop:target) #dashboardView{display:none!important}

body:has(#ordersView:target) .nav-dashboard{background:transparent!important;border-color:transparent!important;box-shadow:none!important}
body:has(#ordersView:target) .nav-dashboard .ico,
body:has(#ordersView:target) .nav-dashboard .ico svg{color:#eef6ff!important}
body:has(#ordersView:target) .nav-orders{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}
body:has(#ordersView:target) .nav-orders .ico,
body:has(#ordersView:target) .nav-orders .ico svg{color:#1fb0ff!important}

body:has(#dashboardView:target) .nav-orders{background:transparent!important;border-color:transparent!important;box-shadow:none!important}
body:has(#dashboardView:target) .nav-orders .ico,
body:has(#dashboardView:target) .nav-orders .ico svg{color:#eef6ff!important}
body:has(#dashboardView:target) .nav-dashboard{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}
body:has(#dashboardView:target) .nav-dashboard .ico,
body:has(#dashboardView:target) .nav-dashboard .ico svg{color:#1fb0ff!important}

/* hash target means show dashboard/orders regardless of old query state */
body:has(#dashboardView:target) .nav-item:not(.nav-dashboard),
body:has(#ordersView:target) .nav-item:not(.nav-orders){background:transparent!important;border-color:transparent!important;box-shadow:none!important}


.page-btn,.page-num,.orders-page-btn{cursor:pointer;user-select:none}


.accounts-shell{margin-top:-10px}
.accounts-overview{min-height:126px}


.acct-submit:disabled{
  opacity:.45;
  cursor:not-allowed;
  filter:saturate(.4);
}


/* ---------- smaller Run Sync modal v8 ---------- */
#runSyncModal .accounts-modal.sync{
  width:500px!important;
  max-width:500px!important;
  max-height:86vh!important;
  padding:18px!important;
  border-radius:18px!important;
}
#runSyncModal .acct-modal-head{
  margin-bottom:14px!important;
}
#runSyncModal .acct-title-group{
  gap:12px!important;
}
#runSyncModal .acct-modal-logo{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:20px!important;
}
#runSyncModal .acct-modal-head h2{
  font-size:24px!important;
}
#runSyncModal .acct-modal-sub{
  font-size:14px!important;
  margin-top:4px!important;
}
#runSyncModal .acct-close{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:24px!important;
}
#runSyncModal .sync-account-box{
  min-height:64px!important;
  padding:10px 14px!important;
  margin-bottom:14px!important;
  border-radius:13px!important;
}
#runSyncModal .sync-account-left{
  gap:12px!important;
}
#runSyncModal .sync-account-left .db{
  width:38px!important;
  height:38px!important;
  border-radius:10px!important;
  font-size:18px!important;
}
#runSyncModal .sync-label{
  font-size:10px!important;
  letter-spacing:.14em!important;
}
#runSyncModal .sync-email{
  font-size:14px!important;
  max-width:270px!important;
}
#runSyncModal .sync-connected{
  font-size:13px!important;
}
#runSyncModal .sync-section-title{
  font-size:11px!important;
  margin:14px 0 8px!important;
}
#runSyncModal .sync-radio-row{
  gap:9px!important;
}
#runSyncModal .sync-day-btn{
  height:36px!important;
  min-width:82px!important;
  font-size:13px!important;
}
#runSyncModal .site-dropdown summary{
  height:44px!important;
  padding:0 14px!important;
  font-size:14px!important;
}
#runSyncModal .site-summary-muted{
  font-size:12px!important;
}
#runSyncModal .site-menu{
  max-height:170px!important;
}
#runSyncModal .site-option{
  min-height:34px!important;
  padding:0 14px!important;
  font-size:13px!important;
}
#runSyncModal .site-option input{
  width:15px!important;
  height:15px!important;
}
#runSyncModal .sync-wide-btn{
  height:42px!important;
  font-size:13px!important;
  border-radius:11px!important;
  margin-top:12px!important;
}
#runSyncModal .acct-modal-buttons{
  gap:12px!important;
  margin-top:18px!important;
}
#runSyncModal .accounts-modal .acct-modal-buttons.sticky,
#runSyncModal .acct-modal-buttons.sticky{
  bottom:-18px!important;
  padding-top:12px!important;
}
#runSyncModal .acct-cancel,
#runSyncModal .acct-submit{
  height:42px!important;
  font-size:14px!important;
  border-radius:11px!important;
}


/* selected retailer names in dropdown header */
#siteDropdownTitle{
  min-width:0;
  overflow:hidden;
  text-overflow:ellipsis;
  white-space:nowrap;
}
#runSyncModal .site-dropdown summary{
  grid-template-columns:minmax(0,1fr) auto auto!important;
}
#runSyncModal .site-summary-muted{
  max-width:90px;
  overflow:hidden;
  text-overflow:ellipsis;
  white-space:nowrap;
}


/* move Accounts popups slightly left */
.accounts-modal-backdrop{
  justify-content:center!important;
  padding-left:0!important;
  padding-right:80px!important;
}


/* ---------- popup position + same-size IMAP modal v10 ---------- */
.accounts-modal-backdrop{
  padding-left:0!important;
  padding-right:80px!important;
  justify-content:center!important;
}
.accounts-modal{
  width:500px!important;
  max-width:500px!important;
  max-height:86vh!important;
  padding:18px!important;
  border-radius:18px!important;
}
#addImapModal .acct-modal-head,
#runSyncModal .acct-modal-head{
  margin-bottom:14px!important;
}
#addImapModal .acct-title-group,
#runSyncModal .acct-title-group{
  gap:12px!important;
}
#addImapModal .acct-modal-logo,
#runSyncModal .acct-modal-logo{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:20px!important;
}
#addImapModal .acct-modal-head h2,
#runSyncModal .acct-modal-head h2{
  font-size:24px!important;
}
#addImapModal .acct-modal-sub,
#runSyncModal .acct-modal-sub{
  font-size:14px!important;
  margin-top:4px!important;
}
#addImapModal .acct-close,
#runSyncModal .acct-close{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:24px!important;
}
#addImapModal .acct-form-label{
  margin:12px 0 7px!important;
  font-size:11px!important;
}
#addImapModal .acct-input{
  height:44px!important;
  border-radius:11px!important;
  font-size:14px!important;
  padding:0 14px!important;
}
#addImapModal .acct-modal-buttons,
#runSyncModal .acct-modal-buttons{
  gap:12px!important;
  margin-top:18px!important;
}
#addImapModal .acct-cancel,
#addImapModal .acct-submit,
#runSyncModal .acct-cancel,
#runSyncModal .acct-submit{
  height:42px!important;
  font-size:14px!important;
  border-radius:11px!important;
}


/* ---------- popup final position v11 ---------- */
.accounts-modal-backdrop{
  padding-left:0!important;
  padding-right:80px!important;
  justify-content:center!important;
}


/* ---------- edit IMAP modal same compact size ---------- */
#editImapModal .acct-modal-head{
  margin-bottom:14px!important;
}
#editImapModal .acct-title-group{
  gap:12px!important;
}
#editImapModal .acct-modal-logo{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:20px!important;
}
#editImapModal .acct-modal-head h2{
  font-size:24px!important;
}
#editImapModal .acct-modal-sub{
  font-size:14px!important;
  margin-top:4px!important;
}
#editImapModal .acct-close{
  width:38px!important;
  height:38px!important;
  border-radius:11px!important;
  font-size:24px!important;
}
#editImapModal .acct-form-label{
  margin:12px 0 7px!important;
  font-size:11px!important;
}
#editImapModal .acct-input{
  height:44px!important;
  border-radius:11px!important;
  font-size:14px!important;
  padding:0 14px!important;
}
#editImapModal .acct-cancel,
#editImapModal .acct-submit{
  height:42px!important;
  font-size:14px!important;
  border-radius:11px!important;
}


/* ---------- move dashboard/orders bottom pagers left v12 ---------- */
#dashboardView .bottom{
  grid-template-columns:1fr!important;
  position:relative!important;
}
#dashboardView .showing{
  justify-self:start!important;
}
#dashboardView .pager{
  grid-column:1!important;
  justify-self:start!important;
  margin-left:520px!important; /* aligns near Retailer / Order # columns */
}
#ordersView .orders-footer{
  grid-template-columns:1fr!important;
  position:relative!important;
}
#ordersView .orders-showing-msg{
  justify-self:start!important;
}
#ordersView .orders-pager{
  justify-self:start!important;
  margin-left:520px!important; /* same area as dashboard pager */
}
@media(max-width:1350px){
  #dashboardView .pager,
  #ordersView .orders-pager{
    margin-left:420px!important;
  }
}
@media(max-width:1100px){
  #dashboardView .pager,
  #ordersView .orders-pager{
    margin-left:260px!important;
  }
}


/* ---------- dashboard privacy blur toggles v13 ---------- */
.dash-privacy-toggle{
  position:absolute;
  left:-9999px;
  top:auto;
}
.dash-eye{
  display:inline-flex;
  align-items:center;
  justify-content:center;
  width:18px;
  height:18px;
  margin-left:6px;
  border:1px solid #1b4167;
  border-radius:6px;
  background:#061523;
  color:#8bbcff;
  font-size:11px;
  cursor:pointer;
  user-select:none;
  vertical-align:middle;
}
.dash-eye:hover{
  color:#ffffff;
  border-color:#2498ff;
  background:#0a2a4a;
}
#hideDashOrders:checked ~ .table-wrap .dash-order-num,
#hideDashTracking:checked ~ .table-wrap .dash-track-num{
  filter:blur(4px);
  user-select:none;
}
#hideDashOrders:checked ~ .table-wrap label[for="hideDashOrders"],
#hideDashTracking:checked ~ .table-wrap label[for="hideDashTracking"]{
  background:#0f5ded;
  border-color:#126efc;
  color:#ffffff;
}


/* make actual tracking links blur too */
.dash-order-num,
.dash-track-num{
  display:inline-block;
}
#hideDashTracking:checked ~ .table-wrap .track .dash-track-num{
  filter:blur(4px)!important;
}


/* ---------- same-size blank rows + 21-page pagination v15 ---------- */
.filler-row td,
.orders-filler-row td{
  height:62px!important;
  padding-top:0!important;
  padding-bottom:0!important;
  color:transparent!important;
}
.orders-filler-row td{
  height:50px!important;
}
.blank-check{
  width:17px;
  height:17px;
  border:1.5px solid #314c68;
  border-radius:4px;
  display:inline-block;
  opacity:.32;
}
.blank-thumb{
  width:42px;
  height:42px;
  border-radius:8px;
  background:#0d2236;
  border:1px solid #193858;
  display:inline-block;
  opacity:.45;
  flex:0 0 auto;
}
.orders-filler-row .blank-thumb{
  width:34px;
  height:34px;
  border-radius:6px;
}
.blank-line{
  height:10px;
  border-radius:999px;
  background:#102943;
  opacity:.32;
  display:block;
}
.blank-line.long{width:180px}
.blank-line.med{width:110px}
.blank-line.short{width:62px}
.blank-pill{
  width:110px;
  height:28px;
  border-radius:999px;
  background:#0d1b2b;
  border:1px solid #132a43;
  opacity:.30;
}
.blank-pill.wide{width:128px}
.blank-button{
  width:78px;
  height:38px;
  border-radius:7px;
  border:1px solid #25384f;
  background:#07121f;
  opacity:.28;
}
.blank-actions{
  width:120px;
  height:30px;
  border-radius:8px;
  background:#071524;
  opacity:.25;
}


/* ---------- exact empty row heights v16 ---------- */
#dashboardView .filler-row td{
  height:62px!important;
  min-height:62px!important;
  max-height:62px!important;
  padding:0 13px!important;
  line-height:62px!important;
  color:transparent!important;
  background:#03101d!important;
}
#ordersView .orders-filler-row td{
  height:50px!important;
  min-height:50px!important;
  max-height:50px!important;
  padding:0 13px!important;
  line-height:50px!important;
  color:transparent!important;
  background:#03101d!important;
}
#dashboardView .filler-row,
#ordersView .orders-filler-row{
  height:auto!important;
}


/* ---------- exact dashboard empty row height v17 ---------- */
#dashboardView .orders-table tr.filler-row,
#dashboardView .orders-table tr.filler-row td{
  height:58px!important;
  min-height:58px!important;
  max-height:58px!important;
}
#dashboardView .orders-table tr.filler-row td{
  padding-top:0!important;
  padding-bottom:0!important;
  line-height:0!important;
  font-size:0!important;
  color:transparent!important;
  overflow:hidden!important;
  background:#03101d!important;
}
#dashboardView .orders-table tr.filler-row td *{
  display:none!important;
}
#ordersView .orders-table tr.orders-filler-row,
#ordersView .orders-table tr.orders-filler-row td{
  height:50px!important;
  min-height:50px!important;
  max-height:50px!important;
}
#ordersView .orders-table tr.orders-filler-row td{
  padding-top:0!important;
  padding-bottom:0!important;
  line-height:0!important;
  font-size:0!important;
  color:transparent!important;
  overflow:hidden!important;
  background:#03101d!important;
}


/* V64 dashboard higher placement */
#dashboardView .shell{
  margin-top:-78px!important;
}
#dashboardView .top{
  margin-bottom:8px!important;
}
@media(max-height:900px){
  #dashboardView .shell{
    margin-top:-92px!important;
  }
}

</style>
''', unsafe_allow_html=True)

# ---------- render helpers ----------
def img_cell(url: str, emoji: str) -> str:
    if url:
        return f'<img class="thumb" src="{escape(url)}" onerror="this.outerHTML=\'<div class=&quot;thumb thumb-f&quot;>{escape(emoji)}</div>\'">'
    return f'<div class="thumb thumb-f">{escape(emoji)}</div>'


def status_html(key: str, label: str) -> str:
    return f'<span class="status s-{escape(key)}">{escape(label)}</span>'


def option_html(value: str, label: str, current: str) -> str:
    sel = " selected" if str(value) == str(current) else ""
    return f'<option value="{escape(str(value))}"{sel}>{escape(label)}</option>'


def build_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Retailer", "Order #", "Date", "Quantity", "Status", "Tracking", "Carrier", "Product"])
    for r in rows:
        w.writerow([r["retailer"], r["order_number"], date_main(r["date"]), r["quantity"], r["status"], r["tracking"], r["carrier"], r["item_name"]])
    return buf.getvalue().encode("utf-8")


def dashboard_url(**params) -> str:
    base = {"view": "Dashboard"}
    base.update({k: "" if v is None else str(v) for k, v in params.items()})
    return "?" + "&".join(f"{quote(str(k))}={quote(str(v))}" for k, v in base.items())


def svg_icon(name: str, size: int = 22) -> str:
    s = str(size)
    icons = {
        "dashboard": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="3.5" y="3.5" width="7" height="7" rx="1.5" stroke="currentColor" stroke-width="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5" stroke="currentColor" stroke-width="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5" stroke="currentColor" stroke-width="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5" stroke="currentColor" stroke-width="2"/></svg>',
        "orders": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M8 5h8" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M9 3h6v3H9z" stroke="currentColor" stroke-width="2"/><rect x="5" y="5" width="14" height="16" rx="2" stroke="currentColor" stroke-width="2"/></svg>',
        "insights": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M4 20h16" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M7 20V10" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M12 20V4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M17 20v-7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
        "accounts": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="9" cy="8" r="3" stroke="currentColor" stroke-width="2"/><path d="M3.5 19a5.5 5.5 0 0 1 11 0" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M18 7v6" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M15 10h6" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
        "tracking": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="2.5" y="6.5" width="11" height="9" rx="1.5" stroke="currentColor" stroke-width="2"/><path d="M13.5 9.5h3l3 3v3h-6z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="7.5" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/><circle cx="17.5" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/></svg>',
        "settings": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="3.5" stroke="currentColor" stroke-width="2"/><path d="M19.4 15a1 1 0 0 0 .2 1.1l.1.1a2 2 0 0 1-2.8 2.8l-.1-.1a1 1 0 0 0-1.1-.2 1 1 0 0 0-.6.9V20a2 2 0 0 1-4 0v-.1a1 1 0 0 0-.6-.9 1 1 0 0 0-1.1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1 1 0 0 0 .2-1.1 1 1 0 0 0-.9-.6H4a2 2 0 0 1 0-4h.1a1 1 0 0 0 .9-.6 1 1 0 0 0-.2-1.1l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1 1 0 0 0 1.1.2 1 1 0 0 0 .6-.9V4a2 2 0 0 1 4 0v.1a1 1 0 0 0 .6.9 1 1 0 0 0 1.1-.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1 1 0 0 0-.2 1.1 1 1 0 0 0 .9.6h.1a2 2 0 0 1 0 4H20a1 1 0 0 0-.6.9Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
        "total_orders": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M7 7h10l1 12H6L7 7Z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M9 9V6a3 3 0 0 1 6 0v3" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
        "canceled": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="8" stroke="currentColor" stroke-width="2"/><path d="M8.5 8.5l7 7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
        "active": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M4 16l4-5 3 2 4-7 5 3" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "stick_rate": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="7.5" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="3.5" stroke="currentColor" stroke-width="2"/><path d="M12 4.5v2.2M19.5 12h-2.2M12 17.3v2.2M6.7 12H4.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
        "shipped": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="2.5" y="6.5" width="10" height="8" rx="1.5" stroke="currentColor" stroke-width="2"/><path d="M12.5 9h3l3 3v2.5h-6z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="7.5" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/><circle cx="17.5" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/></svg>',
        "delivered": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="12" cy="12" r="8" stroke="currentColor" stroke-width="2"/><path d="M8.5 12.2l2.2 2.2 4.8-5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "total_spend": f'<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M12 4v16" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M16 7.5c-.6-1-2-1.7-4-1.7-2.3 0-4 1.2-4 3 0 4 8 2 8 6 0 1.8-1.7 3-4 3-2 0-3.4-.6-4.2-1.8" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    }
    return icons.get(name, name)


st.markdown(r"""
<style>
/* ---------- combined Orders tab ---------- */
.orders-shell{max-width:1668px;margin:0 auto;border:1px solid #17314e;border-radius:14px;padding:30px 32px 18px;background:rgba(4,13,24,.55);min-height:calc(100vh - 24px)}
.orders-top{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:18px}
.orders-title{display:flex;align-items:baseline;gap:16px}
.orders-title h1{font-size:29px;margin:0;font-weight:800}
.orders-count{font-size:16px;color:#86c4ff;font-weight:800}
.orders-actions{display:flex;gap:10px;align-items:center}
.orders-actions select,.orders-actions button{height:42px;border:1px solid #17314e;border-radius:10px;background:#071524;color:#eef6ff;font-weight:800;padding:0 14px;font-size:13px}
.orders-refresh{background:#0f64ef!important;border-color:#126efc!important;color:#fff!important;min-width:124px}
.orders-remove-selected{height:42px;border:0!important;border-radius:10px;background:#ac202b!important;color:#fff!important;font-weight:900;padding:0 18px!important}
.orders-search{height:46px;border:1px solid #17314e;border-radius:10px;background:#071524;display:flex;align-items:center;margin-bottom:18px;padding:0 17px;gap:12px}
.orders-search input{background:transparent;border:0;outline:none;color:#eef6ff;font-weight:650;font-size:14px;width:100%}
.orders-search span{color:#a6b7cc;font-size:18px}
.orders-card{border:1px solid #17314e;border-radius:12px;background:#04111e;overflow:hidden}
.orders-table{width:100%;border-collapse:collapse;table-layout:fixed}
.orders-table th{height:42px;background:#0a1a2b;color:#c8d5e5;font-size:13px;text-align:left;font-weight:800;padding:0 13px;border-bottom:1px solid #122b46}
.orders-table td{height:50px;border-bottom:1px solid #0f263e;color:#eef6ff;font-size:13px;padding:0 13px;vertical-align:middle}
.orders-table tr:last-child td{border-bottom:0}
.orders-check{appearance:none;-webkit-appearance:none;width:17px;height:17px;border:1.5px solid #8fa3bb;border-radius:4px;background:#071320;display:inline-grid;place-content:center}
.orders-check:checked{background:#178bff;border-color:#178bff}
.orders-check:checked:after{content:'✓';font-size:13px;color:#fff;font-weight:900}
.orders-prod{display:flex;align-items:center;gap:10px;min-width:0}
.orders-thumb{width:34px;height:34px;border-radius:6px;object-fit:cover;border:1px solid #21415f;background:#102438;flex:0 0 34px}
.orders-thumb-f{display:grid;place-items:center;font-size:18px}
.orders-name{font-weight:900;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.orders-sub{font-size:11px;color:#58a5e7;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.orders-muted{color:#c4d2e3}
.orders-track{display:inline-flex;align-items:center;gap:8px;color:#dceaff;white-space:nowrap}
.copybtn{border:0;background:transparent;color:#d9ebff;cursor:pointer;font-size:17px;line-height:1;padding:0 2px}
.copybtn:hover{color:#2ea3ff}
.orders-carrier,.orders-status{display:inline-flex;align-items:center;justify-content:center;height:28px;padding:0 12px;border-radius:8px;font-weight:900;font-size:12px;white-space:nowrap}
.oc-fedex{color:#d58aff;background:#221334;border:1px solid #542285}.oc-ups{color:#ffb329;background:#261a06;border:1px solid #7c5100}.oc-usps{color:#4aa3ff;background:#071b37;border:1px solid #164f9d}.oc-other,.oc-dhl,.oc-ontrac{color:#cbd8e6;background:#101d2a;border:1px solid #263b52}
.orders-status:before{content:'●';font-size:12px;margin-right:8px}.os-delivered{color:#2af08e;background:#06351f;border:1px solid #0b7144}.os-out_for_delivery{color:#ffb92e;background:#2b1d05;border:1px solid #885900}.os-in_transit{color:#ffb92e;background:#2b1d05;border:1px solid #885900}.os-shipped{color:#ff9d21;background:#2b1705;border:1px solid #895000}.os-label_created{color:#16e4f5;background:#052c36;border:1px solid #0c7582}.os-lost,.os-cancelled{color:#ff5369;background:#32111d;border:1px solid #a21e38}.os-confirmed,.os-processing,.os-no_data{color:#c59cff;background:#1d1231;border:1px solid #3b1d5d}
.order-row-actions{display:flex;gap:6px;align-items:center}
.order-open,.order-trash,.order-refresh{width:30px;height:30px;border:1px solid #17395b;border-radius:8px;background:#071524;color:#f2f7ff!important;text-decoration:none!important;display:grid;place-items:center;font-size:16px}
.order-refresh{border-color:#10b981;color:#37f6a3!important}
.order-refresh.disabled{opacity:.35;pointer-events:none}
.order-trash{border-color:#db2637;color:#ff4b5d!important}
.order-open.disabled{opacity:.4;pointer-events:none}
.orders-footer{height:58px;display:grid;grid-template-columns:1fr auto;align-items:center;color:#c2d0e1;font-size:14px}
.orders-pager{display:flex;gap:8px}
.orders-page-btn{height:38px;min-width:42px;border:1px solid #132a43;border-radius:10px;background:#061320;color:#f4f8ff!important;font-weight:900;text-decoration:none!important;display:flex;align-items:center;justify-content:center;padding:0 12px}
.orders-page-btn.active{background:#0f5ded;border-color:#126efc;box-shadow:0 0 18px rgba(15,93,237,.22)}
.orders-pgrow{display:none}
tbody .orders-pg-1{display:table-row}
.orders-pager-set{display:none}
.orders-pager-set.orders-set-1{display:flex}
.orders-showing-msg{display:none}
.orders-showing-msg.orders-msg-1{display:block}
.orders-empty{height:120px;text-align:center;color:#8193a7!important;font-weight:800}
.orders-filler-row td{height:56px;color:transparent!important}
@media(max-height:950px){.orders-shell{padding-top:24px}.orders-table td{height:50px}.orders-thumb{width:31px;height:31px}.orders-footer{height:52px}.orders-top{margin-bottom:14px}.orders-search{height:43px;margin-bottom:14px}}

/* V65 orders higher placement */
#ordersView .orders-shell{
  margin-top:-78px!important;
}
#ordersView .orders-top{
  margin-bottom:10px!important;
}
@media(max-height:900px){
  #ordersView .orders-shell{
    margin-top:-92px!important;
  }
}


/* V66 close Orders box bottom gap */
#ordersView .orders-shell{
  min-height:auto!important;
  padding-bottom:12px!important;
}
#ordersView .orders-footer{
  height:48px!important;
  margin-bottom:0!important;
}
#ordersView .orders-card{
  margin-bottom:4px!important;
}
#ordersView .orders-pager{
  margin-top:0!important;
}


/* V67 Orders pager breathing room */
#ordersView .orders-shell{
  min-height:auto!important;
  padding-bottom:18px!important;
}
#ordersView .orders-card{
  margin-bottom:14px!important;
}
#ordersView .orders-footer{
  height:62px!important;
  margin-top:6px!important;
  margin-bottom:0!important;
}
#ordersView .orders-pager{
  margin-top:8px!important;
}


/* V68 Orders pager tighter, dashboard-like */
#ordersView .orders-shell{
  min-height:auto!important;
  padding-bottom:10px!important;
}
#ordersView .orders-card{
  margin-bottom:8px!important;
  padding-bottom:0!important;
}
#ordersView .orders-footer{
  height:50px!important;
  min-height:50px!important;
  margin-top:2px!important;
  margin-bottom:0!important;
  padding-top:2px!important;
  padding-bottom:0!important;
}
#ordersView .orders-footer .orders-meta{
  margin-bottom:0!important;
}
#ordersView .orders-pager{
  margin-top:2px!important;
  margin-bottom:0!important;
}


/* V69 Orders pager centered between table and bottom border */
#ordersView .orders-shell{
  min-height:auto!important;
  padding-bottom:14px!important;
}
#ordersView .orders-card{
  margin-bottom:10px!important;
  padding-bottom:0!important;
}
#ordersView .orders-footer{
  height:58px!important;
  min-height:58px!important;
  margin-top:4px!important;
  margin-bottom:0!important;
  padding-top:5px!important;
  padding-bottom:0!important;
}
#ordersView .orders-pager{
  margin-top:6px!important;
  margin-bottom:0!important;
}


/* V70 move Orders pagination buttons upward */
#ordersView .orders-footer{
  height:52px!important;
  min-height:52px!important;
  padding-top:2px!important;
}
#ordersView .orders-pager{
  margin-top:0!important;
  transform:translateY(-10px)!important;
}
#ordersView .orders-card{
  margin-bottom:8px!important;
}


/* V71 no-refresh Orders search */
#ordersView.orders-searching .orders-page-radio:checked ~ .orders-card tbody .orders-pgrow{
  display:table-row;
}
#ordersView .orders-search-showing{
  color:#b8cfff;
  font-size:13px;
  font-weight:700;
}

</style>
""", unsafe_allow_html=True)


st.markdown(r"""
<style>
.orders-address-main{font-weight:800;color:#f3f8ff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:210px}
.order-edit{width:34px;height:34px;border:1px solid #0b89eb;border-radius:8px;background:#062344;color:#2ea3ff!important;text-decoration:none!important;display:grid;place-items:center;font-size:15px}
.order-edit:hover,.order-open:hover{filter:brightness(1.16)}
.track-modal-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.50);z-index:500;display:none;align-items:center;justify-content:center;padding-left:270px}
.track-modal-backdrop:target{display:flex!important;align-items:center;justify-content:center}
.track-modal{width:520px;border:1px solid #334155;border-radius:20px;background:#1f222b;box-shadow:0 24px 70px rgba(0,0,0,.6),0 0 0 1px rgba(255,255,255,.03);padding:28px 26px 26px;color:#f8fafc}
.track-modal-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:26px}.track-modal-head h2{margin:0;font-size:22px;font-weight:900}.track-close{color:#7f8da3!important;text-decoration:none!important;font-size:30px;line-height:1}.track-label{display:block;margin:17px 0 9px;color:#9aa8bc;font-size:14px;font-weight:800}.track-input,.track-select{width:100%;height:58px;border-radius:12px;border:1px solid #3d4655;background:#292c35;color:#f7fbff;font-size:16px;font-weight:800;padding:0 18px;outline:none}.track-input:focus,.track-select:focus{border-color:#38bdf8;box-shadow:0 0 0 3px rgba(56,189,248,.22)}.track-select{appearance:auto}.track-save{margin-top:24px;width:100%;height:56px;border:0;border-radius:12px;background:#116fe8;color:white;font-size:16px;font-weight:900;cursor:pointer}.track-save:hover{filter:brightness(1.08)}
</style>
""", unsafe_allow_html=True)

st.markdown("""<style>
/* Settings view support */
#settingsView{display:none}
body:has(#settingsView:target) #settingsView{display:block!important}
body:has(#settingsView:target) #dashboardView,
body:has(#settingsView:target) #ordersView,
body:has(#settingsView:target) #accountsView{display:none!important}
body:has(#settingsView:target) .nav-dashboard,
body:has(#settingsView:target) .nav-orders,
body:has(#settingsView:target) .nav-accounts{background:transparent!important;border-color:transparent!important;box-shadow:none!important}
body:has(#settingsView:target) .nav-dashboard .ico,
body:has(#settingsView:target) .nav-dashboard .ico svg,
body:has(#settingsView:target) .nav-orders .ico,
body:has(#settingsView:target) .nav-orders .ico svg,
body:has(#settingsView:target) .nav-accounts .ico,
body:has(#settingsView:target) .nav-accounts .ico svg{color:#eef6ff!important}
body:has(#settingsView:target) .nav-settings{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}
body:has(#settingsView:target) .nav-settings .ico,
body:has(#settingsView:target) .nav-settings .ico svg{color:#1fb0ff!important}
</style>""", unsafe_allow_html=True)

st.markdown("""
<style>
/* V60 settings layout + api spacing */
section.main > div.block-container{padding-top:0rem!important;}
#settingsView{margin-top:-122px!important;padding-top:0!important;}
#settingsView .settings-shell{padding:0 24px 18px 16px!important;min-height:auto!important;}
#settingsView .settings-head{margin:0 0 8px!important;}
#settingsView .settings-head h1{font-size:28px!important;line-height:1.03!important;}
#settingsView .settings-head p{font-size:13px!important;margin-top:4px!important;}
#settingsView .settings-card{max-width:980px!important;padding:16px!important;border-radius:16px!important;}
#settingsView .settings-section-label{font-size:11px!important;margin-bottom:9px!important;letter-spacing:3.5px!important;}
#settingsView .settings-section-label.api-label{margin-top:16px!important;}
#settingsView .settings-discord-box,
#settingsView .settings-api-box{border-radius:13px!important;}
#settingsView .settings-webhook-form{padding:13px 16px 11px!important;}
#settingsView .settings-webhook-top{gap:10px!important;margin-bottom:10px!important;}
#settingsView .settings-icon{width:40px!important;height:40px!important;border-radius:10px!important;font-size:17px!important;}
#settingsView .settings-webhook-title{font-size:17px!important;}
#settingsView .settings-webhook-status{font-size:12px!important;}
#settingsView .settings-webhook-input{height:44px!important;font-size:13px!important;margin-bottom:10px!important;padding:0 14px!important;}
#settingsView .settings-primary-btn,
#settingsView .settings-secondary-btn{height:38px!important;font-size:13px!important;padding:0 15px!important;}
#settingsView .settings-toggle-row{height:54px!important;padding:0 15px!important;}
#settingsView .settings-row-left{gap:10px!important;}
#settingsView .settings-row-title{font-size:15px!important;}
#settingsView .settings-switch{width:48px!important;height:28px!important;padding:3px!important;}
#settingsView .settings-switch span{width:22px!important;height:22px!important;}
#settingsView .settings-switch.on span{transform:translateX(20px)!important;}
#settingsView .settings-help{font-size:12px!important;margin:8px 0 0 8px!important;}
#settingsView .settings-api-box{overflow:visible!important;}
#settingsView .settings-api-row{min-height:60px!important;display:grid!important;grid-template-columns:minmax(285px,2.15fr) minmax(150px,.95fr) minmax(195px,1.1fr) minmax(150px,.9fr) 96px!important;gap:14px!important;padding:9px 14px!important;align-items:center!important;}
#settingsView .settings-api-main{gap:11px!important;min-width:0!important;}
#settingsView .settings-api-main > div{min-width:0!important;}
#settingsView .settings-api-icon{width:34px!important;height:34px!important;border-radius:10px!important;font-size:14px!important;}
#settingsView .settings-api-icon.fedex{font-size:8px!important;}
#settingsView .settings-api-icon.ontrac{font-size:7px!important;}
#settingsView .settings-api-title{font-size:15px!important;display:flex!important;align-items:center!important;gap:6px!important;white-space:nowrap!important;}
#settingsView .settings-api-sub{font-size:11px!important;line-height:1.2!important;}
#settingsView .settings-last-used{font-size:12px!important;white-space:nowrap!important;display:flex!important;align-items:center!important;justify-content:flex-start!important;min-width:0!important;}
#settingsView .settings-last-used b{font-weight:800!important;}
#settingsView .settings-api-input{height:38px!important;font-size:12px!important;padding:0 12px!important;min-width:0!important;}
#settingsView .settings-api-status{font-size:12px!important;display:flex!important;align-items:center!important;gap:6px!important;justify-content:flex-start!important;white-space:nowrap!important;min-width:0!important;}
#settingsView .settings-api-status .api-dot{margin-left:0!important;flex:none!important;}
#settingsView .settings-connect-btn{height:38px!important;font-size:12px!important;border-radius:10px!important;min-width:96px!important;padding:0 12px!important;}
#settingsView .api-dot{width:9px!important;height:9px!important;margin-left:0!important;}
@media(max-width:1280px){
  #settingsView .settings-api-row{grid-template-columns:minmax(245px,2fr) minmax(142px,.9fr) minmax(170px,1fr) minmax(138px,.85fr) 92px!important;gap:11px!important;}
}
@media(max-width:1100px){
  #settingsView .settings-card{max-width:940px!important;}
  #settingsView .settings-api-row{grid-template-columns:1fr!important;gap:8px!important;align-items:flex-start!important;}
  #settingsView .settings-last-used,#settingsView .settings-api-status{white-space:normal!important;}
  #settingsView .settings-connect-btn,#settingsView .settings-api-input{width:100%!important;}
}
@media(max-height:900px){
  #settingsView{margin-top:-130px!important;}
  #settingsView .settings-card{padding:14px!important;}
  #settingsView .settings-toggle-row{height:50px!important;}
  #settingsView .settings-api-row{min-height:54px!important;padding:8px 12px!important;}
}
</style>
""", unsafe_allow_html=True)


st.markdown(r"""
<style>
/* V79 API test connection + cleaner Last used spacing */
#settingsView .settings-api-row{
  grid-template-columns:minmax(275px,1.65fr) minmax(185px,.85fr) minmax(235px,1.05fr) minmax(145px,.72fr) 104px!important;
  gap:12px!important;
}
#settingsView .settings-last-used{
  display:flex!important;
  align-items:center!important;
  justify-content:flex-start!important;
  gap:5px!important;
  min-width:0!important;
  overflow:hidden!important;
  color:#9db7d7!important;
  font-size:12px!important;
  white-space:nowrap!important;
}
#settingsView .settings-last-used span{color:#9db7d7!important;flex:none!important;}
#settingsView .settings-last-used b{color:#eef6ff!important;font-weight:900!important;overflow:hidden!important;text-overflow:ellipsis!important;}
#settingsView .settings-api-input{min-width:0!important;}
#settingsView .settings-connect-btn{min-width:104px!important;width:104px!important;}
#settingsView .settings-api-row .settings-connect-btn{background:#0f73e9!important;}
@media(max-width:1350px){
  #settingsView .settings-api-row{
    grid-template-columns:minmax(245px,1.55fr) minmax(168px,.82fr) minmax(210px,1fr) minmax(130px,.72fr) 100px!important;
    gap:10px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V80 Live Tracking card replacing visible API key boxes */
#settingsView .settings-section-label.api-label{
  margin-top:22px!important;
}
#settingsView .settings-live-box{
  border:1px solid #263140!important;
  border-radius:16px!important;
  background:rgba(255,255,255,.035)!important;
  padding:20px!important;
}
#settingsView .live-copy{
  color:#93a7bf!important;
  font-size:15px!important;
  margin:0 0 16px!important;
  font-weight:650!important;
}
#settingsView .live-provider-grid{
  display:flex!important;
  flex-wrap:wrap!important;
  gap:12px!important;
}
#settingsView .live-provider-pill{
  min-height:44px!important;
  border-radius:14px!important;
  padding:0 16px!important;
  display:flex!important;
  align-items:center!important;
  gap:10px!important;
  border:1px solid rgba(148,163,184,.22)!important;
  background:rgba(15,23,42,.7)!important;
  color:#91a5bc!important;
  font-weight:950!important;
}
#settingsView .live-provider-pill.active{
  border-color:rgba(52,211,153,.45)!important;
  background:rgba(22,101,52,.25)!important;
  color:#35e584!important;
}
#settingsView .live-provider-icon{
  font-size:17px!important;
  line-height:1!important;
}
#settingsView .live-provider-name{
  color:inherit!important;
  font-size:15px!important;
}
#settingsView .live-provider-status{
  color:inherit!important;
  font-size:12px!important;
}
#settingsView .live-provider-detail{
  display:none!important;
}
</style>
""", unsafe_allow_html=True)


# ---------- sidebar ----------
nav_icons = {
    "Dashboard": svg_icon("dashboard", 24),
    "Orders": svg_icon("orders", 24),
    "Insights": svg_icon("insights", 24),
    "Accounts": svg_icon("accounts", 24),
    "Tracking": svg_icon("tracking", 24),
    "Settings": svg_icon("settings", 24),
}
view_param = qget("view", "Dashboard") or "Dashboard"
current_view = view_param if view_param in {"Dashboard", "Orders", "Insights", "Accounts", "Tracking", "Settings"} else "Dashboard"
nav_html = ['<div class="fixed-side"><div class="brand"><div class="bot">🥶</div><div>Wrathship</div></div>']
nav_targets = {
    "Dashboard": "?view=Dashboard#dashboardView",
    "Orders": "?view=Orders#ordersView",
    "Insights": "?view=Insights#insightsView",
    "Accounts": "?view=Accounts#accountsView",
    "Tracking": "?view=Tracking&panel=live#trackingView",
    "Settings": "?view=Settings#settingsView",
}
nav_classes = {"Dashboard": "nav-dashboard", "Orders": "nav-orders", "Insights": "nav-insights", "Accounts": "nav-accounts", "Tracking": "nav-tracking", "Settings": "nav-settings"}
for name in ["Dashboard","Orders","Insights","Accounts","Tracking","Settings"]:
    active = " active" if name == current_view else ""
    extra_class = f" {nav_classes.get(name, '')}" if nav_classes.get(name) else ""
    href = nav_targets.get(name, "#")
    nav_html.append(f'<a class="nav-item{active}{extra_class}" href="{href}" target="_self"><span class="ico">{nav_icons[name]}</span><span>{name}</span></a>')
nav_html.append('<div class="team"><div class="team-b">W</div><div class="team-t"><b>Wrathship Team</b><br><span>team@wrathship.com</span></div><div style="margin-left:auto;color:#9fb2cb">⌄</div></div></div>')

st.markdown("".join(nav_html), unsafe_allow_html=True)

# v34 reload cover

components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function makeOverlay(){
    let ov = doc.getElementById('wrathReloadCoverV34');
    if(!ov){
      ov = doc.createElement('div');
      ov.id = 'wrathReloadCoverV34';
      ov.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#020b16;pointer-events:none;';
      doc.body.appendChild(ov);
    }
    return ov;
  }

  function hideOverlay(){
    const ov = doc.getElementById('wrathReloadCoverV34');
    if(ov) ov.remove();
  }

  if(!win.__wrathReloadCoverV34){
    win.__wrathReloadCoverV34 = true;
    win.addEventListener('beforeunload', function(){
      try{ win.sessionStorage.setItem('wrath_reload_cover_v34','1'); }catch(e){}
      makeOverlay();
    });
  }

  try{
    if(win.sessionStorage.getItem('wrath_reload_cover_v34') === '1'){
      makeOverlay();
      win.sessionStorage.removeItem('wrath_reload_cover_v34');
    }
  }catch(e){}

  setTimeout(hideOverlay, 260);
  setTimeout(hideOverlay, 650);
  setTimeout(hideOverlay, 1200);
})();
</script>
""", height=0)



# ---------- v33 anti-flash prehide ----------
# Keep ?view in URL on sidebar clicks so a browser refresh renders the correct page immediately.
_initial_view_id_v33 = {
    "Dashboard": "dashboardView",
    "Orders": "ordersView",
    "Insights": "insightsView",
    "Accounts": "accountsView",
    "Tracking": "trackingView",
    "Settings": "settingsView",
}.get(current_view, "dashboardView")
st.markdown(f"""

<style id="wrath-v34-target-route-css">
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{{display:none!important}}
#dashboardView:target{{display:block!important}}
#ordersView:target{{display:block!important}}
#insightsView:target{{display:block!important}}
#accountsView:target{{display:block!important}}
#trackingView:target{{display:block!important}}
#settingsView:target{{display:block!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #{{_view_id_v32}}{{display:block!important}}
</style>

<style id="wrath-v33-antiflash-css">
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{{display:none!important}}
#{{_initial_view_id_v33}}{{display:block!important}}
</style>
<script>
(function(){{
  try{{
    const view = {current_view!r};
    const url = new URL(window.location.href);
    if(url.searchParams.get('view') !== view){{
      url.searchParams.set('view', view);
      window.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + (url.hash || ''));
    }}
  }}catch(e){{}}
}})();
</script>
""", unsafe_allow_html=True)

# v33 parent antiflash

components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;
  function viewFromUrl(){
    try{
      const q = new URLSearchParams(win.location.search || '').get('view') || 'Dashboard';
      return q;
    }catch(e){ return 'Dashboard'; }
  }
  function idFor(view){
    return ({Dashboard:'dashboardView',Orders:'ordersView',Insights:'insightsView',Accounts:'accountsView',Tracking:'trackingView',Settings:'settingsView'})[view] || 'dashboardView';
  }
  function apply(){
    const id = idFor(viewFromUrl());
    ['dashboardView','ordersView','insightsView','accountsView','trackingView','settingsView'].forEach(function(v){
      const el = doc.getElementById(v);
      if(el) el.style.setProperty('display', v === id ? 'block' : 'none', 'important');
    });
  }
  apply();
  setTimeout(apply, 10);
  setTimeout(apply, 60);
})();
</script>
""", height=0)



_view_id_map_v32 = {
    "Dashboard": "dashboardView",
    "Orders": "ordersView",
    "Insights": "insightsView",
    "Accounts": "accountsView",
    "Tracking": "trackingView",
    "Settings": "settingsView",
}
_view_id_v32 = _view_id_map_v32.get(current_view, "dashboardView")
st.markdown(f"""
<style>
/* v32: stop Dashboard flash on refresh by making Python current_view the first visible view */
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #dashboardView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #ordersView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #insightsView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #accountsView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #trackingView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #settingsView{{display:none!important}}
body:not(:has(#dashboardView:target)):not(:has(#ordersView:target)):not(:has(#insightsView:target)):not(:has(#accountsView:target)):not(:has(#trackingView:target)):not(:has(#settingsView:target)) #{{_view_id_v32}}{{display:block!important}}
</style>
""", unsafe_allow_html=True)




st.markdown(r'''
<style>
/* ---------- Accounts view v2 ---------- */
.accounts-shell{
  padding:0 56px 18px 28px;
  min-height:100vh;
  color:#f7fbff;
}
.accounts-top{
  display:flex;
  align-items:flex-start;
  justify-content:space-between;
  margin-bottom:12px;
}
.accounts-title h1{
  margin:0;
  font-size:36px;
  font-weight:950;
  letter-spacing:-1.1px;
}
.accounts-title p{
  margin:4px 0 0;
  color:#9fb0c8;
  font-size:18px;
}
.accounts-actions{
  display:flex;
  gap:14px;
  align-items:center;
}
.accounts-run-btn,.accounts-icon-btn,.accounts-add-btn{
  height:52px;
  border-radius:12px;
  border:1px solid #12345a;
  text-decoration:none!important;
  color:#fff!important;
  display:inline-flex;
  align-items:center;
  justify-content:center;
  font-weight:900;
}
.accounts-run-btn{
  padding:0 28px;
  min-width:154px;
  background:linear-gradient(135deg,#126cff,#0b7dff);
  border-color:#1380ff;
  box-shadow:0 10px 28px rgba(15,109,243,.22);
  font-size:17px;
  gap:10px;
}
.accounts-icon-btn{
  width:58px;
  background:#071421;
  font-size:25px;
  color:#e7f2ff!important;
}
.accounts-card{
  border:1px solid #12304d;
  border-radius:16px;
  background:linear-gradient(180deg,rgba(8,22,38,.94),rgba(4,13,24,.96));
  box-shadow:0 12px 40px rgba(0,0,0,.20),inset 0 0 0 1px rgba(255,255,255,.015);
}
.accounts-overview{
  padding:16px 24px 16px;
  margin-bottom:14px;
}
.accounts-overview h2,.accounts-connected h2{
  margin:0;
  font-size:24px;
  font-weight:950;
}
.accounts-metrics{
  margin-top:10px;
  display:grid;
  grid-template-columns:repeat(4,minmax(0,1fr));
  align-items:stretch;
}
.account-metric{
  min-height:68px;
  display:flex;
  align-items:center;
  justify-content:center;
  gap:14px;
  padding:4px 16px;
  border-right:1px solid rgba(50,79,115,.55);
}
.account-metric:last-child{border-right:none}
.account-metric .metric-ico{
  flex:0 0 auto;
  width:42px;
  height:42px;
  border-radius:999px;
  background:#08284c;
  border:1px solid #0d5ba4;
  display:grid;
  place-items:center;
  color:#38a7ff;
  font-size:22px;
  box-shadow:0 0 28px rgba(29,113,255,.14);
}
.account-metric .big{
  font-size:24px;
  font-weight:950;
  line-height:1.05;
  letter-spacing:-.4px;
  white-space:nowrap;
}
.account-metric .big.small-big{
  font-size:28px;
}
.account-metric .label{
  color:#c8d5e7;
  font-size:13px;
  margin-top:4px;
}
.account-metric .sub{
  color:#8fa3bd;
  font-size:11px;
  margin-top:2px;
}
.account-metric .green{color:#28dc7b;font-weight:950}
.accounts-connected{
  padding:22px 28px 24px;
  margin-bottom:16px;
}
.accounts-connected-head{
  display:flex;
  align-items:center;
  justify-content:space-between;
  margin-bottom:24px;
}
.accounts-add-btn{
  height:54px;
  padding:0 24px;
  background:#0f6df3;
  border-color:#1380ff;
  font-size:16px;
  gap:10px;
}
.account-row{
  min-height:84px;
  border:1px solid #102d49;
  border-radius:15px;
  background:rgba(5,17,31,.72);
  display:grid;
  grid-template-columns:1.55fr .7fr .85fr 1.05fr 44px;
  gap:20px;
  align-items:center;
  padding:0 26px;
}
.account-avatar{
  width:46px;
  height:46px;
  border-radius:14px;
  background:linear-gradient(135deg,#12dfc5,#2494ff);
  display:grid;
  place-items:center;
  font-size:22px;
  box-shadow:0 10px 30px rgba(0,153,255,.18);
}
.account-email{
  display:flex;
  align-items:center;
  gap:18px;
  min-width:0;
}
.account-email b{
  font-size:17px;
  white-space:nowrap;
  overflow:hidden;
  text-overflow:ellipsis;
  display:block;
  max-width:360px;
}
.account-muted,.account-label{
  color:#91a4be;
  font-size:13px;
  font-weight:850;
}
.account-label{
  text-transform:uppercase;
  letter-spacing:.08em;
  margin-bottom:8px;
}
.account-status{
  color:#26e381;
  font-weight:950;
  font-size:16px;
}
.account-status:before{
  content:'●';
  margin-right:8px;
  font-size:12px;
}
.account-value{
  color:#f4f8ff;
  font-weight:800;
  font-size:15px;
  line-height:1.35;
}
.account-arrow{
  font-size:30px;
  color:#b4c3d8!important;
  text-align:right;
  text-decoration:none!important;
}
.accounts-empty{
  border:1px dashed #194162;
  border-radius:15px;
  min-height:126px;
  display:flex;
  align-items:center;
  justify-content:center;
  color:#8ea1ba;
  font-weight:800;
}
.accounts-note{
  margin-top:0;
  padding:22px 26px;
  border:1px solid #12304d;
  border-radius:14px;
  background:rgba(6,19,34,.75);
  color:#aab9ce;
}
.accounts-notice,.accounts-error{
  font-size:15px;
  font-weight:900;
  margin-left:18px;
}
.accounts-notice{color:#31e981}
.accounts-error{color:#ff6475}

/* Modals */
.accounts-modal-backdrop{
  position:fixed;
  inset:0;
  z-index:700;
  background:rgba(0,0,0,.60);
  display:none;
  align-items:center;
  justify-content:center;
  padding-left:0px;
}
.accounts-modal-backdrop:target{display:flex!important}
.accounts-modal{
  width:min(620px,calc(100vw - 360px));
  max-height:92vh;
  overflow:auto;
  border-radius:22px;
  border:1px solid #223952;
  background:linear-gradient(180deg,#111824,#070f1b);
  box-shadow:0 35px 120px rgba(0,0,0,.65),0 0 0 1px rgba(255,255,255,.025);
  padding:24px;
  color:#f8fbff;
}
.accounts-modal.sync{
  width:min(600px,calc(100vw - 360px));
  max-height:92vh;
}
.acct-modal-head{
  display:flex;
  align-items:center;
  justify-content:space-between;
  margin-bottom:24px;
}
.acct-title-group{
  display:flex;
  align-items:center;
  gap:16px;
}
.acct-modal-logo{
  width:52px;
  height:52px;
  border-radius:14px;
  background:linear-gradient(180deg,#1d64ff,#805aff);
  display:grid;
  place-items:center;
  font-size:26px;
  box-shadow:0 0 22px rgba(56,130,255,.5);
}
.acct-modal-head h2{
  font-size:28px;
  margin:0;
  font-weight:950;
}
.acct-modal-sub{
  color:#9fb0c8;
  font-size:17px;
  margin-top:6px;
}
.acct-close{
  width:44px;
  height:44px;
  border-radius:13px;
  background:#1b2230;
  border:1px solid #303a4b;
  color:#c6d2e4!important;
  text-decoration:none!important;
  display:grid;
  place-items:center;
  font-size:28px;
}
.acct-form-label{
  display:block;
  margin:18px 0 9px;
  color:#a4acba;
  font-size:13px;
  font-weight:950;
  letter-spacing:.08em;
  text-transform:uppercase;
}
.acct-input{
  width:100%;
  height:58px;
  border-radius:13px;
  border:1px solid #283344;
  background:#1b202b;
  color:#f7fbff;
  font-size:17px;
  font-weight:750;
  padding:0 18px;
  outline:none;
}
.acct-input:focus{
  border-color:#1ca7ff;
  box-shadow:0 0 0 3px rgba(28,167,255,.10);
}
.acct-modal-buttons{
  display:grid;
  grid-template-columns:1fr 1fr;
  gap:14px;
  margin-top:28px;
}
.acct-cancel,.acct-submit{
  height:58px;
  border-radius:13px;
  display:flex;
  align-items:center;
  justify-content:center;
  font-size:17px;
  font-weight:950;
  text-decoration:none!important;
}
.acct-cancel{
  color:#e7edf7!important;
  border:1px solid #2b3445;
  background:#1b202b;
}
.acct-submit{
  color:#fff!important;
  border:0;
  background:linear-gradient(135deg,#35d3c4,#1582ff);
  cursor:pointer;
}
.sync-account-box{
  min-height:78px;
  border:1px solid #0e7bd0;
  border-radius:15px;
  background:#0c2037;
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:18px;
  padding:14px 18px;
  margin-bottom:24px;
}
.sync-account-left{
  display:flex;
  align-items:center;
  gap:16px;
  min-width:0;
}
.sync-account-left .db{
  width:44px;
  height:44px;
  border-radius:13px;
  background:linear-gradient(135deg,#18e0c4,#33a6ff);
  display:grid;
  place-items:center;
  font-size:25px;
  flex:0 0 auto;
}
.sync-label{
  font-size:13px;
  color:#3aa4ff;
  text-transform:uppercase;
  font-weight:950;
  letter-spacing:.15em;
}
.sync-email{
  font-size:16px;
  font-weight:950;
  margin-top:5px;
  white-space:nowrap;
  overflow:hidden;
  text-overflow:ellipsis;
  max-width:410px;
}
.sync-connected{
  color:#77f0c8;
  font-weight:900;
  white-space:nowrap;
}
.sync-section-title{
  font-size:13px;
  text-transform:uppercase;
  letter-spacing:.14em;
  color:#a4acba;
  font-weight:950;
  margin:22px 0 12px;
}
.sync-radio-row{
  display:flex;
  gap:13px;
  flex-wrap:wrap;
}
.sync-day-btn{
  height:42px;
  min-width:92px;
  border:1px solid #2b3445;
  border-radius:999px;
  background:#1b202b;
  color:#cbd5e1;
  display:flex;
  align-items:center;
  justify-content:center;
  font-size:15px;
  font-weight:950;
  cursor:pointer;
}
.sync-day-btn.active{
  border-color:#24baff;
  color:#32c5ff;
  background:#0d283c;
  box-shadow:0 0 0 2px rgba(36,186,255,.08);
}

/* Sites dropdown */
.site-dropdown{
  border:1px solid #0f87dc;
  border-radius:14px;
  background:#0a1625;
  overflow:hidden;
}
.site-dropdown summary{
  height:52px;
  list-style:none;
  cursor:pointer;
  display:grid;
  grid-template-columns:auto 1fr auto;
  gap:14px;
  align-items:center;
  padding:0 18px;
  color:#dbeafe;
  font-size:17px;
  font-weight:900;
}
.site-dropdown summary::-webkit-details-marker{display:none}
.site-summary-muted{
  color:#7fb8ff;
  font-size:14px;
  justify-self:end;
  margin-right:8px;
}
.site-dropdown-caret{
  color:#bcd0e8;
  font-size:22px;
}
.site-menu{
  border-top:1px solid #123a5f;
  max-height:220px;
  overflow:auto;
  padding:8px 0;
}
.site-option{
  min-height:38px;
  display:flex;
  align-items:center;
  gap:12px;
  padding:0 18px;
  color:#eaf3ff;
  font-size:16px;
  font-weight:850;
  cursor:pointer;
}
.site-option:hover{background:rgba(22,116,207,.13)}
.site-option input{
  width:18px;
  height:18px;
  accent-color:#0f87ff;
}
.site-option.select-all{
  border-bottom:1px solid rgba(28,93,145,.45);
  color:#37c3ff;
}
.sync-wide-btn{
  height:56px;
  border-radius:13px;
  border:1px solid #0c7fc8;
  background:#0d2334;
  color:#2fc3ff!important;
  text-decoration:none!important;
  font-size:16px;
  font-weight:950;
  display:flex;
  align-items:center;
  justify-content:center;
  gap:10px;
  margin-top:18px;
}
.sync-remove{
  border-color:#8b2a46;
  color:#ff617a!important;
  background:#27141f;
}
.accounts-modal .acct-modal-buttons.sticky{
  position:sticky;
  bottom:-30px;
  background:linear-gradient(180deg,rgba(7,15,27,0),#070f1b 25%);
  padding-top:18px;
}
@media(max-width:1200px){
  .accounts-shell{padding-right:28px}
  .accounts-metrics{grid-template-columns:1fr 1fr;gap:0}
  .account-metric:nth-child(2){border-right:none}
  .account-row{grid-template-columns:1fr;gap:8px;height:auto;padding:22px}
  .accounts-modal,.accounts-modal.sync{width:calc(100vw - 330px)}
}
</style>
''', unsafe_allow_html=True)



def render_accounts_view():
    accounts = load_accounts()
    if not isinstance(accounts, list):
        accounts = []
    orders_now = normalize_orders(load_orders_raw(), load_deleted_orders())
    connected_count = len(accounts)
    first_acc = accounts[0] if accounts else {}
    first_email = str(first_acc.get("email") or "No account connected")
    first_id = str(first_acc.get("id") or first_acc.get("email") or "")
    first_server = str(first_acc.get("server") or "imap.gmail.com")
    first_port = str(first_acc.get("port") or "993")
    last_sync = str(first_acc.get("last_sync") or "Never")
    last_days = str(first_acc.get("last_sync_days") or "7")
    notice = st.session_state.pop("accounts_notice", "")
    error = st.session_state.pop("accounts_error", "")
    notice_html = f'<span class="accounts-notice">✅ {escape(notice)}</span>' if notice else ""
    error_html = f'<span class="accounts-error">⚠️ {escape(error)}</span>' if error else ""
    display = "block" if current_view == "Accounts" else "none"

    account_rows = []
    for acc in accounts:
        email_value = str(acc.get("email") or acc.get("id") or "Unknown account")
        server = str(acc.get("server") or "imap.gmail.com")
        port = str(acc.get("port") or "993")
        provider = str(acc.get("provider") or "IMAP")
        sync = str(acc.get("last_sync") or "Never")
        account_rows.append(f'''
<div class="account-row">
  <div class="account-email">
    <div class="account-avatar">✉</div>
    <div><b>{escape(email_value)}</b><div class="account-muted">{escape(provider)}</div></div>
  </div>
  <div><div class="account-label">Status</div><div class="account-status">Connected</div></div>
  <div><div class="account-label">Last sync</div><div class="account-value">{escape(sync)}</div></div>
  <div><div class="account-label">Server</div><div class="account-value">{escape(server)} · Port {escape(port)}</div></div>
  <a class="account-arrow" href="#runSyncModal" target="_self">›</a>
</div>''')
    if not account_rows:
        account_rows.append('<div class="accounts-empty">No IMAP accounts connected yet.</div>')

    site_options = [
        '<label class="site-option select-all"><input id="siteSelectAll" type="checkbox"><span class="select-all-copy">Select all</span></label>'
    ]
    for site in SYNC_RETAILERS:
        site_options.append(
            f'<label class="site-option"><input class="site-choice" type="checkbox" name="site" value="{escape(site, quote=True)}"><span>{escape(site)}</span></label>'
        )
    site_dropdown = f'''
<details class="site-dropdown">
  <summary><span id="siteDropdownTitle">🌐 Select retailers</span><span class="site-summary-muted" id="siteSelectedText">None selected</span><span class="site-dropdown-caret">⌄</span></summary>
  <div class="site-menu">{''.join(site_options)}</div>
</details>'''

    remove_href = f'?view=Accounts&action=remove_account&account_id={quote(str(first_acc.get("id") or first_email))}' if accounts else '#accountsView'
    remove_button = f'<a class="sync-wide-btn sync-remove" href="{remove_href}" target="_self">🗑 Remove account</a>' if accounts else ''

    last_sync_big = "Ready" if last_sync != "Never" else "Never"
    connected_label = "Connected account" if connected_count == 1 else "Connected accounts"

    html = f'''
<div id="accountsView" class="app-view" style="display:{display}">
  <div class="accounts-shell">
    <div class="accounts-top">
      <div class="accounts-title"><h1>Accounts</h1><p>{connected_count} account{'s' if connected_count != 1 else ''}{notice_html}{error_html}</p></div>
      <div class="accounts-actions">
        <a class="accounts-icon-btn" href="#accountsView" target="_self">↻</a>
        <a class="accounts-run-btn" href="#runSyncModal" target="_self">↻ Run Sync</a>
      </div>
    </div>

    <div class="accounts-card accounts-overview">
      <h2>Overview</h2>
      <div class="accounts-metrics">
        <div class="account-metric"><div class="metric-ico">✉</div><div><div class="big">{connected_count}</div><div class="label">{connected_label}</div></div></div>
        <div class="account-metric"><div class="metric-ico">▣</div><div><div class="big">{len(orders_now)}</div><div class="label">Orders imported</div><div class="sub">Current saved orders</div></div></div>
        <div class="account-metric"><div class="metric-ico">↻</div><div><div class="big small-big">{escape(last_sync_big)}</div><div class="label">Last sync</div><div class="sub">{escape(last_sync)} · {escape(last_days)} days</div></div></div>
        <div class="account-metric"><div class="metric-ico">☑</div><div><div class="big green">Active</div><div class="label">Sync status</div><div class="sub">Manual sync ready</div></div></div>
      </div>
    </div>

    <div class="accounts-card accounts-connected">
      <div class="accounts-connected-head"><h2>Connected accounts</h2><a class="accounts-add-btn" href="#addImapModal" target="_self">＋ Add Custom IMAP</a></div>
      {''.join(account_rows)}
    </div>

    <div class="accounts-note">ⓘ Wrathship scans selected retailer emails for order confirmations and shipping updates. Already-known orders update their status.</div>
  </div>

  <div id="addImapModal" class="accounts-modal-backdrop">
    <form class="accounts-modal" method="get">
      <input type="hidden" name="view" value="Accounts"><input type="hidden" name="action" value="add_imap_account">
      <div class="acct-modal-head"><div class="acct-title-group"><div class="acct-modal-logo">🤖</div><div><h2>Add IMAP account</h2><div class="acct-modal-sub">Connect an inbox for order scraping.</div></div></div><a class="acct-close" href="#accountsView" target="_self">×</a></div>
      <label class="acct-form-label">Email</label><input class="acct-input" name="imap_email" type="email" placeholder="you@example.com" autocomplete="off" required>
      <label class="acct-form-label">IMAP Server</label><input class="acct-input" name="imap_server" value="imap.gmail.com" placeholder="imap.gmail.com" autocomplete="off" required>
      <label class="acct-form-label">Port</label><input class="acct-input" name="imap_port" value="993" inputmode="numeric" required>
      <label class="acct-form-label">App Password</label><input class="acct-input" name="imap_password" type="password" placeholder="xxxx xxxx xxxx xxxx" autocomplete="new-password" required>
      <div class="acct-modal-buttons"><a class="acct-cancel" href="#accountsView" target="_self">Cancel</a><button class="acct-submit" type="submit">Add account</button></div>
    </form>
  </div>

  <div id="editImapModal" class="accounts-modal-backdrop">
    <form class="accounts-modal" method="get">
      <input type="hidden" name="view" value="Accounts"><input type="hidden" name="action" value="edit_imap_account"><input type="hidden" name="account_id" value="{escape(first_id, quote=True)}">
      <div class="acct-modal-head"><div class="acct-title-group"><div class="acct-modal-logo">⚙</div><div><h2>Edit IMAP Settings</h2><div class="acct-modal-sub">Update the saved IMAP account settings.</div></div></div><a class="acct-close" href="#accountsView" target="_self">×</a></div>
      <label class="acct-form-label">Email</label><input class="acct-input" name="imap_email" type="email" value="{escape(first_email, quote=True) if first_acc else ''}" placeholder="you@example.com" autocomplete="off" required>
      <label class="acct-form-label">IMAP Server</label><input class="acct-input" name="imap_server" value="{escape(first_server, quote=True)}" placeholder="imap.gmail.com" autocomplete="off" required>
      <label class="acct-form-label">Port</label><input class="acct-input" name="imap_port" value="{escape(first_port, quote=True)}" inputmode="numeric" required>
      <label class="acct-form-label">App Password</label><input class="acct-input" name="imap_password" type="password" placeholder="Leave blank to keep current password" autocomplete="new-password">
      <div class="acct-modal-buttons"><a class="acct-cancel" href="#accountsView" target="_self">Cancel</a><button class="acct-submit" type="submit">Save settings</button></div>
    </form>
  </div>

  <div id="runSyncModal" class="accounts-modal-backdrop">
    <form class="accounts-modal sync" method="get">
      <input type="hidden" name="view" value="Accounts">
      <input type="hidden" name="action" value="run_custom_sync">
      <input type="hidden" name="sync_days" id="syncDaysValue" value="7">
      <div class="acct-modal-head"><div class="acct-title-group"><div class="acct-modal-logo">↻</div><div><h2>Run Sync</h2><div class="acct-modal-sub">Choose a time frame and retailers to scrape.</div></div></div><a class="acct-close" href="#accountsView" target="_self">×</a></div>
      <div class="sync-account-box"><div class="sync-account-left"><div class="db">▣</div><div><div class="sync-label">Syncing account</div><div class="sync-email">{escape(first_email)}</div></div></div><div class="sync-connected">Connected</div></div>

      <div class="sync-section-title">Time Frame</div>
      <div class="sync-radio-row">
        <button type="button" class="sync-day-btn" data-days="1">1 day</button>
        <button type="button" class="sync-day-btn active" data-days="7">7 days</button>
        <button type="button" class="sync-day-btn" data-days="30">30 days</button>
      </div>

      <div class="sync-section-title">Sites</div>
      {site_dropdown}

      <a class="sync-wide-btn" href="#editImapModal" target="_self">✉ Edit IMAP settings</a>
      {remove_button}
      <div class="acct-modal-buttons sticky"><a class="acct-cancel" href="#accountsView" target="_self">Cancel</a><button id="startSyncBtnV42" class="acct-submit" type="submit" disabled>Start sync</button></div>
    </form>
  </div>
</div>
'''
    # Important: Streamlit markdown treats 4-space-indented HTML lines as code blocks.
    # Strip line indentation before rendering so the Accounts page displays normally.
    html = "\n".join(line.strip() for line in html.splitlines() if line.strip())
    st.markdown(html, unsafe_allow_html=True)


def order_status_label(key: str, label: str) -> str:
    # Do not strip tracking icons here. display_status_label() already normalizes
    # labels for refresh, and API row updates pass icon labels too.
    return f'<span class="orders-status os-{escape(key)}">{escape(label)}</span>'


def order_carrier_label(carrier: str, tracking: str = "") -> str:
    tracking = str(tracking or "").strip()
    if not tracking or tracking == "—":
        c = "None"
    else:
        c = str(carrier or "Other").strip() or "Other"
    cls = c.lower().replace(" ", "-")
    return f'<span class="orders-carrier oc-{escape(cls)}">{escape(c)}</span>'


def order_tracking_mask(num: str) -> str:
    num = str(num or "").strip()
    if not num:
        return "—"
    if len(num) <= 14:
        return num
    return f"{num[:4]} {num[4:8]} {num[8:12]}…"


def order_location(row: dict) -> str:
    return escape(str(row.get("location") or "—"))


def order_eta(row: dict) -> str:
    return escape(str(row.get("est_delivery") or "—"))


def order_address(row: dict) -> str:
    line1 = escape(str(row.get("address_line1") or "—"))
    line2 = escape(str(row.get("address_line2") or ""))
    if line2:
        return f'<div class="orders-address-main">{line1}</div><div class="orders-sub">{line2}</div>'
    return f'<div class="orders-address-main">{line1}</div>'


def order_img_cell(url: str, emoji: str) -> str:
    if url:
        return f'<img class="orders-thumb" src="{escape(url)}" onerror="this.onerror=null;this.src=\'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%2264%22 height=%2264%22%3E%3Crect width=%2264%22 height=%2264%22 rx=%2212%22 fill=%22%230c2033%22/%3E%3Ctext x=%2232%22 y=%2230%22 text-anchor=%22middle%22 fill=%22%2338bdf8%22 font-size=%2212%22 font-family=%22Arial%22 font-weight=%22700%22%3EPKMN%3C/text%3E%3Ctext x=%2232%22 y=%2245%22 text-anchor=%22middle%22 fill=%22%23e5f4ff%22 font-size=%228%22 font-family=%22Arial%22%3EImage%3C/text%3E%3C/svg%3E\';">'
    return f'<div class="orders-thumb orders-thumb-f">{escape(emoji)}</div>'


def carrier_option_html(value: str, current: str) -> str:
    selected = " selected" if str(value) == str(current) else ""
    return f'<option value="{escape(value)}"{selected}>{escape(value)}</option>'


def render_edit_tracking_modal(edit_key: str, rows: list[dict], oq: str, ostatus: str, oretailer: str, view_name: str = "Orders", modal_prefix: str = "edit") -> str:
    # Render hidden modals for every row. The pencil button opens the matching modal
    # with a hash target, so opening it does not rerun/refresh Streamlit.
    modals = []
    for row in rows:
        row_id = f"{modal_prefix}-{row.get('hash', safe_key(row['key']))}"
        current_carrier = row.get("carrier") if row.get("carrier") not in {"", "Other", "Unknown Carrier"} else "Auto-detect"
        carrier_opts = "".join(carrier_option_html(c, current_carrier) for c in ["Auto-detect", "FedEx", "UPS", "USPS", "DHL", "OnTrac"])
        close_href = "#trackingView" if view_name == "Tracking" else "#ordersView"
        edit_key_value = row["key"]
        modals.append(f'''<div class="track-modal-backdrop" id="{escape(row_id)}">
<form class="track-modal" method="get" target="trackingSilentFrame" data-edit-silent-form="1">
<input type="hidden" name="view" value="{escape(view_name)}">
<input type="hidden" name="action" value="save_tracking">\n<input type="hidden" name="silent_tracking" value="1">
<input type="hidden" name="edit_key" value="{escape(edit_key_value)}">
<input type="hidden" name="q" value="{escape(oq)}">
<input type="hidden" name="status" value="{escape(ostatus)}">
<input type="hidden" name="retailer" value="{escape(oretailer)}">
<div class="track-modal-head"><h2>Edit Tracking Number</h2><a class="track-close" href="{close_href}" target="_self">&times;</a></div>
<label class="track-label">Tracking Number *</label>
<input class="track-input" name="tracking_number" value="{escape(row.get('tracking') or '')}" placeholder="123456789">
<label class="track-label">Carrier (auto-detected if blank)</label>
<select class="track-select" name="tracking_carrier">{carrier_opts}</select>
<label class="track-label">Title (optional)</label>
<input class="track-input" name="tracking_title" value="" placeholder="e.g. New keyboard, Mom's birthday gift">
<button class="track-save" type="submit">✎ Save Tracking</button>
</form>
</div>''')
    return "".join(modals)



def render_import_order_modal(oq: str, ostatus: str, oretailer: str, source_view: str = "Orders") -> str:
    carrier_opts = "".join(carrier_option_html(c, "Auto-detect") for c in ["Auto-detect", "FedEx", "UPS", "USPS", "DHL", "OnTrac", "Other"])
    source_view = source_view if source_view in {"Orders", "Tracking", "Dashboard"} else "Orders"
    modal_id = "tracking-import-modal" if source_view == "Tracking" else "orders-import-modal"
    close_href = "#trackingView" if source_view == "Tracking" else "#ordersView"
    return f"""<div class="track-modal-backdrop import-order-backdrop" id="{modal_id}">
<form class="track-modal import-order-modal" method="get" target="importSilentFrame" data-import-silent-form="1">
<input type="hidden" name="view" value="{escape(source_view)}">
<input type="hidden" name="source_view" value="{escape(source_view)}">
<input type="hidden" name="action" value="import_order">\n<input type="hidden" name="silent_import" value="1">
<input type="hidden" name="q" value="{escape(oq)}">
<input type="hidden" name="status" value="{escape(ostatus)}">
<input type="hidden" name="retailer" value="{escape(oretailer)}">
<div class="track-modal-head"><h2>Import Order</h2><a class="track-close" href="{close_href}" target="_self">&times;</a></div>
<label class="track-label">Product Name</label>
<input class="track-input" name="import_product_name" placeholder="Phantasmal Flames Pokémon Center Elite Trainer Box" required>
<label class="track-label">Order Number</label>
<input class="track-input" name="import_order_number" placeholder="67" required>
<label class="track-label">Carrier</label>
<select class="track-select" name="import_carrier">{carrier_opts}</select>
<label class="track-label">Tracking</label>
<input class="track-input" name="import_tracking" placeholder="123456789">
<label class="track-label">Address</label>
<textarea class="track-input track-textarea import-address-input" name="import_address" placeholder="Street address, Apt/Unit, City, State"></textarea>
<button class="track-save import-order-save" type="submit">⇧ Save Imported Order</button>
</form>
</div>"""


def render_orders_view():
    rows = normalize_orders(load_orders_raw(), load_deleted_orders())
    oq = qget("q", "").strip()
    ostatus = qget("status", "all") or "all"
    oretailer = qget("retailer", "All Retailers") or "All Retailers"
    edit_key = qget("edit", "")
    page_size = 10

    ofiltered = rows[:]
    if oq:
        needle = oq.lower()
        ofiltered = [
            r for r in ofiltered
            if needle in " ".join([
                r["item_name"], r["order_number"], r["tracking"], r["carrier"], r["status"],
                r["retailer"], r.get("address_line1", ""), r.get("address_line2", ""),
                r.get("location", ""), r.get("est_delivery", "")
            ]).lower()
        ]
    if ostatus != "all":
        ofiltered = [r for r in ofiltered if r["status_key"] == ostatus]
    if oretailer != "All Retailers":
        ofiltered = [r for r in ofiltered if r["retailer"] == oretailer]

    opages = max(21, math.ceil(len(ofiltered) / page_size))
    retailers = ["All Retailers"] + sorted({r["retailer"] for r in rows if r["retailer"]})
    retailer_opts = "".join(f'<option value="{escape(r)}"{" selected" if r == oretailer else ""}>{escape(r)}</option>' for r in retailers)
    status_opts = "".join(f'<option value="{escape(k)}"{" selected" if k == ostatus else ""}>{escape(STATUS_LABELS.get(k, k))}</option>' for k in STATUS_OPTIONS)

    rows_html = []
    for idx, r in enumerate(ofiltered):
        client_page = (idx // page_size) + 1
        track = order_tracking_mask(r["tracking"])
        if r["tracking"]:
            copy_btn = f'<button type="button" class="copybtn" title="Copy tracking number" onclick="navigator.clipboard.writeText(&quot;{escape(r["tracking"], quote=True)}&quot;);this.textContent=&quot;✓&quot;;setTimeout(()=>this.textContent=&quot;⧉&quot;,900)">⧉</button>'
            open_btn = f'<a class="order-open" target="_blank" href="{escape(tracking_url(r["tracking"], r["carrier"]))}" title="Open carrier tracking">↗</a>'
            refresh_btn = f'<a class="order-refresh" data-silent-tracking="1" target="trackingSilentFrame" href="?view=Orders&action=update_tracking&silent_tracking=1&track_key={quote(str(r["key"]))}&q={quote(oq)}&status={quote(ostatus)}&retailer={quote(oretailer)}" title="Update this row only">↻</a>'
        else:
            copy_btn = ""
            open_btn = '<span class="order-open disabled">↗</span>'
            refresh_btn = '<span class="order-refresh disabled">↻</span>'
        edit_href = f"#edit-{r.get('hash', safe_key(r['key']))}"
        trash_href = f'?view=Orders&remove={quote(str(r["key"]))}&page={client_page}&q={quote(oq)}&status={quote(ostatus)}&retailer={quote(oretailer)}'
        rows_html.append(f'''<tr class="orders-pgrow orders-pg-{client_page}" data-order-key="{escape(r["key"], quote=True)}" data-delete-ids="{escape(row_delete_tokens(r), quote=True)}" data-status="{escape(r["status_key"], quote=True)}" data-retailer="{escape(r["retailer"], quote=True)}" data-search="{escape(" ".join([r["item_name"], r["item_name"].replace("Pokémon", "Pokemon").replace("pokémon", "pokemon"), r["order_number"], r["tracking"], r["carrier"], r["status"], r.get("address_line1", ""), r.get("address_line2", ""), r["retailer"]]).lower(), quote=True)}">
<td><input class="orders-check rowcheck" type="checkbox" name="sel" value="{escape(r["key"])}"></td>
<td><div class="orders-prod">{order_img_cell(r["image_url"], r["emoji"])}<div style="min-width:0"><div class="orders-name">{escape(r["item_name"])}</div><div class="orders-sub">Order: {escape(r["order_number"])}</div></div></div></td>
<td>{order_address(r)}</td>
<td><span class="orders-track">{escape(track)}{copy_btn}</span></td>
<td>{order_carrier_label(r["carrier"], r["tracking"])}</td>
<td>{order_status_label(r["status_key"], r["status"])}</td>
<td class="orders-muted">{order_location(r)}</td>
<td class="orders-muted">{order_eta(r)}</td>
<td><div class="order-row-actions"><a class="order-edit" href="{edit_href}" target="_self">✎</a>{refresh_btn}{open_btn}<a class="order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self">🗑</a></div></td>
</tr>''')

    if not rows_html:
        rows_html.append('<tr class="orders-pgrow orders-pg-1"><td colspan="9" class="orders-empty">No orders match these filters.</td></tr>')

    for cp in range(1, opages + 1):
        shown_on_page = max(0, min(page_size, len(ofiltered) - ((cp - 1) * page_size)))
        for _ in range(max(0, page_size - shown_on_page)):
            rows_html.append(f'''<tr class="orders-pgrow orders-pg-{cp} orders-filler-row">
<td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td>
</tr>''')

    def page_window(cp: int):
        if opages <= 5:
            return list(range(1, opages + 1))
        if cp <= 3:
            return [1, 2, 3, 4, 5]
        if cp >= opages - 2:
            return list(range(opages - 4, opages + 1))
        return [cp - 2, cp - 1, cp, cp + 1, cp + 2]

    pager_sets, showing_msgs = [], []
    for cp in range(1, opages + 1):
        prev_page, next_page = max(1, cp - 1), min(opages, cp + 1)
        parts = [
            f'<label class="orders-page-btn" for="odpg1">«</label>',
            f'<label class="orders-page-btn" for="odpg{prev_page}">‹</label>',
        ]
        for n in page_window(cp):
            active = " active" if n == cp else ""
            parts.append(f'<label class="orders-page-btn{active}" for="odpg{n}">{n}</label>')
        parts.extend([
            f'<label class="orders-page-btn" for="odpg{next_page}">›</label>',
            f'<label class="orders-page-btn" for="odpg{opages}">»</label>',
        ])
        active_set = " orders-set-1" if cp == 1 else ""
        pager_sets.append(f'<div class="orders-pager-set orders-set-{cp}{active_set}">{"".join(parts)}</div>')
        msg_start = (cp - 1) * page_size + 1
        msg_end = min(cp * page_size, len(ofiltered))
        if msg_start > len(ofiltered):
            msg_start = 0
            msg_end = 0
        active_msg = " orders-msg-1" if cp == 1 else ""
        showing_msgs.append(f'<span class="orders-showing-msg orders-msg-{cp}{active_msg}">Showing {msg_start} to {msg_end} of {len(ofiltered):,} orders</span>')

    anchors = "".join([f'<input class="orders-page-radio" type="radio" name="orders_page_radio" id="odpg{i}"{" checked" if i == 1 else ""}>' for i in range(1, opages + 1)])
    css = "".join([
        f'#odpg{i}:checked ~ .orders-card tbody .orders-pgrow{{display:none}}'
        f'#odpg{i}:checked ~ .orders-card tbody .orders-pg-{i}{{display:table-row}}'
        f'#odpg{i}:checked ~ .orders-footer .orders-pager-set{{display:none}}'
        f'#odpg{i}:checked ~ .orders-footer .orders-set-{i}{{display:flex}}'
        f'#odpg{i}:checked ~ .orders-footer .orders-showing-msg{{display:none}}'
        f'#odpg{i}:checked ~ .orders-footer .orders-msg-{i}{{display:block}}'
        for i in range(1, opages + 1)
    ])

    modal_html = render_edit_tracking_modal(edit_key, rows, oq, ostatus, oretailer, "Orders", "edit") + render_import_order_modal(oq, ostatus, oretailer, "Orders")
    notice_text = st.session_state.pop("tracking_notice", "")
    error_text = st.session_state.pop("tracking_error", "")
    notice_html = ""
    if notice_text:
        notice_html = f'<span class="orders-count" style="color:#4ade80;margin-left:10px">✅ {escape(str(notice_text))}</span>'
    elif error_text:
        notice_html = f'<span class="orders-count" style="color:#ff5b6d;margin-left:10px">⚠️ {escape(str(error_text))}</span>'
    orders_display = "block" if current_view == "Orders" else "none"
    orders_search_js = r"""

"""

    html = f'''<div id="ordersView" class="app-view" style="display:{orders_display}">
<iframe name="trackingSilentFrame" id="trackingSilentFrame" style="display:none;width:0;height:0;border:0;"></iframe>
<div class="orders-shell">
<form method="get">
<input type="hidden" name="view" value="Orders">
<input type="hidden" name="silent_tracking" value="1">
<div class="orders-top">
<div class="orders-title"><h1>Orders</h1><span class="orders-count">{len(rows):,} orders</span>{notice_html}</div>
<div class="orders-actions">
<select id="ordersRetailerFilter" name="orders_retailer_only" onchange="window.__wrathOrdersSearch&&window.__wrathOrdersSearch();">{retailer_opts}</select>
<select id="ordersStatusFilter" name="orders_status_only" onchange="window.__wrathOrdersSearch&&window.__wrathOrdersSearch();">{status_opts}</select>
<a class="orders-import" href="#orders-import-modal" target="_self">⇧ Import Order</a>
<button class="orders-refresh" data-silent-tracking="1" formtarget="trackingSilentFrame" onclick="this.dataset.labelDefault='↻ Update All Tracking';this.dataset.oldText='↻ Update All Tracking';this.classList.add('tracking-busy');this.textContent='Updating...';this.setAttribute('formtarget','trackingSilentFrame');if(this.form)this.form.setAttribute('target','trackingSilentFrame');return true;" name="action" value="refresh_tracking">↻ Update All Tracking</button>
<button class="orders-remove-selected" name="action" value="remove_selected">🗑 Remove Selected</button>
</div></div>
<div class="orders-search"><span>⌕</span><input id="ordersSearchInput" name="orders_search_only" value="{escape(oq)}" autocomplete="new-password" autocorrect="off" autocapitalize="off" spellcheck="false" onkeydown="if(event.key==='Enter'){{event.preventDefault();return false;}}" oninput="window.__wrathOrdersSearch&&window.__wrathOrdersSearch(this.value);" placeholder="Search by product, order #, tracking #, carrier, status, location, or address..."><button class="orders-search-submit" type="button" style="display:none">Search</button></div>
{anchors}
<style>{css}</style>
<div class="orders-card"><table class="orders-table">
<colgroup><col style="width:3%"><col style="width:25%"><col style="width:13%"><col style="width:13%"><col style="width:8%"><col style="width:12%"><col style="width:10%"><col style="width:9%"><col style="width:7%"></colgroup>
<thead><tr><th><input class="orders-check" type="checkbox" onclick="this.closest('table').querySelectorAll('.rowcheck').forEach(c=>c.checked=this.checked)"></th><th>Product</th><th>Address</th><th>Tracking</th><th>Carrier</th><th>Status</th><th>Location</th><th>Est. Delivery</th><th>Actions</th></tr></thead>
<tbody>{"".join(rows_html)}</tbody>
</table></div>
<div class="orders-footer"><div>{"".join(showing_msgs)}</div><div class="orders-pager">{"".join(pager_sets)}</div></div>
</form></div>{modal_html}</div>'''
    st.markdown(html, unsafe_allow_html=True)

    components.html("""
<script>
(function(){

  function injectFinalCss(){
    const d = getDoc(); if(!d) return;
    if(d.getElementById('wrath-v9-final-css')) return;
    const css = `
[data-testid="stAppViewContainer"] .block-container{padding:0!important;max-width:100%!important;}
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{position:fixed!important;left:292px!important;right:18px!important;bottom:0!important;overflow-y:auto!important;overflow-x:hidden!important;z-index:1!important;padding:0 0 28px 0!important;margin:0!important;transform:none!important;pointer-events:auto!important;}
#dashboardView,#ordersView,#trackingView{top:28px!important;}
#accountsView,#settingsView,#insightsView{top:58px!important;}
#dashboardView .shell,#ordersView .orders-shell,#trackingView .tracking-shell,#accountsView .accounts-shell,#settingsView .settings-shell,#insightsView .insights-shell{margin-top:0!important;margin-left:auto!important;margin-right:auto!important;transform:none!important;top:auto!important;}
#dashboardView .shell,#ordersView .orders-shell,#trackingView .tracking-shell,#insightsView .insights-shell{max-width:1668px!important;min-height:auto!important;}
#dashboardView .shell{padding-bottom:22px!important;}
#ordersView .orders-shell,#trackingView .tracking-shell{min-height:auto!important;}
#accountsView .accounts-shell,#settingsView .settings-shell{min-height:auto!important;padding-top:0!important;}
#settingsView .settings-card{min-height:auto!important;}
.fixed-side{z-index:999999!important;pointer-events:auto!important;}
.fixed-side .nav-item{cursor:pointer!important;pointer-events:auto!important;}
.fixed-side .nav-item,.fixed-side .nav-item *{text-decoration:none!important;}
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{display:none;}
.insights-shell{max-width:1668px;border:1px solid #17314e;border-radius:14px;background:rgba(4,13,24,.55);padding:30px 38px;color:#f8fbff;}
.insights-shell h1{margin:0 0 12px;font-size:32px;font-weight:950;}
.insights-shell p{margin:0 0 18px;color:#9fb0c8;font-weight:700;}
.insights-card{border:1px solid #17314e;border-radius:14px;background:#071524;padding:22px;color:#a9bdd6;font-weight:800;}
#trackingView th:nth-child(9),#trackingView td:nth-child(9){width:17%!important;min-width:230px!important;text-align:center!important;}
#trackingView .tracking-actions{display:flex!important;align-items:center!important;justify-content:center!important;gap:16px!important;min-width:210px!important;padding:0 8px!important;}
#trackingView .tracking-action{width:34px!important;height:34px!important;min-width:34px!important;border-radius:12px!important;display:inline-flex!important;align-items:center!important;justify-content:center!important;text-decoration:none!important;font-size:15px!important;font-weight:950!important;line-height:1!important;box-shadow:inset 0 0 0 1px rgba(255,255,255,.045),0 6px 16px rgba(0,0,0,.18)!important;}
#trackingView .tracking-edit{background:rgba(0,111,217,.22)!important;border-color:#0b8fff!important;color:#38bdf8!important;}
#trackingView .tracking-refresh{background:rgba(0,152,112,.18)!important;border-color:#10b981!important;color:#38f2aa!important;}
#trackingView .tracking-open{background:rgba(64,86,114,.18)!important;border-color:#244260!important;color:#cbd5e1!important;}
#trackingView .tracking-trash{background:rgba(168,28,46,.18)!important;border-color:#e11d48!important;color:#ff4d66!important;}
#trackingView .tracking-action.disabled{opacity:.33!important;filter:saturate(.55)!important;pointer-events:none!important;}
#trackingView .tracking-tab.active{background:linear-gradient(90deg,#0b58d8,#126cff)!important;border-color:#1685ff!important;color:#fff!important;}
#trackingView .tracking-refresh-all{background:linear-gradient(135deg,#0b72ff,#126cff)!important;border-color:#1685ff!important;color:#fff!important;}
#trackingView .tracking-import{background:#07111d!important;border-color:#244260!important;color:#f8fbff!important;}
#trackingView .tracking-btn-icon{display:inline-flex!important;align-items:center!important;justify-content:center!important;margin-right:8px!important;vertical-align:middle!important;}
#trackingView .tracking-btn-icon svg{width:16px!important;height:16px!important;stroke:currentColor!important;}

/* Calendar right panel + naked month arrows */
#trackingView .calendar-nav{
  background:transparent!important;
  border:0!important;
  box-shadow:none!important;
  color:#dbeafe!important;
  width:22px!important;
  height:22px!important;
  min-width:22px!important;
  padding:0!important;
  border-radius:0!important;
  font-size:24px!important;
  line-height:1!important;
}
#trackingView .calendar-nav:hover{
  background:transparent!important;
  border:0!important;
  color:#ffffff!important;
}
#trackingView .tracking-calendar-orders{
  padding:26px 24px!important;
}
#trackingView .calendar-order-card{
  min-height:66px!important;
  border:1px solid #1b314b!important;
  border-radius:10px!important;
  background:rgba(4,13,22,.72)!important;
  grid-template-columns:50px minmax(0,1fr) auto!important;
  gap:12px!important;
  padding:12px 14px!important;
  margin-bottom:10px!important;
}
#trackingView .calendar-order-img,
#trackingView .calendar-order-fallback{
  width:42px!important;
  height:42px!important;
  border-radius:8px!important;
}
#trackingView .calendar-order-title{
  font-size:14px!important;
  font-weight:900!important;
}
#trackingView .calendar-order-meta{
  font-size:11px!important;
  margin-top:4px!important;
}
#trackingView .calendar-order-status{
  height:22px!important;
  border-radius:6px!important;
  padding:0 8px!important;
  font-size:10px!important;
}
#trackingView .calendar-empty{
  display:none!important;
}


/* Calendar tab size fix: match compact reference layout */
#trackingView .tracking-calendar-panel{
  margin-top:12px!important;
}
#trackingView .tracking-calendar-layout{
  display:grid!important;
  grid-template-columns:280px minmax(0,1fr)!important;
  gap:18px!important;
  min-height:590px!important;
  align-items:stretch!important;
}
#trackingView .tracking-calendar-card{
  width:280px!important;
  max-width:280px!important;
  min-width:280px!important;
  padding:18px 18px 20px!important;
  border-radius:12px!important;
  height:fit-content!important;
}
#trackingView .tracking-calendar-orders{
  min-height:590px!important;
  padding:28px 26px!important;
  border-radius:12px!important;
}
#trackingView .tracking-calendar-head{
  margin-bottom:18px!important;
}
#trackingView .calendar-title{
  font-size:15px!important;
  font-weight:900!important;
}
#trackingView .calendar-nav{
  width:30px!important;
  height:30px!important;
  border-radius:9px!important;
  font-size:22px!important;
}
#trackingView .calendar-weekdays{
  gap:4px!important;
  margin-bottom:7px!important;
  font-size:12px!important;
}
#trackingView .calendar-grid{
  gap:4px!important;
}
#trackingView .calendar-day{
  height:28px!important;
  min-width:0!important;
  border-radius:6px!important;
  font-size:13px!important;
  padding:0!important;
}
#trackingView .calendar-day.has-delivery:after{
  bottom:2px!important;
  width:4px!important;
  height:4px!important;
}
#trackingView .calendar-legend{
  margin-top:16px!important;
  font-size:12px!important;
}
#trackingView .legend-dot{
  width:9px!important;
  height:9px!important;
}
@media(max-width:1250px){
  #trackingView .tracking-calendar-layout{
    grid-template-columns:280px minmax(0,1fr)!important;
  }
  #trackingView .tracking-calendar-card{
    max-width:280px!important;
  }
}


/* Tracking status chips: forced colors/order style */
#trackingView .tracking-stats .tracking-chip{
  background:#050b13!important;
  border-width:1px!important;
  border-style:solid!important;
  box-shadow:none!important;
}
#trackingView .tracking-stats .tracking-chip b,
#trackingView .tracking-stats .tracking-chip span{
  color:inherit!important;
}
#trackingView .tracking-stats .tracking-chip.tc-label{
  border-color:#0b73ff!important;
  color:#3b8cff!important;
  background:rgba(11,115,255,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-transit{
  border-color:#b96c00!important;
  color:#ffb21a!important;
  background:rgba(185,108,0,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-out{
  border-color:#24a4ff!important;
  color:#6ec8ff!important;
  background:rgba(36,164,255,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-delivered{
  border-color:#008f64!important;
  color:#00d989!important;
  background:rgba(0,143,100,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-lost{
  border-color:#d51d45!important;
  color:#ff3b66!important;
  background:rgba(213,29,69,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-nodata{
  display:none!important;
}
#trackingView .tracking-stats .tracking-chip.active{
  background:inherit!important;
  box-shadow:none!important;
}

@media(max-height:820px){#dashboardView,#ordersView,#trackingView{top:22px!important;}#accountsView,#settingsView,#insightsView{top:46px!important;}}
`;
    const style = d.createElement('style');
    style.id = 'wrath-v9-final-css';
    style.textContent = css;
    d.head.appendChild(style);
  }

  function ensureInsightsView(){
    const d = getDoc(); if(!d) return;
    if(d.getElementById('insightsView')) return;
    const el = d.createElement('div');
    el.id = 'insightsView';
    el.className = 'app-view';
    el.style.display = 'none';
    el.innerHTML = '<div class="insights-shell"><h1>Insights</h1><p>Insights dashboard placeholder.</p><div class="insights-card">Insights content can be added here later.</div></div>';
    d.body.appendChild(el);
  }
  const doc = window.parent.document;

  function wrathOrdersSearchText(value){
    try{
      return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    }catch(e){
      return String(value || '').toLowerCase();
    }
  }

  function wrathSaveSearch(key, value){
    const v = String(value || '');
    try{
      window.parent.__wrathSearchCache = window.parent.__wrathSearchCache || {};
      window.parent.__wrathSearchCache[key] = v;
    }catch(e){}
    try{ window.parent.localStorage.setItem(key, v); }catch(e){}
    try{ window.parent.sessionStorage.setItem(key, v); }catch(e){}
  }

  function wrathLoadSearch(key){
    try{
      if(window.parent.__wrathSearchCache && window.parent.__wrathSearchCache[key] !== undefined){
        return String(window.parent.__wrathSearchCache[key] || '');
      }
    }catch(e){}
    try{
      const v = window.parent.localStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    try{
      const v = window.parent.sessionStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    return '';
  }

  function getOrdersScope(){
    return doc.querySelector('#ordersView');
  }

  function ensureSearchMessage(scope){
    let custom = scope.querySelector('.orders-search-showing');
    if(!custom){
      const msgWrap = scope.querySelector('.orders-footer > div:first-child');
      if(!msgWrap) return null;
      custom = doc.createElement('span');
      custom.className = 'orders-search-showing';
      custom.style.display = 'none';
      msgWrap.appendChild(custom);
    }
    return custom;
  }

  window.parent.__wrathOrdersSearch = function(value){
    const scope = getOrdersScope();
    if(!scope) return;

    const input = scope.querySelector('#ordersSearchInput');
    const retailerSel = scope.querySelector('#ordersRetailerFilter');
    const statusSel = scope.querySelector('#ordersStatusFilter');

    if(value !== undefined && input && input.value !== value){
      input.value = value;
    }

    const q = wrathOrdersSearchText((input && input.value) || value || '').trim();
    const retailer = String((retailerSel && retailerSel.value) || 'All Retailers');
    const status = String((statusSel && statusSel.value) || 'all');

    const rows = Array.from(scope.querySelectorAll('tbody tr.orders-pgrow:not(.orders-filler-row)'));
    const fillers = Array.from(scope.querySelectorAll('tbody tr.orders-filler-row'));
    const pager = scope.querySelector('.orders-pager');
    const normalMsgs = Array.from(scope.querySelectorAll('.orders-showing-msg'));
    const customMsg = ensureSearchMessage(scope);
    const isFiltering = !!q || retailer !== 'All Retailers' || status !== 'all';

    if(!isFiltering){
      scope.classList.remove('orders-searching');
      rows.forEach(r => {
        r.classList.remove('orders-hidden');
        r.style.display = '';
      });
      fillers.forEach(r => {
        r.style.display = '';
      });
      if(pager) pager.style.display = '';
      normalMsgs.forEach(m => m.style.display = '');
      if(customMsg) customMsg.style.display = 'none';

      try{
        const checked = scope.querySelector('.orders-page-radio:checked');
        const m = checked && checked.id.match(/odpg(\\d+)/);
        if(window.parent.showOrdersPage) window.parent.showOrdersPage(m ? m[1] : 1);
      }catch(e){}
      return;
    }

    scope.classList.add('orders-searching');
    let matched = 0;
    rows.forEach(r => {
      const hay = wrathOrdersSearchText(r.getAttribute('data-search') || '');
      const rowRetailer = String(r.getAttribute('data-retailer') || '');
      const rowStatus = String(r.getAttribute('data-status') || '');

      const okSearch = !q || hay.indexOf(q) !== -1;
      const okRetailer = retailer === 'All Retailers' || rowRetailer === retailer;
      const okStatus = status === 'all' || rowStatus === status;
      const ok = okSearch && okRetailer && okStatus && !r.classList.contains('client-deleted-row');

      r.classList.toggle('orders-hidden', !ok);
      r.style.setProperty('display', ok ? 'table-row' : 'none', 'important');
      if(ok) matched++;
    });

    fillers.forEach(r => { r.style.setProperty('display', 'none', 'important'); });
    if(pager) pager.style.display = 'none';
    normalMsgs.forEach(m => m.style.display = 'none');
    if(customMsg){
      customMsg.textContent = matched ? `Showing 1 to ${matched} of ${matched} matching orders` : 'No matching orders';
      customMsg.style.display = 'block';
    }
  };


  function bindSilentTrackingButtons(){
    const scope = getOrdersScope();
    if(!scope || scope.__wrathSilentTrackingBound) return;
    scope.__wrathSilentTrackingBound = true;

    scope.addEventListener('click', function(e){
      const btn = e.target.closest && e.target.closest('[data-silent-tracking="1"]');
      if(!btn) return;

      try{
        const frame = doc.getElementById('trackingSilentFrame');
        if(frame){
          if(btn.tagName === 'A') btn.setAttribute('target', 'trackingSilentFrame');
          if(btn.tagName === 'BUTTON') btn.setAttribute('formtarget', 'trackingSilentFrame');
        }
      }catch(err){}

      btn.classList.add('tracking-busy');
      if(btn.tagName === 'BUTTON'){
        const defaultLabel = (btn.classList.contains('tracking-refresh-all') || btn.classList.contains('orders-refresh')) ? '↻ Update All Tracking' : '↻ Update All';
        btn.dataset.labelDefault = btn.dataset.labelDefault || defaultLabel;
        btn.dataset.oldText = btn.dataset.oldText || btn.dataset.labelDefault || btn.textContent || defaultLabel;
        btn.textContent = 'Updating...';
        setTimeout(function(){
          try{
            btn.classList.remove('tracking-busy');
            btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || defaultLabel;
          }catch(err){}
        }, 3200);
      }else{
        setTimeout(function(){
          try{ btn.classList.remove('tracking-busy'); }catch(err){}
        }, 3200);
      }
    }, true);
  }

  function bindSearch(){
    const scope = getOrdersScope();
    if(!scope) return;

    const input = scope.querySelector('#ordersSearchInput');
    const retailerSel = scope.querySelector('#ordersRetailerFilter');
    const statusSel = scope.querySelector('#ordersStatusFilter');

    if(input && !input.__wrathSearchBound){
      input.__wrathSearchBound = true;
      input.setAttribute('autocomplete', 'new-password');
      input.setAttribute('aria-autocomplete', 'none');

      try{
        const saved = wrathLoadSearch('wrath_orders_search_value');
        if(saved && !input.value) input.value = saved;
      }catch(e){}

      input.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){
          e.preventDefault();
          e.stopPropagation();
          return false;
        }
      }, true);

      input.addEventListener('input', function(e){
        e.preventDefault();
        wrathSaveSearch('wrath_orders_search_value', input.value || '');
        window.parent.__wrathOrdersSearch(input.value);
      }, true);

      input.addEventListener('blur', function(){
        // Save only; do not rewrite the input, so it does not flicker.
        wrathSaveSearch('wrath_orders_search_value', input.value || '');
      }, true);
    }

    [retailerSel, statusSel].forEach(function(el){
      if(el && !el.__wrathOrdersFilterBound){
        el.__wrathOrdersFilterBound = true;
        el.addEventListener('change', function(e){
          e.preventDefault();
          e.stopPropagation();
          window.parent.__wrathOrdersSearch();
          return false;
        }, true);
      }
    });

    window.parent.__wrathOrdersSearch();
  }


  bindSearch();
  bindSilentTrackingButtons();
  setTimeout(bindSearch, 250);
  setTimeout(bindSilentTrackingButtons, 250);
  setTimeout(bindSearch, 800);
  setTimeout(bindSilentTrackingButtons, 800);
})();
</script>
""", height=0)



def tracking_bucket(row: dict) -> str:
    text = " ".join([
        str(row.get("status") or ""),
        str(row.get("raw_status") or ""),
        str(row.get("tracking") or ""),
        str(row.get("location") or ""),
        str(row.get("est_delivery") or ""),
    ]).lower()
    if not str(row.get("tracking") or "").strip():
        return "no_data"
    if "lost" in text or "exception" in text or "failure" in text or "issue" in text:
        return "lost"
    if "delivered" in text:
        return "delivered"
    if "out for delivery" in text:
        return "out_for_delivery"
    if "label" in text or "pre_transit" in text or "pre-transit" in text:
        return "label_created"
    if "transit" in text or "on the way" in text or "shipped" in text:
        return "in_transit"
    return "no_data"


def tracking_description(row: dict) -> str:
    raw = str(row.get("raw_status") or row.get("status") or "").strip()
    raw = re.sub(r"^[^A-Za-z0-9]+", "", raw).strip()
    if not raw or raw in {"—", "None"}:
        raw = "No Data" if not row.get("tracking") else "Tracking available"
    return escape(raw)


def render_tracking_view():
    all_rows = normalize_orders(load_orders_raw(), load_deleted_orders())
    # Tracking tab shows only orders that already have a tracking number.
    rows = [r for r in all_rows if str(r.get("tracking") or "").strip()]
    tq = qget("q", "").strip()
    tretailer = qget("retailer", "All Retailers") or "All Retailers"

    filtered = rows[:]
    if tq:
        needle = tq.lower().replace("pokémon", "pokemon")
        filtered = [
            r for r in filtered
            if needle in " ".join([
                r["item_name"], r["item_name"].replace("Pokémon", "Pokemon").replace("pokémon", "pokemon"),
                r["order_number"], r["tracking"], r["carrier"], r["status"], r["retailer"],
                r.get("location", ""), r.get("est_delivery", ""), r.get("address_line1", ""), r.get("address_line2", "")
            ]).lower()
        ]
    if tretailer != "All Retailers":
        filtered = [r for r in filtered if r["retailer"] == tretailer]

    buckets = {"delivered": 0, "out_for_delivery": 0, "in_transit": 0, "label_created": 0, "lost": 0, "no_data": 0}
    for r in rows:
        b = tracking_bucket(r)
        buckets[b] = buckets.get(b, 0) + 1

    retailer_opts = "".join(f'<option value="{escape(r)}"{" selected" if r == tretailer else ""}>{escape(r)}</option>' for r in RETAILERS)
    stats_html = f'''
<div class="tracking-stats">
  <button type="button" class="tracking-chip tc-label" data-track-filter="label_created"><b>{buckets["label_created"]}</b><span>Label Created</span></button>
  <button type="button" class="tracking-chip tc-transit" data-track-filter="in_transit"><b>{buckets["in_transit"]}</b><span>In Transit</span></button>
  <button type="button" class="tracking-chip tc-out" data-track-filter="out_for_delivery"><b>{buckets["out_for_delivery"]}</b><span>Out for Delivery</span></button>
  <button type="button" class="tracking-chip tc-delivered" data-track-filter="delivered"><b>{buckets["delivered"]}</b><span>Delivered</span></button>
  <button type="button" class="tracking-chip tc-lost" data-track-filter="lost"><b>{buckets["lost"]}</b><span>Lost In Transit</span></button>
</div>'''

    calendar_orders = []
    for r in rows:
        delivery_dt = parse_date(r.get("est_delivery"))
        if delivery_dt == datetime.min or delivery_dt.year < 2024:
            continue
        addr = " ".join([str(r.get("address_line1") or "").strip(), str(r.get("address_line2") or "").strip()]).strip() or "—"
        calendar_orders.append({
            "date": delivery_dt.strftime("%Y-%m-%d"),
            "dateLabel": delivery_dt.strftime("%A, %B %d, %Y").replace(" 0", " "),
            "item": str(r.get("item_name") or "Product"),
            "retailer": str(r.get("retailer") or "Unknown"),
            "order": str(r.get("order_number") or "—"),
            "tracking": str(r.get("tracking") or ""),
            "carrier": str(r.get("carrier") or "Other"),
            "status": str(r.get("status") or "—"),
            "qty": str(r.get("quantity") or ""),
            "bucket": tracking_bucket(r),
            "location": str(r.get("location") or "—"),
            "eta": str(r.get("est_delivery") or "—"),
            "address": addr,
            "image": str(r.get("image_url") or ""),
            "emoji": str(r.get("emoji") or "📦"),
        })
    calendar_data_attr = escape(json.dumps(calendar_orders, ensure_ascii=False), quote=True)

    calendar_dates = sorted({str(o.get("date") or "") for o in calendar_orders if o.get("date")})
    now_dt = datetime.now()
    tracking_panel = str(qget("panel", "live") or "live").strip().lower()
    if tracking_panel not in {"live", "calendar"}:
        tracking_panel = "live"

    selected_date_raw = str(qget("cal_date", "") or "").strip()
    selected_dt = parse_date(selected_date_raw) if selected_date_raw else now_dt
    if selected_dt == datetime.min:
        selected_dt = now_dt

    month_raw = str(qget("cal_month", "") or "").strip()
    month_match = re.match(r"^(\d{4})-(\d{1,2})$", month_raw)
    if month_match:
        calendar_year = int(month_match.group(1))
        calendar_month = max(1, min(12, int(month_match.group(2))))
    else:
        calendar_year = selected_dt.year
        calendar_month = selected_dt.month

    min_month_dt = datetime(now_dt.year, now_dt.month, 1)
    max_month_dt = datetime(2028, 12, 1)
    current_month_dt = datetime(calendar_year, calendar_month, 1)
    if current_month_dt < min_month_dt:
        current_month_dt = min_month_dt
    if current_month_dt > max_month_dt:
        current_month_dt = max_month_dt
    calendar_year, calendar_month = current_month_dt.year, current_month_dt.month

    # If the selected date is not in the displayed month, select today for the current month
    # or the 1st for other months. This makes every date clickable via real links.
    if selected_dt.year != calendar_year or selected_dt.month != calendar_month:
        if calendar_year == now_dt.year and calendar_month == now_dt.month:
            selected_dt = now_dt
        else:
            selected_dt = datetime(calendar_year, calendar_month, 1)

    calendar_initial_date = selected_dt.strftime("%Y-%m-%d")

    def _clean_calendar_status(status: str) -> str:
        return re.sub(r"^(✅|🚚|🏷️|📦)\s*", "", str(status or "On the Way")).strip() or "On the Way"

    def _calendar_retailer_class(retailer: str) -> str:
        r = str(retailer or "").lower()
        if "pok" in r and "center" in r:
            return "retailer-pokemon-center"
        if "target" in r:
            return "retailer-target"
        if "walmart" in r:
            return "retailer-walmart"
        if "best buy" in r:
            return "retailer-best-buy"
        if "sam" in r:
            return "retailer-sams-club"
        if "costco" in r:
            return "retailer-costco"
        if "amazon" in r:
            return "retailer-amazon"
        if "nike" in r:
            return "retailer-nike"
        if "shopify" in r:
            return "retailer-shopify"
        if "crunchyroll" in r:
            return "retailer-crunchyroll"
        return "retailer-default"

    def _calendar_carrier_class(carrier: str) -> str:
        c = str(carrier or "").lower()
        if "fedex" in c:
            return "carrier-fedex"
        if "ups" in c:
            return "carrier-ups"
        if "usps" in c:
            return "carrier-usps"
        return "carrier-default"

    def _calendar_status_class(status: str) -> str:
        s = str(status or "").lower()
        if "deliver" in s and "out" not in s:
            return "status-delivered"
        if "out for delivery" in s:
            return "status-out"
        if "lost" in s or "exception" in s:
            return "status-lost"
        return "status-transit"

    def _calendar_order_card_html(o: dict) -> str:
        image = str(o.get("image") or "").strip()
        emoji = str(o.get("emoji") or "📦")
        if image:
            image_html = f'<img class="calendar-order-img" src="{escape(image)}" onerror="this.onerror=null;this.outerHTML=&quot;&lt;div class=\\&quot;calendar-order-fallback\\&quot;&gt;{escape(emoji)}&lt;/div&gt;&quot;">'
        else:
            image_html = f'<div class="calendar-order-fallback">{escape(emoji)}</div>'

        retailer = str(o.get("retailer") or "Unknown")
        carrier = str(o.get("carrier") or "Carrier")
        qty = str(o.get("qty") or "").strip()
        qty_html = f'<span class="calendar-order-qty">Qty x{escape(qty)}</span>' if qty else ""
        status_clean = _clean_calendar_status(str(o.get("status") or "On the Way"))

        return f'''<div class="calendar-order-card">
{image_html}
<div class="calendar-order-main">
  <div class="calendar-order-title">{escape(str(o.get("item") or "Product"))}</div>
  <div class="calendar-order-badges">
    <span class="calendar-retailer-badge {_calendar_retailer_class(retailer)}">{escape(retailer)}</span>
    <span class="calendar-carrier-badge {_calendar_carrier_class(carrier)}">{escape(carrier)}</span>
  </div>
</div>
<div class="calendar-order-right">{qty_html}<span class="calendar-order-status {_calendar_status_class(status_clean)}">{escape(status_clean)}</span></div>
</div>'''


    calendar_initial_orders = [o for o in calendar_orders if str(o.get("date") or "") == calendar_initial_date]
    calendar_initial_cards_html = "".join(_calendar_order_card_html(o) for o in calendar_initial_orders)
    if calendar_initial_orders:
        calendar_initial_title = str(calendar_initial_orders[0].get("dateLabel") or calendar_initial_date)
        calendar_initial_sub = f'{len(calendar_initial_orders)} package{"s" if len(calendar_initial_orders) != 1 else ""} expected ({len(calendar_initial_orders)} product{"s" if len(calendar_initial_orders) != 1 else ""})'
    else:
        calendar_initial_title = selected_dt.strftime("%A, %B %d, %Y").replace(" 0", " ")
        calendar_initial_sub = "No Packages Expected"
        calendar_initial_cards_html = ""

    delivery_count_by_date = {}
    for o in calendar_orders:
        dkey = str(o.get("date") or "")
        if dkey:
            delivery_count_by_date[dkey] = delivery_count_by_date.get(dkey, 0) + 1

    def _calendar_href(panel: str = "calendar", *, y: int | None = None, m: int | None = None, dkey: str | None = None) -> str:
        y = calendar_year if y is None else y
        m = calendar_month if m is None else m
        dkey = calendar_initial_date if dkey is None else dkey
        return (
            f'?view=Tracking&panel={quote(panel)}'
            f'&cal_month={quote(f"{y:04d}-{m:02d}")}'
            f'&cal_date={quote(dkey)}'
            f'&retailer={quote(tretailer)}'
            f'&q={quote(tq)}'
            '#trackingView'
        )

    live_panel_display = "" if tracking_panel == "live" else "none"
    calendar_panel_display = "" if tracking_panel == "calendar" else "none"
    live_tab_active = " active" if tracking_panel == "live" else ""
    calendar_tab_active = " active" if tracking_panel == "calendar" else ""

    calendar_month_title = datetime(calendar_year, calendar_month, 1).strftime("%B %Y")
    prev_month_dt = datetime(calendar_year, calendar_month, 1)
    if calendar_month == 1:
        prev_month_dt = datetime(calendar_year - 1, 12, 1)
    else:
        prev_month_dt = datetime(calendar_year, calendar_month - 1, 1)
    next_month_dt = datetime(calendar_year + 1, 1, 1) if calendar_month == 12 else datetime(calendar_year, calendar_month + 1, 1)

    prev_disabled = prev_month_dt < min_month_dt
    next_disabled = next_month_dt > max_month_dt

    prev_month_href = "#" if prev_disabled else _calendar_href(y=prev_month_dt.year, m=prev_month_dt.month, dkey=(now_dt.strftime("%Y-%m-%d") if prev_month_dt.year == now_dt.year and prev_month_dt.month == now_dt.month else f"{prev_month_dt.year:04d}-{prev_month_dt.month:02d}-01"))
    next_month_href = "#" if next_disabled else _calendar_href(y=next_month_dt.year, m=next_month_dt.month, dkey=(now_dt.strftime("%Y-%m-%d") if next_month_dt.year == now_dt.year and next_month_dt.month == now_dt.month else f"{next_month_dt.year:04d}-{next_month_dt.month:02d}-01"))

    weeks = _cal.Calendar(firstweekday=6).monthdayscalendar(calendar_year, calendar_month)
    day_cells = []
    today_key = now_dt.strftime("%Y-%m-%d")
    for week in weeks:
        for day in week:
            if day == 0:
                day_cells.append('<span class="calendar-day blank"></span>')
                continue
            dkey = f"{calendar_year:04d}-{calendar_month:02d}-{day:02d}"
            cls = ["calendar-day"]
            if dkey == today_key:
                cls.append("today")
            if delivery_count_by_date.get(dkey):
                cls.append("has-delivery")
            if dkey == calendar_initial_date:
                cls.append("selected")
            title_attr = f' title="{delivery_count_by_date[dkey]} expected delivery"' if delivery_count_by_date.get(dkey) == 1 else (f' title="{delivery_count_by_date[dkey]} expected deliveries"' if delivery_count_by_date.get(dkey) else "")
            day_cells.append(f'<a class="{" ".join(cls)}" data-cal-day-v30="{escape(dkey, quote=True)}" href="#" onclick="return window.__wrathCalendarDateClickV30 ? window.__wrathCalendarDateClickV30(this) : false;"{title_attr}>{day}</a>')
    calendar_grid_html = "".join(day_cells)



    calendar_icon = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="3.5" y="5.5" width="17" height="15" rx="2" stroke="currentColor" stroke-width="2"/><path d="M8 3.5v4M16 3.5v4M4 10h16" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M8 14h.01M12 14h.01M16 14h.01M8 17h.01M12 17h.01" stroke="currentColor" stroke-width="3" stroke-linecap="round"/></svg>'
    live_icon = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="2.8" y="7" width="10.2" height="8.5" rx="1.5" stroke="currentColor" stroke-width="2"/><path d="M13 10h3.2l3 3v2.5H13z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="7" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/><circle cx="17.5" cy="18" r="1.5" stroke="currentColor" stroke-width="2"/></svg>'

    rows_html = []
    for r in filtered:
        track = order_tracking_mask(r["tracking"])
        bucket = tracking_bucket(r)
        if r["tracking"]:
            open_btn = f'<a class="tracking-action tracking-open" target="_blank" href="{escape(tracking_url(r["tracking"], r["carrier"]))}" title="Open carrier tracking">↗</a>'
            refresh_btn = f'<a class="tracking-action tracking-refresh" data-silent-tracking="1" target="trackingSilentFrame" href="?view=Tracking&action=update_tracking&silent_tracking=1&track_key={quote(str(r["key"]))}&q={quote(tq)}&retailer={quote(tretailer)}" title="Refresh this row only">↻</a>'
        else:
            open_btn = '<span class="tracking-action tracking-open disabled">↗</span>'
            refresh_btn = '<span class="tracking-action tracking-refresh disabled">↻</span>'
        edit_href = f"#tracking-edit-{r.get('hash', safe_key(r['key']))}"
        trash_href = f'?view=Tracking&remove={quote(str(r["key"]))}&q={quote(tq)}&retailer={quote(tretailer)}'
        search_text = " ".join([
            r["item_name"], r["item_name"].replace("Pokémon", "Pokemon").replace("pokémon", "pokemon"),
            r["order_number"], r["tracking"], r["carrier"], r["status"], r["retailer"],
            r.get("location", ""), r.get("est_delivery", ""), r.get("address_line1", ""), r.get("address_line2", "")
        ]).lower()
        rows_html.append(f'''<tr class="tracking-row" data-order-key="{escape(r["key"], quote=True)}" data-delete-ids="{escape(row_delete_tokens(r), quote=True)}" data-status="{escape(r["status_key"], quote=True)}" data-track-bucket="{escape(bucket, quote=True)}" data-retailer="{escape(r["retailer"], quote=True)}" data-search="{escape(search_text, quote=True)}">
<td><div class="tracking-product">{order_img_cell(r["image_url"], r["emoji"])}<div class="tracking-product-text"><div class="tracking-product-name">{escape(r["item_name"])}</div><div class="tracking-product-sub">{escape(r["retailer"])}</div></div></div></td>
<td class="tracking-muted">{escape(r["order_number"])}</td>
<td><span class="tracking-number">{escape(track)}</span></td>
<td data-track-cell="carrier">{order_carrier_label(r["carrier"], r["tracking"])}</td>
<td data-track-cell="status">{order_status_label(r["status_key"], r["status"])}</td>
<td class="tracking-muted tracking-address-cell">{order_address(r)}</td>
<td class="tracking-muted" data-track-cell="location">{order_location(r)}</td>
<td class="tracking-muted" data-track-cell="eta">{order_eta(r)}</td>
<td><div class="tracking-actions"><a class="tracking-action tracking-edit" href="{edit_href}" target="_self" title="Edit tracking">✎</a>{refresh_btn}{open_btn}<a class="tracking-action tracking-trash order-trash" data-no-refresh-delete="1" href="{trash_href}" target="_self" title="Remove order">🗑</a></div></td>
</tr>''')

    if not rows_html:
        rows_html.append('<tr class="tracking-row"><td colspan="9" class="tracking-empty">No packages match these filters.</td></tr>')

    modal_html = render_edit_tracking_modal("", rows, tq, "all", tretailer, "Tracking", "tracking-edit") + render_import_order_modal(tq, "all", tretailer, "Tracking")
    tracking_display = "block" if current_view == "Tracking" else "none"
    html = f'''<div id="trackingView" class="app-view" style="display:{tracking_display}">
<iframe name="trackingSilentFrame" id="trackingSilentFrame" style="display:none;width:0;height:0;border:0;"></iframe>
<div class="tracking-shell">
<form method="get" class="tracking-form">
<input type="hidden" name="view" value="Tracking">
<input type="hidden" name="silent_tracking" value="1">
<div class="tracking-top">
  <div><h1>Package Tracking</h1><p><span class="tracking-count-blue">{len(rows):,}</span> packages with tracking numbers</p></div>
  <div class="tracking-top-actions">
    <select id="trackingRetailerFilter" name="retailer" onchange="window.__wrathTrackingSearch&&window.__wrathTrackingSearch();">{retailer_opts}</select>
    <button class="tracking-refresh-all" data-silent-tracking="1" formtarget="trackingSilentFrame" onclick="this.dataset.labelDefault='↻ Update All Tracking';this.dataset.oldText='↻ Update All Tracking';this.classList.add('tracking-busy');this.textContent='Updating...';this.setAttribute('formtarget','trackingSilentFrame');if(this.form)this.form.setAttribute('target','trackingSilentFrame');return true;" name="action" value="refresh_tracking" title="Update all tracking rows">↻ Update All Tracking</button>
    <a class="tracking-import" href="#tracking-import-modal" target="_self">⇧ Import Order</a>
  </div>
</div>
<div class="tracking-tabs">
  <a class="tracking-tab{live_tab_active}" data-tracking-panel="live" href="{escape(_calendar_href('live'), quote=True)}" target="_self" onclick="return window.__wrathTrackingPanelClickV24 ? window.__wrathTrackingPanelClickV24('live') : true;"><span class="tracking-tab-icon">{live_icon}</span>Live Status</a>
  <a class="tracking-tab{calendar_tab_active}" data-tracking-panel="calendar" href="{escape(_calendar_href('calendar'), quote=True)}" target="_self" onclick="return window.__wrathTrackingPanelClickV24 ? window.__wrathTrackingPanelClickV24('calendar') : true;"><span class="tracking-tab-icon">{calendar_icon}</span>Calendar</a>
</div>
<div class="tracking-live-panel" data-tracking-panel-view="live" style="display:{live_panel_display}">
{stats_html}
<div class="tracking-search-row"><div class="tracking-search"><span>⌕</span><input id="trackingSearchInput" name="q" value="{escape(tq)}" autocomplete="new-password" onkeydown="if(event.key==='Enter'){{event.preventDefault();return false;}}" oninput="window.__wrathTrackingSearch&&window.__wrathTrackingSearch(this.value);" placeholder="Search by product, order #, tracking #, carrier, status, location, or address..."></div></div>
<div class="tracking-table-card"><table class="tracking-table">
<thead><tr><th>Product</th><th>Order #</th><th>Tracking #</th><th>Carrier</th><th>Status</th><th>Address</th><th>Location</th><th>Est. Delivery</th><th>Actions</th></tr></thead>
<tbody>{"".join(rows_html)}</tbody>
</table></div>
</div>
<div class="tracking-calendar-panel" data-tracking-panel-view="calendar" style="display:{calendar_panel_display}">
  <div id="trackingCalendarData" data-orders="{calendar_data_attr}" style="display:none"></div>
  <div class="tracking-calendar-layout">
    <div class="tracking-calendar-card" data-current-month="{calendar_year:04d}-{calendar_month:02d}" data-selected-date="{escape(calendar_initial_date)}" data-min-month="{min_month_dt.strftime('%Y-%m')}" data-max-month="2028-12">
      <div class="tracking-calendar-head">
        <a class="calendar-nav calendar-prev{' disabled' if prev_disabled else ''}" data-cal-nav-v30="-1" href="#" onclick="return window.__wrathCalendarArrowClickV30 ? window.__wrathCalendarArrowClickV30(this) : false;">‹</a>
        <div class="calendar-title" id="trackingCalendarMonth">{escape(calendar_month_title)}</div>
        <a class="calendar-nav calendar-next{' disabled' if next_disabled else ''}" data-cal-nav-v30="1" href="#" onclick="return window.__wrathCalendarArrowClickV30 ? window.__wrathCalendarArrowClickV30(this) : false;">›</a>
      </div>
      <div class="calendar-weekdays"><span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span></div>
      <div class="calendar-grid" id="trackingCalendarGrid">{calendar_grid_html}</div>
      <div class="calendar-legend"><span class="legend-dot"></span>Expected delivery</div>
    </div>
    <div class="tracking-calendar-orders">
      <h2 id="trackingCalendarSelectedTitle">{escape(calendar_initial_title)}</h2>
      <p id="trackingCalendarSelectedSub">{escape(calendar_initial_sub)}</p>
      <div id="trackingCalendarOrders">{calendar_initial_cards_html}</div>
    </div>
  </div>
</div>
</form>
</div>{modal_html}</div>'''
    st.markdown(html, unsafe_allow_html=True)

    st.markdown(r'''
<style>
#trackingView{color:#f8fbff!important;min-height:100vh;}
#trackingView .tracking-shell{max-width:1668px;margin:0 auto;border:1px solid #17314e;border-radius:14px;background:linear-gradient(145deg,rgba(3,12,24,.98),rgba(4,20,38,.94));padding:30px 32px 26px;min-height:calc(100vh - 24px);box-shadow:inset 0 0 0 1px rgba(255,255,255,.015)}
#trackingView .tracking-top{display:flex;align-items:flex-start;justify-content:space-between;gap:20px;margin-bottom:28px}
#trackingView h1{margin:0;color:#fff;font-size:30px;line-height:1;font-weight:950;letter-spacing:-.7px}
#trackingView p{margin:10px 0 0;color:#9fb0c8;font-weight:650;font-size:15px}
#trackingView .tracking-top-actions{display:flex;align-items:center;gap:12px}
#trackingView select,#trackingView button,#trackingView .tracking-import{height:44px;border-radius:10px;border:1px solid #134370;background:#071727;color:#f6fbff;font-weight:900;padding:0 16px;font-size:14px;text-decoration:none!important}
#trackingView #trackingRetailerFilter{min-width:156px;background:#071727;color:#f6fbff}
#trackingView .tracking-refresh-all{background:#126cff!important;border-color:#1885ff!important;box-shadow:0 10px 24px rgba(18,108,255,.22);cursor:pointer}
#trackingView .tracking-import{background:#07111d!important;border-color:#20334c!important;cursor:pointer}
#trackingView .tracking-tabs{height:54px;border:1px solid #123b63;border-radius:10px;background:#071727;display:flex;align-items:center;justify-content:center;gap:26px;margin-bottom:16px}
#trackingView .tracking-tab{min-width:220px;height:38px;border-radius:8px;background:transparent;border:0;color:#a9b8ca}
#trackingView .tracking-tab.active{background:#105fd8;color:#fff;box-shadow:0 0 0 1px rgba(54,149,255,.25)}
#trackingView .tracking-tab{display:inline-flex;align-items:center;justify-content:center;gap:8px}
#trackingView .tracking-tab-icon{display:inline-flex;align-items:center;justify-content:center;color:currentColor}
#trackingView .tracking-tab-icon svg{width:16px;height:16px;stroke:currentColor}
#trackingView .tracking-calendar-panel{margin-top:16px}
#trackingView .tracking-calendar-layout{display:grid;grid-template-columns:360px minmax(0,1fr);gap:20px;min-height:520px}
#trackingView .tracking-calendar-card,#trackingView .tracking-calendar-orders{border:1px solid #17314e;border-radius:14px;background:linear-gradient(180deg,rgba(7,20,34,.96),rgba(4,14,25,.96));box-shadow:inset 0 0 0 1px rgba(255,255,255,.015)}
#trackingView .tracking-calendar-card{padding:24px 22px;height:max-content}
#trackingView .tracking-calendar-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:22px}
#trackingView .calendar-title{font-size:18px;font-weight:950;color:#f8fbff;text-align:center}
#trackingView .calendar-nav{width:38px;height:38px;border-radius:10px;border:1px solid #173c60;background:#061525;color:#dbeafe;font-size:26px;font-weight:900;display:grid;place-items:center;padding:0;cursor:pointer}
#trackingView .calendar-nav:hover{border-color:#1d8bff;color:#50b8ff}
#trackingView .calendar-nav.disabled{opacity:.32;pointer-events:none}
#trackingView .calendar-weekdays{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin-bottom:8px;color:#8fa3bb;font-size:13px;font-weight:850;text-align:center}
#trackingView .calendar-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:6px}
#trackingView .calendar-day{height:38px;border-radius:7px;border:1px solid transparent;background:transparent;color:#d7e4f5;font-size:15px;font-weight:800;cursor:pointer;position:relative}
#trackingView .calendar-day:hover{border-color:#1b74bc;background:rgba(16,99,173,.12)}
#trackingView .calendar-day.blank{visibility:hidden;pointer-events:none}
#trackingView .calendar-day.today{border-color:#2d80ce}
#trackingView .calendar-day.has-delivery{background:rgba(255,193,7,.16);border-color:#8b6200;color:#ffd44d}
#trackingView .calendar-day.has-delivery:after{content:'';position:absolute;left:50%;bottom:5px;width:5px;height:5px;border-radius:999px;background:#f8b400;transform:translateX(-50%)}
#trackingView .calendar-day.selected{background:#147bff!important;border-color:#1d96ff!important;color:#fff!important;box-shadow:0 8px 18px rgba(20,123,255,.2)}
#trackingView .calendar-legend{margin-top:18px;display:flex;align-items:center;gap:10px;color:#8fa3bb;font-size:13px;font-weight:750}
#trackingView .legend-dot{width:11px;height:11px;border-radius:999px;border:1px solid #a87600;background:rgba(255,193,7,.2);display:inline-block}
#trackingView .tracking-calendar-orders{padding:28px 26px}
#trackingView .tracking-calendar-orders h2{margin:0;color:#f8fbff;font-size:22px;font-weight:950}
#trackingView .tracking-calendar-orders p{margin:8px 0 20px;color:#90a4bb;font-size:15px}
#trackingView .calendar-order-card{min-height:74px;border:1px solid #1b314b;border-radius:12px;background:rgba(5,16,28,.72);display:grid;grid-template-columns:54px minmax(0,1fr) auto;gap:14px;align-items:center;padding:14px 16px;margin-bottom:12px}
#trackingView .calendar-order-img{width:44px;height:44px;border-radius:9px;object-fit:cover;background:#0b2134}
#trackingView .calendar-order-fallback{width:44px;height:44px;border-radius:9px;background:#0b2134;display:grid;place-items:center;font-size:22px}
#trackingView .calendar-order-title{font-size:15px;font-weight:950;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#trackingView .calendar-order-meta{margin-top:5px;color:#8fb5d8;font-size:12px;font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#trackingView .calendar-order-right{text-align:right;color:#cbd8e8;font-size:12px;font-weight:850}
#trackingView .calendar-order-status{display:inline-flex;height:24px;align-items:center;border-radius:7px;padding:0 9px;margin-bottom:6px;background:#4b2a08;border:1px solid #a16207;color:#ffbf38;font-size:11px;font-weight:900}
#trackingView .calendar-empty{height:180px;border:1px dashed #1d3856;border-radius:12px;display:flex;align-items:center;justify-content:center;color:#7f93aa;font-weight:850}
@media(max-width:1250px){#trackingView .tracking-calendar-layout{grid-template-columns:1fr}#trackingView .tracking-calendar-card{max-width:420px}}

/* Calendar tab size fix: match compact reference layout */
#trackingView .tracking-calendar-panel{
  margin-top:12px!important;
}
#trackingView .tracking-calendar-layout{
  display:grid!important;
  grid-template-columns:280px minmax(0,1fr)!important;
  gap:18px!important;
  min-height:590px!important;
  align-items:stretch!important;
}
#trackingView .tracking-calendar-card{
  width:280px!important;
  max-width:280px!important;
  min-width:280px!important;
  padding:18px 18px 20px!important;
  border-radius:12px!important;
  height:fit-content!important;
}
#trackingView .tracking-calendar-orders{
  min-height:590px!important;
  padding:28px 26px!important;
  border-radius:12px!important;
}
#trackingView .tracking-calendar-head{
  margin-bottom:18px!important;
}
#trackingView .calendar-title{
  font-size:15px!important;
  font-weight:900!important;
}
#trackingView .calendar-nav{
  width:30px!important;
  height:30px!important;
  border-radius:9px!important;
  font-size:22px!important;
}
#trackingView .calendar-weekdays{
  gap:4px!important;
  margin-bottom:7px!important;
  font-size:12px!important;
}
#trackingView .calendar-grid{
  gap:4px!important;
}
#trackingView .calendar-day{
  height:28px!important;
  min-width:0!important;
  border-radius:6px!important;
  font-size:13px!important;
  padding:0!important;
}
#trackingView .calendar-day.has-delivery:after{
  bottom:2px!important;
  width:4px!important;
  height:4px!important;
}
#trackingView .calendar-legend{
  margin-top:16px!important;
  font-size:12px!important;
}
#trackingView .legend-dot{
  width:9px!important;
  height:9px!important;
}
@media(max-width:1250px){
  #trackingView .tracking-calendar-layout{
    grid-template-columns:280px minmax(0,1fr)!important;
  }
  #trackingView .tracking-calendar-card{
    max-width:280px!important;
  }
}


/* Calendar right panel + naked month arrows */
#trackingView .calendar-nav{
  background:transparent!important;
  border:0!important;
  box-shadow:none!important;
  color:#dbeafe!important;
  width:22px!important;
  height:22px!important;
  min-width:22px!important;
  padding:0!important;
  border-radius:0!important;
  font-size:24px!important;
  line-height:1!important;
}
#trackingView .calendar-nav:hover{
  background:transparent!important;
  border:0!important;
  color:#ffffff!important;
}
#trackingView .tracking-calendar-orders{
  padding:26px 24px!important;
}
#trackingView .calendar-order-card{
  min-height:66px!important;
  border:1px solid #1b314b!important;
  border-radius:10px!important;
  background:rgba(4,13,22,.72)!important;
  grid-template-columns:50px minmax(0,1fr) auto!important;
  gap:12px!important;
  padding:12px 14px!important;
  margin-bottom:10px!important;
}
#trackingView .calendar-order-img,
#trackingView .calendar-order-fallback{
  width:42px!important;
  height:42px!important;
  border-radius:8px!important;
}
#trackingView .calendar-order-title{
  font-size:14px!important;
  font-weight:900!important;
}
#trackingView .calendar-order-meta{
  font-size:11px!important;
  margin-top:4px!important;
}
#trackingView .calendar-order-status{
  height:22px!important;
  border-radius:6px!important;
  padding:0 8px!important;
  font-size:10px!important;
}
#trackingView .calendar-empty{
  display:none!important;
}


/* Force calendar right-side order list to display like reference */
#trackingView .tracking-calendar-orders #trackingCalendarOrders{
  display:block!important;
}
#trackingView .calendar-order-card{
  display:grid!important;
  grid-template-columns:52px minmax(0,1fr) auto!important;
  align-items:center!important;
  min-height:70px!important;
  margin-bottom:10px!important;
  border:1px solid #1b314b!important;
  border-radius:10px!important;
  background:rgba(4,13,22,.78)!important;
  padding:12px 14px!important;
}
#trackingView .calendar-order-qty{
  display:inline-flex!important;
  height:22px!important;
  align-items:center!important;
  border-radius:6px!important;
  padding:0 8px!important;
  margin-bottom:6px!important;
  background:rgba(20,28,40,.82)!important;
  color:#dbe7f7!important;
  font-size:11px!important;
  font-weight:900!important;
}
#trackingView .calendar-nav,
#trackingView .calendar-nav:hover,
#trackingView .calendar-nav:focus{
  background:transparent!important;
  border:none!important;
  box-shadow:none!important;
  outline:none!important;
  color:#d9e8f7!important;
  width:auto!important;
  height:auto!important;
  min-width:0!important;
  padding:0 4px!important;
  border-radius:0!important;
}


/* Calendar selected date stability + visible right panel */
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#ffffff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.20)!important;
}
#trackingView .calendar-day.selected:after{
  background:#ffd43b!important;
}
#trackingView .tracking-calendar-orders h2{
  color:#f8fbff!important;
}
#trackingView .tracking-calendar-orders p{
  color:#90a4bb!important;
}
#trackingView .calendar-order-card{
  display:grid!important;
}
#trackingView .calendar-nav,
#trackingView .calendar-nav:hover,
#trackingView .calendar-nav:focus,
#trackingView .calendar-nav:active{
  background:transparent!important;
  border:0!important;
  box-shadow:none!important;
  outline:none!important;
}


/* Calendar cards: reference style, no order/address text */
#trackingView .calendar-order-card{
  min-height:58px!important;
  border:1px solid #1c2d42!important;
  border-radius:9px!important;
  background:rgba(4,11,18,.72)!important;
  display:grid!important;
  grid-template-columns:46px minmax(0,1fr) auto!important;
  gap:12px!important;
  align-items:center!important;
  padding:10px 12px!important;
  margin-bottom:10px!important;
}
#trackingView .calendar-order-img,
#trackingView .calendar-order-fallback{
  width:38px!important;
  height:38px!important;
  border-radius:7px!important;
  object-fit:cover!important;
}
#trackingView .calendar-order-main{min-width:0!important}
#trackingView .calendar-order-title{
  font-size:13px!important;
  font-weight:850!important;
  color:#ffffff!important;
  white-space:nowrap!important;
  overflow:hidden!important;
  text-overflow:ellipsis!important;
}
#trackingView .calendar-order-badges{
  display:flex!important;
  gap:6px!important;
  margin-top:6px!important;
  align-items:center!important;
  flex-wrap:wrap!important;
}
#trackingView .calendar-retailer-badge,
#trackingView .calendar-carrier-badge{
  height:20px!important;
  padding:0 8px!important;
  border-radius:6px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  font-size:10px!important;
  font-weight:800!important;
  line-height:1!important;
  border:1px solid transparent!important;
}
#trackingView .retailer-pokemon-center{background:#dc2626!important;border-color:#ef4444!important;color:#ffffff!important}
#trackingView .retailer-target{background:#b91c1c!important;border-color:#ef4444!important;color:#ffffff!important}
#trackingView .retailer-walmart{background:#0b4ca3!important;border-color:#1d75d8!important;color:#ffffff!important}
#trackingView .retailer-best-buy{background:#facc15!important;border-color:#fde047!important;color:#111827!important}
#trackingView .retailer-sams-club{background:#38bdf8!important;border-color:#7dd3fc!important;color:#062033!important}
#trackingView .retailer-costco{background:#f8fafc!important;border-color:#ffffff!important;color:#111827!important}
#trackingView .retailer-amazon{background:#f59e0b!important;border-color:#fbbf24!important;color:#111827!important}
#trackingView .retailer-nike{background:#f8fafc!important;border-color:#ffffff!important;color:#111827!important}
#trackingView .retailer-shopify{background:#16a34a!important;border-color:#22c55e!important;color:#ffffff!important}
#trackingView .retailer-crunchyroll{background:#f97316!important;border-color:#fb923c!important;color:#111827!important}
#trackingView .retailer-default{background:#172033!important;border-color:#334155!important;color:#dbeafe!important}
#trackingView .carrier-fedex{background:#351064!important;border-color:#7c3aed!important;color:#e9d5ff!important}
#trackingView .carrier-ups{background:#3b2307!important;border-color:#a16207!important;color:#fbbf24!important}
#trackingView .carrier-usps{background:#102a5c!important;border-color:#2563eb!important;color:#dbeafe!important}
#trackingView .carrier-default{background:#111827!important;border-color:#334155!important;color:#dbeafe!important}
#trackingView .calendar-order-right{
  display:flex!important;
  gap:8px!important;
  align-items:center!important;
  justify-content:flex-end!important;
}
#trackingView .calendar-order-qty{
  height:22px!important;
  padding:0 8px!important;
  border-radius:6px!important;
  background:#111827!important;
  color:#e5e7eb!important;
  font-size:10px!important;
  font-weight:900!important;
  display:inline-flex!important;
  align-items:center!important;
}
#trackingView .calendar-order-status{
  height:22px!important;
  padding:0 9px!important;
  border-radius:6px!important;
  font-size:10px!important;
  font-weight:850!important;
  display:inline-flex!important;
  align-items:center!important;
  margin:0!important;
}
#trackingView .calendar-order-status.status-delivered{background:#053b2b!important;border:1px solid #047857!important;color:#10b981!important}
#trackingView .calendar-order-status.status-out{background:#062b49!important;border:1px solid #0284c7!important;color:#38bdf8!important}
#trackingView .calendar-order-status.status-transit{background:#4b2a08!important;border:1px solid #a16207!important;color:#ffbf38!important}
#trackingView .calendar-order-status.status-lost{background:#45111f!important;border:1px solid #e11d48!important;color:#fb7185!important}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#ffffff!important;
}


/* Calendar click fix */
#trackingView .calendar-grid,
#trackingView .calendar-day{
  pointer-events:auto!important;
}
#trackingView .calendar-day:not(.blank){
  cursor:pointer!important;
  position:relative!important;
  z-index:5!important;
}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#fff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.22)!important;
}
#trackingView .calendar-day.selected.has-delivery:after{
  background:#ffd43b!important;
}


/* Static calendar links: reliable click + blue month title */
#trackingView .calendar-title{
  color:#7cc7ff!important;
  font-weight:950!important;
}
#trackingView a.calendar-day{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  text-decoration:none!important;
  cursor:pointer!important;
}
#trackingView .calendar-day.blank{
  display:block!important;
}
#trackingView .calendar-nav{
  text-decoration:none!important;
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
}
#trackingView .calendar-nav.disabled{
  opacity:.28!important;
  pointer-events:none!important;
}
#trackingView .tracking-tab{
  text-decoration:none!important;
}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#fff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.22)!important;
}


/* Calendar v24: blue month/year + clickable day links */
#trackingView .calendar-title{
  color:#68bfff!important;
  font-weight:950!important;
}
#trackingView .calendar-grid,
#trackingView .calendar-day{
  pointer-events:auto!important;
}
#trackingView a.calendar-day,
#trackingView .calendar-day[data-calendar-date]{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  text-decoration:none!important;
  cursor:pointer!important;
  position:relative!important;
  z-index:20!important;
}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#fff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.24)!important;
}
#trackingView .calendar-day.selected.has-delivery:after{
  background:#ffd43b!important;
}


/* v25 static calendar: use real links so day clicks always work */
#trackingView .calendar-title{
  color:#68bfff!important;
  font-weight:950!important;
}
#trackingView a.calendar-day{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  text-decoration:none!important;
  cursor:pointer!important;
  pointer-events:auto!important;
  position:relative!important;
  z-index:50!important;
}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#fff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.22)!important;
}
#trackingView .tracking-tab{
  text-decoration:none!important;
}


/* v27: light-blue tracking count, Qty x# badge, select arrow spacing */
#trackingView .tracking-count-blue{
  color:#7cc7ff!important;
  font-weight:950!important;
}
#trackingView .calendar-order-qty{
  min-width:auto!important;
  padding:0 9px!important;
  white-space:nowrap!important;
}

/* Move dropdown arrows left across Dashboard / Orders / Tracking */
select,
#dashboardView select,
#ordersView select,
#trackingView select,
.order-select,
.ctrl,
.ctrl-select{
  -webkit-appearance:none!important;
  appearance:none!important;
  padding-right:44px!important;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%23dcecff' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E")!important;
  background-repeat:no-repeat!important;
  background-position:right 18px center!important;
  background-size:14px 14px!important;
}


/* v28 date/time label and month arrows same-tab */
#dashboardView .datebox{
  width:300px!important;
}
#trackingView .calendar-nav{
  target-new:none!important;
}


/* v29 dashboard date/time spacing + clean calendar arrows */
#dashboardView .datebox{
  width:315px!important;
  gap:14px!important;
  padding-right:18px!important;
}
#dashboardView .datebox .date-text{
  font-weight:800!important;
  color:#dcecff!important;
}
#dashboardView .datebox .time-text{
  margin-left:10px!important;
  color:#dcecff!important;
  font-weight:800!important;
}
#dashboardView .datebox .chev{
  display:none!important;
}
#trackingView .calendar-nav[data-cal-nav-v29]{
  pointer-events:auto!important;
  text-decoration:none!important;
  cursor:pointer!important;
  color:#dbeafe!important;
  position:relative!important;
  z-index:50!important;
}
#trackingView .calendar-nav[data-cal-nav-v29].disabled{
  opacity:.28!important;
  pointer-events:none!important;
}


/* v30: closer live clock and no-refresh calendar controls */
#dashboardView .datebox{
  width:310px!important;
  justify-content:flex-start!important;
  gap:12px!important;
  padding:0 16px!important;
}
#dashboardView .datebox .date-text,
#dashboardView .datebox .time-text{
  color:#dcecff!important;
  font-weight:850!important;
}
#dashboardView .datebox .time-text{
  margin-left:4px!important;
}
#dashboardView .datebox .chev{
  display:none!important;
}
#trackingView .calendar-title{
  color:#68bfff!important;
  font-weight:950!important;
}
#trackingView [data-cal-nav-v30]{
  pointer-events:auto!important;
  cursor:pointer!important;
  text-decoration:none!important;
  position:relative!important;
  z-index:60!important;
}
#trackingView [data-cal-nav-v30].disabled{
  opacity:.28!important;
  pointer-events:none!important;
}
#trackingView [data-cal-day-v30]{
  pointer-events:auto!important;
  cursor:pointer!important;
  text-decoration:none!important;
  position:relative!important;
  z-index:60!important;
}
#trackingView .calendar-day.selected{
  background:#147bff!important;
  border-color:#1d96ff!important;
  color:#fff!important;
  box-shadow:0 8px 18px rgba(20,123,255,.22)!important;
}

#trackingView .tracking-stats{display:flex;gap:10px;margin-bottom:18px;flex-wrap:wrap}
#trackingView .tracking-chip{height:46px;border-radius:10px;background:#061321;border:1px solid #18304a;padding:0 16px;display:inline-flex;align-items:center;gap:10px;color:#98a8ba;cursor:pointer}
#trackingView .tracking-chip b{font-size:17px;font-weight:950}.tracking-chip span{font-size:14px;font-weight:750}
#trackingView .tc-label{border-color:#0f5ed6;color:#59a8ff;background:rgba(14,64,146,.12)}.tc-transit{border-color:#8a4f09;color:#ffb347;background:rgba(120,68,8,.10)}.tc-out{border-color:#1c77d3;color:#84c6ff;background:rgba(17,77,146,.11)}.tc-delivered{border-color:#0b6b46;color:#30df88;background:rgba(8,79,50,.10)}.tc-lost{border-color:#7b1730;color:#ff5c7c;background:rgba(112,17,42,.10)}.tc-nodata{border-color:#2b3544;color:#a4afbd;background:rgba(255,255,255,.02)}
#trackingView .tracking-chip.active{background:#0f5ded!important;color:#fff!important;border-color:#1685ff!important}
#trackingView .tracking-search-row{display:flex;align-items:center;gap:16px;margin-bottom:14px}
#trackingView .tracking-search{height:45px;width:min(700px,52vw);display:flex;align-items:center;gap:11px;border:1px solid #17395b;background:#071524;border-radius:9px;padding:0 14px;color:#8da1ba}
#trackingView .tracking-search input{flex:1;background:transparent!important;border:0!important;outline:0!important;color:#f7fbff!important;font-size:14px;font-weight:650}
#trackingView .tracking-search input::placeholder{color:#7f8ea3}
#trackingView .tracking-address-toggle{display:flex;align-items:center;gap:10px;color:#b1bdcb;font-weight:800}.toggle-dot{width:29px;height:18px;border-radius:999px;background:#142030;position:relative;display:inline-block}.toggle-dot:after{content:'';position:absolute;width:16px;height:16px;left:1px;top:1px;background:#f8fbff;border-radius:50%}
#trackingView .tracking-table-card{border:1px solid #17314e;border-radius:10px;overflow:hidden;background:rgba(4,14,25,.9)}
#trackingView .tracking-table{width:100%;border-collapse:collapse;table-layout:fixed}
#trackingView th{height:42px;text-align:left;background:#0a1a2c;color:#dbe7f7;font-size:13px;font-weight:850;padding:0 12px}
#trackingView td{height:54px;border-top:1px solid #12304e;color:#eef6ff;font-size:13px;padding:0 12px;vertical-align:middle}
#trackingView th:nth-child(1),#trackingView td:nth-child(1){width:19%}#trackingView th:nth-child(2),#trackingView td:nth-child(2){width:10%}#trackingView th:nth-child(3),#trackingView td:nth-child(3){width:11%}#trackingView th:nth-child(4),#trackingView td:nth-child(4){width:8%}#trackingView th:nth-child(5),#trackingView td:nth-child(5){width:9%}#trackingView th:nth-child(6),#trackingView td:nth-child(6){width:15%}#trackingView th:nth-child(7),#trackingView td:nth-child(7){width:12%}#trackingView th:nth-child(8),#trackingView td:nth-child(8){width:9%}#trackingView th:nth-child(9),#trackingView td:nth-child(9){width:7%;text-align:center}
#trackingView .tracking-product{display:flex;align-items:center;gap:10px;min-width:0}#trackingView .orders-thumb{width:34px!important;height:34px!important;border-radius:7px;flex:0 0 34px}#trackingView .tracking-product-text{min-width:0}.tracking-product-name{font-weight:900;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.tracking-product-sub{font-size:11px;color:#7fa1c3;margin-top:4px;font-weight:700}
#trackingView .tracking-muted,#trackingView .tracking-number{color:#b6c2d1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.tracking-number{display:inline-block;max-width:140px}
#trackingView .orders-carrier{padding:0 10px!important;height:27px!important;font-size:11px!important;border-radius:8px!important}#trackingView .orders-status{padding:0 10px!important;height:27px!important;font-size:11px!important;border-radius:8px!important}#trackingView .orders-status:before{content:'●';font-size:9px;margin-right:6px}
#trackingView .tracking-actions{display:flex!important;align-items:center!important;justify-content:center!important;gap:7px!important}
#trackingView .tracking-action{width:30px;height:30px;border-radius:10px;display:inline-flex;align-items:center;justify-content:center;text-decoration:none!important;font-size:13px;font-weight:950;background:#071727;border:1px solid #1b496f;color:#25b9ff!important;line-height:1}
#trackingView .tracking-edit{border-color:#0875c9;background:#052540;color:#19b9ff!important}#trackingView .tracking-refresh{border-color:#03784f;background:#042d1e;color:#00d48c!important}#trackingView .tracking-open{border-color:#1b496f;background:#071727;color:#26b9ff!important}#trackingView .tracking-trash{border-color:#b91534;background:#2a0c16;color:#ff3f5f!important}.tracking-action.disabled{opacity:.4;pointer-events:none;filter:grayscale(.4)}

/* Tracking status chips: forced colors/order style */
#trackingView .tracking-stats .tracking-chip{
  background:#050b13!important;
  border-width:1px!important;
  border-style:solid!important;
  box-shadow:none!important;
}
#trackingView .tracking-stats .tracking-chip b,
#trackingView .tracking-stats .tracking-chip span{
  color:inherit!important;
}
#trackingView .tracking-stats .tracking-chip.tc-label{
  border-color:#0b73ff!important;
  color:#3b8cff!important;
  background:rgba(11,115,255,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-transit{
  border-color:#b96c00!important;
  color:#ffb21a!important;
  background:rgba(185,108,0,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-out{
  border-color:#24a4ff!important;
  color:#6ec8ff!important;
  background:rgba(36,164,255,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-delivered{
  border-color:#008f64!important;
  color:#00d989!important;
  background:rgba(0,143,100,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-lost{
  border-color:#d51d45!important;
  color:#ff3b66!important;
  background:rgba(213,29,69,.08)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-nodata{
  display:none!important;
}
#trackingView .tracking-stats .tracking-chip.active{
  background:inherit!important;
  box-shadow:none!important;
}


/* Smaller tracking filter buttons + colored active state */
#trackingView .tracking-stats{gap:8px!important;margin-bottom:14px!important}
#trackingView .tracking-stats .tracking-chip{
  height:30px!important;
  min-height:30px!important;
  border-radius:8px!important;
  padding:0 12px!important;
  gap:8px!important;
  background:#060d17!important;
}
#trackingView .tracking-stats .tracking-chip b{
  font-size:14px!important;
  font-weight:900!important;
  line-height:1!important;
}
#trackingView .tracking-stats .tracking-chip span{
  font-size:11px!important;
  font-weight:800!important;
  line-height:1!important;
}
#trackingView .tracking-stats .tracking-chip.active{
  filter:none!important;
  box-shadow:none!important;
}
#trackingView .tracking-stats .tracking-chip.tc-label.active{
  background:rgba(11,115,255,.18)!important;
  border-color:#0b73ff!important;
  color:#62adff!important;
  box-shadow:0 0 0 1px rgba(11,115,255,.22),0 8px 18px rgba(11,115,255,.12)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-transit.active{
  background:rgba(185,108,0,.18)!important;
  border-color:#b96c00!important;
  color:#ffc14a!important;
  box-shadow:0 0 0 1px rgba(185,108,0,.22),0 8px 18px rgba(185,108,0,.12)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-out.active{
  background:rgba(36,164,255,.18)!important;
  border-color:#24a4ff!important;
  color:#8bd4ff!important;
  box-shadow:0 0 0 1px rgba(36,164,255,.22),0 8px 18px rgba(36,164,255,.12)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-delivered.active{
  background:rgba(0,143,100,.18)!important;
  border-color:#008f64!important;
  color:#25ec9c!important;
  box-shadow:0 0 0 1px rgba(0,143,100,.22),0 8px 18px rgba(0,143,100,.12)!important;
}
#trackingView .tracking-stats .tracking-chip.tc-lost.active{
  background:rgba(213,29,69,.18)!important;
  border-color:#d51d45!important;
  color:#ff5d7f!important;
  box-shadow:0 0 0 1px rgba(213,29,69,.22),0 8px 18px rgba(213,29,69,.12)!important;
}


/* Tracking table Address column */
#trackingView .tracking-address-cell .orders-address-main{
  color:#d8e6f7!important;
  font-weight:850!important;
  white-space:nowrap!important;
  overflow:hidden!important;
  text-overflow:ellipsis!important;
  max-width:100%!important;
}
#trackingView .tracking-address-cell .orders-sub{
  color:#7fa1c3!important;
  font-size:11px!important;
  margin-top:3px!important;
  white-space:nowrap!important;
  overflow:hidden!important;
  text-overflow:ellipsis!important;
  max-width:100%!important;
}

#trackingView .tracking-empty{text-align:center;color:#8fa2ba!important;height:280px!important}.tracking-row.tracking-hidden{display:none!important}
#trackingView .tracking-busy{opacity:.55;pointer-events:none;animation:trackingPulse 1s infinite alternate}@keyframes trackingPulse{from{filter:brightness(1)}to{filter:brightness(1.65)}}
body:has(#trackingView:target) #trackingView,body:has(#trackingView .track-modal-backdrop:target) #trackingView{display:block!important}body:has(#trackingView:target) #dashboardView,body:has(#trackingView:target) #ordersView,body:has(#trackingView:target) #accountsView,body:has(#trackingView:target) #settingsView,body:has(#trackingView .track-modal-backdrop:target) #dashboardView,body:has(#trackingView .track-modal-backdrop:target) #ordersView,body:has(#trackingView .track-modal-backdrop:target) #accountsView,body:has(#trackingView .track-modal-backdrop:target) #settingsView{display:none!important}body:has(#trackingView:target) .nav-tracking,body:has(#trackingView .track-modal-backdrop:target) .nav-tracking{background:linear-gradient(90deg,#0c4f96,#082f63)!important;border:1px solid #0e447c!important;box-shadow:0 11px 25px rgba(0,104,255,.18)!important}body:has(#trackingView:target) .nav-tracking .ico,body:has(#trackingView:target) .nav-tracking .ico svg{color:#1fb0ff!important}
@media(max-width:1250px){#trackingView .tracking-top{flex-direction:column}#trackingView .tracking-search{width:100%}#trackingView .tracking-table{min-width:1180px}#trackingView .tracking-table-card{overflow:auto}}
</style>
''', unsafe_allow_html=True)

    components.html(r'''
<script>
(function(){
  const doc = window.parent.document;
  function norm(v){ try{return String(v||'').normalize('NFD').replace(/[̀-ͯ]/g,'').toLowerCase();}catch(e){return String(v||'').toLowerCase();} }
  function scope(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      const r = roots[i];
      try{
        const cs = window.parent.getComputedStyle(r);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return r;
      }catch(e){}
    }
    return roots[roots.length-1] || null;
  }
  const MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  let calMonth = null;
  let calSelected = null;

  function ymd(date){
    const y = date.getFullYear();
    const m = String(date.getMonth()+1).padStart(2,'0');
    const d = String(date.getDate()).padStart(2,'0');
    return y + '-' + m + '-' + d;
  }

  function parseCalendarOrders(root){
    try{
      const dataEl = root.querySelector('#trackingCalendarData');
      if(!dataEl) return [];
      return JSON.parse(dataEl.getAttribute('data-orders') || '[]') || [];
    }catch(e){
      return [];
    }
  }

  function calendarBounds(){
    const now = new Date();
    return {
      min: new Date(now.getFullYear(), now.getMonth(), 1),
      max: new Date(2028, 11, 1),
      todayKey: ymd(now)
    };
  }

  function renderCalendarOrders(root, dateKey){
    const list = root.querySelector('#trackingCalendarOrders');
    const title = root.querySelector('#trackingCalendarSelectedTitle');
    const sub = root.querySelector('#trackingCalendarSelectedSub');
    if(!list || !title || !sub) return;

    const orders = parseCalendarOrders(root).filter(o => String(o.date || '') === String(dateKey || ''));
    if(dateKey){
      const label = (orders[0] && orders[0].dateLabel) || dateKey;
      title.textContent = label;
      sub.textContent = orders.length ? `${orders.length} package${orders.length === 1 ? '' : 's'} expected` : 'No packages expected on this date.';
    }else{
      title.textContent = 'Select a delivery date';
      sub.textContent = 'Highlighted dates have estimated deliveries.';
    }

    list.innerHTML = '';
    if(!orders.length){
      const empty = doc.createElement('div');
      empty.className = 'calendar-empty';
      empty.textContent = dateKey ? 'No deliveries on this date.' : 'Click a highlighted day to see deliveries.';
      list.appendChild(empty);
      return;
    }

    orders.forEach(o => {
      const card = doc.createElement('div');
      card.className = 'calendar-order-card';

      let imgWrap;
      if(o.image){
        imgWrap = doc.createElement('img');
        imgWrap.className = 'calendar-order-img';
        imgWrap.src = o.image;
        imgWrap.onerror = function(){
          const fb = doc.createElement('div');
          fb.className = 'calendar-order-fallback';
          fb.textContent = o.emoji || '📦';
          imgWrap.replaceWith(fb);
        };
      }else{
        imgWrap = doc.createElement('div');
        imgWrap.className = 'calendar-order-fallback';
        imgWrap.textContent = o.emoji || '📦';
      }

      const main = doc.createElement('div');
      main.style.minWidth = '0';
      const name = doc.createElement('div');
      name.className = 'calendar-order-title';
      name.textContent = o.item || 'Product';
      const meta = doc.createElement('div');
      meta.className = 'calendar-order-meta';
      meta.textContent = `${o.retailer || 'Unknown'} • Order ${o.order || '—'} • ${o.address || '—'}`;
      main.appendChild(name);
      main.appendChild(meta);

      const right = doc.createElement('div');
      right.className = 'calendar-order-right';
      const status = doc.createElement('div');
      status.className = 'calendar-order-status';
      status.textContent = String(o.status || 'On the Way').replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,'');
      const loc = doc.createElement('div');
      loc.textContent = o.location || '—';
      right.appendChild(status);
      right.appendChild(loc);

      card.appendChild(imgWrap);
      card.appendChild(main);
      card.appendChild(right);
      list.appendChild(card);
    });
  }

  function renderCalendar(root){
    const grid = root.querySelector('#trackingCalendarGrid');
    const title = root.querySelector('#trackingCalendarMonth');
    if(!grid || !title) return;

    const bounds = calendarBounds();
    if(!calMonth) calMonth = new Date(bounds.min.getFullYear(), bounds.min.getMonth(), 1);
    if(calMonth < bounds.min) calMonth = new Date(bounds.min);
    if(calMonth > bounds.max) calMonth = new Date(bounds.max);

    const orders = parseCalendarOrders(root);
    const countByDate = {};
    orders.forEach(o => {
      if(o.date) countByDate[o.date] = (countByDate[o.date] || 0) + 1;
    });

    const selectedDateObj = calSelected ? new Date(calSelected + 'T00:00:00') : null;
    const selectedInThisMonth = selectedDateObj &&
      selectedDateObj.getFullYear() === calMonth.getFullYear() &&
      selectedDateObj.getMonth() === calMonth.getMonth();

    if(!calSelected || !selectedInThisMonth){
      const today = new Date();
      if(today.getFullYear() === calMonth.getFullYear() && today.getMonth() === calMonth.getMonth()){
        calSelected = ymd(today);
      }else{
        calSelected = ymd(new Date(calMonth.getFullYear(), calMonth.getMonth(), 1));
      }
    }

    title.textContent = MONTHS[calMonth.getMonth()] + ' ' + calMonth.getFullYear();
    grid.innerHTML = '';

    const firstDay = new Date(calMonth.getFullYear(), calMonth.getMonth(), 1).getDay();
    const daysInMonth = new Date(calMonth.getFullYear(), calMonth.getMonth() + 1, 0).getDate();

    for(let i=0;i<firstDay;i++){
      const blank = doc.createElement('button');
      blank.type = 'button';
      blank.className = 'calendar-day blank';
      grid.appendChild(blank);
    }

    for(let day=1; day<=daysInMonth; day++){
      const date = new Date(calMonth.getFullYear(), calMonth.getMonth(), day);
      const key = ymd(date);
      const btn = doc.createElement('button');
      btn.type = 'button';
      btn.className = 'calendar-day';
      btn.dataset.calendarDate = key;
      btn.setAttribute('onclick', 'window.__wrathCalendarDayClickV22 && window.__wrathCalendarDayClickV22(this); return false;');
      btn.textContent = String(day);
      if(key === bounds.todayKey) btn.classList.add('today');
      if(countByDate[key]) btn.classList.add('has-delivery');
      if(calSelected === key) btn.classList.add('selected');
      btn.title = countByDate[key] ? `${countByDate[key]} expected deliver${countByDate[key] === 1 ? 'y' : 'ies'}` : '';
      grid.appendChild(btn);
    }

    const prev = root.querySelector('.calendar-prev');
    const next = root.querySelector('.calendar-next');
    if(prev) prev.classList.toggle('disabled', calMonth.getFullYear() === bounds.min.getFullYear() && calMonth.getMonth() === bounds.min.getMonth());
    if(next) next.classList.toggle('disabled', calMonth.getFullYear() === bounds.max.getFullYear() && calMonth.getMonth() === bounds.max.getMonth());

    renderCalendarOrders(root, calSelected);
  }

  function showTrackingPanel(root, panel){
    root.querySelectorAll('[data-tracking-panel]').forEach(btn => {
      btn.classList.toggle('active', btn.getAttribute('data-tracking-panel') === panel);
    });
    root.querySelectorAll('[data-tracking-panel-view]').forEach(view => {
      view.style.display = view.getAttribute('data-tracking-panel-view') === panel ? '' : 'none';
    });
    // Server-rendered calendar grid handles calendar rendering.
  }

  window.parent.__wrathTrackingSearch = function(value){
    const root = scope(); if(!root) return;
    const input = root.querySelector('#trackingSearchInput');
    const retailerSel = root.querySelector('#trackingRetailerFilter');
    if(value !== undefined && input && input.value !== value) input.value = value;
    const q = norm((input && input.value) || '').trim();
    const retailer = String((retailerSel && retailerSel.value) || 'All Retailers');
    const activeChip = root.querySelector('.tracking-chip.active');
    const chipFilter = activeChip ? (activeChip.getAttribute('data-track-filter') || '') : '';
    root.querySelectorAll('tbody tr.tracking-row').forEach(function(row){
      if(row.classList.contains('client-deleted-row')){ row.style.setProperty('display','none','important'); return; }
      const okSearch = !q || norm(row.getAttribute('data-search') || '').indexOf(q) !== -1;
      const okRetailer = retailer === 'All Retailers' || String(row.getAttribute('data-retailer') || '') === retailer;
      const okChip = !chipFilter || String(row.getAttribute('data-track-bucket') || '') === chipFilter;
      const ok = okSearch && okRetailer && okChip;
      row.classList.toggle('tracking-hidden', !ok);
      row.style.setProperty('display', ok ? 'table-row' : 'none', 'important');
    });
  };
  function bind(){
    const root = scope(); if(!root) return; if(root.__wrathTrackingCalendarFixV22) return; root.__wrathTrackingCalendarFixV22 = true; root.__wrathTrackingBound = false;
    // Server-rendered calendar grid: do not overwrite it with JS.
    root.addEventListener('click', function(e){
      const tab = e.target.closest && e.target.closest('[data-tracking-panel]');
      if(tab){
        e.preventDefault();
        const panel = tab.getAttribute('data-tracking-panel') || 'live';
        showTrackingPanel(root, panel);
        try{
          window.parent.localStorage.setItem('wrath_tracking_panel', panel);
          const url = new URL(window.parent.location.href);
          url.searchParams.set('view', 'Tracking');
          url.searchParams.set('panel', panel);
          if(panel === 'calendar'){
            const card = root.querySelector('.tracking-calendar-card');
            let selected = (card && card.getAttribute('data-selected-date')) || '';
            const selectedDay = root.querySelector('.calendar-day.selected[data-cal-day-v30], .calendar-day.selected[data-calendar-date]');
            if(selectedDay){
              selected = selectedDay.getAttribute('data-cal-day-v30') || selectedDay.getAttribute('data-calendar-date') || selected;
            }
            if(selected){
              url.searchParams.set('cal_date', selected);
              url.searchParams.set('cal_month', selected.slice(0, 7));
              window.parent.localStorage.setItem('wrath_tracking_cal_date', selected);
            }
          }else{
            url.searchParams.delete('cal_date');
            url.searchParams.delete('cal_month');
          }
          window.parent.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
        }catch(err){}
        return false;
      }

      const calNav = e.target.closest && e.target.closest('[data-calendar-dir]');
      if(calNav){
        e.preventDefault();
        const dir = parseInt(calNav.getAttribute('data-calendar-dir') || '0', 10);
        const bounds = calendarBounds();
        if(!calMonth) calMonth = new Date(bounds.min.getFullYear(), bounds.min.getMonth(), 1);
        calMonth = new Date(calMonth.getFullYear(), calMonth.getMonth() + dir, 1);
        if(calMonth < bounds.min) calMonth = new Date(bounds.min);
        if(calMonth > bounds.max) calMonth = new Date(bounds.max);
        calSelected = null;
        renderCalendar(root);
        return false;
      }

      const calDay = e.target.closest && e.target.closest('[data-calendar-date]');
      if(calDay){
        e.preventDefault();
        calSelected = calDay.getAttribute('data-calendar-date') || '';
        renderCalendar(root);
        return false;
      }

      const chip = e.target.closest && e.target.closest('.tracking-chip');
      if(chip){ e.preventDefault(); chip.classList.toggle('active'); root.querySelectorAll('.tracking-chip').forEach(function(c){ if(c!==chip) c.classList.remove('active'); }); window.parent.__wrathTrackingSearch(); return false; }
      const btn = e.target.closest && e.target.closest('[data-silent-tracking="1"]');
      if(btn){
        try{ const frame = doc.getElementById('trackingSilentFrame'); if(frame){ if(btn.tagName==='A') btn.setAttribute('target','trackingSilentFrame'); if(btn.tagName==='BUTTON') btn.setAttribute('formtarget','trackingSilentFrame'); } }catch(err){}
        btn.classList.add('tracking-busy');
        if(btn.tagName === 'BUTTON'){
          const defaultLabel = (btn.classList.contains('tracking-refresh-all') || btn.classList.contains('orders-refresh')) ? '↻ Update All Tracking' : '↻ Update All';
          btn.dataset.labelDefault = btn.dataset.labelDefault || defaultLabel;
          btn.dataset.oldText = btn.dataset.oldText || btn.dataset.labelDefault || btn.textContent || defaultLabel; btn.textContent = 'Updating...';
          setTimeout(function(){ try{ btn.classList.remove('tracking-busy'); btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || defaultLabel; }catch(err){} }, 3200);
        } else {
          setTimeout(function(){ try{ btn.classList.remove('tracking-busy'); }catch(err){} }, 3200);
        }
      }
    }, true);
    const input = root.querySelector('#trackingSearchInput');
    const retailerSel = root.querySelector('#trackingRetailerFilter');
    if(input && !input.__bound){ input.__bound = true; input.addEventListener('input', function(){ window.parent.__wrathTrackingSearch(input.value); }, true); input.addEventListener('keydown', function(e){ if(e.key==='Enter'){ e.preventDefault(); return false; } }, true); }
    if(retailerSel && !retailerSel.__bound){ retailerSel.__bound = true; retailerSel.addEventListener('change', function(e){ e.preventDefault(); window.parent.__wrathTrackingSearch(); return false; }, true); }
    window.parent.__wrathTrackingSearch();
  }
  bind(); setTimeout(bind,250); setTimeout(bind,800);
})();
</script>
''', height=0)


    components.html(r"""
<script>
(function(){
  const doc = window.parent.document;
  function getRoot(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      const r = roots[i];
      try{
        const cs = window.parent.getComputedStyle(r);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return r;
      }catch(e){}
    }
    return roots[roots.length-1] || null;
  }
  function ymd(date){
    return date.getFullYear() + '-' + String(date.getMonth()+1).padStart(2,'0') + '-' + String(date.getDate()).padStart(2,'0');
  }
  function getOrders(root){
    try{
      const data = root.querySelector('#trackingCalendarData');
      return JSON.parse((data && data.getAttribute('data-orders')) || '[]') || [];
    }catch(e){ return []; }
  }
  function cleanStatus(s){
    return String(s || 'On the Way').replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,'');
  }
  function retailerClass(retailer){
    const r = String(retailer || '').toLowerCase();
    if(r.includes('pok') && r.includes('center')) return 'retailer-pokemon-center';
    if(r.includes('target')) return 'retailer-target';
    if(r.includes('walmart')) return 'retailer-walmart';
    if(r.includes('best buy')) return 'retailer-best-buy';
    if(r.includes('sam')) return 'retailer-sams-club';
    if(r.includes('costco')) return 'retailer-costco';
    if(r.includes('amazon')) return 'retailer-amazon';
    if(r.includes('nike')) return 'retailer-nike';
    if(r.includes('shopify')) return 'retailer-shopify';
    if(r.includes('crunchyroll')) return 'retailer-crunchyroll';
    return 'retailer-default';
  }
  function carrierClass(carrier){
    const c = String(carrier || '').toLowerCase();
    if(c.includes('fedex')) return 'carrier-fedex';
    if(c.includes('ups')) return 'carrier-ups';
    if(c.includes('usps')) return 'carrier-usps';
    return 'carrier-default';
  }
  function statusClass(status){
    const s = String(status || '').toLowerCase();
    if(s.includes('deliver') && !s.includes('out')) return 'status-delivered';
    if(s.includes('out for delivery')) return 'status-out';
    if(s.includes('lost') || s.includes('exception')) return 'status-lost';
    return 'status-transit';
  }
  function buildOrderCard(root, o){
    const doc = window.parent.document;
    const card = doc.createElement('div');
    card.className = 'calendar-order-card';

    let img;
    if(o.image){
      img = doc.createElement('img');
      img.className = 'calendar-order-img';
      img.src = o.image;
      img.onerror = function(){
        const fb = doc.createElement('div');
        fb.className = 'calendar-order-fallback';
        fb.textContent = o.emoji || '📦';
        img.replaceWith(fb);
      };
    }else{
      img = doc.createElement('div');
      img.className = 'calendar-order-fallback';
      img.textContent = o.emoji || '📦';
    }

    const main = doc.createElement('div');
    main.className = 'calendar-order-main';

    const title = doc.createElement('div');
    title.className = 'calendar-order-title';
    title.textContent = o.item || 'Product';

    const badges = doc.createElement('div');
    badges.className = 'calendar-order-badges';

    const retailer = doc.createElement('span');
    retailer.className = 'calendar-retailer-badge ' + retailerClass(o.retailer);
    retailer.textContent = o.retailer || 'Unknown';

    const carrier = doc.createElement('span');
    carrier.className = 'calendar-carrier-badge ' + carrierClass(o.carrier);
    carrier.textContent = o.carrier || 'Carrier';

    badges.appendChild(retailer);
    badges.appendChild(carrier);
    main.appendChild(title);
    main.appendChild(badges);

    const right = doc.createElement('div');
    right.className = 'calendar-order-right';

    if(o.qty){
      const qty = doc.createElement('span');
      qty.className = 'calendar-order-qty';
      qty.textContent = 'Qty x' + o.qty;
      right.appendChild(qty);
    }

    const status = doc.createElement('span');
    status.className = 'calendar-order-status ' + statusClass(o.status);
    status.textContent = cleanStatus(o.status);
    right.appendChild(status);

    card.appendChild(img);
    card.appendChild(main);
    card.appendChild(right);
    return card;
  }

  function dateLabel(dateKey, orders){
    if(orders && orders[0] && orders[0].dateLabel) return orders[0].dateLabel;
    if(!dateKey) return 'Select a delivery date';
    try{
      return new Date(dateKey + 'T00:00:00').toLocaleDateString(undefined, {weekday:'long', month:'long', day:'numeric', year:'numeric'});
    }catch(e){ return dateKey; }
  }
  function setPanel(root, dateKey){
    const list = root.querySelector('#trackingCalendarOrders');
    const title = root.querySelector('#trackingCalendarSelectedTitle');
    const sub = root.querySelector('#trackingCalendarSelectedSub');
    if(!list || !title || !sub) return;

    if(!dateKey){
      const today = new Date();
      dateKey = ymd(today);
    }

    const orders = getOrders(root).filter(o => String(o.date || '') === String(dateKey || ''));
    title.textContent = dateLabel(dateKey, orders);
    sub.textContent = orders.length
      ? `${orders.length} package${orders.length === 1 ? '' : 's'} expected (${orders.length} product${orders.length === 1 ? '' : 's'})`
      : 'No Packages Expected';

    list.innerHTML = '';
    if(!orders.length) return;
    orders.forEach(o => list.appendChild(buildOrderCard(root, o)));
  }

  function firstHighlightedDateInCurrentMonth(root){
    const selected = root.querySelector('.calendar-day.selected[data-calendar-date]');
    if(selected) return selected.getAttribute('data-calendar-date');
    const today = new Date();
    const todayKey = ymd(today);
    const todayBtn = root.querySelector('.calendar-day[data-calendar-date="' + todayKey + '"]');
    if(todayBtn) return todayKey;
    const firstDay = root.querySelector('.calendar-day[data-calendar-date]');
    return firstDay ? firstDay.getAttribute('data-calendar-date') : '';
  }
  function refreshPanel(root){
    if(!root) return;
    const dateKey = firstHighlightedDateInCurrentMonth(root);
    if(dateKey){
      root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(btn => {
        btn.classList.toggle('selected', btn.getAttribute('data-calendar-date') === dateKey);
      });
    }
    setPanel(root, dateKey);
  }
  function bind(){
    const root = getRoot();
    if(!root) return;
    if(root.__wrathCalendarRightPanelFixV22) {
      refreshPanel(root);
      return;
    }
    root.__wrathCalendarRightPanelFixV22 = true;

    root.addEventListener('click', function(e){
      const day = e.target.closest && e.target.closest('.calendar-day[data-calendar-date]');
      if(day){
        setTimeout(function(){
          root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(btn => btn.classList.remove('selected'));
          day.classList.add('selected');
          setPanel(root, day.getAttribute('data-calendar-date'));
        }, 0);
      }
      const nav = e.target.closest && e.target.closest('[data-calendar-dir]');
      if(nav){
        setTimeout(function(){ refreshPanel(root); }, 80);
        setTimeout(function(){ refreshPanel(root); }, 220);
      }
      const tab = e.target.closest && e.target.closest('[data-tracking-panel="calendar"]');
      if(tab){
        setTimeout(function(){ refreshPanel(root); }, 80);
        setTimeout(function(){ refreshPanel(root); }, 220);
      }
    }, true);

    setTimeout(function(){ refreshPanel(root); }, 60);
    setTimeout(function(){ refreshPanel(root); }, 250);
    setTimeout(function(){ refreshPanel(root); }, 800);
  }
  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 800);
})();
</script>
""", height=0)


    components.html(r"""
<script>
(function(){
  const doc = window.parent.document;
  function ymd(date){ return date.getFullYear() + '-' + String(date.getMonth()+1).padStart(2,'0') + '-' + String(date.getDate()).padStart(2,'0'); }
  function getRootFrom(el){
    const root = el && el.closest && el.closest('#trackingView');
    if(root) return root;
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    return roots[roots.length - 1] || null;
  }
  function getOrders(root){
    try{
      const data = root.querySelector('#trackingCalendarData');
      return JSON.parse((data && data.getAttribute('data-orders')) || '[]') || [];
    }catch(e){ return []; }
  }
  function cleanStatus(s){ return String(s || 'On the Way').replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,'') || 'On the Way'; }
  function retailerClass(retailer){
    const r = String(retailer || '').toLowerCase();
    if(r.includes('pok') && r.includes('center')) return 'retailer-pokemon-center';
    if(r.includes('target')) return 'retailer-target';
    if(r.includes('walmart')) return 'retailer-walmart';
    if(r.includes('best buy')) return 'retailer-best-buy';
    if(r.includes('sam')) return 'retailer-sams-club';
    if(r.includes('costco')) return 'retailer-costco';
    if(r.includes('amazon')) return 'retailer-amazon';
    if(r.includes('nike')) return 'retailer-nike';
    if(r.includes('shopify')) return 'retailer-shopify';
    if(r.includes('crunchyroll')) return 'retailer-crunchyroll';
    return 'retailer-default';
  }
  function carrierClass(carrier){
    const c = String(carrier || '').toLowerCase();
    if(c.includes('fedex')) return 'carrier-fedex';
    if(c.includes('ups')) return 'carrier-ups';
    if(c.includes('usps')) return 'carrier-usps';
    return 'carrier-default';
  }
  function statusClass(status){
    const s = String(status || '').toLowerCase();
    if(s.includes('deliver') && !s.includes('out')) return 'status-delivered';
    if(s.includes('out for delivery')) return 'status-out';
    if(s.includes('lost') || s.includes('exception')) return 'status-lost';
    return 'status-transit';
  }
  function labelFor(dateKey, orders){
    if(orders[0] && orders[0].dateLabel) return orders[0].dateLabel;
    try{return new Date(dateKey + 'T00:00:00').toLocaleDateString(undefined, {weekday:'long', month:'long', day:'numeric', year:'numeric'});}catch(e){return dateKey;}
  }
  function card(o){
    const c = doc.createElement('div');
    c.className = 'calendar-order-card';
    let img;
    if(o.image){
      img = doc.createElement('img');
      img.className = 'calendar-order-img';
      img.src = o.image;
    }else{
      img = doc.createElement('div');
      img.className = 'calendar-order-fallback';
      img.textContent = o.emoji || '📦';
    }
    const main = doc.createElement('div');
    main.className = 'calendar-order-main';
    const title = doc.createElement('div');
    title.className = 'calendar-order-title';
    title.textContent = o.item || 'Product';
    const badges = doc.createElement('div');
    badges.className = 'calendar-order-badges';
    const rb = doc.createElement('span');
    rb.className = 'calendar-retailer-badge ' + retailerClass(o.retailer);
    rb.textContent = o.retailer || 'Unknown';
    const cb = doc.createElement('span');
    cb.className = 'calendar-carrier-badge ' + carrierClass(o.carrier);
    cb.textContent = o.carrier || 'Carrier';
    badges.appendChild(rb); badges.appendChild(cb);
    main.appendChild(title); main.appendChild(badges);
    const right = doc.createElement('div');
    right.className = 'calendar-order-right';
    if(o.qty){ const q = doc.createElement('span'); q.className = 'calendar-order-qty'; q.textContent = 'Qty x' + o.qty; right.appendChild(q); }
    const st = doc.createElement('span');
    st.className = 'calendar-order-status ' + statusClass(o.status);
    st.textContent = cleanStatus(o.status);
    right.appendChild(st);
    c.appendChild(img); c.appendChild(main); c.appendChild(right);
    return c;
  }
  function update(root, dateKey){
    if(!root || !dateKey) return;
    const list = root.querySelector('#trackingCalendarOrders');
    const title = root.querySelector('#trackingCalendarSelectedTitle');
    const sub = root.querySelector('#trackingCalendarSelectedSub');
    if(!list || !title || !sub) return;

    root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(btn => {
      btn.classList.toggle('selected', btn.getAttribute('data-calendar-date') === dateKey);
    });

    const orders = getOrders(root).filter(o => String(o.date || '') === String(dateKey));
    title.textContent = labelFor(dateKey, orders);
    sub.textContent = orders.length ? `${orders.length} package${orders.length === 1 ? '' : 's'} expected (${orders.length} product${orders.length === 1 ? '' : 's'})` : 'No Packages Expected';
    list.innerHTML = '';
    orders.forEach(o => list.appendChild(card(o)));
  }

  window.parent.__wrathCalendarDayClickV22 = function(day){
    try{
      const root = getRootFrom(day);
      const dateKey = day.getAttribute('data-calendar-date') || '';
      update(root, dateKey);
      setTimeout(() => update(root, dateKey), 40);
      setTimeout(() => update(root, dateKey), 180);
    }catch(e){}
    return false;
  };

  function bindExistingCalendarDays(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    roots.forEach(root => {
      root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(day => {
        day.onclick = function(){ return window.parent.__wrathCalendarDayClickV22(day); };
        day.style.pointerEvents = 'auto';
        day.style.cursor = 'pointer';
      });
    });
  }
  bindExistingCalendarDays();
  setTimeout(bindExistingCalendarDays, 100);
  setTimeout(bindExistingCalendarDays, 400);
  setTimeout(bindExistingCalendarDays, 1000);

  if(!doc.__wrathCalendarClickFinalV22){
    doc.__wrathCalendarClickFinalV22 = true;
    doc.addEventListener('click', function(e){
      const day = e.target.closest && e.target.closest('.calendar-day[data-calendar-date]');
      if(day){
        const root = getRootFrom(day);
        const dateKey = day.getAttribute('data-calendar-date') || '';
        e.preventDefault();
        e.stopPropagation();
        update(root, dateKey);
        setTimeout(() => update(root, dateKey), 40);
        setTimeout(() => update(root, dateKey), 180);
        return false;
      }
    }, true);
  }

  setTimeout(function(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    const root = roots[roots.length - 1];
    if(root){
      const selected = root.querySelector('.calendar-day.selected[data-calendar-date]');
      const todayKey = ymd(new Date());
      update(root, selected ? selected.getAttribute('data-calendar-date') : todayKey);
    }
  }, 300);
})();
</script>
""", height=0)


    components.html(r"""
<script>
(function(){
  const doc = window.parent.document;
  const win = window.parent;

  function roots(){
    return Array.from(doc.querySelectorAll('#trackingView'));
  }
  function getRootFrom(el){
    const direct = el && el.closest && el.closest('#trackingView');
    if(direct) return direct;
    const all = roots();
    for(let i=all.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(all[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return all[i];
      }catch(e){}
    }
    return all[all.length - 1] || null;
  }
  function ymd(date){
    return date.getFullYear() + '-' + String(date.getMonth()+1).padStart(2,'0') + '-' + String(date.getDate()).padStart(2,'0');
  }
  function getOrders(root){
    try{
      const data = root.querySelector('#trackingCalendarData');
      return JSON.parse((data && data.getAttribute('data-orders')) || '[]') || [];
    }catch(e){ return []; }
  }
  function cleanStatus(s){
    return String(s || 'On the Way').replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,'') || 'On the Way';
  }
  function retailerClass(retailer){
    const r = String(retailer || '').toLowerCase();
    if(r.includes('pok') && r.includes('center')) return 'retailer-pokemon-center';
    if(r.includes('target')) return 'retailer-target';
    if(r.includes('walmart')) return 'retailer-walmart';
    if(r.includes('best buy')) return 'retailer-best-buy';
    if(r.includes('sam')) return 'retailer-sams-club';
    if(r.includes('costco')) return 'retailer-costco';
    if(r.includes('amazon')) return 'retailer-amazon';
    if(r.includes('nike')) return 'retailer-nike';
    if(r.includes('shopify')) return 'retailer-shopify';
    if(r.includes('crunchyroll')) return 'retailer-crunchyroll';
    return 'retailer-default';
  }
  function carrierClass(carrier){
    const c = String(carrier || '').toLowerCase();
    if(c.includes('fedex')) return 'carrier-fedex';
    if(c.includes('ups')) return 'carrier-ups';
    if(c.includes('usps')) return 'carrier-usps';
    return 'carrier-default';
  }
  function statusClass(status){
    const s = String(status || '').toLowerCase();
    if(s.includes('deliver') && !s.includes('out')) return 'status-delivered';
    if(s.includes('out for delivery')) return 'status-out';
    if(s.includes('lost') || s.includes('exception')) return 'status-lost';
    return 'status-transit';
  }
  function labelFor(dateKey, orders){
    if(orders[0] && orders[0].dateLabel) return orders[0].dateLabel;
    try{
      return new Date(dateKey + 'T00:00:00').toLocaleDateString(undefined, {weekday:'long', month:'long', day:'numeric', year:'numeric'});
    }catch(e){ return dateKey; }
  }
  function card(o){
    const c = doc.createElement('div');
    c.className = 'calendar-order-card';

    let img;
    if(o.image){
      img = doc.createElement('img');
      img.className = 'calendar-order-img';
      img.src = o.image;
      img.onerror = function(){
        const fb = doc.createElement('div');
        fb.className = 'calendar-order-fallback';
        fb.textContent = o.emoji || '📦';
        img.replaceWith(fb);
      };
    }else{
      img = doc.createElement('div');
      img.className = 'calendar-order-fallback';
      img.textContent = o.emoji || '📦';
    }

    const main = doc.createElement('div');
    main.className = 'calendar-order-main';

    const title = doc.createElement('div');
    title.className = 'calendar-order-title';
    title.textContent = o.item || 'Product';

    const badges = doc.createElement('div');
    badges.className = 'calendar-order-badges';

    const rb = doc.createElement('span');
    rb.className = 'calendar-retailer-badge ' + retailerClass(o.retailer);
    rb.textContent = o.retailer || 'Unknown';

    const cb = doc.createElement('span');
    cb.className = 'calendar-carrier-badge ' + carrierClass(o.carrier);
    cb.textContent = o.carrier || 'Carrier';

    badges.appendChild(rb);
    badges.appendChild(cb);
    main.appendChild(title);
    main.appendChild(badges);

    const right = doc.createElement('div');
    right.className = 'calendar-order-right';

    if(o.qty){
      const qty = doc.createElement('span');
      qty.className = 'calendar-order-qty';
      qty.textContent = 'Qty x' + o.qty;
      right.appendChild(qty);
    }

    const st = doc.createElement('span');
    st.className = 'calendar-order-status ' + statusClass(o.status);
    st.textContent = cleanStatus(o.status);
    right.appendChild(st);

    c.appendChild(img);
    c.appendChild(main);
    c.appendChild(right);
    return c;
  }
  function updateUrl(panel, dateKey){
    try{
      const currentView = new URLSearchParams(win.location.search || '').get('view') || 'Dashboard';
      if(currentView !== 'Tracking') return;
      const url = new URL(win.location.href);
      url.searchParams.set('view', 'Tracking');
      url.searchParams.set('panel', panel || 'calendar');
      if(dateKey){
        url.searchParams.set('cal_date', dateKey);
        url.searchParams.set('cal_month', dateKey.slice(0, 7));
      }
      win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
    }catch(e){}
  }
  function updateDate(root, dateKey){
    if(!root || !dateKey) return false;

    try{
      win.localStorage.setItem('wrath_tracking_panel', 'calendar');
      win.localStorage.setItem('wrath_tracking_cal_date', dateKey);
    }catch(e){}

    root.querySelectorAll('[data-tracking-panel]').forEach(tab => {
      tab.classList.toggle('active', tab.getAttribute('data-tracking-panel') === 'calendar');
    });
    root.querySelectorAll('[data-tracking-panel-view]').forEach(view => {
      view.style.display = view.getAttribute('data-tracking-panel-view') === 'calendar' ? '' : 'none';
    });

    root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(btn => {
      btn.classList.toggle('selected', btn.getAttribute('data-calendar-date') === dateKey);
    });

    const list = root.querySelector('#trackingCalendarOrders');
    const title = root.querySelector('#trackingCalendarSelectedTitle');
    const sub = root.querySelector('#trackingCalendarSelectedSub');
    if(list && title && sub){
      const orders = getOrders(root).filter(o => String(o.date || '') === String(dateKey));
      title.textContent = labelFor(dateKey, orders);
      sub.textContent = orders.length
        ? `${orders.length} package${orders.length === 1 ? '' : 's'} expected (${orders.length} product${orders.length === 1 ? '' : 's'})`
        : 'No Packages Expected';
      list.innerHTML = '';
      orders.forEach(o => list.appendChild(card(o)));
    }

    updateUrl('calendar', dateKey);
    return false;
  }

  win.__wrathCalendarDateClickV24 = function(el){
    const root = getRootFrom(el);
    const dateKey = el && el.getAttribute('data-calendar-date');
    return updateDate(root, dateKey);
  };

  win.__wrathTrackingPanelClickV24 = function(panel){
    const root = getRootFrom(null);
    if(!root) return false;
    panel = panel || 'live';
    try{ win.localStorage.setItem('wrath_tracking_panel', panel); }catch(e){}

    root.querySelectorAll('[data-tracking-panel]').forEach(tab => {
      tab.classList.toggle('active', tab.getAttribute('data-tracking-panel') === panel);
    });
    root.querySelectorAll('[data-tracking-panel-view]').forEach(view => {
      view.style.display = view.getAttribute('data-tracking-panel-view') === panel ? '' : 'none';
    });

    if(panel === 'calendar'){
      let dateKey = '';
      try{ dateKey = win.localStorage.getItem('wrath_tracking_cal_date') || ''; }catch(e){}
      const selected = root.querySelector('.calendar-day.selected[data-calendar-date]');
      if(selected) dateKey = selected.getAttribute('data-calendar-date') || dateKey;
      if(!dateKey) dateKey = ymd(new Date());
      updateDate(root, dateKey);
    }else{
      updateUrl('live', null);
    }
    return false;
  };

  function bindClicks(){
    if(doc.__wrathCalendarNoRefreshV24) return;
    doc.__wrathCalendarNoRefreshV24 = true;

    doc.addEventListener('click', function(e){
      const day = e.target.closest && e.target.closest('.calendar-day[data-calendar-date]');
      if(day){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathCalendarDateClickV24(day);
        return false;
      }

      const tab = e.target.closest && e.target.closest('[data-tracking-panel]');
      if(tab){
        const panel = tab.getAttribute('data-tracking-panel') || 'live';
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathTrackingPanelClickV24(panel);
        return false;
      }
    }, true);
  }

  function restorePanel(){
    const currentView = new URLSearchParams(win.location.search || '').get('view') || '';
    if(currentView !== 'Tracking') return;
    const root = getRootFrom(null);
    if(!root) return;

    const params = new URLSearchParams(win.location.search || '');
    let panel = params.get('panel') || '';
    if(!panel){
      try{ panel = win.localStorage.getItem('wrath_tracking_panel') || ''; }catch(e){}
    }
    if(panel !== 'calendar' && panel !== 'live') panel = 'live';

    if(panel === 'calendar'){
      let dateKey = params.get('cal_date') || '';
      if(!dateKey){
        try{ dateKey = win.localStorage.getItem('wrath_tracking_cal_date') || ''; }catch(e){}
      }
      if(!dateKey) dateKey = ymd(new Date());
      updateDate(root, dateKey);
    }else{
      win.__wrathTrackingPanelClickV24('live');
    }
  }

  bindClicks();
  setTimeout(restorePanel, 60);
  setTimeout(restorePanel, 250);
  setTimeout(restorePanel, 800);
})();
</script>
""", height=0)


    components.html(r"""
<script>
(function(){
  const doc = window.parent.document;
  const win = window.parent;

  function getRootFrom(el){
    const direct = el && el.closest && el.closest('#trackingView');
    if(direct) return direct;
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return roots[i];
      }catch(e){}
    }
    return roots[roots.length - 1] || null;
  }
  function getOrders(root){
    try{
      const data = root.querySelector('#trackingCalendarData');
      return JSON.parse((data && data.getAttribute('data-orders')) || '[]') || [];
    }catch(e){ return []; }
  }
  function cleanStatus(s){
    return String(s || 'On the Way').replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,'') || 'On the Way';
  }
  function retailerClass(retailer){
    const r = String(retailer || '').toLowerCase();
    if(r.includes('pok') && r.includes('center')) return 'retailer-pokemon-center';
    if(r.includes('target')) return 'retailer-target';
    if(r.includes('walmart')) return 'retailer-walmart';
    if(r.includes('best buy')) return 'retailer-best-buy';
    if(r.includes('sam')) return 'retailer-sams-club';
    if(r.includes('costco')) return 'retailer-costco';
    if(r.includes('amazon')) return 'retailer-amazon';
    if(r.includes('nike')) return 'retailer-nike';
    if(r.includes('shopify')) return 'retailer-shopify';
    if(r.includes('crunchyroll')) return 'retailer-crunchyroll';
    return 'retailer-default';
  }
  function carrierClass(carrier){
    const c = String(carrier || '').toLowerCase();
    if(c.includes('fedex')) return 'carrier-fedex';
    if(c.includes('ups')) return 'carrier-ups';
    if(c.includes('usps')) return 'carrier-usps';
    return 'carrier-default';
  }
  function statusClass(status){
    const s = String(status || '').toLowerCase();
    if(s.includes('deliver') && !s.includes('out')) return 'status-delivered';
    if(s.includes('out for delivery')) return 'status-out';
    if(s.includes('lost') || s.includes('exception')) return 'status-lost';
    return 'status-transit';
  }
  function labelFor(dateKey, orders){
    if(orders[0] && orders[0].dateLabel) return orders[0].dateLabel;
    try{
      return new Date(dateKey + 'T00:00:00').toLocaleDateString(undefined, {weekday:'long', month:'long', day:'numeric', year:'numeric'});
    }catch(e){ return dateKey; }
  }
  function card(o){
    const c = doc.createElement('div');
    c.className = 'calendar-order-card';
    let img;
    if(o.image){
      img = doc.createElement('img');
      img.className = 'calendar-order-img';
      img.src = o.image;
      img.onerror = function(){
        const fb = doc.createElement('div');
        fb.className = 'calendar-order-fallback';
        fb.textContent = o.emoji || '📦';
        img.replaceWith(fb);
      };
    }else{
      img = doc.createElement('div');
      img.className = 'calendar-order-fallback';
      img.textContent = o.emoji || '📦';
    }

    const main = doc.createElement('div');
    main.className = 'calendar-order-main';

    const title = doc.createElement('div');
    title.className = 'calendar-order-title';
    title.textContent = o.item || 'Product';

    const badges = doc.createElement('div');
    badges.className = 'calendar-order-badges';

    const rb = doc.createElement('span');
    rb.className = 'calendar-retailer-badge ' + retailerClass(o.retailer);
    rb.textContent = o.retailer || 'Unknown';

    const cb = doc.createElement('span');
    cb.className = 'calendar-carrier-badge ' + carrierClass(o.carrier);
    cb.textContent = o.carrier || 'Carrier';

    badges.appendChild(rb);
    badges.appendChild(cb);
    main.appendChild(title);
    main.appendChild(badges);

    const right = doc.createElement('div');
    right.className = 'calendar-order-right';

    if(o.qty){
      const qty = doc.createElement('span');
      qty.className = 'calendar-order-qty';
      qty.textContent = 'Qty x' + o.qty;
      right.appendChild(qty);
    }

    const st = doc.createElement('span');
    st.className = 'calendar-order-status ' + statusClass(o.status);
    st.textContent = cleanStatus(o.status);
    right.appendChild(st);

    c.appendChild(img);
    c.appendChild(main);
    c.appendChild(right);
    return c;
  }
  function replaceUrl(panel, dateKey){
    try{
      const currentView = new URLSearchParams(win.location.search || '').get('view') || 'Dashboard';
      if(currentView !== 'Tracking') return;
      const url = new URL(win.location.href);
      url.searchParams.set('view', 'Tracking');
      url.searchParams.set('panel', panel || 'live');
      if(dateKey){
        url.searchParams.set('cal_date', dateKey);
        url.searchParams.set('cal_month', dateKey.slice(0, 7));
      }
      win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
    }catch(e){}
  }
  function switchPanel(root, panel){
    if(!root) return false;
    panel = panel || 'live';
    root.querySelectorAll('[data-tracking-panel]').forEach(t => t.classList.toggle('active', t.getAttribute('data-tracking-panel') === panel));
    root.querySelectorAll('[data-tracking-panel-view]').forEach(v => {
      v.style.display = v.getAttribute('data-tracking-panel-view') === panel ? '' : 'none';
    });
    try{ win.localStorage.setItem('wrath_tracking_panel', panel); }catch(e){}
    if(panel === 'live'){
      replaceUrl('live', null);
    }else{
      let dateKey = '';
      const selected = root.querySelector('.calendar-day.selected[data-cal-day-v30], .calendar-day.selected[data-calendar-date]');
      if(selected) dateKey = selected.getAttribute('data-cal-day-v30') || selected.getAttribute('data-calendar-date') || '';
      if(!dateKey){
        try{ dateKey = win.localStorage.getItem('wrath_tracking_cal_date') || ''; }catch(e){}
      }
      if(dateKey) replaceUrl('calendar', dateKey);
      else{
        try{
          const currentView = new URLSearchParams(win.location.search || '').get('view') || 'Dashboard';
          if(currentView === 'Tracking'){
            const url = new URL(win.location.href);
            url.searchParams.set('view', 'Tracking');
            url.searchParams.set('panel', 'calendar');
            win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
          }
        }catch(e){}
      }
    }
    return false;
  }
  function updateDate(root, dateKey){
    if(!root || !dateKey) return false;
    switchPanel(root, 'calendar');

    try{
      win.localStorage.setItem('wrath_tracking_panel', 'calendar');
      win.localStorage.setItem('wrath_tracking_cal_date', dateKey);
    }catch(e){}

    root.querySelectorAll('.calendar-day[data-calendar-date]').forEach(d => {
      d.classList.toggle('selected', d.getAttribute('data-calendar-date') === dateKey);
    });

    const orders = getOrders(root).filter(o => String(o.date || '') === String(dateKey));
    const title = root.querySelector('#trackingCalendarSelectedTitle');
    const sub = root.querySelector('#trackingCalendarSelectedSub');
    const list = root.querySelector('#trackingCalendarOrders');

    if(title) title.textContent = labelFor(dateKey, orders);
    if(sub) sub.textContent = orders.length
      ? `${orders.length} package${orders.length === 1 ? '' : 's'} expected (${orders.length} product${orders.length === 1 ? '' : 's'})`
      : 'No Packages Expected';
    if(list){
      list.innerHTML = '';
      orders.forEach(o => list.appendChild(card(o)));
    }

    replaceUrl('calendar', dateKey);
    return false;
  }

  win.__wrathCalendarDateClickV26 = function(el){
    return updateDate(getRootFrom(el), el && el.getAttribute('data-calendar-date'));
  };
  win.__wrathCalendarDateClickV24 = win.__wrathCalendarDateClickV26;

  win.__wrathTrackingPanelClickV26 = function(panel){
    const root = getRootFrom(null);
    if(panel === 'calendar'){
      const selected = root && root.querySelector('.calendar-day.selected[data-calendar-date]');
      let dateKey = selected ? selected.getAttribute('data-calendar-date') : '';
      try{ dateKey = dateKey || win.localStorage.getItem('wrath_tracking_cal_date') || ''; }catch(e){}
      if(dateKey) return updateDate(root, dateKey);
      return switchPanel(root, 'calendar');
    }
    return switchPanel(root, 'live');
  };
  win.__wrathTrackingPanelClickV24 = win.__wrathTrackingPanelClickV26;

  if(!doc.__wrathNoRefreshCalendarV26){
    doc.__wrathNoRefreshCalendarV26 = true;
    doc.addEventListener('click', function(e){
      const day = e.target.closest && e.target.closest('.calendar-day[data-calendar-date]');
      if(day){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathCalendarDateClickV26(day);
        return false;
      }

      const tab = e.target.closest && e.target.closest('[data-tracking-panel]');
      if(tab){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathTrackingPanelClickV26(tab.getAttribute('data-tracking-panel') || 'live');
        return false;
      }
    }, true);
  }
})();
</script>
""", height=0)


    components.html(r"""
<script>
(function(){
  const doc = window.parent.document;
  const win = window.parent;

  function getRootFrom(el){
    const direct = el && el.closest && el.closest('#trackingView');
    if(direct) return direct;
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return roots[i];
      }catch(e){}
    }
    return roots[roots.length - 1] || null;
  }

  if(!doc.__wrathCalendarArrowSelfV28){
    doc.__wrathCalendarArrowSelfV28 = true;
    doc.addEventListener('click', function(e){
      const arrow = e.target.closest && e.target.closest('.calendar-nav[data-calendar-dir]');
      if(!arrow) return;
      e.preventDefault();
      e.stopPropagation();
      if(e.stopImmediatePropagation) e.stopImmediatePropagation();

      // Use same-tab navigation as fallback because the calendar HTML is server-built.
      // This prevents browser/new-tab behavior and keeps it in the same Streamlit page.
      const href = arrow.getAttribute('href') || '#';
      if(href && href !== '#'){
        win.location.href = href;
      }
      return false;
    }, true);
  }
})();
</script>
""", height=0)




    components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;
  const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];

  function pad(n){ return String(n).padStart(2, "0"); }
  function ymd(d){ return d.getFullYear() + "-" + pad(d.getMonth()+1) + "-" + pad(d.getDate()); }
  function parseMonth(s){
    const m = String(s || "").match(/^(\d{4})-(\d{2})$/);
    if(!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, 1);
  }
  function monthKey(d){ return d.getFullYear() + "-" + pad(d.getMonth()+1); }
  function formatDateLabel(key){
    try{
      return new Date(key + "T00:00:00").toLocaleDateString(undefined, {weekday:"long", month:"long", day:"numeric", year:"numeric"});
    }catch(e){ return key; }
  }
  function getRoot(el){
    const direct = el && el.closest && el.closest("#trackingView");
    if(direct) return direct;
    const roots = Array.from(doc.querySelectorAll("#trackingView"));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== "none" && cs.visibility !== "hidden") return roots[i];
      }catch(e){}
    }
    return roots[roots.length - 1] || null;
  }
  function getCard(root){ return root && root.querySelector(".tracking-calendar-card"); }
  function getOrders(root){
    try{
      const data = root.querySelector("#trackingCalendarData");
      return JSON.parse((data && data.getAttribute("data-orders")) || "[]") || [];
    }catch(e){ return []; }
  }
  function cleanStatus(s){
    return String(s || "On the Way").replace(/^✅\s*|^🚚\s*|^🏷️\s*|^📦\s*/,"") || "On the Way";
  }
  function retailerClass(retailer){
    const r = String(retailer || "").toLowerCase();
    if(r.includes("pok") && r.includes("center")) return "retailer-pokemon-center";
    if(r.includes("target")) return "retailer-target";
    if(r.includes("walmart")) return "retailer-walmart";
    if(r.includes("best buy")) return "retailer-best-buy";
    if(r.includes("sam")) return "retailer-sams-club";
    if(r.includes("costco")) return "retailer-costco";
    if(r.includes("amazon")) return "retailer-amazon";
    if(r.includes("nike")) return "retailer-nike";
    if(r.includes("shopify")) return "retailer-shopify";
    if(r.includes("crunchyroll")) return "retailer-crunchyroll";
    return "retailer-default";
  }
  function carrierClass(carrier){
    const c = String(carrier || "").toLowerCase();
    if(c.includes("fedex")) return "carrier-fedex";
    if(c.includes("ups")) return "carrier-ups";
    if(c.includes("usps")) return "carrier-usps";
    return "carrier-default";
  }
  function statusClass(status){
    const s = String(status || "").toLowerCase();
    if(s.includes("deliver") && !s.includes("out")) return "status-delivered";
    if(s.includes("out for delivery")) return "status-out";
    if(s.includes("lost") || s.includes("exception")) return "status-lost";
    return "status-transit";
  }
  function makeCard(o){
    const c = doc.createElement("div");
    c.className = "calendar-order-card";

    let img;
    if(o.image){
      img = doc.createElement("img");
      img.className = "calendar-order-img";
      img.src = o.image;
      img.onerror = function(){
        const fb = doc.createElement("div");
        fb.className = "calendar-order-fallback";
        fb.textContent = o.emoji || "📦";
        img.replaceWith(fb);
      };
    }else{
      img = doc.createElement("div");
      img.className = "calendar-order-fallback";
      img.textContent = o.emoji || "📦";
    }

    const main = doc.createElement("div");
    main.className = "calendar-order-main";
    const title = doc.createElement("div");
    title.className = "calendar-order-title";
    title.textContent = o.item || "Product";

    const badges = doc.createElement("div");
    badges.className = "calendar-order-badges";

    const rb = doc.createElement("span");
    rb.className = "calendar-retailer-badge " + retailerClass(o.retailer);
    rb.textContent = o.retailer || "Unknown";

    const cb = doc.createElement("span");
    cb.className = "calendar-carrier-badge " + carrierClass(o.carrier);
    cb.textContent = o.carrier || "Carrier";

    badges.appendChild(rb);
    badges.appendChild(cb);
    main.appendChild(title);
    main.appendChild(badges);

    const right = doc.createElement("div");
    right.className = "calendar-order-right";
    if(o.qty){
      const qty = doc.createElement("span");
      qty.className = "calendar-order-qty";
      qty.textContent = "Qty x" + o.qty;
      right.appendChild(qty);
    }

    const st = doc.createElement("span");
    st.className = "calendar-order-status " + statusClass(o.status);
    st.textContent = cleanStatus(o.status);
    right.appendChild(st);

    c.appendChild(img);
    c.appendChild(main);
    c.appendChild(right);
    return c;
  }
  function setUrl(panel, dateKey, monthDate){
    try{
      const currentView = new URLSearchParams(win.location.search || '').get('view') || 'Dashboard';
      if(currentView !== 'Tracking') return;
      const url = new URL(win.location.href);
      url.searchParams.set("view", "Tracking");
      url.searchParams.set("panel", panel || "calendar");
      if(monthDate) url.searchParams.set("cal_month", monthKey(monthDate));
      if(dateKey) url.searchParams.set("cal_date", dateKey);
      win.history.replaceState(null, "", url.pathname + "?" + url.searchParams.toString() + "#trackingView");
    }catch(e){}
  }
  function updatePanel(root, dateKey){
    const orders = getOrders(root).filter(o => String(o.date || "") === String(dateKey || ""));
    const title = root.querySelector("#trackingCalendarSelectedTitle");
    const sub = root.querySelector("#trackingCalendarSelectedSub");
    const list = root.querySelector("#trackingCalendarOrders");

    if(title) title.textContent = (orders[0] && orders[0].dateLabel) || formatDateLabel(dateKey);
    if(sub) sub.textContent = orders.length
      ? `${orders.length} package${orders.length === 1 ? "" : "s"} expected (${orders.length} product${orders.length === 1 ? "" : "s"})`
      : "No Packages Expected";
    if(list){
      list.innerHTML = "";
      orders.forEach(o => list.appendChild(makeCard(o)));
    }
  }
  function renderMonth(root, monthDate, selectedKey){
    const card = getCard(root);
    if(!card) return;
    const grid = root.querySelector("#trackingCalendarGrid");
    const title = root.querySelector("#trackingCalendarMonth");
    if(!grid || !title) return;

    const min = parseMonth(card.getAttribute("data-min-month")) || new Date();
    const max = parseMonth(card.getAttribute("data-max-month")) || new Date(2028, 11, 1);
    monthDate = new Date(monthDate.getFullYear(), monthDate.getMonth(), 1);
    if(monthDate < min) monthDate = new Date(min);
    if(monthDate > max) monthDate = new Date(max);

    const todayKey = ymd(new Date());
    if(!selectedKey || !selectedKey.startsWith(monthKey(monthDate))){
      selectedKey = monthKey(monthDate) === todayKey.slice(0,7) ? todayKey : monthKey(monthDate) + "-01";
    }

    card.setAttribute("data-current-month", monthKey(monthDate));
    card.setAttribute("data-selected-date", selectedKey);
    title.textContent = MONTHS[monthDate.getMonth()] + " " + monthDate.getFullYear();

    const counts = {};
    getOrders(root).forEach(o => {
      if(o.date) counts[o.date] = (counts[o.date] || 0) + 1;
    });

    grid.innerHTML = "";
    const first = new Date(monthDate.getFullYear(), monthDate.getMonth(), 1).getDay();
    const days = new Date(monthDate.getFullYear(), monthDate.getMonth()+1, 0).getDate();

    for(let i=0;i<first;i++){
      const blank = doc.createElement("span");
      blank.className = "calendar-day blank";
      grid.appendChild(blank);
    }

    for(let day=1; day<=days; day++){
      const key = monthKey(monthDate) + "-" + pad(day);
      const a = doc.createElement("a");
      a.className = "calendar-day";
      a.href = "#";
      a.setAttribute("data-cal-day-v30", key);
      a.textContent = String(day);
      if(key === todayKey) a.classList.add("today");
      if(counts[key]) a.classList.add("has-delivery");
      if(key === selectedKey) a.classList.add("selected");
      a.onclick = function(){ return win.__wrathCalendarDateClickV30(a); };
      grid.appendChild(a);
    }

    const prev = root.querySelector("[data-cal-nav-v30='-1']");
    const next = root.querySelector("[data-cal-nav-v30='1']");
    const prevMonth = new Date(monthDate.getFullYear(), monthDate.getMonth()-1, 1);
    const nextMonth = new Date(monthDate.getFullYear(), monthDate.getMonth()+1, 1);
    if(prev) prev.classList.toggle("disabled", prevMonth < min);
    if(next) next.classList.toggle("disabled", nextMonth > max);

    updatePanel(root, selectedKey);
    setUrl("calendar", selectedKey, monthDate);
  }

  win.__wrathCalendarDateClickV30 = function(el){
    const root = getRoot(el);
    if(!root || !el) return false;
    const key = el.getAttribute("data-cal-day-v30") || el.getAttribute("data-calendar-date");
    const card = getCard(root);
    const monthDate = parseMonth(card && card.getAttribute("data-current-month")) || new Date();
    renderMonth(root, monthDate, key);
    return false;
  };

  win.__wrathCalendarArrowClickV30 = function(el){
    const root = getRoot(el);
    const card = getCard(root);
    if(!root || !card || !el || el.classList.contains("disabled")) return false;
    const dir = Number(el.getAttribute("data-cal-nav-v30") || 0);
    const current = parseMonth(card.getAttribute("data-current-month")) || new Date();
    const next = new Date(current.getFullYear(), current.getMonth() + dir, 1);
    renderMonth(root, next, "");
    return false;
  };

  if(!doc.__wrathCalendarV30Bound){
    doc.__wrathCalendarV30Bound = true;
    doc.addEventListener("click", function(e){
      const day = e.target.closest && e.target.closest("[data-cal-day-v30]");
      if(day){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathCalendarDateClickV30(day);
        return false;
      }
      const arrow = e.target.closest && e.target.closest("[data-cal-nav-v30]");
      if(arrow){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        win.__wrathCalendarArrowClickV30(arrow);
        return false;
      }
    }, true);
  }

  function updateClock(){
    const d = new Date();
    const dateText = d.toLocaleDateString("en-US", {month:"short", day:"numeric", year:"numeric"});
    const timeText = d.toLocaleTimeString("en-US", {hour:"numeric", minute:"2-digit", second:"2-digit"});
    doc.querySelectorAll("#dashboardView .datebox[data-live-clock='1']").forEach(box => {
      const ds = box.querySelector(".date-text");
      const ts = box.querySelector(".time-text");
      if(ds) ds.textContent = dateText;
      if(ts) ts.textContent = timeText;
    });
  }
  updateClock();
  if(!win.__wrathClockV30){
    win.__wrathClockV30 = win.setInterval(updateClock, 1000);
  }

  // Re-render current month only when the actual page is Tracking.
  // This stops Dashboard/Orders/etc. refreshes from being pushed back to Calendar.
  setTimeout(function(){
    const currentView = new URLSearchParams(win.location.search || "").get("view") || "Dashboard";
    if(currentView !== "Tracking") return;
    const root = getRoot(null);
    if(!root) return;
    const card = getCard(root);
    if(!card) return;
    const monthDate = parseMonth(card.getAttribute("data-current-month")) || new Date();
    const selected = card.getAttribute("data-selected-date") || ymd(new Date());
    renderMonth(root, monthDate, selected);
  }, 80);
})();
</script>
""", height=0)


components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function getTrackingRoot(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return roots[i];
      }catch(e){}
    }
    return roots[roots.length - 1] || null;
  }

  function currentTrackingPanel(root){
    if(!root) return 'live';
    const cal = root.querySelector('[data-tracking-panel-view="calendar"]');
    if(cal && win.getComputedStyle(cal).display !== 'none') return 'calendar';
    return 'live';
  }

  function syncTrackingPanelUrl(){
    try{
      const params = new URLSearchParams(win.location.search || '');
      if((params.get('view') || '') !== 'Tracking') return;

      const root = getTrackingRoot();
      const panel = currentTrackingPanel(root);
      params.set('view', 'Tracking');
      params.set('panel', panel);

      if(panel === 'calendar'){
        let dateKey = '';
        const card = root && root.querySelector('.tracking-calendar-card');
        if(card) dateKey = card.getAttribute('data-selected-date') || '';
        const selected = root && root.querySelector('.calendar-day.selected[data-cal-day-v30], .calendar-day.selected[data-calendar-date]');
        if(selected) dateKey = selected.getAttribute('data-cal-day-v30') || selected.getAttribute('data-calendar-date') || dateKey;
        if(dateKey){
          params.set('cal_date', dateKey);
          params.set('cal_month', dateKey.slice(0, 7));
          try{ win.localStorage.setItem('wrath_tracking_cal_date', dateKey); }catch(e){}
        }
      }else{
        params.delete('cal_date');
        params.delete('cal_month');
      }

      try{ win.localStorage.setItem('wrath_tracking_panel', panel); }catch(e){}
      win.history.replaceState(null, '', win.location.pathname + '?' + params.toString() + '#trackingView');
    }catch(e){}
  }

  if(!doc.__wrathSyncTrackingPanelV36){
    doc.__wrathSyncTrackingPanelV36 = true;
    doc.addEventListener('click', function(e){
      if(e.target.closest && e.target.closest('#trackingView [data-tracking-panel], #trackingView [data-cal-day-v30], #trackingView [data-calendar-date], #trackingView [data-cal-nav-v30]')){
        setTimeout(syncTrackingPanelUrl, 30);
        setTimeout(syncTrackingPanelUrl, 180);
      }
    }, true);
    win.addEventListener('beforeunload', syncTrackingPanelUrl);
  }

  setTimeout(syncTrackingPanelUrl, 120);
})();
</script>
""", height=0)


components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function params(){ return new URLSearchParams(win.location.search || ''); }
  function currentView(){ return params().get('view') || 'Dashboard'; }
  function getTrackingRoot(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return roots[i];
      }catch(e){}
    }
    return roots[roots.length - 1] || null;
  }
  function setPanelUi(root, panel){
    if(!root) return;
    root.querySelectorAll('[data-tracking-panel]').forEach(tab => {
      tab.classList.toggle('active', tab.getAttribute('data-tracking-panel') === panel);
    });
    root.querySelectorAll('[data-tracking-panel-view]').forEach(view => {
      view.style.display = view.getAttribute('data-tracking-panel-view') === panel ? '' : 'none';
    });
  }
  function selectedDate(root){
    if(!root) return '';
    const sel = root.querySelector('.calendar-day.selected[data-cal-day-v30], .calendar-day.selected[data-calendar-date]');
    if(sel) return sel.getAttribute('data-cal-day-v30') || sel.getAttribute('data-calendar-date') || '';
    const card = root.querySelector('.tracking-calendar-card');
    if(card) return card.getAttribute('data-selected-date') || '';
    return '';
  }
  function setTrackingUrl(panel, dateKey){
    try{
      if(currentView() !== 'Tracking') return;
      const u = new URL(win.location.href);
      u.searchParams.set('view', 'Tracking');
      u.searchParams.set('panel', panel || 'live');
      if(panel === 'calendar' && dateKey){
        u.searchParams.set('cal_date', dateKey);
        u.searchParams.set('cal_month', dateKey.slice(0,7));
      }else{
        u.searchParams.delete('cal_date');
        u.searchParams.delete('cal_month');
      }
      win.history.replaceState(null, '', u.pathname + '?' + u.searchParams.toString() + '#trackingView');
    }catch(e){}
  }
  function persistPanel(panel, root){
    try{ win.localStorage.setItem('wrath_tracking_panel', panel); }catch(e){}
    if(panel === 'calendar'){
      const dateKey = selectedDate(root);
      if(dateKey){
        try{ win.localStorage.setItem('wrath_tracking_cal_date', dateKey); }catch(e){}
      }
      setTrackingUrl('calendar', dateKey);
    }else{
      setTrackingUrl('live', '');
    }
  }
  function applyInitialPanel(){
    if(currentView() !== 'Tracking') return;
    const root = getTrackingRoot();
    if(!root) return;
    const p = params();
    let panel = (p.get('panel') || '').toLowerCase();
    if(panel !== 'live' && panel !== 'calendar'){
      try{ panel = (win.localStorage.getItem('wrath_tracking_panel') || 'live').toLowerCase(); }catch(e){ panel = 'live'; }
    }
    if(panel !== 'live' && panel !== 'calendar') panel = 'live';
    setPanelUi(root, panel);
    persistPanel(panel, root);
  }

  if(!doc.__wrathTrackingPanelPersistV42){
    doc.__wrathTrackingPanelPersistV42 = true;
    doc.addEventListener('click', function(e){
      const tab = e.target.closest && e.target.closest('#trackingView [data-tracking-panel]');
      if(tab){
        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();
        const root = getTrackingRoot();
        const panel = (tab.getAttribute('data-tracking-panel') || 'live').toLowerCase();
        setPanelUi(root, panel);
        persistPanel(panel, root);
        return false;
      }
      const day = e.target.closest && e.target.closest('#trackingView [data-cal-day-v30], #trackingView [data-calendar-date]');
      if(day){
        setTimeout(function(){
          const root = getTrackingRoot();
          if(root){
            setPanelUi(root, 'calendar');
            persistPanel('calendar', root);
          }
        }, 20);
      }
      const arrow = e.target.closest && e.target.closest('#trackingView [data-cal-nav-v30]');
      if(arrow){
        setTimeout(function(){
          const root = getTrackingRoot();
          if(root){
            setPanelUi(root, 'calendar');
            persistPanel('calendar', root);
          }
        }, 20);
      }
    }, true);

    win.addEventListener('beforeunload', function(){
      if(currentView() !== 'Tracking') return;
      persistPanel((params().get('panel') || 'live').toLowerCase(), getTrackingRoot());
    });
  }

  setTimeout(applyInitialPanel, 30);
  setTimeout(applyInitialPanel, 180);
})();
</script>
""", height=0)

# ---------- Settings view ----------
def render_settings_view():
    settings = load_settings_dict()
    settings_notice = st.session_state.pop("settings_notice", "")
    settings_error = st.session_state.pop("settings_error", "")
    webhook = str(settings.get("discord_webhook") or "").strip()
    webhook_status = "Linked" if webhook else "Not linked"
    webhook_status_class = "linked" if webhook else "not-linked"
    settings_display = "block" if current_view == "Settings" else "none"

    notice_html = ""
    if settings_notice:
        notice_html = f'<span class="settings-note good">✅ {escape(str(settings_notice))}</span>'
    elif settings_error:
        notice_html = f'<span class="settings-note bad">⚠️ {escape(str(settings_error))}</span>'

    toggle_rows = []
    for key, label, icon, color in DISCORD_TOGGLES:
        enabled = setting_enabled(settings, key, True)
        switch_class = "on" if enabled else "off"
        toggle_href = f'?view=Settings&action=toggle_setting&setting={quote(key)}#settingsView'
        toggle_rows.append(f'''<a class="settings-toggle-row" href="{toggle_href}" target="settingsSilentFrame" data-settings-toggle="1">
          <div class="settings-row-left">
            <div class="settings-icon {color}">{escape(icon)}</div>
            <div class="settings-row-title">{escape(label)}</div>
          </div>
          <div class="settings-switch {switch_class}"><span></span></div>
</a>''')

    live_tracking_rows = []
    live_tracking_providers = [
        ("fedex", "FedEx", "🚚"),
        ("ups", "UPS", "📦"),
        ("usps", "USPS", "✉️"),
        ("ontrac", "OnTrac", "⚡"),
    ]

    for api_name, api_label, icon in live_tracking_providers:
        env_ok, env_details = tracking_provider_env_status(api_name)
        token = api_token_value(settings, api_name)
        # Active means configured in .env. Old keys left in settings.json are ignored.
        active = bool(env_ok)
        pill_class = "active" if active else "inactive"
        status_text = "Active" if active else "Not linked"
        detail_text = env_details if env_ok else "Add to .env"
        live_tracking_rows.append(f'''<div class="live-provider-pill {pill_class}">
          <span class="live-provider-icon">{escape(icon)}</span>
          <span class="live-provider-name">{escape(api_label)}</span>
          <span class="live-provider-status">{escape(status_text)}</span>
          <span class="live-provider-detail">{escape(detail_text)}</span>
        </div>''')


    html = f'''
<div id="settingsView" class="app-view" style="display:{settings_display};">
<iframe name="settingsSilentFrame" id="settingsSilentFrame" style="display:none;width:0;height:0;border:0;"></iframe>
  <div class="settings-shell">
    <div class="settings-head">
      <div>
        <h1>Settings</h1>
        <p>Discord alerts and tracking API connections.</p>
      </div>
      {notice_html}
    </div>

    <div class="settings-card">
      <div class="settings-section-label">DISCORD</div>
      <div class="settings-discord-box">
        <form method="get" target="settingsSilentFrame" class="settings-webhook-form" data-settings-silent-form="webhook">
          <input type="hidden" name="view" value="Settings">
          <div class="settings-webhook-top">
            <div class="settings-icon discord">☯</div>
            <div>
              <div class="settings-webhook-title">Webhook</div>
              <div class="settings-webhook-status {webhook_status_class}">{escape(webhook_status)}</div>
            </div>
          </div>
          <input class="settings-webhook-input" name="discord_webhook" value="{escape(webhook, quote=True)}" placeholder="https://discord.com/api/webhooks/..." autocomplete="off">
          <div class="settings-webhook-actions">
            <button class="settings-primary-btn" name="action" value="save_discord_webhook">Save Webhook</button>
            <button class="settings-secondary-btn" name="action" value="send_test_webhook">Send Test</button>
          </div>
        </form>
        <div class="settings-toggles">
          {''.join(toggle_rows)}
        </div>
      </div>
      <div class="settings-help">Order updates also post to the webhook above.</div>

      <div class="settings-section-label api-label">LIVE TRACKING</div>
      <div class="settings-live-box">
        <div class="live-copy">Automatic tracking updates from carrier APIs.</div>
        <div class="live-provider-grid">
          {''.join(live_tracking_rows)}
        </div>
      </div>
    </div>
  </div>
</div>

<style>
#settingsView{{min-height:100vh;color:#f8fbff}}
.settings-shell{{padding:8px 26px 24px 18px;min-height:100vh}}
.settings-head{{display:flex;align-items:flex-start;justify-content:space-between;gap:18px;margin:0 0 12px}}
.settings-head h1{{margin:0;font-size:30px;font-weight:950;letter-spacing:-.7px}}
.settings-head p{{margin:4px 0 0;color:#93a7bf;font-size:13px}}
.settings-note{{padding:10px 14px;border-radius:12px;font-size:14px;font-weight:900}}
.settings-note.good{{background:#052e1a;border:1px solid #16a34a;color:#72f0a7}}
.settings-note.bad{{background:#3a1016;border:1px solid #e11d48;color:#ff8aa0}}
.settings-card{{max-width:980px;border:1px solid #14304d;border-radius:18px;background:linear-gradient(180deg,rgba(13,24,39,.96),rgba(6,15,27,.98));box-shadow:0 14px 42px rgba(0,0,0,.22);padding:18px}}
.settings-section-label{{font-size:12px;letter-spacing:4px;color:#9babbd;font-weight:950;margin:0 0 12px}}
.settings-section-label.api-label{{margin-top:22px}}
.settings-discord-box,.settings-api-box{{border:1px solid #263140;border-radius:14px;background:rgba(255,255,255,.035);overflow:hidden}}
.settings-webhook-form{{padding:16px 18px 14px;border-bottom:1px solid rgba(148,163,184,.16)}}
.settings-webhook-top{{display:flex;align-items:center;gap:14px;margin-bottom:14px}}
.settings-icon{{width:46px;height:46px;border-radius:12px;display:grid;place-items:center;font-size:20px;font-weight:950;flex:none}}
.settings-icon.discord{{background:#202c65;color:#8aa1ff}}
.settings-icon.gold{{background:#3a2f10;color:#facc15}}
.settings-icon.purple{{background:#2c2055;color:#a78bfa}}
.settings-icon.green{{background:#0d3b31;color:#34d399}}
.settings-icon.red{{background:#3c1b28;color:#fb7185}}
.settings-webhook-title{{font-size:17px;font-weight:950}}
.settings-webhook-status{{font-size:13px;margin-top:2px}}
.settings-webhook-status.linked{{color:#41e58a}}
.settings-webhook-status.not-linked{{color:#7f8da3}}
.settings-webhook-input,.settings-api-input{{height:50px;border-radius:12px;border:1px solid #334155;background:#1f2430;color:#eaf3ff;font-weight:800;font-size:15px;padding:0 16px;outline:none}}
.settings-webhook-input{{width:100%;display:block;margin-bottom:12px}}
.settings-webhook-input:focus,.settings-api-input:focus{{border-color:#2ea3ff;box-shadow:0 0 0 3px rgba(46,163,255,.18)}}
.settings-webhook-actions{{display:flex;gap:10px;flex-wrap:wrap}}
.settings-primary-btn,.settings-secondary-btn,.settings-connect-btn{{height:40px;border-radius:10px;border:1px solid #263447;font-weight:900;cursor:pointer}}
.settings-primary-btn{{padding:0 18px;background:#0f73e9;color:white;border-color:#0f73e9}}
.settings-secondary-btn{{padding:0 18px;background:#1d2029;color:#c8d2df}}
.settings-primary-btn:hover,.settings-secondary-btn:hover,.settings-connect-btn:hover{{filter:brightness(1.1)}}
.settings-toggle-row{{height:70px;padding:0 18px;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid rgba(148,163,184,.14);text-decoration:none!important;color:#f4f8ff!important}}
.settings-toggle-row:last-child{{border-bottom:0}}
.settings-row-left{{display:flex;align-items:center;gap:14px}}
.settings-row-title{{font-size:17px;font-weight:950}}
.settings-switch{{width:56px;height:32px;border-radius:999px;position:relative;padding:3px;transition:.18s;background:#263140}}
.settings-switch span{{width:26px;height:26px;border-radius:50%;background:#fff;display:block;transition:.18s}}
.settings-switch.on{{background:#35d39d}}
.settings-switch.on span{{transform:translateX(24px)}}
.settings-help{{color:#8295ad;font-size:13px;margin:10px 0 0 10px}}
.settings-api-row{{min-height:64px;display:grid;grid-template-columns:1.7fr 1fr 1.15fr .9fr 92px;gap:14px;align-items:center;padding:10px 14px;border-bottom:1px solid rgba(148,163,184,.13)}}
.settings-api-row:last-child{{border-bottom:0}}
.settings-api-main{{display:flex;align-items:center;gap:12px;min-width:0}}
.settings-api-icon{{width:38px;height:38px;border-radius:10px;display:grid;place-items:center;font-weight:950;font-size:16px;background:#192236;color:#f8fbff;box-shadow:inset 0 0 0 1px rgba(255,255,255,.05)}}
.settings-api-icon.ups{{background:#2f2210}}
.settings-api-icon.usps{{background:#102d53}}
.settings-api-icon.fedex{{background:#32206a;font-size:10px;color:#ffebff}}
.settings-api-icon.ontrac{{background:#10151f;font-size:8px;color:#ffd36c}}
.settings-api-title{{font-size:16px;font-weight:950;white-space:nowrap}}
.settings-api-sub{{font-size:12px;color:#95a8bf;margin-top:2px}}
.api-dot{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-left:7px;vertical-align:middle}}
.api-dot.green{{background:#34d399;box-shadow:0 0 12px rgba(52,211,153,.55)}}
.api-dot.gray{{background:#64748b;box-shadow:none}}
.settings-last-used{{color:#91a5bc;font-size:12px;white-space:nowrap}}
.settings-last-used b{{color:#c8d6e8}}
.settings-api-input{{width:100%;height:42px;font-size:13px}}
.settings-api-status{{font-size:12px;font-weight:800;white-space:nowrap}}
.settings-api-status.connected{{color:#c7d4e8}}
.settings-api-status.disconnected{{color:#8190a6}}
.settings-connect-btn{{height:42px;background:#126cff;color:white;border-color:#126cff;font-size:14px}}
.settings-api-input::placeholder{{color:#7f8da3}}
@media(max-width:1100px){{.settings-card{{max-width:920px}}.settings-api-row{{grid-template-columns:1fr;gap:8px;align-items:flex-start}}.settings-last-used,.settings-api-status{{white-space:normal}}.settings-connect-btn,.settings-api-input{{width:100%}}}}
@media(max-width:1350px){{.settings-api-row{{grid-template-columns:1.6fr .95fr 1.05fr .85fr 86px;gap:10px}}.settings-shell{{padding-right:20px}}}}
@media(max-height:900px){{.settings-shell{{padding-top:6px}}.settings-card{{padding:16px}}.settings-toggle-row{{height:64px}}.settings-api-row{{min-height:58px}}.settings-head h1{{font-size:28px}}}}
</style>
'''
    html = "\n".join(line.lstrip() for line in html.splitlines())
    st.markdown(html, unsafe_allow_html=True)

    components.html("""
<script>
(function(){
  const doc = window.parent.document;
  if(doc.__wrathSettingsSilentBound) return;
  doc.__wrathSettingsSilentBound = true;

  function pulseButton(btn, text){
    if(!btn) return;
    const old = btn.textContent;
    btn.dataset.oldText = old;
    btn.textContent = text;
    btn.style.filter = 'brightness(1.12)';
    setTimeout(() => {
      btn.textContent = btn.dataset.oldText || old;
      btn.style.filter = '';
    }, 1100);
  }

  doc.addEventListener('click', function(e){
    const toggle = e.target.closest && e.target.closest('[data-settings-toggle="1"]');
    if(toggle){
      const sw = toggle.querySelector('.settings-switch');
      if(sw){
        sw.classList.toggle('on');
        sw.classList.toggle('off');
      }
      // Let the link open in the hidden iframe so settings.json still updates.
      return;
    }

    const apiBtn = e.target.closest && e.target.closest('.settings-connect-btn');
    if(apiBtn){
      const row = apiBtn.closest('.settings-api-row');
      const apiName = row ? (row.getAttribute('data-api-name') || '') : '';
      const actionValue = apiBtn.getAttribute('value') || '';

      if(actionValue === 'test_api_connection'){
        apiBtn.dataset.oldText = apiBtn.textContent;
        apiBtn.textContent = 'Testing...';
        apiBtn.style.filter = 'brightness(1.12)';
        const status = row ? row.querySelector('.settings-api-status') : null;
        if(status){
          status.classList.remove('connected');
          status.classList.add('disconnected');
          status.innerHTML = '<span class="api-dot gray"></span>Testing';
        }
        setTimeout(() => {
          apiBtn.textContent = apiBtn.dataset.oldText || 'Test';
          apiBtn.style.filter = '';
        }, 2200);
      }else{
        if(row){
          const status = row.querySelector('.settings-api-status');
          const titleDot = row.querySelector('.settings-api-title .api-dot');
          if(status){
            status.classList.remove('disconnected');
            status.classList.add('connected');
            status.innerHTML = '<span class="api-dot green"></span>Connected';
          }
          if(titleDot){
            titleDot.classList.remove('gray');
            titleDot.classList.add('green');
          }
        }
        apiBtn.dataset.oldText = apiBtn.textContent;
        apiBtn.textContent = 'Saved';
        setTimeout(() => { apiBtn.textContent = apiBtn.dataset.oldText || 'Update'; }, 1100);
      }
      // normal form submit continues into hidden iframe
      return;
    }

    const saveWebhook = e.target.closest && e.target.closest('button[value="save_discord_webhook"]');
    if(saveWebhook){
      const box = saveWebhook.closest('.settings-webhook-form');
      const input = box ? box.querySelector('.settings-webhook-input') : null;
      const status = box ? box.querySelector('.settings-webhook-status') : null;
      if(input && input.value.trim() && status){
        status.textContent = 'Linked';
        status.classList.remove('not-linked');
        status.classList.add('linked');
      }
      pulseButton(saveWebhook, 'Saved');
      return;
    }

    const sendTest = e.target.closest && e.target.closest('button[value="send_test_webhook"]');
    if(sendTest){
      pulseButton(sendTest, 'Sending...');
      setTimeout(() => { sendTest.textContent = 'Sent'; }, 500);
      setTimeout(() => { sendTest.textContent = sendTest.dataset.oldText || 'Send Test'; }, 1600);
      return;
    }
  }, true);

  doc.addEventListener('submit', function(e){
    const form = e.target;
    if(!form || !form.matches || !form.matches('[data-settings-silent-form]')) return;
    // Force silent iframe target even if browser tries otherwise.
    form.setAttribute('target', 'settingsSilentFrame');
  }, true);
})();
</script>
""", height=0)

render_orders_view()
render_tracking_view()
render_accounts_view()

st.markdown(r"""
<style>
/* V92 force Dashboard page higher */
#dashboardView{
  margin-top:-96px!important;
  padding-top:0!important;
}
#dashboardView .shell{
  margin-top:-36px!important;
  transform:translateY(-18px)!important;
  margin-bottom:-54px!important;
}

/* Keep it from going too high on shorter screens */
@media(max-height:820px){
  #dashboardView{
    margin-top:-78px!important;
  }
  #dashboardView .shell{
    margin-top:-26px!important;
    transform:translateY(-12px)!important;
    margin-bottom:-38px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V93 real Dashboard top fix: move the Streamlit container that holds Dashboard */
[data-testid="stElementContainer"]:has(#dashboardView){
  margin-top:-88px!important;
  padding-top:0!important;
}

/* Reset previous inner negative moves so the parent move is clean and predictable */
#dashboardView{
  margin-top:0!important;
  padding-top:0!important;
}
#dashboardView .shell{
  margin-top:0!important;
  transform:none!important;
  margin-bottom:0!important;
}

/* Reduce invisible whitespace from style-only markdown blocks */
[data-testid="stElementContainer"]:has(> div [data-testid="stMarkdownContainer"] style){
  margin-top:0!important;
  margin-bottom:0!important;
  padding-top:0!important;
  padding-bottom:0!important;
  min-height:0!important;
}

/* Keep Accounts and Settings where the last version already moved them */
#accountsView{
  margin-top:-92px!important;
}
#settingsView{
  margin-top:-170px!important;
}

@media(max-height:820px){
  [data-testid="stElementContainer"]:has(#dashboardView){
    margin-top:-72px!important;
  }
  #accountsView{margin-top:-78px!important;}
  #settingsView{margin-top:-150px!important;}
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V94 move Dashboard page up more */
[data-testid="stElementContainer"]:has(#dashboardView){
  margin-top:-128px!important;
  padding-top:0!important;
}
#dashboardView{
  margin-top:0!important;
  padding-top:0!important;
}
#dashboardView .shell{
  margin-top:0!important;
  transform:none!important;
}

/* Keep it safe on shorter screens */
@media(max-height:820px){
  [data-testid="stElementContainer"]:has(#dashboardView){
    margin-top:-108px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V98 stable page height reset */
section.main > div.block-container,
[data-testid="stAppViewContainer"] section.main > div.block-container{
  padding-top:0!important;
}

/* Stop older inner transforms/margins from stacking */
#dashboardView,
#dashboardView .shell,
#accountsView,
#accountsView .accounts-shell,
#settingsView,
#settingsView .settings-shell{
  margin-top:0!important;
  padding-top:0!important;
  transform:none!important;
  top:auto!important;
}

/* Move the actual Streamlit containers to a consistent height.
   This keeps the page titles close to the Wrathship logo height. */
[data-testid="stElementContainer"]:has(#dashboardView){
  margin-top:-58px!important;
  padding-top:0!important;
}
[data-testid="stElementContainer"]:has(#accountsView){
  margin-top:-58px!important;
  padding-top:0!important;
}
[data-testid="stElementContainer"]:has(#settingsView){
  margin-top:-58px!important;
  padding-top:0!important;
}

/* Make Accounts/Settings cards start naturally below the title */
#accountsView .accounts-shell,
#settingsView .settings-shell{
  position:relative!important;
}

/* Dashboard pagination/table should not get clipped by the outer card */
#dashboardView .shell{
  overflow:visible!important;
}

/* Safety on smaller height screens */
@media(max-height:820px){
  [data-testid="stElementContainer"]:has(#dashboardView),
  [data-testid="stElementContainer"]:has(#accountsView),
  [data-testid="stElementContainer"]:has(#settingsView){
    margin-top:-46px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V99 close Dashboard outer box under the content */
#dashboardView .shell{
  min-height:auto!important;
  height:auto!important;
  padding-bottom:22px!important;
  margin-bottom:18px!important;
  overflow:visible!important;
}
#dashboardView .orders-panel{
  margin-bottom:0!important;
}
#dashboardView .bottom{
  margin-bottom:0!important;
  padding-bottom:0!important;
}
#dashboardView .pager,
#dashboardView .pager-set{
  margin-bottom:0!important;
}

/* Keep Settings naturally wrapped to its content too */
#settingsView .settings-shell,
#settingsView .settings-card{
  min-height:auto!important;
  height:auto!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V100 title alignment: Dashboard + Settings line up with Wrathship */
section.main > div.block-container,
[data-testid="stAppViewContainer"] section.main > div.block-container{
  padding-top:0!important;
}

/* Dashboard: move just a little higher than v99 */
[data-testid="stElementContainer"]:has(#dashboardView){
  margin-top:-66px!important;
  padding-top:0!important;
}
#dashboardView,
#dashboardView .shell{
  margin-top:0!important;
  padding-top:0!important;
  transform:none!important;
}

/* Settings: bring it DOWN so the Settings title matches Wrathship height */
[data-testid="stElementContainer"]:has(#settingsView){
  margin-top:-14px!important;
  padding-top:0!important;
}
#settingsView,
#settingsView .settings-shell{
  margin-top:0!important;
  padding-top:0!important;
  transform:none!important;
}

/* Keep the Dashboard outer box closed under the pagination */
#dashboardView .shell{
  min-height:auto!important;
  height:auto!important;
  padding-bottom:22px!important;
  margin-bottom:18px!important;
  overflow:visible!important;
}
#dashboardView .orders-panel,
#dashboardView .bottom,
#dashboardView .pager,
#dashboardView .pager-set{
  margin-bottom:0!important;
}

/* Responsive safety */
@media(max-height:820px){
  [data-testid="stElementContainer"]:has(#dashboardView){
    margin-top:-56px!important;
  }
  [data-testid="stElementContainer"]:has(#settingsView){
    margin-top:-6px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V101 direct title alignment to sidebar Wrathship */
#dashboardView{
  position:relative!important;
  top:-38px!important;
  margin-bottom:-38px!important;
}
#settingsView{
  position:relative!important;
  top:-26px!important;
  margin-bottom:-26px!important;
}

/* Keep the boxes wrapped tight after moving up */
#dashboardView .shell{
  min-height:auto!important;
  height:auto!important;
  padding-bottom:22px!important;
  margin-bottom:18px!important;
  overflow:visible!important;
}
#settingsView .settings-shell,
#settingsView .settings-card{
  min-height:auto!important;
  height:auto!important;
}

/* Do not let older transform fixes stack */
#dashboardView .shell,
#settingsView .settings-shell{
  transform:none!important;
}

/* Mobile/short-screen safety */
@media(max-height:820px){
  #dashboardView{
    top:-30px!important;
    margin-bottom:-30px!important;
  }
  #settingsView{
    top:-20px!important;
    margin-bottom:-20px!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V102 final Dashboard + Settings title alignment */
#dashboardView{
  position:relative!important;
  top:-68px!important;
  margin-bottom:-68px!important;
}
#settingsView{
  position:relative!important;
  top:-38px!important;
  margin-bottom:-38px!important;
}

/* keep content boxes tight after moving the views */
#dashboardView .shell{
  min-height:auto!important;
  height:auto!important;
  padding-bottom:22px!important;
  margin-bottom:18px!important;
  overflow:visible!important;
  transform:none!important;
}
#settingsView .settings-shell{
  transform:none!important;
}
#settingsView .settings-card{
  min-height:auto!important;
  height:auto!important;
}

/* short-screen safety */
@media(max-height:820px){
  #dashboardView{
    top:-56px!important;
    margin-bottom:-56px!important;
  }
  #settingsView{
    top:-30px!important;
    margin-bottom:-30px!important;
  }
}
</style>
""", unsafe_allow_html=True)


render_settings_view()

# ---------- calculate/filter ----------
rows_all = normalize_orders(load_orders_raw(), load_deleted_orders())
q = qget("q", "").strip()
status = qget("status", "all") or "all"
retailer = qget("retailer", "All Retailers") or "All Retailers"
page_size = 8
# Render all rows first; search/status/retailer filters run instantly in the browser
# so typing/selecting does not refresh the page.
filtered = list(rows_all)

date_from = qget("date_from", "").strip()
date_to = qget("date_to", "").strip()

try:
    from_dt = datetime.strptime(date_from, "%Y-%m-%d").date() if date_from else None
except Exception:
    from_dt = None

try:
    to_dt = datetime.strptime(date_to, "%Y-%m-%d").date() if date_to else None
except Exception:
    to_dt = None

if from_dt:
    filtered = [r for r in filtered if r["date"] != datetime.min and r["date"].date() >= from_dt]
if to_dt:
    filtered = [r for r in filtered if r["date"] != datetime.min and r["date"].date() <= to_dt]

metric_rows = rows_all
count_total = len(metric_rows)
count_cancel = sum(1 for r in metric_rows if r["status_key"] == "cancelled")
count_delivered = sum(1 for r in metric_rows if r["status_key"] == "delivered")
count_shipped = sum(1 for r in metric_rows if r["status_key"] in {"shipped", "in_transit"})
count_active = count_total - count_cancel - count_delivered
total_spend = sum(r["total"] or 0 for r in metric_rows)
stick_rate = (count_active / count_total * 100) if count_total else 0

def pct(n):
    return f"▲ {(n / count_total * 100):.1f}%" if count_total else "0%"

pages = max(21, math.ceil(len(filtered) / page_size))
try:
    page = max(1, min(int(qget("page", "1") or "1"), pages))
except Exception:
    page = 1
start = (page - 1) * page_size
# client-side pagination renders all rows; start/page_rows kept only for compatibility
page_rows = filtered[start:start + page_size]

now_label_dt = datetime.now()
date_text = f"{now_label_dt.strftime('%b')} {now_label_dt.day}, {now_label_dt.year}"
time_text = now_label_dt.strftime('%I:%M:%S %p').lstrip('0')

import base64
csv_b64 = base64.b64encode(build_csv(filtered)).decode("ascii")
csv_href = f"data:text/csv;base64,{csv_b64}"

bell_class = "bell has-dot" if qget("notify", "") == "1" else "bell"

deleted_notice = st.session_state.pop("deleted_notice", 0)
toast_html = ""
try:
    deleted_int = int(deleted_notice)
except Exception:
    deleted_int = 0
if deleted_int > 0:
    deleted_word = "order" if deleted_int == 1 else "orders"
    toast_html = f'<div class="deleted-toast">✅ {deleted_int} {deleted_word} deleted</div>'

dashboard_display = "block" if current_view == "Dashboard" else "none"
html = [f'<div id="dashboardView" class="app-view" style="display:{dashboard_display};"><div class="shell"><div class="top"><div class="title"><h1>Dashboard</h1>{toast_html}</div><div class="top-actions"><div class="{bell_class}"><svg viewBox="0 0 24 24"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg></div><div class="datebox" data-live-clock="1"><span class="cal"><svg viewBox="0 0 24 24"><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16"/></svg></span><span class="date-text">{escape(date_text)}</span><span class="time-text">{escape(time_text)}</span></div></div></div>']

cards = [
    (svg_icon("total_orders", 23), count_total, "Total Orders", pct(count_total), "blue"),
    (svg_icon("canceled", 23), count_cancel, "Canceled", "0%" if count_cancel == 0 else pct(count_cancel), "red"),
    (svg_icon("active", 23), count_active, "Active", pct(count_active), "green"),
    (svg_icon("stick_rate", 23), f"{stick_rate:.1f}%", "Stick Rate", f"▲ {stick_rate:.1f}%" if count_total else "—", "blue"),
    (svg_icon("shipped", 23), count_shipped, "Shipped", pct(count_shipped), "orange"),
    (svg_icon("delivered", 23), count_delivered, "Delivered", pct(count_delivered), "green"),
    (svg_icon("total_spend", 23), f"${total_spend:,.0f}" if total_spend else "$0", "Total Spend", "—" if not total_spend else "▲ 22.1%", "blue"),
]
html.append('<div class="stats">')
for ico, num, lab, pc, color in cards:
    html.append(f'<div class="card" data-card-label="{escape(lab, quote=True)}"><div class="card-top"><div class="ic {color}">{ico}</div><div><div class="label">{escape(lab)}</div><span class="pct">{escape(pc)}</span></div></div><div class="num">{escape(str(num))}</div></div>')
html.append('</div>')
html.append(f'<div class="orders-panel">')
status_opts = "".join(option_html(k, STATUS_LABELS[k], status) for k in STATUS_OPTIONS)
retailer_opts = "".join(option_html(r, r, retailer) for r in RETAILERS)
page_opts = "".join(option_html(str(i), f"Page {i}", str(page)) for i in range(1, pages + 1))

html.append(f'''
<form method="get">
<input type="hidden" name="view" value="Dashboard">
<input type="hidden" id="keep_page" name="page" value="{page}">
<input type="hidden" name="date_from" value="{escape(date_from)}">
<input type="hidden" name="date_to" value="{escape(date_to)}">
<div class="control-row">
  <input class="ctrl dash-filter-input" id="dashSearchInput" name="dash_search_only" value="{escape(q)}" autocomplete="new-password" autocorrect="off" autocapitalize="off" spellcheck="false" onkeydown="if(event.key==='Enter'){{event.preventDefault();return false;}}" oninput="window.__wrathDashFilter&&window.__wrathDashFilter();" placeholder="Search orders...">
  <select class="ctrl dash-filter-select" id="dashStatusFilter" name="dash_status_only" onchange="window.__wrathDashFilter&&window.__wrathDashFilter();">{status_opts}</select>
  <select class="ctrl dash-filter-select" id="dashRetailerFilter" name="dash_retailer_only" onchange="window.__wrathDashFilter&&window.__wrathDashFilter();">{retailer_opts}</select>
  <button class="ctrl-btn" type="button">▽ Filters</button>
  <button class="ctrl-btn dash-clear-btn" type="button" onclick="window.__wrathDashClearFilters&&window.__wrathDashClearFilters();"><span class="clear-x">×</span>Clear</button>
  <a class="csv-link" download="wrathship_orders_{datetime.now().strftime('%Y%m%d_%H%M')}.csv" href="{csv_href}">⇩ Export CSV</a>
  <button class="ctrl-btn bluebtn" name="action" value="refresh">↻ Refresh</button>
  <button class="ctrl-btn redbtn" name="action" value="remove_selected">🗑️ Remove Selected</button>
</div>
{''.join([f'<input class="dash-page-radio" type="radio" name="dash_page_radio" id="dpg{i}"{" checked" if i == page else ""}>' for i in range(1, pages + 1)])}
<input class="dash-privacy-toggle" type="checkbox" id="hideDashOrders">
<input class="dash-privacy-toggle" type="checkbox" id="hideDashTracking">
<style>
input.dash-page-radio{{display:none}}
{''.join([f'#dpg{i}:checked ~ .table-wrap tbody .pgrow{{display:none}}#dpg{i}:checked ~ .table-wrap tbody .pg-{i}{{display:table-row}}#dpg{i}:checked ~ .bottom .pager-set{{display:none!important}}#dpg{i}:checked ~ .bottom .set-{i}{{display:flex!important}}#dpg{i}:checked ~ .bottom .showing-msg{{display:none!important}}#dpg{i}:checked ~ .bottom .msg-{i}{{display:block!important}}' for i in range(1, pages + 1)])}
.bottom .pager-set{{display:none!important}}
.bottom .showing-msg{{display:none!important}}
</style>
<div class="table-wrap"><table class="orders-table">
<colgroup><col style="width:44px"><col style="width:27%"><col style="width:13%"><col style="width:12%"><col style="width:12%"><col style="width:8%"><col style="width:12%"><col style="width:13%"><col style="width:9%"></colgroup>
<thead><tr><th><input class="check" type="checkbox" onclick="document.querySelectorAll('.rowcheck').forEach(c=>c.checked=this.checked)"></th><th>Order</th><th>Retailer</th><th>Order # <label class="dash-eye" for="hideDashOrders" title="Blur / show order numbers">👁</label></th><th>Date <span class="sort">◆</span></th><th>Quantity</th><th>Status</th><th>Tracking <label class="dash-eye" for="hideDashTracking" title="Blur / show tracking numbers">👁</label></th><th>Remove</th></tr></thead><tbody>
''')

if filtered:
    for row_index, r in enumerate(filtered):
        client_page = (row_index // page_size) + 1
        track = '<span class="dash-track-num">—</span>'
        if r["tracking"]:
            display_track = r["tracking"][:18] + ("…" if len(r["tracking"]) > 18 else "")
            track = f'<a class="track" target="_blank" href="{escape(tracking_url(r["tracking"], r["carrier"]))}"><span class="dash-track-num">{escape(display_track)}</span> <span class="arrow">↗</span></a>'
        html.append(f'''
<tr class="pgrow pg-{client_page}" data-order-key="{escape(r['key'], quote=True)}" data-delete-ids="{escape(row_delete_tokens(r), quote=True)}" data-status="{escape(r['status_key'], quote=True)}" data-retailer="{escape(r['retailer'], quote=True)}" data-search="{escape(" ".join([r["item_name"], r["item_name"].replace("Pokémon", "Pokemon").replace("pokémon", "pokemon"), r["order_number"], r["tracking"], r["carrier"], r["status"], r["retailer"], date_main(r["date"])]).lower(), quote=True)}">
<td><input class="check rowcheck" type="checkbox" name="sel" value="{escape(r['key'])}"></td>
<td><div class="ord-flex">{img_cell(r['image_url'], r['emoji'])}<div style="min-width:0"><div class="prod">{escape(r['item_name'])}</div></div></div></td>
<td><span class="retail-pill"><span>{escape(RETAILER_EMOJI.get(r['retailer'], r['emoji']))}</span>{escape(r['retailer'])}</span></td>
<td><span class="dash-order-num">{escape(r['order_number'])}</span></td>
<td><div class="date-main">{escape(date_main(r['date']))}</div></td>
<td>{r['quantity']}</td>
<td>{status_html(r['status_key'], r['status'])}</td>
<td>{track}</td>
<td><a class="remove" target="_self" data-no-refresh-delete="1" href="{dashboard_url(remove=r['key'], page=client_page, q=q, status=status, retailer=retailer, date_from=date_from, date_to=date_to)}">Remove</a></td>
</tr>
''')

# Invisible blank rows keep the table full height on empty/short pages.
for cp in range(1, pages + 1):
    shown_on_page = max(0, min(page_size, len(filtered) - ((cp - 1) * page_size)))
    blanks_needed = max(0, page_size - shown_on_page)
    for _ in range(blanks_needed):
        html.append(f'''<tr class="pgrow pg-{cp} filler-row">
<td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td><td style="height:56px!important;line-height:0!important;font-size:0!important;padding-top:0!important;padding-bottom:0!important"></td>
</tr>''')
else:
    # No separate empty message needed because filler rows preserve the table body.
    pass

html.append('</tbody></table></div>')
pager_sets = []
showing_msgs = []

def page_window(cp: int) -> list[int]:
    if pages <= 5:
        nums = list(range(1, pages + 1))
    elif cp <= 3:
        nums = [1, 2, 3, 4, 5]
    elif cp >= pages - 2:
        nums = [pages - 4, pages - 3, pages - 2, pages - 1, pages]
    else:
        nums = [cp - 2, cp - 1, cp, cp + 1, cp + 2]
    return [n for n in nums if 1 <= n <= pages]

for cp in range(1, pages + 1):
    prev_page = max(1, cp - 1)
    next_page = min(pages, cp + 1)
    nums = page_window(cp)

    parts = [
        f'<label class="page-btn pager-label" for="dpg1" onclick="document.getElementById(\'keep_page\').value=\'1\'">«</label>',
        f'<label class="page-btn pager-label" for="dpg{prev_page}" onclick="document.getElementById(\'keep_page\').value=\'{prev_page}\'">‹</label>',
    ]
    for n in nums:
        active = " active" if n == cp else ""
        parts.append(f'<label class="page-num pager-label{active}" for="dpg{n}" onclick="document.getElementById(\'keep_page\').value=\'{n}\'">{n}</label>')
    parts.extend([
        f'<label class="page-btn pager-label" for="dpg{next_page}" onclick="document.getElementById(\'keep_page\').value=\'{next_page}\'">›</label>',
        f'<label class="page-btn pager-label" for="dpg{pages}" onclick="document.getElementById(\'keep_page\').value=\'{pages}\'">»</label>',
    ])

    pager_sets.append(f'<div class="pager-set set-{cp}">{"".join(parts)}</div>')

    msg_start = (cp - 1) * page_size + 1
    msg_end = min(cp * page_size, len(filtered))
    if msg_start > len(filtered):
        msg_start = 0
        msg_end = 0
    showing_msgs.append(f'<span class="showing-msg msg-{cp}">Showing {msg_start} to {msg_end} of {len(filtered)} orders</span>')

html.append(f'<div class="bottom"><div class="showing">{"".join(showing_msgs)}</div><div class="pager">{"".join(pager_sets)}</div><div></div></div>')
html.append('</form></div></div></div>')
st.markdown("".join(html), unsafe_allow_html=True)

components.html("""
<script>
(function(){
  const doc = window.parent.document;
  doc.__wrathDashFilterV77Bound = true;

  function wrathSearchText(value){
    try{
      return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    }catch(e){
      return String(value || '').toLowerCase();
    }
  }

  function wrathSaveSearch(key, value){
    const v = String(value || '');
    try{
      window.parent.__wrathSearchCache = window.parent.__wrathSearchCache || {};
      window.parent.__wrathSearchCache[key] = v;
    }catch(e){}
    try{ window.parent.localStorage.setItem(key, v); }catch(e){}
    try{ window.parent.sessionStorage.setItem(key, v); }catch(e){}
  }

  function wrathLoadSearch(key){
    try{
      if(window.parent.__wrathSearchCache && window.parent.__wrathSearchCache[key] !== undefined){
        return String(window.parent.__wrathSearchCache[key] || '');
      }
    }catch(e){}
    try{
      const v = window.parent.localStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    try{
      const v = window.parent.sessionStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    return '';
  }

  function scope(){
    return doc.querySelector('#dashboardView');
  }

  function ensureMessage(root){
    let msg = root.querySelector('.dash-search-showing');
    if(!msg){
      const showing = root.querySelector('.bottom .showing');
      if(!showing) return null;
      msg = doc.createElement('span');
      msg.className = 'dash-search-showing';
      msg.style.display = 'none';
      showing.appendChild(msg);
    }
    return msg;
  }

  function getRealRows(root){
    return Array.from(root.querySelectorAll('tbody tr.pgrow:not(.filler-row)'));
  }

  window.parent.__wrathDashFilter = function(){
    const root = scope();
    if(!root) return;

    const input = root.querySelector('#dashSearchInput');
    const statusSel = root.querySelector('#dashStatusFilter');
    const retailerSel = root.querySelector('#dashRetailerFilter');

    const query = wrathSearchText((input && input.value) || '').trim();
    const status = String((statusSel && statusSel.value) || 'all');
    const retailer = String((retailerSel && retailerSel.value) || 'All Retailers');

    const isFiltering = !!query || status !== 'all' || retailer !== 'All Retailers';

    const rows = getRealRows(root);
    const fillers = Array.from(root.querySelectorAll('tbody tr.filler-row'));
    const pager = root.querySelector('.bottom .pager');
    const normalMsgs = Array.from(root.querySelectorAll('.bottom .showing-msg'));
    const customMsg = ensureMessage(root);

    if(!isFiltering){
      root.classList.remove('dash-filtering');

      // Restore the currently checked page.
      rows.forEach(r => {
        r.classList.remove('dash-hidden');
        r.style.display = '';
      });
      fillers.forEach(r => r.style.display = '');
      normalMsgs.forEach(m => m.style.display = '');
      if(pager) pager.style.display = '';
      if(customMsg) customMsg.style.display = 'none';

      try{
        const checked = root.querySelector('.dash-page-radio:checked');
        const m = checked && checked.id.match(/dpg(\\d+)/);
        const page = m ? parseInt(m[1], 10) : 1;
        if(window.parent.showDashboardPage) window.parent.showDashboardPage(page);
      }catch(e){}
      return;
    }

    root.classList.add('dash-filtering');

    let count = 0;
    rows.forEach(r => {
      const hay = wrathSearchText(r.getAttribute('data-search') || '');
      const rowStatus = String(r.getAttribute('data-status') || '');
      const rowRetailer = String(r.getAttribute('data-retailer') || '');

      const okSearch = !query || hay.includes(query);
      const okStatus = status === 'all' || rowStatus === status;
      const okRetailer = retailer === 'All Retailers' || rowRetailer === retailer;
      const ok = okSearch && okStatus && okRetailer && !r.classList.contains('client-deleted-row');

      r.classList.toggle('dash-hidden', !ok);
      r.style.setProperty('display', ok ? 'table-row' : 'none', 'important');
      if(ok) count += 1;
    });

    fillers.forEach(r => r.style.setProperty('display', 'none', 'important'));
    normalMsgs.forEach(m => m.style.display = 'none');
    if(pager) pager.style.display = 'none';

    if(customMsg){
      customMsg.textContent = count ? `Showing 1 to ${count} of ${count} matching orders` : 'No matching orders';
      customMsg.style.display = 'block';
    }
  };

  window.parent.__wrathDashClearFilters = function(){
    const root = scope();
    if(!root) return;
    const input = root.querySelector('#dashSearchInput');
    const statusSel = root.querySelector('#dashStatusFilter');
    const retailerSel = root.querySelector('#dashRetailerFilter');
    if(input) input.value = '';
    try{ window.parent.__wrathSearchCache = window.parent.__wrathSearchCache || {}; window.parent.__wrathSearchCache['wrath_dashboard_search_value'] = ''; }catch(e){}
    try{ window.parent.localStorage.removeItem('wrath_dashboard_search_value'); }catch(e){}
    try{ window.parent.sessionStorage.removeItem('wrath_dashboard_search_value'); }catch(e){}
    if(statusSel) statusSel.value = 'all';
    if(retailerSel) retailerSel.value = 'All Retailers';
    window.parent.__wrathDashFilter();
  };

  function bind(){
    const root = scope();
    if(!root) return;

    const input = root.querySelector('#dashSearchInput');
    const statusSel = root.querySelector('#dashStatusFilter');
    const retailerSel = root.querySelector('#dashRetailerFilter');
    const clearBtn = root.querySelector('.dash-clear-btn');

    if(input && !input.__wrathDashV73){
      input.__wrathDashV73 = true;
      input.setAttribute('autocomplete', 'new-password');
      input.setAttribute('aria-autocomplete', 'none');
      try{
        const saved = wrathLoadSearch('wrath_dashboard_search_value');
        if(saved && !input.value) input.value = saved;
      }catch(e){}
      input.addEventListener('keydown', function(e){
        if(e.key === 'Enter'){
          e.preventDefault();
          e.stopPropagation();
          return false;
        }
      }, true);
      input.addEventListener('input', function(e){
        e.preventDefault();
        wrathSaveSearch('wrath_dashboard_search_value', input.value || '');
        window.parent.__wrathDashFilter();
      }, true);

      input.addEventListener('blur', function(){
        // Save only; do not rewrite the input on blur.
        wrathSaveSearch('wrath_dashboard_search_value', input.value || '');
      }, true);
    }

    [statusSel, retailerSel].forEach(function(el){
      if(el && !el.__wrathDashV73){
        el.__wrathDashV73 = true;
        el.addEventListener('change', function(e){
          e.preventDefault();
          e.stopPropagation();
          window.parent.__wrathDashFilter();
          return false;
        }, true);
      }
    });

    if(clearBtn && !clearBtn.__wrathDashV73){
      clearBtn.__wrathDashV73 = true;
      clearBtn.addEventListener('click', function(e){
        e.preventDefault();
        e.stopPropagation();
        window.parent.__wrathDashClearFilters();
        return false;
      }, true);
    }

    // Apply whatever is currently selected.
    window.parent.__wrathDashFilter();
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 750);
  setTimeout(bind, 1500);
})();
</script>
""", height=0)



st.markdown(r"""
<style>
/* V72 dashboard no-refresh filters + no white focus glow */
#dashboardView .ctrl:focus,
#dashboardView .ctrl:focus-visible,
#dashboardView select.ctrl:focus,
#dashboardView input.ctrl:focus{
  outline:none!important;
  border-color:#1d8cff!important;
  box-shadow:0 0 0 2px rgba(29,140,255,.14)!important;
  background:#071524!important;
}
#dashboardView .dash-filter-input:-webkit-autofill,
#dashboardView .dash-filter-input:-webkit-autofill:hover,
#dashboardView .dash-filter-input:-webkit-autofill:focus{
  -webkit-text-fill-color:#f3f8ff!important;
  -webkit-box-shadow:0 0 0 1000px #071524 inset!important;
  box-shadow:0 0 0 1000px #071524 inset!important;
  transition:background-color 9999s ease-in-out 0s!important;
}
#dashboardView .dash-search-showing{
  color:#b8cfff;
  font-size:13px;
  font-weight:800;
}
#dashboardView.dash-filtering .bottom .pager{
  display:none!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V73 dashboard search/dropdown fixes */
#dashboardView .ctrl:focus,
#dashboardView .ctrl:focus-visible,
#dashboardView input.ctrl:focus,
#dashboardView select.ctrl:focus{
  outline:none!important;
  border-color:#1d8cff!important;
  box-shadow:0 0 0 1px rgba(29,140,255,.35)!important;
  background:#071524!important;
}
#dashboardView .dash-filter-input::-webkit-calendar-picker-indicator{display:none!important;}
#dashboardView .dash-filter-input:-webkit-autofill,
#dashboardView .dash-filter-input:-webkit-autofill:hover,
#dashboardView .dash-filter-input:-webkit-autofill:focus{
  -webkit-text-fill-color:#f3f8ff!important;
  -webkit-box-shadow:0 0 0 1000px #071524 inset!important;
  box-shadow:0 0 0 1000px #071524 inset!important;
}
#dashboardView.dash-filtering .bottom .pager{
  display:none!important;
}
#dashboardView .dash-search-showing{
  color:#b8cfff;
  font-size:13px;
  font-weight:800;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V75 dashboard filter normalizer fix */
#dashboardView.dash-filtering tbody tr.dash-hidden{
  display:none!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V76 Orders search/filter fixes */
#ordersView.orders-searching tbody tr.orders-hidden{
  display:none!important;
}
#ordersView .orders-search input:focus,
#ordersView .orders-search input:focus-visible{
  outline:none!important;
  box-shadow:none!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V84 tracking buttons: no visible page refresh + cleaner spacing */
#ordersView .orders-title{
  min-width:0!important;
  flex:1 1 auto!important;
}
#ordersView .orders-title h1{
  white-space:nowrap!important;
  flex:none!important;
}
#ordersView .orders-title .orders-count{
  flex:none!important;
  white-space:nowrap!important;
}
#ordersView .orders-title .orders-count[style]{
  max-width:620px!important;
  display:inline-block!important;
  overflow:hidden!important;
  text-overflow:ellipsis!important;
  vertical-align:bottom!important;
}
#ordersView .orders-actions{
  gap:14px!important;
}
#ordersView .orders-actions select{
  min-width:145px!important;
}
#ordersView .orders-refresh{
  min-width:146px!important;
}
#ordersView .orders-remove-selected{
  min-width:134px!important;
}
#ordersView .order-row-actions{
  gap:9px!important;
}
#ordersView .order-open,
#ordersView .order-trash,
#ordersView .order-refresh{
  width:32px!important;
  height:32px!important;
}
#ordersView .tracking-busy{
  pointer-events:none!important;
  opacity:.72!important;
  filter:saturate(.75)!important;
}
#ordersView .tracking-busy::after{
  content:"";
  width:11px;
  height:11px;
  border:2px solid currentColor;
  border-right-color:transparent;
  border-radius:999px;
  animation:wrathTrackSpin .75s linear infinite;
}
#ordersView .order-refresh.tracking-busy{
  font-size:0!important;
}
@keyframes wrathTrackSpin{to{transform:rotate(360deg)}}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V85 clearer tracking button spacing */
#ordersView .orders-actions{
  gap:18px!important;
}
#ordersView .orders-refresh{
  min-width:132px!important;
}
#ordersView .orders-remove-selected{
  min-width:142px!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V86 clearer Orders action buttons */
#ordersView .orders-table th:last-child,
#ordersView .orders-table td:last-child{
  width:178px!important;
  min-width:178px!important;
  max-width:178px!important;
  padding-left:18px!important;
  padding-right:18px!important;
}
#ordersView .orders-table th:last-child{
  text-align:center!important;
}
#ordersView .order-row-actions{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  gap:12px!important;
  min-width:142px!important;
}
#ordersView .order-edit,
#ordersView .order-refresh,
#ordersView .order-open,
#ordersView .order-trash{
  width:34px!important;
  height:34px!important;
  min-width:34px!important;
  min-height:34px!important;
  border-radius:12px!important;
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  padding:0!important;
  margin:0!important;
  font-size:15px!important;
  line-height:1!important;
  text-decoration:none!important;
  box-shadow:inset 0 0 0 1px rgba(255,255,255,.04), 0 6px 16px rgba(0,0,0,.16)!important;
  transition:transform .12s ease, filter .12s ease, box-shadow .12s ease!important;
}
#ordersView .order-edit{
  background:rgba(0,111,217,.20)!important;
  border:1px solid #0b8fff!important;
  color:#38bdf8!important;
}
#ordersView .order-refresh{
  background:rgba(0,152,112,.15)!important;
  border:1px solid #10b981!important;
  color:#38f2aa!important;
}
#ordersView .order-open{
  background:rgba(64,86,114,.16)!important;
  border:1px solid #244260!important;
  color:#cbd5e1!important;
}
#ordersView .order-trash{
  background:rgba(168,28,46,.14)!important;
  border:1px solid #e11d48!important;
  color:#ff4d66!important;
}
#ordersView .order-edit:hover,
#ordersView .order-refresh:hover,
#ordersView .order-open:hover,
#ordersView .order-trash:hover{
  transform:translateY(-1px)!important;
  filter:brightness(1.16)!important;
}
#ordersView .order-edit.disabled,
#ordersView .order-refresh.disabled,
#ordersView .order-open.disabled,
#ordersView .order-trash.disabled{
  opacity:.34!important;
  filter:saturate(.6)!important;
  pointer-events:none!important;
}
#ordersView .tracking-busy{
  width:34px!important;
  height:34px!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V87 Orders table proportions + unclipped action buttons */
#ordersView .orders-card{
  overflow:hidden!important;
}
#ordersView .orders-table{
  table-layout:fixed!important;
  width:100%!important;
}
#ordersView .orders-table th,
#ordersView .orders-table td{
  box-sizing:border-box!important;
}
#ordersView .orders-table th:nth-child(1),
#ordersView .orders-table td:nth-child(1){
  width:42px!important;
  min-width:42px!important;
  max-width:42px!important;
  padding-left:10px!important;
  padding-right:6px!important;
}
#ordersView .orders-table th:nth-child(2),
#ordersView .orders-table td:nth-child(2){
  width:27.5%!important;
}
#ordersView .orders-table th:nth-child(3),
#ordersView .orders-table td:nth-child(3){
  width:18%!important;
}
#ordersView .orders-table th:nth-child(4),
#ordersView .orders-table td:nth-child(4){
  width:12.5%!important;
}
#ordersView .orders-table th:nth-child(5),
#ordersView .orders-table td:nth-child(5){
  width:9.2%!important;
  padding-left:8px!important;
  padding-right:8px!important;
}
#ordersView .orders-table th:nth-child(6),
#ordersView .orders-table td:nth-child(6){
  width:12.5%!important;
}
#ordersView .orders-table th:nth-child(7),
#ordersView .orders-table td:nth-child(7){
  width:13.5%!important;
}
#ordersView .orders-table th:nth-child(8),
#ordersView .orders-table td:nth-child(8){
  width:10.5%!important;
}
#ordersView .orders-table th:nth-child(9),
#ordersView .orders-table td:nth-child(9){
  width:154px!important;
  min-width:154px!important;
  max-width:154px!important;
  padding-left:8px!important;
  padding-right:8px!important;
  text-align:center!important;
}
#ordersView .order-row-actions{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  gap:8px!important;
  min-width:0!important;
  width:100%!important;
  overflow:visible!important;
}
#ordersView .order-edit,
#ordersView .order-refresh,
#ordersView .order-open,
#ordersView .order-trash{
  width:30px!important;
  height:30px!important;
  min-width:30px!important;
  min-height:30px!important;
  border-radius:10px!important;
  font-size:14px!important;
}
#ordersView .orders-carrier.oc-none{
  color:#8ea0b7!important;
  background:#0b1826!important;
  border:1px solid #26384b!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V88 Orders columns: move middle columns left + actions fit */
#ordersView .orders-card{
  overflow:hidden!important;
}
#ordersView .orders-table{
  table-layout:fixed!important;
  width:100%!important;
}
#ordersView .orders-table th,
#ordersView .orders-table td{
  box-sizing:border-box!important;
}

/* Use clean percent widths that add to 100%, so the right side no longer clips. */
#ordersView .orders-table th:nth-child(1),
#ordersView .orders-table td:nth-child(1){
  width:3.1%!important;
  padding-left:10px!important;
  padding-right:4px!important;
}
#ordersView .orders-table th:nth-child(2),
#ordersView .orders-table td:nth-child(2){
  width:23.9%!important;
}
#ordersView .orders-table th:nth-child(3),
#ordersView .orders-table td:nth-child(3){
  width:15.4%!important;
}
#ordersView .orders-table th:nth-child(4),
#ordersView .orders-table td:nth-child(4){
  width:10.4%!important;
}
#ordersView .orders-table th:nth-child(5),
#ordersView .orders-table td:nth-child(5){
  width:7.6%!important;
  padding-left:7px!important;
  padding-right:7px!important;
}
#ordersView .orders-table th:nth-child(6),
#ordersView .orders-table td:nth-child(6){
  width:11.1%!important;
}
#ordersView .orders-table th:nth-child(7),
#ordersView .orders-table td:nth-child(7){
  width:11.2%!important;
}
#ordersView .orders-table th:nth-child(8),
#ordersView .orders-table td:nth-child(8){
  width:7.3%!important;
}
#ordersView .orders-table th:nth-child(9),
#ordersView .orders-table td:nth-child(9){
  width:10%!important;
  padding-left:7px!important;
  padding-right:7px!important;
  text-align:center!important;
}

#ordersView .orders-prod{
  gap:9px!important;
}
#ordersView .orders-thumb{
  width:32px!important;
  height:32px!important;
  flex-basis:32px!important;
}
#ordersView .orders-name,
#ordersView .orders-address-main,
#ordersView .orders-muted{
  white-space:nowrap!important;
  overflow:hidden!important;
  text-overflow:ellipsis!important;
}
#ordersView .orders-carrier{
  padding:0 10px!important;
  height:27px!important;
  font-size:11.5px!important;
}
#ordersView .orders-status{
  padding:0 10px!important;
  height:27px!important;
  font-size:11.5px!important;
}
#ordersView .orders-status:before{
  margin-right:6px!important;
}

/* Smaller, cleaner action buttons with enough room for all 4. */
#ordersView .order-row-actions{
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
  gap:7px!important;
  width:100%!important;
  min-width:0!important;
  overflow:visible!important;
}
#ordersView .order-edit,
#ordersView .order-refresh,
#ordersView .order-open,
#ordersView .order-trash{
  width:29px!important;
  height:29px!important;
  min-width:29px!important;
  min-height:29px!important;
  border-radius:10px!important;
  font-size:13px!important;
}
#ordersView .tracking-busy{
  width:29px!important;
  height:29px!important;
}

/* Keep None badge clean */
#ordersView .orders-carrier.oc-none{
  color:#8ea0b7!important;
  background:#0b1826!important;
  border:1px solid #26384b!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* V91 page top alignment: bring main pages up near the Wrathship logo height */
section.main > div.block-container,
[data-testid="stAppViewContainer"] section.main > div.block-container{
  padding-top:0!important;
}

/* Dashboard page */
#dashboardView{
  margin-top:-54px!important;
}
#dashboardView .shell{
  margin-top:0!important;
}

/* Accounts page */
#accountsView{
  margin-top:-92px!important;
}
#accountsView .accounts-shell{
  margin-top:0!important;
  padding-top:0!important;
}

/* Settings page */
#settingsView{
  margin-top:-170px!important;
}
#settingsView .settings-shell{
  margin-top:0!important;
  padding-top:0!important;
}

/* Keep top spacing responsive so it does not go too high on short screens */
@media(max-height:820px){
  #dashboardView{margin-top:-44px!important;}
  #accountsView{margin-top:-78px!important;}
  #settingsView{margin-top:-150px!important;}
}
</style>
""", unsafe_allow_html=True)


# ---------- real no-refresh UI controller ----------

st.markdown(r"""
<style>
/* ---------- final dashboard equal row heights v18 ---------- */
#dashboardView .table-wrap,
#dashboardView .orders-table,
#dashboardView .orders-table tbody{
  height:auto!important;
  min-height:0!important;
  max-height:none!important;
}
#dashboardView .orders-table tbody tr,
#dashboardView .orders-table tbody tr.pgrow,
#dashboardView .orders-table tbody tr.filler-row{
  height:56px!important;
  min-height:56px!important;
  max-height:56px!important;
}
#dashboardView .orders-table tbody td,
#dashboardView .orders-table tbody tr.filler-row td{
  height:56px!important;
  min-height:56px!important;
  max-height:56px!important;
  padding-top:0!important;
  padding-bottom:0!important;
  vertical-align:middle!important;
}
#dashboardView .orders-table tbody tr.filler-row td{
  line-height:0!important;
  font-size:0!important;
  color:transparent!important;
  overflow:hidden!important;
}
#dashboardView .orders-table tbody tr.filler-row td *{
  display:none!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* ---------- move dashboard up v19 ---------- */
#dashboardView .shell{
  padding-top:0!important;
  transform:translateY(-18px);
}
#dashboardView .top{
  margin-bottom:14px!important;
}
#dashboardView .stats{
  margin-top:4px!important;
  margin-bottom:10px!important;
}
#dashboardView .orders-panel{
  margin-top:0!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* ---------- dashboard higher + top buttons aligned v20 ---------- */
#dashboardView .shell{
  padding-top:0!important;
  transform:translateY(-42px)!important;
}
#dashboardView .top{
  margin-bottom:10px!important;
  align-items:center!important;
}
#dashboardView .title{
  display:flex!important;
  align-items:center!important;
  min-height:54px!important;
}
#dashboardView .title h1{
  transform:translateY(2px)!important;
}
#dashboardView .top-actions{
  display:flex!important;
  align-items:center!important;
  justify-content:flex-end!important;
  gap:12px!important;
  transform:translateY(3px)!important;
  margin-right:0!important;
}
#dashboardView .bell{
  width:48px!important;
  height:48px!important;
  border-radius:11px!important;
  display:flex!important;
  align-items:center!important;
  justify-content:center!important;
}
#dashboardView .datebox{
  height:48px!important;
  min-width:300px!important;
  border-radius:11px!important;
  display:flex!important;
  align-items:center!important;
  justify-content:space-between!important;
  padding:0 15px!important;
}
#dashboardView .datebox span{
  display:flex!important;
  align-items:center!important;
}
#dashboardView .stats{
  margin-top:0!important;
  margin-bottom:10px!important;
}
#dashboardView .orders-panel{
  margin-top:0!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* ---------- no-refresh delete v21 ---------- */
tr.client-deleted-row{
  display:none!important;
}
.delete-iframe{
  display:none!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* ---------- full blank rows after reflow v28 ---------- */
#dashboardView .filler-row,
#dashboardView .filler-row td{
  height:56px!important;
  min-height:56px!important;
  max-height:56px!important;
}
#dashboardView .filler-row td{
  padding-top:0!important;
  padding-bottom:0!important;
  line-height:0!important;
  font-size:0!important;
  color:transparent!important;
  overflow:hidden!important;
  background:#03101d!important;
}
#ordersView .orders-filler-row,
#ordersView .orders-filler-row td{
  height:50px!important;
  min-height:50px!important;
  max-height:50px!important;
}
#ordersView .orders-filler-row td{
  padding-top:0!important;
  padding-bottom:0!important;
  line-height:0!important;
  font-size:0!important;
  color:transparent!important;
  overflow:hidden!important;
  background:#03101d!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown("""
<style>
body:has(#dashboardView:target) .sync-status-toast,
body:has(#ordersView:target) .sync-status-toast,
body:has(#trackingView:target) .sync-status-toast,
body:has(#settingsView:target) .sync-status-toast{display:none!important;}
body:has(#accountsView:target) .sync-status-toast{display:block!important;}
</style>

""", unsafe_allow_html=True)


st.markdown("""
<style>
#startSyncBtnV42.processing{
  opacity:1!important;
  cursor:wait!important;
  color:#ffffff!important;
  background:linear-gradient(90deg,#2dd4bf,#2187ff)!important;
  pointer-events:none!important;
}
.sync-spin{
  width:15px;
  height:15px;
  border:2px solid rgba(255,255,255,.45);
  border-top-color:#fff;
  border-radius:999px;
  display:inline-block;
  vertical-align:-3px;
  margin-right:9px;
  animation:syncSpin .75s linear infinite;
}
@keyframes syncSpin{to{transform:rotate(360deg)}}
</style>
""", unsafe_allow_html=True)



_sync_status = load_sync_status()
_sync_state = str(_sync_status.get("state") or "").lower()
_sync_should_show = current_view == "Accounts" and (qget("sync_started", "") == "1" or sync_status_is_running(_sync_status))
if _sync_should_show:
    _sync_message = escape(sync_status_summary(_sync_status))
    _sync_phase = escape(str(_sync_status.get("phase") or "Sync"))
    _sync_progress = max(3, min(100, int(_sync_status.get("progress") or 5)))
    _elapsed = ""
    try:
        _started_raw = str(_sync_status.get("started_at") or "")
        if _started_raw:
            _started_dt = datetime.fromisoformat(_started_raw)
            _elapsed_sec = max(0, int((datetime.now() - _started_dt).total_seconds()))
            _elapsed = f" • {_elapsed_sec}s"
    except Exception:
        _elapsed = ""
    _sync_counts = f"{int(_sync_status.get('new_orders') or 0)} new • {int(_sync_status.get('updated_orders') or 0)} updated • {int(_sync_status.get('orders_found') or 0)} found{_elapsed}"
    _sync_counts = escape(_sync_counts)
    _sync_color_bg = "#052e1a" if _sync_state not in {"error"} else "#3a1016"
    _sync_color_border = "#16a34a" if _sync_state not in {"error"} else "#e11d48"
    _sync_color_text = "#6ee7b7" if _sync_state not in {"error"} else "#ff8aa0"
    st.markdown(
        f"""
        <div class="sync-status-toast" data-sync-toast="1" style="display:{'block' if current_view == 'Accounts' else 'none'};position:fixed;right:22px;top:16px;z-index:99999;width:390px;background:{_sync_color_bg};border:1px solid {_sync_color_border};color:{_sync_color_text};border-radius:14px;padding:12px 14px;box-shadow:0 12px 32px rgba(0,0,0,.35);font-weight:900;">
          <div style="display:flex;align-items:center;gap:10px;margin-bottom:7px;">
            <span style="width:17px;height:17px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;border:2px solid currentColor;font-size:11px;">{"✓" if _sync_state == "finished" else ("!" if _sync_state == "error" else "")}</span>
            <span>{_sync_phase}</span>
            <span style="margin-left:auto;color:#bfe7ff;font-size:12px;">{_sync_progress}%</span>
          </div>
          <div style="color:#e8f4ff;font-size:13px;line-height:1.25;margin-bottom:8px;">{_sync_message}</div>
          <div style="height:7px;background:#062033;border-radius:999px;overflow:hidden;border:1px solid rgba(56,189,248,.2);">
            <div style="height:100%;width:{_sync_progress}%;background:linear-gradient(90deg,#2dd4bf,#2187ff);border-radius:999px;"></div>
          </div>
          <div style="font-size:11px;color:#94c7ff;margin-top:7px;">{_sync_counts}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _keep_refreshing = sync_status_is_running(_sync_status) or qget("sync_started", "") == "1"
    _keep_running_now = _keep_refreshing and _sync_state not in {"finished", "error"}
    _delay = 4500 if _keep_running_now else 5000
    components.html(
        f"""
        <script>
        setTimeout(function(){{
          var url;
          if ({str(_keep_running_now).lower()}) {{
            url = window.parent.location.pathname + '?view=Accounts&sync_started=1&sync_poll=' + Date.now() + '#accountsView';
          }} else {{
            url = window.parent.location.pathname + '?view=Accounts&sync_done=' + Date.now() + '#accountsView';
          }}
          try{{
            window.parent.location.replace(url);
          }}catch(e){{
            window.parent.location.href = url;
          }}
        }}, {_delay});
        </script>
        <noscript><meta http-equiv="refresh" content="2;url=?view=Accounts&sync_started=1#accountsView"></noscript>
        """,
        height=0,
    )

    # Reliable Streamlit-side polling. This does not depend on iframe JavaScript.
    if _sync_state not in {"finished", "error"}:
        time.sleep(1.2)
        st.rerun()
    elif qget("sync_started", "") == "1":
        # Show Complete briefly, then remove sync_started so the toast disappears.
        time.sleep(2.0)
        set_query(view="Accounts", sync_done=str(int(time.time())))
        st.rerun()


components.html(
    """
<script>
(function(){
  var SERVER_DELETED_TOKENS = __SERVER_DELETED_TOKENS__;
  function parentDoc(){ try { return window.parent.document; } catch(e) { return null; } }
  function setActiveNav(doc, view){
    doc.querySelectorAll('.nav-item').forEach(function(a){ a.classList.remove('active'); });
    var selector = view === 'Orders' ? '.nav-orders' : (view === 'Accounts' ? '.nav-accounts' : (view === 'Tracking' ? '.nav-tracking' : (view === 'Settings' ? '.nav-settings' : '.nav-dashboard')));
    var active = doc.querySelector(selector); if(active) active.classList.add('active');
  }
  function toggleSyncToastForView(doc, view){
    doc.querySelectorAll('.sync-status-toast,[data-sync-toast="1"]').forEach(function(el){
      el.style.setProperty('display', view === 'Accounts' ? 'block' : 'none', 'important');
    });
  }
  function showView(view, pushHash){
    var doc = parentDoc(); if(!doc) return;
    var dash = doc.getElementById('dashboardView');
    var orders = doc.getElementById('ordersView');
    var accounts = doc.getElementById('accountsView');
    var settings = doc.getElementById('settingsView');
    var tracking = doc.getElementById('trackingView');
    if(!dash || !orders || !accounts || !settings || !tracking) return;
    dash.style.setProperty('display', view === 'Dashboard' ? 'block' : 'none', 'important');
    orders.style.setProperty('display', view === 'Orders' ? 'block' : 'none', 'important');
    accounts.style.setProperty('display', view === 'Accounts' ? 'block' : 'none', 'important');
    tracking.style.setProperty('display', view === 'Tracking' ? 'block' : 'none', 'important');
    settings.style.setProperty('display', view === 'Settings' ? 'block' : 'none', 'important');
    setActiveNav(doc, view);
    toggleSyncToastForView(doc, view);
    applyPersistedDeletes(doc);
    reflowAllPages(doc);
    updateAllCounts(doc);
    try{
      if(window.parent.__wrathDashFilter && doc.querySelector('#dashboardView.dash-filtering')){
        window.parent.__wrathDashFilter();
      }
    }catch(e){}
    if(pushHash){
      try{ window.parent.sessionStorage.setItem('wrath_active_view', view); }catch(e){}
      try{ var hm={Dashboard:'#dashboardView',Orders:'#ordersView',Insights:'#insightsView',Accounts:'#accountsView',Tracking:'#trackingView',Settings:'#settingsView'}; var extra = view === 'Tracking' ? '&panel=live' : ''; window.parent.history.replaceState(null, '', window.parent.location.pathname + '?view=' + encodeURIComponent(view) + extra + (hm[view] || '')); if(view === 'Tracking' && window.parent.__wrathTrackingPanelClickV24){ window.parent.__wrathTrackingPanelClickV24('live'); } }catch(e){}
    }
  }
  window.parent.showDashboardPage = showDashboardPage;
  function showDashboardPage(page){
    var doc = parentDoc(); if(!doc) return; var dash = doc.getElementById('dashboardView'); if(!dash) return;
    page = parseInt(page || '1', 10); if(!page || page < 1) page = 1;
    dash.querySelectorAll('.pgrow').forEach(function(row){ row.style.setProperty('display','none','important'); });
    dash.querySelectorAll('.pg-' + page).forEach(function(row){
      if(row.classList.contains('client-deleted-row')) row.style.setProperty('display','none','important');
      else row.style.setProperty('display','table-row','important');
    });
    applyPersistedDeletes(doc);
    dash.querySelectorAll('.pager-set').forEach(function(set){ set.style.setProperty('display','none','important'); });
    dash.querySelectorAll('.set-' + page).forEach(function(set){ set.style.setProperty('display','flex','important'); });
    dash.querySelectorAll('.showing-msg').forEach(function(msg){ msg.style.setProperty('display','none','important'); });
    dash.querySelectorAll('.msg-' + page).forEach(function(msg){ msg.style.setProperty('display','block','important'); });
    dash.querySelectorAll('.page-num').forEach(function(btn){ btn.classList.remove('active'); if((btn.textContent || '').trim() === String(page)) btn.classList.add('active'); });
    var keep = doc.getElementById('keep_page'); if(keep) keep.value = String(page);
    var radio = doc.getElementById('dpg' + page); if(radio) radio.checked = true;
  }
  window.parent.showOrdersPage = showOrdersPage;
  function showOrdersPage(page){
    var doc = parentDoc(); if(!doc) return; var orders = doc.getElementById('ordersView'); if(!orders) return;
    page = parseInt(page || '1', 10); if(!page || page < 1) page = 1;
    orders.querySelectorAll('.orders-pgrow').forEach(function(row){ row.style.setProperty('display','none','important'); });
    orders.querySelectorAll('.orders-pg-' + page).forEach(function(row){
      if(row.classList.contains('client-deleted-row')) row.style.setProperty('display','none','important');
      else row.style.setProperty('display','table-row','important');
    });
    applyPersistedDeletes(doc);
    orders.querySelectorAll('.orders-pager-set').forEach(function(set){ set.style.setProperty('display','none','important'); });
    orders.querySelectorAll('.orders-set-' + page).forEach(function(set){ set.style.setProperty('display','flex','important'); });
    orders.querySelectorAll('.orders-showing-msg').forEach(function(msg){ msg.style.setProperty('display','none','important'); });
    orders.querySelectorAll('.orders-msg-' + page).forEach(function(msg){ msg.style.setProperty('display','block','important'); });
    orders.querySelectorAll('.orders-page-btn').forEach(function(btn){ btn.classList.remove('active'); if((btn.textContent || '').trim() === String(page)) btn.classList.add('active'); });
    var radio = doc.getElementById('odpg' + page); if(radio) radio.checked = true;
  }
  function intendedView(){
    var href = window.parent.location.href; var hash = window.parent.location.hash;
    if(hash === '#accountsView' || hash === '#addImapModal' || hash === '#editImapModal' || hash === '#runSyncModal' || href.indexOf('view=Accounts') !== -1) return 'Accounts';
    if(hash === '#settingsView' || href.indexOf('view=Settings') !== -1) return 'Settings';
    if(hash === '#trackingView' || href.indexOf('view=Tracking') !== -1) return 'Tracking';
    if(hash === '#dashboardView') return 'Dashboard';
    if(hash === '#ordersView' || href.indexOf('view=Orders') !== -1) return 'Orders';
    return 'Dashboard';
  }

  function updateSitePicker(modal){
    if(!modal) return;
    var choices = Array.from(modal.querySelectorAll('.site-choice'));
    var selectedChoices = choices.filter(function(cb){ return cb.checked; });
    var checked = selectedChoices.length;
    var allBox = modal.querySelector('#siteSelectAll');
    var allCopy = modal.querySelector('.select-all-copy');
    var summary = modal.querySelector('#siteSelectedText');
    var title = modal.querySelector('#siteDropdownTitle');
    var startBtn = modal.querySelector('#startSyncBtnV42');

    if(allBox) allBox.checked = choices.length > 0 && checked === choices.length;
    if(allCopy) allCopy.textContent = (checked === choices.length && choices.length > 0) ? 'Unselect all' : 'Select all';

    var names = selectedChoices.map(function(cb){
      var label = cb.closest('.site-option');
      var span = label ? label.querySelector('span') : null;
      return span ? (span.textContent || '').trim() : (cb.value || '').trim();
    }).filter(Boolean);

    var nameText = 'None selected';
    if(checked === choices.length && choices.length > 0){
      nameText = 'All selected';
    } else if(checked > 0){
      nameText = names.slice(0, 2).join(', ');
      if(names.length > 2) nameText += ' +' + (names.length - 2);
    }

    if(summary){
      if(checked === choices.length && choices.length > 0) summary.textContent = 'All selected';
      else if(checked === 0) summary.textContent = 'None selected';
      else summary.textContent = checked + ' selected';
    }
    if(title){
      if(checked === choices.length && choices.length > 0){
        title.textContent = '🌐 All retailers';
      } else if(checked > 0){
        title.textContent = '🌐 ' + nameText;
      } else {
        title.textContent = '🌐 Select retailers';
      }
    }

    if(startBtn) startBtn.disabled = checked === 0;
  }


  function showDeleteToast(doc, text){
    var toast = doc.getElementById('deleteToastClient');
    if(!toast){
      toast = doc.createElement('div');
      toast.id = 'deleteToastClient';
      toast.style.cssText = 'position:fixed;top:18px;right:28px;z-index:9999;background:#09251a;border:1px solid #16a34a;color:#4ade80;padding:12px 16px;border-radius:12px;font-weight:900;font-size:14px;box-shadow:0 18px 50px rgba(0,0,0,.35);opacity:0;transition:opacity .18s ease;';
      doc.body.appendChild(toast);
    }
    toast.textContent = text || 'Deleted';
    toast.style.opacity = '1';
    clearTimeout(toast.__hideTimer);
    toast.__hideTimer = setTimeout(function(){ toast.style.opacity = '0'; }, 1200);
  }
  function parseRemoveKey(url){
    try{
      var u = new URL(url, window.parent.location.href);
      return u.searchParams.get('remove') || '';
    }catch(err){ return ''; }
  }
  function rowTokens(row){
    var out = [];
    if(!row) return out;
    var key = row.getAttribute('data-order-key') || '';
    if(key) out.push(key);
    var ids = row.getAttribute('data-delete-ids') || '';
    ids.split('|').forEach(function(x){ x = (x || '').trim(); if(x) out.push(x); });
    var cb = row.querySelector('input.rowcheck');
    if(cb && cb.value) out.push(cb.value);
    return Array.from(new Set(out));
  }
  function tokensFromUrlAndRow(url, row){
    var tokens = rowTokens(row);
    var key = parseRemoveKey(url);
    if(key) tokens.push(key);
    return Array.from(new Set(tokens.filter(Boolean)));
  }
  function hasToken(row, tokens){
    if(!row || !tokens || !tokens.length) return false;
    var rowSet = new Set(rowTokens(row));
    return tokens.some(function(t){ return rowSet.has(t); });
  }
  function hideMatchingRowsByTokens(doc, tokens, fromStorage){
    tokens = Array.from(new Set((tokens || []).filter(Boolean)));
    if(!tokens.length) return;
    doc.querySelectorAll('#dashboardView tbody tr.pgrow:not(.filler-row), #ordersView tbody tr.orders-pgrow:not(.orders-filler-row), #trackingView tbody tr.tracking-row:not(.tracking-filler-row)').forEach(function(row){
      if(hasToken(row, tokens)) markDeletedRow(row);
    });
    doc.querySelectorAll('input.rowcheck').forEach(function(cb){
      if(tokens.indexOf(cb.value) !== -1){
        cb.checked = false;
        markDeletedRow(cb.closest('tr'));
      }
    });
  }
  function markDeletedByExactKey(doc, key){
    if(!key) return;
    doc.querySelectorAll('[data-order-key]').forEach(function(row){
      if((row.getAttribute('data-order-key') || '') === key){
        markDeletedRow(row);
      }
    });
    doc.querySelectorAll('input.rowcheck').forEach(function(cb){
      if((cb.value || '') === key){
        cb.checked = false;
        markDeletedRow(cb.closest('tr'));
      }
    });
  }
  function cardByLabel(dash, label){
    return Array.from(dash.querySelectorAll('.card')).find(function(card){
      var lab = card.getAttribute('data-card-label') || '';
      if(!lab){
        var el = card.querySelector('.label');
        lab = el ? (el.textContent || '').trim() : '';
      }
      return lab === label;
    });
  }
  function setCard(card, value, pctText){
    if(!card) return;
    var num = card.querySelector('.num');
    var pct = card.querySelector('.pct');
    if(num) num.textContent = value;
    if(pct && pctText !== undefined) pct.textContent = pctText;
  }
  function updateDashboardCounts(doc){
    var dash = doc.getElementById('dashboardView');
    if(!dash) return;
    var rows = Array.from(dash.querySelectorAll('tbody tr.pgrow:not(.filler-row):not(.client-deleted-row)'));
    var total = rows.length;
    var delivered = rows.filter(function(r){ return !!r.querySelector('.s-delivered'); }).length;
    var cancelled = rows.filter(function(r){ return !!(r.querySelector('.s-cancelled') || r.querySelector('.s-canceled')); }).length;
    var shipped = rows.filter(function(r){ return !!(r.querySelector('.s-shipped') || r.querySelector('.s-in_transit')); }).length;
    var active = Math.max(0, total - delivered - cancelled);
    var stick = total ? ((active / total) * 100) : 0;
    function pct(n){ return total ? '▲ ' + ((n / total) * 100).toFixed(1) + '%' : '0%'; }

    setCard(cardByLabel(dash, 'Total Orders'), String(total), total ? '▲ 100.0%' : '0%');
    setCard(cardByLabel(dash, 'Canceled'), String(cancelled), cancelled ? pct(cancelled) : '0%');
    setCard(cardByLabel(dash, 'Active'), String(active), pct(active));
    setCard(cardByLabel(dash, 'Stick Rate'), stick.toFixed(1) + '%', total ? '▲ ' + stick.toFixed(1) + '%' : '—');
    setCard(cardByLabel(dash, 'Shipped'), String(shipped), pct(shipped));
    setCard(cardByLabel(dash, 'Delivered'), String(delivered), pct(delivered));
  }
  function updateOrdersCounts(doc){
    var orders = doc.getElementById('ordersView');
    if(!orders) return;
    var rows = Array.from(orders.querySelectorAll('tbody tr.orders-pgrow:not(.orders-filler-row):not(.client-deleted-row)'));
    var count = rows.length;
    var countEl = orders.querySelector('.orders-count');
    if(countEl) countEl.textContent = count + ' order' + (count === 1 ? '' : 's');
  }
  function stripPageClasses(row, prefix){
    Array.from(row.classList).forEach(function(c){
      if(prefix === 'pg' && /^pg-\d+$/.test(c)) row.classList.remove(c);
      if(prefix === 'orders-pg' && /^orders-pg-\d+$/.test(c)) row.classList.remove(c);
    });
  }
  function currentDashboardPage(doc){
    var active = doc.querySelector('#dashboardView .pager-set[style*="flex"] .page-num.active, #dashboardView .page-num.active');
    var n = active ? parseInt((active.textContent || '1').trim(), 10) : 1;
    return n && n > 0 ? n : 1;
  }
  function currentOrdersPage(doc){
    var active = doc.querySelector('#ordersView .orders-pager-set[style*="flex"] .orders-page-btn.active, #ordersView .orders-page-btn.active');
    var n = active ? parseInt((active.textContent || '1').trim(), 10) : 1;
    return n && n > 0 ? n : 1;
  }
  function reflowDashboardPages(doc){
    var dash = doc.getElementById('dashboardView');
    if(!dash) return;
    var rows = Array.from(dash.querySelectorAll('tbody tr.pgrow:not(.filler-row):not(.client-deleted-row)'));
    var fillers = Array.from(dash.querySelectorAll('tbody tr.filler-row'));
    var pageSize = 8;
    var totalPages = Math.max(21, Math.ceil(rows.length / pageSize));

    rows.forEach(function(row, idx){
      stripPageClasses(row, 'pg');
      row.classList.add('pg-' + (Math.floor(idx / pageSize) + 1));
    });

    fillers.forEach(function(row){
      stripPageClasses(row, 'pg');
      row.style.setProperty('display','none','important');
    });

    var fillerIndex = 0;
    for(var p = 1; p <= totalPages; p++){
      var realOnPage = rows.filter(function(row){ return row.classList.contains('pg-' + p); }).length;
      var blanksNeeded = Math.max(0, pageSize - realOnPage);
      for(var b = 0; b < blanksNeeded && fillerIndex < fillers.length; b++){
        fillers[fillerIndex].classList.add('pg-' + p);
        fillerIndex++;
      }
    }

    var page = currentDashboardPage(doc);
    var maxPage = Math.max(1, Math.ceil(rows.length / pageSize));
    if(page > maxPage) page = maxPage;
    updateDashboardShowingMsgs(doc, rows.length);
    showDashboardPage(page);
  }
  function reflowOrdersPages(doc){
    var orders = doc.getElementById('ordersView');
    if(!orders) return;
    var rows = Array.from(orders.querySelectorAll('tbody tr.orders-pgrow:not(.orders-filler-row):not(.client-deleted-row)'));
    var fillers = Array.from(orders.querySelectorAll('tbody tr.orders-filler-row'));
    var pageSize = 10;
    var totalPages = Math.max(21, Math.ceil(rows.length / pageSize));

    rows.forEach(function(row, idx){
      stripPageClasses(row, 'orders-pg');
      row.classList.add('orders-pg-' + (Math.floor(idx / pageSize) + 1));
    });

    fillers.forEach(function(row){
      stripPageClasses(row, 'orders-pg');
      row.style.setProperty('display','none','important');
    });

    var fillerIndex = 0;
    for(var p = 1; p <= totalPages; p++){
      var realOnPage = rows.filter(function(row){ return row.classList.contains('orders-pg-' + p); }).length;
      var blanksNeeded = Math.max(0, pageSize - realOnPage);
      for(var b = 0; b < blanksNeeded && fillerIndex < fillers.length; b++){
        fillers[fillerIndex].classList.add('orders-pg-' + p);
        fillerIndex++;
      }
    }

    var page = currentOrdersPage(doc);
    var maxPage = Math.max(1, Math.ceil(rows.length / pageSize));
    if(page > maxPage) page = maxPage;
    updateOrdersShowingMsgs(doc, rows.length);
    showOrdersPage(page);
  }
  function updateDashboardShowingMsgs(doc, total){
    var dash = doc.getElementById('dashboardView');
    if(!dash) return;
    dash.querySelectorAll('.showing-msg').forEach(function(msg){
      var page = 1;
      Array.from(msg.classList).forEach(function(c){
        var m = c.match(/^msg-(\d+)$/);
        if(m) page = parseInt(m[1], 10) || 1;
      });
      var start = total ? ((page - 1) * 8 + 1) : 0;
      var end = Math.min(page * 8, total);
      if(start > total) start = 0, end = 0;
      msg.textContent = 'Showing ' + start + ' to ' + end + ' of ' + total + ' orders';
    });
  }
  function updateOrdersShowingMsgs(doc, total){
    var orders = doc.getElementById('ordersView');
    if(!orders) return;
    orders.querySelectorAll('.orders-showing-msg').forEach(function(msg){
      var page = 1;
      Array.from(msg.classList).forEach(function(c){
        var m = c.match(/^orders-msg-(\d+)$/);
        if(m) page = parseInt(m[1], 10) || 1;
      });
      var start = total ? ((page - 1) * 10 + 1) : 0;
      var end = Math.min(page * 10, total);
      if(start > total) start = 0, end = 0;
      msg.textContent = 'Showing ' + start + ' to ' + end + ' of ' + total + ' orders';
    });
  }
  function reflowAllPages(doc){
    reflowDashboardPages(doc);
    reflowOrdersPages(doc);
  }
  function updateAllCounts(doc){
    updateDashboardCounts(doc);
    updateOrdersCounts(doc);
  }
  function loadClientDeletedTokens(){
    try{ window.parent.localStorage.removeItem('wrathshipDeletedTokens'); }catch(err){}
    return [];
  }
  function saveClientDeletedTokens(tokens){
    try{ window.parent.localStorage.removeItem('wrathshipDeletedTokens'); }catch(err){}
  }
  function rememberDeletedTokens(tokens){
    try{ window.parent.localStorage.removeItem('wrathshipDeletedTokens'); }catch(err){}
  }
  function applyPersistedDeletes(doc){
    /* server-side deleted_orders.json already prunes rows on render */
    return;
  }
  function markDeletedRow(row){
    if(row){
      row.classList.add('client-deleted-row');
      row.style.setProperty('display','none','important');
    }
  }
  function deleteFrame(doc){
    var frame = doc.getElementById('wrathshipDeleteFrame');
    if(!frame){
      frame = doc.createElement('iframe');
      frame.id = 'wrathshipDeleteFrame';
      frame.name = 'wrathshipDeleteFrame';
      frame.className = 'delete-iframe';
      frame.style.cssText = 'display:none!important;width:0!important;height:0!important;border:0!important;visibility:hidden!important;position:absolute!important;left:-9999px!important;';
      doc.body.appendChild(frame);
    }
    return frame;
  }
  function fetchSilentDelete(url){
    if(!url) return;
    try{
      var u = new URL(url, window.parent.location.href);
      u.searchParams.set('silent_delete', '1');
      deleteFrame(parentDoc()).src = u.pathname + u.search + u.hash;
    }catch(err){
      try{ deleteFrame(parentDoc()).src = url + (url.indexOf('?') === -1 ? '?' : '&') + 'silent_delete=1'; }catch(e){}
    }
  }
  function runSilentDelete(doc, url, row){
    var key = parseRemoveKey(url) || (row ? (row.getAttribute('data-order-key') || '') : '');
    markDeletedByExactKey(doc, key);
    if(row) markDeletedRow(row);
    reflowAllPages(doc);
    updateAllCounts(doc);
    fetchSilentDelete(url);
    showDeleteToast(doc, 'Deleted permanently');
  }
  function runSilentBulkDelete(doc, viewEl, viewName){
    var checked = Array.from(viewEl.querySelectorAll('.rowcheck:checked'));
    if(!checked.length) return false;
    var keys = [];
    checked.forEach(function(cb){
      var row = cb.closest('tr');
      if(cb.value) keys.push(cb.value);
      markDeletedRow(row);
    });
    Array.from(new Set(keys)).forEach(function(key){ markDeletedByExactKey(doc, key); });
    reflowAllPages(doc);
    updateAllCounts(doc);
    var u = new URL(window.parent.location.pathname, window.parent.location.href);
    u.searchParams.set('view', viewName);
    u.searchParams.set('action', 'remove_selected');
    u.searchParams.set('silent_delete', '1');
    checked.forEach(function(cb){
      if(cb.value) u.searchParams.append('sel', cb.value);
      cb.checked = false;
    });
    deleteFrame(doc).src = u.pathname + u.search;
    showDeleteToast(doc, checked.length + ' deleted permanently');
    return true;
  }

  function bind(){
    var doc = parentDoc(); if(!doc) return; if(doc.__wrathshipControllerBoundV40) return; doc.__wrathshipControllerBoundV40 = true;

    // V42 reliable sync submit:
    // Uses a new button id so old browser-cached V40 hidden-iframe handlers cannot touch it.
    if(!doc.__wrathshipSyncSubmitV42){
      doc.__wrathshipSyncSubmitV42 = true;
      doc.addEventListener('click', function(e){
        var syncStart = e.target.closest && e.target.closest('#startSyncBtnV42');
        if(!syncStart) return;

        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();

        if(syncStart.disabled) return false;
        syncStart.classList.add('processing');
        syncStart.disabled = true;
        syncStart.innerHTML = '<span class="sync-spin"></span>Starting email scan...';

        var syncForm = syncStart.closest('form');
        if(syncForm){
          // Make sure this is a real page submit, not the old hidden iframe/fetch path.
          syncForm.removeAttribute('target');
          try{
            var existingSilent = syncForm.querySelector('input[name="silent_sync"]');
            if(existingSilent) existingSilent.remove();
          }catch(err){}
          setTimeout(function(){
            try{ syncForm.submit(); }
            catch(err){
              try{ HTMLFormElement.prototype.submit.call(syncForm); }catch(e){}
            }
          }, 80);
          setTimeout(function(){
            try{ syncStart.disabled=false; syncStart.classList.remove('processing'); syncStart.innerHTML='Start sync'; }catch(e){}
          }, 12000);
        }
        return false;
      }, true);
    }


    // V40 sync handler: capture phase so older bound handlers cannot make the button stay stuck.
    if(!doc.__wrathshipSyncCaptureV40){
      doc.__wrathshipSyncCaptureV40 = true;
      doc.addEventListener('click', function(e){
        var syncStart = e.target.closest && e.target.closest('#startSyncBtn');
        if(!syncStart) return;

        e.preventDefault();
        e.stopPropagation();
        if(e.stopImmediatePropagation) e.stopImmediatePropagation();

        if(syncStart.dataset.started === '1') return false;
        syncStart.dataset.started = '1';
        syncStart.classList.add('processing');
        syncStart.disabled = true;
        syncStart.innerHTML = '<span class="sync-spin"></span>Starting email scan...';

        var syncForm = syncStart.closest('form');
        if(syncForm){
          var fd = new FormData(syncForm);
          fd.set('silent_sync', '1');
          var qs = new URLSearchParams(fd).toString();

          var frame = doc.getElementById('wrathshipSyncFrame');
          if(!frame){
            frame = doc.createElement('iframe');
            frame.id = 'wrathshipSyncFrame';
            frame.name = 'wrathshipSyncFrame';
            frame.className = 'delete-iframe';
            frame.style.cssText = 'display:none!important;width:0!important;height:0!important;border:0!important;visibility:hidden!important;position:absolute!important;left:-9999px!important;';
            doc.body.appendChild(frame);
          }

          // Start server-side background sync without taking over the visible page.
          frame.src = window.parent.location.pathname + '?' + qs + '#runSyncModal';

          // Hard guarantee: never stay on Processing forever.
          // The server thread keeps scanning; the page refreshes to Dashboard shortly after.
          setTimeout(function(){
            try{
              window.parent.location.replace(window.parent.location.pathname + '?view=Dashboard#dashboardView');
            }catch(err){
              try{ window.parent.location.href = window.parent.location.pathname + '?view=Dashboard#dashboardView'; }catch(e){}
            }
          }, 7000);

          // Extra fallback: if location change is blocked, unlock the button so user is not trapped.
          setTimeout(function(){
            try{
              syncStart.disabled = false;
              syncStart.dataset.started = '0';
              syncStart.classList.remove('processing');
              syncStart.innerHTML = 'Start sync';
            }catch(err){}
          }, 12000);
        }
        return false;
      }, true);
    }

    doc.addEventListener('click', function(e){
      var navDash = e.target.closest && e.target.closest('.nav-dashboard');
      var navOrders = e.target.closest && e.target.closest('.nav-orders');
      var navAccounts = e.target.closest && e.target.closest('.nav-accounts');
      var navSettings = e.target.closest && e.target.closest('.nav-settings');
      var navTracking = e.target.closest && e.target.closest('.nav-tracking');
      if(navDash){ e.preventDefault(); e.stopPropagation(); showView('Dashboard', true); showDashboardPage(1); return false; }
      if(navOrders){ e.preventDefault(); e.stopPropagation(); showView('Orders', true); showOrdersPage(1); return false; }
      if(navAccounts){ e.preventDefault(); e.stopPropagation(); showView('Accounts', true); setTimeout(function(){ updateSitePicker(doc.getElementById('runSyncModal')); }, 50); return false; }
      if(navTracking){ e.preventDefault(); e.stopPropagation(); showView('Tracking', true); return false; }
      if(navSettings){ e.preventDefault(); e.stopPropagation(); showView('Settings', true); return false; }

      var syncStart = e.target.closest && e.target.closest('#startSyncBtn');
      if(syncStart){
        if(syncStart.disabled){
          e.preventDefault();
          e.stopPropagation();
          return false;
        }
        syncStart.classList.add('processing');
        syncStart.disabled = true;
        syncStart.innerHTML = '<span class="sync-spin"></span>Starting email scan...';

        var syncForm = syncStart.closest('form');
        if(syncForm){
          var fd = new FormData(syncForm);
          fd.set('silent_sync', '1');
          var qs = new URLSearchParams(fd).toString();

          var frame = doc.getElementById('wrathshipSyncFrame');
          if(!frame){
            frame = doc.createElement('iframe');
            frame.id = 'wrathshipSyncFrame';
            frame.name = 'wrathshipSyncFrame';
            frame.className = 'delete-iframe';
            frame.style.cssText = 'display:none!important;width:0!important;height:0!important;border:0!important;visibility:hidden!important;position:absolute!important;left:-9999px!important;';
            doc.body.appendChild(frame);
          }

          // Start a background sync in the hidden iframe. The iframe returns fast.
          frame.src = window.parent.location.pathname + '?' + qs + '#runSyncModal';

          // Absolute fallback so the button never stays stuck.
          setTimeout(function(){
            try{
              window.parent.location.replace(window.parent.location.pathname + '?view=Dashboard#dashboardView');
            }catch(err){
              window.parent.location.href = window.parent.location.pathname + '?view=Dashboard#dashboardView';
            }
          }, 7000);
        }
        e.preventDefault();
        e.stopPropagation();
        return false;
      }

      var dayBtn = e.target.closest && e.target.closest('#runSyncModal .sync-day-btn');
      if(dayBtn){
        e.preventDefault();
        e.stopPropagation();
        var modal = doc.getElementById('runSyncModal');
        if(modal){
          modal.querySelectorAll('.sync-day-btn').forEach(function(b){ b.classList.remove('active'); });
          dayBtn.classList.add('active');
          var hidden = modal.querySelector('#syncDaysValue');
          if(hidden) hidden.value = dayBtn.getAttribute('data-days') || '7';
        }
        return false;
      }

      var siteLabel = e.target.closest && e.target.closest('#runSyncModal .site-option');
      if(siteLabel){
        e.preventDefault();
        e.stopPropagation();
        var modal = doc.getElementById('runSyncModal');
        var input = siteLabel.querySelector('input');
        if(input && modal){
          if(input.id === 'siteSelectAll'){
            var choices = Array.from(modal.querySelectorAll('.site-choice'));
            var checked = choices.filter(function(cb){ return cb.checked; }).length;
            var targetState = checked !== choices.length;
            input.checked = targetState;
            choices.forEach(function(cb){ cb.checked = targetState; });
          } else {
            input.checked = !input.checked;
            var choices = Array.from(modal.querySelectorAll('.site-choice'));
            var checked = choices.filter(function(cb){ return cb.checked; }).length;
            var allBox = modal.querySelector('#siteSelectAll');
            if(allBox) allBox.checked = checked === choices.length;
          }
          updateSitePicker(modal);
        }
        return false;
      }


      var removeLink = e.target.closest && e.target.closest('a.remove[href*="remove="], a.order-trash[href*="remove="]');
      if(removeLink){
        e.preventDefault();
        e.stopPropagation();
        runSilentDelete(doc, removeLink.getAttribute('href'), removeLink.closest('tr'));
        return false;
      }

      var dashClearButton = e.target.closest && e.target.closest('#dashboardView .dash-clear-btn');
      if(dashClearButton){
        e.preventDefault();
        e.stopPropagation();
        if(window.parent.__wrathDashClearFilters) window.parent.__wrathDashClearFilters();
        return false;
      }

      var selectedRemoveBtn = e.target.closest && e.target.closest('button[name="action"][value="remove_selected"]');
      if(selectedRemoveBtn){
        var viewEl = selectedRemoveBtn.closest('#dashboardView') || selectedRemoveBtn.closest('#ordersView');
        if(viewEl){
          var viewName = viewEl.id === 'ordersView' ? 'Orders' : 'Dashboard';
          if(runSilentBulkDelete(doc, viewEl, viewName)){
            e.preventDefault();
            e.stopPropagation();
            return false;
          }
        }
      }

      var dashBtn = e.target.closest && e.target.closest('#dashboardView .pager-label');
      if(dashBtn){ var f = dashBtn.getAttribute('for') || ''; var m = f.match(/dpg(\\d+)/); if(m){ e.preventDefault(); e.stopPropagation(); showView('Dashboard', false); showDashboardPage(m[1]); return false; } }
      var ordersBtn = e.target.closest && e.target.closest('#ordersView .orders-page-btn');
      if(ordersBtn){ var of = ordersBtn.getAttribute('for') || ''; var om = of.match(/odpg(\\d+)/); if(om){ e.preventDefault(); e.stopPropagation(); showView('Orders', false); showOrdersPage(om[1]); return false; } }
    }, true);

    doc.addEventListener('submit', function(e){
      const form = e.target;
      if(form && form.closest && form.closest('#dashboardView')){
        const active = doc.activeElement;
        if(active && active.closest && active.closest('#dashboardView .control-row') && !active.matches('button[name="action"][value="refresh"], button[name="action"][value="remove_selected"]')){
          e.preventDefault();
          e.stopPropagation();
          return false;
        }
      }
    }, true);

    doc.addEventListener('change', function(e){
      var modal = doc.getElementById('runSyncModal');
      if(!modal) return;
      var all = e.target.closest && e.target.closest('#siteSelectAll');
      if(all){
        modal.querySelectorAll('.site-choice').forEach(function(cb){ cb.checked = all.checked; });
      }
      if((e.target.closest && (e.target.closest('#siteSelectAll') || e.target.closest('#runSyncModal .site-choice')))){
        updateSitePicker(modal);
      }
    }, true);
    var view = intendedView(); showView(view, false); if(view === 'Orders') showOrdersPage(1); if(view === 'Dashboard') showDashboardPage(1);
  }
  function boot(){ bind(); setTimeout(function(){ var doc = parentDoc(); var view = intendedView(); showView(view, false); if(view === 'Orders') showOrdersPage(1); if(view === 'Dashboard') showDashboardPage(1); if(doc){ applyPersistedDeletes(doc); reflowAllPages(doc); updateAllCounts(doc); } updateSitePicker(parentDoc().getElementById('runSyncModal')); }, 250); }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
</script>
    """.replace("__SERVER_DELETED_TOKENS__", json.dumps(sorted(load_deleted_orders()))),
    height=0,
)

# V78 always-on search text keeper
components.html("""
<script>
(function(){
  const doc = window.parent.document;
  if(doc.__wrathSearchKeeperV78) return;
  doc.__wrathSearchKeeperV78 = true;

  function save(key, value){
    const v = String(value || '');
    try{
      window.parent.__wrathSearchCache = window.parent.__wrathSearchCache || {};
      window.parent.__wrathSearchCache[key] = v;
    }catch(e){}
    try{ window.parent.localStorage.setItem(key, v); }catch(e){}
    try{ window.parent.sessionStorage.setItem(key, v); }catch(e){}
  }

  function load(key){
    try{
      if(window.parent.__wrathSearchCache && window.parent.__wrathSearchCache[key] !== undefined){
        return String(window.parent.__wrathSearchCache[key] || '');
      }
    }catch(e){}
    try{
      const v = window.parent.localStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    try{
      const v = window.parent.sessionStorage.getItem(key);
      if(v !== null) return String(v || '');
    }catch(e){}
    return '';
  }

  function maybeRestore(selector, key, filterFnName){
    const el = doc.querySelector(selector);
    if(!el) return;
    const active = doc.activeElement === el;
    const saved = load(key);

    // Only restore when the input is not focused. This prevents flicker while typing.
    if(!active && saved && !el.value){
      el.value = saved;
      try{
        const fn = window.parent[filterFnName];
        if(typeof fn === 'function') fn(saved);
      }catch(e){}
    }
  }

  doc.addEventListener('input', function(e){
    const t = e.target;
    if(!t || !t.matches) return;
    if(t.matches('#dashSearchInput')) save('wrath_dashboard_search_value', t.value || '');
    if(t.matches('#ordersSearchInput')) save('wrath_orders_search_value', t.value || '');
  }, true);

  doc.addEventListener('blur', function(e){
    const t = e.target;
    if(!t || !t.matches) return;
    if(t.matches('#dashSearchInput')) save('wrath_dashboard_search_value', t.value || '');
    if(t.matches('#ordersSearchInput')) save('wrath_orders_search_value', t.value || '');
  }, true);

  setInterval(function(){
    maybeRestore('#dashSearchInput', 'wrath_dashboard_search_value', '__wrathDashFilter');
    maybeRestore('#ordersSearchInput', 'wrath_orders_search_value', '__wrathOrdersSearch');
  }, 350);
})();
</script>
""", height=0)



# ---------- Final stable no-refresh sidebar + universal top alignment ----------
components.html(r"""
<script>
(function(){

  function injectFinalCss(){
    const d = getDoc(); if(!d) return;
    let style = d.getElementById('wrath-v10-fixed-layout-css');
    const css = `
[data-testid="stAppViewContainer"] .block-container{padding:0!important;max-width:100%!important;}
#dashboardView,#ordersView,#insightsView,#accountsView,#trackingView,#settingsView{
  position:fixed!important;
  left:292px!important;
  right:18px!important;
  bottom:0!important;
  overflow-y:auto!important;
  overflow-x:hidden!important;
  z-index:10!important;
  padding:0 0 28px 0!important;
  margin:0!important;
  transform:none!important;
  pointer-events:auto!important;
}
#dashboardView,#ordersView,#trackingView{top:28px!important;}
#accountsView,#settingsView,#insightsView{top:52px!important;}
#dashboardView .shell,#ordersView .orders-shell,#trackingView .tracking-shell,#accountsView .accounts-shell,#settingsView .settings-shell,#insightsView .insights-shell{
  margin-top:0!important;
  margin-left:auto!important;
  margin-right:auto!important;
  transform:none!important;
  top:auto!important;
  min-height:auto!important;
}
#dashboardView .shell,#ordersView .orders-shell,#trackingView .tracking-shell,#insightsView .insights-shell{max-width:1668px!important;}
#accountsView .accounts-shell,#settingsView .settings-shell{padding-top:0!important;min-height:auto!important;}
#settingsView .settings-card{min-height:auto!important;}
.fixed-side{z-index:999999!important;pointer-events:auto!important;}
.fixed-side .nav-item,.fixed-side .nav-item *{pointer-events:auto!important;text-decoration:none!important;cursor:pointer!important;}
.insights-shell{max-width:1668px;border:1px solid #17314e;border-radius:14px;background:rgba(4,13,24,.55);padding:30px 38px;color:#f8fbff;}
.insights-shell h1{margin:0 0 12px;font-size:32px;font-weight:950;}
.insights-shell p{margin:0 0 18px;color:#9fb0c8;font-weight:700;}
.insights-card{border:1px solid #17314e;border-radius:14px;background:#071524;padding:22px;color:#a9bdd6;font-weight:800;}
#trackingView th:nth-child(9),#trackingView td:nth-child(9){width:17%!important;min-width:230px!important;text-align:center!important;}
#trackingView .tracking-actions{display:flex!important;align-items:center!important;justify-content:center!important;gap:16px!important;min-width:210px!important;padding:0 8px!important;}
#trackingView .tracking-action{width:34px!important;height:34px!important;min-width:34px!important;border-radius:12px!important;display:inline-flex!important;align-items:center!important;justify-content:center!important;text-decoration:none!important;font-size:15px!important;font-weight:950!important;line-height:1!important;box-shadow:inset 0 0 0 1px rgba(255,255,255,.045),0 6px 16px rgba(0,0,0,.18)!important;}
#trackingView .tracking-edit{background:rgba(0,111,217,.22)!important;border-color:#0b8fff!important;color:#38bdf8!important;}
#trackingView .tracking-refresh{background:rgba(0,152,112,.18)!important;border-color:#10b981!important;color:#38f2aa!important;}
#trackingView .tracking-open{background:rgba(64,86,114,.18)!important;border-color:#244260!important;color:#cbd5e1!important;}
#trackingView .tracking-trash{background:rgba(168,28,46,.18)!important;border-color:#e11d48!important;color:#ff4d66!important;}
#trackingView .tracking-action.disabled{opacity:.33!important;filter:saturate(.55)!important;pointer-events:none!important;}
#trackingView .tracking-tab.active{background:linear-gradient(90deg,#0b58d8,#126cff)!important;border-color:#1685ff!important;color:#fff!important;}
#trackingView .tracking-refresh-all{background:linear-gradient(135deg,#0b72ff,#126cff)!important;border-color:#1685ff!important;color:#fff!important;}
#trackingView .tracking-import{background:#07111d!important;border-color:#244260!important;color:#f8fbff!important;}
#trackingView .tracking-btn-icon{display:inline-flex!important;align-items:center!important;justify-content:center!important;margin-right:8px!important;vertical-align:middle!important;}
#trackingView .tracking-btn-icon svg{width:16px!important;height:16px!important;stroke:currentColor!important;}
@media(max-height:820px){#dashboardView,#ordersView,#trackingView{top:22px!important;}#accountsView,#settingsView,#insightsView{top:42px!important;}}
`;
    if(!style){
      style = d.createElement('style');
      style.id = 'wrath-v10-fixed-layout-css';
      d.head.appendChild(style);
    }
    style.textContent = css;
  }

  function ensureInsightsView(){
    const d = getDoc(); if(!d) return;
    if(d.getElementById('insightsView')) return;
    const el = d.createElement('div');
    el.id = 'insightsView';
    el.className = 'app-view';
    el.style.display = 'none';
    el.innerHTML = '<div class="insights-shell"><h1>Insights</h1><p>Insights dashboard placeholder.</p><div class="insights-card">Insights content can be added here later.</div></div>';
    d.body.appendChild(el);
  }
  function getDoc(){ try{return window.parent.document;}catch(e){return null;} }
  const IDS = ['dashboardView','ordersView','insightsView','accountsView','trackingView','settingsView'];
  const NAME_TO_ID = {dashboard:'dashboardView',orders:'ordersView',insights:'insightsView',accounts:'accountsView',tracking:'trackingView',settings:'settingsView'};
  const ID_TO_NAV = {dashboardView:'nav-dashboard',ordersView:'nav-orders',insightsView:'nav-insights',accountsView:'nav-accounts',trackingView:'nav-tracking',settingsView:'nav-settings'};

  function normalizeName(value){ return String(value || '').trim().toLowerCase().replace(/[^a-z]/g,''); }

  function idFromNav(nav){
    if(!nav) return '';
    const dataView = normalizeName(nav.getAttribute('data-view'));
    if(NAME_TO_ID[dataView]) return NAME_TO_ID[dataView];
    const txt = normalizeName(nav.textContent || '');
    for(const key in NAME_TO_ID){ if(txt.includes(key)) return NAME_TO_ID[key]; }
    return '';
  }

  function preferredInitialView(){
    try{
      const url = new URL(window.parent.location.href);
      const qv = normalizeName(url.searchParams.get('view'));
      if(NAME_TO_ID[qv]) return NAME_TO_ID[qv];
    }catch(e){}
    try{
      const saved = window.parent.sessionStorage.getItem('wrath_active_view');
      if(IDS.includes(saved)) return saved;
      const savedName = normalizeName(saved);
      if(NAME_TO_ID[savedName]) return NAME_TO_ID[savedName];
    }catch(e){}
    try{
      const h = normalizeName((window.parent.location.hash || '').replace('#','').replace('View',''));
      if(NAME_TO_ID[h]) return NAME_TO_ID[h];
    }catch(e){}
    return 'dashboardView';
  }

  function cleanUrl(id){
    try{
      const idToView = {dashboardView:'Dashboard',ordersView:'Orders',insightsView:'Insights',accountsView:'Accounts',trackingView:'Tracking',settingsView:'Settings'};
      const view = idToView[id] || 'Dashboard';
      window.parent.history.replaceState(null,'',window.parent.location.pathname + '?view=' + encodeURIComponent(view) + (id === 'trackingView' ? '&panel=live' : '') + '#' + id);
    }catch(e){}
  }

  function forceLayout(d){
    const bc = d.querySelector('.block-container');
    if(bc){
      bc.style.setProperty('padding','0','important');
      bc.style.setProperty('max-width','100%','important');
    }
    IDS.forEach(function(id){
      const el = d.getElementById(id);
      if(!el) return;
      el.style.setProperty('position','fixed','important');
      el.style.setProperty('left','292px','important');
      el.style.setProperty('right','18px','important');
      el.style.setProperty('bottom','0','important');
      el.style.setProperty('overflow-y','auto','important');
      el.style.setProperty('overflow-x','hidden','important');
      el.style.setProperty('z-index','1','important');
      el.style.setProperty('padding','0 0 28px 0','important');
      el.style.setProperty('margin','0','important');
      el.style.setProperty('transform','none','important');
      const top = (id === 'accountsView' || id === 'settingsView' || id === 'insightsView') ? '52px' : '28px';
      el.style.setProperty('top', top, 'important');
    });
    const shellMap = {dashboardView:'.shell',ordersView:'.orders-shell',trackingView:'.tracking-shell',accountsView:'.accounts-shell',settingsView:'.settings-shell',insightsView:'.insights-shell'};
    Object.keys(shellMap).forEach(function(id){
      const root = d.getElementById(id); if(!root) return;
      const shell = root.querySelector(shellMap[id]); if(!shell) return;
      shell.style.setProperty('margin-top','0','important');
      shell.style.setProperty('margin-left','auto','important');
      shell.style.setProperty('margin-right','auto','important');
      shell.style.setProperty('transform','none','important');
      shell.style.setProperty('top','auto','important');
      shell.style.setProperty('min-height','auto','important');
    });
    const side = d.querySelector('.fixed-side');
    if(side){
      side.style.setProperty('z-index','999999','important');
      side.style.setProperty('pointer-events','auto','important');
    }
  }

  function setActive(d, id){
    d.querySelectorAll('.fixed-side .nav-item').forEach(function(a){ a.classList.remove('active'); });
    const cls = ID_TO_NAV[id];
    const nav = cls ? d.querySelector('.fixed-side .' + cls) : null;
    if(nav) nav.classList.add('active');
  }

  function show(id, store){
    const d = getDoc(); if(!d) return;
    if(!IDS.includes(id)) id = 'dashboardView';
    forceLayout(d);
    IDS.forEach(function(v){
      const el = d.getElementById(v);
      if(el) el.style.setProperty('display', v === id ? 'block' : 'none', 'important');
    });
    setActive(d, id);
    try{ if(id === 'dashboardView' && window.parent.showDashboardPage) window.parent.showDashboardPage(1); }catch(e){}
    try{ if(id === 'ordersView' && window.parent.showOrdersPage) window.parent.showOrdersPage(1); }catch(e){}
    try{ if(id === 'dashboardView' && window.parent.__wrathDashFilter) window.parent.__wrathDashFilter(); }catch(e){}
    try{ if(store) window.parent.sessionStorage.setItem('wrath_active_view', id); }catch(e){}
    if(store) cleanUrl(id);
  }

  function bind(){
    const d = getDoc(); if(!d || d.__wrathV8NoRefreshNav) return;
    d.__wrathV8NoRefreshNav = true;

    d.querySelectorAll('.fixed-side .nav-item').forEach(function(nav){
      const id = idFromNav(nav);
      if(id) nav.setAttribute('data-view', id.replace('View',''));
      nav.setAttribute('href','#');
      nav.setAttribute('target','_self');
    });

    d.addEventListener('click', function(e){
      const nav = e.target.closest && e.target.closest('.fixed-side .nav-item');
      if(!nav) return;
      const id = idFromNav(nav);
      if(!id) return;
      e.preventDefault();
      e.stopPropagation();
      if(e.stopImmediatePropagation) e.stopImmediatePropagation();
      show(id, true);
      return false;
    }, true);

    window.parent.__wrathShowViewV8 = function(name){
      const key = normalizeName(name).replace('view','');
      show(NAME_TO_ID[key] || name, true);
    };
  }

  function boot(){
    const d = getDoc(); if(!d) return;
    injectFinalCss();
    ensureInsightsView();
    bind();
    const id = preferredInitialView();
    show(id, false);
    setTimeout(function(){ show(preferredInitialView(), false); }, 150);
    setTimeout(function(){ show(preferredInitialView(), false); }, 600);
    setInterval(function(){ const d=getDoc(); if(d){ injectFinalCss(); forceLayout(d); } }, 1200);
  }

  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
</script>
""", height=0)



st.markdown(r"""
<style>
/* v37: make Dashboard date/time box tighter */
#dashboardView .datebox{
  width:300px!important;
  min-width:300px!important;
  max-width:300px!important;
  flex:0 0 300px!important;
  justify-content:flex-start!important;
  gap:10px!important;
  padding:0 14px!important;
}
#dashboardView .datebox .cal{
  flex:0 0 auto!important;
  margin-right:6px!important;
}
#dashboardView .datebox .date-text{
  flex:0 0 auto!important;
  margin-right:8px!important;
  white-space:nowrap!important;
}
#dashboardView .datebox .time-text{
  flex:0 0 auto!important;
  margin-left:0!important;
  white-space:nowrap!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v38: shorten Dashboard date/time box proportions */
#dashboardView .datebox{
  width:255px!important;
  min-width:255px!important;
  max-width:255px!important;
  flex:0 0 255px!important;
  padding:0 12px!important;
  gap:8px!important;
}
#dashboardView .datebox .cal{
  margin-right:4px!important;
}
#dashboardView .datebox .date-text{
  margin-right:6px!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v39: balance date/time box right side like the left side */
#dashboardView .datebox{
  width:235px!important;
  min-width:235px!important;
  max-width:235px!important;
  flex:0 0 235px!important;
  padding-left:12px!important;
  padding-right:12px!important;
  gap:7px!important;
}
#dashboardView .datebox .cal{
  margin-right:3px!important;
}
#dashboardView .datebox .date-text{
  margin-right:5px!important;
}
#dashboardView .datebox .time-text{
  margin-right:0!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v40: tighten the Dashboard date/time box right side more */
#dashboardView .datebox{
  width:215px!important;
  min-width:215px!important;
  max-width:215px!important;
  flex:0 0 215px!important;
  padding-left:12px!important;
  padding-right:9px!important;
  gap:6px!important;
}
#dashboardView .datebox .cal{
  margin-right:3px!important;
}
#dashboardView .datebox .date-text{
  margin-right:4px!important;
}
#dashboardView .datebox .time-text{
  margin-right:0!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v41: final date/time box balance to match bell box spacing */
#dashboardView .datebox{
  width:198px!important;
  min-width:198px!important;
  max-width:198px!important;
  flex:0 0 198px!important;
  padding-left:11px!important;
  padding-right:7px!important;
  gap:5px!important;
}
#dashboardView .datebox .cal{
  margin-right:2px!important;
}
#dashboardView .datebox .date-text{
  margin-right:3px!important;
}
#dashboardView .datebox .time-text{
  margin-right:0!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* v43: Dashboard safe after silent tracking updates */
#dashboardView .orders-table td:nth-child(5),
#dashboardView .orders-table td:nth-child(6),
#dashboardView .orders-table td:nth-child(7),
#dashboardView .orders-table td:nth-child(8){
  overflow:hidden!important;
  white-space:nowrap!important;
}
#dashboardView .orders-table td:nth-child(7) .status{
  max-width:135px!important;
  display:inline-flex!important;
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* v44: Tracking tab green row refresh button spins like Orders */
#trackingView .tracking-refresh.tracking-busy{
  font-size:0!important;
  opacity:.82!important;
  filter:saturate(.8)!important;
  pointer-events:none!important;
}
#trackingView .tracking-refresh.tracking-busy::after{
  content:"";
  width:12px!important;
  height:12px!important;
  border:2px solid currentColor!important;
  border-right-color:transparent!important;
  border-radius:999px!important;
  animation:wrathTrackingRowSpin .72s linear infinite!important;
}
#trackingView .tracking-refresh-all.tracking-busy{
  pointer-events:none!important;
  opacity:.82!important;
}
@keyframes wrathTrackingRowSpin{
  to{transform:rotate(360deg)}
}
</style>
""", unsafe_allow_html=True)



components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function bindTrackingRefreshSpin(){
    if(doc.__wrathTrackingRefreshSpinV44) return;
    doc.__wrathTrackingRefreshSpinV44 = true;

    doc.addEventListener('click', function(e){
      const btn = e.target.closest && e.target.closest('#trackingView .tracking-refresh[data-silent-tracking="1"], #trackingView .tracking-refresh-all[data-silent-tracking="1"]');
      if(!btn) return;

      try{
        const frame = doc.getElementById('trackingSilentFrame');
        if(frame){
          if(btn.tagName === 'A') btn.setAttribute('target', 'trackingSilentFrame');
          if(btn.tagName === 'BUTTON') btn.setAttribute('formtarget', 'trackingSilentFrame');
        }
      }catch(err){}

      btn.classList.add('tracking-busy');

      if(btn.classList.contains('tracking-refresh-all') && btn.tagName === 'BUTTON'){
        const defaultLabel = '↻ Update All Tracking';
        btn.dataset.labelDefault = btn.dataset.labelDefault || defaultLabel;
        btn.dataset.oldText = btn.dataset.oldText || btn.dataset.labelDefault || btn.textContent || defaultLabel;
        btn.textContent = 'Updating...';
      }

      setTimeout(function(){
        try{
          btn.classList.remove('tracking-busy');
          if(btn.classList.contains('tracking-refresh-all')){
            btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || '↻ Update All Tracking';
          }
        }catch(err){}
      }, 4200);
    }, true);
  }

  bindTrackingRefreshSpin();
  setTimeout(bindTrackingRefreshSpin, 250);
  setTimeout(bindTrackingRefreshSpin, 900);
})();
</script>
""", height=0)




st.markdown(r"""
<style>
/* v45: Orders Import Order button + popup */
#ordersView .orders-import{
  height:42px!important;
  min-width:132px!important;
  border:1px solid #244260!important;
  border-radius:10px!important;
  background:#071524!important;
  color:#f8fbff!important;
  font-weight:900!important;
  padding:0 16px!important;
  font-size:13px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  text-decoration:none!important;
  white-space:nowrap!important;
}
#ordersView .orders-import:hover{
  border-color:#1685ff!important;
  background:#0a1c31!important;
  filter:brightness(1.12)!important;
}
#ordersView .import-order-modal{
  width:520px!important;
  max-width:calc(100vw - 36px)!important;
}
#ordersView .track-textarea{
  min-height:86px!important;
  resize:vertical!important;
  padding-top:12px!important;
  line-height:1.35!important;
  font-family:inherit!important;
}
#ordersView .import-order-save{
  margin-top:12px!important;
}
#ordersView .import-order-backdrop:target{
  display:flex!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v46: light-blue Import Order buttons + smaller popup */
#ordersView .orders-import,
#trackingView .tracking-import{
  height:42px!important;
  min-width:132px!important;
  border:1px solid #38bdf8!important;
  border-radius:10px!important;
  background:rgba(14,165,233,.16)!important;
  color:#7dd3fc!important;
  font-weight:950!important;
  padding:0 16px!important;
  font-size:13px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  text-decoration:none!important;
  white-space:nowrap!important;
  box-shadow:0 8px 20px rgba(14,165,233,.10)!important;
}
#ordersView .orders-import:hover,
#trackingView .tracking-import:hover{
  background:rgba(14,165,233,.26)!important;
  border-color:#7dd3fc!important;
  color:#e0f7ff!important;
  filter:brightness(1.08)!important;
}
#ordersView .import-order-modal,
#trackingView .import-order-modal{
  width:430px!important;
  max-width:calc(100vw - 44px)!important;
  padding:22px 24px!important;
  border-radius:18px!important;
  background:#171e2a!important;
}
#ordersView .import-order-modal .track-modal-head,
#trackingView .import-order-modal .track-modal-head{
  margin-bottom:14px!important;
}
#ordersView .import-order-modal h2,
#trackingView .import-order-modal h2{
  font-size:24px!important;
  margin:0!important;
}
#ordersView .import-order-modal .track-label,
#trackingView .import-order-modal .track-label{
  margin-top:12px!important;
  margin-bottom:6px!important;
  font-size:13px!important;
}
#ordersView .import-order-modal .track-input,
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-input,
#trackingView .import-order-modal .track-select{
  height:46px!important;
  border-radius:11px!important;
  font-size:14px!important;
  padding:0 14px!important;
}
#ordersView .import-order-modal .import-address-input,
#trackingView .import-order-modal .import-address-input{
  height:58px!important;
  min-height:58px!important;
  max-height:82px!important;
  padding-top:10px!important;
  resize:vertical!important;
}
#ordersView .import-order-save,
#trackingView .import-order-save{
  height:48px!important;
  margin-top:14px!important;
  border-radius:12px!important;
  background:linear-gradient(135deg,#0ea5e9,#38bdf8)!important;
  color:#03111f!important;
  font-weight:950!important;
}
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  display:flex!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v47: Run Sync caret alignment + Import Order modal positioning/text color */

/* Run Sync: fix the Select retailers dropdown arrow/caret position */
#runSyncModal .site-dropdown summary{
  grid-template-columns:minmax(0,1fr) auto 22px!important;
  column-gap:10px!important;
  padding-right:12px!important;
}
#runSyncModal .site-summary-muted{
  margin-right:0!important;
}
#runSyncModal .site-dropdown-caret{
  width:22px!important;
  height:22px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  line-height:1!important;
  transform:translate(-2px,-1px)!important;
  margin:0!important;
  color:#d8e8ff!important;
}

/* Import Order popup: shift left like Run Sync and make it cleaner */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  display:flex!important;
  align-items:flex-start!important;
  justify-content:center!important;
  padding-left:0!important;
  padding-right:140px!important;
  padding-top:92px!important;
}
#ordersView .import-order-modal,
#trackingView .import-order-modal{
  width:420px!important;
  max-width:420px!important;
  padding:22px 24px!important;
  border-radius:18px!important;
  background:#171e2a!important;
}

/* Import Order title stays white, all other popup wording goes light blue */
#ordersView .import-order-modal .track-modal-head h2,
#trackingView .import-order-modal .track-modal-head h2{
  color:#ffffff!important;
}
#ordersView .import-order-modal .track-label,
#trackingView .import-order-modal .track-label{
  color:#7dd3fc!important;
  font-weight:900!important;
}
#ordersView .import-order-modal .track-input,
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-input,
#trackingView .import-order-modal .track-select{
  color:#dff6ff!important;
  caret-color:#7dd3fc!important;
}
#ordersView .import-order-modal .track-input::placeholder,
#trackingView .import-order-modal .track-input::placeholder,
#ordersView .import-order-modal textarea::placeholder,
#trackingView .import-order-modal textarea::placeholder{
  color:#8ecff3!important;
  opacity:.72!important;
}
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select{
  color:#7dd3fc!important;
}
#ordersView .import-order-modal .track-close,
#trackingView .import-order-modal .track-close{
  color:#93c5fd!important;
}
#ordersView .import-order-modal .import-address-input,
#trackingView .import-order-modal .import-address-input{
  height:54px!important;
  min-height:54px!important;
  max-height:76px!important;
}
#ordersView .import-order-save,
#trackingView .import-order-save{
  color:#052033!important;
}

@media(max-width:980px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-right:0!important;
    padding-left:0!important;
    padding-top:70px!important;
  }
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v49: Import Order placeholder text examples + original muted placeholder color */
#ordersView .import-order-modal .track-input::placeholder,
#trackingView .import-order-modal .track-input::placeholder,
#ordersView .import-order-modal textarea::placeholder,
#trackingView .import-order-modal textarea::placeholder{
  color:#8b8f99!important;
  opacity:.72!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v52: move Import Order popup half inch right */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  padding-right:70px!important;
}
@media(max-width:980px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-right:0!important;
  }
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v53: move Import Order popup a little more right */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  padding-right:20px!important;
}
@media(max-width:980px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-right:0!important;
  }
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v54: nudge Import Order popup right a little more */
#ordersView .import-order-modal,
#trackingView .import-order-modal{
  transform:translateX(28px)!important;
}
@media(max-width:980px){
  #ordersView .import-order-modal,
  #trackingView .import-order-modal{
    transform:none!important;
  }
}
</style>
""", unsafe_allow_html=True)





components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function injectStyle(){
    if(doc.getElementById('wrathSilentImportStyleV57')) return;
    const style = doc.createElement('style');
    style.id = 'wrathSilentImportStyleV57';
    style.textContent = `
      /* v57: silent import order save without visible code */
      .wrath-import-toast{
        position:fixed!important;
        top:22px!important;
        left:50%!important;
        transform:translateX(-50%)!important;
        z-index:2147483647!important;
        background:rgba(5,46,22,.96)!important;
        border:1px solid rgba(34,197,94,.45)!important;
        color:#86efac!important;
        padding:10px 16px!important;
        border-radius:12px!important;
        font-weight:900!important;
        box-shadow:0 14px 36px rgba(0,0,0,.35)!important;
      }
      .import-order-save.import-saving{
        pointer-events:none!important;
        opacity:.78!important;
      }
      .import-order-save.import-saving::after{
        content:"";
        width:12px!important;
        height:12px!important;
        border:2px solid currentColor!important;
        border-right-color:transparent!important;
        border-radius:999px!important;
        margin-left:8px!important;
        display:inline-block!important;
        animation:wrathImportSpin .7s linear infinite!important;
      }
      @keyframes wrathImportSpin{to{transform:rotate(360deg)}}
    `;
    doc.head.appendChild(style);
  }

  function ensureFrame(){
    let f = doc.getElementById('importSilentFrame');
    if(!f){
      f = doc.createElement('iframe');
      f.id = 'importSilentFrame';
      f.name = 'importSilentFrame';
      f.style.cssText = 'display:none;width:0;height:0;border:0;position:absolute;left:-9999px;';
      doc.body.appendChild(f);
    }
    return f;
  }

  function toast(msg){
    try{
      doc.querySelectorAll('.wrath-import-toast').forEach(x => x.remove());
      const div = doc.createElement('div');
      div.className = 'wrath-import-toast';
      div.textContent = msg || 'Imported order added';
      doc.body.appendChild(div);
      setTimeout(() => div.remove(), 2200);
    }catch(e){}
  }

  function bind(){
    injectStyle();
    ensureFrame();

    if(doc.__wrathSilentImportV57) return;
    doc.__wrathSilentImportV57 = true;

    doc.addEventListener('submit', function(e){
      const form = e.target && e.target.matches && e.target.matches('form[data-import-silent-form="1"]') ? e.target : null;
      if(!form) return;
      ensureFrame();
      form.setAttribute('target','importSilentFrame');
      const btn = form.querySelector('.import-order-save');
      if(btn) btn.classList.add('import-saving');
    }, true);

    win.addEventListener('message', function(e){
      const data = e.data || {};
      if(!data || data.type !== 'wrath_import_order_done') return;

      const closeHash = (String(data.sourceView || 'Orders') === 'Tracking') ? '#trackingView' : '#ordersView';
      try{
        if(win.history && win.location){
          win.history.replaceState(null, '', win.location.pathname + win.location.search + closeHash);
        }
      }catch(e){}
      doc.querySelectorAll('.import-order-backdrop').forEach(function(m){
        m.style.removeProperty('display');
        m.style.removeProperty('pointer-events');
      });
      doc.querySelectorAll('form[data-import-silent-form="1"]').forEach(function(form){
        try{ form.reset(); }catch(err){}
        const btn = form.querySelector('.import-order-save');
        if(btn) btn.classList.remove('import-saving');
      });
      toast(data.message || 'Imported order added');
    });
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)





st.markdown(r"""
<style>
/* v58: fix Edit Tracking modal inputs not accepting typing */
.track-modal-backdrop:target{
  z-index:2147483000!important;
  pointer-events:auto!important;
  display:flex!important;
}
.track-modal-backdrop:target .track-modal{
  position:relative!important;
  z-index:2147483001!important;
  pointer-events:auto!important;
}
.track-modal-backdrop:target .track-modal *,
.track-modal-backdrop:target input,
.track-modal-backdrop:target select,
.track-modal-backdrop:target textarea,
.track-modal-backdrop:target button,
.track-modal-backdrop:target a{
  pointer-events:auto!important;
}
.track-modal-backdrop:target input,
.track-modal-backdrop:target textarea{
  user-select:text!important;
  -webkit-user-select:text!important;
  cursor:text!important;
}
.track-modal-backdrop:target select,
.track-modal-backdrop:target button,
.track-modal-backdrop:target a{
  cursor:pointer!important;
}
#ordersView .track-modal-backdrop:target,
#trackingView .track-modal-backdrop:target{
  position:fixed!important;
  inset:0!important;
}
body:has(#ordersView .track-modal-backdrop:target) #ordersView,
body:has(#trackingView .track-modal-backdrop:target) #trackingView{
  overflow:visible!important;
}
</style>
""", unsafe_allow_html=True)




components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function injectStyle(){
    if(doc.getElementById('wrathEditModalTypingStyleV59')) return;
    const style = doc.createElement('style');
    style.id = 'wrathEditModalTypingStyleV59';
    style.textContent = `
      /* v59: make edit tracking modal real top-layer and typeable */
      body > .track-modal-backdrop{
        position:fixed!important;
        inset:0!important;
        z-index:2147483200!important;
        pointer-events:auto!important;
      }
      body > .track-modal-backdrop:target{
        display:flex!important;
      }
      body > .track-modal-backdrop .track-modal{
        position:relative!important;
        z-index:2147483201!important;
        pointer-events:auto!important;
      }
      body > .track-modal-backdrop input,
      body > .track-modal-backdrop textarea,
      body > .track-modal-backdrop select,
      body > .track-modal-backdrop button,
      body > .track-modal-backdrop a{
        pointer-events:auto!important;
      }
      body > .track-modal-backdrop input,
      body > .track-modal-backdrop textarea{
        user-select:text!important;
        -webkit-user-select:text!important;
        cursor:text!important;
        -webkit-user-modify:read-write-plaintext-only!important;
      }
    `;
    doc.head.appendChild(style);
  }

  function moveModalToBody(modal){
    if(!modal) return modal;
    try{
      modal.style.removeProperty('display');
      modal.style.removeProperty('pointer-events');
    }catch(e){}
    if(modal.dataset.wrathMovedV59 === '1') return modal;
    try{
      modal.dataset.wrathMovedV59 = '1';
      doc.body.appendChild(modal);
    }catch(e){}
    return modal;
  }

  function modalFromHash(){
    const hash = win.location.hash || '';
    if(!hash || hash.length < 2) return null;
    try{
      const modal = doc.getElementById(decodeURIComponent(hash.slice(1)));
      if(modal && modal.classList && modal.classList.contains('track-modal-backdrop')){
        return moveModalToBody(modal);
      }
    }catch(e){}
    return null;
  }

  function focusModalInput(){
    const modal = modalFromHash();
    if(!modal) return;
    const input = modal.querySelector('input.track-input[name="tracking_number"], input.track-input:not([type="hidden"]), textarea.track-input');
    if(input){
      setTimeout(function(){
        try{
          input.focus({preventScroll:true});
          if(input.setSelectionRange){
            const len = String(input.value || '').length;
            input.setSelectionRange(len, len);
          }
        }catch(e){}
      }, 40);
    }
  }

  function bind(){
    injectStyle();

    if(!doc.__wrathEditModalTypingV59){
      doc.__wrathEditModalTypingV59 = true;

      // Move the modal outside Streamlit containers when a pencil opens it.
      doc.addEventListener('click', function(e){
        const editBtn = e.target.closest && e.target.closest('.order-edit, .tracking-edit');
        if(editBtn){
          setTimeout(function(){
            const href = editBtn.getAttribute('href') || '';
            if(href.startsWith('#')){
              const modal = doc.getElementById(href.slice(1));
              if(modal) moveModalToBody(modal);
            }
            focusModalInput();
          }, 40);
          setTimeout(focusModalInput, 160);
        }
      }, true);

      win.addEventListener('hashchange', function(){
        setTimeout(focusModalInput, 30);
        setTimeout(focusModalInput, 140);
      });

      // Keep typing/clicking inside the modal from being stolen by old page-level handlers.
      ['keydown','keyup','keypress','input','beforeinput','compositionstart','compositionupdate','compositionend','paste','mousedown','mouseup','click'].forEach(function(type){
        doc.addEventListener(type, function(e){
          if(e.target && e.target.closest && e.target.closest('.track-modal-backdrop:target .track-modal')){
            e.stopPropagation();
            // Do NOT preventDefault; typing must continue normally.
          }
        }, true);
      });
    }

    setTimeout(focusModalInput, 80);
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)




components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function bind(){
    if(doc.__wrathEditTrackingNoRefreshV60) return;
    doc.__wrathEditTrackingNoRefreshV60 = true;

    doc.addEventListener('submit', function(e){
      const form = e.target && e.target.matches && e.target.matches('form[data-edit-silent-form="1"]') ? e.target : null;
      if(!form) return;

      let frame = doc.getElementById('trackingSilentFrame');
      if(!frame){
        frame = doc.createElement('iframe');
        frame.name = 'trackingSilentFrame';
        frame.id = 'trackingSilentFrame';
        frame.style.cssText = 'display:none;width:0;height:0;border:0;position:absolute;left:-9999px;';
        doc.body.appendChild(frame);
      }

      form.setAttribute('target','trackingSilentFrame');

      const btn = form.querySelector('.track-save');
      if(btn){
        btn.dataset.oldText = btn.textContent || 'Save Tracking';
        btn.textContent = 'Saving...';
        btn.style.opacity = '.78';
        btn.style.pointerEvents = 'none';
      }

      setTimeout(function(){
        try{
          if(btn){
            btn.textContent = btn.dataset.oldText || '✎ Save Tracking';
            btn.style.opacity = '';
            btn.style.pointerEvents = '';
          }
        }catch(err){}
      }, 5000);
    }, true);
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)




st.markdown(r"""
<style>
/* v61: keep Orders + Package Tracking import popup identical, and reopen modals after silent saves */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  display:flex!important;
  align-items:flex-start!important;
  justify-content:center!important;
  padding-top:92px!important;
  padding-right:20px!important;
  padding-left:0!important;
  position:fixed!important;
  inset:0!important;
  z-index:2147483000!important;
}
#ordersView .import-order-modal,
#trackingView .import-order-modal{
  width:420px!important;
  max-width:420px!important;
  transform:translateX(28px)!important;
}
#ordersView .track-modal-backdrop:target,
#trackingView .track-modal-backdrop:target,
body > .track-modal-backdrop:target{
  display:flex!important;
  pointer-events:auto!important;
}
#ordersView .track-modal-backdrop,
#trackingView .track-modal-backdrop,
body > .track-modal-backdrop{
  pointer-events:auto!important;
}
@media(max-width:980px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-right:0!important;
  }
  #ordersView .import-order-modal,
  #trackingView .import-order-modal{
    transform:none!important;
    max-width:calc(100vw - 44px)!important;
  }
}
</style>
""", unsafe_allow_html=True)




components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function cleanModalStyles(){
    try{
      doc.querySelectorAll('.track-modal-backdrop,.import-order-backdrop').forEach(function(m){
        m.style.removeProperty('display');
        m.style.removeProperty('pointer-events');
      });
    }catch(e){}
  }

  if(!doc.__wrathModalReopenFixV61){
    doc.__wrathModalReopenFixV61 = true;
    doc.addEventListener('click', function(e){
      const a = e.target && e.target.closest ? e.target.closest('a[href^="#"]') : null;
      if(!a) return;
      const href = a.getAttribute('href') || '';
      if(href.indexOf('edit-') >= 0 || href.indexOf('tracking-edit-') >= 0 || href.indexOf('import-modal') >= 0){
        cleanModalStyles();
      }
    }, true);
    win.addEventListener('hashchange', cleanModalStyles);
  }

  cleanModalStyles();
})();
</script>
""", height=0)




components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function injectStyle(){
    if(doc.getElementById('wrathEditSaveFetchStyleV62')) return;
    const style = doc.createElement('style');
    style.id = 'wrathEditSaveFetchStyleV62';
    style.textContent = `
      .track-save.wrath-saving{
        opacity:.82!important;
        pointer-events:none!important;
      }
      .track-save.wrath-saving::after{
        content:"";
        width:14px;
        height:14px;
        border:2px solid currentColor;
        border-right-color:transparent;
        border-radius:999px;
        margin-left:10px;
        display:inline-block;
        vertical-align:-2px;
        animation:wrathEditSpin .7s linear infinite;
      }
      @keyframes wrathEditSpin{to{transform:rotate(360deg)}}
      .wrath-edit-toast{
        position:fixed!important;
        top:18px!important;
        right:18px!important;
        z-index:2147483647!important;
        max-width:420px!important;
        padding:12px 15px!important;
        border-radius:12px!important;
        font-weight:900!important;
        font-family:Inter,system-ui,sans-serif!important;
        color:#bbf7d0!important;
        background:#052e1a!important;
        border:1px solid #22c55e!important;
        box-shadow:0 16px 40px rgba(0,0,0,.35)!important;
      }
    `;
    doc.head.appendChild(style);
  }

  function escHtml(s){
    return String(s || '').replace(/[&<>"']/g, function(c){
      return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]);
    });
  }

  function cssEscape(value){
    try{
      if(win.CSS && win.CSS.escape) return win.CSS.escape(String(value || ''));
    }catch(e){}
    return String(value || '').replace(/\\/g,'\\\\').replace(/"/g,'\\"');
  }

  function maskTracking(num){
    num = String(num || '').trim();
    if(!num) return '—';
    if(num.length <= 14) return num;
    return num.slice(0,4) + ' ' + num.slice(4,8) + ' ' + num.slice(8,12) + '…';
  }

  function carrierBadge(carrier, tracking){
    const c = tracking ? (carrier || 'Other') : 'None';
    const cls = String(c).toLowerCase().replace(/\s+/g,'-');
    return '<span class="orders-carrier oc-' + escHtml(cls) + '">' + escHtml(c) + '</span>';
  }

  function shippedBadge(){
    return '<span class="orders-status os-shipped">📬 Shipped</span>';
  }

  function copyButton(full){
    if(!full) return '';
    const safe = escHtml(full);
    return '<button type="button" class="copybtn" title="Copy tracking number" data-copy-tracking="' + safe + '">⧉</button>';
  }

  function toast(msg){
    try{
      doc.querySelectorAll('.wrath-edit-toast').forEach(x => x.remove());
      const div = doc.createElement('div');
      div.className = 'wrath-edit-toast';
      div.textContent = msg || 'Tracking saved';
      doc.body.appendChild(div);
      setTimeout(() => div.remove(), 2400);
    }catch(e){}
  }

  function closeModal(view){
    try{
      const closeHash = String(view || 'Orders') === 'Tracking' ? '#trackingView' : '#ordersView';
      if(win.history && win.location){
        win.history.replaceState(null, '', win.location.pathname + win.location.search + closeHash);
      }
      doc.querySelectorAll('.track-modal-backdrop').forEach(function(m){
        m.style.removeProperty('display');
        m.style.removeProperty('pointer-events');
      });
    }catch(e){}
  }

  function patchVisibleRow(form){
    try{
      const fd = new FormData(form);
      const key = (fd.get('edit_key') || '').toString();
      const tracking = (fd.get('tracking_number') || '').toString().trim().replace(/\s+/g,'');
      const carrierRaw = (fd.get('tracking_carrier') || '').toString().trim();
      const carrier = detectCarrierClient(tracking, carrierRaw);
      if(!key) return;

      const rows = doc.querySelectorAll('tr[data-order-key="' + cssEscape(key) + '"]');
      rows.forEach(function(row){
        const cells = row.querySelectorAll('td');
        const isTracking = !!row.closest('#trackingView');
        const isOrders = !!row.closest('#ordersView');
        const isDashboard = !!row.closest('#dashboardView');

        if(isDashboard){
          if(cells[6]) cells[6].innerHTML = tracking ? shippedBadge() : confirmedBadge();
          return;
        }

        let trackingCell=null, carrierCell=null, statusCell=null, locationCell=null, etaCell=null, actionsCell=null;
        if(isTracking){
          trackingCell=cells[2]; carrierCell=cells[3]; statusCell=cells[4]; locationCell=cells[6]; etaCell=cells[7]; actionsCell=cells[8];
        }else if(isOrders){
          trackingCell=cells[3]; carrierCell=cells[4]; statusCell=cells[5]; locationCell=cells[6]; etaCell=cells[7]; actionsCell=cells[8];
        }else{
          return;
        }

        if(trackingCell){
          if(isOrders){
            trackingCell.innerHTML = '<span class="orders-track">' + escHtml(maskTracking(tracking)) + copyButton(tracking) + '</span>';
          }else{
            trackingCell.innerHTML = '<span class="tracking-number">' + escHtml(maskTracking(tracking)) + '</span>';
          }
        }
        if(carrierCell) carrierCell.innerHTML = carrierBadge(carrier, tracking);
        if(statusCell) statusCell.innerHTML = tracking ? shippedBadge() : confirmedBadge();
        if(locationCell && !tracking) locationCell.textContent = '—';
        if(etaCell && !tracking) etaCell.textContent = '—';

        if(actionsCell && !tracking){
          const edit = actionsCell.querySelector('.order-edit,.tracking-edit');
          const trash = actionsCell.querySelector('.order-trash,.tracking-trash');
          if(isTracking){
            actionsCell.innerHTML =
              '<div class="tracking-actions">' +
              (edit ? edit.outerHTML : '') +
              '<span class="tracking-action tracking-refresh disabled">↻</span>' +
              '<span class="tracking-action tracking-open disabled">↗</span>' +
              (trash ? trash.outerHTML : '') +
              '</div>';
          }else{
            actionsCell.innerHTML =
              '<div class="order-row-actions">' +
              (edit ? edit.outerHTML : '') +
              '<span class="order-refresh disabled">↻</span>' +
              '<span class="order-open disabled">↗</span>' +
              (trash ? trash.outerHTML : '') +
              '</div>';
          }
        }

        row.setAttribute('data-status', tracking ? 'shipped' : 'confirmed');
        const oldSearch = row.getAttribute('data-search') || '';
        row.setAttribute('data-search', (oldSearch + ' ' + tracking + ' ' + carrier).toLowerCase());

        // Tracking tab is only for orders with tracking numbers, so remove it visually when tracking is cleared.
        if(isTracking && !tracking){
          row.style.display = 'none';
        }
      });
    }catch(e){}
  }

  function silentSave(form){
    injectStyle();
    const btn = form.querySelector('.track-save');
    const oldText = btn ? (btn.dataset.oldText || btn.textContent || '✎ Save Tracking') : '';
    if(btn){
      btn.dataset.oldText = oldText;
      btn.textContent = 'Saving...';
      btn.classList.add('wrath-saving');
      btn.style.opacity = '.82';
      btn.style.pointerEvents = 'none';
    }

    const fd = new FormData(form);
    fd.set('silent_tracking','1');
    fd.set('action','save_tracking');

    const view = (fd.get('view') || 'Orders').toString();
    const tracking = (fd.get('tracking_number') || '').toString().trim().replace(/\s+/g,'');

    const url = new URL(win.location.href);
    url.search = new URLSearchParams(fd).toString();
    url.hash = '';

    let done = false;
    function finish(ok){
      if(done) return;
      done = true;

      patchVisibleRow(form);
      closeModal(view);
      toast(ok ? (tracking ? 'Tracking saved' : 'Tracking removed') : 'Saved. Refresh if the row did not update.');

      if(btn){
        btn.classList.remove('wrath-saving');
        btn.textContent = btn.dataset.oldText || oldText || '✎ Save Tracking';
        btn.style.opacity = '';
        btn.style.pointerEvents = '';
      }
    }

    const controller = (win.AbortController ? new win.AbortController() : null);
    const timeoutId = setTimeout(function(){
      try{ if(controller) controller.abort(); }catch(e){}
      // Streamlit sometimes keeps the fetch open even after the order is saved.
      // Do not leave the modal stuck on Saving.
      finish(true);
    }, 1300);

    try{
      fetch(url.toString(), {
        method:'GET',
        credentials:'same-origin',
        cache:'no-store',
        headers:{'X-Wrath-Silent':'1'},
        signal: controller ? controller.signal : undefined
      }).then(function(res){
        clearTimeout(timeoutId);
        finish(!!res.ok);
      }).catch(function(){
        clearTimeout(timeoutId);
        finish(true);
      });
    }catch(err){
      clearTimeout(timeoutId);
      finish(true);
    }
  }

  function bind(){
    injectStyle();
    if(doc.__wrathEditSaveFetchV62) return;
    doc.__wrathEditSaveFetchV62 = true;

    // Copy buttons generated after a silent save.
    doc.addEventListener('click', function(e){
      const b = e.target && e.target.closest ? e.target.closest('[data-copy-tracking]') : null;
      if(!b) return;
      const value = b.getAttribute('data-copy-tracking') || '';
      try{ win.navigator.clipboard.writeText(value); }catch(err){}
      b.textContent = '✓';
      setTimeout(() => b.textContent = '⧉', 900);
    }, true);

    // Fully stop normal form navigation. Save by fetch instead.
    doc.addEventListener('submit', function(e){
      const form = e.target && e.target.matches && e.target.matches('form[data-edit-silent-form="1"]') ? e.target : null;
      if(!form) return;
      e.preventDefault();
      e.stopPropagation();
      if(e.stopImmediatePropagation) e.stopImmediatePropagation();
      silentSave(form);
      return false;
    }, true);
  }

  bind();
  setTimeout(bind,250);
  setTimeout(bind,900);
})();
</script>
""", height=0)




st.markdown(r"""
<style>
/* v63: same Import Order popup on Orders + Package Tracking, restored position */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  position:fixed!important;
  inset:0!important;
  display:flex!important;
  align-items:flex-start!important;
  justify-content:center!important;
  padding-top:58px!important;
  padding-left:0!important;
  padding-right:0!important;
  z-index:2147483200!important;
  background:rgba(0,0,0,.68)!important;
  pointer-events:auto!important;
}

#ordersView .import-order-modal,
#trackingView .import-order-modal{
  width:540px!important;
  max-width:540px!important;
  border-radius:20px!important;
  padding:34px 34px 28px!important;
  background:#1f2430!important;
  border:1px solid rgba(148,163,184,.32)!important;
  box-shadow:0 24px 70px rgba(0,0,0,.55)!important;
  transform:translateX(34px)!important;
  color:#f8fbff!important;
}

#ordersView .import-order-modal .track-modal-head,
#trackingView .import-order-modal .track-modal-head{
  margin-bottom:26px!important;
}

#ordersView .import-order-modal .track-modal-head h2,
#trackingView .import-order-modal .track-modal-head h2{
  color:#fff!important;
  font-size:28px!important;
  line-height:1.05!important;
  font-weight:950!important;
  margin:0!important;
}

#ordersView .import-order-modal .track-close,
#trackingView .import-order-modal .track-close{
  color:#9bd7ff!important;
  font-size:34px!important;
  line-height:1!important;
  top:26px!important;
  right:28px!important;
  opacity:1!important;
}

#ordersView .import-order-modal .track-label,
#trackingView .import-order-modal .track-label{
  display:block!important;
  color:#7dd3fc!important;
  font-size:14px!important;
  font-weight:950!important;
  margin:18px 0 8px!important;
}

#ordersView .import-order-modal .track-input,
#trackingView .import-order-modal .track-input,
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select{
  width:100%!important;
  height:48px!important;
  border-radius:12px!important;
  background:#2d313b!important;
  border:1px solid rgba(148,163,184,.32)!important;
  color:#eef6ff!important;
  font-size:15px!important;
  font-weight:850!important;
  padding:0 16px!important;
  box-shadow:none!important;
}

#ordersView .import-order-modal .track-input::placeholder,
#trackingView .import-order-modal .track-input::placeholder,
#ordersView .import-order-modal textarea::placeholder,
#trackingView .import-order-modal textarea::placeholder{
  color:#8b8f99!important;
  opacity:.72!important;
}

#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select{
  color:#7dd3fc!important;
  appearance:auto!important;
}

#ordersView .import-order-modal .import-address-input,
#trackingView .import-order-modal .import-address-input{
  min-height:64px!important;
  height:64px!important;
  padding-top:14px!important;
  resize:none!important;
}

#ordersView .import-order-modal .import-order-save,
#trackingView .import-order-modal .import-order-save{
  margin-top:24px!important;
  width:100%!important;
  height:58px!important;
  border-radius:13px!important;
  background:#2db8ee!important;
  color:#071322!important;
  font-size:16px!important;
  font-weight:950!important;
  border:0!important;
  box-shadow:0 12px 28px rgba(45,184,238,.24)!important;
}

@media(max-width:980px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-top:38px!important;
  }
  #ordersView .import-order-modal,
  #trackingView .import-order-modal{
    width:calc(100vw - 38px)!important;
    max-width:540px!important;
    transform:none!important;
  }
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v64: Save Tracking remove fix */
.track-save.wrath-saving{
  opacity:.84!important;
  pointer-events:none!important;
}
.track-save.wrath-saving::after{
  content:"";
  width:14px!important;
  height:14px!important;
  border:2px solid currentColor!important;
  border-right-color:transparent!important;
  border-radius:999px!important;
  margin-left:10px!important;
  display:inline-block!important;
  vertical-align:-2px!important;
  animation:wrathEditSpin .7s linear infinite!important;
}
@keyframes wrathEditSpin{to{transform:rotate(360deg)}}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* v65: force the desired smaller Import Order popup style on Orders + Package Tracking */
#ordersView .import-order-backdrop:target,
#trackingView .import-order-backdrop:target{
  position:fixed!important;
  inset:0!important;
  display:flex!important;
  align-items:flex-start!important;
  justify-content:center!important;
  padding-top:48px!important;
  z-index:2147483600!important;
  background:rgba(0,0,0,.68)!important;
}

#ordersView .import-order-modal,
#trackingView .import-order-modal{
  width:444px!important;
  max-width:444px!important;
  min-width:444px!important;
  padding:28px 26px 22px!important;
  border-radius:22px!important;
  background:#1f2430!important;
  border:1px solid rgba(142,159,191,.28)!important;
  box-shadow:0 24px 72px rgba(0,0,0,.52)!important;
  color:#f8fbff!important;
  transform:translateX(0)!important;
}

#ordersView .import-order-modal .track-modal-head,
#trackingView .import-order-modal .track-modal-head{
  margin-bottom:20px!important;
}

#ordersView .import-order-modal .track-modal-head h2,
#trackingView .import-order-modal .track-modal-head h2{
  margin:0!important;
  color:#ffffff!important;
  font-size:24px!important;
  line-height:1.05!important;
  font-weight:950!important;
}

#ordersView .import-order-modal .track-close,
#trackingView .import-order-modal .track-close{
  top:22px!important;
  right:24px!important;
  color:#9fd4ff!important;
  font-size:32px!important;
  line-height:1!important;
  opacity:1!important;
}

#ordersView .import-order-modal .track-label,
#trackingView .import-order-modal .track-label{
  display:block!important;
  margin:16px 0 8px!important;
  color:#62cfff!important;
  font-size:13px!important;
  line-height:1.2!important;
  font-weight:900!important;
}

#ordersView .import-order-modal .track-input,
#trackingView .import-order-modal .track-input,
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select{
  width:100%!important;
  height:42px!important;
  border-radius:14px!important;
  padding:0 16px!important;
  background:#323641!important;
  border:1px solid rgba(132,146,176,.28)!important;
  box-shadow:none!important;
  color:#eff4fb!important;
  font-size:14px!important;
  font-weight:850!important;
}

#ordersView .import-order-modal .track-input::placeholder,
#trackingView .import-order-modal .track-input::placeholder,
#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select,
#ordersView .import-order-modal textarea::placeholder,
#trackingView .import-order-modal textarea::placeholder{
  color:#8c929d!important;
  opacity:1!important;
}

#ordersView .import-order-modal .track-select,
#trackingView .import-order-modal .track-select{
  color:#6bd3ff!important;
}

#ordersView .import-order-modal .import-address-input,
#trackingView .import-order-modal .import-address-input{
  min-height:58px!important;
  height:58px!important;
  padding-top:12px!important;
  padding-bottom:12px!important;
  resize:none!important;
}

#ordersView .import-order-modal .import-order-save,
#trackingView .import-order-modal .import-order-save{
  width:100%!important;
  height:52px!important;
  margin-top:18px!important;
  border-radius:14px!important;
  border:0!important;
  background:#34b8f1!important;
  color:#06263b!important;
  font-size:16px!important;
  font-weight:950!important;
  box-shadow:0 10px 24px rgba(52,184,241,.22)!important;
}

#ordersView .import-order-modal .import-order-save:hover,
#trackingView .import-order-modal .import-order-save:hover{
  filter:brightness(1.03)!important;
}

@media(max-width:700px){
  #ordersView .import-order-backdrop:target,
  #trackingView .import-order-backdrop:target{
    padding-top:26px!important;
    padding-left:14px!important;
    padding-right:14px!important;
  }
  #ordersView .import-order-modal,
  #trackingView .import-order-modal{
    width:min(444px, calc(100vw - 28px))!important;
    min-width:0!important;
    max-width:calc(100vw - 28px)!important;
  }
}
</style>
""", unsafe_allow_html=True)



st.markdown(r"""
<style>
/* v67: clearer USPS Tracking API auth message */
.usps-auth-help{
  color:#9fb0c6!important;
  font-size:13px!important;
  margin-top:8px!important;
}
</style>
""", unsafe_allow_html=True)




st.markdown(r"""
<style>
/* v69: allow multiple row refreshes at once on Orders + Package Tracking */
#ordersView .order-refresh.tracking-busy,
#trackingView .tracking-refresh.tracking-busy{
  font-size:0!important;
  opacity:.82!important;
  filter:saturate(.8)!important;
  pointer-events:none!important;
}
#ordersView .order-refresh.tracking-busy::after,
#trackingView .tracking-refresh.tracking-busy::after{
  content:"";
  width:12px!important;
  height:12px!important;
  border:2px solid currentColor!important;
  border-right-color:transparent!important;
  border-radius:999px!important;
  display:block!important;
  animation:wrathMultiRowSpin .72s linear infinite!important;
}
@keyframes wrathMultiRowSpin{to{transform:rotate(360deg)}}
</style>
""", unsafe_allow_html=True)


components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function makeFrameName(){
    const n = (win.__wrathMultiRefreshCounter = (win.__wrathMultiRefreshCounter || 0) + 1);
    return "trackingSilentFrame_" + Date.now() + "_" + n;
  }

  function createHiddenFrame(name){
    let frame = doc.getElementById(name);
    if(frame) return frame;

    frame = doc.createElement("iframe");
    frame.name = name;
    frame.id = name;
    frame.setAttribute("aria-hidden", "true");
    frame.style.cssText = "display:none!important;width:0!important;height:0!important;border:0!important;position:absolute!important;left:-99999px!important;top:-99999px!important;";
    doc.body.appendChild(frame);

    // Clean old frames later so the DOM does not fill up.
    setTimeout(function(){
      try{ frame.remove(); }catch(e){}
    }, 60000);

    return frame;
  }

  function rowKeyFromButton(btn){
    try{
      const row = btn.closest("tr[data-order-key]");
      return row ? row.getAttribute("data-order-key") : "";
    }catch(e){
      return "";
    }
  }

  function markBusy(btn){
    try{
      btn.classList.add("tracking-busy");
      btn.dataset.wrathMultiBusy = "1";
    }catch(e){}

    // Safety fallback. The server response also clears busy, but never leave it spinning forever.
    setTimeout(function(){
      try{
        btn.classList.remove("tracking-busy");
        delete btn.dataset.wrathMultiBusy;
      }catch(e){}
    }, 30000);
  }

  function bind(){
    if(doc.__wrathMultiRowRefreshV69) return;
    doc.__wrathMultiRowRefreshV69 = true;

    doc.addEventListener("click", function(e){
      const btn = e.target && e.target.closest
        ? e.target.closest("#ordersView .order-refresh[data-silent-tracking='1'], #trackingView .tracking-refresh[data-silent-tracking='1']")
        : null;

      if(!btn) return;
      if(btn.classList.contains("disabled")) return;

      // One request per row button. Do not cancel other rows that are already updating.
      const frameName = makeFrameName();
      createHiddenFrame(frameName);
      btn.setAttribute("target", frameName);
      btn.setAttribute("data-wrath-frame", frameName);
      btn.setAttribute("data-wrath-row-key", rowKeyFromButton(btn));
      markBusy(btn);
    }, true);

    // When any silent iframe response patches a row, clear only the matching row's busy button.
    const oldObserver = win.__wrathMultiRefreshObserverV69;
    if(oldObserver && oldObserver.disconnect){
      try{ oldObserver.disconnect(); }catch(e){}
    }

    const observer = new MutationObserver(function(){
      try{
        doc.querySelectorAll("#ordersView .order-refresh.tracking-busy, #trackingView .tracking-refresh.tracking-busy").forEach(function(btn){
          const key = btn.getAttribute("data-wrath-row-key") || rowKeyFromButton(btn);
          if(!key) return;
          const row = btn.closest("tr[data-order-key='" + (win.CSS && win.CSS.escape ? win.CSS.escape(key) : key.replace(/'/g, "\\'")) + "']");
          // If the row was replaced/updated and the old button is detached, clear it.
          if(!doc.body.contains(btn)){
            btn.classList.remove("tracking-busy");
          }
        });
      }catch(e){}
    });

    observer.observe(doc.body, {childList:true, subtree:true});
    win.__wrathMultiRefreshObserverV69 = observer;
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)




components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function getTrackingRoot(){
    const roots = Array.from(doc.querySelectorAll('#trackingView'));
    for(let i=roots.length-1;i>=0;i--){
      try{
        const cs = win.getComputedStyle(roots[i]);
        if(cs.display !== 'none' && cs.visibility !== 'hidden') return roots[i];
      }catch(e){}
    }
    return roots[roots.length-1] || null;
  }

  function showTrackingPanel(panel, updateUrl){
    const root = getTrackingRoot();
    if(!root) return;

    panel = panel === 'calendar' ? 'calendar' : 'live';

    root.querySelectorAll('[data-tracking-panel]').forEach(function(tab){
      tab.classList.toggle('active', tab.getAttribute('data-tracking-panel') === panel);
    });
    root.querySelectorAll('[data-tracking-panel-view]').forEach(function(view){
      view.style.setProperty('display', view.getAttribute('data-tracking-panel-view') === panel ? '' : 'none', 'important');
    });

    try{ win.localStorage.setItem('wrath_tracking_panel', panel); }catch(e){}

    if(updateUrl){
      try{
        const url = new URL(win.location.href);
        url.searchParams.set('view', 'Tracking');
        url.searchParams.set('panel', panel);
        if(panel === 'live'){
          url.searchParams.delete('cal_date');
          url.searchParams.delete('cal_month');
        }else{
          let dateKey = url.searchParams.get('cal_date') || '';
          const selected = root.querySelector('.calendar-day.selected[data-cal-day-v30], .calendar-day.selected[data-calendar-date]');
          if(selected){
            dateKey = selected.getAttribute('data-cal-day-v30') || selected.getAttribute('data-calendar-date') || dateKey;
          }
          if(dateKey){
            url.searchParams.set('cal_date', dateKey);
            url.searchParams.set('cal_month', dateKey.slice(0,7));
          }
        }
        win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
      }catch(e){}
    }
  }

  function routeFromUrl(){
    try{
      const url = new URL(win.location.href);
      const view = String(url.searchParams.get('view') || '').toLowerCase();
      if(view !== 'tracking') return;
      let panel = url.searchParams.get('panel') || '';
      // Important: if there is no panel in the URL, default to Live Status.
      // Do not use old localStorage here, because it caused sidebar Tracking to open Calendar.
      if(panel !== 'calendar' && panel !== 'live'){
        panel = 'live';
        url.searchParams.set('panel', 'live');
        win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
      }
      showTrackingPanel(panel, false);
    }catch(e){}
  }

  function bind(){
    if(doc.__wrathTrackingLiveDefaultV71) return;
    doc.__wrathTrackingLiveDefaultV71 = true;

    // Sidebar Tracking always opens Live Status.
    doc.addEventListener('click', function(e){
      const nav = e.target && e.target.closest ? e.target.closest('.fixed-side .nav-tracking') : null;
      if(!nav) return;
      try{
        win.localStorage.setItem('wrath_tracking_panel', 'live');
        const url = new URL(win.location.href);
        url.searchParams.set('view', 'Tracking');
        url.searchParams.set('panel', 'live');
        url.searchParams.delete('cal_date');
        url.searchParams.delete('cal_month');
        win.history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString() + '#trackingView');
      }catch(err){}
      setTimeout(function(){ showTrackingPanel('live', true); }, 0);
      setTimeout(function(){ showTrackingPanel('live', true); }, 80);
      setTimeout(function(){ showTrackingPanel('live', true); }, 220);
    }, true);

    // Tracking sub-tabs keep their own panel in the URL, so refresh stays where you were.
    doc.addEventListener('click', function(e){
      const tab = e.target && e.target.closest ? e.target.closest('#trackingView [data-tracking-panel]') : null;
      if(!tab) return;
      const panel = tab.getAttribute('data-tracking-panel') || 'live';
      setTimeout(function(){ showTrackingPanel(panel, true); }, 0);
      setTimeout(function(){ showTrackingPanel(panel, true); }, 80);
    }, true);

    win.addEventListener('popstate', routeFromUrl);
    win.addEventListener('hashchange', routeFromUrl);
  }

  bind();
  routeFromUrl();
  setTimeout(routeFromUrl, 80);
  setTimeout(routeFromUrl, 250);
  setTimeout(routeFromUrl, 800);
})();
</script>
""", height=0)



components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;
  function resetUpdateButtons(){
    try{
      doc.querySelectorAll('#trackingView .tracking-refresh-all, #ordersView .orders-refresh').forEach(function(btn){
        const defaultLabel = (btn.classList.contains('tracking-refresh-all') || btn.classList.contains('orders-refresh')) ? '↻ Update All Tracking' : '↻ Update All';
        btn.dataset.labelDefault = btn.dataset.labelDefault || defaultLabel;
        if(btn.classList.contains('tracking-busy')){
          btn.classList.remove('tracking-busy');
        }
        if(btn.textContent && btn.textContent.trim() === 'Updating...'){
          btn.textContent = btn.dataset.oldText || btn.dataset.labelDefault || defaultLabel;
        }
      });
    }catch(err){}
  }
  function bind(){
    if(doc.__wrathUpdateAllResetV72) return;
    doc.__wrathUpdateAllResetV72 = true;
    const frame = doc.getElementById('trackingSilentFrame');
    if(frame){
      frame.addEventListener('load', function(){
        setTimeout(resetUpdateButtons, 4600);
        setTimeout(resetUpdateButtons, 4800);
        setTimeout(resetUpdateButtons, 5200);
      }, true);
    }
  }
  bind();
  setTimeout(bind, 200);
  setTimeout(bind, 800);
})();
</script>
""", height=0)


st.markdown(r"""
<style>
/* v73: Orders page Update All Tracking button matches Package Tracking behavior */
#ordersView .orders-refresh{
  min-width:150px!important;
  height:46px!important;
  border-radius:12px!important;
  background:#1677f2!important;
  border:1px solid #1885ff!important;
  color:#ffffff!important;
  font-weight:950!important;
  box-shadow:0 10px 24px rgba(18,108,255,.22)!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  white-space:nowrap!important;
}
#ordersView .orders-refresh.tracking-busy{
  min-width:150px!important;
  height:46px!important;
  opacity:1!important;
  filter:none!important;
  animation:none!important;
  pointer-events:none!important;
  background:#2db8ee!important;
  border-color:#2db8ee!important;
  color:#ffffff!important;
  font-size:15px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
}
#ordersView .orders-refresh.tracking-busy::before,
#ordersView .orders-refresh.tracking-busy::after{
  content:none!important;
  display:none!important;
}
</style>
""", unsafe_allow_html=True)


components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function bind(){
    if(doc.__wrathOrdersUpdateAllSameV73) return;
    doc.__wrathOrdersUpdateAllSameV73 = true;

    doc.addEventListener('click', function(e){
      const btn = e.target && e.target.closest ? e.target.closest('#ordersView .orders-refresh[data-silent-tracking="1"]') : null;
      if(!btn) return;
      btn.dataset.labelDefault = '↻ Update All Tracking';
      btn.dataset.oldText = '↻ Update All Tracking';
      setTimeout(function(){
        try{
          if(btn.classList.contains('tracking-busy') || btn.textContent.trim() === 'Updating...'){
            btn.textContent = 'Updating...';
          }
        }catch(err){}
      }, 0);
      setTimeout(function(){
        try{
          if(btn.textContent.trim() === 'Updating...'){
            btn.classList.remove('tracking-busy');
            btn.textContent = '↻ Update All Tracking';
          }
        }catch(err){}
      }, 5200);
    }, true);

    const frame = doc.getElementById('trackingSilentFrame');
    if(frame && !frame.__wrathOrdersUpdateAllSameV73){
      frame.__wrathOrdersUpdateAllSameV73 = true;
      frame.addEventListener('load', function(){
        setTimeout(function(){
          doc.querySelectorAll('#ordersView .orders-refresh').forEach(function(btn){
            try{
              btn.classList.remove('tracking-busy');
              btn.textContent = '↻ Update All Tracking';
              btn.dataset.oldText = '↻ Update All Tracking';
              btn.dataset.labelDefault = '↻ Update All Tracking';
            }catch(err){}
          });
        }, 4600);
      }, true);
    }
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)


st.markdown(r"""
<style>
/* v74: Update All Tracking works visually on the first click for Orders + Tracking */
#ordersView .orders-refresh,
#trackingView .tracking-refresh-all{
  min-width:168px!important;
  height:46px!important;
  border-radius:12px!important;
  background:#1677f2!important;
  border:1px solid #1885ff!important;
  color:#ffffff!important;
  font-weight:950!important;
  box-shadow:0 10px 24px rgba(18,108,255,.22)!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
  white-space:nowrap!important;
}
#ordersView .orders-refresh.tracking-busy,
#trackingView .tracking-refresh-all.tracking-busy{
  min-width:168px!important;
  height:46px!important;
  opacity:1!important;
  filter:none!important;
  animation:none!important;
  pointer-events:none!important;
  background:#2db8ee!important;
  border-color:#2db8ee!important;
  color:#ffffff!important;
  font-size:15px!important;
  display:inline-flex!important;
  align-items:center!important;
  justify-content:center!important;
}
#ordersView .orders-refresh.tracking-busy::before,
#ordersView .orders-refresh.tracking-busy::after,
#trackingView .tracking-refresh-all.tracking-busy::before,
#trackingView .tracking-refresh-all.tracking-busy::after{
  content:none!important;
  display:none!important;
}
</style>
""", unsafe_allow_html=True)


components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function setUpdating(btn){
    try{
      btn.dataset.labelDefault = '↻ Update All Tracking';
      btn.dataset.oldText = '↻ Update All Tracking';
      btn.classList.add('tracking-busy');
      btn.textContent = 'Updating...';
      btn.setAttribute('formtarget','trackingSilentFrame');
      if(btn.form) btn.form.setAttribute('target','trackingSilentFrame');
      setTimeout(function(){ resetBtn(btn); }, 7200);
    }catch(e){}
  }

  function resetBtn(btn){
    try{
      btn.classList.remove('tracking-busy');
      if(!btn.textContent || btn.textContent.trim() === 'Updating...'){
        btn.textContent = '↻ Update All Tracking';
      }
      btn.dataset.oldText = '↻ Update All Tracking';
      btn.dataset.labelDefault = '↻ Update All Tracking';
    }catch(e){}
  }

  function resetAll(){
    try{
      doc.querySelectorAll('#ordersView .orders-refresh, #trackingView .tracking-refresh-all').forEach(resetBtn);
    }catch(e){}
  }

  function bind(){
    if(doc.__wrathUpdateAllFirstClickV74) return;
    doc.__wrathUpdateAllFirstClickV74 = true;

    doc.addEventListener('click', function(e){
      const btn = e.target && e.target.closest ? e.target.closest('#ordersView .orders-refresh[data-silent-tracking="1"], #trackingView .tracking-refresh-all[data-silent-tracking="1"]') : null;
      if(!btn) return;
      setUpdating(btn);
    }, true);

    doc.addEventListener('submit', function(e){
      const btn = doc.activeElement && doc.activeElement.matches && doc.activeElement.matches('#ordersView .orders-refresh, #trackingView .tracking-refresh-all') ? doc.activeElement : null;
      if(btn) setUpdating(btn);
    }, true);

    doc.querySelectorAll('iframe[name="trackingSilentFrame"], iframe[id="trackingSilentFrame"]').forEach(function(frame){
      if(frame.__wrathUpdateAllFirstClickV74) return;
      frame.__wrathUpdateAllFirstClickV74 = true;
      frame.addEventListener('load', function(){
        setTimeout(resetAll, 4600);
        setTimeout(resetAll, 4800);
        setTimeout(resetAll, 5200);
      }, true);
    });
  }

  bind();
  setTimeout(bind, 100);
  setTimeout(bind, 400);
  setTimeout(bind, 1000);
})();
</script>
""", height=0)



components.html(r"""
<script>
(function(){
  const win = window.parent;
  const doc = win.document;

  function toastVisible(){
    const t = doc.getElementById('wrathTrackingToast');
    if(!t) return false;
    try{
      return t.style.display !== 'none' && (t.textContent || '').trim().length > 0;
    }catch(e){ return false; }
  }

  function keepUpdatingWhileToast(){
    try{
      if(!toastVisible()) return;
      doc.querySelectorAll('#ordersView .orders-refresh[data-wait-for-toast-reset="1"], #trackingView .tracking-refresh-all[data-wait-for-toast-reset="1"]').forEach(function(btn){
        btn.classList.add('tracking-busy');
        btn.textContent = 'Updating...';
      });
    }catch(e){}
  }

  function bind(){
    if(doc.__wrathUpdateAllWaitToastV75) return;
    doc.__wrathUpdateAllWaitToastV75 = true;

    const obs = new MutationObserver(function(){
      keepUpdatingWhileToast();
    });
    obs.observe(doc.body, {childList:true, subtree:true, characterData:true, attributes:true});

    setInterval(keepUpdatingWhileToast, 250);
  }

  bind();
  setTimeout(bind, 250);
  setTimeout(bind, 900);
})();
</script>
""", height=0)



# v76 USPS last location parser + optional Discord Rich Presence


# v78 USPS green button retry/reset fix
