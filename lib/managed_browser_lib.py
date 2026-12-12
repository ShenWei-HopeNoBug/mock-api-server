# -*- coding: utf-8 -*-
import base64
import hashlib
import os
import subprocess
import winreg
from typing import List, Optional, Tuple

import psutil
import win32api
import win32con
import win32job
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from config.work_file import MITMPROXY_CONFIG_PATH
from lib.logger_lib import APP_LOGGER
from lib.utils_lib import ConfigFileManager

# 托管浏览器 profile 目录名（位于工作目录下，持久保留登录态供业务系统录制）
MANAGED_PROFILE_DIRNAME = 'browser-profile'
# mitmproxy 用户配置目录（CA 由 mitmproxy 首次启动时生成于此）
MITMPROXY_CONFDIR = '~/.mitmproxy'
# mitmproxy CA 证书候选文件名（PEM 格式）
MITMPROXY_CA_CERT_NAMES = ('mitmproxy-ca-cert.cer', 'mitmproxy-ca-cert.pem')
# 托管浏览器探测档位：auto=全 spec 链；显式档=严格语义，仅探测对应单 spec（缺失不回落）
MANAGED_BROWSER_KINDS = ('auto', 'chrome', 'edge')
# kind → 展示名（状态文案用）
BROWSER_DISPLAY_NAMES = {'chrome': 'Chrome', 'edge': 'Edge'}
# 托管浏览器探测清单：(kind, App Paths 注册表名, 安装目录相对路径段, 环境根变量序)
# auto 档探测序 Chrome → Edge：开发群体 Chrome 基数更大，Edge 作 Win10+ 必装保底
BROWSER_SPECS: List[Tuple[str, str, Tuple[str, ...], Tuple[str, ...]]] = [
  (
    'chrome',
    'chrome.exe',
    ('Google', 'Chrome', 'Application', 'chrome.exe'),
    ('ProgramFiles', 'ProgramFiles(x86)', 'LocalAppData'),
  ),
  (
    'edge',
    'msedge.exe',
    ('Microsoft', 'Edge', 'Application', 'msedge.exe'),
    ('ProgramFiles(x86)', 'ProgramFiles', 'LocalAppData'),
  ),
]

# 文件存在检查间接层：供测试替换（避免直接 patch os.path.isfile 波及其他逻辑）
_file_exists = os.path.isfile


# 托管浏览器 profile 目录绝对路径
# kind 非空 → browser-profile/{kind}/（launch 专用：Chrome/Edge 的 user-data-dir 元数据互斥不可共享）；
# 缺省 → browser-profile/ 父目录（reset 一把清两家；sweep 子串匹配父路径天然命中两 kind 残留）
def get_profile_dir(work_dir: str, kind: str = '') -> str:
  base = os.path.abspath(os.path.join(work_dir, MANAGED_PROFILE_DIRNAME))
  if kind:
    return os.path.join(base, kind)
  return base


# 枚举实际存在 profile 目录的浏览器 kind：按 spec 序逐个 isdir（保序 + 脏目录天然过滤）
def list_profile_kinds(work_dir: str) -> List[str]:
  return [kind for kind, _, _, _ in BROWSER_SPECS if os.path.isdir(get_profile_dir(work_dir, kind))]


