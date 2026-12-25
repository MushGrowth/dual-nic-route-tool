[中文](README.md) | [English](README_EN.md)

# Dual NIC Route Tool

On Windows 10/11, send Internet traffic through one adapter and selected IPv4 destinations through another. The tool backs up relevant routes before applying changes and can attempt to restore the newest backup.

Current version: **V1.2**

## Download and start

1. Download `dual-nic-route-tool-v1.2.exe` from the [V1.2 Release](https://github.com/MushGrowth/dual-nic-route-tool/releases/tag/v1.2). It is a single executable that requires no Python installation.
2. Put the EXE in a writable folder, double-click it, and accept the Windows UAC prompt. Backups are saved alongside the program.
3. If SmartScreen appears, check the source and the SHA256 listed on the Release. The EXE is unsigned.

## Switch languages

Choose **简体中文** or **English** in the **Language** menu at the top of the main window. The window, adapter statuses, user guide, dialogs, and existing log entries update immediately. Your adapter selections and destinations stay in place. Windows-provided adapter names, raw system errors, and UAC prompts follow the system language.

## Configure two adapters

### 1. Check connections and permissions

Both adapters must be connected and able to reach their IPv4 gateways. Administrator access is required to write routes. When working remotely, check whether changing routes will disconnect your session. VPNs and proxies can override routes.

### 2. Choose adapters

Select **Refresh adapters**, then make these selections:

| Field | Choose an adapter that |
| --- | --- |
| Internet adapter | Can reach the Internet |
| LAN adapter | Can reach the internal, device, or dedicated network |

Each entry shows the adapter name, default gateway, and interface index. Choose different adapters with IPv4 gateways and interface indexes.

### 3. Enter LAN destinations

The default is:

```text
10.0.0.0/8;172.16.0.0/12;192.168.0.0/16
```

Separate networks with ASCII or Chinese semicolons. Use the most specific ranges you need, such as `10.20.0.0/16;192.168.50.0/24`. A single IPv4 address can omit `/32`.

### 4. Apply and verify

Select **Apply routes**, wait for “==== Dual NIC route configuration finished ====”, and check for warnings or failures. The tool backs up active IPv4 default and private routes, then recreates the Internet default route and adds the LAN destinations. If adding a route fails, it attempts to roll back. It then checks five times at 1.5-second intervals to try to remove non-Internet default routes re-added by DHCP.

Windows prefers more specific routes, then compares metrics. Use `route print -4` and actual connectivity to verify that traffic uses the intended adapter. The routes are temporary and need to be reapplied after Windows restarts.

## Restore routes

Select **Restore routes** and confirm. The tool reads the newest `route_backup_*.json` alongside the program, removes default routes and destinations listed in that backup, and restores entries one at a time. If you applied routes several times, each restoration reads only the newest backup.

This version can delete the backup even if some entries fail to restore. Copy it first if you need to keep it. Added routes missing from the backup may remain. Check the failure count in the log and verify the actual routing table.

## Troubleshoot

- **Adapter or gateway missing**: Check the connection, then refresh. When running from source, use `python dual_nic_route_tool.py --debug` to inspect interface indexes, parsed adapters, and raw gateway output.
- **Internet works, LAN does not**: Check that the destination is covered by the configured networks, verify that the LAN gateway is reachable, and inspect the interface column in `route print -4`.
- **LAN works, Internet does not**: Verify the Internet adapter and gateway and check the default route.
- **Metric is above 1**: Windows may add an interface metric. More specific routes still take priority.
- **DHCP re-adds a default route**: The tool checks only for about 7.5 seconds after applying routes. If the problem returns later, check DHCP or gateway settings with your network administrator.

Changing routes can briefly interrupt connectivity. The tool does not change IP addresses, DNS, or firewall settings. Redact logs and backups before sharing.

## Run from source and build

Source execution requires Windows, Python 3.8+, and Tkinter. The program uses only the Python standard library:

```powershell
python dual_nic_route_tool.py
python dual_nic_route_tool.py --lang=en
```

Install PyInstaller for packaging, then run this from the project root:

```powershell
python -m PyInstaller --clean --noconfirm "双网卡路由配置工具.spec"
```

The local output is `./dist/双网卡路由配置工具.exe`. The spec sets single-file packaging, no console, administrator access, and the ICO icon. Application strings are in `./route_tool_i18n.py`. See [LICENSE](LICENSE) for license terms.
