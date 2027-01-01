# Copyright 2026 David Wies
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Reading and writing project documents on disk.

Only the JSON text is handled here. :mod:`geometry.persistence.serializer` checks
what the document contains.
"""

import contextlib
import errno
import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any

from geometry.persistence.schema import ProjectFormatError

__all__ = ["read_document", "write_document"]


def read_document(path: Path) -> dict[str, Any]:
    """Return the JSON object stored in a UTF-8 file, with or without a BOM.

    Raises
    ------
    ProjectFormatError
        If the file is not UTF-8 or not valid JSON, is nested too deeply, or holds
        something other than an object.
    OSError
        If the file cannot be read.
    """
    data = path.read_bytes()
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ProjectFormatError("the file is not UTF-8 text") from exc
    except RecursionError as exc:
        raise ProjectFormatError("the file is nested too deeply") from exc
    except ValueError as exc:  # Also a number with more digits than Python converts.
        raise ProjectFormatError(f"the file is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ProjectFormatError("the file does not hold a JSON object")
    return document


def _existing_mode(target: Path) -> int | None:
    """Return the permission bits of ``target``, or None if it does not exist.

    Raises
    ------
    PermissionError
        If the file is write-protected. Replacing it would succeed all the same,
        because that only needs write access to the folder.
    OSError
        If it is not a regular file, such as a folder, a pipe or a device.
    """
    try:
        mode = target.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise OSError(errno.EINVAL, "not a regular file", str(target))
    if not os.access(target, os.W_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(target))
    return stat.S_IMODE(mode)


def write_document(path: Path, document: dict[str, Any]) -> None:
    """Write a document as JSON, replacing the file in one step.

    A failed or interrupted write leaves an existing file as it was. Its permission
    bits are kept, and a symbolic link keeps pointing to the file it names.

    Parameters
    ----------
    path : Path
        The file to create or replace. Its folder must exist.
    document : dict[str, Any]
        The document, as returned by :meth:`geometry.project.Project.save`.

    Raises
    ------
    ValueError
        If the document holds a number that is not finite.
    TypeError
        If the document holds a value that JSON cannot express.
    OSError
        If the file cannot be written.
    """
    text = json.dumps(document, allow_nan=False, ensure_ascii=False, indent=2) + "\n"
    # Half of a surrogate pair has no UTF-8 form. A file can hold one as the escape
    # \udXXX, which is what backslashreplace turns it back into.
    data = text.encode("utf-8", errors="backslashreplace")

    target = path.resolve()
    mode = _existing_mode(target)
    temporary = target.with_name(f".geosketch-{secrets.token_hex(8)}.tmp")
    try:
        with temporary.open("xb") as file:
            if mode is not None:
                temporary.chmod(mode)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(target)
    except BaseException:
        # A failure to clean up must not hide the error that matters.
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise
