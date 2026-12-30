# -*- coding: utf-8 -*-
"""Provider: Antigravity  (Cloud Code retrieveUserQuotaSummary + antigravity-usage --json)。"""

import os
import re
import json
import time
import urllib.request
import urllib.error

from ..constants import HOME
from ..config import DEFAULT_CONFIG
from ..state import antigravity_lock, _antigravity_cache
from ..utils import parse_dt, run_cmd, resolve_cmd
from ..redact import mask_path, redact_text
from ..wsl import (
    _provider_uses_wsl,
    _wsl_running_status,
    _wsl_label,
    _resolve_wsl_exe,
    _wsl_linux_command_exists,
    _wsl_linux_command_path,
    build_wsl_cmd,
    run_wsl_cmd,
)
from .types import make_window

# Antigravity の共通枠(quota pool)。実データ上、モデルは Gemini 枠と
# Claude+GPT-OSS 枠の2枠に分かれる。ファミリ(モデル名/グループ名のキーワード)で
# 常にこの2枠へ分け、表示順もこの定義順に固定する(Gemini を上段、Claude / GPT-OSS を下段)。
ANTIGRAVITY_POOLS = [
    ("Gemini", ("gemini",)),
    ("Claude / GPT-OSS", ("claude", "gpt")),
]

# 期間別バケットの表示順とラベル。Claude Code / Codex と同じく短期(5時間)→長期(週間)の順。
ANTIGRAVITY_PERIODS = [
    ("5h", "5時間"),
    ("weekly", "週間"),
]

# NanoBanana 系画像生成モデルは Gemini 枠と同一クォータを共有するため、独立枠として重複表示しない。
NANOBANANA_KEYWORDS = ("nano banana", "nanobanana")

# Cloud Code クォータ集計エンドポイント。agy CLI の自動呼び出しは端末が一瞬開くため使わず、
# antigravity-usage login が保存した OAuth トークン(読取専用)を用いて HTTPS で直接取得する。
# User-Agent は antigravity/hub/<ver> 形式でないと Gemini Models グループが省略されるため注意。
ANTIGRAVITY_SUMMARY_URLS = (
    "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
    "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
)
ANTIGRAVITY_SUMMARY_UA = "antigravity/hub/2.43.1"


def _is_nanobanana_model(name, model_id=""):
    """NanoBanana 系(Gemini 同一枠の画像モデル)かどうかを判定する。
    'Nano Banana 3' / 'gemini-nano-banana-3' / 'nano_banana' 等の表記揺れを吸収するため、
    空白・ハイフン・アンダースコアを除去した文字列でも判定する。"""
    combined = f"{name or ''} {model_id or ''}".lower()
    compact = re.sub(r"[\s_-]+", "", combined)
    if "nanobanana" in compact or any(kw in combined for kw in NANOBANANA_KEYWORDS):
        return True
    mid_low = str(model_id or "").lower()
    if "image" in mid_low and "gemini" in mid_low:
        return True
    return False


def _antigravity_pool_of(name, model_id=""):
    """モデル名・モデルIDから所属する共通枠ラベルを返す。既知ファミリ外なら None。"""
    combined = f"{name or ''} {model_id or ''}".lower()
    for label, keywords in ANTIGRAVITY_POOLS:
        if any(kw in combined for kw in keywords):
            return label
    return None


def _normalize_reset_dt(raw):
    """リセット時刻を aware datetime に変換する。未使用枠の epoch 初期値(1970年以前)は None。"""
    dt = parse_dt(raw)
    if dt is not None and dt.year <= 1970:
        return None
    return dt


