import json
import os
import re
import tempfile
from pathlib import Path

from .canonical import encode


class Missing(Exception):
    pass


class IntegrityError(Exception):
    pass


class FolderVault:
    def __init__(self, root):
        self.root = Path(root)
        for kind in ('topologies', 'records', 'assessments'):
            (self.root / kind).mkdir(parents=True, exist_ok=True)

    def file(self, kind, ident):
        if not re.fullmatch(r'[a-f0-9]{64}', ident):
            raise Missing('档案 ID 无效')
        return self.root / kind / f'{ident}.json'

    def read(self, kind, ident):
        try:
            return json.loads(self.file(kind, ident).read_bytes())
        except FileNotFoundError as exc:
            raise Missing(f'没有找到 {ident}') from exc
        except (ValueError, RecursionError) as exc:
            raise IntegrityError(f'档案无法解析：{ident}') from exc

    def write(self, kind, ident, value):
        path = self.file(kind, ident)
        data = encode(value) + b'\n'
        handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(handle.name, path)
            except FileExistsError:
                if path.read_bytes() != data:
                    raise IntegrityError(f'同标识下已有不同内容：{ident}') from None
        finally:
            os.unlink(handle.name)

    def keys(self, kind):
        return sorted(path.stem for path in (self.root / kind).glob('*.json')
                      if re.fullmatch(r'[a-f0-9]{64}', path.stem))
