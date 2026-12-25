# -*- coding: utf-8 -*-
"""双网卡路由配置工具

功能：在 Windows 10/11（中文版）上一键配置双网卡（外网 + 内网）路由，
     并支持从最近一次备份恢复原路由。

依赖：仅使用 Python 标准库（tkinter / subprocess / ctypes ...）。
运行：以管理员权限运行；若非管理员将自动尝试提权重启。
"""

# ============================================================================
# 模块导入
# ============================================================================

import os                       # 路径与文件操作
import sys                      # 解释器/命令行参数
import re                       # 正则解析 ipconfig / route print 输出
import json                     # 备份文件序列化
import ctypes                   # 调用 Windows API（管理员检测、提权）
import subprocess               # 调用系统命令
import threading                # 后台线程执行长任务，避免阻塞 UI
import queue                    # 线程安全的日志通道
import datetime                 # 时间戳生成
import ipaddress                # CIDR 网段解析
import time                     # 守护循环的间隔睡眠

# Tkinter 图形库
import tkinter as tk
from tkinter import ttk, scrolledtext

from route_tool_i18n import DEFAULT_LANGUAGE, LANGUAGES, translate


# ============================================================================
# 全局常量
# ============================================================================

# 备份文件目录：与脚本同级；若 sys.argv[0] 为空则退化为当前目录
BACKUP_DIR = os.path.dirname(os.path.abspath(sys.argv[0])) or os.getcwd()
# 备份文件名前缀
BACKUP_PREFIX = "route_backup_"
# 备份文件名后缀
BACKUP_SUFFIX = ".json"
# 默认内网目标网段（多个网段用英文分号分隔）
DEFAULT_LAN_NETWORKS = "10.0.0.0/8;172.16.0.0/12;192.168.0.0/16"
APP_VERSION = "1.2"

# 默认路由守护参数
# 配置完成后会进入守护阶段，多轮清理 DHCP 自动重新装入的"非外网默认路由"
GUARD_ROUNDS = 5            # 守护轮次（建议 3~6）
GUARD_INTERVAL = 1.5        # 每轮间隔秒数（覆盖 DHCP 复活窗口）

# Windows API 常量
SW_SHOWNORMAL = 1                                                 # 窗口显示模式：正常
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)  # 子进程不弹出 cmd 窗口


def resource_path(relative_path: str) -> str:
    """返回资源文件路径，兼容源码运行和 PyInstaller 单文件模式"""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


# ============================================================================
# 通用工具函数
# ============================================================================

def is_admin() -> bool:
    """判断当前进程是否拥有管理员权限"""
    try:
        # 调用 shell32.IsUserAnAdmin 检测权限
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        # 任何异常一律视为非管理员
        return False


def run_as_admin(language=DEFAULT_LANGUAGE) -> int:
    """以管理员身份重新启动当前脚本，返回 ShellExecuteW 的返回值（>32 表示成功）"""
    exe = sys.executable
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--lang=")]
    args.append(f"--lang={language}")
    if not getattr(sys, "frozen", False):
        args.insert(0, os.path.abspath(sys.argv[0]))
    params = subprocess.list2cmdline(args)
    try:
        # runas 动词触发 UAC 提权弹窗
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, None, SW_SHOWNORMAL
        )
        return int(ret)
    except Exception:
        return 0


