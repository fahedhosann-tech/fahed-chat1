import os
import re
import io
import json
import base64
import hashlib
import threading
import requests

import arabic_reshaper
from bidi.algorithm import get_display

from datetime import datetime, timezone

from kivy.app import App
from kivy.metrics import dp
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.core.image import Image as CoreImage
from kivy.graphics import Color, RoundedRectangle, Rectangle, Line, Ellipse
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.image import Image as KivyImage, AsyncImage
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.button import Button
from kivy.uix.widget import Widget
from kivy.uix.scrollview import ScrollView
from kivy.uix.popup import Popup
from kivy.uix.filechooser import FileChooserIconView
from kivy.uix.screenmanager import ScreenManager, Screen, FadeTransition

try:
    from plyer import filechooser as plyer_filechooser

    HAS_PLYER_CHOOSER = True
except Exception:
    plyer_filechooser = None
    HAS_PLYER_CHOOSER = False

try:
    from jnius import autoclass

    HAS_JNIUS = True
except Exception:
    autoclass = None
    HAS_JNIUS = False

try:
    from PIL import Image as PILImage

    HAS_PIL = True
except Exception:
    PILImage = None
    HAS_PIL = False


# =========================
# ARABIC & SCRIPT SUPPORT
# =========================

DEFAULT_FONT = "Roboto"

_CANDIDATE_ARABIC_FONTS = [
    "/system/fonts/NotoNaskhArabicUI-Regular.ttf",
    "/system/fonts/NotoNaskhArabic-Regular.ttf",
    "/system/fonts/DroidSansArabic.ttf",
]

_CANDIDATE_ARABIC_BOLD_FONTS = [
    "/system/fonts/NotoNaskhArabicUI-Bold.ttf",
    "/system/fonts/NotoNaskhArabic-Bold.ttf",
    "/system/fonts/DroidSansArabic-Bold.ttf",
]


def _resolve_font(candidates, fallback):
    for path in candidates:
        if os.path.isfile(path):
            return path
    return fallback


ARABIC_FONT = _resolve_font(_CANDIDATE_ARABIC_FONTS, DEFAULT_FONT)
ARABIC_BOLD_FONT = _resolve_font(_CANDIDATE_ARABIC_BOLD_FONTS, ARABIC_FONT)

ARABIC_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)


def has_arabic(text):
    if not isinstance(text, str):
        text = str(text)
    return bool(ARABIC_RE.search(text))


def arabic_display(text):
    """
    معالجة النص العربي للعرض فقط.
    لا تستخدم هذه الدالة قبل حفظ الرسائل في Firebase.
    """
    if not isinstance(text, str):
        text = str(text)

    if not has_arabic(text):
        return text

    try:
        reshaped = arabic_reshaper.reshape(text)
        return get_display(reshaped)
    except Exception:
        return text


def _parse_iso_to_local(created_str):
    if not created_str:
        return None
    normalized = created_str.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is not None:
        return dt.astimezone()
    return dt.replace(tzinfo=timezone.utc).astimezone()


def format_message_time_ampm(created_str):
    """
    يحول طابع ISO الزمني إلى صيغة 12 ساعة مع 'ص' أو 'م'.
    """
    if not created_str:
        return ""
    try:
        dt_local = _parse_iso_to_local(created_str)
        hour24 = dt_local.hour
        minute = dt_local.minute
        period = arabic_display("ص") if hour24 < 12 else arabic_display("م")
        hour12 = hour24 % 12
        if hour12 == 0:
            hour12 = 12
        return f"{hour12}:{minute:02d} {period}"
    except Exception:
        try:
            parts = created_str.split("T")[1][:5].split(":")
            hour24 = int(parts[0])
            minute = int(parts[1])
            period = arabic_display("ص") if hour24 < 12 else arabic_display("م")
            hour12 = hour24 % 12 or 12
            return f"{hour12}:{minute:02d} {period}"
        except Exception:
            return ""


def format_presence_text(status, last_seen_str):
    """
    يعيد نص الحالة معربًا للعرض: 'متصل الآن' أو 'آخر ظهور ...'.
    """
    if (status or "").lower() == "online":
        return arabic_display("متصل الآن")

    if not last_seen_str:
        return arabic_display("غير متصل")

    try:
        dt_local = _parse_iso_to_local(last_seen_str)
        now_local = datetime.now().astimezone()
        diff_seconds = max(0, int((now_local - dt_local).total_seconds()))

        if diff_seconds < 60:
            return arabic_display("آخر ظهور منذ لحظات")

        diff_minutes = diff_seconds // 60
        if diff_minutes < 60:
            return arabic_display(f"آخر ظهور منذ {diff_minutes} د")

        time_part = format_message_time_ampm(last_seen_str)
        if dt_local.date() == now_local.date():
            return arabic_display("آخر ظهور اليوم ") + time_part

        day_str = dt_local.strftime("%Y-%m-%d")
        return arabic_display(f"آخر ظهور {day_str} ") + time_part
    except Exception:
        return arabic_display("غير متصل")


def apply_smart_font(widget, text, bold=False):
    """
    يضبط الخط والاتجاه بحسب النص دون إسناد سلسلة فارغة إلى font_name.
    """
    raw = "" if text is None else str(text)
    if has_arabic(raw):
        widget.font_name = ARABIC_BOLD_FONT if bold else ARABIC_FONT
        widget.text = arabic_display(raw)
    else:
        widget.font_name = DEFAULT_FONT
        widget.text = raw


def ar_label(text, **kwargs):
    """إنشاء Label للنصوص العربية أو الإنجليزية بأمان."""
    is_bold = bool(kwargs.get("bold", False))
    if has_arabic(text):
        kwargs.setdefault(
            "font_name", ARABIC_BOLD_FONT if is_bold else ARABIC_FONT
        )
        return Label(text=arabic_display(text), **kwargs)
    kwargs.setdefault("font_name", DEFAULT_FONT)
    return Label(text=str(text), **kwargs)


# =========================
# IMAGE ENCODING / DECODING
# =========================

def _read_image_bytes_from_path_or_uri(file_path):
    if not file_path:
        raise Exception("لم يتم اختيار صورة")

    if os.path.isfile(file_path):
        with open(file_path, "rb") as f:
            return f.read()

    if file_path.startswith("content://") and HAS_JNIUS and autoclass is not None:
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Uri = autoclass("android.net.Uri")
        activity = PythonActivity.mActivity
        resolver = activity.getContentResolver()
        uri = Uri.parse(file_path)
        input_stream = resolver.openInputStream(uri)
        if input_stream is None:
            raise Exception("تعذر فتح ملف الصورة من الاستوديو")
        try:
            chunks = bytearray()
            buf = bytearray(8192)
            while True:
                n = input_stream.read(buf)
                if n is None or n <= 0:
                    break
                chunks.extend(buf[:n])
            return bytes(chunks)
        finally:
            input_stream.close()

    raise Exception("الملف غير موجود")


def encode_image_file_to_data_uri(file_path, max_dim=512, quality=72):
    """
    يقرأ ملف صورة من الاستوديو أو الجهاز ويضغطه إلى JPEG مصغر بصيغة data URI
    ليسهل حفظه في Firestore داخل photoUrl أو imageData.
    """
    raw = _read_image_bytes_from_path_or_uri(file_path)
    if not raw:
        raise Exception("الصورة فارغة")

    if HAS_PIL and PILImage is not None:
        with PILImage.open(io.BytesIO(raw)) as img:
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            scale = min(1.0, float(max_dim) / float(max(w, h)))
            if scale < 1.0:
                new_size = (
                    max(1, int(w * scale)),
                    max(1, int(h * scale)),
                )
                img = img.resize(new_size, PILImage.Resampling.LANCZOS)
            buf = io.BytesIO()
            q = quality
            while q >= 35:
                buf.seek(0)
                buf.truncate(0)
                img.save(buf, format="JPEG", quality=q, optimize=True)
                if len(buf.getvalue()) <= 380000:
                    break
                q -= 12
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return "data:image/jpeg;base64," + b64

    if len(raw) > 520000:
        raise Exception("حجم الصورة كبير، ثبّت مكتبة Pillow أو اختر صورة أصغر")
    ext = os.path.splitext(str(file_path))[1].lower().lstrip(".")
    mime = "image/png" if ext == "png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def create_image_widget_from_source(source_str, size_tuple, fallback_letter="?"):
    """
    ينشئ Widget يعرض صورة سواء كانت رابط http/https أو data:image/...;base64,...
    أو يعيد دائرة الحرف الأول عند عدم وجود صورة.
    """
    w, h = size_tuple
    src = (source_str or "").strip()

    if src.startswith("data:image") and ";base64," in src:
        try:
            b64_part = src.split(";base64,", 1)[1]
            img_bytes = base64.b64decode(b64_part)
            bio = io.BytesIO(img_bytes)
            core_img = CoreImage(bio, ext="jpg")
            kivy_img = KivyImage(
                texture=core_img.texture,
                size_hint=(None, None),
                size=(w, h),
                fit_mode="cover" if hasattr(KivyImage, "fit_mode") else "scale-down",
            )
            return kivy_img
        except Exception:
            pass

    if src.startswith(("http://", "https://")):
        return AsyncImage(
            source=src,
            size_hint=(None, None),
            size=(w, h),
        )

    circle = BoxLayout(
        size_hint=(None, None),
        size=(w, h),
        padding=dp(2),
    )
    with circle.canvas.before:
        Color(0.11, 0.43, 0.86, 1)
        circle.bg = RoundedRectangle(
            pos=circle.pos, size=circle.size, radius=[min(w, h) * 0.5]
        )
    circle.bind(
        pos=lambda widget, p: setattr(widget.bg, "pos", p),
        size=lambda widget, z: setattr(widget.bg, "size", z),
    )
    initial = ((fallback_letter or "?").strip()[:1] or "?").upper()
    lbl = Label(
        text="",
        font_name=DEFAULT_FONT,
        font_size=min(w, h) * 0.42,
        bold=True,
        color=(1, 1, 1, 1),
    )
    apply_smart_font(lbl, initial, bold=True)
    circle.add_widget(lbl)
    return circle


class CheckMarkWidget(Widget):
    """رسم علامة صح أنيقة وواضحة بدقة عالية."""

    def __init__(self, color=(0.76, 0.96, 1, 1), line_width=dp(1.8), **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (dp(14), dp(12))
        self._color = color
        self._line_width = line_width
        with self.canvas:
            Color(*self._color)
            self._line = Line(
                points=[], width=self._line_width, cap="round", joint="round"
            )
        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *_):
        x, y = self.pos
        w, h = self.size
        p1 = (x + w * 0.16, y + h * 0.48)
        p2 = (x + w * 0.42, y + h * 0.22)
        p3 = (x + w * 0.86, y + h * 0.78)
        self._line.points = [p1[0], p1[1], p2[0], p2[1], p3[0], p3[1]]


