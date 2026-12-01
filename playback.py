import hashlib
import secrets
from pathlib import Path
from urllib.parse import urlsplit

import gi
gi.require_version("WebKit", "6.0")
gi.require_version("Soup", "3.0")
from gi.repository import Gio, GLib, Soup, WebKit


ROOT = Path(__file__).resolve().parent
SCHEME = "swfplayer"


class Playback:
    """Serve the player and the chosen movie inside WebKit, without a network listener."""
    def __init__(self):
        self.context = WebKit.WebContext.new()
        languages = [code.replace("_", "-") for code in GLib.get_language_names()
                     if code not in ("C", "POSIX") and "." not in code and "@" not in code]
        self.context.set_preferred_languages(languages or ["en"])
        self.context.register_uri_scheme(SCHEME, self._serve)
        security = self.context.get_security_manager()
        security.register_uri_scheme_as_secure(SCHEME)
        security.register_uri_scheme_as_cors_enabled(SCHEME)
        self.session = WebKit.NetworkSession.new(
            str(Path(GLib.get_user_data_dir()) / "flash-adwaita" / "web"),
            str(Path(GLib.get_user_cache_dir()) / "flash-adwaita" / "web"))
        self.files = {"/" + name: ROOT / "web" / name for name in ("index.html", "config.js", "stage.js")}
        for asset in (ROOT / "engine").iterdir():
            if asset.suffix in (".js", ".wasm"):
                self.files["/engine/" + asset.name] = asset

    def view(self, on_message):
        manager = WebKit.UserContentManager()
        manager.register_script_message_handler("stage", None)
        handler = manager.connect("script-message-received::stage", on_message)
        policy = WebKit.WebsitePolicies(autoplay=WebKit.AutoplayPolicy.ALLOW)
        view = WebKit.WebView(web_context=self.context, network_session=self.session,
                              user_content_manager=manager, website_policies=policy)
        view.message_handler = handler
        view.get_settings().set_media_playback_requires_user_gesture(False)
        view.movie_host = view.movie_file = None
        view.movie_url = "about:blank"
        view.connect("decide-policy", self._policy)
        return view

    @staticmethod
    def select(view, path):
        view.movie_file = path
        view.movie_host = hashlib.sha256(bytes(path)).hexdigest() + ".local"
        view.movie_url = f"{SCHEME}://{view.movie_host}/index.html?load={secrets.token_hex(8)}"

    @staticmethod
    def _policy(view, decision, kind):
        if kind in (WebKit.PolicyDecisionType.NAVIGATION_ACTION, WebKit.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri()
            if kind == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION or uri not in ("about:blank", view.movie_url):
                decision.ignore()
                return True
        return False

    def _serve(self, request):
        view = request.get_web_view()
        url = urlsplit(request.get_uri())
        try:
            if not view or url.hostname != view.movie_host:
                raise ValueError("Invalid movie origin")
            path = view.movie_file if url.path == "/movie.swf" else self.files[url.path]
            types = {".html": "text/html", ".js": "application/javascript", ".wasm": "application/wasm"}
            stream = Gio.File.new_for_path(str(path)).read(None)
            size = stream.query_info("standard::size", None).get_size()
            content_type = types.get(path.suffix, "application/octet-stream")
            response = WebKit.URISchemeResponse.new(stream, size)
            headers = Soup.MessageHeaders.new(Soup.MessageHeadersType.RESPONSE)
            headers.append("Content-Type", content_type)
            response.set_http_headers(headers)
            response.set_content_type(content_type)
            response.set_status(200, None)
            request.finish_with_response(response)
        except (ValueError, KeyError, OSError, GLib.Error):
            request.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "File unavailable", Gio.IOErrorEnum.NOT_FOUND))
