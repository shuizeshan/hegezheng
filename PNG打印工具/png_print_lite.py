# -*- coding: utf-8 -*-
"""
承诺达标合格证 · PNG 打印工具（轻量版）v1.00
纯 win32 原生界面，无第三方 GUI 库，便于打包成小体积 exe 内嵌网页。
"""
import os
import sys
import json
import time
import struct
import ctypes
from ctypes import wintypes

import win32print
import win32con
import win32gui
import win32api
from PIL import Image, ImageOps, ImageWin

APP_VER = "1.40"
TITLE = "合格证 PNG 打印工具 v" + APP_VER
PROTO_SCHEME = "hegezheng"   # 网页「打印」按钮通过 hegezheng://print 调起本工具

# ZD888 等 ZPL 标签机分辨率（点/英寸）
ZPL_DPI = 203
# 打印头宽度（203dpi 4 英寸机 = 832 点 / 104mm），排版画布用全宽，给左右偏移留余量
HEAD_DOTS = 832

# 本机配置（记住调好的位置偏移）
CFG_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                       "HegezhengPrintTool")
CFG_FILE = os.path.join(CFG_DIR, "settings.json")


def load_settings():
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_settings(d):
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def size_key(w_mm, h_mm):
    """按尺寸分组的键，如 60.0x40.0（宽高各保留 1 位小数，60 与 60.0 视为同一尺寸）。"""
    return "%.1fx%.1f" % (float(w_mm), float(h_mm))


def norm_settings(d):
    """统一成本机按尺寸记忆的结构：{"version":2,"sizes":{"60.0x40.0":{"dx":..,"dy":..}}}。
    旧版（v1.20 及之前）只有全局 dx/dy：非零时保留为 legacy，首次确定尺寸时自动沿用它。"""
    d = d if isinstance(d, dict) else {}
    if not isinstance(d.get("sizes"), dict):
        sizes = {}
        legacy = None
        try:
            lx = float(d.get("dx", 0) or 0)
            ly = float(d.get("dy", 0) or 0)
            if abs(lx) > 1e-9 or abs(ly) > 1e-9:
                legacy = {"dx": lx, "dy": ly}
        except Exception:
            pass
        d = {"version": 2, "sizes": sizes}
        if legacy:
            d["legacy"] = legacy
    return d

# ---- ctypes 直调 Windows 原生文件对话框（标准库，不增加打包体积）----
class _OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", ctypes.POINTER(wintypes.WCHAR)),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", wintypes.LPVOID),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", wintypes.LPVOID),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


def register_protocol(exe_path=None):
    """把 hegezheng:// 协议注册到当前用户（HKCU，无需管理员），指向本工具 exe。
    网页点『打印』时浏览器调起该协议，Windows 再把命令行交给本程序。
    每次启动都刷新一遍，exe 被移动/换路径后也能自动纠正。"""
    try:
        import winreg
        exe = exe_path or sys.executable
        # 源码方式运行（python xxx.py）时 sys.executable 是 python.exe，注册它没有意义
        if exe_path is None and not getattr(sys, "frozen", False):
            return False, "源码运行，跳过协议注册"
        cmd = '"%s" "%%1"' % exe
        base = r"Software\Classes\%s" % PROTO_SCHEME
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:" + PROTO_SCHEME + " Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        return True, exe
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def downloads_dir():
    """返回当前用户『下载』文件夹真实路径（兼容 OneDrive 重定向与中文系统名）。"""
    try:
        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]
        g = GUID()  # FOLDERID_Downloads {374DE290-123F-4565-9164-39C4925E467B}
        g.Data1, g.Data2, g.Data3 = 0x374DE290, 0x123F, 0x4565
        g.Data4 = (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B)
        p = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None,
                                                        ctypes.byref(p))
        if hr == 0 and p.value:
            val = p.value
            try:
                ctypes.windll.ole32.CoTaskMemFree(p)
            except Exception:
                pass
            return val
    except Exception:
        pass
    return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"),
                        "Downloads")


