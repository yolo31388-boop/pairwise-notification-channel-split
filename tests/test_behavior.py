"""六条需求的行为测试（渠道拆分的端到端约束）。"""

import json

from mobile import notifychan


CHANNELS = [
    {"id": "mkt", "name": "营销活动", "category": "marketing", "level": 1, "enabled": True},
    {"id": "ord", "name": "订单通知", "category": "order", "level": 2, "enabled": True},
    {"id": "sec", "name": "账号安全", "category": "system", "level": 3, "enabled": True},
]


def test_channel_id_is_independent_of_name_and_position():
    assert notifychan.nch_channel_id({"id": "ord"}) == "ord"
    assert notifychan.nch_channel_id({"id": "ord", "name": "订单通知"}, index=5) == "ord"
    assert notifychan.nch_channel_id({"name": "订单通知"}, index=0) == "订单通知"
    assert notifychan.nch_channel_id({"name": "订单通知"}, index=1) == "订单通知"
    assert notifychan.nch_channel_id(3) == "channel-3"
    # 名称相同的两个渠道只要有各自 id，就仍是两个独立渠道。
    first = notifychan.nch_channel_id({"id": "custom-a", "name": "自定义"})
    second = notifychan.nch_channel_id({"id": "custom-b", "name": "自定义"})
    assert first != second


def test_disabling_marketing_keeps_order_channels():
    state = notifychan.load_notifychan({"account": "u1", "channels": CHANNELS})
    result = notifychan.replay_notifychan(
        [
            {
                "event": "toggle_channel",
                "channel_id": "mkt",
                "enabled": False,
                "request_id": "r1",
                "revision": 1,
                "response": {"ok": True, "request_id": "r1", "revision": 2},
            }
        ],
        state,
    )
    enabled = {channel["id"]: channel["enabled"] for channel in result["state"]["channels"]}
    assert enabled == {"mkt": False, "ord": True, "sec": True}


def test_account_sync_is_per_account_and_server_wins():
    local = {"account": "u1", "channels": [{"id": "ord", "name": "订单通知", "category": "order", "enabled": False}]}
    remote = {"account": "u1", "channels": [{"id": "ord", "name": "订单通知", "category": "order", "enabled": True}]}
    synced = notifychan.nch_account_sync("u1", local, remote)
    assert synced["account"] == "u1"
    assert synced["source"] == "server"
    assert synced["channels"][0]["enabled"] is True
    assert notifychan.nch_account_sync("u1", local, None)["account_mismatch"] is False


def test_config_backup_round_trip_after_reinstall():
    state = notifychan.load_notifychan({"account": "u1", "channels": CHANNELS})
    backup = notifychan.nch_config_backup(state)
    stored = json.loads(json.dumps(backup))
    restored = notifychan.load_notifychan(stored)
    assert restored["restored"] is True
    assert restored["account"] == "u1"
    assert {channel["id"]: channel["enabled"] for channel in restored["channels"]} == {
        "mkt": True,
        "ord": True,
        "sec": True,
    }

    stored["checksum"] = "tampered"
    fallback = notifychan.load_notifychan(stored)
    assert fallback["fallback"] is True
    assert fallback["reason"] == "backup_checksum_mismatch"


def test_dnd_mutes_by_level_but_emergency_bypasses():
    dnd = {"enabled": True, "threshold": 2, "emergency_bypass": True}
    normal = notifychan.nch_dnd_level(1, dnd)
    important = notifychan.nch_dnd_level(2, dnd)
    emergency = notifychan.nch_dnd_level(3, dnd)
    assert normal["muted"] is True and normal["allowed"] is False
    assert important["muted"] is False and important["allowed"] is True
    assert emergency["bypassed"] is True and emergency["allowed"] is True

    no_bypass = notifychan.nch_dnd_level(3, {"enabled": True, "threshold": 2, "emergency_bypass": False})
    assert no_bypass["allowed"] is True  # 阈值之内仍然放行
    higher = notifychan.nch_dnd_level(3, {"enabled": True, "threshold": 3, "emergency_bypass": False})
    assert higher["allowed"] is True


def test_duplicate_names_are_removed():
    channels = [
        {"id": "custom-a", "name": "自定义渠道", "category": "order"},
        {"id": "custom-b", "name": "  自定义渠道  ", "category": "order"},
    ]
    deduped = notifychan.nch_name_dedup(channels)
    assert deduped["kept_count"] == 1
    assert deduped["removed_count"] == 1
    assert deduped["removed"][0]["kept_id"] == "custom-a"
    assert notifychan.validate_notifychan(deduped)["valid"] is True


def test_toggle_requires_server_confirmation():
    pending = {"request_id": "req-1", "channel_id": "ord", "enabled": False, "revision": 4}
    assert notifychan.nch_server_confirm(pending, None)["confirmed"] is False
    assert notifychan.nch_server_confirm(pending, {"ok": True, "request_id": "req-2", "revision": 5})["confirmed"] is False
    assert notifychan.nch_server_confirm(pending, {"ok": True, "request_id": "req-1", "revision": 4})["confirmed"] is False
    assert notifychan.nch_server_confirm(pending, {"ok": True, "request_id": "req-1", "revision": 5})["confirmed"] is True
    assert notifychan.nch_server_confirm(pending, {"ok": False, "request_id": "req-1", "revision": 5})["confirmed"] is False
