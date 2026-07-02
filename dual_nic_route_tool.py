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
from tkinter import ttk, scrolledtext, messagebox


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
APP_NAME = "双网卡路由配置工具"
APP_VERSION = "1.1"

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


def run_as_admin() -> int:
    """以管理员身份重新启动当前脚本，返回 ShellExecuteW 的返回值（>32 表示成功）"""
    # 默认使用当前 Python 解释器作为可执行
    exe = sys.executable
    # PyInstaller 打包后 sys.frozen 为 True，此时 sys.executable 即为程序自身
    if getattr(sys, "frozen", False):
        # 直接重启自身可执行文件，仅传递原参数
        params = " ".join(f'"{a}"' for a in sys.argv[1:])
    else:
        # 普通 .py 脚本：python.exe + 脚本绝对路径 + 原参数
        script = os.path.abspath(sys.argv[0])
        params = '"{}"'.format(script)
        if len(sys.argv) > 1:
            params += " " + " ".join(f'"{a}"' for a in sys.argv[1:])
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
      log      : 日志输出函数 (msg) -> None
      rounds   : 守护轮次（建议 3~6 之间）
      interval : 每轮间隔秒数（DHCP 复活通常发生在 1~3 秒内）
    """
    log(f"启动默认路由守护：{rounds} 轮 × {interval}s（仅保留外网网关 {wan_gw}）...")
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
            log(f"  [第 {i}/{rounds} 轮] 路由表干净 ✓")
            continue
        # 对每条非法默认路由按网关精确删除（不会误伤外网默认路由）
        for r in bad:
            cmd = ["route", "delete", "0.0.0.0", "mask", "0.0.0.0", r["gateway"]]
            code, out, err = run_command(cmd)
            if code == 0:
                cleaned_total += 1
                log(f"  [第 {i}/{rounds} 轮] 清理 0.0.0.0 -> {r['gateway']} ✓")
            else:
                msg = (out + err).strip()
                log(f"  [第 {i}/{rounds} 轮] 清理 0.0.0.0 -> {r['gateway']} 失败: {msg}")
    # 守护阶段汇总
    log(f"默认路由守护结束，累计清理 {cleaned_total} 条非外网默认路由")


def apply_dual_routes(wan_if_idx, wan_gw, lan_if_idx, lan_gw, lan_networks, log):
    """配置双网卡路由

    参数：
      wan_if_idx  : 外网接口索引
      wan_gw      : 外网默认网关 IP
      lan_if_idx  : 内网接口索引
      lan_gw      : 内网网关 IP
      lan_networks: 内网网段列表字符串（用 ; 分隔）
      log         : 日志输出函数 (msg) -> None
    """
    log("==== 开始配置双网卡路由 ====")
    log(f"外网: gw={wan_gw}  if={wan_if_idx}")
    log(f"内网: gw={lan_gw}  if={lan_if_idx}")
    log(f"内网目标网段: {lan_networks}")

    try:
        # 1) 备份当前相关路由（默认路由 + 私网段路由）
        backup_file, backup_data = backup_routes()
        log(f"已备份 {len(backup_data)} 条路由 -> {backup_file}")

        # 2) 删除现有所有默认路由（route delete 0.0.0.0 一次性清掉所有匹配项）
        log("删除现有默认路由 ...")
        # 最多重试 5 次，避免极端情况无限循环
        for _ in range(5):
            cur = get_routes()
            if not any(r["dest"] == "0.0.0.0" for r in cur):
                break
            code, out, err = run_command(["route", "delete", "0.0.0.0"])
            if code != 0:
                log(f"  [警告] route delete 0.0.0.0 返回码 {code}: {(out + err).strip()}")
                break
            log("  [成功] 删除一组默认路由")

        # 3) 添加新的默认路由（指向外网网卡）
        cmd = ["route", "add", "0.0.0.0", "mask", "0.0.0.0",
               wan_gw, "metric", "1", "if", str(wan_if_idx)]
        log(f"添加默认路由: {' '.join(cmd[1:])}")
        code, out, err = run_command(cmd)
        if code != 0:
            log(f"  [失败] {(out + err).strip() or 'route add 失败'}")
            log("配置失败，开始回滚 ...")
            restore_routes(log)
            return False
        log("  [成功]")

        # 4) 逐个内网网段添加路由（指向内网网卡）
        # 同时支持中英文分号，避免用户误用
        nets = [n.strip() for n in re.split(r"[;；]", lan_networks) if n.strip()]
        for net in nets:
            parsed = parse_network(net)
            if not parsed:
                log(f"  [跳过] 无效网段: {net}")
                continue
            net_addr, mask = parsed
            cmd = ["route", "add", net_addr, "mask", mask,
                   lan_gw, "metric", "1", "if", str(lan_if_idx)]
            log(f"添加内网路由: {' '.join(cmd[1:])}")
            code, out, err = run_command(cmd)
            if code != 0:
                msg = (out + err).strip()
                # 路由已存在视为成功（避免触发回滚）
                if "已存在" in msg or "object already exists" in msg.lower():
                    log("  [跳过] 该路由已存在")
                    continue
                log(f"  [失败] {msg or 'route add 失败'}")
                log("配置失败，开始回滚 ...")
                restore_routes(log)
                return False
            log("  [成功]")

        # 5) 默认路由守护：DHCP 可能在删除后重新装入内网默认路由，多轮清理
        _guard_default_routes(wan_gw, log)

        log("==== 双网卡路由配置完成 ====")
        return True
    except Exception as e:
        # 兜底异常处理：尝试回滚
        log(f"[异常] {e}")
        log("发生异常，尝试回滚 ...")
        try:
            restore_routes(log)
        except Exception as e2:
            log(f"[异常] 回滚失败: {e2}")
        return False


def restore_routes(log):
    """从最新备份文件恢复路由"""
    log("==== 开始恢复路由 ====")
    backup_file = find_latest_backup()
    if not backup_file:
        log("未找到任何备份文件，无法恢复")
        return False
    log(f"使用备份文件: {backup_file}")

    # 读取备份
    try:
        with open(backup_file, "r", encoding="utf-8") as f:
            backup = json.load(f)
    except Exception as e:
        log(f"读取备份文件失败: {e}")
        return False

    # 1) 清理当前所有默认路由
    log("清理当前默认路由 ...")
    for _ in range(5):
        cur = get_routes()
        if not any(r["dest"] == "0.0.0.0" for r in cur):
            break
        code, out, err = run_command(["route", "delete", "0.0.0.0"])
        if code != 0:
            log(f"  [警告] route delete 0.0.0.0 返回码 {code}: {(out + err).strip()}")
            break
        log("  [成功] 删除一组默认路由")

    # 2) 清理备份中私网段路由（先删后加，避免冲突）
    targets = set()
    for r in backup:
        if r.get("dest") and r.get("dest") != "0.0.0.0":
            targets.add((r["dest"], r.get("mask", "")))
    if targets:
        log("清理备份相关的私网段路由 ...")
        for dest, mask in targets:
            cmd = ["route", "delete", dest]
            if mask:
                cmd.extend(["mask", mask])
            code, out, err = run_command(cmd)
            if code == 0:
                log(f"  [成功] 删除 {dest}/{mask}")
            else:
                msg = (out + err).strip()
                # 路由不存在视为正常情况
                if "找不到" in msg or "could not be found" in msg.lower() or not msg:
                    pass
                else:
                    log(f"  [警告] 删除 {dest}/{mask}: {msg}")

    # 3) 逐条恢复备份中的原始路由
    log("恢复备份中的路由 ...")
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
            log(f"  [成功] {' '.join(cmd[1:])}")
            success += 1
        else:
            msg = (out + err).strip()
            # "已存在"视为成功（系统已自动恢复或本就存在）
            if "已存在" in msg or "object already exists" in msg.lower():
                log(f"  [跳过] 已存在: {dest}/{mask}")
                success += 1
            else:
                log(f"  [失败] {' '.join(cmd[1:])}: {msg}")
                failed += 1

    log(f"恢复完成：成功 {success} 条，失败 {failed} 条")

    # 4) 删除备份文件，避免重复恢复
    try:
        os.remove(backup_file)
        log(f"已删除备份文件: {backup_file}")
    except Exception as e:
        log(f"删除备份文件失败: {e}")

    log("==== 路由恢复完成 ====")
    return failed == 0


# ============================================================================
# 图形界面
# ============================================================================

class App:
    """主窗口应用类"""

    def __init__(self, root: tk.Tk):
        # 主窗口引用
        self.root = root
        # 设置标题
        self.root.title(f"{APP_NAME}  v{APP_VERSION}")
        # 初始尺寸与最小尺寸
        self.root.geometry("920x650")
        self.root.minsize(760, 560)
        self.root.configure(bg="#f4f7fb")
        try:
            self.root.iconbitmap(resource_path(os.path.join("assets", "app_icon.ico")))
        except Exception:
            pass

        # 当前网卡列表（每项为字典）
        self.interfaces = []
        # 后台线程到 UI 的日志通道
        self.log_queue = queue.Queue()

        # 构建界面
        self._build_ui()
        # 启动时自动拉取网卡
        self._refresh_interfaces()
        # 启动日志轮询
        self._poll_log_queue()

    # ---------------------- UI 构建 ----------------------

    def _build_ui(self):
        """构建顶部参数区、按钮区与日志区"""
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Header.TFrame", background="#12314f")
        style.configure("Header.TLabel", background="#12314f", foreground="#ffffff")
        style.configure("Title.TLabel", background="#12314f", foreground="#ffffff",
                        font=("Microsoft YaHei UI", 17, "bold"))
        style.configure("SubTitle.TLabel", background="#12314f", foreground="#b8d4e8")
        style.configure("Section.TLabel", background="#ffffff", foreground="#12314f",
                        font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Hint.TLabel", background="#ffffff", foreground="#6b7c8f",
                        font=("Microsoft YaHei UI", 9))
        style.configure("Status.TLabel", background="#ffffff", foreground="#247a57")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"),
                        padding=(16, 8))
        style.configure("Secondary.TButton", padding=(12, 7))

        # 顶部品牌栏
        header = ttk.Frame(self.root, style="Header.TFrame", padding=(22, 15))
        header.pack(fill=tk.X)
        title_box = ttk.Frame(header, style="Header.TFrame")
        title_box.pack(side=tk.LEFT)
        ttk.Label(title_box, text=APP_NAME, style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(
            title_box, text="让公网与内网各走各的路 · 自动备份，随时恢复",
            style="SubTitle.TLabel"
        ).pack(anchor=tk.W, pady=(2, 0))
        ttk.Button(header, text="使用说明  ?", command=self.show_help,
                   style="Secondary.TButton").pack(side=tk.RIGHT, padx=(12, 0))
        ttk.Label(header, text=f"v{APP_VERSION}", style="Header.TLabel").pack(
            side=tk.RIGHT, pady=8
        )

        # 参数卡片
        top = ttk.Frame(self.root, style="Card.TFrame", padding=(22, 16))
        top.pack(fill=tk.X, padx=18, pady=(18, 10))
        ttk.Label(top, text="路由配置", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10)
        )

        # 外网网卡下拉
        ttk.Label(top, text="外网网卡").grid(row=1, column=0, sticky=tk.W, pady=6)
        self.wan_combo = ttk.Combobox(top, state="readonly", width=70, font=("Microsoft YaHei UI", 10))
        self.wan_combo.grid(row=1, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=3)

        # 内网网卡下拉
        ttk.Label(top, text="内网网卡").grid(row=2, column=0, sticky=tk.W, pady=6)
        self.lan_combo = ttk.Combobox(top, state="readonly", width=70, font=("Microsoft YaHei UI", 10))
        self.lan_combo.grid(row=2, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=3)

        # 内网目标网段输入
        ttk.Label(top, text="内网目标网段").grid(row=3, column=0, sticky=tk.W, pady=6)
        self.lan_net_var = tk.StringVar(value=DEFAULT_LAN_NETWORKS)
        ttk.Entry(top, textvariable=self.lan_net_var).grid(
            row=3, column=1, sticky=tk.EW, padx=(14, 0), pady=6, ipady=4
        )
        ttk.Label(
            top, text="多个网段请用英文分号分隔，例如：10.20.0.0/16;192.168.50.0/24",
            style="Hint.TLabel"
        ).grid(row=4, column=1, sticky=tk.W, padx=(14, 0), pady=(0, 2))

        # 第二列允许拉伸
        top.columnconfigure(1, weight=1)

        # 按钮区
        btns = ttk.Frame(self.root, style="Card.TFrame", padding=(18, 10))
        btns.pack(fill=tk.X, padx=18)

        ttk.Button(btns, text="刷新网卡", command=self._refresh_interfaces,
                   style="Secondary.TButton").pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btns, text="一键配置", command=self.on_apply,
                   style="Primary.TButton").pack(side=tk.LEFT, padx=4)
        ttk.Button(btns, text="恢复原路由", command=self.on_restore,
                   style="Secondary.TButton").pack(side=tk.LEFT, padx=8)
        ttk.Button(btns, text="清空日志", command=self._clear_log,
                   style="Secondary.TButton").pack(side=tk.LEFT, padx=4)
        # 右侧权限提示
        admin_text = "● 已获得管理员权限" if is_admin() else "● 未获得管理员权限"
        ttk.Label(btns, text=admin_text, style="Status.TLabel").pack(side=tk.RIGHT, padx=4)

        # 日志区（带滚动条）
        log_frame = ttk.LabelFrame(self.root, text="  操作日志  ", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=(12, 18))

        # 只读多行文本框，自带滚动条
        self.log_text = scrolledtext.ScrolledText(
            log_frame, wrap=tk.WORD, state="disabled",
            font=("Consolas", 10), bg="#0f2233", fg="#d8e7f2",
            insertbackground="#ffffff", relief=tk.FLAT, padx=10, pady=8
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def show_help(self):
        """在程序内显示完整使用说明"""
        win = tk.Toplevel(self.root)
        win.title(f"{APP_NAME} - 使用说明")
        win.geometry("780x650")
        win.minsize(660, 500)
        win.transient(self.root)
        try:
            win.iconbitmap(resource_path(os.path.join("assets", "app_icon.ico")))
        except Exception:
            pass

        container = ttk.Frame(win, padding=16)
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(container, text="使用说明", font=("Microsoft YaHei UI", 16, "bold")).pack(anchor=tk.W)
        ttk.Label(container, text="请先读完“如何选择网卡”和“恢复机制”，再执行配置。",
                  foreground="#6b7c8f").pack(anchor=tk.W, pady=(2, 10))
        text = scrolledtext.ScrolledText(
            container, wrap=tk.WORD, font=("Microsoft YaHei UI", 10),
            padx=14, pady=12, relief=tk.FLAT, bg="#f4f7fb"
        )
        text.pack(fill=tk.BOTH, expand=True)
        help_content = """【这个工具做什么】
