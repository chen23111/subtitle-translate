"""Windows 文件拖放支持（WM_DROPFILES），纯 ctypes 实现，不依赖第三方库。"""

import ctypes
import queue
import sys

_keep_alive = []


def hook_dropfiles(root, callback):
    """为 Tk 窗口挂接拖放事件：callback(list[str]) 在 Tk 主线程中被调用。返回是否成功。

    注意：WM_DROPFILES 的 WndProc 是由 Tcl/Tk 的消息循环回调进来的，里面不能直接调用
    Tkinter/Tcl API（例如 root.after），否则可能重入 Tcl 导致进程崩溃（0xC0000409）。
    因此 WndProc 里只把文件列表放进线程安全队列，再由 Tk 定时器在正常上下文中取出回调。
    """
    if sys.platform != "win32":
        return False
    try:
        from ctypes import (WINFUNCTYPE, c_int, c_size_t, c_ssize_t, c_uint,
                            c_void_p, create_unicode_buffer)

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32

        user32.GetWindowLongPtrW.restype = c_ssize_t
        user32.GetWindowLongPtrW.argtypes = [c_void_p, c_int]
        user32.SetWindowLongPtrW.restype = c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [c_void_p, c_int, c_ssize_t]
        user32.CallWindowProcW.restype = c_ssize_t
        user32.CallWindowProcW.argtypes = [c_void_p, c_void_p, c_uint, c_size_t, c_size_t]
        user32.DefWindowProcW.restype = c_ssize_t
        user32.DefWindowProcW.argtypes = [c_void_p, c_uint, c_size_t, c_size_t]
        user32.GetParent.restype = c_void_p
        user32.GetParent.argtypes = [c_void_p]
        shell32.DragAcceptFiles.restype = None
        shell32.DragAcceptFiles.argtypes = [c_void_p, c_int]
        shell32.DragQueryFileW.restype = c_uint
        shell32.DragQueryFileW.argtypes = [c_void_p, c_uint, c_void_p, c_uint]
        shell32.DragFinish.restype = None
        shell32.DragFinish.argtypes = [c_void_p]

        WM_DROPFILES = 0x0233
        GWL_WNDPROC = -4
        PROC = WINFUNCTYPE(c_ssize_t, c_void_p, c_uint, c_size_t, c_size_t)

        pending = queue.Queue()

        def drain():
            try:
                while True:
                    files = pending.get_nowait()
                    try:
                        callback(files)
                    except Exception:
                        pass
            except queue.Empty:
                pass
            except Exception:
                pass
            try:
                root.after(100, drain)
            except Exception:
                pass

        def install(hwnd):
            if not hwnd:
                return
            holder = {}

            def wndproc(h, msg, wparam, lparam):
                if msg == WM_DROPFILES:
                    try:
                        hdrop = c_void_p(wparam)
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        files = []
                        for i in range(min(count, 16)):
                            length = shell32.DragQueryFileW(hdrop, i, None, 0)
                            buf = create_unicode_buffer(length + 2)
                            if shell32.DragQueryFileW(hdrop, i, ctypes.cast(buf, c_void_p), length + 2):
                                files.append(buf.value)
                        shell32.DragFinish(hdrop)
                        if files:
                            pending.put(files)
                    except Exception:
                        pass
                    return 0
                old = holder.get("proc")
                if old:
                    return user32.CallWindowProcW(c_void_p(old), h, msg, wparam, lparam)
                return user32.DefWindowProcW(h, msg, wparam, lparam)

            proc = PROC(wndproc)
            old = user32.GetWindowLongPtrW(c_void_p(hwnd), GWL_WNDPROC)
            if not old:
                return
            holder["proc"] = old
            _keep_alive.append((proc, holder))  # 防止回调被垃圾回收
            user32.SetWindowLongPtrW(c_void_p(hwnd), GWL_WNDPROC, ctypes.cast(proc, c_void_p).value)
            shell32.DragAcceptFiles(c_void_p(hwnd), 1)

        try:
            root.after(100, drain)
        except Exception:
            return False

        hwnd = root.winfo_id()
        install(hwnd)
        # 某些 Tk 版本中消息落在父窗口上，父子都注册一次（失败忽略）
        try:
            parent = user32.GetParent(c_void_p(hwnd))
            if parent:
                install(parent)
        except Exception:
            pass
        return True
    except Exception:
        return False
