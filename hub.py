#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ODIRA Demo Hub - Step 1
=======================
A small program that sits between the 5-asset demo model (skid) and the ERP.

What it does:
  1. Receiving door : the model sends its message here when a knob moves.
  2. Reset door     : the model checks here to know when to turn lights green.
  3. Key check      : only a sender with the right key is accepted.
  4. Saves messages and ignores repeats.
  5. Test page      : shows the five machines and their current stage.

It needs only Python 3 (already on a Mac). Nothing else to install.

Start it with:   python3 hub.py
Stop it with :   Control + C

All data here is SIMULATED demo data.
"""

import argparse
import json
import os
import secrets
import socket
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# The five machines on the model. These IDs must never change.
ASSETS = ["MTR-01", "BRG-02", "GBX-03", "PMP-04", "FLT-05"]
ASSET_NAMES = {
    "MTR-01": "Drive motor",
    "BRG-02": "Bearing",
    "GBX-03": "Gearbox",
    "PMP-04": "Slurry pump",
    "FLT-05": "Utility air filter",
}

STAGES = ["S0", "S1", "S2", "S3", "S4"]
STAGE_LABELS = {
    "S0": "NORMAL",
    "S1": "SPIKE",
    "S2": "WATCH",
    "S3": "REVIEW",
    "S4": "CRITICAL",
}

EVENT_TYPES = ("STATUS_CHANGE", "HEARTBEAT", "BOOT")

# A knob wobbles a little even when nobody touches it.
# A knob move smaller than this is treated as "not moved".
KNOB_MOVE_LIMIT = 5.0

MAX_BODY_BYTES = 64 * 1024
MAX_SAVED_MESSAGES = 5000


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def lan_address():
    """Find this computer's address on the Wi-Fi network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no data is actually sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# --------------------------------------------------------------------------
# Settings (saved in data/config.json, made automatically on first start)
# --------------------------------------------------------------------------

def load_config(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, "config.json")
    defaults = {
        "port": 8080,
        "device_key": "",
        "skid_id": "SKID-B52-01",
        "model_timeout_seconds": 15,
    }
    cfg = dict(defaults)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    if not cfg.get("device_key"):
        # A fresh random key, made on this computer only.
        cfg["device_key"] = "odira_" + secrets.token_urlsafe(24)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return cfg


# --------------------------------------------------------------------------
# Reading and checking a message
# --------------------------------------------------------------------------

def norm_stage(value):
    if isinstance(value, bool):
        raise ValueError("stage must be S0 to S4")
    if isinstance(value, int) and 0 <= value <= 4:
        return "S%d" % value
    if isinstance(value, str):
        v = value.strip().upper()
        if v in STAGES:
            return v
        if v in ("0", "1", "2", "3", "4"):
            return "S" + v
    raise ValueError("stage must be S0 to S4, got %r" % (value,))


