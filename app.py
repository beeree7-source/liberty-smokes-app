import csv
import datetime
import hashlib
import os
import html
import io
import imaplib
import json
import mimetypes
import re
import socket
from pathlib import Path
import smtplib
import threading
import time
import uuid
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr
from urllib.parse import urlencode, urlparse

import requests
import streamlit as st
import pandas as pd
from postgrest import SyncPostgrestClient
import streamlit.components.v1 as components
from streamlit.errors import StreamlitAPIException

from domain.date_utils import (
    _parse_iso_date,
    add_one_month,
    advance_billing,
    compute_sale_cost_from_items,
    member_active_months,
    month_label,
    month_start_for,
    sale_month_start,
)
from ordering.price_parser import (
    _company_name_from_filename,
    _detect_company_meta_from_table,
    _extract_prices_from_row_text,
    _find_header_index,
    _find_price_col_by_values,
    _find_table_header_row,
    _normalize_header,
    _parse_pdf_price_lines,
    _parse_price_rows_from_table,
    _parse_price_value,
    parse_price_sheet_upload,
    parse_price_sheet_upload_with_meta,
)
from files.invoice_parser import (
    _enhance_scan,
    _get_ocr,
    _images_to_pdf,
    _ocr_text,
    detect_invoice_company,
    extract_invoice_date,
    extract_invoice_number,
)
from files.storage import (
    FILES_BUCKET,
    FILES_CATEGORIES,
    FILES_SETUP_SQL,
    _safe_storage_name,
    _storage_headers,
    _storage_url,
    storage_delete_file,
    storage_list_files,
    storage_list_folders,
    storage_upload_file,
)
from pos.local import (
    DRINK_CATALOG_KEY,
    POS_CUSTOMER_GROUPS_KEY,
    POS_INVENTORY_KEY,
    POS_PROMOTIONS_KEY,
    POS_SALES_KEY,
    backfill_pos_sales_member_ids,
    calculate_discount,
    complete_pos_sale,
    drain_scan_queue,
    enqueue_scan,
    find_inventory_item_by_code,
    import_scans_to_cart,
    load_drink_catalog,
    load_pos_customer_groups,
    load_pos_inventory,
    load_pos_promotions,
    load_pos_sales,
    load_scan_queue,
    parse_inventory_csv,
    resolve_sale_member_id,
    save_drink_catalog,
    save_pos_customer_groups,
    save_pos_inventory,
    save_pos_promotions,
    save_pos_sales,
    save_scan_queue,
    _parse_drink_breakdown,
    _promotion_applies,
    _sanitize_scan_channel,
    _scan_queue_key,
)
from pos.loyalty import (
    POS_LOYALTY_CUSTOMERS_KEY,
    POS_LOYALTY_POINTS_KEY,
    POS_LOYALTY_SETTINGS_KEY,
    _loyalty_contact_label,
    _map_remote_customer_to_loyalty_contact,
    _normalize_phone,
    _normalized_name,
    _parse_int_safe,
    _split_name_parts,
    _truthy,
    create_member_from_loyalty_contact,
    load_pos_loyalty_customers,
    load_pos_loyalty_points,
    load_pos_loyalty_settings,
    merge_loyalty_contacts,
    reconcile_loyalty_contacts_with_members,
    save_pos_loyalty_customers,
    save_pos_loyalty_points,
    save_pos_loyalty_settings,
)
from integrations.cigarpos import (
    CIGARPOS_AUTO_SYNC_KEY,
    CIGARPOS_AUTO_SYNC_MIN_KEY,
    CIGARPOS_BASE_URL_KEY,
    CIGARPOS_PASSWORD_KEY,
    CIGARPOS_SALES_LAST_SYNC_KEY,
    CIGARPOS_USERNAME_KEY,
    POS_LAST_SYNC_ERROR_KEY,
    POS_LAST_SYNC_KEY,
    _bool_setting,
    _cigarpos_login_session,
    _extract_remote_items_payload,
    _fernet_from_app_secret,
    _int_setting,
    _legacy_fernet_from_service_key,
    _map_remote_item_to_inventory,
    _normalize_base_url,
    _to_float,
    _to_int,
    decrypt_secret,
    encrypt_secret,
    fetch_cigarpos_inventory,
    has_fernet_support,
    load_cigarpos_settings,
    maybe_auto_sync_cigarpos,
    run_cigarpos_inventory_sync,
    save_cigarpos_settings,
    test_cigarpos_connection,
    trigger_optional_autorefresh,
)
from data.settings import (
    SETTINGS_CACHE_AT_KEY,
    SETTINGS_CACHE_KEY,
    SETTINGS_CACHE_TTL_SECONDS,
    _invalidate_settings_cache,
    _load_json_list_setting,
    _load_settings_cache,
    _save_json_list_setting,
    _setting_bool,
    clear_setting,
    get_setting,
    save_setting,
)
from auth import (
    APP_USERS_KEY,
    AUTH_SESSION_KEY,
    EXTRA_PERMISSION_PAGES,
    NAV_PAGE_SETTING_KEYS,
    PASSWORD_HASH_ITERATIONS,
    _all_permission_pages,
    _hash_password,
    _make_user,
    _require_login,
    _validate_password,
    _verify_user,
    load_app_users,
    save_app_users,
    user_can_access,
)

st.set_page_config(page_title="Liberty Smokes", page_icon="logo.png", layout="wide")


