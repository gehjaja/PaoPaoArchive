"""First-run Windows picker. No filesystem endpoints are exposed to the web UI."""
from pathlib import Path
from threading import Thread

from desktop.inheritance import ARCHIVE_DB, ARCHIVE_SETTINGS, inherit_archive, preview_archive, source_directory


def _choose_folder(owner):
    from System.Windows.Forms import DialogResult, FolderBrowserDialog
    dialog = FolderBrowserDialog()
    try:
        dialog.Description = '选择旧版泡泡档案馆的程序文件夹，或它的 data 文件夹。'
        dialog.ShowNewFolderButton = False
        if dialog.ShowDialog(owner) == DialogResult.OK:
            return Path(dialog.SelectedPath)
    finally:
        dialog.Dispose()


def _dialog(destination, local, installed):
    from System import Action
    from System.Drawing import Color, Font, FontStyle, Point, Size, SizeF
    from System.Windows.Forms import (AutoScaleMode, BorderStyle, Button, CheckBox, DialogResult,
                                      FlatStyle, Form, FormBorderStyle, FormStartPosition, Label,
                                      MessageBox, MessageBoxButtons, MessageBoxIcon, TextBox)
    ink = Color.FromArgb(27, 53, 44)
    faded = Color.FromArgb(72, 92, 82)
    paper = Color.FromArgb(248, 247, 241)
    green = Color.FromArgb(32, 75, 60)
    error = Color.FromArgb(151, 52, 33)
    form = Form()
    form.SuspendLayout()
    form.Name = 'archiveWelcome'
    form.Text = '泡泡档案馆 · ' + ('安装版' if installed else '便携版')
    form.FormBorderStyle = FormBorderStyle.FixedDialog
    form.StartPosition = FormStartPosition.CenterScreen
    form.MaximizeBox = False
    form.AutoScaleDimensions = SizeF(96, 96)
    form.AutoScaleMode = AutoScaleMode.Dpi
    form.ClientSize = Size(620, 318)
    form.Font = Font('Microsoft YaHei UI', 9.5)
    form.BackColor = paper
    form.ForeColor = ink
    current = None
    busy = False

    def control(kind, name, text, x, y, w, h):
        obj = kind()
        obj.Name = name
        obj.Text = text
        obj.Location = Point(x, y)
        obj.Size = Size(w, h)
        if kind == Button:
            obj.FlatStyle = FlatStyle.Flat
            obj.BackColor = Color.White
            obj.FlatAppearance.BorderColor = Color.FromArgb(181, 198, 184)
        elif kind == TextBox:
            obj.ReadOnly = True
            obj.BorderStyle = BorderStyle.FixedSingle
            obj.BackColor = Color.White
        elif kind == Label:
            obj.UseMnemonic = False
        form.Controls.Add(obj)
        return obj

    has_local = bool(local and (local / ARCHIVE_DB).is_file())
    title = control(Label, 'heading', '欢迎使用泡泡档案馆', 24, 21, 568, 41)
    title.Font = Font('Microsoft YaHei UI', 17, FontStyle.Bold)
    intro = control(Label, 'intro', '第一次使用，点「开始使用」就可以导入跑团日志。', 28, 66, 565, 31)
    intro.ForeColor = faded
    summary = control(Label, 'summary', '用过旧版？可以把原来的档案带过来。', 28, 102, 565, 35)
    summary.Font = Font('Microsoft YaHei UI', 11, FontStyle.Bold)
    status = control(Label, 'status', '选择旧程序所在的文件夹就行。我们会检查团次和调查员数量，再请你确认。',
                     28, 142, 564, 56)
    status.ForeColor = faded
    choose = control(Button, 'browse', '选择旧版文件夹…', 28, 200, 160, 35)
    previous = control(Button, 'installed', '读取本机安装版', 196, 200, 155, 35)
    previous.Visible = has_local
    details = control(Button, 'details', '查看位置与选项  ▾', 412, 200, 180, 35)
    details.FlatAppearance.BorderSize = 0
    details.BackColor = paper
    origin = control(Label, 'fromCaption', '旧档案', 28, 253, 88, 27)
    source = control(TextBox, 'source', '尚未选择旧档案', 115, 250, 477, 28)
    target = control(Label, 'toCaption', '存放位置', 28, 294, 88, 27)
    output = control(TextBox, 'destination', str(destination), 115, 291, 477, 28)
    settings = control(CheckBox, 'settings', '复制模型设置和当前 Windows 用户的加密密钥', 28, 329, 560, 26)
    settings.Enabled = False
    notice = control(Label, 'notice', '档案中有私人剧情，请勿分享整个文件夹。换电脑后需要重新配置密钥。',
                     28, 365, 564, 44)
    notice.ForeColor = faded
    options = (origin, source, target, output, settings, notice)
    expanded = False
    for obj in options:
        obj.Visible = False
    blank = control(Button, 'blank', '开始使用', 391, 256, 201, 42)
    cancel = control(Button, 'cancel', '退出', 285, 256, 92, 42)
    apply = control(Button, 'inherit', '继承并打开', 391, 256, 201, 42)
    apply.Enabled = False
    apply.Visible = False
    for button in (apply, blank):
        button.BackColor = green
        button.ForeColor = Color.White
        button.FlatAppearance.BorderColor = green
    cancel.DialogResult = DialogResult.Cancel
    form.CancelButton = cancel
    form.AcceptButton = blank

    def scale(n):
        return round(n * form.ClientSize.Width / 620)

    def choices():
        # Keep a single clear primary action. A failed preview must leave a way out.
        choose.Visible = current is None or expanded
        previous.Visible = has_local and (current is None or expanded)
        blank.Visible = current is None or expanded
        details.Left = scale(28 if current is not None and not expanded else 412)
        details.Text = '收起选项  ▴' if expanded else ('更多选项  ▾' if current else '查看位置与选项  ▾')

    def toggle_details(sender, args):
        nonlocal expanded
        expanded = not expanded
        extra = 169 if expanded else 0
        form.SuspendLayout()
        form.ClientSize = Size(form.ClientSize.Width, scale(318 + extra))
        for button in (apply, blank, cancel):
            button.Top = scale(256 + extra)
        for obj in options:
            obj.Visible = expanded
        choices()
        form.ResumeLayout(True)
        if expanded:
            from System.Windows.Forms import Screen
            area = Screen.FromControl(form).WorkingArea
            form.Top = max(area.Top, min(form.Top, area.Bottom - form.Height))

    def describe(sender=None, args=None):
        if not current or busy:
            return
        status.Text = ('包含模型设置和加密密钥，可在选项中取消。' if settings.Checked else '保留原文、画像、知情权限和放映进度。') + \
                      '\n新旧档案各自保存，自动归档需在新副本中重新开启。'
        status.ForeColor = faded

    def show_error(exc):
        status.Text = str(exc)[:142] or '无法复制档案。请确认旧版已退出，并检查目录权限。'
        status.ForeColor = error
        if current:
            choose.Visible = True
            previous.Visible = has_local
            details.Left = scale(412)

    def inspect(path):
        nonlocal current
        if path is None:
            return
        current = None
        title.Text = '检查旧档案'
        notice.Text = '档案中有私人剧情，请勿分享整个文件夹。换电脑后需要重新配置密钥。'
        intro.Text = '只会复制到新目录，原档案会保留。'
        blank.Text = '新建空白档案'
        blank.Left = scale(28)
        blank.Width = scale(159)
        blank.BackColor = Color.White
        blank.ForeColor = ink
        blank.FlatAppearance.BorderColor = Color.FromArgb(181, 198, 184)
        apply.Visible = True
        form.AcceptButton = apply
        source.Text = str(path)
        apply.Enabled = settings.Checked = settings.Enabled = False
        summary.Text = '尚未选择有效的档案。'
        try:
            folder = source_directory(path, local)
            if folder.is_relative_to(destination) or destination.is_relative_to(folder):
                raise ValueError('请选择与新档案位置相互独立的旧目录。')
            current = preview_archive(folder)
            source.Text = str(current.directory)
            same = local is not None and current.directory == local.resolve()
            title.Text = '找到了本机安装版的档案' if same else '找到了你的旧档案'
            intro.Text = '核对下面的数量，点「继承并打开」就能接着用。原档案会保留。'
            previous.Text = '重新读取' if same else '读取本机安装版'
            choose.Text = '选择其他文件夹…'
            summary.Text = f'{current.sessions} 团  ·  {current.investigators} 名调查员  ·  {current.points} 个恢复点'
            notice.Text = f'旧档案约 {current.size/1048576:.1f} MB。请勿分享整个文件夹。换电脑后需要重新配置密钥。'
            settings.Enabled = settings.Checked = current.includes(ARCHIVE_SETTINGS)
            describe()
            apply.Enabled = True
        except Exception as exc:
            show_error(exc)
        choices()

    def browse(sender, args):
        try:
            inspect(_choose_folder(form))
        except Exception as exc:
            show_error(exc)

    def start_empty(sender, args):
        if (current or has_local) and MessageBox.Show(form, '确定跳过已找到的档案，打开空白档案吗？原数据不会删除。',
                                       form.Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes:
            return
        form.DialogResult = DialogResult.OK

    def set_busy(value):
        nonlocal busy
        busy = value
        for button in (blank, choose, previous, details, cancel, apply):
            button.Enabled = not busy
        settings.Enabled = not busy and current.includes(ARCHIVE_SETTINGS)
        form.UseWaitCursor = busy

    def start_copy(sender, args):
        if busy or not current:
            return
        info, include_settings = current, settings.Checked
        set_busy(True)
        status.ForeColor = green
        status.Text = '正在复制并校验档案和恢复点。图片较多时可能需要几分钟。'

        def finish(problem):
            set_busy(False)
            if problem:
                if '另一个泡泡档案馆进程' in problem:
                    problem = '旧版正在使用这份档案。请先从右下角托盘退出旧版，再点「继承并打开」。'
                show_error(problem)
            else:
                form.DialogResult = DialogResult.OK

        def copy():
            problem = None
            try:
                inherit_archive(info.directory, destination, preview=info, settings=include_settings)
            except (Exception, SystemExit) as exc:
                problem = str(exc) or '档案复制未完成。请检查旧版目录。'
            form.BeginInvoke(Action(lambda: finish(problem)))

        Thread(target=copy, name='archive-inherit').start()

    def closing(sender, args):
        if busy:
            args.Cancel = True

    choose.Click += browse
    details.Click += toggle_details
    settings.CheckedChanged += describe
    previous.Click += lambda sender, args: inspect(local)
    blank.Click += start_empty
    apply.Click += start_copy
    form.FormClosing += closing
    if has_local:
        inspect(local)
    form.ResumeLayout(True)
    return form


def choose_library(destination, local, installed):
    import clr
    clr.AddReference('System.Windows.Forms')
    clr.AddReference('System.Drawing')
    from System.Threading import ApartmentState, Thread as UIThread, ThreadStart
    from System.Windows.Forms import Application, DialogResult

    result = []

    def show():
        try:
            Application.EnableVisualStyles()
            form = _dialog(destination, local, installed)
            try:
                result.append(form.ShowDialog() == DialogResult.OK)
            finally:
                form.Dispose()
        except Exception as exc:
            result.append(exc)

    thread = UIThread(ThreadStart(show))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    thread.Join()
    if isinstance(result[0], Exception):
        raise result[0]
    return result[0]
