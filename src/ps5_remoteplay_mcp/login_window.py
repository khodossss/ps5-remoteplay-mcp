"""Linking window: the risks to confirm, then Sony's own PSN sign-in page in a native webview.

Sony only redirects to its own page after sign-in, so a normal browser cannot hand the result
back to us. The embedded window watches its own navigation, takes the code from that redirect,
then shows a PIN form in the same window.
"""

from __future__ import annotations

import html

from . import console, risks
from .backend.base import ConsoleError
from .config import Config

_STYLE = """
body { font-family: system-ui, sans-serif; background:#0d1117; color:#e6edf3; display:flex;
       align-items:center; justify-content:center; min-height:100vh; margin:0 }
.card { width: 360px; text-align:center }
h2 { font-weight:600 } p { color:#9da7b3; line-height:1.45 }
input { font-size:28px; letter-spacing:6px; width:220px; text-align:center; padding:8px;
        border-radius:8px; border:1px solid #30363d; background:#161b22; color:#e6edf3 }
button { margin-top:16px; font-size:16px; padding:10px 28px; border-radius:8px; border:0;
         background:#2f81f7; color:white; cursor:pointer }
.risks { width: 440px; text-align:left; align-self:flex-start; padding:14px 0 }
.risks h2 { margin:0 0 8px } .risks p { font-size:13px }
.risks ul { padding-left:18px; margin:0 } .risks li { margin:9px 0; line-height:1.4; font-size:14px }
.risks a { overflow-wrap:anywhere; color:#58a6ff }
.risks label { display:flex; gap:10px; align-items:flex-start }
.risks input { width:auto; margin-top:3px } .risks button { margin-right:10px }
button:disabled { opacity:.4; cursor:default } button.quiet { background:#30363d }
.err { color:#f85149; min-height:1.4em } .ok { color:#3fb950 }
"""

# The next page is opened by this page after accept() has answered: a page replaced from Python meanwhile
# would lose that answer.
_RISKS_PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>{style}</style></head><body>
<div class="card risks">{risks}
  <label><input type="checkbox" id="ok"><span>{confirm}</span></label>
  <button id="go" disabled>Continue</button><button id="no" class="quiet">Cancel</button>
</div>
<script>
const ok = document.getElementById('ok'), go = document.getElementById('go');
ok.onchange = () => {{ go.disabled = !ok.checked; }};
document.getElementById('no').onclick = () => window.pywebview.api.close();
go.onclick = async () => {{
  go.disabled = true;
  const next = await window.pywebview.api.accept_risks();
  if (next.url) location.href = next.url;
  else {{ document.open(); document.write(next.html); document.close(); }}
}};
</script></body></html>"""

_PIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>{style}</style></head><body>
<div class="card">
  <h2>Signed in as {user}</h2>
  <p>On the PS5 open<br><b>Settings → System → Remote Play → Pair Device</b><br>
  and type the 8-digit PIN here.</p>
  <form id="f"><input id="pin" inputmode="numeric" maxlength="9" autofocus autocomplete="off">
  <br><button type="submit">Link</button></form>
  <p id="msg" class="err"></p>
</div>
<script>
document.getElementById('f').onsubmit = async (e) => {{
  e.preventDefault();
  const msg = document.getElementById('msg');
  msg.className = ''; msg.textContent = 'Linking…';
  const r = await window.pywebview.api.submit_pin(document.getElementById('pin').value);
  if (r.ok) {{
    msg.className = 'ok'; msg.textContent = 'Linked! This window closes by itself.';
    setTimeout(() => window.pywebview.api.close(), 1500);
  }} else {{ msg.className = 'err'; msg.textContent = r.error; }}
}};
</script></body></html>"""

_ERROR_PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>{style}</style></head><body>
<div class="card"><h2>Sign-in failed</h2><p class="err">{error}</p>
<p>Close this window and run setup again.</p></div>
</body></html>"""


def _reason(err: Exception) -> str:
    return str(err) if isinstance(err, ConsoleError) else f"unexpected error: {type(err).__name__}"


def run(cfg: Config, host: str, user: str | None = None) -> bool:
    """Show the window; returns True once the console accepted the PIN, False if it was closed early.
    Raises ConsoleError with the reason when linking failed or the risks were not confirmed, ImportError /
    RuntimeError when no GUI backend is available."""
    import webview

    state: dict = {"user": user, "linked": False, "error": None}

    class Api:
        def accept_risks(self) -> dict:
            risks.accept(cfg)
            return {"html": pin_page()} if user else {"url": console.login_url(cfg)}

        def submit_pin(self, pin: str) -> dict:
            try:
                console.link(cfg, host, state["user"], pin)
            except Exception as err:  # raised into the page, it would leave "Linking..." forever
                state["error"] = _reason(err)
                return {"ok": False, "error": state["error"]}
            state["linked"] = True
            return {"ok": True}

        def close(self) -> None:
            window.destroy()

    def pin_page() -> str:
        return _PIN_PAGE.format(style=_STYLE, user=html.escape(state["user"]))

    risks.forget(cfg)  # every window asks
    risks_page = _RISKS_PAGE.format(style=_STYLE, risks=risks.as_html(), confirm=html.escape(risks.CONFIRM))
    window = webview.create_window(
        "Link PS5 - PSN sign-in",
        html=risks_page,
        js_api=Api(),
        width=520,
        height=780,
        text_select=True,  # the address of the terms can be copied
    )

    def on_loaded() -> None:
        if state["user"] or not risks.accepted(cfg):
            return
        url = window.get_current_url() or ""
        if not url.startswith(console.REDIRECT_PREFIX):
            return
        try:
            state["user"] = console.add_user_from_redirect(cfg, url)
        except Exception as err:  # raised in the event thread, it would leave Sony's page on screen
            state["error"] = _reason(err)
            window.load_html(_ERROR_PAGE.format(style=_STYLE, error=html.escape(state["error"])))
            return
        window.load_html(pin_page())

    window.events.loaded += on_loaded
    webview.start()
    if state["linked"]:
        return True
    if state["error"]:
        raise ConsoleError(state["error"])
    risks.require_accepted(cfg)  # closed or cancelled on the first page
    return False
