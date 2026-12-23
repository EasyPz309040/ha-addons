#!/usr/bin/env python3
"""Background subscriber + notifier for the Market Agent panel.

Connects once to the Workflow Service's SignalR hub (/streamHub) and stays
connected, subscribed to topic "tradeanalysis.tradeanalysisresultrow" - each broadcast is
one stored result row (a check by the symbol's workflow loop, or a billed
Claude analysis - see the Workflow Service's own CLAUDE.md). History lives in the Workflow Service's database:
it is loaded over GET /trade-analysis/GetResults, then live rows are appended
by id, and after every (re)connect GetResults?afterId= catches up on what
was missed (the topic has no replay). No
polling: signalrcore holds one persistent connection open via
with_automatic_reconnect(max_attempts=None), so a dropped connection (a
Workflow Service pod restart, network blip) recovers on its own. This
module's own outer retry loop only exists to rebuild the connection from
scratch if the very first `start()` call itself fails (Workflow Service
unreachable at add-on boot) or if the transport eventually closes for
good despite that setting.

Only the notification dedupe state is persisted locally, under
/share/market-agent/ - deliberately not /share/ansible/, which is
namespaced for Ansible-specific state and has nothing to do with this
feature; it just happens to share ui.py's container.

Notifications go through the Supervisor's own proxied Home Assistant API
(config.yaml's homeassistant_api: true + the auto-injected
SUPERVISOR_TOKEN env var), so notifications need no token of their own.

The Workflow Service needs a sign-in. The panel offers one with GitHub (the
OAuth device flow, RFC 8628): it shows a code, the user approves it on any
device, and the Workflow Service answers with a token of its own that acts
as that user. The token is kept in the add-on's private /data, never logged
and never shown; no GitHub key is involved here.
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError
from signalrcore.hub_connection_builder import HubConnectionBuilder

from models import TradeAnalysisResultRow, SaxoAuthStatus

log = logging.getLogger("market_agent")

# .strip() or default, not just .get()'s default - os.environ.get() only
# falls back when the var is absent, not when it's present-but-blank. A
# blank workflow_service_host config value (e.g. from the xweb_host ->
# workflow_service_host rename not being re-entered after updating)
# would otherwise silently produce a malformed "https:///saxo/login" URL -
# real failure mode, not hypothetical, caught after a user report.
#
# No default: the host is private to each installation, and without one the
# panel asks for it and nothing connects.
XWEB_HOST = os.environ.get("XWEB_HOST", "").strip()
SYMBOL = os.environ.get("MARKET_AGENT_SYMBOL", "").strip() or "XAGUSD"
# The Saxo environment of the workflow this panel watches; every request names it. Sim unless set to Live.
ENVIRONMENT = "Live" if os.environ.get("SAXO_ENVIRONMENT", "").strip().lower() == "live" else "Sim"
NOTIFY_SERVICE = os.environ.get("NOTIFY_SERVICE", "").strip()
SUPERVISOR_TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")


def _parse_hhmm(value):
    """Minutes since midnight for "HH:MM", or None if blank/absent/invalid
    (bashio::config prints the literal "null" for an unset option)."""
    try:
        hours, minutes = value.strip().split(":")
        hours, minutes = int(hours), int(minutes)
    except ValueError:
        return None
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        return None
    return hours * 60 + minutes


# Quiet hours for mobile-app notifications, in the container's local time
# (the Supervisor passes Home Assistant's configured timezone as TZ).
# Either bound blank disables silencing. A window whose start is later
# than its end (the 22:30-07:00 default) wraps past midnight.
SILENCE_START = _parse_hhmm(os.environ.get("SILENCE_START", ""))
SILENCE_END = _parse_hhmm(os.environ.get("SILENCE_END", ""))


def in_silence_window(now=None):
    if SILENCE_START is None or SILENCE_END is None or SILENCE_START == SILENCE_END:
        return False
    now = now or datetime.now()
    minute = now.hour * 60 + now.minute
    if SILENCE_START < SILENCE_END:
        return SILENCE_START <= minute < SILENCE_END
    return minute >= SILENCE_START or minute < SILENCE_END

# Trigger thresholds, pushed to the Workflow Service's stored config (tbl_Configs)
# rather than passed per-request - it's the
# autonomous background loop that needs these, and that loop is entirely
# inside the Workflow Service, never driven by a request from here. Each
# is blank by default (don't override whatever the Workflow Service
# already has configured).
PRICE_MOVE_THRESHOLD_PERCENT = os.environ.get("PRICE_MOVE_THRESHOLD_PERCENT", "").strip()
VOLATILITY_THRESHOLD_PERCENT = os.environ.get("VOLATILITY_THRESHOLD_PERCENT", "").strip()
WORKFLOW_URL = f"https://{XWEB_HOST}/trade-analysis/MaintainWorkflow"
ANALYZE_URL = f"https://{XWEB_HOST}/trade-analysis/Analyze"
RESULTS_URL = f"https://{XWEB_HOST}/trade-analysis/GetResults"
RESULT_URL = f"https://{XWEB_HOST}/trade-analysis/GetResult"

TOPIC = "tradeanalysis.tradeanalysisresultrow"
# The Workflow Service's own auth-status topic - the literal name below
# ("saxoapi.saxoauthstatus") is a wire constant coming straight from its own
# topic-prefix-as-owner convention and must match exactly what it
# broadcasts; nothing in this add-on's own naming (AUTH_TOPIC, everything
# downstream of it) needs to echo that, so it doesn't. Pushed the moment
# the Workflow Service's own upstream-broker auth state actually changes
# (login, a real refresh, or once at its own startup) - not tied to
# tradeanalysis.tradeanalysisresultrow's 5-minute poll cadence at all, which is what makes
# the auth pill react immediately to a login instead of waiting for the
# next preview tick.
AUTH_TOPIC = "saxoapi.saxoauthstatus"
HUB_URL = f"https://{XWEB_HOST}/streamHub"
# Fallback chain, used only until the Workflow Service's own broadcast
# carries a PublicLoginUrl (see _public_login_url below - that's the
# preferred source once it's actually arriving). No domain name belongs
# in this repo's source - it's public. Defaults to XWEB_HOST, which may
# not be reachable away from home. A
# user who wants this link to survive being tapped from a notification
# away from home, before the Workflow Service side of this is live, can
# set auth_login_url in the add-on's own config to their own WAN hostname
# - that value lives in their Supervisor's stored config, never in git,
# so it never puts a domain in the repo either way.
_AUTH_LOGIN_URL_OVERRIDE = os.environ.get("AUTH_LOGIN_URL", "").strip()
_AUTH_LOGIN_URL_FALLBACK = _AUTH_LOGIN_URL_OVERRIDE or f"https://{XWEB_HOST}/saxo/login"

_public_login_url = None  # latest PublicLoginUrl seen on a broadcast, if any
_public_login_url_lock = threading.Lock()


def login_url():
    """The best currently-known login URL for the Workflow Service's
    upstream broker session.

    Prefers PublicLoginUrl straight from the Workflow Service's own
    broadcast (it derives this from its own already-configured redirect
    URI, so it's always right and needs no config here at all) - falls
    back to _AUTH_LOGIN_URL_FALLBACK only if no tick has carried one yet,
    e.g. before that field exists on the Workflow Service side, or before
    the very first tick arrives.
    """
    with _public_login_url_lock:
        return _public_login_url or _AUTH_LOGIN_URL_FALLBACK


_last_auth_status = None  # latest saxoapi.saxoauthstatus payload, if any have arrived yet
_auth_status_lock = threading.Lock()


def auth_status():
    """The latest saxoapi.saxoauthstatus push, or None if none has arrived yet
    (an older Workflow Service without this topic, or just not received
    one this run). ui.py prefers this for the auth pill when present,
    falling back to inferring it from the last result row's
    Status otherwise - same defensive fields-may-be-absent pattern as
    PublicLoginUrl and the trigger threshold fields.
    """
    with _auth_status_lock:
        return _last_auth_status


TOKENFILE = Path(os.environ.get("TOKEN_FILE", "/data/workflow-service-token"))
DEVICE_START_URL = f"https://{XWEB_HOST}/auth/device/start"
DEVICE_TOKEN_URL = f"https://{XWEB_HOST}/auth/device/token"
_signed_in = threading.Event()  # set while there is a token; the hub thread waits for it
_token = None
_sign_in = None  # the sign-in being waited for: {"user_code", "verification_uri", ...}, or {"error": text}
_sign_in_lock = threading.Lock()


def _load_token():
    global _token
    try:
        _token = TOKENFILE.read_text(encoding="utf-8").strip() or None
    except OSError:
        _token = None
    if _token:
        _signed_in.set()


def signed_in():
    return _signed_in.is_set()


def sign_in_state():
    with _sign_in_lock:
        return _sign_in


def sign_out():
    """Forgets the token, so the panel asks for a new sign-in. Called when the
    Workflow Service no longer accepts it (the user was removed, or
    disconnected this add-on)."""
    global _token
    if not _signed_in.is_set():
        return
    log.warning("the sign-in is no longer accepted; sign in again in the panel")
    _signed_in.clear()
    _token = None
    TOKENFILE.unlink(missing_ok=True)
    notify("Market Agent", "Signed out. Open the panel to sign in again.")
    _drop_connection()


def _open(request, timeout):
    """urlopen with this add-on's sign-in. A 401 about the sign-in itself (it
    names the Bearer scheme; one about the broker login does not) signs out."""
    if isinstance(request, str):
        request = urllib.request.Request(request)
    request.add_header("Authorization", f"Bearer {_token}")
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 401 and "Bearer" in (e.headers.get("WWW-Authenticate") or ""):
            sign_out()
        raise


def start_sign_in():
    """Asks for a sign-in code and waits for its approval in the background."""
    global _sign_in
    try:
        request = urllib.request.Request(DEVICE_START_URL, data=b"", method="POST")
        with urllib.request.urlopen(request, timeout=15) as resp:
            started = json.loads(resp.read().decode())
        with _sign_in_lock:
            _sign_in = started
    except Exception as e:
        reason = e.read().decode(errors="replace") if isinstance(e, urllib.error.HTTPError) else str(e)
        log.warning("sign-in could not start: %s", reason)
        with _sign_in_lock:
            _sign_in = {"error": "Device Flow is not enabled in the GitHub OAuth app of the Workflow Service."
                        if "device_flow_disabled" in reason else
                        "The sign-in could not start. Check that the Workflow Service is running and try again."}
        return
    threading.Thread(target=_wait_for_approval, args=(started,), name="market-agent-sign-in", daemon=True).start()


def _wait_for_approval(started):
    global _sign_in, _token
    interval = started.get("interval", 5)
    deadline = time.monotonic() + started.get("expires_in", 900)
    url = f"{DEVICE_TOKEN_URL}?{urllib.parse.urlencode({'deviceCode': started['device_code']})}"
    result = {"error": "The code ran out before it was approved. Try again."}
    while time.monotonic() < deadline:
        time.sleep(interval)
        with _sign_in_lock:
            if _sign_in is not started:
                return  # a newer sign-in replaced this one
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=b"", method="POST"), timeout=15) as resp:
                token = json.loads(resp.read().decode())["access_token"]
        except urllib.error.HTTPError as e:
            try:
                error = json.loads(e.read().decode()).get("error")
            except ValueError:
                error = None
            if error == "slow_down":
                interval += 5
            if error == "access_denied":
                result = {"error": "Access denied: it was declined, or this GitHub account is not a user of the Workflow Service."}
                break
            if error in ("expired_token", "incorrect_device_code", "device_flow_disabled"):
                break
            continue  # not approved yet, or a passing error
        except Exception as e:
            log.warning("sign-in check failed, trying again: %s", e)
            continue
        TOKENFILE.touch(mode=0o600)
        TOKENFILE.write_text(token, encoding="utf-8")
        _token = token
        result = None
        _signed_in.set()
        log.info("signed in")
        break
    with _sign_in_lock:
        if _sign_in is started:
            _sign_in = result


SHARE = Path("/share/market-agent")
STATEFILE = SHARE / ".notify-state.json"
# The in-memory view of the Workflow Service's stored results is a panel
# convenience, not an audit trail - the database is the record. It holds
# summary rows only (GetResults never returns userContent/systemPrompt/
# evalCandles; GetResult?id= does, on demand - see full_entry). About 4h of
# 5-minute previews, with Analysis (billed) results capped separately so a
# run of previews never pushes the last real analysis out of view. Older
# checks are paged in from the database for display (page_before), not kept.
MAX_ENTRIES = 50
MAX_ANALYSIS_ENTRIES = 30
MAX_CLOSED_ENTRIES = 10
PAGE_SIZE = 30  # rows per "older" page in the panel

# Guards _entries/_cursor and serializes the notification edge-detection
# that follows each row, so a live row and a REST catch-up can't interleave.
_ingest_lock = threading.RLock()
_entries = []  # panel-shaped entries, oldest first (see _entry_from_row)
_cursor = None  # highest row id ingested so far; GetResults?afterId= resumes from it

_state_lock = threading.Lock()

# One of "connecting" (initial, before the first hub.start() attempt
# completes), "connected", "reconnecting" (signalrcore's own
# with_automatic_reconnect is mid-retry - the SAME hub object may still
# recover without this module rebuilding anything), or "disconnected"
# (this connection is being torn down; _run_forever will rebuild a fresh
# one after backoff). This is the honest thing the add-on can actually
# know - it says nothing about whether the Workflow Service's own loop is still ticking,
# only whether the pipe to it is currently up.
_connection_state = "connecting"
_connection_lock = threading.Lock()


def _set_connection_state(state):
    global _connection_state
    with _connection_lock:
        _connection_state = state


def connection_status():
    with _connection_lock:
        return _connection_state


# Watchdog state - see _watchdog_loop below.
_current_hub = None
_current_closed = None  # the Event _connect_once blocks on for _current_hub
_current_hub_lock = threading.Lock()


def _read_state():
    try:
        return json.loads(STATEFILE.read_text(encoding="utf-8"))
    except Exception:
        return {"last_triggered": False, "last_auth_required": False}


def _write_state(state):
    SHARE.mkdir(parents=True, exist_ok=True)
    STATEFILE.write_text(json.dumps(state), encoding="utf-8")


def notify(title, message, url=None):
    """Best-effort push via the Supervisor's Home Assistant API proxy.

    Silently does nothing if notify_service isn't configured yet, inside
    the silence_start-silence_end window (dropped, not queued), or if
    the push itself fails - a notification failure must never take down
    the subscriber thread or hide a real market/auth event from the log.

    `url`, when given, goes in the payload's data.url - the HA companion
    app field that actually makes a notification open that URL when
    tapped. Putting a URL only in `message` (as plain text, the previous
    version of this function did only that) does NOT make it tappable -
    without data.url, tapping falls back to the app's default action,
    which opens Home Assistant itself at its own configured server URL,
    not anything mentioned in the message text.
    """
    if not NOTIFY_SERVICE or not SUPERVISOR_TOKEN:
        log.info("notify skipped (not configured): %s: %s", title, message)
        return
    if in_silence_window():
        log.info("notify skipped (silence window): %s: %s", title, message)
        return
    api_url = f"http://supervisor/core/api/services/notify/{NOTIFY_SERVICE}"
    body = {"title": title, "message": message}
    if url:
        body["data"] = {"url": url}
    payload = json.dumps(body).encode()
    req = urllib.request.Request(api_url, data=payload, method="POST", headers={
        "Authorization": f"Bearer {SUPERVISOR_TOKEN}",
        "Content-Type": "application/json",
    })
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except Exception as e:
        log.warning("notify failed: %s", e)


def _pascal(value):
    """Re-key a REST/topic (camelCase) payload to the PascalCase ui.py
    reads, recursively. One adapter at the boundary instead of casing
    logic spread through the renderer; values are untouched."""
    if isinstance(value, dict):
        return {(k[:1].upper() + k[1:]): _pascal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_pascal(v) for v in value]
    return value


def _entry_from_row(row, result):
    """Panel entry for any row carrying a result (Preview, Analysis,
    MarketClosed, or a kind added later - Kind stays a plain string here so
    an unknown one is tolerated, not rejected). receivedAt is the row's own
    RunAt, and RowId its database id (the key for GetResult and paging), so
    an entry keeps the same identity across add-on restarts."""
    entry = _pascal(result)
    # The panel's own vocabulary for a result: a check is a "Preview", an answered analysis an "Analysis".
    entry["Status"] = {"Checked": "Preview", "Analysed": "Analysis"}.get(row.status, row.status)
    # The chart reads the 5-minute series; xWeb now sends it as one CandleSeries among the others.
    series = next((c for c in entry.get("Candles") or [] if c.get("Timeframe") == "FiveMinute"), None)
    entry["EvalCandles"] = series.get("Candles", []) if series else []
    entry["RowId"] = row.id
    entry["receivedAt"] = row.run_at.timestamp()
    return entry


def _trim(entries):
    analyses = [e for e in entries if e.get("Status") == "Analysis"]
    closed = [e for e in entries if e.get("Status") == "MarketClosed"]
    normal = [e for e in entries if e.get("Status") not in ("Analysis", "MarketClosed")]
    kept = (analyses[-MAX_ANALYSIS_ENTRIES:] + closed[-MAX_CLOSED_ENTRIES:]
            + normal[-MAX_ENTRIES:])
    kept.sort(key=lambda e: e.get("receivedAt", 0))
    return kept


def history(limit=100):
    with _ingest_lock:
        return list(_entries[-limit:])


def latest():
    h = history(limit=1)
    return h[-1] if h else None


def _update_public_login_url(url):
    if not url:
        return
    global _public_login_url
    with _public_login_url_lock:
        _public_login_url = url


def _handle_auth_signal(required):
    """Login-required/resolved notification, deduped on transition.

    Single source of truth for last_auth_required so that the
    result rows' own auth-required status (wire value "SaxoAuthRequired")
    and the saxoapi.saxoauthstatus push - which can report the same transition
    independently, sometimes within moments of each other - can't
    double-notify. Self-locking: callers must NOT already
    hold _state_lock.
    """
    with _state_lock:
        state = _read_state()
        if required and not state.get("last_auth_required"):
            notify("Market Agent", f"Login required: {login_url()}", url=login_url())
        elif state.get("last_auth_required") and not required:
            notify("Market Agent", "Re-authenticated - Market Agent back online.")
            # SaxoAuthRequired ticks never touch last_triggered (see
            # _on_result_row), so it's frozen at whatever it was right
            # before the outage started - if that was already True, the
            # first real tick after reconnecting looks like "no change"
            # to the edge-detector and gets silently suppressed, even
            # though nothing was actually being evaluated during the gap
            # and Triggered=true coming back is real, new information.
            # Confirmed for real 2026-08-28: a threshold-met notification
            # never arrived for exactly this reason. Reset here so the
            # next real tick is always treated as a fresh transition.
            state["last_triggered"] = False
        state["last_auth_required"] = required
        _write_state(state)


def _on_data(args):
    # signalrcore hands invocation args as a plain list; every topic
    # broadcasts SendAsync("onData", topic, json, ct) - two arguments,
    # dispatched here by topic.
    try:
        topic, payload = args[0], args[1]
    except (IndexError, TypeError):
        return
    try:
        result = json.loads(payload)
    except ValueError:
        return
    if topic == TOPIC:
        _on_result_row(result)
    elif topic == AUTH_TOPIC:
        _on_auth_status_data(result)


def describe_reasons(reasons, current_price, baseline_price):
    """Reasons entries are the Workflow Service's own wire values
    ("PriceMove", "Volatility") - just the name of whichever threshold
    tripped, no direction. Direction has to come from CurrentPrice vs
    BaselinePrice, NOT from PriceMovePercent's sign - confirmed with the
    xWeb session that PriceMovePercent is Math.Abs(...) server-side, an
    unsigned magnitude. An earlier version of this function used
    PriceMovePercent > 0 as the direction test, which is a real bug: an
    unsigned value is never negative, so it always said "Upward" -
    caught 2026-09-23 when a confirmed-downward tick (verified against
    the server's own Evaluate() math) still showed "Upward price move"
    in the UI and a notification. Both ui.py's table/detail rendering
    and this module's own notify() call through here, so the two can't
    say something different for the same tick. Every reason other than
    PriceMove passes through unchanged.
    """
    if not reasons:
        return ""
    have_direction = current_price is not None and baseline_price is not None
    described = []
    for r in reasons:
        if r == "PriceMove" and have_direction:
            described.append("Upward price move" if current_price > baseline_price else "Downward price move")
        else:
            described.append(r)
    return ", ".join(described)


_seen_ids = set()
_history_loaded = False


def _on_result_row(raw, notify_events=True):
    """One tradeanalysis.tradeanalysisresultrow message / GetResults row. Idempotent on the
    row's id, so a live row that also arrives in a REST catch-up is only
    handled once.

    Validated against models.TradeAnalysisResultRow (mirrored from the
    Workflow Service's contract, see models.py's docstring for why it's
    hand-written rather than generated) before anything downstream trusts a
    single field off it - a rename/type change on xWeb's side now fails
    loudly here instead of silently producing None everywhere it's read.
    The stored entry is the raw result dict re-keyed to PascalCase, so
    unvalidated fields survive - validating doesn't mean narrowing what's
    kept.

    notify_events=False is for rows loaded as history: they populate the
    panel only, and never drive the login/threshold notifications.
    """
    global _cursor
    try:
        row = TradeAnalysisResultRow.model_validate(raw)
    except ValidationError as e:
        log.error("tradeanalysis.tradeanalysisresultrow row failed schema validation: %s", e)
        return

    with _ingest_lock:
        if row.id in _seen_ids:
            return
        _seen_ids.add(row.id)
        _cursor = row.id if _cursor is None else max(_cursor, row.id)
        # The baseline is on each result's own Metrics. Runs of other symbols or the other Saxo environment are for the webApp;
        # this panel is the configured symbol's, in its environment.
        if row.result is None or row.symbol.upper() != SYMBOL.upper() or row.environment != ENVIRONMENT:
            return
        # A failed analysis has no answer to show here.
        if row.status == "Failed":
            return

        entry = _entry_from_row(row, raw["result"])
        _entries.append(entry)
        _entries[:] = _trim(_entries)

        if not notify_events:
            return
        parsed = row.result
        auth_required = parsed.status == "SaxoAuthRequired"
        metrics = parsed.metrics
        triggered = bool(metrics and metrics.triggered)

        _update_public_login_url(parsed.public_login_url)
        _handle_auth_signal(auth_required)

        with _state_lock:
            state = _read_state()
            # An auth-required tick carries no metrics at all - don't let a
            # stale "still triggered" state silently persist through however
            # many auth-required ticks happen before someone logs back in.
            if not auth_required:
                if triggered and not state.get("last_triggered"):
                    reasons = describe_reasons(metrics.reasons if metrics else None,
                                                metrics.current_price if metrics else None,
                                                metrics.baseline_price if metrics else None)
                    notify("Market Agent",
                           f"{SYMBOL} threshold met" + (f" ({reasons})" if reasons else ""))
                state["last_triggered"] = triggered
            _write_state(state)


def _fetch_rows(**params):
    params = {"symbol": SYMBOL, "env": ENVIRONMENT, **params}
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    with _open(f"{RESULTS_URL}?{query}", timeout=15) as resp:
        return json.loads(resp.read().decode())


_full_cache = {}  # row id -> full entry; tiny, the panel only ever asks for the newest few
_FULL_CACHE_MAX = 4


def full_entry(row_id):
    """The full panel entry (with EvalCandles, UserContent, SystemPrompt)
    for one row, from GET GetResult?id=, or None if it was trimmed away
    (404) or the call failed. Cached per id, so re-rendering the page
    between checks costs nothing."""
    with _ingest_lock:
        cached = _full_cache.get(row_id)
    if cached is not None:
        return cached
    try:
        with _open(f"{RESULT_URL}?id={int(row_id)}", timeout=15) as resp:
            raw = json.loads(resp.read().decode())
        row = TradeAnalysisResultRow.model_validate(raw)
    except (urllib.error.URLError, ValueError, ValidationError) as e:
        log.warning("full result %s unavailable: %s", row_id, e)
        return None
    if row.result is None:
        return None
    entry = _entry_from_row(row, raw["result"])
    with _ingest_lock:
        while len(_full_cache) >= _FULL_CACHE_MAX:
            _full_cache.pop(next(iter(_full_cache)))
        _full_cache[row_id] = entry
    return entry


def page_before(row_id, limit=PAGE_SIZE):
    """One page of older summary entries (oldest first), straight from
    GetResults?beforeId=. Display-only: not merged into the in-memory view.
    Returns None if the call fails; a page shorter than `limit` means there
    is nothing older still."""
    try:
        rows = _fetch_rows(symbol=SYMBOL, env=ENVIRONMENT, beforeId=int(row_id), limit=limit)
    except (urllib.error.URLError, ValueError) as e:
        log.warning("older results page unavailable: %s", e)
        return None
    entries = []
    for raw in rows:
        try:
            row = TradeAnalysisResultRow.model_validate(raw)
        except ValidationError:
            continue
        if row.result is not None and row.status != "Failed":
            entries.append(_entry_from_row(row, raw["result"]))
    return {"entries": entries, "count": len(rows)}


def _sync_history():
    """Brings the panel's entries up to date from GetResults.

    First success: loads recent Checked and Analysed rows as history
    (no notifications) and runs only the newest Preview row through the
    notification logic, so the login/threshold state matches the live
    system without replaying old events. Afterwards: everything newer than
    the cursor, in order, as live rows - this is the post-reconnect
    catch-up, since tradeanalysis.tradeanalysisresultrow has no RequestLatest replay. Held
    under _ingest_lock so a live row can't be ingested between the fetch
    and the loop. Best-effort: a failure leaves _history_loaded False and
    the watchdog loop retries. Returns how many rows it newly ingested.
    """
    global _history_loaded
    with _ingest_lock:
        before = len(_seen_ids)
        try:
            if _history_loaded:
                for raw in _fetch_rows(afterId=_cursor, limit=600):
                    _on_result_row(raw)
                return len(_seen_ids) - before
            rows = (_fetch_rows(status="Checked", limit=MAX_ENTRIES)
                    + _fetch_rows(status="Analysed", limit=MAX_ANALYSIS_ENTRIES))
        except Exception as e:
            log.warning("market agent history sync failed: %s", e)
            return 0
        rows.sort(key=lambda r: r.get("id", 0))
        fresh = _cursor is None
        last_preview = max((r["id"] for r in rows if r.get("status") == "Checked"), default=None)
        for raw in rows:
            _on_result_row(raw, notify_events=fresh and raw.get("id") == last_preview)
        _history_loaded = True
        return len(_seen_ids) - before


def _on_auth_status_data(result):
    """saxoapi.saxoauthstatus - see AUTH_TOPIC's own comment for why this
    exists. Validated against models.SaxoAuthStatus, which is
    hand-maintained (not derived from an OpenAPI schema - xWeb has no
    REST endpoint for this class, see that model's own docstring).
    """
    entry = dict(result)
    entry["receivedAt"] = time.time()
    global _last_auth_status
    with _auth_status_lock:
        _last_auth_status = entry

    try:
        parsed = SaxoAuthStatus.model_validate(result)
    except ValidationError as e:
        log.error("saxoapi.saxoauthstatus payload failed schema validation: %s", e)
        return

    _update_public_login_url(parsed.public_login_url)
    _handle_auth_signal(not parsed.authenticated)


# resolve_auth_login_redirect()/_NoRedirect, and the /auth-login ingress
# route that called them, were removed 2026-08-26. That route relayed
# xWeb's real redirect Location through this add-on's own ingress path -
# which works fine for anything staying inside the already-authenticated
# ingress session (a browser tab that's separately logged into this same
# HA instance), but the in-panel pill opens with target="_blank" so HA's
# companion app hands the tap off to the *system* browser/app-external
# context, which does not carry the ingress session's own auth cookie.
# That external, cookie-less request to the ingress-relative URL hit
# HA's own login flow instead of ever reaching this add-on's route -
# stuck on Home Assistant's own domain, never actually redirected to the
# real login page. login_url() below is a real, standalone URL (either
# PublicLoginUrl straight off the broadcast, or the LAN/WAN fallback) -
# exactly what notify() already uses and has always worked externally,
# with no ingress session involved at all - so the pill now links there
# directly instead of through the ingress relay.


def trigger_real_run():
    """Fire a real (billed) analysis run. Returns (ok: bool, message: str).

    A synchronous request/response from ui.py's button handler, not part
    of the background subscriber - unrelated to the loop's own ticks.
    On a 401 this also fires the relogin notification immediately, since
    a manual click getting a 401 is the clearest, most immediate signal
    that the token is actually missing right now.
    """
    # No question: xWeb falls back to its configured TradeAnalysis:DefaultQuestion. xWeb answers at once with Running; the Analysed
    # row arrives on the topic when the run ends.
    req = urllib.request.Request(
        ANALYZE_URL, data=json.dumps({"symbol": SYMBOL, "environment": ENVIRONMENT}).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with _open(req, timeout=60) as resp:
            return True, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        if not signed_in():
            return False, "Signed out. Sign in again."
        if e.code == 401:
            notify("Market Agent", f"Login required: {login_url()}", url=login_url())
            return False, f"Authentication required. Log in: {login_url()}"
        return False, f"Workflow Service returned {e.code}: {body}"
    except Exception as e:
        return False, f"Could not reach the Workflow Service: {e}"


def _push_agent_config():
    """Makes sure the Workflow Service watches this panel's symbol, and pushes the configured thresholds to that workflow
    (POST /trade-analysis/MaintainWorkflow, which creates the workflow of the symbol and environment when there is none, so
    its loop starts). Called from _on_open - on every (re)connect, not just once at add-on startup - so a redeploy that lost
    the workflow is healed by the next reconnect, and a changed option is applied by the restart HA does on saving one.

    Fields left blank in this add-on's own config are omitted from the body, not sent as nulls - the Workflow Service only
    changes the settings present. Best-effort like notify(): a failed push must never take down the subscriber thread.
    """
    body = {"symbol": SYMBOL, "environment": ENVIRONMENT}
    if PRICE_MOVE_THRESHOLD_PERCENT:
        try:
            body["priceMoveThresholdPercent"] = float(PRICE_MOVE_THRESHOLD_PERCENT)
        except ValueError:
            log.warning("price_move_threshold_percent is not a number: %r", PRICE_MOVE_THRESHOLD_PERCENT)
    if VOLATILITY_THRESHOLD_PERCENT:
        try:
            body["volatilityThresholdPercent"] = float(VOLATILITY_THRESHOLD_PERCENT)
        except ValueError:
            log.warning("volatility_threshold_percent is not a number: %r", VOLATILITY_THRESHOLD_PERCENT)

    req = urllib.request.Request(WORKFLOW_URL, data=json.dumps(body).encode(), method="POST",
                                  headers={"Content-Type": "application/json"})
    try:
        _open(req, timeout=10).close()
    except Exception as e:
        log.warning("push workflow settings failed: %s", e)


def _connect_once():
    """Build, start, and block on one hub connection until it closes for
    good. Returns when there's nothing more this connection can do -
    the caller is responsible for deciding whether/when to retry.
    """
    _set_connection_state("connecting")
    closed = threading.Event()
    hub = (HubConnectionBuilder()
           # No verify_ssl override: the host needs a real certificate.
           .with_url(HUB_URL, options={"headers": {"Authorization": f"Bearer {_token}"}})
           .with_automatic_reconnect({
               "type": "raw",
               "keep_alive_interval": 10,
               "reconnect_interval": 5,
               "max_attempts": None,  # reconnect forever once connected
           })
           .build())
    hub.on("onData", _on_data)

    def _on_open():
        _set_connection_state("connected")
        # Subscribe is what actually adds this connection to the
        # server-side SignalR group the results are broadcast to
        # (Groups.AddToGroupAsync in StreamHub.Subscribe) - without it,
        # Clients.Group(Topic).SendAsync(...) never reaches this
        # connection at all, no matter how long it stays open. Must be
        # sent on every (re)connect, not just the first, since group
        # membership doesn't survive a reconnect either.
        hub.send("Subscribe", [TOPIC])
        hub.send("Subscribe", [AUTH_TOPIC])
        # tradeanalysis.tradeanalysisresultrow has no RequestLatest replay: subscribe first,
        # then load/catch up over REST (de-duplicated on row id), so no row
        # can fall in the gap between the two.
        _sync_history()
        # saxoapi.saxoauthstatus does replay: RequestLatest is what makes the auth
        # pill show a value immediately on connect rather than waiting on
        # the next login/refresh event.
        hub.send("RequestLatest", [AUTH_TOPIC])
        # Self-healing config push - see _push_agent_config's own docstring
        # for why this belongs on every (re)connect, not just once at
        # startup. A plain HTTP call, not a hub method - has nothing to do
        # with SignalR itself, it's just piggybacking on "a connection was
        # just (re)established" as the trigger.
        _push_agent_config()

    def _on_close():
        _set_connection_state("disconnected")
        closed.set()

    hub.on_open(_on_open)
    hub.on_reconnect(lambda: _set_connection_state("reconnecting"))
    hub.on_close(_on_close)
    if not hub.start():
        _set_connection_state("disconnected")
        raise RuntimeError("hub.start() returned False")

    global _current_hub, _current_closed
    with _current_hub_lock:
        _current_hub = hub
        _current_closed = closed
    try:
        closed.wait()
    finally:
        with _current_hub_lock:
            if _current_hub is hub:
                _current_hub = None
                _current_closed = None


def _run_forever():
    backoff = 5
    while True:
        _signed_in.wait()
        try:
            _connect_once()
            backoff = 5  # a connection that made it up at all resets backoff
        except Exception as e:
            log.warning("market agent hub connection failed: %s", e)
        time.sleep(backoff)
        backoff = min(backoff * 2, 300)


def _watchdog_loop():
    """Catches a connection that LOOKS alive but has gone deaf.

    Observed for real 2026-08-23: a client's connection survived the
    *backend* pod it was talking to being replaced (an xWeb redeploy)
    without erroring or reconnecting on its own - TCP stayed established,
    connection_status() kept saying "connected", but no further broadcast
    ever arrived. signalrcore's own keep_alive_interval didn't catch it -
    a ping that's written successfully to a half-dead socket doesn't
    prove the far end is still listening, and evidently nothing here was
    checking for a pong.

    Silence can't be the signal any more: results are only stored while
    the market is open and Saxo is authenticated, so a quiet topic is
    normal for hours. Instead every pass polls GetResults?afterId= - cheap,
    and also the retry for a failed connect-time load. A row that shows up
    over REST but never arrived on the hub proves the hub connection is
    deaf, so it is force-closed, letting _run_forever's existing
    backoff/reconnect loop rebuild it exactly as if it had failed on its
    own. hub.stop() is a documented-safe cross-thread call (it just closes
    the underlying websocket-client socket, same effect a real network
    failure would have).
    """
    while True:
        time.sleep(60)
        _watchdog_check()


def _watchdog_check():
    if not signed_in():
        return
    if connection_status() != "connected":
        # _run_forever already owns the reconnect. The hub does not say why it is refused, so ask over REST: _open
        # signs out if it is the sign-in.
        try:
            _fetch_rows(limit=1)
        except (urllib.error.URLError, ValueError):
            pass
        return
    if not _history_loaded:
        _sync_history()  # the connect-time load failed (xWeb up, results endpoint not yet)
        return
    if _sync_history() == 0:
        return
    log.warning("market agent got new rows over REST that the hub never delivered - forcing reconnect")
    _drop_connection()


def _drop_connection():
    with _current_hub_lock:
        hub = _current_hub
        closed = _current_closed
    if hub is not None:
        try:
            hub.stop()
        except Exception as e:
            log.warning("stale-connection stop() failed: %s", e)
    # hub.stop() alone is not enough: signalrcore 1.0.2 latches
    # manually_closing on the first call (every later stop() returns
    # immediately), and on a half-dead socket the close callback that would
    # fire _on_close never comes - so _connect_once stayed blocked on
    # closed.wait(), state stayed "connected", and this check re-fired every
    # pass to no effect (found 2026-09-30: no tick for 5 days, and a
    # stale saxoapi.saxoauthstatus kept the pill on "login required" through a
    # successful login). Releasing _connect_once directly lets _run_forever
    # abandon the dead hub and build a fresh one.
    if closed is not None:
        _set_connection_state("disconnected")
        closed.set()


def start_background_thread():
    # The pre-database local history; the Workflow Service owns it now.
    try:
        (SHARE / "log.jsonl").unlink(missing_ok=True)
    except OSError:
        pass
    if not XWEB_HOST:
        log.warning("workflow_service_host is not set in the add-on's options")
        return
    _load_token()
    t = threading.Thread(target=_run_forever, name="market-agent-hub", daemon=True)
    t.start()
    threading.Thread(target=_watchdog_loop, name="market-agent-watchdog", daemon=True).start()
