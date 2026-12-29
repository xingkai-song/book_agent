from hashlib import sha256
from tempfile import TemporaryFile
from uuid import uuid4

from django.conf import settings
from django.core.files import File
from django.core.files.storage import default_storage

from backend.errors import Problem
from backend.library.services import register_upload


def upload(user, stream, content_type):
    if content_type != "application/epub+zip":
        raise Problem("请上传 EPUB 文件。", 415)
    digest = sha256()
    with TemporaryFile() as temp:
        while chunk := stream.read(256 * 1024):
            if temp.tell() + len(chunk) > settings.MAX_UPLOAD:
                raise Problem("文件不能超过 64 MiB。", 413)
            digest.update(chunk)
            temp.write(chunk)
        size = temp.tell()
        temp.seek(0)
        if temp.read(4) != b"PK\x03\x04":
            raise Problem("文件并非有效的 EPUB 压缩包。")
        temp.seek(0)
        name = default_storage.save(f"epub/{uuid4().hex}.epub", File(temp))
    # 提交结果不明时保留对象给延迟清理，避免误删已经提交的原书。
    try:
        entry, created = register_upload(user, name, digest.hexdigest(), size)
    except Problem:
        default_storage.delete(name)
        raise
    if not created:
        default_storage.delete(name)
    return entry