def get_sidebar_logo_path() -> Path | None:
    """Return the first existing local logo path for the sidebar."""
    candidates = [
        Path("assets/logo.png"),
        Path("logo.png"),
        Path("static/logo.png"),
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def apply_mobile_styles(enabled: bool = True):
    """Apply lightweight responsive tweaks so the app works better on phones."""
    if not enabled:
        return
    st.markdown(
        """
        <style>
        section[data-testid="stSidebar"] [data-testid="stRadio"] label p {
            font-size: 16px !important;
        }

        @media (min-width: 641px) {
            section[data-testid="stSidebar"] {
                width: 170px !important;
                min-width: 170px !important;
                max-width: 170px !important;
            }
        }

        @media (max-width: 900px) {
            .block-container {
                padding-top: 4rem;
                padding-left: 0.75rem;
                padding-right: 0.75rem;
            }

            h1 {
                font-size: 1.8rem !important;
                line-height: 1.2 !important;
                overflow-wrap: anywhere;
            }

            div[data-testid="stSidebar"] {
                min-width: 82vw !important;
                max-width: 82vw !important;
            }

            div[data-testid="column"] {
                min-width: 100% !important;
                flex: 1 1 100% !important;
            }

            .stButton > button {
                width: 100%;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


# ── DB client ──────────────────────────────────────────────────────────────────

@st.cache_resource
def _build_postgrest_client(url: str, key: str) -> SyncPostgrestClient:
    return SyncPostgrestClient(
        f"{url.rstrip('/')}/rest/v1",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
    )


def _service_role_key() -> str:
    key = str(st.secrets.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not key:
        st.error(
            "Missing SUPABASE_SERVICE_ROLE_KEY in .streamlit/secrets.toml. "
            "This app requires a server-only Supabase service-role key."
        )
        st.stop()
    return key


def get_postgrest_client() -> SyncPostgrestClient:
    url = st.secrets.get("SUPABASE_URL")
    key = _service_role_key()
    if not url or not key:
        st.error("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY in .streamlit/secrets.toml.")
        st.stop()
    parsed = urlparse(str(url).strip())
    host = (parsed.hostname or "").strip()
    if not host:
        st.error("SUPABASE_URL is invalid. It must be a full URL, for example: https://your-project-ref.supabase.co")
        st.stop()
    try:
        socket.getaddrinfo(host, parsed.port or 443)
    except socket.gaierror:
        st.error(
            "Could not resolve the Supabase hostname from SUPABASE_URL. "
            "Check .streamlit/secrets.toml for typos in SUPABASE_URL and verify your internet/DNS connection."
        )
        st.stop()
    return _build_postgrest_client(str(url).strip(), str(key).strip())


# ── Utilities ──────────────────────────────────────────────────────────────────

GLOBAL_PENDING_WIDGET_RESET_KEY = "pending_global_widget_reset"
APP_PAUSED_SETTING_KEY = "app_paused_v1"
APP_PAUSED_MESSAGE_SETTING_KEY = "app_paused_message_v1"
DEFAULT_APP_PAUSED_MESSAGE = "This app is currently paused. Please contact management to resume access."


def _secrets_app_paused() -> tuple[bool, str]:
    raw_flag = st.secrets.get("APP_PAUSED")
    if isinstance(raw_flag, bool):
        is_paused = raw_flag
    else:
        is_paused = str(raw_flag or "").strip().lower() in {"1", "true", "yes", "on"}
    custom_msg = str(st.secrets.get("APP_PAUSED_MESSAGE") or "").strip()
    return is_paused, (custom_msg or DEFAULT_APP_PAUSED_MESSAGE)


def _render_paused_screen(message: str, *, allow_signout: bool = False):
    st.title("Liberty Smokes")
    st.warning(message)
    if allow_signout and st.button("Sign out", key="paused_signout"):
        st.session_state.pop(AUTH_SESSION_KEY, None)
        st.rerun()


def reset_widget_state(
    defaults: dict[str, object],
    fallback_reset_key: str | None = None,
) -> bool:
    deferred_key = fallback_reset_key or GLOBAL_PENDING_WIDGET_RESET_KEY
    for key, value in defaults.items():
        try:
            st.session_state[key] = value
        except StreamlitAPIException:
            # If the widget is already instantiated in this run, defer reset to next rerun.
            queue_widget_reset(defaults, deferred_key)
            return False
    return True


def queue_widget_reset(defaults: dict[str, object], reset_key: str):
    existing = st.session_state.get(reset_key)
    if isinstance(existing, dict):
        merged = dict(existing)
        merged.update(defaults)
        st.session_state[reset_key] = merged
    else:
        st.session_state[reset_key] = defaults


# ── Seat helpers ───────────────────────────────────────────────────────────────

def fetch_seats(pg: SyncPostgrestClient):
    try:
        return (
            pg.from_("seats")
            .select(
                "seat_number, customer_name, drinks_consumed, alcoholic_drinks, "
                "non_alcoholic_drinks, drink_breakdown, is_occupied"
            )
            .order("seat_number")
            .execute()
            .data
            or []
        )
    except Exception:
        # Backward compatibility for schemas that don't yet have the new columns.
        return (
            pg.from_("seats")
            .select("seat_number, customer_name, drinks_consumed, is_occupied")
            .order("seat_number")
            .execute()
            .data
            or []
        )


def check_in(pg: SyncPostgrestClient, seat_number: int, customer_name: str):
    payload = {
        "customer_name": customer_name.strip(),
        "drinks_consumed": 0,
        "alcoholic_drinks": 0,
        "non_alcoholic_drinks": 0,
        "drink_breakdown": {},
        "is_occupied": True,
    }
    try:
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()
    except Exception:
        payload.pop("drink_breakdown", None)
        payload.pop("alcoholic_drinks", None)
        payload.pop("non_alcoholic_drinks", None)
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()


def add_drink_type(
    pg: SyncPostgrestClient,
    seat_number: int,
    alcoholic_drinks: int,
    non_alcoholic_drinks: int,
    drink_type: str,
):
    if drink_type == "alcoholic":
        alcoholic_drinks += 1
    else:
        non_alcoholic_drinks += 1

    payload = {
        "alcoholic_drinks": alcoholic_drinks,
        "non_alcoholic_drinks": non_alcoholic_drinks,
        "drinks_consumed": alcoholic_drinks + non_alcoholic_drinks,
    }

    try:
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()
    except Exception:
        pg.from_("seats").update(
            {"drinks_consumed": alcoholic_drinks + non_alcoholic_drinks}
        ).eq("seat_number", seat_number).execute()


def add_named_drink(
    pg: SyncPostgrestClient,
    seat_number: int,
    alcoholic_drinks: int,
    non_alcoholic_drinks: int,
    drink_type: str,
    drink_name: str,
    drink_breakdown,
):
    if drink_type == "alcoholic":
        alcoholic_drinks += 1
    else:
        non_alcoholic_drinks += 1

    breakdown = _parse_drink_breakdown(drink_breakdown)
    if drink_name:
        breakdown[drink_name] = int(breakdown.get(drink_name, 0)) + 1

    payload = {
        "alcoholic_drinks": alcoholic_drinks,
        "non_alcoholic_drinks": non_alcoholic_drinks,
        "drinks_consumed": alcoholic_drinks + non_alcoholic_drinks,
        "drink_breakdown": breakdown,
    }
    try:
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()
    except Exception:
        payload.pop("drink_breakdown", None)
        try:
            pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()
        except Exception:
            pg.from_("seats").update(
                {"drinks_consumed": alcoholic_drinks + non_alcoholic_drinks}
            ).eq("seat_number", seat_number).execute()


def clear_seat(pg: SyncPostgrestClient, seat_number: int):
    payload = {
        "customer_name": None,
        "drinks_consumed": 0,
        "alcoholic_drinks": 0,
        "non_alcoholic_drinks": 0,
        "drink_breakdown": {},
        "is_occupied": False,
    }
    try:
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()
    except Exception:
        payload.pop("drink_breakdown", None)
        payload.pop("alcoholic_drinks", None)
        payload.pop("non_alcoholic_drinks", None)
        pg.from_("seats").update(payload).eq("seat_number", seat_number).execute()


def add_seat(pg: SyncPostgrestClient, seat_number: int):
    pg.from_("seats").insert({"seat_number": seat_number}).execute()


def find_member_by_customer_name(customer_name: str, members: list) -> dict | None:
    """Return a matching active member row from a seat customer name."""
    if not customer_name or not members:
        return None
    name_lower = customer_name.lower().strip()
    for m in members:
        full = f"{m.get('first_name', '')} {m.get('last_name', '')}".lower().strip()
        full_rev = f"{m.get('last_name', '')}, {m.get('first_name', '')}".lower().strip()
        if name_lower in (full, full_rev):
            return m
    return None


def is_member(customer_name: str, members: list) -> bool:
    """Return True if customer_name matches any active member (first last or last, first)."""
    return find_member_by_customer_name(customer_name, members) is not None


# ── Member helpers ─────────────────────────────────────────────────────────────

def _locker_sort_key(member: dict):
    locker_text = str(member.get("locker") or "").strip()
    try:
        locker_number = int(locker_text)
        return (
            0,
            locker_number,
            str(member.get("last_name") or "").lower(),
            str(member.get("first_name") or "").lower(),
            int(member.get("id") or 0),
        )
    except Exception:
        return (
            1,
            float("inf"),
            locker_text.lower(),
            str(member.get("last_name") or "").lower(),
            str(member.get("first_name") or "").lower(),
            int(member.get("id") or 0),
        )

def fetch_members(pg: SyncPostgrestClient):
    try:
        members = (
            pg.from_("members")
            .select(
                "id, first_name, last_name, email, phone, tier, status, locker, gift_card_number, "
                "join_date, next_billing_date, last_payment_date, last_reminder, next_gift_card_refill_date, last_gift_card_refill_date"
            )
            .execute()
            .data or []
        )
    except Exception:
        members = (
            pg.from_("members")
            .select(
                "id, first_name, last_name, email, tier, status, locker, "
                "join_date, next_billing_date, last_reminder"
            )
            .execute()
            .data or []
        )
    members = mark_overdue_members_inactive(pg, members)
    return sorted(members, key=_locker_sort_key)


def mark_overdue_members_inactive(pg: SyncPostgrestClient, members: list[dict]) -> list[dict]:
    today = datetime.date.today()
    normalized_members: list[dict] = []
    status_updates: list[tuple[int, str]] = []

    for member in members:
        normalized_member = dict(member)
        status = str(normalized_member.get("status") or "").strip()
        if status.lower() in {"active", "past due"}:
            try:
                due = datetime.datetime.strptime(
                    str(normalized_member.get("next_billing_date") or "").strip(),
                    "%Y-%m-%d",
                ).date()
            except Exception:
                due = None
            if due and due < today:
                overdue_days = (today - due).days
                next_status = "Inactive" if overdue_days > 7 else "Past Due"
                normalized_member["status"] = next_status
                member_id = normalized_member.get("id")
                if member_id not in {None, ""}:
                    status_updates.append((int(member_id), next_status))
        normalized_members.append(normalized_member)

    for member_id, next_status in status_updates:
        try:
            pg.from_("members").update({"status": next_status}).eq("id", member_id).execute()
        except Exception:
            pass

    return normalized_members


def update_member_gift_card_number(
    pg: SyncPostgrestClient,
    member_id,
    gift_card_number: str,
) -> tuple[bool, str]:
    if member_id in {None, ""}:
        return False, "Member is required."
    number_text = str(gift_card_number or "").strip()
    try:
        pg.from_("members").update({"gift_card_number": number_text}).eq("id", member_id).execute()
        return True, ""
    except Exception as exc:
        return False, str(exc)


def update_member_gift_card_refill_date(
    pg: SyncPostgrestClient,
    member_id,
    refill_date: str | None,
    credit_months: int = 1,
) -> tuple[bool, str]:
    """Update the next_gift_card_refill_date for a member and add to monthly refills tracker."""
    if member_id in {None, ""}:
        return False, "Member is required."
    try:
        # Fetch the member to get their tier and next_billing_date
        member_data = pg.from_("members").select("tier, next_billing_date").eq("id", member_id).execute().data
        if not member_data:
            return False, "Member not found"
        
        member = member_data[0]
        tier = member.get("tier", "Monthly")
        next_billing_date = member.get("next_billing_date")
        
        # Calculate next refill date based on tier
        if tier == "Annual":
            # For annual members, next refill is at the beginning of next month
            today = datetime.date.today()
            # First day of next month
            next_refill = (today.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        else:  # Monthly
            # For monthly members, next refill is after next billing date
            if next_billing_date:
                try:
                    if isinstance(next_billing_date, str):
                        next_refill_dt = datetime.datetime.strptime(next_billing_date, "%Y-%m-%d").date()
                    else:
                        next_refill_dt = next_billing_date
                    # Add a month to the next billing date
                    next_refill = (next_refill_dt.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
                except Exception:
                    next_refill = (datetime.date.today().replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
            else:
                next_refill = (datetime.date.today().replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        
        # Update the members table with last refill and next refill dates
        update_data = {
            "last_gift_card_refill_date": datetime.datetime.now().isoformat(),
            "next_gift_card_refill_date": next_refill.isoformat()
        }
        pg.from_("members").update(update_data).eq("id", member_id).execute()
        
        # Also add to monthly refills tracker for the current month (only if not already tracked)
        if isinstance(refill_date, str):
            refill_dt = datetime.datetime.strptime(refill_date, "%Y-%m-%d").date()
        else:
            refill_dt = refill_date or datetime.date.today()
        
        month_start = month_start_for(refill_dt)
        now_iso = datetime.datetime.now().isoformat()
        credit_months = max(1, int(credit_months or 1))
        refill_payload = {
            "member_id": member_id,
            "month_start": month_start,
            "amount": 25.00,
            "refilled_at": now_iso,
            "notes": build_refill_note_with_credit("Auto-marked from daily refill list", credit_months),
        }
        
        # Try to insert, or update if it already exists
        try:
            pg.from_("member_monthly_refills").insert(refill_payload).execute()
        except Exception:
            # Record might already exist, try to update it
            pg.from_("member_monthly_refills").update({
                "refilled_at": now_iso,
                "notes": build_refill_note_with_credit("Auto-marked from daily refill list", credit_months)
            }).eq("member_id", member_id).eq("month_start", month_start).execute()
        
        return True, ""
    except Exception as exc:
        return False, str(exc)


def skip_member_gift_card_refill(
    pg: SyncPostgrestClient,
    member_id,
) -> tuple[bool, str]:
    """Skip refill for a member - just update next refill date without creating monthly record."""
    if member_id in {None, ""}:
        return False, "Member is required."
    try:
        # Fetch the member to get their tier and next_billing_date
        member_data = pg.from_("members").select("tier, next_billing_date").eq("id", member_id).execute().data
        if not member_data:
            return False, "Member not found"
        
        member = member_data[0]
        tier = member.get("tier", "Monthly")
        next_billing_date = member.get("next_billing_date")
        
        # Calculate next refill date based on tier
        if tier == "Annual":
            # For annual members, next refill is at the beginning of next month
            today = datetime.date.today()
            # First day of next month
            next_refill = (today.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        else:  # Monthly
            # For monthly members, next refill is after next billing date
            if next_billing_date:
                try:
                    if isinstance(next_billing_date, str):
                        next_refill_dt = datetime.datetime.strptime(next_billing_date, "%Y-%m-%d").date()
                    else:
                        next_refill_dt = next_billing_date
                    # Add a month to the next billing date
                    next_refill = (next_refill_dt.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
                except Exception:
                    next_refill = (datetime.date.today().replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
            else:
                next_refill = (datetime.date.today().replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        
        # Only update the next refill date, don't create a monthly record
        update_data = {
            "next_gift_card_refill_date": next_refill.isoformat()
        }
        pg.from_("members").update(update_data).eq("id", member_id).execute()
        
        return True, ""
    except Exception as exc:
        return False, str(exc)


def parse_refill_credit_months(note_text: str) -> int:
    match = re.search(r"\[credit_months=(\d+)\]", str(note_text or ""))
    if not match:
        return 1
    try:
        return max(1, int(match.group(1)))
    except Exception:
        return 1


def build_refill_note_with_credit(note_text: str, credit_months: int) -> str:
    base = re.sub(r"\s*\[credit_months=\d+\]\s*", " ", str(note_text or "")).strip()
    credit_months = max(1, int(credit_months or 1))
    if credit_months <= 1:
        return base
    if base:
        return f"{base} [credit_months={credit_months}]"
    return f"[credit_months={credit_months}]"


def member_locker_label(member: dict) -> str:
    full_name = f"{member.get('last_name', '')}, {member.get('first_name', '')}".strip(", ")
    locker = str(member.get("locker") or "").strip() or "—"
    if full_name:
        return f"Locker {locker} | {full_name}"
    return f"Locker {locker}"


def _enroll_member_in_loyalty(
    pg: SyncPostgrestClient,
    member_id: str,
    first_name: str,
    last_name: str,
    phone: str = "",
    email: str = "",
):
    """Create or link a loyalty contact for a newly created member.

    Safe to call multiple times — merges by phone/name so no duplicate is created.
    Must be called after the settings helpers are defined (load/save_pos_loyalty_*).
    """
    try:
        existing = load_pos_loyalty_customers(pg)
        points = load_pos_loyalty_points(pg)

        cid = "lc_m" + str(member_id)
        incoming = [
            {
                "id": cid,
                "first_name": first_name,
                "last_name": last_name,
                "phone": phone,
                "email": email,
                "member_id": str(member_id),
                "external_id": "",
                "source": "member",
            }
        ]
        merged, _added, _updated, _imported_points = merge_loyalty_contacts(existing, incoming)
        # Ensure every contact that phone/name-matches the new member ID gets linked.
        for contact in merged:
            if contact.get("member_id") in {None, ""} and str(contact.get("id")) == cid:
                contact["member_id"] = str(member_id)
        # Initialize points to 0 for this member if not already set.
        mid_key = str(member_id)
        if mid_key not in points:
            points[mid_key] = 0
        save_pos_loyalty_customers(pg, merged)
        save_pos_loyalty_points(pg, points)
    except Exception:
        # Never block member creation if loyalty enrolment fails.
        pass


def add_member(pg: SyncPostgrestClient, first_name, last_name, email, phone, tier, locker, months):
    today = datetime.date.today().strftime("%Y-%m-%d")
    payload = {
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "phone": phone,
        "tier": tier,
        "status": "Active",
        "locker": locker or "—",
        "join_date": today,
        "next_billing_date": advance_billing(today, tier, months),
        "last_payment_date": today,
        "last_reminder": "None",
    }
    inserted_id = None
    try:
        resp = pg.from_("members").insert(payload).execute()
        data = getattr(resp, "data", None) or []
        if data and isinstance(data[0], dict):
            inserted_id = data[0].get("id")
    except Exception:
        payload.pop("phone", None)
        resp = pg.from_("members").insert(payload).execute()
        data = getattr(resp, "data", None) or []
        if data and isinstance(data[0], dict):
            inserted_id = data[0].get("id")

    if inserted_id is None:
        try:
            rows = (
                pg.from_("members")
                .select("id")
                .eq("first_name", str(first_name).strip())
                .eq("last_name", str(last_name).strip())
                .order("id", desc=True)
                .limit(1)
                .execute()
                .data or []
            )
            if rows:
                inserted_id = rows[0]["id"]
        except Exception:
            pass

    if inserted_id is not None:
        _enroll_member_in_loyalty(pg, str(inserted_id), str(first_name).strip(), str(last_name).strip(), str(phone or "").strip(), str(email or "").strip())

    return payload


def gift_card_refill_due_on_activation(tier: str) -> str:
    today = datetime.date.today()
    tier_text = str(tier or "").strip().lower()
    if tier_text == "annual":
        return today.replace(day=1).isoformat()
    return today.isoformat()


def _parse_optional_iso_date(value) -> datetime.date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(text[:10])
    except ValueError:
        return None


def update_member(
    pg: SyncPostgrestClient,
    member_id,
    first_name,
    last_name,
    email,
    phone,
    locker,
    status,
    tier=None,
    next_billing_date=None,
    last_payment_date=...,
):
    previous_status = ""
    previous_tier = ""
    try:
        existing_rows = (
            pg.from_("members")
            .select("status, tier")
            .eq("id", member_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if existing_rows:
            previous_status = str(existing_rows[0].get("status") or "").strip().lower()
            previous_tier = str(existing_rows[0].get("tier") or "").strip()
    except Exception:
        previous_status = ""
        previous_tier = ""

    payload = {
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "phone": phone,
        "locker": locker,
        "status": status,
    }
    if tier:
        payload["tier"] = tier
    if next_billing_date is not None:
        payload["next_billing_date"] = str(next_billing_date).strip() or None
    if last_payment_date is not ...:
        payload["last_payment_date"] = str(last_payment_date).strip() or None
    try:
        pg.from_("members").update(payload).eq("id", member_id).execute()
    except Exception:
        payload.pop("phone", None)
        pg.from_("members").update(payload).eq("id", member_id).execute()

    new_status = str(status or "").strip().lower()
    transitioned_to_active = new_status == "active" and previous_status not in {"", "active"}
    if transitioned_to_active:
        effective_tier = str(tier or previous_tier or "Monthly").strip()
        try:
            pg.from_("members").update(
                {"next_gift_card_refill_date": gift_card_refill_due_on_activation(effective_tier)}
            ).eq("id", member_id).execute()
        except Exception:
            # Keep member edits working even if refill columns are not present yet.
            pass


def delete_member(pg: SyncPostgrestClient, member_id):
    pg.from_("members").delete().eq("id", member_id).execute()


def process_payment(pg: SyncPostgrestClient, member_id, tier, current_due, months):
    today = datetime.date.today().strftime("%Y-%m-%d")
    pg.from_("members").update(
        {
            "status": "Active",
            "next_billing_date": advance_billing(current_due, tier, months),
            "last_payment_date": today,
            "last_reminder": "None",
        }
    ).eq("id", member_id).execute()

    # Monthly renewals/reactivations should show in refill reminders immediately.
    try:
        pg.from_("members").update(
            {"next_gift_card_refill_date": gift_card_refill_due_on_activation(str(tier or "Monthly"))}
        ).eq("id", member_id).execute()
    except Exception:
        # Keep payment flow working even if refill tracking columns are not present.
        pass


def fetch_member_monthly_drinks(
    pg: SyncPostgrestClient,
    member_id=None,
    month_start: str | None = None,
) -> list[dict]:
    try:
        query = (
            pg.from_("member_monthly_drinks")
            .select("member_id, month_start, alcoholic_drinks, non_alcoholic_drinks, total_drinks")
            .order("month_start", desc=True)
        )
        if member_id is not None:
            query = query.eq("member_id", member_id)
        if month_start:
            query = query.eq("month_start", month_start)
        return query.execute().data or []
    except Exception:
        return []


def increment_member_monthly_drinks(
    pg: SyncPostgrestClient,
    member_id,
    drink_type: str,
    amount: int = 1,
):
    if member_id in {None, ""}:
        return
    month_start = month_start_for()
    amount = max(0, int(amount or 0))
    if amount == 0:
        return

    try:
        rows = (
            pg.from_("member_monthly_drinks")
            .select("member_id, month_start, alcoholic_drinks, non_alcoholic_drinks")
            .eq("member_id", member_id)
            .eq("month_start", month_start)
            .limit(1)
            .execute()
            .data
            or []
        )
        if rows:
            row = rows[0]
            alc = int(row.get("alcoholic_drinks") or 0)
            non_alc = int(row.get("non_alcoholic_drinks") or 0)
            if drink_type == "alcoholic":
                alc += amount
            else:
                non_alc += amount
            pg.from_("member_monthly_drinks").update(
                {
                    "alcoholic_drinks": alc,
                    "non_alcoholic_drinks": non_alc,
                }
            ).eq("member_id", member_id).eq("month_start", month_start).execute()
            return

        payload = {
            "member_id": member_id,
            "month_start": month_start,
            "alcoholic_drinks": amount if drink_type == "alcoholic" else 0,
            "non_alcoholic_drinks": amount if drink_type != "alcoholic" else 0,
        }
        pg.from_("member_monthly_drinks").insert(payload).execute()
    except Exception:
        # Do not block seat operations if monthly analytics storage is unavailable.
        return


def fetch_member_monthly_refills(
    pg: SyncPostgrestClient,
    member_id=None,
    month_start: str | None = None,
) -> list[dict]:
    try:
        query = (
            pg.from_("member_monthly_refills")
            .select("member_id, month_start, amount, refilled_at, notes")
            .order("month_start", desc=True)
            .order("member_id")
        )
        if member_id is not None:
            query = query.eq("member_id", member_id)
        if month_start:
            query = query.eq("month_start", month_start)
        return query.execute().data or []
    except Exception:
        return []


def mark_member_monthly_refill(
    pg: SyncPostgrestClient,
    member_id,
    month_start: str | None = None,
    amount: float = 25.0,
    notes: str = "",
    credit_months: int = 1,
) -> tuple[bool, str]:
    if member_id in {None, ""}:
        return False, "Member is required."
    month_start = month_start or month_start_for()
    amount = round(max(0.0, float(amount or 0.0)), 2)
    note_text = build_refill_note_with_credit(str(notes or "").strip(), int(credit_months or 1))
    now_iso = datetime.datetime.utcnow().isoformat()

    try:
        rows = (
            pg.from_("member_monthly_refills")
            .select("member_id")
            .eq("member_id", member_id)
            .eq("month_start", month_start)
            .limit(1)
            .execute()
            .data
            or []
        )
        payload = {
            "amount": amount,
            "notes": note_text,
            "refilled_at": now_iso,
        }
        if rows:
            (
                pg.from_("member_monthly_refills")
                .update(payload)
                .eq("member_id", member_id)
                .eq("month_start", month_start)
                .execute()
            )
        else:
            payload.update(
                {
                    "member_id": member_id,
                    "month_start": month_start,
                }
            )
            pg.from_("member_monthly_refills").insert(payload).execute()
        return True, ""
    except Exception as exc:
        return False, str(exc)


def unmark_member_monthly_refill(
    pg: SyncPostgrestClient,
    member_id,
    month_start: str | None = None,
) -> tuple[bool, str]:
    if member_id in {None, ""}:
        return False, "Member is required."
    month_start = month_start or month_start_for()
    try:
        (
            pg.from_("member_monthly_refills")
            .delete()
            .eq("member_id", member_id)
            .eq("month_start", month_start)
            .execute()
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def apply_refill_credit_adjustment(
    pg: SyncPostgrestClient,
    member_id,
    extra_months: int,
    month_start: str | None = None,
) -> tuple[bool, str]:
    if member_id in {None, ""}:
        return False, "Member is required."
    extra_months = max(1, int(extra_months or 1))
    month_start = month_start or month_start_for()
    now_iso = datetime.datetime.utcnow().isoformat()

    try:
        rows = (
            pg.from_("member_monthly_refills")
            .select("member_id, notes, amount")
            .eq("member_id", member_id)
            .eq("month_start", month_start)
            .limit(1)
            .execute()
            .data
            or []
        )

        if rows:
            existing = rows[0]
            existing_notes = str(existing.get("notes") or "").strip()
            current_credit = parse_refill_credit_months(existing_notes)
            next_credit = current_credit + extra_months
            next_notes = build_refill_note_with_credit(existing_notes, next_credit)
            (
                pg.from_("member_monthly_refills")
                .update({"notes": next_notes, "refilled_at": now_iso})
                .eq("member_id", member_id)
                .eq("month_start", month_start)
                .execute()
            )
            return True, ""

        payload = {
            "member_id": member_id,
            "month_start": month_start,
            "amount": 0.0,
            "refilled_at": now_iso,
            "notes": build_refill_note_with_credit("Tracking catch-up adjustment", extra_months),
        }
        pg.from_("member_monthly_refills").insert(payload).execute()
        return True, ""
    except Exception as exc:
        return False, str(exc)


def backfill_missing_gift_card_refill_dates(pg: SyncPostgrestClient) -> int:
    """Backfill missing due dates for active monthly members not refilled this month."""
    updated = 0
    try:
        month_rows = fetch_member_monthly_refills(pg, month_start=month_start_for())
        refilled_this_month = {str(row.get("member_id")) for row in month_rows}
        active_monthly = (
            pg.from_("members")
            .select("id")
            .eq("status", "Active")
            .eq("tier", "Monthly")
            .is_("next_gift_card_refill_date", "null")
            .execute()
            .data
            or []
        )
        for member in active_monthly:
            member_id = str(member.get("id") or "").strip()
            if not member_id or member_id in refilled_this_month:
                continue
            try:
                pg.from_("members").update(
                    {"next_gift_card_refill_date": datetime.date.today().isoformat()}
                ).eq("id", member_id).execute()
                updated += 1
            except Exception:
                continue
    except Exception:
        return updated
    return updated


def fetch_gift_card_refill_due(pg: SyncPostgrestClient):
    """Fetch members due for gift card refill from the view."""
    # Keep old reactivations from being skipped in the due list.
    backfill_missing_gift_card_refill_dates(pg)

    try:
        members = (
            pg.from_("gift_card_refill_due")
            .select("*")
            .execute()
            .data or []
        )
        return members
    except Exception:
        return []


def fetch_daily_sales_ledger(
    pg: SyncPostgrestClient,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    try:
        query = (
            pg.from_("daily_sales_ledger")
            .select(
                "sale_date, cash_sales, credit_sales, cash_taken, cash_deposit, notes, updated_at"
            )
            .order("sale_date", desc=True)
        )
        if start_date:
            query = query.gte("sale_date", start_date)
        if end_date:
            query = query.lte("sale_date", end_date)
        return query.execute().data or []
    except Exception:
        return []


def save_daily_sales_ledger_entry(
    pg: SyncPostgrestClient,
    sale_date: str,
    cash_sales: float,
    credit_sales: float,
    cash_taken: float = 0.0,
    cash_deposit: float = 0.0,
    notes: str = "",
) -> tuple[bool, str]:
    sale_date = str(sale_date or "").strip()
    if not sale_date:
        return False, "Ledger date is required."

    payload = {
        "cash_sales": round(max(0.0, float(cash_sales or 0.0)), 2),
        "credit_sales": round(max(0.0, float(credit_sales or 0.0)), 2),
        "cash_taken": round(max(0.0, float(cash_taken or 0.0)), 2),
        "cash_deposit": round(max(0.0, float(cash_deposit or 0.0)), 2),
        "notes": str(notes or "").strip(),
    }

    try:
        existing = (
            pg.from_("daily_sales_ledger")
            .select("sale_date, cash_sales, credit_sales, cash_taken, cash_deposit, notes")
            .eq("sale_date", sale_date)
            .limit(1)
            .execute()
            .data
            or []
        )
        previous = existing[0] if existing else None
        if existing:
            pg.from_("daily_sales_ledger").update(payload).eq("sale_date", sale_date).execute()
        else:
            payload["sale_date"] = sale_date
            pg.from_("daily_sales_ledger").insert(payload).execute()
        current = {"sale_date": sale_date, **payload}
        record_daily_sales_ledger_audit(
            pg,
            sale_date,
            "ledger_updated" if previous else "ledger_created",
            "ledger_day",
            {
                "previous": previous or {},
                "current": current,
            },
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def delete_daily_sales_ledger_entry(
    pg: SyncPostgrestClient,
    sale_date: str,
) -> tuple[bool, str]:
    sale_date = str(sale_date or "").strip()
    if not sale_date:
        return False, "Ledger date is required."
    try:
        current_rows = (
            pg.from_("daily_sales_ledger")
            .select("sale_date, cash_sales, credit_sales, cash_taken, cash_deposit, notes")
            .eq("sale_date", sale_date)
            .limit(1)
            .execute()
            .data
            or []
        )
        deduction_rows = fetch_daily_sales_cash_deductions(pg, sale_date=sale_date)
        if deduction_rows:
            pg.from_("daily_sales_cash_deductions").delete().eq("sale_date", sale_date).execute()
        pg.from_("daily_sales_ledger").delete().eq("sale_date", sale_date).execute()
        record_daily_sales_ledger_audit(
            pg,
            sale_date,
            "ledger_deleted",
            "ledger_day",
            {
                "deleted": current_rows[0] if current_rows else {"sale_date": sale_date},
                "deleted_deductions": deduction_rows,
            },
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def ledger_month_start(sale_date: str) -> str:
    raw = str(sale_date or "").strip()
    try:
        dt = datetime.datetime.strptime(raw, "%Y-%m-%d").date()
        return month_start_for(dt)
    except Exception:
        return month_start_for()


def build_daily_ledger_display_row(row: dict) -> dict:
    cash_sales = round(float(row.get("cash_sales") or 0.0), 2)
    credit_sales = round(float(row.get("credit_sales") or 0.0), 2)
    cash_taken = round(float(row.get("cash_taken") or 0.0), 2)
    cash_deposit = round(float(row.get("cash_deposit") or 0.0), 2)
    closed_register_withdrawn = round(float(row.get("closed_register_withdrawn") or 0.0), 2)
    remaining_closed_cash = round(cash_deposit - closed_register_withdrawn, 2)
    total_sales = round(cash_sales + credit_sales, 2)
    expected_deposit = round(cash_sales - cash_taken, 2)
    deposit_variance = round(cash_deposit - expected_deposit, 2)
    return {
        "Date": str(row.get("sale_date") or ""),
        "Cash Sales": cash_sales,
        "Credit Sales": credit_sales,
        "Total Sales": total_sales,
        "Cash Taken": cash_taken,
        "Deduction Count": int(row.get("deduction_count") or 0),
        "Expected Deposit": expected_deposit,
        "Cash Deposited": cash_deposit,
        "Closed Register Withdrawn": closed_register_withdrawn,
        "Remaining Closed Cash": remaining_closed_cash,
        "Deposit Variance": deposit_variance,
        "Notes": str(row.get("notes") or ""),
        "Updated": str(row.get("updated_at") or ""),
    }


def summarize_closed_register_withdrawals(deduction_rows: list[dict]) -> dict[str, dict]:
    summary = {}
    for row in deduction_rows or []:
        source_day = str(row.get("source_sale_date") or row.get("sale_date") or "").strip()
        withdrawal_day = str(row.get("withdrawal_date") or "").strip()
        if not source_day:
            continue
        if source_day == withdrawal_day:
            continue
        bucket = summary.setdefault(
            source_day,
            {
                "closed_register_withdrawn": 0.0,
                "closed_register_withdrawal_count": 0,
            },
        )
        bucket["closed_register_withdrawn"] += round(float(row.get("amount") or 0.0), 2)
        bucket["closed_register_withdrawal_count"] += 1

    for bucket in summary.values():
        bucket["closed_register_withdrawn"] = round(
            float(bucket.get("closed_register_withdrawn") or 0.0),
            2,
        )
    return summary


def fetch_daily_sales_cash_deductions(
    pg: SyncPostgrestClient,
    sale_date: str | None = None,
    source_sale_date: str | None = None,
    withdrawal_date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict]:
    try:
        query = (
            pg.from_("daily_sales_cash_deductions")
            .select("id, sale_date, source_sale_date, withdrawal_date, amount, note, created_at")
            .order("sale_date", desc=True)
            .order("created_at", desc=True)
        )
        if sale_date:
            query = query.eq("sale_date", sale_date)
        if source_sale_date:
            query = query.eq("source_sale_date", source_sale_date)
        if withdrawal_date:
            query = query.eq("withdrawal_date", withdrawal_date)
        if start_date:
            query = query.gte("sale_date", start_date)
        if end_date:
            query = query.lte("sale_date", end_date)
        return query.execute().data or []
    except Exception:
        return []


def fetch_daily_sales_ledger_audit(
    pg: SyncPostgrestClient,
    sale_date: str | None = None,
    limit: int = 100,
) -> list[dict]:
    try:
        query = (
            pg.from_("daily_sales_ledger_audit")
            .select("id, sale_date, action, entity_type, snapshot, created_at")
            .order("created_at", desc=True)
            .limit(max(1, int(limit or 100)))
        )
        if sale_date:
            query = query.eq("sale_date", sale_date)
        return query.execute().data or []
    except Exception:
        return []


def record_daily_sales_ledger_audit(
    pg: SyncPostgrestClient,
    sale_date: str,
    action: str,
    entity_type: str,
    snapshot: dict,
):
    try:
        pg.from_("daily_sales_ledger_audit").insert(
            {
                "sale_date": str(sale_date or "").strip(),
                "action": str(action or "").strip(),
                "entity_type": str(entity_type or "").strip(),
                "snapshot": snapshot or {},
            }
        ).execute()
    except Exception:
        return


def ensure_daily_sales_ledger_row(
    pg: SyncPostgrestClient,
    sale_date: str,
):
    sale_date = str(sale_date or "").strip()
    if not sale_date:
        return
    try:
        existing = (
            pg.from_("daily_sales_ledger")
            .select("sale_date")
            .eq("sale_date", sale_date)
            .limit(1)
            .execute()
            .data
            or []
        )
        if existing:
            return
        pg.from_("daily_sales_ledger").insert(
            {
                "sale_date": sale_date,
                "cash_sales": 0.0,
                "credit_sales": 0.0,
                "cash_taken": 0.0,
                "cash_deposit": 0.0,
                "notes": "",
            }
        ).execute()
    except Exception:
        return


def ensure_daily_sales_cash_deduction_columns(pg: SyncPostgrestClient):
    """Backfill missing fields so older rows remain compatible."""
    try:
        rows = (
            pg.from_("daily_sales_cash_deductions")
            .select("id, sale_date, source_sale_date, withdrawal_date")
            .limit(3000)
            .execute()
            .data
            or []
        )
    except Exception:
        return

    for row in rows:
        row_id = row.get("id")
        sale_date = str(row.get("sale_date") or "").strip()
        source_sale_date = str(row.get("source_sale_date") or "").strip()
        withdrawal_date = str(row.get("withdrawal_date") or "").strip()
        patch = {}
        if not source_sale_date and sale_date:
            patch["source_sale_date"] = sale_date
        if not withdrawal_date:
            patch["withdrawal_date"] = str(row.get("created_at") or "")[:10] or sale_date
        if patch and row_id not in {None, ""}:
            try:
                pg.from_("daily_sales_cash_deductions").update(patch).eq("id", row_id).execute()
            except Exception:
                continue


def sync_daily_sales_ledger_cash_taken(
    pg: SyncPostgrestClient,
    sale_date: str,
) -> float:
    sale_date = str(sale_date or "").strip()
    if not sale_date:
        return 0.0

    deductions = fetch_daily_sales_cash_deductions(pg, sale_date=sale_date)
    total = round(sum(float(row.get("amount") or 0.0) for row in deductions), 2)
    ensure_daily_sales_ledger_row(pg, sale_date)
    try:
        (
            pg.from_("daily_sales_ledger")
            .update({"cash_taken": total})
            .eq("sale_date", sale_date)
            .execute()
        )
    except Exception:
        return total
    return total


def add_daily_sales_cash_deduction(
    pg: SyncPostgrestClient,
    sale_date: str,
    amount: float,
    source_sale_date: str | None = None,
    withdrawal_date: str | None = None,
    note: str = "",
) -> tuple[bool, str]:
    sale_date = str(sale_date or "").strip()
    source_sale_date = str(source_sale_date or sale_date).strip()
    withdrawal_date = str(withdrawal_date or datetime.date.today().strftime("%Y-%m-%d")).strip()
    amount = round(max(0.0, float(amount or 0.0)), 2)
    if not sale_date or not source_sale_date:
        return False, "Source register day is required."
    if amount <= 0:
        return False, "Deduction amount must be greater than zero."

    try:
        ensure_daily_sales_ledger_row(pg, source_sale_date)
        ensure_daily_sales_cash_deduction_columns(pg)
        result = (
            pg.from_("daily_sales_cash_deductions")
            .insert(
                {
                    "sale_date": source_sale_date,
                    "source_sale_date": source_sale_date,
                    "withdrawal_date": withdrawal_date,
                    "amount": amount,
                    "note": str(note or "").strip(),
                }
            )
            .execute()
        )
        inserted = (result.data or [{}])[0]
        new_total = sync_daily_sales_ledger_cash_taken(pg, source_sale_date)
        record_daily_sales_ledger_audit(
            pg,
            source_sale_date,
            "cash_deduction_added",
            "cash_deduction",
            {
                "deduction": inserted,
                "entry_day": sale_date,
                "source_day": source_sale_date,
                "withdrawal_day": withdrawal_date,
                "cash_taken_total": new_total,
            },
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def delete_daily_sales_cash_deduction(
    pg: SyncPostgrestClient,
    deduction_id,
) -> tuple[bool, str]:
    if deduction_id in {None, ""}:
        return False, "Deduction id is required."
    try:
        rows = (
            pg.from_("daily_sales_cash_deductions")
            .select("id, sale_date, source_sale_date, withdrawal_date, amount, note, created_at")
            .eq("id", deduction_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not rows:
            return False, "Deduction not found."
        deduction = rows[0]
        source_sale_date = str(
            deduction.get("source_sale_date") or deduction.get("sale_date") or ""
        ).strip()
        pg.from_("daily_sales_cash_deductions").delete().eq("id", deduction_id).execute()
        new_total = sync_daily_sales_ledger_cash_taken(pg, source_sale_date)
        record_daily_sales_ledger_audit(
            pg,
            source_sale_date,
            "cash_deduction_deleted",
            "cash_deduction",
            {
                "deduction": deduction,
                "source_day": source_sale_date,
                "withdrawal_day": str(deduction.get("withdrawal_date") or ""),
                "cash_taken_total": new_total,
            },
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def update_daily_sales_cash_deduction(
    pg: SyncPostgrestClient,
    deduction_id,
    source_sale_date: str,
    withdrawal_date: str,
    amount: float,
    note: str = "",
) -> tuple[bool, str]:
    if deduction_id in {None, ""}:
        return False, "Deduction id is required."

    source_sale_date = str(source_sale_date or "").strip()
    withdrawal_date = str(withdrawal_date or "").strip()
    amount = round(max(0.0, float(amount or 0.0)), 2)
    if not source_sale_date:
        return False, "Source register day is required."
    if not withdrawal_date:
        return False, "Withdrawal date is required."
    if amount <= 0:
        return False, "Deduction amount must be greater than zero."

    try:
        rows = (
            pg.from_("daily_sales_cash_deductions")
            .select("id, sale_date, source_sale_date, withdrawal_date, amount, note, created_at")
            .eq("id", deduction_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not rows:
            return False, "Deduction not found."

        existing = rows[0]
        previous_source_day = str(existing.get("source_sale_date") or existing.get("sale_date") or "").strip()
        ensure_daily_sales_ledger_row(pg, source_sale_date)
        (
            pg.from_("daily_sales_cash_deductions")
            .update(
                {
                    "sale_date": source_sale_date,
                    "source_sale_date": source_sale_date,
                    "withdrawal_date": withdrawal_date,
                    "amount": amount,
                    "note": str(note or "").strip(),
                }
            )
            .eq("id", deduction_id)
            .execute()
        )

        if previous_source_day and previous_source_day != source_sale_date:
            sync_daily_sales_ledger_cash_taken(pg, previous_source_day)
        new_total = sync_daily_sales_ledger_cash_taken(pg, source_sale_date)
        record_daily_sales_ledger_audit(
            pg,
            source_sale_date,
            "cash_deduction_updated",
            "cash_deduction",
            {
                "previous": existing,
                "deduction": {
                    "id": deduction_id,
                    "source_sale_date": source_sale_date,
                    "withdrawal_date": withdrawal_date,
                    "amount": amount,
                    "note": str(note or "").strip(),
                },
                "cash_taken_total": new_total,
            },
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def summarize_daily_sales_cash_deductions(deduction_rows: list[dict]) -> dict[str, dict]:
    summary = {}
    for row in deduction_rows or []:
        sale_date = str(row.get("source_sale_date") or row.get("sale_date") or "").strip()
        if not sale_date:
            continue
        bucket = summary.setdefault(
            sale_date,
            {
                "cash_taken": 0.0,
                "deduction_count": 0,
                "latest_created_at": "",
            },
        )
        bucket["cash_taken"] += round(float(row.get("amount") or 0.0), 2)
        bucket["deduction_count"] += 1
        created_at = str(row.get("created_at") or "")
        if created_at and created_at > str(bucket.get("latest_created_at") or ""):
            bucket["latest_created_at"] = created_at
    for bucket in summary.values():
        bucket["cash_taken"] = round(float(bucket.get("cash_taken") or 0.0), 2)
    return summary


def merge_daily_sales_ledger_rows(
    ledger_rows: list[dict],
    deduction_rows: list[dict],
) -> list[dict]:
    deduction_summary = summarize_daily_sales_cash_deductions(deduction_rows)
    closed_register_summary = summarize_closed_register_withdrawals(deduction_rows)
    merged = {}
    for row in ledger_rows or []:
        sale_date = str(row.get("sale_date") or "").strip()
        if not sale_date:
            continue
        combined = dict(row)
        deduction_info = deduction_summary.get(sale_date, {})
        closed_register_info = closed_register_summary.get(sale_date, {})
        if deduction_info.get("deduction_count", 0) > 0:
            combined["cash_taken"] = deduction_info.get("cash_taken", 0.0)
        combined["deduction_count"] = deduction_info.get("deduction_count", 0)
        combined["closed_register_withdrawn"] = closed_register_info.get("closed_register_withdrawn", 0.0)
        combined["closed_register_withdrawal_count"] = closed_register_info.get(
            "closed_register_withdrawal_count", 0
        )
        merged[sale_date] = combined

    for sale_date, deduction_info in deduction_summary.items():
        if sale_date in merged:
            continue
        merged[sale_date] = {
            "sale_date": sale_date,
            "cash_sales": 0.0,
            "credit_sales": 0.0,
            "cash_taken": deduction_info.get("cash_taken", 0.0),
            "cash_deposit": 0.0,
            "notes": "",
            "updated_at": deduction_info.get("latest_created_at", ""),
            "deduction_count": deduction_info.get("deduction_count", 0),
            "closed_register_withdrawn": 0.0,
            "closed_register_withdrawal_count": 0,
        }

    for sale_date, closed_register_info in closed_register_summary.items():
        if sale_date not in merged:
            merged[sale_date] = {
                "sale_date": sale_date,
                "cash_sales": 0.0,
                "credit_sales": 0.0,
                "cash_taken": 0.0,
                "cash_deposit": 0.0,
                "notes": "",
                "updated_at": "",
                "deduction_count": 0,
                "closed_register_withdrawn": closed_register_info.get("closed_register_withdrawn", 0.0),
                "closed_register_withdrawal_count": closed_register_info.get(
                    "closed_register_withdrawal_count", 0
                ),
            }
        else:
            merged[sale_date]["closed_register_withdrawn"] = closed_register_info.get(
                "closed_register_withdrawn", 0.0
            )
            merged[sale_date]["closed_register_withdrawal_count"] = closed_register_info.get(
                "closed_register_withdrawal_count", 0
            )

    return sorted(
        merged.values(),
        key=lambda row: str(row.get("sale_date") or ""),
        reverse=True,
    )


def format_daily_sales_audit_summary(row: dict) -> str:
    action = str(row.get("action") or "")
    entity_type = str(row.get("entity_type") or "")
    snapshot = row.get("snapshot") or {}
    if not isinstance(snapshot, dict):
        return ""
    if entity_type == "cash_deduction":
        deduction = snapshot.get("deduction") or {}
        amount = round(float(deduction.get("amount") or 0.0), 2)
        note = str(deduction.get("note") or "").strip()
        source_day = str(
            snapshot.get("source_day") or deduction.get("source_sale_date") or deduction.get("sale_date") or ""
        )
        withdrawal_day = str(snapshot.get("withdrawal_day") or deduction.get("withdrawal_date") or "")
        if action == "cash_deduction_added":
            context = ""
            if source_day and withdrawal_day and source_day != withdrawal_day:
                context = f" from {source_day} (entered {withdrawal_day})"
            return f"Added ${amount:,.2f}{context}" + (f" ({note})" if note else "")
        if action == "cash_deduction_deleted":
            context = ""
            if source_day and withdrawal_day and source_day != withdrawal_day:
                context = f" from {source_day} (entered {withdrawal_day})"
            return f"Deleted ${amount:,.2f}{context}" + (f" ({note})" if note else "")
    if entity_type == "ledger_day":
        current = snapshot.get("current") or {}
        cash_sales = round(float(current.get("cash_sales") or 0.0), 2)
        credit_sales = round(float(current.get("credit_sales") or 0.0), 2)
        cash_deposit = round(float(current.get("cash_deposit") or 0.0), 2)
        cash_taken = round(float(current.get("cash_taken") or 0.0), 2)
        if action == "ledger_deleted":
            deleted = snapshot.get("deleted") or current
            return (
                f"Deleted day with cash ${float(deleted.get('cash_sales') or 0.0):,.2f}, "
                f"credit ${float(deleted.get('credit_sales') or 0.0):,.2f}"
            )
        return (
            f"Cash ${cash_sales:,.2f}, credit ${credit_sales:,.2f}, "
            f"taken ${cash_taken:,.2f}, deposit ${cash_deposit:,.2f}"
        )
    return ""


def build_monthly_ledger_print_html(
        month_name: str,
        rows: list[dict],
        totals: dict[str, float],
) -> str:
        def esc(text) -> str:
                txt = str(text or "")
                return (
                        txt.replace("&", "&amp;")
                        .replace("<", "&lt;")
                        .replace(">", "&gt;")
                        .replace('"', "&quot;")
                        .replace("'", "&#39;")
                )

        def money(value) -> str:
                return f"${float(value or 0.0):,.2f}"

        table_rows = []
        for row in sorted(rows or [], key=lambda x: str(x.get("Date") or ""), reverse=True):
                table_rows.append(
                        "<tr>"
                        f"<td>{esc(row.get('Date'))}</td>"
                        f"<td>{money(row.get('Cash Sales'))}</td>"
                        f"<td>{money(row.get('Credit Sales'))}</td>"
                        f"<td>{money(row.get('Total Sales'))}</td>"
                        f"<td>{money(row.get('Cash Taken'))}</td>"
                        f"<td>{money(row.get('Cash Deposited'))}</td>"
                        f"<td>{money(row.get('Deposit Variance'))}</td>"
                        f"<td>{esc(row.get('Notes'))}</td>"
                        "</tr>"
                )

        rows_html = "".join(table_rows)
        generated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        return f"""
<!doctype html>
<html>
<head>
    <meta charset=\"utf-8\" />
    <title>Daily Sales Ledger - {esc(month_name)}</title>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 24px; color: #111; }}
        h1 {{ margin: 0 0 8px 0; font-size: 24px; }}
        .meta {{ margin-bottom: 14px; color: #444; font-size: 13px; }}
        .summary {{ display: grid; grid-template-columns: repeat(3, minmax(180px, 1fr)); gap: 8px; margin: 14px 0 16px 0; }}
        .summary div {{ border: 1px solid #ddd; padding: 8px; border-radius: 6px; }}
        table {{ width: 100%; border-collapse: collapse; }}
        th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; font-size: 12px; }}
        th {{ background: #f3f3f3; }}
        @media print {{
            body {{ margin: 8mm; }}
            .no-print {{ display: none; }}
        }}
    </style>
</head>
<body>
    <div class=\"no-print\" style=\"margin-bottom: 10px;\">
        <button onclick=\"window.print()\">Print</button>
    </div>
    <h1>Daily Sales Ledger - {esc(month_name)}</h1>
    <div class=\"meta\">Generated: {esc(generated_at)}</div>
    <div class=\"summary\">
        <div><strong>Cash Sales</strong><br/>{money(totals.get('cash_sales', 0.0))}</div>
        <div><strong>Credit Sales</strong><br/>{money(totals.get('credit_sales', 0.0))}</div>
        <div><strong>Total Sales</strong><br/>{money(totals.get('total_sales', 0.0))}</div>
        <div><strong>Cash Taken</strong><br/>{money(totals.get('cash_taken', 0.0))}</div>
        <div><strong>Cash Deposited</strong><br/>{money(totals.get('cash_deposited', 0.0))}</div>
        <div><strong>Deposit Variance</strong><br/>{money(totals.get('deposit_variance', 0.0))}</div>
    </div>
    <table>
        <thead>
            <tr>
                <th>Date</th>
                <th>Cash Sales</th>
                <th>Credit Sales</th>
                <th>Total Sales</th>
                <th>Cash Taken</th>
                <th>Cash Deposited</th>
                <th>Deposit Variance</th>
                <th>Notes</th>
            </tr>
        </thead>
        <tbody>
            {rows_html}
        </tbody>
    </table>
</body>
</html>
"""


def _norm(value) -> str:
    return str(value or "").strip()


def _pick(record: dict, *keys: str) -> str:
    for k in keys:
        if k in record and _norm(record[k]):
            return _norm(record[k])
    return ""


def import_members_csv(pg: SyncPostgrestClient, csv_text: str) -> tuple[int, int]:
    reader = csv.DictReader(io.StringIO(csv_text))
    inserted = 0
    skipped = 0
    today = datetime.date.today().strftime("%Y-%m-%d")

    for row in reader:
        first_name = _pick(row, "first_name", "First Name", "first")
        last_name = _pick(row, "last_name", "Last Name", "last")

        if not first_name and not last_name:
            full_name = _pick(row, "name", "Member Name", "full_name")
            if "," in full_name:
                left, right = [x.strip() for x in full_name.split(",", 1)]
                last_name, first_name = left, right
            elif full_name:
                parts = full_name.split()
                first_name = parts[0]
                last_name = " ".join(parts[1:]) if len(parts) > 1 else ""

        if not first_name or not last_name:
            skipped += 1
            continue

        payload = {
            "first_name": first_name,
            "last_name": last_name,
            "email": _pick(row, "email", "Email"),
            "phone": _pick(row, "phone", "Phone", "phone_number", "Phone Number"),
            "tier": _pick(row, "tier", "Tier") or "Monthly",
            "status": _pick(row, "status", "Status") or "Active",
            "locker": _pick(row, "locker", "Locker") or "—",
            "join_date": _pick(row, "join_date", "Join Date", "join") or today,
            "next_billing_date": _pick(
                row,
                "next_billing_date",
                "Next Bill Due",
                "next_bill",
                "Next Bill",
            )
            or today,
            "last_reminder": _pick(row, "last_reminder") or "None",
        }

        inserted_id = None
        try:
            resp = pg.from_("members").insert(payload).execute()
            data = getattr(resp, "data", None) or []
            if data and isinstance(data[0], dict):
                inserted_id = data[0].get("id")
        except Exception:
            payload.pop("phone", None)
            resp = pg.from_("members").insert(payload).execute()
            data = getattr(resp, "data", None) or []
            if data and isinstance(data[0], dict):
                inserted_id = data[0].get("id")
        if inserted_id is not None:
            _enroll_member_in_loyalty(
                pg,
                str(inserted_id),
                payload["first_name"],
                payload["last_name"],
                payload.get("phone", ""),
                payload.get("email", ""),
            )
        inserted += 1

    return inserted, skipped


# ── Settings helpers ───────────────────────────────────────────────────────────

MEMBER_EDIT_UNDO_KEY = "member_edit_undo_v1"
MAX_MEMBER_EDIT_UNDO = 50


def load_member_edit_undo(pg: SyncPostgrestClient) -> list[dict]:
    raw = get_setting(pg, MEMBER_EDIT_UNDO_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if isinstance(item, dict) and item.get("id") is not None:
            out.append(item)
    return out[-MAX_MEMBER_EDIT_UNDO:]


def save_member_edit_undo(pg: SyncPostgrestClient, undo_stack: list[dict]):
    save_setting(
        pg,
        MEMBER_EDIT_UNDO_KEY,
        json.dumps(undo_stack[-MAX_MEMBER_EDIT_UNDO:]),
    )


def clear_member_edit_widget_state(member_id):
    for prefix in (
        "e_fn_",
        "e_ln_",
        "e_em_",
        "e_ph_",
        "e_lk_",
        "e_st_",
        "e_tier_",
        "e_due_",
        "e_last_paid_",
        "save_member_",
        "undo_member_",
        "restore_pick_",
        "restore_snap_",
    ):
        st.session_state.pop(f"{prefix}{member_id}", None)


POS_SCAN_CHANNEL_KEY = "pos_scan_channel"
NAV_SHOW_POS_KEY = "nav_show_pos_v1"
NAV_SHOW_SCANNER_KEY = "nav_show_scanner_v1"
NAV_SHOW_SEATS_KEY = "nav_show_seats_v1"
NAV_SHOW_MEMBERS_KEY = "nav_show_members_v1"
NAV_SHOW_SALES_LEDGER_KEY = "nav_show_sales_ledger_v1"
NAV_SHOW_SCHEDULE_KEY = "nav_show_schedule_v1"
NAV_SHOW_EVENTS_KEY = "nav_show_events_v1"
NAV_SHOW_ORDERING_KEY = "nav_show_ordering_v1"
NAV_SHOW_INBOX_KEY = "nav_show_inbox_v1"
NAV_SHOW_FILES_KEY = "nav_show_files_v1"

AUTOMATIC_MEMBER_EMAILS_ENABLED_KEY = "automatic_member_emails_enabled_v1"
EMAIL_REMINDERS_AUTO_ENABLED_KEY = "email_reminders_auto_enabled_v1"
EMAIL_REMINDERS_AUTO_INTERVAL_MIN_KEY = "email_reminders_auto_interval_min_v1"
EMAIL_REMINDERS_AUTO_LAST_RUN_KEY = "email_reminders_auto_last_run_v1"
EMAIL_REMINDERS_AUTO_LAST_RESULT_KEY = "email_reminders_auto_last_result_v1"
SCHEDULE_STORE_EVENTS_KEY = "schedule_store_events_v1"
SCHEDULE_WEEKLY_SHIFTS_KEY = "schedule_weekly_employee_shifts_v1"
SCHEDULE_EMAIL_TO_KEY = "schedule_email_to_v1"
SCHEDULE_EMPLOYEES_KEY = "schedule_employees_v1"
SCHEDULE_STAFF_AUTO_ENABLED_KEY = "schedule_staff_auto_enabled_v1"
SCHEDULE_STAFF_AUTO_DAY_KEY = "schedule_staff_auto_day_v1"
SCHEDULE_STAFF_LAST_SENT_KEY = "schedule_staff_last_sent_v1"
SCHEDULE_EMAIL_AUTO_ENABLED_KEY = "schedule_email_auto_enabled_v1"
SCHEDULE_EMAIL_MEMBERS_KEY = "schedule_email_include_members_v1"
SCHEDULE_EMAIL_LIST_KEY = "schedule_email_include_list_v1"
PUBLIC_MAILING_LIST_KEY = "public_mailing_list_v1"
SCHEDULE_EMAIL_AUTO_INTERVAL_MIN_KEY = "schedule_email_auto_interval_min_v1"
SCHEDULE_EMAIL_AUTO_LAST_RUN_KEY = "schedule_email_auto_last_run_v1"
SCHEDULE_EMAIL_AUTO_LAST_RESULT_KEY = "schedule_email_auto_last_result_v1"
ORDERING_REPS_KEY = "ordering_sales_reps_v1"
ORDERING_REPS_MIGRATED_KEY = "ordering_sales_reps_migrated_v1"
ORDERING_COMPANIES_KEY = "ordering_companies_v1"


def _format_time_12h(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        hour_txt, minute_txt = raw.split(":", 1)
        hour = int(hour_txt)
        minute = int(minute_txt)
    except Exception:
        return raw
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return raw
    period = "AM" if hour < 12 else "PM"
    hour_12 = hour % 12
    if hour_12 == 0:
        hour_12 = 12
    return f"{hour_12}:{minute:02d} {period}"


def _time_24h_to_parts(
    value: str,
    default_hour: int = 6,
    default_minute: int = 0,
    default_period: str = "PM",
) -> tuple[int, int, str]:
    raw = str(value or "").strip()
    if raw:
        try:
            hour_txt, minute_txt = raw.split(":", 1)
            hour = int(hour_txt)
            minute = int(minute_txt)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                period = "AM" if hour < 12 else "PM"
                hour_12 = hour % 12
                if hour_12 == 0:
                    hour_12 = 12
                return hour_12, minute, period
        except Exception:
            pass
    if default_period not in {"AM", "PM"}:
        default_period = "PM"
    return max(1, min(12, int(default_hour))), max(0, min(59, int(default_minute))), default_period


def _time_parts_to_24h(hour_12: int, minute: int, period: str) -> str:
    hour = max(1, min(12, int(hour_12)))
    minute = max(0, min(59, int(minute)))
    marker = str(period or "PM").strip().upper()
    if marker not in {"AM", "PM"}:
        marker = "PM"
    if marker == "AM":
        hour_24 = 0 if hour == 12 else hour
    else:
        hour_24 = 12 if hour == 12 else hour + 12
    return f"{hour_24:02d}:{minute:02d}"


def _format_datetime_12h(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    normalized = raw.replace("T", " ").replace("Z", "").strip()
    if "." in normalized:
        normalized = normalized.split(".", 1)[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.datetime.strptime(normalized, fmt)
            return dt.strftime("%Y-%m-%d %I:%M %p")
        except Exception:
            continue
    return raw


WEEKLY_SHIFT_SLOTS = [
    {"day": day, "shift": shift, "hours": hours}
    for day in ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday")
    for shift, hours in (("Opening", "10:00 AM - 6:00 PM"), ("Closing", "6:00 PM - 10:00 PM"))
] + [
    {"day": day, "shift": shift, "hours": hours}
    for day in ("Friday", "Saturday")
    for shift, hours in (("Opening", "10:00 AM - 6:00 PM"), ("Closing", "6:00 PM - 12:00 AM"))
]


def load_weekly_employee_shifts(pg: SyncPostgrestClient) -> list[dict]:
    saved = _load_json_list_setting(pg, SCHEDULE_WEEKLY_SHIFTS_KEY)
    saved_by_slot = {
        (str(row.get("day") or ""), str(row.get("shift") or "")): row
        for row in saved
    }
    return [
        {
            "Day": slot["day"],
            "Shift": slot["shift"],
            "Hours": str(saved_by_slot.get((slot["day"], slot["shift"]), {}).get("hours") or "").strip()
            or slot["hours"],
            "Employee": str(saved_by_slot.get((slot["day"], slot["shift"]), {}).get("employee") or ""),
        }
        for slot in WEEKLY_SHIFT_SLOTS
    ]


def save_weekly_employee_shifts(pg: SyncPostgrestClient, rows: list[dict]):
    if hasattr(rows, "to_dict"):
        rows = rows.to_dict("records")
    by_slot = {
        (str(row.get("Day") or ""), str(row.get("Shift") or "")): row
        for row in rows
        if isinstance(row, dict)
    }
    clean = [
        {
            "day": slot["day"],
            "shift": slot["shift"],
            "hours": str(by_slot.get((slot["day"], slot["shift"]), {}).get("Hours") or "").strip()
            or slot["hours"],
            "employee": str(by_slot.get((slot["day"], slot["shift"]), {}).get("Employee") or "").strip(),
        }
        for slot in WEEKLY_SHIFT_SLOTS
    ]
    _save_json_list_setting(pg, SCHEDULE_WEEKLY_SHIFTS_KEY, clean)


def load_store_events_schedule(pg: SyncPostgrestClient) -> list[dict]:
    rows = _load_json_list_setting(pg, SCHEDULE_STORE_EVENTS_KEY)
    out = []
    for row in rows:
        title = str(row.get("title") or "").strip()
        event_date = str(row.get("event_date") or "").strip()
        if not title or not event_date:
            continue
        try:
            datetime.datetime.strptime(event_date, "%Y-%m-%d")
        except Exception:
            continue
        all_day = _setting_bool(row.get("all_day"), True)
        start_time = str(row.get("start_time") or "").strip()
        if start_time:
            try:
                start_time = datetime.datetime.strptime(start_time, "%H:%M").strftime("%H:%M")
            except Exception:
                start_time = ""
        location = str(row.get("location") or "").strip()
        notes = str(row.get("notes") or "").strip()
        event_id = str(
            row.get("id")
            or hashlib.sha1(f"{title.lower()}|{event_date}|{start_time}|{location.lower()}".encode("utf-8")).hexdigest()[:12]
        )
        out.append(
            {
                "id": event_id,
                "title": title,
                "event_date": event_date,
                "all_day": all_day,
                "start_time": "" if all_day else start_time,
                "location": location,
                "notes": notes,
            }
        )
    return sorted(
        out,
        key=lambda item: (
            str(item.get("event_date") or ""),
            str(item.get("start_time") or "99:99"),
            str(item.get("title") or "").lower(),
        ),
    )


def save_store_events_schedule(pg: SyncPostgrestClient, events: list[dict]):
    clean = []
    for row in events or []:
        title = str(row.get("title") or "").strip()
        event_date = str(row.get("event_date") or "").strip()
        if not title or not event_date:
            continue
        try:
            datetime.datetime.strptime(event_date, "%Y-%m-%d")
        except Exception:
            continue
        all_day = _setting_bool(row.get("all_day"), True)
        start_time = str(row.get("start_time") or "").strip()
        if start_time:
            try:
                start_time = datetime.datetime.strptime(start_time, "%H:%M").strftime("%H:%M")
            except Exception:
                start_time = ""
        location = str(row.get("location") or "").strip()
        notes = str(row.get("notes") or "").strip()
        event_id = str(
            row.get("id")
            or hashlib.sha1(f"{title.lower()}|{event_date}|{start_time}|{location.lower()}".encode("utf-8")).hexdigest()[:12]
        )
        clean.append(
            {
                "id": event_id,
                "title": title,
                "event_date": event_date,
                "all_day": all_day,
                "start_time": "" if all_day else start_time,
                "location": location,
                "notes": notes,
            }
        )
    _save_json_list_setting(pg, SCHEDULE_STORE_EVENTS_KEY, clean)


def _clean_ordering_item_row(row: dict) -> dict:
    import re

    raw_name = str((row or {}).get("name") or "").strip()
    source_price_type = str((row or {}).get("source_price_type") or "box").strip() or "box"
    box_price = round(float((row or {}).get("box_price") or (row or {}).get("unit_cost") or 0.0), 2)
    stick_price = round(float((row or {}).get("stick_price") or 0.0), 2)
    cigars_per_box = max(0, int((row or {}).get("cigars_per_box") or 0))

    # Recover wholesale when old/dirty rows include both wholesale and stick prices in the name.
    embedded = []
    for hit in re.findall(r"\$\s*([\d,]+(?:\.\d{1,2})?)", raw_name):
        try:
            embedded.append(float(hit.replace(",", "")))
        except Exception:
            pass
    if len(embedded) >= 2:
        inferred_box = round(max(embedded), 2)
        inferred_stick = round(min(embedded), 2)
        if inferred_box > box_price:
            box_price = inferred_box
            source_price_type = "embedded_wholesale"
        if stick_price <= 0:
            stick_price = inferred_stick

    # If stored box price looks like per-stick, convert to box-level using count.
    if cigars_per_box > 1 and box_price > 0 and box_price <= 60:
        computed = round(box_price * cigars_per_box, 2)
        if computed > box_price:
            box_price = computed
            source_price_type = "computed_from_stick"

    # If we have both prices and box is not larger than stick, treat stick as per-cigar and compute box.
    if cigars_per_box > 1 and box_price > 0 and stick_price > 0 and box_price <= stick_price * 1.05:
        box_price = round(stick_price * cigars_per_box, 2)
        source_price_type = "computed_from_stick"

    # Clean visual noise from product names.
    clean_name = raw_name
    clean_name = re.sub(r"\$\s*[\d,]+(?:\.\d{1,2})?", "", clean_name)
    clean_name = re.sub(r"\s+", " ", clean_name).strip(" -,:;")

    return {
        "sku": str((row or {}).get("sku") or "").strip(),
        "name": clean_name,
        "box_price": box_price,
        "unit_cost": box_price,
        "boxes": max(0, int((row or {}).get("boxes") or (row or {}).get("quantity") or 0)),
        "quantity": max(0, int((row or {}).get("boxes") or (row or {}).get("quantity") or 0)),
        "stick_price": stick_price,
        "cigars_per_box": cigars_per_box,
        "source_price_type": source_price_type,
        "rep_name": str((row or {}).get("rep_name") or "").strip(),
        "rep_email": parseaddr(str((row or {}).get("rep_email") or "").strip())[1].strip(),
        "notes": str((row or {}).get("notes") or "").strip(),
    }


def _migrate_ordering_sales_reps_to_companies(pg: SyncPostgrestClient):
    if _setting_bool(get_setting(pg, ORDERING_REPS_MIGRATED_KEY)):
        return

    companies = _load_json_list_setting(pg, ORDERING_COMPANIES_KEY)
    reps = _load_json_list_setting(pg, ORDERING_REPS_KEY)
    companies_changed = False

    for company in companies:
        company_name = str(company.get("company") or company.get("name") or "").strip().casefold()
        company_email = parseaddr(
            str(company.get("rep_email") or company.get("email") or "").strip()
        )[1].strip().casefold()
        matching_reps = [
            rep for rep in reps
            if company_name
            and str(rep.get("company") or "").strip().casefold() == company_name
        ]
        matching_by_email = [
            rep for rep in matching_reps
            if company_email
            and parseaddr(str(rep.get("email") or "").strip())[1].strip().casefold()
            == company_email
        ]
        if len(matching_by_email) == 1:
            matching_reps = matching_by_email
        if not matching_reps and company_email:
            matching_reps = [
                rep for rep in reps
                if parseaddr(str(rep.get("email") or "").strip())[1].strip().casefold()
                == company_email
            ]
        if len(matching_reps) != 1:
            continue

        rep = matching_reps[0]
        for company_key, rep_key in (
            ("rep_name", "name"),
            ("rep_email", "email"),
            ("rep_phone", "phone"),
            ("rep_brands", "brands"),
        ):
            if not str(company.get(company_key) or "").strip():
                value = str(rep.get(rep_key) or "").strip()
                if value:
                    company[company_key] = value
                    companies_changed = True

    if companies_changed:
        save_ordering_companies(pg, companies)
    save_setting(pg, ORDERING_REPS_MIGRATED_KEY, "true")


def load_ordering_companies(pg: SyncPostgrestClient) -> list[dict]:
    _migrate_ordering_sales_reps_to_companies(pg)
    rows = _load_json_list_setting(pg, ORDERING_COMPANIES_KEY)
    out = []
    for row in rows:
        company = str(row.get("company") or row.get("name") or "").strip()
        if not company:
            continue
        company_id = str(row.get("id") or hashlib.sha1(company.lower().encode("utf-8")).hexdigest()[:12])
        rep_name = str(row.get("rep_name") or "").strip()
        rep_email = parseaddr(str(row.get("rep_email") or row.get("email") or "").strip())[1].strip()
        source_file = str(row.get("source_file") or "").strip()
        order_note = str(row.get("order_note") or "").strip()
        raw_rows = row.get("order_rows") if isinstance(row.get("order_rows"), list) else []
        clean_rows = []
        for item in raw_rows:
            if isinstance(item, dict):
                clean_item = _clean_ordering_item_row(item)
                if clean_item.get("name"):
                    clean_rows.append(clean_item)
        out.append(
            {
                "id": company_id,
                "company": company,
                "rep_name": rep_name,
                "rep_email": rep_email,
                "rep_phone": str(row.get("rep_phone") or "").strip(),
                "rep_brands": str(row.get("rep_brands") or "").strip(),
                "ordering_url": str(row.get("ordering_url") or "").strip(),
                "payment_terms": str(row.get("payment_terms") or "").strip(),
                "price_list_file": str(row.get("price_list_file") or "").strip(),
                "active": _setting_bool(row.get("active"), True),
                "source_file": source_file,
                "order_note": order_note,
                "order_rows": clean_rows,
            }
        )
    return sorted(out, key=lambda item: str(item.get("company") or "").lower())


def save_ordering_companies(pg: SyncPostgrestClient, companies: list[dict]):
    clean = []
    for row in companies or []:
        company = str((row or {}).get("company") or (row or {}).get("name") or "").strip()
        if not company:
            continue
        company_id = str((row or {}).get("id") or hashlib.sha1(company.lower().encode("utf-8")).hexdigest()[:12])
        rep_name = str((row or {}).get("rep_name") or "").strip()
        rep_email = parseaddr(str((row or {}).get("rep_email") or (row or {}).get("email") or "").strip())[1].strip()
        source_file = str((row or {}).get("source_file") or "").strip()
        order_note = str((row or {}).get("order_note") or "").strip()
        clean_rows = []
        for item in (row or {}).get("order_rows") or []:
            if isinstance(item, dict):
                cleaned = _clean_ordering_item_row(item)
                if cleaned.get("name"):
                    clean_rows.append(cleaned)
        clean.append(
            {
                "id": company_id,
                "company": company,
                "rep_name": rep_name,
                "rep_email": rep_email,
                "rep_phone": str((row or {}).get("rep_phone") or "").strip(),
                "rep_brands": str((row or {}).get("rep_brands") or "").strip(),
                "ordering_url": str((row or {}).get("ordering_url") or "").strip(),
                "payment_terms": str((row or {}).get("payment_terms") or "").strip(),
                "price_list_file": str((row or {}).get("price_list_file") or "").strip(),
                "active": _setting_bool((row or {}).get("active"), True),
                "source_file": source_file,
                "order_note": order_note,
                "order_rows": clean_rows,
            }
        )
    _save_json_list_setting(pg, ORDERING_COMPANIES_KEY, clean)


def save_ordering_company_draft(
    pg: SyncPostgrestClient,
    company_id: str,
    order_rows: list[dict],
    source_file: str,
    order_note: str,
):
    target_id = str(company_id or "").strip()
    if not target_id:
        return
    companies = load_ordering_companies(pg)
    updated = []
    for company in companies:
        row = dict(company)
        if str(row.get("id") or "").strip() == target_id:
            row["order_rows"] = [
                _clean_ordering_item_row(item)
                for item in (order_rows or [])
                if isinstance(item, dict) and str(item.get("name") or "").strip()
            ]
            row["source_file"] = str(source_file or "").strip()
            row["order_note"] = str(order_note or "").strip()
        updated.append(row)
    save_ordering_companies(pg, updated)


PRICE_LIST_DIR = Path(__file__).resolve().parent / "price_lists"
def _price_list_path(company_id: str, file_name: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(company_id or ""))
    safe_name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(str(file_name or "")).name)
    return PRICE_LIST_DIR / safe_id / safe_name


PRICE_LIST_LABELS_KEY = "price_list_labels_v1"


def load_price_list_labels(pg: SyncPostgrestClient) -> dict:
    try:
        data = json.loads(get_setting(pg, PRICE_LIST_LABELS_KEY) or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def set_price_list_label(pg: SyncPostgrestClient, company_id: str, file_name: str, label: str):
    labels = load_price_list_labels(pg)
    key = f"{company_id}/{file_name}"
    if label.strip():
        labels[key] = label.strip()
    else:
        labels.pop(key, None)
    save_setting(pg, PRICE_LIST_LABELS_KEY, json.dumps(labels))

def _price_list_prefix(company_id: str) -> str:
    return f"PriceLists/{re.sub(r'[^A-Za-z0-9_-]', '', str(company_id or ''))}"


def list_company_price_lists(company_id: str) -> list[str]:
    prefix = _price_list_prefix(company_id)
    local = _price_list_path(company_id, "x").parent
    names = {str(i.get("name")) for i in storage_list_files(prefix)}
    if local.is_dir():
        # Move files from the old on-disk location into Storage once.
        for f in local.iterdir():
            safe = _safe_storage_name(f.name)
            if f.is_file() and safe not in names:
                try:
                    storage_upload_file(prefix, f.name, f.read_bytes())
                    names.add(safe)
                except Exception:
                    pass
    return sorted(names, key=str.lower)


def _sync_primary_price_list(pg: SyncPostgrestClient, company_id: str, files: list[str]):
    companies = load_ordering_companies(pg)
    for company in companies:
        if str(company.get("id") or "") == str(company_id):
            company["price_list_file"] = files[0] if files else ""
    save_ordering_companies(pg, companies)


def save_company_price_list(pg: SyncPostgrestClient, company_id: str, file_name: str, data: bytes):
    storage_upload_file(_price_list_prefix(company_id), file_name, data)
    _sync_primary_price_list(pg, company_id, list_company_price_lists(company_id))


def remove_company_price_list(pg: SyncPostgrestClient, company_id: str, file_name: str):
    storage_delete_file(_price_list_prefix(company_id), file_name)
    try:
        _price_list_path(company_id, file_name).unlink(missing_ok=True)
    except OSError:
        pass
    try:
        set_price_list_label(pg, company_id, file_name, "")
    except Exception:
        pass
    _sync_primary_price_list(pg, company_id, list_company_price_lists(company_id))

def _uploads_to_attachments(uploads) -> list[dict]:
    return [
        {
            "filename": str(getattr(u, "name", "attachment.bin") or "attachment.bin"),
            "mime_type": str(getattr(u, "type", "") or ""),
            "content": u.getvalue(),
        }
        for u in (uploads or [])
        if u is not None and u.getvalue()
    ]


@st.fragment(run_every="10s")
def page_inbox(pg: SyncPostgrestClient):
    st.header("Inbox")
    st.caption("Emails from your sales reps and from your members. Reply right here.")
    st.caption(
        "Automatically checks every minute, including while you use other pages. "
        "Change Email history in Settings > Inbox Email Config (IMAP). "
        "Shows the newest 25 matching emails per inbox; Search filters these loaded messages. "
        "Member matching checks up to 400 recent senders."
    )

    if st.button("Refresh", key="inbox_refresh"):
        st.session_state["inbox_nonce"] = int(st.session_state.get("inbox_nonce", 0)) + 1

    reps_tab, members_tab = st.tabs(["Reps / Companies", "Members"])
    with reps_tab:
        _render_inbox_tab(pg, "reps")
    with members_tab:
        _render_inbox_tab(pg, "members")


def _render_inbox_tab(pg: SyncPostgrestClient, source: str):
    is_members = source == "members"
    top_right = st.container()

    messages, error = get_rep_inbox(pg, wait=False, source=source)
    if error == "not_configured":
        st.info("Set up the inbox connection in Settings → Inbox Email Config (IMAP) first.")
        return
    if error == "no_reps":
        st.info(
            "No members with email addresses yet."
            if is_members
            else "Add an email address to an active company on the Ordering page first."
        )
        return
    if error == "loading":
        st.info("Checking your inbox in the background. Messages will appear automatically.")
        return
    if error:
        st.error(f"Could not check the inbox: {error}")
        if not messages:
            return
        st.caption("Showing the last successfully loaded messages.")

    read_ids = load_inbox_read_ids(pg)
    unread = [m for m in messages if m["uid"] not in read_ids]
    if is_members:
        name_by_email = {}
        for m in _inbox_members(pg):
            addr = parseaddr(str(m.get("email") or "").strip())[1].strip().lower()
            if addr:
                name_by_email[addr] = f"{m.get('first_name', '')} {m.get('last_name', '')}".strip()
    else:
        name_by_email = {
            parseaddr(str(c.get("rep_email") or ""))[1].strip().lower(): str(c.get("company") or "")
            for c in load_ordering_companies(pg)
        }
    top_right.metric("Unread", len(unread))
    unread_ids = {m["uid"] for m in unread}

    if not messages:
        st.info("No messages from your members yet." if is_members else "No messages from your sales reps yet.")
        return

    rep_smtp = load_ordering_smtp_settings(pg)
    reply_smtp_choice = "Member SMTP (current default)"
    if all(rep_smtp.get(k) for k in ("host", "from_addr", "password")):
        reply_smtp_choice = st.radio(
            "Send using",
            ["Member SMTP (current default)", "Sales Rep SMTP profile"],
            key=f"inbox_reply_sender_{source}",
            horizontal=True,
        )
    smtp = rep_smtp if reply_smtp_choice == "Sales Rep SMTP profile" else load_smtp_settings(pg)
    smtp_ready = all(smtp.get(k) for k in ("host", "port", "from_addr", "password"))
    imap_settings = load_ordering_imap_settings(pg)

    def _skey(m: dict) -> str:
        return hashlib.sha1((source + m["uid"]).encode("utf-8")).hexdigest()[:10]

    filter_col, search_col = st.columns([1, 2])
    show = filter_col.radio("Show", ["All", "Unread"], horizontal=True, key=f"inbox_show_{source}")
    query = search_col.text_input(
        "Search", key=f"inbox_search_{source}", placeholder="Search sender, subject or text"
    ).strip().lower()
    visible = []
    for m in messages:
        if show == "Unread" and m["uid"] not in unread_ids:
            continue
        if query:
            haystack = " ".join(
                [str(m.get("from_name") or ""), m["from_email"], str(m.get("subject") or ""), str(m.get("body") or "")]
            ).lower()
            if query not in haystack:
                continue
        visible.append(m)

    def _set_selection(value: bool):
        for m in visible:
            st.session_state[f"inbox_sel_{_skey(m)}"] = value

    selected = [m for m in visible if st.session_state.get(f"inbox_sel_{_skey(m)}")]

    def _clear_selection():
        for m in messages:
            st.session_state.pop(f"inbox_sel_{_skey(m)}", None)

    def _forward_form(items: list[dict], form_key: str):
        fwd_to = st.text_input("To (separate several addresses with commas)", key=f"fwd_to_{form_key}")
        fwd_note = st.text_area("Add a note (optional)", key=f"fwd_note_{form_key}", height=90)
        with_att = st.checkbox("Include original attachments", value=True, key=f"fwd_att_{form_key}")
        if st.button("Send forward", key=f"fwd_send_{form_key}", type="primary"):
            recipients = [a for a in (parseaddr(x)[1] for x in re.split(r"[,;]", fwd_to)) if "@" in a]
            if not smtp_ready:
                st.warning("Configure the selected SMTP profile in Settings before sending.")
            elif not recipients:
                st.warning("Enter at least one valid email address.")
            else:
                try:
                    for item in items:
                        subj = str(item.get("subject") or "(no subject)")
                        text = (
                            (fwd_note.strip() + "\n\n" if fwd_note.strip() else "")
                            + "---------- Forwarded message ----------\n"
                            + f"From: {item.get('from_name') or ''} <{item['from_email']}>\n"
                            + f"Date: {item.get('date') or ''}\n"
                            + f"Subject: {subj}\n\n"
                            + str(item.get("body") or "")
                        )
                        atts = []
                        if with_att and str(item.get("imap_uid") or "").isdigit():
                            atts = fetch_inbox_attachments(imap_settings, item["imap_uid"])
                        for addr in recipients:
                            send_email(
                                smtp["host"], int(smtp["port"]), smtp.get("username", ""), smtp.get("password", ""),
                                addr,
                                subj if subj.lower().startswith("fwd:") else f"Fwd: {subj}",
                                text,
                                security=smtp.get("security", "SSL"),
                                from_addr=smtp.get("from_addr", ""),
                                attachments=atts,
                            )
                    st.session_state["inbox_flash"] = f"Forwarded {len(items)} message(s) to {', '.join(recipients)}."
                    st.rerun(scope="fragment")
                except Exception as exc:
                    st.error(f"Failed to forward: {exc}")

    def _delete(items: list[dict]):
        try:
            note = delete_inbox_messages(imap_settings, [i.get("imap_uid", "") for i in items])
        except Exception as exc:
            st.error(f"Could not delete: {exc}")
            return
        _clear_selection()
        st.session_state["inbox_nonce"] = int(st.session_state.get("inbox_nonce", 0)) + 1
        st.session_state["inbox_flash"] = f"{len(items)} message(s): {note}"
        st.rerun(scope="fragment")

    flash = st.session_state.pop("inbox_flash", "")
    if flash:
        st.success(flash)

    bar = st.columns([1.2, 1.4, 1.2, 1.3, 1, 1, 1.1])
    bar[0].button("Select all", key=f"inbox_selall_{source}", on_click=_set_selection, args=(True,))
    bar[1].button("Clear selection", key=f"inbox_selnone_{source}", on_click=_set_selection, args=(False,))
    bar[6].caption(f"{len(selected)} selected")
    has_sel = bool(selected)
    if bar[2].button("Mark read", key=f"inbox_bulk_read_{source}", disabled=not has_sel):
        save_inbox_read_ids(pg, read_ids | {m["uid"] for m in selected})
        _clear_selection()
        st.rerun(scope="fragment")
    if bar[3].button("Mark unread", key=f"inbox_bulk_unread_{source}", disabled=not has_sel):
        save_inbox_read_ids(pg, read_ids - {m["uid"] for m in selected})
        _clear_selection()
        st.rerun(scope="fragment")
    with bar[4].popover("Forward", disabled=not has_sel):
        _forward_form(selected, f"bulk_{source}")
    with bar[5].popover("Delete", disabled=not has_sel):
        st.warning(f"Delete {len(selected)} message(s)? They go to the mail server's Trash when available.")
        if st.button("Yes, delete", key=f"inbox_bulk_del_{source}", type="primary"):
            _delete(selected)
    if unread and st.button("Mark all as read", key=f"inbox_mark_all_{source}"):
        save_inbox_read_ids(pg, read_ids | {m["uid"] for m in messages})
        st.rerun(scope="fragment")

    if not visible:
        st.info("No messages match.")
        return

    for index, message in enumerate(visible):
        uid = message["uid"]
        is_unread = uid in unread_ids
        key_suffix = _skey(message)
        company = name_by_email.get(message["from_email"], "")
        subject = str(message.get("subject") or "(no subject)")
        check_col, body_col = st.columns([0.06, 0.94], vertical_alignment="top")
        check_col.checkbox("Select", key=f"inbox_sel_{key_suffix}", label_visibility="collapsed")
        label = f"{'🔵 ' if is_unread else ''}{company + ' — ' if company else ''}{subject}"
        with body_col.expander(label, expanded=False):
            st.caption(
                f"From: {message.get('from_name') or message['from_email']} <{message['from_email']}> · "
                f"{message.get('date') or 'Date unavailable'}"
            )
            st.text(str(message.get("body") or "(No plain-text message body.)"))
            if message.get("links"):
                st.markdown("**Links in this email**")
                for link_url in message["links"]:
                    st.markdown(f"- [{link_url[:90]}]({link_url})")

            actions = st.columns(4)
            if is_unread:
                if actions[0].button("Mark as read", key=f"inbox_read_{key_suffix}"):
                    save_inbox_read_ids(pg, read_ids | {uid})
                    st.rerun(scope="fragment")
            elif actions[0].button("Mark as unread", key=f"inbox_unread_{key_suffix}"):
                save_inbox_read_ids(pg, read_ids - {uid})
                st.rerun(scope="fragment")
            with actions[1].popover("Forward"):
                _forward_form([message], f"one_{key_suffix}")
            with actions[2].popover("Delete"):
                st.warning("Delete this message?")
                if st.button("Yes, delete", key=f"inbox_del_{key_suffix}", type="primary"):
                    _delete([message])

            reply_text = st.text_area("Reply", key=f"inbox_reply_text_{key_suffix}", height=140)
            reply_files = st.file_uploader(
                "Attach files or images (optional)",
                accept_multiple_files=True,
                key=f"inbox_reply_files_{key_suffix}_{st.session_state.get('inbox_att_gen', 0)}",
            )
            if st.session_state.pop(f"inbox_sent_{key_suffix}", ""):
                st.success("Reply sent.")
            if st.button("Send reply", key=f"inbox_reply_send_{key_suffix}", type="primary"):
                reply_to = message.get("reply_to") or message["from_email"]
                if not smtp_ready:
                    st.warning("Configure the selected SMTP profile in Settings before sending.")
                elif not reply_text.strip():
                    st.warning("Write a reply first.")
                else:
                    try:
                        with st.spinner("Sending reply..."):
                            send_email(
                                smtp["host"],
                                int(smtp["port"]),
                                smtp.get("username", ""),
                                smtp.get("password", ""),
                                reply_to,
                                subject if subject.lower().startswith("re:") else f"Re: {subject}",
                                reply_text.strip(),
                                security=smtp.get("security", "SSL"),
                                from_addr=smtp.get("from_addr", ""),
                                in_reply_to=message.get("message_id", ""),
                                references=message.get("references", ""),
                                attachments=_uploads_to_attachments(reply_files),
                            )
                        save_inbox_read_ids(pg, read_ids | {uid})
                        st.session_state["inbox_att_gen"] = st.session_state.get("inbox_att_gen", 0) + 1
                        st.session_state[f"inbox_sent_{key_suffix}"] = reply_to
                        st.rerun(scope="fragment")
                    except Exception as exc:
                        st.error(f"Failed to send reply: {exc}")

EMAIL_TEMPLATE_DEFAULTS = {
    "welcome_subject": "Welcome to Liberty Smokes, {first_name}!",
    "welcome_body": (
        "Hi {first_name},\n\n"
        "Welcome to Liberty Smokes. You're enrolled in our {tier} membership plan.\n"
        "Your next payment due date is {next_billing_date}.\n\n"
        "We look forward to seeing you in the shop."
    ),
    "renewal_subject": "Liberty Smokes Renewal Reminder",
    "renewal_body": (
        "Hi {first_name}, your {tier} membership renews on {next_billing_date}. "
        "If payment is missed, you have a 7-day grace period before your membership is marked inactive."
    ),
    "past_due_subject": "Payment Past Due",
    "past_due_body": (
        "Hi {first_name}, your membership payment is now past due. "
        "You have a 7-day grace period before your membership is marked inactive."
    ),
}


class SafeTemplateDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def member_template_context(member: dict) -> dict:
    return {
        "first_name": (member.get("first_name") or "").strip(),
        "last_name": (member.get("last_name") or "").strip(),
        "full_name": (
            f"{member.get('first_name', '').strip()} {member.get('last_name', '').strip()}"
        ).strip(),
        "email": (member.get("email") or "").strip(),
        "phone": (member.get("phone") or "").strip(),
        "tier": (member.get("tier") or "").strip(),
        "status": (member.get("status") or "").strip(),
        "locker": (member.get("locker") or "").strip(),
        "join_date": (member.get("join_date") or "").strip(),
        "next_billing_date": (member.get("next_billing_date") or "").strip(),
    }


def format_email_template(template: str, member: dict) -> str:
    try:
        return (template or "").format_map(SafeTemplateDict(member_template_context(member)))
    except Exception:
        return template or ""


def load_email_templates(pg: SyncPostgrestClient) -> dict:
    mapping = {
        "welcome_subject": "email_tpl_welcome_subject",
        "welcome_body": "email_tpl_welcome_body",
        "renewal_subject": "email_tpl_renewal_subject",
        "renewal_body": "email_tpl_renewal_body",
        "past_due_subject": "email_tpl_past_due_subject",
        "past_due_body": "email_tpl_past_due_body",
    }
    result = {}
    for key, db_key in mapping.items():
        saved = get_setting(pg, db_key)
        result[key] = saved if saved else EMAIL_TEMPLATE_DEFAULTS[key]
    return result


# ── Email helpers ──────────────────────────────────────────────────────────────

def send_email(
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_pass: str,
    to_addr: str,
    subject: str,
    body: str,
    security: str = "SSL",
    from_addr: str = "",
    attachments: list[dict] | None = None,
    inline_images: list[dict] | None = None,
    in_reply_to: str = "",
    references: str = "",
):
    normalized_to = parseaddr(str(to_addr or "").strip())[1].strip()
    if not normalized_to or "@" not in normalized_to:
        raise ValueError("Recipient email is missing or invalid.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr or smtp_user
    msg["To"] = normalized_to
    if in_reply_to.strip():
        msg["In-Reply-To"] = in_reply_to.strip()
        msg["References"] = " ".join(part for part in (references.strip(), in_reply_to.strip()) if part)
    text_body = body + "\n\nBest,\nLiberty Smokes Management"
    msg.set_content(text_body)

    safe_inline_images: list[dict] = []
    for image in inline_images or []:
        if not isinstance(image, dict):
            continue
        raw_content = image.get("content", b"")
        if isinstance(raw_content, str):
            content = raw_content.encode("utf-8")
        elif isinstance(raw_content, (bytes, bytearray)):
            content = bytes(raw_content)
        else:
            continue
        if not content:
            continue
        filename = str(image.get("filename") or "image").strip() or "image"
        mime_type = str(image.get("mime_type") or "").strip()
        if not mime_type:
            guessed_type, _ = mimetypes.guess_type(filename)
            mime_type = guessed_type or "application/octet-stream"
        if not mime_type.lower().startswith("image/"):
            continue
        safe_inline_images.append(
            {
                "filename": filename,
                "mime_type": mime_type,
                "content": content,
                "cid": str(image.get("cid") or f"img-{uuid.uuid4().hex}@libertysmokes"),
            }
        )

    if safe_inline_images:
        escaped_body = html.escape(body).replace("\n", "<br>")
        image_tags = "".join(
            f'<div style="margin-top:12px;"><img src="cid:{img["cid"]}" alt="{html.escape(img["filename"])}" style="max-width:100%;height:auto;"></div>'
            for img in safe_inline_images
        )
        html_body = (
            "<html><body>"
            f"<div>{escaped_body}</div>"
            "<div style=\"margin-top:16px;\">Best,<br>Liberty Smokes Management</div>"
            f"{image_tags}"
            "</body></html>"
        )
        msg.add_alternative(html_body, subtype="html")
        html_part = msg.get_payload()[-1]
        for img in safe_inline_images:
            maintype, subtype = img["mime_type"].split("/", 1)
            html_part.add_related(
                img["content"],
                maintype=maintype,
                subtype=subtype,
                cid=f"<{img['cid']}>",
                filename=img["filename"],
                disposition="inline",
            )

    for attachment in attachments or []:
        if not isinstance(attachment, dict):
            continue
        filename = str(attachment.get("filename") or "attachment.bin").strip() or "attachment.bin"
        raw_content = attachment.get("content", b"")
        if isinstance(raw_content, str):
            content = raw_content.encode("utf-8")
        elif isinstance(raw_content, (bytes, bytearray)):
            content = bytes(raw_content)
        else:
            continue
        if not content:
            continue

        mime_type = str(attachment.get("mime_type") or "").strip()
        if not mime_type:
            guessed_type, _ = mimetypes.guess_type(filename)
            mime_type = guessed_type or "application/octet-stream"
        if "/" in mime_type:
            maintype, subtype = mime_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"

        msg.add_attachment(
            content,
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )

    security_mode = (security or "SSL").upper()
    if security_mode == "SSL":
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
            if smtp_user and smtp_pass:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
        if security_mode == "STARTTLS":
            server.starttls()
        if smtp_user and smtp_pass:
            server.login(smtp_user, smtp_pass)
        server.send_message(msg)


def load_smtp_settings(pg: SyncPostgrestClient) -> dict:
    """Load SMTP settings with fallback to legacy Gmail keys."""
    host = get_setting(pg, "smtp_host") or "smtp.gmail.com"
    port_raw = get_setting(pg, "smtp_port") or "465"
    security = (get_setting(pg, "smtp_security") or "SSL").upper()
    username = get_setting(pg, "smtp_username") or get_setting(pg, "smtp_email")
    password = decrypt_secret(get_setting(pg, "smtp_password"))
    from_addr = get_setting(pg, "smtp_from") or username
    try:
        port = int(port_raw)
    except Exception:
        port = 465
    return {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": password,
        "from_addr": from_addr,
    }


def load_ordering_smtp_settings(pg: SyncPostgrestClient) -> dict:
    host = get_setting(pg, "ordering_smtp_host") or ""
    port_raw = get_setting(pg, "ordering_smtp_port") or "465"
    security = (get_setting(pg, "ordering_smtp_security") or "SSL").upper()
    username = get_setting(pg, "ordering_smtp_username") or ""
    password = decrypt_secret(get_setting(pg, "ordering_smtp_password"))
    from_addr = get_setting(pg, "ordering_smtp_from") or username
    try:
        port = int(port_raw)
    except Exception:
        port = 465
    return {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": password,
        "from_addr": from_addr,
    }


def load_ordering_imap_settings(pg: SyncPostgrestClient) -> dict:
    host = get_setting(pg, "ordering_imap_host") or "imap.gmail.com"
    port_raw = get_setting(pg, "ordering_imap_port") or "993"
    security = (get_setting(pg, "ordering_imap_security") or "SSL").upper()
    username = get_setting(pg, "ordering_imap_username") or ""
    password = decrypt_secret(get_setting(pg, "ordering_imap_password"))
    try:
        port = int(port_raw)
    except Exception:
        port = 993
    return {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": password,
    }


GENERIC_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "aol.com", "icloud.com",
    "live.com", "msn.com", "comcast.net", "me.com", "protonmail.com",
}


def _ordering_rep_keywords(pg: SyncPostgrestClient) -> tuple[str, ...]:
    keywords: set[str] = set()
    for company in load_ordering_companies(pg):
        if not company.get("active"):
            continue
        names = [str(company.get("company") or "")] + re.split(r"[,;/]", str(company.get("rep_brands") or ""))
        for name in names:
            norm = re.sub(r"[^a-z0-9]", "", name.lower())
            if len(norm) >= 4:
                keywords.add(norm)
        domain = parseaddr(str(company.get("rep_email") or ""))[1].lower().rpartition("@")[2]
        if domain and domain not in GENERIC_EMAIL_DOMAINS:
            keywords.add(re.sub(r"[^a-z0-9]", "", domain.split(".")[0]) if len(domain.split(".")[0]) >= 4 else domain)
    return tuple(sorted(k for k in keywords if k))


def _imap_uid_of(prefix: bytes) -> bytes:
    found = re.search(rb"UID\s+(\d+)", prefix)
    return found.group(1) if found else prefix.split()[0]


def _imap_open(settings: dict, readonly: bool = False):
    host = str(settings["host"]).strip()
    port = int(settings.get("port") or 993)
    security = str(settings.get("security") or "SSL").upper()
    if security == "SSL":
        mailbox = imaplib.IMAP4_SSL(host, port, timeout=20)
    elif security == "STARTTLS":
        mailbox = imaplib.IMAP4(host, port, timeout=20)
        mailbox.starttls()
    else:
        raise ValueError("IMAP security must be SSL or STARTTLS.")
    try:
        mailbox.login(str(settings["username"]).strip(), str(settings["password"]))
        status, _ = mailbox.select("INBOX", readonly=readonly)
        if status != "OK":
            raise RuntimeError("Could not open the inbox.")
    except Exception:
        try:
            mailbox.logout()
        except Exception:
            pass
        raise
    return mailbox


def _imap_trash_folder(mailbox) -> str:
    try:
        status, rows = mailbox.list()
    except Exception:
        return ""
    names = []
    for row in rows or []:
        if not isinstance(row, bytes):
            continue
        found = re.match(r"\((?P<flags>[^)]*)\)\s+\S+\s+(?P<name>.+)$", row.decode("utf-8", errors="replace"))
        if not found:
            continue
        name = found.group("name").strip().strip('"')
        names.append(name)
        if "\\Trash" in found.group("flags"):
            return name
    for candidate in ("Trash", "INBOX.Trash", "Deleted Items", "Deleted Messages", "[Gmail]/Trash"):
        if candidate in names:
            return candidate
    return ""


def delete_inbox_messages(settings: dict, imap_uids: list[str]) -> str:
    uids = [str(u) for u in imap_uids if str(u).isdigit()]
    if not uids:
        return ""
    mailbox = _imap_open(settings)
    try:
        uid_set = ",".join(uids)
        trash = _imap_trash_folder(mailbox)
        moved = False
        if trash:
            status, _ = mailbox.uid("COPY", uid_set, f'"{trash}"')
            moved = status == "OK"
        status, _ = mailbox.uid("STORE", uid_set, "+FLAGS.SILENT", "(\\Deleted)")
        if status != "OK":
            raise RuntimeError("The mail server refused to delete the message(s).")
        try:
            status, _ = mailbox.uid("EXPUNGE", uid_set)
            if status != "OK":
                mailbox.expunge()
        except Exception:
            mailbox.expunge()
        return "Moved to Trash." if moved else "Deleted."
    finally:
        try:
            mailbox.logout()
        except Exception:
            pass


def fetch_inbox_attachments(settings: dict, imap_uid: str) -> list[dict]:
    mailbox = _imap_open(settings, readonly=True)
    try:
        status, parts = mailbox.uid("FETCH", str(imap_uid), "(BODY.PEEK[])")
        raw = next((p[1] for p in parts or [] if isinstance(p, tuple) and isinstance(p[1], bytes)), b"")
    finally:
        try:
            mailbox.logout()
        except Exception:
            pass
    if not raw:
        return []
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    out = []
    for part in parsed.walk():
        if part.get_content_disposition() != "attachment":
            continue
        content = part.get_payload(decode=True) or b""
        if content:
            out.append(
                {
                    "filename": part.get_filename() or "attachment.bin",
                    "mime_type": part.get_content_type(),
                    "content": content,
                }
            )
    return out

def fetch_ordering_rep_emails(
    settings: dict, allowed_addresses: list[str], limit: int = 25, history_days: int = 30
) -> list[dict]:
    # Entries without "@" are company/brand keywords matched inside the sender address.
    keywords = sorted({str(a).strip().lower() for a in allowed_addresses if a and "@" not in str(a)})
    allowed = {
        address.lower()
        for raw_address in allowed_addresses
        if (address := parseaddr(str(raw_address or "").strip())[1].strip())
        and re.fullmatch(r"[^@\s\"()<>]+@[^@\s\"()<>]+", address)
    }
    if not allowed and not keywords:
        return []
    if not settings.get("host") or not settings.get("username") or not settings.get("password"):
        raise ValueError("Configure the IMAP server, inbox address, and password first.")

    host = str(settings["host"]).strip()
    port = int(settings.get("port") or 993)
    security = str(settings.get("security") or "SSL").upper()
    if security == "SSL":
        mailbox = imaplib.IMAP4_SSL(host, port, timeout=20)
    elif security == "STARTTLS":
        mailbox = imaplib.IMAP4(host, port, timeout=20)
        mailbox.starttls()
    else:
        raise ValueError("IMAP security must be SSL or STARTTLS.")

    try:
        mailbox.login(str(settings["username"]).strip(), str(settings["password"]))
        status, _ = mailbox.select("INBOX", readonly=True)
        if status != "OK":
            raise RuntimeError("Could not open the inbox.")

        since = ""
        if history_days:
            cutoff = datetime.date.today() - datetime.timedelta(days=history_days)
            months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
            since = f'SINCE {cutoff.day:02d}-{months[cutoff.month - 1]}-{cutoff.year}'

        if len(allowed) > 30:
            # Too many addresses for one IMAP OR query: scan recent senders and filter locally.
            status, results = mailbox.uid("SEARCH", None, since or "ALL")
            if status != "OK":
                raise RuntimeError("The mail server could not search recent messages.")
            recent = (results[0].split() if results and results[0] else [])[-400:]
            message_ids = []
            for start in range(0, len(recent), 100):
                chunk = recent[start:start + 100]
                status, parts = mailbox.uid("FETCH", b",".join(chunk).decode(), "(BODY.PEEK[HEADER.FIELDS (FROM)])")
                if status != "OK":
                    raise RuntimeError("The mail server could not load message senders.")
                for part in parts:
                    if isinstance(part, tuple) and isinstance(part[1], bytes):
                        sender = parseaddr(part[1].decode("utf-8", errors="replace").partition(":")[2].strip())[1].lower()
                        norm_sender = re.sub(r"[^a-z0-9]", "", sender)
                        if sender in allowed or any(kw in norm_sender for kw in keywords):
                            message_ids.append(_imap_uid_of(part[0]))
        else:
            criteria = [f'FROM "{address}"' for address in sorted(allowed)]
            criteria += [f'FROM "{kw}"' for kw in keywords if re.fullmatch(r"[a-z0-9.\-]+", kw)]
            query = criteria[-1]
            for criterion in reversed(criteria[:-1]):
                query = f"OR {criterion} {query}"
            status, results = mailbox.uid("SEARCH", None, f"{since} {query}" if since else query)
            if status != "OK":
                raise RuntimeError("The mail server could not search messages.")
            message_ids = results[0].split() if results and results[0] else []

        ordered_ids = sorted(message_ids, key=lambda value: int(value), reverse=True)[:max(1, int(limit))]
        fetched: dict[bytes, bytes] = {}
        if ordered_ids:
            status, parts = mailbox.uid("FETCH", b",".join(ordered_ids).decode(), "(BODY.PEEK[]<0.60000>)")
            if status != "OK":
                raise RuntimeError("The mail server could not load messages.")
            for part in parts:
                if isinstance(part, tuple) and isinstance(part[1], bytes):
                    fetched[_imap_uid_of(part[0])] = part[1]

        messages = []
        for message_id in ordered_ids:
            raw_message = fetched.get(message_id, b"")
            if not raw_message:
                continue
            parsed_message = BytesParser(policy=policy.default).parsebytes(raw_message)
            from_name, from_email = parseaddr(str(parsed_message.get("From") or ""))
            from_email = from_email.strip().lower()
            if from_email not in allowed:
                norm_from = re.sub(r"[^a-z0-9]", "", from_email)
                if not any(kw in norm_from for kw in keywords):
                    continue
            body_parts = []
            link_source = []
            for part in parsed_message.walk():
                if part.get_content_disposition() == "attachment" or part.get_content_type() not in ("text/plain", "text/html"):
                    continue
                try:
                    content = part.get_content()
                except (LookupError, UnicodeDecodeError):
                    payload = part.get_payload(decode=True) or b""
                    content = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                if not isinstance(content, str):
                    continue
                link_source.append(content)
                if part.get_content_type() == "text/plain" and content.strip():
                    body_parts.append(content.strip())
            links: list[str] = []
            for url in re.findall(r"https?://[^\s\"'<>)\]]+", html.unescape("\n".join(link_source))):
                url = url.rstrip(".,;:!")
                if url not in links:
                    links.append(url)

            header_message_id = str(parsed_message.get("Message-ID") or "").strip()
            messages.append(
                {
                    "uid": header_message_id or f"imap-{message_id.decode()}",
                    "imap_uid": message_id.decode(),
                    "message_id": header_message_id,
                    "references": str(parsed_message.get("References") or "").strip(),
                    "reply_to": parseaddr(str(parsed_message.get("Reply-To") or ""))[1].strip().lower(),
                    "from_name": from_name,
                    "from_email": from_email,
                    "subject": str(parsed_message.get("Subject") or ""),
                    "date": str(parsed_message.get("Date") or ""),
                    "body": "\n\n".join(body_parts)[:5000],
                    "has_attachments": any(
                        part.get_content_disposition() == "attachment" for part in parsed_message.walk()
                    ),
                    "links": links[:20],
                }
            )
        return messages
    finally:
        try:
            mailbox.logout()
        except Exception:
            pass


INBOX_READ_IDS_KEY = "ordering_inbox_read_ids"
INBOX_HISTORY_DAYS_KEY = "ordering_inbox_history_days"
INBOX_HISTORY_OPTIONS = [30, 90, 365, 0]


def load_inbox_history_days(pg: SyncPostgrestClient) -> int:
    days = _int_setting(get_setting(pg, INBOX_HISTORY_DAYS_KEY), 30)
    return days if days in INBOX_HISTORY_OPTIONS else 30


def _ordering_rep_addresses(pg: SyncPostgrestClient) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                parseaddr(str(company.get("rep_email") or "").strip())[1].strip().lower()
                for company in load_ordering_companies(pg)
                if company.get("active") and parseaddr(str(company.get("rep_email") or "").strip())[1].strip()
            }
        )
    )


def load_inbox_read_ids(pg: SyncPostgrestClient) -> set[str]:
    try:
        data = json.loads(get_setting(pg, INBOX_READ_IDS_KEY) or "[]")
    except (TypeError, ValueError):
        return set()
    return {str(item) for item in data} if isinstance(data, list) else set()


def save_inbox_read_ids(pg: SyncPostgrestClient, read_ids: set[str]):
    save_setting(pg, INBOX_READ_IDS_KEY, json.dumps(sorted(read_ids)[-1000:]))


@st.cache_resource
def _inbox_cache_state():
    return {}, threading.Lock()


_INBOX_CACHE, _INBOX_CACHE_LOCK = _inbox_cache_state()
_INBOX_TTL_SECONDS = 60


def _inbox_refresh(key: tuple, settings: dict, addresses: tuple, history_days: int):
    try:
        result = (fetch_ordering_rep_emails(settings, list(addresses), history_days=history_days), "")
    except Exception as exc:
        result = ([], str(exc))
    with _INBOX_CACHE_LOCK:
        entry = _INBOX_CACHE.setdefault(key, {})
        if result[1] and entry.get("result"):
            result = (entry["result"][0], result[1])
        entry.update(result=result, ts=time.time(), thread=None)


def _inbox_start_refresh(
    key: tuple, settings: dict, addresses: tuple, history_days: int, force: bool = False
) -> threading.Thread | None:
    with _INBOX_CACHE_LOCK:
        entry = _INBOX_CACHE.setdefault(key, {})
        if entry.get("thread") is not None:
            return entry["thread"]
        if not force and entry.get("result") is not None and time.time() - entry.get("ts", 0) < _INBOX_TTL_SECONDS:
            return None
        thread = threading.Thread(target=_inbox_refresh, args=(key, settings, addresses, history_days), daemon=True)
        entry["thread"] = thread
    thread.start()
    return thread


def _inbox_members(pg: SyncPostgrestClient) -> list[dict]:
    nonce = int(st.session_state.get("inbox_nonce", 0))
    cached = st.session_state.get("_inbox_members")
    if cached and cached["nonce"] == nonce and time.time() - cached["ts"] < _INBOX_TTL_SECONDS:
        return cached["members"]
    members = fetch_members(pg)
    st.session_state["_inbox_members"] = {"members": members, "nonce": nonce, "ts": time.time()}
    return members


def _member_inbox_addresses(pg: SyncPostgrestClient) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                addr
                for m in _inbox_members(pg)
                if (addr := parseaddr(str(m.get("email") or "").strip())[1].strip().lower())
            }
        )
    )


def _inbox_request(pg: SyncPostgrestClient, source: str) -> tuple:
    settings = load_ordering_imap_settings(pg)
    if source == "members":
        addresses = _member_inbox_addresses(pg)
    else:
        addresses = _ordering_rep_addresses(pg) + _ordering_rep_keywords(pg)
    if not (settings["host"] and settings["username"] and settings["password"]):
        return (), settings, addresses, 30, "not_configured"
    if not addresses:
        return (), settings, addresses, 30, "no_reps"
    history_days = load_inbox_history_days(pg)
    credential_id = hashlib.sha256(str(settings["password"]).encode("utf-8")).hexdigest()
    key = (
        source, settings["username"], settings["host"], settings["port"],
        settings["security"], credential_id, tuple(addresses), history_days,
    )
    return key, settings, addresses, history_days, ""


def get_rep_inbox(pg: SyncPostgrestClient, wait: bool = True, source: str = "reps") -> tuple[list[dict], str]:
    key, settings, addresses, history_days, error = _inbox_request(pg, source)
    if error:
        return [], error
    nonce = int(st.session_state.get("inbox_nonce", 0))
    nonce_key = f"_inbox_refresh_nonce_{source}"
    force = nonce != st.session_state.get(nonce_key, 0)
    st.session_state[nonce_key] = nonce
    thread = _inbox_start_refresh(key, settings, addresses, history_days, force=force)
    if wait and thread is not None:
        thread.join(timeout=60)
    with _INBOX_CACHE_LOCK:
        entry = dict(_INBOX_CACHE.get(key) or {})
    if wait and thread is not None and thread.is_alive():
        return [], "loading"
    if entry.get("result") is not None:
        return entry["result"]
    return [], "loading"


def _inbox_poll_loop(state: dict):
    while not state["stop"].wait(10):
        with state["lock"]:
            if time.monotonic() > state["expires"]:
                return
            jobs = list(state["jobs"])
        for key, settings, addresses, history_days in jobs:
            try:
                _inbox_start_refresh(key, settings, addresses, history_days)
            except Exception as exc:
                with state["lock"]:
                    state["error"] = str(exc)
                return


def _stop_inbox_poller():
    state = st.session_state.pop("_inbox_poller", None)
    if state:
        state["stop"].set()


def _ensure_inbox_poller(jobs: list[tuple]):
    state = st.session_state.get("_inbox_poller")
    if state and state.get("error"):
        st.error(f"Background inbox watcher stopped: {state['error']}")
        _stop_inbox_poller()
        return
    if not state or not state["thread"].is_alive():
        state = {
            "lock": threading.Lock(), "stop": threading.Event(),
            "jobs": [], "expires": 0.0, "error": "",
        }
        state["thread"] = threading.Thread(target=_inbox_poll_loop, args=(state,), daemon=True)
        st.session_state["_inbox_poller"] = state
        with state["lock"]:
            state.update(jobs=jobs, expires=time.monotonic() + 600)
        state["thread"].start()
    else:
        with state["lock"]:
            state.update(jobs=jobs, expires=time.monotonic() + 600)


def _inbox_new_messages(source: str, messages: list[dict]) -> set[str]:
    seen_by_source = st.session_state.setdefault("_inbox_seen", {})
    current = {str(message["uid"]) for message in messages}
    previous = seen_by_source.get(source)
    seen_by_source[source] = set(previous or ()) | current
    return current - previous if previous is not None else set()


def _render_inbox_desktop_alerts(event_ids: list[str], account: str):
    payload = json.dumps({"ids": event_ids, "account": account}).replace("<", "\\u003c")
    template = (Path(__file__).resolve().parent / "integrations" / "inbox_notifications.html").read_text(encoding="utf-8")
    components.html(template.replace("__INBOX_DATA__", payload), height=100)


@st.fragment(run_every="10s")
def _render_inbox_watcher(pg: SyncPostgrestClient):
    current = st.session_state.get(AUTH_SESSION_KEY)
    me = next(
        (user for user in load_app_users(pg) if user["username"] == current["username"] and user.get("active", True)),
        None,
    ) if current else None
    if (
        not me or not user_can_access(me, "Inbox")
        or not _bool_setting(get_setting(pg, NAV_PAGE_SETTING_KEYS["Inbox"]), True)
    ):
        _stop_inbox_poller()
        return
    jobs = []
    unread_ids = set()
    new_ids = set()
    read_ids = load_inbox_read_ids(pg)
    errors = []
    for source in ("reps", "members"):
        key, settings, addresses, history_days, config_error = _inbox_request(pg, source)
        if config_error:
            continue
        jobs.append((key, settings, addresses, history_days))
        messages, error = get_rep_inbox(pg, wait=False, source=source)
        unread_ids.update(m["uid"] for m in messages if m["uid"] not in read_ids)
        if error and error != "loading":
            errors.append(f"{source}: {error}")
        if not error:
            scope = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()
            new_ids.update(_inbox_new_messages(scope, messages) - read_ids)
    if not jobs:
        _stop_inbox_poller()
        return
    _ensure_inbox_poller(jobs)
    st.caption(f"Inbox: {len(unread_ids)} unread · checking in the background")
    if errors:
        st.warning("Inbox refresh failed: " + "; ".join(errors))
    if new_ids:
        st.toast(f"{len(new_ids)} new email(s) in your inbox", icon="📬")
    account = hashlib.sha256(
        (str(me["username"]) + str(jobs[0][1]["username"]) + str(jobs[0][1]["host"])).encode("utf-8")
    ).hexdigest()
    events_by_account = st.session_state.setdefault("_inbox_alert_events", {})
    events = events_by_account.setdefault(account, [])
    for uid in sorted(new_ids):
        event_id = hashlib.sha256(uid.encode("utf-8")).hexdigest()
        if event_id not in events:
            events.append(event_id)
    del events[:-100]
    _render_inbox_desktop_alerts(events, account)


def member_email_label(member: dict) -> str:
    full_name = f"{member.get('last_name', '')}, {member.get('first_name', '')}".strip(", ")
    locker = str(member.get("locker") or "—").strip() or "—"
    email = str(member.get("email") or "").strip()
    return f"{full_name} | Locker {locker} | {email}"


def send_mass_member_email(
    smtp: dict,
    recipients: list[dict],
    subject_template: str,
    body_template: str,
    attachments: list[dict] | None = None,
    inline_images: list[dict] | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    sent_count = 0
    failures: list[tuple[str, str]] = []
    for member in recipients:
        email = str(member.get("email") or "").strip()
        if not email:
            continue
        try:
            send_email(
                smtp["host"],
                int(smtp["port"]),
                smtp["username"],
                smtp["password"],
                email,
                format_email_template(subject_template, member),
                format_email_template(body_template, member),
                security=smtp["security"],
                from_addr=smtp["from_addr"],
                attachments=attachments,
                inline_images=inline_images,
            )
            sent_count += 1
        except Exception as exc:
            failures.append((member_email_label(member), str(exc)))
    return sent_count, failures


def render_member_communications_section(
    pg: SyncPostgrestClient,
    members: list[dict],
):
    st.subheader("Mass Email Members")

    members_with_email = [m for m in members if str(m.get("email") or "").strip()]
    if not members_with_email:
        st.info("No members with email addresses are available yet.")
    else:
        try:
            smtp = load_smtp_settings(pg)
        except Exception:
            smtp = {
                "host": "",
                "port": 0,
                "security": "SSL",
                "username": "",
                "password": "",
                "from_addr": "",
            }

        if not smtp["host"] or not smtp["port"] or not smtp["from_addr"] or not smtp["password"]:
            st.info("Configure SMTP settings in Settings before sending mass email.")
        else:
            st.caption(
                "Placeholders available: {first_name}, {last_name}, {full_name}, {tier}, "
                "{next_billing_date}, {join_date}, {status}, {locker}, {email}, {phone}"
            )

            recipient_mode = st.radio(
                "Recipients",
                ["All members with email", "Select members"],
                horizontal=True,
                key="mass_email_recipient_mode",
            )

            recipient_pool = members_with_email
            if recipient_mode == "Select members":
                recipient_lookup = {str(m["id"]): m for m in members_with_email}
                selected_ids = st.multiselect(
                    "Choose members",
                    options=list(recipient_lookup.keys()),
                    format_func=lambda mid: member_email_label(recipient_lookup[mid]),
                    key="mass_email_selected_ids",
                )
                recipient_pool = [recipient_lookup[mid] for mid in selected_ids]

            subject = st.text_input("Subject", key="mass_email_subject")
            body = st.text_area("Message", height=180, key="mass_email_body")
            uploaded_files = st.file_uploader(
                "Attach files (optional)",
                accept_multiple_files=True,
                key="mass_email_file_attachments",
            )
            uploaded_images = st.file_uploader(
                "Attach images (optional)",
                type=["png", "jpg", "jpeg", "gif", "webp", "bmp"],
                accept_multiple_files=True,
                key="mass_email_image_attachments",
            )
            inline_images_in_body = st.checkbox(
                "Show uploaded images inline in email body",
                value=False,
                key="mass_email_inline_images_enabled",
                help="When enabled, uploaded images appear inside the email body instead of as regular attachments.",
            )

            file_attachment_payloads: list[dict] = []
            for upload in uploaded_files or []:
                payload = upload.getvalue() if upload is not None else b""
                if not payload:
                    continue
                file_attachment_payloads.append(
                    {
                        "filename": str(getattr(upload, "name", "attachment.bin") or "attachment.bin"),
                        "mime_type": str(getattr(upload, "type", "") or ""),
                        "content": payload,
                    }
                )

            image_payloads: list[dict] = []
            for upload in uploaded_images or []:
                payload = upload.getvalue() if upload is not None else b""
                if not payload:
                    continue
                image_payloads.append(
                    {
                        "filename": str(getattr(upload, "name", "image") or "image"),
                        "mime_type": str(getattr(upload, "type", "") or ""),
                        "content": payload,
                    }
                )

            attachment_payloads: list[dict] = list(file_attachment_payloads)
            inline_image_payloads: list[dict] = []
            if inline_images_in_body:
                inline_image_payloads = list(image_payloads)
            else:
                attachment_payloads.extend(image_payloads)

            if attachment_payloads:
                st.caption(f"{len(attachment_payloads)} file attachment(s) will be included with each email.")
            if inline_image_payloads:
                st.caption(f"{len(inline_image_payloads)} image(s) will be embedded in the email body.")

            preview_member = None
            if recipient_pool:
                preview_lookup = {str(m["id"]): m for m in recipient_pool}
                preview_default = list(preview_lookup.keys())[0]
                preview_id = st.selectbox(
                    "Preview as member",
                    options=list(preview_lookup.keys()),
                    index=0,
                    format_func=lambda mid: member_email_label(preview_lookup[mid]),
                    key="mass_email_preview_member_id",
                )
                preview_member = preview_lookup.get(preview_id) or preview_lookup.get(preview_default)

            with st.expander("Email Preview", expanded=True):
                if preview_member is None:
                    st.info("Select at least one recipient to preview personalized content.")
                else:
                    preview_subject = format_email_template(subject, preview_member)
                    preview_body = format_email_template(body, preview_member)
                    st.write("Subject preview")
                    st.code(preview_subject or "(empty)", language="text")
                    st.write("Message preview")
                    st.code(preview_body or "(empty)", language="text")

                    if inline_image_payloads:
                        st.write("Inline image preview")
                        for img in inline_image_payloads:
                            st.caption(str(img.get("filename") or "image"))
                            st.image(img.get("content", b""), width="stretch")

                    if attachment_payloads:
                        st.write("Attachments")
                        for attachment in attachment_payloads:
                            st.caption(str(attachment.get("filename") or "attachment"))

            action_test_col, action_send_col = st.columns(2)
            send_test_clicked = action_test_col.button("Send Test To Myself")
            if send_test_clicked:
                fallback_preview_member = preview_member
                if fallback_preview_member is None and members_with_email:
                    fallback_preview_member = members_with_email[0]

                test_subject = format_email_template(subject, fallback_preview_member or {})
                test_body = format_email_template(body, fallback_preview_member or {})
                test_to = str(smtp.get("from_addr") or smtp.get("username") or "").strip()

                if not test_to:
                    st.warning("SMTP sender email is missing. Set From email in Settings first.")
                elif not test_subject.strip() or not test_body.strip():
                    st.warning("Subject and message are required before sending a test.")
                else:
                    try:
                        send_email(
                            smtp["host"],
                            int(smtp["port"]),
                            smtp["username"],
                            smtp["password"],
                            test_to,
                            test_subject,
                            test_body,
                            security=smtp["security"],
                            from_addr=smtp["from_addr"],
                            attachments=attachment_payloads,
                            inline_images=inline_image_payloads,
                        )
                        st.success(f"Test email sent to {test_to}.")
                    except Exception as exc:
                        st.error(f"Test email failed: {exc}")

            send_clicked = action_send_col.button("Send Mass Email", type="primary")
            if send_clicked:
                if not subject.strip() or not body.strip():
                    st.warning("Subject and message are required.")
                elif not recipient_pool:
                    st.warning("Select at least one recipient.")
                else:
                    sent_count, failures = send_mass_member_email(
                        smtp,
                        recipient_pool,
                        subject,
                        body,
                        attachments=attachment_payloads,
                        inline_images=inline_image_payloads,
                    )
                    if sent_count:
                        st.success(f"Sent {sent_count} email(s).")
                    if failures:
                        failure_text = ", ".join(f"{label}: {error}" for label, error in failures[:3])
                        if len(failures) > 3:
                            failure_text += f" (+{len(failures) - 3} more)"
                        st.error(f"Some emails failed: {failure_text}")
                    if sent_count and not failures:
                        queue_widget_reset(
                            {
                                "mass_email_subject": "",
                                "mass_email_body": "",
                                "mass_email_selected_ids": [],
                            },
                            "pending_communications_widget_reset",
                        )
                        st.rerun()

def get_pending_reminders(members: list, templates: dict) -> list:
    today = datetime.date.today()
    pending = []
    for m in members:
        if m.get("status") == "Canceled":
            continue
        try:
            due = datetime.datetime.strptime(m["next_billing_date"], "%Y-%m-%d").date()
        except Exception:
            continue
        diff = (due - today).days
        last_reminder = str(m.get("last_reminder") or "").strip()
        if 0 <= diff <= 7 and last_reminder != "7_pre":
            pending.append(
                {
                    "id": m["id"],
                    "email": m["email"],
                    "target": "7_pre",
                    "subject": format_email_template(templates["renewal_subject"], m),
                    "body": format_email_template(templates["renewal_body"], m),
                }
            )
        elif diff < 0 and last_reminder != "7_post":
            pending.append(
                {
                    "id": m["id"],
                    "email": m["email"],
                    "target": "7_post",
                    "subject": format_email_template(templates["past_due_subject"], m),
                    "body": format_email_template(templates["past_due_body"], m),
                }
            )
    return pending


def run_pending_member_reminders(
    pg: SyncPostgrestClient,
    smtp: dict,
    templates: dict,
    members: list[dict],
) -> dict:
    pending = get_pending_reminders(members, templates)
    sent_count = 0
    skipped_no_email = 0
    failures = []

    for row in pending:
        email = str(row.get("email") or "").strip()
        if not email:
            skipped_no_email += 1
            continue
        try:
            send_email(
                smtp["host"],
                int(smtp["port"]),
                smtp["username"],
                smtp["password"],
                email,
                row.get("subject", ""),
                row.get("body", ""),
                security=smtp.get("security", "SSL"),
                from_addr=smtp.get("from_addr", ""),
            )
            pg.from_("members").update({"last_reminder": row.get("target", "")}).eq(
                "id", row.get("id")
            ).execute()
            sent_count += 1
        except Exception as exc:
            failures.append(
                {
                    "id": row.get("id"),
                    "email": email,
                    "error": str(exc),
                }
            )

    return {
        "pending": len(pending),
        "sent": sent_count,
        "skipped_no_email": skipped_no_email,
        "failed": len(failures),
        "failures": failures,
    }


def maybe_run_automated_member_reminders(
    pg: SyncPostgrestClient,
    smtp: dict,
    templates: dict,
    members: list[dict],
) -> tuple[bool, str, dict]:
    if not _bool_setting(get_setting(pg, AUTOMATIC_MEMBER_EMAILS_ENABLED_KEY), False):
        return False, "disabled", {}
    enabled = _bool_setting(get_setting(pg, EMAIL_REMINDERS_AUTO_ENABLED_KEY), False)
    if not enabled:
        return False, "disabled", {}

    interval_minutes = max(5, _int_setting(get_setting(pg, EMAIL_REMINDERS_AUTO_INTERVAL_MIN_KEY), 60))
    now = datetime.datetime.now()
    last_run_raw = str(get_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RUN_KEY) or "").strip()
    if last_run_raw:
        try:
            last_run = datetime.datetime.fromisoformat(last_run_raw)
            elapsed_sec = (now - last_run).total_seconds()
            if elapsed_sec < interval_minutes * 60:
                return False, "throttled", {"minutes_remaining": int(((interval_minutes * 60) - elapsed_sec + 59) // 60)}
        except Exception:
            pass

    stats = run_pending_member_reminders(pg, smtp, templates, members)
    save_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RUN_KEY, now.isoformat(timespec="seconds"))
    result_summary = (
        f"sent={stats.get('sent', 0)}; pending={stats.get('pending', 0)}; "
        f"skipped_no_email={stats.get('skipped_no_email', 0)}; failed={stats.get('failed', 0)}"
    )
    save_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RESULT_KEY, result_summary)
    return True, "ran", stats


def _build_schedule_digest_rows(
    store_events: list[dict],
    lookahead_days: int = 31,
) -> list[dict]:
    today = datetime.date.today()
    event_rows: list[dict] = []
    for event in store_events or []:
        event_date_text = str(event.get("event_date") or "").strip()
        try:
            event_date = datetime.datetime.strptime(event_date_text, "%Y-%m-%d").date()
        except Exception:
            continue
        days_left = (event_date - today).days
        if 0 <= days_left <= lookahead_days:
            event_rows.append(
                {
                    "title": str(event.get("title") or "").strip(),
                    "event_date": event_date,
                    "days_left": days_left,
                    "all_day": bool(event.get("all_day")),
                    "start_time": str(event.get("start_time") or "").strip(),
                    "location": str(event.get("location") or "").strip(),
                    "notes": str(event.get("notes") or "").strip(),
                }
            )
    event_rows.sort(
        key=lambda row: (
            row.get("event_date"),
            str(row.get("start_time") or "99:99"),
            str(row.get("title") or "").lower(),
        )
    )
    return event_rows


def _split_email_text(text: str) -> list[str]:
    return [
        address
        for part in re.split(r"[,;\s]+", str(text or ""))
        if (address := parseaddr(part.strip())[1].strip()) and "@" in address
    ]


def resolve_digest_recipients(
    pg: SyncPostgrestClient,
    extra_text: str,
    include_members: bool,
    include_list: bool,
) -> list[str]:
    addresses = _split_email_text(extra_text)
    if include_members:
        for member in fetch_members(pg):
            if str(member.get("status") or "").strip().lower() in {"active", "past due"}:
                addresses.extend(_split_email_text(str(member.get("email") or "")))
    if include_list:
        for row in _load_json_list_setting(pg, PUBLIC_MAILING_LIST_KEY):
            addresses.extend(_split_email_text(str(row.get("email") or "")))
    unique: list[str] = []
    seen: set[str] = set()
    for address in addresses:
        if address.lower() not in seen:
            seen.add(address.lower())
            unique.append(address)
    return unique


def send_schedule_digest_email(
    smtp: dict,
    recipient_email: str | list[str],
    store_events: list[dict],
    lookahead_days: int = 31,
) -> dict:
    recipients = (
        _split_email_text(recipient_email)
        if isinstance(recipient_email, str)
        else list(recipient_email or [])
    )
    if not recipients:
        raise ValueError("Schedule digest recipient email is required.")
    recipient = recipients[0]

    event_rows = _build_schedule_digest_rows(
        store_events,
        lookahead_days=lookahead_days,
    )

    today_txt = datetime.date.today().strftime("%Y-%m-%d")
    subject = f"Liberty Smokes Schedule Digest ({today_txt})"
    body_lines = [
        f"Schedule digest generated on {today_txt}.",
        f"Window: next {lookahead_days} day(s).",
        "",
        "Upcoming store events:",
    ]
    if event_rows:
        for row in event_rows:
            when_txt = row["event_date"].strftime("%Y-%m-%d")
            if not row.get("all_day") and row.get("start_time"):
                when_txt = f"{when_txt} at {_format_time_12h(str(row['start_time']))}"
            line = (
                f"- {row['title']} | {when_txt} "
                f"({int(row['days_left'])} day(s))"
            )
            if row.get("location"):
                line += f" | location: {row['location']}"
            if row.get("notes"):
                line += f" | notes: {row['notes']}"
            body_lines.append(line)
    else:
        body_lines.append("- None")

    sent = 0
    failed: list[str] = []
    for address in recipients:
        try:
            send_email(
                smtp["host"],
                int(smtp["port"]),
                smtp.get("username", ""),
                smtp.get("password", ""),
                address,
                subject,
                "\n".join(body_lines),
                security=smtp.get("security", "SSL"),
                from_addr=smtp.get("from_addr", ""),
            )
            sent += 1
        except Exception:
            if len(recipients) == 1:
                raise
            failed.append(address)
    return {
        "sent": sent,
        "failed": failed,
        "recipient": recipient if len(recipients) == 1 else f"{len(recipients)} recipients",
        "events_count": len(event_rows),
    }


def maybe_run_automated_schedule_digest(
    pg: SyncPostgrestClient,
    smtp: dict,
    store_events: list[dict],
) -> tuple[bool, str, dict]:
    enabled = _bool_setting(get_setting(pg, SCHEDULE_EMAIL_AUTO_ENABLED_KEY), False)
    if not enabled:
        return False, "disabled", {}

    recipient = resolve_digest_recipients(
        pg,
        str(get_setting(pg, SCHEDULE_EMAIL_TO_KEY) or ""),
        _bool_setting(get_setting(pg, SCHEDULE_EMAIL_MEMBERS_KEY), False),
        _bool_setting(get_setting(pg, SCHEDULE_EMAIL_LIST_KEY), False),
    )
    if not recipient:
        return False, "missing_recipient", {}

    interval_minutes = max(15, _int_setting(get_setting(pg, SCHEDULE_EMAIL_AUTO_INTERVAL_MIN_KEY), 1440))
    now = datetime.datetime.now()
    last_run_raw = str(get_setting(pg, SCHEDULE_EMAIL_AUTO_LAST_RUN_KEY) or "").strip()
    if last_run_raw:
        try:
            last_run = datetime.datetime.fromisoformat(last_run_raw)
            elapsed_sec = (now - last_run).total_seconds()
            if elapsed_sec < interval_minutes * 60:
                return False, "throttled", {"minutes_remaining": int(((interval_minutes * 60) - elapsed_sec + 59) // 60)}
        except Exception:
            pass

    stats = send_schedule_digest_email(
        smtp,
        recipient,
        store_events,
        lookahead_days=31,
    )
    save_setting(pg, SCHEDULE_EMAIL_AUTO_LAST_RUN_KEY, now.isoformat(timespec="seconds"))
    result_summary = (
        f"sent={stats.get('sent', 0)}; recipient={stats.get('recipient', '')}; "
        f"events={stats.get('events_count', 0)}"
    )
    save_setting(pg, SCHEDULE_EMAIL_AUTO_LAST_RESULT_KEY, result_summary)
    return True, "ran", stats


# ── Page: Seats ────────────────────────────────────────────────────────────────

def render_member_purchase_margins(
    sales: list[dict],
    loyalty_customers: list[dict],
    by_id: dict,
    current_month: str,
):
    st.subheader("Member Purchase Margins")
    member_sales = [s for s in sales if resolve_sale_member_id(s, loyalty_customers) not in {None, ""}]
    margin_month_options = []
    for sale in member_sales:
        mstart = sale_month_start(sale.get("created_at", ""))
        if mstart not in margin_month_options:
            margin_month_options.append(mstart)
    if current_month not in margin_month_options:
        margin_month_options.insert(0, current_month)

    selected_margin_month = st.selectbox(
        "Purchase history month",
        margin_month_options,
        format_func=lambda x: month_label(x),
        key="member_margin_overview_month",
    )

    margin_by_member = {}
    for sale in member_sales:
        sale_month = sale_month_start(sale.get("created_at", ""))
        if sale_month != selected_margin_month:
            continue

        mid = resolve_sale_member_id(sale, loyalty_customers)
        if mid in {None, ""}:
            continue
        regular_total = round(float(sale.get("regular_total", sale.get("subtotal", 0.0)) or 0.0), 2)
        discounted_total = round(float(sale.get("discounted_total", sale.get("total", 0.0)) or 0.0), 2)

        if sale.get("cost_total") is not None:
            cost_total = round(float(sale.get("cost_total") or 0.0), 2)
        else:
            cost_total = compute_sale_cost_from_items(sale.get("items", []))

        member_discount_total = round(
            float(sale.get("member_discount_total", sale.get("discount", 0.0)) or 0.0),
            2,
        )

        bucket = margin_by_member.setdefault(
            mid,
            {
                "regular_total": 0.0,
                "discounted_total": 0.0,
                "cost_total": 0.0,
                "discount_total": 0.0,
                "sales_count": 0,
            },
        )
        bucket["regular_total"] += regular_total
        bucket["discounted_total"] += discounted_total
        bucket["cost_total"] += cost_total
        bucket["discount_total"] += member_discount_total
        bucket["sales_count"] += 1

    margin_rows = []
    export_margin_rows = []
    total_regular = 0.0
    total_discounted = 0.0
    total_cost = 0.0
    total_member_discount = 0.0

    for mid, agg in margin_by_member.items():
        member = by_id.get(mid, {})
        member_name = f"{member.get('last_name', '')}, {member.get('first_name', '')}".strip(", ") or f"Member ID {mid}"
        regular_total = round(float(agg.get("regular_total", 0.0)), 2)
        discounted_total = round(float(agg.get("discounted_total", 0.0)), 2)
        cost_total = round(float(agg.get("cost_total", 0.0)), 2)
        discount_total = round(float(agg.get("discount_total", 0.0)), 2)
        regular_margin = round(regular_total - cost_total, 2)
        discounted_margin = round(discounted_total - cost_total, 2)
        margin_delta = round(discounted_margin - regular_margin, 2)

        total_regular += regular_total
        total_discounted += discounted_total
        total_cost += cost_total
        total_member_discount += discount_total

        margin_rows.append(
            {
                "Member": member_name,
                "Sales": int(agg.get("sales_count", 0)),
                "Regular Price Sales": regular_total,
                "Member Discount Price Sales": discounted_total,
                "Member Discounts Given": discount_total,
                "Cost": cost_total,
                "Regular Margin": regular_margin,
                "Member Margin": discounted_margin,
                "Margin Delta": margin_delta,
            }
        )
        export_margin_rows.append(
            {
                "month_start": selected_margin_month,
                "month_label": month_label(selected_margin_month),
                "member_id": mid,
                "member_name": member_name,
                "sales_count": int(agg.get("sales_count", 0)),
                "regular_price_sales": regular_total,
                "member_discount_price_sales": discounted_total,
                "member_discounts_given": discount_total,
                "cost_total": cost_total,
                "regular_margin": regular_margin,
                "member_margin": discounted_margin,
                "margin_delta": margin_delta,
            }
        )

    mm1, mm2, mm3, mm4 = st.columns(4)
    mm1.metric("Regular Price Sales", f"${total_regular:,.2f}")
    mm2.metric("Member Discount Sales", f"${total_discounted:,.2f}")
    mm3.metric("Member Discounts", f"${total_member_discount:,.2f}")
    mm4.metric("Member Margin", f"${(total_discounted - total_cost):,.2f}")

    margin_export_text = ""
    if export_margin_rows:
        margin_buf = io.StringIO()
        margin_writer = csv.DictWriter(
            margin_buf,
            fieldnames=[
                "month_start",
                "month_label",
                "member_id",
                "member_name",
                "sales_count",
                "regular_price_sales",
                "member_discount_price_sales",
                "member_discounts_given",
                "cost_total",
                "regular_margin",
                "member_margin",
                "margin_delta",
            ],
        )
        margin_writer.writeheader()
        for row in sorted(export_margin_rows, key=lambda x: x["member_discount_price_sales"], reverse=True):
            margin_writer.writerow(row)
        margin_export_text = margin_buf.getvalue()

    st.download_button(
        "Download Member Margin CSV",
        data=margin_export_text,
        file_name=f"member_margins_{selected_margin_month}_{datetime.date.today().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        disabled=not bool(margin_export_text),
        width="stretch",
    )

    if margin_rows:
        st.dataframe(
            sorted(margin_rows, key=lambda x: x["Member Discount Price Sales"], reverse=True),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No member purchase history for this month yet.")

    st.caption("All-month member margin trends")
    trend_mode = st.radio(
        "Trend metric mode",
        ["Dollars", "Percent"],
        horizontal=True,
        key="member_margin_trend_mode",
    )
    overall_by_month = {}
    per_member_by_month = {}
    for sale in member_sales:
        mstart = sale_month_start(sale.get("created_at", ""))
        regular_total = round(float(sale.get("regular_total", sale.get("subtotal", 0.0)) or 0.0), 2)
        discounted_total = round(float(sale.get("discounted_total", sale.get("total", 0.0)) or 0.0), 2)
        if sale.get("cost_total") is not None:
            cost_total = round(float(sale.get("cost_total") or 0.0), 2)
        else:
            cost_total = compute_sale_cost_from_items(sale.get("items", []))
        discount_total = round(float(sale.get("member_discount_total", sale.get("discount", 0.0)) or 0.0), 2)

        o_bucket = overall_by_month.setdefault(
            mstart,
            {
                "regular_total": 0.0,
                "discounted_total": 0.0,
                "cost_total": 0.0,
                "discount_total": 0.0,
            },
        )
        o_bucket["regular_total"] += regular_total
        o_bucket["discounted_total"] += discounted_total
        o_bucket["cost_total"] += cost_total
        o_bucket["discount_total"] += discount_total

        mid = resolve_sale_member_id(sale, loyalty_customers)
        if mid in {None, ""}:
            continue
        member_bucket = per_member_by_month.setdefault(mid, {})
        m_bucket = member_bucket.setdefault(
            mstart,
            {
                "regular_total": 0.0,
                "discounted_total": 0.0,
                "cost_total": 0.0,
                "discount_total": 0.0,
            },
        )
        m_bucket["regular_total"] += regular_total
        m_bucket["discounted_total"] += discounted_total
        m_bucket["cost_total"] += cost_total
        m_bucket["discount_total"] += discount_total

    if overall_by_month:
        sorted_months = sorted(overall_by_month.keys())
        overall_chart_rows = []
        for mstart in sorted_months:
            b = overall_by_month[mstart]
            regular_margin = round(float(b["regular_total"] - b["cost_total"]), 2)
            member_margin = round(float(b["discounted_total"] - b["cost_total"]), 2)
            discount_total = round(float(b["discount_total"]), 2)
            regular_margin_pct = round((regular_margin / float(b["regular_total"]) * 100.0), 2) if float(b["regular_total"]) > 0 else 0.0
            member_margin_pct = round((member_margin / float(b["discounted_total"]) * 100.0), 2) if float(b["discounted_total"]) > 0 else 0.0
            discounts_pct = round((discount_total / float(b["regular_total"]) * 100.0), 2) if float(b["regular_total"]) > 0 else 0.0
            overall_chart_rows.append(
                {
                    "Month": month_label(mstart),
                    "Regular Margin": regular_margin,
                    "Member Margin": member_margin,
                    "Member Discounts": discount_total,
                    "Regular Margin %": regular_margin_pct,
                    "Member Margin %": member_margin_pct,
                    "Member Discounts %": discounts_pct,
                }
            )
        st.write("Overall monthly trend")
        overall_y_cols = ["Regular Margin", "Member Margin", "Member Discounts"]
        if trend_mode == "Percent":
            overall_y_cols = ["Regular Margin %", "Member Margin %", "Member Discounts %"]
        st.line_chart(
            overall_chart_rows,
            x="Month",
            y=overall_y_cols,
            width="stretch",
        )

        member_label_to_id = {}
        for mid in per_member_by_month.keys():
            m = by_id.get(str(mid), {})
            label = f"{m.get('last_name', '')}, {m.get('first_name', '')}".strip(", ")
            if not label:
                label = f"Member ID {mid}"
            member_label_to_id[label] = str(mid)

        selected_member_trend_label = st.selectbox(
            "Per-member trend",
            sorted(member_label_to_id.keys()),
            key="member_margin_trend_pick",
        )
        selected_member_trend_id = member_label_to_id[selected_member_trend_label]
        selected_member_months = per_member_by_month.get(selected_member_trend_id, {})
        member_chart_rows = []
        for mstart in sorted(selected_member_months.keys()):
            b = selected_member_months[mstart]
            regular_margin = round(float(b["regular_total"] - b["cost_total"]), 2)
            member_margin = round(float(b["discounted_total"] - b["cost_total"]), 2)
            discount_total = round(float(b["discount_total"]), 2)
            regular_margin_pct = round((regular_margin / float(b["regular_total"]) * 100.0), 2) if float(b["regular_total"]) > 0 else 0.0
            member_margin_pct = round((member_margin / float(b["discounted_total"]) * 100.0), 2) if float(b["discounted_total"]) > 0 else 0.0
            discounts_pct = round((discount_total / float(b["regular_total"]) * 100.0), 2) if float(b["regular_total"]) > 0 else 0.0
            member_chart_rows.append(
                {
                    "Month": month_label(mstart),
                    "Regular Margin": regular_margin,
                    "Member Margin": member_margin,
                    "Member Discounts": discount_total,
                    "Regular Margin %": regular_margin_pct,
                    "Member Margin %": member_margin_pct,
                    "Member Discounts %": discounts_pct,
                }
            )
        if member_chart_rows:
            st.write(f"Trend for {selected_member_trend_label}")
            member_y_cols = ["Regular Margin", "Member Margin", "Member Discounts"]
            if trend_mode == "Percent":
                member_y_cols = ["Regular Margin %", "Member Margin %", "Member Discounts %"]
            st.line_chart(
                member_chart_rows,
                x="Month",
                y=member_y_cols,
                width="stretch",
            )
    else:
        st.info("No historical member sales yet for trend charts.")


# ── Page: Members ──────────────────────────────────────────────────────────────

def page_members(pg: SyncPostgrestClient):
    st.header("Member Management")
    members_tab, gift_cards_tab, communications_tab = st.tabs(
        ["Members", "Gift Cards", "Communications"]
    )

    pending_members_reset = st.session_state.pop("pending_members_widget_reset", None)
    if isinstance(pending_members_reset, dict):
        reset_widget_state(pending_members_reset)

    with members_tab:
        with st.expander("Import Members (CSV)", expanded=False):
            st.caption(
                "Upload a CSV export from your old app. Supported columns include "
                "first_name/last_name or name, plus email, phone, tier, status, locker, "
                "join_date, and next_billing_date."
            )
            upload = st.file_uploader("Members CSV", type=["csv"], key="members_csv_upload")
            if upload is not None and st.button("Import CSV"):
                try:
                    csv_text = upload.getvalue().decode("utf-8")
                    inserted, skipped = import_members_csv(pg, csv_text)
                    st.success(f"Imported {inserted} member(s). Skipped {skipped} row(s).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Import failed: {exc}")

        with st.expander("Add New Member", expanded=False):
            c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
            fn = c1.text_input("First Name", key="m_fn")
            ln = c2.text_input("Last Name", key="m_ln")
            em = c3.text_input("Email", key="m_em")
            phone = c4.text_input("Phone", key="m_phone")
            tier = c5.selectbox("Tier", ["Monthly", "Annual"], key="m_tier")
            locker = c6.text_input("Locker", key="m_locker")
            period_label = "Years Paid" if tier == "Annual" else "Months Paid"
            period_help = (
                "Enter 1 for a 1-year annual membership (do not enter 12 for 12 months)."
                if tier == "Annual"
                else "Enter 1 for a 1-month membership, or up to 12 months prepaid."
            )
            months = c7.number_input(
                period_label, min_value=1, max_value=12, value=1, step=1, key="m_months", help=period_help
            )
            if st.button("Add Member"):
                if fn and ln:
                    try:
                        added_member = add_member(pg, fn, ln, em, phone, tier, locker, int(months))
                        if em.strip() and _bool_setting(get_setting(pg, AUTOMATIC_MEMBER_EMAILS_ENABLED_KEY), False):
                            try:
                                templates = load_email_templates(pg)
                                smtp = load_smtp_settings(pg)
                                if (
                                    smtp.get("host")
                                    and smtp.get("port")
                                    and smtp.get("from_addr")
                                    and smtp.get("password")
                                ):
                                    send_email(
                                        smtp["host"],
                                        int(smtp["port"]),
                                        smtp.get("username", ""),
                                        smtp["password"],
                                        em.strip(),
                                        format_email_template(templates["welcome_subject"], added_member),
                                        format_email_template(templates["welcome_body"], added_member),
                                        security=smtp.get("security", "SSL"),
                                        from_addr=smtp.get("from_addr", ""),
                                    )
                                    st.info("Welcome email sent.")
                                else:
                                    st.info("Member added. SMTP is not fully configured, so welcome email was skipped.")
                            except Exception as exc:
                                st.warning(f"Member added, but welcome email failed: {exc}")
                        elif em.strip():
                            st.info("Member added. Automatic welcome emails are disabled.")
                        st.success(f"Added {fn} {ln}.")
                        queue_widget_reset(
                            {
                                "m_fn": "",
                                "m_ln": "",
                                "m_em": "",
                                "m_phone": "",
                                "m_locker": "",
                                "m_tier": "Monthly",
                                "m_months": 1,
                            },
                            "pending_members_widget_reset",
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Failed: {exc}")
                else:
                    st.warning("First and last name are required.")

    try:
        members = fetch_members(pg)
    except Exception as exc:
        st.error(f"Failed to load members: {exc}")
        return

    with members_tab:
        export_fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "tier",
            "status",
            "locker",
            "join_date",
            "next_billing_date",
            "last_payment_date",
        ]
        export_buf = io.StringIO()
        export_writer = csv.DictWriter(export_buf, fieldnames=export_fields, extrasaction="ignore")
        export_writer.writeheader()
        for member in members:
            export_writer.writerow({field: member.get(field) or "" for field in export_fields})
        st.download_button(
            "Export Members (CSV)",
            data=export_buf.getvalue(),
            file_name=f"members_{datetime.date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            key="members_csv_export",
            disabled=not members,
        )

    try:
        loyalty_customers = load_pos_loyalty_customers(pg)
    except Exception:
        loyalty_customers = []

    try:
        sales = load_pos_sales(pg)
    except Exception:
        sales = []

    sales, backfilled_count = backfill_pos_sales_member_ids(sales, loyalty_customers)
    if backfilled_count:
        try:
            save_pos_sales(pg, sales)
        except Exception:
            pass

    try:
        cigarpos_cfg = load_cigarpos_settings(pg)
    except Exception:
        cigarpos_cfg = {"base_url": ""}

    with members_tab:
        if not members:
            st.info("No members yet. Use 'Add New Member' above to create your first member.")
            if st.button("Create Sample Member"):
                try:
                    add_member(
                        pg,
                        first_name="Sample",
                        last_name="Member",
                        email="",
                        phone="",
                        tier="Monthly",
                        locker="—",
                        months=1,
                    )
                    st.success("Sample member created.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Failed to create sample member: {exc}")
            return

    today = datetime.date.today()
    rows = []
    for m in members:
        try:
            due = datetime.datetime.strptime(m["next_billing_date"], "%Y-%m-%d").date()
            days_left = (due - today).days
            due_label = f"{m['next_billing_date']} ({days_left:+d}d)"
        except Exception:
            due_label = m.get("next_billing_date", "")
        status_text = str(m.get("status", "")).strip()
        rows.append(
            {
                "ID": m["id"],
                "Name": f"{m['last_name']}, {m['first_name']}",
                "Active Months": member_active_months(m, today),
                "Email": m.get("email", ""),
                "Phone": m.get("phone", ""),
                "Tier": m.get("tier", ""),
                "Status": status_text,
                "Locker": m.get("locker", ""),
                "Join Date": m.get("join_date", ""),
                "Last Paid": m.get("last_payment_date") or "",
                "Next Bill": due_label,
            }
        )

    with members_tab:
        st.dataframe(rows, width="stretch", hide_index=True)

    with gift_cards_tab:
        st.subheader("Gift Cards")
        st.caption("One searchable list for card numbers and monthly refill actions.")
        backfill_col, _ = st.columns([1, 3])
        if backfill_col.button("Backfill Missing Refill Dates", key="gift_refill_backfill_btn"):
            count = backfill_missing_gift_card_refill_dates(pg)
            st.success(f"Backfilled {count} member(s)." if count else "No missing refill dates found.")
            st.rerun()

        all_refills = fetch_member_monthly_refills(pg)
        months = list(dict.fromkeys(str(row.get("month_start") or "").strip() for row in all_refills))
        months = [month for month in months if month]
        current_month = month_start_for()
        if current_month not in months:
            months.insert(0, current_month)
        setting_col1, setting_col2, setting_col3 = st.columns([1, 1, 2])
        with setting_col1:
            refill_month = st.selectbox("Refill month", months, format_func=month_label, key="gift_refill_month")
        with setting_col2:
            refill_amount = st.number_input("Gift card amount", min_value=0.0, value=25.0, step=1.0, key="gift_refill_amount")
        with setting_col3:
            refill_note = st.text_input("Refill note (optional)", key="gift_refill_note")
        credit_months = st.number_input("Months credited per refill", min_value=1, max_value=12, value=1, step=1, key="gift_refill_credit_months")

        month_refills = fetch_member_monthly_refills(pg, month_start=refill_month)
        refill_map = {str(row.get("member_id")): row for row in month_refills}
        active_members = [m for m in members if str(m.get("status") or "").strip().lower() == "active"]
        active_by_id = {str(m.get("id")): m for m in active_members}
        credited_by_member = {}
        for row in all_refills:
            mid = str(row.get("member_id") or "").strip()
            if mid:
                credited_by_member[mid] = credited_by_member.get(mid, 0) + parse_refill_credit_months(str(row.get("notes") or ""))

        due_today_ids = set()
        today = datetime.date.today()
        for due_member in fetch_gift_card_refill_due(pg):
            mid = str(due_member.get("id") or "").strip()
            due_date = due_member.get("calculated_refill_date") or due_member.get("next_gift_card_refill_date")
            member = active_by_id.get(mid)
            if not member or not due_date:
                continue
            try:
                is_due_today = datetime.datetime.strptime(str(due_date), "%Y-%m-%d").date() == today
            except ValueError:
                is_due_today = False
            if is_due_today and credited_by_member.get(mid, 0) <= member_active_months(member, today):
                due_today_ids.add(mid)

        pending_ids = [str(m.get("id")) for m in active_members if str(m.get("id")) not in refill_map]
        refilled_ids = [mid for mid in active_by_id if mid in refill_map]
        pending_count, refilled_count = st.columns(2)
        pending_count.metric(f"Pending in {month_label(refill_month)}", len(active_by_id) - len(refilled_ids))
        refilled_count.metric(f"Refilled in {month_label(refill_month)}", len(refilled_ids))
        query = st.text_input("Find a member", placeholder="Name, locker, email, phone, or card number", key="gift_card_search").strip().casefold()

        table_rows = []
        for member in sorted(active_members, key=_locker_sort_key):
            mid = str(member.get("id"))
            name = f"{member.get('last_name', '')}, {member.get('first_name', '')}".strip(", ")
            locker = str(member.get("locker") or "").strip() or "—"
            card_number = str(member.get("gift_card_number") or "")
            search_text = " ".join((name, locker, str(member.get("email") or ""), str(member.get("phone") or ""), card_number)).casefold()
            if query and query not in search_text:
                continue
            active_months = member_active_months(member, today)
            credited_months = credited_by_member.get(mid, 0)
            month_delta = active_months - credited_months
            if month_delta == 0:
                refill_progress = "Matched"
            elif month_delta > 0:
                refill_progress = f"Behind {month_delta}"
            else:
                refill_progress = f"Overfilled {abs(month_delta)}"
            table_rows.append({
                "ID": mid,
                "Select": False,
                "Member": name,
                "Locker": locker,
                "Gift Card #": card_number,
                "Refill Status": "Refilled" if mid in refill_map else "Pending",
                "Next Refill": "Due today" if mid in due_today_ids else str(member.get("next_gift_card_refill_date") or ""),
                "Refill Progress": refill_progress,
            })

        edited_rows = st.data_editor(
            table_rows,
            key=f"gift_card_table_{st.session_state.get('gift_card_table_version', 0)}",
            width="stretch",
            hide_index=True,
            disabled=["ID", "Member", "Locker", "Refill Status", "Next Refill", "Refill Progress"],
            column_config={
                "ID": None,
                "Select": st.column_config.CheckboxColumn("Select", default=False),
                "Gift Card #": st.column_config.TextColumn("Gift Card #"),
            },
        )
        selected_ids = [str(row.get("ID")) for row in edited_rows or [] if row.get("Select")]

        def show_action_result(label, successes, failures):
            if successes:
                st.success(f"{label} for {successes} member(s).")
            if failures:
                st.error("Some actions failed: " + "; ".join(failures[:5]))

        def record_refills(member_ids):
            if not member_ids:
                st.warning("Select at least one member in the list.")
                return
            successes, failures = 0, []
            for mid in member_ids:
                if refill_month == current_month and mid in due_today_ids:
                    ok, error = update_member_gift_card_refill_date(pg, mid, str(today), credit_months=int(credit_months))
                    if not ok:
                        failures.append(f"{mid}: {error}")
                        continue
                ok, error = mark_member_monthly_refill(
                    pg, mid, month_start=refill_month, amount=float(refill_amount),
                    notes=refill_note, credit_months=int(credit_months),
                )
                if ok:
                    successes += 1
                else:
                    failures.append(f"{mid}: {error}")
            if successes:
                st.session_state["gift_card_table_version"] = int(st.session_state.get("gift_card_table_version", 0)) + 1
            show_action_result(f"Marked as refilled for {month_label(refill_month)}", successes, failures)
            if successes:
                st.rerun()

        action_cols = st.columns(4)
        if action_cols[0].button("Save Card Numbers", key="gift_card_save_numbers_btn", use_container_width=True):
            successes, failures = 0, []
            for row in edited_rows or []:
                mid = str(row.get("ID") or "")
                member = active_by_id.get(mid)
                if not member:
                    continue
                number = str(row.get("Gift Card #") or "").strip()
                if number == str(member.get("gift_card_number") or "").strip():
                    continue
                ok, error = update_member_gift_card_number(pg, mid, number)
                if ok:
                    successes += 1
                else:
                    failures.append(f"{mid}: {error}")
            if successes:
                st.session_state["gift_card_table_version"] = int(st.session_state.get("gift_card_table_version", 0)) + 1
            show_action_result("Saved card numbers", successes, failures)
            if successes:
                st.rerun()
        if action_cols[1].button("Mark Selected Refilled", key="gift_refill_mark_btn", type="primary", disabled=not selected_ids, use_container_width=True):
            record_refills(selected_ids)
        if action_cols[2].button("Skip Selected Due Today", key="gift_refill_skip_btn", disabled=not any(mid in due_today_ids for mid in selected_ids), use_container_width=True, help="Advances the refill schedule without recording a monthly refill."):
            skipped, failures = 0, []
            for mid in selected_ids:
                if mid not in due_today_ids:
                    continue
                ok, error = skip_member_gift_card_refill(pg, mid)
                if ok:
                    skipped += 1
                else:
                    failures.append(f"{mid}: {error}")
            show_action_result("Skipped scheduled refill", skipped, failures)
            if skipped:
                st.rerun()
        if action_cols[3].button("Undo Selected Refill", key="gift_refill_unmark_btn", disabled=not any(mid in refill_map for mid in selected_ids), use_container_width=True, help="Removes the monthly record but does not change the schedule."):
            undone, failures = 0, []
            for mid in selected_ids:
                if mid not in refill_map:
                    continue
                ok, error = unmark_member_monthly_refill(pg, mid, month_start=refill_month)
                if ok:
                    undone += 1
                else:
                    failures.append(f"{mid}: {error}")
            show_action_result("Undid refill status", undone, failures)
            if undone:
                st.rerun()
        if pending_ids and st.button("Mark All Pending Refilled", key="gift_refill_mark_all_btn"):
            record_refills(pending_ids)

        matched_count = 0
        behind_members = []
        overfilled_count = 0
        for mid, member in active_by_id.items():
            delta = member_active_months(member, today) - credited_by_member.get(mid, 0)
            if delta == 0:
                matched_count += 1
            elif delta > 0:
                behind_members.append((mid, delta))
            else:
                overfilled_count += 1

        progress_col1, progress_col2, progress_col3 = st.columns(3)
        progress_col1.metric("On track", matched_count)
        progress_col2.metric("Behind", len(behind_members))
        progress_col3.metric("Overfilled", overfilled_count)
        if behind_members:
            behind_total = sum(delta for _, delta in behind_members)
            st.warning(
                f"{len(behind_members)} member(s) are behind by {behind_total} total month(s). "
                "Use catch-up credits only if those refills were already given."
            )
            with st.expander("Advanced: Apply catch-up credits", expanded=False):
                if st.button("Apply Catch-Up Credits (Tracking Only)", key="gift_refill_apply_catchup_btn"):
                    adjusted, failures = 0, []
                    for mid, delta in behind_members:
                        ok, error = apply_refill_credit_adjustment(pg, mid, delta, month_start=refill_month)
                        if ok:
                            adjusted += 1
                        else:
                            failures.append(f"{mid}: {error}")
                    if adjusted:
                        st.success(f"Applied catch-up credits for {adjusted} member(s).")
                    if failures:
                        st.error("Some catch-up adjustments failed: " + "; ".join(failures[:3]))
                    st.rerun()

        with st.expander(f"Refill details for {month_label(refill_month)}", expanded=False):
            details = [
                {"Member": f"{active_by_id[mid].get('last_name', '')}, {active_by_id[mid].get('first_name', '')}",
                 "Locker": str(active_by_id[mid].get("locker") or "").strip() or "—",
                 "Amount": float(row.get("amount") or 0), "Refilled At": str(row.get("refilled_at") or ""),
                 "Note": str(row.get("notes") or "")}
                for mid, row in refill_map.items() if mid in active_by_id
            ]
            if details:
                st.dataframe(details, width="stretch", hide_index=True)
            else:
                st.info("No refills recorded for this month.")

    with members_tab:
        st.divider()
        st.subheader("Member Actions")
        st.caption("Choose a member, then open their actions.")

        members_by_id = {str(m.get("id")): m for m in members}
        if "member_actions_selected_id" not in st.session_state and members:
            st.session_state["member_actions_selected_id"] = str(members[0].get("id"))

        picker_col, filter_col = st.columns([1, 1])
        with filter_col:
            member_find = st.text_input(
                "Find member",
                key="member_action_find",
                placeholder="Search name, locker, email, or phone",
            ).strip().lower()

        def _matches_member_filter(member: dict, query: str) -> bool:
            if not query:
                return True
            full_name = f"{member.get('first_name', '')} {member.get('last_name', '')}".strip().lower()
            reverse_name = f"{member.get('last_name', '')}, {member.get('first_name', '')}".strip(", ").lower()
            locker = str(member.get("locker") or "").strip().lower()
            email = str(member.get("email") or "").strip().lower()
            phone = str(member.get("phone") or "").strip().lower()
            return query in full_name or query in reverse_name or query in locker or query in email or query in phone

        filtered_member_ids = [
            str(m.get("id"))
            for m in members
            if _matches_member_filter(m, member_find)
        ]

        if not filtered_member_ids:
            st.info("No members match your search.")
            filtered_member_ids = [str(m.get("id")) for m in members]

        selected_member_id = str(st.session_state.get("member_actions_selected_id") or "")
        if selected_member_id not in filtered_member_ids and filtered_member_ids:
            selected_member_id = filtered_member_ids[0]
            st.session_state["member_actions_selected_id"] = selected_member_id

        with picker_col:
            selected_member_id = st.selectbox(
                "Selected member",
                options=filtered_member_ids,
                index=filtered_member_ids.index(selected_member_id) if selected_member_id in filtered_member_ids else 0,
                format_func=lambda mid: (
                    f"{member_locker_label(members_by_id[mid])} | "
                    f"{members_by_id[mid].get('status', '')} | "
                    f"{member_active_months(members_by_id[mid], today)} mo"
                ),
                key="member_action_picker",
            )
            st.session_state["member_actions_selected_id"] = selected_member_id

        open_member_actions = st.button(
            "Open member actions",
            type="primary",
            disabled=not bool(members),
        )

    with communications_tab:
        st.divider()
        st.subheader("Communications")
        pending_comms_reset = st.session_state.pop("pending_communications_widget_reset", None)
        if isinstance(pending_comms_reset, dict):
            reset_widget_state(pending_comms_reset)
        st.caption("Send email campaigns and manage member renewal reminders.")
        render_member_communications_section(pg, members)

    current_month = month_start_for()

    @st.dialog("Member Actions")
    def show_selected_member_actions():
        st.divider()
        selected = members_by_id.get(str(st.session_state.get("member_actions_selected_id")))
        if not selected:
            selected = members[0]
            st.session_state["member_actions_selected_id"] = str(selected.get("id"))

        st.caption(
            f"Editing {selected.get('first_name', '')} {selected.get('last_name', '')} | "
            f"Active for {member_active_months(selected, today)} month(s) | "
            f"Due: {selected.get('next_billing_date') or 'Not set'} | "
            f"Last Paid: {selected.get('last_payment_date') or 'Not set'}"
        )

        selected_history = fetch_member_monthly_drinks(pg, member_id=selected["id"])
        if selected_history:
            latest_row = None
            for row in selected_history:
                if str(row.get("month_start")) == current_month:
                    latest_row = row
                    break
            if latest_row is None:
                latest_row = selected_history[0]

            s_alc = int(latest_row.get("alcoholic_drinks") or 0)
            s_non_alc = int(latest_row.get("non_alcoholic_drinks") or 0)
            s_total = int(latest_row.get("total_drinks") or (s_alc + s_non_alc))
            st.caption(
                f"{selected['first_name']} {selected['last_name']} in {month_label(str(latest_row.get('month_start')))}: "
                f"{s_alc} alcoholic, {s_non_alc} non-alcoholic, {s_total} total"
            )

        linked_sales = [
            sale
            for sale in sales
            if resolve_sale_member_id(sale, loyalty_customers) == str(selected["id"])
        ]
        if linked_sales:
            latest_sale_month = month_label(sale_month_start(linked_sales[0].get("created_at", "")))
            st.caption(
                f"Linked purchase history: {len(linked_sales)} sale(s) found, latest in {latest_sale_month}."
            )
            base_url = str(cigarpos_cfg.get("base_url") or "").strip()
            if base_url:
                st.markdown(f"CigarPOS portal: [{base_url}]({base_url})")
        else:
            st.info("No linked POS purchase history found for this member yet.")

        if "_member_edit_undo" not in st.session_state:
            try:
                st.session_state["_member_edit_undo"] = load_member_edit_undo(pg)
            except Exception:
                st.session_state["_member_edit_undo"] = []
        undo_stack = st.session_state["_member_edit_undo"]

        col_pay, col_edit, col_del = st.columns(3)

        with col_pay:
            pay_months = st.number_input(
                "Renewal periods paid",
                min_value=1,
                max_value=12,
                value=1,
                step=1,
                key="pay_months",
                help="For monthly plans use 1 for a normal monthly renewal. For annual plans use 1 for one full year.",
            )
            if st.button("Mark Renewal Paid", type="primary"):
                try:
                    process_payment(
                        pg, selected["id"], selected["tier"],
                        selected["next_billing_date"], int(pay_months)
                    )
                    st.success("Renewal saved and next billing date updated.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Failed: {exc}")

        with col_edit:
            with st.expander("Edit member"):
                mid = selected["id"]
                status_opts = ["Active", "Past Due", "Inactive", "Canceled"]
                tier_opts = ["Annual", "Monthly"]
                e_fn = st.text_input("First Name", value=selected["first_name"], key=f"e_fn_{mid}")
                e_ln = st.text_input("Last Name", value=selected["last_name"], key=f"e_ln_{mid}")
                e_em = st.text_input("Email", value=selected.get("email", ""), key=f"e_em_{mid}")
                e_ph = st.text_input("Phone", value=selected.get("phone", ""), key=f"e_ph_{mid}")
                e_lk = st.text_input("Locker", value=selected.get("locker", ""), key=f"e_lk_{mid}")
                _cur_status = selected.get("status", "Active")
                e_st = st.selectbox(
                    "Status", status_opts,
                    index=status_opts.index(_cur_status) if _cur_status in status_opts else 0,
                    key=f"e_st_{mid}",
                )
                _cur_tier = selected.get("tier", "Annual")
                e_tier = st.selectbox(
                    "Tier", tier_opts,
                    index=tier_opts.index(_cur_tier) if _cur_tier in tier_opts else 0,
                    key=f"e_tier_{mid}",
                )
                _cur_due = _parse_optional_iso_date(selected.get("next_billing_date")) or today
                e_due = st.date_input(
                    "Next Billing Date (Due Date)",
                    value=_cur_due,
                    key=f"e_due_{mid}",
                )
                _cur_last_paid = _parse_optional_iso_date(selected.get("last_payment_date"))
                e_last_paid = st.date_input(
                    "Last Paid Date",
                    value=_cur_last_paid,
                    key=f"e_last_paid_{mid}",
                    help="Date of the member's most recent monthly or annual dues payment. Clear to leave blank.",
                )
                if st.button("Save Changes", key=f"save_member_{mid}"):
                    try:
                        prev_snapshot = {
                            "id": selected["id"],
                            "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "first_name": selected.get("first_name", ""),
                            "last_name": selected.get("last_name", ""),
                            "email": selected.get("email", ""),
                            "phone": selected.get("phone", ""),
                            "locker": selected.get("locker", ""),
                            "status": selected.get("status", "Active"),
                            "tier": selected.get("tier", "Annual"),
                            "next_billing_date": selected.get("next_billing_date") or "",
                            "last_payment_date": selected.get("last_payment_date") or "",
                        }
                        update_member(
                            pg,
                            selected["id"],
                            e_fn,
                            e_ln,
                            e_em,
                            e_ph,
                            e_lk,
                            e_st,
                            e_tier,
                            next_billing_date=e_due.isoformat() if e_due else None,
                            last_payment_date=e_last_paid.isoformat() if e_last_paid else None,
                        )
                        undo_stack.append(prev_snapshot)
                        if len(undo_stack) > MAX_MEMBER_EDIT_UNDO:
                            del undo_stack[:-MAX_MEMBER_EDIT_UNDO]
                        save_member_edit_undo(pg, undo_stack)
                        clear_member_edit_widget_state(mid)
                        st.success("Updated.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Failed: {exc}")

                undo_index = None
                for idx in range(len(undo_stack) - 1, -1, -1):
                    if undo_stack[idx].get("id") == mid:
                        undo_index = idx
                        break

                member_snaps = [s for s in undo_stack if s.get("id") == mid]
                restore_index = None
                if member_snaps:
                    preview_rows = []
                    for snap in reversed(member_snaps[-5:]):
                        preview_rows.append(
                            {
                                "Saved At": snap.get("saved_at", "(unknown)"),
                                "Name": f"{snap.get('last_name', '')}, {snap.get('first_name', '')}".strip(", "),
                                "Email": snap.get("email", ""),
                                "Phone": snap.get("phone", ""),
                                "Locker": snap.get("locker", ""),
                                "Status": snap.get("status", "Active"),
                                "Tier": snap.get("tier", "Annual"),
                                "Due Date": snap.get("next_billing_date", ""),
                                "Last Paid": snap.get("last_payment_date", ""),
                            }
                        )
                    st.caption("Recent undo snapshots (newest first)")
                    st.dataframe(preview_rows, width="stretch", hide_index=True)

                    snap_labels = []
                    snap_map = {}
                    for idx in range(len(undo_stack) - 1, -1, -1):
                        snap = undo_stack[idx]
                        if snap.get("id") != mid:
                            continue
                        label = (
                            f"{snap.get('saved_at', '(unknown)')} | "
                            f"{snap.get('last_name', '')}, {snap.get('first_name', '')} | "
                            f"Phone: {snap.get('phone', '') or '(blank)'} | "
                            f"Status: {snap.get('status', 'Active')}"
                        )
                        if label in snap_map:
                            label = f"{label} [#{idx}]"
                        snap_labels.append(label)
                        snap_map[label] = idx

                    picked_label = st.selectbox(
                        "Snapshot to restore",
                        snap_labels,
                        key=f"restore_pick_{mid}",
                    )
                    restore_index = snap_map[picked_label]
                    if st.button("Restore Selected Snapshot", key=f"restore_snap_{mid}"):
                        try:
                            snap = undo_stack[restore_index]
                            update_member(
                                pg,
                                snap["id"],
                                snap.get("first_name", ""),
                                snap.get("last_name", ""),
                                snap.get("email", ""),
                                snap.get("phone", ""),
                                snap.get("locker", ""),
                                snap.get("status", "Active"),
                                tier=snap.get("tier"),
                                next_billing_date=snap.get("next_billing_date") or None,
                                last_payment_date=snap.get("last_payment_date") or None,
                            )
                            undo_stack.pop(restore_index)
                            save_member_edit_undo(pg, undo_stack)
                            clear_member_edit_widget_state(mid)
                            st.success("Selected snapshot restored.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Restore failed: {exc}")

                if undo_index is not None:
                    st.caption("Undo will restore the most recent saved values for this member.")
                if st.button(
                    "Undo Last Edit",
                    key=f"undo_member_{mid}",
                    disabled=undo_index is None,
                ):
                    try:
                        snap = undo_stack[undo_index]
                        update_member(
                            pg,
                            snap["id"],
                            snap.get("first_name", ""),
                            snap.get("last_name", ""),
                            snap.get("email", ""),
                            snap.get("phone", ""),
                            snap.get("locker", ""),
                            snap.get("status", "Active"),
                            tier=snap.get("tier"),
                            next_billing_date=snap.get("next_billing_date") or None,
                            last_payment_date=snap.get("last_payment_date") or None,
                        )
                        undo_stack.pop(undo_index)
                        save_member_edit_undo(pg, undo_stack)
                        clear_member_edit_widget_state(mid)
                        st.success("Last edit undone.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Undo failed: {exc}")

        with col_del:
            st.write("")
            st.write("")
            if st.button("Remove Member", type="secondary"):
                if st.session_state.get("confirm_delete") == selected["id"]:
                    try:
                        delete_member(pg, selected["id"])
                        st.session_state.pop("confirm_delete", None)
                        st.success("Removed.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Failed: {exc}")
                else:
                    st.session_state["confirm_delete"] = selected["id"]
                    st.warning("Click Remove again to confirm.")

    if open_member_actions:
        show_selected_member_actions()

    with communications_tab:
        st.divider()
        st.subheader("Email Reminders")

        try:
            smtp = load_smtp_settings(pg)
            templates = load_email_templates(pg)
        except Exception:
            smtp = {
                "host": "",
                "port": 0,
                "security": "SSL",
                "username": "",
                "password": "",
                "from_addr": "",
            }
            templates = EMAIL_TEMPLATE_DEFAULTS

        if not smtp["host"] or not smtp["port"] or not smtp["from_addr"] or not smtp["password"]:
            st.info("Configure SMTP settings in Settings before scanning.")
        else:
            st.caption(
                "Automatic reminders run only through the external scheduler. "
                "Opening this page never sends email."
            )

            pending = get_pending_reminders(members, templates)
            deliverable_pending = [p for p in pending if parseaddr(str(p.get("email") or "").strip())[1].strip()]
            skipped_missing_email = len(pending) - len(deliverable_pending)

            if not deliverable_pending:
                st.success("No reminders due today.")
            else:
                st.write(f"**{len(deliverable_pending)} reminder(s) ready to send:**")
                if skipped_missing_email:
                    st.caption(f"Skipped {skipped_missing_email} reminder(s) with no email address.")
                for i, p in enumerate(deliverable_pending):
                    with st.expander(f"{p['subject']} → {p['email']}"):
                        subj = st.text_input("Subject", value=p["subject"], key=f"subj_{i}")
                        body = st.text_area("Body", value=p["body"], key=f"body_{i}")
                        c_send, c_skip = st.columns(2)
                        if c_send.button("Send", key=f"send_{i}"):
                            try:
                                send_email(
                                    smtp["host"],
                                    int(smtp["port"]),
                                    smtp["username"],
                                    smtp["password"],
                                    p["email"],
                                    subj,
                                    body,
                                    security=smtp["security"],
                                    from_addr=smtp["from_addr"],
                                )
                                pg.from_("members").update({"last_reminder": p["target"]}).eq(
                                    "id", p["id"]
                                ).execute()
                                st.success("Sent.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Send failed: {exc}")
                        if c_skip.button("Skip", key=f"skip_{i}"):
                            st.rerun()


# ── Page: Sales Ledger ────────────────────────────────────────────────────────

def page_sales_ledger(pg: SyncPostgrestClient):
    st.header("Daily Sales Ledger")
    st.caption(
        "Track each day's cash sales, credit sales, cash taken out, and final cash deposit in one place."
    )

    # Remove stale weekend split settings from prior versions.
    for legacy_key in ("sales_ledger_weekend_start_day_v1", "sales_ledger_weekend_end_day_v1"):
        if str(get_setting(pg, legacy_key) or "").strip():
            clear_setting(pg, legacy_key)

    pending_ledger_reset = st.session_state.pop("_sales_ledger_pending_reset", None)
    if isinstance(pending_ledger_reset, dict):
        reset_widget_state(pending_ledger_reset)

    pending_deduction_reset = st.session_state.pop("_sales_ledger_pending_deduction_reset", None)
    if isinstance(pending_deduction_reset, dict):
        reset_widget_state(pending_deduction_reset)

    pending_edit_date = st.session_state.pop("_sales_ledger_edit_date", None)
    if pending_edit_date:
        try:
            st.session_state["sales_ledger_entry_date"] = datetime.datetime.strptime(
                str(pending_edit_date), "%Y-%m-%d"
            ).date()
        except Exception:
            pass

    try:
        ledger_rows = fetch_daily_sales_ledger(pg)
    except Exception as exc:
        st.error(f"Failed to load ledger: {exc}")
        return

    deduction_rows = fetch_daily_sales_cash_deductions(pg)
    audit_rows = fetch_daily_sales_ledger_audit(pg, limit=200)
    merged_rows = merge_daily_sales_ledger_rows(ledger_rows, deduction_rows)

    row_by_date = {
        str(row.get("sale_date") or ""): row
        for row in merged_rows
        if str(row.get("sale_date") or "").strip()
    }

    ledger_month_options = []
    for row in merged_rows:
        month_start = ledger_month_start(str(row.get("sale_date") or ""))
        if month_start not in ledger_month_options:
            ledger_month_options.append(month_start)
    current_month = month_start_for()
    if current_month not in ledger_month_options:
        ledger_month_options.insert(0, current_month)

    selected_month = st.selectbox(
        "Ledger month",
        ledger_month_options,
        format_func=lambda value: month_label(value),
        key="sales_ledger_month",
    )

    selected_rows = [
        row for row in merged_rows if ledger_month_start(str(row.get("sale_date") or "")) == selected_month
    ]

    total_cash_sales = round(sum(float(row.get("cash_sales") or 0.0) for row in selected_rows), 2)
    total_credit_sales = round(sum(float(row.get("credit_sales") or 0.0) for row in selected_rows), 2)
    total_cash_taken = round(sum(float(row.get("cash_taken") or 0.0) for row in selected_rows), 2)
    total_cash_deposit = round(sum(float(row.get("cash_deposit") or 0.0) for row in selected_rows), 2)
    total_closed_register_withdrawn = round(
        sum(float(row.get("closed_register_withdrawn") or 0.0) for row in selected_rows),
        2,
    )
    expected_deposit_total = round(total_cash_sales - total_cash_taken, 2)
    deposit_variance_total = round(total_cash_deposit - expected_deposit_total, 2)

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Cash Sales", f"${total_cash_sales:,.2f}")
    m2.metric("Credit Sales", f"${total_credit_sales:,.2f}")
    m3.metric("Cash Taken", f"${total_cash_taken:,.2f}")
    m4.metric("Cash Deposited", f"${total_cash_deposit:,.2f}")
    m5.metric("Deposit Variance", f"${deposit_variance_total:,.2f}")
    m6.metric("Pulled From Closed", f"${total_closed_register_withdrawn:,.2f}")

    entry_date = st.date_input(
        "Ledger date",
        value=datetime.date.today(),
        key="sales_ledger_entry_date",
    )
    entry_date_text = entry_date.strftime("%Y-%m-%d")
    existing_row = row_by_date.get(entry_date_text, {})
    register_day_options = [str(row.get("sale_date") or "").strip() for row in merged_rows if str(row.get("sale_date") or "").strip()]
    if entry_date_text not in register_day_options:
        register_day_options.insert(0, entry_date_text)
    selected_day_deductions = [
        row
        for row in deduction_rows
        if str(row.get("source_sale_date") or row.get("sale_date") or "").strip() == entry_date_text
    ]
    entered_today_from_other_days = [
        row
        for row in deduction_rows
        if str(row.get("withdrawal_date") or "").strip() == entry_date_text
        and str(row.get("source_sale_date") or row.get("sale_date") or "").strip() != entry_date_text
    ]
    selected_day_audit = [
        row for row in audit_rows if str(row.get("sale_date") or "").strip() == entry_date_text
    ]
    selected_day_cash_taken = round(
        sum(float(row.get("amount") or 0.0) for row in selected_day_deductions),
        2,
    )
    if not selected_day_deductions:
        selected_day_cash_taken = round(float(existing_row.get("cash_taken") or 0.0), 2)
    selected_day_closed_register_withdrawn = round(
        sum(
            float(row.get("amount") or 0.0)
            for row in selected_day_deductions
            if str(row.get("withdrawal_date") or "").strip() != entry_date_text
        ),
        2,
    )
    selected_day_remaining_closed_cash = round(
        float(existing_row.get("cash_deposit") or 0.0) - selected_day_closed_register_withdrawn,
        2,
    )

    rb1, rb2, rb3 = st.columns(3)
    rb1.metric("Closed Cash", f"${float(existing_row.get('cash_deposit') or 0.0):,.2f}")
    rb2.metric("Pulled Later", f"${selected_day_closed_register_withdrawn:,.2f}")
    rb3.metric("Remaining Closed Cash", f"${selected_day_remaining_closed_cash:,.2f}")
    st.caption(
        "If you closed a day and later pull money from that same register, log it as a deduction from that older register day."
    )

    with st.form(key=f"sales_ledger_entry_form_{entry_date_text}"):
        c1, c2 = st.columns(2)
        cash_sales_key = f"sales_ledger_cash_sales_{entry_date_text}"
        if cash_sales_key not in st.session_state:
            st.session_state[cash_sales_key] = float(existing_row.get("cash_sales") or 0.0)
        cash_sales = c1.number_input(
            "Cash sales",
            min_value=0.0,
            step=1.0,
            key=cash_sales_key,
        )
        credit_sales_key = f"sales_ledger_credit_sales_{entry_date_text}"
        if credit_sales_key not in st.session_state:
            st.session_state[credit_sales_key] = float(existing_row.get("credit_sales") or 0.0)
        credit_sales = c2.number_input(
            "Credit sales",
            min_value=0.0,
            step=1.0,
            key=credit_sales_key,
        )
        c3, c4 = st.columns(2)
        c3.metric("Cash taken from log", f"${selected_day_cash_taken:,.2f}")
        c3.caption(f"{len(selected_day_deductions)} deduction(s) recorded for {entry_date_text}.")
        cash_deposit_key = f"sales_ledger_cash_deposit_{entry_date_text}"
        if cash_deposit_key not in st.session_state:
            st.session_state[cash_deposit_key] = float(existing_row.get("cash_deposit") or 0.0)
        cash_deposit = c4.number_input(
            "Cash deposited",
            min_value=0.0,
            step=1.0,
            key=cash_deposit_key,
        )
        notes_key = f"sales_ledger_notes_{entry_date_text}"
        if notes_key not in st.session_state:
            st.session_state[notes_key] = str(existing_row.get("notes") or "")
        notes = st.text_area(
            "Notes",
            height=90,
            key=notes_key,
        )
        expected_deposit = round(float(cash_sales) - float(selected_day_cash_taken), 2)
        variance_preview = round(float(cash_deposit) - expected_deposit, 2)
        st.caption(
            f"Expected deposit for {entry_date_text}: ${expected_deposit:,.2f} | Variance: ${variance_preview:,.2f}"
        )
        save_clicked = st.form_submit_button("Save Ledger Entry", type="primary")

    with st.expander(f"Cash Deduction Log: {entry_date_text}", expanded=True):
        st.caption("Add each cash pull and pick which closed register day to deduct from.")
        with st.form(key=f"sales_ledger_deduction_form_{entry_date_text}"):
            d0, d1, d2 = st.columns([1.4, 1, 2])
            deduction_source_day = d0.selectbox(
                "Deduct from register day",
                register_day_options,
                index=register_day_options.index(entry_date_text) if entry_date_text in register_day_options else 0,
                format_func=lambda value: value,
                key=f"sales_ledger_deduction_source_day_{entry_date_text}",
            )
            deduction_amount = d1.number_input(
                "Deduction amount",
                min_value=0.0,
                value=0.0,
                step=1.0,
                key=f"sales_ledger_deduction_amount_{entry_date_text}",
            )
            deduction_note = d2.text_input(
                "Reason / note",
                key=f"sales_ledger_deduction_note_{entry_date_text}",
            )
            add_deduction_clicked = st.form_submit_button("Add Deduction")

        if add_deduction_clicked:
            ok, err = add_daily_sales_cash_deduction(
                pg,
                entry_date_text,
                deduction_amount,
                deduction_source_day,
                entry_date_text,
                deduction_note,
            )
            if ok:
                if str(deduction_source_day) == entry_date_text:
                    st.success(f"Added deduction to {entry_date_text}.")
                else:
                    st.success(
                        f"Added deduction to register day {deduction_source_day} (entered on {entry_date_text})."
                    )
                queue_widget_reset(
                    {
                        f"sales_ledger_deduction_source_day_{entry_date_text}": entry_date_text,
                        f"sales_ledger_deduction_amount_{entry_date_text}": 0.0,
                        f"sales_ledger_deduction_note_{entry_date_text}": "",
                    },
                    "_sales_ledger_pending_deduction_reset",
                )
                st.rerun()
            else:
                st.error(
                    "Could not save deduction log. Make sure the updated ledger SQL has been run in Supabase. "
                    f"Details: {err}"
                )

        if selected_day_deductions:
            st.caption(f"Total deducted for the day: ${selected_day_cash_taken:,.2f}")
            deduction_table_rows = []
            for row in selected_day_deductions:
                deduction_table_rows.append(
                    {
                        "Added": _format_datetime_12h(str(row.get("created_at") or "")),
                        "Entered On": str(row.get("withdrawal_date") or ""),
                        "Amount": round(float(row.get("amount") or 0.0), 2),
                        "Note": str(row.get("note") or ""),
                    }
                )
            st.dataframe(deduction_table_rows, width="stretch", hide_index=True)

            deduction_edit_options = {
                f"${float(row.get('amount') or 0.0):,.2f} | entered {str(row.get('withdrawal_date') or '')} | {str(row.get('note') or '(no note)')}": row
                for row in selected_day_deductions
            }
            edit_pick = st.selectbox(
                "Edit withdrawal entry",
                list(deduction_edit_options.keys()),
                key=f"sales_ledger_edit_pick_{entry_date_text}",
            )
            edit_row = deduction_edit_options[edit_pick]
            with st.form(key=f"sales_ledger_edit_deduction_form_{entry_date_text}_{edit_row.get('id')}"):
                e1, e2, e3 = st.columns([1.3, 1, 2])
                edit_source_day = e1.selectbox(
                    "Register day",
                    register_day_options,
                    index=(
                        register_day_options.index(
                            str(edit_row.get("source_sale_date") or edit_row.get("sale_date") or entry_date_text)
                        )
                        if str(edit_row.get("source_sale_date") or edit_row.get("sale_date") or entry_date_text) in register_day_options
                        else 0
                    ),
                    key=f"sales_ledger_edit_deduction_source_{edit_row.get('id')}",
                )
                edit_amount = e2.number_input(
                    "Amount",
                    min_value=0.0,
                    value=float(edit_row.get("amount") or 0.0),
                    step=1.0,
                    key=f"sales_ledger_edit_deduction_amount_{edit_row.get('id')}",
                )
                edit_note = e3.text_input(
                    "Note",
                    value=str(edit_row.get("note") or ""),
                    key=f"sales_ledger_edit_deduction_note_{edit_row.get('id')}",
                )
                edit_withdrawal_date = st.date_input(
                    "Entered on",
                    value=datetime.datetime.strptime(
                        str(edit_row.get("withdrawal_date") or entry_date_text), "%Y-%m-%d"
                    ).date(),
                    key=f"sales_ledger_edit_deduction_withdrawal_{edit_row.get('id')}",
                )
                save_deduction_edit = st.form_submit_button("Save Withdrawal Edit")

            if save_deduction_edit:
                ok, err = update_daily_sales_cash_deduction(
                    pg,
                    edit_row.get("id"),
                    edit_source_day,
                    edit_withdrawal_date.strftime("%Y-%m-%d"),
                    edit_amount,
                    edit_note,
                )
                if ok:
                    st.success("Withdrawal updated.")
                    st.rerun()
                else:
                    st.error(f"Failed to update withdrawal: {err}")

            st.caption("Delete a deduction if it was entered incorrectly, then re-add the correct amount.")
            for row in selected_day_deductions:
                delete_col, detail_col = st.columns([1, 4])
                delete_label = f"Delete ${float(row.get('amount') or 0.0):,.2f}"
                if delete_col.button(delete_label, key=f"sales_ledger_delete_deduction_{row.get('id')}"):
                    ok, err = delete_daily_sales_cash_deduction(pg, row.get("id"))
                    if ok:
                        st.success("Deduction deleted.")
                        st.rerun()
                    else:
                        st.error(f"Failed to delete deduction: {err}")
                detail_col.caption(
                    f"{_format_datetime_12h(str(row.get('created_at') or ''))} | entered {str(row.get('withdrawal_date') or '')} | {str(row.get('note') or '(no note)')}"
                )
        else:
            st.info("No deductions logged for this day yet.")

        if entered_today_from_other_days:
            st.caption("Withdrawals entered today from earlier closed register days")
            borrowed_rows = []
            for row in entered_today_from_other_days:
                borrowed_rows.append(
                    {
                        "From Register Day": str(row.get("source_sale_date") or row.get("sale_date") or ""),
                        "Amount": round(float(row.get("amount") or 0.0), 2),
                        "Note": str(row.get("note") or ""),
                        "Added": _format_datetime_12h(str(row.get("created_at") or "")),
                    }
                )
            st.dataframe(borrowed_rows, width="stretch", hide_index=True)

    action_col, info_col = st.columns([1, 2])
    delete_clicked = action_col.button(
        "Delete Selected Day",
        key=f"sales_ledger_delete_{entry_date_text}",
        disabled=entry_date_text not in row_by_date,
    )
    if entry_date_text in row_by_date:
        info_col.caption(f"Editing existing entry for {entry_date_text}.")
    else:
        info_col.caption(f"No saved entry yet for {entry_date_text}.")

    if save_clicked:
        ok, err = save_daily_sales_ledger_entry(
            pg,
            entry_date_text,
            cash_sales,
            credit_sales,
            selected_day_cash_taken,
            cash_deposit,
            notes,
        )
        if ok:
            queue_widget_reset(
                {
                    f"sales_ledger_cash_sales_{entry_date_text}": 0.0,
                    f"sales_ledger_credit_sales_{entry_date_text}": 0.0,
                    f"sales_ledger_cash_deposit_{entry_date_text}": 0.0,
                    f"sales_ledger_notes_{entry_date_text}": "",
                },
                "_sales_ledger_pending_reset",
            )
            st.success(f"Saved ledger entry for {entry_date_text}.")
            st.rerun()
        else:
            st.error(
                "Could not save ledger data. If this is the first time using this page, run "
                "supabase/create_daily_sales_ledger_table.sql in the Supabase SQL editor. "
                f"Details: {err}"
            )

    if delete_clicked:
        ok, err = delete_daily_sales_ledger_entry(pg, entry_date_text)
        if ok:
            st.success(f"Deleted ledger entry for {entry_date_text}.")
            st.rerun()
        else:
            st.error(f"Failed to delete ledger entry: {err}")

    st.divider()
    st.subheader(f"{month_label(selected_month)} Entries")

    display_rows = [build_daily_ledger_display_row(row) for row in selected_rows]
    if display_rows:
        edit_day_options = [row["Date"] for row in sorted(display_rows, key=lambda value: value["Date"], reverse=True)]
        pick_col, button_col = st.columns([2, 1])
        selected_edit_day = pick_col.selectbox(
            "Saved day",
            edit_day_options,
            key=f"sales_ledger_saved_day_pick_{selected_month}",
        )
        if button_col.button("Edit Selected Day", key=f"sales_ledger_edit_day_btn_{selected_month}"):
            st.session_state["_sales_ledger_edit_date"] = selected_edit_day
            st.rerun()

        st.dataframe(display_rows, width="stretch", hide_index=True)

        export_buffer = io.StringIO()
        writer = csv.DictWriter(
            export_buffer,
            fieldnames=[
                "Date",
                "Cash Sales",
                "Credit Sales",
                "Total Sales",
                "Cash Taken",
                "Deduction Count",
                "Expected Deposit",
                "Cash Deposited",
                "Closed Register Withdrawn",
                "Remaining Closed Cash",
                "Deposit Variance",
                "Notes",
                "Updated",
            ],
        )
        writer.writeheader()
        for row in sorted(display_rows, key=lambda value: value["Date"], reverse=True):
            writer.writerow(row)

        st.download_button(
            "Download Ledger CSV",
            data=export_buffer.getvalue(),
            file_name=f"daily_sales_ledger_{selected_month}_{datetime.date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            width="stretch",
        )

        print_totals = {
            "cash_sales": total_cash_sales,
            "credit_sales": total_credit_sales,
            "total_sales": total_cash_sales + total_credit_sales,
            "cash_taken": total_cash_taken,
            "cash_deposited": total_cash_deposit,
            "deposit_variance": deposit_variance_total,
        }
        print_html = build_monthly_ledger_print_html(
            month_label(selected_month),
            display_rows,
            print_totals,
        )

        st.download_button(
            "Download Printable HTML",
            data=print_html,
            file_name=f"daily_sales_ledger_print_{selected_month}_{datetime.date.today().strftime('%Y%m%d')}.html",
            mime="text/html",
            width="stretch",
        )
        if st.button("Open Print Preview", key=f"ledger_print_preview_{selected_month}"):
            components.html(print_html, height=900, scrolling=True)
    else:
        st.info("No ledger entries saved for this month yet.")

    st.divider()
    st.subheader(f"Audit Trail: {entry_date_text}")
    cross_day_audit = [
        row for row in audit_rows if format_daily_sales_audit_summary(row).find(f"entered {entry_date_text}") >= 0
    ]
    shown_audit = selected_day_audit
    if cross_day_audit:
        shown_audit = selected_day_audit + [
            row for row in cross_day_audit if row.get("id") not in {r.get("id") for r in selected_day_audit}
        ]

    if shown_audit:
        audit_display_rows = []
        for row in shown_audit:
            audit_display_rows.append(
                {
                    "When": _format_datetime_12h(str(row.get("created_at") or "")),
                    "Action": str(row.get("action") or ""),
                    "Type": str(row.get("entity_type") or ""),
                    "Summary": format_daily_sales_audit_summary(row),
                }
            )
        st.dataframe(audit_display_rows, width="stretch", hide_index=True)
    else:
        st.info("No audit history for this day yet.")


# ── Page: POS ──────────────────────────────────────────────────────────────────

def page_pos(pg: SyncPostgrestClient):
    st.header("Cigar POS")

    pending_pos_reset = st.session_state.pop("pending_pos_widget_reset", None)
    if isinstance(pending_pos_reset, dict):
        reset_widget_state(pending_pos_reset)

    auto_ran, auto_msg = maybe_auto_sync_cigarpos(pg)
    if auto_ran:
        st.info(auto_msg)

    try:
        inventory = load_pos_inventory(pg)
    except Exception:
        inventory = []
    try:
        promotions = load_pos_promotions(pg)
    except Exception:
        promotions = []
    try:
        sales = load_pos_sales(pg)
    except Exception:
        sales = []
    try:
        customer_groups = load_pos_customer_groups(pg)
    except Exception:
        customer_groups = []
    try:
        loyalty_settings = load_pos_loyalty_settings(pg)
    except Exception:
        loyalty_settings = {
            "enabled": True,
            "earn_points_per_dollar": 1.0,
            "redeem_dollars_per_point": 0.01,
        }
    try:
        loyalty_points = load_pos_loyalty_points(pg)
    except Exception:
        loyalty_points = {}
    try:
        loyalty_customers = load_pos_loyalty_customers(pg)
    except Exception:
        loyalty_customers = []
    try:
        members = fetch_members(pg)
    except Exception:
        members = []

    loyalty_customers, loyalty_points, linked_count = reconcile_loyalty_contacts_with_members(
        loyalty_customers,
        members,
        loyalty_points,
    )
    if linked_count:
        save_pos_loyalty_customers(pg, loyalty_customers)
        save_pos_loyalty_points(pg, loyalty_points)

    sales, backfilled_count = backfill_pos_sales_member_ids(sales, loyalty_customers)
    if backfilled_count:
        save_pos_sales(pg, sales)

    cart = st.session_state.setdefault("pos_cart", [])

    last_sync = get_setting(pg, POS_LAST_SYNC_KEY)
    last_error = get_setting(pg, POS_LAST_SYNC_ERROR_KEY)
    sync_cfg = load_cigarpos_settings(pg)
    scan_channel = _sanitize_scan_channel(get_setting(pg, POS_SCAN_CHANNEL_KEY) or "main")

    with st.expander("Wireless UPC Scanner", expanded=True):
        st.caption("Use a phone on the Scanner page to push UPC/SKU scans into this POS cart.")
        c_sc1, c_sc2 = st.columns([2, 1])
        ch_value = c_sc1.text_input("Scanner Channel", value=scan_channel, key="pos_scan_channel_input")
        if c_sc2.button("Save Channel"):
            save_setting(pg, POS_SCAN_CHANNEL_KEY, _sanitize_scan_channel(ch_value))
            st.success("Scanner channel saved.")
            st.rerun()

        active_channel = _sanitize_scan_channel(ch_value)
        pending_count = len(load_scan_queue(pg, active_channel))
        st.caption(f"Active channel: {active_channel} | Pending scans: {pending_count}")

        ar1, ar2 = st.columns([2, 1])
        auto_scan = ar1.checkbox(
            "Live import scans (auto)",
            value=st.session_state.get("pos_auto_scan_enabled", False),
            key="pos_auto_scan_enabled",
            help="When enabled, the POS page refreshes at the selected interval to import scans. Leave off while editing to avoid interrupting entry.",
        )
        auto_scan_sec = ar2.number_input(
            "Refresh (sec)",
            min_value=2,
            max_value=60,
            value=int(st.session_state.get("pos_auto_scan_sec", 5)),
            step=1,
            key="pos_auto_scan_sec",
        )
        if auto_scan:
            trigger_optional_autorefresh(int(auto_scan_sec) * 1000, key="pos_auto_scan_refresh")

        if auto_scan:
            added_auto, misses_auto = import_scans_to_cart(pg, active_channel, inventory, cart, limit=120)
            if added_auto:
                st.info(f"Auto-imported {added_auto} scan(s).")
            if misses_auto:
                st.warning(f"{len(misses_auto)} auto-import scan(s) had no inventory match.")

        if st.button("Import Pending Scans", key="pos_import_pending_scans"):
            added, misses = import_scans_to_cart(pg, active_channel, inventory, cart, limit=120)
            if not added and not misses:
                st.info("No pending scans.")
            else:
                if added:
                    st.success(f"Added {added} scanned item(s) to cart.")
                if misses:
                    sample = ", ".join(misses[:6])
                    st.warning(f"{len(misses)} scan(s) did not match inventory: {sample}")
                st.rerun()

    s1, s2, s3 = st.columns([2, 2, 1])
    s1.metric("Last Remote Sync", _format_datetime_12h(last_sync) or "Never")
    s2.metric("Auto Sync", "On" if sync_cfg.get("auto_sync") else "Off")
    if s3.button("Sync Now", key="pos_sync_now"):
        try:
            count, when = run_cigarpos_inventory_sync(pg, merge_mode=True)
            st.success(f"Synced {count} inventory item(s) from CigarPOS at {_format_datetime_12h(when)}.")
            st.rerun()
        except Exception as exc:
            save_setting(pg, POS_LAST_SYNC_ERROR_KEY, str(exc))
            st.error(f"Sync failed: {exc}")
    if last_error:
        st.warning(f"Last sync error: {last_error}")

    inventory_by_sku = {str(i.get("sku", "")).strip().lower(): i for i in inventory if i.get("sku")}

    with st.expander("Inventory", expanded=True):
        st.caption(
            "Upload CSV columns like: sku/stock code, name/item name, category, "
            "price/retail/selling price, stock/qty on hand, cost, taxable."
        )
        upload = st.file_uploader("Inventory CSV", type=["csv"], key="pos_inventory_csv")
        merge_mode = st.checkbox("Merge by SKU (unchecked = replace all)", value=True, key="pos_merge_inventory")
        if st.button("Import Inventory CSV") and upload is not None:
            try:
                parsed, skipped = parse_inventory_csv(upload.getvalue().decode("utf-8"))
                if merge_mode:
                    merged = {str(i.get("sku", "")).strip().lower(): i for i in inventory if i.get("sku")}
                    for row in parsed:
                        merged[str(row.get("sku", "")).strip().lower()] = row
                    inventory = list(merged.values())
                else:
                    inventory = parsed
                save_pos_inventory(pg, inventory)
                st.success(f"Imported {len(parsed)} item(s). Skipped {skipped} row(s).")
                st.rerun()
            except Exception as exc:
                st.error(f"Import failed: {exc}")

        c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
        sku = c1.text_input("SKU", key="pos_sku")
        name = c2.text_input("Name", key="pos_name")
        category = c3.text_input("Category", key="pos_category")
        barcode = c4.text_input("Barcode / UPC", key="pos_barcode")
        price = c5.number_input("Price", min_value=0.0, value=0.0, step=0.01, key="pos_price")
        stock = c6.number_input("Stock", min_value=0, value=0, step=1, key="pos_stock")
        cost = c7.number_input("Cost", min_value=0.0, value=0.0, step=0.01, key="pos_cost")
        taxable = st.checkbox("Taxable", value=False, key="pos_taxable")
        a1, a2 = st.columns(2)
        if a1.button("Add / Update Item"):
            if not sku.strip() or not name.strip():
                st.warning("SKU and Name are required.")
            else:
                inventory_by_sku[sku.strip().lower()] = {
                    "sku": sku.strip(),
                    "name": name.strip(),
                    "category": category.strip(),
                    "barcode": barcode.strip(),
                    "price": round(float(price), 2),
                    "cost": round(float(cost), 2),
                    "stock": int(stock),
                    "taxable": bool(taxable),
                }
                save_pos_inventory(pg, list(inventory_by_sku.values()))
                st.success("Item saved.")
                queue_widget_reset(
                    {
                        "pos_sku": "",
                        "pos_name": "",
                        "pos_category": "",
                        "pos_barcode": "",
                        "pos_price": 0.0,
                        "pos_stock": 0,
                        "pos_cost": 0.0,
                        "pos_taxable": False,
                    },
                    "pending_pos_widget_reset",
                )
                st.rerun()
        if a2.button("Clear Inventory"):
            save_pos_inventory(pg, [])
            st.session_state["pos_cart"] = []
            st.success("Inventory cleared.")
            st.rerun()

        if inventory:
            inv_rows = []
            for item in inventory:
                inv_rows.append(
                    {
                        "SKU": item.get("sku", ""),
                        "Barcode": item.get("barcode", ""),
                        "Name": item.get("name", ""),
                        "Category": item.get("category", ""),
                        "Price": float(item.get("price", 0.0)),
                        "Stock": int(item.get("stock", 0)),
                    }
                )
            st.dataframe(inv_rows, width="stretch", hide_index=True)
            total_stock_value = sum(float(i.get("price", 0.0)) * int(i.get("stock", 0)) for i in inventory)
            st.caption(f"Inventory items: {len(inventory)} | Estimated retail value: ${total_stock_value:,.2f}")
        else:
            st.info("No inventory loaded yet.")

    with st.expander("Promotions & Discounts", expanded=True):
        p1, p2, p3, p4, p5 = st.columns(5)
        promo_name = p1.text_input("Promo name", key="promo_name")
        promo_kind = p2.selectbox("Type", ["Percent", "Fixed"], key="promo_kind")
        promo_value = p3.number_input("Value", min_value=0.0, value=0.0, step=0.5, key="promo_value")
        promo_apply_to = p4.selectbox(
            "Applies to",
            ["All", "Members only", "Non-members only", "Tier", "SKU", "Category", "Customer Group"],
            key="promo_apply_to",
        )
        group_name_to_id = {
            str(g.get("name", "")).strip(): str(g.get("id", "")).strip()
            for g in customer_groups
            if g.get("name") and g.get("id")
        }
        if promo_apply_to == "Customer Group" and group_name_to_id:
            chosen_group_name = p5.selectbox("Target Group", list(group_name_to_id.keys()), key="promo_target_group")
            promo_target = group_name_to_id[chosen_group_name]
        else:
            promo_target = p5.text_input("Target (Tier/SKU/Category)", key="promo_target")
        active = st.checkbox("Active", value=True, key="promo_active")
        if st.button("Add Promotion"):
            if not promo_name.strip() or promo_value <= 0:
                st.warning("Promo name and value are required.")
            else:
                promotions.append(
                    {
                        "id": datetime.datetime.now().strftime("%Y%m%d%H%M%S%f"),
                        "name": promo_name.strip(),
                        "kind": promo_kind,
                        "value": float(promo_value),
                        "apply_to": promo_apply_to,
                        "target": promo_target.strip(),
                        "active": bool(active),
                    }
                )
                save_pos_promotions(pg, promotions)
                st.success("Promotion added.")
                queue_widget_reset(
                    {
                        "promo_name": "",
                        "promo_value": 0.0,
                        "promo_target": "",
                        "promo_active": True,
                    },
                    "pending_pos_widget_reset",
                )
                st.rerun()

        if promotions:
            promo_rows = []
            group_id_to_name = {str(g.get("id", "")): str(g.get("name", "")) for g in customer_groups}
            for p in promotions:
                target_text = p.get("target", "")
                if p.get("apply_to") == "Customer Group":
                    target_text = group_id_to_name.get(str(target_text), target_text)
                promo_rows.append(
                    {
                        "Name": p.get("name", ""),
                        "Type": p.get("kind", "Percent"),
                        "Value": p.get("value", 0),
                        "Applies To": p.get("apply_to", "All"),
                        "Target": target_text,
                        "Active": bool(p.get("active", True)),
                    }
                )
            st.dataframe(promo_rows, width="stretch", hide_index=True)
            delete_opts = {f"{p.get('name', 'Promo')} ({p.get('id', '')})": p.get("id") for p in promotions}
            d1, d2 = st.columns(2)
            del_label = d1.selectbox("Select promotion", list(delete_opts.keys()), key="promo_delete_pick")
            if d2.button("Delete Promotion"):
                del_id = delete_opts[del_label]
                promotions = [p for p in promotions if p.get("id") != del_id]
                save_pos_promotions(pg, promotions)
                st.success("Promotion deleted.")
                st.rerun()
        else:
            st.info("No promotions configured.")

    with st.expander("Loyalty & Customer Groups", expanded=True):
        t_loy, t_grp = st.tabs(["Loyalty Program", "Customer Groups"])

        with t_loy:
            loy_enabled = st.checkbox(
                "Enable loyalty points",
                value=bool(loyalty_settings.get("enabled", True)),
                key="loy_enabled",
            )
            loy_earn = st.number_input(
                "Points earned per $1",
                min_value=0.0,
                value=float(loyalty_settings.get("earn_points_per_dollar", 1.0)),
                step=0.1,
                key="loy_earn",
            )
            loy_redeem = st.number_input(
                "Dollar value per 1 point",
                min_value=0.0,
                value=float(loyalty_settings.get("redeem_dollars_per_point", 0.01)),
                step=0.001,
                format="%.3f",
                key="loy_redeem",
            )
            if st.button("Save Loyalty Settings", key="save_loy"):
                save_pos_loyalty_settings(
                    pg,
                    {
                        "enabled": bool(loy_enabled),
                        "earn_points_per_dollar": float(loy_earn),
                        "redeem_dollars_per_point": float(loy_redeem),
                    },
                )
                st.success("Loyalty settings saved.")
                st.rerun()

            st.divider()
            st.caption("Import and manage loyalty-only customers (name/phone). They can be converted to members later.")
            last_sales_sync = get_setting(pg, CIGARPOS_SALES_LAST_SYNC_KEY)
            if last_sales_sync:
                st.caption(f"Last member sales sync: {_format_datetime_12h(last_sales_sync)}")
            if st.button("Sync CigarPOS Member Purchase History", key="sync_cigarpos_member_sales"):
                try:
                    result = sync_cigarpos_member_sales(pg)
                    st.success(
                        "Sales sync complete: "
                        f"endpoint {result['endpoint']}, "
                        f"remote rows {result['remote_rows']}, "
                        f"member matches {result['matched_member_rows']}, "
                        f"imported {result['imported']}, updated {result['updated']}."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Sales sync failed: {exc}")

            with st.expander("Debug: Raw CigarPOS Sale Fields", expanded=False):
                st.caption(
                    "Fetches the first few sales rows from CigarPOS and shows every field returned. "
                    "Use this to diagnose why phone / customer matching is not working."
                )
                if st.button("Inspect CigarPOS Sales Fields", key="debug_cigarpos_sales"):
                    try:
                        cfg_s = load_cigarpos_settings(pg)
                        raw_rows, ep = fetch_cigarpos_sales_rows(
                            cfg_s["base_url"], cfg_s["username"], cfg_s["password"]
                        )
                        st.caption(f"Endpoint used: {ep} — {len(raw_rows)} total row(s) returned")
                        for i, row in enumerate(raw_rows[:5]):
                            st.write(f"**Sale row {i + 1}:**")
                            field_rows = [{"Field": k, "Value": str(v)[:200]} for k, v in sorted(row.items())]
                            st.dataframe(field_rows, width="stretch", hide_index=True)
                            # show nested customer dict if present
                            if isinstance(row.get("customer"), dict):
                                st.write("↳ customer sub-object:")
                                cust_rows = [{"Field": k, "Value": str(v)[:200]} for k, v in sorted(row["customer"].items())]
                                st.dataframe(cust_rows, width="stretch", hide_index=True)
                        if not raw_rows:
                            st.info("No sale rows returned from CigarPOS.")
                    except Exception as exc:
                        st.error(f"Debug fetch failed: {exc}")

            if st.button("Import Loyalty Customers From CigarPOS", key="import_loyalty_cigarpos"):
                try:
                    imported = fetch_cigarpos_loyalty_customers(
                        sync_cfg.get("base_url", ""),
                        sync_cfg.get("username", ""),
                        sync_cfg.get("password", ""),
                    )
                    loyalty_customers, added_count, _, imported_points = merge_loyalty_contacts(loyalty_customers, imported)
                    for pkey, pval in (imported_points or {}).items():
                        loyalty_points[str(pkey)] = max(
                            int(loyalty_points.get(str(pkey), 0)),
                            int(pval),
                        )
                    loyalty_customers, loyalty_points, _ = reconcile_loyalty_contacts_with_members(
                        loyalty_customers,
                        members,
                        loyalty_points,
                    )
                    save_pos_loyalty_customers(pg, loyalty_customers)
                    save_pos_loyalty_points(pg, loyalty_points)
                    st.success(f"Imported {len(imported)} loyalty customer row(s). Added {added_count} new contact(s).")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Loyalty import failed: {exc}")

            lc1, lc2, lc3, lc4, lc5 = st.columns(5)
            new_loy_first = lc1.text_input("First Name", key="new_loy_first")
            new_loy_last = lc2.text_input("Last Name", key="new_loy_last")
            new_loy_phone = lc3.text_input("Phone", key="new_loy_phone")
            new_loy_email = lc4.text_input("Email", key="new_loy_email")
            if lc5.button("Add Loyalty Contact", key="add_loy_contact"):
                if not new_loy_first.strip() and not new_loy_phone.strip():
                    st.warning("Enter at least first name or phone.")
                else:
                    now_id = "lc_" + datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")
                    incoming = [
                        {
                            "id": now_id,
                            "first_name": new_loy_first.strip(),
                            "last_name": new_loy_last.strip(),
                            "phone": new_loy_phone.strip(),
                            "email": new_loy_email.strip(),
                            "member_id": None,
                            "external_id": "",
                            "source": "manual",
                        }
                    ]
                    loyalty_customers, added_count, _, _ = merge_loyalty_contacts(loyalty_customers, incoming)
                    save_pos_loyalty_customers(pg, loyalty_customers)
                    if added_count:
                        st.success("Loyalty contact added.")
                    else:
                        st.info("Existing loyalty contact matched; details were merged.")
                    queue_widget_reset(
                        {
                            "new_loy_first": "",
                            "new_loy_last": "",
                            "new_loy_phone": "",
                            "new_loy_email": "",
                        },
                        "pending_pos_widget_reset",
                    )
                    st.rerun()

            if loyalty_customers:
                member_name_by_id = {
                    str(m.get("id")): f"{m.get('first_name', '')} {m.get('last_name', '')}".strip()
                    for m in members
                }
                show_only_matched = st.checkbox(
                    "Show only loyalty customers matching member phone numbers",
                    value=True,
                    key="loyalty_members_only_view",
                )
                display_customers = loyalty_customers
                if show_only_matched:
                    display_customers = [c for c in loyalty_customers if str(c.get("member_id") or "").strip()]

                if not display_customers:
                    st.info("No loyalty customers currently match member phone numbers.")
                else:
                    loyalty_rows = []
                    indexed_customers = list(enumerate(display_customers))
                    base_url = _normalize_base_url(sync_cfg.get("base_url", ""))
                    customer_page_url = f"{base_url}/admin/?nocache=1777407513#!customers" if base_url else ""
                    for _, c in indexed_customers:
                        cid = str(c.get("id"))
                        linked_mid = c.get("member_id")
                        linked_mid_txt = str(linked_mid) if linked_mid is not None else ""
                        loyalty_rows.append(
                            {
                                "Name": f"{c.get('first_name', '')} {c.get('last_name', '')}".strip(),
                                "Phone": c.get("phone", ""),
                                "Email": c.get("email", ""),
                                "Linked Member": member_name_by_id.get(linked_mid_txt, ""),
                                "Points": int(loyalty_points.get(linked_mid_txt or cid, 0)),
                                "Source": c.get("source", "manual"),
                                "CigarPOS": customer_page_url,
                            }
                        )
                    if customer_page_url:
                        st.dataframe(
                            loyalty_rows,
                            width="stretch",
                            hide_index=True,
                            column_config={
                                "CigarPOS": st.column_config.LinkColumn(
                                    "CigarPOS",
                                    display_text="Open",
                                )
                            },
                        )
                    else:
                        st.dataframe(loyalty_rows, width="stretch", hide_index=True)

                    pick_map = {
                        _loyalty_contact_label(c): orig_idx
                        for orig_idx, c in indexed_customers
                    }
                    chosen_label = st.selectbox("Edit Loyalty Contact", list(pick_map.keys()), key="edit_loy_pick")
                    chosen_idx = pick_map[chosen_label]
                    chosen = loyalty_customers[chosen_idx]
                    e1, e2, e3, e4 = st.columns(4)
                    edit_first = e1.text_input("First", value=chosen.get("first_name", ""), key="edit_loy_first")
                    edit_last = e2.text_input("Last", value=chosen.get("last_name", ""), key="edit_loy_last")
                    edit_phone = e3.text_input("Phone", value=chosen.get("phone", ""), key="edit_loy_phone")
                    edit_email = e4.text_input("Email", value=chosen.get("email", ""), key="edit_loy_email")
                    eb1, eb2 = st.columns(2)
                    if eb1.button("Save Loyalty Contact", key="save_loy_contact"):
                        chosen["first_name"] = edit_first.strip()
                        chosen["last_name"] = edit_last.strip()
                        chosen["phone"] = edit_phone.strip()
                        chosen["email"] = edit_email.strip()
                        loyalty_customers[chosen_idx] = chosen
                        save_pos_loyalty_customers(pg, loyalty_customers)
                        st.success("Loyalty contact saved.")
                        st.rerun()
                    if eb2.button("Delete Loyalty Contact", key="delete_loy_contact"):
                        old_id = str(chosen.get("id"))
                        linked_mid = chosen.get("member_id")
                        linked_key = str(linked_mid) if linked_mid is not None else ""
                        if old_id in loyalty_points and linked_key and linked_key in loyalty_points:
                            loyalty_points[linked_key] = int(loyalty_points.get(linked_key, 0)) + int(loyalty_points.get(old_id, 0))
                        loyalty_points.pop(old_id, None)
                        loyalty_customers.pop(chosen_idx)
                        save_pos_loyalty_customers(pg, loyalty_customers)
                        save_pos_loyalty_points(pg, loyalty_points)
                        st.success("Loyalty contact deleted.")
                        st.rerun()

                    if chosen.get("member_id") in {None, ""}:
                        st.caption("Convert this loyalty contact into a full member and keep loyalty points.")
                        cv1, cv2, cv3 = st.columns(3)
                        convert_tier = cv1.selectbox("Tier", ["Monthly", "Annual"], key="convert_loy_tier")
                        convert_locker = cv2.text_input("Locker", value="", key="convert_loy_locker")
                        convert_months = cv3.number_input("Pay Months", min_value=1, max_value=12, value=1, step=1, key="convert_loy_months")
                        if st.button("Convert To Member", key="convert_loy_member"):
                            try:
                                new_member_id = create_member_from_loyalty_contact(
                                    pg,
                                    chosen,
                                    convert_tier,
                                    convert_locker,
                                    int(convert_months),
                                )
                                old_key = str(chosen.get("id"))
                                new_key = str(new_member_id)
                                moved_points = int(loyalty_points.get(old_key, 0))
                                if moved_points:
                                    loyalty_points[new_key] = int(loyalty_points.get(new_key, 0)) + moved_points
                                    loyalty_points.pop(old_key, None)
                                chosen["member_id"] = new_key
                                loyalty_customers[chosen_idx] = chosen
                                save_pos_loyalty_customers(pg, loyalty_customers)
                                save_pos_loyalty_points(pg, loyalty_points)
                                st.session_state["nav_page_next"] = "Members"
                                st.success("Loyalty contact converted to member and points carried over.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Conversion failed: {exc}")
                    else:
                        st.success("This loyalty contact is already linked to a member.")
            else:
                st.info("No loyalty contacts yet.")

        with t_grp:
            member_label_to_id = {
                f"{m.get('last_name', '')}, {m.get('first_name', '')} (ID {m.get('id')})": str(m.get("id"))
                for m in members
            }
            group_name = st.text_input("New Group Name", key="new_group_name")
            group_member_labels = st.multiselect(
                "Group Members",
                list(member_label_to_id.keys()),
                key="new_group_members",
            )
            if st.button("Create Group", key="create_group"):
                if not group_name.strip():
                    st.warning("Group name is required.")
                else:
                    customer_groups.append(
                        {
                            "id": datetime.datetime.now().strftime("%Y%m%d%H%M%S%f"),
                            "name": group_name.strip(),
                            "member_ids": [member_label_to_id[x] for x in group_member_labels],
                        }
                    )
                    save_pos_customer_groups(pg, customer_groups)
                    st.success("Group created.")
                    queue_widget_reset(
                        {
                            "new_group_name": "",
                            "new_group_members": [],
                        },
                        "pending_pos_widget_reset",
                    )
                    st.rerun()

            if customer_groups:
                group_opts = {
                    f"{g.get('name', 'Group')} ({len(g.get('member_ids', []))} members)": idx
                    for idx, g in enumerate(customer_groups)
                }
                g_pick = st.selectbox("Edit Group", list(group_opts.keys()), key="edit_group_pick")
                g_idx = group_opts[g_pick]
                g_data = customer_groups[g_idx]
                current_member_ids = {str(x) for x in (g_data.get("member_ids") or [])}
                preselected = [
                    label for label, mid in member_label_to_id.items() if str(mid) in current_member_ids
                ]
                g_new_name = st.text_input("Group Name", value=g_data.get("name", ""), key="edit_group_name")
                g_new_members = st.multiselect(
                    "Members",
                    list(member_label_to_id.keys()),
                    default=preselected,
                    key="edit_group_members",
                )
                eg1, eg2 = st.columns(2)
                if eg1.button("Save Group", key="save_group"):
                    customer_groups[g_idx] = {
                        "id": g_data.get("id"),
                        "name": g_new_name.strip() or g_data.get("name", "Group"),
                        "member_ids": [member_label_to_id[x] for x in g_new_members],
                    }
                    save_pos_customer_groups(pg, customer_groups)
                    st.success("Group updated.")
                    st.rerun()
                if eg2.button("Delete Group", key="delete_group"):
                    customer_groups.pop(g_idx)
                    save_pos_customer_groups(pg, customer_groups)
                    st.success("Group deleted.")
                    st.rerun()
            else:
                st.info("No customer groups yet.")

    st.subheader("Checkout")
    if not inventory:
        st.info("Load inventory first to start checkout.")
    else:
        customer_type = st.radio("Customer type", ["Guest", "Loyalty", "Member"], horizontal=True, key="pos_customer_type")
        selected_member = None
        selected_loyalty = None
        if customer_type == "Loyalty" and loyalty_customers:
            loyalty_opts = {_loyalty_contact_label(c): c for c in loyalty_customers}
            loyalty_label = st.selectbox("Loyalty Customer", list(loyalty_opts.keys()), key="pos_loyalty_pick")
            selected_loyalty = loyalty_opts[loyalty_label]
        if customer_type == "Member" and members:
            member_opts = {
                f"{m['last_name']}, {m['first_name']} (ID {m['id']})": m for m in members
            }
            member_label = st.selectbox("Member", list(member_opts.keys()), key="pos_member_pick")
            selected_member = member_opts[member_label]
        member_by_id = {str(m.get("id")): m for m in members}

        with st.expander("Register Controls", expanded=True):
            rc1, rc2, rc3 = st.columns([3, 1, 1])
            quick_code = rc1.text_input("Add by SKU / UPC", key="pos_quick_code")
            quick_qty = rc2.number_input("Qty", min_value=1, max_value=50, value=1, step=1, key="pos_quick_qty")
            if rc3.button("Add Code", key="pos_quick_add"):
                item = find_inventory_item_by_code(inventory, quick_code)
                if not item:
                    st.warning("No inventory item matched that code.")
                elif int(item.get("stock", 0)) < int(quick_qty):
                    st.warning("Not enough stock for that quantity.")
                else:
                    matched_sku = item.get("sku", "")
                    found = None
                    for line in cart:
                        if line.get("sku") == matched_sku:
                            found = line
                            break
                    if found:
                        found["qty"] = int(found.get("qty", 0)) + int(quick_qty)
                    else:
                        cart.append(
                            {
                                "sku": matched_sku,
                                "name": item.get("name", ""),
                                "category": item.get("category", ""),
                                "price": float(item.get("price", 0.0)),
                                "cost": float(item.get("cost", 0.0)),
                                "qty": int(quick_qty),
                            }
                        )
                    st.success("Item added.")
                    queue_widget_reset(
                        {
                            "pos_quick_code": "",
                            "pos_quick_qty": 1,
                        },
                        "pending_pos_widget_reset",
                    )
                    st.rerun()

            n1, n2, n3 = st.columns([3, 1, 1])
            name_labels = {
                f"{i.get('name', '')} ({i.get('sku', '')})": i
                for i in inventory
            }
            name_pick = n1.selectbox("Add by Name", list(name_labels.keys()), key="pos_name_pick")
            name_qty = n2.number_input("Qty", min_value=1, max_value=50, value=1, step=1, key="pos_name_qty")
            if n3.button("Add Name", key="pos_name_add"):
                item = name_labels[name_pick]
                if int(item.get("stock", 0)) < int(name_qty):
                    st.warning("Not enough stock for that quantity.")
                else:
                    matched_sku = item.get("sku", "")
                    found = None
                    for line in cart:
                        if line.get("sku") == matched_sku:
                            found = line
                            break
                    if found:
                        found["qty"] = int(found.get("qty", 0)) + int(name_qty)
                    else:
                        cart.append(
                            {
                                "sku": matched_sku,
                                "name": item.get("name", ""),
                                "category": item.get("category", ""),
                                "price": float(item.get("price", 0.0)),
                                "cost": float(item.get("cost", 0.0)),
                                "qty": int(name_qty),
                            }
                        )
                    st.success("Item added by name.")
                    st.rerun()

            k1, k2, k3 = st.columns(3)
            if k1.button("Suspend Cart", key="pos_suspend_cart"):
                st.session_state["pos_suspended_sale"] = {
                    "cart": [dict(x) for x in cart],
                    "customer_type": customer_type,
                    "member_id": (selected_member or {}).get("id"),
                    "loyalty_contact_id": (selected_loyalty or {}).get("id"),
                }
                st.session_state["pos_cart"] = []
                st.success("Cart suspended.")
                st.rerun()
            if k2.button("Recall Suspended", key="pos_recall_cart"):
                suspended = st.session_state.get("pos_suspended_sale")
                if suspended and suspended.get("cart"):
                    st.session_state["pos_cart"] = [dict(x) for x in suspended.get("cart", [])]
                    st.success("Suspended cart recalled.")
                    st.rerun()
                else:
                    st.info("No suspended cart available.")
            if k3.button("Void Last Item", key="pos_void_last"):
                if cart:
                    cart.pop()
                    st.rerun()
                else:
                    st.info("Cart is already empty.")

        product_labels = {
            f"{i.get('name', '')} | {i.get('sku', '')} | ${float(i.get('price', 0.0)):.2f} | Stock {int(i.get('stock', 0))}": i
            for i in inventory
        }
        c1, c2 = st.columns([4, 1])
        prod_label = c1.selectbox("Product", list(product_labels.keys()), key="pos_product_pick")
        qty = c2.number_input("Qty", min_value=1, max_value=200, value=1, step=1, key="pos_qty")
        if st.button("Add To Cart"):
            item = product_labels[prod_label]
            line_sku = item.get("sku", "")
            if int(item.get("stock", 0)) < int(qty):
                st.warning("Not enough stock for that quantity.")
            else:
                existing = None
                for line in cart:
                    if line.get("sku") == line_sku:
                        existing = line
                        break
                if existing:
                    existing["qty"] = int(existing.get("qty", 0)) + int(qty)
                else:
                    cart.append(
                        {
                            "sku": line_sku,
                            "name": item.get("name", ""),
                            "category": item.get("category", ""),
                            "price": float(item.get("price", 0.0)),
                            "cost": float(item.get("cost", 0.0)),
                            "qty": int(qty),
                        }
                    )
                st.success("Added to cart.")
                st.rerun()

        if cart:
            cart_rows = []
            subtotal = 0.0
            for line in cart:
                line_total = float(line.get("price", 0.0)) * int(line.get("qty", 0))
                subtotal += line_total
                cart_rows.append(
                    {
                        "SKU": line.get("sku", ""),
                        "Name": line.get("name", ""),
                        "Qty": int(line.get("qty", 0)),
                        "Price": float(line.get("price", 0.0)),
                        "Line Total": round(line_total, 2),
                    }
                )
            st.dataframe(cart_rows, width="stretch", hide_index=True)

            line_opts = {
                f"{line.get('name', '')} ({line.get('sku', '')})": idx
                for idx, line in enumerate(cart)
            }
            r1, r2, r3 = st.columns(3)
            rm_label = r1.selectbox("Cart item", list(line_opts.keys()), key="pos_remove_pick")
            if r2.button("Remove Item"):
                cart.pop(line_opts[rm_label])
                st.rerun()
            if r3.button("Clear Cart"):
                st.session_state["pos_cart"] = []
                st.rerun()

            active_promos = []
            selected_member_id = (selected_member or {}).get("id")
            selected_loyalty_id = (selected_loyalty or {}).get("id")
            linked_member_id = (selected_loyalty or {}).get("member_id") if selected_loyalty else None
            resolved_member_id = selected_member_id if selected_member_id not in {None, ""} else linked_member_id
            resolved_member_id = str(resolved_member_id) if resolved_member_id not in {None, ""} else None
            resolved_member = member_by_id.get(resolved_member_id) if resolved_member_id else selected_member
            is_member = resolved_member is not None
            member_tier = (resolved_member or {}).get("tier", "")
            loyalty_actor_key = ""
            if resolved_member_id is not None:
                loyalty_actor_key = str(resolved_member_id)
            elif selected_loyalty is not None:
                loyalty_actor_key = str(selected_loyalty_id)
            current_member_points = int(loyalty_points.get(loyalty_actor_key, 0)) if loyalty_actor_key else 0
            for p in promotions:
                if _promotion_applies(p, cart, is_member, member_tier, resolved_member_id, customer_groups):
                    active_promos.append(p)

            with st.expander("Discount / Promotion", expanded=True):
                promo_choices = {"No promotion": None}
                for p in active_promos:
                    label = f"{p.get('name', 'Promo')} ({p.get('kind', 'Percent')} {p.get('value', 0)})"
                    promo_choices[label] = p

                picked_promo_label = st.selectbox("Promotion", list(promo_choices.keys()), key="pos_promo_apply")
                chosen_promo = promo_choices[picked_promo_label]

                d1, d2, d3 = st.columns(3)
                manual_kind = d1.selectbox("Manual Discount Type", ["Percent", "Fixed"], key="pos_manual_disc_type")
                manual_value = d2.number_input("Manual Discount Value", min_value=0.0, value=0.0, step=0.5, key="pos_manual_disc_value")
                if d3.button("Apply Manual Discount", key="pos_apply_manual_disc"):
                    st.session_state["pos_manual_discount"] = {
                        "kind": manual_kind,
                        "value": float(manual_value),
                    }
                    st.success("Manual discount applied.")

                if st.button("Clear Manual Discount", key="pos_clear_manual_disc"):
                    st.session_state.pop("pos_manual_discount", None)
                    st.success("Manual discount cleared.")
                    st.rerun()

            loyalty_redeem_points = 0
            loyalty_discount = 0.0
            if loyalty_settings.get("enabled", True) and loyalty_actor_key:
                with st.expander("Loyalty", expanded=True):
                    earn_rate = float(loyalty_settings.get("earn_points_per_dollar", 1.0) or 0.0)
                    redeem_value = float(loyalty_settings.get("redeem_dollars_per_point", 0.01) or 0.0)
                    l1, l2 = st.columns(2)
                    l1.metric("Current Points", f"{current_member_points}")
                    est_earn = int(max(0.0, subtotal) * max(0.0, earn_rate))
                    l2.metric("Est. Points Earned", f"{est_earn}")
                    loyalty_redeem_points = st.number_input(
                        "Redeem Points",
                        min_value=0,
                        max_value=max(0, current_member_points),
                        value=0,
                        step=1,
                        key="pos_loyalty_redeem_points",
                    )
                    loyalty_discount = min(subtotal, round(float(loyalty_redeem_points) * max(0.0, redeem_value), 2))
                    st.caption(f"Loyalty discount value: ${loyalty_discount:,.2f}")

            promo_discount = calculate_discount(subtotal, chosen_promo) if chosen_promo else 0.0
            manual_discount_data = st.session_state.get("pos_manual_discount")
            manual_discount = calculate_discount(subtotal, manual_discount_data) if manual_discount_data else 0.0
            discount_mode_opts = ["Promotion", "Manual", "Loyalty", "None"]
            discount_mode = st.radio("Discount Source", discount_mode_opts, horizontal=True, key="pos_discount_source")
            if discount_mode == "Promotion":
                discount = promo_discount
            elif discount_mode == "Manual":
                discount = manual_discount
            elif discount_mode == "Loyalty":
                discount = loyalty_discount
            else:
                discount = 0.0

            total = max(0.0, round(subtotal - discount, 2))

            m1, m2, m3 = st.columns(3)
            m1.metric("Subtotal", f"${subtotal:,.2f}")
            m2.metric("Discount", f"-${discount:,.2f}")
            m3.metric("Total", f"${total:,.2f}")

            payment_method = None
            p1, p2, p3, p4, p5 = st.columns(5)
            if p1.button("Pay Cash", type="primary", key="pos_pay_cash"):
                payment_method = "Cash"
            if p2.button("Pay Card", key="pos_pay_card"):
                payment_method = "Card"
            if p3.button("Pay Other", key="pos_pay_other"):
                payment_method = "Other"
            if p4.button("Suspend", key="pos_pay_suspend"):
                st.session_state["pos_suspended_sale"] = {
                    "cart": [dict(x) for x in cart],
                    "customer_type": customer_type,
                    "member_id": (selected_member or {}).get("id"),
                    "loyalty_contact_id": (selected_loyalty or {}).get("id"),
                }
                st.session_state["pos_cart"] = []
                st.success("Cart suspended.")
                st.rerun()
            if p5.button("Cancel", key="pos_pay_cancel"):
                st.session_state["pos_cart"] = []
                st.success("Cart canceled.")
                st.rerun()

            if payment_method:
                try:
                    sale_items = []
                    total_discount_to_allocate = round(float(discount), 2)
                    running_allocated = 0.0
                    cart_len = len(cart)
                    sale_cost_total = 0.0

                    for idx, line in enumerate(cart):
                        sku = str(line.get("sku", "")).strip()
                        inv_item = inv_map.get(sku, {})
                        qty = int(line.get("qty", 0))
                        unit_price = round(float(line.get("price", inv_item.get("price", 0.0)) or 0.0), 2)
                        unit_cost = round(float(line.get("cost", inv_item.get("cost", 0.0)) or 0.0), 2)
                        regular_line_total = round(unit_price * qty, 2)

                        if idx == cart_len - 1:
                            allocated_discount = round(total_discount_to_allocate - running_allocated, 2)
                        else:
                            share = (regular_line_total / subtotal) if subtotal > 0 else 0.0
                            allocated_discount = round(total_discount_to_allocate * share, 2)
                            running_allocated += allocated_discount

                        discounted_line_total = max(0.0, round(regular_line_total - allocated_discount, 2))
                        line_regular_margin = round(regular_line_total - (unit_cost * qty), 2)
                        line_discounted_margin = round(discounted_line_total - (unit_cost * qty), 2)

                        sale_items.append(
                            {
                                "sku": sku,
                                "name": line.get("name", ""),
                                "category": line.get("category", ""),
                                "qty": qty,
                                "price": unit_price,
                                "unit_cost": unit_cost,
                                "regular_line_total": regular_line_total,
                                "allocated_discount": allocated_discount,
                                "discounted_line_total": discounted_line_total,
                                "regular_margin": line_regular_margin,
                                "discounted_margin": line_discounted_margin,
                            }
                        )
                        sale_cost_total += unit_cost * qty

                    sale_cost_total = round(sale_cost_total, 2)
                    discounted_total = round(total, 2)
                    regular_total = round(subtotal, 2)
                    member_discount_total = round(float(discount), 2) if resolved_member_id is not None else 0.0

                    sale = {
                        "id": datetime.datetime.now().strftime("%Y%m%d%H%M%S%f"),
                        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "customer": (
                            f"{selected_member.get('first_name', '')} {selected_member.get('last_name', '')}".strip()
                            if selected_member
                            else (
                                f"{selected_loyalty.get('first_name', '')} {selected_loyalty.get('last_name', '')}".strip()
                                if selected_loyalty
                                else "Guest"
                            )
                        ),
                        "member_id": resolved_member_id,
                        "loyalty_contact_id": (selected_loyalty or {}).get("id"),
                        "subtotal": round(subtotal, 2),
                        "discount": round(discount, 2),
                        "total": round(total, 2),
                        "regular_total": regular_total,
                        "discounted_total": discounted_total,
                        "cost_total": sale_cost_total,
                        "member_discount_total": member_discount_total,
                        "gross_margin_regular": round(regular_total - sale_cost_total, 2),
                        "gross_margin_discounted": round(discounted_total - sale_cost_total, 2),
                        "promotion": (chosen_promo or {}).get("name", ""),
                        "discount_source": discount_mode,
                        "payment_method": payment_method,
                        "loyalty_points_redeemed": int(loyalty_redeem_points) if discount_mode == "Loyalty" else 0,
                        "items": sale_items,
                    }

                    pending_loyalty_points = None
                    if loyalty_settings.get("enabled", True) and loyalty_actor_key:
                        earn_rate = float(loyalty_settings.get("earn_points_per_dollar", 1.0) or 0.0)
                        earned_points = int(max(0.0, total) * max(0.0, earn_rate))
                        used_points = int(loyalty_redeem_points) if discount_mode == "Loyalty" else 0
                        new_points = max(0, current_member_points - used_points) + max(0, earned_points)
                        pending_loyalty_points = dict(loyalty_points)
                        pending_loyalty_points[loyalty_actor_key] = int(new_points)
                        sale["loyalty_points_earned"] = int(earned_points)
                        sale["loyalty_points_balance"] = int(new_points)

                    inventory, sales = complete_pos_sale(pg, cart, sale)
                    if pending_loyalty_points is not None:
                        try:
                            save_pos_loyalty_points(pg, pending_loyalty_points)
                            loyalty_points = pending_loyalty_points
                        except Exception as exc:
                            st.warning(
                                "Sale completed, but loyalty points could not be updated: "
                                f"{exc}"
                            )
                    st.session_state["pos_last_receipt"] = sale
                    st.session_state["pos_cart"] = []
                    st.success(f"Sale completed via {payment_method} and inventory updated.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Checkout failed: {exc}")
        else:
            st.caption("Cart is empty.")

    with st.expander("Receipt Preview", expanded=True):
        receipt = st.session_state.get("pos_last_receipt")
        if not receipt:
            st.info("No receipt yet. Complete a sale to preview the latest receipt.")
        else:
            lines = []
            lines.append("LIBERTY SMOKES")
            lines.append("------------------------------")
            lines.append(f"Date: {_format_datetime_12h(str(receipt.get('created_at', '')))}")
            lines.append(f"Customer: {receipt.get('customer', 'Guest')}")
            lines.append(f"Payment: {receipt.get('payment_method', '')}")
            lines.append("------------------------------")
            for item in receipt.get("items", []):
                qty = int(item.get("qty", 0))
                price = float(item.get("price", 0.0))
                line_total = qty * price
                lines.append(f"{qty} x {item.get('name', '')}")
                lines.append(f"  @{price:,.2f} = ${line_total:,.2f}")
            lines.append("------------------------------")
            lines.append(f"Subtotal: ${float(receipt.get('subtotal', 0.0)):,.2f}")
            lines.append(f"Discount: -${float(receipt.get('discount', 0.0)):,.2f}")
            lines.append(f"Total: ${float(receipt.get('total', 0.0)):,.2f}")
            lines.append("Thank you for your business")
            st.code("\n".join(lines), language="text")

    with st.expander("Recent Sales", expanded=False):
        if not sales:
            st.info("No sales yet.")
        else:
            history_rows = []
            for sale in reversed(sales[-20:]):
                history_rows.append(
                    {
                        "When": _format_datetime_12h(str(sale.get("created_at", ""))),
                        "Customer": sale.get("customer", ""),
                        "Payment": sale.get("payment_method", ""),
                        "Loyalty Earned": sale.get("loyalty_points_earned", 0),
                        "Loyalty Redeemed": sale.get("loyalty_points_redeemed", 0),
                        "Subtotal": sale.get("subtotal", 0.0),
                        "Discount": sale.get("discount", 0.0),
                        "Discount Source": sale.get("discount_source", ""),
                        "Total": sale.get("total", 0.0),
                        "Promo": sale.get("promotion", ""),
                    }
                )
            st.dataframe(history_rows, width="stretch", hide_index=True)


def page_scanner(pg: SyncPostgrestClient):
    st.header("Wireless Scanner")
    st.caption("Open this page on a phone to send UPC/SKU scans to the POS page.")

    default_channel = _sanitize_scan_channel(get_setting(pg, POS_SCAN_CHANNEL_KEY) or "main")
    channel = st.text_input("Scanner Channel", value=default_channel, key="scanner_channel")
    active_channel = _sanitize_scan_channel(channel)
    source_name = st.text_input("Device Name", value="phone", key="scanner_source")

    with st.form("scanner_send_form", clear_on_submit=True):
        code = st.text_input("UPC / Barcode / SKU", key="scanner_code")
        qty = st.number_input("Quantity", min_value=1, max_value=50, value=1, step=1, key="scanner_qty")
        submitted = st.form_submit_button("Send To POS")
        if submitted:
            clean_code = (code or "").strip()
            if not clean_code:
                st.warning("Enter a code first.")
            else:
                for _ in range(int(qty)):
                    enqueue_scan(pg, active_channel, clean_code, source=source_name or "phone")
                st.success(f"Sent {int(qty)} scan(s) to channel '{active_channel}'.")

    qrows = load_scan_queue(pg, active_channel)
    st.caption(f"Pending scans on channel '{active_channel}': {len(qrows)}")
    if qrows:
        preview = []
        for row in reversed(qrows[-10:]):
            preview.append(
                {
                    "At": row.get("at", ""),
                    "Code": row.get("code", ""),
                    "Source": row.get("source", ""),
                }
            )
        st.dataframe(preview, width="stretch", hide_index=True)


# ── Page: Settings ─────────────────────────────────────────────────────────────

def page_settings(pg: SyncPostgrestClient):
    st.header("Settings")

    _render_company_directory_editor(pg)

    current_user = st.session_state.get(AUTH_SESSION_KEY) or {}
    if current_user.get("role") == "admin":
        with st.expander("App Access / Pause Mode", expanded=False):
            cur_paused = _bool_setting(get_setting(pg, APP_PAUSED_SETTING_KEY), False)
            cur_pause_msg = str(get_setting(pg, APP_PAUSED_MESSAGE_SETTING_KEY) or "").strip() or DEFAULT_APP_PAUSED_MESSAGE
            pause_enabled = st.checkbox(
                "Pause app for non-admin users",
                value=cur_paused,
                key="cfg_app_paused",
                help="Blocks non-admin users with the message below. Admins can still sign in to unpause.",
            )
            pause_msg = st.text_input(
                "Paused message shown to users",
                value=cur_pause_msg,
                key="cfg_app_paused_msg",
            )
            if st.button("Save Pause Settings", key="save_app_pause_settings"):
                save_setting(pg, APP_PAUSED_SETTING_KEY, "true" if pause_enabled else "false")
                save_setting(pg, APP_PAUSED_MESSAGE_SETTING_KEY, pause_msg.strip() or DEFAULT_APP_PAUSED_MESSAGE)
                st.success("Pause settings saved.")
                st.rerun()
            st.caption(
                "For a full lock that blocks everyone (including admins), set APP_PAUSED = true in Streamlit Cloud Secrets."
            )

    with st.expander("Display", expanded=True):
        st.checkbox(
            "Enable mobile layout optimizations",
            key="mobile_mode",
            help="Turn responsive mobile styling on or off.",
        )
        st.divider()
        st.caption("Sidebar navigation visibility. Settings always stays available.")
        configurable_nav_pages = {
            page_name: setting_key
            for page_name, setting_key in NAV_PAGE_SETTING_KEYS.items()
            if page_name != "Seats"
        }
        prev_nav_visibility = {
            page_name: _bool_setting(get_setting(pg, setting_key), True)
            for page_name, setting_key in configurable_nav_pages.items()
        }
        cfg_nav_visibility = {
            page_name: st.checkbox(
                f"Show {page_name} in sidebar",
                value=prev_nav_visibility[page_name],
                key=f"cfg_show_nav_{page_name.lower().replace(' ', '_')}",
            )
            for page_name in configurable_nav_pages
        }
        if cfg_nav_visibility != prev_nav_visibility:
            for page_name, setting_key in configurable_nav_pages.items():
                save_setting(pg, setting_key, "1" if cfg_nav_visibility[page_name] else "0")
            st.rerun()

    with st.expander("Email Config (SMTP)", expanded=True):
        try:
            smtp = load_smtp_settings(pg)
        except Exception:
            smtp = {
                "host": "smtp.gmail.com",
                "port": 465,
                "security": "SSL",
                "username": "",
                "password": "",
                "from_addr": "",
            }

        st.caption("Use any SMTP provider (Gmail, Outlook, custom domain, etc.).")

        preset_map = {
            "Gmail": {"host": "smtp.gmail.com", "port": 465, "security": "SSL"},
            "Outlook / Microsoft 365": {
                "host": "smtp.office365.com",
                "port": 587,
                "security": "STARTTLS",
            },
            "Yahoo": {"host": "smtp.mail.yahoo.com", "port": 465, "security": "SSL"},
            "Custom (manual)": None,
        }

        p1, p2 = st.columns([2, 1])
        selected_preset = p1.selectbox(
            "Provider preset",
            list(preset_map.keys()),
            key="cfg_smtp_preset",
            help="Apply host/port/security defaults for common providers.",
        )
        if p2.button("Apply Preset"):
            preset = preset_map.get(selected_preset)
            if preset:
                st.session_state["cfg_smtp_host"] = preset["host"]
                st.session_state["cfg_smtp_port"] = preset["port"]
                st.session_state["cfg_smtp_security"] = preset["security"]
                st.rerun()

        host = st.text_input("SMTP host", value=smtp["host"], key="cfg_smtp_host")
        port = st.number_input("SMTP port", min_value=1, max_value=65535, value=int(smtp["port"]), step=1, key="cfg_smtp_port")
        sec_opts = ["SSL", "STARTTLS", "NONE"]
        security = st.selectbox(
            "Security",
            sec_opts,
            index=sec_opts.index(smtp["security"]) if smtp["security"] in sec_opts else 0,
            key="cfg_smtp_security",
        )
        user = st.text_input("SMTP username", value=smtp["username"], key="cfg_smtp_user")
        from_addr = st.text_input("From email", value=smtp["from_addr"] or smtp["username"], key="cfg_smtp_from")
        pw = st.text_input("SMTP password / app password / API key", type="password", key="cfg_smtp_pw")

        c1, c2 = st.columns(2)
        if c1.button("Save / Update Email Config"):
            try:
                save_setting(pg, "smtp_host", host.strip())
                save_setting(pg, "smtp_port", str(int(port)))
                save_setting(pg, "smtp_security", security)
                save_setting(pg, "smtp_username", user.strip())
                save_setting(pg, "smtp_from", from_addr.strip())
                if pw.strip():
                    save_setting(pg, "smtp_password", encrypt_secret(pw.strip()))
                # Keep legacy key synced for backward compatibility.
                save_setting(pg, "smtp_email", user.strip())
                st.success("Saved.")
            except Exception as exc:
                st.error(f"Failed: {exc}")

        st.divider()
        st.caption("Send a quick SMTP test message.")
        test_to = st.text_input(
            "Test recipient",
            value=(from_addr.strip() or user.strip()),
            key="cfg_test_to",
            help="Leave as your own email, or enter another address.",
        )
        if st.button("Send Test Email"):
            smtp_host = host.strip() or smtp["host"]
            smtp_port = int(port) if int(port) > 0 else int(smtp["port"])
            smtp_security = security
            smtp_user = user.strip() or smtp["username"]
            smtp_pass = pw.strip() or smtp["password"]
            smtp_from = from_addr.strip() or smtp_user
            recipient = test_to.strip() or smtp_from
            if not smtp_host or not smtp_port or not smtp_from or not smtp_pass or not recipient:
                st.warning("Set SMTP host, port, from email, password, and recipient before testing.")
            else:
                try:
                    send_email(
                        smtp_host,
                        smtp_port,
                        smtp_user,
                        smtp_pass,
                        recipient,
                        "Liberty Smokes SMTP Test",
                        "This is a test email from your Liberty Smokes dashboard.",
                        security=smtp_security,
                        from_addr=smtp_from,
                    )
                    st.success(f"Test email sent to {recipient}.")
                except Exception as exc:
                    st.error(f"Test failed: {exc}")
        if c2.button("Clear Saved Email Config"):
            try:
                clear_setting(pg, "smtp_host")
                clear_setting(pg, "smtp_port")
                clear_setting(pg, "smtp_security")
                clear_setting(pg, "smtp_username")
                clear_setting(pg, "smtp_from")
                clear_setting(pg, "smtp_email")
                clear_setting(pg, "smtp_password")
                st.session_state["cfg_smtp_host"] = "smtp.gmail.com"
                st.session_state["cfg_smtp_port"] = 465
                st.session_state["cfg_smtp_security"] = "SSL"
                st.session_state["cfg_smtp_preset"] = "Gmail"
                st.session_state["cfg_smtp_user"] = ""
                st.session_state["cfg_smtp_from"] = ""
                st.session_state["cfg_smtp_pw"] = ""
                st.success("Email settings cleared.")
                st.rerun()
            except Exception as exc:
                st.error(f"Failed: {exc}")

    with st.expander("Sales Rep Email Config (Optional)", expanded=False):
        try:
            ordering_smtp = load_ordering_smtp_settings(pg)
        except Exception:
            ordering_smtp = {
                "host": "",
                "port": 465,
                "security": "SSL",
                "username": "",
                "password": "",
                "from_addr": "",
            }

        st.caption("Use this only if you want order emails to send from a different mailbox than member email.")
        sec_opts = ["SSL", "STARTTLS", "NONE"]

        o_host = st.text_input("SMTP host", value=ordering_smtp["host"], key="cfg_ordering_smtp_host")
        o_port = st.number_input(
            "SMTP port",
            min_value=1,
            max_value=65535,
            value=int(ordering_smtp["port"]),
            step=1,
            key="cfg_ordering_smtp_port",
        )
        o_security = st.selectbox(
            "Security",
            sec_opts,
            index=sec_opts.index(ordering_smtp["security"]) if ordering_smtp["security"] in sec_opts else 0,
            key="cfg_ordering_smtp_security",
        )
        o_user = st.text_input("SMTP username", value=ordering_smtp["username"], key="cfg_ordering_smtp_user")
        o_from = st.text_input("From email", value=ordering_smtp["from_addr"] or ordering_smtp["username"], key="cfg_ordering_smtp_from")
        o_pw = st.text_input("SMTP password / app password", type="password", key="cfg_ordering_smtp_pw")

        oc1, oc2 = st.columns(2)
        if oc1.button("Save Sales Rep Email Config", key="cfg_ordering_smtp_save"):
            try:
                save_setting(pg, "ordering_smtp_host", o_host.strip())
                save_setting(pg, "ordering_smtp_port", str(int(o_port)))
                save_setting(pg, "ordering_smtp_security", o_security)
                save_setting(pg, "ordering_smtp_username", o_user.strip())
                save_setting(pg, "ordering_smtp_from", o_from.strip())
                if o_pw.strip():
                    save_setting(pg, "ordering_smtp_password", encrypt_secret(o_pw.strip()))
                st.success("Sales rep email settings saved.")
            except Exception as exc:
                st.error(f"Failed: {exc}")

        st.divider()
        o_test_to = st.text_input(
            "Test recipient",
            value=(o_from.strip() or o_user.strip()),
            key="cfg_ordering_smtp_test_to",
        )
        if st.button("Send Sales Rep SMTP Test", key="cfg_ordering_smtp_test"):
            smtp_host = o_host.strip() or ordering_smtp["host"]
            smtp_port = int(o_port) if int(o_port) > 0 else int(ordering_smtp["port"])
            smtp_security = o_security
            smtp_user = o_user.strip() or ordering_smtp["username"]
            smtp_pass = o_pw.strip() or ordering_smtp["password"]
            smtp_from = o_from.strip() or smtp_user
            recipient = o_test_to.strip() or smtp_from
            if not smtp_host or not smtp_port or not smtp_from or not smtp_pass or not recipient:
                st.warning("Set SMTP host, port, from email, password, and recipient before testing.")
            else:
                try:
                    send_email(
                        smtp_host,
                        smtp_port,
                        smtp_user,
                        smtp_pass,
                        recipient,
                        "Liberty Smokes Sales Rep SMTP Test",
                        "This is a test email from the Sales Rep SMTP profile.",
                        security=smtp_security,
                        from_addr=smtp_from,
                    )
                    st.success(f"Test email sent to {recipient}.")
                except Exception as exc:
                    st.error(f"Test failed: {exc}")

        if oc2.button("Clear Sales Rep Email Config", key="cfg_ordering_smtp_clear"):
            try:
                clear_setting(pg, "ordering_smtp_host")
                clear_setting(pg, "ordering_smtp_port")
                clear_setting(pg, "ordering_smtp_security")
                clear_setting(pg, "ordering_smtp_username")
                clear_setting(pg, "ordering_smtp_from")
                clear_setting(pg, "ordering_smtp_password")
                st.session_state["cfg_ordering_smtp_host"] = ""
                st.session_state["cfg_ordering_smtp_port"] = 465
                st.session_state["cfg_ordering_smtp_security"] = "SSL"
                st.session_state["cfg_ordering_smtp_user"] = ""
                st.session_state["cfg_ordering_smtp_from"] = ""
                st.session_state["cfg_ordering_smtp_pw"] = ""
                st.success("Sales rep email settings cleared.")
                st.rerun()
            except Exception as exc:
                st.error(f"Failed: {exc}")

    with st.expander("Inbox Email Config (IMAP)", expanded=False):
        st.caption("Lets the Inbox page read replies from your sales reps. For Gmail, use imap.gmail.com and an app password.")
        inbox_settings = load_ordering_imap_settings(pg)
        imap_col1, imap_col2 = st.columns(2)
        imap_host = imap_col1.text_input("IMAP server", value=inbox_settings["host"], key="cfg_imap_host")
        imap_port = imap_col2.number_input(
            "IMAP port", min_value=1, max_value=65535, value=int(inbox_settings["port"]), key="cfg_imap_port"
        )
        imap_username = st.text_input("Inbox email address", value=inbox_settings["username"], key="cfg_imap_user")
        imap_password = st.text_input(
            "Inbox password or app password",
            type="password",
            key="cfg_imap_pw",
            help="Leave blank to keep the saved password.",
        )
        imap_security = st.selectbox(
            "Connection security",
            ["SSL", "STARTTLS"],
            index=0 if inbox_settings["security"] == "SSL" else 1,
            key="cfg_imap_security",
        )
        saved_history = load_inbox_history_days(pg)
        imap_history = st.selectbox(
            "Email history",
            INBOX_HISTORY_OPTIONS,
            index=INBOX_HISTORY_OPTIONS.index(saved_history),
            format_func=lambda days: f"Last {days} days" if days else "All history (slower)",
            key="cfg_imap_history_days",
            help="Applies to both inboxes and background checks. Each inbox shows the newest 25 matches.",
        )
        st.caption(
            "Both inboxes check for mail every minute on all pages while you are signed in. "
            "Enable desktop email alerts in the sidebar for minimized-window notifications. "
            "Keep the app open; sleeping browsers/computers can delay alerts."
        )
        if st.button("Save Inbox Settings", key="cfg_imap_save"):
            save_setting(pg, "ordering_imap_host", imap_host.strip())
            save_setting(pg, "ordering_imap_port", str(int(imap_port)))
            save_setting(pg, "ordering_imap_security", imap_security)
            save_setting(pg, "ordering_imap_username", imap_username.strip())
            save_setting(pg, INBOX_HISTORY_DAYS_KEY, str(imap_history))
            if imap_password.strip():
                save_setting(pg, "ordering_imap_password", encrypt_secret(imap_password.strip()))
            st.session_state["inbox_nonce"] = int(st.session_state.get("inbox_nonce", 0)) + 1
            st.success("Inbox settings saved.")

    with st.expander("Email Templates", expanded=False):
        st.caption(
            "Available placeholders: {first_name}, {last_name}, {full_name}, {tier}, "
            "{next_billing_date}, {join_date}, {status}, {locker}, {email}, {phone}"
        )

        try:
            tpl = load_email_templates(pg)
        except Exception:
            tpl = EMAIL_TEMPLATE_DEFAULTS

        welcome_subject = st.text_input(
            "Welcome email subject",
            value=tpl["welcome_subject"],
            key="tpl_welcome_subject",
        )
        welcome_body = st.text_area(
            "Welcome email body",
            value=tpl["welcome_body"],
            key="tpl_welcome_body",
            height=120,
        )
        renewal_subject = st.text_input(
            "7-day reminder subject",
            value=tpl["renewal_subject"],
            key="tpl_renewal_subject",
        )
        renewal_body = st.text_area(
            "7-day reminder body",
            value=tpl["renewal_body"],
            key="tpl_renewal_body",
            height=100,
        )
        past_due_subject = st.text_input(
            "Past-due reminder subject",
            value=tpl["past_due_subject"],
            key="tpl_past_due_subject",
        )
        past_due_body = st.text_area(
            "Past-due reminder body",
            value=tpl["past_due_body"],
            key="tpl_past_due_body",
            height=100,
        )

        t1, t2 = st.columns(2)
        if t1.button("Save Email Templates"):
            try:
                save_setting(pg, "email_tpl_welcome_subject", welcome_subject)
                save_setting(pg, "email_tpl_welcome_body", welcome_body)
                save_setting(pg, "email_tpl_renewal_subject", renewal_subject)
                save_setting(pg, "email_tpl_renewal_body", renewal_body)
                save_setting(pg, "email_tpl_past_due_subject", past_due_subject)
                save_setting(pg, "email_tpl_past_due_body", past_due_body)
                st.success("Email templates saved.")
            except Exception as exc:
                st.error(f"Failed: {exc}")

        if t2.button("Reset Templates to Default"):
            try:
                clear_setting(pg, "email_tpl_welcome_subject")
                clear_setting(pg, "email_tpl_welcome_body")
                clear_setting(pg, "email_tpl_renewal_subject")
                clear_setting(pg, "email_tpl_renewal_body")
                clear_setting(pg, "email_tpl_past_due_subject")
                clear_setting(pg, "email_tpl_past_due_body")
                st.session_state["tpl_welcome_subject"] = EMAIL_TEMPLATE_DEFAULTS["welcome_subject"]
                st.session_state["tpl_welcome_body"] = EMAIL_TEMPLATE_DEFAULTS["welcome_body"]
                st.session_state["tpl_renewal_subject"] = EMAIL_TEMPLATE_DEFAULTS["renewal_subject"]
                st.session_state["tpl_renewal_body"] = EMAIL_TEMPLATE_DEFAULTS["renewal_body"]
                st.session_state["tpl_past_due_subject"] = EMAIL_TEMPLATE_DEFAULTS["past_due_subject"]
                st.session_state["tpl_past_due_body"] = EMAIL_TEMPLATE_DEFAULTS["past_due_body"]
                st.success("Templates reset to defaults.")
                st.rerun()
            except Exception as exc:
                st.error(f"Failed: {exc}")

    with st.expander("Automated Reminder Emails", expanded=False):
        automatic_emails_enabled = _bool_setting(
            get_setting(pg, AUTOMATIC_MEMBER_EMAILS_ENABLED_KEY), False
        )
        auto_enabled = _bool_setting(get_setting(pg, EMAIL_REMINDERS_AUTO_ENABLED_KEY), False)
        auto_interval = max(5, _int_setting(get_setting(pg, EMAIL_REMINDERS_AUTO_INTERVAL_MIN_KEY), 60))
        auto_last_run = get_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RUN_KEY)
        auto_last_result = get_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RESULT_KEY)

        cfg_automatic_emails_enabled = st.checkbox(
            "Allow automatic member emails (welcome emails and reminders)",
            value=automatic_emails_enabled,
            key="cfg_automatic_member_emails",
            help="When off, adding a member will not send a welcome email and scheduled reminders will not send. Manual email actions remain available.",
        )

        a1, a2 = st.columns(2)
        cfg_auto_enabled = a1.checkbox(
            "Enable automatic reminder sending",
            value=auto_enabled,
            key="cfg_auto_email_reminders",
            help="This switch controls all automated reminder runs, including the Windows scheduled task.",
        )
        cfg_auto_interval = a2.number_input(
            "Run every N minutes",
            min_value=5,
            max_value=1440,
            value=int(auto_interval),
            step=5,
            key="cfg_auto_email_interval_min",
        )

        s1, s2 = st.columns(2)
        if s1.button("Save Automation Settings", key="cfg_save_auto_email_reminders"):
            save_setting(
                pg,
                AUTOMATIC_MEMBER_EMAILS_ENABLED_KEY,
                "1" if cfg_automatic_emails_enabled else "0",
            )
            save_setting(pg, EMAIL_REMINDERS_AUTO_ENABLED_KEY, "1" if cfg_auto_enabled else "0")
            save_setting(pg, EMAIL_REMINDERS_AUTO_INTERVAL_MIN_KEY, str(int(cfg_auto_interval)))
            st.success("Automation settings saved.")
            st.rerun()

        if s2.button("Run Reminder Cycle Now", key="cfg_run_auto_email_now"):
            try:
                smtp_cfg = load_smtp_settings(pg)
                templates_cfg = load_email_templates(pg)
                members_cfg = fetch_members(pg)
                if (
                    not smtp_cfg.get("host")
                    or not smtp_cfg.get("port")
                    or not smtp_cfg.get("from_addr")
                    or not smtp_cfg.get("password")
                ):
                    st.warning("Configure SMTP settings first.")
                else:
                    stats = run_pending_member_reminders(pg, smtp_cfg, templates_cfg, members_cfg)
                    now_txt = datetime.datetime.now().isoformat(timespec="seconds")
                    save_setting(pg, EMAIL_REMINDERS_AUTO_LAST_RUN_KEY, now_txt)
                    save_setting(
                        pg,
                        EMAIL_REMINDERS_AUTO_LAST_RESULT_KEY,
                        (
                            f"sent={stats.get('sent', 0)}; pending={stats.get('pending', 0)}; "
                            f"skipped_no_email={stats.get('skipped_no_email', 0)}; failed={stats.get('failed', 0)}"
                        ),
                    )
                    st.success(
                        f"Reminder cycle complete. Sent {int(stats.get('sent', 0))}, "
                        f"Skipped {int(stats.get('skipped_no_email', 0))}, Failed {int(stats.get('failed', 0))}."
                    )
            except Exception as exc:
                st.error(f"Reminder cycle failed: {exc}")

        st.caption(
            "The automatic member emails switch above is the master opt-in; this reminder toggle must also be enabled for scheduled reminder sending. "
            "Reminder runs now catch members due within 7 days and any member already past due if they have not been emailed yet."
        )
        st.caption(f"Last run: {_format_datetime_12h(auto_last_run) or 'never'}")
        if auto_last_result:
            st.caption(f"Last result: {auto_last_result}")

    with st.expander("CigarPOS Integration", expanded=False):
        cfg = load_cigarpos_settings(pg)
        base_url = st.text_input(
            "CigarPOS URL",
            value=cfg.get("base_url", ""),
            key="cpos_base_url",
            help="Example: https://libertysmokes.cigarspos.com",
        )
        if base_url.strip():
            st.markdown(f"Open CigarPOS Portal: [{base_url.strip()}]({base_url.strip()})")
        username = st.text_input(
            "CigarPOS Username",
            value=cfg.get("username", ""),
            key="cpos_username",
        )
        saved_pw = cfg.get("password", "")
        password = st.text_input(
            "CigarPOS Password",
            value="",
            type="password",
            key="cpos_password",
            help="Leave blank to keep the currently stored password.",
        )
        auto_sync = st.checkbox(
            "Enable auto sync",
            value=bool(cfg.get("auto_sync", False)),
            key="cpos_auto_sync",
        )
        auto_sync_min = st.number_input(
            "Auto sync interval (minutes)",
            min_value=5,
            max_value=1440,
            value=int(cfg.get("auto_sync_min", 60)),
            step=5,
            key="cpos_auto_sync_min",
        )
        merge_remote = st.checkbox(
            "Merge remote inventory by SKU",
            value=True,
            key="cpos_merge_mode",
        )

        if not has_fernet_support():
            st.warning("Install cryptography for encrypted credential storage. Fallback storage is plain text.")

        b1, b2, b3 = st.columns(3)
        if b1.button("Save CigarPOS Settings"):
            try:
                save_cigarpos_settings(
                    pg,
                    base_url=base_url,
                    username=username,
                    password=password or saved_pw,
                    auto_sync=bool(auto_sync),
                    auto_sync_min=int(auto_sync_min),
                )
                st.success("CigarPOS settings saved.")
            except Exception as exc:
                st.error(f"Failed: {exc}")

        if b2.button("Test CigarPOS Connection"):
            ok, msg = test_cigarpos_connection(base_url, username, password or saved_pw)
            if ok:
                st.success(msg)
            else:
                st.error(msg)

        if b3.button("Sync Inventory Now"):
            try:
                save_cigarpos_settings(
                    pg,
                    base_url=base_url,
                    username=username,
                    password=password or saved_pw,
                    auto_sync=bool(auto_sync),
                    auto_sync_min=int(auto_sync_min),
                )
                count, when = run_cigarpos_inventory_sync(pg, merge_mode=bool(merge_remote))
                st.success(f"Synced {count} item(s) from CigarPOS at {_format_datetime_12h(when)}.")
            except Exception as exc:
                save_setting(pg, POS_LAST_SYNC_ERROR_KEY, str(exc))
                st.error(f"Sync failed: {exc}")

        with st.expander("Debug: Raw CigarPOS Item Fields", expanded=False):
            st.caption(
                "Fetches the first item from CigarPOS and shows every field it returns. "
                "Use this if stock quantities aren't syncing correctly — look for the field name "
                "that holds the quantity and report it."
            )
            if st.button("Fetch Raw Item Sample", key="cpos_debug_raw"):
                try:
                    session = _cigarpos_login_session(
                        base_url, username, password or saved_pw
                    )
                    base_n = _normalize_base_url(base_url)
                    r = session.get(f"{base_n}/api/items/get", timeout=30)
                    if r.status_code == 405:
                        r = session.post(
                            f"{base_n}/api/items/get",
                            data={"data": json.dumps({})},
                            timeout=30,
                        )
                    r.raise_for_status()
                    raw_payload = r.json()
                    raw_rows = _extract_remote_items_payload(raw_payload.get("data"))
                    if raw_rows:
                        first_item = raw_rows[0] if isinstance(raw_rows[0], dict) else {}
                        stock_keys = [
                            "total_stock",
                            "total stock",
                            "seprate_total_stock",
                            "seprate total stock",
                            "qty",
                            "quantity",
                            "stock",
                            "onhand",
                            "on_hand",
                            "qoh",
                            "qtyonhand",
                            "qty_on_hand",
                            "stockqty",
                            "stock_qty",
                            "quantityonhand",
                            "quantity_on_hand",
                            "qty on hand",
                            "quantity on hand",
                            "qtyinstock",
                            "currentstock",
                            "available_qty",
                        ]
                        norm_first = {str(k or "").strip().lower(): v for k, v in first_item.items()}
                        chosen_stock_key = ""
                        chosen_stock_value = None
                        for key in stock_keys:
                            if key in norm_first and norm_first.get(key) not in (None, ""):
                                val = norm_first.get(key)
                                if isinstance(val, bool):
                                    continue
                                if isinstance(val, str) and val.strip().lower() in {"true", "false", "yes", "no", "y", "n", "t", "f"}:
                                    continue
                                chosen_stock_key = key
                                chosen_stock_value = val
                                break
                        st.write("**Fields returned by CigarPOS for the first item:**")
                        field_rows = [
                            {"Field": k, "Value": str(v)}
                            for k, v in sorted(first_item.items())
                        ]
                        st.dataframe(field_rows, width="stretch", hide_index=True)
                        if chosen_stock_key:
                            st.caption(
                                f"Stock field selected by mapper: {chosen_stock_key} = {chosen_stock_value}"
                            )
                        else:
                            st.caption("Stock field selected by mapper: none (defaults to 0)")
                        mapped = _map_remote_item_to_inventory(first_item)
                        if mapped:
                            st.write("**How it maps to local inventory:**")
                            st.json(mapped)
                    else:
                        st.info("No items returned from CigarPOS.")
                except Exception as exc:
                    st.error(f"Debug fetch failed: {exc}")


def page_users(pg: SyncPostgrestClient, me: dict):
    st.header("Users & Permissions")
    st.caption("Create employee logins and choose which pages each person can open. Admins can open everything.")
    users = load_app_users(pg)
    all_pages = _all_permission_pages()

    flash = st.session_state.pop("users_flash", "")
    if flash:
        st.success(flash)

    employees = [e for e in load_schedule_employees(pg) if e["name"]]
    taken = {str(u.get("employee") or "").lower() for u in users}
    available = [e for e in employees if e["name"].lower() not in taken]
    with st.expander("Add a new user", expanded=not [u for u in users if u["role"] != "admin"]):
        if not employees:
            st.info("Add employees on the Schedule page first, then pick them here.")
        elif not available:
            st.info("Every employee on the Schedule already has an account.")
        else:
            emp = st.selectbox(
                "Employee (from the Schedule)",
                available,
                format_func=lambda e: f"{e['name']} ({e['email']})" if e["email"] else e["name"],
                key="users_add_emp",
            )
            default_user = (emp["email"].split("@")[0] if emp["email"] else emp["name"].replace(" ", ".")).lower()
            ek = hashlib.sha1(emp["name"].encode("utf-8")).hexdigest()[:8]
            c1, c2 = st.columns(2)
            username = c1.text_input("Username", value=default_user, key=f"users_add_un_{ek}")
            password = c2.text_input("Temporary password", type="password", key=f"users_add_pw_{ek}")
            role = st.selectbox("Role", ["employee", "admin"], key=f"users_add_role_{ek}")
            pages = st.multiselect(
                "Pages this employee can open", all_pages,
                default=[p for p in all_pages if p != "Settings"], key=f"users_add_pages_{ek}",
            )
            if st.button("Create user", type="primary", key=f"users_add_btn_{ek}"):
                uname = username.strip().lower()
                if not uname:
                    st.error("Enter a username.")
                elif password_error := _validate_password(password):
                    st.error(password_error)
                elif any(u["username"] == uname for u in users):
                    st.error("That username already exists.")
                else:
                    new_user = _make_user(uname, emp["name"], password, role, pages)
                    new_user["employee"] = emp["name"]
                    users.append(new_user)
                    save_app_users(pg, users)
                    st.session_state["users_flash"] = f"Created {uname} for {emp['name']}."
                    st.rerun()
    st.subheader("Existing users")
    admin_count = sum(1 for u in users if u["role"] == "admin" and u.get("active", True))
    for u in users:
        uname = u["username"]
        title = f"{u['name']} ({uname}) — {u['role']}{'' if u.get('active', True) else ' — disabled'}"
        with st.expander(title):
            is_last_admin = u["role"] == "admin" and u.get("active", True) and admin_count <= 1
            new_name = st.text_input("Name", value=u["name"], key=f"u_name_{uname}")
            new_role = st.selectbox(
                "Role", ["employee", "admin"], index=0 if u["role"] == "employee" else 1,
                key=f"u_role_{uname}", disabled=is_last_admin,
            )
            new_pages = st.multiselect(
                "Pages", all_pages, default=[p for p in (u.get("pages") or []) if p in all_pages],
                key=f"u_pages_{uname}", disabled=new_role == "admin",
            )
            active = st.checkbox("Account enabled", value=u.get("active", True), key=f"u_active_{uname}", disabled=is_last_admin)
            new_pw = st.text_input("Reset password (leave blank to keep)", type="password", key=f"u_pw_{uname}")
            b1, b2 = st.columns(2)
            if b1.button("Save changes", key=f"u_save_{uname}", type="primary"):
                if new_pw and (password_error := _validate_password(new_pw)):
                    st.error(password_error)
                else:
                    u["name"] = new_name.strip() or uname
                    u["role"] = new_role
                    u["pages"] = all_pages if new_role == "admin" else new_pages
                    u["active"] = bool(active)
                    if new_pw:
                        u["salt"] = os.urandom(16).hex()
                        u["hash"] = _hash_password(new_pw, u["salt"])
                        u["password_iterations"] = PASSWORD_HASH_ITERATIONS
                    save_app_users(pg, users)
                    st.session_state["users_flash"] = f"Saved {uname}."
                    st.rerun()
            if uname != me["username"] and not is_last_admin:
                if b2.button("Delete user", key=f"u_del_{uname}"):
                    save_app_users(pg, [x for x in users if x["username"] != uname])
                    st.session_state["users_flash"] = f"Deleted {uname}."
                    st.rerun()

# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    st.title("Liberty Smokes Central Dashboard")
    st.session_state.setdefault("mobile_mode", True)
    apply_mobile_styles(bool(st.session_state.get("mobile_mode", True)))
    pending_global_reset = st.session_state.pop(GLOBAL_PENDING_WIDGET_RESET_KEY, None)
    if isinstance(pending_global_reset, dict):
        reset_widget_state(pending_global_reset)
    pending_nav = st.session_state.pop("nav_page_next", None)
    if pending_nav:
        st.session_state["nav_page"] = pending_nav
    secrets_paused, secrets_pause_msg = _secrets_app_paused()
    if secrets_paused:
        _stop_inbox_poller()
        _render_paused_screen(secrets_pause_msg)
        return
    pg = get_postgrest_client()
    me = _require_login(pg)
    if not me:
        _stop_inbox_poller()
        st.session_state.pop("_inbox_seen", None)
        st.session_state.pop("_inbox_alert_events", None)
        return
    if _bool_setting(get_setting(pg, APP_PAUSED_SETTING_KEY), False):
        if me.get("role") != "admin":
            _stop_inbox_poller()
            pause_msg = str(get_setting(pg, APP_PAUSED_MESSAGE_SETTING_KEY) or "").strip() or DEFAULT_APP_PAUSED_MESSAGE
            _render_paused_screen(pause_msg, allow_signout=True)
            return
        st.warning("App Pause Mode is ON — non-admin users are currently blocked. Turn it off in Settings.")
    nav_pages = [
        page_name
        for page_name, setting_key in NAV_PAGE_SETTING_KEYS.items()
        if _bool_setting(get_setting(pg, setting_key), True) and user_can_access(me, page_name)
    ]
    if user_can_access(me, "Settings"):
        nav_pages.append("Settings")
    if me.get("role") == "admin":
        nav_pages.append("Users")
    if not nav_pages:
        _stop_inbox_poller()
        st.warning("Your account has no pages assigned yet. Ask an admin for access.")
        if st.button("Sign out"):
            st.session_state.pop(AUTH_SESSION_KEY, None)
            st.rerun()
        return
    query_page = str(st.query_params.get("liberty_nav") or "").strip()
    if st.session_state.get("nav_page") not in nav_pages:
        st.session_state["nav_page"] = query_page if query_page in nav_pages else nav_pages[0]

    with st.sidebar:
        logo_path = get_sidebar_logo_path()
        if logo_path is not None:
            st.image(str(logo_path), width=110)
        page = st.radio(
            "Navigate",
            nav_pages,
            key="nav_page",
            label_visibility="collapsed",
        )
        st.caption(f"Signed in as {me['name']}")
        if st.button("Sign out", key="auth_signout"):
            _stop_inbox_poller()
            st.session_state.pop("_inbox_seen", None)
            st.session_state.pop("_inbox_alert_events", None)
            st.session_state.pop(AUTH_SESSION_KEY, None)
            st.rerun()
        if "Inbox" in nav_pages:
            _render_inbox_watcher(pg)
        else:
            _stop_inbox_poller()
        if "page" in st.query_params:
            del st.query_params["page"]
        if st.query_params.get("liberty_nav") != page:
            st.query_params["liberty_nav"] = page

    if page == "Seats":
        page_seats(pg)
    elif page == "Members":
        page_members(pg)
    elif page == "Sales Ledger":
        page_sales_ledger(pg)
    elif page == "Schedule":
        page_schedule(pg)
    elif page == "Events":
        page_events(pg)
    elif page == "Ordering":
        page_ordering(pg)
    elif page == "Inbox":
        page_inbox(pg)
    elif page == "Files":
        page_files(pg)
    elif page == "POS":
        page_pos(pg)
    elif page == "Scanner":
        page_scanner(pg)
    elif page == "Settings":
        page_settings(pg)
    elif page == "Users":
        page_users(pg, me)

from ui_pages.files import (
    _render_files_section,
    _render_invoice_scanner,
    _render_invoices_section,
    _render_scan_thumbs,
    _reset_invoice_scan,
    page_files,
)
from ui_pages.ordering import (
    PRICE_LIST_TYPES,
    _render_company_directory_editor,
    _render_company_price_list,
    _render_price_list_file,
    _render_zoomable_pages,
    page_ordering,
)
from ui_pages.seats import page_seats, render_seat_card
from ui_pages.events import page_events
from ui_pages.schedule import (
    load_schedule_employees,
    page_schedule,
    schedule_day_date,
    schedule_week_start,
    send_weekly_schedule_to_employees,
)


if __name__ == "__main__":
    main()