def _decode_bytes(data: bytes) -> str:
    """按多种编码尝试解码字节流，确保中文 Windows 输出可读"""
    # 中文 Windows 控制台默认编码为 GBK / cp936
    for enc in ("gbk", "cp936", "utf-8", "mbcs"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    # 全部失败时退化为 replace 模式
    return data.decode("gbk", errors="replace")


def run_command(cmd):
    """运行系统命令，返回 (returncode, stdout_str, stderr_str)"""
    try:
        # 以字节模式运行，避免 Python 自动解码踩坑
        result = subprocess.run(
            cmd,
            capture_output=True,
            shell=False,
            timeout=30,
            creationflags=CREATE_NO_WINDOW,
        )
        # 统一解码
        stdout = _decode_bytes(result.stdout)
        stderr = _decode_bytes(result.stderr)
        return result.returncode, stdout, stderr
    except Exception as e:
        # 任何异常一律返回 -1，便于上层判断
        return -1, "", str(e)


def parse_network(net: str):
    """解析 CIDR 网段字符串，返回 (网络地址, 子网掩码)，不合法返回 None"""
    try:
        net = net.strip()
        if not net:
            return None
        # 不带前缀长度时按 /32 处理
        if "/" not in net:
            return net, "255.255.255.255"
        # 借助 ipaddress 模块自动计算掩码（strict=False 容忍主机位）
        network = ipaddress.IPv4Network(net, strict=False)
        return str(network.network_address), str(network.netmask)
    except Exception:
        return None


def is_private_network(ip: str) -> bool:
    """判断 IPv4 地址是否落在 RFC1918 私网段"""
    try:
        addr = ipaddress.IPv4Address(ip)
        # 三大私网段
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"):
            if addr in ipaddress.IPv4Network(net):
                return True
        return False
    except Exception:
        return False


# ============================================================================
# 网卡信息解析
# ============================================================================

def _get_netsh_indexes() -> dict:
    """通过 netsh 获取 网卡名称 -> 接口索引（idx）映射"""
    code, out, _ = run_command(["netsh", "interface", "ipv4", "show", "interfaces"])
    mapping = {}
    if code != 0:
        return mapping
    # netsh 输出形如：
    #  Idx     度量    MTU         状态                名称
    # ---  ----------  ----------  ------------  ---------------------------
    #  11          25        1500  connected     以太网
    started = False
    for line in out.splitlines():
        # 找到分隔线后开始解析数据行
        if re.match(r"^\s*-{2,}", line):
            started = True
            continue
        if not started or not line.strip():
            continue
        # 一行格式：Idx 度量 MTU 状态 名称（名称可能含空格）
        m = re.match(r"^\s*(\d+)\s+\S+\s+\S+\s+\S+\s+(.+)$", line)
        if m:
            idx = int(m.group(1))
            name = m.group(2).strip()
            mapping[name] = idx
    return mapping


def get_interfaces():
    """解析 ipconfig /all，返回拥有 IPv4 地址的网卡列表

    每项为字典：
        { 'name': 网卡名称, 'idx': 接口索引, 'ip': IP 地址, 'mask': 子网掩码, 'gateway': 默认网关 }

    解析要点：
      1) ipconfig 的字段行格式为 "key . . . . . . . . . . . . . : value"，
         我们用包含 ". . :" 模式的正则识别"真正的键行"。
      2) 形如多行的字段（典型如默认网关）会有续行，续行只有缩进与值，
         不含 ". . :" 模式 —— 这种行视为上一个字段的附加取值，逐一尝试匹配 IPv4。
    """
    # 先获取网卡名称 -> 索引 的映射
    name_to_idx = _get_netsh_indexes()
    # 拉取 ipconfig 全量信息
    code, out, _ = run_command(["ipconfig", "/all"])
    if code != 0:
        return []

    interfaces = []   # 最终结果
    current = None    # 当前正在解析的网卡块
    last_key = None   # 当前生效的字段键（用于续行归属判定）

    # ipconfig 字段关键字（同时兼容中/英文）
    ipv4_keys = ("IPv4 地址", "IPv4 Address", "IP 地址", "IP Address")
    mask_keys = ("子网掩码", "Subnet Mask")
    gw_keys = ("默认网关", "Default Gateway")

    # 键值行正则：要求"key"后必须出现至少 1 个"."（典型为多个". "组成的虚线引导）然后再到":"
    # 例： "   默认网关. . . . . . . . . . . . . : 192.168.1.1"
    kv_pattern = re.compile(r"^\s*(.+?)\s*\.(?:\s*\.)*\s*:\s*(.*)$")

    def update_field(key: str, raw_value: str):
        """根据 key 类型把 raw_value 写入 current 字段（仅在尚未填充时写入）"""
        # 没有当前块或值为空时直接忽略
        if not current or not raw_value:
            return
        v = raw_value.strip()
        # IPv4 地址（可能带 "(首选)" 等后缀）
        if any(k in key for k in ipv4_keys):
            ip = v.split("(")[0].strip()
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip) and not current["ip"]:
                current["ip"] = ip
        # 子网掩码
        elif any(k in key for k in mask_keys):
            if not current["mask"]:
                current["mask"] = v
        # 默认网关：仅接受 IPv4，跳过 IPv6（如 fe80::1%xx）
        elif any(k in key for k in gw_keys):
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", v) and not current["gateway"]:
                current["gateway"] = v

    for raw in out.splitlines():
        # 删除右侧空白
        line = raw.rstrip()
        if not line:
            # 空行重置续行状态
            last_key = None
            continue

        # 章节头：顶格（无前导空白）、以冒号结尾
        if not raw.startswith((" ", "\t")) and line.endswith(":"):
            header = line[:-1]
            # 仅处理网卡章节（包含"适配器"或"adapter"关键字）
            if "适配器" in header or re.search(r"adapter", header, re.IGNORECASE):
                # 保存上一个有效块
                if current and current.get("ip"):
                    interfaces.append(current)
                # 取关键字之后的部分作为网卡名称（兼容含空格名）
                m = re.search(r"(?:适配器|adapter)\s+(.+)$", header, re.IGNORECASE)
                name = m.group(1).strip() if m else header.strip()
                # 初始化新块
                current = {
                    "name": name,
                    "idx": name_to_idx.get(name, ""),
                    "ip": "",
                    "mask": "",
                    "gateway": "",
                }
            else:
                # 顶级标题（如 "Windows IP 配置"），结束当前块
                if current and current.get("ip"):
                    interfaces.append(current)
                current = None
            # 章节边界后清空续行状态
            last_key = None
            continue

        # 不在网卡块内则跳过
        if current is None:
            last_key = None
            continue

        # 尝试按 key-value 模式解析
        m = kv_pattern.match(line)
        if m:
            # 真键行：取出 key 与 value 并写入字段
            key = m.group(1).strip()
            val = m.group(2).strip()
            last_key = key
            update_field(key, val)
        else:
            # 续行：本行没有". . :"模式，归属上一个 key
            # 例如多行默认网关：IPv4 在下一行
            if last_key:
                update_field(last_key, line.strip())

    # 收尾：保存最后一个块
    if current and current.get("ip"):
        interfaces.append(current)

    # 仅保留拥有 IPv4 地址的网卡
    return [i for i in interfaces if i.get("ip")]


