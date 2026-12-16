#!/usr/bin/env python3
"""Compatibility entry point and process startup for the MTProto panel."""

import base64
import datetime as dt
import hashlib
import hmac
import html
import http.cookies
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import tomllib
import mtproto_control
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import (
    BASE_DIR,
    DATA_DIR,
    DB_FILE,
    ENV_FILE,
    LEGACY_DB_FILE,
    _decode_env_value,
    assert_existing_compose,
    assert_managed_file,
    atomic_write_file,
    load_env,
    raw_secret_from_env,
    run_cmd,
    safe_int,
    valid_raw_secret,
    validate_username,
    write_env,
)

from database import (
    BOT_CLEANUP_DEFAULT_MINUTES,
    BOT_CLEANUP_MAX_MINUTES,
    BOT_CLEANUP_MIN_MINUTES,
    DB_INITIALIZED,
    DB_INIT_LOCK,
    _init_db_schema,
    _unlink_sqlite_sidecars,
    bot_cleanup_settings,
    checkpoint_db,
    connect_unique_visitors,
    connection_profile_identity,
    connection_profile_name,
    connection_profile_run_filter,
    connection_profile_view_totals,
    db,
    ensure_connection_profile_run,
    finalize_database_layout,
    init_db,
    prepare_database_layout,
    primary_user,
    primary_username,
    read_users,
    record_connect_visit,
    reset_connection_profile_views,
    start_connection_profile_run,
    stat_get,
    stat_set,
)

from auth import (
    CONNECT_VISITOR_COOKIE,
    SESSION_COOKIE,
    SESSION_TOUCH_INTERVAL,
    SESSION_TTL,
    active_session_count,
    connect_visitor_id,
    create_session,
    delete_session,
    has_admin,
    hash_password,
    panel_access_cookie_header,
    panel_access_url,
    panel_cookie_token,
    read_cookie,
    reset_panel_sessions,
    valid_session,
    verify_password,
)

from telemt import (
    STATS_BUILD_LOCK,
    access_rules_snapshot,
    accumulate_telemt_metric_totals,
    allowed_entries,
    apply_access_rules,
    blocked_entries,
    build_fake_secret,
    clean_ip_list,
    collapsed_networks,
    collect_traffic,
    direct_tg_url,
    direct_tme_url,
    display_connect_url,
    docker_running,
    entry_matches_ip,
    entry_network,
    flush_traffic_snapshot,
    networks_except,
    proxy_access_deny_map,
    proxy_access_mode,
    proxy_allowed_map,
    proxy_command_error,
    proxy_container_state,
    proxy_process_generation,
    proxy_stat_key,
    proxy_traffic_totals,
    public_connect_url,
    restart_proxy,
    restore_access_rules_snapshot,
    stable_telemt_runtime_snapshot,
    start_proxy,
    stop_proxy,
    stored_telemt_metric_totals,
    telemt_metric_user_octets,
    telemt_metrics_snapshot,
    telemt_runtime_snapshot,
    telemt_users_api,
    traffic_stamps,
    update_proxy_client_sessions,
    user_payload,
    validate_entry,
    wait_for_proxy_state,
    write_telemt_config,
)

from stats import (
    COUNTRY_NAMES,
    GEO_REFRESH_INTERVAL,
    GEO_REFRESH_LAST,
    GEO_REFRESH_LOCK,
    IGNORED_CLIENT_RETENTION_SECONDS,
    STATS_BACKGROUND_INTERVAL,
    STATS_CACHE,
    STATS_CACHE_LOCK,
    STATS_CACHE_TTL,
    TELEGRAM_PING,
    TELEGRAM_PING_HOST,
    TELEGRAM_PING_INTERVAL,
    TELEGRAM_PING_LOCK,
    TELEGRAM_PING_PORT,
    TELEGRAM_PING_TIMEOUT,
    connection_marketing_stats,
    country_name,
    fetch_ipinfo_geo,
    fmt_bytes,
    fmt_duration,
    fmt_uptime,
    geo_map,
    geo_name,
    ignored_client_pairs,
    invalidate_stats_cache,
    ipinfo_geo_item,
    measure_telegram_ping,
    proxy_client_rows,
    purge_zero_traffic_clients,
    refresh_geo_cache,
    safe_geo_float,
    schedule_geo_refresh,
    stats_payload,
    stats_payload_cached,
    telegram_ping_loop,
    telegram_ping_snapshot,
    traffic_period_value,
    update_seen,
    uptime_seconds,
)

