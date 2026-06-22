"""
WrathShip order scanner
- Reads IMAP accounts from accounts.json
- Scans order emails for selected lookback days
- Updates orders.json
- Optional Discord webhook via DISCORD_WEBHOOK environment variable or settings.json

IMPORTANT:
Do not hardcode real Gmail app passwords or Discord webhook URLs in this file.
Use the dashboard Accounts page to save your local IMAP account, or set env vars.
"""

import imaplib
import email
import json
import base64
import hashlib
import time
import os
import re
import html
import requests
import unicodedata
from email.header import decode_header
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, quote_plus, quote

# Safe default for manual sync scanning.
# 0 = no limit. Default 500 so a sync does not accidentally scan a giant mailbox.
try:
    MAX_SYNC_CANDIDATE_EMAILS
except NameError:
    try:
        MAX_SYNC_CANDIDATE_EMAILS = int(str(os.getenv("MAX_SYNC_CANDIDATE_EMAILS", "500")).strip() or "500")
    except Exception:
        MAX_SYNC_CANDIDATE_EMAILS = 500

def get_max_sync_candidate_emails() -> int:
    try:
        return int(globals().get("MAX_SYNC_CANDIDATE_EMAILS", 500) or 0)
    except Exception:
        return 500




# --- FINAL SAFE SYNC LIMIT ALIASES ---
# Some older generated versions referenced this name while writing sync_status.json.
# Define it here under globals so any old branch can read it without NameError.
try:
    _wrath_default_sync_limit = int(str(os.getenv("MAX_SYNC_CANDIDATE_EMAILS", "500")).strip() or "500")
except Exception:
    _wrath_default_sync_limit = 500

globals()["MAX_SYNC_CANDIDATE_EMAILS"] = int(globals().get("MAX_SYNC_CANDIDATE_EMAILS", _wrath_default_sync_limit) or 0)
globals()["MAX_SYNC_CANDIDATE_EMAILS"] = int(globals().get("MAX_SYNC_CANDIDATE_EMAILS", globals()["MAX_SYNC_CANDIDATE_EMAILS"]) or 0)
MAX_SYNC_CANDIDATE_EMAILS = globals()["MAX_SYNC_CANDIDATE_EMAILS"]
MAX_SYNC_CANDIDATE_EMAILS = globals()["MAX_SYNC_CANDIDATE_EMAILS"]

def wrath_safe_sync_candidate_limit() -> int:
    try:
        return int(globals().get("MAX_SYNC_CANDIDATE_EMAILS", globals().get("MAX_SYNC_CANDIDATE_EMAILS", _wrath_default_sync_limit)) or 0)
    except Exception:
        return 500
# --- END FINAL SAFE SYNC LIMIT ALIASES ---


DATA_FILE = "orders.json"
ACCOUNTS_FILE = "accounts.json"
SETTINGS_FILE = "settings.json"

CHECK_INTERVAL = 300
LOOKBACK_DAYS = 7

# Max number of email IDs to inspect during a manual sync.
# 0 = no limit. Defaults to 500 so syncs do not accidentally scan a giant mailbox.
def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, str(default))).strip() or default)
    except Exception:
        return default

MAX_SYNC_CANDIDATE_EMAILS = _env_int("MAX_SYNC_CANDIDATE_EMAILS", 500)




def pc_svg_thumb(label: str, subtitle: str = "Pokémon Center") -> str:
    """Reliable inline thumbnail fallback. It will never hotlink/break."""
    import urllib.parse
    label = (label or "Pokémon TCG").replace("&", "and")
    words = label.split()
    lines = []
    cur = ""
    for w in words:
        if len(cur + " " + w) > 18 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    lines = lines[:3]
    text_rows = ""
    for i, line in enumerate(lines):
        y = 155 + i * 20
        text_rows += f'<text x="50%" y="{y}" text-anchor="middle" font-family="Arial, sans-serif" font-size="15" font-weight="800" fill="#f8fbff">{html.escape(line)}</text>'
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240" viewBox="0 0 240 240">'
        '<defs><linearGradient id="g" x1="0" x2="1" y1="0" y2="1"><stop stop-color="#151b3d"/><stop offset="1" stop-color="#0ea5e9"/></linearGradient></defs>'
        '<rect width="240" height="240" rx="28" fill="url(#g)"/>'
        '<rect x="26" y="26" width="188" height="188" rx="20" fill="#071323" opacity=".78" stroke="#38bdf8"/>'
        f'<text x="50%" y="43" text-anchor="middle" font-family="Arial, sans-serif" font-size="13" font-weight="800" fill="#67e8f9">{html.escape(subtitle)}</text>'
        '<text x="50%" y="118" text-anchor="middle" font-family="Arial, sans-serif" font-size="54">PKMN</text>'
        f'{text_rows}'
        '</svg>'
    )
    return "data:image/svg+xml;charset=utf-8," + urllib.parse.quote(svg)

KNOWN_POKEMON_CENTER_PRODUCTS = {
    "10-10300-121": {
        "name": "Pokémon TCG: Mega Charizard Tin (Mega Charizard X)",
        "url": "https://www.pokemoncenter.com/product/10-10300-121",
        "image_url": pc_svg_thumb("Mega Charizard X Tin"),
    },
    "10-10300-122": {
        "name": "Pokémon TCG: Mega Charizard Tin (Mega Charizard Y)",
        "url": "https://www.pokemoncenter.com/product/10-10300-122",
        "image_url": pc_svg_thumb("Mega Charizard Y Tin"),
    },
    "10-10416-112": {
        "name": "Pokémon TCG: Mega Evolution-Pitch Black Pokémon Center Elite Trainer Box",
        "url": "https://www.pokemoncenter.com/product/10-10416-112/pokemon-tcg-mega-evolution-pitch-black-pokemon-center-elite-trainer-box",
        "image_url": pc_svg_thumb("Pitch Black Elite Trainer Box"),
    },
    "10-10425-120": {
        "name": "Pokémon TCG: Mega Evolution-Pitch Black Booster Display Box (36 Packs)",
        "url": "https://www.pokemoncenter.com/product/10-10425-120/pokemon-tcg-mega-evolution-pitch-black-booster-display-box-36-packs",
        "image_url": pc_svg_thumb("Pitch Black Booster Box"),
    },
    "10-10193-102": {
        "name": "Pokémon TCG: Mega Evolution-Phantasmal Flames Sleeved Booster Pack (10 Cards)",
        "url": "https://www.pokemoncenter.com/product/10-10193-102",
        "image_url": "https://pokemoncenter.com/images/DAMRoot/Thumbnail/10025/P10347_10-10193-102_01.jpg",
    },
}

