"""Exercise the whole first launch in one process, including the transition to WebView2."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from archive.store import Store
from desktop import main, welcome


def exercise(folder, action):
    installed = folder/'profile'/'PaoPaoArchive'/'data'
    if action=='inherit':
        Store(installed).demo()
    portable = folder/'portable'
    portable.mkdir()
    target = portable/'data'
    create_dialog = welcome._dialog
    seen = []

    def prepare(*args):
        form = create_dialog(*args)
        form.Opacity = 0
        form.ShowInTaskbar = False
        def on_show(sender, event):
            controls = {str(ctrl.Name):ctrl for ctrl in form.Controls}
            if not controls[action].Enabled:
                form.Close()
                return
            seen.append(action)
            controls[action].PerformClick()
        form.Shown += on_show
        return form

    with patch.dict('os.environ', {'LOCALAPPDATA':str(folder/'profile')}), \
            patch.object(welcome, '_dialog', side_effect=prepare):
        with main.activation(target) as pending:
            selected=main.select_data_dir(portable, None, None, offer=main.offer_inheritance)
            assert selected==target and seen==[action]
            print(action, 'picker complete', flush=True)
            with main.run_local_server(selected) as (url,service):
                state=json.loads(main.fetch_local(url,'/api/vault'))['current']
                assert state['sessions']==(2 if action=='inherit' else 0)
                assert Path(state['directory']) == target
                main.render_window(url,pending,service,verify=True)
                print(action, 'WebView2, tray and close OK',flush=True)
        with main.activation(target) as pending:
            assert pending is not None, 'activation did not release'
    return True


if __name__=='__main__':
    with TemporaryDirectory(prefix='paopao-first-run-') as tmp:
        exercise(Path(tmp).resolve(),sys.argv[1])