# ============================================================================
# 路由表解析
# ============================================================================

def get_routes():
    """解析 route print -4，返回当前 IPv4 路由表

    每项字典：{ 'dest', 'mask', 'gateway', 'interface', 'metric' }
    """
    code, out, _ = run_command(["route", "print", "-4"])
    routes = []
    if code != 0:
        return routes

    in_active = False  # 是否处于"活动路由"区段
    for line in out.splitlines():
        s = line.strip()

        # 区段开始标志
        if "活动路由" in s or "Active Routes" in s:
            in_active = True
            continue
        # 区段结束标志（永久路由开始）
        if in_active and ("永久路由" in s or "Persistent Routes" in s):
            in_active = False
            continue
        # 不在活动路由区段则跳过
        if not in_active or not s:
            continue
        # 跳过分隔线和表头
        if s.startswith("==="):
            continue
        if "网络目标" in s or "Network Destination" in s:
            continue

        parts = s.split()
        # 路由行至少 5 列：dest mask gateway iface metric
        if len(parts) < 5:
            continue
        # 第一列必须是 IPv4 地址，否则不是路由行
        if not re.match(r"^\d+\.\d+\.\d+\.\d+$", parts[0]):
            continue

        # 鲁棒解析：最后一列是 metric，倒数第二列是接口 IP
        # 网关列可能含空格（极少数版本"在 链路上"），用切片包裹中间列
        dest = parts[0]
        mask = parts[1]
        metric = parts[-1]
        iface = parts[-2]
        gw = " ".join(parts[2:-2])
        routes.append({
            "dest": dest,
            "mask": mask,
            "gateway": gw,
            "interface": iface,
            "metric": metric,
        })

    return routes


def find_interface_index_by_ip(ip: str):
    """根据接口 IP 查询接口索引，找不到返回 None"""
    for iface in get_interfaces():
        if iface.get("ip") == ip:
            return iface.get("idx") or None
    return None


# ============================================================================
# 备份与恢复
# ============================================================================

def find_latest_backup():
    """查找最新的备份文件路径，无备份返回 None"""
    if not os.path.isdir(BACKUP_DIR):
        return None
    # 列出所有备份文件
    files = [f for f in os.listdir(BACKUP_DIR)
             if f.startswith(BACKUP_PREFIX) and f.endswith(BACKUP_SUFFIX)]
    if not files:
        return None
    # 文件名包含 YYYYMMDD_HHMMSS 时间戳，字典序即时间序
    files.sort(reverse=True)
    return os.path.join(BACKUP_DIR, files[0])


def backup_routes():
    """备份当前可能被修改的路由（默认路由 + 私网段路由）

    返回 (备份文件路径, 备份的路由列表)
    """
    routes = get_routes()
    target = []
    for r in routes:
        # 默认路由
        if r["dest"] == "0.0.0.0":
            target.append(r)
            continue
        # 私网段目标
        if is_private_network(r["dest"]):
            target.append(r)

    # 时间戳文件名
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = os.path.join(BACKUP_DIR, f"{BACKUP_PREFIX}{ts}{BACKUP_SUFFIX}")
    # 写入 JSON（保留中文，便于人工查看）
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(target, f, ensure_ascii=False, indent=2)
    return filename, target


# ============================================================================
# 核心操作：配置与恢复
# ============================================================================