def _fraction_to_pct(value):
    """0..1 の割合または 0..100 の百分率を 0..100 の float に正規化する。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        pct = value * 100.0 if value <= 1.0 else float(value)
        return max(0.0, min(100.0, pct))
    return None


def _read_antigravity_auth_from_dir(cfg_dir):
    """antigravity-usage の設定ディレクトリから (accessToken, expiresAt, projectId) を読む。"""
    if not cfg_dir or not os.path.isdir(cfg_dir):
        return None, None, None
    tokens = None
    global_cfg = os.path.join(cfg_dir, "config.json")
    if os.path.isfile(global_cfg):
        try:
            with open(global_cfg, "r", encoding="utf-8") as f:
                gdata = json.load(f)
            active = gdata.get("activeAccount") if isinstance(gdata, dict) else None
            if isinstance(active, str) and active.strip():
                safe = re.sub(r"[^a-zA-Z0-9@._-]", "_", active.strip())
                if safe not in ("", ".", ".."):
                    acct_tokens = os.path.join(cfg_dir, "accounts", safe, "tokens.json")
                    if os.path.isfile(acct_tokens):
                        with open(acct_tokens, "r", encoding="utf-8") as tf:
                            tokens = json.load(tf)
        except Exception:
            tokens = None
    if not isinstance(tokens, dict):
        legacy_tokens = os.path.join(cfg_dir, "tokens.json")
        if os.path.isfile(legacy_tokens):
            try:
                with open(legacy_tokens, "r", encoding="utf-8") as tf:
                    tokens = json.load(tf)
            except Exception:
                tokens = None
    if not isinstance(tokens, dict):
        return None, None, None
    access_token = tokens.get("accessToken") or tokens.get("access_token")
    expires_at = tokens.get("expiresAt") or tokens.get("expires_at")
    project_id = tokens.get("projectId") or tokens.get("project_id")
    if not isinstance(access_token, str) or not access_token.strip():
        return None, None, None
    return access_token.strip(), expires_at, (str(project_id).strip() if project_id else None)


def _read_antigravity_auth(cfg):
    """antigravity-usage login が保存した OAuth トークン情報を読み取り専用で取得する。
    返り値は (access_token, expires_at_ms, project_id)。未ログイン時は (None, None, None)。"""
    if _provider_uses_wsl(cfg, "antigravity"):
        if not _wsl_linux_command_exists(cfg, "python3"):
            return None, None, None
        code = (
            "import json, os, re, sys\n"
            "base = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')\n"
            "d = os.path.join(base, 'antigravity-usage')\n"
            "tok = None\n"
            "gc = os.path.join(d, 'config.json')\n"
            "if os.path.isfile(gc):\n"
            "    try:\n"
            "        active = json.load(open(gc, encoding='utf-8')).get('activeAccount')\n"
            "        if isinstance(active, str) and active.strip():\n"
            "            safe = re.sub(r'[^a-zA-Z0-9@._-]', '_', active.strip())\n"
            "            if safe not in ('', '.', '..'):\n"
            "                p = os.path.join(d, 'accounts', safe, 'tokens.json')\n"
            "                if os.path.isfile(p):\n"
            "                    tok = json.load(open(p, encoding='utf-8'))\n"
            "    except Exception:\n"
            "        tok = None\n"
            "if not isinstance(tok, dict):\n"
            "    lp = os.path.join(d, 'tokens.json')\n"
            "    if os.path.isfile(lp):\n"
            "        try:\n"
            "            tok = json.load(open(lp, encoding='utf-8'))\n"
            "        except Exception:\n"
            "            tok = None\n"
            "if not isinstance(tok, dict):\n"
            "    sys.exit(2)\n"
            "out = {\n"
            "    'accessToken': tok.get('accessToken') or tok.get('access_token'),\n"
            "    'expiresAt': tok.get('expiresAt') or tok.get('expires_at'),\n"
            "    'projectId': tok.get('projectId') or tok.get('project_id'),\n"
            "}\n"
            "sys.stdout.write(json.dumps(out))\n"
        )
        rc, out, _err = run_wsl_cmd(cfg, ["python3", "-c", code], timeout=15)
        if rc != 0 or not out.strip():
            return None, None, None
        try:
            parsed = json.loads(out)
        except Exception:
            return None, None, None
        token = parsed.get("accessToken")
        if not isinstance(token, str) or not token.strip():
            return None, None, None
        pid = parsed.get("projectId")
        return token.strip(), parsed.get("expiresAt"), (str(pid).strip() if pid else None)

    appdata = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")
    return _read_antigravity_auth_from_dir(os.path.join(appdata, "antigravity-usage"))


def _auth_token_is_fresh(token, expires_at, margin_sec=60):
    if not token:
        return False
    if expires_at is None:
        return True
    try:
        val = float(expires_at)
        if val > 1e12:
            val /= 1000.0
        return val > (time.time() + margin_sec)
    except (TypeError, ValueError):
        return True


def _request_quota_summary(token, project_id=None):
    """Cloud Code retrieveUserQuotaSummary を呼び出し、(data_dict or None, http_code, error_msg) を返す。"""
    payload = {"project": project_id} if project_id else {}
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": ANTIGRAVITY_SUMMARY_UA,
    }
    last_code = None
    last_err = None
    for url in ANTIGRAVITY_SUMMARY_URLS:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            if isinstance(raw, dict):
                return raw, 200, None
        except urllib.error.HTTPError as e:
            last_code = e.code
            last_err = f"HTTP {e.code}"
            if e.code in (401, 429):
                return None, e.code, last_err
        except Exception as e:
            last_err = mask_path(redact_text(str(e)))[:150]
    return None, last_code, last_err


def _classify_summary_pool(group_name, bucket_id=""):
    low = f"{group_name or ''} {bucket_id or ''}".lower()
    if "gemini" in low:
        return "Gemini"
    if any(k in low for k in ("claude", "gpt", "3p", "third")):
        return "Claude / GPT-OSS"
    return None


def _classify_summary_period(window_val, bucket_id="", display_name=""):
    low = f"{window_val or ''} {bucket_id or ''} {display_name or ''}".lower()
    if any(k in low for k in ("weekly", "week", "7d", "seven")):
        return "weekly"
    if any(k in low for k in ("5h", "five", "5_hour", "5-hour")):
        return "5h"
    return None


def _parse_quota_summary(data):
    """retrieveUserQuotaSummary の JSON から {pool_label: {period_key: window}} を抽出する。"""
    if not isinstance(data, dict):
        return {}
    groups = data.get("groups")
    if not isinstance(groups, list) and isinstance(data.get("response"), dict):
        groups = data["response"].get("groups")
    if not isinstance(groups, list):
        return {}

    by_pool = {}
    for g in groups:
        if not isinstance(g, dict):
            continue
        gname = g.get("displayName") or g.get("name") or g.get("groupId") or ""
        if _is_nanobanana_model(gname):
            continue
        buckets = g.get("buckets")
        if not isinstance(buckets, list):
            continue
        for b in buckets:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("bucketId") or b.get("bucket_id") or "")
            bdisp = str(b.get("displayName") or b.get("display_name") or "")
            if _is_nanobanana_model(bdisp, bid):
                continue
            pool = _classify_summary_pool(gname, bid)
            period = _classify_summary_period(b.get("window"), bid, bdisp)
            if not pool or not period:
                continue

            raw_frac = None
            for fk in ("remainingFraction", "remaining_fraction",
                       "remainingPercentage", "remaining_percentage"):
                if fk in b and b[fk] is not None:
                    raw_frac = b[fk]
                    break
            reset_at = _normalize_reset_dt(b.get("resetTime") or b.get("reset_time"))
            rp = _fraction_to_pct(raw_frac)
            # Protobuf JSON 直列化では 0.0(枯渇)のとき remainingFraction キー自体が
            # 省略されることがある。枯渇フラグまたは有効な未来のリセット時刻がある場合は 0% とみなす。
            if rp is None and (bool(b.get("isExhausted")) or reset_at is not None):
                rp = 0.0

            period_label = dict(ANTIGRAVITY_PERIODS)[period]
            win = make_window(f"{pool} ({period_label})", remaining_pct=rp, reset_at=reset_at)
            prev = by_pool.setdefault(pool, {}).get(period)
            if prev is None or (
                win["remaining_pct"] is not None
                and (prev["remaining_pct"] is None or win["remaining_pct"] < prev["remaining_pct"])
            ):
                by_pool[pool][period] = win
    return by_pool


def _walk_find_models(obj, found, parent_key=None, depth=0):
    """JSON を再帰的に走査し、remaining 系 + reset 系を持つオブジェクトを収集。
    モデル名が辞書のキー(例 {"models":{"Gemini 3.5 Flash":{...}}})の場合は
    parent_key を名前として採用する。
    入力は信頼できる CLI 出力だが、想定外に深くネストした JSON でのスタック超過を
    避けるため depth に上限を設け、超えたら打ち切る。"""
    if depth > 50:
        return
    if isinstance(obj, dict):
        keys = {k.lower(): k for k in obj.keys()}
        remain_key = None
        for cand in ("remainingfraction", "remaining_fraction", "remaining",
                     "remainingpercentage", "remaining_percentage",
                     "remainingpercent", "remaining_percent", "fraction"):
            if cand in keys:
                remain_key = keys[cand]
                break
        used_key = None
        for cand in ("used_percent", "usedpercent", "used", "usage", "usagepercent"):
            if cand in keys:
                used_key = keys[cand]
                break
        reset_key = None
        for cand in ("resettime", "reset_time", "reset", "resetat", "reset_at",
                     "resets_at", "resetsat"):
            if cand in keys:
                reset_key = keys[cand]
                break
        if (remain_key or used_key):
            name = None
            for cand in ("name", "model", "modelname", "model_name", "displayname",
                         "display_name", "label", "modelid", "id"):
                if cand in keys:
                    name = obj[keys[cand]]
                    break
            if name is None and parent_key is not None:
                name = parent_key
            model_id = None
            for cand in ("modelid", "model_id", "id"):
                if cand in keys and isinstance(obj[keys[cand]], str):
                    model_id = obj[keys[cand]]
                    break
            # オートコンプリート専用フラグ(あれば)
            auto = False
            for cand in ("isautocompleteonly", "autocompleteonly", "autocomplete"):
                if cand in keys and bool(obj[keys[cand]]):
                    auto = True
                    break
            found.append({
                "name": name,
                "model_id": model_id,
                "remain_raw": obj.get(remain_key) if remain_key else None,
                "used_raw": obj.get(used_key) if used_key else None,
                "reset_raw": obj.get(reset_key) if reset_key else None,
                "auto": auto,
            })
        for k, v in obj.items():
            _walk_find_models(v, found, parent_key=k, depth=depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk_find_models(v, found, parent_key=parent_key, depth=depth + 1)


def _antigravity_npx_pkg(cfg):
    version = str(cfg.get("antigravity_usage_version", "") or "").strip()
    if version and not re.fullmatch(r"[0-9A-Za-z._-]+", version):
        version = DEFAULT_CONFIG["antigravity_usage_version"]
    return f"antigravity-usage@{version}" if version else "antigravity-usage"


def build_antigravity_cmd(cfg):
    """antigravity-usage 実行コマンドを決める。返り値は (cmd or None, reason)。
    cmd が None のとき reason に理由(ユーザー向けメッセージ)を入れる。"""
    if _provider_uses_wsl(cfg, "antigravity"):
        if not _resolve_wsl_exe():
            return None, "wsl.exe が見つかりません。WSL を有効化してから再実行してください。"
        fallback = bool(cfg.get("antigravity_npx_fallback", False))
        pkg = _antigravity_npx_pkg(cfg)
        exe = _wsl_linux_command_path(cfg, "antigravity-usage")
        if exe:
            return build_wsl_cmd(cfg, [exe, "--json"]), None
        if fallback:
            npx = _wsl_linux_command_path(cfg, "npx")
            if npx:
                return build_wsl_cmd(cfg, [npx, "-y", pkg, "--json"]), None
            return None, "Linux 側の antigravity-usage も npx も見つかりません。WSL 側で npm i -g antigravity-usage を実行してください。"
        return None, "Linux 側の antigravity-usage が見つかりません。WSL 側で npm i -g antigravity-usage を実行するか、antigravity_npx_fallback を有効化してください。"

    paths_cfg = cfg.get("paths", {})
    if not isinstance(paths_cfg, dict):
        paths_cfg = {}
    exe = resolve_cmd("antigravity-usage", paths_cfg.get("antigravity_usage", ""))
    if exe:
        return [exe, "--json"], None
    # ローカルに見つからない場合の npx フォールバック。常駐アプリが裏で npm から
    # コードを取得・実行することになるため、既定では無効(opt-in)。
    if not cfg.get("antigravity_npx_fallback", False):
        return None, ("antigravity-usage が見つかりません。`npm i -g antigravity-usage` で導入するか、"
                      "設定で antigravity_npx_fallback を有効化してください。")
    npx = resolve_cmd("npx")
    if not npx:
        return None, "antigravity-usage も npx も見つかりません。`npm i -g antigravity-usage` を実行してください。"
    # 版固定でサプライチェーンリスクを抑える(空なら無印=最新だが非推奨)。
    pkg = _antigravity_npx_pkg(cfg)
    return [npx, "-y", pkg, "--json"], None


def _parse_antigravity_cli_json(out):
    """antigravity-usage --json の出力文字列を解析し、(pools_dict, others_list, error_or_None) を返す。"""
    try:
        data = json.loads(out)
    except Exception:
        m = re.search(r"[\{\[].*[\}\]]", out, re.S)
        if not m:
            return {}, [], "antigravity-usage の出力を解釈できませんでした。"
        try:
            data = json.loads(m.group(0))
        except Exception:
            return {}, [], "antigravity-usage の JSON 解析に失敗しました。"

    found = []
    _walk_find_models(data, found)
    if not found:
        return {}, [], "モデル使用量の項目が見つかりませんでした(--probe で生データ確認)。"

    def remaining_pct_of(item):
        rp = _fraction_to_pct(item["remain_raw"])
        if rp is not None:
            return rp
        up = _fraction_to_pct(item["used_raw"])
        if up is not None:
            return max(0.0, 100.0 - up)
        return None

    seen = set()
    raw_windows = []
    for item in found:
        # オートコンプリート専用モデルと NanoBanana 系(Gemini 同一枠)は除外する。
        if item.get("auto"):
            continue
        name = str(item["name"]) if item["name"] is not None else "model"
        model_id = str(item.get("model_id") or "")
        if _is_nanobanana_model(name, model_id):
            continue
        key = (name.lower(), model_id.lower()) if model_id else name.lower()
        if key in seen:
            continue
        seen.add(key)
        rp = remaining_pct_of(item)
        reset_at = _normalize_reset_dt(item["reset_raw"])
        w = make_window(name, remaining_pct=rp, reset_at=reset_at)
        w["_model_id"] = model_id
        raw_windows.append(w)

    pools = {}      # pool_label -> repr_window
    grouped = {}    # pool_label -> [window, ...]
    others = []     # 既知の枠に属さないモデル(将来の新ファミリ等)
    for w in raw_windows:
        pool = _antigravity_pool_of(w["label"], w.pop("_model_id", ""))
        if pool is None:
            others.append(w)
        else:
            grouped.setdefault(pool, []).append(w)

    def _remaining_key(w):
        return w["remaining_pct"] if w["remaining_pct"] is not None else float("inf")

    for pool_label, _keywords in ANTIGRAVITY_POOLS:
        group = grouped.get(pool_label)
        if not group:
            continue
        repr_w = dict(min(group, key=_remaining_key))
        repr_w["label"] = f"{pool_label} (共通枠)"
        pools[pool_label] = repr_w

    others.sort(key=_remaining_key)
    if not pools and not others:
        return {}, [], "モデルを抽出できませんでした(--probe で生データ確認)。"
    return pools, others, None


def provider_antigravity(cfg):
    res = {"name": "Antigravity", "ok": False, "error": None, "windows": [], "note": ""}
    use_wsl = _provider_uses_wsl(cfg, "antigravity")
    source = _wsl_label(cfg) if use_wsl else "Windows"
    if use_wsl:
        ready, message = _wsl_running_status(cfg)
        if not ready:
            res["error"] = message
            return res

    cli_ran = False
    cli_rc = None
    cli_out = ""
    cli_err = ""
    cli_reason = None

    def _ensure_cli_ran():
        nonlocal cli_ran, cli_rc, cli_out, cli_err, cli_reason
        if cli_ran:
            return
        cli_ran = True
        cmd, reason = build_antigravity_cmd(cfg)
        if not cmd:
            cli_reason = reason
            return
        cli_rc, cli_out, cli_err = run_cmd(cmd, timeout=60)

    # 1) 週間枠+5時間枠を含む retrieveUserQuotaSummary を優先取得(90秒キャッシュ)。
    summary_data = None
    with antigravity_lock:
        if (_antigravity_cache["data"] is not None
                and _antigravity_cache.get("source") == source
                and (time.time() - _antigravity_cache["ts"]) < 90):
            summary_data = _antigravity_cache["data"]

    if summary_data is None:
        token, expires_at, project_id = _read_antigravity_auth(cfg)
        if token and (not _auth_token_is_fresh(token, expires_at) or not project_id):
            # トークン期限切れ/projectId未解決時は antigravity-usage --json を1回実行して
            # antigravity-usage 側の OAuth トークン自動更新を走らせてから再読込する。
            _ensure_cli_ran()
            token, expires_at, project_id = _read_antigravity_auth(cfg)

        if _auth_token_is_fresh(token, expires_at):
            summary_data, http_code, _err = _request_quota_summary(token, project_id)
            if http_code == 401 and not cli_ran:
                _ensure_cli_ran()
                token2, expires_at2, project_id2 = _read_antigravity_auth(cfg)
                if _auth_token_is_fresh(token2, expires_at2) and token2 != token:
                    summary_data, _hc, _err = _request_quota_summary(token2, project_id2)
            if summary_data is not None:
                with antigravity_lock:
                    _antigravity_cache["ts"] = time.time()
                    _antigravity_cache["data"] = summary_data
                    _antigravity_cache["source"] = source

    summary_pools = _parse_quota_summary(summary_data) if summary_data else {}
    if summary_pools:
        # 万一将来の API 仕様変更で片方のファミリだけ summary から欠けた場合のみ CLI で補完。
        cli_pools = {}
        missing_known = any(pl not in summary_pools for pl, _ in ANTIGRAVITY_POOLS)
        if missing_known:
            _ensure_cli_ran()
            if cli_rc == 0 and cli_out.strip():
                cli_pools, _, _ = _parse_antigravity_cli_json(cli_out)

        for pool_label, _keywords in ANTIGRAVITY_POOLS:
            pdict = summary_pools.get(pool_label)
            if pdict:
                for period_key, _period_label in ANTIGRAVITY_PERIODS:
                    if period_key in pdict:
                        res["windows"].append(pdict[period_key])
            elif pool_label in cli_pools:
                res["windows"].append(cli_pools[pool_label])

        if res["windows"]:
            res["ok"] = True
            if use_wsl:
                res["note"] = _wsl_label(cfg)
            return res

    # 2) フォールバック: antigravity-usage --json の5時間共通枠(NanoBanana除外)。
    _ensure_cli_ran()
    if cli_reason:
        res["error"] = cli_reason
        return res
    if cli_rc != 0 or not cli_out.strip():
        detail = mask_path(redact_text((cli_err or cli_out).strip()))[:200]
        res["error"] = f"antigravity-usage 実行失敗: {detail}"
        return res

    cli_pools, others, parse_err = _parse_antigravity_cli_json(cli_out)
    if parse_err:
        res["error"] = parse_err
        return res

    for pool_label, _keywords in ANTIGRAVITY_POOLS:
        if pool_label in cli_pools:
            res["windows"].append(cli_pools[pool_label])
    res["windows"].extend(others)

    if res["windows"]:
        res["ok"] = True
        if use_wsl:
            res["note"] = _wsl_label(cfg)
    else:
        res["error"] = "モデルを抽出できませんでした(--probe で生データ確認)。"
    return res
