# Security Policy

## Reporting a vulnerability

Please don't report security problems in public issues.

Report them privately through GitHub: open the [Security tab](https://github.com/pcamp96/layerpal/security) of the LayerPal repository and choose **Report a vulnerability**. Only the maintainer can see the report.

If the problem is also in Bambuddy (most of LayerPal's code comes from it), say so in the report so it can be raised with Bambuddy too.

### What to include

- What the vulnerability is
- Steps to reproduce it
- The LayerPal version (Settings shows it) and how you installed it (Docker, Windows installer, native)
- What an attacker could do with it
- A suggested fix, if you have one

### What to expect

LayerPal is maintained by one person, so there are no fixed response times. Reports are acknowledged as soon as they're read, and fixes for serious issues go out in a release as soon as they're ready. You'll be credited in the release notes unless you'd rather not be.

## Supported versions

Only the latest release on each channel (stable, beta, daily) gets security fixes. Update before reporting if you can.

## Security Considerations

### Network Security

LayerPal talks to your printers over your local network:

- **Bambu Lab**: MQTT over TLS (port 8883) and FTPS (port 990), both encrypted
- **FlashForge**: the printer's LAN HTTP API (port 8898) and camera stream (port 8080). These are plain HTTP, so keep FlashForge printers on a trusted network

### Recommendations

1. **Run on trusted network**: LayerPal should only be accessible on your local network
2. **Use reverse proxy**: If exposing to the internet, use a reverse proxy with HTTPS
3. **Keep updated**: Always run the latest version for security patches
4. **Secure API keys**: Treat API keys like passwords; don't share them publicly
5. **Developer Mode**: Use your printer's Developer Mode access code; don't share it

### Known Security Features

- API key authentication for external access
- No default credentials
- Local-only by default (no cloud dependency)
- TLS encryption for Bambu Lab printer communication

## Scope

The following are **in scope** for security reports:

- Authentication/authorization bypasses
- Remote code execution
- SQL injection
- Cross-site scripting (XSS)
- Cross-site request forgery (CSRF)
- Sensitive data exposure
- Insecure direct object references

The following are **out of scope**:

- Issues in dependencies (report to the upstream project)
- Social engineering attacks
- Physical attacks
- Denial of service (DoS) attacks
- Issues requiring physical access to the server

## Security stance

These rules come from Bambuddy, and LayerPal keeps them.

The following rules apply to every PR that touches authentication,
authorization, permission gating, secret handling, or any code that
decides whether to allow or deny an action. They are not aspirational —
each one is enforced by a CI test that fails the build on violation.

### 1. Default-deny, allowlist over denylist

At any security boundary, the safe default is to deny and the
exceptions are listed explicitly. Denylists fail open on growth — every
new resource added to the codebase is implicitly granted access until
someone remembers to deny it. Allowlists fail closed: an unmapped new
resource gets a 403, which is loud and recoverable.

Concretely:

- `_APIKEY_SCOPE_BY_PERMISSION` in `backend/app/core/auth.py` is the
  load-bearing API-key authorization map. Every `Permission` enum value
  must be either present here with a scope flag, or present in
  `_APIKEY_DENIED_PERMISSIONS`. Unmapped permissions return 403.
- Route auth dependencies are explicit, not implicit. A route without a
  `Depends(require_*)` decorator must be listed in the route-audit
  `PUBLIC_ROUTES` allowlist with a justification comment, or CI fails.

### 2. Fail-closed in auth code

No `except Exception:` (or bare `except:`) in authentication,
authorization, or permission code may return a permissive value
(`None`, `True`, an admin user, an empty filter that lets everything
through, etc.). The catch-all either re-raises or returns a denial.
This is CWE-636 "Not Failing Securely" — see
<https://cwe.mitre.org/data/definitions/636.html>.

The lint scope is `backend/app/core/auth.py`,
`backend/app/core/permissions.py`,
`backend/app/api/routes/auth*.py`. Any `except Exception:` block in
those files must be tagged `# SEC-AUTH-EXC: <reason>` on the same
line; CI fails otherwise. (We use a standalone marker rather than
`# noqa: ...` because ruff reserves the latter syntax for its own
error codes.)

One bounded exception: an open camera stream re-checks its viewer 30
seconds after the last check that allowed it. Once a check is due, no
frame goes out until it has run. If it cannot be read (it raises),
frames continue for at most 5 seconds from when it began; then a second
check runs (at once, if the first took longer), and the stream ends
unless that one allows it. A stream opened on `camera:view_own` (#3854)
is for one print: it ends as soon as a print starts or ends on its
printer, and its re-check also requires that the run it was opened for
is still open there and came from a queue job of the viewer's. While a
print start or end is being handled, and after a start until the new
print's run is written, no such stream opens on that printer.

### 3. No hardcoded fallback secrets

Production secrets (JWT signing keys, encryption keys, OAuth client
secrets, API tokens) have no string-literal fallback in source. The
codebase reads them from env vars or generates them on first run; if a
secret is missing AND cannot be generated, the app refuses to start
rather than booting with a known value. CI greps the source for
`-change-in-production`-shaped strings and fails on any hit.

### 4. Negative-path tests required for any auth change

Any PR that adds or modifies an auth dependency, permission check, or
scope flag includes tests for the negative paths:

- "No credentials → 401"
- "Wrong credentials → 401"
- "Right credentials, wrong scope → 403"
- "Expired / revoked credentials → 401"

A test asserting the happy path passes is necessary but not sufficient.
The failure modes are where the vulnerabilities live. The structural
backstops above catch *categories* of regression; the negative-path
tests catch *specific* regressions in the new code.

### 5. Path joins under a trusted parent use the safe-join helper

Anywhere a code path joins a string from outside the function's
scope (request body, query/path param, `UploadFile.filename`, ZIP
`namelist()` entry, tarfile member, **printer FTP-listing entry**) under
a trusted directory, the join must route through
`backend.app.utils.safe_path.safe_join_under(parent, *parts)`. The helper
resolves the joined path and asserts it is a descendant of the parent —
defeating both absolute-path collapse (`Path("/a") / "/b"` → `Path("/b")`)
and `..` traversal.

Sites that have an inline guard (an explicit resolve + `is_relative_to`,
a basename-stripping helper like `_safe_filename`, or a pre-validated
alphanumeric filter) carry a `# SEC-PATH-OK: <reason>` marker on the
same line. CI walks **both** `backend/app/api/routes/` and
`backend/app/services/` and fails the build on any
``<dir-like> / <variable>`` join without either the helper or the
marker. The services layer is in scope because it receives values from
the routes verbatim and from external sources LayerPal has no control
over (the compromised-printer threat model: a malicious printer can
serve crafted FTP-listing entries that flow straight into a path join).

### Where these rules live in the codebase

| Rule | Enforcement | Location |
|------|-------------|----------|
| 1. Allowlist over denylist (Permission) | `test_every_permission_has_a_classification` | `backend/tests/integration/test_auth_apikey_rbac.py` |
| 1. Allowlist over denylist (routes) | `test_routes_have_explicit_auth_deps` | `backend/tests/unit/test_route_auth_coverage.py` |
| 2. Fail-closed in auth code | `test_no_fail_open_in_auth_modules` | `backend/tests/unit/test_no_fail_open_in_auth.py` |
| 3. No hardcoded fallback secrets | `test_no_hardcoded_secrets` | `backend/tests/unit/test_no_hardcoded_secrets.py` |
| 4. Negative-path tests required | Reviewer responsibility (no automated CI gate yet) | PR review |
| 5. Safe-join under trusted parent | `test_route_path_arithmetic_is_safe_joined_or_marked` | `backend/tests/unit/test_no_unsafe_path_joins.py` |

If you are adding a CI rule, update this table. If you are removing a
CI rule, you are removing a security backstop and the PR description
must explain why.

---

Thank you for helping keep LayerPal and its users safe.