def _guard_default_routes(wan_gw, log, rounds=GUARD_ROUNDS, interval=GUARD_INTERVAL):
    """默认路由守护：清理 DHCP 客户端自动复活的"非外网默认路由"

    背景：删除 `0.0.0.0` 默认路由后，Windows DHCP 客户端会在很短时间内根据
    DHCP option-3 (Router) 把内网网卡的默认路由重新装回。本函数在配置完成
    后做 N 轮巡检，凡是网关不等于外网网关的默认路由一律按网关精确删除。

    参数：
      wan_gw   : 期望保留的外网默认网关
      log      : 日志事件回调 (key, **values) -> None
      rounds   : 守护轮次（建议 3~6 之间）
      interval : 每轮间隔秒数（DHCP 复活通常发生在 1~3 秒内）
    """
    log("guard_start", rounds=rounds, interval=interval, gateway=wan_gw)
    # 累计清理计数，便于结束时输出汇总
    cleaned_total = 0
    # 循环 N 轮
    for i in range(1, rounds + 1):
        # 等待 DHCP 完成可能的复活动作
        time.sleep(interval)
        # 拉取当前路由表
        cur = get_routes()
        # 过滤出所有不指向外网网关的默认路由
        bad = [
            r for r in cur
            if r.get("dest") == "0.0.0.0" and r.get("gateway") != wan_gw
        ]
        # 本轮干净则跳过
        if not bad:
            log("guard_clean", current=i, rounds=rounds)
            continue
        # 对每条非法默认路由按网关精确删除（不会误伤外网默认路由）
        for r in bad:
            cmd = ["route", "delete", "0.0.0.0", "mask", "0.0.0.0", r["gateway"]]
            code, out, err = run_command(cmd)
            if code == 0:
                cleaned_total += 1
                log("guard_removed", current=i, rounds=rounds, gateway=r["gateway"])
            else:
                msg = (out + err).strip()
                log("guard_failed", current=i, rounds=rounds, gateway=r["gateway"], detail=msg)
    # 守护阶段汇总
    log("guard_end", count=cleaned_total)


def apply_dual_routes(wan_if_idx, wan_gw, lan_if_idx, lan_gw, lan_networks, log):
    """配置双网卡路由

    参数：
      wan_if_idx  : 外网接口索引
      wan_gw      : 外网默认网关 IP
      lan_if_idx  : 内网接口索引
      lan_gw      : 内网网关 IP
      lan_networks: 内网网段列表字符串（用 ; 分隔）
      log         : 日志事件回调 (key, **values) -> None
    """
    log("apply_start")
    log("wan_details", gateway=wan_gw, index=wan_if_idx)
    log("lan_details", gateway=lan_gw, index=lan_if_idx)
    log("network_details", networks=lan_networks)

    try:
        # 1) 备份当前相关路由（默认路由 + 私网段路由）
        backup_file, backup_data = backup_routes()
        log("backed_up", count=len(backup_data), file=backup_file)

        # 2) 删除现有所有默认路由（route delete 0.0.0.0 一次性清掉所有匹配项）
        log("delete_defaults")
        # 最多重试 5 次，避免极端情况无限循环
        for _ in range(5):
            cur = get_routes()
            if not any(r["dest"] == "0.0.0.0" for r in cur):
                break
            code, out, err = run_command(["route", "delete", "0.0.0.0"])
            if code != 0:
                log("delete_warning", code=code, detail=(out + err).strip())
                break
            log("deleted_defaults")

        # 3) 添加新的默认路由（指向外网网卡）
        cmd = ["route", "add", "0.0.0.0", "mask", "0.0.0.0",
               wan_gw, "metric", "1", "if", str(wan_if_idx)]
        log("add_default", command=" ".join(cmd[1:]))
        code, out, err = run_command(cmd)
        if code != 0:
            log("add_failed", detail=(out + err).strip() or code)
            log("rollback_start")
            restore_routes(log)
            return False
        log("log_ok")

        # 4) 逐个内网网段添加路由（指向内网网卡）
        # 同时支持中英文分号，避免用户误用
        nets = [n.strip() for n in re.split(r"[;；]", lan_networks) if n.strip()]
        for net in nets:
            parsed = parse_network(net)
            if not parsed:
                log("invalid_network", network=net)
                continue
            net_addr, mask = parsed
            cmd = ["route", "add", net_addr, "mask", mask,
                   lan_gw, "metric", "1", "if", str(lan_if_idx)]
            log("add_lan", command=" ".join(cmd[1:]))
            code, out, err = run_command(cmd)
            if code != 0:
                msg = (out + err).strip()
                # 路由已存在视为成功（避免触发回滚）
                if "已存在" in msg or "object already exists" in msg.lower():
                    log("route_exists")
                    continue
                log("add_failed", detail=msg or code)
                log("rollback_start")
                restore_routes(log)
                return False
            log("log_ok")

        # 5) 默认路由守护：DHCP 可能在删除后重新装入内网默认路由，多轮清理
        _guard_default_routes(wan_gw, log)

        log("apply_end")
        return True
    except Exception as e:
        # 兜底异常处理：尝试回滚
        log("exception", detail=e)
        log("rollback_start")
        try:
            restore_routes(log)
        except Exception as e2:
            log("rollback_failed", detail=e2)
        return False


