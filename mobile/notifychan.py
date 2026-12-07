"""通知渠道分组设置。

六条行为约定：

- 渠道按独立标识：标记、开关始终以 ``channel id`` 为准，关闭营销渠道不会
  按位置或名称误伤订单渠道。
- 设置按账号同步：本地与服务端状态以账号为维度合并，服务端为准，小程序与
  App 看到同一份设置。
- 重装按配置备份：设置可以导出为带校验和的备份，安装后从备份恢复。
- 免打扰按级别放行：免打扰只静音低于阈值的通知，紧急通知可绕过。
- 渠道按名称去重：同名渠道只保留一个，重复项记录在 ``removed`` 中。
- 开关按服务端确认：本地写入前必须拿到服务端对同一请求的确认，未确认的
  开关不会生效。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping

SCHEMA_VERSION = 1

# 三类通知渠道：营销、订单、系统。
CATEGORIES = ("marketing", "order", "system")

LEVELS = {"normal": 1, "important": 2, "emergency": 3}
LEVEL_NAMES = {value: name for name, value in LEVELS.items()}

DEFAULT_DND = {
    "enabled": False,
    "threshold": LEVELS["important"],
    "emergency_bypass": True,
}

DEFAULT_CHANNELS = (
    {"id": "marketing_promo", "name": "营销活动", "category": "marketing", "level": 1},
    {"id": "order_update", "name": "订单通知", "category": "order", "level": 2},
    {"id": "account_security", "name": "账号安全", "category": "system", "level": 3},
)

_DEFAULT_LEVEL = {"marketing": 1, "order": 2, "system": 3}

_TRUE_STRINGS = {"1", "true", "on", "yes", "enabled", "enable", "开启", "启用"}
_FALSE_STRINGS = {"0", "false", "off", "no", "disabled", "disable", "关闭", "停用", "禁用"}

_CATEGORY_KEYWORDS = {
    "marketing": ("marketing", "promo", "promotion", "campaign", "营销", "推广", "活动", "广告"),
    "order": ("order", "trade", "transaction", "logistics", "订单", "交易", "物流", "发货", "支付"),
    "system": ("system", "security", "account", "系统", "安全", "账号", "验证", "登录"),
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _fingerprint(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _slug(text) -> str:
    raw = str(text).strip()
    slug = re.sub(r"[^\w.-]+", "-", raw, flags=re.UNICODE).strip("-._").lower()
    return slug or "channel"


def _norm_name(name) -> str:
    return re.sub(r"\s+", " ", str(name).strip()).casefold()


def _revision(value, default=1) -> int:
    if _is_int(value):
        return max(1, value)
    if isinstance(value, str) and value.strip().isdigit():
        return max(1, int(value.strip()))
    return default


def _level(value, default=1, minimum=1, maximum=3) -> int:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in LEVELS:
            return LEVELS[text]
        if text.isdigit():
            value = int(text)
        else:
            return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return max(minimum, min(maximum, int(value)))
    return default


def _enabled(value, default=True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _FALSE_STRINGS:
            return False
        if text in _TRUE_STRINGS:
            return True
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _infer_category(text) -> str:
    lowered = str(text).casefold()
    for category, keywords in _CATEGORY_KEYWORDS.items():
        if any(keyword in lowered for keyword in keywords):
            return category
    return "system"


# ---------------------------------------------------------------------------
# 渠道与状态归一化
# ---------------------------------------------------------------------------

def nch_channel_id(channel=None, index=0, **_kwargs):
    """返回渠道的稳定独立标识，而不是名称/顺序。

    已有 ``id``/``channel_id``/``key``/``slug`` 时直接使用；只有名称时由名称
    生成 slug；纯数字输入生成 ``channel-<n>``。相同名称的两个渠道若都自带
    id，仍得到两个不同标识，不会互相覆盖。
    """

    if isinstance(channel, Mapping):
        for key in ("id", "channel_id", "key", "slug"):
            raw = channel.get(key)
            if raw not in (None, ""):
                return str(raw).strip()
        name = channel.get("name", channel.get("title"))
        if name not in (None, ""):
            return _slug(name)
        if _is_int(index):
            return f"channel-{max(0, index) + 1}"
        return "channel"
    if _is_int(channel):
        return f"channel-{channel}"
    if isinstance(channel, str):
        text = channel.strip()
        return _slug(text) if text else "channel"
    if channel is None:
        return "channel"
    return _slug(channel)


def _norm_channel(item=None, index=0):
    if isinstance(item, Mapping):
        data = dict(item)
        channel_id = nch_channel_id(data, index)
        name = str(data.get("name", data.get("title")) or channel_id).strip() or channel_id
        declared = data.get("category", data.get("group"))
        if declared is not None and str(declared).strip().lower() in CATEGORIES:
            category = str(declared).strip().lower()
        else:
            category = _infer_category(f"{channel_id} {name}")
        level_value = data.get("level", data.get("min_level", data.get("importance")))
        enabled_value = data.get("enabled", data.get("on"))
        custom = bool(data.get("custom", False))
    else:
        channel_id = nch_channel_id(item, index)
        name = str(item).strip() if isinstance(item, str) and item.strip() else channel_id
        category = _infer_category(f"{channel_id} {name}")
        level_value = None
        enabled_value = None
        custom = True

    return {
        "id": channel_id,
        "name": name,
        "category": category,
        "level": _level(level_value, default=_DEFAULT_LEVEL.get(category, 1)),
        "enabled": _enabled(enabled_value, default=True),
        "custom": custom,
    }


def _default_channels():
    return [_norm_channel(item, i) for i, item in enumerate(DEFAULT_CHANNELS)]


def _normalize_channels(value=None):
    if value is None:
        return _default_channels()
    if isinstance(value, Mapping):
        for key in ("channels", "channel_list", "items"):
            if key in value:
                return _normalize_channels(value[key])
        raw = []
        for key, item in value.items():
            if isinstance(item, Mapping):
                enriched = dict(item)
                enriched.setdefault("id", key)
                raw.append(enriched)
            else:
                raw.append({"id": key, "name": item})
        return [_norm_channel(item, i) for i, item in enumerate(raw)]
    if isinstance(value, (list, tuple)):
        return [_norm_channel(item, i) for i, item in enumerate(value)]
    return [_norm_channel(value, 0)]


def _norm_dnd(value=None):
    dnd = dict(DEFAULT_DND)
    if isinstance(value, Mapping):
        dnd["enabled"] = _enabled(value.get("enabled"), default=False)
        dnd["threshold"] = _level(value.get("threshold", value.get("level")), default=DEFAULT_DND["threshold"])
        dnd["emergency_bypass"] = _enabled(value.get("emergency_bypass"), default=True)
    return dnd


def _base_state(account=None, revision=1):
    return {
        "schema": SCHEMA_VERSION,
        "account": "local" if account is None else str(account),
        "revision": _revision(revision),
        "channels": _default_channels(),
        "dnd": dict(DEFAULT_DND),
    }


def _state_from_settings(settings=None, account=None, revision=1):
    if isinstance(settings, Mapping):
        declared_account = settings.get("account", settings.get("account_id", settings.get("user_id")))
        if declared_account is not None:
            account = declared_account
        if "revision" in settings:
            revision = settings.get("revision")
        channels_value = settings.get("channels", settings.get("channel_list"))
        dnd_value = settings.get("dnd", settings.get("do_not_disturb"))
    else:
        channels_value = settings
        dnd_value = None

    state = _base_state(account, revision)
    if channels_value is not None:
        state["channels"] = _normalize_channels(channels_value)
    state["dnd"] = _norm_dnd(dnd_value)
    return state


def _as_state(value=None):
    state = load_notifychan(value)
    if isinstance(value, Mapping):
        for key in ("restored", "backup_checksum", "fallback", "reason"):
            if key in value:
                state.setdefault(key, value[key])
    return state


def _as_events(value):
    if value is None:
        return None
    if isinstance(value, Mapping):
        if "events" in value:
            return _as_events(value["events"])
        return [dict(value)]
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _looks_like_state(value):
    return isinstance(value, Mapping) and any(
        key in value for key in ("channels", "channel_list", "dnd", "account", "revision")
    )


def _looks_like_events(value):
    if isinstance(value, Mapping):
        value = [value]
    return isinstance(value, (list, tuple)) and any(
        isinstance(item, Mapping) and "event" in item for item in value
    )


def _category_rank(category):
    if category in CATEGORIES:
        return CATEGORIES.index(category)
    return len(CATEGORIES)


def _core(built):
    return {
        "account": built["account"],
        "revision": built["revision"],
        "channels": built["channels"],
        "dnd": built["dnd"],
        "duplicates": built["duplicates"],
    }


# ---------------------------------------------------------------------------
# 六个核心能力
# ---------------------------------------------------------------------------

def nch_account_sync(account=None, local=None, remote=None, **_kwargs):
    """按账号合并通知设置。

    合并以渠道 id 为键（不是位置、不是名称）：服务端值覆盖本地值，本地独有的
    渠道保留。返回结果带上账号，供小程序与 App 共用同一份状态。
    """

    if account is not None and not isinstance(account, str) and remote is not None:
        # nch_account_sync(local, remote) 形式：第一个位置参数是本地状态。
        local, remote, account = account, local, None
    elif local is None and remote is None and isinstance(account, (Mapping, list, tuple)):
        local, account = account, None

    local_state = _as_state(local) if local is not None else None
    remote_state = _as_state(remote) if remote is not None else None

    resolved_account = account
    for state in (local_state, remote_state):
        if state is not None and resolved_account is None:
            resolved_account = state.get("account")
    if resolved_account is None:
        resolved_account = "local"

    merged = {}
    for state in (local_state, remote_state):
        if state is None:
            continue
        for channel in state["channels"]:
            merged[channel["id"]] = dict(channel)
    if not merged:
        for channel in _default_channels():
            merged[channel["id"]] = dict(channel)

    dnd = dict(remote_state["dnd"] if remote_state else (local_state["dnd"] if local_state else DEFAULT_DND))
    revisions = [state["revision"] for state in (local_state, remote_state) if state is not None]
    account_mismatch = bool(
        local_state
        and remote_state
        and local_state["account"] != remote_state["account"]
    )

    return {
        "account": str(resolved_account),
        "channels": [merged[key] for key in sorted(merged)],
        "dnd": dnd,
        "revision": max(revisions, default=1),
        "synced": remote_state is not None,
        "account_mismatch": account_mismatch,
        "source": "server" if remote_state is not None else ("local" if local_state is not None else "default"),
    }


def nch_config_backup(settings=None, **_kwargs):
    """生成可持久化备份；重装后交给 ``load_notifychan`` 即可恢复。"""

    state = _as_state(settings)
    payload = {
        "account": state["account"],
        "channels": state["channels"],
        "dnd": state["dnd"],
        "revision": state["revision"],
    }
    return {
        "kind": "notifychan.backup",
        "schema": SCHEMA_VERSION,
        "account": state["account"],
        "revision": state["revision"],
        "settings": payload,
        "checksum": _fingerprint(payload),
    }


def nch_dnd_level(level=1, dnd=None, **_kwargs):
    """按通知级别判断免打扰是否放行。紧急通知可绕过免打扰。"""

    if isinstance(level, Mapping):
        data = level
        if dnd is None:
            dnd = data.get("dnd", data.get("do_not_disturb"))
        level = data.get("level", data.get("min_level", data.get("importance")))

    resolved = _level(level)
    config = _norm_dnd(dnd)
    base = {"level": resolved, "level_name": LEVEL_NAMES[resolved]}

    if not config["enabled"]:
        return {**base, "allowed": True, "muted": False, "bypassed": False, "reason": "dnd_disabled"}

    if resolved >= LEVELS["emergency"] and config["emergency_bypass"]:
        return {**base, "allowed": True, "muted": False, "bypassed": True, "reason": "emergency_bypass"}

    allowed = resolved >= config["threshold"]
    return {
        **base,
        "allowed": allowed,
        "muted": not allowed,
        "bypassed": False,
        "reason": "above_threshold" if allowed else "below_threshold",
    }


def nch_name_dedup(channels=None, **_kwargs):
    """按归一化名称去重，同名的自定义渠道只保留一个。"""

    items = _normalize_channels(channels)
    ordered = sorted(items, key=lambda channel: (channel["category"], channel["id"], channel["name"]))
    groups = {}
    for channel in ordered:
        groups.setdefault(_norm_name(channel["name"]), []).append(channel)

    kept = []
    removed = []
    for key in sorted(groups):
        group = groups[key]
        winner = group[0]
        kept.append(dict(winner))
        for duplicate in group[1:]:
            removed.append(
                {
                    "id": duplicate["id"],
                    "name": duplicate["name"],
                    "category": duplicate["category"],
                    "kept_id": winner["id"],
                    "reason": "duplicate_name",
                }
            )

    kept.sort(key=lambda channel: channel["id"])
    return {
        "channels": kept,
        "removed": removed,
        "removed_count": len(removed),
        "kept_count": len(kept),
    }


def nch_server_confirm(pending=None, response=None, **_kwargs):
    """只有服务端确认后才允许开关生效。

    ``pending`` 描述本地想提交的开关（request_id / channel_id / enabled /
    previous_enabled / revision），``response`` 是服务端回执。请求号不一致、
    服务端拒绝或版本过于陈旧都不会确认。
    """

    result = {
        "confirmed": False,
        "applied": False,
        "request_id": None,
        "channel_id": None,
        "enabled": None,
        "previous_enabled": None,
        "revision": None,
        "reason": "no_pending_request",
    }
    if not isinstance(pending, Mapping):
        return result

    request_id = pending.get("request_id", pending.get("id"))
    channel_id = pending.get("channel_id", pending.get("channel"))
    enabled = _enabled(pending.get("enabled"), default=True)
    previous_enabled = pending.get("previous_enabled", pending.get("before"))
    pending_revision = pending.get("revision")

    result.update(
        {
            "request_id": request_id,
            "channel_id": channel_id,
            "enabled": enabled,
            "previous_enabled": previous_enabled,
            "revision": pending_revision,
        }
    )

    if not isinstance(response, Mapping):
        result["reason"] = "no_server_response"
        return result

    ok = response.get("ok", response.get("success"))
    if ok is None and isinstance(response.get("status"), str):
        ok = response["status"].strip().lower() in {"ok", "applied", "confirmed", "success"}
    if ok is False or ok == 0 or (isinstance(ok, str) and ok.strip().lower() in _FALSE_STRINGS):
        result["reason"] = "server_rejected"
        return result
    if ok is None:
        result["reason"] = "server_not_confirmed"
        return result

    response_id = response.get("request_id", response.get("id"))
    if request_id is not None and response_id is None:
        result["reason"] = "missing_server_request_id"
        return result
    if request_id is not None and response_id is not None and str(request_id) != str(response_id):
        result["reason"] = "request_id_mismatch"
        return result

    response_revision = response.get("revision")
    if pending_revision is not None:
        if response_revision is None:
            result["reason"] = "missing_server_revision"
            return result
        if _revision(response_revision, default=0) <= _revision(pending_revision, default=0):
            result["reason"] = "stale_server_revision"
            return result

    result.update(
        {
            "confirmed": True,
            "applied": True,
            "revision": response_revision if response_revision is not None else pending_revision,
            "reason": "server_confirmed",
        }
    )
    return result


# ---------------------------------------------------------------------------
# 配置流水线
# ---------------------------------------------------------------------------

def load_notifychan(source=None, **_kwargs):
    """解析配置/状态/备份为统一状态；损坏的配置回退到默认值。"""

    if isinstance(source, str):
        text = source.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                source = json.loads(text)
            except ValueError:
                return fallback_notifychan(text)

    if isinstance(source, Mapping):
        if source.get("kind") == "notifychan.backup":
            payload = source.get("settings")
            checksum = source.get("checksum")
            if not isinstance(payload, Mapping):
                return fallback_notifychan("backup_missing_settings", source)
            if checksum and checksum != _fingerprint(payload):
                return fallback_notifychan("backup_checksum_mismatch", source)
            state = _state_from_settings(
                payload,
                account=source.get("account", payload.get("account")),
                revision=source.get("revision", payload.get("revision", 1)),
            )
            state["restored"] = True
            state["backup_checksum"] = checksum
            return state
        return _state_from_settings(source)

    if isinstance(source, (list, tuple)):
        return _state_from_settings({"channels": source})

    return _base_state(source)


def build_notifychan(state=None, **_kwargs):
    """构造渠道注册表：独立 id、按名称去重、按分类分组。"""

    base = _as_state(state)
    deduped = nch_name_dedup(base["channels"])

    channels = []
    used_ids = set()
    for channel in deduped["channels"]:
        channel = dict(channel)
        channel_id = channel["id"]
        suffix = 2
        while channel_id in used_ids:
            channel_id = f"{channel['id']}-{suffix}"
            suffix += 1
        channel["id"] = channel_id
        used_ids.add(channel_id)
        channels.append(channel)

    channels.sort(key=lambda channel: channel["id"])

    groups = {}
    for category in CATEGORIES:
        members = [channel for channel in channels if channel["category"] == category]
        groups[category] = {
            "category": category,
            "channel_ids": [channel["id"] for channel in members],
            "channel_count": len(members),
            "enabled_count": sum(1 for channel in members if channel["enabled"]),
        }

    built = {
        "schema": SCHEMA_VERSION,
        "account": base["account"],
        "revision": base["revision"],
        "channels": channels,
        "by_id": {channel["id"]: dict(channel) for channel in channels},
        "groups": groups,
        "dnd": dict(base["dnd"]),
        "duplicates": deduped["removed"],
        "duplicate_count": deduped["removed_count"],
        "restored": bool(base.get("restored", False)),
    }
    built["fingerprint"] = _fingerprint(_core(built))
    return built


def render_notifychan(built=None, **_kwargs):
    """渲染为稳定的展示模型（按分类、再按渠道 id 排序）。"""

    model = build_notifychan(built)
    rows = []
    for channel in sorted(
        model["channels"],
        key=lambda item: (_category_rank(item["category"]), item["id"]),
    ):
        dnd = nch_dnd_level(channel["level"], model["dnd"])
        rows.append(
            {
                "id": channel["id"],
                "name": channel["name"],
                "category": channel["category"],
                "level": channel["level"],
                "enabled": channel["enabled"],
                "dnd_allowed": dnd["allowed"],
                "muted_by_dnd": dnd["muted"],
                "effective": channel["enabled"] and dnd["allowed"],
            }
        )

    groups = []
    for category in CATEGORIES:
        member_rows = [row for row in rows if row["category"] == category]
        groups.append(
            {
                "category": category,
                "channel_ids": [row["id"] for row in member_rows],
                "rows": member_rows,
            }
        )

    return {
        "account": model["account"],
        "revision": model["revision"],
        "rows": rows,
        "groups": groups,
        "dnd": model["dnd"],
        "duplicate_count": model["duplicate_count"],
        "fingerprint": model["fingerprint"],
    }


def validate_notifychan(built=None, **_kwargs):
    """检查渠道标识、分类、账号与免打扰配置是否合法。"""

    model = build_notifychan(built)
    issues = []
    warnings = []

    ids = [channel["id"] for channel in model["channels"]]
    if len(ids) != len(set(ids)):
        issues.append("duplicate_channel_id")
    if not model["channels"]:
        issues.append("no_channels")
    if any(not channel["name"] for channel in model["channels"]):
        issues.append("missing_channel_name")
    if any(channel["category"] not in CATEGORIES for channel in model["channels"]):
        issues.append("unknown_category")
    if model["dnd"]["threshold"] not in (1, 2, 3):
        issues.append("invalid_dnd_threshold")
    if not model["account"] or model["account"] == "None":
        issues.append("missing_account")
    if model["duplicate_count"]:
        warnings.append("duplicate_names_removed")
    if model.get("restored"):
        warnings.append("restored_from_backup")

    return {
        "valid": not issues,
        "issues": issues,
        "warnings": warnings,
        "channel_count": len(model["channels"]),
        "account": model["account"],
        "fingerprint": model["fingerprint"],
    }


def metrics_notifychan(built=None, **_kwargs):
    """渠道数量、开关数量与按分类统计。"""

    model = build_notifychan(built)
    by_category = {}
    for category in CATEGORIES:
        members = [channel for channel in model["channels"] if channel["category"] == category]
        by_category[category] = {
            "channel_count": len(members),
            "enabled_count": sum(1 for channel in members if channel["enabled"]),
        }

    return {
        "account": model["account"],
        "channel_count": len(model["channels"]),
        "enabled_count": sum(1 for channel in model["channels"] if channel["enabled"]),
        "disabled_count": sum(1 for channel in model["channels"] if not channel["enabled"]),
        "custom_count": sum(1 for channel in model["channels"] if channel["custom"]),
        "duplicate_removed_count": model["duplicate_count"],
        "by_category": by_category,
        "dnd_enabled": model["dnd"]["enabled"],
        "fingerprint": model["fingerprint"],
    }


def audit_notifychan(built=None, events=None, **_kwargs):
    """生成可追溯的审计条目；传入 events 时逐条记录。"""

    if events is None and _looks_like_events(built):
        built, events = None, built
    model = build_notifychan(built)
    provided = _as_events(events)

    entries = []
    if provided is None:
        for channel in model["channels"]:
            entries.append(
                {
                    "event": "channel_state",
                    "channel_id": channel["id"],
                    "category": channel["category"],
                    "enabled": channel["enabled"],
                    "level": channel["level"],
                    "account": model["account"],
                }
            )
    else:
        for index, event in enumerate(provided):
            if not isinstance(event, Mapping):
                entries.append({"event": "invalid", "index": index, "reason": "event_not_mapping"})
                continue
            entries.append(
                {
                    "event": str(event.get("event", "set_channel")),
                    "index": index,
                    "channel_id": event.get("channel_id"),
                    "enabled": _enabled(event.get("enabled"), default=True),
                    "confirmed": bool(event.get("confirmed", False)),
                    "actor": event.get("actor", "unknown"),
                    "account": event.get("account", model["account"]),
                }
            )

    return {
        "account": model["account"],
        "entries": entries,
        "count": len(entries),
        "fingerprint": _fingerprint(entries),
    }


def fallback_notifychan(error=None, state=None, **_kwargs):
    """损坏配置的兜底：回到默认渠道与免打扰设置，并记录原因。"""

    account = None
    if isinstance(state, Mapping):
        account = state.get("account", state.get("account_id"))
    fallback = _base_state(account)
    fallback["fallback"] = True
    fallback["reason"] = "corrupt_config" if error is None else str(error)
    return fallback


def determinism_notifychan(source=None, runs=3, **_kwargs):
    """同一输入多次构建应得到完全一致的指纹。"""

    if _is_int(runs):
        count = max(2, runs)
    elif isinstance(runs, str) and runs.strip().isdigit():
        count = max(2, int(runs.strip()))
    else:
        count = 3

    fingerprints = [build_notifychan(source)["fingerprint"] for _ in range(count)]
    return {
        "deterministic": len(set(fingerprints)) == 1,
        "runs": count,
        "distinct": len(set(fingerprints)),
        "fingerprint": fingerprints[0],
    }


def replay_notifychan(events=None, state=None, **_kwargs):
    """按服务端确认结果重放开关事件，未确认的开关被跳过。"""

    if _looks_like_state(events) and _looks_like_events(state):
        # replay_notifychan(state, events) 形式：两个位置参数顺序颠倒。
        events, state = state, events
    elif _looks_like_state(events) and state is None and not _looks_like_events(events):
        state, events = events, None
    base = _as_state(state)
    provided = _as_events(events) or []

    channels = {channel["id"]: dict(channel) for channel in base["channels"]}
    applied = []
    skipped = []
    revision = base["revision"]

    for index, event in enumerate(provided):
        if not isinstance(event, Mapping):
            skipped.append({"index": index, "reason": "event_not_mapping"})
            continue

        kind = str(event.get("event", "toggle_channel")).strip().lower()
        if kind not in {"toggle_channel", "set_channel", "toggle", "switch"}:
            skipped.append({"index": index, "reason": "unsupported_event", "event": kind})
            continue

        channel_id = event.get("channel_id", event.get("channel", event.get("id")))
        if channel_id is None or str(channel_id) not in channels:
            skipped.append({"index": index, "reason": "unknown_channel", "channel_id": channel_id})
            continue

        if isinstance(event.get("response"), Mapping):
            confirmation = nch_server_confirm(event, event["response"])
        elif event.get("confirmed") is True:
            confirmation = {
                "confirmed": True,
                "enabled": _enabled(event.get("enabled"), default=True),
                "revision": event.get("revision"),
                "reason": "preconfirmed",
            }
        else:
            confirmation = nch_server_confirm(event, None)

        if not confirmation.get("confirmed"):
            skipped.append(
                {
                    "index": index,
                    "reason": confirmation.get("reason", "not_confirmed"),
                    "channel_id": str(channel_id),
                }
            )
            continue

        resolved_id = str(channel_id)
        channels[resolved_id]["enabled"] = bool(confirmation["enabled"])
        revision += 1
        applied.append(
            {
                "index": index,
                "channel_id": resolved_id,
                "enabled": bool(confirmation["enabled"]),
                "revision": revision,
                "reason": confirmation.get("reason"),
            }
        )

    replayed = {
        "schema": SCHEMA_VERSION,
        "account": base["account"],
        "revision": revision,
        "channels": [channels[key] for key in sorted(channels)],
        "dnd": dict(base["dnd"]),
    }
    return {
        "account": base["account"],
        "applied": applied,
        "skipped": skipped,
        "state": replayed,
        "fingerprint": _fingerprint(replayed),
    }
