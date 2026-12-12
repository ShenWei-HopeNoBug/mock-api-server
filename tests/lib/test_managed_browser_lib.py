# -*- coding: utf-8 -*-
import base64
import datetime
import hashlib
import json
import os

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from lib import managed_browser_lib as mbl

# ---------- 构造工具 ----------


# 现场生成一张自签 CA 证书（PEM），返回 (cert_path, private_key) 供期望 pin 计算
def _make_ca_cert(tmp_path):
  key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
  subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'test-mitmproxy-ca')])
  now = datetime.datetime.now(datetime.timezone.utc)
  cert = (
    x509.CertificateBuilder()
    .subject_name(subject)
    .issuer_name(subject)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now)
    .not_valid_after(now + datetime.timedelta(days=1))
    .sign(key, hashes.SHA256())
  )
  cert_path = tmp_path / 'mitmproxy-ca-cert.cer'
  cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
  return str(cert_path), key


class _FakeProc:
  """Popen 替身：可注入构造异常，记录 terminate/kill 调用"""

  raise_on_init = False

  def __init__(self, cmd, **kwargs):
    if type(self).raise_on_init:
      raise FileNotFoundError('exe missing')
    self.cmd = cmd
    self.pid = 4321
    self.exited = False
    self.terminated = False
    self.killed = False

  def poll(self):
    return 0 if self.exited else None

  def terminate(self):
    self.terminated = True
    self.exited = True

  def kill(self):
    self.killed = True
    self.exited = True

  def wait(self, timeout=None):
    return 0


class _FakePsProc:
  """psutil.Process 替身：info 字典 + terminate 记录"""

  def __init__(self, pid, cmdline):
    self.info = {'pid': pid, 'name': 'x.exe', 'cmdline': cmdline}
    self.terminated = False

  def terminate(self):
    self.terminated = True


# 打桩 win32job/win32api 并记录调用，返回记录列表
def _stub_job_calls(monkeypatch):
  calls = []
  monkeypatch.setattr(mbl.win32job, 'CreateJobObject', lambda a, b: 'JOB')
  monkeypatch.setattr(
    mbl.win32job,
    'QueryInformationJobObject',
    lambda j, t: {'BasicLimitInformation': {'LimitFlags': 0}},
  )
  monkeypatch.setattr(
    mbl.win32job, 'SetInformationJobObject',
    lambda j, t, info: calls.append(('set_info', info)),
  )
  monkeypatch.setattr(
    mbl.win32job, 'AssignProcessToJobObject',
    lambda j, h: calls.append(('assign', j, h)),
  )
  monkeypatch.setattr(mbl.win32api, 'OpenProcess', lambda access, inherit, pid: ('h', pid))
  return calls


# ---------- get_profile_dir / is_managed_browser_enabled ----------


def test_get_profile_dir(tmp_path):
  assert mbl.get_profile_dir(str(tmp_path)) == os.path.abspath(
    os.path.join(str(tmp_path), 'browser-profile'))


def test_get_profile_dir_per_kind(tmp_path):
  # Chrome/Edge 的 user-data-dir 元数据互斥，launch 用 per-kind 子目录
  expected = os.path.abspath(os.path.join(str(tmp_path), 'browser-profile', 'edge'))
  assert mbl.get_profile_dir(str(tmp_path), 'edge') == expected


def test_list_profile_kinds_no_base(tmp_path):
  assert mbl.list_profile_kinds(str(tmp_path)) == []


def test_list_profile_kinds_single(tmp_path):
  (tmp_path / 'browser-profile' / 'chrome').mkdir(parents=True)
  assert mbl.list_profile_kinds(str(tmp_path)) == ['chrome']


def test_list_profile_kinds_both_keep_spec_order(tmp_path):
  # edge 先建也按 spec 序（chrome→edge）返回
  (tmp_path / 'browser-profile' / 'edge').mkdir(parents=True)
  (tmp_path / 'browser-profile' / 'chrome').mkdir(parents=True)
  assert mbl.list_profile_kinds(str(tmp_path)) == ['chrome', 'edge']


