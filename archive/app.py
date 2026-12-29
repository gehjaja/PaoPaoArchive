import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .exports import attachment, dossier_html, dossier_md
from .group_portrait import register_group_portrait
from .import_review import ImportPlan, confirm_imports, open_local_log, preview_imports, source_list
from .reading import ReadingPosition, last_read, positions, save_position
from .memoir import register_memoir
from .player_dossier import register_player_dossiers
from .providers import MAX_IMAGE_BYTES, validate_image
from .service import Service
from .screening import register_screening
from .statistics import register_statistics, session_statistics
from .store import Busy, MAX_BACKUP, Store
from .world import register_world


ROOT = Path(__file__).resolve().parent.parent
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_BATCH_BYTES = 80 * 1024 * 1024
Line = Annotated[str, Field(max_length=300)]
Prose = Annotated[str, Field(max_length=30000)]


class SessionPatch(BaseModel):
    title: Line | None = None
    module: Line | None = None
    era: Line | None = None
    date: Line | None = None
    summary: Prose | None = None
    recap: Prose | None = None
    ending: Prose | None = None


class RawSearchQuery(BaseModel):
    q: str = Field(max_length=200)
    page: int = Field(default=1, ge=1, le=2**31 - 1)
    limit: int = Field(default=30, ge=1, le=50)


class InvestigatorPatch(BaseModel):
    name: Line | None = None
    player: Line | None = None
    age: Line | int | None = None
    occupation: Line | None = None
    appearance: Prose | None = None
    personality: Prose | None = None
    bio: Prose | None = None
    status: Prose | None = None


class SettingsPatch(BaseModel):
    image_enabled: bool | None = None
    text_source: Literal['api', 'dsh'] | None = None
    text_url: Line | None = None
    text_model: Line | None = None
    text_key: Annotated[str, Field(max_length=4096)] | None = None
    text_prompt: Prose | None = None
    image_url: Line | None = None
    image_model: Line | None = None
    image_key: Annotated[str, Field(max_length=4096)] | None = None
    image_style: Prose | None = None
    auto_portraits: bool | None = None


class Action(BaseModel):
    consent: bool = False
    analysis_target: str | None = Field(None, max_length=64)
    reset: bool = False
    retry_only: bool = False
    regenerate: bool = False


PortraitNote = Annotated[str, Field(max_length=500)]
PortraitScope = Literal['single', 'forward']
PortraitScopeToken = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class PortraitAction(Action):
    session_id: Line | None = None
    note: PortraitNote = ''
    scope: PortraitScope = 'single'
    scope_token: PortraitScopeToken | None = None


class PortraitAssignment(BaseModel):
    session_id: Line
    version_id: Line
    scope: PortraitScope = 'single'
    scope_token: PortraitScopeToken | None = None


class Merge(BaseModel):
    target_id: Line


class AdoptProfileField(BaseModel):
    session_id: Line
    field: Literal['age', 'occupation', 'appearance', 'personality', 'bio', 'status']


class AppearanceDecision(BaseModel):
    suggestion_id: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class AdoptAppearanceChange(AppearanceDecision):
    session_id: Line


class RestoreAppearanceSuggestion(AppearanceDecision):
    restore_token: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


def require_consent(consent):
    if not consent:
        raise HTTPException(400, '请先确认允许向你配置的服务发送日志、绘图资料或参考图片。')


def read_upload(upload, limit):
    data = upload.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f'文件超过大小限制（{limit // (1024 * 1024)} MB）。')
    if not data:
        raise HTTPException(400, '文件为空。')
    return data