RETAILERS = [
    {
        "name": "Amazon",
        "emoji": "📦",
        "color": 0xFF9900,
        "senders": ["auto-confirm@amazon.com", "ship-confirm@amazon.com", "order-update@amazon.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([0-9]{3}-[0-9]{7}-[0-9]{7})", r"#([0-9]{3}-[0-9]{7}-[0-9]{7})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b", r"\b(94[0-9]{20})\b"],
    },
    {
        "name": "Target",
        "emoji": "🎯",
        "color": 0xCC0000,
        "senders": ["target@em.target.com", "no.reply@target.com", "orders@target.com", "orders@oe.target.com", "orders@oe1.target.com", "oe.target.com", "oe1.target.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s#]*([0-9]{9,18})", r"#[:\s]*([0-9]{9,18})", r"#([0-9]{9,18})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Walmart",
        "emoji": "🛒",
        "color": 0x0071CE,
        "senders": ["help@walmart.com", "no-reply@walmart.com", "walmart@walmart.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([0-9]{13,15})", r"#([0-9]{13,15})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Sam's Club",
        "emoji": "🏪",
        "color": 0x007DC6,
        "senders": ["samsclub@emailinfo.samsclub.com", "no-reply@samsclub.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([0-9]{10,14})", r"#([0-9]{10,14})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Nike",
        "emoji": "👟",
        "color": 0x111111,
        "senders": ["nike@news.nike.com", "no-reply@nike.com", "orders@nike.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([A-Z]{2}[0-9]{9,12})", r"#([A-Z]{2}[0-9]{9,12})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Pokémon Center",
        "emoji": "🎮",
        "color": 0x7C3AED,
        "senders": [
            "pokemoncenter", "pokemon center", "pokemoncenter.com",
            "pokemon.com", "em.pokemon.com", "info@em.pokemon.com",
            "noreply@pokemoncenter.com", "support@pokemoncenter.com",
            "customerservice@pokemoncenter.com", "orders@pokemoncenter.com",
            "reply-", "iugnm"
        ],
        "order_re": [
            # Only accept explicit order-number wording for Pokémon Center.
            # Do not grab random long numbers because Target/UPS/SKU numbers can appear in forwarded inboxes.
            r"(?:order|confirmation)\s*(?:#|number|no\.?|id)?[:\s#]*([A-Z0-9-]{6,24})",
            r"(?:orderNumber|order_number|orderId|order_id)=([A-Z0-9-]{6,24})",
        ],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(94[0-9]{20})\b"],
    },

    {
        "name": "Shopify",
        "emoji": "🛍️",
        "color": 0x95BF47,
        "senders": [
            "no-reply@shopifyemail.com", "mailer@shopify.com", "notifications@shopify.com",
            "shopify", "orderstatus", "orders@", "support@"
        ],
        "order_re": [
            r"order\s*(?:#|number|id|no\.)?[:\s#]*([A-Z0-9\-]{4,24})",
            r"#([A-Z0-9\-]{4,24})",
            r"/orders/([A-Z0-9\-]{4,32})",
        ],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,22})\b", r"\b([0-9]{12,15})\b"],
    },
    {
        "name": "Crunchyroll",
        "emoji": "🍥",
        "color": 0xF47521,
        "senders": ["noreply@crunchyroll.com", "support@crunchyroll.com", "store@crunchyroll.com", "hello@info.crunchyroll.com"],
        "order_re": [r"order\s*(?:#|number|id|no\.)?[:\s]*([A-Z0-9\-]{6,16})", r"Order No\.\s*([A-Z0-9\-]{6,16})", r"#([A-Z0-9\-]{6,16})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Best Buy",
        "emoji": "💻",
        "color": 0x003884,
        "senders": ["bestbuy@emailinfo.bestbuy.com", "no-reply@bestbuy.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([0-9]{9,12})", r"#([0-9]{9,12})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Apple",
        "emoji": "🍎",
        "color": 0x555555,
        "senders": ["no_reply@email.apple.com", "store@apple.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([A-Z0-9]{10,14})", r"(W[0-9]{9,11})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
    {
        "name": "Costco",
        "emoji": "🏬",
        "color": 0x005DAA,
        "senders": ["costco@e.costco.com", "noreply@costco.com"],
        "order_re": [r"order\s*(?:#|number|id)?[:\s]*([0-9]{9,13})", r"#([0-9]{9,13})"],
        "tracking_re": [r"\b(1Z[A-Z0-9]{16})\b", r"\b(9[0-9]{15,21})\b"],
    },
]



def local_file(name: str) -> Path:
    for root in [Path.cwd(), Path(__file__).resolve().parent]:
        p = root / name
        if p.exists():
            return p
    return Path.cwd() / name

def detect_carrier(tracking_num: str) -> str:
    if re.match(r"1Z[A-Z0-9]{16}", tracking_num):
        return "UPS"
    if re.match(r"9[4-5][0-9]{20}", tracking_num):
        return "USPS"
    if re.match(r"9[0-9]{15}", tracking_num):
        return "USPS"
    if re.match(r"[0-9]{12}", tracking_num):
        return "FedEx"
    if re.match(r"[0-9]{15}", tracking_num):
        return "FedEx"
    return "Unknown Carrier"

def load_json_file(path_name: str, default):
    p = local_file(path_name)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default

def save_json_file(path_name: str, data):
    p = local_file(path_name)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

def load_orders() -> dict:
    data = load_json_file(DATA_FILE, {})
    return data if isinstance(data, dict) else {}

def save_orders(orders: dict):
    save_json_file(DATA_FILE, orders)

def load_accounts() -> list:
    data = load_json_file(ACCOUNTS_FILE, [])
    return data if isinstance(data, list) else []

def save_accounts(accounts: list):
    save_json_file(ACCOUNTS_FILE, accounts)

def default_account_from_env() -> dict | None:
    email_addr = os.getenv("GMAIL_ADDRESS", "").strip()
    app_pass = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not email_addr or not app_pass:
        return None
    return {
        "id": email_addr,
        "email": email_addr,
        "server": "imap.gmail.com",
        "port": 993,
        "app_password": app_pass,
        "connected": True,
        "provider": "IMAP",
    }

def get_discord_webhook() -> str:
    webhook = os.getenv("DISCORD_WEBHOOK", "").strip()
    if webhook:
        return webhook
    settings = load_json_file(SETTINGS_FILE, {})
    if isinstance(settings, dict):
        return str(settings.get("discord_webhook", "")).strip()
    return ""

def decode_str(s):
    if not s:
        return ""
    parts = decode_header(s)
    result = ""
    for part, enc in parts:
        if isinstance(part, bytes):
            result += part.decode(enc or "utf-8", errors="replace")
        else:
            result += part
    return result

def get_email_body(msg) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if ct == "text/plain" and "attachment" not in disp:
                try:
                    body += part.get_payload(decode=True).decode("utf-8", errors="replace")
                except Exception:
                    pass
    else:
        try:
            body = msg.get_payload(decode=True).decode("utf-8", errors="replace")
        except Exception:
            pass
    return body

def get_email_html(msg) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if ct == "text/html" and "attachment" not in disp:
                try:
                    body += part.get_payload(decode=True).decode("utf-8", errors="replace")
                except Exception:
                    pass
    return body

def strip_html(html_text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_text or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"&#8199;|&#847;|&nbsp;", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def is_good_image_url(url: str) -> bool:
    if not url:
        return False
    url = html.unescape(url.strip())
    if not url.startswith("http"):
        return False
    lower = url.lower()
    bad_words = [
        "logo", "icon", "pixel", "tracking", "spacer", "blank",
        "facebook", "twitter", "instagram", "youtube", "pinterest",
        "footer", "header", "transparent", "openrate", "bullseye"
    ]
    if any(word in lower for word in bad_words):
        return False
    return True

def extract_product_image(html_body: str, retailer_name: str = ""):
    if not html_body:
        return None

    html_body = html.unescape(html_body)
    retailer = (retailer_name or "").lower()

    if retailer in ["pokémon center", "pokemon center"]:
        pc_img = extract_pokemon_center_image(html_body)
        if pc_img:
            return pc_img


    if retailer == "target":
        target_matches = re.findall(
            r'<img[^>]+src=["\'](https://target\.scene7\.com/is/image/Target/GUEST_[^"\']+)["\']',
            html_body,
            re.IGNORECASE
        )
        if target_matches:
            return html.unescape(target_matches[0]).strip()

    if retailer == "crunchyroll":
        img_matches = re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', html_body, re.IGNORECASE)
        for img in img_matches:
            img = html.unescape(img).strip()
            low = img.lower()
            if not is_good_image_url(img):
                continue
            if any(bad in low for bad in ["logo", "header", "footer", "store_logo"]):
                continue
            return img

    img_matches = re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', html_body, re.IGNORECASE)
    for img in img_matches:
        img = html.unescape(img).strip()
        if is_good_image_url(img):
            return img
    return None



def target_clean_name(name: str | None) -> str:
    name = clean_text(html.unescape(str(name or "")))
    name = re.sub(r"\s+", " ", name).strip(" -–|")
    return name


def extract_target_items(full_text: str, html_body: str = "") -> list[dict]:
    """Pull product rows from Target emails using the product image alt text."""
    html_body = html.unescape(html_body or "")
    text = clean_text(full_text or "")

    items = []
    seen = set()

    # Target product images use GUEST_ ids and product names in alt text.
    for tag in re.findall(r"<img\b[^>]*>", html_body, re.I | re.S):
        src_m = re.search(r"src=[\"']([^\"']+)[\"']", tag, re.I)
        alt_m = re.search(r"(?:alt|title)=[\"']([^\"']*)[\"']", tag, re.I)
        if not src_m:
            continue
        src = html.unescape(src_m.group(1)).strip()
        alt = target_clean_name(alt_m.group(1) if alt_m else "")
        low = (src + " " + alt).lower()

        if "guest_" not in low:
            continue
        if not src.startswith("http"):
            continue
        if not alt or len(alt) < 8:
            continue
        if any(bad in low for bad in ["logo", "bullseye", "target circle", "down arrow", "shopper", "appdownload", "activity", "icon-box"]):
            continue

        key = (alt.lower(), src.split("?")[0].lower())
        if key in seen:
            continue

        qty = None
        price = None
        # Find qty/price near the item name in the text dump.
        idx = text.lower().find(alt.lower())
        near = ""
        if idx != -1:
            near = text[idx:idx + 900]
            qm = re.search(r"\bQty\s*:?\s*(\d+)\b", near, re.I)
            if qm:
                qty = qm.group(1)
            pm = re.search(r"\$([0-9,]+(?:\.[0-9]{2})?)\s*(?:/ ea|each)?", near, re.I)
            if pm:
                price = "$" + pm.group(1)

        # Target emails include recommendation GUEST images after the actual order.
        # Those usually have no Qty line near the product name, so skip them.
        if items and not qty:
            continue

        seen.add(key)

        items.append({
            "name": alt,
            "sku": None,
            "qty": qty,
            "price": price,
            "amount": None,
            "image_url": src,
            "product_url": None,
        })

    return items


def summarize_target_items(items: list[dict], subject: str = "") -> str:
    names = [target_clean_name(x.get("name")) for x in (items or []) if isinstance(x, dict) and target_clean_name(x.get("name"))]
    if not names:
        return clean_text(subject or "Target order")[:140]
    if len(names) == 1:
        return names[0]
    return f"{names[0]} +{len(names) - 1} more"


def extract_target_amounts(full_text: str) -> dict:
    text = clean_text(full_text or "")
    out = {}
    for key, label in [
        ("subtotal", "Subtotal"),
        ("delivery", "Delivery"),
        ("tax", "Estimated taxes"),
        ("tax", "Taxes"),
        ("total", "Total"),
        ("total", "Order total"),
    ]:
        m = re.search(r"\b" + re.escape(label) + r"(?:\s*\([^)]*\))?\s+\$([0-9,]+(?:\.[0-9]{2})?)", text, re.I)
        if m:
            out[key] = "$" + m.group(1)
    return out


def extract_target_address(full_text: str, html_body: str = "") -> str | None:
    text = clean_text(full_text or "")
    html_text = clean_text(strip_html(html_body or ""))
    combined = clean_text(text + " " + html_text)

    patterns = [
        r"Delivers to:\s*(.*?)(?:Visit order details|Order Summary|Qty:|Arrives|Delivered|Tracking|Rate & review|Looking for your receipt)",
        r"Shipping\s+Delivers to:\s*(.*?)(?:Visit order details|Order Summary|Qty:|Arrives|Delivered|Tracking|Rate & review|Looking for your receipt)",
    ]
    for pat in patterns:
        m = re.search(pat, combined, re.I | re.S)
        if m:
            addr = clean_text(m.group(1))
            addr = re.sub(r"https?://\S+", " ", addr)
            addr = clean_text(addr)
            if 8 <= len(addr) <= 220:
                return addr
    return None


def extract_target_status(subject: str, full_text: str) -> str:
    s = clean_text((subject or "") + " " + (full_text or "")).lower()

    # User requested exact Target mappings:
    # Thanks for Ordering / Thanks for shopping = Order Confirmed
    # Get ready for something special = On the Way
    # Items have arrived = Delivered
    if "items have arrived" in s or "items delivered" in s or "delivered on" in s:
        return "✅ Delivered"
    if "get ready for something special" in s or "about to ship" in s or "on the way" in s or "on its way" in s:
        return "🚚 On the Way"
    if "thanks for ordering" in s or "thanks for shopping" in s or "here's your order" in s:
        return "🛍️ Order Confirmed"
    return "🛍️ Order Confirmed"


def extract_crunchyroll_item_name(full_text: str, html_body: str = "") -> str | None:
    # Best source in Crunchyroll emails: product image alt text.
    if html_body:
        html_body = html.unescape(html_body)
        for tag in re.findall(r"<img\b[^>]*>", html_body, re.I | re.S):
            src_m = re.search(r"src=[\"']([^\"']+)[\"']", tag, re.I)
            alt_m = re.search(r"(?:alt|title)=[\"']([^\"']*)[\"']", tag, re.I)
            src = html.unescape(src_m.group(1)).strip() if src_m else ""
            alt = clean_text(html.unescape(alt_m.group(1))) if alt_m else ""
            low = (src + " " + alt).lower()
            if not alt or len(alt) < 8:
                continue
            if any(bad in low for bad in ["logo", "header", "footer", "icon", "pixel", "spacer", "tracking", "social", "youtube", "facebook", "instagram", "twitter"]):
                continue
            if "crunchyroll store" in alt.lower():
                continue
            if any(good in low for good in ["sites-crunchyroll-master-catalog", "product", "catalog", "store.crunchyroll.com"]):
                return alt

    text = clean_text(full_text or "")
    patterns = [
        r"\)\s+([^()]{8,180}?)\s+Price\s+\$[0-9,]+(?:\.[0-9]{2})?\s+Qty\s+\d+",
        r"Order\s+Date\s*:?\s*[A-Za-z]+\s+\d{1,2},\s+\d{4}.*?\)\s+([^()]{8,180}?)\s+Price\s+\$",
        r"Order\s+Date\s*:?\s*[A-Za-z]+\s+\d{1,2},\s+\d{4}\s+([^()]{8,180}?)\s+Price\s+\$",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I | re.S)
        if not m:
            continue
        val = clean_text(m.group(1))
        val = re.sub(r"\s+(?:Price|Qty|Amount)\b.*$", "", val, flags=re.I).strip()
        val = re.sub(r"\s+\$[0-9,]+(?:\.[0-9]{2})?.*$", "", val).strip()
        if 8 <= len(val) <= 180 and not re.search(r"order\s+number|order\s+date|summary|https?://|links\.mail", val, re.I):
            return val
    return None


def extract_crunchyroll_amounts(full_text: str) -> dict:
    text = clean_text(full_text or "")
    out = {}
    m = re.search(r"Price\s+\$([0-9,]+(?:\.[0-9]{2})?)\s+Qty\s+(\d+)\s+Amount\s+\$([0-9,]+(?:\.[0-9]{2})?)", text, re.I)
    if m:
        out["price"] = "$" + m.group(1)
        out["qty"] = m.group(2)
        out["amount"] = "$" + m.group(3)
    for key, label in [("discount", "Discount"), ("subtotal", "Subtotal"), ("tax", "STATE TAX"), ("shipping", "Shipping"), ("total", "Total")]:
        mm = re.search(r"\b" + re.escape(label) + r"\s+\$([0-9,]+(?:\.[0-9]{2})?)", text, re.I)
        if mm:
            out[key] = "$" + mm.group(1)
    return out


def extract_crunchyroll_product_image(html_body: str, item_name: str | None = None) -> str | None:
    if not html_body:
        return None
    html_body = html.unescape(html_body)
    tags = re.findall(r"<img\b[^>]*>", html_body, re.I | re.S)
    item_words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", item_name or "") if len(w) >= 4]
    candidates = []
    for tag in tags:
        src_m = re.search(r"src=[\"']([^\"']+)[\"']", tag, re.I)
        if not src_m:
            continue
        src = html.unescape(src_m.group(1)).strip()
        low = src.lower()
        alt_m = re.search(r"(?:alt|title)=[\"']([^\"']*)[\"']", tag, re.I)
        alt = html.unescape(alt_m.group(1)).strip() if alt_m else ""
        low_all = (low + " " + alt.lower())
        if not src.startswith("http"):
            continue
        if any(bad in low_all for bad in ["logo", "header", "footer", "icon", "pixel", "spacer", "tracking", "social", "facebook", "twitter", "instagram"]):
            continue
        score = 0
        if item_words and any(w in low_all for w in item_words):
            score += 20
        if any(good in low for good in ["product", "cdn", "media", "image", "catalog", "store"]):
            score += 5
        width_m = re.search(r"width=[\"']?(\d+)", tag, re.I)
        height_m = re.search(r"height=[\"']?(\d+)", tag, re.I)
        try:
            if width_m and int(width_m.group(1)) >= 60:
                score += 2
            if height_m and int(height_m.group(1)) >= 60:
                score += 2
        except Exception:
            pass
        candidates.append((score, src))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def connect_imap(account: dict | None = None) -> imaplib.IMAP4_SSL:
    if account is None:
        account = default_account_from_env()
    if not account:
        raise ValueError("No IMAP account configured. Add one in the Accounts tab first.")

    server = account.get("server") or account.get("imap_server") or "imap.gmail.com"
    port = int(account.get("port") or 993)
    username = account.get("email") or account.get("username")
    password = account.get("app_password") or account.get("password")

    if not username or not password:
        raise ValueError("Missing email/app password for this IMAP account.")

    mail = imaplib.IMAP4_SSL(server, port)
    mail.login(username, password)
    return mail

def test_imap_account(account: dict) -> tuple[bool, str]:
    try:
        mail = connect_imap(account)
        mail.select("inbox")
        mail.logout()
        return True, "Connected"
    except Exception as e:
        return False, str(e)




def email_is_within_days(msg, since_days: int) -> bool:
    """Hard local date filter because some IMAP/Gmail searches can return broad conversation matches."""
    try:
        from email.utils import parsedate_to_datetime
        msg_date = parsedate_to_datetime(msg.get("Date", ""))
        if msg_date is None:
            return True

        now = datetime.now(msg_date.tzinfo) if msg_date.tzinfo else datetime.now()
        cutoff = now - timedelta(days=max(int(since_days or 1), 1))
        return msg_date >= cutoff
    except Exception:
        # Keep unknown-date emails so the scanner does not silently miss valid orders.
        return True




def _norm_loose(text: str) -> str:
    text = clean_text(text or "").lower()
    text = text.replace("pokémon", "pokemon")
    text = text.replace("pokemoncenter", "pokemon center")
    return text


def html_to_text_lines(html_text: str) -> list[str]:
    """Turn email HTML into readable lines so item names before SKU can be parsed."""
    if not html_text:
        return []
    text = html.unescape(html_text)
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|tr|td|th|li|h1|h2|h3|h4|table)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    lines = [ln.strip(" \t-–|") for ln in text.split("\n")]
    return [ln for ln in lines if ln]




def pokemon_center_has_order_body(subject: str, text: str = "", html_text: str = "", sender: str = "") -> bool:
    """Loose but safe Pokemon Center order detector.
    The old version skipped real Gmail-thread orders because it demanded SKU/order-summary sections.
    This accepts any official/forwarded Pokemon Center email that contains a real P order number,
    tracking number, or SKU table, then the parser decides whether to create cards.
    """
    try:
        webview_html = extract_pokemon_center_webview_html(html_text or "")
    except Exception:
        webview_html = ""
    combined = _norm_loose((sender or "") + " " + (subject or "") + " " + (text or "") + " " + strip_html(html_text or "") + " " + strip_html(webview_html or ""))

    if "pokemon" not in combined and "em.pokemon.com" not in combined and "pokemoncenter" not in combined:
        return False

    has_order_number = bool(re.search(r"\bP[0-9]{8,14}\b", combined, re.IGNORECASE))
    has_order_words = any(x in combined for x in [
        "order number", "order details", "order summary", "date ordered", "payment & shipping",
        "shipping address", "billing address", "thank you for shopping", "working on your order",
        "your pokemon center order", "your pokémon center order", "order is on its way",
        "tracking number", "shipped", "on its way", "sku #", "qty:", "price:"
    ])
    has_sku = bool(re.search(r"SKU\s*#\s*:?\s*[0-9]{2}-[0-9]{5}-[0-9]{3}", combined, re.IGNORECASE))
    has_tracking = bool(re.search(r"Tracking\s+Number\s*:?\s*[0-9A-Z]{8,30}", combined, re.IGNORECASE))

    if has_order_number or has_sku or has_tracking:
        return True
    return has_order_words and any(x in combined for x in ["pokemoncenter.com", "pokemon center", "pokémon center"])



def is_pokemon_center_orderish(subject: str, text: str = "", sender: str = "") -> bool:
    return pokemon_center_has_order_body(subject, text, "", sender)


def looks_like_pokemon_email(msg) -> bool:
    sender = decode_str(msg.get("From", ""))
    subject = decode_str(msg.get("Subject", ""))
    body = get_email_body(msg)
    html_body = get_email_html(msg)
    if not body.strip():
        body = strip_html(html_body)
    combined = _norm_loose(sender + " " + subject + " " + body + " " + strip_html(html_body))
    if "pokemon" not in combined and "em.pokemon.com" not in combined:
        return False
    return pokemon_center_has_order_body(subject, body, html_body, sender)




def extract_pokemon_center_order_number(full_text: str, html_body: str = "") -> str | None:
    webview_html = ""
    combined_seed = clean_text((full_text or "") + " " + html.unescape(html_body or ""))
    if not re.search(r"\bP[0-9]{8,14}\b", combined_seed, re.IGNORECASE):
        webview_html = extract_pokemon_center_webview_html(html_body)
    combined = clean_text(combined_seed + " " + html.unescape(webview_html or ""))

    patterns = [
        r"\b(P[0-9]{8,14})\b",
        r"(?:Order|Confirmation)\s*(?:Number|No\.?|#|ID)\s*[:#]?\s*(P?[A-Z0-9-]{6,24})",
        r"(?:orderNumber|order_number|orderId|order_id)=([P]?[A-Z0-9-]{6,24})",
        r"/orders?/([P]?[A-Z0-9-]{6,24})",
    ]

    for pattern in patterns:
        m = re.search(pattern, combined, re.IGNORECASE)
        if m:
            val = m.group(1).strip().strip(".;,)")
            bad = ["confirmed", "confirmation", "details", "summary", "number", "pokemoncenter"]
            if val.lower() in bad:
                continue
            if re.fullmatch(r"10-\d{5}-\d{3}", val):
                continue
            if len(val) >= 6:
                return val
    return None





def subject_to_pokemon_fallback_name(subject: str, status: str | None = None) -> str:
    """A readable fallback for plain Pokemon Center emails that do not contain item/SKU rows."""
    s = clean_text(subject or "")
    lo = _norm_loose(s)
    if "on its way" in lo or "shipped" in lo:
        return "Pokémon Center order update"
    if "thank you for shopping" in lo or "working on your order" in lo:
        return "Pokémon Center order confirmation"
    if "delivered" in lo:
        return "Pokémon Center delivery update"
    # Remove common noise but keep useful subject text if it is not generic.
    s = re.sub(r"(?i)^fwd:\s*", "", s).strip()
    s = re.sub(r"(?i)\s*-\s*view as webpage.*$", "", s).strip()
    if s and "pokemoncenter.com" not in s.lower() and len(s) >= 8:
        return s[:140]
    return "Pokémon Center order"


def clean_pokemon_address_text(value: str | None) -> str | None:
    if not value:
        return None
    value = html.unescape(str(value))
    value = strip_html(value)
    value = re.sub(r"\b(?:Billing Address|Shipping Address|Payment & Shipping|Order Summary)\b:?", " ", value, flags=re.I)
    value = clean_text(value)
    value = re.sub(r"\s+", " ", value).strip(" -–|")
    return value if 8 <= len(value) <= 220 else None


def find_existing_pokemon_order_key(orders: dict, order_number: str | None) -> str | None:
    if not order_number:
        return None
    target = str(order_number).strip()
    if not target or target.lower() in {"no order # found", "none"}:
        return None
    for key, val in (orders or {}).items():
        if not isinstance(val, dict):
            continue
        retailer = str(val.get("retailer") or "").lower().replace("é", "e")
        if retailer in {"pokemon center", "pokémon center"} and str(val.get("order_number") or "").strip() == target:
            return key
    return None


def merge_pokemon_status_update(existing: dict, update: dict) -> dict:
    """Use plain no-SKU PC emails only to update an existing card, never to overwrite its item/image."""
    merged = dict(existing or {})
    for field in ["status", "date", "subject", "source_id"]:
        if update.get(field):
            merged[field] = update[field]
    if update.get("address") and not merged.get("address"):
        merged["address"] = update["address"]
    if update.get("tracking_numbers"):
        merged["tracking_numbers"] = list(set((merged.get("tracking_numbers") or []) + update.get("tracking_numbers", [])))
    return merged




def pc_norm_text(value: str | None) -> str:
    value = html.unescape(str(value or ''))
    value = re.sub(r'(?is)<(script|style).*?>.*?</\1>', ' ', value)
    value = re.sub(r'(?i)<br\s*/?>', '\n', value)
    value = re.sub(r'(?i)</(p|div|tr|td|th|li|h1|h2|h3|h4|table)>', '\n', value)
    value = re.sub(r'<[^>]+>', ' ', value)
    value = html.unescape(value)
    value = value.replace('\xa0', ' ')
    value = re.sub(r'[ \t\r\f\v]+', ' ', value)
    value = re.sub(r'\n\s*\n+', '\n', value)
    return value.strip()


def pc_collect_message_text(msg) -> tuple[str, str, str]:
    """Return subject, html, and a very forgiving text dump for Pokemon Center parsing."""
    subject = decode_str(msg.get('Subject', ''))
    plain = get_email_body(msg)
    html_body = get_email_html(msg)
    if not plain.strip():
        plain = strip_html(html_body)
    raw_extra = ''
    try:
        raw_extra = getattr(msg, '_wrath_raw_text', '') or ''
    except Exception:
        raw_extra = ''
    webview_html = ''
    try:
        webview_html = extract_pokemon_center_webview_html(html_body or '')
    except Exception:
        webview_html = ''
    html_all = (html_body or '') + '\n' + (webview_html or '')
    text = pc_norm_text(subject + '\n' + plain + '\n' + strip_html(html_all) + '\n' + raw_extra)
    return subject, html_all, text


def pc_fallback_image(label: str = 'Pokémon Center') -> str:
    try:
        return pc_svg_thumb(label)
    except Exception:
        return None



def extract_pokemon_center_skus(full_text: str, html_body: str = "") -> list[str]:
    text = pc_norm_text((full_text or "") + "\n" + (html_body or "") + "\n" + strip_html(html_body or ""))
    try:
        if "SKU" not in text:
            webview_html = extract_pokemon_center_webview_html(html_body or "")
            text += "\n" + pc_norm_text(webview_html)
    except Exception:
        pass
    skus = re.findall(r"SKU\s*#\s*:?\s*([0-9]{2}-[0-9]{5}-[0-9]{3})", text, re.IGNORECASE)
    return list(dict.fromkeys(skus))



def _is_pc_meta_line(line: str) -> bool:
    lo = _norm_loose(line)
    return (
        not lo
        or lo.startswith(("sku", "qty", "price", "order subtotal", "sales tax", "shipping", "order total"))
        or lo.startswith(("billing address", "shipping address", "payment & shipping", "order summary"))
        or lo in ["us", "view as webpage"]
        or bool(re.match(r"^\$?\d+(\.\d{2})?$", lo))
    )



def _clean_pc_item_name(name: str) -> str:
    name = clean_text(name or "")
    name = re.sub(r"\s+", " ", name)
    name = re.split(r"\s+SKU\s*#|\s+Qty\s*:|\s+Price\s*:", name, flags=re.IGNORECASE)[0]
    return name.strip(" -–|")










def extract_pokemon_center_status(subject: str, full_text: str = "") -> str:
    """User-requested Pokémon Center status mapping."""
    s = _norm_loose((subject or "") + " " + (full_text or ""))
    if "your package has been delivered" in s or "has been delivered" in s or "delivered items" in s:
        return "✅ Delivered"
    if "your pokemon center order is on its way" in s or "your package has shipped" in s or "on its way" in s:
        return "🚚 On the Way"
    if "thank you for shopping at pokemoncenter.com" in s or "thank you for shopping at pokemoncenter" in s:
        return "🛍️ Order Confirmed"
    return "🛍️ Order Confirmed"


def extract_pokemon_center_order_amounts(full_text: str) -> dict:
    text = clean_text(full_text or "")
    out = {}
    patterns = [
        ("subtotal", r"Order\s+Subtotal\s*:?\s*\$?\s*([0-9,]+(?:\.[0-9]{2})?)"),
        ("tax", r"(?:Sales\s+Tax|Tax)\s*:?\s*\$?\s*([0-9,]+(?:\.[0-9]{2})?)"),
        ("shipping", r"Shipping\s*:?\s*\$?\s*([0-9,]+(?:\.[0-9]{2})?)"),
        ("total", r"Order\s+Total\s*:?\s*\$?\s*([0-9,]+(?:\.[0-9]{2})?)"),
    ]
    for key, pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            out[key] = "$" + m.group(1)
    return out


def extract_pokemon_center_best_email_image(html_body: str, sku: str | None = None) -> str | None:
    """Get the best product image from Pokémon Center/Narvar email HTML."""
    if not html_body:
        return None
    raw = html.unescape(html_body or "")
    imgs = []
    for tag in re.findall(r"<img\b[^>]*>", raw, re.I | re.S):
        m = re.search(r'(?:src|data-src)=["\']([^"\']+)["\']', tag, re.I)
        if not m:
            continue
        url = html.unescape(m.group(1)).strip()
        if not url.startswith("http"):
            continue
        low = url.lower()
        if any(bad in low for bad in [
            "logo", "header", "footer", "icon", "pixel", "tracking", "spacer",
            "blank", "facebook", "twitter", "instagram", "youtube", "pinterest",
            "delivery-pikachu", "banner", "open.aspx", "trackingimg", "template_",
            "social_", "narvar-freighter"
        ]):
            continue
        imgs.append(url)

    if sku:
        sku_norm = str(sku).replace("-", "").lower()
        for url in imgs:
            if sku_norm and sku_norm in url.lower().replace("-", ""):
                return url

    # Narvar delivered emails include a direct DAMRoot product thumbnail.
    for url in imgs:
        low = url.lower()
        if "damroot" in low or "/thumbnail/" in low or "/high/" in low:
            return url

    for url in imgs:
        if any(x in url.lower() for x in ["pokemoncenter.com/images", "product", "catalog", "media"]):
            return url
    return None


def parse_pokemon_center_delivered_items(full_text: str, html_body: str = "") -> list[dict]:
    """Parse Narvar-style delivered emails that do not include SKU labels."""
    text = pc_norm_text((full_text or "") + "\n" + strip_html(html_body or ""))
    m = re.search(
        r"Delivered\s+Items\s+(?P<name>.*?)(?:\s+Quantity\s*:?\s*(?P<qty>[0-9]+))(?P<tail>.*?)(?:CAN'?T\s+FIND|This happens|Contact Us|Terms of Use|$)",
        text,
        re.I | re.S,
    )
    if not m:
        return []

    name = clean_text(m.group("name"))
    name = re.sub(r"\s+", " ", name).strip(" -–|:")
    if not name or not re.search(r"Pok[eé]mon|Pokemon", name, re.I):
        return []

    qty = (m.group("qty") or "").strip() or None
    image_url = extract_pokemon_center_best_email_image(html_body, None)

    sku = None
    if image_url:
        sm = re.search(r"([0-9]{2}-[0-9]{5}-[0-9]{3})", image_url)
        if sm:
            sku = sm.group(1)

    known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku or "", {})
    product_url = known.get("url")
    if known.get("name"):
        name = known["name"]
    if known.get("image_url") and not image_url:
        image_url = known["image_url"]
    if is_pc_placeholder_image(image_url):
        official_img = fetch_pokemon_center_official_image(sku, name, html_body)
        if official_img:
            image_url = image_url_to_data_uri(official_img)

    return [{
        "name": name,
        "sku": sku,
        "qty": qty,
        "price": None,
        "image_url": image_url or pc_fallback_image(name),
        "product_url": product_url,
    }]


def parse_pokemon_center_line_items(full_text: str, html_body: str = "") -> list[dict]:
    """Parse every item row from a Pokemon Center order summary.
    Handles the actual email layout:
        Product name
        SKU #: 10-xxxxx-xxx
        Qty: n
        Price: $x
    """
    text = pc_norm_text((full_text or "") + "\n" + (html_body or "") + "\n" + strip_html(html_body or ""))
    try:
        if "SKU" not in text and "Order Summary" not in text:
            webview_html = extract_pokemon_center_webview_html(html_body or "")
            text += "\n" + pc_norm_text(webview_html)
    except Exception:
        pass

    # Cut down to order-summary area when possible, but do not require it.
    summary = text
    m = re.search(r"Order\s+Summary\s*(.*?)(?:Order\s+Subtotal|Sales\s+Tax|Order\s+Total|The\s+Pok[eé]mon\s+Company|Customer\s+Support|$)", text, re.I | re.S)
    if m:
        summary = m.group(1)

    # Known SKU names always win because Pokemon Center sometimes mangles product text.
    def product_info_for(name: str, sku: str | None):
        known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku or "", {})
        if known.get("name"):
            name = known["name"]
        info = fetch_pokemon_product_info(item_name=name, skus=[sku] if sku else [], html_body=html_body)
        image_url = info.get("image_url") or known.get("image_url") or pc_fallback_image(name)
        return info.get("name") or name, image_url, info.get("product_url") or known.get("url")

    items = []
    seen = set()

    # Main row parser: from product name to SKU, then optional Qty/Price after.
    row_re = re.compile(
        r"(?P<name>(?:Pok[eé]mon|Pokemon)\s+TCG:\s+.*?)(?:\s+SKU\s*#\s*:?\s*(?P<sku>[0-9]{2}-[0-9]{5}-[0-9]{3}))"
        r"(?:\s+Qty\s*:?\s*(?P<qty>[0-9]+))?"
        r"(?:\s+Price\s*:?\s*(?P<price>\$?\s*[0-9,]+(?:\.[0-9]{2})?))?",
        re.I | re.S,
    )
    for mm in row_re.finditer(summary):
        sku = (mm.group("sku") or "").strip()
        if sku in seen:
            continue
        name = clean_text(mm.group("name"))
        # prevent runaway capture if previous row leaked into this one
        name = re.split(r"\s+(?:SKU\s*#|Qty\s*:|Price\s*:|Order\s+Subtotal|Sales\s+Tax)", name, flags=re.I)[0].strip()
        if sku:
            seen.add(sku)
        name, image_url, product_url = product_info_for(name, sku)
        items.append({
            "name": name,
            "sku": sku or None,
            "qty": (mm.group("qty") or "").strip() or None,
            "price": (mm.group("price") or "").replace(" ", "").strip() or None,
            "image_url": image_url,
            "product_url": product_url,
        })

    # Fallback: line-based around every SKU.
    lines = [ln.strip(" -–|\t") for ln in pc_norm_text(summary).split("\n") if ln.strip()]
    for i, line in enumerate(lines):
        sm = re.search(r"SKU\s*#\s*:?\s*([0-9]{2}-[0-9]{5}-[0-9]{3})", line, re.I)
        if not sm:
            continue
        sku = sm.group(1)
        if sku in seen:
            continue
        qty = None
        price = None
        for nxt in lines[i:i+7]:
            q = re.search(r"Qty\s*:?\s*([0-9]+)", nxt, re.I)
            p = re.search(r"Price\s*:?\s*(\$?\s*[0-9,]+(?:\.[0-9]{2})?)", nxt, re.I)
            if q and not qty:
                qty = q.group(1)
            if p and not price:
                price = p.group(1).replace(" ", "")
        name = ""
        # same line before SKU or previous useful line
        before = line[:sm.start()].strip(" -–|:")
        if before and re.search(r"Pok[eé]mon|Pokemon", before, re.I):
            name = before
        if not name:
            for prev in reversed(lines[max(0, i-8):i]):
                if re.search(r"Pok[eé]mon|Pokemon", prev, re.I) and not re.search(r"Pokemon Center|Sincerely|Order|SKU|Qty|Price|Shipping|Billing", prev, re.I):
                    name = prev
                    break
        known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku, {})
        name = known.get("name") or name
        if not name:
            continue
        seen.add(sku)
        name, image_url, product_url = product_info_for(name, sku)
        items.append({
            "name": name,
            "sku": sku,
            "qty": qty,
            "price": price,
            "image_url": image_url,
            "product_url": product_url,
        })

    # Last fallback: known SKUs found anywhere in the block.
    for sku in extract_pokemon_center_skus(text, html_body):
        if sku in seen:
            continue
        known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku, {})
        if not known.get("name"):
            continue
        seen.add(sku)
        name, image_url, product_url = product_info_for(known["name"], sku)
        items.append({"name": name, "sku": sku, "qty": None, "price": None, "image_url": image_url, "product_url": product_url})

    return items



def summarize_pokemon_items(line_items: list[dict]) -> str:
    if not line_items:
        return "Pokémon Center order"

    first = line_items[0].get("name") or "Pokémon Center item"
    if len(line_items) == 1:
        return first

    extra = len(line_items) - 1
    label = "item" if extra == 1 else "items"
    return f"{first} + {extra} more {label}"


def extract_pokemon_center_items(full_text: str, html_body: str = "") -> list[str]:
    parsed = parse_pokemon_center_line_items(full_text, html_body)
    if parsed:
        return [x.get("name") for x in parsed if x.get("name")]

    text = clean_text((full_text or "") + " " + strip_html(html_body or ""))
    patterns = [
        r"Order Summary\s+(.+?)\s+SKU\s*#\s*:?\s*[0-9]{2}-[0-9]{5}-[0-9]{3}",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+SKU\s*#",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+Qty\s*:",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+Price\s*:",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if m:
            item = _clean_pc_item_name(m.group(1))
            if 8 <= len(item) <= 220:
                return [item]

    return []


def extract_pokemon_center_items(full_text: str, html_body: str = "") -> list[str]:
    # Prefer line-based HTML parsing because Pokémon Center splits product name / SKU / Qty / Price into table rows.
    lines = html_to_text_lines(html_body)
    if not lines:
        lines = [ln.strip() for ln in re.split(r"\s{2,}|\n+", clean_text(full_text or "")) if ln.strip()]

    items = []
    for i, line in enumerate(lines):
        if not re.search(r"(Pok[eé]mon|Pokemon)\s+TCG\s*:", line, re.IGNORECASE):
            continue

        parts = [line]
        # Merge continuation lines until SKU/Qty/Price or another product begins.
        for nxt in lines[i + 1:i + 5]:
            if _is_pc_meta_line(nxt):
                break
            if re.search(r"(Pok[eé]mon|Pokemon)\s+TCG\s*:", nxt, re.IGNORECASE):
                break
            parts.append(nxt)

        item = clean_text(" ".join(parts))
        item = re.split(r"\s+SKU\s*#|\s+Qty\s*:|\s+Price\s*:", item, flags=re.IGNORECASE)[0]
        item = re.sub(r"\s+", " ", item).strip(" -–|")
        if 8 <= len(item) <= 220 and item not in items:
            items.append(item)

    if items:
        return items

    # Fallback regex around Order Summary -> SKU.
    text = clean_text((full_text or "") + " " + strip_html(html_body or ""))
    patterns = [
        r"Order Summary\s+(.+?)\s+SKU\s*#\s*:?\s*[0-9]{2}-[0-9]{5}-[0-9]{3}",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+SKU\s*#",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+Qty\s*:",
        r"((?:Pok[eé]mon|Pokemon)\s+TCG:.+?)\s+Price\s*:",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if m:
            item = clean_text(m.group(1))
            item = re.split(r"\s+SKU\s*#|\s+Qty\s*:|\s+Price\s*:", item, flags=re.IGNORECASE)[0]
            item = re.sub(r"\s+", " ", item).strip(" -–|")
            if 8 <= len(item) <= 220:
                return [item]

    return []


def extract_pokemon_center_item(full_text: str, html_body: str = "") -> str | None:
    items = extract_pokemon_center_items(full_text, html_body)
    return items[0] if items else None



def extract_pokemon_center_address(full_text: str, html_body: str = "") -> str | None:
    webview_html = ""
    text = clean_text((full_text or "") + " " + strip_html(html_body or ""))
    if "Shipping Address" not in text:
        try:
            webview_html = extract_pokemon_center_webview_html(html_body or "")
            text = clean_text(text + " " + strip_html(webview_html))
        except Exception:
            pass

    patterns = [
        r"Shipping Address:?\s*(.*?)\s*Order Summary",
        r"Shipping Address:?\s*(.*?)\s*(?:SKU\s*#|Order Total|Payment & Shipping|Billing Address)",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if m:
            addr = clean_pokemon_address_text(m.group(1))
            if addr:
                return addr

    # HTML fallback around visible headings
    raw = (html_body or "") + "\n" + (webview_html or "")
    m = re.search(r"Shipping Address.*?(?:</h\d>|</strong>|</b>|</td>)(.*?)(?:Order Summary|Billing Address|SKU\s*#)", raw, re.I | re.S)
    if m:
        addr = clean_pokemon_address_text(m.group(1))
        if addr:
            return addr

    return None



def slugify_product_name(name: str) -> str:
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    name = name.lower().replace("&", "and")
    name = re.sub(r"[^a-z0-9]+", "-", name)
    return name.strip("-")


def extract_pokemon_center_product_links(html_body: str) -> list[str]:
    if not html_body:
        return []
    links = re.findall(r'<a[^>]+href=["\']([^"\']+)["\']', html.unescape(html_body), re.IGNORECASE)
    out = []
    for href in links:
        href = html.unescape(href).strip()
        if not href:
            continue
        low = href.lower()
        if "pokemoncenter.com" in low and any(x in low for x in ["/product/", "/products/"]):
            out.append(href)
    return list(dict.fromkeys(out))


def pokemon_product_url_candidates(item_name: str | None = None, skus: list[str] | None = None, html_body: str = "") -> list[str]:
    urls = []
    skus = skus or []

    for link in extract_pokemon_center_product_links(html_body):
        urls.append(link)

    for sku in skus:
        info = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku)
        if info and info.get("url"):
            urls.append(info["url"])

        if item_name:
            urls.append(f"https://www.pokemoncenter.com/product/{sku}/{slugify_product_name(item_name)}")
        urls.append(f"https://www.pokemoncenter.com/product/{sku}")

    if item_name:
        urls.append(f"https://www.pokemoncenter.com/search/{quote_plus(item_name)}")
        urls.append(f"https://www.pokemoncenter.com/search/{quote_plus(item_name.replace('Pokémon', 'Pokemon'))}")

    # Dedupe while preserving order.
    return list(dict.fromkeys([u for u in urls if u]))


def extract_image_from_product_page(html_page: str, base_url: str) -> str | None:
    if not html_page:
        return None

    patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'"image"\s*:\s*"([^"]+)"',
        r'"imageUrl"\s*:\s*"([^"]+)"',
        r'"image_url"\s*:\s*"([^"]+)"',
        r'"url"\s*:\s*"([^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"',
    ]

    candidates = []
    for pattern in patterns:
        candidates += re.findall(pattern, html_page, re.IGNORECASE)

    # Also catch raw CDN image URLs in scripts.
    candidates += re.findall(r'https?://[^"\'>\s]+(?:jpg|jpeg|png|webp)[^"\'>\s]*', html_page, re.IGNORECASE)

    for img in candidates:
        img = html.unescape(img).replace("\\u002F", "/").replace("\\/", "/").strip()
        if not img:
            continue
        img = urljoin(base_url, img)
        low = img.lower()
        if any(bad in low for bad in [
            "logo", "icon", "pixel", "tracking", "spacer", "blank",
            "facebook", "twitter", "instagram", "youtube", "pinterest",
            "header", "footer", "banner", "delivery-pikachu"
        ]):
            continue
        if any(good in low for good in ["pokemon", "product", "catalog", "media", "image", "tcg", "center"]):
            return img

    return None


def extract_title_from_product_page(html_page: str) -> str | None:
    if not html_page:
        return None

    title_patterns = [
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']',
        r'"name"\s*:\s*"([^"]+)"',
        r"<title[^>]*>(.*?)</title>",
    ]
    for pattern in title_patterns:
        m = re.search(pattern, html_page, re.IGNORECASE | re.DOTALL)
        if m:
            title = clean_text(html.unescape(m.group(1)))
            title = re.sub(r"\s*\|\s*Pokémon Center.*$", "", title, flags=re.IGNORECASE)
            title = re.sub(r"\s*-\s*Pokémon Center.*$", "", title, flags=re.IGNORECASE)
            if "pokemoncenter" not in title.lower() and 5 <= len(title) <= 220:
                return title
    return None







POKEMON_CENTER_IMAGE_CACHE_FILE = "pokemon_center_image_cache.json"


POKEMON_CENTER_MANUAL_IMAGES = {
    # Pokémon Center order emails do not contain product images.
    # PokemonCenter.com blocks direct scraping often, so these are fast fallback product images.
    # Update/add SKUs here when needed.
    "10-10416-112": {
        "name": "Pokémon TCG: Mega Evolution-Pitch Black Pokémon Center Elite Trainer Box",
        "image_url": "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Pokemon-Center-Elite-Trainer-Box-Front.jpg",
    },
    "10-10425-120": {
        "name": "Pokémon TCG: Mega Evolution-Pitch Black Booster Display Box (36 Packs)",
        "image_url": "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Booster-Box-Front.jpg",
    },
}




def pokemon_center_manual_image_for_sku(sku: str | None, name: str | None = None) -> str | None:
    sku = str(sku or "").strip()
    data = POKEMON_CENTER_MANUAL_IMAGES.get(sku) or {}
    if data.get("image_url"):
        return data.get("image_url")

    low = clean_text(name or "").lower()
    if "pitch black" in low and ("elite trainer" in low or "pokemon center" in low):
        return "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Pokemon-Center-Elite-Trainer-Box-Front.jpg"
    if "pitch black" in low and ("booster display" in low or "booster box" in low or "36 packs" in low):
        return "https://cdn.shopify.com/s/files/1/0916/7424/7510/files/Pitch-Black-Booster-Box-Front.jpg"
    return None


def pokemon_center_manual_name_for_sku(sku: str | None) -> str | None:
    sku = str(sku or "").strip()
    data = POKEMON_CENTER_MANUAL_IMAGES.get(sku) or {}
    return data.get("name")


def load_pokemon_center_image_cache() -> dict:
    try:
        p = local_file(POKEMON_CENTER_IMAGE_CACHE_FILE)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_pokemon_center_image_cache(cache: dict) -> None:
    try:
        local_file(POKEMON_CENTER_IMAGE_CACHE_FILE).write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def is_pc_placeholder_image(url: str | None) -> bool:
    s = str(url or "").strip().lower()
    return (not s) or s.startswith("data:image/svg") or "pkmn" in s and s.startswith("data:image/svg")


def pokemon_center_product_url(sku: str | None, name: str | None = None) -> str | None:
    sku = str(sku or "").strip()
    if not sku:
        return None
    known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku) or {}
    if known.get("url"):
        return known["url"]
    if name:
        return f"https://www.pokemoncenter.com/product/{sku}/{slugify_product_name(name)}"
    return f"https://www.pokemoncenter.com/product/{sku}"


def pokemoncenter_official_image_urls_from_page(html_page: str, base_url: str) -> list[str]:
    if not html_page:
        return []
    candidates = []

    patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'"image"\s*:\s*"([^"]+)"',
        r'"imageUrl"\s*:\s*"([^"]+)"',
        r'"image_url"\s*:\s*"([^"]+)"',
        r'"large"\s*:\s*"([^"]+)"',
        r'"thumbnail"\s*:\s*"([^"]+)"',
        r'https?://[^"\'>\s]+pokemoncenter\.com/images/DAMRoot/[^"\'>\s]+',
        r'https?://[^"\'>\s]+/images/DAMRoot/[^"\'>\s]+',
    ]
    for pat in patterns:
        for val in re.findall(pat, html_page, re.I | re.S):
            if isinstance(val, tuple):
                val = val[0]
            val = html.unescape(str(val)).replace("\\u002F", "/").replace("\\/", "/").strip()
            if val:
                candidates.append(urljoin(base_url, val))

    clean = []
    for url in candidates:
        low = url.lower()
        if any(bad in low for bad in ["logo", "icon", "pixel", "tracking", "spacer", "blank", "banner", "facebook", "twitter", "instagram", "youtube"]):
            continue
        if "pokemoncenter.com" in low and ("/images/damroot/" in low or "/product/" in low or low.endswith((".jpg", ".jpeg", ".png", ".webp"))):
            clean.append(url)
    return list(dict.fromkeys(clean))


def validate_image_url(url: str | None, timeout: float = 1.5) -> str | None:
    if not url:
        return None
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/121 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Referer": "https://www.pokemoncenter.com/",
        }
        r = requests.get(url, headers=headers, timeout=timeout, stream=True, allow_redirects=True)
        ctype = (r.headers.get("content-type") or "").lower()
        if r.status_code < 400 and ("image" in ctype or url.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
            return r.url
    except Exception:
        return None
    return None


def official_damroot_candidates_for_sku(sku: str, name: str | None = None) -> list[str]:
    """Generate official PokemonCenter DAMRoot image guesses.

    PokemonCenter images usually look like:
    https://www.pokemoncenter.com/images/DAMRoot/High/100xx/P#####_<SKU>_01.jpg

    We only try a small targeted range around current TCG asset ids and cache the first hit.
    """
    sku = str(sku or "").strip()
    if not sku:
        return []

    # Known direct patterns for common recent PC items can be added here.
    exact = {
        # These are left as candidate probes. The finder validates them before use.
        "10-10416-112": [],
        "10-10425-120": [],
    }

    urls = []
    for u in exact.get(sku, []):
        urls.append(u)

    # Try common DAMRoot folders and a targeted product-id window.
    # 10-10193-102 used P10347, so 10-104xx products are usually later P10xxx ids.
    folders = ["10035", "10025", "10045", "10015", "10005"]
    for pid in range(10300, 10880):
        for folder in folders:
            urls.append(f"https://www.pokemoncenter.com/images/DAMRoot/High/{folder}/P{pid}_{sku}_01.jpg")
            urls.append(f"https://www.pokemoncenter.com/images/DAMRoot/Thumbnail/{folder}/P{pid}_{sku}_01.jpg")
    return urls


def fetch_pokemon_center_official_image(sku: str | None, item_name: str | None = None, html_body: str = "") -> str | None:
    """Fast product image lookup.

    First use the manual SKU map. Then try PokemonCenter.com product/search pages quickly.
    Do NOT brute-force thousands of DAMRoot URLs because that makes Run Sync look stuck.
    Results are cached in pokemon_center_image_cache.json.
    """
    sku = str(sku or "").strip()
    name = clean_text(item_name or "")
    cache_key = sku or name.lower()
    if not cache_key:
        return None

    manual = pokemon_center_manual_image_for_sku(sku, name)
    if manual:
        return manual

    cache = load_pokemon_center_image_cache()
    cached = cache.get(cache_key)
    if cached and not is_pc_placeholder_image(cached):
        return cached

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/121 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.pokemoncenter.com/",
    }

    page_urls = []
    purl = pokemon_center_product_url(sku, name)
    if purl:
        page_urls.append(purl)
    if sku:
        page_urls.append(f"https://www.pokemoncenter.com/product/{sku}")
        page_urls.append(f"https://www.pokemoncenter.com/search/{quote_plus(sku)}")
    if name:
        page_urls.append(f"https://www.pokemoncenter.com/search/{quote_plus(name)}")
        page_urls.append(f"https://www.pokemoncenter.com/search/{quote_plus(name.replace('Pokémon', 'Pokemon'))}")

    for url in list(dict.fromkeys(page_urls)):
        try:
            resp = requests.get(url, timeout=2.5, headers=headers, allow_redirects=True)
            if resp.status_code >= 400 or not resp.text:
                continue
            for img in pokemoncenter_official_image_urls_from_page(resp.text, resp.url):
                valid = validate_image_url(img, timeout=1.5)
                if valid:
                    cache[cache_key] = valid
                    if sku:
                        cache[sku] = valid
                    save_pokemon_center_image_cache(cache)
                    return valid
        except Exception:
            continue

    # No brute-force DAMRoot scanning. It was too slow and made sync appear stuck.
    return None


def fetch_pokemon_product_info(item_name: str | None = None, skus: list[str] | None = None, html_body: str = "") -> dict:
    info = {"name": None, "image_url": None, "product_url": None}
    skus = [s for s in (skus or []) if s]

    for sku in skus:
        known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku)
        if known:
            info["name"] = info["name"] or known.get("name")
            info["image_url"] = info["image_url"] or known.get("image_url")
            info["product_url"] = info["product_url"] or known.get("url")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/121 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    for url in pokemon_product_url_candidates(item_name, skus, html_body)[:8]:
        try:
            resp = requests.get(url, timeout=6, headers=headers, allow_redirects=True)
            if resp.status_code >= 400 or not resp.text:
                continue
            title = extract_title_from_product_page(resp.text)
            img = extract_image_from_product_page(resp.text, resp.url)
            if title and not info["name"]:
                info["name"] = title
            if img and (not info["image_url"] or str(info["image_url"]).startswith("data:image/svg")):
                info["image_url"] = img
            if (title or img) and not info["product_url"]:
                info["product_url"] = resp.url
            if info["name"] and info["image_url"]:
                break
        except Exception:
            continue

    for sku in skus:
        known = KNOWN_POKEMON_CENTER_PRODUCTS.get(sku)
        if known:
            info["name"] = info["name"] or known.get("name")
            info["image_url"] = info["image_url"] or known.get("image_url")
            info["product_url"] = info["product_url"] or known.get("url")

    # Fast manual SKU fallback before slow page lookup.
    for sku in skus:
        manual_img = pokemon_center_manual_image_for_sku(sku, info.get("name") or item_name)
        manual_name = pokemon_center_manual_name_for_sku(sku)
        if manual_img and is_pc_placeholder_image(info.get("image_url")):
            info["image_url"] = manual_img
        if manual_name and (not info.get("name") or "Pokémon TCG" in str(info.get("name", ""))):
            info["name"] = info.get("name") or manual_name

    # If the email had no image and known map only gave a placeholder,
    # try the real PokemonCenter.com product page / official DAMRoot image.
    if is_pc_placeholder_image(info.get("image_url")):
        for sku in skus:
            official_img = fetch_pokemon_center_official_image(sku, info.get("name") or item_name, html_body)
            if official_img:
                info["image_url"] = official_img
                break
        if is_pc_placeholder_image(info.get("image_url")) and item_name:
            official_img = fetch_pokemon_center_official_image(None, info.get("name") or item_name, html_body)
            if official_img:
                info["image_url"] = official_img

    if info.get("image_url"):
        info["image_url"] = image_url_to_data_uri(info["image_url"])
    return info



def fetch_og_image(url: str) -> str | None:
    try:
        resp = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code >= 400:
            return None
        return extract_image_from_product_page(resp.text, resp.url)
    except Exception:
        return None



def extract_pokemon_center_webview_links(html_body: str) -> list[str]:
    """Grab hosted-email / view-as-webpage links from Pokémon Center emails."""
    if not html_body:
        return []
    body = html.unescape(html_body)
    links = []

    # Prefer anchors whose visible text says view as webpage.
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', body, re.IGNORECASE | re.DOTALL):
        href = html.unescape(m.group(1)).strip()
        label = _norm_loose(strip_html(m.group(2)))
        low = href.lower()
        if 'view as webpage' in label or 'view online' in label or 'view in browser' in label:
            links.append(href)
        elif ('pokemon' in low or 'em.pokemon.com' in low) and any(x in low for x in ['view', 'web', 'email', 'e2ma', 'click']):
            links.append(href)

    # Fallback: any Pokémon/marketing links that might redirect to hosted order content.
    for href in re.findall(r'https?://[^"\'<>\s]+', body, re.IGNORECASE):
        low = href.lower()
        if ('pokemon' in low or 'em.pokemon.com' in low) and any(x in low for x in ['view', 'web', 'email', 'click']):
            links.append(html.unescape(href).strip())

    return list(dict.fromkeys([x for x in links if x.startswith('http')]))[:4]


