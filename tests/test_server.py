from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

import gitops_safe_mcp.server as server_module
from gitops_safe_mcp.config import Config
from gitops_safe_mcp.server import audit, build_server, contained_path, run_bounded, validate_configured_paths


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "terraform/infrastructure").mkdir(parents=True)
    (root / "ansible/playbooks").mkdir(parents=True)
    (root / "ansible/inventory").mkdir(parents=True)
    (root / "ansible/playbooks/site.yml").write_text("---\n- hosts: all\n", encoding="utf-8")
    (root / "ansible/inventory/hosts.yml").write_text("all: {}\n", encoding="utf-8")
    (root / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", root], check=True)
    return root


@pytest.fixture
def config(repository: Path, tmp_path: Path) -> Config:
    return Config(repository.resolve(), Path("terraform/infrastructure"), Path("ansible/playbooks"), Path("ansible/inventory/hosts.yml"), Path("ansible.cfg"), ("/usr/bin/ansible-playbook",), tmp_path / "audit.jsonl", 2, 3, 100, 40)


def test_server_exposes_exactly_four_safe_tools(config: Config) -> None:
    tools = {tool.name for tool in build_server(config)._tool_manager.list_tools()}
    assert tools == {"repository_status", "diff_summary", "tofu_validate", "ansible_syntax"}
    forbidden = {"commit", "push", "plan", "apply", "destroy", "playbook_run", "shell"}
    assert tools.isdisjoint(forbidden)


def test_strict_containment_rejects_root_absolute_traversal_and_symlink(repository: Path, tmp_path: Path) -> None:
    allowed = repository / "ansible/playbooks"
    assert contained_path(repository, Path("ansible/playbooks"), kind="directory") == allowed.resolve()
    with pytest.raises(ValueError, match="strictly inside"):
        contained_path(repository, Path("."), kind="directory")
    with pytest.raises(ValueError, match="relative"):
        contained_path(repository, Path("/etc"), kind="directory")
    with pytest.raises((ValueError, FileNotFoundError)):
        contained_path(repository, Path("../outside"), kind="directory")
    outside = tmp_path / "outside.yml"
    outside.write_text("---\n", encoding="utf-8")
    (allowed / "escape.yml").symlink_to(outside)
    with pytest.raises(ValueError, match="strictly inside"):
        contained_path(allowed, Path("escape.yml"), kind="file", suffixes={".yml"})


def test_configured_inventory_and_ansible_config_are_contained(config: Config) -> None:
    paths = validate_configured_paths(config)
    assert all(path.is_absolute() for path in paths)
    escaped = Config(**{**config.__dict__, "inventory": Path("../outside.yml")})
    with pytest.raises((ValueError, FileNotFoundError)):
        validate_configured_paths(escaped)


def test_config_requires_absolute_operator_managed_ansible_command(monkeypatch: pytest.MonkeyPatch, repository: Path) -> None:
    monkeypatch.setenv("GITOPS_SAFE_REPOSITORY", str(repository))
    monkeypatch.setenv("GITOPS_SAFE_ANSIBLE_PLAYBOOK_COMMAND", "ansible-playbook")
    with pytest.raises(ValueError, match="absolute"):
        Config.load()
    monkeypatch.setenv("GITOPS_SAFE_ANSIBLE_PLAYBOOK_COMMAND", "/opt/operator/bin/ansible-playbook --vault-id none")
    assert Config.load().ansible_playbook_command == ("/opt/operator/bin/ansible-playbook", "--vault-id", "none")


def test_subprocess_output_and_timeout_are_bounded(config: Config) -> None:
    result = run_bounded(["sh", "-c", "printf '%500s' x; printf '%200s' e >&2"], config, cwd=config.repository)
    assert len(result["stdout"].encode()) == 100
    assert len(result["stderr"].encode()) == 40
    assert result["timed_out"] is False
    timed = run_bounded(["sh", "-c", "sleep 2"], config, cwd=config.repository, timeout=1)
    assert timed["exit_code"] is None and timed["timed_out"] is True


def test_audit_contains_metadata_not_output(config: Config) -> None:
    audit(config, "tofu_validate", "terraform/infrastructure", {"exit_code": 0, "timed_out": False, "duration_ms": 12, "stdout": "SECRET"}, "request-123")
    record = json.loads(config.audit_path.read_text(encoding="utf-8"))
    assert record["request_id"] == "request-123"
    assert record["mutating"] is False
    assert "stdout" not in record and "SECRET" not in config.audit_path.read_text(encoding="utf-8")


def test_ansible_tool_uses_fixed_flags_scrubbed_environment_and_contained_paths(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    executable = config.repository.parent / "fake-ansible"
    output = config.repository.parent / "argv.json"
    executable.write_text("#!/usr/bin/env python3\nimport json, os, sys\njson.dump({'argv': sys.argv[1:], 'config': os.environ.get('ANSIBLE_CONFIG'), 'secret': os.environ.get('PRIVATE_TOKEN')}, open(os.environ['CAPTURE'], 'w'))\n", encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    cfg = Config(**{**config.__dict__, "ansible_playbook_command": (str(executable),)})
    monkeypatch.setenv("PRIVATE_TOKEN", "must-not-pass")
    monkeypatch.setenv("CAPTURE", str(output))
    # CAPTURE is intentionally scrubbed too, so use a safe baseline variable as the test capture path.
    monkeypatch.setenv("TMPDIR", str(output))
    executable.write_text("#!/usr/bin/env python3\nimport json, os, sys\njson.dump({'argv': sys.argv[1:], 'config': os.environ.get('ANSIBLE_CONFIG'), 'secret': os.environ.get('PRIVATE_TOKEN')}, open(os.environ['TMPDIR'], 'w'))\n", encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    tool = next(t for t in build_server(cfg)._tool_manager.list_tools() if t.name == "ansible_syntax")
    result = tool.fn("site.yml")
    captured = json.loads(output.read_text(encoding="utf-8"))
    assert captured["argv"][0:3] == ["--syntax-check", "-i", str(config.repository / "ansible/inventory/hosts.yml")]
    assert captured["argv"][-1] == str(config.repository / "ansible/playbooks/site.yml")
    assert captured["config"] == str(config.repository / "ansible.cfg")
    assert captured["secret"] is None and result["exit_code"] == 0


def test_ansible_doc_warns_lookup_plugins(config: Config) -> None:
    tool = next(t for t in build_server(config)._tool_manager.list_tools() if t.name == "ansible_syntax")
    assert "lookup plugins may execute" in (tool.description or "").lower()


def test_all_registered_tools_pass_minimal_environment(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "must-not-pass")
    monkeypatch.setenv("CLOUD_TOKEN", "must-not-pass")
    monkeypatch.setenv("TF_VAR_provider_secret", "must-not-pass")
    monkeypatch.setenv("PATH", "/safe/bin")
    monkeypatch.setenv("XDG_CACHE_HOME", "/safe/cache")
    calls: list[dict[str, object]] = []

    def capture(command: object, _config: Config, **kwargs: object) -> dict[str, object]:
        calls.append({"command": command, **kwargs})
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False, "duration_ms": 0}

    monkeypatch.setattr(server_module, "run_bounded", capture)
    tools = {tool.name: tool for tool in build_server(config)._tool_manager.list_tools()}
    tools["repository_status"].fn()
    tools["diff_summary"].fn()
    tools["tofu_validate"].fn()
    tools["ansible_syntax"].fn("site.yml")

    assert len(calls) == 7
    for call in calls:
        env = call["env"]
        assert isinstance(env, dict)
        assert env["PATH"] == "/safe/bin"
        assert env["XDG_CACHE_HOME"] == "/safe/cache"
        assert "AWS_SECRET_ACCESS_KEY" not in env
        assert "CLOUD_TOKEN" not in env
        assert "TF_VAR_provider_secret" not in env
    assert all("ANSIBLE_CONFIG" not in call["env"] for call in calls[:-1])
    assert calls[-1]["env"]["ANSIBLE_CONFIG"] == str(config.repository / "ansible.cfg")