def test_list_profile_kinds_filters_dirty_dirs(tmp_path):
  base = tmp_path / 'browser-profile'
  (base / 'chrome').mkdir(parents=True)
  (base / 'not-a-kind').mkdir()
  (base / 'stray-file.txt').write_text('x')
  assert mbl.list_profile_kinds(str(tmp_path)) == ['chrome']


def test_managed_browser_enabled_missing_file(tmp_path):
  assert mbl.is_managed_browser_enabled(str(tmp_path)) is False


def test_managed_browser_enabled_true(tmp_path):
  (tmp_path / 'config').mkdir()
  (tmp_path / 'config' / 'mitmproxy_config.json').write_text(
    json.dumps({'managed_browser': True}), encoding='utf-8')
  assert mbl.is_managed_browser_enabled(str(tmp_path)) is True


@pytest.mark.parametrize('bad_value', ['true', 1, 0, 'yes'])
def test_managed_browser_enabled_illegal_falls_back(tmp_path, bad_value):
  (tmp_path / 'config').mkdir()
  (tmp_path / 'config' / 'mitmproxy_config.json').write_text(
    json.dumps({'managed_browser': bad_value}), encoding='utf-8')
  assert mbl.is_managed_browser_enabled(str(tmp_path)) is False


# ---------- detect_browser ----------


def test_detect_prefers_chrome_via_registry(monkeypatch):
  monkeypatch.setattr(
    mbl, '_reg_app_path',
    lambda exe: r'C:\Chrome\chrome.exe' if exe == 'chrome.exe' else r'C:\Edge\msedge.exe')
  assert mbl.detect_browser() == (r'C:\Chrome\chrome.exe', 'chrome')


def test_detect_falls_back_to_edge_when_no_chrome(monkeypatch):
  monkeypatch.setattr(
    mbl, '_reg_app_path',
    lambda exe: r'C:\Edge\msedge.exe' if exe == 'msedge.exe' else None)
  # 断掉文件系统兜底路径，避免命中测试机真实安装的 Chrome
  monkeypatch.setattr(mbl, '_file_exists', lambda p: False)
  assert mbl.detect_browser() == (r'C:\Edge\msedge.exe', 'edge')


def test_detect_filesystem_fallback(monkeypatch):
  monkeypatch.setattr(mbl, '_reg_app_path', lambda exe: None)
  monkeypatch.setenv('ProgramFiles', r'C:\PF')
  monkeypatch.setenv('ProgramFiles(x86)', r'C:\PF86')
  monkeypatch.setenv('LocalAppData', r'C:\LA')
  monkeypatch.setattr(
    mbl, '_file_exists',
    lambda p: p == r'C:\PF86\Microsoft\Edge\Application\msedge.exe')
  assert mbl.detect_browser() == (r'C:\PF86\Microsoft\Edge\Application\msedge.exe', 'edge')


def test_detect_returns_none_when_nothing(monkeypatch):
  monkeypatch.setattr(mbl, '_reg_app_path', lambda exe: None)
  monkeypatch.setattr(mbl, '_file_exists', lambda p: False)
  assert mbl.detect_browser() is None


def test_detect_kind_chrome_skips_edge(monkeypatch):
  # 严格语义：chrome 档即使 Edge 存在也返回 None，不回落
  monkeypatch.setattr(
    mbl, '_reg_app_path',
    lambda exe: r'C:\Edge\msedge.exe' if exe == 'msedge.exe' else None)
  monkeypatch.setattr(mbl, '_file_exists', lambda p: False)
  assert mbl.detect_browser('chrome') is None


def test_detect_kind_edge_skips_chrome(monkeypatch):
  # 严格语义镜像：edge 档即使 Chrome 存在也只看 Edge
  monkeypatch.setattr(
    mbl, '_reg_app_path',
    lambda exe: r'C:\Chrome\chrome.exe' if exe == 'chrome.exe' else r'C:\Edge\msedge.exe')
  assert mbl.detect_browser('edge') == (r'C:\Edge\msedge.exe', 'edge')