_POKEMON_WEBVIEW_CACHE = {}


def extract_pokemon_center_webview_html(html_body: str) -> str:
    """Fetch view-as-webpage HTML when the email itself hides item rows."""
    parts = []
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/121 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    }
    for url in extract_pokemon_center_webview_links(html_body):
        if url in _POKEMON_WEBVIEW_CACHE:
            cached = _POKEMON_WEBVIEW_CACHE[url]
            if cached:
                parts.append(cached)
            continue
        try:
            resp = requests.get(url, timeout=2.5, headers=headers, allow_redirects=True)
            if resp.status_code < 400 and resp.text:
                _POKEMON_WEBVIEW_CACHE[url] = resp.text
                parts.append(resp.text)
            else:
                _POKEMON_WEBVIEW_CACHE[url] = ''
        except Exception:
            _POKEMON_WEBVIEW_CACHE[url] = ''
    return '\n'.join(parts)


def image_url_to_data_uri(url: str | None) -> str | None:
    """Download an image and convert it to a data URI so the browser does not hotlink-block it."""
    if not url or str(url).startswith("data:image"):
        return url
    try:
        resp = requests.get(
            url,
            timeout=8,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                "Referer": "https://www.pokemoncenter.com/",
            },
        )
        if resp.status_code >= 400 or not resp.content:
            return url
        content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if not content_type.startswith("image/"):
            low = url.lower()
            if low.endswith(".png"):
                content_type = "image/png"
            elif low.endswith(".jpg") or low.endswith(".jpeg"):
                content_type = "image/jpeg"
            elif low.endswith(".webp"):
                content_type = "image/webp"
            else:
                return url
        data = base64.b64encode(resp.content).decode("ascii")
        return f"data:{content_type};base64,{data}"
    except Exception:
        return url


def extract_pokemon_center_image(html_body: str, item_name: str | None = None, skus: list[str] | None = None) -> str | None:
    skus = skus or []

    # 1) Try real images already in the email HTML.
    if html_body:
        html_unescaped = html.unescape(html_body)
        candidates = re.findall(r'<img[^>]+(?:src|data-src)=["\']([^"\']+)["\'][^>]*>', html_unescaped, re.IGNORECASE)
        candidates += re.findall(r'(https?://[^"\'>\s]+(?:jpg|jpeg|png|webp)[^"\'>\s]*)', html_unescaped, re.IGNORECASE)

        cleaned = []
        for img in candidates:
            img = html.unescape(img).strip()
            if not img.startswith("http"):
                continue
            low = img.lower()
            if any(bad in low for bad in [
                "logo", "header", "footer", "icon", "pixel", "tracking",
                "spacer", "blank", "facebook", "twitter", "instagram",
                "youtube", "pinterest", "delivery-pikachu", "email", "banner"
            ]):
                continue
            cleaned.append(img)

        for sku in skus:
            sku_key = sku.replace("-", "")
            for img in cleaned:
                if sku_key in img.lower().replace("-", ""):
                    return img

        for img in cleaned:
            low = img.lower()
            if any(word in low for word in ["product", "products", "catalog", "media", "tcg", "pokemoncenter", "pokemon"]):
                return img

    # 2) If email images are blank/generic, fetch the Pokémon Center product page by SKU/item name.
    site_info = fetch_pokemon_product_info(item_name=item_name, skus=skus, html_body=html_body)
    if site_info.get("image_url"):
        return site_info["image_url"]

    return None





def make_forced_pokemon_order(msg, retailer: dict) -> dict:
    subject = decode_str(msg.get("Subject", ""))
    body = get_email_body(msg)
    html_body = get_email_html(msg)
    if not body.strip():
        body = strip_html(html_body)

    webview_html = extract_pokemon_center_webview_html(html_body or "")
    full_text = clean_text(subject + "\n" + body + "\n" + strip_html(html_body) + "\n" + strip_html(webview_html))
    explicit_order = extract_pokemon_center_order_number(full_text, html_body + "\n" + webview_html)

    msg_id = (msg.get("Message-ID") or msg.get("Date") or subject or "pokemon-center-order").strip()
    safe_id = re.sub(r"[^A-Za-z0-9]+", "", msg_id)[-16:] or datetime.now().strftime("%Y%m%d%H%M")
    source_id = f"email-{safe_id}"

    line_items = parse_pokemon_center_line_items(full_text, html_body + "\n" + webview_html)
    item = summarize_pokemon_items(line_items) if line_items else pokemon_fallback_item_name_from_subject(subject)
    item_names = [x.get("name") for x in line_items if isinstance(x, dict) and x.get("name")]
    skus = extract_pokemon_center_skus(full_text, html_body + "\n" + webview_html)
    address = extract_pokemon_center_address(full_text, html_body + "\n" + webview_html)

    site_info = fetch_pokemon_product_info(item_name=item_names[0] if item_names else item, skus=skus[:1], html_body=html_body + "\n" + webview_html)
    image_url = (line_items[0].get("image_url") if line_items else None) or extract_pokemon_center_image(html_body + "\n" + webview_html, item_names[0] if item_names else item, skus[:1]) or site_info.get("image_url") or extract_product_image(html_body, retailer.get("name", "Pokémon Center"))
    product_url = (line_items[0].get("product_url") if line_items else None) or site_info.get("product_url")

    status = extract_pokemon_center_status(subject, full_text)

    date_str = msg.get("Date", "")
    try:
        from email.utils import parsedate_to_datetime
        order_date = parsedate_to_datetime(date_str).strftime("%b %d, %Y %I:%M %p")
    except Exception:
        order_date = date_str

    order_number = explicit_order or "No order # found"

    return {
        "retailer": "Pokémon Center",
        "emoji": retailer.get("emoji", "🎮"),
        "color": retailer.get("color", 0x7C3AED),
        "subject": subject,
        "order_number": order_number,
        "source_id": source_id,
        "tracking_numbers": [],
        "address": address,
        "status": status,
        "date": order_date,
        "image_url": image_url,
        "product_url": product_url,
        "item_name": item,
        "items": line_items,
        "sku": ", ".join(skus) if skus else None,
    }






