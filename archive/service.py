import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import RLock, Event
from time import monotonic, strftime
from urllib.parse import urlsplit

from . import dsh
from .analysis import analyze_chunk, chunks, combine_chunks, _usage
from .providers import ProviderError, generate_image, make_request, protect_secret, read_secret, validate_endpoint
from .store import encode


DEFAULT_SETTINGS = {
    'text_source': 'api', 'dsh_provider': '', 'dsh_model': '', 'image_enabled': False,
    'text_url': '', 'text_model': '', 'text_prompt': '',
    'image_url': '', 'image_model': '', 'image_style': '旧报摄影与细腻写实插画，墨绿和低饱和暖灰，克制的档案风格',
    'auto_portraits': False,
}
MODEL_KINDS = ('text', 'image')


class Service:
    def __init__(self, store):
        self.store = store
        self.settings_path = store.directory / 'settings.json'
        self.settings_lock = RLock()
        self.stopping = Event()
        self.log_lock = RLock()
        self.image_epoch = 0
        self.pending_images = {}
        self.interruptions = {}
        self.calls = {}
        self.task_usage = {}
        self.usage_reports = {}
        self.analyzing = set()
        self.jobs = ThreadPoolExecutor(max_workers=2, thread_name_prefix='archive')

    def close(self):
        self.stopping.set()
        self.jobs.shutdown(wait=True)

    def connection_event(self, event):
        # Only internal event labels. Never store request text, identities or secrets.
        path = self.store.directory / 'connection.log'
        try:
            with self.log_lock:
                if path.exists() and path.stat().st_size > 128 * 1024:
                    path.replace(path.with_suffix('.previous.log'))
                with path.open('a', encoding='utf8') as f:
                    f.write(strftime('%Y-%m-%d %H:%M:%S ') + event + '\n')
        except OSError:
            pass

    def tray_status(self):
        with self.store.connect() as db:
            rows = db.execute("SELECT progress,error FROM sessions WHERE status IN ('queued','running')").fetchall()
        progress = '空闲'
        if rows:
            values = '、'.join(str(row[0]) + '%' for row in rows[:2])
            progress = ('等待重连' if any(row[1] for row in rows) else '分析中') + ' ' + values
            if len(rows) > 2:
                progress += f' 等{len(rows)}团'
        with self.settings_lock:
            source = self._settings()['text_source']
        if source != 'dsh':
            return '自定义 API', progress
        try:
            dsh.call('/status')
            return 'DSH 已连接', progress
        except ProviderError:
            return 'DSH 离线', progress

    def _background_request(self, identifier, settings):
        send = dsh.request_for(settings)

        def request(path, payload):
            deadline = monotonic() + 1800
            waiting = False
            while not self.stopping.is_set():
                self.check_interruption(identifier)
                try:
                    if waiting:
                        if monotonic() >= deadline:
                            raise ProviderError('等待 DSH 超过 30 分钟，断点已保存。连接恢复后请继续生成卷宗。')
                        dsh.call('/status')
                        with self.settings_lock:
                            current = self._settings()
                        if any(current[k] != settings[k] for k in ('text_source', 'dsh_model', 'dsh_provider')):
                            raise ProviderError('等待期间模型设置已更改，请确认模型后手动继续。')
                        if self.stopping.is_set():
                            break
                        self.store.analysis_wait(identifier, '')
                        self.connection_event('连接恢复，继续未发送的分段')
                        waiting = False
                    return send(path, payload)
                except dsh.Offline:
                    if not waiting:
                        self.connection_event('发送前离线，等待重连')
                        self.store.analysis_wait(identifier, 'DSH 离线，已暂停。每 10 秒重连，30 分钟内恢复后自动继续。')
                        waiting = True
                    self.stopping.wait(10)
                except dsh.Uncertain:
                    self.connection_event('已提交的请求结果未知，暂停等待确认')
                    raise
            raise ProviderError('应用退出，断点已保存。下次打开可继续生成卷宗。')
        return request

    def _settings(self):
        settings = DEFAULT_SETTINGS.copy()
        if self.settings_path.is_file():
            settings.update(json.loads(self.settings_path.read_text(encoding='utf-8')))
        return settings

    def _public_settings(self, settings):
        result = {field: settings[field] for field in DEFAULT_SETTINGS}
        result['image_epoch'] = self.image_epoch
        for kind in MODEL_KINDS:
            try:
                result[f'{kind}_key_set'] = bool(read_secret(kind, settings.get(f'{kind}_protected', '')))
            except ProviderError as error:
                result[f'{kind}_key_set'] = False
                result[f'{kind}_key_error'] = str(error)
        return result

    def get_settings(self):
        with self.settings_lock:
            return self._public_settings(self._settings())

    def import_target(self):
        """Describe only the effective destination. Preview never contacts a provider."""
        with self.settings_lock:
            try:
                config = self._settings()
                dsh_source = config['text_source'] == 'dsh'
                model = config['dsh_model' if dsh_source else 'text_model'].strip()
                channel = config['dsh_provider'] if dsh_source else urlsplit(config['text_url']).hostname
                if not channel or not model:
                    return None
                portraits = all(config[k] for k in ('auto_portraits', 'image_enabled', 'image_url', 'image_model'))
                # Include paths and billing choices in the check, not in the UI label.
                fields = ['text_source', 'dsh_provider', 'dsh_model'] if dsh_source else ['text_source','text_url','text_model','text_protected']
                if portraits:
                    fields += ['image_url','image_model','image_protected']
                token = hashlib.sha256(encode([config.get(k) for k in fields]).encode()).hexdigest()
                return dict(source=config['text_source'],channel=channel,model=model,
                            portraits=portraits,token=token)
            except (OSError, AttributeError, TypeError, ValueError):
                # Damaged model settings must not block local-only archiving.
                return None

    def update_settings(self, changed):
        with self.settings_lock:
            settings = self._settings()
            previous = settings.copy()
            for field in DEFAULT_SETTINGS:
                if field not in changed:
                    continue
                value = changed[field]
                if field.endswith('_model'):
                    value = value.strip()
                settings[field] = validate_endpoint(value) if field.endswith('_url') and value else value
            for kind in MODEL_KINDS:
                field = f'{kind}_key'
                if field in changed:
                    settings[f'{kind}_protected'] = protect_secret(kind, changed[field])
            if settings['text_source'] == 'dsh' and not (settings['dsh_model'] and settings['dsh_provider']):
                raise ProviderError('请先同步 DSH 当前聊天模型。')
            if any(previous.get(k)!=settings.get(k) for k in
                   ('text_source','text_url','text_model','dsh_provider','dsh_model','text_protected')):
                from .life_data import revoke_auto
                with self.store.connect() as db:
                    revoke_auto(db)
            response = self._public_settings(settings)
            temporary = self.settings_path.with_suffix('.tmp')
            try:
                temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(temporary, self.settings_path)
            finally:
                temporary.unlink(missing_ok=True)
            if changed.get('image_enabled') is False:
                self.image_epoch += 1
                for job, person in list(self.pending_images.items()):
                    if job.cancel():
                        self.store.portrait_progress(person, portrait_status='failed', portrait_error='生图功能已关闭，排队任务已取消。')
            response["image_epoch"] = self.image_epoch
            return response

    def check_image(self, epoch):
        with self.settings_lock:
            if epoch != self.image_epoch or not self._settings()['image_enabled']:
                raise ProviderError('生图功能已关闭，前往设置开启')

    def sync_dsh(self):
        selected = dsh.call('/sync')
        if not all(isinstance(selected.get(k), str) and selected[k].strip() for k in ('provider', 'model')):
            raise ProviderError('请先选择可用的 DSH 模型。')
        return self.update_settings({'text_source': 'dsh', 'dsh_model': selected['model'],
                                     'dsh_provider': selected['provider']})

    def test_text_settings(self, changed):
        with self.settings_lock:
            settings = self._settings()
            if changed.get('text_source', settings['text_source']) == 'dsh':
                request = dsh.request_for(settings)
                model = settings['dsh_model']
            else:
                url = changed.get('text_url', settings['text_url'])
                model = changed.get('text_model', settings['text_model']).strip()
                if not url.strip() or not model:
                    raise ValueError('请填写文本分析的 API 地址和模型名称，再测试连接。')
                if 'text_key' in changed:
                    key = os.environ.get('YOG__TEXT_KEY', '').strip() or changed['text_key'].strip()
                else:
                    key = read_secret('text', settings.get('text_protected', ''))
                request = make_request(url, key)
        sample = {'id': 1, 'line': 1, 'speaker': '示例守密人', 'role': 'keeper', 'kind': 'story',
                  'text': '内置虚构日志：调查员来到空车站，翻开蓝色封面的笔记本。'}
        analyze_chunk([sample], {'text_model': model}, request)
        return {'ok': True}

    def configured(self, kind):
        with self.settings_lock:
            settings = self._settings()
            if kind == 'image':
                self.check_image(self.image_epoch)
            use_dsh = kind == 'text' and settings['text_source'] == 'dsh'
            if use_dsh:
                dsh.request_for(settings)
                settings['text_model'] = settings['dsh_model']
            model_field = f'{kind}_model'
            settings[model_field] = settings[model_field].strip()
            if not use_dsh and (not settings[f'{kind}_url'] or not settings[model_field]):
                label = '文本分析' if kind == 'text' else '画像生成'
                raise ValueError(f'请先在设置中配置{label}的 API 地址和模型。')
            key = '' if use_dsh else read_secret(kind, settings.get(f'{kind}_protected', ''))
            config = {field: settings[field] for field in DEFAULT_SETTINGS}
            epoch = self.image_epoch
            config['_check_image'] = lambda: self.check_image(epoch)
            if kind == 'text' and config['image_enabled'] and config['auto_portraits'] and config['image_url'] and config['image_model']:
                try:
                    config['_image_secret'] = read_secret('image', settings.get('image_protected', ''))
                except ProviderError:
                    # Text analysis can still complete. Settings shows the image key error.
                    pass
            return config, key

    def check_interruption(self,identifier):
        reason=self.interruptions.get(identifier)
        if reason:
            raise ProviderError(reason+'，已保留完成的分析分段。')

    def queue_analysis(self, identifier, reset=False, config=None, *, finished=None):
        settings, secret = config or self.configured('text')
        with self.store.lock:
            if identifier not in self.analyzing and self.store.queue_analysis(identifier, reset):
                self.interruptions.pop(identifier,None)
                self.calls[identifier]=0
                self.task_usage[identifier]={}
                self.usage_reports[identifier]=0
                self.analyzing.add(identifier)
                self.jobs.submit(self._run_analysis, identifier, settings, secret, finished)
        return self.store.get_session(identifier)

    def _run_analysis(self, identifier, settings, secret, finished):
        try:
            self._analyze(identifier, settings, secret)
        finally:
            with self.store.lock:
                self.analyzing.discard(identifier)
            # Intake acquires its own lock before the store lock. Notify it only
            # after releasing the store, once any automatic chapters are done.
            if finished is not None:
                finished(identifier)

    def counted_request(self, identifier, submit, path, payload):
        self.calls[identifier]=self.calls.get(identifier,0)+1
        response=submit(path,payload)
        usage=_usage(response)
        if usage:
            self.usage_reports[identifier]=self.usage_reports.get(identifier,0)+1
        totals=self.task_usage.setdefault(identifier,{})
        for key,value in usage.items():
            totals[key]=totals.get(key,0)+value
        return response

    def analysis_usage(self, identifier):
        return dict(calls=self.calls.get(identifier,0),
                    usage=dict(self.task_usage.get(identifier,{})),
                    usage_reports=self.usage_reports.get(identifier,0))

    def _analyze(self, identifier, settings, secret):
        try:
            self.check_interruption(identifier)
            session = self.store.get_session(identifier)
            parts = chunks(session['messages'])
            if not parts:
                raise ValueError('日志中没有可供分析的消息。')
            source = settings.get('text_source', 'api')
            channel = settings['dsh_provider'] if source == 'dsh' else settings['text_url']
            signature = hashlib.sha256(encode([source, channel, settings['text_model'],
                                              settings['text_prompt'], parts]).encode('utf-8')).hexdigest()
            cached = self.store.checkpoints(identifier)
            if cached.get(-1, {}).get('signature') != signature:
                self.store.clear_checkpoints(identifier)
                self.store.checkpoint(identifier, -1, {'signature': signature, 'source': source, 'channel': channel, 'model': settings['text_model']})
                cached = {}
            submit = (self._background_request(identifier, settings) if source == 'dsh' else make_request(settings['text_url'], secret))
            def request(path,payload):
                self.check_interruption(identifier)
                return self.counted_request(identifier,submit,path,payload)
            self.store.analysis_progress(identifier, (len(cached) - int(-1 in cached)) * 90 // len(parts))
            results = []
            for index, part in enumerate(parts):
                result = cached.get(index)
                if result is None:
                    try:
                        result = analyze_chunk(part, settings, request)
                    except (ProviderError, ValueError) as exc:
                        if source == 'dsh':
                            self.connection_event(f'第 {index+1}/{len(parts)} 段未完成，已保存 {index} 段')
                        raise ProviderError(f'第 {index+1}/{len(parts)} 段分析失败，已保存 {index} 段。{exc}') from exc
                    self.store.checkpoint(identifier, index, result)
                results.append(result)
                self.store.analysis_progress(identifier, (index + 1) * 90 // len(parts))
            self.check_interruption(identifier)
            result = combine_chunks(results)
            if session.get('sample'):
                result['sample'] = True
            people = self.store.complete_analysis(identifier, result)
        except (ProviderError, ValueError) as error:
            self.store.fail_analysis(identifier, str(error))
            return
        except Exception:
            self.store.fail_analysis(identifier, '整理日志时出现异常，可查看原文并重试。')
            return
        from .life import generate
        for person in people:
            if self.stopping.is_set():
                break
            try:
                generate(self.store,self,person,identifier,automatic=True)
            except Exception:
                # Missing chapters can be retried without repeating the log analysis.
                self.connection_event('传记续写失败，卷宗已保留，可在个人传记中补写缺章')
        if '_image_secret' in settings:
            try:
                for person in people:
                    self.queue_portrait(person, config=(settings, settings['_image_secret']), session_id=identifier,
                                        reuse_existing=True)
            except (ProviderError, ValueError):
                # The dossier is already saved. Its portrait can be generated from the person page.
                pass

    def queue_portrait(self, identifier, regenerate=False, config=None, *, session_id=None, note='', reuse_existing=False,
                       reuse_scoped=False, scope='single', scope_token=None):
        settings, secret = config or self.configured('image')
        settings['_check_image']()
        scope = 'auto' if reuse_existing else scope
        queued = self.store.queue_portrait(identifier, regenerate, session_id=session_id, reuse_existing=reuse_existing,
                                           reuse_scoped=reuse_scoped, scope=scope, scope_token=scope_token)
        if queued:
            with self.settings_lock:
                job = self.jobs.submit(self._portrait, identifier, settings, secret, session_id, note.strip(), scope, scope_token)
                self.pending_images[job] = identifier
                job.add_done_callback(self._image_done)
        person = self.store.get_investigator(identifier)
        if reuse_existing:
            person['portrait_job_queued'] = queued
        return person

    def _image_done(self, job):
        with self.settings_lock:
            self.pending_images.pop(job, None)

    def _portrait(self, identifier, settings, secret, session_id, note, scope, scope_token):
        try:
            self.store.portrait_progress(identifier, portrait_status='running')
            person = self.store.get_investigator(identifier)
            appearance = self.store.portrait_appearance(identifier, session_id) or '原始日志没有可用外貌设定'
            appearance = appearance.rstrip()
            if not appearance.endswith(('。', '！', '？', '.', '!', '?')):
                appearance += '。'
            creative = ('镜头采用胸像构图，背景为低调的档案室。外貌中缺失的视觉细节允许绘图模型补全，'
                        '生成画面中的新增细节仅用于创作。')
            prompt = ('绘制一幅虚构的 COC 调查员档案画像，只输出画面，画面内无文字、标签和水印。\n'
                      f"职业：{person.get('occupation', '') or '未知'}。"
                      f"年龄：{person.get('age', '') or '未知'}。"
                      f"本团原始或人工确认的外貌：{appearance}\n"
                      f"团内画风：{settings['image_style']}。\n绘图创作补全：{creative}")
            if note:
                prompt += '\n守密人指定的本版画像变化：' + note
            image = self.store.get_image(identifier, 'reference')
            reference = (image['data'], image['mime']) if image else None
            if reference:
                prompt += '\n参考图用于辨认角色，发型和衣着以本团外貌设定为准。'
            settings['_check_image']()
            data, mime, usage = generate_image(settings, secret, prompt, reference)
            self.store.complete_portrait(identifier, mime, data, session_id=session_id, note=note, scope=scope,
                                         scope_token=scope_token, portrait_prompt=prompt,
                                         creative_appearance=creative, portrait_usage=usage)
        except (ProviderError, ValueError) as error:
            self.store.portrait_progress(identifier, portrait_status='failed', portrait_error=str(error))
        except Exception:
            self.store.portrait_progress(identifier, portrait_status='failed',
                                         portrait_error='生成画像时出现异常，请重试。')

