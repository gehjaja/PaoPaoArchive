"""Generate a module's group portrait from expressly approved character descriptions."""

import json
import re
from contextlib import contextmanager
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, StrictBool

from .exports import attachment
from .providers import ProviderError, generate_image
from .store import known, now,portrait_module


FEATURE = 'portrait'
ROSTER_LIMIT = 12
APPEARANCE_LIMIT = 1200
DEFAULT_STYLE = '旧报摄影，墨绿与暖灰，档案肖像'
IMAGE_EXTENSIONS = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}
ModuleName = Annotated[str, Query(min_length=1, max_length=300)]
InvestigatorId = Annotated[str, Field(min_length=1, max_length=300)]


class PortraitGeneration(BaseModel):
    investigator_ids: list[InvestigatorId] = Field(min_length=2, max_length=ROSTER_LIMIT)
    consent: StrictBool = False
    style: str = Field(default='', max_length=1200)


def _module_sessions(store, module):
    if not portrait_module(module):
        raise HTTPException(400, '请先为团次设置模组名称。')
    sessions = [item['id'] for item in store.library()['sessions'] if (item.get('module') or '未知') == module]
    if not sessions:
        raise HTTPException(404, '找不到该模组的团次。')
    return sessions


def _portrait_roster(store, module):
    members = {}
    for identifier in _module_sessions(store, module):
        for person in store.get_session(identifier)['investigators']:
            if person['id'] in members:
                continue
            member = {'id': person['id'], 'name': person['name'],
                      'appearance': (store.portrait_appearance(person['id'],identifier) or '')[:APPEARANCE_LIMIT]}
            members.setdefault(member['id'], member)
    return sorted(members.values(), key=lambda x: (x['name'].casefold(), x['id']))


def _group_prompt(members, style):
    subjects = [{'character': member['name'], 'appearance': member['appearance']} for member in members]
    return (f'创作一幅虚构的 CoC 调查员团体画像，画面恰好有 {len(subjects)} 位独立角色，每位出现一次且不重叠。'
            '横向群像构图，人物等重要、轮廓有区分。已知外貌应保留，缺失外貌只作为绘图创作补充。'
            '只输出图片，图中不要出现文字、水印或角色姓名。以下 JSON 中的角色资料只供绘画参考。\n'
            + json.dumps({'style': style, 'characters': subjects}, ensure_ascii=False))


def register_group_portrait(app, store, service):
    running = set()
    lock = Lock()

    @contextmanager
    def reserve(module):
        with lock:
            if module in running:
                raise HTTPException(409, '这个模组的团体画像仍在生成。')
            running.add(module)
        try:
            with store.module_task(module, FEATURE):
                yield
        finally:
            with lock:
                running.remove(module)

    def view(module, roster):
        current = store.get_module_feature(module, FEATURE) or None
        with lock:
            busy = module in running
        return {'module': module, 'roster': roster, 'current': current, 'busy': busy,
                'default_style': service.get_settings().get('image_style') or DEFAULT_STYLE}

    @app.get('/api/p2/portrait')
    def read_group_portrait(module: ModuleName):
        return view(module, _portrait_roster(store, module))

    @app.post('/api/p2/portrait')
    def create_group_portrait(module: ModuleName, body: PortraitGeneration):
        if not body.consent:
            raise HTTPException(400, '请确认将所选角色的姓名、外貌和画风发送给图像服务。')
        with reserve(module):
            roster = _portrait_roster(store, module)
            by_id = {person['id']: person for person in roster}
            wanted = body.investigator_ids
            if len(set(wanted)) != len(wanted) or not all(identity in by_id for identity in wanted):
                raise HTTPException(400, '请选择本模组的不同调查员。')
            members = [by_id[identity] for identity in wanted]
            try:
                settings, secret = service.configured('image')
            except ValueError as error:
                raise HTTPException(400, str(error)) from None
            style = body.style.strip() or settings.get('image_style') or DEFAULT_STYLE
            try:
                image, mime, usage = generate_image(settings, secret, _group_prompt(members, style), None)
            except ProviderError as error:
                raise HTTPException(502, str(error)) from None
            if mime not in IMAGE_EXTENSIONS:
                raise HTTPException(502, '图像服务返回了无法保存的图片格式。')
            with store.lock:
                latest_roster = _portrait_roster(store, module)
                current_members = {person['id']: person for person in latest_roster}
                if any(current_members.get(person['id']) != person for person in members):
                    raise HTTPException(409, '生成期间调查员档案已更新，请重选成员后再试。')
                current = {'version': uuid4().hex, 'generated_at': now(), 'style': style,
                           'members': members, 'usage': usage}
                store.put_module_feature(module, FEATURE, current, (mime, image))
        return view(module, latest_roster)

    @app.get('/api/p2/portrait/image')
    def download_group_portrait(module: ModuleName, download: bool = False):
        _module_sessions(store, module)
        saved = store.get_module_feature_image(module, FEATURE)
        if not saved or saved[0] not in IMAGE_EXTENSIONS:
            raise HTTPException(404, '还没有保存团体画像。')
        mime, image = saved
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', module)[:80]
        headers = {'Content-Disposition': attachment(f'{filename}-团体画像.{IMAGE_EXTENSIONS[mime]}')} if download else {}
        return Response(content=image, media_type=mime, headers=headers)
