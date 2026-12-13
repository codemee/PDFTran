import sys
import threading

import pytest

from pdftran import desktop, winctl

R = (100, 200, 1000, 700)  # x, y, w, h
MIN = (900, 600)
MONITOR = (0, 0, 1920, 1080)
WORK = (0, 0, 1920, 1040)  # a 40 px taskbar at the bottom


@pytest.mark.parametrize("edge,dx,dy,expected", [
    ("e", 50, 999, (100, 200, 1050, 700)),     # right edge: width only
    ("s", 999, 40, (100, 200, 1000, 740)),     # bottom edge: height only
    ("se", 30, 20, (100, 200, 1030, 720)),
    ("w", -40, 0, (60, 200, 1040, 700)),       # left edge pulled out: x follows, the right edge stays
    ("n", 0, -30, (100, 170, 1000, 730)),      # top edge pulled out: y follows, the bottom edge stays
    ("nw", -10, -20, (90, 180, 1010, 720)),
    ("ne", 10, -20, (100, 180, 1010, 720)),
    ("sw", -10, 20, (90, 200, 1010, 720)),
])
def test_resized_rect_edges(edge, dx, dy, expected):
    assert winctl.resized_rect(R, edge, dx, dy, *MIN) == expected


def test_resized_rect_respects_minimum_and_keeps_opposite_edge_fixed():
    assert winctl.resized_rect(R, "e", -500, 0, *MIN)[2] == 900
    x, y, w, h = winctl.resized_rect(R, "w", 500, 0, *MIN)
    assert w == 900 and x + w == R[0] + R[2]
    x, y, w, h = winctl.resized_rect(R, "n", 0, 500, *MIN)
    assert h == 600 and y + h == R[1] + R[3]


def test_resized_rect_rejects_bad_input():
    with pytest.raises(ValueError):
        winctl.resized_rect(R, "x", 1, 1, *MIN)
    assert winctl.resized_rect(R, "e", 10**9, 0, *MIN)[2] == 1000 + winctl.MAX_DELTA


def test_client_rect_is_the_whole_window_so_no_frame_is_drawn():
    assert winctl.client_rect_for_zoomed((100, 100, 900, 700), MONITOR, WORK, zoomed=False) == (100, 100, 900, 700)


def test_client_rect_of_a_system_maximized_window_is_clamped_to_the_work_area():
    for overhang in (7, 8, 14, 16):
        proposed = (-overhang, -overhang, 1920 + overhang, 1040 + overhang)
        assert winctl.client_rect_for_zoomed(proposed, MONITOR, WORK, zoomed=True) == WORK


def test_client_rect_of_fullscreen_is_left_alone():
    assert winctl.client_rect_for_zoomed(MONITOR, MONITOR, WORK, zoomed=True) == MONITOR


def test_native_frame_keeps_system_left_right_bottom_and_reclaims_only_the_titlebar():
    """Snap Layouts needs the native frame: left / right / bottom from the system, the top taken back for the page."""
    proposed = (100, 100, 900, 700)
    default = (108, 131, 892, 692)  # the system's client area: 8 off left/right/bottom, the title bar off the top
    assert winctl.client_rect_with_native_frame(proposed, default, MONITOR, WORK, zoomed=False) == (108, 100, 892, 692)


def test_native_frame_leaves_maximized_and_fullscreen_to_the_whole_window_rules():
    overhang = (-8, -8, 1928, 1048)
    assert winctl.client_rect_with_native_frame(overhang, (0, 0, 1, 1), MONITOR, WORK, zoomed=True) == WORK
    assert winctl.client_rect_with_native_frame(MONITOR, (0, 0, 1, 1), MONITOR, WORK, zoomed=False) == MONITOR


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_winctl_does_not_change_the_shared_user32_function_signatures():
    """ctypes.windll.user32 is shared by the whole process. Setting argtypes on it breaks pywebview's own SetWindowPos
    (it passes None for cx/cy when moving), so "the window can't be dragged after a resize". winctl must use its own WinDLL."""
    import ctypes

    winctl._user32()
    shared = ctypes.windll.user32
    assert shared.SetWindowPos.argtypes is None
    assert shared.GetWindowRect.argtypes is None


