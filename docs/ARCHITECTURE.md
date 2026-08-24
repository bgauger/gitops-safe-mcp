# Architecture

One stdio MCP process registers four fixed tools. Configuration is loaded from environment variables; tool arguments can select only a playbook path below the configured playbook directory. A single environment builder supplies every child with an explicit safe-variable allowlist and adds `ANSIBLE_CONFIG` only for Ansible. A single subprocess helper enforces timeout and byte caps and returns structured metadata. Each invocation receives a UUID and appends JSONL audit metadata.

## Trust boundaries

1. The MCP caller is untrusted and cannot provide executable names or flags.
2. Configuration is operator-managed and trusted, including the absolute Ansible command tuple.
3. The Git working tree and its OpenTofu/Ansible code are trusted input, not passive data.
4. External binaries/plugins remain outside the Python process and require OS sandboxing.

## Deliberately absent

Git add/commit/push/reset/checkout, OpenTofu init/plan/apply/destroy/import, Ansible execution beyond `--syntax-check`, arbitrary shell execution, credential handling, and network APIs are not implemented.
