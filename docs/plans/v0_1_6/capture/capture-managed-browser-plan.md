# 抓包托管浏览器（发射器模式）方案

> 来源讨论：[CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION §2.4/§3](../../../discussions/CAPTURE_PROXY_AND_AGENT_HOOK_DISCUSSION.md)（发射器模式为入口侧近期项，§3 生命周期与异常操作清单）
> 前置方案：[capture-consumer-seam-plan](capture-consumer-seam-plan.md) / [capture-micro-batch-plan](capture-micro-batch-plan.md)（已落地；本方案不触碰录制数据面）
> 范围定位：抓包系统演进落地序第 3 步——入口扩展第一个功能项，治「ZeroOmega 插件 + 手工 CA 证书」双摩擦点
> 范围收敛：托管浏览器说明页 html、`mode:local`、系统代理开关、反向代理、手动客户端 CA 一键引导、非模态三选通知（重开/结束/保持）均不在本次范围，后续单独立项或迭代

## 1. 背景与目标

现状抓包 = `regular` 正向代理 + 用户手工两步：装 ZeroOmega 插件把浏览器指到代理 + 手工把 mitmproxy CA 装进系统信任库。讨论 §2.3 结论：插件只是表面摩擦，**CA 才是结构性门槛**；发射器模式是唯一「连证书都免装」的路径——由 app 用 subprocess 拉起一个已配好代理、证书校验被精确豁免的独立 profile 浏览器。

Windows 上 Chrome/Edge 使用系统信任库 + Chrome Root Store，无 per-profile 证书库——「只给托管 profile 装证书」不存在，要装即 CurrentUser/LocalMachine 根存储全局生效。免装的唯一路径是命令行旗标豁免证书校验（§3 论证）。

目标：

1. `managed_browser` 开关开时，「启动抓包服务」自动拉起托管 Chrome/Edge：独立 profile、`--proxy-server` 指向本机端口、SPKI pin 免证书；
2. 托管浏览器是抓包会话的可拆卸客户端：关窗/强杀只是状态迁移，不丢会话，可一键重开；
3. 生命周期安全：Job Object 父死子陪葬 + 启动前孤儿清扫 + 停止抓包联动关闭；
4. 开关先行：默认关 = 现状行为零变化；稳定后翻默认、去开关常驻，迁移路径预留。

非目标：

- 托管浏览器说明页/首页 html（v1 直接打开默认页）；
- `mode:local` 按进程抓、系统代理开关、反向代理「边用边录」（其它入口项，另行立项）；
- 手动客户端路径的 CA 一键导出/安装引导（免装仅覆盖托管浏览器，BYO 客户端仍需装 CA——伴生项另行立项）;
- 浏览器退出时的非模态三选通知（重开/结束抓包/仅保持）——v1 用卡片状态文案 + 重开按钮；
- 引入 playwright-core 依赖（手搓 subprocess 已够，且省 ~35MB）。

## 2. 核心决策

