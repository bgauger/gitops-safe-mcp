from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is not configured: {name}")
    return value


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _relative(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default))
    if value.is_absolute():
        raise ValueError(f"{name} must be relative to GITOPS_SAFE_REPOSITORY")
    return value


@dataclass(frozen=True)
class Config:
    repository: Path
    tofu_directory: Path
    playbook_directory: Path
    inventory: Path
    ansible_config: Path
    ansible_playbook_command: tuple[str, ...]
    audit_path: Path
    command_timeout: int
    validation_timeout: int
    max_stdout_bytes: int
    max_stderr_bytes: int

    @classmethod
    def load(cls) -> "Config":
        command = tuple(shlex.split(os.getenv("GITOPS_SAFE_ANSIBLE_PLAYBOOK_COMMAND", "/usr/bin/ansible-playbook")))
        if not command or not Path(command[0]).is_absolute():
            raise ValueError("GITOPS_SAFE_ANSIBLE_PLAYBOOK_COMMAND must start with an absolute, operator-managed executable path")
        return cls(
            repository=Path(_required("GITOPS_SAFE_REPOSITORY")).expanduser().resolve(strict=True),
            tofu_directory=_relative("GITOPS_SAFE_TOFU_DIRECTORY", "terraform/infrastructure"),
            playbook_directory=_relative("GITOPS_SAFE_PLAYBOOK_DIRECTORY", "ansible/playbooks"),
            inventory=_relative("GITOPS_SAFE_ANSIBLE_INVENTORY", "ansible/inventory/hosts.yml"),
            ansible_config=_relative("GITOPS_SAFE_ANSIBLE_CONFIG", "ansible.cfg"),
            ansible_playbook_command=command,
            audit_path=Path(os.getenv("GITOPS_SAFE_AUDIT_PATH", "./var/audit.jsonl")).expanduser(),
            command_timeout=_positive_int("GITOPS_SAFE_COMMAND_TIMEOUT", 30),
            validation_timeout=_positive_int("GITOPS_SAFE_VALIDATION_TIMEOUT", 180),
            max_stdout_bytes=_positive_int("GITOPS_SAFE_MAX_STDOUT_BYTES", 20_000),
            max_stderr_bytes=_positive_int("GITOPS_SAFE_MAX_STDERR_BYTES", 4_000),
        )
