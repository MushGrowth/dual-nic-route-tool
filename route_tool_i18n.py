"""Paired Simplified Chinese and English strings for the desktop app."""

LANGUAGES = {"zh-CN": "简体中文", "en": "English"}
DEFAULT_LANGUAGE = "zh-CN"

MESSAGES = {
    "app_title": ("双网卡路由配置工具", "Dual NIC Route Tool"),
    "tagline": ("分流公网与内网流量 · 配置前自动备份", "Split Internet and LAN traffic. Back up routes before applying."),
    "language": ("语言", "Language"),
    "guide": ("使用说明", "User Guide"),
    "guide_title": ("双网卡路由配置工具 - 使用说明", "Dual NIC Route Tool - User Guide"),
    "config": ("路由配置", "Route configuration"),
    "wan": ("外网网卡", "Internet adapter"),
    "lan": ("内网网卡", "LAN adapter"),
    "networks": ("内网目标网段", "LAN destinations"),
    "network_hint": ("用分号分隔网段，例如：{example}", "Separate networks with semicolons, e.g. {example}"),
    "refresh": ("刷新网卡", "Refresh adapters"),
    "apply": ("一键配置", "Apply routes"),
    "restore": ("恢复原路由", "Restore routes"),
    "clear": ("清空日志", "Clear log"),
    "admin_yes": ("● 已获得管理员权限", "● Administrator access"),
    "admin_no": ("● 未获得管理员权限", "● Administrator access unavailable"),
    "log_title": ("操作日志", "Operation log"),
    "no_gateway": ("无网关", "No gateway"),
    "adapter": ("{name} [{gateway}] ({index})", "{name} [{gateway}] ({index})"),
    "loading": ("正在获取网卡信息…", "Detecting network adapters…"),
    "load_error": ("获取网卡失败：{detail}", "Could not detect adapters: {detail}"),
    "adapters_found": ("发现网卡数：{count}", "Adapters found: {count}"),
    "ack": ("确定", "OK"),
    "close": ("关闭", "Close"),
    "yes": ("继续", "Continue"),
    "cancel": ("取消", "Cancel"),
    "notice": ("提示", "Notice"),
    "permission": ("权限不足", "Administrator access required"),
    "restart_prompt": ("修改路由需要管理员权限。是否以管理员身份重启？", "Changing routes requires administrator access. Restart as administrator?"),
    "elevation_failed": ("未获得管理员权限。若要修改路由，请以管理员身份运行程序。", "Administrator access was not granted. Run as administrator to change routes."),
    "choose_both": ("请先选择外网网卡和内网网卡。", "Select both the Internet and LAN adapters."),
    "choose_different": ("外网网卡和内网网卡必须不同。", "Choose different adapters for Internet and LAN traffic."),
    "wan_gateway_missing": ("外网网卡 [{name}] 未检测到默认网关。", "No default gateway detected for the Internet adapter [{name}]."),
    "lan_gateway_missing": ("内网网卡 [{name}] 未检测到默认网关。", "No default gateway detected for the LAN adapter [{name}]."),
    "index_missing": ("未能获取网卡接口索引，请尝试刷新网卡。", "An interface index is missing. Try refreshing the adapters."),
    "networks_missing": ("请输入内网目标网段。", "Enter at least one LAN destination."),
    "no_backup": ("未找到任何备份文件，无法恢复。", "No route backup was found."),
    "restore_confirm": ("确认恢复", "Confirm restoration"),
    "restore_prompt": ("将从以下备份恢复路由：\n{file}\n\n是否继续？", "Restore routes from this backup?\n\n{file}"),
    "guard_start": ("启动默认路由守护：{rounds} 轮 × {interval}s（仅保留外网网关 {gateway}）", "Checking default routes: {rounds} rounds × {interval}s (keep Internet gateway {gateway})"),
    "guard_clean": ("  [{current}/{rounds}] 无需清理默认路由", "  [{current}/{rounds}] No default routes to remove"),
    "guard_removed": ("  [{current}/{rounds}] 已清理 0.0.0.0 → {gateway}", "  [{current}/{rounds}] Removed 0.0.0.0 → {gateway}"),
    "guard_failed": ("  [{current}/{rounds}] 清理 0.0.0.0 → {gateway} 失败：{detail}", "  [{current}/{rounds}] Could not remove 0.0.0.0 → {gateway}: {detail}"),
    "guard_end": ("默认路由守护结束，清理条数：{count}", "Default-route checks complete. Routes removed: {count}"),
    "apply_start": ("==== 开始配置双网卡路由 ====", "==== Applying dual NIC routes ===="),
    "wan_details": ("外网：网关={gateway}  接口={index}", "Internet: gateway={gateway}  interface={index}"),
    "lan_details": ("内网：网关={gateway}  接口={index}", "LAN: gateway={gateway}  interface={index}"),
    "network_details": ("内网目标网段：{networks}", "LAN destinations: {networks}"),
    "backed_up": ("已备份 {count} 条路由 → {file}", "Backed up {count} routes → {file}"),
    "delete_defaults": ("清理当前默认路由…", "Removing current default routes…"),
    "delete_warning": ("  [警告] route delete 0.0.0.0 返回码 {code}：{detail}", "  [Warning] route delete 0.0.0.0 returned {code}: {detail}"),
    "deleted_defaults": ("  [成功] 删除一组默认路由", "  [OK] Removed a set of default routes"),
    "add_default": ("添加默认路由：{command}", "Adding default route: {command}"),
    "add_lan": ("添加内网路由：{command}", "Adding LAN route: {command}"),
    "add_failed": ("  [失败] 无法添加路由：{detail}", "  [Failed] Could not add route: {detail}"),
    "rollback_start": ("配置失败，尝试回滚…", "Configuration failed. Attempting rollback…"),
    "log_ok": ("  [成功]", "  [OK]"),
    "invalid_network": ("  [跳过] 无效网段：{network}", "  [Skipped] Invalid network: {network}"),
    "route_exists": ("  [跳过] 该路由已存在", "  [Skipped] Route already exists"),
    "apply_end": ("==== 双网卡路由配置完成 ====", "==== Dual NIC route configuration finished ===="),
    "exception": ("[异常] {detail}", "[Error] {detail}"),
    "rollback_failed": ("[异常] 回滚失败：{detail}", "[Error] Rollback failed: {detail}"),
    "restore_start": ("==== 开始恢复路由 ====", "==== Restoring routes ===="),
    "use_backup": ("使用备份文件：{file}", "Using backup file: {file}"),
    "read_backup_failed": ("读取备份文件失败：{detail}", "Could not read backup file: {detail}"),
    "delete_targets": ("清理备份涉及的私网路由…", "Removing private routes listed in the backup…"),
    "target_deleted": ("  [成功] 删除 {dest}/{mask}", "  [OK] Removed {dest}/{mask}"),
    "target_delete_warning": ("  [警告] 删除 {dest}/{mask}：{detail}", "  [Warning] Removing {dest}/{mask}: {detail}"),
    "restore_backup": ("恢复备份中的路由…", "Restoring routes from the backup…"),
    "restore_ok": ("  [成功] {command}", "  [OK] {command}"),
    "restore_exists": ("  [跳过] 已存在：{dest}/{mask}", "  [Skipped] Already exists: {dest}/{mask}"),
    "restore_failed": ("  [失败] {command}：{detail}", "  [Failed] {command}: {detail}"),
    "restore_summary": ("恢复结束：成功 {success} 条，失败 {failed} 条", "Restoration finished: {success} succeeded, {failed} failed"),
    "backup_deleted": ("已删除备份文件：{file}", "Deleted backup file: {file}"),
    "backup_delete_failed": ("删除备份文件失败：{detail}", "Could not delete backup file: {detail}"),
    "restore_end": ("==== 路由恢复结束 ====", "==== Route restoration finished ===="),
    "debug_indexes": ("===== netsh 接口索引映射 =====", "===== netsh interface index map ====="),
    "debug_adapters": ("===== 解析出的网卡 =====", "===== Detected adapters ====="),
    "debug_empty": ("  (未解析到任何网卡)", "  (no adapters detected)"),
    "debug_raw": ("===== ipconfig /all 默认网关原始输出 =====", "===== Raw default gateway output from ipconfig /all ====="),
    "guide_intro": ("配置前，请先阅读网卡选择与恢复说明。", "Read the adapter and restoration sections before applying routes."),
    "guide_body": ("""用途与准备
外网网卡负责互联网连接，内网网卡负责指定的 IPv4 目标。使用 Windows 10/11，以管理员身份运行。接好两块网卡，确认各自网关可达。若通过远程连接操作，先确认切换路由不会让你失去连接。VPN 或代理软件可能接管路由。

切换语言与选择网卡
在主窗口顶部选择简体中文或 English，立即切换。点击“刷新网卡”后，分别选择外网与内网网卡。下拉项显示网卡名称、默认网关和接口索引。两块网卡必须不同，且都有 IPv4 网关和接口索引。

填写目标并配置
默认内网网段为 10.0.0.0/8、172.16.0.0/12 和 192.168.0.0/16。用英文或中文分号分隔多个网段，尽量填写精确范围。点击“一键配置”，等待日志中的完成提示。程序会先备份，再配置临时路由，并检查约 7.5 秒以清理 DHCP 重新添加的非外网默认路由。重启 Windows 后需重新配置。

恢复与查看日志
“恢复原路由”使用程序同目录的最新 route_backup_*.json。当前版本在条目恢复失败时也可能删除备份，需要留存时先复制备份。检查日志中的失败数，并用 route print -4 核对结果。未列在备份中的新增路由可能残留。“完成”表示操作走到末尾，有警告或失败时请逐项核对。

排查与安全
未识别网关时可刷新网卡，源码模式下可用 --debug 检查原始输出。公网正常但内网不通时，检查目标是否落在填写的网段内，再确认内网网关和路由接口。公网不通时，检查外网网卡及其网关。程序不会修改 IP、DNS 或防火墙。分享日志和备份前请脱敏。只从项目官方 Release 下载 EXE，未签名文件可能触发 SmartScreen 提示。""",
                   """Purpose and prerequisites
The Internet adapter handles Internet traffic, and the LAN adapter handles selected IPv4 destinations. Run as administrator on Windows 10/11. Connect both adapters and verify that each can reach its gateway. If working remotely, make sure a route change will not disconnect you. VPNs and proxies may override routes.

Switch languages and select adapters
Choose 简体中文 or English at the top of the main window to switch immediately. Select Refresh adapters, then choose an Internet adapter and a LAN adapter. Each entry shows the adapter name, default gateway, and interface index. Choose different adapters with IPv4 gateways and interface indexes.

Enter destinations and apply routes
The default LAN networks are 10.0.0.0/8, 172.16.0.0/12, and 192.168.0.0/16. Separate multiple networks with ASCII or Chinese semicolons and use the most specific ranges you need. Select Apply routes and wait for the completion entry. The tool backs up routes, configures temporary routes, then checks for about 7.5 seconds to remove non-Internet default routes re-added by DHCP. Apply the routes again after restarting Windows.

Restore routes and read the log
Restore routes uses the newest route_backup_*.json in the application folder. This version can delete the backup even when some entries fail to restore. Copy it first if you need to keep it. Check the failure count and verify the result with route print -4. Added routes missing from the backup may remain. A completion entry means the operation reached its end. Review any warnings or failures separately.

Troubleshooting and safety
Refresh adapters if a gateway is missing. When running from source, use --debug to inspect the raw output. If Internet access works but the LAN is unreachable, check that the destination is covered by a configured network and verify the LAN gateway and route interface. If Internet access fails, check that adapter and its gateway. The tool does not change IP addresses, DNS, or firewall settings. Redact logs and backups before sharing. Only download the EXE from the official Release. The unsigned file may trigger SmartScreen."""),
}


def translate(language, key, **values):
    """Format an app-owned string in the selected language."""
    return MESSAGES[key][0 if language == "zh-CN" else 1].format(**values)