本工具把 Windows 的默认公网流量固定交给“外网网卡”，把指定内网网段交给“内网网卡”。配置前会自动备份相关路由，失败时尝试回滚，也可手动恢复最近一次备份。

【开始前】
1. 适用于 Windows 10/11，需要管理员权限。
2. 两块网卡应已连接，并能访问各自网关。
3. 建议先退出 VPN、代理或其他会接管路由的软件。
4. 若是远程操作，请确保修改路由不会切断当前远程连接。

【如何选择网卡】
• 外网网卡：能访问互联网的接口，例如办公 Wi-Fi、家庭宽带或公网以太网。
• 内网网卡：用于访问单位内网、设备网或专用网络的接口。
• 下拉项格式为“网卡名称 [默认网关] (接口索引)”。
• 两项不能选择同一网卡；两块网卡都必须检测到 IPv4 网关。

【内网目标网段】
默认包含 10.0.0.0/8、172.16.0.0/12、192.168.0.0/16。多个网段使用英文或中文分号分隔。建议按实际需求填写更精确的网段，例如 10.20.0.0/16，以免把原本应走外网的私网地址错误导向内网。

【一键配置】
1. 点击“刷新网卡”，确认网卡列表是最新的。
2. 选择外网网卡和内网网卡。
3. 检查内网目标网段。
4. 点击“一键配置”，不要在执行期间关闭程序。
5. 等待日志出现“==== 双网卡路由配置完成 ====”。守护阶段约需 7.5 秒，用于清除 DHCP 重新加入的错误默认路由。

