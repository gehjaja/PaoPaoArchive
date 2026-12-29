"""Run the local archive in a Windows WebView2 window."""

import argparse
from contextlib import contextmanager, ExitStack
import ctypes
import json
import logging
import os
from pathlib import Path
import re
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

import uvicorn

from archive.__main__ import lock_archive
from archive.app import create_app
from desktop.inheritance import archive_files_present, existing_library, inherit_archive, preview_archive, source_directory
from desktop.tray import Tray, activation


TITLE = "泡泡档案馆"
SOURCE_ROOT = Path(__file__).resolve().parent.parent
WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
INSTALL_SETTINGS = r"Software\PaoPaoArchive"
_ASSET = re.compile(rb"""(?:src|href)=["'](/assets/[^"']+)["']""")
_RENDER_READY = """Boolean(document.querySelector('main h1')) &&
                  document.title.includes('泡泡档案馆') &&
                  /Chrome|Edg\\//.test(navigator.userAgent)"""


def bundle_directory(source, executable):
    return executable.parent if executable else source


def installed_data_dir():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("无法找到当前 Windows 用户的数据目录。")
    return (Path(local) / "PaoPaoArchive" / "data").resolve()


def data_destination(root, explicit, configured):
    if explicit or configured:
        return Path(explicit or configured).expanduser().resolve()
    return installed_data_dir() if (root / "installed.flag").is_file() else (root / "data").resolve()


def select_data_dir(root, explicit, configured, *, inherit_from=None, offer=None):
    destination = data_destination(root, explicit, configured)
    if inherit_from:
        folder = source_directory(inherit_from, installed_data_dir() if os.environ.get('LOCALAPPDATA') else None)
        inherit_archive(folder, destination, preview=preview_archive(folder))
        return destination
    if existing_library(destination) or explicit or configured:
        return destination
    installed = (root / "installed.flag").is_file()
    if installed:
        legacy = installer_legacy_dir()
        neighbour = (root / "data").resolve()
        if (legacy is None or not archive_files_present(legacy)) and archive_files_present(neighbour):
            legacy = neighbour
        if legacy is not None and (archive_files_present(legacy) or not offer):
            inherit_archive(legacy, destination)
            return destination
    if offer and (not destination.exists() or not any(destination.iterdir())):
        local = installed_data_dir() if not installed and os.environ.get('LOCALAPPDATA') else None
        if not offer(destination, local, installed):
            return None
    return destination


def installer_legacy_dir():
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INSTALL_SETTINGS) as key:
            value, kind = winreg.QueryValueEx(key, "LegacyDirectory")
    except FileNotFoundError:
        return None
    if kind != winreg.REG_SZ or not isinstance(value, str) or (value and not Path(value).is_absolute()):
        raise RuntimeError("安装程序记录的旧版档案目录无效。")
    return Path(value) if value else None


def offer_inheritance(destination, local, installed):
    from desktop.welcome import choose_library
    return choose_library(destination, local, installed)


def pending_upgrade(root, directory):
    """Never consume the installation's first-run flag from a portable or test library."""
    marker = root / 'upgrade.pending'
    flag = root / 'installed.flag'
    if (flag.is_file() and marker.is_file() and not marker.is_symlink()
            and directory == installed_data_dir() and marker.read_bytes() == flag.read_bytes()):
        return marker
    return None


@contextmanager
def run_local_server(directory, *, upgraded=False):
    with lock_archive(directory):
        application = create_app(directory, upgraded=upgraded)
        config = uvicorn.Config(application, host="127.0.0.1", port=0, log_config=None,
                                access_log=False, loop="asyncio", http="h11", ws="none", lifespan="on")
        with config.bind_socket() as listener:
            base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = uvicorn.Server(config)
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, name="archive-backend", daemon=True)
            thread.start()
            try:
                wait_until_listening(server, thread, base_url)
                yield base_url, application.state.service
            finally:
                server.should_exit = True
                thread.join()


def fetch_local(base_url, path, timeout=3):
    with build_opener(ProxyHandler({})).open(base_url + path, timeout=timeout) as response:
        return response.read()


def wait_until_listening(server, thread, base_url):
    deadline = monotonic() + 10
    while thread.is_alive() and monotonic() < deadline:
        if server.started:
            try:
                if json.loads(fetch_local(base_url, "/api/health", timeout=1)) == {"ok": True}:
                    return
            except (URLError, TimeoutError):
                pass
        sleep(0.05)
    raise RuntimeError("本地档案服务未启动。")


def verify_server(fetch):
    if json.loads(fetch("/api/health")) != {"ok": True}:
        raise RuntimeError("本地服务响应异常。")
    assets = {asset.decode("utf-8") for asset in _ASSET.findall(fetch("/"))}
    if not any(asset.endswith(".js") for asset in assets) or not any(asset.endswith(".css") for asset in assets):
        raise RuntimeError("界面静态资源未打包。")
    if not all(fetch(asset) for asset in assets):
        raise RuntimeError("界面静态资源无法读取。")
    library = json.loads(fetch("/api/library"))
    if not all(isinstance(library.get(field), list) for field in ("sessions", "investigators")):
        raise RuntimeError("档案库响应异常。")
    return {"ok": True, "assets": len(assets)}


