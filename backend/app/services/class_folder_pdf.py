"""The drawing of a class folder: `FolderData` -> bytes. No database, no permissions.

Letter, upright: a cover, then every section with its requirements (status and signature, the
member's answer, the reviewer's remark, photos three in a row, attached PDFs by name). Built on
the pieces of the honor sheet (app/services/honor_sheet.py).
"""
import logging
import unicodedata
from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import PurePosixPath

from PIL import Image
from reportlab.lib.colors import Color, HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfdoc import PDFImageXObject
from reportlab.pdfgen import canvas

from app.services.class_folder import (
    PHOTOS_PER_REQUIREMENT,
    FolderData,
    FolderPhoto,
    FolderRequirement,
    PhotoReader,
)
from app.services.honor_sheet import (
    CARD,
    LINE,
    MARGIN_TOP,
    MARGIN_X,
    MUTED,
    PAGE_SIZES,
    SYS,
    TEXT,
    TEXT_2,
    _NumberedCanvas,
    _SheetRenderer,
    clean_text,
    ellipsize,
    sheet_fonts,
    tint,
    wrap,
)

SITE = "adventist.club"
FOOTER_RULE = 50.0
CONTENT_BOTTOM = 62.0       # content never goes below this line
INDENT = 40.0               # the column of the requirement's label
LEADING = 14.5
SMALL_LEADING = 10.5
PHOTOS_PER_ROW = 3
PHOTO_GAP = 12.0
PHOTO_H = 150.0
HEAD_KEEP = 2 * LEADING + 14    # a requirement starts where its first lines fit

STATUS_INK = {
    "PENDING": MUTED,
    "SUBMITTED": HexColor(SYS["blue"][1]),
    "COMPLETE": HexColor(SYS["green"][1]),
    "INCOMPLETE": HexColor(SYS["orange"][1]),
}

