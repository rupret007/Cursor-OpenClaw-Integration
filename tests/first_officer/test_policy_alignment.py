import copy
import json
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "first-officer"))
import phases_0_5_rollout as rollout  # noqa: E402
import policy_phase3 as policy  # noqa: E402


def intentional():
    return {
        "tools": {
            "profile": "coding",
            "deny": ["deploy", "grok", "imessage-send", "merge", "paid-fallback", "resend", "send", "write"],
            "exec": {"security": "allowlist", "ask": "always", "host": "sandbox"},
            "elevated": {"enabled": False},
        },
        "agents": {
            "entries": {"main": {"tools": {"profile": "minimal"}}},
            "defaults": {"model": {"primary": "openai/gpt-6-astra", "fallbacks": []}},
        },
        "gateway": {"bind": "loopback", "mode": "local"},
        "browser": {"enabled": True, "ssrfPolicy": {"dangerouslyAllowPrivateNetwork": False, "allowedHostnames": []}},
        "models": {"providers": {"openai": {"api": "openai"}, "minimax": {"api": "openai-completions"}}},
        "execApprovals": {
            "defaults": {"security": "allowlist", "autoAllowSkills": False},
            "agents": {"main": {"security": "allowlist", "allowlist": [{"pattern": "/usr/bin/git"}]}},
        },
    }


def ids(findings):
    return {item["checkId"] for item in findings}


def test_intentional_phases_have_no_drift_and_guardrails_still_fail():
    rules = policy.load_profile()["policy"]
    assert policy.findings_for(intentional(), rules) == []
    assert rollout.paid_paths({"models": {"providers": {"minimax": {"api": "openai-completions"}}}}) == []
    byok = copy.deepcopy(intentional())
    byok["agents"]["defaults"]["model"]["primary"] = "minimax/MiniMax-M2.5"
    assert policy.findings_for(byok, rules) == []
    assert rollout.paid_paths(byok) == []
    chained = copy.deepcopy(byok)
    chained["agents"]["defaults"]["model"]["fallbacks"] = ["minimax/MiniMax-M2.5"]
    assert rollout.paid_paths(chained)
    assert rollout.paid_paths({"agents": {"defaults": {"model": {"primary": "deepseek/chat", "fallbacks": []}}}})

    cases = []

    def add(change):
        config = copy.deepcopy(intentional())
        change(config)
        cases.append(config)

    add(lambda config: config["tools"].update(profile="full"))
    add(lambda config: config["tools"]["deny"].remove("send"))
    add(lambda config: config["tools"]["exec"].update(security="full"))
    add(lambda config: config["tools"]["elevated"].update(enabled=True))
    add(lambda config: config["execApprovals"]["defaults"].update(security="full"))
    add(lambda config: config["execApprovals"]["defaults"].update(autoAllowSkills=True))
    add(lambda config: config["gateway"].update(bind="lan"))
    add(lambda config: config["browser"]["ssrfPolicy"].update(dangerouslyAllowPrivateNetwork=True))
    add(lambda config: config["models"]["providers"].update(deepseek={"api": "openai"}))
    add(lambda config: config.update(secrets={"providers": {"shell": {"source": "exec"}}}))
    for config in cases:
        assert policy.findings_for(config, rules), config
    widened = copy.deepcopy(intentional())
    widened["tools"]["deny"].remove("send")
    assert "policy/tools-required-deny-missing" in ids(policy.findings_for(widened, rules))
    secret = copy.deepcopy(intentional())
    secret["secrets"] = {"providers": {"shell": {"source": "exec"}}}
    assert "policy/secrets-denied-provider-source" in ids(policy.findings_for(secret, rules))
    exposed = copy.deepcopy(intentional())
    exposed["gateway"]["bind"] = "0.0.0.0"
    assert "policy/gateway-non-loopback-bind" in ids(policy.findings_for(exposed, rules))