class TopHeaderBadge(ButtonBehavior, AnchorLayout):
    """شارة الدائرة الزرقاء مع فقاعة المحادثة ونقطة الحالة الخضراء أو صورة المستخدم."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (dp(58), dp(58))
        self._photo_src = ""
        self._build_default_badge()

    def _build_default_badge(self):
        self.clear_widgets()
        badge = Widget(size_hint=(None, None), size=(dp(56), dp(56)))
        with badge.canvas:
            Color(0.14, 0.43, 0.84, 1)
            self._circle = Ellipse(pos=badge.pos, size=badge.size)

            Color(1, 1, 1, 0.96)
            self._bubble = RoundedRectangle(pos=badge.pos, size=badge.size)

            Color(0.14, 0.43, 0.84, 1)
            self._d1 = Ellipse(pos=badge.pos, size=(dp(4), dp(4)))
            self._d2 = Ellipse(pos=badge.pos, size=(dp(4), dp(4)))
            self._d3 = Ellipse(pos=badge.pos, size=(dp(4), dp(4)))

            Color(0.24, 0.85, 0.56, 1)
            self._online_dot = Ellipse(
                pos=badge.pos, size=(dp(14), dp(14))
            )

        def _redraw(w, *_):
            x, y = w.pos
            ww, hh = w.size
            self._circle.pos = (x, y)
            self._circle.size = (ww, hh)

            bw, bh = ww * 0.54, hh * 0.36
            bx = x + (ww - bw) * 0.5
            by = y + (hh - bh) * 0.52
            self._bubble.pos = (bx, by)
            self._bubble.size = (bw, bh)
            self._bubble.radius = [bh * 0.45]

            dot_d = dp(3.6)
            dy = by + (bh - dot_d) * 0.5
            cx = bx + bw * 0.5 - dot_d * 0.5
            gap = dp(6.2)
            self._d1.pos = (cx - gap, dy)
            self._d1.size = (dot_d, dot_d)
            self._d2.pos = (cx, dy)
            self._d2.size = (dot_d, dot_d)
            self._d3.pos = (cx + gap, dy)
            self._d3.size = (dot_d, dot_d)

            od = dp(14)
            self._online_dot.pos = (x + ww - od + dp(1), y - dp(1))
            self._online_dot.size = (od, od)

        badge.bind(pos=_redraw, size=_redraw)
        self.add_widget(badge)

    def set_photo(self, photo_url, fallback_name="F"):
        photo_url = (photo_url or "").strip()
        if photo_url == self._photo_src and self.children:
            return
        self._photo_src = photo_url
        if not photo_url:
            self._build_default_badge()
            return

        self.clear_widgets()
        img_w = create_image_widget_from_source(
            photo_url, (dp(54), dp(54)), fallback_letter=fallback_name
        )
        self.add_widget(img_w)


class SmallNavPill(ButtonBehavior, BoxLayout):
    """زر علوي مستدير بنفس أسلوب الصورة (محادثات، حسابي، الإعدادات، خروج)."""

    def __init__(self, text, bg_color, icon_kind="chat", **kwargs):
        super().__init__(**kwargs)
        self.orientation = "horizontal"
        self.spacing = dp(5)
        self.padding = [dp(8), dp(4)]
        self.size_hint_y = None
        self.height = dp(40)
        self._bg_color = bg_color
        self._icon_kind = icon_kind

        with self.canvas.before:
            Color(*self._bg_color)
            self._bg = RoundedRectangle(
                pos=self.pos, size=self.size, radius=[dp(12)]
            )
            Color(1, 1, 1, 0.12)
            self._border = Line(
                rounded_rectangle=(
                    self.x,
                    self.y,
                    self.width,
                    self.height,
                    dp(12),
                ),
                width=dp(1),
            )

        self.lbl = Label(
            text=arabic_display(text),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(12.5),
            color=(0.97, 0.99, 1, 1),
            halign="center",
            valign="middle",
        )
        self.lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.icon_w = Widget(size_hint=(None, None), size=(dp(16), dp(16)))
        with self.icon_w.canvas:
            Color(0.96, 0.98, 1, 0.95)
            self._ic_line = Line(points=[], width=dp(1.5), cap="round")
            self._ic_rect = RoundedRectangle(
                pos=self.icon_w.pos, size=(0, 0)
            )

        self.add_widget(self.lbl)
        self.add_widget(self.icon_w)

        self.bind(pos=self._update_graphics, size=self._update_graphics)
        self.icon_w.bind(pos=self._draw_icon, size=self._draw_icon)

    def _update_graphics(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._border.rounded_rectangle = (
            self.x,
            self.y,
            self.width,
            self.height,
            dp(12),
        )

    def _draw_icon(self, *_):
        x, y = self.icon_w.pos
        w, h = self.icon_w.size
        self._ic_line.points = []
        self._ic_rect.size = (0, 0)

        if self._icon_kind == "chat":
            self._ic_rect.pos = (x + dp(1), y + dp(3))
            self._ic_rect.size = (w - dp(2), h - dp(5))
            self._ic_rect.radius = [dp(5)]
        elif self._icon_kind == "profile":
            self._ic_rect.pos = (x + dp(2), y + dp(2))
            self._ic_rect.size = (dp(3), dp(6))
            self._ic_rect.radius = [dp(1.5)]
        elif self._icon_kind == "settings":
            cx, cy = x + w * 0.5, y + h * 0.5
            self._ic_line.points = [
                cx - dp(5),
                cy,
                cx + dp(5),
                cy,
                cx,
                cy - dp(5),
                cx,
                cy + dp(5),
            ]
        elif self._icon_kind == "logout":
            self._ic_line.points = [
                x + dp(3),
                y + h * 0.5,
                x + w - dp(3),
                y + h * 0.5,
                x + w - dp(7),
                y + h * 0.5 + dp(3.5),
                x + w - dp(3),
                y + h * 0.5,
                x + w - dp(7),
                y + h * 0.5 - dp(3.5),
            ]


class SearchBannerCard(ButtonBehavior, BoxLayout):
    """بطاقة البحث العريضة الزرقاء بنفس أسلوب الصورة."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = "horizontal"
        self.size_hint_y = None
        self.height = dp(64)
        self.padding = [dp(16), dp(10)]
        self.spacing = dp(12)

        with self.canvas.before:
            Color(0.08, 0.30, 0.64, 1)
            self._bg = RoundedRectangle(
                pos=self.pos, size=self.size, radius=[dp(20)]
            )
            Color(0.25, 0.56, 0.96, 0.35)
            self._border = Line(
                rounded_rectangle=(
                    self.x,
                    self.y,
                    self.width,
                    self.height,
                    dp(20),
                ),
                width=dp(1.2),
            )

        chevron = Label(
            text="<",
            font_name=DEFAULT_FONT,
            font_size=dp(22),
            bold=True,
            color=(0.95, 0.98, 1, 1),
            size_hint_x=None,
            width=dp(22),
        )

        title = Label(
            text=arabic_display("البحث عن أشخاص وبدء محادثة"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(15),
            color=(0.98, 0.99, 1, 1),
            halign="right",
            valign="middle",
        )
        title.bind(size=lambda w, s: setattr(w, "text_size", s))

        divider = Widget(size_hint_x=None, width=dp(2))
        with divider.canvas:
            Color(0.65, 0.82, 1, 0.45)
            divider.line = Rectangle(pos=divider.pos, size=divider.size)
        divider.bind(
            pos=lambda w, p: setattr(w.line, "pos", (w.x, w.y + dp(6))),
            size=lambda w, s: setattr(
                w.line, "size", (dp(1.2), max(0, w.height - dp(12)))
            ),
        )

        people_icon = Label(
            text=arabic_display("••"),
            font_name=DEFAULT_FONT,
            font_size=dp(20),
            bold=True,
            color=(0.92, 0.97, 1, 1),
            size_hint_x=None,
            width=dp(36),
        )

        self.add_widget(chevron)
        self.add_widget(title)
        self.add_widget(divider)
        self.add_widget(people_icon)

        self.bind(pos=self._update_rect, size=self._update_rect)

    def _update_rect(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._border.rounded_rectangle = (
            self.x,
            self.y,
            self.width,
            self.height,
            dp(20),
        )


# =========================
# FIREBASE SETTINGS
# =========================

API_KEY = "AIzaSyBWq_2Ru_EsEAvdJwa0PJacF0vD8XhDBSg"
PROJECT_ID = "fahad-chat-34a6a"

AUTH_URL = "https://identitytoolkit.googleapis.com/v1/accounts:"
TOKEN_REFRESH_URL = "https://securetoken.googleapis.com/v1/token?key=" + API_KEY

FIRESTORE_BASE = (
    "https://firestore.googleapis.com/v1/projects/"
    + PROJECT_ID
    + "/databases/(default)"
)
FIRESTORE_URL = FIRESTORE_BASE + "/documents"

Window.clearcolor = (0.03, 0.055, 0.13, 1)
Window.softinput_mode = "below_target"


class SmartChatInput(TextInput):
    """
    حقل إدخال للرسائل يضبط الخط حسب وجود العربية ويحافظ على استقرار المؤشر.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("font_name", ARABIC_FONT)
        super().__init__(**kwargs)
        self.bind(text=self._on_text_changed)

    def _on_text_changed(self, instance, value):
        target_font = ARABIC_FONT if has_arabic(value) else DEFAULT_FONT
        if self.font_name != target_font:
            self.font_name = target_font


class UserCard(ButtonBehavior, BoxLayout):
    """Clickable, styled user/conversation card matching the image."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = "horizontal"
        self.padding = [dp(14), dp(10)]
        self.spacing = dp(12)
        self.size_hint_y = None
        self.height = dp(82)
        with self.canvas.before:
            Color(0.055, 0.095, 0.21, 0.96)
            self.card_bg = RoundedRectangle(
                pos=self.pos, size=self.size, radius=[dp(20)]
            )
            Color(0.18, 0.36, 0.64, 0.35)
            self.card_border = Line(
                rounded_rectangle=(
                    self.x,
                    self.y,
                    self.width,
                    self.height,
                    dp(20),
                ),
                width=dp(1.1),
            )
        self.bind(pos=self._update_card, size=self._update_card)

    def _update_card(self, *_):
        self.card_bg.pos = self.pos
        self.card_bg.size = self.size
        self.card_border.rounded_rectangle = (
            self.x,
            self.y,
            self.width,
            self.height,
            dp(20),
        )


class FahadChatApp(App):

    def _session_file_path(self):
        os.makedirs(self.user_data_dir, exist_ok=True)
        return os.path.join(self.user_data_dir, "fahad_chat_session.json")

    def _save_session_locally(self, refresh_token, email, uid):
        if not refresh_token or not uid:
            return
        try:
            payload = {
                "refresh_token": refresh_token,
                "email": email or "",
                "uid": uid,
            }
            with open(self._session_file_path(), "w", encoding="utf-8") as f:
                json.dump(payload, f)
        except Exception:
            pass

    def _load_session_locally(self):
        path = self._session_file_path()
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("refresh_token"):
                return data
        except Exception:
            pass
        return None

    def _clear_session_locally(self):
        path = self._session_file_path()
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass

    def build(self):
        Window.softinput_mode = "below_target"
        Window.bind(keyboard_height=self._on_keyboard_height)

        self.user_token = None
        self.refresh_token = None
        self.user_id = None
        self.user_email = None
        self.display_name = None

        self.current_chat_id = None
        self.current_chat_user = None

        self.poll_event = None
        self.presence_event = None
        self.chats_poll_event = None
        self.messages_loading = False
        self.chat_loading = False
        self.chats_loading = False
        self.last_messages_signature = None
        self.last_chats_signature = None
        self.profile_photo_url = ""
        self.profile_saving = False
        self.auto_login_attempted = False
        self._focused_input = None
        self._logout_popup = None

        self.sm = ScreenManager(transition=FadeTransition())

        self.create_login_screen()
        self.create_home_screen()
        self.create_search_screen()
        self.create_chat_screen()
        self.create_profile_screen()
        self.create_settings_screen()

        self.sm.add_widget(self.login_screen)
        self.sm.add_widget(self.home_screen)
        self.sm.add_widget(self.search_screen)
        self.sm.add_widget(self.chat_screen)
        self.sm.add_widget(self.profile_screen)
        self.sm.add_widget(self.settings_screen)

        saved_session = self._load_session_locally()
        if saved_session:
            self.sm.current = "login"
            self.login_btn.disabled = True
            self.signup_btn.disabled = True
            self.show_message(
                "Signing in automatically...", (0.3, 0.7, 1, 1)
            )
            Clock.schedule_once(
                lambda dt: self._start_auto_login(saved_session), 0.1
            )
        else:
            self.sm.current = "login"

        return self.sm

    def _on_keyboard_height(self, window, height):
        if height > 0 and self._focused_input is not None:
            Clock.schedule_once(
                lambda dt: self._scroll_focused_input_into_view(), 0.12
            )

    def _bind_keyboard_scroll(self, text_input, scroll_view):
        def _on_focus(inst, focused):
            if focused:
                self._focused_input = (inst, scroll_view)
                Window.softinput_mode = "below_target"
                Clock.schedule_once(
                    lambda dt: self._scroll_focused_input_into_view(), 0.15
                )
            elif self._focused_input and self._focused_input[0] is inst:
                self._focused_input = None

        text_input.bind(focus=_on_focus)

    def _scroll_focused_input_into_view(self):
        if not self._focused_input:
            return
        widget, sv = self._focused_input
        if not widget or not sv or not sv.parent:
            return
        try:
            content = sv.children[0] if sv.children else None
            if not content or content.height <= sv.height:
                return
            widget_y_in_content = widget.y - content.y
            target_y = max(
                0.0,
                min(
                    content.height - sv.height,
                    widget_y_in_content - sv.height * 0.45,
                ),
            )
            max_scroll = max(1.0, content.height - sv.height)
            sv.scroll_y = max(0.0, min(1.0, target_y / max_scroll))
        except Exception:
            pass

    def on_stop(self):
        self._stop_presence_heartbeat()
        self.stop_chat_polling()
        self._stop_chats_polling()
        if self.user_token and self.user_id:
            try:
                self._set_presence_sync(
                    self.user_token, self.user_id, "offline"
                )
            except Exception:
                pass

    def _start_auto_login(self, saved_session):
        if self.auto_login_attempted:
            return
        self.auto_login_attempted = True
        threading.Thread(
            target=self._auto_login_worker,
            args=(saved_session,),
            daemon=True,
        ).start()

    def _auto_login_worker(self, saved_session):
        try:
            resp = requests.post(
                TOKEN_REFRESH_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": saved_session["refresh_token"],
                },
                timeout=20,
            )
            data = resp.json()
            if not resp.ok:
                raise Exception(
                    data.get("error", {}).get("message", "Session expired")
                )

            id_token = data.get("id_token")
            new_refresh = (
                data.get("refresh_token") or saved_session["refresh_token"]
            )
            uid = data.get("user_id") or saved_session.get("uid")
            email = saved_session.get("email") or ""

            if not id_token or not uid:
                raise Exception("Missing session fields")

            auth_payload = {
                "idToken": id_token,
                "refreshToken": new_refresh,
                "localId": uid,
                "email": email,
            }
            Clock.schedule_once(
                lambda dt: self.auth_success(auth_payload), 0
            )
        except Exception:
            self._clear_session_locally()
            Clock.schedule_once(lambda dt: self._reset_login_form(), 0)

    def _reset_login_form(self):
        self.login_btn.disabled = False
        self.signup_btn.disabled = False
        self.show_message("Welcome to Fahad Chat", (0.3, 0.8, 0.6, 1))

    # =========================
    # PRESENCE (ONLINE / LAST SEEN)
    # =========================

    def _set_presence_sync(self, token, uid, status):
        if not token or not uid:
            return
        now = (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        }
        fields = {
            "status": {"stringValue": status},
            "lastSeen": {"timestampValue": now},
        }
        for collection in ("publicProfiles", "users"):
            url = FIRESTORE_URL + "/" + collection + "/" + uid
            requests.patch(
                url,
                headers=headers,
                params={"updateMask.fieldPaths": ["status", "lastSeen"]},
                json={"fields": fields},
                timeout=12,
            )

    def _start_presence_heartbeat(self):
        self._stop_presence_heartbeat()
        if not self.user_token or not self.user_id:
            return
        token = self.user_token
        uid = self.user_id
        threading.Thread(
            target=self._set_presence_sync,
            args=(token, uid, "online"),
            daemon=True,
        ).start()
        self.presence_event = Clock.schedule_interval(
            self._heartbeat_tick, 25
        )

    def _heartbeat_tick(self, dt):
        if not self.user_token or not self.user_id:
            return
        token = self.user_token
        uid = self.user_id
        threading.Thread(
            target=self._set_presence_sync,
            args=(token, uid, "online"),
            daemon=True,
        ).start()

    def _stop_presence_heartbeat(self):
        if self.presence_event is not None:
            self.presence_event.cancel()
            self.presence_event = None

    def _refresh_current_chat_peer_presence(self):
        if (
            not self.current_chat_user
            or not self.user_token
            or self.chat_loading
        ):
            return
        peer_uid = self.current_chat_user.get("uid")
        if not peer_uid:
            return
        token = self.user_token

        def _worker():
            try:
                url = FIRESTORE_URL + "/publicProfiles/" + peer_uid
                resp = requests.get(
                    url,
                    headers={"Authorization": "Bearer " + token},
                    timeout=12,
                )
                if not resp.ok:
                    return
                fields = resp.json().get("fields", {})
                status = fields.get("status", {}).get("stringValue", "offline")
                last_seen = fields.get("lastSeen", {}).get(
                    "timestampValue", ""
                )
                photo = fields.get("photoUrl", {}).get("stringValue", "")
                Clock.schedule_once(
                    lambda dt: self._apply_peer_presence_ui(
                        peer_uid, status, last_seen, photo
                    ),
                    0,
                )
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_peer_presence_ui(
        self, peer_uid, status, last_seen, photo=""
    ):
        if (
            not self.current_chat_user
            or self.current_chat_user.get("uid") != peer_uid
        ):
            return
        self.current_chat_user["status"] = status
        self.current_chat_user["lastSeen"] = last_seen
        if photo:
            self.current_chat_user["photo"] = photo
            self._set_chat_header_avatar(
                photo, self.current_chat_user.get("name", "C")
            )
        is_online = (status or "").lower() == "online"
        self.chat_status.font_name = ARABIC_FONT
        self.chat_status.color = (
            (0.24, 0.90, 0.60, 1) if is_online else (0.66, 0.76, 0.88, 1)
        )
        self.chat_status.text = format_presence_text(status, last_seen)

    def _set_chat_header_avatar(self, photo_src, fallback_name):
        self.chat_avatar_wrap.clear_widgets()
        src = (photo_src or "").strip()
        if src.startswith(("data:image", "http://", "https://")):
            w = create_image_widget_from_source(
                src, (dp(46), dp(46)), fallback_letter=fallback_name
            )
            self.chat_avatar_wrap.add_widget(w)
        else:
            lbl = Label(
                text="",
                font_name=DEFAULT_FONT,
                font_size=dp(20),
                bold=True,
                color=(1, 1, 1, 1),
                size_hint=(None, None),
                size=(dp(46), dp(46)),
            )
            with lbl.canvas.before:
                Color(0.14, 0.52, 0.92, 1)
                lbl.bg = RoundedRectangle(
                    pos=lbl.pos, size=lbl.size, radius=[dp(23)]
                )
            lbl.bind(
                pos=lambda widget, p: setattr(widget.bg, "pos", p),
                size=lambda widget, z: setattr(widget.bg, "size", z),
            )
            initial = (
                (fallback_name or "?").strip()[:1] or "?"
            ).upper()
            apply_smart_font(lbl, initial, bold=True)
            self.chat_avatar_wrap.add_widget(lbl)

    # =========================
    # LOGIN SCREEN (KEYBOARD SAFE)
    # =========================

    def create_login_screen(self):
        self.login_screen = Screen(name="login")

        login_scroll = ScrollView(
            do_scroll_x=False,
            bar_width=dp(3),
            scroll_type=["bars", "content"],
        )

        layout = BoxLayout(
            orientation="vertical",
            padding=[dp(25), dp(30), dp(25), dp(36)],
            spacing=dp(12),
            size_hint_y=None,
        )
        layout.bind(minimum_height=layout.setter("height"))

        layout.add_widget(
            Label(
                text="[b]F[/b]",
                markup=True,
                font_name=DEFAULT_FONT,
                font_size=dp(65),
                color=(0.2, 0.65, 1, 1),
                size_hint_y=None,
                height=dp(85),
            )
        )

        layout.add_widget(
            Label(
                text="[b]FAHAD CHAT[/b]",
                markup=True,
                font_name=DEFAULT_FONT,
                font_size=dp(27),
                color=(1, 1, 1, 1),
                size_hint_y=None,
                height=dp(45),
            )
        )

        layout.add_widget(
            Label(
                text="Your world. Your friends. Your chat.",
                font_name=DEFAULT_FONT,
                font_size=dp(13),
                color=(0.6, 0.72, 0.9, 1),
                size_hint_y=None,
                height=dp(30),
            )
        )

        layout.add_widget(Widget(size_hint_y=None, height=dp(16)))

        self.email = TextInput(
            hint_text="Email address",
            font_name=DEFAULT_FONT,
            multiline=False,
            size_hint_y=None,
            height=dp(55),
            padding=[dp(15), dp(15)],
            background_color=(0.10, 0.14, 0.23, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.6, 0.65, 0.75, 1),
        )
        self._bind_keyboard_scroll(self.email, login_scroll)
        layout.add_widget(self.email)

        self.password = TextInput(
            hint_text="Password",
            font_name=DEFAULT_FONT,
            password=True,
            multiline=False,
            size_hint_y=None,
            height=dp(55),
            padding=[dp(15), dp(15)],
            background_color=(0.10, 0.14, 0.23, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.6, 0.65, 0.75, 1),
        )
        self._bind_keyboard_scroll(self.password, login_scroll)
        layout.add_widget(self.password)

        layout.add_widget(Widget(size_hint_y=None, height=dp(10)))

        self.login_btn = Button(
            text="LOGIN",
            font_name=DEFAULT_FONT,
            bold=True,
            size_hint_y=None,
            height=dp(55),
            background_normal="",
            background_color=(0.10, 0.45, 0.95, 1),
        )
        self.login_btn.bind(on_press=self.login)
        layout.add_widget(self.login_btn)

        self.signup_btn = Button(
            text="CREATE ACCOUNT",
            font_name=DEFAULT_FONT,
            bold=True,
            size_hint_y=None,
            height=dp(55),
            background_normal="",
            background_color=(0.13, 0.18, 0.28, 1),
            color=(0.3, 0.7, 1, 1),
        )
        self.signup_btn.bind(on_press=self.signup)
        layout.add_widget(self.signup_btn)

        self.message = Label(
            text="Welcome to Fahad Chat",
            font_name=DEFAULT_FONT,
            font_size=dp(14),
            color=(0.3, 0.8, 0.6, 1),
            size_hint_y=None,
            height=dp(55),
        )
        layout.add_widget(self.message)
        layout.add_widget(Widget(size_hint_y=None, height=dp(24)))

        layout.add_widget(
            Label(
                text="CONNECTING THE WORLD",
                font_name=DEFAULT_FONT,
                font_size=dp(10),
                color=(0.45, 0.55, 0.7, 1),
                size_hint_y=None,
                height=dp(25),
            )
        )

        login_scroll.add_widget(layout)
        self.login_screen.add_widget(login_scroll)

    # =========================
    # HOME SCREEN (MATCHING DESIGN)
    # =========================

    def create_home_screen(self):
        self.home_screen = Screen(name="home")

        root = FloatLayout()

        with root.canvas.before:
            Color(0.025, 0.048, 0.12, 1)
            self._home_bg = Rectangle(pos=root.pos, size=root.size)

            Color(0.11, 0.25, 0.54, 0.42)
            self._top_wave = Ellipse(
                pos=root.pos, size=(dp(240), dp(160))
            )

            Color(0.08, 0.22, 0.50, 0.55)
            self._bot_wave_l = Ellipse(
                pos=root.pos, size=(dp(280), dp(110))
            )
            self._bot_wave_r = Ellipse(
                pos=root.pos, size=(dp(280), dp(120))
            )

        def _update_home_waves(w, *_):
            self._home_bg.pos = w.pos
            self._home_bg.size = w.size
            self._top_wave.pos = (w.x - dp(60), w.top - dp(85))
            self._top_wave.size = (w.width * 0.62, dp(165))
            self._bot_wave_l.pos = (w.x - dp(30), w.y - dp(55))
            self._bot_wave_l.size = (w.width * 0.68, dp(115))
            self._bot_wave_r.pos = (w.x + w.width * 0.35, w.y - dp(50))
            self._bot_wave_r.size = (w.width * 0.72, dp(125))

        root.bind(pos=_update_home_waves, size=_update_home_waves)

        layout = BoxLayout(
            orientation="vertical",
            padding=[dp(16), dp(22), dp(16), dp(12)],
            spacing=dp(12),
            size_hint=(1, 1),
        )

        # Header Row
        top_bar = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(62),
            spacing=dp(10),
        )

        brand_col = BoxLayout(orientation="vertical", spacing=dp(2))
        title_lbl = Label(
            text=arabic_display("فهد شات"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(28),
            color=(0.98, 0.99, 1, 1),
            halign="right",
            valign="middle",
        )
        title_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        user_sub_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(22),
            spacing=dp(6),
        )
        self.home_email = Label(
            text="",
            font_name=DEFAULT_FONT,
            font_size=dp(12),
            color=(0.76, 0.85, 0.97, 1),
            halign="right",
            valign="middle",
            size_hint_x=0.62,
            shorten=True,
            shorten_from="left",
        )
        self.home_email.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.home_name_label = Label(
            text="",
            font_name=DEFAULT_FONT,
            font_size=dp(12.5),
            bold=True,
            color=(0.94, 0.97, 1, 1),
            halign="right",
            valign="middle",
            size_hint_x=0.38,
            shorten=True,
            shorten_from="left",
        )
        self.home_name_label.bind(
            size=lambda w, s: setattr(w, "text_size", s)
        )

        user_sub_row.add_widget(self.home_email)
        user_sub_row.add_widget(self.home_name_label)

        brand_col.add_widget(title_lbl)
        brand_col.add_widget(user_sub_row)

        self.home_badge = TopHeaderBadge()
        self.home_badge.bind(on_release=self.open_profile)

        top_bar.add_widget(brand_col)
        top_bar.add_widget(self.home_badge)
        layout.add_widget(top_bar)

        # Navigation Pills Row (خروج، الإعدادات، حسابي، محادثات)
        nav_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(42),
            spacing=dp(7),
        )

        logout_pill = SmallNavPill(
            "خروج", (0.34, 0.08, 0.16, 0.95), icon_kind="logout"
        )
        logout_pill.bind(on_release=self.confirm_logout)

        settings_pill = SmallNavPill(
            "الإعدادات", (0.07, 0.18, 0.42, 0.95), icon_kind="settings"
        )
        settings_pill.bind(on_release=self.open_settings)

        profile_pill = SmallNavPill(
            "حسابي", (0.07, 0.20, 0.48, 0.95), icon_kind="profile"
        )
        profile_pill.bind(on_release=self.open_profile)

        chats_pill = SmallNavPill(
            "محادثات", (0.10, 0.36, 0.76, 0.98), icon_kind="chat"
        )
        chats_pill.bind(on_release=lambda *_: self._poll_saved_chats(0))

        nav_row.add_widget(logout_pill)
        nav_row.add_widget(settings_pill)
        nav_row.add_widget(profile_pill)
        nav_row.add_widget(chats_pill)
        layout.add_widget(nav_row)

        # Search CTA Card
        search_card = SearchBannerCard()
        search_card.bind(on_release=self.open_search)
        layout.add_widget(search_card)

        # Section Divider ("المحادثات المحفوظة")
        sec_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(28),
            spacing=dp(10),
        )
        left_line = Widget()
        with left_line.canvas:
            Color(0.28, 0.46, 0.75, 0.35)
            left_line.r = Rectangle(
                pos=left_line.pos, size=left_line.size
            )
        left_line.bind(
            pos=lambda w, p: setattr(
                w.r, "pos", (w.x, w.y + w.height * 0.5)
            ),
            size=lambda w, s: setattr(w.r, "size", (w.width, dp(1))),
        )

        sec_title = Label(
            text=arabic_display("المحادثات المحفوظة"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(14.5),
            color=(0.88, 0.93, 1, 1),
            size_hint_x=None,
            width=dp(135),
        )

        right_line = Widget()
        with right_line.canvas:
            Color(0.28, 0.46, 0.75, 0.35)
            right_line.r = Rectangle(
                pos=right_line.pos, size=right_line.size
            )
        right_line.bind(
            pos=lambda w, p: setattr(
                w.r, "pos", (w.x, w.y + w.height * 0.5)
            ),
            size=lambda w, s: setattr(w.r, "size", (w.width, dp(1))),
        )

        sec_row.add_widget(left_line)
        sec_row.add_widget(sec_title)
        sec_row.add_widget(right_line)
        layout.add_widget(sec_row)

        self.chats_status_label = Label(
            text="",
            font_name=ARABIC_FONT,
            font_size=dp(11),
            color=(0.55, 0.72, 0.92, 0.85),
            size_hint_y=None,
            height=dp(16),
            halign="center",
        )
        self.chats_status_label.bind(
            size=lambda w, s: setattr(w, "text_size", s)
        )
        layout.add_widget(self.chats_status_label)

        self.saved_chats_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
        )
        self.saved_chats_box.bind(
            minimum_height=self.saved_chats_box.setter("height")
        )

        chats_scroll = ScrollView(do_scroll_x=False)
        chats_scroll.add_widget(self.saved_chats_box)
        layout.add_widget(chats_scroll)

        # Bottom Tagline
        footer_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(24),
            spacing=dp(8),
        )
        fl = Widget()
        with fl.canvas:
            Color(0.32, 0.50, 0.80, 0.35)
            fl.r = Rectangle(pos=fl.pos, size=fl.size)
        fl.bind(
            pos=lambda w, p: setattr(w.r, "pos", (w.x, w.y + w.height * 0.5)),
            size=lambda w, s: setattr(w.r, "size", (w.width, dp(1))),
        )

        footer_lbl = Label(
            text=arabic_display("تواصل بأمان .. وابق قريباً ممن تحب"),
            font_name=ARABIC_FONT,
            font_size=dp(11.5),
            color=(0.74, 0.84, 0.96, 0.9),
            size_hint_x=None,
            width=dp(215),
        )

        fr = Widget()
        with fr.canvas:
            Color(0.32, 0.50, 0.80, 0.35)
            fr.r = Rectangle(pos=fr.pos, size=fr.size)
        fr.bind(
            pos=lambda w, p: setattr(w.r, "pos", (w.x, w.y + w.height * 0.5)),
            size=lambda w, s: setattr(w.r, "size", (w.width, dp(1))),
        )

        footer_row.add_widget(fl)
        footer_row.add_widget(footer_lbl)
        footer_row.add_widget(fr)
        layout.add_widget(footer_row)

        heart_lbl = Label(
            text="♥",
            font_name=DEFAULT_FONT,
            font_size=dp(15),
            color=(0.18, 0.56, 0.96, 1),
            size_hint_y=None,
            height=dp(18),
        )
        layout.add_widget(heart_lbl)

        root.add_widget(layout)
        self.home_screen.add_widget(root)

    def _set_home_user_display(self, name, email):
        if name:
            apply_smart_font(self.home_name_label, name, bold=True)
        else:
            self.home_name_label.text = ""
        self.home_email.font_name = DEFAULT_FONT
        self.home_email.text = email or ""
        self.home_badge.set_photo(
            self.profile_photo_url, fallback_name=name or email or "F"
        )

    # =========================
    # SAVED / RECENT CHATS
    # =========================

    def _start_chats_polling(self):
        self._stop_chats_polling()
        if not self.user_token or not self.user_id:
            return
        self.chats_poll_event = Clock.schedule_interval(
            self._poll_saved_chats, 5
        )
        self._poll_saved_chats(0)

    def _stop_chats_polling(self):
        if self.chats_poll_event is not None:
            self.chats_poll_event.cancel()
            self.chats_poll_event = None
        self.chats_loading = False

    def _poll_saved_chats(self, dt):
        if not self.user_token or not self.user_id:
            return
        if self.chats_loading:
            return
        if self.sm.current != "home":
            return

        self.chats_loading = True
        token = self.user_token
        uid = self.user_id

        threading.Thread(
            target=self._fetch_saved_chats_worker,
            args=(token, uid),
            daemon=True,
        ).start()

    def _fetch_saved_chats_worker(self, token, uid):
        try:
            headers = {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            }
            query_url = FIRESTORE_BASE + "/documents:runQuery"
            payload = {
                "structuredQuery": {
                    "from": [{"collectionId": "chats"}],
                    "where": {
                        "fieldFilter": {
                            "field": {"fieldPath": "participants"},
                            "op": "ARRAY_CONTAINS",
                            "value": {"stringValue": uid},
                        }
                    },
                }
            }
            resp = requests.post(
                query_url, headers=headers, json=payload, timeout=20
            )
            if not resp.ok:
                raise Exception(resp.text)

            rows = resp.json()
            peer_uids = []
            chat_meta = {}

            for item in rows:
                doc = item.get("document")
                if not doc:
                    continue
                fields = doc.get("fields", {})
                participants = [
                    v.get("stringValue", "")
                    for v in fields.get("participants", {})
                    .get("arrayValue", {})
                    .get("values", [])
                ]
                other_uid = next(
                    (p for p in participants if p and p != uid), None
                )
                if not other_uid:
                    continue

                last_msg = fields.get("lastMessage", {}).get("stringValue", "")
                last_time = fields.get("lastMessageAt", {}).get(
                    "timestampValue", ""
                ) or fields.get("createdAt", {}).get("timestampValue", "")

                peer_uids.append(other_uid)
                chat_meta[other_uid] = {
                    "lastMessage": last_msg,
                    "lastTime": last_time,
                }

            profiles_resp = requests.get(
                FIRESTORE_URL + "/publicProfiles",
                headers=headers,
                params={"pageSize": 100},
                timeout=20,
            )
            profiles_map = {}
            if profiles_resp.ok:
                for pdoc in profiles_resp.json().get("documents", []):
                    pfields = pdoc.get("fields", {})
                    puid = pfields.get("uid", {}).get("stringValue", "")
                    if puid:
                        profiles_map[puid] = {
                            "uid": puid,
                            "name": pfields.get("displayName", {}).get(
                                "stringValue", "User"
                            ),
                            "status": pfields.get("status", {}).get(
                                "stringValue", "offline"
                            ),
                            "lastSeen": pfields.get("lastSeen", {}).get(
                                "timestampValue", ""
                            ),
                            "photo": pfields.get("photoUrl", {}).get(
                                "stringValue", ""
                            ),
                        }

            conversations = []
            for puid in peer_uids:
                prof = profiles_map.get(
                    puid,
                    {
                        "uid": puid,
                        "name": "User",
                        "status": "offline",
                        "lastSeen": "",
                        "photo": "",
                    },
                )
                meta = chat_meta.get(puid, {})
                conversations.append(
                    {
                        "uid": puid,
                        "name": prof["name"],
                        "status": prof["status"],
                        "lastSeen": prof["lastSeen"],
                        "photo": prof["photo"],
                        "lastMessage": meta.get("lastMessage", ""),
                        "lastTime": meta.get("lastTime", ""),
                    }
                )

            conversations.sort(
                key=lambda c: c.get("lastTime") or "", reverse=True
            )

            Clock.schedule_once(
                lambda dt: self._render_saved_chats(conversations), 0
            )
        except Exception as exc:
            err = str(exc)
            Clock.schedule_once(
                lambda dt: self._on_saved_chats_error(err), 0
            )

    def _on_saved_chats_error(self, error):
        self.chats_loading = False
        self.chats_status_label.font_name = ARABIC_FONT
        self.chats_status_label.text = arabic_display("تعذر التحديث")

    def _render_saved_chats(self, conversations):
        self.chats_loading = False

        signature = tuple(
            (
                c["uid"],
                c["name"],
                c["status"],
                c["lastSeen"],
                c["lastMessage"],
                c["lastTime"],
                c.get("photo", ""),
            )
            for c in conversations
        )
        if signature == self.last_chats_signature:
            return
        self.last_chats_signature = signature
        self.saved_chats_box.clear_widgets()

        if not conversations:
            self.chats_status_label.font_name = ARABIC_FONT
            self.chats_status_label.text = arabic_display("لا توجد محادثات")
            empty_lbl = ar_label(
                "ابحث عن شخص وابدأ مراسلته وسيبقى محفوظًا هنا.",
                font_size=dp(12.5),
                color=(0.55, 0.68, 0.84, 1),
                size_hint_y=None,
                height=dp(44),
            )
            self.saved_chats_box.add_widget(empty_lbl)
            return

        self.chats_status_label.font_name = ARABIC_FONT
        self.chats_status_label.text = arabic_display(
            f"{len(conversations)} محادثة محفوظة"
        )

        for conv in conversations:
            row = UserCard()
            row.bind(on_release=lambda card, u=conv: self.select_user(u))

            # Time + Chevron on the left (matching image)
            right_meta = BoxLayout(
                orientation="horizontal",
                size_hint_x=None,
                width=dp(82),
                spacing=dp(4),
            )
            time_str = format_message_time_ampm(conv.get("lastTime", ""))
            time_lbl = Label(
                text=time_str,
                font_name=ARABIC_FONT if has_arabic(time_str) else DEFAULT_FONT,
                font_size=dp(12),
                color=(0.82, 0.90, 1, 0.9),
                halign="right",
                valign="middle",
            )
            time_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            chev_lbl = Label(
                text="<",
                font_name=DEFAULT_FONT,
                font_size=dp(18),
                bold=True,
                color=(0.76, 0.86, 1, 0.85),
                size_hint_x=None,
                width=dp(16),
            )
            right_meta.add_widget(time_lbl)
            right_meta.add_widget(chev_lbl)
            row.add_widget(right_meta)

            # Name + Subtitle + Vertical Accent Bar
            info_wrap = BoxLayout(
                orientation="horizontal",
                spacing=dp(8),
                padding=[0, dp(3), 0, dp(3)],
            )
            info = BoxLayout(orientation="vertical", spacing=dp(3))

            name_label = Label(
                text="",
                font_name=DEFAULT_FONT,
                color=(0.98, 0.99, 1, 1),
                font_size=dp(15.5),
                bold=True,
                halign="right",
                valign="middle",
                shorten=True,
                shorten_from="left",
            )
            apply_smart_font(name_label, conv.get("name", "User"), bold=True)
            name_label.bind(
                size=lambda obj, size: setattr(obj, "text_size", size)
            )

            subtitle_raw = conv.get("lastMessage") or format_presence_text(
                conv.get("status"), conv.get("lastSeen")
            )
            sub_is_ar = has_arabic(subtitle_raw)
            sub_label = Label(
                text=arabic_display(subtitle_raw)
                if sub_is_ar
                else subtitle_raw,
                font_name=ARABIC_FONT if sub_is_ar else DEFAULT_FONT,
                color=(0.84, 0.80, 0.56, 1)
                if conv.get("lastMessage")
                else (0.62, 0.76, 0.92, 1),
                font_size=dp(12.5),
                halign="right" if sub_is_ar else "left",
                valign="middle",
                shorten=True,
                shorten_from="left",
            )
            sub_label.bind(
                size=lambda obj, size: setattr(obj, "text_size", size)
            )

            info.add_widget(name_label)
            info.add_widget(sub_label)

            accent_bar = Widget(size_hint_x=None, width=dp(3))
            with accent_bar.canvas:
                Color(0.22, 0.58, 0.98, 0.8)
                accent_bar.r = RoundedRectangle(
                    pos=accent_bar.pos,
                    size=accent_bar.size,
                    radius=[dp(2)],
                )
            accent_bar.bind(
                pos=lambda w, p: setattr(
                    w.r, "pos", (w.x, w.y + dp(4))
                ),
                size=lambda w, s: setattr(
                    w.r, "size", (dp(2.5), max(0, w.height - dp(8)))
                ),
            )

            info_wrap.add_widget(info)
            info_wrap.add_widget(accent_bar)
            row.add_widget(info_wrap)

            # Avatar Circle or User Photo on the right
            avatar_wrap = AnchorLayout(
                size_hint=(None, None), size=(dp(56), dp(56))
            )
            avatar_widget = create_image_widget_from_source(
                conv.get("photo", ""),
                (dp(54), dp(54)),
                fallback_letter=conv.get("name", "?"),
            )
            avatar_wrap.add_widget(avatar_widget)
            row.add_widget(avatar_wrap)

            self.saved_chats_box.add_widget(row)

    # =========================
    # GALLERY / IMAGE PICKER (WHATSAPP-LIKE)
    # =========================

    def _open_image_picker_popup(self, title_ar, on_picked_callback, on_error_callback=None):
        """
        يفتح الاستوديو / منتقي الصور مباشرة مثل واتساب عبر plyer،
        وإذا لم يكن متاحًا يفتح مستعرض صور داخلي.
        """
        if HAS_PLYER_CHOOSER and plyer_filechooser is not None:
            def _handle_plyer_selection(selection):
                def _apply_on_main(dt):
                    if selection and len(selection) > 0 and selection[0]:
                        on_picked_callback(selection[0])
                    elif on_error_callback:
                        on_error_callback(arabic_display("لم يتم اختيار صورة"))

                Clock.schedule_once(_apply_on_main, 0)

            try:
                plyer_filechooser.open_file(
                    on_selection=_handle_plyer_selection,
                    filters=[["*.png", "*.jpg", "*.jpeg", "*.webp"]],
                )
                return
            except Exception:
                pass

        start_dir = (
            "/sdcard/DCIM"
            if os.path.isdir("/sdcard/DCIM")
            else ("/sdcard" if os.path.isdir("/sdcard") else os.path.expanduser("~"))
        )
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        chooser = FileChooserIconView(
            path=start_dir,
            filters=["*.png", "*.jpg", "*.jpeg", "*.webp"],
        )
        box.add_widget(chooser)

        popup = Popup(
            title=arabic_display(title_ar),
            title_font=ARABIC_BOLD_FONT,
            content=box,
            size_hint=(0.94, 0.82),
        )

        btns = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8),
        )
        cancel_btn = Button(
            text=arabic_display("إلغاء"),
            font_name=ARABIC_FONT,
            background_normal="",
            background_color=(0.25, 0.14, 0.18, 1),
        )
        cancel_btn.bind(on_press=lambda *_: popup.dismiss())

        select_btn = Button(
            text=arabic_display("اختيار الصورة"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            background_normal="",
            background_color=(0.10, 0.45, 0.90, 1),
        )

        def _confirm_pick(*_):
            sel = chooser.selection
            if sel and os.path.isfile(sel[0]):
                picked_path = sel[0]
                popup.dismiss()
                on_picked_callback(picked_path)

        select_btn.bind(on_press=_confirm_pick)
        btns.add_widget(cancel_btn)
        btns.add_widget(select_btn)
        box.add_widget(btns)

        popup.open()

    # =========================
    # PROFILE AND SETTINGS (KEYBOARD SAFE + PHOTO)
    # =========================

    def create_profile_screen(self):
        self.profile_screen = Screen(name="profile")

        prof_scroll = ScrollView(
            do_scroll_x=False,
            bar_width=dp(3),
            scroll_type=["bars", "content"],
        )

        layout = BoxLayout(
            orientation="vertical",
            padding=[dp(20), dp(20), dp(20), dp(40)],
            spacing=dp(13),
            size_hint_y=None,
        )
        layout.bind(minimum_height=layout.setter("height"))

        back = Button(
            text=arabic_display("رجوع"),
            font_name=ARABIC_FONT,
            size_hint_y=None,
            height=dp(46),
            background_normal="",
            background_color=(0.12, 0.20, 0.32, 1),
        )
        back.bind(on_press=lambda *_: setattr(self.sm, "current", "home"))
        layout.add_widget(back)

        layout.add_widget(
            ar_label(
                "الملف الشخصي",
                bold=True,
                font_size=dp(24),
                color=(0.9, 0.95, 1, 1),
                size_hint_y=None,
                height=dp(46),
            )
        )

        # Profile Avatar Preview & Pick Button
        avatar_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(136),
            spacing=dp(8),
        )
        self.profile_avatar_wrap = AnchorLayout(
            size_hint=(None, None), size=(dp(88), dp(88))
        )
        center_av = BoxLayout(
            orientation="horizontal", size_hint_y=None, height=dp(88)
        )
        center_av.add_widget(Widget())
        center_av.add_widget(self.profile_avatar_wrap)
        center_av.add_widget(Widget())
        avatar_box.add_widget(center_av)

        pick_photo_btn = Button(
            text=arabic_display("اختيار صورة شخصية"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(13.5),
            size_hint=(None, None),
            size=(dp(180), dp(38)),
            background_normal="",
            background_color=(0.10, 0.36, 0.76, 1),
        )
        pick_photo_btn.bind(on_press=self._pick_profile_photo)
        btn_row = BoxLayout(
            orientation="horizontal", size_hint_y=None, height=dp(38)
        )
        btn_row.add_widget(Widget())
        btn_row.add_widget(pick_photo_btn)
        btn_row.add_widget(Widget())
        avatar_box.add_widget(btn_row)
        layout.add_widget(avatar_box)

        self.profile_email_label = Label(
            text="",
            font_name=DEFAULT_FONT,
            font_size=dp(13),
            color=(0.60, 0.72, 0.88, 1),
            size_hint_y=None,
            height=dp(30),
        )
        layout.add_widget(self.profile_email_label)

        self.profile_name_input = TextInput(
            hint_text="Enter display name...",
            font_name=ARABIC_FONT,
            multiline=False,
            size_hint_y=None,
            height=dp(54),
            padding=[dp(13), dp(14)],
            background_normal="",
            background_active="",
            background_color=(0.10, 0.15, 0.24, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.58, 0.66, 0.78, 1),
            cursor_color=(0.3, 0.7, 1, 1),
            font_size=dp(15),
        )
        self._bind_keyboard_scroll(self.profile_name_input, prof_scroll)
        layout.add_widget(self.profile_name_input)

        self.profile_feedback = ar_label(
            "يمكنك تعديل الاسم والصورة الشخصية للمستخدمين",
            color=(0.55, 0.68, 0.82, 1),
            font_size=dp(12),
            size_hint_y=None,
            height=dp(42),
        )
        layout.add_widget(self.profile_feedback)

        save = Button(
            text=arabic_display("حفظ التعديلات"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            size_hint_y=None,
            height=dp(54),
            background_normal="",
            background_color=(0.08, 0.42, 0.82, 1),
        )
        save.bind(on_press=self.save_profile)
        layout.add_widget(save)
        layout.add_widget(Widget(size_hint_y=None, height=dp(40)))

        prof_scroll.add_widget(layout)
        self.profile_screen.add_widget(prof_scroll)

    def _refresh_profile_avatar_preview(self):
        self.profile_avatar_wrap.clear_widgets()
        w = create_image_widget_from_source(
            self.profile_photo_url,
            (dp(84), dp(84)),
            fallback_letter=self.display_name or self.user_email or "F",
        )
        self.profile_avatar_wrap.add_widget(w)

    def _pick_profile_photo(self, *_):
        def _on_picked(file_path):
            try:
                data_uri = encode_image_file_to_data_uri(
                    file_path, max_dim=360, quality=68
                )
                self.profile_photo_url = data_uri
                self._refresh_profile_avatar_preview()
                self.profile_feedback.font_name = ARABIC_FONT
                self.profile_feedback.text = arabic_display(
                    "تم اختيار الصورة، اضغط «حفظ التعديلات» لتثبيتها"
                )
                self.profile_feedback.color = (0.35, 0.82, 1, 1)
            except Exception as exc:
                self.profile_feedback.font_name = ARABIC_FONT
                self.profile_feedback.text = (
                    arabic_display("تعذر قراءة الصورة: ") + str(exc)[:90]
                )
                self.profile_feedback.color = (1, 0.42, 0.42, 1)

        self._open_image_picker_popup("اختر صورة شخصية", _on_picked)

    def create_settings_screen(self):
        self.settings_screen = Screen(name="settings")
        layout = BoxLayout(
            orientation="vertical", padding=dp(20), spacing=dp(14)
        )
        back = Button(
            text=arabic_display("رجوع"),
            font_name=ARABIC_FONT,
            size_hint_y=None,
            height=dp(46),
            background_normal="",
            background_color=(0.12, 0.20, 0.32, 1),
        )
        back.bind(on_press=lambda *_: setattr(self.sm, "current", "home"))
        layout.add_widget(back)

        layout.add_widget(
            ar_label(
                "الإعدادات",
                bold=True,
                font_size=dp(24),
                color=(0.9, 0.95, 1, 1),
                size_hint_y=None,
                height=dp(55),
            )
        )

        settings_lines = [
            "إصدار التطبيق: النسخة التطويرية",
            "يتم حفظ الحسابات والرسائل والصور عبر Firebase.",
            "يتم تسجيل الدخول تلقائيًا بعد المرة الأولى.",
        ]
        settings_box = BoxLayout(orientation="vertical", spacing=dp(6))
        for line in settings_lines:
            settings_box.add_widget(
                ar_label(
                    line,
                    font_size=dp(14),
                    color=(0.72, 0.81, 0.92, 1),
                )
            )
        layout.add_widget(settings_box)

        logout = Button(
            text=arabic_display("تسجيل الخروج من الحساب"),
            font_name=ARABIC_FONT,
            size_hint_y=None,
            height=dp(54),
            background_normal="",
            background_color=(0.32, 0.13, 0.18, 1),
        )
        logout.bind(on_press=self.confirm_logout)
        layout.add_widget(logout)
        self.settings_screen.add_widget(layout)

    def open_profile(self, *_):
        if not self.user_token:
            return
        self.profile_email_label.text = self.user_email or ""
        self.profile_name_input.text = self.display_name or ""
        self._refresh_profile_avatar_preview()
        self.profile_feedback.font_name = ARABIC_FONT
        self.profile_feedback.text = arabic_display(
            "يمكنك تعديل الاسم والصورة الشخصية للمستخدمين"
        )
        self.profile_feedback.color = (0.55, 0.68, 0.82, 1)
        self.sm.current = "profile"

    def open_settings(self, *_):
        if self.user_token:
            self.sm.current = "settings"

    def save_profile(self, *_):
        name = self.profile_name_input.text.strip()
        if not name:
            self.profile_feedback.font_name = ARABIC_FONT
            self.profile_feedback.text = arabic_display(
                "اكتب اسمًا صحيحًا أولًا"
            )
            self.profile_feedback.color = (1, 0.42, 0.42, 1)
            return
        if len(name) > 40:
            self.profile_feedback.font_name = ARABIC_FONT
            self.profile_feedback.text = arabic_display(
                "الاسم يجب ألا يتجاوز 40 حرفًا"
            )
            self.profile_feedback.color = (1, 0.42, 0.42, 1)
            return
        if self.profile_saving:
            return
        self.profile_saving = True
        self.profile_feedback.font_name = ARABIC_FONT
        self.profile_feedback.text = arabic_display("جارٍ حفظ التعديلات...")
        self.profile_feedback.color = (0.3, 0.7, 1, 1)
        photo_val = self.profile_photo_url or ""
        threading.Thread(
            target=self.save_profile_worker,
            args=(name, photo_val),
            daemon=True,
        ).start()

    def save_profile_worker(self, name, photo_val):
        try:
            headers = {
                "Authorization": "Bearer " + self.user_token,
                "Content-Type": "application/json",
            }
            payload_fields = {
                "displayName": {"stringValue": name},
                "photoUrl": {"stringValue": photo_val},
            }
            for collection in ("users", "publicProfiles"):
                url = FIRESTORE_URL + "/" + collection + "/" + self.user_id
                response = requests.patch(
                    url,
                    headers=headers,
                    params={
                        "updateMask.fieldPaths": [
                            "displayName",
                            "photoUrl",
                        ]
                    },
                    json={"fields": payload_fields},
                    timeout=25,
                )
                if not response.ok:
                    raise Exception(response.text[:250])
            Clock.schedule_once(
                lambda dt: self.profile_update_success(name, photo_val), 0
            )
        except Exception as exc:
            error = str(exc)
            Clock.schedule_once(lambda dt: self.profile_update_failed(error), 0)

    def profile_update_success(self, name, photo_val):
        self.profile_saving = False
        self.display_name = name
        self.profile_photo_url = photo_val
        self._refresh_profile_avatar_preview()
        self.profile_feedback.font_name = ARABIC_FONT
        self.profile_feedback.text = arabic_display("تم حفظ التعديلات بنجاح")
        self.profile_feedback.color = (0.30, 0.86, 0.62, 1)
        self._set_home_user_display(name, self.user_email)
        self.last_chats_signature = None

    def profile_update_failed(self, error):
        self.profile_saving = False
        self.profile_feedback.font_name = ARABIC_FONT
        self.profile_feedback.text = (
            arabic_display("تعذر الحفظ: ") + error[:100]
        )
        self.profile_feedback.color = (1, 0.42, 0.42, 1)

    # =========================
    # SEARCH SCREEN
    # =========================

    def create_search_screen(self):
        self.search_screen = Screen(name="search")

        layout = BoxLayout(
            orientation="vertical", padding=dp(18), spacing=dp(12)
        )

        header = BoxLayout(
            size_hint_y=None, height=dp(55), spacing=dp(10)
        )

        back_btn = Button(
            text="< BACK",
            font_name=DEFAULT_FONT,
            size_hint_x=0.3,
            background_normal="",
            background_color=(0.13, 0.18, 0.28, 1),
        )
        back_btn.bind(
            on_press=lambda x: setattr(self.sm, "current", "home")
        )
        header.add_widget(back_btn)

        header.add_widget(
            Label(
                text="[b]FIND PEOPLE[/b]",
                markup=True,
                font_name=DEFAULT_FONT,
                font_size=dp(19),
                color=(1, 1, 1, 1),
            )
        )

        layout.add_widget(header)

        self.search_input = TextInput(
            hint_text="Search by name...",
            font_name=DEFAULT_FONT,
            multiline=False,
            size_hint_y=None,
            height=dp(52),
            padding=[dp(14), dp(14)],
            background_normal="",
            background_active="",
            background_color=(0.11, 0.16, 0.26, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.60, 0.68, 0.80, 1),
            cursor_color=(0.25, 0.72, 1, 1),
            font_size=dp(15),
        )
        layout.add_widget(self.search_input)

        search_btn = Button(
            text="SEARCH",
            font_name=DEFAULT_FONT,
            bold=True,
            size_hint_y=None,
            height=dp(50),
            background_normal="",
            background_color=(0.10, 0.45, 0.95, 1),
        )
        search_btn.bind(on_press=self.search_users)
        layout.add_widget(search_btn)

        self.search_message = Label(
            text="Search for people around the world",
            font_name=DEFAULT_FONT,
            font_size=dp(13),
            color=(0.6, 0.72, 0.9, 1),
            size_hint_y=None,
            height=dp(40),
        )
        layout.add_widget(self.search_message)

        self.results_box = BoxLayout(
            orientation="vertical", spacing=dp(8), size_hint_y=None
        )
        self.results_box.bind(
            minimum_height=self.results_box.setter("height")
        )

        scroll = ScrollView()
        scroll.add_widget(self.results_box)
        layout.add_widget(scroll)

        self.search_screen.add_widget(layout)

    # =========================
    # SEARCH USERS
    # =========================

    def open_search(self, instance):
        self.search_input.text = ""
        self.search_message.text = "Enter a name and press SEARCH"
        self.results_box.clear_widgets()
        self.sm.current = "search"

    def search_users(self, instance):
        query = self.search_input.text.strip().lower()

        if not query:
            self.search_message.text = "Please enter a name"
            return

        self.search_message.text = "Searching..."
        self.results_box.clear_widgets()

        threading.Thread(
            target=self.search_worker, args=(query,), daemon=True
        ).start()

    def search_worker(self, query):
        try:
            url = FIRESTORE_URL + "/publicProfiles"

            response = requests.get(
                url,
                headers={"Authorization": "Bearer " + self.user_token},
                params={"pageSize": 100},
                timeout=25,
            )

            if not response.ok:
                raise Exception(response.text)

            data = response.json()
            matches = []

            for document in data.get("documents", []):
                fields = document.get("fields", {})
                uid = fields.get("uid", {}).get("stringValue", "")
                name = fields.get("displayName", {}).get("stringValue", "")
                status = fields.get("status", {}).get("stringValue", "offline")
                last_seen = fields.get("lastSeen", {}).get(
                    "timestampValue", ""
                )
                photo = fields.get("photoUrl", {}).get("stringValue", "")

                if uid == self.user_id:
                    continue

                if query in name.lower():
                    matches.append(
                        {
                            "uid": uid,
                            "name": name,
                            "status": status,
                            "lastSeen": last_seen,
                            "photo": photo,
                        }
                    )

            Clock.schedule_once(
                lambda dt: self.show_search_results(matches), 0
            )

        except Exception as e:
            error = str(e)
            Clock.schedule_once(lambda dt: self.search_failed(error), 0)

    # =========================
    # SHOW SEARCH RESULTS
    # =========================

    def show_search_results(self, matches):
        self.results_box.clear_widgets()

        if not matches:
            self.search_message.text = "No users found"
            return

        self.search_message.text = str(len(matches)) + " user(s) found"

        for user in matches:
            row = UserCard()
            row.bind(on_release=lambda card, u=user: self.select_user(u))

            avatar = AnchorLayout(
                size_hint=(None, None), size=(dp(56), dp(56))
            )
            av_w = create_image_widget_from_source(
                user.get("photo", ""),
                (dp(52), dp(52)),
                fallback_letter=user.get("name", "?"),
            )
            avatar.add_widget(av_w)
            row.add_widget(avatar)

            info = BoxLayout(
                orientation="vertical",
                spacing=dp(4),
                padding=[0, dp(4), 0, dp(3)],
            )
            name_label = Label(
                text="",
                font_name=DEFAULT_FONT,
                color=(0.96, 0.98, 1, 1),
                font_size=dp(15.5),
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
            )
            apply_smart_font(name_label, user.get("name", "User"), bold=True)
            name_label.bind(
                size=lambda obj, size: setattr(obj, "text_size", size)
            )

            is_online = user.get("status", "offline").lower() == "online"
            status_color = (
                (0.22, 0.86, 0.57, 1)
                if is_online
                else (0.64, 0.72, 0.84, 1)
            )
            presence_str = format_presence_text(
                user.get("status", "offline"), user.get("lastSeen", "")
            )
            status_row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(20),
                spacing=dp(6),
            )
            dot = Widget(size_hint=(None, None), size=(dp(8), dp(8)))
            with dot.canvas:
                Color(*status_color)
                dot.dot_shape = RoundedRectangle(
                    pos=dot.pos, size=dot.size, radius=[dp(4)]
                )
            dot.bind(
                pos=lambda w, p: setattr(w.dot_shape, "pos", p),
                size=lambda w, z: setattr(w.dot_shape, "size", z),
            )
            status_row.add_widget(Widget())
            status_row.add_widget(dot)
            status_row.add_widget(
                Label(
                    text=presence_str,
                    font_name=ARABIC_FONT,
                    color=status_color,
                    font_size=dp(11.5),
                    halign="left",
                    size_hint_x=None,
                    width=dp(150),
                )
            )
            info.add_widget(name_label)
            info.add_widget(status_row)
            row.add_widget(info)

            arrow = Label(
                text=">",
                font_name=DEFAULT_FONT,
                font_size=dp(20),
                bold=True,
                color=(0.35, 0.68, 1, 1),
                size_hint_x=None,
                width=dp(20),
            )
            row.add_widget(arrow)
            self.results_box.add_widget(row)

    def search_failed(self, error):
        self.search_message.text = "Search error: " + error[:150]

    # =========================
    # CHAT SCREEN (WITH PHOTO SENDING)
    # =========================

    def create_chat_screen(self):
        self.chat_screen = Screen(name="chat")

        root = BoxLayout(
            orientation="vertical",
            spacing=0,
        )
        with root.canvas.before:
            Color(0.043, 0.067, 0.125, 1)
            self._chat_root_bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(
            pos=lambda w, p: setattr(self._chat_root_bg, "pos", p),
            size=lambda w, s: setattr(self._chat_root_bg, "size", s),
        )

        header = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(68),
            spacing=dp(10),
            padding=[dp(10), dp(8), dp(14), dp(8)],
        )
        with header.canvas.before:
            Color(0.085, 0.13, 0.22, 1)
            self._header_bg = Rectangle(pos=header.pos, size=header.size)
            Color(0.16, 0.28, 0.45, 0.45)
            self._header_line = Rectangle(
                pos=header.pos, size=(header.width, dp(1))
            )

        def _update_header(w, *_):
            self._header_bg.pos = w.pos
            self._header_bg.size = w.size
            self._header_line.pos = (w.x, w.y)
            self._header_line.size = (w.width, dp(1))

        header.bind(pos=_update_header, size=_update_header)

        back_btn = Button(
            text="<",
            font_name=DEFAULT_FONT,
            font_size=dp(24),
            bold=True,
            color=(0.45, 0.78, 1, 1),
            size_hint=(None, None),
            size=(dp(42), dp(42)),
            background_normal="",
            background_down="",
            background_color=(0.13, 0.20, 0.33, 0.85),
        )
        back_btn.bind(on_press=self.back_from_chat)

        back_wrap = AnchorLayout(
            size_hint=(None, None),
            size=(dp(44), dp(52)),
        )
        back_wrap.add_widget(back_btn)
        header.add_widget(back_wrap)

        self.chat_avatar_wrap = AnchorLayout(
            size_hint=(None, None),
            size=(dp(48), dp(52)),
        )
        header.add_widget(self.chat_avatar_wrap)

        title_area = BoxLayout(
            orientation="vertical",
            spacing=dp(2),
            padding=[dp(2), dp(4)],
        )

        self.chat_title = Label(
            text="CHAT",
            font_name=DEFAULT_FONT,
            color=(0.96, 0.98, 1, 1),
            font_size=dp(17),
            bold=True,
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
            shorten=True,
            shorten_from="right",
        )
        self.chat_title.bind(size=lambda w, s: setattr(w, "text_size", s))
        title_area.add_widget(self.chat_title)

        self.chat_status = Label(
            text="Connecting...",
            font_name=DEFAULT_FONT,
            color=(0.36, 0.74, 1, 1),
            font_size=dp(12),
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
            shorten=True,
            shorten_from="right",
        )
        self.chat_status.bind(size=lambda w, s: setattr(w, "text_size", s))
        title_area.add_widget(self.chat_status)

        header.add_widget(title_area)
        root.add_widget(header)

        scroll_container = BoxLayout(orientation="vertical")
        with scroll_container.canvas.before:
            Color(0.055, 0.086, 0.16, 1)
            self._scroll_bg = Rectangle(
                pos=scroll_container.pos, size=scroll_container.size
            )
        scroll_container.bind(
            pos=lambda w, p: setattr(self._scroll_bg, "pos", p),
            size=lambda w, s: setattr(self._scroll_bg, "size", s),
        )

        self.chat_scroll = ScrollView(
            do_scroll_x=False,
            bar_width=dp(3),
            bar_color=(0.25, 0.55, 0.85, 0.65),
            bar_inactive_color=(0.25, 0.55, 0.85, 0.2),
            scroll_type=["bars", "content"],
        )

        self.messages_box = BoxLayout(
            orientation="vertical",
            spacing=dp(6),
            size_hint_y=None,
            padding=[dp(10), dp(12), dp(10), dp(14)],
        )
        self.messages_box.bind(
            minimum_height=self.messages_box.setter("height")
        )

        self.chat_scroll.add_widget(self.messages_box)
        scroll_container.add_widget(self.chat_scroll)
        root.add_widget(scroll_container)

        # شريط معاينة حي للنص العربي المتصل أثناء الكتابة
        self.preview_bar = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(0),
            padding=[dp(12), dp(0)],
        )
        with self.preview_bar.canvas.before:
            Color(0.07, 0.11, 0.19, 0.98)
            self._preview_bg = Rectangle(
                pos=self.preview_bar.pos, size=self.preview_bar.size
            )
            Color(0.18, 0.45, 0.82, 0.55)
            self._preview_line = Rectangle(
                pos=self.preview_bar.pos, size=(self.preview_bar.width, dp(1))
            )

        def _update_preview_bar(w, *_):
            self._preview_bg.pos = w.pos
            self._preview_bg.size = w.size
            self._preview_line.pos = (w.x, w.y + w.height - dp(1))
            self._preview_line.size = (w.width, dp(1))

        self.preview_bar.bind(pos=_update_preview_bar, size=_update_preview_bar)

        self.preview_label = Label(
            text="",
            font_name=ARABIC_FONT,
            color=(0.72, 0.90, 1, 1),
            font_size=dp(14),
            halign="right",
            valign="middle",
            shorten=True,
            shorten_from="left",
        )
        self.preview_label.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.preview_bar.add_widget(self.preview_label)
        root.add_widget(self.preview_bar)

        composer_bar = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(66),
            spacing=dp(6),
            padding=[dp(8), dp(8), dp(8), dp(10)],
        )
        with composer_bar.canvas.before:
            Color(0.085, 0.13, 0.22, 1)
            self._comp_bg = Rectangle(
                pos=composer_bar.pos, size=composer_bar.size
            )
            Color(0.16, 0.28, 0.45, 0.45)
            self._comp_line = Rectangle(
                pos=composer_bar.pos, size=(composer_bar.width, dp(1))
            )

        def _update_comp(w, *_):
            self._comp_bg.pos = w.pos
            self._comp_bg.size = w.size
            self._comp_line.pos = (w.x, w.y + w.height - dp(1))
            self._comp_line.size = (w.width, dp(1))

        composer_bar.bind(pos=_update_comp, size=_update_comp)

        self.attach_img_btn = Button(
            text="+",
            font_name=DEFAULT_FONT,
            font_size=dp(22),
            bold=True,
            color=(0.75, 0.92, 1, 1),
            size_hint=(None, None),
            size=(dp(44), dp(46)),
            background_normal="",
            background_down="",
            background_color=(0.13, 0.22, 0.36, 1),
        )
        self.attach_img_btn.bind(on_press=self.pick_and_send_image)
        composer_bar.add_widget(self.attach_img_btn)

        input_pill = BoxLayout(
            size_hint_x=0.72,
            padding=[dp(4), dp(2)],
        )
        with input_pill.canvas.before:
            Color(0.12, 0.18, 0.30, 1)
            self._input_bg = RoundedRectangle(
                pos=input_pill.pos,
                size=input_pill.size,
                radius=[dp(22)],
            )
        input_pill.bind(
            pos=lambda w, p: setattr(self._input_bg, "pos", p),
            size=lambda w, s: setattr(self._input_bg, "size", s),
        )

        self.message_input = SmartChatInput(
            hint_text="Type a message...",
            multiline=False,
            padding=[dp(14), dp(13)],
            background_normal="",
            background_active="",
            background_color=(0, 0, 0, 0),
            foreground_color=(0.97, 0.99, 1, 1),
            hint_text_color=(0.56, 0.65, 0.78, 1),
            cursor_color=(0.25, 0.68, 1, 1),
            font_size=dp(15),
        )
        self.message_input.bind(
            focus=self._on_message_focus,
            text=self._update_live_arabic_preview,
        )
        input_pill.add_widget(self.message_input)
        composer_bar.add_widget(input_pill)

        self.send_btn = Button(
            text=">",
            font_name=DEFAULT_FONT,
            font_size=dp(21),
            bold=True,
            color=(1, 1, 1, 1),
            size_hint_x=0.15,
            background_normal="",
            background_down="",
            background_color=(0.14, 0.54, 0.96, 1),
        )
        self.send_btn.bind(on_press=self.send_message)
        composer_bar.add_widget(self.send_btn)

        root.add_widget(composer_bar)
        self.chat_screen.add_widget(root)

    def _update_live_arabic_preview(self, instance, value):
        if value and has_arabic(value):
            self.preview_bar.height = dp(34)
            self.preview_bar.padding = [dp(12), dp(4)]
            self.preview_label.font_name = ARABIC_FONT
            self.preview_label.text = arabic_display(value)
        else:
            self.preview_bar.height = dp(0)
            self.preview_bar.padding = [dp(12), dp(0)]
            self.preview_label.text = ""

    def _on_message_focus(self, instance, focused):
        if focused:
            Window.softinput_mode = "below_target"
            Clock.schedule_once(
                lambda dt: setattr(self.chat_scroll, "scroll_y", 0), 0.25
            )

    # =========================
    # AUTHENTICATION
    # =========================

    def signup(self, instance):
        self.send_auth_request("signUp")

    def login(self, instance):
        self.send_auth_request("signInWithPassword")

    def send_auth_request(self, method):
        email = self.email.text.strip()
        password = self.password.text

        if not email or not password:
            self.show_message("Enter email and password", (1, 0.4, 0.4, 1))
            return

        if len(password) < 6:
            self.show_message(
                "Password must be at least 6 characters", (1, 0.4, 0.4, 1)
            )
            return

        self.login_btn.disabled = True
        self.signup_btn.disabled = True

        self.show_message("Connecting to Firebase...", (0.3, 0.7, 1, 1))

        threading.Thread(
            target=self.auth_worker,
            args=(method, email, password),
            daemon=True,
        ).start()

    def auth_worker(self, method, email, password):
        try:
            response = requests.post(
                AUTH_URL + method + "?key=" + API_KEY,
                json={
                    "email": email,
                    "password": password,
                    "returnSecureToken": True,
                },
                timeout=25,
            )

            data = response.json()

            if response.ok:
                Clock.schedule_once(lambda dt: self.auth_success(data), 0)
            else:
                error = data.get("error", {}).get("message", "Unknown error")
                Clock.schedule_once(lambda dt: self.auth_failed(error), 0)

        except Exception as e:
            error = str(e)
            Clock.schedule_once(lambda dt: self.auth_failed(error), 0)

    # =========================
    # AUTH SUCCESS & PROFILE SYNC
    # =========================

    def auth_success(self, data):
        self.user_token = data.get("idToken")
        self.refresh_token = data.get("refreshToken")
        self.user_id = data.get("localId")
        self.user_email = data.get("email")

        if not self.user_token or not self.user_id:
            self.auth_failed("Invalid Firebase response")
            return

        if self.refresh_token:
            self._save_session_locally(
                self.refresh_token, self.user_email, self.user_id
            )

        self.show_message("Loading your profile...", (0.3, 0.7, 1, 1))

        threading.Thread(
            target=self.sync_user_profile_worker,
            daemon=True,
        ).start()

    def sync_user_profile_worker(self):
        try:
            headers = {
                "Authorization": "Bearer " + self.user_token,
                "Content-Type": "application/json",
            }
            user_url = FIRESTORE_URL + "/users/" + self.user_id
            existing_resp = requests.get(user_url, headers=headers, timeout=25)

            fallback_name = (
                self.user_email.split("@")[0] if self.user_email else "User"
            )
            existing_name = None
            existing_photo = ""
            exists = False

            if existing_resp.ok:
                exists = True
                fields = existing_resp.json().get("fields", {})
                saved = (
                    fields.get("displayName", {})
                    .get("stringValue", "")
                    .strip()
                )
                if saved:
                    existing_name = saved
                existing_photo = fields.get("photoUrl", {}).get(
                    "stringValue", ""
                ).strip()

            self.display_name = existing_name or fallback_name
            self.profile_photo_url = existing_photo

            now = (
                datetime.now(timezone.utc)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )

            if not exists:
                private_fields = {
                    "uid": {"stringValue": self.user_id},
                    "email": {"stringValue": self.user_email or ""},
                    "displayName": {"stringValue": self.display_name},
                    "photoUrl": {"stringValue": self.profile_photo_url},
                    "status": {"stringValue": "online"},
                    "lastSeen": {"timestampValue": now},
                    "createdAt": {"timestampValue": now},
                }
                private_response = requests.patch(
                    user_url,
                    headers=headers,
                    json={"fields": private_fields},
                    timeout=25,
                )
                if not private_response.ok:
                    raise Exception("Private profile: " + private_response.text)

            public_fields = {
                "uid": {"stringValue": self.user_id},
                "displayName": {"stringValue": self.display_name},
                "photoUrl": {"stringValue": self.profile_photo_url},
                "status": {"stringValue": "online"},
                "lastSeen": {"timestampValue": now},
            }
            public_url = FIRESTORE_URL + "/publicProfiles/" + self.user_id
            public_response = requests.patch(
                public_url,
                headers=headers,
                params={
                    "updateMask.fieldPaths": [
                        "uid",
                        "displayName",
                        "photoUrl",
                        "status",
                        "lastSeen",
                    ]
                },
                json={"fields": public_fields},
                timeout=25,
            )
            if not public_response.ok:
                raise Exception("Public profile: " + public_response.text)

            Clock.schedule_once(lambda dt: self.profile_saved(), 0)

        except Exception as e:
            error = str(e)
            Clock.schedule_once(lambda dt: self.profile_failed(error), 0)

    def profile_saved(self):
        self._set_home_user_display(self.display_name, self.user_email)
        self._start_presence_heartbeat()

        self.login_btn.disabled = False
        self.signup_btn.disabled = False

        self.last_chats_signature = None
        self.sm.current = "home"
        self._start_chats_polling()

    def profile_failed(self, error):
        self.login_btn.disabled = False
        self.signup_btn.disabled = False

        self.show_message(
            "Profile error: " + error[:180], (1, 0.4, 0.4, 1)
        )

    # =========================
    # CREATE OR OPEN PRIVATE CHAT
    # =========================

    def select_user(self, user):
        self.stop_chat_polling()
        self._stop_chats_polling()

        self.current_chat_user = dict(user)
        self.current_chat_id = None

        self.chat_loading = True
        self.messages_loading = False
        self.last_messages_signature = None

        apply_smart_font(self.chat_title, user.get("name", "CHAT"), bold=True)
        self._set_chat_header_avatar(
            user.get("photo", ""), user.get("name", "C")
        )

        self.chat_status.font_name = ARABIC_FONT
        self.chat_status.color = (0.36, 0.74, 1, 1)
        self.chat_status.text = arabic_display("جارٍ فتح المحادثة...")

        self.messages_box.clear_widgets()
        self.message_input.text = ""
        self._update_live_arabic_preview(self.message_input, "")
        self.send_btn.disabled = True
        self.attach_img_btn.disabled = True

        self.sm.current = "chat"

        threading.Thread(
            target=self.open_chat_worker, args=(user,), daemon=True
        ).start()

    def make_chat_id(self, other_uid):
        ids = sorted([self.user_id, other_uid])
        combined = ids[0] + "_" + ids[1]
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()

    def open_chat_worker(self, user):
        try:
            chat_id = self.make_chat_id(user["uid"])

            headers = {
                "Authorization": "Bearer " + self.user_token,
                "Content-Type": "application/json",
            }

            chat_doc_url = FIRESTORE_URL + "/chats/" + chat_id
            check_resp = requests.get(
                chat_doc_url, headers=headers, timeout=25
            )

            if not check_resp.ok:
                now = (
                    datetime.now(timezone.utc)
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z")
                )
                create_payload = {
                    "fields": {
                        "participants": {
                            "arrayValue": {
                                "values": [
                                    {"stringValue": self.user_id},
                                    {"stringValue": user["uid"]},
                                ]
                            }
                        },
                        "createdAt": {"timestampValue": now},
                        "lastMessageAt": {"timestampValue": now},
                    }
                }
                patch_resp = requests.patch(
                    chat_doc_url,
                    headers=headers,
                    json=create_payload,
                    timeout=25,
                )
                if not patch_resp.ok:
                    raise Exception(
                        "Create chat failed: " + patch_resp.text[:220]
                    )

            verify_response = requests.get(
                chat_doc_url, headers=headers, timeout=25
            )
            if not verify_response.ok:
                raise Exception(
                    "Open chat failed: " + verify_response.text[:220]
                )

            Clock.schedule_once(lambda dt: self.chat_opened(chat_id), 0)

        except Exception as e:
            error = str(e)
            Clock.schedule_once(lambda dt: self.chat_open_failed(error), 0)

    def chat_opened(self, chat_id):
        self.chat_loading = False
        self.current_chat_id = chat_id

        self._apply_peer_presence_ui(
            self.current_chat_user.get("uid"),
            self.current_chat_user.get("status", "offline"),
            self.current_chat_user.get("lastSeen", ""),
            self.current_chat_user.get("photo", ""),
        )
        self.send_btn.disabled = False
        self.attach_img_btn.disabled = False

        self.poll_event = Clock.schedule_interval(self.poll_messages, 4)
        self.poll_messages(0)

    def chat_open_failed(self, error):
        self.chat_loading = False
        self.chat_status.font_name = DEFAULT_FONT
        self.chat_status.color = (1, 0.45, 0.45, 1)
        self.chat_status.text = error[:200]
        self.send_btn.disabled = True
        self.attach_img_btn.disabled = True

    # =========================
    # FETCH MESSAGES
    # =========================

    def poll_messages(self, dt):
        if not self.current_chat_id:
            return
        if self.messages_loading:
            return
        if self.sm.current != "chat":
            return

        self._refresh_current_chat_peer_presence()

        self.messages_loading = True
        chat_id = self.current_chat_id
        token = self.user_token

        threading.Thread(
            target=self.fetch_messages_worker,
            args=(chat_id, token),
            daemon=True,
        ).start()

    def fetch_messages_worker(self, chat_id, token):
        try:
            url = FIRESTORE_URL + "/chats/" + chat_id + "/messages"
            response = requests.get(
                url,
                headers={"Authorization": "Bearer " + token},
                params={"pageSize": 100},
                timeout=25,
            )

            if not response.ok:
                raise Exception(response.text)

            data = response.json()
            messages = []

            for document in data.get("documents", []):
                fields = document.get("fields", {})
                sender = fields.get("senderId", {}).get("stringValue", "")
                text = fields.get("text", {}).get("stringValue", "")
                image_data = fields.get("imageData", {}).get(
                    "stringValue", ""
                )
                created = fields.get("createdAt", {}).get("timestampValue", "")
                name = document.get("name", "")
                message_id = name.split("/")[-1]

                messages.append(
                    {
                        "id": message_id,
                        "senderId": sender,
                        "text": text,
                        "imageData": image_data,
                        "createdAt": created,
                    }
                )

            messages.sort(key=lambda item: item["createdAt"])

            Clock.schedule_once(
                lambda dt: self.messages_loaded(chat_id, messages), 0
            )

        except Exception as e:
            error = str(e)
            Clock.schedule_once(
                lambda dt: self.messages_failed(chat_id, error), 0
            )

    def messages_loaded(self, chat_id, messages):
        self.messages_loading = False

        if chat_id != self.current_chat_id:
            return

        signature = tuple(
            (
                m["id"],
                m["senderId"],
                m["text"],
                bool(m.get("imageData")),
                m["createdAt"],
            )
            for m in messages
        )

        if signature == self.last_messages_signature:
            return

        self.last_messages_signature = signature
        self.messages_box.clear_widgets()

        if not messages:
            empty_pill = BoxLayout(
                orientation="vertical",
                size_hint=(None, None),
                size=(dp(240), dp(42)),
                padding=[dp(14), dp(8)],
            )
            with empty_pill.canvas.before:
                Color(0.11, 0.17, 0.29, 0.85)
                empty_pill.bg = RoundedRectangle(
                    pos=empty_pill.pos,
                    size=empty_pill.size,
                    radius=[dp(16)],
                )
            empty_pill.bind(
                pos=lambda w, p: setattr(w.bg, "pos", p),
                size=lambda w, s: setattr(w.bg, "size", s),
            )
            empty_pill.add_widget(
                ar_label(
                    "لا توجد رسائل بعد، ابدأ التحية!",
                    color=(0.76, 0.86, 0.98, 1),
                    font_size=dp(12),
                )
            )
            center_row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(58),
            )
            center_row.add_widget(Widget())
            center_row.add_widget(empty_pill)
            center_row.add_widget(Widget())
            self.messages_box.add_widget(center_row)
        else:
            for idx, message in enumerate(messages):
                prev_sender = (
                    messages[idx - 1]["senderId"] if idx > 0 else None
                )
                grouped = prev_sender == message["senderId"]
                self.add_message_widget(message, grouped=grouped)

        Clock.schedule_once(
            lambda dt: setattr(self.chat_scroll, "scroll_y", 0), 0.12
        )

    def messages_failed(self, chat_id, error):
        self.messages_loading = False

        if chat_id != self.current_chat_id:
            return

        self.chat_status.font_name = DEFAULT_FONT
        self.chat_status.text = "Message loading error: " + error[:130]

    # =========================
    # TELEGRAM-STYLE BUBBLES (TEXT + IMAGE)
    # =========================

    def _make_check_badge(self, color=(0.76, 0.96, 1, 1), line_width=dp(1.8)):
        """علامة صح مرسومة بدقة لتظهر بشكل أنيق وواضح."""
        wrap = AnchorLayout(
            size_hint=(None, None),
            size=(dp(16), dp(14)),
        )
        wrap.add_widget(CheckMarkWidget(color=color, line_width=line_width))
        return wrap

    def add_message_widget(self, message, grouped=False):
        mine = message["senderId"] == self.user_id
        sender_name = "You" if mine else self.current_chat_user["name"]
        time_text = format_message_time_ampm(message["createdAt"])
        img_src = (message.get("imageData") or "").strip()
        has_img = bool(img_src)

        top_pad = dp(1) if grouped else dp(5)
        row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(52),
            padding=[dp(2), top_pad, dp(2), dp(2)],
            spacing=dp(4),
        )

        bubble_width = max(
            dp(160),
            min(self.chat_scroll.width * 0.78, Window.width * 0.78),
        )

        bubble = BoxLayout(
            orientation="vertical",
            size_hint=(None, None),
            width=bubble_width,
            height=dp(52),
            padding=[dp(13), dp(8), dp(13), dp(7)],
            spacing=dp(4),
        )

        if mine:
            bubble_color = (0.11, 0.42, 0.82, 1)
            bubble_radius = (
                [dp(16), dp(16), dp(16), dp(5)]
                if not grouped
                else [dp(16), dp(16), dp(16), dp(8)]
            )
        else:
            bubble_color = (0.13, 0.19, 0.30, 1)
            bubble_radius = (
                [dp(16), dp(16), dp(5), dp(16)]
                if not grouped
                else [dp(16), dp(16), dp(8), dp(16)]
            )

        with bubble.canvas.before:
            Color(*bubble_color)
            bubble.background_shape = RoundedRectangle(
                pos=bubble.pos,
                size=bubble.size,
                radius=bubble_radius,
            )

        bubble.bind(
            pos=lambda w, p: setattr(w.background_shape, "pos", p),
            size=lambda w, s: setattr(w.background_shape, "size", s),
        )

        show_header = not grouped or not mine
        metadata = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(17) if show_header else dp(0),
            spacing=dp(4),
        )

        if show_header:
            sender_label = Label(
                text="",
                font_name=DEFAULT_FONT,
                color=(0.82, 0.92, 1, 1) if mine else (0.38, 0.78, 1, 1),
                font_size=dp(10),
                bold=True,
                halign="left",
                valign="middle",
                size_hint_x=0.52,
            )
            apply_smart_font(sender_label, sender_name, bold=True)
            sender_label.bind(size=lambda w, s: setattr(w, "text_size", s))
            metadata.add_widget(sender_label)
        else:
            metadata.add_widget(Widget(size_hint_x=0.52))

        time_area = BoxLayout(
            orientation="horizontal",
            size_hint_x=0.48,
            spacing=dp(3),
        )
        time_area.add_widget(Widget())

        time_label = Label(
            text=time_text,
            font_name=ARABIC_FONT if has_arabic(time_text) else DEFAULT_FONT,
            color=(0.86, 0.93, 1, 0.92) if mine else (0.64, 0.72, 0.85, 1),
            font_size=dp(9.5),
            halign="right",
            valign="middle",
            size_hint_x=None,
            width=dp(64),
        )
        time_label.bind(size=lambda w, s: setattr(w, "text_size", s))
        time_area.add_widget(time_label)

        if mine:
            time_area.add_widget(
                self._make_check_badge(
                    color=(0.76, 0.96, 1, 1), line_width=dp(1.8)
                )
            )

        metadata.add_widget(time_area)

        if show_header:
            bubble.add_widget(metadata)

        img_h = dp(0)
        if has_img:
            img_w = max(dp(120), bubble_width - dp(26))
            img_h = dp(175)
            msg_img = create_image_widget_from_source(
                img_src, (img_w, img_h), fallback_letter="IMG"
            )
            bubble.add_widget(msg_img)

        raw_msg = (message.get("text") or "").strip()
        show_text = bool(raw_msg) and not (
            has_img and raw_msg in ("📷 صورة", "[صورة]")
        )
        message_label = None
        if show_text:
            msg_has_ar = has_arabic(raw_msg)
            message_label = Label(
                text=arabic_display(raw_msg) if msg_has_ar else raw_msg,
                font_name=ARABIC_FONT if msg_has_ar else DEFAULT_FONT,
                color=(0.99, 1, 1, 1),
                font_size=dp(14.5),
                halign="right" if msg_has_ar else "left",
                valign="top",
                size_hint=(1, None),
                height=dp(24),
            )

            def update_message_text_size(instance, width):
                instance.text_size = (max(dp(60), width - dp(2)), None)

            message_label.bind(width=update_message_text_size)
            bubble.add_widget(message_label)

        meta_h = metadata.height if show_header else dp(0)

        def update_bubble_height(*args):
            txt_h = message_label.height if message_label else dp(0)
            extra_gap = dp(6) if (has_img and message_label) else dp(0)
            bubble.height = txt_h + img_h + meta_h + extra_gap + dp(20)
            row.height = bubble.height + dp(6)

        if message_label:
            def update_message_height(instance, texture_size):
                instance.height = max(dp(20), texture_size[1] + dp(2))
                update_bubble_height()

            message_label.bind(texture_size=update_message_height)
        else:
            update_bubble_height()

        if not show_header:
            footer_meta = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(15),
                spacing=dp(3),
            )
            footer_meta.add_widget(Widget())
            f_time = Label(
                text=time_text,
                font_name=ARABIC_FONT if has_arabic(time_text) else DEFAULT_FONT,
                color=(0.86, 0.93, 1, 0.92) if mine else (0.64, 0.72, 0.85, 1),
                font_size=dp(9),
                halign="right",
                valign="middle",
                size_hint_x=None,
                width=dp(64),
            )
            f_time.bind(size=lambda w, s: setattr(w, "text_size", s))
            footer_meta.add_widget(f_time)
            if mine:
                footer_meta.add_widget(
                    self._make_check_badge(
                        color=(0.76, 0.96, 1, 1), line_width=dp(1.6)
                    )
                )
            bubble.add_widget(footer_meta)
            meta_h = footer_meta.height
            update_bubble_height()

        if mine:
            row.add_widget(Widget())
            row.add_widget(bubble)
        else:
            row.add_widget(bubble)
            row.add_widget(Widget())

        self.messages_box.add_widget(row)

        Clock.schedule_once(
            lambda dt: self.prepare_message_bubble(
                bubble, message_label, row, meta_h, img_h
            ),
            0,
        )

    def prepare_message_bubble(
        self, bubble, message_label, row, meta_h=dp(17), img_h=dp(0)
    ):
        available_width = max(
            dp(160),
            min(self.chat_scroll.width * 0.78, Window.width * 0.78),
        )
        bubble.width = available_width
        txt_h = dp(0)
        if message_label:
            message_label.text_size = (available_width - dp(26), None)
            message_label.texture_update()
            message_label.height = max(
                dp(20), message_label.texture_size[1] + dp(2)
            )
            txt_h = message_label.height
        extra_gap = dp(6) if (img_h > 0 and txt_h > 0) else dp(0)
        bubble.height = txt_h + img_h + meta_h + extra_gap + dp(20)
        row.height = bubble.height + dp(6)

    # =========================
    # SEND MESSAGE & SEND IMAGE
    # =========================

    def pick_and_send_image(self, instance):
        if not self.current_chat_id:
            return

        def _on_picked(file_path):
            try:
                img_data = encode_image_file_to_data_uri(
                    file_path, max_dim=480, quality=68
                )
            except Exception as exc:
                self.chat_status.font_name = ARABIC_FONT
                self.chat_status.text = (
                    arabic_display("تعذر تجهيز الصورة: ") + str(exc)[:110]
                )
                return

            caption = self.message_input.text.strip() or "📷 صورة"
            self.send_btn.disabled = True
            self.attach_img_btn.disabled = True
            chat_id = self.current_chat_id
            token = self.user_token
            sender_id = self.user_id

            threading.Thread(
                target=self.send_message_worker,
                args=(chat_id, token, sender_id, caption, img_data),
                daemon=True,
            ).start()

        def _on_err(msg):
            self.chat_status.font_name = ARABIC_FONT
            self.chat_status.text = msg

        self._open_image_picker_popup("إرسال صورة", _on_picked, _on_err)

    def send_message(self, instance):
        raw_text = self.message_input.text
        if not raw_text.strip():
            return

        text = raw_text.strip()

        if not self.current_chat_id:
            self.chat_status.font_name = DEFAULT_FONT
            self.chat_status.text = "Chat is not ready"
            return

        if len(text) > 5000:
            self.chat_status.font_name = DEFAULT_FONT
            self.chat_status.text = (
                "Message is too long (5000 characters maximum)"
            )
            return

        self.send_btn.disabled = True
        self.attach_img_btn.disabled = True
        chat_id = self.current_chat_id
        token = self.user_token
        sender_id = self.user_id

        threading.Thread(
            target=self.send_message_worker,
            args=(chat_id, token, sender_id, text, ""),
            daemon=True,
        ).start()

    def send_message_worker(
        self, chat_id, token, sender_id, text, image_data=""
    ):
        try:
            now = (
                datetime.now(timezone.utc)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )

            headers = {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            }
            url = FIRESTORE_URL + "/chats/" + chat_id + "/messages"
            fields = {
                "senderId": {"stringValue": sender_id},
                "text": {"stringValue": text},
                "createdAt": {"timestampValue": now},
            }
            if image_data:
                fields["imageData"] = {"stringValue": image_data}

            response = requests.post(
                url,
                headers=headers,
                json={"fields": fields},
                timeout=25,
            )

            if not response.ok:
                raise Exception(response.text)

            preview_last = "📷 صورة" if image_data and text == "📷 صورة" else text[:120]
            chat_url = FIRESTORE_URL + "/chats/" + chat_id
            requests.patch(
                chat_url,
                headers=headers,
                params={
                    "updateMask.fieldPaths": ["lastMessage", "lastMessageAt"]
                },
                json={
                    "fields": {
                        "lastMessage": {"stringValue": preview_last},
                        "lastMessageAt": {"timestampValue": now},
                    }
                },
                timeout=15,
            )

            Clock.schedule_once(lambda dt: self.message_sent(text), 0)

        except Exception as e:
            error = str(e)
            Clock.schedule_once(
                lambda dt: self.message_send_failed(error), 0
            )

    def message_sent(self, text):
        if self.message_input.text.strip() == text:
            self.message_input.text = ""
        self.send_btn.disabled = False
        self.attach_img_btn.disabled = False
        self.last_chats_signature = None
        self.poll_messages(0)

    def message_send_failed(self, error):
        self.send_btn.disabled = False
        self.attach_img_btn.disabled = False
        self.chat_status.font_name = DEFAULT_FONT
        self.chat_status.text = "Send error: " + error[:160]

    # =========================
    # BACK FROM CHAT
    # =========================

    def stop_chat_polling(self):
        if self.poll_event is not None:
            self.poll_event.cancel()
            self.poll_event = None
        self.messages_loading = False

    def back_from_chat(self, instance):
        self.stop_chat_polling()
        self.current_chat_id = None
        self.current_chat_user = None
        self.last_chats_signature = None
        self.sm.current = "home"
        self._start_chats_polling()

    # =========================
    # AUTH ERRORS & LOGOUT CONFIRMATION
    # =========================

    def auth_failed(self, error):
        errors = {
            "EMAIL_EXISTS": "Email already exists",
            "EMAIL_NOT_FOUND": "Account not found",
            "INVALID_PASSWORD": "Incorrect password",
            "INVALID_LOGIN_CREDENTIALS": "Wrong email or password",
            "INVALID_EMAIL": "Invalid email address",
            "WEAK_PASSWORD": "Password is too weak",
            "USER_DISABLED": "Account disabled",
            "TOO_MANY_ATTEMPTS_TRY_LATER": "Try again later",
        }

        self.show_message(errors.get(error, error), (1, 0.4, 0.4, 1))
        self.login_btn.disabled = False
        self.signup_btn.disabled = False

    def show_message(self, text, color=(0.3, 0.8, 0.6, 1)):
        self.message.text = str(text)
        self.message.color = color

    def confirm_logout(self, instance=None):
        if self._logout_popup is not None:
            try:
                self._logout_popup.dismiss()
            except Exception:
                pass
            self._logout_popup = None

        content = BoxLayout(
            orientation="vertical",
            padding=[dp(16), dp(14)],
            spacing=dp(16),
        )
        question_lbl = Label(
            text=arabic_display("هل تريد تسجيل الخروج من الحساب؟"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(16),
            color=(0.97, 0.99, 1, 1),
            halign="center",
            valign="middle",
        )
        question_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        content.add_widget(question_lbl)

        btns = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(46),
            spacing=dp(12),
        )

        no_btn = Button(
            text=arabic_display("لا"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(15),
            background_normal="",
            background_color=(0.16, 0.24, 0.38, 1),
            color=(0.92, 0.96, 1, 1),
        )

        yes_btn = Button(
            text=arabic_display("موافق"),
            font_name=ARABIC_BOLD_FONT,
            bold=True,
            font_size=dp(15),
            background_normal="",
            background_color=(0.68, 0.14, 0.24, 1),
            color=(1, 1, 1, 1),
        )

        def _on_no(*_):
            if self._logout_popup:
                self._logout_popup.dismiss()
                self._logout_popup = None

        def _on_yes(*_):
            if self._logout_popup:
                self._logout_popup.dismiss()
                self._logout_popup = None
            self.logout()

        no_btn.bind(on_press=_on_no)
        yes_btn.bind(on_press=_on_yes)

        btns.add_widget(no_btn)
        btns.add_widget(yes_btn)
        content.add_widget(btns)

        self._logout_popup = Popup(
            title=arabic_display("تأكيد تسجيل الخروج"),
            title_font=ARABIC_BOLD_FONT,
            content=content,
            size_hint=(0.86, None),
            height=dp(185),
            auto_dismiss=False,
        )
        self._logout_popup.open()

    def logout(self, instance=None):
        self.stop_chat_polling()
        self._stop_chats_polling()
        self._stop_presence_heartbeat()

        old_token = self.user_token
        old_uid = self.user_id
        if old_token and old_uid:
            threading.Thread(
                target=self._set_presence_sync,
                args=(old_token, old_uid, "offline"),
                daemon=True,
            ).start()

        self._clear_session_locally()

        self.user_token = None
        self.refresh_token = None
        self.user_id = None
        self.user_email = None
        self.display_name = None
        self.profile_photo_url = ""
        self.last_chats_signature = None

        self.current_chat_id = None
        self.current_chat_user = None

        self.email.text = ""
        self.password.text = ""

        self.message.text = "Welcome to Fahad Chat"
        self.message.color = (0.3, 0.8, 0.6, 1)

        self.sm.current = "login"


FahadChatApp().run()