def fetch_new_emails(mail: imaplib.IMAP4_SSL, since_days: int = 1, retailer_names: list[str] | None = None):
    """Fetch candidate emails from Gmail All Mail only.

    Gmail groups/forwards/order emails weirdly. INBOX can miss messages inside stacked
    conversations, so WrathShip now uses Gmail's All Mail folder as the main source.

    If the connected IMAP account does not expose an All Mail folder, it falls back to INBOX
    so custom/non-Gmail IMAP accounts do not completely break.
    """
    since_days = max(int(since_days or 1), 1)
    since_date = (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")

    selected_retailers = None
    if retailer_names:
        selected_retailers = {str(name).strip().lower() for name in retailer_names if str(name).strip()}

    pokemon_selected = (not selected_retailers) or ("pokémon center" in selected_retailers) or ("pokemon center" in selected_retailers)
    only_pokemon_selected = bool(selected_retailers and pokemon_selected and len(selected_retailers) == 1)

    def quote_folder(folder: str) -> str:
        folder = str(folder or "").strip()
        if folder.startswith('"') and folder.endswith('"'):
            return folder
        if " " in folder or "/" in folder or "[" in folder or "]" in folder:
            return f'"{folder}"'
        return folder

    def list_mailboxes() -> list[str]:
        boxes = []
        try:
            status, data = mail.list()
            if status == "OK" and data:
                for raw in data:
                    line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
                    quoted = re.findall(r'"([^"]+)"', line)
                    if quoted:
                        boxes.append(quoted[-1])
                    else:
                        parts = line.split()
                        if parts:
                            boxes.append(parts[-1].strip('"'))
        except Exception:
            pass
        return boxes

    # Main change: use All Mail ONLY, not INBOX + All Mail.
    boxes = list_mailboxes()
    folders = []
    for candidate in boxes + ["[Gmail]/All Mail", "[Google Mail]/All Mail", "All Mail"]:
        low = candidate.lower()
        if ("all mail" in low or "\\all" in low) and candidate not in folders:
            folders.append(candidate)

    # Safety fallback for non-Gmail/custom IMAP accounts that do not expose All Mail.
    if not folders:
        folders = ["INBOX"]

    retailers_to_search = [
        r for r in RETAILERS
        if not selected_retailers or r.get("name", "").strip().lower() in selected_retailers
    ]

    emails = []
    seen_msg_ids = set()
    seen_fallbacks = set()

    def add_search_ids(query: str, ids: set):
        try:
            status, data = mail.search(None, query)
            if status == "OK" and data and data[0]:
                ids.update(data[0].split())
        except Exception:
            pass

    for folder in folders:
        try:
            status, _ = mail.select(quote_folder(folder), readonly=True)
            if status != "OK":
                continue
        except Exception:
            continue

        ids = set()

        # Fast targeted search. The old Pokémon Center path searched EVERY All Mail
        # message in the date window, which could hang for minutes on large inboxes.
        for retailer in retailers_to_search:
            for sender in retailer.get("senders", []):
                add_search_ids(f'(FROM "{sender}" SINCE "{since_date}")', ids)

            if retailer.get("name") == "Pokémon Center":
                # Keep this small and targeted. These are the exact PC subject/body phrases
                # we need for confirmed / on-the-way / delivered.
                for term in [
                    "Thank you for shopping at PokemonCenter.com",
                    "Your Pokemon Center order is on its way",
                    "Your Pokémon Center order is on its way",
                    "Your package has been delivered",
                    "Order Number",
                    "SKU #",
                    "Order Summary",
                    "PokemonCenter.com",
                ]:
                    add_search_ids(f'(SUBJECT "{term}" SINCE "{since_date}")', ids)
                    add_search_ids(f'(TEXT "{term}" SINCE "{since_date}")', ids)

            if retailer.get("name") == "Crunchyroll":
                # Crunchyroll shipped emails often have blank order/tracking fields but use this subject/body.
                for term in [
                    "Items from Order",
                    "Just Shipped",
                    "Your Order is on the Move",
                    "Your anime haul is headed your way",
                    "Track Your Order",
                    "Tracking will be available within 24 hours",
                ]:
                    add_search_ids(f'(SUBJECT "{term}" SINCE "{since_date}")', ids)
                    add_search_ids(f'(TEXT "{term}" SINCE "{since_date}")', ids)

        def _imap_id_num(x):
            try:
                return int(x.decode(errors="ignore") if isinstance(x, bytes) else str(x))
            except Exception:
                return 0

        candidate_ids = sorted(ids, key=_imap_id_num, reverse=True)
        max_sync_candidate_emails = get_max_sync_candidate_emails()
        if max_sync_candidate_emails and len(candidate_ids) > max_sync_candidate_emails:
            candidate_ids = candidate_ids[:max_sync_candidate_emails]

        for eid in candidate_ids:
            try:
                status, msg_data = mail.fetch(eid, "(RFC822)")
                if status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue

                raw = msg_data[0][1]
                msg = email.message_from_bytes(raw)
                try:
                    msg._wrath_raw_text = raw.decode("utf-8", errors="replace")
                except Exception:
                    msg._wrath_raw_text = ""

                if not email_is_within_days(msg, since_days):
                    continue

                message_id = (msg.get("Message-ID") or "").strip()
                fallback_id = f"{folder}:{eid.decode(errors='ignore') if isinstance(eid, bytes) else str(eid)}"

                if message_id:
                    if message_id in seen_msg_ids:
                        continue
                    seen_msg_ids.add(message_id)
                else:
                    if fallback_id in seen_fallbacks:
                        continue
                    seen_fallbacks.add(fallback_id)

                if selected_retailers:
                    matched = identify_retailer(msg)
                    matched_name = matched.get("name", "").strip().lower() if matched else ""
                    if matched_name in selected_retailers:
                        emails.append(msg)
                    elif pokemon_selected and looks_like_pokemon_email(msg):
                        emails.append(msg)
                    else:
                        continue
                else:
                    emails.append(msg)
            except Exception:
                continue

    return emails



def identify_retailer(msg) -> dict | None:
    sender = decode_str(msg.get("From", "")).lower()
    subject = decode_str(msg.get("Subject", "")).lower()

    blocked_keywords = [
        "password", "reset password", "password change", "login",
        "verification code", "security alert", "account update",
        "two-factor", "2fa"
    ]
    if any(word in subject for word in blocked_keywords):
        return None

    matched_retailer = None
    for retailer in RETAILERS:
        for pattern in retailer.get("senders", []):
            if pattern.lower() in sender:
                matched_retailer = retailer
                break
        if matched_retailer:
            break

    # Pokémon Center can appear in the subject/body of forwarded emails instead of From.
    if not matched_retailer and ("pokemoncenter" in subject or "pokemon center" in subject or "pokémon center" in subject):
        matched_retailer = next((r for r in RETAILERS if r.get("name") == "Pokémon Center"), None)

    if not matched_retailer:
        return None

    order_keywords = [
        "order confirmed", "order confirmation", "order #", "your order",
        "order no.", "has shipped", "just shipped", "items from order", "shipped",
        "shipping update", "tracking number",
        "out for delivery", "delivered", "thanks for shopping",
        "thank you for shopping", "on its way", "working on your order",
        "order is on its way", "order will arrive", "order details",
        "confirmation details", "items have arrived", "get ready for something special",
        "about to ship", "thanks for ordering"
    ]

    subject_orderish = any(word in subject for word in order_keywords) or bool(re.search(r"\byour\b.*\border\b", subject))

    if matched_retailer.get("name") == "Pokémon Center":
        # Do not require an order number in the subject. Pokémon Center confirmations often hide it.
        return matched_retailer

    if subject_orderish or matched_retailer.get("name") == "Best Buy":
        return matched_retailer

    return None



def parse_order_info(msg, retailer: dict) -> dict:
    subject = decode_str(msg.get("Subject", ""))
    body = get_email_body(msg)
    html_body = get_email_html(msg)

    if not body.strip():
        body = strip_html(html_body)

    webview_html = ""
    if retailer.get("name") == "Pokémon Center":
        webview_html = extract_pokemon_center_webview_html(html_body or "")

    full_text = clean_text(subject + "\n" + body + "\n" + strip_html(html_body) + "\n" + strip_html(webview_html))
    combined_html = (html_body or "") + "\n" + (webview_html or "")
    image_url = extract_product_image(combined_html, retailer["name"])

    msg_id = (msg.get("Message-ID") or msg.get("Date") or subject or "").strip()
    safe_source = re.sub(r"[^A-Za-z0-9]+", "", msg_id)[-16:] or datetime.now().strftime("%Y%m%d%H%M")
    source_id = f"email-{safe_source}"

    order_number = None
    if retailer.get("name") == "Pokémon Center":
        order_number = extract_pokemon_center_order_number(full_text, combined_html)
    else:
        for pattern in retailer.get("order_re", []):
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                order_number = match.group(1) if match.lastindex else match.group(0)
                break

    tracking_numbers = []
    for pattern in retailer.get("tracking_re", []):
        found = re.findall(pattern, full_text, re.IGNORECASE)
        tracking_numbers.extend(found)
    tracking_numbers = list(set(tracking_numbers))

    address = None
    target_items = []
    target_amounts = {}
    if retailer["name"] == "Target":
        address = extract_target_address(full_text, combined_html)
        target_items = extract_target_items(full_text, combined_html)
        target_amounts = extract_target_amounts(full_text)
        if target_items and target_items[0].get("image_url"):
            image_url = target_items[0].get("image_url")

    crunchy_item_name = None
    crunchy_item_image = None
    crunchy_amounts = {}
    if retailer["name"] == "Crunchyroll":
        addr_match = re.search(r"Shipping Address\s*(.*?)(?:Billing Address|Tel\.|Order Summary)", full_text, re.IGNORECASE | re.DOTALL)
        if addr_match:
            address = clean_text(addr_match.group(1))
        crunchy_item_name = extract_crunchyroll_item_name(full_text, combined_html)
        crunchy_item_image = extract_crunchyroll_product_image(combined_html, crunchy_item_name)
        crunchy_amounts = extract_crunchyroll_amounts(full_text)
        if crunchy_item_image:
            image_url = crunchy_item_image

    item_name = None
    items = []
    product_url = None
    if retailer["name"] == "Target":
        items = target_items
        item_name = summarize_target_items(target_items, subject)
    if retailer["name"] == "Crunchyroll":
        item_name = crunchy_item_name
        if crunchy_item_name:
            items = [{
                "name": crunchy_item_name,
                "sku": None,
                "qty": crunchy_amounts.get("qty"),
                "price": crunchy_amounts.get("price"),
                "amount": crunchy_amounts.get("amount"),
                "image_url": crunchy_item_image,
                "product_url": None,
            }]
    if retailer["name"] == "Pokémon Center":
        line_items = parse_pokemon_center_line_items(full_text, combined_html)
        items = line_items
        item_names = [x.get("name") for x in line_items if isinstance(x, dict) and x.get("name")]
        item_name = summarize_pokemon_items(line_items) if line_items else pokemon_fallback_item_name_from_subject(subject)
        address = extract_pokemon_center_address(full_text, combined_html) or address
        skus = extract_pokemon_center_skus(full_text, combined_html)

        site_info = fetch_pokemon_product_info(item_name=item_names[0] if item_names else item_name, skus=skus[:1], html_body=combined_html)
        product_url = (line_items[0].get("product_url") if line_items else None) or site_info.get("product_url")

        pc_img = (line_items[0].get("image_url") if line_items else None) or extract_pokemon_center_image(combined_html, item_names[0] if item_names else item_name, skus[:1]) or site_info.get("image_url")
        if pc_img:
            image_url = pc_img

        if not order_number:
            order_number = "No order # found"

    status = "Order Confirmed"
    combined = (subject + " " + body).lower()
    if any(w in combined for w in ["delivered", "has been delivered", "package delivered"]):
        status = "✅ Delivered"
    elif any(w in combined for w in ["out for delivery", "out for del"]):
        status = "🚚 Out for Delivery"
    elif any(w in combined for w in ["shipped", "on its way", "in transit", "has shipped"]):
        status = "📬 Shipped"
    elif any(w in combined for w in ["confirm", "received", "placed", "thank you for your order", "thanks for shopping", "thank you for shopping", "working on your order"]):
        status = "🛍️ Order Confirmed"
    elif any(w in combined for w in ["cancel", "cancelled", "refund"]):
        status = "❌ Cancelled / Refund"

    if retailer["name"] == "Target":
        status = extract_target_status(subject, full_text)

    if retailer["name"] == "Crunchyroll":
        cr_text = (subject + " " + full_text).lower()
        is_cr_shipped_template = any(x in cr_text for x in [
            "items from order",
            "your order is on the move",
            "your anime haul is headed your way",
            "tracking will be available within 24 hours",
            "track your order",
        ])
        if ("order confirmation" in cr_text or "officially in the queue" in cr_text or "order no." in cr_text) and not tracking_numbers:
            status = "🛍️ Order Confirmed"
        elif is_cr_shipped_template:
            status = "📬 Shipped"
            if not item_name:
                item_name = "Crunchyroll Shipment"
                items = [{"name": item_name, "qty": None, "price": None, "amount": None, "image_url": image_url, "product_url": None}]
            if not order_number:
                # This specific Crunchyroll email often leaves Order Number / tracking blank.
                # Use a unique pending ID so it can still appear in Orders without creating one giant duplicate row.
                order_number = f"CR-PENDING-{safe_source[-8:].upper()}"

    date_str = msg.get("Date", "")
    try:
        from email.utils import parsedate_to_datetime
        order_date = parsedate_to_datetime(date_str).strftime("%b %d, %Y %I:%M %p")
    except Exception:
        order_date = date_str

    result = {
        "retailer": retailer["name"],
        "emoji": retailer["emoji"],
        "color": retailer["color"],
        "subject": subject,
        "order_number": order_number,
        "source_id": source_id,
        "tracking_numbers": tracking_numbers,
        "address": address,
        "status": status,
        "date": order_date,
        "image_url": image_url,
        "product_url": product_url,
        "item_name": item_name,
    }
    if retailer["name"] == "Target" and target_amounts:
        for _k in ["subtotal", "delivery", "tax", "total"]:
            if target_amounts.get(_k):
                result[_k] = target_amounts.get(_k)
    if retailer["name"] == "Crunchyroll" and crunchy_amounts:
        for _k in ["price", "amount", "discount", "subtotal", "tax", "shipping", "total"]:
            if crunchy_amounts.get(_k):
                result[_k] = crunchy_amounts.get(_k)
    if retailer["name"] == "Pokémon Center":
        skus = extract_pokemon_center_skus(full_text, combined_html)
        if skus:
            result["sku"] = ", ".join(skus)
        if items:
            result["items"] = items
    elif items:
        result["items"] = items
    return result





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

def same_retailer_order(a: dict, b: dict) -> bool:
    def canon(x):
        return str(x or "").lower().replace("é", "e").strip()
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    retailer_a = canon(a.get("retailer"))
    retailer_b = canon(b.get("retailer"))
    if retailer_a != retailer_b:
        return False
    if not relaxed_same_order_number(a.get("order_number"), b.get("order_number")):
        return False
    if retailer_a == "pokemon center":
        line_a = str(a.get("_line_item_id") or a.get("line_item_id") or "").strip()
        line_b = str(b.get("_line_item_id") or b.get("line_item_id") or "").strip()
        if line_a or line_b:
            return bool(line_a and line_b and line_a == line_b)
    return True



def merge_same_order_update(existing: dict, update: dict) -> dict:
    if not isinstance(existing, dict):
        return update
    if not isinstance(update, dict):
        return existing

    merged = dict(existing)

    def is_subject_name(val: str) -> bool:
        low = str(val or "").lower()
        return any(x in low for x in [
            "items have arrived", "get ready for something special",
            "thanks for shopping", "here's your order", "order no.",
            "your package has been delivered", "pokemon center delivery update",
            "pokemon center order update", "thank you for shopping at pokemoncenter"
        ])

    # Newest email updates status/date/subject/tracking, but product info stays real product info.
    for field in ["status", "date", "subject", "source_id", "address", "total", "subtotal", "tax", "delivery"]:
        if update.get(field):
            merged[field] = update[field]

    old_no = str(existing.get("order_number") or "")
    new_no = str(update.get("order_number") or "")
    if len(re.sub(r"\D+", "", new_no)) >= len(re.sub(r"\D+", "", old_no)):
        merged["order_number"] = new_no or old_no
    else:
        merged["order_number"] = old_no or new_no

    for field in ["retailer", "emoji", "color"]:
        if update.get(field):
            merged[field] = update[field]

    tracking = []
    for tn in (existing.get("tracking_numbers") or []) + (update.get("tracking_numbers") or []):
        if tn and tn not in tracking:
            tracking.append(tn)
    merged["tracking_numbers"] = tracking

    old_name = str(existing.get("item_name") or "")
    new_name = str(update.get("item_name") or "")
    if new_name and (not old_name or is_subject_name(old_name) or len(new_name) > len(old_name)):
        merged["item_name"] = new_name
    elif old_name:
        merged["item_name"] = old_name

    for field in ["image_url", "product_url", "sku"]:
        if update.get(field):
            merged[field] = update[field]
        elif existing.get(field):
            merged[field] = existing[field]

    if update.get("items"):
        merged["items"] = update["items"]
    elif existing.get("items"):
        merged["items"] = existing["items"]

    if update.get("_last_synced_at"):
        merged["_last_synced_at"] = update["_last_synced_at"]

    return merged



def pokemon_center_line_id_from_item(item: dict, index: int) -> str:
    if isinstance(item, dict):
        sku = str(item.get("sku") or item.get("item_sku") or "").strip()
        if sku:
            return sku
        name = clean_text(item.get("name") or item.get("item_name") or "")
        if name:
            return f"line{index+1}-{re.sub(r'[^a-zA-Z0-9]+', '_', name)[:60]}"
    return f"line{index+1}"


def pokemon_center_item_line_total(item: dict) -> str | None:
    if not isinstance(item, dict):
        return None
    amount = item.get("amount") or item.get("total")
    if amount:
        return amount
    m = re.search(r"-?\d+(?:\.\d+)?", str(item.get("price") or "").replace(",", ""))
    if not m:
        return None
    price = float(m.group(0))
    try:
        qty = int(float(str(item.get("qty") or item.get("quantity") or "1").strip() or "1"))
    except Exception:
        qty = 1
    return f"${price * max(qty, 1):.2f}"


def split_pokemon_center_order_lines(order: dict) -> list[dict]:
    """Turn a Pokémon Center order with 2+ items into separate saved order rows, one per item."""
    if not isinstance(order, dict):
        return []
    retailer = str(order.get("retailer") or "").lower().replace("é", "e")
    if retailer != "pokemon center":
        return [order]

    items = [it for it in (order.get("items") or []) if isinstance(it, dict) and str(it.get("name") or it.get("item_name") or "").strip()]
    if len(items) <= 1:
        if len(items) == 1:
            item = dict(items[0])
            line = dict(order)
            line_id = pokemon_center_line_id_from_item(item, 0)
            line["_line_item_id"] = line_id
            line["line_item_id"] = line_id
            line["line_item_index"] = 1
            line["line_item_total"] = 1
            line["item_name"] = item.get("name") or item.get("item_name") or order.get("item_name")
            line["items"] = [item]
            line["quantity"] = item.get("qty") or item.get("quantity") or 1
            if item.get("sku"):
                line["sku"] = item.get("sku")
            if item.get("image_url"):
                line["image_url"] = item.get("image_url")
            if is_pc_placeholder_image(line.get("image_url")):
                official_img = fetch_pokemon_center_official_image(item.get("sku"), line.get("item_name"))
                if official_img:
                    line["image_url"] = image_url_to_data_uri(official_img)
            if item.get("product_url"):
                line["product_url"] = item.get("product_url")
            line_total = pokemon_center_item_line_total(item)
            if line_total:
                line["total"] = line_total
            return [line]
        return [order]

    lines = []
    for idx, item in enumerate(items):
        item = dict(item)
        line = dict(order)
        line_id = pokemon_center_line_id_from_item(item, idx)
        line["_line_item_id"] = line_id
        line["line_item_id"] = line_id
        line["line_item_index"] = idx + 1
        line["line_item_total"] = len(items)
        line["item_name"] = item.get("name") or item.get("item_name") or order.get("item_name")
        line["items"] = [item]
        line["quantity"] = item.get("qty") or item.get("quantity") or 1
        if item.get("sku"):
            line["sku"] = item.get("sku")
        if item.get("image_url"):
            line["image_url"] = item.get("image_url")
        if is_pc_placeholder_image(line.get("image_url")):
            official_img = fetch_pokemon_center_official_image(item.get("sku"), line.get("item_name"))
            if official_img:
                line["image_url"] = image_url_to_data_uri(official_img)
        if item.get("product_url"):
            line["product_url"] = item.get("product_url")
        line_total = pokemon_center_item_line_total(item)
        if line_total:
            line["total"] = line_total
        lines.append(line)
    return lines


def split_existing_pokemon_center_multi_item_orders(orders: dict) -> dict:
    if not isinstance(orders, dict):
        return orders
    out = dict(orders)
    for key, order in list(orders.items()):
        if not isinstance(order, dict):
            continue
        retailer = str(order.get("retailer") or "").lower().replace("é", "e")
        if retailer != "pokemon center":
            continue
        if order.get("_line_item_id") or order.get("line_item_id"):
            continue
        items = [it for it in (order.get("items") or []) if isinstance(it, dict) and str(it.get("name") or it.get("item_name") or "").strip()]
        if len(items) <= 1:
            continue
        order_no = str(order.get("order_number") or "").strip()
        if not order_no:
            continue
        for line in split_pokemon_center_order_lines(order):
            line_id = line.get("_line_item_id") or line.get("line_item_id")
            out[f"Pokémon Center|{order_no}|item:{line_id}"] = line
        out.pop(key, None)
    return out


def make_order_key(order: dict) -> str:
    retailer = str(order.get('retailer','')).strip()
    order_number = str(order.get("order_number") or "").strip()
    if retailer.lower().replace("é", "e") in {"pokemon center", "pokémon center"} and is_real_pokemon_order_number(order_number):
        line_id = str(order.get("_line_item_id") or order.get("line_item_id") or "").strip()
        if line_id:
            return f"{retailer}|{order_number}|item:{line_id}"
        return f"{retailer}|{order_number}"

    tracking_key = "-".join(order.get("tracking_numbers") or [])
    if not order_number or order_number.lower() in {"none", "no order # found", "no order number found"}:
        order_number = str(order.get("source_id") or order.get("date") or order.get("subject") or "").strip()
    return f"{retailer}|{order_number}|{order.get('status','')}|{tracking_key}"



def post_to_discord(order: dict):
    webhook = get_discord_webhook()
    if not webhook:
        return False, "No Discord webhook configured"

    def safe_str(value, fallback="—", limit=900):
        value = str(value or "").strip()
        if not value:
            value = fallback
        value = value.replace("\x00", "")
        return value[:limit]

    carrier_lines = []
    for tn in order.get("tracking_numbers") or []:
        tn = safe_str(tn, "", 80)
        if not tn:
            continue
        carrier = detect_carrier(tn)
        if carrier == "UPS":
            url = f"https://www.ups.com/track?tracknum={tn}"
        elif carrier == "USPS":
            url = f"https://tools.usps.com/go/TrackConfirmAction?tLabels={tn}"
        elif carrier == "FedEx":
            url = f"https://www.fedex.com/fedextrack/?trknbr={tn}"
        else:
            url = None

        line = f"`{tn}` — {carrier}"
        if url:
            line += f" [Track]({url})"
        carrier_lines.append(line)

    title = f"{safe_str(order.get('emoji','📦'), '📦', 8)} {safe_str(order.get('retailer','Order'), 'Order', 60)} — {safe_str(order.get('item_name') or order.get('subject',''), 'Order update', 120)}"
    fields = [
        {"name": "Status", "value": safe_str(order.get("status"), "—", 256), "inline": True},
        {"name": "Date", "value": safe_str(order.get("date"), "—", 256), "inline": True},
    ]
    if order.get("order_number"):
        fields.append({"name": "Order #", "value": f"`{safe_str(order.get('order_number'), '—', 80)}`", "inline": True})
    if carrier_lines:
        fields.append({"name": "Tracking", "value": "\n".join(carrier_lines)[:1000], "inline": False})
    if order.get("address"):
        fields.append({"name": "Ship To", "value": safe_str(order.get("address"), "—", 900), "inline": False})

    embed = {
        "title": title[:256],
        "color": int(order.get("color") or 0x0099FF),
        "fields": fields,
        "footer": {"text": "WrathShip Order Tracker"},
        "timestamp": datetime.utcnow().isoformat(),
    }
    img = str(order.get("image_url") or "").strip()
    # Discord rejects data: images. Only send http(s) thumbnail URLs.
    if img.startswith("http://") or img.startswith("https://"):
        embed["thumbnail"] = {"url": img}

    resp = requests.post(webhook, json={"embeds": [embed]}, timeout=15)
    if resp.status_code not in (200, 204):
        return False, f"Discord webhook error: {resp.status_code} — {resp.text}"
    return True, "Posted to Discord"



def is_real_pokemon_order_number(order_number: str | None) -> bool:
    value = str(order_number or "").strip()
    return bool(re.fullmatch(r"P\d{6,14}", value, flags=re.IGNORECASE))


def pokemon_fallback_item_name_from_subject(subject: str, status: str | None = None) -> str:
    """Readable fallback when Pokémon Center email has a real P order number but no SKU table."""
    lo = _norm_loose(subject or "")
    if "on its way" in lo or "shipped" in lo:
        return "Pokémon Center order update"
    if "delivered" in lo:
        return "Pokémon Center delivery update"
    if "working on your order" in lo or "thank you for shopping" in lo:
        return "Pokémon Center order confirmation"
    return "Pokémon Center order"



def is_bad_pokemon_placeholder_order(order: dict) -> bool:
    if not isinstance(order, dict):
        return False
    retailer = str(order.get("retailer") or "").lower().replace("é", "e")
    if retailer not in {"pokemon center", "pokémon center"}:
        return False

    # Keep real Pokémon Center P-order numbers. Some of those emails do not contain SKU/item rows.
    if is_real_pokemon_order_number(order.get("order_number")):
        return False

    items = order.get("items") or []
    has_item_row = any(isinstance(it, dict) and str(it.get("name") or "").strip() for it in items)
    sku = str(order.get("sku") or "").strip()
    item_name = str(order.get("item_name") or order.get("item") or "").strip()
    generic = (
        not item_name
        or item_name.lower() in {"item name not pulled yet", "pokémon center order", "pokemon center order"}
        or "thank you for shopping" in item_name.lower()
        or "pokemoncenter.com" in item_name.lower()
    )
    return generic and not has_item_row and not sku



def purge_bad_pokemon_placeholders(orders: dict) -> dict:
    return {
        key: val for key, val in (orders or {}).items()
        if not is_bad_pokemon_placeholder_order(val)
    }







def parse_pokemon_center_orders_from_message(msg, retailer: dict) -> list[dict]:
    """Parse Pokémon Center order emails from the raw message.

    Works with:
    - normal Pokémon Center confirmation emails
    - shipped emails
    - Gmail auto-forwarded messages to the master inbox
    - manual forwarded / stacked messages that contain more than one "Order Number: P..." block
    """
    subject, combined_html, combined_text = pc_collect_message_text(msg)

    # Prioritize explicit order-number labels. This avoids grabbing random P-looking IDs.
    explicit_hits = list(re.finditer(r"Order\s*Number\s*:?\s*(P[0-9]{8,14})", combined_text, re.I))
    if explicit_hits:
        order_hits = explicit_hits
    else:
        order_hits = list(re.finditer(r"\b(P[0-9]{8,14})\b", combined_text, re.I))

    if not order_hits:
        return []

    def status_from_block(block: str) -> str:
        return extract_pokemon_center_status(subject, block)

    def date_from_block(block: str) -> str:
        for pat in [
            r"Date\s+Ordered\s*:?\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})",
            r"Placed\s+on\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})",
        ]:
            m = re.search(pat, block, re.I)
            if m:
                return m.group(1).strip()
        try:
            from email.utils import parsedate_to_datetime
            return parsedate_to_datetime(msg.get("Date", "")).strftime("%b %d, %Y %I:%M %p")
        except Exception:
            return msg.get("Date", "")

    def block_for(hit_index: int, hit) -> str:
        # Include the beginning of the individual email block, because shipment emails put
        # Tracking Number BEFORE Order Details / Order Number.
        start = max(0, hit.start() - 4500)
        hello = combined_text.rfind("Hello,", 0, hit.start())
        if hello != -1 and hello > start:
            start = hello

        end = min(len(combined_text), hit.end() + 6500)
        if hit_index + 1 < len(order_hits):
            next_start = order_hits[hit_index + 1].start()
            next_hello = combined_text.rfind("Hello,", hit.end(), next_start)
            if next_hello != -1:
                end = min(end, next_hello)
            else:
                end = min(end, next_start)
        return combined_text[start:end]

    msg_id = (msg.get("Message-ID") or msg.get("Date") or subject or "").strip()
    safe_msg = re.sub(r"[^A-Za-z0-9]+", "", msg_id)[-16:] or datetime.now().strftime("%Y%m%d%H%M")

    orders = []
    seen = set()
    for idx, hit in enumerate(order_hits):
        order_number = hit.group(1).upper()
        if order_number in seen:
            continue
        seen.add(order_number)
        block = block_for(idx, hit)

        items = parse_pokemon_center_line_items(block, combined_html)
        if not items:
            items = parse_pokemon_center_delivered_items(block, combined_html)
        skus = extract_pokemon_center_skus(block, combined_html)
        if not skus and items:
            skus = [it.get("sku") for it in items if it.get("sku")]
        item_name = summarize_pokemon_items(items) if items else pokemon_fallback_item_name_from_subject(subject)
        amounts = extract_pokemon_center_order_amounts(block)

        tracking_numbers = re.findall(r"Tracking\s+Number\s*:?\s*([0-9A-Z]{8,30})", block, re.I)
        fulfillment_ids = re.findall(r"Fulfillment\s+ID\s*:?\s*([0-9A-Z-]{5,30})", block, re.I)
        address = extract_pokemon_center_address(block, block)

        first_img = None
        first_url = None
        if items:
            first_img = items[0].get("image_url")
            first_url = items[0].get("product_url")
        if not first_img:
            first_img = extract_pokemon_center_best_email_image(combined_html, skus[0] if skus else None) or pc_fallback_image(item_name or "Pokémon Center")

        orders.append({
            "retailer": "Pokémon Center",
            "emoji": retailer.get("emoji", "🎮"),
            "color": retailer.get("color", 0x7C3AED),
            "subject": subject,
            "order_number": order_number,
            "source_id": f"email-{safe_msg}-{order_number}",
            "tracking_numbers": list(dict.fromkeys(tracking_numbers)),
            "fulfillment_ids": list(dict.fromkeys(fulfillment_ids)),
            "address": address,
            "status": status_from_block(block),
            "date": date_from_block(block),
            "image_url": first_img,
            "product_url": first_url,
            "item_name": item_name,
            "items": items,
            "sku": ", ".join([s for s in skus if s]) if skus else None,
            "subtotal": amounts.get("subtotal"),
            "tax": amounts.get("tax"),
            "shipping": amounts.get("shipping"),
            "total": amounts.get("total"),
        })

    return orders




def _tracking_env_values() -> dict:
    values = {}
    try:
        env_path = local_file(".env")
        if env_path.exists():
            for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    except Exception:
        pass
    return values


def tracking_env_first(*names: str) -> str:
    file_values = _tracking_env_values()
    for name in names:
        if name in file_values and str(file_values.get(name) or "").strip():
            return str(file_values.get(name) or "").strip()
    for name in names:
        value = os.getenv(str(name), "").strip()
        if value:
            return value
    return ""


def tracking_env_pair(first_names: list[str], second_names: list[str]) -> tuple[str, str]:
    return tracking_env_first(*first_names), tracking_env_first(*second_names)


def parse_tracking_credentials(raw: str) -> dict:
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


def carrier_api_name_for_bot(tracking_number: str, carrier: str | None = None) -> str:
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


def _format_tracking_location(loc: dict | None) -> str:
    if not isinstance(loc, dict):
        return ""
    address = loc.get("address") if isinstance(loc.get("address"), dict) else loc
    parts = []
    for key in ("city", "eventCity", "state", "eventState", "stateProvince", "stateProvinceCode", "stateOrProvinceCode", "country", "countryCode", "eventCountry", "zip", "postalCode", "eventZIP"):
        val = str(address.get(key) or "").strip()
        if val and val not in parts:
            parts.append(val)
    return ", ".join(parts)


def _format_tracking_date(value: str | None) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    for fmt in ("%Y%m%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            dt = datetime.strptime(value.replace("Z", "+0000"), fmt)
            return dt.strftime("%b %d, %Y").replace(" 0", " ")
        except Exception:
            pass
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return value[:10] if len(value) >= 10 else value


def _map_carrier_status(status: str | None, message: str | None = "") -> str:
    s = f"{status or ''} {message or ''}".lower()
    if "delivered" in s:
        return "✅ Delivered"
    if "out_for_delivery" in s or "out for delivery" in s:
        return "🚚 Out for Delivery"
    if any(x in s for x in ["in_transit", "in transit", "transit", "shipped", "on the way", "departed", "arrived", "accepted", "moving through network"]):
        return "📬 Shipped"
    if any(x in s for x in ["pre_transit", "pre-shipment", "label", "shipment information"]):
        return "🛍️ Order Confirmed"
    if any(x in s for x in ["failure", "exception", "delay", "lost", "undeliverable"]):
        return "⚠️ Shipping Issue"
    return "📬 Shipped"


def _first_str(obj: dict, keys: list[str]) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in keys:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if val is not None and not isinstance(val, (dict, list)) and str(val).strip():
            return str(val).strip()
    return ""


def fedex_api_base_for_bot() -> str:
    env = tracking_env_first("FEDEX_ENV", "FEDEX_API_ENV", "FEDEX_MODE").lower()
    return "https://apis-sandbox.fedex.com" if env in {"sandbox", "test", "testing"} else "https://apis.fedex.com"


def fedex_access_token_for_bot() -> str:
    key, secret = tracking_env_pair(["FEDEX_API_KEY", "FEDEX_CLIENT_ID"], ["FEDEX_SECRET_KEY", "FEDEX_CLIENT_SECRET"])
    if not key or not secret:
        settings = load_json_file(SETTINGS_FILE, {})
        creds = parse_tracking_credentials(str(settings.get("fedex_api_token") or "")) if isinstance(settings, dict) else {}
        key = key or creds.get("client_id", "")
        secret = secret or creds.get("client_secret", "")
    if not key or not secret:
        raise RuntimeError("Missing FedEx API credentials. Add FEDEX_API_KEY and FEDEX_SECRET_KEY to .env.")
    resp = requests.post(f"{fedex_api_base_for_bot()}/oauth/token", data={"grant_type":"client_credentials","client_id":key,"client_secret":secret}, headers={"Content-Type":"application/x-www-form-urlencoded"}, timeout=20)
    if resp.status_code >= 400:
        raise RuntimeError(f"FedEx OAuth error {resp.status_code}: {resp.text[:200]}")
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("FedEx did not return an access token.")
    return token


def fedex_lookup_tracking_for_bot(tracking_number: str) -> dict:
    token = fedex_access_token_for_bot()
    resp = requests.post(
        f"{fedex_api_base_for_bot()}/track/v1/trackingnumbers",
        json={"includeDetailedScans": True, "trackingInfo": [{"trackingNumberInfo": {"trackingNumber": tracking_number}}]},
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "X-locale": "en_US"},
        timeout=25,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"FedEx Track error {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    complete = data.get("output", {}).get("completeTrackResults") or []
    results = complete[0].get("trackResults") if complete and isinstance(complete[0], dict) else []
    if not results:
        raise RuntimeError("FedEx returned no tracking results.")
    track = results[0]
    latest = track.get("latestStatusDetail") or {}
    events = track.get("scanEvents") or []
    last = events[0] if events and isinstance(events[0], dict) else {}
    raw = _first_str(latest, ["statusByLocale", "description", "code", "derivedCode"])
    eta = ""
    for item in track.get("dateAndTimes") or []:
        if isinstance(item, dict) and str(item.get("type") or "").upper() in {"ESTIMATED_DELIVERY", "ACTUAL_DELIVERY", "COMMITMENT", "ANTICIPATED_DELIVERY"}:
            eta = item.get("dateTime") or item.get("date") or ""
            break
    return {"ok": True, "carrier": "FedEx", "number": tracking_number, "status": _map_carrier_status(raw), "tracking_status": raw, "estimated_delivery": _format_tracking_date(eta), "last_location": _format_tracking_location(latest.get("scanLocation") or last.get("scanLocation") or last.get("location") or {}), "last_message": raw, "last_update": _format_tracking_date(last.get("date") or last.get("dateTime") or latest.get("scanDateTime") or ""), "raw_status": raw, "tracking_source": "FedEx API"}


def ups_api_base_for_bot() -> str:
    env = tracking_env_first("UPS_ENV", "UPS_API_ENV", "UPS_MODE").lower()
    return "https://wwwcie.ups.com" if env in {"sandbox", "test", "testing"} else "https://onlinetools.ups.com"


def ups_access_token_for_bot() -> str:
    client_id, client_secret = tracking_env_pair(["UPS_CLIENT_ID", "UPS_API_KEY"], ["UPS_CLIENT_SECRET", "UPS_SECRET_KEY"])
    if not client_id or not client_secret:
        settings = load_json_file(SETTINGS_FILE, {})
        creds = parse_tracking_credentials(str(settings.get("ups_api_token") or "")) if isinstance(settings, dict) else {}
        client_id = client_id or creds.get("client_id", "")
        client_secret = client_secret or creds.get("client_secret", "")
    if not client_id or not client_secret:
        raise RuntimeError("Missing UPS API credentials. Add UPS_CLIENT_ID and UPS_CLIENT_SECRET to .env.")
    resp = requests.post(f"{ups_api_base_for_bot()}/security/v1/oauth/token", data={"grant_type":"client_credentials"}, auth=(client_id, client_secret), headers={"Content-Type":"application/x-www-form-urlencoded"}, timeout=20)
    if resp.status_code >= 400:
        raise RuntimeError(f"UPS OAuth error {resp.status_code}: {resp.text[:200]}")
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("UPS did not return an access token.")
    return token


def ups_lookup_tracking_for_bot(tracking_number: str) -> dict:
    token = ups_access_token_for_bot()
    resp = requests.get(f"{ups_api_base_for_bot()}/api/track/v1/details/{quote(tracking_number)}", params={"locale":"en_US","returnSignature":"false"}, headers={"Authorization": f"Bearer {token}", "Content-Type":"application/json", "transId": hashlib.md5(f'{tracking_number}-{time.time()}'.encode()).hexdigest()[:16], "transactionSrc":"Wrathship"}, timeout=25)
    if resp.status_code >= 400:
        raise RuntimeError(f"UPS Track error {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    tr = data.get("trackResponse") or data.get("TrackResponse") or {}
    shipment = tr.get("shipment") or tr.get("Shipment") or [{}]
    if isinstance(shipment, list) and shipment: shipment = shipment[0]
    package = shipment.get("package") or shipment.get("Package") or [{}] if isinstance(shipment, dict) else [{}]
    if isinstance(package, list) and package: package = package[0]
    activities = package.get("activity") or package.get("Activity") or [] if isinstance(package, dict) else []
    latest = activities[0] if isinstance(activities, list) and activities and isinstance(activities[0], dict) else {}
    status = latest.get("status") or latest.get("Status") or {}
    raw = _first_str(status, ["description", "Description", "type", "code"])
    loc = latest.get("location") or latest.get("Location") or {}
    address = loc.get("address") if isinstance(loc, dict) and isinstance(loc.get("address"), dict) else loc
    eta = ""
    dd = package.get("deliveryDate") or package.get("DeliveryDate") or [] if isinstance(package, dict) else []
    if isinstance(dd, list):
        for item in dd:
            if isinstance(item, dict) and item.get("date"):
                eta = item.get("date"); break
    elif isinstance(dd, dict):
        eta = dd.get("date") or ""
    return {"ok": True, "carrier": "UPS", "number": tracking_number, "status": _map_carrier_status(raw), "tracking_status": raw, "estimated_delivery": _format_tracking_date(eta), "last_location": _format_tracking_location(address), "last_message": raw, "last_update": _format_tracking_date(latest.get("date") or latest.get("time") or ""), "raw_status": raw, "tracking_source": "UPS API"}


def usps_api_base_for_bot() -> str:
    env = tracking_env_first("USPS_ENV", "USPS_API_ENV", "USPS_MODE").lower()
    return "https://apis-tem.usps.com" if env in {"sandbox", "test", "testing", "tem"} else "https://apis.usps.com"


def usps_access_token_for_bot() -> str:
    client_id, client_secret = tracking_env_pair(["USPS_CLIENT_ID", "USPS_CONSUMER_KEY"], ["USPS_CLIENT_SECRET", "USPS_CONSUMER_SECRET"])
    if not client_id or not client_secret:
        settings = load_json_file(SETTINGS_FILE, {})
        creds = parse_tracking_credentials(str(settings.get("usps_api_token") or "")) if isinstance(settings, dict) else {}
        client_id = client_id or creds.get("client_id", "")
        client_secret = client_secret or creds.get("client_secret", "")
    if not client_id or not client_secret:
        raise RuntimeError("Missing USPS API credentials. Add USPS_CLIENT_ID and USPS_CLIENT_SECRET to .env.")
    resp = requests.post(f"{usps_api_base_for_bot()}/oauth2/v3/token", json={"client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"}, headers={"Content-Type":"application/json"}, timeout=20)
    if resp.status_code >= 400:
        raise RuntimeError(f"USPS OAuth error {resp.status_code}: {resp.text[:200]}")
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("USPS did not return an access token.")
    return token


def usps_lookup_tracking_for_bot(tracking_number: str) -> dict:
    token = usps_access_token_for_bot()
    resp = requests.get(f"{usps_api_base_for_bot()}/tracking/v3/tracking/{quote(tracking_number)}", params={"expand":"DETAIL"}, headers={"Authorization": f"Bearer {token}", "Accept":"application/json"}, timeout=25)
    if resp.status_code >= 400:
        raise RuntimeError(f"USPS Tracking API error {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    info = data.get("TrackResults", {}).get("TrackInfo") if isinstance(data.get("TrackResults"), dict) else data
    if not isinstance(info, dict): info = data
    raw = _first_str(info, ["status", "statusCategory", "statusSummary", "TrackSummary"])
    events = info.get("trackingEvents") or info.get("TrackDetail") or []
    if isinstance(events, dict): events = [events]
    latest = events[0] if isinstance(events, list) and events and isinstance(events[0], dict) else {}
    eta = _first_str(info, ["expectedDeliveryDate", "estimatedDeliveryDate", "scheduledDeliveryDate", "deliveryDate", "guaranteedDeliveryDate", "predictedDeliveryDate"])
    return {"ok": True, "carrier": "USPS", "number": tracking_number, "status": _map_carrier_status(raw), "tracking_status": raw, "estimated_delivery": _format_tracking_date(eta), "last_location": _format_tracking_location(latest), "last_message": _first_str(info, ["statusSummary", "TrackSummary"]) or raw, "last_update": _format_tracking_date(_first_str(latest, ["eventTimestamp", "date", "eventDate", "time"])), "raw_status": raw, "tracking_source": "USPS API"}


def ontrac_credentials_for_bot() -> tuple[str, str]:
    endpoint = tracking_env_first("ONTRAC_API_ENDPOINT", "ONTRAC_ENDPOINT")
    token = tracking_env_first("ONTRAC_API_KEY", "ONTRAC_TOKEN")
    if not endpoint or not token:
        settings = load_json_file(SETTINGS_FILE, {})
        creds = parse_tracking_credentials(str(settings.get("ontrac_api_token") or "")) if isinstance(settings, dict) else {}
        endpoint = endpoint or creds.get("endpoint", "")
        token = token or creds.get("token", "")
    return endpoint.strip(), token.strip()


def ontrac_lookup_tracking_for_bot(tracking_number: str) -> dict:
    endpoint, token = ontrac_credentials_for_bot()
    if not endpoint or not token:
        raise RuntimeError("Missing OnTrac API credentials. Add ONTRAC_API_ENDPOINT and ONTRAC_API_KEY to .env.")
    if "{tracking}" in endpoint:
        url = endpoint.replace("{tracking}", quote(tracking_number))
    elif "{tracking_number}" in endpoint:
        url = endpoint.replace("{tracking_number}", quote(tracking_number))
    else:
        url = endpoint.rstrip("/") + "/" + quote(tracking_number)
    resp = requests.get(url, headers={"Authorization": f"Bearer {token}", "X-API-Key": token, "Accept":"application/json"}, timeout=25)
    if resp.status_code >= 400:
        raise RuntimeError(f"OnTrac API error {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    events = []
    for key in ["events", "trackingEvents", "tracking_events", "scans", "activities", "activity"]:
        val = data.get(key) if isinstance(data, dict) else None
        if isinstance(val, list): events = [x for x in val if isinstance(x, dict)]; break
        if isinstance(val, dict): events = [val]; break
    latest = events[0] if events else {}
    raw = _first_str(data, ["status", "statusDescription", "currentStatus", "latestStatus", "statusText"]) or _first_str(latest, ["status", "eventType", "description", "message"])
    eta = _first_str(data, ["estimatedDelivery", "estimated_delivery", "estimatedDeliveryDate", "expectedDeliveryDate", "deliveryDate"])
    return {"ok": True, "carrier": "OnTrac", "number": tracking_number, "status": _map_carrier_status(raw), "tracking_status": raw, "estimated_delivery": _format_tracking_date(eta), "last_location": _format_tracking_location(latest.get("location") if isinstance(latest.get("location"), dict) else latest), "last_message": _first_str(latest, ["description", "message", "eventType", "details"]) or raw, "last_update": _format_tracking_date(_first_str(latest, ["timestamp", "dateTime", "datetime", "eventTimestamp", "date"])), "raw_status": raw, "tracking_source": "OnTrac API"}


def lookup_tracking_details(tracking_number: str, carrier: str = "") -> dict:
    """Return automatic ETA/latest location using the direct carrier API for FedEx, UPS, USPS, or OnTrac."""
    tracking_number = str(tracking_number or "").strip().replace(" ", "")
    carrier = str(carrier or "").strip()
    if not tracking_number:
        return {"ok": False, "error": "Missing tracking number."}
    try:
        api = carrier_api_name_for_bot(tracking_number, carrier)
        if api == "fedex":
            return fedex_lookup_tracking_for_bot(tracking_number)
        if api == "ups":
            return ups_lookup_tracking_for_bot(tracking_number)
        if api == "usps":
            return usps_lookup_tracking_for_bot(tracking_number)
        if api == "ontrac":
            return ontrac_lookup_tracking_for_bot(tracking_number)
        return {"ok": False, "error": f"No supported carrier API for {carrier or detect_carrier(tracking_number) or 'Unknown'}."}
    except Exception as e:
        return {"ok": False, "error": f"Tracking lookup failed: {e}"}


def enrich_order_tracking(order: dict) -> dict:
    """Update one order dict with automatic tracking info when possible."""
    if not isinstance(order, dict):
        return order

    tracking_numbers = order.get("tracking_numbers") or []
    if not tracking_numbers:
        return order

    updated_tracking = []
    best_status = None
    best_eta = ""
    best_location = ""
    best_message = ""
    lookup_errors = []

    for t in tracking_numbers:
        if isinstance(t, dict):
            carrier = str(t.get("carrier") or "Other").strip()
            number = str(t.get("number") or t.get("tracking_number") or "").strip()
            item = dict(t)
        else:
            carrier = detect_carrier(str(t))
            number = str(t).strip()
            item = {"carrier": carrier or "Other", "number": number}

        if not number:
            updated_tracking.append(item)
            continue

        result = lookup_tracking_details(number, carrier)
        if result.get("ok"):
            item["carrier"] = result.get("carrier") or carrier or "Other"
            item["number"] = number
            item["estimated_delivery"] = result.get("estimated_delivery") or item.get("estimated_delivery") or ""
            item["last_location"] = result.get("last_location") or item.get("last_location") or ""
            item["last_message"] = result.get("last_message") or item.get("last_message") or ""
            item["last_update"] = result.get("last_update") or item.get("last_update") or ""
            item["tracking_status"] = result.get("tracking_status") or item.get("tracking_status") or ""

            best_status = result.get("status") or best_status
            best_eta = item.get("estimated_delivery") or best_eta
            best_location = item.get("last_location") or best_location
            best_message = item.get("last_message") or best_message
        else:
            item["tracking_error"] = result.get("error") or "Tracking lookup failed."
            lookup_errors.append(item["tracking_error"])

        updated_tracking.append(item)

    order["tracking_numbers"] = updated_tracking
    if best_status:
        order["status"] = best_status
    elif tracking_numbers and status_key_for_bot(order.get("status")) in {"confirmed", "processing"}:
        order["status"] = "📬 Shipped"

    if best_eta:
        order["estimated_delivery"] = best_eta
    if best_location:
        order["last_location"] = best_location
    if best_message:
        order["last_tracking_message"] = best_message
    if lookup_errors:
        order["tracking_lookup_error"] = lookup_errors[0]
    else:
        order.pop("tracking_lookup_error", None)

    order["tracking_last_checked"] = datetime.now().strftime("%b %d, %Y %I:%M %p")
    return order


def refresh_tracking_in_orders(raw_orders: dict) -> dict:
    """Refresh all saved orders that have tracking numbers."""
    if not isinstance(raw_orders, dict):
        return {"checked": 0, "updated": 0, "errors": ["orders.json was not a dict"]}

    checked = 0
    updated = 0
    errors = []

    for key, order in list(raw_orders.items()):
        if not isinstance(order, dict) or not order.get("tracking_numbers"):
            continue
        checked += 1
        before = json.dumps(order, sort_keys=True, ensure_ascii=False)
        enriched = enrich_order_tracking(order)
        raw_orders[key] = enriched
        after = json.dumps(enriched, sort_keys=True, ensure_ascii=False)
        if before != after:
            updated += 1
        if enriched.get("tracking_lookup_error"):
            errors.append(f"{enriched.get('order_number', key)}: {enriched.get('tracking_lookup_error')}")

    return {"checked": checked, "updated": updated, "errors": errors[:5]}


def status_key_for_bot(status: str) -> str:
    s = re.sub(r"^[^\w]+", "", str(status or "")).lower()
    if "deliver" in s:
        return "delivered"
    if "ship" in s or "transit" in s:
        return "shipped"
    if "process" in s or "prepar" in s:
        return "processing"
    if "cancel" in s:
        return "cancelled"
    return "confirmed"


def scan_account(account: dict, since_days: int = 7, notify: bool = True, retailer_names: list[str] | None = None) -> dict:
    orders = split_existing_pokemon_center_multi_item_orders(purge_bad_pokemon_placeholders(load_orders()))
    mail = connect_imap(account)
    try:
        emails = fetch_new_emails(mail, since_days=since_days, retailer_names=retailer_names)
    finally:
        try:
            mail.logout()
        except Exception:
            pass

    found = 0
    new_count = 0
    updated_count = 0
    skipped = 0
    discord_count = 0
    errors = []

    selected_retailers = None
    if retailer_names:
        selected_retailers = {str(name).strip().lower() for name in retailer_names if str(name).strip()}

    pokemon_retailer = next((r for r in RETAILERS if r.get("name") == "Pokémon Center"), None)
    pokemon_selected = (not selected_retailers) or ("pokémon center" in selected_retailers) or ("pokemon center" in selected_retailers)

    for msg in emails:
        retailer = identify_retailer(msg)

        if (not retailer or retailer.get("name") != "Pokémon Center") and pokemon_selected and pokemon_retailer and looks_like_pokemon_email(msg):
            retailer = pokemon_retailer

        if not retailer:
            skipped += 1
            continue

        if selected_retailers and retailer.get("name", "").strip().lower() not in selected_retailers:
            skipped += 1
            continue

        if retailer.get("name") == "Pokémon Center":
            parsed_orders = []
            for _base_order in parse_pokemon_center_orders_from_message(msg, retailer):
                parsed_orders.extend(split_pokemon_center_order_lines(_base_order))
        else:
            parsed_orders = [parse_order_info(msg, retailer)]

        if not parsed_orders:
            skipped += 1
            continue

        for order in parsed_orders:
            if retailer.get("name") == "Pokémon Center":
                # Must have a real P-order number. Items are optional because some valid order emails have no SKU table.
                if not is_real_pokemon_order_number(order.get("order_number")):
                    skipped += 1
                    continue
            elif not order.get("order_number") and not order.get("tracking_numbers"):
                skipped += 1
                continue

            found += 1

            if retailer.get("name") == "Pokémon Center" and not (order.get("_line_item_id") or order.get("line_item_id")):
                # Status-only Pokémon Center emails should update all existing item rows for that order, not create a parent duplicate.
                matches = [
                    k for k, v in list(orders.items())
                    if isinstance(v, dict)
                    and str(v.get("retailer") or "").lower().replace("é", "e") == "pokemon center"
                    and relaxed_same_order_number(v.get("order_number"), order.get("order_number"))
                    and (v.get("_line_item_id") or v.get("line_item_id"))
                ]
                if matches:
                    for mk in matches:
                        orders[mk] = merge_same_order_update(orders.get(mk), order)
                    updated_count += len(matches)
                    continue

            key = make_order_key(order)

            # If the same retailer/order number already exists under an older key,
            # merge into one row instead of duplicating. Prefer the canonical make_order_key().
            duplicate_keys = [k for k, v in list(orders.items()) if k != key and same_retailer_order(v, order)]
            if retailer.get("name") == "Pokémon Center" and (order.get("_line_item_id") or order.get("line_item_id")):
                # remove old unsplit parent row for same P-order, but do not merge it over item-specific product info
                duplicate_keys += [
                    k for k, v in list(orders.items())
                    if k != key and isinstance(v, dict)
                    and str(v.get("retailer") or "").lower().replace("é", "e") == "pokemon center"
                    and relaxed_same_order_number(v.get("order_number"), order.get("order_number"))
                    and not (v.get("_line_item_id") or v.get("line_item_id"))
                ]
            duplicate_keys = list(dict.fromkeys(duplicate_keys))
            for old_key in duplicate_keys:
                if retailer.get("name") == "Pokémon Center" and (order.get("_line_item_id") or order.get("line_item_id")) and not (orders.get(old_key, {}).get("_line_item_id") or orders.get(old_key, {}).get("line_item_id")):
                    orders.pop(old_key, None)
                    continue
                order = merge_same_order_update(orders.get(old_key), order)
                orders.pop(old_key, None)

            existed = key in orders or bool(duplicate_keys)
            if key in orders:
                orders[key] = merge_same_order_update(orders.get(key), order)
            else:
                orders[key] = order

            if existed:
                updated_count += 1
            else:
                new_count += 1
                if notify:
                    ok, message = post_to_discord(order)
                    if ok:
                        discord_count += 1
                    elif "No Discord" not in message:
                        errors.append(message)

    save_orders(orders)

    accounts = load_accounts()
    for acc in accounts:
        if acc.get("id") == account.get("id") or acc.get("email") == account.get("email"):
            acc["last_sync"] = datetime.now().strftime("%b %d, %Y %I:%M %p")
            acc["last_sync_days"] = since_days
            acc["connected"] = True
    if accounts:
        save_accounts(accounts)

    return {
        "emails_checked": len(emails),
        "candidate_limit": wrath_safe_sync_candidate_limit(),
        "orders_found": found,
        "new_orders": new_count,
        "updated_orders": updated_count,
        "skipped": skipped,
        "discord_posts": discord_count,
        "errors": errors,
        "retailers_selected": sorted(selected_retailers) if selected_retailers else "all",
    }



def run():
    # Continuous background scanner, optional.
    accounts = load_accounts()
    if not accounts:
        env_acc = default_account_from_env()
        if env_acc:
            accounts = [env_acc]
        else:
            raise ValueError("No account configured. Add an IMAP account from dashboard first.")

    while True:
        for account in accounts:
            print(f"Checking {account.get('email')}...")
            try:
                result = scan_account(account, since_days=LOOKBACK_DAYS, notify=True)
                print(result)
            except Exception as e:
                print(f"Error: {e}")
        import time
        print(f"Sleeping {CHECK_INTERVAL}s...")
        time.sleep(CHECK_INTERVAL)

if __name__ == "__main__":
    run()



def debug_pokemon_center_scan(account: dict, since_days: int = 7, limit: int = 20) -> list[dict]:
    """Return parse reasons for recent Pokemon Center messages. Useful for debugging."""
    mail = connect_imap(account)
    try:
        emails = fetch_new_emails(mail, since_days=since_days, retailer_names=["Pokémon Center"])
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    rows = []
    retailer = next((r for r in RETAILERS if r.get("name") == "Pokémon Center"), {"name":"Pokémon Center"})
    for msg in emails[:limit]:
        subject, _html, text = pc_collect_message_text(msg)
        orders = parse_pokemon_center_orders_from_message(msg, retailer)
        rows.append({
            "subject": subject,
            "from": decode_str(msg.get("From", "")),
            "date": msg.get("Date", ""),
            "p_numbers_seen": list(dict.fromkeys(re.findall(r"\b(P[0-9]{8,14})\b", text, re.I))),
            "sku_seen": extract_pokemon_center_skus(text, _html),
            "parsed_orders": [o.get("order_number") for o in orders],
            "item_names": [o.get("item_name") for o in orders],
        })
    return rows