| 决策 | 结论 | 理由 |
|---|---|---|
| 开关形态 | `managed_browser: bool`，默认 `false` | 托管浏览器与代理模式正交（未来 `mode:local` 亦可叠加托管浏览器），是叠加开关非互斥模式；bool 精确匹配「开关 → 翻默认 → 删开关」生命周期 |
| 开关落位 | 抓包配置弹窗（编辑菜单 → 编辑抓包配置） | 全部抓包设置的既有归宿；RUNNING 时菜单项禁用，天然防运行中改配置 |
| 浏览器探测序 | **Chrome → Edge → 降级** | 开发群体 Chrome 基数更大；Edge 为 Win10+ 必装保底，全无则降级提示；探测序只影响选谁，不影响覆盖面 |
| 免证书路径 | SPKI pin 优先，`--ignore-certificate-errors` 整旗兜底 | pin 精确豁免且不触发「不支持的命令行旗标」警告横幅（兼容性冒烟首验）；整旗触发横幅、豁免面过大，仅作 pin 计算失败/不可用的退路 |
| CA 来源 | `~/.mitmproxy/mitmproxy-ca-cert.cer`，ready 后读取 | CA 由 mitmproxy 子进程首启生成；`ready_event` 置位时文件必然已存在，无时序竞态 |
| profile 目录 | `{work_dir}/browser-profile/` | 持久保留登录态（录业务系统刚需）；work_dir 级隔离，换工作目录 = 换会话集；`server/` 已被 .gitignore 覆盖；Chrome 自动创建目录，无需预建 |
| 生命周期检测 | 只依赖进程存活（`proc.poll()`/`wait()`） | 绝不在浏览器内埋 hook（讨论 §3.2 红线）；关窗与任务管理器强杀同一条检测路径 |
| 父死陪葬 | Windows Job Object `KILL_ON_JOB_CLOSE`（pywin32 已在依赖树） | 根治「app 崩溃 → 孤儿浏览器指死代理」；默认含子进程 = 整树陪葬 |
| 浏览器退出语义 | 状态迁移非故障：「抓包中·浏览器已关」 | 浏览器是可拆卸客户端；卡片出重开入口，抓包照常（手机/手动客户端仍可发流量） |
| 实现路径 | 手搓 `subprocess.Popen`，不引 playwright-core | 核心几十行、零新依赖、无隐藏魔法；不愿为这点功能带 node driver |

## 3. 免证书机制论证

### 3.1 原理

`--ignore-certificate-errors-spki-list=sha256/{pin}` 让 Chromium 网络栈对「证书链中含指定 SPKI（公钥）指纹」的连接忽略证书错误。mitmproxy 握手时会把 `mitmproxy-ca-cert` 一并下发进证书链（客户端需要它建链），因此 pin 住 mitmproxy CA 的公钥 = 只放行被本工具劫持的流量，其它真实站点照常走完整证书校验。

该手法为 mitmproxy 官方文档写明路径（certs 章节 SPKI pin 用法），HTTP Toolkit 托管浏览器同款实现。

### 3.2 pin 计算与时序

```
# cryptography（mitmproxy 传递依赖，已在树）
cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
  → sha256 → base64 → "sha256/{b64}"
```

- CA 由 mitmproxy 子进程**首次启动**在 `~/.mitmproxy/` 生成（非装 app 时）；
- 托管浏览器在 `ready_event` 置位后才拉起 → CA 必然已存在 → 读取算 pin → 启动，**全程零安装动作**；
- pin 每次启动重算：用户删 `~/.mitmproxy` 导致 CA 重新生成也不会漂移。

### 3.3 两档旗标对比

| 旗标 | 豁免面 | 副作用 |
|---|---|---|
| `--ignore-certificate-errors-spki-list` | 仅链上含 pinned SPKI 的连接 | 无「不支持旗标」警告横幅（实测确认） |
| `--ignore-certificate-errors` | 所有证书错误全跳过 | Chrome 弹「不支持的命令行旗标，稳定性与安全性受损」横幅；豁免面过大 |

策略：`build_launch_cmd` 优先 pin 档；`compute_spki_pin` 异常（CA 缺失/解析失败）→ 回落整旗 + `APP_LOGGER.warning`，不阻塞拉起。

### 3.4 边界（诚实清单）

- 免装仅对托管浏览器生效；用户自带浏览器/手机等客户端走代理仍需装 CA（CA 一键引导另行立项）；
- `spki-list` 对最新版 Chrome/Edge 兼容性未在本项目实测——冒烟矩阵第一验证项，失效即回落整旗；
- HSTS 站点：证书错误豁免后理论上连同 STS 校验一起放行，需实测；
- 应用层自做 cert pinning 的客户端（浏览器流量中极少）天然不通，任何解 TLS 方案同死。

## 4. 新模块 `lib/managed_browser_lib.py`

