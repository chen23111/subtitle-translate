"""独立显卡检测（Windows DXGI + 内存信息）。

- 主路径：DXGI EnumAdapters1 + DXGI_ADAPTER_DESC1（全 64 位 ctypes 调用）。
- 显存预算：IDXGIAdapter3::QueryVideoMemoryInfo(LOCAL) 的 Budget；取不到时用 专用显存-1GB 估算。
- 不依赖 psutil / WMI；非 Windows 平台或无适配器时返回结构化的"不支持"结果。
"""

import ctypes
import sys

VENDOR_NVIDIA = 0x10DE
VENDOR_AMD = 0x1002
VENDOR_INTEL = 0x8086
VENDOR_NAMES = {VENDOR_NVIDIA: "nvidia", VENDOR_AMD: "amd", VENDOR_INTEL: "intel", 0x1414: "microsoft"}

# AMD APU / 核显型号特征（小写匹配），避免把共享显存核显误判为独显
_AMD_APU_HINTS = (
    "radeon(tm) graphics", "radeon graphics", "vega", "780m", "760m", "740m", "680m", "660m",
    "890m", "880m", "860m", "radeon(tm) 8", "radeon(tm) 7", "radeon(tm) 6", "radeon(tm) 5",
    "radeon(tm) 4", "radeon(tm) 2",
)
_INTEL_IGPU_HINTS = ("uhd", "iris", "hd graphics", "gma")

DXGI_ADAPTER_FLAG_SOFTWARE = 2


# --------------------------------------------------------------------------- #
# 内存信息
# --------------------------------------------------------------------------- #
def memory_info():
    """返回 (total_mb, available_mb)。"""
    if sys.platform == "win32":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]
        try:
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullTotalPhys // 1048576), int(st.ullAvailPhys // 1048576)
        except Exception:
            pass
    # Linux / 其他平台回退
    total = avail = 0
    try:
        info = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                k, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    info[k] = int(parts[0])
        total = info.get("MemTotal", 0) // 1024
        avail = info.get("MemAvailable", info.get("MemFree", 0)) // 1024
    except Exception:
        pass
    return total, avail


