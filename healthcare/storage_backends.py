
import mimetypes
import os
import uuid
from functools import lru_cache
from io import BytesIO
from pathlib import PurePosixPath

from django.core.files import File
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible
from supabase import create_client


@lru_cache(maxsize=1)
def get_supabase_client():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SECRET_KEY")

    if not url or not key:
        raise RuntimeError("Supabase storage environment variables are missing.")

    return create_client(url, key)


@deconstructible
class SupabaseStorage(Storage):

    def __init__(self):
        self.bucket_name = os.getenv("SUPABASE_BUCKET", "medical-records")

    def _save(self, name, content):
        name = str(PurePosixPath(name))

        file_bytes = content.read()
        if hasattr(content, "seek"):
            content.seek(0)

        mime_type, _ = mimetypes.guess_type(name)

        options = {
            "content-type": mime_type or "application/octet-stream",
            "upsert": "false",
        }

        get_supabase_client().storage.from_(self.bucket_name).upload(
            path=name,
            file=file_bytes,
            file_options=options,
        )

        return name

    def _open(self, name, mode="rb"):
        if mode != "rb":
            raise ValueError("Supabase storage supports read-only binary access.")

        response = get_supabase_client().storage.from_(
            self.bucket_name
        ).download(name)

        file_object = File(BytesIO(response), name=name)
        return file_object

    def delete(self, name):
        get_supabase_client().storage.from_(
            self.bucket_name
        ).remove([name])

    def exists(self, name):
        # Uploaded filenames are UUID-based, so collisions are avoided.
        return False

    def get_available_name(self, name, max_length=None):
        path = PurePosixPath(name)
        folder = str(path.parent)
        extension = path.suffix
        unique_name = f"{uuid.uuid4().hex}{extension}"

        if folder == ".":
            return unique_name

        return f"{folder}/{unique_name}"

    def url(self, name):
        response = get_supabase_client().storage.from_(
            self.bucket_name
        ).create_signed_url(name, 300)

        if isinstance(response, dict):
            return response.get("signedURL") or response.get("signedUrl")

        return response.signed_url