放 `lib/` 依据：主进程侧资源管理逻辑（Popen + Job Object + 轮询），与 `download_lib`/`server_lib` 同类；不进 mitmproxy 子进程，录制数据面零接触。

### 4.1 API 面

```python
MANAGED_PROFILE_DIRNAME = 'browser-profile'

def get_profile_dir(work_dir: str) -> str: ...
  # {work_dir}/browser-profile/ 绝对路径

def is_managed_browser_enabled(work_dir: str) -> bool: ...
  # 读 {work_dir}/config/mitmproxy_config.json 的 managed_browser；
  # 严格 isinstance(bool) 校验，缺失/非法 → False（对齐 request_catch 校验惯例）

def detect_browser() -> Optional[str]: ...
  # Chrome → Edge 探测；注册表 App Paths（HKLM/HKCU 的
  # SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{chrome,msedge}.exe）
  # + 标准安装目录存在性检查；均未找到返回 None

def compute_spki_pin(ca_cert_path: str) -> str: ...
  # ~/.mitmproxy/mitmproxy-ca-cert.cer → "sha256/{b64}"

def build_launch_cmd(exe: str, port: int, profile_dir: str,
                     spki_pin: Optional[str]) -> List[str]: ...

def sweep_orphans(profile_dir: str) -> int: ...
  # psutil.process_iter(['cmdline']) 扫 cmdline 含 profile_dir 的残留进程
  # terminate；返回清理数（Job Object 的兜底，抓包启动前跑）

class ManagedBrowser:
  def __init__(self, exe_path: str, cmd: List[str], profile_dir: str) -> None: ...
  def launch(self) -> bool: ...       # Popen → Job Object 挂载；异常返回 False
  def is_alive(self) -> bool: ...     # proc.poll() is None
  def wait_forever(self) -> None: ... # proc.wait() 阻塞，watcher 线程用
  def terminate(self, timeout: int = 3) -> None: ...  # terminate→join→kill 兜底
```

### 4.2 启动命令行

```
<exe>
  --proxy-server=127.0.0.1:{catch_server_port}
  --user-data-dir={profile_dir}
  --ignore-certificate-errors-spki-list=sha256/{pin}   # pin 可用（主路径）
  # --ignore-certificate-errors                        # pin 不可用（兜底）
  --no-first-run
  --no-default-browser-check
```

- 不加首页 URL：v1 无说明页，默认新标签页即可；
- `--proxy-server` 用 `127.0.0.1` 而非 `0.0.0.0`（监听面是全网卡但回环必可达）；
- `user-data-dir` 全新 profile：不继承用户日常浏览器的扩展/代理设置/登录态，隔离本身是卖点。

### 4.3 Job Object 挂载

```python
job = win32job.CreateJobObject(None, '')
info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
win32job.AssignProcessToJobObject(job, win32api.OpenProcess(
    win32con.PROCESS_ALL_ACCESS | win32con.PROCESS_SET_QUOTA, False, proc.pid))
# job 句柄由 ManagedBrowser 持有；父进程死亡时句柄关闭 → 整树陪葬
```

- 默认 `LimitFlags` 不含 `ALLOW_BREAKAWAY` → Chrome 拉起的 renderer/GPU 等子进程自动入 Job，陪葬语义覆盖整树；
- Job Object 挂载失败 → warn + 照常启动浏览器（孤儿清扫兜底，不退化主功能）。

## 5. `qt_win/app.py` 装配

