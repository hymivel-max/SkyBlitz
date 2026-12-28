"""Accessibility (AX) helpers: read the element under a point, press it.

Reading needs the Accessibility permission. All calls fail soft (return None)
so the agent keeps working from pixels when AX is unavailable.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass
class AXElement:
    role: str = ""
    title: str = ""
    description: str = ""
    value: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    ref: object = None

    def label(self) -> str:
        name = self.title or self.description or self.value
        name = (name or "").replace("\n", " ")[:60]
        return f"{self.role.removeprefix('AX') or 'element'} {name!r}".strip()


if sys.platform == "darwin":

    def _attr(AS, elem, name):
        try:
            err, val = AS.AXUIElementCopyAttributeValue(elem, name, None)
        except Exception:
            return None
        return val if err == 0 else None

    def _describe(AS, elem) -> AXElement:
        out = AXElement(ref=elem)
        for field, attr in (
            ("role", "AXRole"),
            ("title", "AXTitle"),
            ("description", "AXDescription"),
            ("value", "AXValue"),
        ):
            v = _attr(AS, elem, attr)
            if isinstance(v, (str, int, float)):
                setattr(out, field, str(v))
        pos = _attr(AS, elem, "AXPosition")
        size = _attr(AS, elem, "AXSize")
        try:
            if pos is not None:
                ok, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
                if ok:
                    out.x, out.y = float(p.x), float(p.y)
            if size is not None:
                ok, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
                if ok:
                    out.w, out.h = float(s.width), float(s.height)
        except Exception:
            pass
        return out

    def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
        """The element at a global point plus up to `depth` ancestors."""
        try:
            import ApplicationServices as AS
        except Exception:
            return []
        try:
            system = AS.AXUIElementCreateSystemWide()
            err, elem = AS.AXUIElementCopyElementAtPosition(system, gx, gy, None)
        except Exception:
            return []
        if err != 0 or elem is None:
            return []
        chain = [_describe(AS, elem)]
        cur = elem
        for _ in range(depth):
            cur = _attr(AS, cur, "AXParent")
            if cur is None:
                break
            d = _describe(AS, cur)
            if d.role in {"AXApplication"}:
                break
            chain.append(d)
        return chain

    def press(element: AXElement) -> bool:
        """AXPress the element (live mode only). True on success."""
        try:
            import ApplicationServices as AS

            return AS.AXUIElementPerformAction(element.ref, "AXPress") == 0
        except Exception:
            return False

    def is_trusted() -> bool:
        try:
            import ApplicationServices as AS

            return bool(AS.AXIsProcessTrusted())
        except Exception:
            return False

elif sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _GA_ROOT = 2
    _GWL_STYLE = -16
    _BM_CLICK = 0x00F5

    _BS_TYPEMASK = 0x0F
    _BS_CHECKBOX_TYPES = {0x02, 0x03, 0x05, 0x06}
    _BS_RADIO_TYPES = {0x04, 0x09}

    _UIA_INVOKE_PATTERN_ID = 10000
    _UIA_VALUE_PATTERN_ID = 10002

    _UIA_CONTROL_ROLES: dict[int, str] = {
        50000: "button",
        50001: "calendar",
        50002: "checkbox",
        50003: "combo",
        50004: "field",
        50005: "link",
        50006: "image",
        50007: "listitem",
        50008: "list",
        50009: "menu",
        50010: "menubar",
        50011: "menuitem",
        50012: "progressbar",
        50013: "radio",
        50014: "scrollbar",
        50015: "slider",
        50016: "spinner",
        50017: "statusbar",
        50018: "tab",
        50019: "tabitem",
        50020: "text",
        50021: "toolbar",
        50022: "tooltip",
        50023: "tree",
        50024: "treeitem",
        50025: "custom",
        50026: "group",
        50027: "thumb",
        50028: "datagrid",
        50029: "dataitem",
        50030: "document",
        50031: "splitbutton",
        50032: "window",
        50033: "pane",
        50034: "header",
        50035: "headeritem",
        50036: "table",
        50037: "titlebar",
        50038: "separator",
    }

    _WIN32_CLASS_ROLES: dict[str, str] = {
        "button": "button",
        "edit": "field",
        "richedit": "field",
        "richedit20w": "field",
        "richedit20a": "field",
        "richedit50w": "field",
        "textbox": "field",
        "syslink": "link",
        "hyperlink": "link",
        "static": "text",
        "combobox": "combo",
        "comboboxex32": "combo",
        "listbox": "list",
        "syslistview32": "list",
        "systreeview32": "tree",
        "systabcontrol32": "tab",
        "toolbarwindow32": "toolbar",
        "msctls_trackbar32": "slider",
        "msctls_statusbar32": "statusbar",
        "msctls_progress32": "progressbar",
        "scrollbar": "scrollbar",
        "tooltips_class32": "tooltip",
        "sysheader32": "header",
        "#32768": "menu",
        "#32770": "window",
        "applicationframewindow": "window",
        "cabinetwclass": "window",
        "notepad": "window",
        "chrome_widgetwin_0": "window",
        "chrome_widgetwin_1": "window",
        "mozillawindowclass": "window",
        "consolewindowclass": "window",
        "cascadia_hosting_window_class": "window",
    }

    _USER32 = None
    _UIA_AVAILABLE: bool | None = None

    def _get_user32():
        global _USER32
        if _USER32 is not None:
            return _USER32
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetParent.argtypes = [wintypes.HWND]
        u.GetParent.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = wintypes.LONG
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.SendMessageW.restype = ctypes.c_ssize_t
        _USER32 = u
        return u

    def _uia_available() -> bool:
        global _UIA_AVAILABLE
        if _UIA_AVAILABLE is not None:
            return _UIA_AVAILABLE
        try:
            import comtypes  # noqa: F401
            import comtypes.client  # noqa: F401

            _UIA_AVAILABLE = True
        except Exception:
            _UIA_AVAILABLE = False
        return _UIA_AVAILABLE

    def _win32_window_text(user32, hwnd: int) -> str:
        try:
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            copied = user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value[:copied] if copied > 0 else ""
        except Exception:
            return ""

    def _win32_class_name(user32, hwnd: int) -> str:
        try:
            buf = ctypes.create_unicode_buffer(256)
            copied = user32.GetClassNameW(hwnd, buf, 256)
            return buf.value[:copied] if copied > 0 else ""
        except Exception:
            return ""

    def _win32_role(user32, hwnd: int, cls: str, is_root: bool) -> str:
        low = cls.casefold()
        if low == "button":
            try:
                style = user32.GetWindowLongW(hwnd, _GWL_STYLE) & _BS_TYPEMASK
                if style in _BS_CHECKBOX_TYPES:
                    return "checkbox"
                if style in _BS_RADIO_TYPES:
                    return "radio"
            except Exception:
                pass
            return "button"
        if low in _WIN32_CLASS_ROLES:
            return _WIN32_CLASS_ROLES[low]
        if "richedit" in low or "edit" in low:
            return "field"
        if "link" in low:
            return "link"
        if "button" in low:
            return "button"
        if is_root:
            return "window"
        return cls or "element"

    def _describe_hwnd(user32, hwnd: int, is_root: bool = False) -> AXElement:
        cls = _win32_class_name(user32, hwnd)
        title = _win32_window_text(user32, hwnd)
        x = y = w = h = 0.0
        try:
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                x = float(rect.left)
                y = float(rect.top)
                w = float(max(0, rect.right - rect.left))
                h = float(max(0, rect.bottom - rect.top))
        except Exception:
            pass
        return AXElement(
            role=_win32_role(user32, hwnd, cls, is_root=is_root),
            title=title,
            description=cls,
            x=x,
            y=y,
            w=w,
            h=h,
            ref=int(hwnd),
        )

    def _uia_chain(gx: float, gy: float, depth: int) -> list[AXElement]:
        try:
            import comtypes
            import comtypes.client

            try:
                comtypes.CoInitialize()
            except Exception:
                pass

            mod = comtypes.client.GetModule("UIAutomationCore.dll")
            uia = comtypes.client.CreateObject(
                mod.CUIAutomation,
                interface=mod.IUIAutomation,
            )
            pt = wintypes.POINT(int(round(gx)), int(round(gy)))
            elem = uia.ElementFromPoint(pt)
            if not elem:
                return []

            def describe(el) -> AXElement:
                role = ""
                title = ""
                desc = ""
                val = ""
                x = y = w = h = 0.0
                try:
                    ctype = int(el.CurrentControlType)
                    role = _UIA_CONTROL_ROLES.get(ctype, "element")
                except Exception:
                    role = "element"
                try:
                    title = str(el.CurrentName or "")
                except Exception:
                    pass
                try:
                    desc = str(el.CurrentHelpText or "")
                except Exception:
                    pass
                try:
                    pat = el.GetCurrentPattern(_UIA_VALUE_PATTERN_ID)
                    if pat:
                        vpat = pat.QueryInterface(mod.IUIAutomationValuePattern)
                        val = str(vpat.CurrentValue or "")
                except Exception:
                    pass
                try:
                    r = el.CurrentBoundingRectangle
                    x = float(r.left)
                    y = float(r.top)
                    w = float(max(0, r.right - r.left))
                    h = float(max(0, r.bottom - r.top))
                except Exception:
                    pass
                return AXElement(
                    role=role,
                    title=title,
                    description=desc,
                    value=val,
                    x=x,
                    y=y,
                    w=w,
                    h=h,
                    ref=el,
                )

            chain = [describe(elem)]
            walker = uia.ControlViewWalker
            cur = elem
            for _ in range(max(0, depth)):
                parent = walker.GetParentElement(cur)
                if not parent:
                    break
                try:
                    if int(parent.CurrentControlType) == 50033 and not parent.CurrentName:
                        cur = parent
                        continue
                except Exception:
                    pass
                d = describe(parent)
                chain.append(d)
                if d.role == "window":
                    break
                cur = parent
            return chain
        except Exception:
            return []

    def _win32_chain(gx: float, gy: float, depth: int) -> list[AXElement]:
        try:
            user32 = _get_user32()
            pt = wintypes.POINT(int(round(gx)), int(round(gy)))
            hwnd = user32.WindowFromPoint(pt)
            if not hwnd:
                return []
            hwnd = int(hwnd)
            root = user32.GetAncestor(hwnd, _GA_ROOT)
            root_id = int(root) if root else 0
            chain = [_describe_hwnd(user32, hwnd, is_root=(hwnd == root_id))]
            seen = {hwnd}
            cur = hwnd
            for _ in range(max(0, depth)):
                parent = user32.GetParent(cur)
                parent_id = int(parent) if parent else 0
                if not parent_id or parent_id in seen:
                    if root_id and root_id not in seen:
                        chain.append(_describe_hwnd(user32, root_id, is_root=True))
                        seen.add(root_id)
                    break
                seen.add(parent_id)
                chain.append(_describe_hwnd(user32, parent_id, is_root=(parent_id == root_id)))
                cur = parent_id
            return chain
        except Exception:
            return []

    def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
        """The element at a global point plus up to `depth` ancestors."""
        if _uia_available():
            chain = _uia_chain(gx, gy, depth)
            if chain:
                return chain
        return _win32_chain(gx, gy, depth)

    def press(element: AXElement) -> bool:
        """Invoke a UIA element or safely send BM_CLICK to a Win32 button."""
        ref = getattr(element, "ref", None)
        if ref is None:
            return False
        if isinstance(ref, int):
            try:
                user32 = _get_user32()
                if not user32.IsWindow(ref):
                    return False
                cls = _win32_class_name(user32, ref).casefold()
                if cls == "button":
                    user32.SendMessageW(ref, _BM_CLICK, 0, 0)
                    return True
                return False
            except Exception:
                return False
        try:
            import comtypes.client

            mod = comtypes.client.GetModule("UIAutomationCore.dll")
            pat = ref.GetCurrentPattern(_UIA_INVOKE_PATTERN_ID)
            if not pat:
                return False
            invoke = pat.QueryInterface(mod.IUIAutomationInvokePattern)
            invoke.Invoke()
            return True
        except Exception:
            return False

    def is_trusted() -> bool:
        """Windows does not require an OS accessibility permission prompt."""
        _ = _uia_available()
        return True

else:

    def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
        return []

    def press(element: AXElement) -> bool:
        return False

    def is_trusted() -> bool:
        return False