# ---- the JS bridge, with a fake window ----
class FakeWindow:
    def __init__(self):
        self.calls = []

    def minimize(self):
        self.calls.append("minimize")

    def destroy(self):
        self.calls.append("destroy")

    def restore(self):
        self.calls.append("restore")


@pytest.fixture
def api():
    a = desktop._DesktopApi(custom_chrome=True)
    a._window = FakeWindow()
    return a


def test_js_api_does_not_expose_internal_state():
    """pywebview scans the public attributes of js_api: internal state must start with an underscore."""
    public = [n for n in vars(desktop._DesktopApi(True)) if not n.startswith("_")]
    assert public == []


def test_native_titlebar_mode_does_not_touch_the_window():
    a = desktop._DesktopApi(custom_chrome=False)
    a._window = FakeWindow()
    a.window_minimize()
    assert a._window.calls == []
    assert a.window_state() == {"custom": False, "maximized": False}


def test_minimize_and_close_delegate_to_the_window(api):
    api.window_minimize()
    api.window_close()
    assert api._window.calls == ["minimize", "destroy"]
    assert api._close_confirmed is True


def test_resize_flow_ignores_stale_calls_and_bad_edges(api, monkeypatch):
    rects = []
    monkeypatch.setattr(api, "_hwnd", lambda: 1)
    monkeypatch.setattr(api, "_sync_maximized", lambda: None)
    monkeypatch.setattr(winctl, "get_rect", lambda h: (100, 100, 1000, 700))
    monkeypatch.setattr(winctl, "set_rect", lambda h, *r: rects.append(r))
    api.resize_begin("bogus")
    api.resize_to("e", 10, 0, 1)
    assert rects == []                                    # a bad edge never starts a resize
    api.resize_begin("e", 1.0)
    api.resize_to("e", 50, 0, 2)
    api.resize_to("e", 10, 0, 1)                          # arrived late (older sequence number): dropped
    assert rects == [(100, 100, 1050, 700)]
    api.resize_end()
    api.resize_to("e", 99, 0, 9)                          # after end: nothing
    assert len(rects) == 1


def test_resize_minimum_scales_with_dpi(api, monkeypatch):
    rects = []
    monkeypatch.setattr(api, "_hwnd", lambda: 1)
    monkeypatch.setattr(api, "_sync_maximized", lambda: None)
    monkeypatch.setattr(winctl, "get_rect", lambda h: (0, 0, 2000, 1500))
    monkeypatch.setattr(winctl, "set_rect", lambda h, *r: rects.append(r))
    api.resize_begin("se", 2.0)
    api.resize_to("se", -5000, -5000, 1)
    assert rects[-1][2:] == (desktop.MIN_WINDOW_SIZE[0] * 2, desktop.MIN_WINDOW_SIZE[1] * 2)  # MIN_WINDOW_SIZE x 2.0


def test_maximize_uses_the_system_maximize_and_restore_goes_back(api, monkeypatch):
    state = {"zoomed": False}
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "is_zoomed", lambda h: state["zoomed"])
    monkeypatch.setattr(winctl, "maximize", lambda h: state.update(zoomed=True))
    monkeypatch.setattr(winctl, "restore", lambda h: state.update(zoomed=False))
    assert api.window_toggle_maximize()["maximized"] is True
    assert api.window_toggle_maximize()["maximized"] is False


def test_no_resize_or_drag_events_while_maximized(api, monkeypatch):
    sent = []
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "is_zoomed", lambda h: True)
    monkeypatch.setattr(winctl, "notify_move_size", lambda h, start: sent.append(start))
    api.resize_begin("e", 1.0)
    assert api._resize is None
    api._maximized = True
    api.window_move_begin()
    assert sent == []


