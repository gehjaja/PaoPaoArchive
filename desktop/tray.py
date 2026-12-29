"""Single-instance notification for each archive and Windows Forms tray UI."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import hashlib
import os
import sys
from threading import Thread, Event


@contextmanager
def activation(directory):
    """Keep the event alive across startup so a fast second click is not lost."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    identity = hashlib.sha256(os.path.normcase(str(directory)).encode()).hexdigest()
    ctypes.set_last_error(0)
    event = kernel.CreateEventW(None, False, False, 'Local\\PaoPaoArchive-' + identity)
    status = ctypes.get_last_error()
    if not event:
        raise ctypes.WinError(status)
    try:
        if status == 183:  # ERROR_ALREADY_EXISTS
            if not kernel.SetEvent(event):
                raise ctypes.WinError(ctypes.get_last_error())
            yield None
        else:
            yield lambda: kernel.WaitForSingleObject(event, 0) == 0
    finally:
        kernel.CloseHandle(event)


class Tray:
    def __init__(self, pending, service, verify=False):
        self.service = service
        self.stop = Event()
        self.summary = "正在检查连接…"
        self.pending = pending
        self.verify = verify
        self.exiting = False
        self.ready = False

    def attach(self, window):
        # before_show runs on the WinForms thread, after pywebview loads CLR.
        from System.Drawing import Icon, SystemIcons
        from System.Windows.Forms import ContextMenuStrip, NotifyIcon, Timer, ToolStripMenuItem
        self.form = window.native
        self.timer = Timer()
        self.timer.Interval = 250
        self.timer.Tick += self.tick
        self.timer.Start()
        self.icon = NotifyIcon()
        self.form.FormClosed += self.dispose
        self.menu = ContextMenuStrip()
        self.open_item = ToolStripMenuItem('打开泡泡档案馆')
        self.quit_item = ToolStripMenuItem('退出泡泡档案馆')
        self.open_item.Click += self.restore
        self.quit_item.Click += self.quit
        self.status_item = ToolStripMenuItem(self.summary)
        self.status_item.Enabled = False
        self.menu.Items.Add(self.status_item)
        self.menu.Items.Add(self.open_item)
        self.menu.Items.Add(self.quit_item)
        self.icon.ContextMenuStrip = self.menu
        self.icon.Icon = Icon.ExtractAssociatedIcon(sys.executable) or SystemIcons.Application
        self.icon.Text = '泡泡档案馆 · 点击打开，右键退出'
        self.icon.MouseClick += self.click
        self.icon.Visible = True
        self.form.FormClosing += self.close_to_tray
        self.ready = True
        if not self.verify:
            Thread(target=self.monitor, daemon=True, name='archive-link').start()

    def monitor(self):
        last = None
        while not self.stop.is_set():
            try:
                link, progress = self.service.tray_status()
                self.summary = link + ' · ' + progress
                if link != last and link.startswith('DSH'):
                    self.service.connection_event(link)
                last = link
            except Exception:
                self.summary = '状态暂时不可用'
            self.stop.wait(10)

    def tick(self, sender, args):
        if self.status_item.Text != self.summary:
            self.status_item.Text = self.summary
            self.icon.Text = ('泡泡档案馆 · ' + self.summary)[:63]
        if getattr(self.service,'intake_notice',''):
            self.icon.BalloonTipTitle='泡泡档案馆'
            self.icon.BalloonTipText=self.service.intake_notice
            self.service.intake_notice=''
            self.icon.ShowBalloonTip(4000)
        if self.pending():
            self.restore()

    def click(self, sender, args):
        from System.Windows.Forms import MouseButtons
        if args.Button == MouseButtons.Left:
            self.restore()

    def restore(self, sender=None, args=None):
        from System.Windows.Forms import FormWindowState
        if self.exiting:
            return
        self.form.Show()
        if self.form.WindowState == FormWindowState.Minimized:
            self.form.WindowState = FormWindowState.Normal
        self.form.BringToFront()
        self.form.Activate()

    def close_to_tray(self, sender, args):
        from System.Windows.Forms import CloseReason
        if not self.exiting and args.CloseReason == CloseReason.UserClosing and self.icon.Visible:
            args.Cancel = True
            self.form.Hide()
            if not self.verify:
                self.icon.BalloonTipTitle = '泡泡档案馆仍在后台运行'
                self.icon.BalloonTipText = '点击托盘图标或重新打开快捷方式即可返回。右键菜单可完全退出。'
                self.icon.ShowBalloonTip(2500)

    def quit(self, sender=None, args=None):
        self.exiting = True
        self.form.Close()

    def dispose(self, sender, args):
        self.stop.set()
        self.timer.Stop()
        self.timer.Dispose()
        self.icon.Visible = False
        self.icon.Dispose()
        self.menu.Dispose()
        self.ready = False

    def verify_menu(self):
        if not self.ready or not self.icon.Visible:
            raise RuntimeError('托盘图标未初始化。')
        self.form.Opacity = 0
        self.open_item.PerformClick()
        if not self.form.Visible:
            raise RuntimeError('托盘菜单未恢复窗口。')
        self.form.Close()
        if self.form.Visible or self.form.IsDisposed:
            raise RuntimeError('窗口未正确隐藏到托盘。')
        self.open_item.PerformClick()
        if not self.form.Visible:
            raise RuntimeError('隐藏后无法重新打开。')
        self.quit_item.PerformClick()

