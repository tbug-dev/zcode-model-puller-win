#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZCode「自动拉取模型」按钮注入器 — Windows 版

与上游 HHQ-666/zcode-model-puller 的区别：
  * 路径全部改为 Windows 布局（ZCode.exe 同级的 resources/），不再写死 /Applications
  * 不使用 fcntl（Windows 无此模块），改用独占文件锁模拟
  * 不再整包解压 + npx repack：只在 asar 末尾追加重写后的 3 个文件并增补 1 个新文件，
    其余 3.1 万个文件（含 17 个必须保持 unpacked 的原生模块）逐字节不动
  * 修正上游 --unpack 通配符漏掉 *.exe 的问题（node-pty 的 OpenConsole.exe 等保持解包）

用法：
  python inject_windows.py --build-only   只构建 patched 包到工作目录，不动现有安装
  python inject_windows.py --install      构建并替换（要求 ZCode 已完全退出）
  python inject_windows.py --restore      从备份还原原版 app.asar
  python inject_windows.py --status       查看当前状态
"""

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASAR_FILENAME = "app.asar"
MARKER_JS = "zcode-model-puller.js"

IPC_READ = "zcode:puller:read-provider-config"
IPC_WRITE = "zcode:puller:write-provider-config"
IPC_FETCH = "zcode:puller:fetch-models-from-url"

ENTRY_HTML = "out/renderer/index.html"
ENTRY_PRELOAD = "out/preload/index.cjs"
ENTRY_MAIN = "out/main/index.js"
ENTRY_PULLER = "out/renderer/" + MARKER_JS


# ---------------------------------------------------------------- asar 读写
class Asar:
    """只读访问 + 追加式改写 asar，避免整包重打包。"""

    def __init__(self, path: Path):
        self.path = path
        self.fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
        size_head = os.read(self.fd, 8)
        if len(size_head) != 8:
            raise ValueError("asar 头部不完整")
        self.header_size = int.from_bytes(size_head[4:8], "little")
        header_buf = os.read(self.fd, self.header_size)
        if len(header_buf) != self.header_size:
            raise ValueError("asar 头部读取失败")
        str_len = int.from_bytes(header_buf[4:8], "little")
        self.header = json.loads(header_buf[8:8 + str_len].decode("utf-8"))
        self.base = 8 + self.header_size
        self.filesize = self.path.stat().st_size

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    def resolve(self, rel: str):
        node = self.header
        parts = rel.split("/")
        for part in parts[:-1]:
            node = node.get("files", {}).get(part)
            if node is None:
                return None
        return node.get("files", {}).get(parts[-1])

    def read(self, rel: str) -> bytes:
        entry = self.resolve(rel)
        if entry is None:
            raise KeyError(f"存档中不存在: {rel}")
        if entry.get("unpacked"):
            raise ValueError(f"{rel} 标记为 unpacked，不在包体内")
        length = int(entry["size"])
        offset = self.base + int(entry["offset"])
        chunk = os.pread(self.fd, length, offset) if hasattr(os, "pread") else self._read_at(offset, length)
        if len(chunk) != length:
            raise IOError(f"读取 {rel} 长度不符（{len(chunk)} != {length}）")
        return chunk

    def _read_at(self, offset: int, length: int) -> bytes:
        os.lseek(self.fd, offset, os.SEEK_SET)
        out = bytearray()
        while len(out) < length:
            chunk = os.read(self.fd, length - len(out))
            if not chunk:
                break
            out.extend(chunk)
        return bytes(out)

    def flatten(self) -> dict:
        out = {}

        def walk(node, prefix=""):
            for name, entry in node.get("files", {}).items():
                p = f"{prefix}/{name}" if prefix else name
                if "files" in entry:
                    walk(entry, p)
                else:
                    out[p] = entry

        walk(self.header)
        return out


def align4(n: int) -> int:
    return n + ((4 - (n % 4)) % 4)


def pickle_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    payload = align4(4 + len(raw))
    buf = bytearray(4 + payload)  # 尾部自动零填充
    buf[0:4] = payload.to_bytes(4, "little")
    buf[4:8] = len(raw).to_bytes(4, "little")
    buf[8:8 + len(raw)] = raw
    return bytes(buf)


def pickle_uint32(value: int) -> bytes:
    return (4).to_bytes(4, "little") + int(value).to_bytes(4, "little")


def integrity_of(data: bytes) -> dict:
    import hashlib

    block = 4 * 1024 * 1024
    blocks = [hashlib.sha256(data[i:i + block]).hexdigest() for i in range(0, len(data), block)]
    if not blocks:
        blocks = [hashlib.sha256(data).hexdigest()]
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": block,
        "blocks": blocks,
    }


# ---------------------------------------------------------------- 补丁构造
def patch_preload(original: str) -> str:
    anchor = '.contextBridge.exposeInMainWorld("zcode",{'
    if "readProviderConfigFile" in original:
        raise RuntimeError("preload 已注入过")
    if anchor not in original:
        raise RuntimeError("preload 锚点缺失")
    if 'var s=(t,n)=>By(t,"name"' not in original:
        raise RuntimeError("preload 的 s() 命名辅助函数缺失，注入后类型校验会失败")
    snippet = (
        f'readProviderConfigFile:s(()=>y.ipcRenderer.invoke("{IPC_READ}"),"readProviderConfigFile"),'
        f'writeProviderConfigFile:s(t=>y.ipcRenderer.invoke("{IPC_WRITE}",t),"writeProviderConfigFile"),'
        f'fetchModelsFromUrl:s((t,n)=>y.ipcRenderer.invoke("{IPC_FETCH}",{{baseUrl:t,apiKey:n}}),"fetchModelsFromUrl"),'
    )
    return original.replace(anchor, anchor + snippet, 1)


def patch_main(original: str) -> str:
    import re

    if IPC_READ in original:
        raise RuntimeError("main 已注入过")
    m = re.search(r"([A-Za-z_$][\w$]*)\.handle\(([A-Za-z_$][\w$]*)\.SaveMcpToUserDirectory", original)
    if not m:
        raise RuntimeError("main 的 SaveMcpToUserDirectory 锚点缺失")
    ipc_var = m.group(1)

    # 配置路径必须跟着 ZCode 的真实数据目录走：ZCode 用 ZCODE_DATA_BASE_DIR
    # 覆盖数据根目录（迁移过数据目录的机器上 ~/.zcode 只是旧残留）。写死 homedir
    # 会读写错文件，界面里看不到任何已配置供应商。
    # 首段必须延续上面那条 `let ...=...` 声明（逗号分隔的声明符），
    # 不能另起 `let`，否则会变成 "...,let x" 的非法语句。
    # 块内单句必须带分号，否则 `file=c}catch` 会被当成表达式续接而报错。
    resolve_cfg = (
        'env=(process.env.ZCODE_DATA_BASE_DIR||"").trim(),file=null;'
        'if(env){let c=p.join(env,".zcode","v2","provider_config.json");'
        'try{if(f.existsSync(c))file=c;}catch{}}'
        'if(!file)file=p.join(o.homedir(),".zcode","v2","provider_config.json");'
    )

    read_h = (
        f'{ipc_var}.handle("{IPC_READ}",async()=>{{try{{let{{default:f}}=await import("node:fs"),'
        '{default:p}=await import("node:path"),{default:o}=await import("node:os"),'
        + resolve_cfg +
        "return{success:!0,data:JSON.parse(f.readFileSync(file,\"utf-8\")),path:file}}"
        "catch(e){return{success:!1,error:String(e)}}}),"
    )
    write_h = (
        f'{ipc_var}.handle("{IPC_WRITE}",async(e,d)=>{{try{{let{{default:f}}=await import("node:fs"),'
        '{default:p}=await import("node:path"),{default:o}=await import("node:os"),'
        + resolve_cfg +
        'try{f.mkdirSync(p.dirname(file),{recursive:!0})}catch{}'
        'let tmp=file+".puller.tmp";'
        'f.writeFileSync(tmp,JSON.stringify(d,null,2),"utf-8");'
        "try{f.chmodSync(tmp,384)}catch{}f.renameSync(tmp,file);return{success:!0,path:file}}"
        "catch(e){return{success:!1,error:String(e)}}}),"
    )
    fetch_h = FETCH_HANDLER.replace("@IPC@", ipc_var).replace("@CHANNEL@", IPC_FETCH)
    return original.replace(m.group(0), read_h + write_h + fetch_h + m.group(0), 1)


FETCH_HANDLER = r"""
@IPC@.handle("@CHANNEL@",async(e,{baseUrl:u,apiKey:k})=>{try{
let{default:ht}=await import("node:https"),{default:h}=await import("node:http");
let clean=(u||"").trim().replace(/\/+$/,""),key=(k||"").trim(),candidates=[];
if(/[^\x20-\x7e]/.test(key))return{success:!1,error:"界面上的 API Key 是掩码回显，不是真实密钥；请确认该供应商已保存后重试"};
if(clean.endsWith("/v1")){candidates.push(clean+"/models");candidates.push(clean.replace(/\/v1$/,"")+"/models")}
else{candidates.push(clean+"/v1/models");candidates.push(clean+"/models")}
if(clean.endsWith("/api")){candidates.unshift(clean+"/v1/models")}
let stripped=clean.replace(/\/(?:anthropic|chat\/completions|messages)$/,"");
if(stripped!==clean){
if(stripped.endsWith("/v1")){candidates.push(stripped+"/models");candidates.push(stripped.replace(/\/v1$/,"")+"/models")}
else{candidates.push(stripped+"/v1/models");candidates.push(stripped+"/models")}}
candidates=[...new Set(candidates)];
let diag=[];
for(let cur of candidates){
let out=await new Promise(resolve=>{
let mod=cur.startsWith("https:")?ht:h;
let req=mod.request(cur,{method:"GET",headers:{"User-Agent":"ZCode","Accept":"application/json",...key?{Authorization:"Bearer "+key,"x-api-key":key}:{}},timeout:8000},r=>{
let b="";r.on("data",c=>b+=c);r.on("end",()=>{
if(r.statusCode>=200&&r.statusCode<300){
try{let j=JSON.parse(b),l=Array.isArray(j)?j:Array.isArray(j.data)?j.data:Array.isArray(j.models)?j.models:[],ids=[];
for(let it of l){let id=typeof it=="string"?it.trim():(it.id||it.name||"").trim();if(id&&!ids.includes(id))ids.push(id)}
return resolve(ids.length>0?{success:!0,models:ids}:{fail:"HTTP "+r.statusCode+" 但未解析到模型"})}
catch(err){return resolve({fail:"HTTP "+r.statusCode+" 响应不是 JSON"})}}
let msg="";
try{let j=JSON.parse(b);msg=(j&&((j.error&&(j.error.message||j.error))||j.message))||""}catch(err){msg=b.replace(/<[^>]*>/g," ").replace(/\s+/g," ").trim()}
return resolve({fail:"HTTP "+r.statusCode+(msg?" "+String(msg).slice(0,120):"")})})});
req.on("error",err=>resolve({fail:String((err&&(err.code||err.message))||err)}));
req.on("timeout",()=>{req.destroy();resolve({fail:"请求超时(8s)"})});
req.end()});
if(out&&out.success)return out;
diag.push(cur.replace(/^https?:\/\//,"")+" → "+((out&&out.fail)||"未知失败"))}
let extra="";
if(/deepseek\.com/i.test(clean)&&/\/anthropic/i.test(clean)){extra="\n💡 提示：DeepSeek 官方 API 为 OpenAI 兼容格式，Base URL 请填写 https://api.deepseek.com（无需 /anthropic 后缀）"}
return{success:!1,error:"未能获取到模型列表（Base URL: "+clean+"，API Key: "+(key?key.length+" 字符":"未读取到")+"）\n"+diag.join("\n")+extra}
}catch(e){return{success:!1,error:String(e)}}}),
"""


def patch_html(original: str) -> str:
    tag = '<script type="module" src="./zcode-model-puller.js"></script>'
    if MARKER_JS in original:
        raise RuntimeError("index.html 已注入过")
    if "</body>" not in original:
        raise RuntimeError("index.html 缺少 </body> 锚点")
    return original.replace("</body>", f"  {tag}\n  </body>", 1)


def build_patched(asar_path: Path, puller_js: Path, out_path: Path) -> dict:
    arc = Asar(asar_path)
    try:
        files = arc.flatten()
        for rel in (ENTRY_HTML, ENTRY_PRELOAD, ENTRY_MAIN):
            if rel not in files:
                raise RuntimeError(f"存档缺少必需文件: {rel}")

        html_new = patch_html(arc.read(ENTRY_HTML).decode("utf-8"))
        preload_new = patch_preload(arc.read(ENTRY_PRELOAD).decode("utf-8"))
        main_new = patch_main(arc.read(ENTRY_MAIN).decode("utf-8"))
        puller_bytes = puller_js.read_bytes()

        payload_end = arc.filesize - arc.base
        additions = [
            (ENTRY_PULLER, puller_bytes),
            (ENTRY_HTML, html_new.encode("utf-8")),
            (ENTRY_PRELOAD, preload_new.encode("utf-8")),
            (ENTRY_MAIN, main_new.encode("utf-8")),
        ]

        placed = []
        cursor = payload_end
        for rel, blob in additions:
            placed.append((rel, blob, cursor))
            cursor += len(blob)
        new_payload_end = cursor

        header = json.loads(json.dumps(arc.header))
        root = {"files": header["files"]}

        def set_entry(rel, blob, offset):
            node = root
            parts = rel.split("/")
            for part in parts[:-1]:
                node = node["files"][part]
            node["files"][parts[-1]] = {
                "size": len(blob),
                "offset": str(offset),
                "integrity": integrity_of(blob),
            }

        for rel, blob, offset in placed:
            set_entry(rel, blob, offset)

        header_buf = pickle_string(json.dumps(header, ensure_ascii=False, separators=(",", ":")))
        size_buf = pickle_uint32(len(header_buf))

        tmp = out_path.with_suffix(out_path.suffix + ".writing")
        if tmp.exists():
            tmp.unlink()
        with open(tmp, "wb") as out:
            out.write(size_buf)
            out.write(header_buf)
            remaining = payload_end
            pos = 0
            chunk = 8 * 1024 * 1024
            while pos < remaining:
                n = min(chunk, remaining - pos)
                out.write(arc._read_at(arc.base + pos, n))
                pos += n
            for _rel, blob, _off in placed:
                out.write(blob)
        os.replace(tmp, out_path)

        return {
            "old_base": arc.base,
            "new_base": len(size_buf) + len(header_buf),
            "old_payload_end": payload_end,
            "new_payload_end": new_payload_end,
            "files_written": [{"path": r, "size": len(b), "offset": o} for r, b, o in placed],
        }
    finally:
        arc.close()


def verify_patched(patched: Path, expected_unpacked: int) -> list:
    """结构与内容校验；返回问题列表（空表示通过）。"""
    problems = []
    arc = Asar(patched)
    try:
        files = arc.flatten()
        for rel in (ENTRY_PULLER, ENTRY_HTML, ENTRY_PRELOAD, ENTRY_MAIN):
            if rel not in files:
                problems.append(f"缺少 {rel}")

        html = arc.read(ENTRY_HTML).decode("utf-8")
        if MARKER_JS not in html:
            problems.append("index.html 未包含脚本入口")

        preload = arc.read(ENTRY_PRELOAD).decode("utf-8")
        if "readProviderConfigFile" not in preload:
            problems.append("preload 未包含桥接方法")

        main = arc.read(ENTRY_MAIN).decode("utf-8")
        if IPC_READ not in main:
            problems.append("main 未包含 IPC 处理器")

        unpacked = [p for p, e in files.items() if e.get("unpacked")]
        if len(unpacked) != expected_unpacked:
            problems.append(f"unpacked 条目数变化: {len(unpacked)} != {expected_unpacked}")

        # 全量完整性校验
        import hashlib

        bad = 0
        for rel, entry in files.items():
            if entry.get("unpacked") or "offset" not in entry:
                continue
            integ = entry.get("integrity") or {}
            if integ.get("algorithm") != "SHA256":
                continue
            blob = arc.read(rel)
            if hashlib.sha256(blob).hexdigest() != integ.get("hash"):
                bad += 1
                if bad <= 3:
                    problems.append(f"完整性不匹配: {rel}")
        if bad:
            problems.append(f"共 {bad} 个文件完整性不匹配")
    finally:
        arc.close()
    return problems


def count_unpacked(asar_path: Path) -> int:
    arc = Asar(asar_path)
    try:
        return sum(1 for e in arc.flatten().values() if e.get("unpacked"))
    finally:
        arc.close()


def is_injected(asar_path: Path) -> bool:
    try:
        arc = Asar(asar_path)
    except Exception:
        return False
    try:
        return ENTRY_PULLER in arc.flatten()
    finally:
        arc.close()


def same_file(a: Path, b: Path) -> bool:
    """判断两个 asar 是否一致（先比大小，再比内容摘要），用于发现 ZCode 升级。"""
    import hashlib

    try:
        if a.stat().st_size != b.stat().st_size:
            return False
    except OSError:
        return False

    def digest(path: Path, chunk: int = 8 * 1024 * 1024) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(chunk), b""):
                h.update(block)
        return h.hexdigest()

    return digest(a) == digest(b)


# ---------------------------------------------------------------- 安装流程
def _registry_install_dirs() -> list:
    """从注册表卸载项里找 ZCode 的安装位置（覆盖自定义安装目录）。"""
    roots = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    found = []
    try:
        import winreg
    except ImportError:
        return found

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in roots:
            try:
                with winreg.OpenKey(hive, sub) as base:
                    count = winreg.QueryInfoKey(base)[0]
                    for i in range(count):
                        try:
                            name = winreg.EnumKey(base, i)
                        except OSError:
                            continue
                        if "zcode" not in name.lower():
                            continue
                        try:
                            with winreg.OpenKey(base, name) as item:
                                for value in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                    try:
                                        raw = winreg.QueryValueEx(item, value)[0]
                                    except OSError:
                                        continue
                                    if not raw:
                                        continue
                                    candidate = raw.strip().strip('"').split('"')[0].split(",")[0]
                                    p = Path(candidate)
                                    if p.suffix.lower() == ".exe":
                                        p = p.parent
                                    if (p / "resources" / ASAR_FILENAME).exists():
                                        found.append(p)
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def _shortcut_install_dirs() -> list:
    """从开始菜单/桌面的 .lnk 快捷方式解析目标目录。"""
    found = []
    dirs = []
    for env in ("APPDATA", "ProgramData"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        dirs.append(Path(user_profile) / "Desktop")
        dirs.append(Path(user_profile) / "OneDrive" / "Desktop")

    try:
        import subprocess

        for d in dirs:
            if not d.exists():
                continue
            for lnk in d.rglob("*.lnk"):
                if "zcode" not in lnk.name.lower():
                    continue
                ps = (
                    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('"
                    + str(lnk).replace("'", "''")
                    + "'); if($s.TargetPath){$s.TargetPath}"
                )
                try:
                    out = subprocess.run(
                        ["powershell", "-NoProfile", "-Command", ps],
                        capture_output=True, text=True, timeout=15,
                    ).stdout.strip()
                except Exception:
                    continue
                if not out:
                    continue
                p = Path(out)
                if p.suffix.lower() == ".exe":
                    p = p.parent
                if (p / "resources" / ASAR_FILENAME).exists():
                    found.append(p)
    except Exception:
        pass
    return found


def find_install_root(explicit: str | None) -> Path:
    if explicit:
        root = Path(explicit)
        if not (root / "resources" / ASAR_FILENAME).exists():
            raise SystemExit(f"❌ 指定目录下没有 resources/{ASAR_FILENAME}: {root}")
        return root

    candidates = []
    for env in ("ZCODE_INSTALL_DIR", "ZCODE_HOME"):
        if os.environ.get(env):
            candidates.append(Path(os.environ[env]))

    # 常见安装位置（按可能性排序）
    for base in (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA") and Path(os.environ["LOCALAPPDATA"]) / "Programs",
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("APPDATA"),
    ):
        if base:
            b = Path(base)
            candidates.append(b / "ZCode")
            candidates.append(b)

    # 用户把客户端放在非系统盘时，扫描各盘根目录下的常见目录名
    for drive_letter in "CDEFGH":
        for name in ("ZCode", "ZCode-desktop", "zcode"):
            candidates.append(Path(f"{drive_letter}:\\{name}"))

    candidates += _registry_install_dirs()
    candidates += _shortcut_install_dirs()

    seen = set()
    for root in candidates:
        try:
            key = str(root.resolve()).lower()
        except OSError:
            key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        if (root / "resources" / ASAR_FILENAME).exists():
            return root

    raise SystemExit(
        "❌ 未能定位 ZCode 安装目录。\n"
        "   请用 --zcode-dir 指定 ZCode.exe 所在的目录，例如：\n"
        '   python inject_windows.py --install --zcode-dir "D:\\ZCode"'
    )


def zcode_running() -> list:
    """返回占用 app.asar 的进程列表（用重命名探测，最可靠）。"""
    running = []
    out = shutil.which("tasklist")
    if out:
        try:
            import subprocess

            r = subprocess.run(["tasklist", "/fi", "imagename eq ZCode.exe", "/nh"],
                               capture_output=True, text=True, timeout=30)
            running = [ln for ln in r.stdout.splitlines() if "ZCode.exe" in ln]
        except Exception:
            running = []
    return running


def can_replace(asar_path: Path) -> tuple:
    """探测 app.asar 是否可独占打开（等价于能否替换）。

    用 CreateFileW 申请 dwShareMode=0 的句柄：只读探测，不移动/不修改文件，
    比"先重命名再改回"安全（后者若中途中断会让 app.asar 消失）。
    """
    if os.name != "nt":
        return True, ""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CreateFileW = k32.CreateFileW
    CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    CreateFileW.restype = wintypes.HANDLE
    CloseHandle = k32.CloseHandle
    CloseHandle.argtypes = [wintypes.HANDLE]

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    ERROR_SHARING_VIOLATION = 32
    ERROR_LOCK_VIOLATION = 33

    handle = CreateFileW(
        str(asar_path), GENERIC_READ | GENERIC_WRITE, 0, None,
        OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None,
    )
    invalid = wintypes.HANDLE(-1).value
    if handle in (invalid, None):
        err = ctypes.get_last_error()
        if err in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION):
            return False, "文件被其他进程占用 (WinError 32/33)"
        return False, f"无法打开文件 (WinError {err})"
    CloseHandle(handle)
    return True, ""


def do_install(args) -> int:
    root = find_install_root(args.zcode_dir)
    resources = root / "resources"
    asar = resources / ASAR_FILENAME

    if not args.force:
        # 只以"目标 app.asar 是否被占用"为准。
        # 不依据系统里是否有 ZCode 进程——那可能是另一个安装目录的实例，
        # 与本目标无关（例如测试副本、或用户同时装了两个版本）。
        ok, err = can_replace(asar)
        if not ok:
            print("❌ app.asar 被占用，无法替换。")
            print(f"   原因: {err}")
            print("   请完全退出 ZCode（托盘图标也要退出）后重试。")
            if zcode_running():
                print(f"   当前有 {len(zcode_running())} 个 ZCode 进程在运行")
            return 2

    print(f"📂 安装目录: {root}")
    backup = resources / (ASAR_FILENAME + ".original.bak")

    # 备份策略：
    #  - 当前 app.asar 未注入 => 它是官方原版。若备份不存在或与它不一致（说明 ZCode
    #    升级过），就用它重建备份，否则后续 restore 会把 ZCode 降级回旧版本。
    #  - 当前 app.asar 已注入 => 备份才是真正的原版，必须保留，不能覆盖。
    if not is_injected(asar):
        if not backup.exists():
            print("📦 正在备份原版 app.asar ...")
            shutil.copy2(asar, backup)
            print(f"  ✅ {backup}")
        elif not same_file(asar, backup):
            print("📦 检测到 ZCode 已升级（app.asar 与旧备份不同），正在更新原版备份 ...")
            retired = resources / f"{ASAR_FILENAME}.oldversion.bak"
            try:
                if retired.exists():
                    retired.unlink()
                os.replace(backup, retired)
                print(f"  ℹ️ 旧备份已另存: {retired}")
            except OSError as e:
                print(f"  ⚠️ 旧备份无法另存（{e}），将直接覆盖")
            shutil.copy2(asar, backup)
            print(f"  ✅ 已更新备份: {backup}")
        else:
            print(f"  ℹ️ 已存在备份且与当前版本一致: {backup}")
    elif backup.exists():
        print(f"  ℹ️ 已存在备份（保留原版）: {backup}")
    else:
        print(f"❌ 当前 app.asar 已注入但找不到原版备份: {backup}")
        print("   无法安全重建，请先从官方安装包重新获取 app.asar。")
        return 1

    expected_unpacked = count_unpacked(asar)
    puller_js = HERE / "zcode-model-puller.js"
    if not puller_js.exists():
        print(f"❌ 找不到注入脚本: {puller_js}")
        return 1

    # 已注入过时，从原版备份重建，避免在已打补丁的包上二次注入
    source = asar
    if is_injected(asar):
        print("ℹ️ 当前 app.asar 已注入过，将从原版备份重新构建")
        if not backup.exists():
            print(f"❌ 未找到原版备份，无法重建: {backup}")
            return 1
        source = backup

    # 构建产物必须放在与 app.asar 同一个卷上：os.replace 跨盘会失败（WinError 18）
    patched = resources / (ASAR_FILENAME + ".puller.new")
    print("🔧 正在构建 patched 包（追加式，不重打包）...")
    try:
        info = build_patched(source, puller_js, patched)
    except Exception as e:
        print(f"❌ 构建失败: {type(e).__name__}: {e}")
        return 1
    print(f"  ✅ 已写入 {patched} ({patched.stat().st_size:,} 字节)")

    print("🔍 校验 patched 包...")
    problems = verify_patched(patched, expected_unpacked)
    if problems:
        print("❌ 校验失败，已放弃替换（原文件未改动）：")
        for p in problems:
            print("   -", p)
        return 1
    print("  ✅ 结构与完整性校验通过")

    print("🔁 正在替换 app.asar ...")
    try:
        os.replace(patched, asar)
    except OSError as e:
        print(f"❌ 替换失败: {type(e).__name__}: {e}")
        print(f"   未写入的补丁包已保留在 {patched}，可手动处理")
        return 1
    try:
        with open(HERE / "install-record.json", "w", encoding="utf-8") as f:
            json.dump({
                "installed_at": datetime.now().isoformat(timespec="seconds"),
                "install_root": str(root),
                "backup": str(backup),
                "patched_size": asar.stat().st_size,
            }, f, ensure_ascii=False, indent=2)
    except Exception:
        pass  # 记录失败不影响功能

    print("\n🎉 注入完成！请重新打开 ZCode，进入「设置 → 模型设置 → 自定义供应商」，")
    print("   在「添加模型」右侧即可看到「⚡️ 自动拉取模型」按钮。")
    return 0


def app_version(asar_path: Path) -> str:
    """读取 asar 内 package.json 的版本号；失败返回空串。"""
    try:
        arc = Asar(asar_path)
    except Exception:
        return ""
    try:
        import json as _json

        pkg = _json.loads(arc.read("package.json").decode("utf-8"))
        return str(pkg.get("version") or "")
    except Exception:
        return ""
    finally:
        arc.close()


def do_restore(args) -> int:
    root = find_install_root(args.zcode_dir)
    resources = root / "resources"
    asar = resources / ASAR_FILENAME
    backup = resources / (ASAR_FILENAME + ".original.bak")
    if not backup.exists():
        print(f"❌ 找不到备份: {backup}")
        return 1

    # 安全检查：当前包已注入时，备份必定同版本；若当前包未注入却与备份不同，
    # 说明 ZCode 已升级，此时还原会把客户端降级回旧版本（exe 与 unpacked 都是新的，
    # 很可能无法启动）。这种情况只提示，不强做。
    if not is_injected(asar) and not same_file(asar, backup):
        cur_ver = app_version(asar) or "未知"
        bak_ver = app_version(backup) or "未知"
        print("⚠️ 当前 app.asar 看起来是新的官方版本（未注入），与备份不一致：")
        print(f"   当前版本: {cur_ver}    备份版本: {bak_ver}")
        print("   还原会把它降级到备份版本，可能导致 ZCode 无法启动。")
        if not args.force:
            print("   已跳过。若确实要强行还原，请加 --force。")
            return 3

    ok, err = can_replace(asar)
    if not ok and not args.force:
        print(f"❌ app.asar 正被占用，请先完全退出 ZCode（{err}）")
        return 2
    shutil.copy2(backup, asar)
    print(f"🎉 已还原原版 app.asar: {asar}")
    print("💡 请重新打开 ZCode。")
    return 0


def do_status(args) -> int:
    root = find_install_root(args.zcode_dir)
    resources = root / "resources"
    asar = resources / ASAR_FILENAME
    backup = resources / (ASAR_FILENAME + ".original.bak")
    print(f"安装目录: {root}")
    print(f"app.asar : {asar} ({asar.stat().st_size:,} 字节)")
    print(f"版本     : {app_version(asar) or '未知'}")
    if backup.exists():
        bak_ver = app_version(backup) or "未知"
        print(f"备份     : ✅ {backup}  (版本 {bak_ver})")
    else:
        print("备份     : ❌ 无")
    print(f"注入状态 : {'✅ 已注入' if is_injected(asar) else '❌ 未注入（原版）'}")
    procs = zcode_running()
    print(f"运行中   : {len(procs)} 个 ZCode 进程")
    return 0


def do_build_only(args) -> int:
    root = find_install_root(args.zcode_dir)
    resources = root / "resources"
    asar = resources / ASAR_FILENAME
    backup = resources / (ASAR_FILENAME + ".original.bak")
    source = asar
    if is_injected(asar):
        source = backup if backup.exists() else asar
    # 与 app.asar 同卷，避免后续 move 跨盘失败
    patched = resources / (ASAR_FILENAME + ".puller.new")
    expected = count_unpacked(source)
    info = build_patched(source, HERE / "zcode-model-puller.js", patched)
    problems = verify_patched(patched, expected)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if problems:
        print("❌ 校验问题:", problems)
        return 1
    print(f"✅ 构建完成并通过校验: {patched}")
    return 0


def do_print_exe(args) -> int:
    """输出 ZCode.exe 的完整路径，供 .cmd/.vbs 复用，避免各自硬编码目录。"""
    root = find_install_root(args.zcode_dir)
    exe = root / "ZCode.exe"
    print(str(exe) if exe.exists() else str(root))
    return 0


def do_print_asar(args) -> int:
    """输出 app.asar 的完整路径（供无交互安装脚本探测文件锁用）。"""
    root = find_install_root(args.zcode_dir)
    print(str(root / "resources" / ASAR_FILENAME))
    return 0


def main() -> int:
    # Windows 控制台默认 GBK，打印 emoji 会抛 UnicodeEncodeError；统一改 UTF-8 并用 replace 兜底
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="ZCode 自动拉取模型按钮注入器（Windows）")
    ap.add_argument("--zcode-dir", default=None, help="包含 ZCode.exe 的目录")
    ap.add_argument("--force", action="store_true", help="跳过占用检查 / 强制还原")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--install", action="store_true")
    g.add_argument("--restore", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--build-only", action="store_true")
    g.add_argument("--print-exe", action="store_true", help="仅输出 ZCode.exe 路径")
    g.add_argument("--print-asar", action="store_true", help="仅输出 app.asar 路径")
    args = ap.parse_args()

    if args.install:
        return do_install(args)
    if args.restore:
        return do_restore(args)
    if args.status:
        return do_status(args)
    if args.build_only:
        return do_build_only(args)
    if args.print_exe:
        return do_print_exe(args)
    if args.print_asar:
        return do_print_asar(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