def norm_knob(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("knob must be a number from 0 to 100")
    if value < 0 or value > 100:
        raise ValueError("knob must be from 0 to 100, got %r" % (value,))
    return round(float(value), 1)


def norm_asset(value):
    if isinstance(value, str) and value.strip().upper() in ASSETS:
        return value.strip().upper()
    raise ValueError("unknown machine %r. Allowed: %s" % (value, ", ".join(ASSETS)))


def parse_message(payload, default_skid):
    """Turn a message into a simple list of (machine, stage, knob).

    Accepted shapes:
      A) {"assets": {"MTR-01": {"stage": "S3", "knob": 43}, ...}}
      B) {"assets": {"MTR-01": "S3", ...}}
      C) {"assets": [{"asset_id": "MTR-01", "stage": "S3", "knob": 43}, ...]}
      D) {"asset_id": "MTR-01", "trigger_state": "S3"}        (one machine)
      E) {"machines": {"machine1": 1, ...}}   old format: 1 = S0, 0 = S4
    """
    if not isinstance(payload, dict):
        raise ValueError("message must be a JSON object")

    skid_id = payload.get("skid_id") or payload.get("deviceId") or payload.get("source") or default_skid
    if not isinstance(skid_id, str):
        raise ValueError("skid_id must be text")

    event_type = payload.get("event_type", "STATUS_CHANGE")
    if not isinstance(event_type, str) or event_type.strip().upper() not in EVENT_TYPES:
        raise ValueError("event_type must be one of %s" % ", ".join(EVENT_TYPES))
    event_type = event_type.strip().upper()

    seq = payload.get("seq", payload.get("sequence"))
    if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int)):
        raise ValueError("seq must be a whole number")

    readings = []
    fmt = "new"

    if "assets" in payload:
        assets = payload["assets"]
        if isinstance(assets, dict):
            for key, val in assets.items():
                asset = norm_asset(key)
                if isinstance(val, dict):
                    stage = norm_stage(val.get("stage", val.get("trigger_state")))
                    knob = norm_knob(val.get("knob"))
                else:
                    stage = norm_stage(val)
                    knob = None
                readings.append((asset, stage, knob))
        elif isinstance(assets, list):
            for item in assets:
                if not isinstance(item, dict):
                    raise ValueError("each item in assets must be an object")
                asset = norm_asset(item.get("asset_id"))
                stage = norm_stage(item.get("stage", item.get("trigger_state")))
                readings.append((asset, stage, norm_knob(item.get("knob"))))
        else:
            raise ValueError("assets must be an object or a list")
    elif "asset_id" in payload:
        asset = norm_asset(payload.get("asset_id"))
        stage = norm_stage(payload.get("stage", payload.get("trigger_state")))
        readings.append((asset, stage, norm_knob(payload.get("knob"))))
    elif "machines" in payload:
        fmt = "old"
        machines = payload["machines"]
        if not isinstance(machines, dict):
            raise ValueError("machines must be an object")
        for i, asset in enumerate(ASSETS, start=1):
            key = "machine%d" % i
            if key not in machines:
                continue
            val = machines[key]
            if val in (1, True, "1"):
                readings.append((asset, "S0", None))
            elif val in (0, False, "0"):
                readings.append((asset, "S4", None))
            else:
                raise ValueError("%s must be 1 or 0" % key)
    elif event_type == "STATUS_CHANGE":
        raise ValueError("message has no machine data (expected 'assets')")

    seen = set()
    for asset, _, _ in readings:
        if asset in seen:
            raise ValueError("machine %s appears twice in one message" % asset)
        seen.add(asset)

    return {
        "skid_id": skid_id,
        "event_type": event_type,
        "seq": seq,
        "readings": readings,
        "format": fmt,
    }


# --------------------------------------------------------------------------
# Storage and the rules
# --------------------------------------------------------------------------