def latest_label_png(folder=None):
    """在『下载』文件夹里找最近保存的合格证标签 PNG。
    先按网页导出文件名前缀匹配；没有再退回最近 5 分钟修改过的 PNG（应对被改名的情况）。"""
    folder = folder or downloads_dir()
    try:
        hits = []
        for fn in os.listdir(folder):
            if not fn.lower().endswith(".png"):
                continue
            p = os.path.join(folder, fn)
            if not os.path.isfile(p):
                continue
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            hits.append((mt, fn.lower().startswith("承诺达标合格证_"), p))
        if not hits:
            return None
        named = [x for x in hits if x[1]]
        pool = named if named else [x for x in hits
                                    if (time.time() - x[0]) <= 300]
        pool.sort(reverse=True)
        return pool[0][2] if pool else None
    except Exception:
        return None


def choose_png(owner_hwnd=0):
    """弹出 Windows 原生「打开」对话框，返回选中的 PNG 路径；取消返回 None。"""
    OFN_FILEMUSTEXIST = 0x00001000
    OFN_PATHMUSTEXIST = 0x00000800
    OFN_EXPLORER = 0x00080000
    buf = ctypes.create_unicode_buffer(4096)
    ofn = _OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(_OPENFILENAMEW)
    ofn.hwndOwner = owner_hwnd
    ofn.lpstrFilter = "PNG 图片\0*.png;*.PNG\0所有文件\0*.*\0\0"
    ofn.lpstrFile = buf
    ofn.nMaxFile = 4096
    ofn.lpstrTitle = "选择 PNG 图片"
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_EXPLORER
    ok = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    if not ok:
        return None
    return buf.value or None