# --------------------------------------------------------------------------- #
# DXGI
# --------------------------------------------------------------------------- #
def _dxgi_adapters():
    """枚举 DXGI 适配器。返回 list[dict]；失败抛异常。"""
    from ctypes import POINTER, byref, c_void_p, c_size_t, c_ubyte, c_uint, c_uint16, c_uint32, c_ulong, c_wchar

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", c_uint32), ("Data2", c_uint16), ("Data3", c_uint16), ("Data4", c_ubyte * 8)]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", c_uint32), ("HighPart", ctypes.c_int32)]

    class DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", c_wchar * 128),
            ("VendorId", c_uint32), ("DeviceId", c_uint32), ("SubSysId", c_uint32), ("Revision", c_uint32),
            ("DedicatedVideoMemory", c_size_t), ("DedicatedSystemMemory", c_size_t),
            ("SharedSystemMemory", c_size_t), ("AdapterLuid", LUID), ("Flags", c_uint32),
        ]

    class QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
        _fields_ = [("Budget", ctypes.c_uint64), ("CurrentUsage", ctypes.c_uint64),
                    ("AvailableForReservation", ctypes.c_uint64), ("CurrentReservation", ctypes.c_uint64)]

    iid_factory1 = GUID(0x770AAE78, 0xF26F, 0x4DBA, (c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    iid_adapter3 = GUID(0x645967A4, 0x1392, 0x4310, (c_ubyte * 8)(0xA7, 0x98, 0x80, 0x53, 0xCE, 0x3E, 0x93, 0xFD))

    def vtable(ptr, index, restype, *argtypes):
        table = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
        proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
        return proto(table[index])

    dxgi = ctypes.WinDLL("dxgi")
    dxgi.CreateDXGIFactory1.restype = ctypes.c_long
    dxgi.CreateDXGIFactory1.argtypes = [c_void_p, POINTER(c_void_p)]

    factory = c_void_p()
    hr = dxgi.CreateDXGIFactory1(byref(iid_factory1), byref(factory))
    if hr != 0 or not factory.value:
        raise OSError(f"CreateDXGIFactory1 failed: 0x{hr & 0xFFFFFFFF:08X}")

    enum_adapters1 = vtable(factory, 12, ctypes.c_long, c_uint, POINTER(c_void_p))
    release = vtable(factory, 2, c_ulong)
    adapters = []
    try:
        index = 0
        while index < 32:
            adapter = c_void_p()
            hr = enum_adapters1(factory, index, byref(adapter))
            if hr != 0 or not adapter.value:
                break
            try:
                desc = DXGI_ADAPTER_DESC1()
                get_desc1 = vtable(adapter, 10, ctypes.c_long, POINTER(DXGI_ADAPTER_DESC1))
                if get_desc1(adapter, byref(desc)) != 0:
                    index += 1
                    continue

                budget_mb = None
                usage_mb = None
                try:
                    query_interface = vtable(adapter, 0, ctypes.c_long, POINTER(GUID), POINTER(c_void_p))
                    adapter3 = c_void_p()
                    if query_interface(adapter, byref(iid_adapter3), byref(adapter3)) == 0 and adapter3.value:
                        try:
                            qvmi = vtable(adapter3, 14, ctypes.c_long, c_uint, POINTER(QUERY_VIDEO_MEMORY_INFO))
                            vi = QUERY_VIDEO_MEMORY_INFO()
                            if qvmi(adapter3, 0, byref(vi)) == 0:  # DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0
                                budget_mb = int(vi.Budget // 1048576)
                                usage_mb = int(vi.CurrentUsage // 1048576)
                        finally:
                            vtable(adapter3, 2, c_ulong)(adapter3)
                except Exception:
                    pass

                luid = desc.AdapterLuid
                adapters.append({
                    "key": f"luid:{(luid.HighPart & 0xFFFFFFFF):08x}:{luid.LowPart:08x}",
                    "name": desc.Description.strip("\x00").strip(),
                    "vendor_id": int(desc.VendorId),
                    "vendor": VENDOR_NAMES.get(int(desc.VendorId), "other"),
                    "dedicated_mb": int(desc.DedicatedVideoMemory // 1048576),
                    "shared_mb": int(desc.SharedSystemMemory // 1048576),
                    "flags": int(desc.Flags),
                    "budget_mb": budget_mb,
                    "usage_mb": usage_mb,
                })
            finally:
                try:
                    release(adapter)
                except Exception:
                    pass
            index += 1
    finally:
        try:
            release(factory)
        except Exception:
            pass
    return adapters


def _is_discrete(adapter):
    """判断适配器是否为独立显卡（按厂商与专用显存规则）。"""
    if adapter["flags"] & DXGI_ADAPTER_FLAG_SOFTWARE:
        return False
    name_l = adapter["name"].lower()
    if not name_l or "microsoft basic render" in name_l:
        return False
    vendor = adapter["vendor_id"]
    dedicated = adapter["dedicated_mb"]
    if vendor == VENDOR_NVIDIA:
        return dedicated >= 1024
    if vendor == VENDOR_AMD:
        if dedicated < 2048:
            return False
        return not any(hint in name_l for hint in _AMD_APU_HINTS)
    if vendor == VENDOR_INTEL:
        return dedicated >= 1024 and ("arc" in name_l)
    return False


TIER_BY_VENDOR = {VENDOR_NVIDIA: "T0", VENDOR_AMD: "T1", VENDOR_INTEL: "T2"}


def analyze():
    """分析本机硬件，返回供 GUI/推荐使用的结构化结果。"""
    total_mb, avail_mb = memory_info()
    result = {
        "platform": sys.platform,
        "mem_total_mb": total_mb,
        "mem_avail_mb": avail_mb,
        "adapters": [],
        "discrete": False,
        "primary": None,
        "tier": None,
        "budget_mb": 0,
        "available_mb": 0,
        "source": "none",
        "reason": "",
    }

    if sys.platform != "win32":
        result["reason"] = "仅支持 Windows 10/11 x64（当前系统无法检测独立显卡）"
        return result

    try:
        raw = _dxgi_adapters()
        result["source"] = "dxgi"
    except Exception as exc:  # DXGI 不可用（远程会话/驱动异常/虚拟机）
        result["adapters"] = []
        result["reason"] = f"未能通过 DXGI 枚举显卡（{type(exc).__name__}）"
        return result

    adapters = []
    for a in raw:
        preferred = a["budget_mb"] is not None
        budget = a["budget_mb"] if preferred else max(0, a["dedicated_mb"] - 1024)
        a = dict(a)
        a["discrete"] = _is_discrete(a)
        a["budget_mb"] = budget
        adapters.append(a)
    result["adapters"] = adapters

    discrete = [a for a in adapters if a["discrete"]]
    if not discrete:
        if not adapters:
            result["reason"] = "未检测到任何显卡适配器（虚拟机或远程会话？）"
        else:
            names = "、".join(a["name"] for a in adapters) or "未知"
            result["reason"] = f"仅检测到集成显卡或基础渲染器（{names}），未发现独立显卡"
        return result

    primary = max(discrete, key=lambda a: (a["dedicated_mb"], -adapters.index(a)))
    result["discrete"] = True
    result["primary"] = primary
    result["tier"] = TIER_BY_VENDOR.get(primary["vendor_id"])
    result["budget_mb"] = primary["budget_mb"]
    # 给运行时留 512MB 余量，作为"可规划显存"
    result["available_mb"] = max(0, primary["budget_mb"] - 512)
    return result


def tier_label(tier):
    return {"T0": "NVIDIA CUDA（完整支持）", "T1": "AMD Vulkan（实验）· 语音识别用 CPU",
            "T2": "Intel Arc Vulkan（实验）· 语音识别用 CPU"}.get(tier, "未知")
