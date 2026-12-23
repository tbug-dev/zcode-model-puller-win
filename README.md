# ZCode 自动拉取模型 · Windows 版

给 [ZCode](https://zcode.z.ai) 桌面客户端加一个「⚡️ 自动拉取模型」按钮：
在「设置 → 模型设置 → 自定义供应商」里点一下，自动探测该供应商的 `/models` 接口，
比对已添加的模型，批量勾选写入配置。

> 本项目是 [HHQ-666/zcode-model-puller](https://github.com/HHQ-666/zcode-model-puller)（macOS 版）的
> **Windows 移植版**。上游只支持 macOS，本仓库解决 Windows 上的路径、文件锁、
> 原生模块打包等差异，并提供一键安装脚本。

---

## 为什么需要它

ZCode 添加自定义供应商的模型时，官方界面只能一个 ID 一个 ID 手动输入。中转站动辄几十上百个模型，
手动加极其费时。这个按钮直接读供应商 `/models` 接口，一键全量同步。

## 效果

### 1. 原生风格的「⚡️ 自动拉取模型」按钮

按钮排在官方「添加模型」右侧，高度、圆角、字号自动对齐原生按钮，跟随浅色/深色主题。

![自动拉取模型按钮](docs/screenshots/01-auto-pull-button.png)

### 2. 智能比对：已添加的不重复、新模型默认全选

点按钮后探测供应商 `/models`，弹窗按名称列出全部模型并标注「新模型」。
已存在的模型自动识别、不勾选；支持全选 / 清空 / 仅选新模型与实时搜索。

![模型选择弹窗](docs/screenshots/02-model-selection-dialog.png)

> 上图实测环境共 120 个模型，其中 119 个为新模型。

### 3. 一键写入，列表秒级刷新

确认后通过 IPC 原生写入 `provider_config.json`，并联动官方刷新，新模型卡片立即出现，无需重启。

![成功添加 119 个模型](docs/screenshots/03-added-119-models.png)

---

## 一键安装

**要求**：Windows 10/11 x64，ZCode 3.12+，Python 3.8+（或任何装了 ZCode 的机器——安装脚本会自动使用 ZCode 自带的 Python）。

1. 下载本仓库（`Code` → `Download ZIP`，或 `git clone`）
2. 双击根目录的 **`install.cmd`**
3. 若 ZCode 正在运行，脚本会询问是否关闭（替换 `app.asar` 需要 ZCode 完全退出）
4. 完成后 ZCode 会自动重启，打开「设置 → 模型设置 → 自定义供应商」即可看到按钮

命令行安装（等价）：

```bat
python inject_windows.py --install
```

ZCode 装在非默认目录时：

```bat
python inject_windows.py --install --zcode-dir "E:\Apps\ZCode"
```

### 无人值守安装（脚本 / 远程场景）

`bin\install-detached.cmd` 不需要交互，适合从其他程序、远程会话或自动化里调用：

- 先给 15 秒宽限期（方便保存工作）
- 然后关闭 ZCode，**轮询等待 `app.asar` 文件锁真正释放**再注入
- 完成后用 `explorer.exe` 重启 ZCode（不挂控制台窗口）
- 全过程写日志到 `%TEMP%\zcode-model-puller-install.log`

```bat
bin\install-detached.cmd
```

> 普通用户直接双击 `install.cmd` 即可；只有需要无人值守时才用这个。

## 卸载 / 还原

双击 `rollback.cmd`，从 `app.asar.original.bak` 还原官方原版包。

## 数据目录（重要）

ZCode 的供应商配置**不一定在** `~/.zcode/v2/provider_config.json`。如果机器上设了
`ZCODE_DATA_BASE_DIR` 环境变量（迁移过数据目录的安装常见），真正的配置在：

```
%ZCODE_DATA_BASE_DIR%\.zcode\v2\provider_config.json
```

注入的 IPC 会优先读这个位置，找不到才回退到 `~/.zcode`。如果不这样做，在迁移过数据
目录的机器上，按钮会去读写 C 盘那份**过期**的配置，界面里一个已配置的供应商都看不到。

## 查看状态

双击 `bin\status.cmd`，或：

```bat
python inject_windows.py --status
```

输出示例：

```
安装目录: E:\Apps\ZCode
app.asar : ...\resources\app.asar (391,069,487 字节)
版本     : 4.2.1
备份     : ✅ ...\app.asar.original.bak  (版本 4.2.1)
注入状态 : ✅ 已注入
运行中   : 18 个 ZCode 进程
```

---

## ⚠️ ZCode 升级后需要重新注入

ZCode 每次自动更新会**整包替换 `app.asar`**，注入随之失效，按钮消失。
这是修改 `app.asar` 这类方案的固有代价（上游 macOS 版用 launchd 守护自动重装，Windows 无对应机制）。

**升级后只需双击一次 `install.cmd`**，不需要先卸载。脚本会自动识别新版本并更新备份。

### 内置的升级保护

| 情况 | 行为 |
| --- | --- |
| `app.asar` 未注入，且与备份一致 | 保留备份，正常注入 |
| `app.asar` 未注入，但与备份**不同**（=ZCode 升级了） | 旧备份另存为 `app.asar.oldversion.bak`，用新版重建备份，再注入 |
| `app.asar` 已注入 | 从原版备份重建，保证幂等，不会二次注入 |
| 执行 `rollback` 时发现包是更新的官方版 | **拒绝还原**（否则会把客户端降级到旧版、极可能无法启动），需 `--force` |

如果新版本改动了注入锚点，`install.cmd` 会在校验阶段**明确报出缺哪一项并放弃替换**，
绝不会写入坏包。这种情况需要按新版本结构更新 `inject_windows.py` 的锚点推导。

---

## 安装脚本做了什么

以**追加式**方式修改 `resources/app.asar`，不整包解压重打包：

1. 备份原版 `app.asar` → `app.asar.original.bak`（首次）
2. 读出三个目标文件，在内存里打补丁：
   - `out/main/index.js` — 注册 3 个 IPC 处理器（读配置 / 写配置 / 代理拉取模型）
   - `out/preload/index.cjs` — 在 `window.zcode` 上暴露对应方法
   - `out/renderer/index.html` — 插入 `<script type="module">` 入口
3. 在包尾追加写入这 3 个新文件 + 新增的 `zcode-model-puller.js`
4. 更新 asar 头部（偏移 + SHA256 完整性块）
5. **先校验、再替换**：结构与全量完整性校验通过才 `os.replace`

其余 3 万多个文件（含 17 个必须保持解包的 `.node` / `.dll` / `.exe` 原生模块）**逐字节不动**。

### 为什么不用上游的整包重打包

上游用 `@electron/asar` 解包全部文件再重打包，在 Windows 上有两个问题：

- 它的 `--unpack` 通配符漏了 `*.exe`；本机 ZCode 有 `OpenConsole.exe`、`winpty-agent.exe`、
  `pagent.exe` 必须保持解包，被压进包内会导致**内置终端失效**
- 3 万个文件解包+重打包耗时长，且任何一步失败都可能留下坏包

追加式改写完全绕开这两点。

---

## 安全性

- **原版备份**：首次安装复制完整 `app.asar`，未备份成功不继续
- **校验失败即放弃**：结构或完整性任一不符就中止，原文件一行不动
- **幂等**：重复运行从原版备份重建，不会二次注入
- **还原可验证**：`rollback` 后与原版 SHA256 完全一致
- **不改系统**：不写注册表、不装服务、不开机自启
- **不挂后台窗口**：安装脚本用 `explorer.exe` 启动 ZCode，不残留控制台窗口

已验证（ZCode 4.2.1 / Windows 11）：

- 原包 31,922 个文件完整性哈希全部匹配；补丁包 31,947 个全部匹配、无越界
- 注入后 `main` / `preload` / `puller.js` 均通过 `node --check`
- 官方 `@electron/asar` 库可正常读取补丁包
- 沙箱完整跑通 install → status → restore，还原后与原版逐字节一致
- 重复安装幂等

---

## 项目结构

```
.
├── install.cmd            一键安装（根目录便捷入口）
├── rollback.cmd           一键还原
├── inject_windows.py      注入引擎（构建 / 校验 / 安装 / 还原 / 状态）
├── zcode-model-puller.js  前端注入脚本：按钮与弹窗 UI（上游原样，未改动）
├── bin/
│   ├── _env.cmd           共享环境探测（Python / 工具路径）
│   ├── install.cmd        安装主逻辑（交互式）
│   ├── install-detached.cmd  无人值守安装（等锁释放后注入）
│   ├── lock_probe.py      探测 app.asar 是否已解锁
│   ├── rollback.cmd       还原主逻辑
│   ├── status.cmd         查看状态
│   └── restart-clean.vbs  无窗口重启 ZCode（清理遗留控制台用）
├── docs/
│   └── COMPATIBILITY.md   注入锚点适配说明（版本升级时参考）
├── LICENSE                MIT（含上游署名）
└── LICENSE.upstream       上游原始许可证
```

## 常见问题

**Q：双击没反应 / 一闪而过？**
用命令行运行以查看输出：

```bat
python inject_windows.py --install
```

**Q：提示 "app.asar is still locked"？**
ZCode 没完全退出。注意托盘图标也要退出，或等几秒后重试。

**Q：按钮不出现？**
先跑 `bin\status.cmd` 确认「已注入」。若已注入仍看不到，可能是官方改了按钮结构——
按 F12 看控制台是否有 `[ZCode-Model-Puller]` 日志。

**Q：会被官方判定为篡改吗？**
这是本地修改客户端资源，和上游 macOS 版原理相同。若介意，可随时 `rollback`。

## 致谢与许可

- UI 与核心逻辑来自 [HHQ-666/zcode-model-puller](https://github.com/HHQ-666/zcode-model-puller)（MIT）
- 本项目同样以 MIT 发布，见 [LICENSE](LICENSE)

非官方项目，与 ZCode / 智谱官方无关。