def test_detect_kind_chrome_hits_chrome(monkeypatch):
  monkeypatch.setattr(
    mbl, '_reg_app_path',
    lambda exe: r'C:\Chrome\chrome.exe' if exe == 'chrome.exe' else None)
  assert mbl.detect_browser('chrome') == (r'C:\Chrome\chrome.exe', 'chrome')


# ---------- get_managed_browser_kind ----------


def test_managed_browser_kind_missing_file(tmp_path):
  assert mbl.get_managed_browser_kind(str(tmp_path)) == 'auto'


@pytest.mark.parametrize('kind', ['auto', 'chrome', 'edge'])
def test_managed_browser_kind_valid(tmp_path, kind):
  (tmp_path / 'config').mkdir()
  (tmp_path / 'config' / 'mitmproxy_config.json').write_text(
    json.dumps({'managed_browser_kind': kind}), encoding='utf-8')
  assert mbl.get_managed_browser_kind(str(tmp_path)) == kind


@pytest.mark.parametrize('bad_value', ['firefox', 'Chrome', 1, True, ['chrome']])
def test_managed_browser_kind_illegal_falls_back(tmp_path, bad_value):
  (tmp_path / 'config').mkdir()
  (tmp_path / 'config' / 'mitmproxy_config.json').write_text(
    json.dumps({'managed_browser_kind': bad_value}), encoding='utf-8')
  assert mbl.get_managed_browser_kind(str(tmp_path)) == 'auto'


# ---------- SPKI pin ----------


def test_compute_spki_pin_format(tmp_path):
  cert_path, key = _make_ca_cert(tmp_path)
  pin = mbl.compute_spki_pin(cert_path)
  expected_der = key.public_key().public_bytes(
    serialization.Encoding.DER,
    serialization.PublicFormat.SubjectPublicKeyInfo,
  )
  expected_b64 = base64.b64encode(hashlib.sha256(expected_der).digest()).decode('ascii')
  # Chromium 内部自拼 "sha256/" 前缀解析，pin 值必须是裸 base64
  assert pin == expected_b64


def test_resolve_spki_pin_no_ca(monkeypatch, tmp_path):
  monkeypatch.setenv('USERPROFILE', str(tmp_path))
  assert mbl.find_mitmproxy_ca_cert() is None
  assert mbl.resolve_spki_pin() is None


def test_resolve_spki_pin_with_ca(monkeypatch, tmp_path):
  confdir = tmp_path / '.mitmproxy'
  confdir.mkdir()
  cert_path, key = _make_ca_cert(confdir)
  monkeypatch.setenv('USERPROFILE', str(tmp_path))
  assert os.path.normpath(mbl.find_mitmproxy_ca_cert()) == os.path.normpath(cert_path)
  expected_der = key.public_key().public_bytes(
    serialization.Encoding.DER,
    serialization.PublicFormat.SubjectPublicKeyInfo,
  )
  expected_b64 = base64.b64encode(hashlib.sha256(expected_der).digest()).decode('ascii')
  assert mbl.resolve_spki_pin() == expected_b64


def test_resolve_spki_pin_broken_ca(monkeypatch, tmp_path):
  confdir = tmp_path / '.mitmproxy'
  confdir.mkdir()
  (confdir / 'mitmproxy-ca-cert.cer').write_bytes(b'not a cert')
  monkeypatch.setenv('USERPROFILE', str(tmp_path))
  assert mbl.resolve_spki_pin() is None


# ---------- build_launch_cmd ----------


def test_build_cmd_with_pin_uses_spki_list():
  cmd = mbl.build_launch_cmd(r'C:\chrome.exe', 8080, r'C:\work\browser-profile', 'abcDEF123=')
  assert cmd[0] == r'C:\chrome.exe'
  assert '--proxy-server=127.0.0.1:8080' in cmd
  assert r'--user-data-dir=C:\work\browser-profile' in cmd
  assert '--ignore-certificate-errors-spki-list=abcDEF123=' in cmd
  # 整旗豁免不混用（精确成员判断：spki-list 与整旗是不同条目）
  assert '--ignore-certificate-errors' not in cmd
  assert '--no-first-run' in cmd and '--no-default-browser-check' in cmd


