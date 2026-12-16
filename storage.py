"""One immutable file per version. Only committed rows appear in history."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
from uuid import uuid4


def valid_name(value, limit):
    if (not value.strip() or value != value.strip() or len(value) > limit
            or value.endswith('.') or '..' in value or os.path.isreserved(value)
            or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', value)):
        raise ValueError('文件名无效或过长')
    return value


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        if root.is_symlink() or root.is_junction():
            raise ValueError('备份目录不能是链接')
        self.db = root / 'index.sqlite3'
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS backups (
                id TEXT PRIMARY KEY, title TEXT, note TEXT, original TEXT,
                size INTEGER, created TEXT, sha256 TEXT, filename TEXT UNIQUE)''')

    def connect(self):
        db = sqlite3.connect(self.db, autocommit=True)
        db.row_factory = sqlite3.Row
        return closing(db)

    def plan(self, title, note, original, size):
        valid_name(original, 240)
        title = valid_name(title.strip(), 64)
        suffix = Path(original).suffix
        if len(suffix) > 24 or len(note) > 300 or size <= 0:
            raise ValueError('请检查扩展名、备注和文件大小')
        if size > shutil.disk_usage(self.root).free:
            raise ValueError('磁盘空间不足')
        key = uuid4().hex
        return dict(id=key, title=title, note=note.strip(), original=original, size=size,
                    filename=f'{title}_{key}{suffix}')

    def commit(self, temp, row, digest):
        dest = self.root / row['filename']
        row = dict(row, sha256=digest, created=datetime.now(timezone.utc).isoformat())
        # Same volume. Never replace an existing backup on a collision.
        os.link(temp, dest)
        try:
            with self.connect() as db:
                db.execute('''INSERT INTO backups VALUES
                    (:id,:title,:note,:original,:size,:created,:sha256,:filename)''', row)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        return row

    def history(self, query, offset):
        if len(query) > 100 or not 0 <= offset <= 2**31 - 1:
            raise ValueError('检索参数无效')
        where = ' WHERE instr(lower(title),lower(?)) OR instr(lower(note),lower(?))'
        terms = (query, query)
        with self.connect() as db:
            rows = db.execute('SELECT * FROM backups' + where + ' ORDER BY rowid DESC LIMIT 20 OFFSET ?', (*terms, offset))
            items = [dict(row) for row in rows]
            count = db.execute('SELECT count(*) FROM backups' + where, terms).fetchone()[0]
            total, used = db.execute('SELECT count(*),coalesce(sum(size),0) FROM backups').fetchone()
        return dict(items=items, total=count, count=total, used=used, free=shutil.disk_usage(self.root).free)

    def detail(self, key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM backups WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('未找到备份')
        return dict(row)

    def checked_path(self, row):
        path = self.root / valid_name(row['filename'], 130)
        if path.is_symlink() or not path.is_file() or path.stat().st_size != row['size']:
            raise ValueError('文件缺失或大小不符')
        with path.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != row['sha256']:
                raise ValueError('文件校验不通过')
        return path
