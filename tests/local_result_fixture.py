"""Fixture assertion projection for original local status tests.

The actual native receipt also carries exact successful-operation metadata.
Keep historical boolean/ordered status assertions, and verify that added
details correspond to those same actual outcomes.
"""


def local_status(value):
    if value is None:
        return None
    assert isinstance(value,dict)
    result={}
    for name,status in value.items():
        assert isinstance(status,dict) and type(status.get("ok")) is bool
        assert set(status)<={"ok","results","result","details"}
        if "results" in status:
            flags=status["results"]
            assert type(flags) is list and all(type(flag) is bool for flag in flags)
            assert status["ok"]==all(flags)
            if any(flags):
                details=status["details"]
                assert type(details) is list and len(details)==len(flags)
                assert all(isinstance(item,dict) if flag else item is None for flag,item in zip(flags,details))
            else:
                assert "details" not in status
            assert "result" not in status
        else:
            assert "details" not in status
            if status["ok"]:
                assert isinstance(status["result"],dict)
            else:
                assert "result" not in status
        result[name]={k:v for k,v in status.items() if k in ("ok","results")}
    return result