def restore_routes(log):
    """从最新备份文件恢复路由"""
    log("restore_start")
    backup_file = find_latest_backup()
    if not backup_file:
        log("no_backup")
        return False
    log("use_backup", file=backup_file)

    # 读取备份
    try:
        with open(backup_file, "r", encoding="utf-8") as f:
            backup = json.load(f)
    except Exception as e:
        log("read_backup_failed", detail=e)
        return False

    # 1) 清理当前所有默认路由
    log("delete_defaults")
    for _ in range(5):
        cur = get_routes()
        if not any(r["dest"] == "0.0.0.0" for r in cur):
            break
        code, out, err = run_command(["route", "delete", "0.0.0.0"])
        if code != 0:
            log("delete_warning", code=code, detail=(out + err).strip())
            break
        log("deleted_defaults")

    # 2) 清理备份中私网段路由（先删后加，避免冲突）
    targets = set()
    for r in backup:
        if r.get("dest") and r.get("dest") != "0.0.0.0":
            targets.add((r["dest"], r.get("mask", "")))
    if targets:
        log("delete_targets")
        for dest, mask in targets:
            cmd = ["route", "delete", dest]
            if mask:
                cmd.extend(["mask", mask])
            code, out, err = run_command(cmd)
            if code == 0:
                log("target_deleted", dest=dest, mask=mask)
            else:
                msg = (out + err).strip()
                # 路由不存在视为正常情况
                if "找不到" in msg or "could not be found" in msg.lower() or not msg:
                    pass
                else:
                    log("target_delete_warning", dest=dest, mask=mask, detail=msg)

    # 3) 逐条恢复备份中的原始路由
    log("restore_backup")
    success = 0
    failed = 0
    for r in backup:
        dest = r.get("dest", "")
        mask = r.get("mask", "")
        gw = r.get("gateway", "")
        iface_ip = r.get("interface", "")
        metric = r.get("metric", "1")

        # "在链路上" / "On-link" 类型的路由：网关填接口 IP
        if gw in ("在链路上", "On-link", "on-link"):
            actual_gw = iface_ip
        else:
            actual_gw = gw

        # 通过备份的接口 IP 反查接口索引
        if_idx = find_interface_index_by_ip(iface_ip)

        # 拼装 route add 命令
        cmd = ["route", "add", dest, "mask", mask, actual_gw, "metric", str(metric)]
        if if_idx:
            cmd.extend(["if", str(if_idx)])

        code, out, err = run_command(cmd)
        if code == 0:
            log("restore_ok", command=" ".join(cmd[1:]))
            success += 1
        else:
            msg = (out + err).strip()
            # "已存在"视为成功（系统已自动恢复或本就存在）
            if "已存在" in msg or "object already exists" in msg.lower():
                log("restore_exists", dest=dest, mask=mask)
                success += 1
            else:
                log("restore_failed", command=" ".join(cmd[1:]), detail=msg)
                failed += 1

    log("restore_summary", success=success, failed=failed)

    # 4) 删除备份文件，避免重复恢复
    try:
        os.remove(backup_file)
        log("backup_deleted", file=backup_file)
    except Exception as e:
        log("backup_delete_failed", detail=e)

    log("restore_end")
    return failed == 0


# ============================================================================
# 图形界面
# ============================================================================