| 时机 | 动作 |
|---|---|
| `__init__` | + `self._managed_browser: Optional[ManagedBrowser]`；+ `self._managed_browser_session: bool`（本次会话开关快照）；+ `managed_browser_status_signal: Signal(str)`（`OFF`/`RUNNING`/`EXITED`） |
| `_start_catch_server` 开头 | `sweep_orphans(profile_dir)`（廉价兜底） |
| ready → emit RUNNING 后 | 读 `is_managed_browser_enabled` → 记入 `_managed_browser_session` → true 则 `_launch_managed_browser()`（仍在 `start_catch_server` 工作线程内，IO 不卡 UI） |
| 浏览器进程退出 | watcher 线程（`@create_thread` 起，`wait_forever` 阻塞）→ `managed_browser_status_signal.emit('EXITED')` → 卡片状态迁 + 重开按钮使能 |
| 重开按钮点击 | `@create_thread` → `_launch_managed_browser()`（抓包仍 RUNNING） |
| `_stop_catch_server` 开头 | 先 `_terminate_managed_browser()`，再置 stop_event（避免孤儿指死代理的窗口期） |
| `_terminate_mitmproxy_process` / `_cleanup_in_thread` | 各补 `_terminate_managed_browser()`；Job Object 兜硬崩溃场景 |

`_launch_managed_browser()` 内部（全部可单测的编排）：

```
detect_browser() ──None──> msg_info「未检测到 Chrome/Edge，抓包已启动，请手动配置代理」→ status OFF，return
compute_spki_pin() ──异常──> warn，pin=None（build_launch_cmd 回落整旗）
ManagedBrowser.launch() ──False──> message_dialog_signal error「托管浏览器启动失败，抓包不受影响」→ status OFF
成功 → managed_browser_status_signal.emit('RUNNING') → 起 watcher
```

关键纪律：**launch 任何环节失败都不挡抓包**——托管浏览器失败 ≠ 抓包失败，会话保持 RUNNING，用户仍走手动路径。

## 6. UI 改动

### 6.1 抓包配置弹窗（`qt_ui/mitmproxy_config_win/win_ui.ui` → 重生成）

- + `managedBrowserCheckBox` QCheckBox：「启动抓包时自动打开托管浏览器」，tooltip「独立 Chrome/Edge 窗口，免装代理插件与 CA 证书」；
- + `resetManagedBrowserButton` QPushButton：「重置托管浏览器数据」，tooltip「清空托管浏览器数据（登录态等），用于重新录制需登录的站点」；
- 弹窗加高 ~40px；控件尺寸对齐主面板既有规格（32 行高、PointingHandCursor）；样式片段沿用弹窗既有 `CHECK_BOX`/`DIALOG_BASE` 组合（micro-batch 增补已挂）。

`qt_win/mitmproxy_config_dialog.py`：

- `init_ui` 回填：`setChecked(get('managed_browser') is True)`；
- `confirm` 写回 `set('managed_browser', isChecked())`；
- 重置 handler：profile 目录不存在 → msg_info「无数据可重置」；否则 `msg_question` 确认 → `shutil.rmtree`，异常 → msg_error「删除失败，可能有托管浏览器进程占用」（文件锁即占用检测，无需显式查活）。

### 6.2 主面板抓包卡片（`qt_ui/main_win/win_ui.ui` → 重生成）

catchRow 追加：

- `managedBrowserStatusLabel` QLabel：「托管浏览器：运行中/已关闭」；
- `reopenManagedBrowserButton` QPushButton：「重开浏览器」。

可见性/使能矩阵（按 `_managed_browser_session` 快照 + 状态）：

| 条件 | label | 重开按钮 |
|---|---|---|
| 会话开关关 / READY | 隐藏 | 隐藏 |
| RUNNING + browser RUNNING | 显示「运行中」 | 显示、禁用 |
| RUNNING + browser EXITED | 显示「已关闭」 | 显示、使能 |
| STOP_WAIT 等过渡态 | 显示当前态 | 禁用 |

## 7. 类型与配置

- `app_types/mitmproxy_types.py`：`MitmproxyConfig` + `managed_browser: bool`（注释：托管浏览器开关，默认 false；仅主进程消费，不传入子进程）；
- `config/work_file.py`：`MITMPROXY_CONFIG.default` + `"managed_browser": false`；
- 存量配置无键 → `get` 返回 `None` → 弹窗不勾选 + lib 判 False，零迁移成本；
- 移除路径：default 翻 `true` 观察一个版本 → 删控件与键（存量键残留无害，读取端 `is True` 判断天然兼容）。