def test_build_cmd_without_pin_falls_back_blanket():
  cmd = mbl.build_launch_cmd(r'C:\chrome.exe', 8080, r'C:\p', None)
  assert '--ignore-certificate-errors' in cmd
  assert not any('spki-list' in arg for arg in cmd)


# ---------- ManagedBrowser ----------


def test_launch_success_assigns_job(monkeypatch):
  _FakeProc.raise_on_init = False
  monkeypatch.setattr(mbl.subprocess, 'Popen', _FakeProc)
  calls = _stub_job_calls(monkeypatch)
  browser = mbl.ManagedBrowser(r'C:\chrome.exe', [r'C:\chrome.exe'], r'C:\p')
  assert browser.launch() is True
  assert browser.is_alive() is True
  # Job Object 挂载：KIL_ON_JOB_CLOSE 已进 LimitFlags，assign 已调用
  set_info = [c for c in calls if c[0] == 'set_info'][0][1]
  assert set_info['BasicLimitInformation']['LimitFlags'] & mbl.win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
  assert any(c[0] == 'assign' for c in calls)
  assert browser._job_handle == 'JOB'


def test_launch_popen_failure_returns_false(monkeypatch):
  monkeypatch.setattr(_FakeProc, 'raise_on_init', True)
  monkeypatch.setattr(mbl.subprocess, 'Popen', _FakeProc)
  browser = mbl.ManagedBrowser(r'C:\chrome.exe', [r'C:\chrome.exe'], r'C:\p')
  assert browser.launch() is False
  assert browser.is_alive() is False


def test_launch_job_assign_failure_degrades_not_fails(monkeypatch):
  _FakeProc.raise_on_init = False
  monkeypatch.setattr(mbl.subprocess, 'Popen', _FakeProc)
  monkeypatch.setattr(mbl.win32job, 'CreateJobObject', lambda a, b: (_ for _ in ()).throw(OSError('denied')))
  browser = mbl.ManagedBrowser(r'C:\chrome.exe', [r'C:\chrome.exe'], r'C:\p')
  assert browser.launch() is True
  assert browser._job_handle is None


def test_terminate_running_process(monkeypatch):
  _FakeProc.raise_on_init = False
  monkeypatch.setattr(mbl.subprocess, 'Popen', _FakeProc)
  _stub_job_calls(monkeypatch)
  browser = mbl.ManagedBrowser(r'C:\chrome.exe', [r'C:\chrome.exe'], r'C:\p')
  browser.launch()
  browser.terminate()
  assert browser.is_alive() is False
  assert browser._job_handle is None
  # 幂等：二次调用无副作用
  browser.terminate()


def test_wait_forever_returns_on_exit(monkeypatch):
  _FakeProc.raise_on_init = False
  monkeypatch.setattr(mbl.subprocess, 'Popen', _FakeProc)
  _stub_job_calls(monkeypatch)
  browser = mbl.ManagedBrowser(r'C:\chrome.exe', [r'C:\chrome.exe'], r'C:\p')
  browser.launch()
  browser.terminate()
  browser.wait_forever()  # _proc 已空 → 直接返回，不阻塞


# ---------- sweep_orphans ----------


def test_sweep_orphans_kills_matching_only(monkeypatch, tmp_path):
  profile_dir = str(tmp_path / 'browser-profile')
  target = os.path.normcase(os.path.abspath(profile_dir))
  procs = [
    _FakePsProc(1, ['chrome.exe', f'--user-data-dir={target}']),
    _FakePsProc(2, ['chrome.exe', '--user-data-dir=C:\\other-profile']),
    _FakePsProc(3, None),
  ]
  monkeypatch.setattr(mbl.psutil, 'process_iter', lambda attrs: procs)
  assert mbl.sweep_orphans(profile_dir) == 1
  assert procs[0].terminated is True
  assert procs[1].terminated is False
  assert procs[2].terminated is False
