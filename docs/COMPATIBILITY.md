# 注入锚点与兼容性说明

ZCode 每次升级都可能改变压缩产物的结构。本项目不写死变量名，而是**动态推导**锚点。
下面是当前适配的目标，以及升级后如何排查。

## 当前已验证环境

| 项目 | 值 |
| --- | --- |
| ZCode 版本 | 4.2.1 (`@zcode/desktop`) |
| 平台 | Windows 11 x64 |
| `package.json` `type` | `module`（main 为 ESM） |
| Electron fuse `EnableEmbeddedAsarIntegrityValidation` | **disabled**（因此重打包不会拒载） |
| Electron fuse `OnlyLoadAppFromAsar` | disabled |
| 界面语言 | `zh-CN` |

> 如果 `EmbeddedAsarIntegrityValidation` 在某个版本被启用，注入会失败（ZCode 拒绝加载被改过的包）。
> 可用 `--build-only` 先构建并校验，不要直接安装。

## 注入点

### 1. main 进程：IPC 处理器

`out/main/index.js` 中定位：

```js
<ipcMainVar>.handle(<E>.SaveMcpToUserDirectory
```

- 通过 `import{... ipcMain as oe ...}from"electron"` 确认 `oe` 就是 `ipcMain`（当前版本）
- 在该调用**之前**插入 3 个处理器：

| channel | 作用 |
| --- | --- |
| `zcode:puller:read-provider-config` | 读 `~/.zcode/v2/provider_config.json` |
| `zcode:puller:write-provider-config` | 原子写入（tmp + rename + chmod 0600） |
| `zcode:puller:fetch-models-from-url` | 主进程代理 HTTP 请求，绕开 CORS |

### 2. preload：桥接方法

`out/preload/index.cjs` 中定位：

```js
<electronVar>.contextBridge.exposeInMainWorld("zcode",{
```

在该对象**开头**插入三个方法，命名需与 `zcode-model-puller.js` 的调用一致：

```js
readProviderConfigFile: s(() => ipcRenderer.invoke("..."), "readProviderConfigFile"),
writeProviderConfigFile: s((t) => ipcRenderer.invoke("...", t), "writeProviderConfigFile"),
fetchModelsFromUrl: s((t, n) => ipcRenderer.invoke("...", { baseUrl: t, apiKey: n }), "fetchModelsFromUrl"),
```

也用到了产物里的 `s()` 命名辅助函数（`var s=(t,n)=>By(t,"name",...)`），
缺失时 `patch_preload` 会直接拒绝，避免注入出类型错误的代码。

### 3. renderer：入口

`out/renderer/index.html` 的 `</body>` 前插入：

```html
<script type="module" src="./zcode-model-puller.js"></script>
```

前提：页面**没有 CSP meta**（当前版本确实没有）。若日后加了 CSP，需要把脚本改成内联或加 nonce。

### 4. 前端按钮定位（`zcode-model-puller.js`，上游代码）

注入脚本靠 DOM 匹配找「添加模型」按钮：

```js
document.querySelector('[data-testid="Goe"]')
  ?? [...document.querySelectorAll("button")].find(b => b.textContent.includes("添加模型"))
```

- 当前版本 `data-testid="Goe"` 已不存在，走的是**文本匹配**
- 界面语言必须是中文（`uiLocale: zh-CN`），否则匹配不到

## 升级后排查清单

1. 跑 `bin\status.cmd` 看「版本」与「注入状态」
2. 重新安装：`python inject_windows.py --install`
3. 若报「锚点缺失」，按上文找到新版对应位置，更新 `inject_windows.py` 中：
   - `patch_main()` 的正则 `SaveMcpToUserDirectory`
   - `patch_preload()` 的 `exposeInMainWorld("zcode",{`
   - `patch_html()` 的 `</body>`
4. 若锚点都在但按钮不出现，检查 `zcode-model-puller.js` 里的按钮文本匹配

## 为什么用「追加式」改写而非整包重打包

asar 格式：`8 字节头 + header pickle + 连续 payload`，每个文件条目记录 `offset`（相对 payload 起点）
与 `integrity`（SHA256 全量 + 4MB 分块）。

只要**只追加**新数据到 payload 末尾、更新对应条目的 `offset`/`size`/`integrity`，
其余条目完全不受影响——既不用重排既有文件，也不会误伤必须保持解包的 `.node`/`.dll`/`.exe`。

注意：`os.replace` 不支持跨盘移动（WinError 18），所以补丁包必须写在 `app.asar` **同一个卷**上
（本项目写在 `resources\` 目录内）。
