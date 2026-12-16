import asyncio
import hashlib
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from storage import Store


def business_call(fn, *args):
    try:
        return fn(*args)
    except ValueError as error:
        # Only our input/storage validation messages go back to the caller.
        raise ToolError(str(error), log_level=logging.DEBUG) from None
    except OSError:
        raise ToolError('无法访问备份目录，请检查后端磁盘') from None


class Tickets:
    """One process, short-lived capabilities. Restarting revokes all outstanding links."""
    def __init__(self, origin):
        self.origin = origin
        self.lock = threading.Lock()
        self.active = {}

    def issue(self, kind, row):
        with self.lock:
            now = time.monotonic()
            self.active = {k: v for k, v in self.active.items() if v[0] > now}
            if len(self.active) >= 128:
                raise ValueError('待处理任务过多，请稍后再试')
            key = secrets.token_urlsafe(32)
            self.active[key] = (now + 300, kind, row)
        return dict(url=f'{self.origin}/{kind}/{key}', id=row['id'], size=row['size'])

    def take(self, kind, key):
        with self.lock:
            item = self.active.get(key)
            if not item or item[1] != kind or item[0] <= time.monotonic():
                raise HTTPException(410, '传输授权已失效，请重新发起')
            del self.active[key]
            return item[2]


def valid_pin(value: str, *, editing=False) -> bool:
    return (isinstance(value, str) and (len(value) <= 4 if editing else len(value) == 4)
            and all('0' <= digit <= '9' for digit in value))


def create_app(root: Path, origin: str, token: str):
    if not valid_pin(token):
        raise ValueError('请输入 4 位数字口令（0–9）')
    store = Store(root)
    tickets = Tickets(origin)
    mcp = FastMCP('Tavo 备份中心', mask_error_details=True)

    @mcp.tool
    def backup_list(query: str = '', offset: int = 0) -> dict:
        """按名称或备注检索，按入库倒序返回 20 条及磁盘统计。"""
        return dict(business_call(store.history, query, offset), origin=origin, protocol=1, streamDownload=True)

    @mcp.tool
    def backup_detail(id: str) -> dict:
        """查询一份已保存的备份及 SHA-256。"""
        return business_call(store.detail, id)

    @mcp.tool
    def backup_verify(id: str) -> dict:
        """从磁盘重新读取并核对长度及 SHA-256。"""
        row = business_call(store.detail, id)
        business_call(store.checked_path, row)
        return dict(id=id, sha256=row['sha256'])

    @mcp.tool
    def backup_create_upload(title: str, original: str, size: int, note: str = '') -> dict:
        """为指定名称、备注、原文件名和字节数签发五分钟有效的单次 PUT 地址。"""
        row = business_call(store.plan, title, note, original, size)
        return business_call(tickets.issue, 'upload', row)

    @mcp.tool
    def backup_create_download(id: str) -> dict:
        """为所选备份签发五分钟有效的单次 GET 地址。"""
        return business_call(tickets.issue, 'download', business_call(store.detail, id))

    rpc = mcp.http_app(path='/mcp', stateless_http=True, json_response=True)
    app = FastAPI(lifespan=rpc.lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def guard(request, call_next):
        if request.headers.get('host', '').lower() != urlsplit(origin).netloc.lower():
            return Response(status_code=400)
        upload = request.url.path.startswith('/upload/')
        transfer = upload or request.url.path.startswith('/download/')
        if not transfer:
            supplied = request.headers.get('authorization', '').encode('latin-1')
            if not secrets.compare_digest(supplied, f'Bearer {token}'.encode()):
                return Response(status_code=401, headers={'WWW-Authenticate': 'Bearer'})
            if request.headers.get('origin', origin) != origin:
                return Response(status_code=403)
        if transfer and request.method == 'OPTIONS':
            response = Response(status_code=204, headers={
                'Access-Control-Allow-Methods': 'PUT' if upload else 'GET',
                'Access-Control-Allow-Headers': 'Content-Type',
                'Access-Control-Allow-Private-Network': 'true'})
        else:
            response = await call_next(request)
        # Only single-use ticket routes accept cross-origin requests from the WebView.
        if transfer:
            response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.put('/upload/{key}')
    async def upload(key: str, request: Request):
        row = tickets.take('upload', key)
        if request.headers.get('content-length', str(row['size'])) != str(row['size']):
            raise HTTPException(400, '文件长度不符')
        temp = root / (row['id'] + '.part')
        sha = hashlib.sha256()
        size = 0
        try:
            with temp.open('xb') as dest:
                async with asyncio.timeout(3600):
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > row['size']:
                            raise HTTPException(413, '超过申请的字节数')
                        sha.update(chunk)
                        await run_in_threadpool(dest.write, chunk)
                if size != row['size']:
                    raise HTTPException(400, '文件不完整')
                dest.flush()
                await run_in_threadpool(os.fsync, dest.fileno())
            saved = await run_in_threadpool(store.commit, temp, row, sha.hexdigest())
            return dict(id=saved['id'], size=size, sha256=saved['sha256'])
        except (ClientDisconnect, TimeoutError):
            raise HTTPException(408, '传输中断') from None
        except OSError:
            raise HTTPException(507, '无法写入，请检查磁盘') from None
        finally:
            temp.unlink(missing_ok=True)

    @app.get('/download/{key}')
    def download(key: str):
        row = tickets.take('download', key)
        try:
            path = store.checked_path(row)
        except (OSError, ValueError):
            raise HTTPException(409, '文件缺失或校验不通过') from None
        return FileResponse(path, media_type='application/octet-stream', filename=row['title'] + path.suffix)

    app.mount('/', rpc)
    return app