from updates import (
    OCI_ACCEPT,
    PANEL_VERSION,
    TELEMT_UPDATE_LOCK,
    TELEMT_UPDATE_STATUS,
    UPDATE_SERVER_UNAVAILABLE_MESSAGE,
    clean_telemt_version,
    docker_image_local_digest,
    github_latest_release,
    parse_image_ref,
    public_mtproto_version,
    public_update_error,
    registry_bearer_token,
    release_history,
    release_notes_from_text,
    release_payload,
    remote_image_digest,
    request_manifest_digest,
    short_digest,
    telemt_binary_version,
    telemt_current_metadata,
    telemt_payload,
    telemt_remote_metadata,
    update_service,
    update_telemt_service,
    update_telemt_worker,
    version_key,
    version_payload,
    PANEL_CHANGELOG,
)

from settings import (
    CONNECTION_PROFILE_BOOLEAN_FIELDS,
    CONNECT_PAGE_THEMES,
    PAGE_LAYOUT_OBJECTS,
    access_payload,
    add_or_update_user,
    apply_connection_profile,
    apply_connection_profile_payload,
    apply_runtime_config,
    apply_users_runtime,
    bulk_user_action,
    cancel_connection_profile_schedule,
    connection_profile_snapshot,
    connection_profiles_payload,
    default_connection_profile_payload,
    delete_connection_profile,
    delete_proxy_records,
    delete_user,
    disconnect_client_ip,
    ensure_standard_connection_profile,
    expire_connection_profile_schedule,
    get_connection_profile,
    load_page_layout,
    matching_connection_profile_id,
    regenerate_user,
    reset_client_traffic,
    reset_panel_access_cookie,
    sanitize_connection_profile_payload,
    sanitize_description_html,
    sanitize_page_layout,
    save_connection_profile,
    schedule_applied_connection_profile,
    schedule_connection_profile,
    set_access_ip_action,
    set_bot_cleanup_settings,
    set_client_blocked,
    set_client_favorite,
    set_primary_user,
    settings_payload,
    update_admin_credentials,
    update_proxy_settings,
    valid_client_ip,
)

from database import cleanup_connect_analytics
from routes import HTML_PAGE, Handler

logger = logging.getLogger(__name__)

def stats_collector_loop():
    while True:
        try:
            init_db()
            with db() as conn:
                conn.execute("DELETE FROM panel_sessions WHERE expires_at<=?", (int(time.time()),))
            expire_connection_profile_schedule()
            cleanup_connect_analytics()
            stats_payload_cached(force=True)
        except Exception:
            logger.exception("Background statistics collection failed")
        time.sleep(STATS_BACKGROUND_INTERVAL)

def panel_listen_addresses(env):
    configured = (env.get("PANEL_BIND_ADDRESS") or "127.0.0.1").strip()
    if os.environ.get("MTPROTO_PANEL_CONTAINER") == "1":
        configured = "127.0.0.1"
    addresses = ["127.0.0.1"]
    if configured and configured not in addresses:
        addresses.append(configured)
    return addresses

def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    init_db()
    mtproto_control.render_connect_page()
    apply_access_rules()
    env = load_env()
    port = int(env.get("PANEL_PORT") or "9088")
    threading.Thread(target=telegram_ping_loop, daemon=True).start()
    threading.Thread(target=stats_collector_loop, daemon=True).start()
    addresses = panel_listen_addresses(env)
    servers = []
    for address in addresses:
        try:
            servers.append(ThreadingHTTPServer((address, port), Handler))
        except OSError:
            if address == "127.0.0.1":
                raise
    if not servers:
        raise RuntimeError("MTProto panel has no bind address")
    for server in servers[:-1]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    servers[-1].serve_forever()

if __name__ == "__main__":
    main()
