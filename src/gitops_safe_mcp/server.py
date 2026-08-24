from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from mcp.server.fastmcp import FastMCP

from .config import Config


SAFE_SUBPROCESS_VARIABLES = frozenset({"PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "TMPDIR"})


def subprocess_environment(*, ansible_config: Path | None = None) -> dict[str, str]:
    """Build the complete, minimal environment supplied to a child process."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key in SAFE_SUBPROCESS_VARIABLES or key.startswith("LC_") or key.startswith("XDG_")
    }
    if ansible_config is not None:
        env["ANSIBLE_CONFIG"] = str(ansible_config)
    return env


def contained_path(root: Path, relative: Path, *, kind: str, suffixes: set[str] | None = None) -> Path:
    """Resolve a configured relative path and require strict containment under root."""
    resolved_root = root.resolve(strict=True)
    if relative.is_absolute():
        raise ValueError("Path must be relative to its allowed root")
    candidate = (resolved_root / relative).resolve(strict=True)
    if candidate == resolved_root or resolved_root not in candidate.parents:
        raise ValueError("Resolved path must remain strictly inside its allowed root")
    if kind == "directory" and not candidate.is_dir():
        raise ValueError("Configured directory does not exist")
    if kind == "file" and (not candidate.is_file() or (suffixes is not None and candidate.suffix not in suffixes)):
        raise ValueError("Configured file is missing or has an unsupported suffix")
    return candidate


def run_bounded(command: Sequence[str], config: Config, *, cwd: Path, timeout: int | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    limit = timeout if timeout is not None else config.command_timeout
    started = time.monotonic()
    try:
        process = subprocess.run(list(command), cwd=cwd, env=env, text=False, capture_output=True, timeout=limit, check=False)
        return {"exit_code": process.returncode, "stdout": process.stdout[-config.max_stdout_bytes:].decode("utf-8", "replace"), "stderr": process.stderr[-config.max_stderr_bytes:].decode("utf-8", "replace"), "timed_out": False, "duration_ms": int((time.monotonic() - started) * 1000)}
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout or "").encode()
        return {"exit_code": None, "stdout": stdout[-config.max_stdout_bytes:].decode("utf-8", "replace"), "stderr": "command timed out", "timed_out": True, "duration_ms": int((time.monotonic() - started) * 1000)}


def audit(config: Config, tool: str, target: str, result: dict[str, Any], request_id: str) -> None:
    config.audit_path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": int(time.time()), "request_id": request_id, "tool": tool, "target": target[:240], "mutating": False, "exit_code": result.get("exit_code"), "timed_out": bool(result.get("timed_out")), "duration_ms": result.get("duration_ms")}
    with config.audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def _record(config: Config, tool: str, target: str, result: dict[str, Any]) -> dict[str, Any]:
    request_id = str(uuid.uuid4())
    audit(config, tool, target, result, request_id)
    return {"request_id": request_id, **result}


def validate_configured_paths(config: Config) -> tuple[Path, Path, Path, Path]:
    tofu = contained_path(config.repository, config.tofu_directory, kind="directory")
    playbooks = contained_path(config.repository, config.playbook_directory, kind="directory")
    inventory = contained_path(config.repository, config.inventory, kind="file", suffixes={".yml", ".yaml", ".ini"})
    ansible_config = contained_path(config.repository, config.ansible_config, kind="file", suffixes={".cfg"})
    return tofu, playbooks, inventory, ansible_config


def build_server(config: Config | None = None) -> FastMCP:
    cfg = config or Config.load()
    if not cfg.repository.is_dir() or not (cfg.repository / ".git").exists():
        raise RuntimeError("GITOPS_SAFE_REPOSITORY must be a Git working tree")
    mcp = FastMCP("gitops-safe")

    @mcp.tool()
    def repository_status() -> dict[str, Any]:
        env = subprocess_environment()
        status = _record(cfg, "repository_status", "configured-repository:status", run_bounded(["git", "status", "--short", "--branch"], cfg, cwd=cfg.repository, env=env))
        recent = _record(cfg, "repository_status", "configured-repository:recent", run_bounded(["git", "log", "-5", "--oneline", "--decorate"], cfg, cwd=cfg.repository, env=env))
        return {"status": status, "recent": recent}

    @mcp.tool()
    def diff_summary() -> dict[str, Any]:
        env = subprocess_environment()
        stat = _record(cfg, "diff_summary", "configured-repository:stat", run_bounded(["git", "diff", "--stat", "--"], cfg, cwd=cfg.repository, env=env))
        names = _record(cfg, "diff_summary", "configured-repository:names", run_bounded(["git", "status", "--short"], cfg, cwd=cfg.repository, env=env))
        return {"stat": stat, "names": names}

    @mcp.tool()
    def tofu_validate() -> dict[str, Any]:
        tofu = contained_path(cfg.repository, cfg.tofu_directory, kind="directory")
        env = subprocess_environment()
        fmt = _record(cfg, "tofu_validate", str(cfg.tofu_directory) + ":fmt", run_bounded(["tofu", "fmt", "-check", "-recursive"], cfg, cwd=tofu, timeout=cfg.validation_timeout, env=env))
        validate = _record(cfg, "tofu_validate", str(cfg.tofu_directory) + ":validate", run_bounded(["tofu", "validate", "-no-color"], cfg, cwd=tofu, timeout=cfg.validation_timeout, env=env))
        return {"fmt": fmt, "validate": validate}

    @mcp.tool()
    def ansible_syntax(playbook: str) -> dict[str, Any]:
        """Syntax-check one configured playbook. WARNING: lookup plugins may execute during syntax-check."""
        _, playbooks, inventory, ansible_config = validate_configured_paths(cfg)
        candidate = contained_path(playbooks, Path(playbook), kind="file", suffixes={".yml", ".yaml"})
        env = subprocess_environment(ansible_config=ansible_config)
        command = [*cfg.ansible_playbook_command, "--syntax-check", "-i", str(inventory), str(candidate)]
        return _record(cfg, "ansible_syntax", str(candidate.relative_to(cfg.repository)), run_bounded(command, cfg, cwd=cfg.repository, timeout=cfg.validation_timeout, env=env))

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a constrained read/validation-only GitOps MCP server")
    parser.parse_args()
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