def max_dx_mm(w_mm):
    """当前标签宽度下，左右偏移不丢内容的最大绝对值（mm）。"""
    dw = int(round(w_mm / 25.4 * ZPL_DPI))
    return max(0.0, ((HEAD_DOTS - dw) // 2) / ZPL_DPI * 25.4)


def png_to_zpl(path, w_mm, h_mm, copies=1, rotate=False, darkness=None,
               dx_mm=0.0, dy_mm=0.0):
    """把 PNG 转成 ZPL 位图指令（^GFA + ASCII 十六进制），按设计尺寸出纸。
    画布按打印头全宽（104mm）居中排版，左右偏移在余量内平移图像不裁切；
    上下偏移在标签内平移，超出标签上下边的部分会被裁掉（走纸方向无余量）。
    返回 (zpl_bytes, info)。"""
    dw = int(round(w_mm / 25.4 * ZPL_DPI))
    dh = int(round(h_mm / 25.4 * ZPL_DPI))
    if dw <= 0 or dh <= 0:
        raise ValueError("尺寸无效")
    if dw > HEAD_DOTS:
        raise ValueError("标签宽 %.1fmm 超出打印头宽度（104mm）" % w_mm)
    with Image.open(path) as im:
        im = im.convert("L")
        if rotate:
            im = im.rotate(90, expand=True)
        im = im.resize((dw, dh), Image.Resampling.LANCZOS)
        ox = int(round(dx_mm / 25.4 * ZPL_DPI))
        oy = int(round(dy_mm / 25.4 * ZPL_DPI))
        canvas = Image.new("L", (HEAD_DOTS, dh), 255)
        base_x = (HEAD_DOTS - dw) // 2
        canvas.paste(im, (base_x + ox, oy))
        pix = canvas.tobytes()  # 0=黑 255=白
    cw = HEAD_DOTS
    bpr = (cw + 7) // 8
    data = bytearray(bpr * dh)
    for y in range(dh):
        base = y * bpr
        row = pix[y * cw:(y + 1) * cw]
        for x in range(cw):
            if row[x] < 128:  # 黑点
                data[base + (x >> 3)] |= (0x80 >> (x & 7))
    total = len(data)
    hexdata = data.hex().upper()
    parts = ["^XA", "^LH0,0"]
    if darkness is not None:
        parts.append("^MD%d" % int(darkness))
    parts.append("^PW%d" % cw)
    parts.append("^LL%d" % dh)
    parts.append("^FO0,0")
    parts.append("^GFA,%d,%d,%d,%s" % (total, total, bpr, hexdata))
    parts.append("^PQ%d" % max(1, int(copies)))
    parts.append("^XZ")
    zpl = ("\n".join(parts) + "\n").encode("ascii")
    return zpl, dict(dw=cw, dh=dh, bpr=bpr, total=total, base_x=base_x, ox=ox, oy=oy)


# 控件 ID
ID_PATH = 1001
ID_PICK = 1002
ID_W = 1003
ID_H = 1004
ID_COPIES = 1005
ID_PRINTER = 1006
ID_ROTATE = 1007
ID_PRINT = 1008
ID_EXIT = 1009
ID_INFO = 1010
ID_LBL1 = 1011
ID_DX = 1012
ID_DY = 1013
ID_DXL = 1014
ID_DXR = 1015
ID_DYU = 1016
ID_DYD = 1017
ID_MEMO = 1030

# 编辑框失焦通知（父窗口 WM_COMMAND 的 HIWORD）
EN_KILLFOCUS = 0x0200


def dpi_of_png(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None, None
        pos = 8
        while pos + 8 <= len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            typ = data[pos + 4:pos + 8]
            if typ == b"pHYs":
                px, py, unit = struct.unpack(">IIB", data[pos + 8:pos + 17])
                if unit == 1:
                    return px * 0.0254, py * 0.0254
                return None, None
            if typ == b"IDAT":
                break
            pos += 12 + ln
    except Exception:
        pass
    return None, None


def size_mm_of_png(path):
    try:
        with Image.open(path) as im:
            wpx, hpx = im.size
        dx, dy = dpi_of_png(path)
        if not dx or not dy:
            return None, None, None, None
        return wpx / dx * 25.4, hpx / dy * 25.4, dx, dy
    except Exception:
        return None, None, None, None


def list_printers():
    try:
        names = [p[2] for p in win32print.EnumPrinters(
            win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
        return sorted(set(names))
    except Exception:
        return []


def print_png(path, w_mm, h_mm, copies, printer, rotate=False,
              dx_mm=0.0, dy_mm=0.0):
    """用 ZPL 原生指令直发 ZPL 标签机：RAW 作业 + WritePrinter 写 ZPL。
    尺寸/份数/原点都写进指令，不依赖驱动纸张设置，绕开坏掉的 GDI 路径。"""
    hprinter = None
    try:
        zpl, info = png_to_zpl(path, w_mm, h_mm, copies, rotate,
                               dx_mm=dx_mm, dy_mm=dy_mm)
        hprinter = win32print.OpenPrinter(printer)
        doc = "Hzbzg %dx%dmm" % (round(w_mm), round(h_mm))
        win32print.StartDocPrinter(hprinter, 1, (doc, None, "RAW"))
        try:
            written = win32print.WritePrinter(hprinter, zpl)
        finally:
            win32print.EndDocPrinter(hprinter)
        if written != len(zpl):
            return False, "写入不完整 %d/%d" % (written, len(zpl))
        return True, "%dx%d点 %d份" % (info["dw"], info["dh"], max(1, int(copies)))
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, str(e)[:200])
    finally:
        try:
            if hprinter:
                win32print.ClosePrinter(hprinter)
        except Exception:
            pass


def set_text(hwnd, s):
    win32gui.SendMessage(hwnd, win32con.WM_SETTEXT, 0, s)


def get_text(hwnd):
    return win32gui.GetWindowText(hwnd)


class App:
    def __init__(self):
        hInst = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.hInstance = hInst
        wc.lpszClassName = "CPCPngPrint"
        wc.lpfnWndProc = self.wnd_proc
        wc.hbrBackground = win32con.COLOR_WINDOW + 1
        wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
        try:
            win32gui.RegisterClass(wc)
        except win32gui.error:
            pass
        self.hwnd = win32gui.CreateWindowEx(
            0, "CPCPngPrint", TITLE,
            win32con.WS_OVERLAPPEDWINDOW & ~win32con.WS_THICKFRAME & ~win32con.WS_MAXIMIZEBOX,
            300, 200, 560, 480, 0, 0, hInst, None)
        self.controls = {}
        self.printers = list_printers()
        self.rotating = False
        self.settings = norm_settings(load_settings())
        self._build(hInst)
        # 按当前界面尺寸（80×60）载入该尺寸已存的偏移；没有记录则显示 0
        self._apply_saved(80.0, 60.0, use_legacy=False)
        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOW)
        win32gui.UpdateWindow(self.hwnd)
        # v1.40：网页点「打印」经协议调起时，自动载入下载文件夹里刚保存的标签 PNG
        self.auto_load_from_downloads()

    def auto_load_from_downloads(self):
        p = latest_label_png()
        if p:
            self.load_png(p, auto=True)
        else:
            set_text(self.controls[ID_INFO], "未找到下载文件夹里的标签 PNG，请点『选择』手动选图")

    def load_png(self, path, auto=False):
        """把指定 PNG 载入界面：填路径、读尺寸、套用该尺寸已存偏移。"""
        if not path or not os.path.isfile(path):
            return False
        set_text(self.controls[ID_PATH], path)
        w, h, dx, dy = size_mm_of_png(path)
        if w and h:
            set_text(self.controls[ID_W], "%.1f" % w)
            set_text(self.controls[ID_H], "%.1f" % h)
            tag = "已自动载入最新标签：" if auto else "已读取尺寸："
            set_text(self.controls[ID_INFO],
                     "%s%.1f × %.1f mm（DPI %.0f）" % (tag, w, h, dx))
            self._apply_saved(w, h, use_legacy=True)
        else:
            set_text(self.controls[ID_INFO],
                     "已载入 PNG，但未读到尺寸信息，请手动填宽高")
        return True

    def _ctl(self, cls, text, x, y, w, h, cid, style=0):
        hwnd = win32gui.CreateWindowEx(
            0, cls, text, win32con.WS_CHILD | win32con.WS_VISIBLE | style,
            x, y, w, h, self.hwnd, cid, win32api.GetModuleHandle(None), None)
        self.controls[cid] = hwnd
        return hwnd

    def _build(self, hInst):
        f = win32gui.GetStockObject(17)  # DEFAULT_GUI_FONT = 17
        self._ctl("Static", "合格证 PNG 打印工具", 20, 16, 400, 26, ID_LBL1)
        win32gui.SendMessage(self.controls[ID_LBL1], win32con.WM_SETFONT, f, 1)
        self._ctl("Static", "网页点打印会自动载入最新标签；也可手动选图 → 核对尺寸 → 打印", 20, 46, 520, 20, ID_INFO)
        self._ctl("Static", "PNG 图片：", 20, 84, 80, 20, 1020)
        self._ctl("Edit", "", 105, 82, 330, 22, ID_PATH, win32con.WS_BORDER)
        self._ctl("Button", "选择...", 445, 81, 80, 24, ID_PICK)
        self._ctl("Static", "尺寸（取自 PNG，可改）：", 20, 122, 200, 20, 1021)
        self._ctl("Static", "宽 mm", 105, 152, 60, 18, 1022)
        self._ctl("Edit", "80", 165, 150, 60, 22, ID_W, win32con.WS_BORDER)
        self._ctl("Static", "高 mm", 240, 152, 60, 18, 1023)
        self._ctl("Edit", "60", 300, 150, 60, 22, ID_H, win32con.WS_BORDER)
        self._ctl("Static", "份数", 380, 152, 50, 18, 1024)
        self._ctl("Edit", "1", 435, 150, 40, 22, ID_COPIES, win32con.WS_BORDER)
        self._ctl("Static", "打印机：", 20, 190, 80, 20, 1025)
        cb = self._ctl("ComboBox", "", 105, 188, 340, 22, ID_PRINTER,
                       win32con.CBS_DROPDOWNLIST | win32con.WS_VSCROLL)
        for p in self.printers:
            win32gui.SendMessage(cb, win32con.CB_ADDSTRING, 0, p)
        pref = [p for p in self.printers if "ZDesigner" in p or "ZD888" in p]
        if pref:
            win32gui.SendMessage(cb, win32con.CB_SETCURSEL, self.printers.index(pref[0]), 0)
        elif self.printers:
            win32gui.SendMessage(cb, win32con.CB_SETCURSEL, 0, 0)
        self._ctl("Button", "旋转90°", 20, 226, 90, 24, ID_ROTATE)
        self._ctl("Static", "左右 mm", 130, 230, 60, 18, 1027)
        self._ctl("Edit", "0.0", 192, 227, 52, 22, ID_DX, win32con.WS_BORDER)
        self._ctl("Static", "上下 mm", 252, 230, 60, 18, 1028)
        self._ctl("Edit", "0.0", 314, 227, 52, 22, ID_DY, win32con.WS_BORDER)
        self._ctl("Button", "左移 1mm", 20, 262, 90, 26, ID_DXL)
        self._ctl("Button", "右移 1mm", 118, 262, 90, 26, ID_DXR)
        self._ctl("Button", "上移 1mm", 216, 262, 90, 26, ID_DYU)
        self._ctl("Button", "下移 1mm", 314, 262, 90, 26, ID_DYD)
        self._ctl("Static", "左右 ±22mm 内移动不会丢内容；上下过大会裁边", 20, 296, 500, 18, 1029)
        self._ctl("Button", "打印", 20, 328, 120, 34, ID_PRINT)
        self._ctl("Button", "退出", 160, 328, 120, 34, ID_EXIT)
        self._ctl("Static", "每个尺寸的左右/上下偏移分别记住，下次同尺寸自动套用", 20, 370, 520, 18, ID_MEMO)
        self._ctl("Static", "v" + APP_VER + " · 各尺寸偏移保存在本机，不联网 · 已注册网页一键打印", 20, 406, 520, 20, 1026)
        for cid in [ID_LBL1, ID_INFO, 1020, 1021, 1022, 1023, 1024, 1025, 1026,
                    1027, 1028, 1029, ID_MEMO]:
            win32gui.SendMessage(self.controls[cid], win32con.WM_SETFONT, f, 1)

    def wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == win32con.WM_COMMAND:
            try:
                cid = win32gui.LOWORD(wparam)
                code = win32gui.HIWORD(wparam)
                if code == EN_KILLFOCUS and cid in (ID_W, ID_H):
                    # 手改宽高后，自动切换到该尺寸自己保存的偏移
                    w, h = self._read_wh()
                    if w and h:
                        self._apply_saved(w, h, use_legacy=False)
                    return 0
                if code == EN_KILLFOCUS and cid in (ID_DX, ID_DY):
                    # 直接改完偏移离开输入框就记住，不必等打印
                    self._save_offsets_from_ui()
                    return 0
                if cid == ID_PICK:
                    self.on_pick()
                elif cid == ID_PRINT:
                    self.on_print()
                elif cid == ID_EXIT:
                    win32gui.PostQuitMessage(0)
                elif cid == ID_ROTATE:
                    self.rotating = not getattr(self, "rotating", False)
                    set_text(self.controls[ID_ROTATE],
                             "旋转90°：开" if self.rotating else "旋转90°")
                elif cid in (ID_DXL, ID_DXR, ID_DYU, ID_DYD):
                    self.on_nudge(cid)
            except Exception as e:
                try:
                    win32gui.MessageBox(hwnd, "操作失败：%s: %s" % (type(e).__name__, e),
                                        "错误", win32con.MB_ICONERROR)
                except Exception:
                    pass
            return 0
        if msg == win32con.WM_DESTROY:
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def on_pick(self):
        try:
            path = choose_png(self.hwnd)
        except Exception as e:
            win32gui.MessageBox(self.hwnd, "打开文件对话框失败：%s" % e,
                                "错误", win32con.MB_ICONERROR)
            return
        if not path:
            return
        self.load_png(path)

    def _read_wh(self):
        try:
            w = float((get_text(self.controls[ID_W]) or "").strip())
            h = float((get_text(self.controls[ID_H]) or "").strip())
            if 0 < w <= 500 and 0 < h <= 500:
                return w, h
        except Exception:
            pass
        return None, None

    def _show_memo(self, key, dx=None, dy=None, migrated=False):
        label = key.replace("x", " × ")
        if dx is None:
            s = "尺寸 %s mm 还没保存偏移；调好后会自动记住（仅本机）" % label
        elif migrated:
            s = "已沿用旧版偏移并记到 %s mm：左右 %+.1f / 上下 %+.1f mm" % (label, dx, dy)
        else:
            s = "已记住 %s mm 的偏移：左右 %+.1f / 上下 %+.1f mm（本机保存）" % (label, dx, dy)
        set_text(self.controls[ID_MEMO], s)

    def _apply_saved(self, w, h, use_legacy=False):
        """切到尺寸 w×h：从本机记忆取出它自己的左右/上下偏移并填回界面。"""
        key = size_key(w, h)
        sizes = self.settings.setdefault("sizes", {})
        rec = sizes.get(key)
        migrated = False
        if not isinstance(rec, dict) and use_legacy:
            lg = self.settings.get("legacy")
            if isinstance(lg, dict):
                try:
                    rec = {"dx": float(lg.get("dx", 0) or 0),
                           "dy": float(lg.get("dy", 0) or 0)}
                    sizes[key] = rec
                    migrated = True
                except Exception:
                    rec = None
        if isinstance(rec, dict):
            try:
                dx = float(rec.get("dx", 0) or 0)
                dy = float(rec.get("dy", 0) or 0)
            except Exception:
                dx, dy = 0.0, 0.0
            self._set_offsets(dx, dy)
            if migrated:
                self.settings.pop("legacy", None)
                self.settings["version"] = 2
                save_settings(self.settings)
            self._show_memo(key, dx, dy, migrated=migrated)
            return True
        self._set_offsets(0.0, 0.0)
        self._show_memo(key)
        return False

    def _store_offsets(self, w, h, dx, dy):
        """把 w×h 这个尺寸的偏移写进本机配置，其它尺寸互不影响。"""
        key = size_key(w, h)
        sizes = self.settings.setdefault("sizes", {})
        sizes[key] = {"dx": round(float(dx), 2), "dy": round(float(dy), 2)}
        self.settings["version"] = 2
        save_settings(self.settings)
        self._show_memo(key, dx, dy)
        return key

    def _save_offsets_from_ui(self):
        w, h = self._read_wh()
        if not w:
            return False
        try:
            dx, dy = self._get_offsets()
        except ValueError:
            return False
        self._store_offsets(w, h, dx, dy)
        return True

    def _get_offsets(self):
        def f(cid, label):
            s = (get_text(self.controls[cid]) or "").strip()
            if s == "":
                return 0.0
            v = float(s)
            if v != v or abs(v) > 99:
                raise ValueError(label + "偏移超出范围")
            return v
        return f(ID_DX, "左右"), f(ID_DY, "上下")

    def _set_offsets(self, dx, dy):
        dx = 0.0 if abs(dx) < 1e-9 else dx
        dy = 0.0 if abs(dy) < 1e-9 else dy
        set_text(self.controls[ID_DX], "%.1f" % dx)
        set_text(self.controls[ID_DY], "%.1f" % dy)

    def on_nudge(self, cid):
        try:
            dx, dy = self._get_offsets()
        except ValueError:
            dx, dy = 0.0, 0.0
        if cid == ID_DXL:
            dx -= 1.0
        elif cid == ID_DXR:
            dx += 1.0
        elif cid == ID_DYU:
            dy -= 1.0
        elif cid == ID_DYD:
            dy += 1.0
        dx = max(-99.0, min(99.0, dx))
        dy = max(-99.0, min(99.0, dy))
        self._set_offsets(dx, dy)
        # 微调立即按当前尺寸分别保存，下次打开/换回同尺寸自动带出
        w, h = self._read_wh()
        if w and h:
            self._store_offsets(w, h, dx, dy)

    def on_print(self):
        path = get_text(self.controls[ID_PATH])
        if not path or not os.path.isfile(path):
            win32gui.MessageBox(self.hwnd, "请先选择 PNG 图片", "提示", win32con.MB_OK)
            return
        try:
            w = float(get_text(self.controls[ID_W]))
            h = float(get_text(self.controls[ID_H]))
            n = int(get_text(self.controls[ID_COPIES]))
            if w <= 0 or h <= 0 or n < 1:
                raise ValueError
        except ValueError:
            win32gui.MessageBox(self.hwnd, "宽、高、份数必须是正数", "错误", win32con.MB_ICONERROR)
            return
        try:
            dx, dy = self._get_offsets()
        except ValueError:
            win32gui.MessageBox(self.hwnd, "左右/上下偏移必须是 -99 到 99 之间的数字（可留空或填 0）",
                                "错误", win32con.MB_ICONERROR)
            return
        lim = max_dx_mm(w)
        if abs(dx) > lim + 0.05:
            win32gui.MessageBox(
                self.hwnd,
                "左右偏移最大 ±%.1f mm（当前标签宽 %.1f mm）。\n再往外移会超出打印头可打范围、内容会被裁掉，请调小一些。"
                % (lim, w), "偏移超范围", win32con.MB_ICONERROR)
            return
        if abs(dy) > h * 0.45:
            win32gui.MessageBox(
                self.hwnd, "上下偏移最大 ±%.1f mm（标签高 %.1f mm），再大会裁掉内容。"
                % (h * 0.45, h), "偏移超范围", win32con.MB_ICONERROR)
            return
        cb = self.controls[ID_PRINTER]
        idx = win32gui.SendMessage(cb, win32con.CB_GETCURSEL, 0, 0)
        if idx < 0 or idx >= len(self.printers):
            win32gui.MessageBox(self.hwnd, "请先选择打印机", "提示", win32con.MB_OK)
            return
        prn = self.printers[idx]
        msg = ("打印机：%s\n尺寸：%.1f × %.1f mm\n份数：%d\n位置偏移：左右 %+.1f mm / 上下 %+.1f mm\n\n确认开始打印？"
               % (prn, w, h, n, dx, dy))
        if win32gui.MessageBox(self.hwnd, msg, "确认打印", win32con.MB_OKCANCEL) != win32con.IDOK:
            return
        ok, err = print_png(path, w, h, n, prn, getattr(self, "rotating", False),
                            dx_mm=dx, dy_mm=dy)
        if ok:
            self._store_offsets(w, h, dx, dy)
            win32gui.MessageBox(self.hwnd, "已发送到打印机", "完成", win32con.MB_OK)
        else:
            win32gui.MessageBox(self.hwnd, err, "打印失败", win32con.MB_ICONERROR)


def main():
    # 每次运行都刷新一次协议注册（exe 路径变了也能自动纠正），失败不影响手动选图
    register_protocol()
    App()
    win32gui.PumpMessages()


if __name__ == "__main__":
    main()