## 8. 并发与时序

- ready → launch 窗口内用户点停止：`_terminate_managed_browser()` 幂等判空，无竞态；
- launch/reopen 均在工作线程执行（Popen 快但 detect/pin 有文件 IO）；watcher → Signal → Qt 主线程更新 UI，不跨线程碰控件；
- 弹窗重置与浏览器存活互斥由「RUNNING 时菜单禁用」结构保证，文件锁报错做兜底提示；
- 用户从托管 profile 的快捷方式/入口再开一个实例：同 profile 同代理，行为一致无害，不需多开防护；
- Chrome 关窗进程驻留（后台模式）：检测只看进程存活，全新 profile 无后台扩展概率低；真出现「进程在但窗口没了」再补窗口数检测（EnumWindows）。

## 9. 测试计划

`tests/lib/test_managed_browser_lib.py`（`tests/lib` 归置惯例）：

| 用例组 | 覆盖 |
|---|---|
| `TestDetectBrowser` | mock 注册表/文件系统：Chrome 优先 / 无 Chrome 落 Edge / 全无 → None |
| `TestBuildLaunchCmd` | flags 完整性（proxy/user-data-dir/no-first-run）、pin 有→spki-list / pin 无→整旗两态、路径含空格引号 |
| `TestComputeSpkiPin` | cryptography 现场造 CA → `sha256/` 前缀 + base64 形态；文件缺失/坏文件 → 异常路径 |
| `TestManagedBrowser` | Popen mock：Job Object CreateJobObject/SetInfo/Assign 调用序列、is_alive、terminate 顺序（terminate→join→kill）、launch 异常 → False |
| `TestSweepOrphans` | fake `process_iter`：cmdline 含/不含 profile_dir 的过滤语义、terminate 计数 |
| `TestIsManagedBrowserEnabled` | 配置缺失 → False / 显式 true / 非法值（字符串/数字）→ False |

`qt_win/app.py` 侧编排（launch 失败不挡抓包、stop 先 terminate 顺序、watcher→signal）：以 fake `ManagedBrowser`/spy 函数断言调用序，必要时 `tests/qt_win/` 归置首例（本仓 qt_win 暂无单测，视实现期可测性切分决定）。

## 10. 影响面清单

| 层 | 文件 | 改动 |
|---|---|---|
| 类型 | `app_types/mitmproxy_types.py` | `MitmproxyConfig` + `managed_browser` |
| 配置 | `config/work_file.py` | default +1 键 |
| 新模块 | `lib/managed_browser_lib.py` | 新增 ~200 行 |
| 生成物 | `qt_ui/mitmproxy_config_win/win_ui.ui`、`qt_ui/main_win/win_ui.ui` | 各加控件 → `pyside6-uic` 重生成 `win_ui.py`（红线流程，diff 人工比对） |
| 逻辑 | `qt_win/mitmproxy_config_dialog.py` | 回填/写回 + 重置 handler（~30 行） |
| 逻辑 | `qt_win/app.py` | 装配 ~100 行（成员/信号/launch/watcher/三清理路径/UI 可见性矩阵） |
| 测试 | `tests/lib/test_managed_browser_lib.py` | 新增 |
| 样式 | `mitmproxy_config_win_style.py` / `main_win_style.py` | 核对新控件是否吃到共享片段（micro-batch 修复先例：新增控件需确认样式片段挂载） |
| **不改** | mitmproxy 子进程、`capture_consumers`、DB schema、桥协议、MCP、web 仓 | 数据面零侵入 |
| 依赖 | — | **零新增**（pywin32/psutil/cryptography 均在树） |
| .gitignore / build.py | — | 无需改（profile 在 work_dir 内已被 `server/` 覆盖；无新增打包资源） |

