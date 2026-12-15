# Security and data handling

This release targets one trusted local operator. Use a private local filesystem, private parent directories, a dedicated account or workspace and a different volume for each logical session. Keep all storage outside repositories and outside the agent's filesystem permissions. Directory names and session hashes are identifiers, never access credentials.

## Data lifecycle

- Archive mode stores stages and snapshots under `~/.cfs/<sha256(session)>` unless `--home` overrides it. VFS keeps immutable deltas under `VOLUME/<sha256("segments")>`, plus a lock and `view.json` containing index metadata and temporary text.
- On Linux use `umask 077`, directories owned by you with mode 0700, and files with mode 0600. CFS refuses links in storage and input paths. On Windows protect storage with OS ACLs. Platform support there has not been verified.
- Imports, exports, backups, reviewed deltas and host transcripts can all contain secrets. There is no built-in encryption or automatic deletion. Stop clients before backup, restoration or deletion. Remove the entire retired session, review files, host history and backups according to your retention requirements.
- The VFS view changes what is sent on a future request. It cannot revoke previously transmitted data. Side requests from host features, prompt caches and provider retention remain outside CFS control.

## Trust boundaries

Only launch stdio for a trusted local client. The launch arguments authorize the source file. Do not let an agent choose filesystem paths, server commands or upstream URLs. Never use public bind addresses, port forwarding or a shared gateway. The OpenCode config contains a short-lived bearer credential. Use a new private config, a trusted endpoint and a separate protected provider key file. Loopback backends must be under your control. Stop the gateway when idle. Do not give the client process access to provider credentials through its environment.

The OpenCode gateway authenticates the local request, rebuilds headers and connects directly to the configured endpoint. HTTPS uses the system trust store. Redirects are rejected. Only the optional provider credential is added. Request counts limit forwarded calls, with no assurance about cost. Review quotas before running a cloud model.

All recovered data, including previews, directory names and tool output, may contain hostile instructions. Keep authoritative instructions in the host. Review consequential actions separately. Role separation reduces accidental elevation and cannot guarantee prompt injection resistance.

Hashes detect accidental damage when the reference is trustworthy. They do not authenticate a local writer. A hostile process with the same OS identity, directory replacement races in untrusted ancestors, a malicious MCP client, compromised host plugins and physical disk loss are outside the protection boundary. See [storage limits and recovery](docs/format.md).

## Reporting

Send a minimal synthetic reproducer through the repository's private vulnerability reporting channel if enabled, or contact the maintainer privately. Include versions and the affected mode. Never attach credentials, actual archives, private prompts, client configs or full logs to a public issue. The current version is the only release line under review.
