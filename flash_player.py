#!/usr/bin/env python3
import gettext
import json
import os
import sys
import tempfile
from pathlib import Path

import gi
gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk
from playback import Playback, ROOT, WebKit

APP_ID = "io.github.zalimannard.FlashPlayer"
_ = gettext.translation("flash-adwaita", localedir=ROOT / "locale", fallback=True).gettext


class History:
    def __init__(self):
        self.file = Path(GLib.get_user_state_dir()) / "flash-adwaita" / "recent.json"
        try:
            values = json.loads(self.file.read_text())
            self.items = [Path(p) for p in values if isinstance(p, str) and os.path.isabs(p)][:12] if isinstance(values, list) else []
        except (OSError, ValueError):
            self.items = []

    def store(self, path, *, remove=False):
        items = [p for p in self.items if p != path]
        if not remove:
            items.insert(0, path)
        self.items = items[:12]
        self.file.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.file.parent, delete=False) as out:
            json.dump(list(map(str, self.items)), out, ensure_ascii=False)
        os.replace(out.name, self.file)


def tool(action, icon, label):
    return Gtk.Button(action_name="win." + action, icon_name=icon, tooltip_text=label)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Flash Player", default_width=840, default_height=610)
        self.view = self.path = self.timer = None
        self.ready = self.paused = self.muted = False
        for name, callback in {
            "open": self.choose, "library": self.library, "pause": self.pause, "mute": self.mute,
            "restart": self.restart, "fullscreen": self.toggle_fullscreen, "about": self.about,
            "close": self.close,
        }.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda a, p, f=callback: f())
            self.add_action(action)

        self.header = Adw.HeaderBar()
        self.title_widget = Adw.WindowTitle(title="Flash Player")
        self.header.set_title_widget(self.title_widget)
        self.back = tool("library", "go-previous-symbolic", _("Recent files"))
        self.open_btn = tool("open", "document-open-symbolic", _("Open a SWF file"))
        self.header.pack_start(self.back)
        self.header.pack_start(self.open_btn)
        menu = Gio.Menu()
        menu.append(_("Restart movie"), "win.restart")
        menu.append(_("About Flash Player"), "win.about")
        self.header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text=_("Main menu")))
        self.full_btn = tool("fullscreen", "view-fullscreen-symbolic", _("Fullscreen"))
        self.sound_btn = tool("mute", "audio-volume-high-symbolic", _("Mute"))
        self.pause_btn = tool("pause", "media-playback-pause-symbolic", _("Pause"))
        for btn in (self.full_btn, self.sound_btn, self.pause_btn):
            self.header.pack_end(btn)
        self.stack = Gtk.Stack()
        self.overlay = Adw.ToastOverlay(child=self.stack)
        self.toolbar = Adw.ToolbarView(content=self.overlay)
        self.toolbar.add_top_bar(self.header)
        self.set_content(self.toolbar)

        self.home = Adw.PreferencesPage()
        self.stack.add_named(self.home, "home")
        self.empty = Adw.StatusPage(icon_name=APP_ID, title="Flash Player",
                                    description=_("Open a Flash game or animation."))
        open_button = Gtk.Button(label=_("Open a File…"), halign=Gtk.Align.CENTER, action_name="win.open")
        open_button.add_css_class("pill")
        open_button.add_css_class("suggested-action")
        self.empty.set_child(open_button)
        self.stack.add_named(self.empty, "empty")
        self.recent_group = Adw.PreferencesGroup(title=_("Recent files"))
        self.home.add(self.recent_group)
        self.rows = []
        self.stage = Gtk.Overlay()
        self.stack.add_named(self.stage, "stage")
        self.spinner = Gtk.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.spinner.set_can_target(False)
        self.stage.add_overlay(self.spinner)
        self.surface = app.runtime.view(lambda manager, val: self.message(self.surface, val))
        self.stage.set_child(self.surface)
        self.surface.connect("web-process-terminated", lambda v, reason: self.failed(v, _("The playback engine stopped.")))
        self.surface.connect("load-failed", self.load_failed)


        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", self.dropped)
        self.add_controller(drop)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.pressed)
        self.add_controller(keys)
        motion = Gtk.EventControllerMotion()
        motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        motion.connect("motion", self.fullscreen_motion)
        self.add_controller(motion)
        self.connect("notify::fullscreened", self.fullscreen_changed)
        self.connect("close-request", self.closing)
        self.library()

    def recent(self):
        for row in self.rows:
            self.recent_group.remove(row)
        self.rows.clear()
        for path in self.get_application().history.items:
            row = Adw.ActionRow(title=path.name, subtitle=str(path.parent), use_markup=False,
                                title_lines=1, subtitle_lines=1, activatable=True)
            row.add_prefix(Gtk.Image(icon_name="video-x-generic-symbolic"))
            forget = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text=_("Remove from recent files"),
                                valign=Gtk.Align.CENTER)
            forget.add_css_class("flat")
            forget.connect("clicked", lambda b, p=path: self.forget(p))
            row.add_suffix(forget)
            row.connect("activated", lambda r, p=path: self.play(p))
            self.recent_group.add(row)
            self.rows.append(row)
        self.stack.set_visible_child(self.home if self.rows else self.empty)
        self.open_btn.set_visible(bool(self.rows))
        self.open_btn.set_child(Adw.ButtonContent(icon_name="document-open-symbolic", label=_("Open")))

    def update_history(self, path, remove=False):
        try:
            self.get_application().history.store(path, remove=remove)
        except OSError:
            self.overlay.add_toast(Adw.Toast(title=_("Could not save recent files.")))
        for win in self.get_application().get_windows():
            if win.view is None:
                win.recent()

    def forget(self, path):
        self.update_history(path, remove=True)

    def choose(self):
        filt = Gtk.FileFilter(name=_("Flash movies"))
        filt.add_suffix("swf")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog = Gtk.FileDialog(title=_("Open a SWF file"), filters=filters, default_filter=filt)
        for path in self.get_application().history.items:
            if path.parent.is_dir():
                dialog.set_initial_folder(Gio.File.new_for_path(str(path.parent)))
                break

        def selected(d, result):
            try:
                self.open_file(d.open_finish(result))
            except GLib.Error as err:
                if not err.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.error(err.message)
        dialog.open(self, None, selected)

    def open_file(self, file):
        path = file.get_path()
        if path:
            self.play(Path(path))
        else:
            self.error(_("Choose a local SWF file."))

    def dropped(self, target, file, x, y):
        self.open_file(file)
        return True

    def error(self, message):
        dialog = Adw.AlertDialog(heading=_("Could not open movie"), body=message, body_use_markup=False)
        dialog.add_response("close", _("Close"))
        dialog.present(self)

    def cancel_timer(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def unload(self):
        self.cancel_timer()
        view, self.view = self.view, None
        if view:
            view.set_is_muted(True)
            view.stop_loading()
            view.movie_file = view.movie_host = None
            view.movie_url = "about:blank"
            view.load_uri("about:blank")
        self.path = None
        self.ready = self.paused = False
        self.spinner.stop()
        self.spinner.set_visible(False)

    def library(self):
        self.unload()
        if self.is_fullscreen():
            self.unfullscreen()
        self.title_widget.set_title("Flash Player")
        self.title_widget.set_subtitle("")
        self.set_title("Flash Player")
        self.recent()
        self.controls()

    def play(self, path):
        try:
            path = path.resolve(strict=True)
            if not path.is_file():
                raise ValueError(_("Choose a local SWF file."))
            with path.open("rb") as f:
                header = f.read(8)
            if len(header) < 8 or header[:3] not in (b"FWS", b"CWS", b"ZWS"):
                raise ValueError(_("This file does not contain a SWF movie."))
        except (ValueError, OSError, RuntimeError) as err:
            self.error(str(err))
            return
        self.unload()
        self.path = path
        view = self.surface
        self.get_application().runtime.select(view, path)
        self.view = view
        view.set_is_muted(self.muted)
        self.open_btn.set_icon_name("document-open-symbolic")
        self.stack.set_visible_child(self.stage)
        self.title_widget.set_title(path.stem)
        self.title_widget.set_subtitle("")
        self.set_title(path.name + " — Flash Player")
        self.spinner.set_visible(True)
        self.spinner.start()
        self.controls()
        def timeout():
            self.timer = None
            self.failed(view, _("The movie did not finish loading."))
            return GLib.SOURCE_REMOVE
        self.timer = GLib.timeout_add_seconds(90, timeout)
        url = view.movie_url
        def start_frame(widget, clock):
            if self.view is not widget or widget.movie_url != url:
                return GLib.SOURCE_REMOVE
            if widget.get_width() < 1 or widget.get_height() < 1:
                return GLib.SOURCE_CONTINUE
            widget.load_uri(widget.movie_url)
            return GLib.SOURCE_REMOVE
        view.add_tick_callback(start_frame)

    def load_failed(self, view, event, url, err):
        if url == view.movie_url and not err.matches(WebKit.NetworkError.quark(), WebKit.NetworkError.CANCELLED):
            return self.failed(view, err.message)
        return True

    def failed(self, view, text):
        if view is self.view:
            self.library()
            self.error(text)
        return True

    def message(self, view, value):
        if view is not self.view:
            return
        event = json.loads(value.to_string())
        if event.get("page") != view.movie_url:
            return
        if event["kind"] == "error":
            self.failed(view, event["data"])
        elif event["kind"] == "ready":
            self.cancel_timer()
            meta = event["data"]
            self.ready = True
            self.spinner.stop()
            self.spinner.set_visible(False)
            self.title_widget.set_subtitle(f'{meta["width"]} × {meta["height"]} · {meta["frameRate"]:g} fps')
            self.update_history(self.path)
            self.controls()
            view.grab_focus()

    def controls(self):
        playing = self.view is not None
        for btn in (self.back, self.pause_btn, self.sound_btn, self.full_btn):
            btn.set_visible(playing)
        for action in ("restart", "pause", "mute", "fullscreen"):
            self.lookup_action(action).set_enabled(self.ready)
        self.lookup_action("library").set_enabled(playing)
        self.pause_btn.set_icon_name("media-playback-start-symbolic" if self.paused else "media-playback-pause-symbolic")
        self.pause_btn.set_tooltip_text(_("Resume") if self.paused else _("Pause"))
        self.sound_btn.set_icon_name("audio-volume-muted-symbolic" if self.muted else "audio-volume-high-symbolic")
        self.sound_btn.set_tooltip_text(_("Unmute") if self.muted else _("Mute"))
        self.open_btn.set_visible(playing or bool(self.rows))

    def pause(self):
        if not self.ready:
            return
        self.paused = not self.paused
        self.view.evaluate_javascript("stage.suspend()" if self.paused else "stage.resume()", -1, None, None, None)
        self.controls()
        self.view.grab_focus()

    def mute(self):
        self.muted = not self.muted
        self.view.set_is_muted(self.muted)
        self.controls()
        self.view.grab_focus()

    def restart(self):
        if self.path:
            self.play(self.path)

    def pressed(self, controller, key, keycode, state):
        if key == Gdk.KEY_Escape and self.is_fullscreen():
            self.unfullscreen()
            return True
        return False

    def toggle_fullscreen(self):
        if self.is_fullscreen():
            self.unfullscreen()
        elif self.ready:
            self.fullscreen()

    def fullscreen_motion(self, controller, x, y):
        if self.is_fullscreen():
            if y < 8:
                self.toolbar.set_reveal_top_bars(True)
            elif y > self.header.get_height() + 16:
                self.toolbar.set_reveal_top_bars(False)

    def fullscreen_changed(self, *args):
        full = self.is_fullscreen()
        self.full_btn.set_icon_name("view-restore-symbolic" if full else "view-fullscreen-symbolic")
        self.toolbar.set_extend_content_to_top_edge(full)
        self.toolbar.set_reveal_top_bars(not full)
        if full:
            self.overlay.add_toast(Adw.Toast(title=_("Press Esc to leave fullscreen"), timeout=2))
        if self.view:
            self.view.grab_focus()

    def closing(self, window):
        self.unload()
        manager = self.surface.get_user_content_manager()
        manager.disconnect(self.surface.message_handler)
        manager.unregister_script_message_handler("stage", None)
        return False

    def about(self):
        Adw.AboutDialog(application_name="Flash Player", application_icon=APP_ID, version="1.0",
                        comments=_("Local SWF playback with Ruffle 0.8.0."),
                        website="https://ruffle.rs/").present(self)


class PlayerApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.history = History()
        self.runtime = Playback()
        Gtk.Window.set_default_icon_name(APP_ID)
        for action, shortcuts in {
            "open": ["<Control>o"], "pause": ["<Control>p"], "restart": ["<Control>r"],
            "fullscreen": ["F11"], "library": ["<Alt>Left"], "close": ["<Control>w"],
        }.items():
            self.set_accels_for_action("win." + action, shortcuts)

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()

    def do_open(self, files, count, hint):
        for index, file in enumerate(files):
            win = self.get_active_window() if index == 0 else None
            win = win or Window(self)
            win.present()
            win.open_file(file)


if __name__ == "__main__":
    GLib.set_application_name("Flash Player")
    sys.exit(PlayerApp().run(sys.argv))