## 11. 实施步骤

1. `lib/managed_browser_lib.py` + 单测（探测/拼装/pin/JobObject mock/孤儿清扫/配置读取）；
2. 类型 + 配置模板（`mitmproxy_types.py`、`work_file.py`）；
3. `qt_win/app.py` 装配：成员/信号 → `_launch_managed_browser` + watcher → stop/terminate/cleanup 三路径 → 卡片控件可见性矩阵；
4. UI：两 `.ui` 改控件 → `pyside6-uic` 重生成 → dialog 回填/写回/重置 handler → 样式片段核对；
5. 冒烟矩阵全量（§13）+ `ruff check` 归零 + `pytest` 全绿。

## 12. 风险与开放项

| 风险 | 应对 |
|---|---|
| `spki-list` 新版 Chrome/Edge 兼容失效 | 冒烟首验；失效回落整旗（横幅代价可接受）；都不通则该功能回炉（免装是核心卖点） |
| Job Object 与 Chrome 多进程树兼容性（个别版本 renderer 创建受 Job 限制） | 冒烟覆盖；异常则降级为「仅 watcher 监控 + 孤儿清扫」，不挂 Job |
| 杀软/企业策略拦截 Job Object 或旗标 | 日志 + 失败提示可观测；不挡抓包 |
| Chrome 关窗进程驻留 | 见 §8；真出现补 EnumWindows 窗口数检测 |
| HSTS/应用层 pinning 边界 | §3.4 已列，实测记录 |
| 常驻化路径 | default 翻 `true` 观察一个版本 → `*-changes.md` 增量文档删控件与键 |

## 13. 冒烟矩阵（验收）

| # | 场景 | 预期 |
|---|---|---|
| 1 | 全新机器（从未装 CA）：开关开 → 启动抓包 → 托管浏览器内开 https 站点 | 页面直开无证书拦截，锁标正常 |
| 2 | 探测实机（装 Chrome） | 实际拉起 Chrome 而非 Edge |
| 3 | 无 Chrome 有 Edge（mock/虚机） | 回落 Edge，同样免证书 |
| 4 | 无浏览器环境 | 提示「未检测到…请手动配置」，抓包照常 RUNNING |
| 5 | pin 失效场景（人为喂坏 pin） | 回落整旗 + warn 日志，页面可开 |
| 6 | 正常关托管浏览器窗口 | 卡片「已关闭」+ 重开可用，抓包不中断 |
| 7 | 任务管理器强杀浏览器 | 同上（同一条进程存活检测路径） |
| 8 | app 崩溃/强杀 | Job Object 陪葬，无孤儿浏览器 |
| 9 | 停止抓包服务 | 浏览器先关、代理后停，无指死代理窗口 |
| 10 | 二次抓包 | profile 复用，登录态保留 |
| 11 | 重置按钮：目录存在→确认→删除；目录缺失→提示 | 下次启动全新 profile |
| 12 | 开关关（默认） | 全流程与现状零差异 |

## 14. 实施记录

> 增量追加，不改正文。

### 2026-12-13 主体实施完成（§11 步骤 1–4）