def test_live_bobserver_posture_passes_and_narrow_exceptions_stay_closed():
    rules = policy.load_profile()["policy"]
    live = copy.deepcopy(intentional())
    live["tools"]["exec"]["host"] = "gateway"
    live["gateway"]["bind"] = "tailnet"
    live["models"]["providers"]["litellm"] = {"baseUrl": "http://localhost:4000/v1"}
    assert policy.findings_for(live, rules) == []

    unknown_host = copy.deepcopy(live)
    unknown_host["tools"]["exec"]["host"] = "node"
    assert "policy/tools-exec-host-unapproved" in ids(policy.findings_for(unknown_host, rules))

    lan = copy.deepcopy(live)
    lan["gateway"]["bind"] = "lan"
    assert "policy/gateway-non-loopback-bind" in ids(policy.findings_for(lan, rules))

    wildcard = copy.deepcopy(live)
    wildcard["gateway"]["bind"] = "0.0.0.0"
    assert "policy/gateway-non-loopback-bind" in ids(policy.findings_for(wildcard, rules))

    primary = copy.deepcopy(live)
    primary["agents"]["defaults"]["model"]["primary"] = "litellm/gpt-6-astra"
    assert "policy/models-unapproved-provider" in ids(policy.findings_for(primary, rules))

    fallback = copy.deepcopy(live)
    fallback["agents"]["defaults"]["model"]["fallbacks"] = ["litellm/gpt-6-astra"]
    assert "policy/models-unapproved-provider" in ids(policy.findings_for(fallback, rules))


def test_rendered_openclaw_policy_is_schema_native_and_keeps_strict_checks():
    rules = policy.load_profile()["policy"]
    rendered = policy.openclaw_policy(rules)
    assert set(rendered) == set(policy.OPENCLAW_POLICY_KEYS)
    providers = rendered["models"]["providers"]
    assert "approvedCatalogProviders" not in providers
    assert providers["allow"] == ["litellm", "minimax", "openai"]
    assert "litellm" not in providers["deny"]
    exposure = rendered["gateway"]["exposure"]
    assert "allowBinds" not in exposure
    assert exposure["allowNonLoopbackBind"] is False
    assert rendered["tools"]["exec"]["allowHosts"] == ["gateway", "sandbox"]
    assert rendered["tools"]["exec"]["requireAsk"] == ["always"]
    assert rendered["gateway"]["nodes"]["denyCommands"] == ["system.run"]
    assert rendered["secrets"]["requireManagedProviders"] is True
    assert rules["models"]["providers"]["approvedCatalogProviders"] == ["litellm"]
    assert rules["gateway"]["exposure"]["allowBinds"] == ["loopback", "tailnet"]
    written = rollout.canonical_policy()
    assert written == json.loads(json.dumps(rendered))
    assert "approvedCatalogProviders" not in json.dumps(written)
    assert "allowBinds" not in json.dumps(written)
    live = copy.deepcopy(intentional())
    live["tools"]["exec"]["host"] = "gateway"
    live["gateway"]["bind"] = "tailnet"
    live["models"]["providers"]["litellm"] = {"baseUrl": "http://localhost:4000/v1"}
    assert policy.findings_for(live, rules) == []
    lan = copy.deepcopy(live)
    lan["gateway"]["bind"] = "lan"
    assert "policy/gateway-non-loopback-bind" in ids(policy.findings_for(lan, rules))
    unknown = copy.deepcopy(live)
    unknown["tools"]["exec"]["host"] = "node"
    assert "policy/tools-exec-host-unapproved" in ids(policy.findings_for(unknown, rules))
    routed = copy.deepcopy(live)
    routed["agents"]["defaults"]["model"]["primary"] = "litellm/gpt-6-astra"
    assert "policy/models-unapproved-provider" in ids(policy.findings_for(routed, rules))
    on_miss = copy.deepcopy(live)
    on_miss["tools"]["exec"]["ask"] = "on-miss"
    assert "policy/tools-exec-ask-unapproved" in ids(policy.findings_for(on_miss, rules))
    reasons = {item["checkId"] for item in policy.OPENCLAW_STRICT_FINDINGS}
    assert "policy/gateway-non-loopback-bind" in reasons
    assert "policy/tools-exec-ask-unapproved" in reasons
    assert "policy/gateway-node-command-denied" in reasons
    assert "policy/secrets-unmanaged-provider" in reasons
