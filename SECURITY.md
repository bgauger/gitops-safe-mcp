# Security Policy

## Supported version

The latest commit on `main` is supported during this alpha phase.

## Threat model and deployment

The server assumes an operator-selected, trusted Git working tree. It prevents tool callers from selecting commands or escaping configured path roots, but it does not sandbox Git, OpenTofu, Ansible, providers, plugins, or repository code. Deploy as an unprivileged account with a read-only repository, minimal environment, no cloud/SSH secrets, restricted egress, and OS-level resource controls.

**Ansible `--syntax-check` may execute lookup plugins or collection/plugin code.** Review and pin collections, modules, configuration, inventory plugins, callback plugins, and the operator-managed executable/wrapper. Never point the service at untrusted pull requests.

OpenTofu `validate` may initialize/read installed provider schemas but does not plan or apply. Do not provide production credentials. Audit records exclude output, but targets and process metadata may still be operationally sensitive; protect and rotate the log.

Report vulnerabilities privately to the repository owner. Do not include secrets or private topology in reports.
