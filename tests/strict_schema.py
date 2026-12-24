"""Pure fixture assertion for the strict provider subset used in unit tests.

No schema rewriting: test the reference agent's supplied schema without invoking
or restoring the retired central provider or mutating the model's choices.
"""


def check(spec):
    if "anyOf" in spec:
        assert set(spec)=={"anyOf"} and spec["anyOf"]
        first=set()
        for branch in spec["anyOf"]:
            check(branch)
            props=branch.get("properties")
            if props:
                # Keep the prior fixture's distinct object-branch check without
                # renaming or reordering the actual worker's wire properties.
                key=next((k for k in props if k not in first),None)
                assert key is not None
                first.add(key)
    elif spec["type"]=="object":
        assert spec.get("additionalProperties") is False
        assert set(spec["required"])==set(spec["properties"])
        for child in spec["properties"].values():
            check(child)
    elif spec["type"]=="array":
        check(spec["items"])
    else:
        assert spec["type"] in ("string","integer","number","boolean","null")