LABELS = {
    "es": {
        "title": "Carpeta de la clase",
        "club": "Club", "ministry": "Ministerio", "unit": "Unidad", "started": "Inicio",
        "progress": "Avance", "invested": "Investidura", "generated": "Generada",
        "of": "{done} de {total}",
        "requirements": "Requisitos",
        "ministries": {"pathfinders": "Conquistadores", "adventurers": "Aventureros",
                       "master-guides": "Guías Mayores", "youth": "Jóvenes"},
        "status": {"PENDING": "Pendiente", "SUBMITTED": "En revisión", "COMPLETE": "Completo",
                   "INCOMPLETE": "Incompleto"},
        "signed_by": "Firmado por {name}", "signed": "Firmado",
        "satisfied": "Cumplido con: {name}",
        "via": {"HONOR": "Cumplido con una especialidad", "PROGRAM": "Cumplido con otra clase",
                "HOURS": "Cumplido con horas aprobadas", "EXAM": "Cumplido con un examen"},
        "hours": "Horas aprobadas: {hours}",
        "answer": "Respuesta", "remark": "Observación", "photos": "Fotos", "documents": "Adjuntos",
        "answer_hidden": "La respuesta está en la plataforma",
        "remark_hidden": "La observación está en la plataforma",
        "document": "Documento PDF",
        "failed": "No se pudo cargar la foto",
        "more": "{n} más en la plataforma",
        "count_one": "1 foto en la plataforma", "count": "{n} fotos en la plataforma",
        "months": ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"],
    },
    "en": {
        "title": "Class folder",
        "club": "Club", "ministry": "Ministry", "unit": "Unit", "started": "Started",
        "progress": "Progress", "invested": "Investiture", "generated": "Generated",
        "of": "{done} of {total}",
        "requirements": "Requirements",
        "ministries": {"pathfinders": "Pathfinders", "adventurers": "Adventurers",
                       "master-guides": "Master Guides", "youth": "Youth"},
        "status": {"PENDING": "Pending", "SUBMITTED": "In review", "COMPLETE": "Complete",
                   "INCOMPLETE": "Incomplete"},
        "signed_by": "Signed by {name}", "signed": "Signed",
        "satisfied": "Met with: {name}",
        "via": {"HONOR": "Met with an honor", "PROGRAM": "Met with another class",
                "HOURS": "Met with approved hours", "EXAM": "Met with an exam"},
        "hours": "Approved hours: {hours}",
        "answer": "Answer", "remark": "Remark", "photos": "Photos", "documents": "Attachments",
        "answer_hidden": "The answer is on the platform",
        "remark_hidden": "The remark is on the platform",
        "document": "PDF document",
        "failed": "The photo could not be loaded",
        "more": "{n} more on the platform",
        "count_one": "1 photo on the platform", "count": "{n} photos on the platform",
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    },
    "pt": {
        "title": "Pasta da classe",
        "club": "Clube", "ministry": "Ministério", "unit": "Unidade", "started": "Início",
        "progress": "Progresso", "invested": "Investidura", "generated": "Gerada",
        "of": "{done} de {total}",
        "requirements": "Requisitos",
        "ministries": {"pathfinders": "Desbravadores", "adventurers": "Aventureiros",
                       "master-guides": "Guias Maiores", "youth": "Jovens"},
        "status": {"PENDING": "Pendente", "SUBMITTED": "Em revisão", "COMPLETE": "Completo",
                   "INCOMPLETE": "Incompleto"},
        "signed_by": "Assinado por {name}", "signed": "Assinado",
        "satisfied": "Cumprido com: {name}",
        "via": {"HONOR": "Cumprido com uma especialidade", "PROGRAM": "Cumprido com outra classe",
                "HOURS": "Cumprido com horas aprovadas", "EXAM": "Cumprido com uma prova"},
        "hours": "Horas aprovadas: {hours}",
        "answer": "Resposta", "remark": "Observação", "photos": "Fotos", "documents": "Anexos",
        "answer_hidden": "A resposta está na plataforma",
        "remark_hidden": "A observação está na plataforma",
        "document": "Documento PDF",
        "failed": "Não foi possível carregar a foto",
        "more": "mais {n} na plataforma",
        "count_one": "1 foto na plataforma", "count": "{n} fotos na plataforma",
        "months": ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
    },
}


@lru_cache(maxsize=4)
def _glyphs(font: str) -> frozenset[int] | None:
    """The characters a bundled font has; None for a built-in one, which has those of cp1252."""
    face = pdfmetrics.getFont(font).face
    return frozenset(face.charToGlyph) if hasattr(face, "charToGlyph") else None


def _has(font: str, char: str) -> bool:
    glyphs = _glyphs(font)
    if glyphs is not None:
        return ord(char) in glyphs
    try:
        char.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


logger = logging.getLogger(__name__)


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


class _Jpeg(PDFImageXObject):
    """An RGB JPEG embedded as it is. `drawImage` would also decode it, only to name it, and
    write it in base 85: most of the time of a folder, and a file a quarter larger."""

    def __init__(self, name: str, body: bytes):
        super().__init__(name)
        with Image.open(BytesIO(body), formats=("JPEG",)) as image:
            self.width, self.height = image.size
        self.colorSpace, self.bitsPerComponent = "DeviceRGB", 8
        self._filters = ("DCTDecode",)
        self.streamContent = body