def render_window(base_url, pending, service, verify=False):
    check_webview2()
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["ALLOW_FILE_URLS"] = False
    window = webview.create_window(TITLE, base_url + "/", width=1240, height=840, min_size=(800, 580),
                                   background_color="#171c18", text_select=True, hidden=verify)
    tray = Tray(pending, service, verify)
    window.events.before_show += tray.attach
    if not verify:
        webview.start(gui="edgechromium", private_mode=True)
        return

    outcome = {"rendered": False}

    def check_window():
        try:
            if window.events.loaded.wait(12):
                deadline = monotonic() + 6
                while monotonic() < deadline:
                    if window.evaluate_js(_RENDER_READY):
                        from System import Action
                        window.native.Invoke(Action(tray.verify_menu))
                        outcome["rendered"] = not tray.ready
                        break
                    sleep(0.1)
        except Exception:
            logging.exception("Windows window smoke check failed")
        finally:
            if not outcome["rendered"]:
                tray.exiting = True
                window.destroy()

    webview.start(check_window, gui="edgechromium", private_mode=True)
    if not outcome["rendered"]:
        raise RuntimeError("WebView2 窗口未呈现档案馆界面。")


def check_webview2():
    if sys.platform != "win32":
        raise RuntimeError("桌面版需要 Windows x64。")
    import winreg

    keys = ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{WEBVIEW2_CLIENT}"),
            (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{WEBVIEW2_CLIENT}"))
    for hive, path in keys:
        try:
            with winreg.OpenKey(hive, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
        except OSError:
            continue
        if isinstance(version, str) and re.fullmatch(r"\d+(?:\.\d+){3}", version) and version != "0.0.0.0":
            return
    raise RuntimeError("未检测到 Microsoft Edge WebView2 Runtime。")


def notify_error(message):
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)
    else:
        print(message, file=sys.stderr)


def write_report(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(args=None):
    parser = argparse.ArgumentParser(description="启动泡泡档案馆桌面版")
    parser.add_argument("--data-dir", type=Path, help="档案和设置目录")
    parser.add_argument("--inherit-from", type=Path, help="从已退出的旧程序或 data 文件夹复制到空档案目录")
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--smoke-test", type=Path, metavar="REPORT", help="检测本地服务和打包资源")
    checks.add_argument("--gui-smoke-test", type=Path, metavar="REPORT", help="检测 WebView2 界面")
    options = parser.parse_args(args)
    report = options.gui_smoke_test or options.smoke_test
    executable = Path(sys.executable) if getattr(sys, "frozen", False) else None
    marker = None
    try:
        root = bundle_directory(SOURCE_ROOT, executable)
        configured = os.getenv("YOG_ARCHIVE_DATA")
        directory = data_destination(root, options.data_dir, configured)
        with ExitStack() as stack:
            pending = stack.enter_context(activation(directory))
            if pending is None:
                if report or options.inherit_from:
                    raise RuntimeError("目标档案已打开，未执行继承或测试。")
                return 0
            offer = offer_inheritance if executable and not report else None
            selected = select_data_dir(root, options.data_dir, configured, inherit_from=options.inherit_from, offer=offer)
            if selected is None:
                return 0
            marker = pending_upgrade(root, directory)
            address, service = stack.enter_context(run_local_server(directory, upgraded=bool(marker)))
            if marker:
                # Leave the flag for a safe retry if backup or migration failed.
                verify_server(lambda path: fetch_local(address, path))
                marker.unlink(missing_ok=True)
                marker = None
            if report:
                result = verify_server(lambda path: fetch_local(address, path))
                result["data_dir"] = str(directory)
                result["upgraded"] = bool(service.store.upgrade_point)
                if options.gui_smoke_test:
                    render_window(address, pending, service, verify=True)
                    result["tray"] = True
                    result["webview2"] = True
                write_report(report, result)
            else:
                render_window(address, pending, service)
    except (Exception, SystemExit) as error:
        if report:
            write_report(report, {"ok": False, "error": str(error)})
        elif marker:
            notify_error(f"暂时无法打开原档案。\n\n{error}\n\n"
                         "请保留原档案和恢复点。处理提示的问题后，双击原来的快捷方式重试。")
        else:
            notify_error(f"无法启动泡泡档案馆。\n\n{error}\n\n"
                         "请确认已安装 Microsoft Edge WebView2，并确保档案目录可写。"
                         "可通过 --data-dir 指定其他目录。")
        return 1
    return 0


if __name__ == "__main__":
    with ExitStack() as stack:
        if sys.stdout is None:
            sys.stdout = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
        if sys.stderr is None:
            sys.stderr = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
        sys.exit(main())

