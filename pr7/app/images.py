"""Перевірка розміру, декодування та перекодування фото рахунку."""
from dataclasses import dataclass
from io import BytesIO
import os

from dotenv import load_dotenv
from PIL import Image, ImageOps

load_dotenv()
UPLOAD_MAX_BYTES = int(float(os.getenv("UPLOAD_MAX_MB","10"))*1024*1024)


class ImageError(ValueError):
    def __init__(self,status,message):
        super().__init__(message)
        self.status=status


@dataclass
class PreparedImage:
    data: bytes
    mime: str
    original: dict
    sent: dict


def prepare(content: bytes) -> PreparedImage:
    if not content:
        raise ImageError(400,"Файл порожній.")
    if len(content)>UPLOAD_MAX_BYTES:
        raise ImageError(413,"Зображення перевищує дозволений розмір.")
    try:
        with Image.open(BytesIO(content)) as source:
            if source.width*source.height>30_000_000:
                raise ImageError(413,"Завелика кількість пікселів.")
            original={"width":source.width,"height":source.height,"bytes":len(content)}
            image=ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ImageError(415,"Файл не є справним зображенням.") from exc
    side=int(os.getenv("IMAGE_MAX_SIDE","1600"))
    image.thumbnail((side,side),Image.Resampling.LANCZOS)
    buffer=BytesIO()
    image.save(buffer,format="JPEG",quality=92)
    data=buffer.getvalue()
    return PreparedImage(data,"image/jpeg",original,{"width":image.width,"height":image.height,"bytes":len(data)})