class _FolderRenderer(_SheetRenderer):
    content_bottom = CONTENT_BOTTOM

    def __init__(self, data: FolderData, photos: PhotoReader):
        self.data = data
        self.photos = photos
        self.embedded = 0
        self.labels = LABELS[data.language]
        self.regular, self.bold = sheet_fonts()
        self.page_w, self.page_h = PAGE_SIZES["letter"]
        self.content_w = self.page_w - 2 * MARGIN_X
        self.out = BytesIO()
        self.c = _NumberedCanvas(self.out, pagesize=(self.page_w, self.page_h), footer=self._footer,
                                 pageCompression=1)
        self.y = self.page_h - MARGIN_TOP

    # ----------------------------------------------------------------- text
    def printable(self, value: str | None) -> str:
        """`value` without what the font cannot draw (emojis) nor the invisible characters that
        joined them."""
        return "".join(
            char for char in clean_text(value)
            if char == "\n" or (unicodedata.category(char) != "Cf" and _has(self.regular, char))
        ).strip()

    def day(self, value: date) -> str:
        return f"{value.day} {self.labels['months'][value.month - 1]} {value.year}"

    def lines(self, value: str, font: str, size: float, width: float) -> list[str]:
        """Wrapped to `width`, keeping the line breaks; several empty lines count as one."""
        found: list[str] = []
        for line in value.split("\n"):
            if line.strip():
                found += wrap(line, font, size, width)
            elif found and found[-1]:
                found.append("")
        return found

    def write(self, x: float, value: str, *, size: float = 10.0, leading: float = LEADING,
              font: str | None = None, color: Color = TEXT_2, width: float | None = None) -> None:
        """Lines of text from `x`, onto the next page when they do not fit."""
        font = font or self.regular
        width = width or self.page_w - MARGIN_X - x
        for line in self.lines(value, font, size, width):
            self.ensure(leading)
            self.text(x, self.y - leading / 2 - size * 0.36, line, font, size, color)
            self.y -= leading

    def titled(self, title: str, raw: str | None, hidden: str) -> None:
        """A small title and its text, never the title alone at the end of a page. `hidden`: what
        to say when there is a text and the font has none of it."""
        if not (raw and raw.strip()):
            return
        value = self.printable(raw) or hidden
        self.ensure(5 + SMALL_LEADING + LEADING)
        self.y -= 5
        self.eyebrow(title)
        self.write(MARGIN_X + INDENT, value)

    def eyebrow(self, title: str) -> None:
        self.write(MARGIN_X + INDENT, title, size=7.5, leading=SMALL_LEADING, font=self.bold, color=MUTED)

    # ----------------------------------------------------------------- cover
    def cover(self) -> None:
        data, labels = self.data, self.labels
        self.y -= 40
        self.write(MARGIN_X, labels["title"], size=11, leading=18, font=self.bold, color=MUTED)
        self.write(MARGIN_X, self.printable(data.class_name) or "—", size=28, leading=36, font=self.bold, color=TEXT)
        self.y -= 6
        self.write(MARGIN_X, self.printable(data.member) or "—", size=18, leading=26, color=TEXT)
        self.y -= 18

        self.c.setFillColor(LINE)
        self.c.roundRect(MARGIN_X, self.y - 8, self.content_w, 8, 4, stroke=0, fill=1)
        if data.complete and data.total:
            self.c.setFillColor(STATUS_INK["COMPLETE"])
            filled = max(8.0, self.content_w * data.complete / data.total)
            self.c.roundRect(MARGIN_X, self.y - 8, filled, 8, 4, stroke=0, fill=1)
        self.y -= 28

        for label, value in (
            ("progress", labels["of"].format(done=data.complete, total=data.total)),
            ("club", self.printable(data.club)),
            ("ministry", labels["ministries"].get(data.ministry, data.ministry)),
            ("unit", self.printable(data.unit)),
            ("started", self.day(data.started_on)),
            ("invested", self.day(data.invested_on) if data.invested_on else None),
            ("generated", self.day(data.generated_on)),
        ):
            if value:
                self.fact(labels[label], value)

    def fact(self, label: str, value: str) -> None:
        self.text(MARGIN_X, self.y - 13, label, self.regular, 10, MUTED)
        self.write(MARGIN_X + 120, value, size=11.5, leading=19, font=self.bold, color=TEXT)
        self.y -= 4
        self.rule()
        self.y -= 4

    def rule(self) -> None:
        self.c.setStrokeColor(LINE)
        self.c.setLineWidth(0.6)
        self.c.line(MARGIN_X, self.y, MARGIN_X + self.content_w, self.y)

    # ----------------------------------------------------------------- requirements
    def section(self, name: str, requirements: tuple[FolderRequirement, ...]) -> None:
        title = self.printable(name) or self.labels["requirements"]
        height = 22.0 * len(self.lines(title, self.bold, 16, self.content_w))
        self.ensure(8 + height + 8 + HEAD_KEEP)
        self.y -= 8
        self.write(MARGIN_X, title, size=16, leading=22, font=self.bold, color=TEXT)
        self.y -= 8
        for requirement in requirements:
            self.requirement(requirement)

    def requirement(self, r: FolderRequirement) -> None:
        labels = self.labels
        self.ensure(HEAD_KEEP)
        self.rule()
        self.y -= 9
        status, ink = labels["status"][r.status], STATUS_INK[r.status]
        pill_w = self.pill_width(status, 7.5, 15)
        self.pill(MARGIN_X + self.content_w - pill_w, self.y - 15, status, fill=tint(ink, 0.12), ink=ink,
                  size=7.5, height=15)
        label = ellipsize(self.printable(r.label), self.bold, 10, INDENT - 6)
        self.text(MARGIN_X, self.y - LEADING / 2 - 3.6, label, self.bold, 10, TEXT)
        top, page = self.y, self.c.getPageNumber()
        self.write(MARGIN_X + INDENT, self.printable(r.description), color=TEXT,
                   width=self.content_w - INDENT - pill_w - 12)
        if self.c.getPageNumber() == page:
            self.y = min(self.y, top - 16)

        for line, color in self.outcome(r):
            self.write(MARGIN_X + INDENT, line, size=8.5, leading=12.5, color=color)
        self.titled(labels["answer"], r.note, labels["answer_hidden"])
        self.titled(labels["remark"], r.review_note, labels["remark_hidden"])
        if r.photos:
            self.draw_photos(r.photos)
        self.titled(labels["documents"], "\n".join(
            " ".join(self.printable(name).split()) or labels["document"] for name in r.documents),
            labels["document"])
        self.y -= 11

    def outcome(self, r: FolderRequirement) -> list[tuple[str, Color]]:
        """Who signed it and when, or what completed it; and the approved hours."""
        labels, found = self.labels, []
        if r.hours is not None:
            hours = f"{_number(r.hours[0])} / {_number(r.hours[1])}"
            found.append((labels["hours"].format(hours=hours), TEXT_2))
        if r.status == "COMPLETE":
            if r.satisfied_by:
                line = labels["satisfied"].format(name=self.printable(r.satisfied_by))
            elif r.signed_by:
                line = labels["signed_by"].format(name=self.printable(r.signed_by))
            else:
                line = labels["via"].get(r.completed_via, labels["signed"] if r.signed_on else None)
            if line and r.signed_on:
                line += f" · {self.day(r.signed_on)}"
            if line:
                found.append((line, STATUS_INK["COMPLETE"]))
        return found

    # ----------------------------------------------------------------- photos
    def draw_photos(self, photos: tuple[FolderPhoto, ...]) -> None:
        """Rows of three. What is not drawn (without photos, past the limit of a requirement or
        of the folder) is counted."""
        shown = photos[:PHOTOS_PER_REQUIREMENT] if self.data.with_photos else ()
        drawn = 0
        for start in range(0, len(shown), PHOTOS_PER_ROW):
            if self.photos.exhausted:
                break
            drawn += self.photo_row(shown[start:start + PHOTOS_PER_ROW], titled=start == 0)
        left = len(photos) - drawn
        if not left:
            return
        if drawn:
            line = self.labels["more"].format(n=left)
        else:
            line = self.labels["count_one"] if left == 1 else self.labels["count"].format(n=left)
        self.y -= 3
        self.write(MARGIN_X + INDENT, line, size=8.5, leading=12.5, color=MUTED)

    def photo_row(self, photos: tuple[FolderPhoto, ...], titled: bool) -> int:
        """One row, whole on one page. Returns how many it drew: the reader may stop halfway."""
        left = MARGIN_X + INDENT
        width = (self.content_w - INDENT - PHOTO_GAP * (PHOTOS_PER_ROW - 1)) / PHOTOS_PER_ROW
        texts = [self.photo_texts(photo, width) for photo in photos]
        height = PHOTO_H + 4 + SMALL_LEADING * max(len(lines) for lines in texts) + 6
        self.ensure(5 + (SMALL_LEADING if titled else 0) + 2 + height)
        self.y -= 5
        if titled:
            self.eyebrow(self.labels["photos"])
        self.y -= 2
        drawn = 0
        for photo, lines in zip(photos, texts):
            if self.photos.exhausted:
                break
            x = left + drawn * (width + PHOTO_GAP)
            self.photo(photo, x, self.y - PHOTO_H, width)
            for number, (line, color) in enumerate(lines, 1):
                self.text(x, self.y - PHOTO_H - 1 - SMALL_LEADING * number, line, self.regular, 7.5, color)
            drawn += 1
        self.y -= height
        return drawn

    def photo_texts(self, photo: FolderPhoto, width: float) -> list[tuple[str, Color]]:
        when = self.day(photo.taken_on) if photo.taken_on else ""
        where = " · ".join(filter(None, (when, self.printable(photo.place))))
        return [
            (line, color)
            for value, color in ((self.printable(photo.caption), TEXT_2), (where, MUTED)) if value
            for line in wrap(value, self.regular, 7.5, width)
        ]

    def jpeg(self, key: str) -> _Jpeg | None:
        body = self.photos(key)
        if body is None:
            return None
        try:
            return _Jpeg(f"photo{self.embedded}", body)
        except Exception as exc:    # what the photo's process gave is not to be trusted either
            logger.warning("class folder: evidence %s is not a JPEG: %s", PurePosixPath(key).stem,
                           type(exc).__name__)
            return None

    def photo(self, photo: FolderPhoto, x: float, y: float, width: float) -> None:
        self.c.setFillColor(CARD)
        self.c.setStrokeColor(LINE)
        self.c.setLineWidth(0.6)
        self.c.rect(x, y, width, PHOTO_H, stroke=1, fill=1)
        image = self.jpeg(photo.storage_key)
        if image is None:
            self.text(x + width / 2, y + PHOTO_H / 2 - 3, self.labels["failed"], self.regular, 8, MUTED,
                      align="center")
            return
        self.embedded += 1
        self.c._doc.addForm(image.name, image)
        scale = min(width / image.width, PHOTO_H / image.height)
        w, h = image.width * scale, image.height * scale
        self.c.saveState()
        self.c.translate(x + (width - w) / 2, y + (PHOTO_H - h) / 2)
        self.c.scale(w, h)
        self.c.doForm(image.name)
        self.c.restoreState()

    # ----------------------------------------------------------------- document
    def _footer(self, c: canvas.Canvas, page: int, total: int) -> None:
        self.y = FOOTER_RULE
        self.rule()
        self.text(MARGIN_X, 36, SITE, self.bold, 8, MUTED)
        self.text(self.page_w - MARGIN_X, 36, f"{page} / {total}", self.bold, 8, MUTED, align="right")

    def render(self) -> bytes:
        self.c.setTitle(f"{self.labels['title']} · {self.printable(self.data.class_name)}")
        self.c.setAuthor(SITE)
        self.c.setCreator(SITE)
        self.cover()
        if self.data.sections:
            self.new_page()
        for section in self.data.sections:
            self.section(section.name, section.requirements)
        self.photos.close()         # its memory is free before `save` asks for more
        self.c.showPage()
        self.c.save()
        return self.out.getvalue()


def render_folder_pdf(data: FolderData, photos: PhotoReader) -> bytes:
    """Blocking: it reads the photos while it draws, and closes them. Call it off the event loop."""
    try:
        return _FolderRenderer(data, photos).render()
    finally:
        photos.close()
