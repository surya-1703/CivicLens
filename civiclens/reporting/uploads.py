import io
import os
import warnings
from uuid import uuid4

from PIL import Image, UnidentifiedImageError


EXTENSION_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
MAX_IMAGE_PIXELS = 25_000_000


class InvalidImageUpload(ValueError):
    pass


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

    filename = f"{uuid4().hex}{FORMAT_EXTENSIONS[image_format]}"
    path = os.path.join(upload_folder, filename)
    with open(path, "xb") as saved_file:
        saved_file.write(safe_content)
    return filename