- **新模块**：`lib/managed_browser_lib.py`（~230 行）——`BROWSER_SPECS` Chrome→Edge 探测（注册表 App Paths + 标准目录）、`_file_exists` 间接层、`is_managed_browser_enabled` 严格 bool 校验、`find_mitmproxy_ca_cert`/`compute_spki_pin`/`resolve_spki_pin` 三级 CA 链路、`build_launch_cmd`（pin/整旗两态）、`sweep_orphans`（`--user-data-dir` + profile_dir 双命中过滤）、`ManagedBrowser`（Popen DEVNULL + Job Object 挂载失败降级 + terminate 幂等）
- **类型/配置**：`MitmproxyConfig` + `managed_browser`；`work_file.py` default + `false`
- **app.py**：`managed_browser_status_signal` + `_managed_browser`/`_managed_browser_session`/`_managed_browser_status` 三成员；`_start_catch_server` 前置快照 + 孤儿清扫、ready 后拉起；`_launch_managed_browser` 失败不挡抓包 + **拉起窗口期停止竞态收编**（launch 成功后复查 `mitmproxy_server_status`，非 RUNNING 即 terminate）；`_watch_managed_browser` daemon 线程 + 实例引用比对；`_terminate_managed_browser` 先清引用再杀防误发 EXITED；`_stop_catch_server`/`_terminate_mitmproxy_process`/`_cleanup_in_thread` 三路径接入；`_refresh_managed_browser_widgets` 可见性矩阵 + `reopen_managed_browser_click`
- **UI**：两 `.ui` 改控件 → `pyside6-uic` 重生成（配置弹窗 520→560 加高 + checkbox/重置按钮 y=452 行；主面板 catchRow 状态 label + 重开按钮插 spacer 前）；样式片段核对：dialog `button_group` 补 `#resetManagedBrowserButton`，main_win 三态选择器补 `#reopenManagedBrowserButton`（QLabel 已被全局色覆盖）
- **dialog**：`work_dir` 成员 + 回填/写回 + `reset_managed_browser`（目录缺失提示/确认/rmtree/文件锁占用报错）
- **测试**：`tests/lib/test_managed_browser_lib.py` 23 例（探测四态/命令行两态/pin 三态/launch 成败/Job 降级/terminate 幂等/孤儿清扫过滤/开关校验矩阵）
- **验证**：`ruff check .` 归零；`pytest` 全绿（期间 `test_mcp_server.py::test_name_like_filter` 出现一次 mtime 排序抖动，单测重跑即过，与本改动无关的既有 flaky）
- **遗留**：真机冒烟矩阵（§13）待执行

## 15. 方案修正

> 增量追加，不改正文。

### 2026-12-13 spki-list pin 值格式修复（真机冒烟发现）

- **现象**：真机冒烟第 1 项——托管 Chrome 开 https 站点弹 `NET::ERR_CERT_AUTHORITY_INVALID` 拦截页，pin 豁免未生效；拦截页「继续访问」为 per-origin 决策（记 profile），跨域资源（S3 图片等）仍被拦。
- **根因**：`compute_spki_pin` 返回 `"sha256/{b64}"` 带前缀值（误套 HPKP `Public-Key-Pins` 头格式）。Chromium `ignore_errors_cert_verifier.cc::MakeWhitelist` 对每个逗号分隔值**内部自拼** `"sha256/"` 前缀走 `HashValue::FromString` → `"sha256/" + "sha256/{b64}"` base64 解码失败 → `LOG(ERROR) Invalid SPKI` 静默丢弃 → 白名单为空，旗标形同虚设。HTTP Toolkit `chrome://version` 实证旗标值为裸 base64；`network_switches.cc` 注释明确值为 "Base64-encoded SHA-256 SPKI Fingerprints"。
- **修复**：`compute_spki_pin` 返回裸 base64；`build_launch_cmd` 旗标值不变（值透传）；测试断言更新（`test_compute_spki_pin_format`/`test_resolve_spki_pin_with_ca`/`test_build_cmd_with_pin_uses_spki_list`）。正文 §3/§4/§9 中 `sha256/{pin}` 表述为历史记录保留不改正文，以本条为准：pin = 裸 base64。
- **顺带确认的隐藏前提**：① 该旗标仅在 `--user-data-dir` 存在时生效（`MaybeWrapCertVerifier` 前置检查，本方案独立 profile 天然满足）；② 白名单对握手下发链中**任意**证书算 SPKI 交集匹配，与 origin 无关 → 修好后跨域资源一并豁免。
- **待复验**：修复后重跑冒烟第 1/2 项（https 主站 + 跨域子资源），确认无拦截页且 `chrome://version` 旗标值为裸 base64。
