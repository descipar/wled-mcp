# Security policy

wled-mcp is a privately maintained hobby project. It is provided "as is" under the
[Apache License 2.0](LICENSE) (see Sections 7 and 8: no warranty, no liability). Use it
at your own risk.

- There is no security support: no private reporting channel, no response commitment,
  no guaranteed fixes, no advisories and no bug bounty.
- You may report a problem as a regular
  [GitHub issue](https://github.com/descipar/wled-mcp/issues). Do not include exploit
  details, credentials or information about your own installation. You are also free to
  fix it in a fork under the license terms.
- Run the Streamable HTTP service only on a network you trust, with its access token
  and Host/Origin allowlist configured as described in the README. Do not expose it to
  the internet.

## Practical limits

A bounded source review and automated static checks are recorded in
[issue #181 validation](docs/validation/m3-m6.md). This was one pass over selected
areas, not an exhaustive audit or a security guarantee.

- Hub authentication does not protect the service's direct endpoint. The service's
  own bearer credential and exact Host/Origin allowlists are required. A caller with
  that credential can bypass hub-specific permissions; server profiles still apply.
- HTTP has no built-in TLS, per-user identity or rate limiting. Use a trusted network
  and protect the credential in transit. The defaults bind to loopback; changing the
  binding requires an explicit Host allowlist. Do not expose the service to the internet.
- The operator controls the inventory and DNS. Configured HTTP(S) root URLs may use
  non-default ports and reach any address the process can reach; inventory validation
  is not an outbound firewall. Redirects and environment proxies are disabled. Limit
  process network access to the controllers it needs.
- A session entry (`wled_add_device` with `persist=false`) lasts for the process lifetime, is
  shared by every client of one HTTP service and cannot be removed before a restart; at most 16 exist and each logs one
  count-only line on stderr. It adds no reach beyond a persistent enrollment (same RFC 1918 literal, one read, client
  confirmation, profile `full`).
- Run explicit discovery (CLI or `wled_discover_devices`) only on trusted networks. Its
  temporary IPv4 mDNS reply socket is bound to one local RFC 1918 address (not to all
  interfaces) for at most 6 seconds and accepts untrusted, unauthenticated responses from
  any peer that reaches that address from the mDNS source port; binding an address is not
  binding a network device, and the OS default may be a private VPN interface. Parsing is
  bounded. Announced private hosts are read with one `GET /json/info`
  (`configured_only` narrows this to configured controllers); discovery never enrolls a
  candidate or writes to a device ([contract](docs/contract/discovery.md#interface-selection-mdns)).
- Keep configuration, token files and the data directory private and operator-owned.
  Created storage files use 0600 and directories 0700 on POSIX; existing permissions
  are not repaired and Windows permission semantics differ. Shared storage with a
  hostile concurrent writer is not supported ([#220](https://github.com/descipar/wled-mcp/issues/220)).
  Symlinked snapshot files, device directories and the `backups/` root are refused, so the
  data directory must be a real location (not reached through a link inside it).
- Results intentionally carry lighting content, configured names/IDs and discovery
  candidates. Do not put credentials or installation details in names, presets or
  imported content, or paste those results into public reports. Diagnostic redaction
  is not a general-purpose content scrubber.

Ruff security rules and CodeQL supplement review; a green workflow does not mean zero
findings. The medium CodeQL finding for discovery interface binding
([first record](docs/validation/m3-m6.md)) was reassessed with the change to a single bound
address ([record](docs/validation/m7-m8.md#issue-287-validation-interface-host-names-configured-only));
the alert is neither dismissed nor suppressed, and its state is what the code scan reports. Dependabot proposes monthly grouped
dependency and action updates for review; updates are not automatically merged or deployed. These
checks do not create security support or a commitment to triage or respond.