# 读取抓包配置中 managed_browser 开关（严格 bool 校验，缺失/非法回落 False）
def is_managed_browser_enabled(work_dir: str) -> bool:
  config_path = os.path.abspath(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
  value = ConfigFileManager(path=config_path).get(key='managed_browser')
  if isinstance(value, bool):
    return value
  if value is not None:
    APP_LOGGER.warning('managed_browser 配置非法（{}），回落默认值 False'.format(value))
  return False


# 读取抓包配置中 managed_browser_kind 探测档位（缺失/非法回落 'auto'）
def get_managed_browser_kind(work_dir: str) -> str:
  config_path = os.path.abspath(r'{}{}'.format(work_dir, MITMPROXY_CONFIG_PATH))
  value = ConfigFileManager(path=config_path).get(key='managed_browser_kind')
  if value in MANAGED_BROWSER_KINDS:
    return value
  if value is not None:
    APP_LOGGER.warning('managed_browser_kind 配置非法（{}），回落默认值 auto'.format(value))
  return 'auto'


# 注册表 App Paths 查询：HKLM → HKCU，返回实际存在的 exe 路径
def _reg_app_path(exe_name: str) -> Optional[str]:
  for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
    try:
      with winreg.OpenKey(
        hive,
        r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{}'.format(exe_name),
      ) as key:
        value, _ = winreg.QueryValueEx(key, '')
    except OSError:
      continue
    if value and _file_exists(value):
      return value
  return None


# 探测托管浏览器可执行文件：按 kind 过滤 spec（auto=全链，显式档=严格单 spec）
# 返回 (exe_path, kind) 二元组（kind 供状态文案显示实际浏览器名）；未找到返回 None
def detect_browser(kind: str = 'auto') -> Optional[Tuple[str, str]]:
  for spec_kind, exe_name, rel_parts, env_roots in BROWSER_SPECS:
    if kind != 'auto' and spec_kind != kind:
      continue
    reg_path = _reg_app_path(exe_name)
    if reg_path:
      return (reg_path, spec_kind)
    for root_name in env_roots:
      root = os.environ.get(root_name)
      if not root:
        continue
      path = os.path.join(root, *rel_parts)
      if _file_exists(path):
        return (path, spec_kind)
  return None


# 定位 mitmproxy CA 证书文件（~/.mitmproxy 下候选名顺序命中）
def find_mitmproxy_ca_cert() -> Optional[str]:
  confdir = os.path.expanduser(MITMPROXY_CONFDIR)
  for name in MITMPROXY_CA_CERT_NAMES:
    path = os.path.join(confdir, name)
    if _file_exists(path):
      return path
  return None


# 计算证书 SPKI pin：公钥 DER → sha256 → base64
# 返回裸 base64：Chromium 对 spki-list 每个逗号分隔值内部自行拼 "sha256/" 前缀再解析
# （ignore_errors_cert_verifier.cc MakeWhitelist），值里再带前缀会静默解析失败、白名单为空
def compute_spki_pin(ca_cert_path: str) -> str:
  with open(ca_cert_path, 'rb') as fl:
    cert = x509.load_pem_x509_certificate(fl.read())
  public_der = cert.public_key().public_bytes(
    serialization.Encoding.DER,
    serialization.PublicFormat.SubjectPublicKeyInfo,
  )
  return base64.b64encode(hashlib.sha256(public_der).digest()).decode('ascii')


# 解析当前可用的 SPKI pin：找 CA + 计算；任一失败 warn 并返回 None（调用方回落整旗豁免）
def resolve_spki_pin() -> Optional[str]:
  ca_cert_path = find_mitmproxy_ca_cert()
  if not ca_cert_path:
    APP_LOGGER.warning('未找到 mitmproxy CA 证书，托管浏览器将回落整旗证书豁免')
    return None
  try:
    return compute_spki_pin(ca_cert_path)
  except Exception as e:
    APP_LOGGER.warning(f'mitmproxy CA 证书解析失败（{e}），托管浏览器将回落整旗证书豁免')
    return None


# 拼装托管浏览器启动命令行
def build_launch_cmd(
    exe_path: str,
    port: int,
    profile_dir: str,
    spki_pin: Optional[str] = None,
) -> List[str]:
  cmd = [
    exe_path,
    # 正向代理指向抓包服务回环地址
    f'--proxy-server=127.0.0.1:{port}',
    # 独立 profile：不继承用户日常浏览器的扩展/代理设置/登录态
    f'--user-data-dir={profile_dir}',
    '--no-first-run',
    '--no-default-browser-check',
    # terminate 强杀后重启不弹「恢复页面」气泡
    '--hide-crash-restore-bubble',
  ]
  if spki_pin:
    # 主路径：仅豁免证书链含 mitmproxy CA 公钥的连接，真实站点照常校验
    cmd.append(f'--ignore-certificate-errors-spki-list={spki_pin}')
  else:
    # 兜底：全量证书错误豁免（触发 Chrome「不支持的旗标」横幅，仅 pin 不可用时使用）
    cmd.append('--ignore-certificate-errors')
  return cmd


# 清扫托管浏览器残留进程：cmdline 命中 profile_dir + --user-data-dir 的孤儿 terminate
def sweep_orphans(profile_dir: str) -> int:
  target = os.path.normcase(os.path.abspath(profile_dir))
  killed = 0
  for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
    try:
      cmdline = proc.info.get('cmdline') or []
      joined = os.path.normcase(' '.join(cmdline))
      if '--user-data-dir' not in joined or target not in joined:
        continue
      APP_LOGGER.info('清扫托管浏览器残留进程：pid={}'.format(proc.info['pid']))
      proc.terminate()
      killed += 1
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
      continue
    except Exception as e:
      APP_LOGGER.warning(f'清扫托管浏览器残留进程异常：{e}')
  return killed


# 托管浏览器进程：Popen 拉起 + Job Object 父死陪葬 + 进程存活检测
# 检测只依赖进程存活（绝不在浏览器内埋 hook）；关窗与强杀同一条检测路径
class ManagedBrowser:
  def __init__(self, exe_path: str, cmd: List[str], profile_dir: str, browser_kind: str = '') -> None:
    self.exe_path: str = exe_path
    self.cmd: List[str] = cmd
    self.profile_dir: str = profile_dir
    # 实际探测到的浏览器档位（chrome/edge），状态文案用
    self.browser_kind: str = browser_kind
    self._proc: Optional[subprocess.Popen] = None
    # Job Object 句柄：持有期间浏览器在 KILL_ON_JOB_CLOSE 语义下陪葬
    self._job_handle = None

  # 拉起托管浏览器（stdout/stderr 归 DEVNULL：-w 打包态父进程无控制台可继承）
  def launch(self) -> bool:
    try:
      self._proc = subprocess.Popen(
        self.cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
      )
    except Exception as e:
      APP_LOGGER.error(f'托管浏览器启动失败：{e}')
      self._proc = None
      return False
    APP_LOGGER.info(f'托管浏览器已启动：{self.exe_path}（pid={self._proc.pid}）')
    self._assign_job()
    return True

  # 挂 Job Object KILL_ON_JOB_CLOSE：父进程死亡时浏览器整树陪葬；失败仅降级为不陪葬
  def _assign_job(self) -> None:
    try:
      job = win32job.CreateJobObject(None, '')
      info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
      info['BasicLimitInformation']['LimitFlags'] = (
        info['BasicLimitInformation']['LimitFlags'] | win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
      )
      win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
      proc_handle = win32api.OpenProcess(
        win32con.PROCESS_ALL_ACCESS | win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
        False,
        self._proc.pid,
      )
      win32job.AssignProcessToJobObject(job, proc_handle)
      self._job_handle = job
      APP_LOGGER.info('托管浏览器已挂载 Job Object（父死陪葬）')
    except Exception as e:
      APP_LOGGER.warning(f'托管浏览器 Job Object 挂载失败（降级为不陪葬）：{e}')
      self._job_handle = None

  # 进程是否存活
  def is_alive(self) -> bool:
    return self._proc is not None and self._proc.poll() is None

  # 阻塞等待进程退出（watcher 线程专用）
  def wait_forever(self) -> None:
    if self._proc is not None:
      self._proc.wait()

  # 关闭托管浏览器：terminate → 超时 kill 兜底（幂等，可重复调用）
  def terminate(self, timeout: int = 3) -> None:
    proc = self._proc
    self._proc = None
    if proc is not None and proc.poll() is None:
      try:
        proc.terminate()
        proc.wait(timeout=timeout)
      except Exception:
        try:
          proc.kill()
          proc.wait(timeout=timeout)
        except Exception as e:
          APP_LOGGER.warning(f'托管浏览器强制终止异常：{e}')
      APP_LOGGER.info('托管浏览器已关闭')
    # 释放 Job 句柄：KILL_ON_JOB_CLOSE 连带处理仍在存活的残余进程
    self._job_handle = None
