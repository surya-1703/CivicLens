import io
import os
import re
import warnings
from uuid import uuid4

from flask import abort, send_from_directory
from PIL import Image, UnidentifiedImageError


EXTENSION_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
MAX_IMAGE_PIXELS = 25_000_000
SAFE_UPLOAD_FILENAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.(?:jpg|jpeg|png|webp)$",
    re.IGNORECASE,
)


class InvalidImageUpload(ValueError):
    pass


def is_safe_upload_filename(filename):
    return (
        isinstance(filename, str)
        and ".." not in filename
        and "/" not in filename
        and "\\" not in filename
        and bool(SAFE_UPLOAD_FILENAME_RE.fullmatch(filename))
    )


def resolve_upload_path(upload_folder, filename):
    if not is_safe_upload_filename(filename):
        raise ValueError("Invalid upload filename.")
    root = os.path.realpath(upload_folder)
    candidate = os.path.realpath(os.path.join(root, filename))
    if os.path.commonpath([root, candidate]) != root:
        raise ValueError("Upload path escapes the configured storage directory.")
    return candidate


def send_private_image(upload_folder, filename):
    if not is_safe_upload_filename(filename):
        abort(404)
    try:
        resolved = resolve_upload_path(upload_folder, filename)
    except ValueError:
        abort(404)
    if not os.path.isfile(resolved):
        abort(404)
    response = send_from_directory(
        os.path.realpath(upload_folder),
        filename,
        as_attachment=False,
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Disposition"] = "inline"
    return response


def delete_uploaded_image(upload_folder, filename):
    if not filename or not is_safe_upload_filename(filename):
        return False
    try:
        path = resolve_upload_path(upload_folder, filename)
    except ValueError:
        return False
    if os.path.isfile(path):
        os.remove(path)
        return True
    return False


def save_uploaded_image(upload, upload_folder, max_size):
    if upload is None or not upload.filename:
        return None

    extension = os.path.splitext(upload.filename)[1].lower()
    expected_format = EXTENSION_FORMATS.get(extension)
    if expected_format is None:
        raise InvalidImageUpload("Choose a JPG, JPEG, PNG, or WEBP image.")

    content = upload.stream.read(max_size + 1)
    if len(content) > max_size:
        raise InvalidImageUpload("The image must be 5 MB or smaller.")
    if not content:
        raise InvalidImageUpload("The selected image is empty.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as source:
                image_format = source.format
                width, height = source.size
                if width * height > MAX_IMAGE_PIXELS:
                    raise InvalidImageUpload(
                        "The image dimensions are too large. Choose a smaller image."
                    )
                source.verify()

            if image_format != expected_format:
                raise InvalidImageUpload(
                    "The image contents do not match the selected file type."
                )

            with Image.open(io.BytesIO(content)) as image:
                image.load()
                if image_format == "JPEG":
                    image = image.convert("RGB")
                elif image.mode not in {"RGB", "RGBA", "L", "LA"}:
                    mode = "RGBA" if "transparency" in image.info else "RGB"
                    image = image.convert(mode)

                cleaned_image = io.BytesIO()
                image.save(cleaned_image, format=image_format, optimize=True)
                safe_content = cleaned_image.getvalue()
    except InvalidImageUpload:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        raise InvalidImageUpload(
            "The file could not be read as a valid JPG, JPEG, PNG, or WEBP image."
        ) from error

    os.makedirs(upload_folder, exist_ok=True)
    filename = f"{uuid4().hex}{FORMAT_EXTENSIONS[image_format]}"
    path = resolve_upload_path(upload_folder, filename)
    with open(path, "xb") as saved_file:
        saved_file.write(safe_content)
    return filename