def test_drag_broadcasts_move_size_events_once_so_window_managers_can_snap(api, monkeypatch):
    sent = []
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "notify_move_size", lambda h, start: sent.append(start))
    api.window_move_begin()
    api.window_move_begin()                               # a second begin must not double-broadcast
    api.window_move_end()
    api.window_move_end()
    assert sent == [True, False]


def test_max_button_report_is_validated_and_converted_to_physical_pixels(api, monkeypatch):
    placed = []
    monkeypatch.setattr(winctl, "snap_layouts_supported", lambda: True)
    monkeypatch.setattr(api, "_place_max_overlay", lambda: placed.append(api._max_rect) or True)
    assert api.set_max_button(1000, 0, 46.5, 40, 1.5) is True
    assert placed[-1] == (1500, 0, 70, 60)                # CSS px x scale = physical px in the client area
    api.set_max_button(0, 0, 0, 0, 1)                     # button not on screen: hide the overlay
    assert placed[-1] is None
    assert api.set_max_button("x", 0, 1, 1, 1) is False   # absurd values are ignored
    assert api.set_max_button(0, 0, 9999, 40, 1) is False
    assert api.set_max_button(0, 0, 46, 40, 0) is False


def test_overlay_not_used_without_snap_layouts(api, monkeypatch):
    monkeypatch.setattr(winctl, "snap_layouts_supported", lambda: False)
    assert api.set_max_button(0, 0, 46, 40, 1) is False   # Windows 10: no flyout, no overlay needed


# ---- closing with unsaved edits ----
def _win(monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "win32")


def test_closing_without_unsaved_changes_just_closes(monkeypatch):
    _win(monkeypatch)
    a = desktop._DesktopApi(True)
    a._window = FakeWindow()
    assert a._on_closing() is None


def test_closing_with_unsaved_changes_cancels_and_asks_the_page_once(monkeypatch):
    _win(monkeypatch)
    a = desktop._DesktopApi(True)
    a._window = FakeWindow()
    asked = threading.Event()
    monkeypatch.setattr(a, "_ask_close", lambda: asked.set())
    a.set_unsaved("unsaved!")
    assert a._on_closing() is False                       # cancelled: the page asks instead
    assert asked.wait(2)
    a._asking = True
    assert a._on_closing() is False                       # a question is pending: no second thread


def test_window_close_button_already_confirmed_so_the_closing_event_does_not_ask_again(monkeypatch):
    _win(monkeypatch)
    a = desktop._DesktopApi(True)
    a._window = FakeWindow()
    a.set_unsaved("unsaved!")
    a.window_close()
    assert a._on_closing() is None


def test_page_that_cannot_ask_falls_back_to_the_system_dialog_and_never_blocks_closing(monkeypatch):
    _win(monkeypatch)
    a = desktop._DesktopApi(True)

    class Win(FakeWindow):
        def evaluate_js(self, js):
            raise RuntimeError("page is gone")

        def create_confirmation_dialog(self, title, text):
            raise RuntimeError("no dialog either")

    a._window = Win()
    monkeypatch.setattr(a, "_hwnd", lambda: None)
    a.set_unsaved("x")
    a._ask_close()
    assert "destroy" in a._window.calls                   # even when everything fails the window can be closed


def test_other_platforms_are_not_intercepted(monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    a = desktop._DesktopApi(True)
    a._window = FakeWindow()
    a.set_unsaved("x")
    assert a._on_closing() is None


def test_set_unsaved_limits_message_length():
    a = desktop._DesktopApi(True)
    a.set_unsaved("y" * 1000)
    assert len(a._unsaved) == 300

def test_free_port_skips_the_ports_the_window_refuses_to_open(monkeypatch):
    ports = iter([2049, 6000, 6667, 50123])  # the system may hand out a port Chromium blocks (ERR_UNSAFE_PORT)

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def bind(self, addr):
            pass

        def getsockname(self):
            return ("127.0.0.1", next(ports))

    monkeypatch.setattr(desktop.socket, "socket", lambda *a, **k: FakeSocket())
    assert desktop._free_port() == 50123