class Store:
    def __init__(self, db_path, config):
        self.config = config
        self.lock = threading.Lock()
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.last_seen = None        # when the model last talked to us
        self.heartbeats = 0
        self.last_seq = None
        self.last_skid = None
        self._setup()

    def _setup(self):
        c = self.db
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS asset_state (
                asset_id    TEXT PRIMARY KEY,
                stage       TEXT NOT NULL,
                knob        REAL,
                updated_at  TEXT,
                source      TEXT,
                reset_count INTEGER NOT NULL DEFAULT 0,
                model_stage TEXT,
                model_knob  REAL,
                override    INTEGER NOT NULL DEFAULT 0,
                ref_stage   TEXT,
                ref_knob    REAL
            );
            CREATE TABLE IF NOT EXISTS changes (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                at        TEXT NOT NULL,
                asset_id  TEXT NOT NULL,
                old_stage TEXT,
                new_stage TEXT NOT NULL,
                knob      REAL,
                source    TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at TEXT NOT NULL,
                source      TEXT NOT NULL,
                skid_id     TEXT,
                event_type  TEXT,
                seq         INTEGER,
                result      TEXT NOT NULL,
                note        TEXT,
                body        TEXT
            );
            """
        )
        for asset in ASSETS:
            c.execute(
                "INSERT OR IGNORE INTO asset_state (asset_id, stage, source) VALUES (?, 'S0', 'start')",
                (asset,),
            )
        c.commit()

    # ---- small helpers -------------------------------------------------

    def _log_message(self, source, parsed, result, note, raw):
        body = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        self.db.execute(
            "INSERT INTO messages (received_at, source, skid_id, event_type, seq, result, note, body) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                now_iso(),
                source,
                (parsed or {}).get("skid_id"),
                (parsed or {}).get("event_type"),
                (parsed or {}).get("seq"),
                result,
                note,
                body[:2000],
            ),
        )
        self.db.execute(
            "DELETE FROM messages WHERE id <= (SELECT MAX(id) FROM messages) - ?",
            (MAX_SAVED_MESSAGES,),
        )

    def _set_stage(self, row, stage, knob, source):
        """Write a new stage for one machine. Returns True if the stage changed."""
        at = now_iso()
        changed = row["stage"] != stage
        if changed:
            self.db.execute(
                "INSERT INTO changes (at, asset_id, old_stage, new_stage, knob, source) VALUES (?,?,?,?,?,?)",
                (at, row["asset_id"], row["stage"], stage, knob, source),
            )
        if changed or row["knob"] != knob:
            self.db.execute(
                "UPDATE asset_state SET stage=?, knob=?, updated_at=?, source=? WHERE asset_id=?",
                (stage, knob, at, source, row["asset_id"]),
            )
        return changed

    @staticmethod
    def _knob_close(a, b):
        if a is None or b is None:
            return True
        return abs(a - b) <= KNOB_MOVE_LIMIT

    def mark_model_seen(self):
        with self.lock:
            self.last_seen = time.time()

    # ---- a message arrives ---------------------------------------------

    def ingest(self, payload, source):
        """Handle one message. source is 'model' or 'manual'."""
        with self.lock:
            try:
                parsed = parse_message(payload, self.config["skid_id"])
            except ValueError as err:
                self._log_message(source, None, "rejected", str(err), payload)
                self.db.commit()
                return 400, {"ok": False, "error": str(err)}

            event_type = parsed["event_type"]
            seq = parsed["seq"]

            if source == "model":
                self.last_seen = time.time()
                self.last_skid = parsed["skid_id"]
                if event_type == "HEARTBEAT":
                    self.heartbeats += 1
                if event_type == "BOOT":
                    self.last_seq = None  # the model restarted, its counter starts again
                if seq is not None and event_type == "STATUS_CHANGE":
                    if self.last_seq is not None and seq == self.last_seq:
                        self._log_message(source, parsed, "repeat", "same seq as last message", payload)
                        self.db.commit()
                        return 200, {"ok": True, "result": "repeat", "changed": []}
                    self.last_seq = seq

            changed, held = [], []
            for asset, stage, knob in parsed["readings"]:
                row = self.db.execute(
                    "SELECT * FROM asset_state WHERE asset_id=?", (asset,)
                ).fetchone()

                if source == "manual":
                    # On-screen button. Keep it until the knob on the model is moved.
                    self.db.execute(
                        "UPDATE asset_state SET override=1, ref_stage=model_stage, ref_knob=model_knob "
                        "WHERE asset_id=?",
                        (asset,),
                    )
                    if self._set_stage(row, stage, knob, "manual"):
                        changed.append(asset)
                    continue

                # ---- message from the model ----
                self.db.execute(
                    "UPDATE asset_state SET model_stage=?, model_knob=? WHERE asset_id=?",
                    (stage, knob, asset),
                )
                if row["override"] and row["ref_stage"] is None:
                    # First time the model tells us about this machine after a
                    # manual button. Remember it as the starting point and wait.
                    self.db.execute(
                        "UPDATE asset_state SET ref_stage=?, ref_knob=? WHERE asset_id=?",
                        (stage, knob, asset),
                    )
                    held.append(asset)
                    continue
                if row["override"]:
                    same_as_before = (
                        row["ref_stage"] is not None
                        and stage == row["ref_stage"]
                        and self._knob_close(knob, row["ref_knob"])
                    )
                    if same_as_before:
                        # The knob has not moved since the reset / manual button.
                        held.append(asset)
                        continue
                    self.db.execute(
                        "UPDATE asset_state SET override=0, ref_stage=NULL, ref_knob=NULL WHERE asset_id=?",
                        (asset,),
                    )
                if self._set_stage(row, stage, knob, "model"):
                    changed.append(asset)

            if changed:
                result = "accepted"
            else:
                result = "no_change"
            if event_type != "HEARTBEAT" or changed:
                note = ""
                if changed:
                    note = "changed: " + ", ".join(changed)
                if held:
                    note = (note + " | " if note else "") + "waiting for knob move: " + ", ".join(held)
                if parsed["format"] == "old":
                    note = (note + " | " if note else "") + "old message format"
                self._log_message(source, parsed, result, note, payload)
            self.db.commit()

            return 200, {
                "ok": True,
                "result": result,
                "changed": changed,
                "waiting_for_knob_move": held,
                "resets": self._resets(),
                "server_time": now_iso(),
            }

    # ---- reset -----------------------------------------------------------

    def reset(self, asset_id=None):
        """Master reset (all machines) or reset of one machine."""
        with self.lock:
            targets = ASSETS if asset_id is None else [norm_asset(asset_id)]
            for asset in targets:
                row = self.db.execute(
                    "SELECT * FROM asset_state WHERE asset_id=?", (asset,)
                ).fetchone()
                needs_hold = row["model_stage"] not in (None, "S0")
                self.db.execute(
                    "UPDATE asset_state SET reset_count=reset_count+1, override=?, ref_stage=?, ref_knob=? "
                    "WHERE asset_id=?",
                    (
                        1 if needs_hold else 0,
                        row["model_stage"] if needs_hold else None,
                        row["model_knob"] if needs_hold else None,
                        asset,
                    ),
                )
                self._set_stage(row, "S0", None, "reset")
            self._log_message(
                "manual", {"event_type": "RESET"}, "accepted",
                "reset: " + ("all machines" if asset_id is None else targets[0]), {},
            )
            self.db.commit()
            return {"ok": True, "reset": targets, "resets": self._resets()}

    def _resets(self):
        rows = self.db.execute("SELECT asset_id, reset_count FROM asset_state").fetchall()
        counts = {r["asset_id"]: r["reset_count"] for r in rows}
        return {a: counts.get(a, 0) for a in ASSETS}

    # ---- answers for the model and the test page -------------------------

    def skid_state(self):
        with self.lock:
            rows = self.db.execute("SELECT asset_id, stage FROM asset_state").fetchall()
            stages = {r["asset_id"]: r["stage"] for r in rows}
            return {
                "skid_id": self.config["skid_id"],
                "simulated": True,
                "resets": self._resets(),
                "assets": {a: stages.get(a, "S0") for a in ASSETS},
                "server_time": now_iso(),
            }

    def dashboard(self):
        with self.lock:
            rows = {
                r["asset_id"]: r
                for r in self.db.execute("SELECT * FROM asset_state").fetchall()
            }
            assets = []
            for a in ASSETS:
                r = rows[a]
                assets.append({
                    "asset_id": a,
                    "name": ASSET_NAMES[a],
                    "stage": r["stage"],
                    "label": STAGE_LABELS[r["stage"]],
                    "knob": r["knob"],
                    "updated_at": r["updated_at"],
                    "source": r["source"],
                    "reset_count": r["reset_count"],
                    "waiting_for_knob_move": bool(r["override"]) and r["source"] in ("reset", "manual"),
                })
            changes = [
                dict(r) for r in self.db.execute(
                    "SELECT at, asset_id, old_stage, new_stage, knob, source FROM changes ORDER BY id DESC LIMIT 20"
                ).fetchall()
            ]
            messages = [
                dict(r) for r in self.db.execute(
                    "SELECT received_at, source, event_type, seq, result, note FROM messages ORDER BY id DESC LIMIT 15"
                ).fetchall()
            ]
            seconds_ago = None
            connected = False
            if self.last_seen is not None:
                seconds_ago = round(time.time() - self.last_seen, 1)
                connected = seconds_ago <= self.config["model_timeout_seconds"]
            return {
                "simulated": True,
                "server_time": now_iso(),
                "model": {
                    "connected": connected,
                    "seconds_since_last_message": seconds_ago,
                    "heartbeats": self.heartbeats,
                    "skid_id": self.last_skid,
                },
                "assets": assets,
                "changes": changes,
                "messages": messages,
            }


# --------------------------------------------------------------------------
# The test page
# --------------------------------------------------------------------------

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ODIRA Demo Hub - test page</title>
<style>
  :root { --ink:#16202b; --muted:#5b6876; --line:#d9dfe6; --bg:#f3f5f8; --card:#ffffff; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;
         color:var(--ink); background:var(--bg); }
  header { background:#0d2036; color:#fff; padding:14px 22px; display:flex; flex-wrap:wrap;
           gap:12px; align-items:center; justify-content:space-between; }
  header h1 { font-size:18px; margin:0; font-weight:600; }
  .sim { background:#e59a1a; color:#16202b; font-weight:700; font-size:12px; letter-spacing:.06em;
         padding:5px 10px; border-radius:4px; }
  main { max-width:1180px; margin:0 auto; padding:18px 22px 40px; }
  .bar { display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between;
         margin-bottom:16px; }
  .pill { display:inline-flex; align-items:center; gap:8px; padding:6px 12px; border-radius:999px;
          font-size:13px; font-weight:600; background:#fff; border:1px solid var(--line); }
  .dot { width:10px; height:10px; border-radius:50%; background:#9aa5b1; }
  .pill.on .dot { background:#1a7f37; } .pill.off .dot { background:#c62828; }
  button { font:inherit; font-size:13px; border:1px solid var(--line); background:#fff; color:var(--ink);
           padding:6px 10px; border-radius:6px; cursor:pointer; }
  button:hover { border-color:#8894a1; }
  button.main { background:#0d2036; color:#fff; border-color:#0d2036; font-weight:600; padding:8px 14px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px; }
  .card h2 { margin:0; font-size:17px; }
  .card .name { color:var(--muted); font-size:13px; margin-bottom:10px; }
  .chip { display:inline-block; padding:6px 10px; border-radius:6px; font-weight:700; font-size:14px; color:#fff; }
  .S0 { background:#1a7f37; } .S1 { background:#0b6bcb; }
  .S2 { background:#f2c200; color:#16202b; } .S3 { background:#d9730d; } .S4 { background:#c62828; }
  .facts { font-size:13px; color:var(--muted); margin:10px 0; line-height:1.55; }
  .facts b { color:var(--ink); font-weight:600; }
  .btns { display:flex; flex-wrap:wrap; gap:5px; }
  .btns button { padding:4px 7px; font-size:12px; }
  .auth { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:12px 0; }
  .auth input { font:inherit; padding:7px 9px; border:1px solid var(--line); border-radius:6px; }
  .auth-status { font-size:12px; color:var(--muted); }
  .small { font-size:12px; color:var(--muted); margin-top:6px; }
  h3 { font-size:15px; margin:26px 0 8px; }
  table { width:100%; border-collapse:collapse; background:#fff; border:1px solid var(--line);
          border-radius:10px; overflow:hidden; font-size:13px; }
  th, td { text-align:left; padding:7px 10px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { background:#eef1f5; font-weight:600; }
  tr:last-child td { border-bottom:none; }
  .wrap { overflow-x:auto; }
  #note { min-height:20px; font-size:13px; color:#c62828; font-weight:600; }
</style>
</head>
<body>
<header>
  <h1>ODIRA Demo Hub &mdash; test page (Step 1)</h1>
  <span class="sim">SIMULATED DATA &middot; TEST PAGE &middot; NOT FOR VISITORS</span>
</header>
<main>
  <div class="bar">
    <span id="conn" class="pill"><span class="dot"></span><span id="connText">Checking...</span></span>
    <button class="main" id="resetAll">Master reset (all machines to S0)</button>
  </div>
  <div class="auth">
    <label for="controlKey">Device key for remote controls:</label>
    <input id="controlKey" type="password" autocomplete="off" aria-label="Device key for remote controls">
    <button id="saveControlKey">Use key in this tab</button>
    <button id="clearControlKey">Clear key</button>
    <span class="auth-status" id="controlKeyStatus"></span>
  </div>
  <div id="note"></div>
  <div class="grid" id="grid"></div>
  <p class="small">The S0 to S4 buttons are a <b>manual simulation</b>. They follow the same steps as a real
  message from the model. Remote buttons require the device key; it is kept only in this browser tab.</p>

  <h3>Stage changes (latest first)</h3>
  <div class="wrap"><table><thead><tr><th>Time</th><th>Machine</th><th>From</th><th>To</th><th>Knob %</th><th>Came from</th></tr></thead>
  <tbody id="changes"></tbody></table></div>

  <h3>Messages received (latest first)</h3>
  <div class="wrap"><table><thead><tr><th>Time</th><th>From</th><th>Type</th><th>No.</th><th>Result</th><th>Note</th></tr></thead>
  <tbody id="messages"></tbody></table></div>
</main>
<script>
const STAGES = ["S0","S1","S2","S3","S4"];
const CONTROL_KEY_STORAGE = "odiraControlKey";
function el(tag, text, cls){ const e=document.createElement(tag); if(text!==undefined&&text!==null) e.textContent=text; if(cls) e.className=cls; return e; }
function timeOnly(iso){ return iso ? iso.substring(11,19) : "-"; }
function note(msg){ document.getElementById("note").textContent = msg || ""; }

const controlKeyInput = document.getElementById("controlKey");
const controlKeyStatus = document.getElementById("controlKeyStatus");
controlKeyInput.value = sessionStorage.getItem(CONTROL_KEY_STORAGE) || "";
controlKeyStatus.textContent = controlKeyInput.value ? "Key is set for this tab." : "Enter the key to use remote controls.";
document.getElementById("saveControlKey").onclick = () => {
  const key = controlKeyInput.value.trim();
  if (!key) {
    sessionStorage.removeItem(CONTROL_KEY_STORAGE);
    controlKeyStatus.textContent = "Enter the device key.";
    return;
  }
  sessionStorage.setItem(CONTROL_KEY_STORAGE, key);
  controlKeyInput.value = key;
  controlKeyStatus.textContent = "Key is set for this tab.";
};
document.getElementById("clearControlKey").onclick = () => {
  sessionStorage.removeItem(CONTROL_KEY_STORAGE);
  controlKeyInput.value = "";
  controlKeyStatus.textContent = "Key cleared.";
};

async function post(path, body){
  try {
    const headers = {"Content-Type":"application/json"};
    const key = controlKeyInput.value.trim() || sessionStorage.getItem(CONTROL_KEY_STORAGE);
    if (key) {
      sessionStorage.setItem(CONTROL_KEY_STORAGE, key);
      headers["x-device-key"] = key;
    }
    const r = await fetch(path, {method:"POST", headers:headers, body:JSON.stringify(body||{})});
    const j = await r.json().catch(()=>({}));
    note(r.ok ? "" : (j.error || ("Error " + r.status)));
  } catch(e){ note("Could not reach the hub."); }
  refresh();
}

function render(d){
  const conn = document.getElementById("conn"), ct = document.getElementById("connText");
  const m = d.model;
  if (m.seconds_since_last_message === null){ conn.className="pill"; ct.textContent="Model: no message received yet"; }
  else if (m.connected){ conn.className="pill on"; ct.textContent="Model connected (last message " + m.seconds_since_last_message + " s ago)"; }
  else { conn.className="pill off"; ct.textContent="Model NOT connected (last message " + Math.round(m.seconds_since_last_message) + " s ago)"; }

  const grid = document.getElementById("grid"); grid.replaceChildren();
  for (const a of d.assets){
    const c = el("div", null, "card");
    c.appendChild(el("h2", a.asset_id));
    c.appendChild(el("div", a.name, "name"));
    c.appendChild(el("span", a.stage + " " + a.label, "chip " + a.stage));
    const f = el("div", null, "facts");
    const rows = [["Knob", a.knob===null ? "-" : a.knob + " %"], ["Updated", timeOnly(a.updated_at)], ["Came from", a.source || "-"], ["Resets", String(a.reset_count)]];
    for (const [k,v] of rows){ const line=el("div"); line.appendChild(document.createTextNode(k + ": ")); line.appendChild(el("b", v)); f.appendChild(line); }
    if (a.waiting_for_knob_move) f.appendChild(el("div", "Waiting for the knob to be moved"));
    c.appendChild(f);
    const b = el("div", null, "btns");
    for (const s of STAGES){ const x=el("button", s); x.onclick=()=>post("/api/v1/demo/simulate",{asset_id:a.asset_id,stage:s}); b.appendChild(x); }
    const r = el("button", "Reset"); r.onclick=()=>post("/api/v1/demo/reset",{asset_id:a.asset_id}); b.appendChild(r);
    c.appendChild(b);
    grid.appendChild(c);
  }
  const ch = document.getElementById("changes"); ch.replaceChildren();
  for (const x of d.changes){ const tr=el("tr");
    for (const v of [timeOnly(x.at), x.asset_id, x.old_stage||"-", x.new_stage, x.knob===null?"-":x.knob, x.source]) tr.appendChild(el("td", String(v)));
    ch.appendChild(tr); }
  if (!d.changes.length){ const tr=el("tr"); const td=el("td","No changes yet"); td.colSpan=6; tr.appendChild(td); ch.appendChild(tr); }
  const ms = document.getElementById("messages"); ms.replaceChildren();
  for (const x of d.messages){ const tr=el("tr");
    for (const v of [timeOnly(x.received_at), x.source, x.event_type||"-", x.seq===null?"-":x.seq, x.result, x.note||""]) tr.appendChild(el("td", String(v)));
    ms.appendChild(tr); }
  if (!d.messages.length){ const tr=el("tr"); const td=el("td","No messages yet"); td.colSpan=6; tr.appendChild(td); ms.appendChild(tr); }
}

async function refresh(){
  try { const r = await fetch("/api/v1/demo/dashboard"); render(await r.json()); }
  catch(e){ document.getElementById("connText").textContent = "Hub is not running"; document.getElementById("conn").className="pill off"; }
}
document.getElementById("resetAll").onclick = () => post("/api/v1/demo/reset", {});
refresh(); setInterval(refresh, 1000);
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# The web doors
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    store = None      # set in main()
    config = None
    server_version = "ODIRADemoHub/1"

    def log_message(self, fmt, *args):
        pass  # keep the Terminal window quiet

    # ---- helpers ----
    def _send(self, code, obj=None, html=None):
        if html is not None:
            data = html.encode("utf-8")
            ctype = "text/html; charset=utf-8"
        else:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _has_key(self):
        key = self.config["device_key"]
        got = self.headers.get("x-device-key", "")
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            got = got or auth[7:].strip()
        return bool(got) and secrets.compare_digest(got.encode(), key.encode())

    def _is_this_mac(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > MAX_BODY_BYTES:
            return None, "message is too big"
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw.strip():
            return {}, None
        try:
            return json.loads(raw.decode("utf-8")), None
        except (ValueError, UnicodeDecodeError):
            return None, "message is not valid JSON"

    # ---- GET ----
    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/":
            return self._send(200, html=PAGE)
        if path == "/health":
            return self._send(200, {"ok": True, "server_time": now_iso()})
        if path == "/api/v1/demo/dashboard":
            return self._send(200, self.store.dashboard())
        if path == "/api/v1/demo/skid-state":
            if not (self._has_key() or self._is_this_mac()):
                return self._send(401, {"ok": False, "error": "wrong or missing key"})
            if self._has_key():
                self.store.mark_model_seen()
            return self._send(200, self.store.skid_state())
        return self._send(404, {"ok": False, "error": "no such address"})

    # ---- POST ----
    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        body, err = self._read_json()

        if path == "/api/v1/demo/skid-event":
            if not self._has_key():
                print("  [refused] message with wrong or missing key from %s" % self.client_address[0])
                return self._send(401, {"ok": False, "error": "wrong or missing key"})
            if err:
                return self._send(400, {"ok": False, "error": err})
            code, out = self.store.ingest(body, "model")
            if out.get("changed"):
                print("  [model] changed: %s" % ", ".join(out["changed"]))
            elif code != 200:
                print("  [model] message rejected: %s" % out.get("error"))
            return self._send(code, out)

        if path in ("/api/v1/demo/simulate", "/api/v1/demo/reset"):
            if not (self._is_this_mac() or self._has_key()):
                return self._send(403, {"ok": False, "error": "Remote controls need the current device key. Enter it in the test page and try again."})
            if err:
                return self._send(400, {"ok": False, "error": err})
            if not isinstance(body, dict):
                return self._send(400, {"ok": False, "error": "message must be a JSON object"})
            if path == "/api/v1/demo/reset":
                try:
                    out = self.store.reset(body.get("asset_id"))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                print("  [reset] %s" % ", ".join(out["reset"]))
                return self._send(200, out)
            code, out = self.store.ingest(body, "manual")
            if out.get("changed"):
                print("  [manual] changed: %s" % ", ".join(out["changed"]))
            return self._send(code, out)

        return self._send(404, {"ok": False, "error": "no such address"})


def main():
    parser = argparse.ArgumentParser(description="ODIRA Demo Hub (Step 1)")
    parser.add_argument("--port", type=int, help="port number (default 8080)")
    parser.add_argument("--data-dir", default=os.path.join(BASE_DIR, "data"),
                        help="folder for settings and saved messages")
    args = parser.parse_args()

    config = load_config(args.data_dir)
    port = args.port or int(config["port"])
    store = Store(os.path.join(args.data_dir, "hub.db"), config)
    Handler.store = store
    Handler.config = config

    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    except OSError as e:
        print("Could not start on port %d (%s)." % (port, e))
        print("Something else is using it. Try:  python3 hub.py --port 8090")
        sys.exit(1)
    server.daemon_threads = True

    configured_public_url = os.environ.get("ODIRA_PUBLIC_URL", "").strip()
    if configured_public_url:
        public_url = configured_public_url.rstrip("/")
        parsed_url = urlparse(public_url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            parser.error("ODIRA_PUBLIC_URL must be an http:// or https:// URL")
        page_line = " Live test page        : %s" % public_url
    else:
        ip = lan_address()
        public_url = "http://%s:%d" % (ip, port)
        page_line = " Test page on this Mac : http://localhost:%d" % port

    line = "=" * 66
    print(line)
    print(" ODIRA Demo Hub is running.   (SIMULATED demo data)")
    print(line)
    print(page_line)
    print("")
    print(" Give these to Soumya for the model:")
    print("   Send messages to    : %s/api/v1/demo/skid-event" % public_url)
    print("   Check for reset at  : %s/api/v1/demo/skid-state" % public_url)
    print("   Key                 : %s" % config["device_key"])
    print("")
    if not configured_public_url:
        print(" The Mac and the model must be on the same Wi-Fi.")
    print(" To stop: press Control + C")
    print(line)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