class App:
    def __init__(self, root: tk.Tk, language=DEFAULT_LANGUAGE):
        self.root = root
        self.language = language
        self.root.geometry("920x650")
        self.root.configure(bg="#f4f7fb")
        self._set_icon(root)
        self.interfaces = []
        self.log_queue = queue.Queue()
        self.log_history = []
        self.labels = {}
        self.help_window = None

        self._build_ui()
        self._localize()
        self._refresh_interfaces()
        self._poll_log_queue()

    def t(self, key, **values):
        return translate(self.language, key, **values)

    @staticmethod
    def _set_icon(window):
        try:
            window.iconbitmap(resource_path(os.path.join("assets", "app_icon.ico")))
        except tk.TclError:
            pass

    def _label(self, parent, key, widget=ttk.Label, **options):
        control = widget(parent, **options)
        self.labels[key] = control
        return control

    def _build_ui(self):
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Header.TFrame", background="#12314f")
        style.configure("Header.TLabel", background="#12314f", foreground="#ffffff")
        style.configure("Title.TLabel", background="#12314f", foreground="#ffffff",
                        font=("Microsoft YaHei UI", 17, "bold"))
        style.configure("SubTitle.TLabel", background="#12314f", foreground="#b8d4e8")
        style.configure("Section.TLabel", background="#ffffff", foreground="#12314f",
                        font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Hint.TLabel", background="#ffffff", foreground="#526477")
        style.configure("Status.TLabel", background="#ffffff", foreground="#247a57")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"),
                        padding=(16, 8))
        style.configure("Secondary.TButton", padding=(12, 7))

        header = ttk.Frame(self.root, style="Header.TFrame", padding=(22, 15))
        header.pack(fill=tk.X)
        header.columnconfigure(0, weight=1)
        self._label(header, "app_title", style="Title.TLabel").grid(row=0, column=0, sticky=tk.W)
        self._label(header, "guide", ttk.Button, command=self.show_help,
                    style="Secondary.TButton").grid(row=0, column=2, sticky=tk.E)
        self._label(header, "tagline", style="SubTitle.TLabel", wraplength=510).grid(
            row=1, column=0, sticky=tk.W, pady=(4, 0))
        ttk.Label(header, text=f"v{APP_VERSION}", style="Header.TLabel").grid(
            row=0, column=1, padx=12, sticky=tk.E)
        lang_box = ttk.Frame(header, style="Header.TFrame")
        lang_box.grid(row=1, column=1, columnspan=2, sticky=tk.E, pady=(4, 0))
        self._label(lang_box, "language", style="Header.TLabel").pack(side=tk.LEFT, padx=(0, 8))
        self.language_combo = ttk.Combobox(
            lang_box, state="readonly", values=tuple(LANGUAGES.values()), width=12,
            font=("Microsoft YaHei UI", 10))
        self.language_combo.set(LANGUAGES[self.language])
        self.language_combo.pack(side=tk.LEFT)
        self.language_combo.bind("<<ComboboxSelected>>", self._switch_language)

        top = ttk.Frame(self.root, style="Card.TFrame", padding=(22, 16))
        top.pack(fill=tk.X, padx=18, pady=(18, 10))
        top.columnconfigure(1, weight=1)
        self._label(top, "config", style="Section.TLabel").grid(
            row=0, columnspan=2, sticky=tk.W, pady=(0, 10))

        self._label(top, "wan").grid(row=1, column=0, sticky=tk.W, pady=6)
        self.wan_combo = ttk.Combobox(top, state="readonly", width=36, font=("Microsoft YaHei UI", 10))
        self.wan_combo.grid(row=1, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=3)

        self._label(top, "lan").grid(row=2, column=0, sticky=tk.W, pady=6)
        self.lan_combo = ttk.Combobox(top, state="readonly", width=36, font=("Microsoft YaHei UI", 10))
        self.lan_combo.grid(row=2, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=3)

        self._label(top, "networks").grid(row=3, column=0, sticky=tk.W, pady=6)
        self.lan_net_var = tk.StringVar(master=self.root, value=DEFAULT_LAN_NETWORKS)
        ttk.Entry(top, textvariable=self.lan_net_var).grid(
            row=3, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=4)
        self.network_hint = ttk.Label(top, style="Hint.TLabel", wraplength=470)
        self.network_hint.grid(row=4, column=1, sticky=tk.W, padx=(14, 0), pady=(0, 2))

        actions = ttk.Frame(self.root, style="Card.TFrame", padding=(18, 8))
        actions.pack(fill=tk.X, padx=18)
        for column, (key, command) in enumerate((
            ("refresh", self._refresh_interfaces), ("apply", self.on_apply),
            ("restore", self.on_restore), ("clear", self._clear_log),
        )):
            style_name = "Primary.TButton" if key == "apply" else "Secondary.TButton"
            self._label(actions, key, ttk.Button, command=command, style=style_name).grid(
                row=0, column=column, sticky=tk.W, padx=(0, 8))
        self.admin_status = ttk.Label(actions, style="Status.TLabel")
        self.admin_status.grid(row=1, columnspan=4, sticky=tk.W, pady=(5, 0))

        log_frame = self._label(self.root, "log_title", ttk.LabelFrame, padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(12, 18))
        self.log_text = scrolledtext.ScrolledText(
            log_frame, wrap=tk.WORD, state="disabled", width=50, height=7,
            font=("Consolas", 10), bg="#0f2233", fg="#d8e7f2",
            insertbackground="#ffffff", relief=tk.FLAT, padx=10, pady=8)
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _localize(self):
        self.root.title(f"{self.t('app_title')}  v{APP_VERSION}")
        for key, control in self.labels.items():
            control.configure(text=self.t(key))
        self.network_hint.configure(text=self.t("network_hint", example="10.20.0.0/16;192.168.50.0/24"))
        self.admin_status.configure(text=self.t("admin_yes" if is_admin() else "admin_no"))
        self.root.update_idletasks()
        self.root.minsize(max(680, self.root.winfo_reqwidth()), max(500, self.root.winfo_reqheight()))

    def _switch_language(self, _event=None):
        selected = self.language_combo.current()
        if selected < 0:
            return
        self.language = tuple(LANGUAGES)[selected]
        self._localize()
        self._update_adapter_choices(preserve_selection=True)
        self._write_logs(self.log_history, replace=True)
        if self.help_window is not None:
            self._localize_help()

    def show_help(self):
        if self.help_window is not None:
            self.help_window.lift()
            return
        win = self.help_window = tk.Toplevel(self.root)
        win.geometry("780x650")
        win.minsize(610, 420)
        win.transient(self.root)
        self._set_icon(win)
        win.protocol("WM_DELETE_WINDOW", self._close_help)
        win.bind("<Escape>", lambda _event: self._close_help())
        container = ttk.Frame(win, padding=16)
        container.pack(fill=tk.BOTH, expand=True)
        self.help_title = ttk.Label(container, font=("Microsoft YaHei UI", 16, "bold"))
        self.help_title.pack(anchor=tk.W)
        self.help_intro = ttk.Label(container, foreground="#526477", wraplength=540)
        self.help_intro.pack(anchor=tk.W, pady=(2, 10))
        self.help_text = scrolledtext.ScrolledText(
            container, wrap=tk.WORD, font=("Microsoft YaHei UI", 10),
            padx=14, pady=12, relief=tk.FLAT, bg="#f4f7fb")
        self.help_text.pack(fill=tk.BOTH, expand=True)
        self.help_close = ttk.Button(container, command=self._close_help, style="Primary.TButton")
        self.help_close.pack(anchor=tk.E, pady=(10, 0))
        self._localize_help()

    def _localize_help(self):
        self.help_window.title(self.t("guide_title"))
        self.help_title.configure(text=self.t("guide"))
        self.help_intro.configure(text=self.t("guide_intro"))
        self.help_close.configure(text=self.t("close"))
        position = self.help_text.yview()[0]
        self.help_text.configure(state="normal")
        self.help_text.delete("1.0", tk.END)
        self.help_text.insert("1.0", self.t("guide_body"))
        self.help_text.configure(state="disabled")
        self.help_text.yview_moveto(position)

    def _close_help(self):
        self.help_window.destroy()
        self.help_window = None

    def _dialog(self, title, message, *, confirm=False, **values):
        """Use app-owned buttons so their language does not depend on Windows."""
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(self.t(title))
        win.transient(self.root)
        win.resizable(False, False)
        self._set_icon(win)
        area = ttk.Frame(win, padding=18)
        area.pack(fill=tk.BOTH, expand=True)
        ttk.Label(area, text=self.t(message, **values), wraplength=390,
                  justify=tk.LEFT).pack(anchor=tk.W)
        buttons = ttk.Frame(area)
        buttons.pack(anchor=tk.E, pady=(14, 0))
        accepted = False

        def accept():
            nonlocal accepted
            accepted = True
            win.destroy()

        positive = ttk.Button(buttons, text=self.t("yes" if confirm else "ack"), command=accept)
        positive.pack(side=tk.LEFT)
        default = positive
        if confirm:
            default = ttk.Button(buttons, text=self.t("cancel"), command=win.destroy)
            default.pack(side=tk.LEFT, padx=(8, 0))
        win.bind("<Escape>", lambda _event: win.destroy())
        def enter(_event):
            focused = win.focus_get()
            (focused if isinstance(focused, ttk.Button) else default).invoke()
            return "break"

        win.bind("<Return>", enter)
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.wait_visibility()
        win.grab_set()
        default.focus_set()
        self.root.wait_window(win)
        return accepted

    def log(self, key, **values):
        self.log_queue.put((datetime.datetime.now().strftime("%H:%M:%S"), key, values))

    def _poll_log_queue(self):
        entries = []
        try:
            while True:
                entries.append(self.log_queue.get_nowait())
        except queue.Empty:
            pass
        if entries:
            self.log_history.extend(entries)
            self._write_logs(entries)
        self.log_poll = self.root.after(100, self._poll_log_queue)

    def _write_logs(self, entries, *, replace=False):
        self.log_text.configure(state="normal")
        if replace:
            self.log_text.delete("1.0", tk.END)
        for timestamp, key, values in entries:
            self.log_text.insert(tk.END, f"[{timestamp}] {self.t(key, **values)}\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_history.clear()
        self._write_logs([], replace=True)

    def _refresh_interfaces(self):
        self.log("loading")
        try:
            self.interfaces = get_interfaces()
        except Exception as error:
            self.log("load_error", detail=error)
            self.interfaces = []
        self._update_adapter_choices()
        self.log("adapters_found", count=len(self.interfaces))

    def _update_adapter_choices(self, *, preserve_selection=False):
        items = [
            self.t("adapter", name=adapter["name"], gateway=adapter.get("gateway") or self.t("no_gateway"),
                   index=adapter["idx"] if adapter.get("idx") not in (None, "") else "?")
            for adapter in self.interfaces
        ]
        for combo in (self.wan_combo, self.lan_combo):
            selected = combo.current() if preserve_selection else -1
            combo.configure(values=items)
            if 0 <= selected < len(items):
                combo.current(selected)
            else:
                combo.set("")

    def _ensure_admin(self):
        if is_admin():
            return True
        if self._dialog("permission", "restart_prompt", confirm=True):
            if run_as_admin(self.language) > 32:
                self.root.destroy()
            else:
                self._dialog("permission", "elevation_failed")
        return False

    def on_apply(self):
        if not self._ensure_admin():
            return
        wi, li = self.wan_combo.current(), self.lan_combo.current()
        if wi < 0 or li < 0:
            self._dialog("notice", "choose_both")
            return
        if wi == li:
            self._dialog("notice", "choose_different")
            return
        wan, lan = self.interfaces[wi], self.interfaces[li]
        for adapter, key in ((wan, "wan_gateway_missing"), (lan, "lan_gateway_missing")):
            if not adapter.get("gateway"):
                self._dialog("notice", key, name=adapter["name"])
                return
        if any(adapter.get("idx") in (None, "") for adapter in (wan, lan)):
            self._dialog("notice", "index_missing")
            return
        networks = self.lan_net_var.get().strip()
        if not networks:
            self._dialog("notice", "networks_missing")
            return
        threading.Thread(
            target=apply_dual_routes,
            args=(wan["idx"], wan["gateway"], lan["idx"], lan["gateway"], networks, self.log),
            daemon=True,
        ).start()

    def on_restore(self):
        if not self._ensure_admin():
            return
        backup_file = find_latest_backup()
        if not backup_file:
            self._dialog("notice", "no_backup")
            return
        if self._dialog("restore_confirm", "restore_prompt", confirm=True,
                        file=os.path.basename(backup_file)):
            threading.Thread(target=restore_routes, args=(self.log,), daemon=True).start()


# ============================================================================
# 程序入口
# ============================================================================

def _debug_dump(language=DEFAULT_LANGUAGE):
    """命令行调试：打印 ipconfig 解析结果，便于排查网卡识别问题"""
    print(translate(language, "debug_indexes"))
    for name, idx in _get_netsh_indexes().items():
        print(f"  [{idx}] {name}")
    print()
    print(translate(language, "debug_adapters"))
    ifs = get_interfaces()
    if not ifs:
        print(translate(language, "debug_empty"))
    for i in ifs:
        print(f"  {i}")
    print()
    print(translate(language, "debug_raw"))
    code, out, _ = run_command(["ipconfig", "/all"])
    # 上下文 1 行打印有"默认网关"或"Default Gateway"的行
    lines = out.splitlines()
    for idx, line in enumerate(lines):
        if "默认网关" in line or "Default Gateway" in line:
            # 同时输出当前行与紧随的 1-2 行续行（IPv4 通常在续行）
            print(f"  L{idx}: {line}")
            for j in range(1, 3):
                if idx + j < len(lines) and lines[idx + j].strip():
                    print(f"  L{idx+j}: {lines[idx + j]}")
                else:
                    break


def main():
    """程序入口：检查管理员权限并启动主窗口"""
    language = DEFAULT_LANGUAGE
    for arg in sys.argv[1:]:
        if arg.startswith("--lang=") and arg[7:] in LANGUAGES:
            language = arg[7:]
    if "--debug" in sys.argv[1:]:
        _debug_dump(language)
        return
    elevated = is_admin()
    if not elevated and run_as_admin(language) > 32:
        return

    root = tk.Tk()
    app = App(root, language)
    if not elevated:
        root.after_idle(lambda: app._dialog("permission", "elevation_failed"))
    root.mainloop()


# 直接运行入口
if __name__ == "__main__":
    main()