配置结果：
• 0.0.0.0/0 默认路由指向外网网关。
• 填写的内网网段指向内网网关。
• 路由为临时路由，Windows 重启后不会保留。

【恢复原路由】
点击“恢复原路由”会使用程序目录中最新的 route_backup_*.json 文件，先清理相关当前路由，再恢复备份内容。成功使用后的备份会被删除。若连续配置多次，每次仅能恢复到最近一次配置前的状态。

【日志怎么看】
“成功”表示命令已执行；“跳过/已存在”通常无需处理；“警告”表示部分操作未达到预期；出现“失败”或“异常”时，请不要反复配置，先尝试恢复并保存日志用于排查。

【常见问题】
• 未检测到网关：确认网卡已连接并重新“刷新网卡”；可用 --debug 运行源码查看解析结果。
• 公网正常、内网不通：检查内网网关、目标网段和 route print -4 的实际结果。
• 内网正常、公网不通：确认外网网卡选对且外网网关可达。
• UAC 被取消：程序无法修改路由，请重新以管理员身份运行。
• Windows Defender/SmartScreen 提示：这是未签名的独立工具，请仅从项目官方 Release 下载并自行核对来源。

【安全提示】
修改路由会短暂影响网络连接。本工具不修改 IP、DNS、防火墙或网卡启用状态。备份文件含本机路由与局域网地址信息，对外分享前请注意脱敏。
"""
        text.insert("1.0", help_content)
        text.configure(state="disabled")
        ttk.Button(container, text="我知道了", command=win.destroy,
                   style="Primary.TButton").pack(anchor=tk.E, pady=(10, 0))

    # ---------------------- 日志相关 ----------------------

    def log(self, msg: str):
        """线程安全地追加一条日志（通过队列）"""
        self.log_queue.put(str(msg))

    def _poll_log_queue(self):
        """主线程定时轮询日志队列并写入 Text 控件"""
        try:
            # 一次循环把队列中所有消息取空
            while True:
                msg = self.log_queue.get_nowait()
                ts = datetime.datetime.now().strftime("%H:%M:%S")
                # 临时启用编辑、写入、再禁用
                self.log_text.configure(state="normal")
                self.log_text.insert(tk.END, f"[{ts}] {msg}\n")
                self.log_text.see(tk.END)
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        # 每 100ms 轮询一次
        self.root.after(100, self._poll_log_queue)

    def _clear_log(self):
        """清空日志区"""
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state="disabled")

    # ---------------------- 网卡列表 ----------------------

    def _refresh_interfaces(self):
        """刷新网卡列表并填充到下拉框"""
        self.log("正在获取网卡信息 ...")
        try:
            self.interfaces = get_interfaces()
        except Exception as e:
            self.log(f"获取网卡失败: {e}")
            self.interfaces = []
        # 构造显示文本：网卡名称 [网关IP] (接口索引)
        items = []
        for i in self.interfaces:
            gw = i.get("gateway") or "无网关"
            idx = i.get("idx") if i.get("idx") not in (None, "") else "?"
            items.append(f"{i['name']} [{gw}] ({idx})")
        # 更新下拉框选项
        self.wan_combo["values"] = items
        self.lan_combo["values"] = items
        # 清空当前选中项（避免索引错位）
        self.wan_combo.set("")
        self.lan_combo.set("")
        self.log(f"共发现 {len(items)} 个网卡")

    # ---------------------- 权限检查 ----------------------

    def _ensure_admin(self) -> bool:
        """检查管理员权限；若无则提示提权重启"""
        if is_admin():
            return True
        # 询问用户是否提权
        if messagebox.askyesno(
            "权限不足",
            "本工具需要管理员权限才能修改路由表。\n是否以管理员身份重启？"
        ):
            run_as_admin()
            self.root.destroy()
            sys.exit(0)
        return False

    # ---------------------- 按钮回调 ----------------------

    def on_apply(self):
        """点击 一键配置 按钮"""
        if not self._ensure_admin():
            return
        # 从下拉框选择获取索引
        wi = self.wan_combo.current()
        li = self.lan_combo.current()
        if wi < 0 or li < 0:
            messagebox.showwarning("提示", "请先选择外网网卡和内网网卡")
            return
        if wi == li:
            messagebox.showwarning("提示", "外网网卡和内网网卡必须不同")
            return
        wan = self.interfaces[wi]
        lan = self.interfaces[li]
        # 校验网关
        if not wan.get("gateway"):
            messagebox.showwarning("提示", f"外网网卡 [{wan['name']}] 未检测到默认网关")
            return
        if not lan.get("gateway"):
            messagebox.showwarning("提示", f"内网网卡 [{lan['name']}] 未检测到默认网关")
            return
        # 校验接口索引
        if wan.get("idx") in (None, "") or lan.get("idx") in (None, ""):
            messagebox.showwarning("提示", "未能获取网卡接口索引，请尝试刷新网卡")
            return
        # 校验内网网段
        nets = self.lan_net_var.get().strip()
        if not nets:
            messagebox.showwarning("提示", "请输入内网目标网段")
            return
        # 用后台线程执行，避免阻塞 UI
        threading.Thread(
            target=apply_dual_routes,
            args=(wan["idx"], wan["gateway"], lan["idx"], lan["gateway"], nets, self.log),
            daemon=True,
        ).start()

    def on_restore(self):
        """点击 恢复原路由 按钮"""
        if not self._ensure_admin():
            return
        backup_file = find_latest_backup()
        # 没有备份则直接提示
        if not backup_file:
            messagebox.showinfo("提示", "未找到任何备份文件，无法恢复")
            return
        # 二次确认
        if not messagebox.askyesno(
            "确认恢复",
            f"将从备份文件恢复路由表：\n{os.path.basename(backup_file)}\n\n是否继续？"
        ):
            return
        # 后台线程执行
        threading.Thread(target=restore_routes, args=(self.log,), daemon=True).start()


# ============================================================================
# 程序入口
# ============================================================================

def _debug_dump():
    """命令行调试：打印 ipconfig 解析结果，便于排查网卡识别问题"""
    print("===== netsh 接口索引映射 =====")
    for name, idx in _get_netsh_indexes().items():
        print(f"  [{idx}] {name}")
    print()
    print("===== get_interfaces 解析结果 =====")
    ifs = get_interfaces()
    if not ifs:
        print("  (未解析到任何网卡)")
    for i in ifs:
        print(f"  {i}")
    print()
    print("===== ipconfig /all 原始输出（默认网关相关行） =====")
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
    # 命令行调试支持：python script.py --debug
    if "--debug" in sys.argv[1:]:
        _debug_dump()
        return
    # 启动时若非管理员，自动尝试提权重启
    if not is_admin():
        ret = run_as_admin()
        # ShellExecuteW 返回值 > 32 表示成功提权（新进程已启动），当前进程退出
        if ret > 32:
            sys.exit(0)
        # 提权失败：弹窗告知，但仍以普通权限启动 UI（部分功能将不可用）
        try:
            tmp = tk.Tk()
            tmp.withdraw()
            messagebox.showerror(
                "权限不足",
                "未能获得管理员权限，路由相关操作将无法执行。\n请右键以管理员身份运行。"
            )
            tmp.destroy()
        except Exception:
            pass

    # 创建并运行主窗口
    root = tk.Tk()
    App(root)
    root.mainloop()


# 直接运行入口
if __name__ == "__main__":
    main()
