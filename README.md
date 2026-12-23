# OX Bridge 2.0 · personal preview

Single-owner PHP dashboard with an on-demand Chromium worker. Experimental UI automation, independent of Trove. No Gemini API credentials are bundled. Only use with an account and service that permit this workflow.

Deploy cloud/ with the free Docker blueprint. OX_SECRET is a private pairing value, never commit it. Only /healthz is a health probe. A remote desktop link grants full browser control for up to ten minutes. Open it privately, verify the address bar, and close it before verification. The browser profile disappears on sleep, restart or reset. Do not expose VNC directly. No uptime pinger is included.

The dashboard is distributed separately as an installer. It uses text-only Chat Completions. Chrome selectors OX_INPUT, OX_OUTPUT and OX_STOP may require adaptation to the tenant UI. Requests share one conversation. Do not share the API key. Verify a new empty conversation before using confidential material. Provider login and automation compatibility are unverified. Free hours are shared across a workspace.

## 2.1
Manual remote control uses a disposable Chromium process and its own temporary home. Closing the viewer does not end the session. Use End Remote to destroy the profile before running the 24pay.lol mobile layout check. The check runs in an empty Playwright context. The original API is independent. No session transfer is supported. Use only trusted pages. This single-user container does not provide a separate OS sandbox per browser.
