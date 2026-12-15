# Setup readiness (#84)

The setup page now shows the required host command, HTTPS readiness, setup-code presence and OAuth callback preparation before submission. The code itself and stored secret are never rendered. The browser button is disabled if HTTPS or a setup code is missing; existing server token, CSRF, origin and OAuth validation remain authoritative. The host command is executed only by the operator. A cancelled OAuth flow may be restarted; the first successful callback consumes the token. Existing deployments and their volumes are unchanged.

The UI does not claim that a reverse proxy or Blizzard connection has been verified merely because HTTPS is indicated. The actual OAuth callback and a fresh Docker installation still require QA #33. No Docker socket, host command execution endpoint or automatic privileged operation has been introduced. Regression tests use an isolated PostgreSQL fixture and no production credentials.