def create_app(data_dir=None, *, upgraded=False):
    store = Store(data_dir or Path(os.environ.get('YOG_ARCHIVE_DATA', ROOT / 'data')), upgraded=upgraded)
    service = Service(store)

    @asynccontextmanager
    async def lifespan(application):
        application.state.intake.worker.start()
        try:
            yield
        finally:
            application.state.intake.stop.set()
            application.state.intake.worker.join()
            service.close()

    app = FastAPI(title='泡泡档案馆', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    app.state.service = service
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1'])
    from .life import register_life
    register_life(app,store,service)
    register_statistics(app, store)
    register_world(app, store, service)
    register_memoir(app, store, service)
    register_group_portrait(app, store, service)
    register_player_dossiers(app, store)
    register_screening(app, store, service)

    @app.middleware('http')
    async def local_requests(request: Request, call_next):
        origin = request.headers.get('origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin:
            try:
                address = urlsplit(origin)
                allowed = address.scheme in ('http', 'https') and address.hostname in ('localhost', '127.0.0.1')
            except ValueError:
                allowed = False
            if not allowed:
                return JSONResponse({'detail': '请从本地档案馆页面发起操作。'}, status_code=403)
        if request.method in ('POST', 'PUT', 'PATCH'):
            length = request.headers.get('content-length')
            limit = MAX_BACKUP + 1024 * 1024 if request.url.path.startswith('/api/restore') else MAX_BATCH_BYTES + 1024 * 1024
            if length and (not length.isdigit() or int(length) > limit):
                if request.url.path in ('/api/import', '/api/import/preview') and length.isdigit():
                    async for _ in request.stream():
                        pass
                return JSONResponse({'detail': '上传内容超过大小限制。日志单文件上限为 8 MB，批量上限为 80 MB。'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(KeyError)
    async def not_found(_request, _error):
        return JSONResponse({'detail': '档案项目不存在。'}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid_value(_request, error):
        return JSONResponse({'detail': str(error)}, status_code=409 if isinstance(error, Busy) else 400)

    @app.exception_handler(RequestValidationError)
    async def invalid_payload(_request, _error):
        return JSONResponse({'detail': '提交的内容不符合格式或长度限制。'}, status_code=422)

    @app.get('/api/health')
    def health():
        return {'ok': True}

    @app.get('/api/library')
    def library():
        result = store.library()
        if current := last_read(store.directory, result['sessions']):
            result['reading'] = current
        if store.upgrade_point:
            result['upgrade_point'] = store.upgrade_point
        return result

    @app.get('/api/library/aliases')
    def aliases():
        return store.alias_suggestions()

    @app.post('/api/investigators/{identifier}/separate')
    def separate(identifier: str, action: Merge, separate: bool = True):
        return store.separate_alias(identifier, action.target_id, separate)

    @app.get('/api/library/hosts')
    def hosts():
        return store.hosts()

    @app.post('/api/library/raw-search')
    def search_raw(query: RawSearchQuery):
        return store.search_raw(query.q, page=query.page, limit=query.limit)

    def log_payloads(files):
        if len(files) > 20:
            raise HTTPException(400, '一次最多导入 20 份日志。')
        payloads = []
        total = 0
        for file in files:
            if not file.filename or not file.filename.lower().endswith('.txt'):
                raise HTTPException(400, '请选择骰娘导出的 TXT 日志。')
            raw = read_upload(file, MAX_LOG_BYTES)
            total += len(raw)
            if total > MAX_BATCH_BYTES:
                raise HTTPException(413, '本批日志合计超过 80 MB。')
            payloads.append((file.filename, raw))
        return payloads

    @app.post('/api/import/preview')
    def review_logs(files: Annotated[list[UploadFile], File()], sources: Annotated[str, Form(max_length=4096)] = '[]'):
        preview = preview_imports(store, log_payloads(files), source_list.validate_json(sources))
        return {**preview, 'target': service.import_target()}

    @app.post('/api/import/open')
    def open_log(files: Annotated[list[UploadFile], File()]):
        if len(files) != 1:
            raise ValueError('请先核对多份日志的导入范围。')
        return open_local_log(store, log_payloads(files)[0])

    def approved_model(token):
        with service.settings_lock:
            if token is not None:
                target = service.import_target()
                if not target or token != target['token']:
                    raise Busy('模型、渠道或自动画像设置发生变化，请重新核对后再发送。')
            return service.configured('text')

    @app.post('/api/import')
    def import_logs(files: Annotated[list[UploadFile], File()], consent: Annotated[bool, Form()] = False,
                    analyze: Annotated[bool, Form()] = False, continuation: Annotated[bool, Form()] = True,
                    analysis_target: Annotated[str | None, Form(max_length=64)] = None,
                    plan: Annotated[str | None, Form(max_length=8192)] = None):
        if analyze:
            require_consent(consent)
            config = approved_model(analysis_target)
        payloads = log_payloads(files)
        if plan is None:
            imported = [store.import_log(filename, raw, continuation=continuation) for filename, raw in payloads]
        else:
            imported = confirm_imports(store, payloads, ImportPlan.model_validate_json(plan))
        for item in imported:
            metadata = store.get_session(item['id'], full=False)
            if 'parse_quality' in metadata:
                item['quality'] = metadata['parse_quality']
            item['warnings'] = metadata['warnings']
            # Reviewed imports explicitly promise to skip duplicates. A legacy
            # direct analysis request can still resume its own failed intake.
            resume = plan is None and analysis_target is None and metadata['status'] == 'failed'
            if analyze and (not item['duplicate'] or resume) and metadata['status'] in ('imported', 'failed'):
                app.state.intake.queue_analysis(item['id'], config=config)
        return {'sessions': imported}

    @app.post('/api/demo')
    def demo():
        return {'sessions': store.demo()}

    @app.get('/api/sessions/{identifier}')
    def session(identifier: str):
        return store.get_session(identifier)

    @app.get('/api/sessions/{identifier}/reading')
    def read_log(identifier: str):
        entry = store.get_session(identifier)
        saved = positions(store.directory).get(identifier, 1)
        return dict(session=entry, position=saved if saved <= entry['messages_count'] else 1,
                    target=service.import_target())

    @app.put('/api/sessions/{identifier}/reading', status_code=204)
    def remember_log(identifier: str, body: ReadingPosition):
        save_position(store, identifier, body.position)
        return Response(status_code=204)

    @app.post('/api/sessions/{identifier}/host/{person}')
    def set_host(identifier: str, person: str, undo: bool = False):
        return store.set_host(identifier, person, undo)

    @app.patch('/api/sessions/{identifier}')
    def edit_session(identifier: str, changed: SessionPatch, portrait_impact_token: PortraitScopeToken | None = None):
        return store.edit_session(identifier, changed.model_dump(exclude_none=True), portrait_impact_token=portrait_impact_token)

    @app.post('/api/sessions/{identifier}/portrait-impact')
    def session_portrait_impact(identifier: str, changed: SessionPatch):
        return store.preview_session_portrait_impact(identifier, changed.model_dump(exclude_none=True))

    @app.delete('/api/sessions/{identifier}', status_code=204)
    def delete_session(identifier: str):
        store.delete_session(identifier)
        return Response(status_code=204)

    @app.get('/api/sessions/{identifier}/raw')
    def raw_log(identifier: str):
        metadata = store.get_session(identifier)
        return Response(store.raw(identifier), media_type='application/octet-stream',
                        headers={'Content-Disposition': attachment(metadata['filename'])})

    @app.post('/api/sessions/{identifier}/analyze')
    def analyze_session(identifier: str, action: Action):
        require_consent(action.consent)
        if action.analysis_target is not None:
            if action.reset:
                raise ValueError('请在完整卷宗中确认是否重新分析。')
            config = approved_model(action.analysis_target)
            return app.state.intake.queue_analysis(identifier,config=config, retry_only=action.retry_only,
                                                   start_only=not action.retry_only)
        return app.state.intake.queue_analysis(identifier, reset=action.reset, retry_only=action.retry_only)

    @app.get('/api/sessions/{identifier}/export')
    def export_session(identifier: str, format: Literal['md', 'html'] = 'md'):
        document = store.get_session(identifier)
        document['statistics'] = session_statistics(document)
        data = dossier_html(document, store) if format == 'html' else dossier_md(document)
        mime = 'text/html' if format == 'html' else 'text/markdown'
        return Response(data, media_type=mime,
                        headers={'Content-Disposition': attachment(f"守密人完整版-{document['title']}.{format}")})

    @app.post('/api/sessions/{identifier}/portraits')
    def session_portraits(identifier: str, action: Action):
        require_consent(action.consent)
        config = service.configured('image')
        document = store.get_session(identifier)
        people = [service.queue_portrait(person['id'], config=config, session_id=identifier, reuse_existing=True, reuse_scoped=True)
                  for person in document['investigators']]
        needs_selection = sum(not person.pop('portrait_job_queued') and identifier not in person['portrait_assignments']
                              for person in people)
        return {'investigators': people, 'needs_selection': needs_selection}

    @app.get('/api/investigators/{identifier}')
    def investigator(identifier: str):
        return store.get_investigator(identifier)

    @app.patch('/api/investigators/{identifier}')
    def edit_investigator(identifier: str, changed: InvestigatorPatch):
        edits = changed.model_dump(exclude_none=True)
        if 'name' in edits and not edits['name'].strip():
            raise ValueError('请输入调查员姓名。')
        return store.edit_investigator(identifier, edits)

    @app.post('/api/investigators/{identifier}/merge')
    def merge_investigator(identifier: str, action: Merge):
        return store.merge_investigators(identifier, action.target_id)

    @app.post('/api/investigators/{identifier}/adopt')
    def adopt_profile_field(identifier: str, action: AdoptProfileField):
        return store.adopt_investigator_field(identifier, action.session_id, action.field)

    @app.post('/api/investigators/{identifier}/appearance/adopt')
    def adopt_appearance_change(identifier: str, action: AdoptAppearanceChange):
        return store.adopt_appearance_change(identifier, action.suggestion_id, action.session_id)

    @app.post('/api/investigators/{identifier}/appearance/ignore')
    def ignore_appearance_change(identifier: str, decision: AppearanceDecision):
        return store.dismiss_appearance_change(identifier, decision.suggestion_id, action='ignored')

    @app.post('/api/investigators/{identifier}/appearance/revoke')
    def revoke_appearance_change(identifier: str, decision: AppearanceDecision):
        return store.dismiss_appearance_change(identifier, decision.suggestion_id, action='revoked')

    @app.post('/api/investigators/{identifier}/appearance/restore')
    def restore_appearance_suggestion(identifier: str, action: RestoreAppearanceSuggestion):
        return store.restore_appearance_suggestion(identifier, action.suggestion_id, action.restore_token)

    @app.post('/api/investigators/{identifier}/portrait')
    def portrait(identifier: str, action: PortraitAction):
        require_consent(action.consent)
        return service.queue_portrait(identifier, regenerate=action.regenerate, session_id=action.session_id, note=action.note,
                                      scope=action.scope, scope_token=action.scope_token)

    @app.get('/api/investigators/{identifier}/portrait/plan')
    def preview_portrait_scope(identifier: str, session_id: Line, version_id: Line | None = None):
        return store.preview_portrait_scope(identifier, session_id, version_id)

    @app.put('/api/investigators/{identifier}/portrait/assignment')
    def assign_portrait(identifier: str, action: PortraitAssignment):
        store.assign_portrait(identifier, action.session_id, action.version_id, scope=action.scope, scope_token=action.scope_token)
        return store.get_investigator(identifier)

    @app.delete('/api/investigators/{identifier}/portrait/versions/{version}', status_code=204)
    def delete_portrait_version(identifier: str, version: str):
        store.delete_portrait_version(identifier, version)
        return Response(status_code=204)

    @app.get('/api/investigators/{identifier}/image')
    def get_image(identifier: str, kind: Literal['portrait', 'reference'] = 'portrait',
                  session_id: Line | None = None, version_id: Line | None = None, thumb: bool=False):
        row = store.get_image(identifier, kind, session_id=session_id, version_id=version_id)
        if row is None or row['mime'] not in ('image/png', 'image/jpeg', 'image/webp'):
            raise HTTPException(404, '尚未保存该图片。')
        if thumb:
            import io
            from PIL import Image
            with Image.open(io.BytesIO(row['data'])) as image:
                image.thumbnail((360,480))
                out=io.BytesIO()
                image.save(out,'WEBP',quality=85)
                return Response(out.getvalue(),media_type='image/webp')
        return Response(row['data'], media_type=row['mime'])

    @app.post('/api/investigators/{identifier}/image')
    def upload_image(identifier: str, file: Annotated[UploadFile, File()],
                     kind: Literal['portrait', 'reference'] = 'portrait',
                     session_id: Annotated[str | None, Form(max_length=300)] = None,
                     note: Annotated[str, Form(max_length=500)] = '',
                     scope: Annotated[PortraitScope, Form()] = 'single',
                     scope_token: Annotated[str | None, Form(pattern=r'^[a-f0-9]{64}$')] = None):
        data = read_upload(file, MAX_IMAGE_BYTES)
        store.set_image(identifier, kind, validate_image(data), data, session_id=session_id, note=note,
                        scope=scope, scope_token=scope_token)
        return store.get_investigator(identifier)

    @app.get('/api/settings/dsh')
    def dsh_status():
        from .dsh import call
        return call('/status')

    @app.post('/api/settings/dsh/sync')
    def sync_dsh():
        return service.sync_dsh()

    @app.get('/api/settings')
    def settings():
        return service.get_settings()

    @app.put('/api/settings')
    def save_settings(changed: SettingsPatch):
        return service.update_settings(changed.model_dump(exclude_none=True))

    @app.post('/api/settings/test-text')
    def test_text_settings(changed: SettingsPatch):
        return service.test_text_settings(changed.model_dump(exclude_none=True, include={'text_source', 'text_url', 'text_model', 'text_key'}))

    from .vault import register_vault
    register_vault(app,store)
    from .automation import register_intake
    register_intake(app,store,service)
    from .timecapsule import register_time
    register_time(app,store,service)

    @app.post('/api/restore')
    def restore(file: Annotated[UploadFile, File()], guard: str | None = None):
        with app.state.intake.lock:
            store.restore(file.file, guard=guard)
            app.state.intake.reconcile()
        return store.library()

    dist = ROOT / 'frontend' / 'dist'
    if (dist / 'assets').is_dir():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

    @app.get('/', include_in_schema=False)
    def frontend():
        index = dist / 'index.html'
        if index.is_file():
            return FileResponse(index)
        raise HTTPException(503, '请先在 frontend 目录执行 npm run build，再重启本地服务。')

    return app

