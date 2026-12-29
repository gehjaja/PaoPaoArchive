"""Drive the native first-run dialog in a private temporary library on Windows."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from archive.store import Store
from desktop import welcome


def exercise(root, out):
    source = root / '安装版' / 'data'
    target = root / '便携版' / 'data'
    store = Store(source)
    store.demo()
    store.recovery_point('daily')
    (source/'settings.json').write_text('{"text_model":"demo-model"}','utf8')
    (source/'appearance.json').write_text('{"theme":2}','utf8')
    config = {'config':{'enabled': True, 'folders':[]},'tasks':[],'seen':{'demo.txt':[1,2]}}
    (source/'intake.json').write_text(json.dumps(config),'utf8')
    original = welcome._dialog
    cases = {}

    def run(action, dest, local, installed=False):
        failures = []
        def visible_dialog(*args):
            from System.Drawing import Bitmap
            from System.Drawing.Imaging import ImageFormat
            form = original(*args)
            form.ShowInTaskbar = False
            form.Opacity = 0
            def on_show(sender, event):
                try:
                    controls = {str(child.Name): child for child in form.Controls}
                    assert not controls['installed'].Visible
                    assert controls['inherit'].Enabled == bool(local)
                    assert controls['blank'].Visible == controls['browse'].Visible == (not local)
                    assert controls['details'].Visible
                    assert not controls['source'].Visible and not controls['destination'].Visible
                    assert not controls['settings'].Visible
                    if action in ('cancel','blank'):
                        if action=='blank':
                            assert form.AcceptButton == controls['blank']
                            assert controls['blank'].Enabled
                        controls[action].PerformClick()
                        return
                    if not local:
                        controls['browse'].PerformClick()
                    caption = str(controls['summary'].Text)
                    assert '2 团' in caption and '1 名调查员' in caption and '1 个恢复点' in caption, caption
                    assert controls['settings'].Checked and controls['inherit'].Enabled
                    assert form.AcceptButton == controls['inherit']
                    assert Path(str(controls['source'].Text)) == source
                    assert Path(str(controls['destination'].Text)) == dest
                    if action=='without-settings':
                        controls['details'].PerformClick()
                        assert controls['settings'].Visible and controls['destination'].Visible
                        assert controls['blank'].Visible and controls['browse'].Visible
                        controls['settings'].Checked = False
                    else:
                        controls['details'].PerformClick()
                        assert controls['installed'].Visible
                        controls['installed'].PerformClick()
                        controls['details'].PerformClick()
                        assert not controls['source'].Visible and controls['inherit'].Enabled
                    image = Bitmap(form.Width,form.Height)
                    try:
                        from System.Drawing import Rectangle
                        form.DrawToBitmap(image,Rectangle(0,0,form.Width,form.Height))
                        image.Save(str(out / ('继承窗口-'+action+'.png')),ImageFormat.Png)
                    finally:
                        image.Dispose()
                    controls['inherit'].PerformClick()
                except BaseException as error:
                    failures.append(repr(error))
                    form.Close()
            form.Shown += on_show
            return form
        with patch.object(welcome,'_dialog',side_effect=visible_dialog), \
                patch.object(welcome,'_choose_folder',return_value=source.parent):
            chosen=welcome.choose_library(dest,local,installed)
        assert not failures,failures
        cases[action]=dict(继续启动=chosen,已复制=(dest/'archive.sqlite3').exists())
        return chosen

    assert not run('cancel',target,source)
    assert not target.exists()
    assert run('blank',target,None,True)
    assert not target.exists()
    assert run('installed',target,source)
    assert len(Store(target).library()['sessions'])==2
    assert (target/'settings.json').read_bytes()==(source/'settings.json').read_bytes()
    assert (target/'appearance.json').read_bytes()==(source/'appearance.json').read_bytes()
    assert json.loads((source/'intake.json').read_text('utf8'))==config
    config['config']['enabled']=False
    assert json.loads((target/'intake.json').read_text('utf8'))==config
    dest=root/'新安装'/'data'
    assert run('without-settings',dest,None,True)
    assert not (dest/'settings.json').exists()
    assert len(Store(dest).library()['sessions'])==2
    print(cases)
    (out/'继承窗口.json').write_text(json.dumps(cases,indent=2,ensure_ascii=False),'utf8')


if __name__=='__main__':
    out=Path(os.environ['PAO_VERIFY_OUT'])/'截图'
    out.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory() as temp:
        exercise(Path(temp),out)
