import pytest
import mobile.notifychan as mod

CASES = [
    ("nch_channel_id", (1,)),
    ("nch_account_sync", (1,)),
    ("nch_config_backup", (1,)),
    ("nch_dnd_level", (1,)),
    ("nch_name_dedup", (1,)),
    ("nch_server_confirm", (1,)),
    ("load_notifychan", (1,)),
    ("build_notifychan", (1,)),
    ("render_notifychan", (1,)),
    ("validate_notifychan", (1,)),
    ("metrics_notifychan", (1,)),
    ("audit_notifychan", (1,)),
    ("fallback_notifychan", (1,)),
    ("determinism_notifychan", (1,)),
    ("replay_notifychan", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
